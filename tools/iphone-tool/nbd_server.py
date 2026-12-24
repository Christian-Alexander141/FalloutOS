# SPDX-License-Identifier: AGPL-3.0-or-later
"""Small NBD server: gives one image file to one iPhone over the USB cable.

Only what the pmOS netboot hook (busybox nbd-client + the Linux nbd driver)
needs, plus NBD_OPT_GO/INFO so that the qemu tools can be used for tests.
Protocol: https://github.com/NetworkBlockDevice/nbd/blob/master/doc/proto.md

Security: there is no authentication in NBD. The server therefore binds to
the address of the USB network only (never to all interfaces) and drops
connections that do not come from the phone's address.
"""

import errno
import fcntl
import os
import socket
import struct
import threading

HOST = "172.16.42.2"      # given to the PC by the phone (unudhcpd)
PHONE = "172.16.42.1"
PORT = 9999

IHAVEOPT = 0x49484156454F5054
OPT_REPLY = 0x3E889045565A9
REQUEST = 0x25609513
REPLY = 0x67446698

F_FIXED_NEWSTYLE, F_NO_ZEROES = 1, 2
OPT_EXPORT_NAME, OPT_ABORT, OPT_LIST, OPT_INFO, OPT_GO = 1, 2, 3, 6, 7
REP_ACK, REP_SERVER, REP_INFO = 1, 2, 3
REP_ERR_UNSUP, REP_ERR_INVALID = 0x80000001, 0x80000003
INFO_EXPORT = 0
T_HAS_FLAGS, T_READ_ONLY, T_FLUSH, T_FUA = 1, 2, 4, 8
CMD_READ, CMD_WRITE, CMD_DISC, CMD_FLUSH = 0, 1, 2, 3
CMD_FLAG_FUA = 1

MAX_OPTION = 64 * 1024
MAX_REQUEST = 32 * 1024 * 1024


class Disconnected(Exception):
    pass


def recv_exact(sock, n):
    buf = bytearray(n)
    view = memoryview(buf)
    while view:
        got = sock.recv_into(view)
        if not got:
            raise Disconnected()
        view = view[got:]
    return buf


