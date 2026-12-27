"""Capture with grim, click with a virtual absolute pointer (uinput)."""
import os
import time

import settings

from .base import Backend, BackendError, swipe_path
from .window import grim

DEVICE_NAME = "autoclicker-pointer"


class MouseBackend(Backend):
    def __init__(self):
        self._ui = None

    def check(self):
        try:
            import evdev  # noqa: F401
        except ImportError:
            raise BackendError("Install python3-evdev (see README)")
        if not os.access("/dev/uinput", os.W_OK):
            raise BackendError("No write access to /dev/uinput (see README setup)")
        self.screenshot((0, 0, 1, 1))

    def screenshot(self, region=None):
        return grim(region)

    def _device(self):
        if self._ui is None:
            from evdev import AbsInfo, UInput, ecodes as e

            height, width = self.screenshot().shape[:2]
            capabilities = {
                e.EV_KEY: [e.BTN_LEFT],
                e.EV_ABS: [
                    (e.ABS_X, AbsInfo(0, 0, width - 1, 0, 0, 0)),
                    (e.ABS_Y, AbsInfo(0, 0, height - 1, 0, 0, 0)),
                ],
            }
            try:
                self._ui = UInput(capabilities, name=DEVICE_NAME)
            except Exception as error:
                raise BackendError(f"Cannot create virtual pointer: {error}")
            time.sleep(0.5)  # give the compositor time to pick up the device
        return self._ui

    def _move(self, x, y):
        from evdev import ecodes as e

        ui = self._device()
        ui.write(e.EV_ABS, e.ABS_X, int(x))
        ui.write(e.EV_ABS, e.ABS_Y, int(y))
        ui.syn()

    def _button(self, down):
        from evdev import ecodes as e

        ui = self._device()
        ui.write(e.EV_KEY, e.BTN_LEFT, int(down))
        ui.syn()

    def tap(self, x, y):
        self._move(x, y)
        time.sleep(0.01)
        self._button(True)
        time.sleep(settings.values["hold_ms"] / 1000)
        self._button(False)

    def swipe(self, x1, y1, x2, y2, ms, arc=0):
        points = swipe_path(x1, y1, x2, y2, arc, max(2, int(ms) // 10))
        self._move(*points[0])
        time.sleep(0.01)
        self._button(True)
        try:
            start = time.monotonic()
            for i, point in enumerate(points[1:], 1):
                due = start + ms / 1000 * i / (len(points) - 1)
                time.sleep(max(due - time.monotonic(), 0))
                self._move(*point)
        finally:
            self._button(False)

    def close(self):
        if self._ui is not None:
            self._ui.close()
            self._ui = None
