#!/usr/bin/env python3
"""Cross-check the compiled HTC One M7 device tree against the vendor kernel.

    devices/htc-m7/scripts/check-dts.py [--dtb out/htc-m7/qcom-apq8064-htc-m7.dtb]
                         [--downstream work/src/downstream/android_kernel_htc_m7-<commit>]

The DTB is parsed directly (no dtc needed). The vendor kernel is the
reference for every value that is specific to this board: regulator
voltages and supplies, GPIO numbers, the memory map and the boot addresses.
A wrong regulator voltage is the one mistake in a device tree that can
damage hardware, so voltage and supply mismatches are errors.

Result levels:
  FAIL  differs from the vendor kernel in a way that can harm hardware or
        break the boot (voltage, supply, GPIO, memory map, load address)
  WARN  differs in a tuning value (pull-down, drive strength, PHY tuning)
  ok    matches
  info  not comparable, printed for the record

Exit status 1 if any FAIL.
"""

import argparse
import re
import struct
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
DOWNSTREAM_DEFCONFIG = "arch/arm/configs/cyanogenmod_m7_defconfig"

results = []


def report(level, what, detail, ref=""):
    results.append((level, what, detail, ref))


# --- Flattened device tree ---------------------------------------------------

class Node:
    def __init__(self, name, parent):
        self.name, self.parent = name, parent
        self.props, self.children = {}, {}

    @property
    def path(self):
        if self.parent is None:
            return "/"
        p = self.parent.path
        return (p if p != "/" else "") + "/" + self.name

    def u32(self, prop):
        v = self.props.get(prop)
        return None if v is None else list(struct.unpack(">%dI" % (len(v) // 4), v))

    def walk(self):
        yield self
        for c in self.children.values():
            yield from c.walk()


def parse_fdt(data):
    magic, _, off_struct, off_strings = struct.unpack_from(">4I", data, 0)
    if magic != 0xD00DFEED:
        sys.exit("not a DTB")
    strings = data[off_strings:]
    pos, node, root = off_struct, None, None
    while True:
        (tok,) = struct.unpack_from(">I", data, pos)
        pos += 4
        if tok == 1:  # BEGIN_NODE
            end = data.index(b"\0", pos)
            name = data[pos:end].decode()
            pos = (end + 4) & ~3
            new = Node(name, node)
            if node is None:
                root = new
            else:
                node.children[name] = new
            node = new
        elif tok == 2:  # END_NODE
            node = node.parent
        elif tok == 3:  # PROP
            length, nameoff = struct.unpack_from(">II", data, pos)
            pos += 8
            pname = strings[nameoff:strings.index(b"\0", nameoff)].decode()
            node.props[pname] = data[pos:pos + length]
            pos = (pos + length + 3) & ~3
        elif tok == 4:  # NOP
            pass
        elif tok == 9:  # END
            break
        else:
            sys.exit("bad FDT token %d" % tok)
    phandles = {}
    for n in root.walk():
        ph = n.u32("phandle")
        if ph:
            phandles[ph[0]] = n
    return root, phandles


def find(root, pred):
    return [n for n in root.walk() if pred(n)]


def compatible(n):
    return n.props.get("compatible", b"").split(b"\0")


# --- Vendor kernel sources -----------------------------------------------------

def read_defconfig(path):
    cfg = {}
    for line in path.read_text().splitlines():
        m = re.match(r"(CONFIG_\w+)=(.*)", line)
        if m:
            cfg[m.group(1)] = m.group(2)
    return cfg


def eval_cond(expr, cfg, defines):
    """#if expressions as used in the vendor files: defined(), !, &&, ||, 0/1,
    and the BITS_PER_LONG test (32-bit ARM)."""
    e = re.sub(r"/\*.*?\*/|//.*", "", expr)
    e = re.sub(r"defined\s*\(\s*(\w+)\s*\)|defined\s+(\w+)",
               lambda m: "1" if (m.group(1) or m.group(2)) in cfg or
               (m.group(1) or m.group(2)) in defines else "0", e)
    e = e.replace("BITS_PER_LONG", "32")
    e = re.sub(r"\b(CONFIG_\w+)\b",
               lambda m: "1" if cfg.get(m.group(1)) == "y" else "0", e)
    e = e.replace("&&", " and ").replace("||", " or ")
    e = re.sub(r"!(?!=)", " not ", e)
    if not re.fullmatch(r"[\d\s()<>=!andotr]*", e):
        raise ValueError("cannot evaluate #if %s" % expr)
    return bool(eval(e, {"__builtins__": {}}))  # digits/operators only


def active_lines(text, cfg):
    """Lines that survive the preprocessor for the given config (only the
    conditional directives are interpreted; #include is ignored)."""
    out, stack, defines = [], [], set()
    text = re.sub(r"\\\r?\n", " ", text)
    for line in text.splitlines():
        m = re.match(r"\s*#\s*(ifdef|ifndef|if|elif|else|endif|define)\b(.*)", line)
        live = all(s[0] for s in stack)
        if not m:
            if live:
                out.append(line)
            continue
        d, rest = m.group(1), m.group(2).strip()
        if d == "define":
            if live:
                defines.add(rest.split()[0].split("(")[0])
                out.append(line)
        elif d == "ifdef":
            v = rest.split()[0] in cfg or rest.split()[0] in defines
            stack.append([v, v])
        elif d == "ifndef":
            v = not (rest.split()[0] in cfg or rest.split()[0] in defines)
            stack.append([v, v])
        elif d == "if":
            v = eval_cond(rest, cfg, defines) if live else False
            stack.append([v, v])
        elif d == "elif":
            top = stack[-1]
            v = not top[1] and eval_cond(rest, cfg, defines)
            top[0], top[1] = v, top[1] or v
        elif d == "else":
            top = stack[-1]
            top[0] = not top[1]
        elif d == "endif":
            stack.pop()
    return out


SZ = {"SZ_4K": 0x1000, "SZ_64K": 0x10000, "SZ_128K": 0x20000,
      "SZ_256K": 0x40000, "SZ_1M": 0x100000, "SZ_2M": 0x200000}


def c_defines(lines):
    """Integer #defines from preprocessed lines (later ones win)."""
    raw = {}
    for line in lines:
        m = re.match(r"\s*#\s*define\s+(\w+)\s+(.+?)\s*(?:/\*.*)?$", line)
        if m:
            raw[m.group(1)] = re.sub(r"//.*", "", m.group(2)).strip()
    vals = dict(SZ)

    def ev(name, depth=0):
        if name in vals:
            return vals[name]
        if name not in raw or depth > 20:
            raise KeyError(name)
        e = raw[name]
        e = re.sub(r"\bGPIO\((\d+)\)", r"\1", e)
        e = re.sub(r"\b([A-Za-z_]\w*)\b", lambda m: str(ev(m.group(1), depth + 1)), e)
        if not re.fullmatch(r"[\dxa-fA-F\s()+\-*/]*", e):
            raise ValueError(name)
        vals[name] = int(eval(e, {"__builtins__": {}}))  # digits/operators only
        return vals[name]

    class Lazy(dict):
        def __missing__(self, k):
            return ev(k)
    return Lazy()


def downstream_regulators(lines):
    regs = {}
    text = "\n".join(lines)
    for m in re.finditer(r"RPM_(SMPS|LDO|VS)\((\w+),([^)]*)\)", text):
        kind, rid = m.group(1), m.group(2).lower()
        a = [x.strip() for x in m.group(3).split(",")]
        if rid.startswith("_"):  # the macro definition itself
            continue
        r = {"kind": kind, "always_on": a[0] == "1", "pd": a[1] == "1"}
        if kind == "VS":
            r["supply"] = a[3].strip('"')
        else:
            r["min"], r["max"] = int(a[3]), int(a[4])
            r["supply"] = None if a[5] == "NULL" else a[5].strip('"')
        if kind == "SMPS":
            mhz = re.fullmatch(r"(\d+)p(\d+)", a[7])
            r["freq"] = int(mhz.group(1)) * 1000000 + int(mhz.group(2)) * 10000
            r["force"] = a[8]
        regs[rid] = r
    consumers = {}
    for m in re.finditer(r"VREG_CONSUMERS\((\w+)\)\s*=\s*\{(.*?)\};", text, re.S):
        for s in re.finditer(r'REGULATOR_SUPPLY\("([^"]+)",\s*(NULL|"[^"]*")\)', m.group(2)):
            consumers[(s.group(1), s.group(2).strip('"'))] = m.group(1).lower()
    return regs, consumers


# --- Checks --------------------------------------------------------------------

def check_memory(root, d):
    mem = root.children.get("memory@80600000")
    banks = [(d["PHY_BASE_ADDR1"], d["SIZE_ADDR1"]),
             (d["PHY_BASE_ADDR2"], d["SIZE_ADDR2"]),
             (d["PHY_BASE_ADDR3"], d["SIZE_ADDR3"] + d["DDR_1GB_SIZE"])]
    ref = "board-m7.c m7_fixup (2 GiB)"
    if mem is None:
        report("FAIL", "memory", "no /memory@80600000 node", ref)
        return
    reg = mem.u32("reg")
    got = list(zip(reg[0::2], reg[1::2]))
    others = [n.name for n in root.children.values()
              if n.name.startswith("memory") and n is not mem]
    if others:
        report("FAIL", "memory", "extra memory nodes: %s" % others, ref)
    report("ok" if got == banks else "FAIL", "memory banks",
           " ".join("%#x+%#x" % b for b in got), ref)

    chosen = root.children["chosen"].u32("linux,usable-memory-range")
    start, end = banks[0][0], banks[-1][0] + banks[-1][1]
    ok = chosen is not None and chosen[0] == start and chosen[0] + chosen[1] == end
    report("ok" if ok else "FAIL", "usable-memory-range",
           "%#x-%#x" % (chosen[0], chosen[0] + chosen[1]) if chosen else "missing",
           "bank 0 start to bank 2 end")

    # Every gap between the banks must be no-map, except the RAM console,
    # which ramoops uses (it is RAM that hboot preserves).
    rsv = root.children["reserved-memory"]
    nomap, ramoops = [], None
    for n in rsv.children.values():
        r = n.u32("reg")
        if "ramoops" in [c.decode() for c in compatible(n)]:
            ramoops = (r[0], r[1])
        elif "no-map" in n.props:
            nomap.append((r[0], r[1]))
    rc = (d["MSM_HTC_RAM_CONSOLE_PHYS"], d["MSM_HTC_RAM_CONSOLE_SIZE"])
    report("ok" if ramoops == rc else "FAIL", "ramoops = HTC RAM console",
           "%#x+%#x" % ramoops if ramoops else "missing", "msm_iomap-8960.h")
    covered = sorted(nomap + ([ramoops] if ramoops else []))
    gaps = [(a[0] + a[1], b[0] - (a[0] + a[1])) for a, b in zip(banks, banks[1:])]
    # merge adjacent reservations and compare with the gaps
    merged = []
    for s, l in covered:
        if merged and merged[-1][0] + merged[-1][1] == s:
            merged[-1] = (merged[-1][0], merged[-1][1] + l)
        elif s >= start:
            merged.append((s, l))
    merged = [m for m in merged if m[0] >= banks[0][0] + banks[0][1]]
    report("ok" if merged == gaps else "FAIL", "holes between banks reserved",
           " ".join("%#x+%#x" % g for g in merged), "gaps %s" %
           " ".join("%#x+%#x" % g for g in gaps))


def regulator_nodes(root):
    r = find(root, lambda n: b"qcom,rpm-pm8921-regulators" in compatible(n))
    if len(r) != 1:
        sys.exit("expected one qcom,rpm-pm8921-regulators node")
    return r[0]


def check_regulators(root, phandles, regs):
    node = regulator_nodes(root)
    by_phandle = {}
    for name, n in node.children.items():
        ph = n.u32("phandle")
        if ph:
            by_phandle[ph[0]] = name
        ds = regs.get(name)
        ref = "board-m7-regulator.c %s" % name.upper()
        if ds is None:
            report("FAIL", "regulator %s" % name, "not in the vendor kernel", ref)
            continue
        mn, mx = n.u32("regulator-min-microvolt"), n.u32("regulator-max-microvolt")
        if ds["kind"] != "VS":
            got = (mn[0] if mn else None, mx[0] if mx else None)
            ok = got == (ds["min"], ds["max"])
            report("ok" if ok else "FAIL", "regulator %s voltage" % name,
                   "%s-%s uV" % got, "%s: %d-%d uV" % (ref, ds["min"], ds["max"]))
        ao = "regulator-always-on" in n.props
        if ao != ds["always_on"]:
            report("WARN", "regulator %s always-on" % name,
                   "DTS %s, vendor %s" % (ao, ds["always_on"]), ref)
        pd = "bias-pull-down" in n.props
        if pd != ds["pd"]:
            report("WARN", "regulator %s bias-pull-down" % name,
                   "DTS %s, vendor %s" % (pd, ds["pd"]), ref)
        if "freq" in ds:
            f = n.u32("qcom,switch-mode-frequency")
            if not f or f[0] != ds["freq"]:
                report("WARN", "regulator %s switch frequency" % name,
                       "DTS %s, vendor %d" % (f[0] if f else None, ds["freq"]), ref)
            fm = n.u32("qcom,force-mode")
            want = {"NONE": 0, "LPM": 1, "HPM": 2, "AUTO": 3, "BYPASS": 4}[ds["force"]]
            if (fm[0] if fm else 0) != want:
                report("WARN", "regulator %s force-mode" % name,
                       "DTS %s, vendor %s" % (fm, ds["force"]), ref)

    # Parent supplies: vdd_l1_l2_l12_l18-supply = <&s4> etc.
    for prop, val in node.props.items():
        if not prop.endswith("-supply"):
            continue
        parent = by_phandle.get(struct.unpack(">I", val)[0], "?")
        ids = prop[:-len("-supply")].split("_")[1:]  # vdd_l1_l2 -> l1, l2 ; vin_lvs1_3_6
        prefix = re.match(r"[a-z]+", ids[0]).group(0)
        names = [i if i[0].isalpha() else prefix + i for i in ids]
        for r in names:
            ds = regs.get(r)
            want = ds["supply"].replace("8921_", "") if ds and ds["supply"] else None
            if want is None:
                report("info", "supply of %s" % r,
                       "DTS %s, vendor: none given" % parent, "board-m7-regulator.c")
            else:
                report("ok" if want == parent else "FAIL", "supply of %s" % r,
                       "DTS %s" % parent, "vendor %s" % want)
    return by_phandle


def check_consumers(root, by_phandle, consumers):
    def node_at(prefix):
        r = find(root, lambda n: n.name.startswith(prefix))
        return r[0] if r else None

    sdcc1 = node_at("mmc@12400000")
    phy = node_at("usb@12500000")
    phy = phy and phy.children.get("ulpi", Node("", None)).children.get("phy")
    table = [
        (sdcc1, "vmmc-supply", ("sdc_vdd", "msm_sdcc.1")),
        (sdcc1, "vqmmc-supply", ("sdc_vdd_io", "msm_sdcc.1")),
        (phy, "v3p3-supply", ("HSUSB_3p3", "msm_otg")),
        (phy, "v1p8-supply", ("HSUSB_1p8", "msm_otg")),
    ]
    for n, prop, key in table:
        want = consumers.get(key)
        if n is None or prop not in n.props:
            report("FAIL", "%s" % prop, "missing", "vendor %s for %s" % key)
            continue
        got = by_phandle.get(struct.unpack(">I", n.props[prop])[0], "?")
        report("ok" if got == want else "FAIL", "%s %s" % (n.name, prop),
               got, "vendor %s/%s = %s" % (key[1], key[0], want))


def tlmm_pin(phandles, prop):
    ph, pin, flags = struct.unpack(">3I", prop[:12])
    return phandles[ph], pin, flags


def check_gpios(root, phandles, hdr):
    keys = find(root, lambda n: b"gpio-keys" in compatible(n))[0]
    codes = {116: ("KEY_POWER", "PWR_KEY_MSMz"), 115: ("KEY_VOLUMEUP", "VOL_UPz"),
             114: ("KEY_VOLUMEDOWN", "VOL_DOWNz")}
    for k in keys.children.values():
        code = k.u32("linux,code")[0]
        ctl, pin, flags = tlmm_pin(phandles, k.props["gpios"])
        cname, macro = codes[code]
        ok = pin == hdr[macro] and ctl.name.startswith("pinctrl@800000")
        report("ok" if ok else "FAIL", "gpio-keys %s" % cname,
               "TLMM %d %s" % (pin, "low" if flags & 1 else "high"),
               "board-m7.h %s = %d" % (macro, hdr[macro]))
        if not flags & 1:
            report("FAIL", "gpio-keys %s polarity" % cname, "active high",
                   "vendor: pull-up, pressed = low")
    pm = find(root, lambda n: b"qcom,pm8921" in compatible(n))[0]
    ie = pm.props["interrupts-extended"]
    ph, pin, _ = struct.unpack(">3I", ie[:12])
    report("ok" if pin == hdr["PM8921_APC_USR_IRQ_N"] else "FAIL", "PM8921 IRQ",
           "TLMM %d" % pin, "board-m7.h PM8921_APC_USR_IRQ_N = %d" % hdr["PM8921_APC_USR_IRQ_N"])


def check_usb_phy(root, board_c):
    m = re.search(r"static int phy_init_seq\[\]\s*=\s*\{(.*?)\};", board_c, re.S)
    seq = [int(x, 0) for x in re.findall(r"-?0x[0-9a-fA-F]+|-?\d+", m.group(1))]
    pairs = []
    while seq and seq[0] >= 0:
        val, reg = seq[0], seq[1]  # msm_otg: ulpi_write(phy, val, reg)
        pairs.append((reg - 0x80, val))  # mainline: offset from 0x80, value
        seq = seq[2:]
    usb = find(root, lambda n: n.name.startswith("usb@12500000"))[0]
    phy = usb.children["ulpi"].children["phy"]
    raw = phy.props.get("qcom,init-seq", b"")
    got = list(zip(raw[0::2], raw[1::2]))
    report("ok" if got == pairs else "WARN", "USB PHY qcom,init-seq",
           " ".join("<%#x %#x>" % p for p in got) or "missing",
           "vendor phy_init_seq -> %s" % " ".join("<%#x %#x>" % p for p in pairs))


def check_sdcc1_pads(root, phandles, storage_c):
    want = {}
    m = re.search(r"sdc1_pad_drv_on_cfg\[\]\s*=\s*\{(.*?)\};", storage_c, re.S)
    for pin, ma in re.findall(r"TLMM_HDRV_SDC1_(\w+),\s*GPIO_CFG_(\d+)MA", m.group(1)):
        want[pin.lower()] = int(ma)
    sdcc1 = find(root, lambda n: n.name.startswith("mmc@12400000"))[0]
    state = phandles[sdcc1.u32("pinctrl-0")[0]]
    got = {}
    for c in state.children.values():
        pins = c.props["pins"].rstrip(b"\0").decode()
        got[pins.replace("sdc1_", "")] = c.u32("drive-strength")[0]
    level = "ok" if got == want else "WARN"
    report(level, "SDCC1 pad drive (mA)",
           " ".join("%s %d" % kv for kv in sorted(got.items())),
           "vendor %s" % " ".join("%s %d" % kv for kv in sorted(want.items())))


def c_array(text, name):
    m = re.search(r"\b%s\[\d*\]\s*=\s*\{([^}]*)\}" % re.escape(name), text)
    return [int(x, 0) for x in re.findall(r"0x[0-9a-fA-F]+|\d+", m.group(1))]


def gpiomux_setting(text, name):
    m = re.search(r"struct gpiomux_setting %s = \{(.*?)\};" % re.escape(name), text, re.S)
    body = m.group(1)
    return (re.search(r"GPIOMUX_FUNC_(\w+)", body).group(1),
            int(re.search(r"GPIOMUX_DRV_(\d+)MA", body).group(1)),
            re.search(r"GPIOMUX_PULL_(\w+)", body).group(1))


def check_backlight(root, phandles, hdr, board_c, display_c, gpiomux_c, patches):
    """GSBI2 sensor bus and the LM3630A (vendor: "pwm_i2c")."""
    lm = find(root, lambda n: b"ti,lm3630a" in compatible(n))
    if not lm:
        report("info", "backlight LM3630A", "not described", "")
        return
    lm = lm[0]
    i2c, gsbi = lm.parent, lm.parent.parent

    # Bus: number, address, clock, GSBI protocol
    m = re.search(r"(\w+GSBI(\d+)\w*_BUS_ID),\s*pwm_i2c_devices", board_c)
    bus = int(m.group(2))
    addr = int(re.search(r'I2C_BOARD_INFO\("pwm_i2c",\s*(0x[0-9a-fA-F]+)\s*>>\s*1\)',
                         board_c).group(1), 16) >> 1
    gsbi_base = {1: 0x12440000, 2: 0x12480000, 3: 0x16200000, 4: 0x16300000}[bus]
    ok = gsbi.name == "gsbi@%x" % gsbi_base and lm.u32("reg")[0] == addr
    report("ok" if ok else "FAIL", "LM3630A bus/address",
           "%s/%s @%#x" % (gsbi.name, i2c.name, lm.u32("reg")[0]),
           "vendor pwm_i2c on GSBI%d, %#x" % (bus, addr))
    clk = int(re.search(r"i2c_qup_gsbi%d_pdata\s*=\s*\{[^}]*\.clk_freq\s*=\s*(\d+)" % bus,
                        board_c).group(1))
    got = i2c.u32("clock-frequency")
    report("ok" if got and got[0] == clk else "WARN", "GSBI%d I2C clock" % bus,
           "%s Hz" % (got[0] if got else "default"), "vendor clk_freq %d" % clk)
    uart = re.search(r"&apq8064_device_uart_gsbi%d\b" % bus, board_c) is not None
    want_mode = 6 if uart else 2            # GSBI_PROT_I2C_UART / GSBI_PROT_I2C
    mode = gsbi.u32("qcom,mode")
    report("ok" if mode and mode[0] == want_mode else "WARN", "GSBI%d protocol" % bus,
           "qcom,mode %s" % (mode[0] if mode else "missing"),
           "vendor registers %s" % ("I2C + UART" if uart else "I2C only"))

    # Bus pads
    state = phandles[i2c.u32("pinctrl-0")[0]]
    pins = state.props["pins"].rstrip(b"\0").split(b"\0")
    want_pins = [b"gpio%d" % hdr["I2C%d_DATA_SENS" % bus], b"gpio%d" % hdr["I2C%d_CLK_SENS" % bus]]
    report("ok" if sorted(pins) == sorted(want_pins) else "FAIL", "GSBI%d I2C pins" % bus,
           b" ".join(pins).decode(), "board-m7.h I2C%d_DATA_SENS/CLK_SENS" % bus)
    func, ma, pull = gpiomux_setting(gpiomux_c, "gpio_i2c_config")
    got_pull = ("KEEPER" if "bias-bus-hold" in state.props else
                "UP" if "bias-pull-up" in state.props else "NONE")
    got_ma = state.u32("drive-strength")[0]
    report("ok" if (got_ma, got_pull) == (ma, pull) else "WARN", "GSBI%d I2C pads" % bus,
           "%d mA, %s" % (got_ma, got_pull.lower()),
           "vendor gpio_i2c_config %d mA, %s" % (ma, pull.lower()))

    # HWEN
    ctl, pin, flags = tlmm_pin(phandles, lm.props["enable-gpios"])
    ok = pin == hdr["BL_HW_EN"] and not flags & 1 and ctl.name.startswith("pinctrl@800000")
    report("ok" if ok else "FAIL", "LM3630A HWEN", "TLMM %d %s" % (pin, "low" if flags & 1
                                                                    else "high"),
           "board-m7.h BL_HW_EN = %d, set high" % hdr["BL_HW_EN"])
    m = re.search(r"GPIO_CFG\(BL_HW_EN,\s*0,\s*GPIO_CFG_OUTPUT,\s*GPIO_CFG_(\w+),"
                  r"\s*GPIO_CFG_(\d+)MA", display_c)
    hwst = phandles[lm.u32("pinctrl-0")[0]]
    got = (hwst.u32("drive-strength")[0], "bias-disable" in hwst.props)
    report("ok" if got == (int(m.group(2)), m.group(1) == "NO_PULL") else "WARN",
           "LM3630A HWEN pad", "%d mA, %s" % (got[0], "no pull" if got[1] else "pull"),
           "vendor %s mA, %s" % (m.group(2), m.group(1).lower()))

    # Electrical settings from the vendor init sequence (PWM IC >= A2)
    init = dict(zip(c_array(display_c, "idx"), c_array(display_c, "val")))
    leds = [c for c in lm.children.values() if c.name.startswith("led@")]
    led0 = [c for c in leds if c.u32("reg")[0] == 0]
    want_sinks = ([0] if init[0x01] & 0x08 else []) + ([1] if init[0x01] & 0x10 else [])
    if init[0x00] & 0x01:                  # LED2_ON_A
        want_sinks = [0, 1]
    got_sinks = sorted(s for c in leds for s in (c.u32("led-sources") or c.u32("reg")))
    report("ok" if got_sinks == want_sinks else "WARN", "LM3630A LED strings",
           "sinks %s" % got_sinks,
           "vendor Control %#04x, Configuration %#04x" % (init[0x00], init[0x01]))
    want_ua = 5000 + (init[0x05] & 0x1F) * 750
    got = led0[0].u32("led-max-microamp") if led0 else None
    if got is None:
        level, txt = "FAIL", "missing (driver would program 28.25 mA)"
    else:
        level = "ok" if got[0] == want_ua else "FAIL" if got[0] > want_ua else "WARN"
        txt = "%d uA" % got[0]
    report(level, "LM3630A full-scale current", txt,
           "vendor Current A %#04x = %d uA" % (init[0x05], want_ua))
    want_uv = (16, 24, 32, 40)[(init[0x02] >> 5) & 3] * 1000000
    got = lm.u32("ti,ovp-microvolt")
    got_uv = got[0] if got else 24000000
    level = "ok" if got_uv == want_uv else "FAIL" if got_uv > want_uv else "WARN"
    report(level, "LM3630A OVP", "%d V%s" % (got_uv // 1000000, "" if got else " (default)"),
           "vendor Boost Control %#04x = %d V" % (init[0x02], want_uv // 1000000))

    status = lm.props.get("status", b"okay").rstrip(b"\0").decode()
    patched = any("backlight-lm3630a-Set-full-scale-current" in p.name for p in patches)
    if status == "okay":
        report("ok" if patched else "FAIL", "LM3630A enabled",
               "driver patch %s" % ("present" if patched else "MISSING"),
               "unpatched driver: 28.25 mA, 24 V")
    else:
        report("info", "LM3630A", status, "enable after the register read-out on the phone")


def check_boot_addresses(lock, makefile_boot):
    v = dict(re.findall(r'^(BOOT_\w+)="([^"]*)"', lock, re.M))
    m = re.search(r"zreladdr-\$\(CONFIG_ARCH_APQ8064\)\s*:=\s*(0x[0-9a-fA-F]+)", makefile_boot)
    z = int(m.group(1), 16)
    load = int(v["BOOT_BASE"], 16) + int(v["BOOT_KERNEL_OFFSET"], 16)
    report("ok" if load == z else "FAIL", "kernel load address", "%#x" % load,
           "Makefile.boot zreladdr APQ8064 = %#x" % z)
    tags = int(v["BOOT_BASE"], 16) + int(v["BOOT_TAGS_OFFSET"], 16)
    report("info", "ATAG address", "%#x (kept by reserved-memory hboot_atags)" % tags,
           "LineageOS BoardConfigCommon.mk")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dtb", default=REPO / "out/htc-m7/qcom-apq8064-htc-m7.dtb", type=Path)
    ap.add_argument("--downstream", type=Path)
    args = ap.parse_args()
    ds = args.downstream
    if ds is None:
        found = sorted((REPO / "work/src/downstream").glob("android_kernel_htc_m7-*/"))
        if not found:
            sys.exit("vendor kernel not found, pass --downstream")
        ds = found[0]

    root, phandles = parse_fdt(args.dtb.read_bytes())
    cfg = read_defconfig(ds / DOWNSTREAM_DEFCONFIG)
    mach = ds / "arch/arm/mach-msm"

    def pre(p):
        return active_lines(p.read_text(errors="replace"), cfg)

    d = c_defines(pre(mach / "board-m7.c") + pre(mach / "include/mach/msm_iomap-8960.h"))
    hdr = c_defines(pre(mach / "board-m7.h"))
    regs, consumers = downstream_regulators(pre(mach / "board-m7-regulator.c"))

    check_memory(root, d)
    by_phandle = check_regulators(root, phandles, regs)
    check_consumers(root, by_phandle, consumers)
    check_gpios(root, phandles, hdr)
    check_usb_phy(root, "\n".join(pre(mach / "board-m7.c")))
    check_sdcc1_pads(root, phandles, "\n".join(pre(mach / "board-m7-storage.c")))
    check_backlight(root, phandles, hdr, "\n".join(pre(mach / "board-m7.c")),
                    "\n".join(pre(mach / "board-m7-display.c")),
                    "\n".join(pre(mach / "board-m7-gpiomux.c")),
                    sorted((REPO / "devices/htc-m7/kernel/patches").glob("*.patch")))
    check_boot_addresses((REPO / "devices/htc-m7/sources.lock").read_text(),
                         (mach / "Makefile.boot").read_text())

    undescribed = sorted(r for r, v in regs.items()
                         if v["always_on"] and r not in regulator_nodes(root).children)
    report("info", "vendor always-on, not in DTS", " ".join(undescribed),
           "Linux leaves them as hboot set them")

    w = max(len(r[1]) for r in results)
    for level, what, detail, ref in results:
        print("%-4s  %-*s  %s%s" % (level, w, what, detail, "   [%s]" % ref if ref else ""))
    n = {k: sum(1 for r in results if r[0] == k) for k in ("FAIL", "WARN", "ok", "info")}
    print("\n%(FAIL)d FAIL, %(WARN)d WARN, %(ok)d ok, %(info)d info" % n)
    return 1 if n["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main())
