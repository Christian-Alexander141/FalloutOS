# FalloutOS core: start the session after autologin on the main console.
if [ -z "${FALLOUTOS_SESSION:-}" ] && [ -r /run/falloutos/device.env ]; then
	_fo_tty=$(sed -n 's/^FALLOUTOS_CONSOLE=//p' /run/falloutos/device.env)
	_fo_user=$(sed -n 's/^FALLOUTOS_SESSION_USER=//p' /usr/share/falloutos/core.conf)
	if [ "$(tty)" = "/dev/${_fo_tty:-tty1}" ] && [ "$(id -un)" = "${_fo_user:-falloutos}" ]; then
		unset _fo_tty _fo_user
		exec /usr/libexec/falloutos/session
	fi
	unset _fo_tty _fo_user
fi
