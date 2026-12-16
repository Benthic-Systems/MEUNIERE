"""Shared constants for the MEUNIERE driver."""

# Pinned adb binary and serial for the ZEROSAIL guest.  The driver never
# contacts a device by itself: only AdbTransport uses these, and only when
# consent gates in the config are open.
ADB_PATH = r"E:\digitalis\part2\sdk\platform-tools\adb.exe"
PINNED_SERIAL = "127.0.0.1:5556"

# Native guest display used by every template and coordinate.
NATIVE_WIDTH = 1024
NATIVE_HEIGHT = 768
