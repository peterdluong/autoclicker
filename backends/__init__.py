from .base import Backend, BackendError

NAMES = ("mouse", "adb")


def create(name):
    """Build a backend by name. Imports are lazy so one method's missing
    dependency does not break the other."""
    if name == "mouse":
        from .mouse import MouseBackend
        return MouseBackend()
    if name == "adb":
        from .adb import AdbBackend
        return AdbBackend()
    raise BackendError(f"Unknown input method: {name}")
