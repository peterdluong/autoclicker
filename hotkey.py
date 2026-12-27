"""Call a function when Esc is pressed on a physical keyboard, whatever has focus."""
import select
import threading


class EscWatcher:
    def __init__(self, on_escape):
        import evdev

        self._on_escape = on_escape
        self._done = threading.Event()
        self._devices = []
        for path in evdev.list_devices():
            try:
                device = evdev.InputDevice(path)
            except OSError:
                continue
            keys = device.capabilities().get(evdev.ecodes.EV_KEY, [])
            if evdev.ecodes.KEY_ESC in keys and evdev.ecodes.KEY_A in keys:
                self._devices.append(device)
            else:
                device.close()
        if not self._devices:
            raise OSError("No keyboard found for the Esc emergency stop")
        self._thread = threading.Thread(target=self._watch, daemon=True)
        self._thread.start()

    def _watch(self):
        from evdev import ecodes as e

        devices = {d.fd: d for d in self._devices}
        while not self._done.is_set() and devices:
            ready, _, _ = select.select(devices, [], [], 0.2)
            for fd in ready:
                try:
                    for event in devices[fd].read():
                        if event.type == e.EV_KEY and event.code == e.KEY_ESC and event.value == 1:
                            self._on_escape()
                except OSError:
                    devices.pop(fd)  # unplugged

    def close(self):
        self._done.set()
        self._thread.join(timeout=1)
        for device in self._devices:
            device.close()
