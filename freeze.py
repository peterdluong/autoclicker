"""Freeze detection: if Android's screen stops changing, close the open apps and
go Home, so the scenario can start the game again."""
import re
import threading

import cv2
import numpy as np

from backends.adb import AdbBackend

STATUS_BAR = 0.06  # top part of the screen to ignore: its clock keeps ticking
PIXEL_CHANGE = 8  # grey levels before a pixel counts as different
CHANGED_PART = 0.001  # share of differing pixels that counts as movement
KEEP = {"android", "com.android.systemui", "com.android.launcher3"}


def shrink(rgb):
    body = rgb[int(rgb.shape[0] * STATUS_BAR):]
    small = cv2.resize(body, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)


def moved(before, after):
    if before.shape != after.shape:
        return True
    return np.mean(cv2.absdiff(before, after) > PIXEL_CHANGE) > CHANGED_PART


def open_apps(recents):
    """Package names of the apps in `dumpsys activity recents` output."""
    found = re.findall(r"Recent #\d+: Task\{[^}]*?type=standard [AI]=(?:\d+:)?([\w.]+)", recents)
    return sorted(set(found) - KEEP)


class Android(AdbBackend):
    """Its own adb access, so this works with either input method."""

    def close_apps(self):
        apps = open_apps(self._device("shell", "dumpsys", "activity", "recents")
                         .decode(errors="replace"))
        for package in apps:
            self._device("shell", "am", "force-stop", package)
        self._device("shell", "input", "keyevent", "KEYCODE_HOME")
        return apps


class FreezeWatch:
    """Compare the screen every `interval` s; after `checks` compares in a row
    without movement, close the apps."""

    def __init__(self, interval, checks, stop_event, log=print, android=None):
        self.interval, self.checks = interval, checks
        self.android = android or Android()
        self.stop_event, self.log = stop_event, log
        self.unchanged = 0
        self._last = None
        self._error = None
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def check(self):
        """Take one screenshot and act on it."""
        frame = shrink(self.android.screenshot())
        if self._last is None or moved(self._last, frame):
            self.unchanged = 0
        else:
            self.unchanged += 1
        self._last = frame
        if self.unchanged >= self.checks and not self.stop_event.is_set():
            apps = self.android.close_apps()
            self.log(f"Screen frozen for {self.checks} checks: closed "
                     f"{', '.join(apps) or 'no apps'} and went Home.")
            self.unchanged, self._last = 0, None

    def _run(self):
        while not self._done.wait(self.interval) and not self.stop_event.is_set():
            try:
                self.check()
                self._error = None
            except Exception as error:  # keep watching; say it once
                if str(error) != self._error:
                    self._error = str(error)
                    self.log(f"Freeze detection: {error}")

    def start(self):
        self._thread.start()

    def stop(self):
        self._done.set()
        if self._thread.is_alive():
            self._thread.join(timeout=30)
