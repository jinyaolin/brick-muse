# Loaded by Python at startup on the Brick (installed into site-packages).
#
# This kernel's clock_getres() reports a resolution of about 548 seconds for
# the monotonic clock. asyncio treats every timer due within one "resolution"
# as already due, so each timeout fired at once: the Muse connection failed
# with "timed out during opening handshake" after a few milliseconds.
# The clocks themselves tick correctly; only the reported resolution is wrong.
import time

_get_clock_info = time.get_clock_info


def get_clock_info(name):
    info = _get_clock_info(name)
    if info.resolution > 1:
        info.resolution = 1e-9
    return info


time.get_clock_info = get_clock_info