class NbdServer:
    """on_event(name, detail) is called from server threads with
    "connected", "disconnected" (detail: clean True/False) and "io-error"."""

    def __init__(self, path, host=HOST, port=PORT, peer=PHONE, read_only=False, on_event=None):
        self.host, self.port, self.peer = host, port, peer
        self.read_only = read_only
        self.on_event = on_event or (lambda name, detail=None: None)
        self.bytes_read = self.bytes_written = 0
        self._lock = threading.Lock()
        self._client = None
        self._worker = None
        self._listener = None
        self._acceptor = None
        self._stopping = False
        self.fd = os.open(path, os.O_RDONLY if read_only else os.O_RDWR)
        try:
            # two servers writing the same file system would destroy it
            fcntl.flock(self.fd, (fcntl.LOCK_SH if read_only else fcntl.LOCK_EX) | fcntl.LOCK_NB)
            self.size = os.fstat(self.fd).st_size
        except BaseException:
            os.close(self.fd)
            raise

    # --- life cycle -------------------------------------------------------------

    def start(self):
        """Bind and serve. Returns False while the USB network is not up yet
        (the address does not exist on this PC); call again later."""
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((self.host, self.port))
            s.listen(2)
        except OSError as e:
            s.close()
            if e.errno == errno.EADDRNOTAVAIL:
                return False
            raise
        self.port = s.getsockname()[1]
        self._listener = s
        self._acceptor = threading.Thread(target=self._accept, daemon=True)
        self._acceptor.start()
        return True

    def stop(self):
        self._stopping = True
        if self._listener:
            try:
                self._listener.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._listener.close()
        self._drop_client()
        if self._acceptor:
            self._acceptor.join()
        if self._worker:
            self._worker.join()
        if self.fd is not None:
            if not self.read_only:
                os.fsync(self.fd)
            os.close(self.fd)
            self.fd = None

    @property
    def connected(self):
        return self._client is not None

    def _drop_client(self):
        with self._lock:
            if self._client:
                try:
                    self._client.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def _accept(self):
        while not self._stopping:
            try:
                sock, addr = self._listener.accept()
            except OSError:
                return
            if self.peer and addr[0] != self.peer:
                sock.close()
                continue
            # A restarted phone leaves its old connection half open. The new
            # one wins, but only after the old worker has finished its writes.
            self._drop_client()
            if self._worker:
                self._worker.join()
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            with self._lock:
                self._client = sock
            self._worker = threading.Thread(target=self._serve, args=(sock,), daemon=True)
            self._worker.start()
            if self._stopping:           # stop() may have missed this client
                self._drop_client()

    def _serve(self, sock):
        ready = clean = False
        try:
            if self._negotiate(sock):
                ready = True
                self.on_event("connected", None)
                self._transmission(sock)
                clean = True
        except (Disconnected, OSError):
            pass
        finally:
            with self._lock:
                self._client = None
                sock.close()
            if ready:
                self.on_event("disconnected", clean)

    # --- handshake ----------------------------------------------------------------

    @property
    def _tflags(self):
        return T_HAS_FLAGS | T_FLUSH | T_FUA | (T_READ_ONLY if self.read_only else 0)

    def _negotiate(self, sock):
        sock.sendall(struct.pack(">8sQH", b"NBDMAGIC", IHAVEOPT, F_FIXED_NEWSTYLE | F_NO_ZEROES))
        cflags, = struct.unpack(">I", recv_exact(sock, 4))
        if cflags & ~(F_FIXED_NEWSTYLE | F_NO_ZEROES):
            return False

        def reply(opt, kind, data=b""):
            sock.sendall(struct.pack(">QIII", OPT_REPLY, opt, kind, len(data)) + data)

        while True:
            magic, opt, length = struct.unpack(">QII", recv_exact(sock, 16))
            if magic != IHAVEOPT or length > MAX_OPTION:
                return False
            data = bytes(recv_exact(sock, length))
            if opt == OPT_EXPORT_NAME:        # any name: there is one export
                out = struct.pack(">QH", self.size, self._tflags)
                sock.sendall(out if cflags & F_NO_ZEROES else out + bytes(124))
                return True
            if opt == OPT_ABORT:
                reply(opt, REP_ACK)
                return False
            if opt == OPT_LIST and not data:
                reply(opt, REP_SERVER, struct.pack(">I", 0))
                reply(opt, REP_ACK)
            elif opt in (OPT_INFO, OPT_GO):
                if len(data) < 6 or struct.unpack(">I", data[:4])[0] > len(data) - 6:
                    reply(opt, REP_ERR_INVALID)
                    continue
                reply(opt, REP_INFO, struct.pack(">HQH", INFO_EXPORT, self.size, self._tflags))
                reply(opt, REP_ACK)
                if opt == OPT_GO:
                    return True
            else:
                reply(opt, REP_ERR_UNSUP)

    # --- transmission ---------------------------------------------------------------

    def _transmission(self, sock):
        while True:
            magic, flags, cmd, handle, offset, length = struct.unpack(
                ">IHHQQI", recv_exact(sock, 28))
            if magic != REQUEST:
                raise Disconnected()
            if cmd == CMD_DISC:
                return
            if cmd in (CMD_READ, CMD_WRITE) and length > MAX_REQUEST:
                raise Disconnected()          # cannot stay in sync safely
            data = recv_exact(sock, length) if cmd == CMD_WRITE else None
            err, out = 0, b""
            try:
                if cmd == CMD_READ:
                    if offset + length > self.size:
                        err = errno.EINVAL
                    else:
                        out = self._pread(offset, length)
                        self.bytes_read += length
                elif cmd == CMD_WRITE:
                    if self.read_only:
                        err = errno.EPERM
                    elif offset + length > self.size:
                        err = errno.ENOSPC    # never let the file grow
                    else:
                        self._pwrite(offset, data)
                        self.bytes_written += length
                        if flags & CMD_FLAG_FUA:
                            os.fdatasync(self.fd)
                elif cmd == CMD_FLUSH:
                    if not self.read_only:
                        os.fdatasync(self.fd)
                else:
                    err = errno.EINVAL
            except OSError as e:
                err, out = (e.errno if e.errno == errno.ENOSPC else errno.EIO), b""
                self.on_event("io-error", str(e))
            sock.sendall(struct.pack(">IIQ", REPLY, err, handle) + out)

    def _pread(self, offset, length):
        parts = []
        while length:
            b = os.pread(self.fd, length, offset)
            if not b:
                raise OSError(errno.EIO, "image is shorter than expected")
            parts.append(b)
            offset += len(b)
            length -= len(b)
        return b"".join(parts)

    def _pwrite(self, offset, data):
        view = memoryview(data)
        while view:
            n = os.pwrite(self.fd, view, offset)
            view = view[n:]
            offset += n
