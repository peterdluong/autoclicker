"""Capture and input through adb. Runs in the background, but slower."""
import re
import socket
import struct
import subprocess
import time

import numpy as np

import settings

from .base import Backend, BackendError, swipe_path
from .video import VideoFeed
from .window import grim, locate


def parse_screencap(data):
    """Decode raw `screencap` output: width, height, format (and on newer
    Android a colour space), then RGBA pixels."""
    if len(data) < 12:
        raise BackendError("Empty screenshot from adb")
    width, height, pixel_format = struct.unpack_from("<III", data)
    size = width * height * 4
    header = len(data) - size
    if header not in (12, 16) or pixel_format not in (1, 2):
        raise BackendError("Unsupported screencap format")
    return np.frombuffer(data, np.uint8, size, header).reshape(height, width, 4)[:, :, :3]


def waydroid_serial():
    try:
        status = subprocess.run(["waydroid", "status"], capture_output=True,
                                text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired) as error:
        raise BackendError(f"Cannot run waydroid: {error}")
    match = re.search(r"IP address:\s*([\d.]+)", status)
    if not match:
        raise BackendError("Waydroid is not running. Start it first.")
    return f"{match.group(1)}:{settings.values['adb_port']}"


MONKEY_PORT = 1080  # inside Android


class TouchChannel:
    """A persistent connection to `monkey --port`, which injects a touch in about
    a millisecond instead of starting a new `input` process each time."""

    def __init__(self, port, timeout=2):
        self._socket = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self._replies = self._socket.makefile("rb")

    def send(self, command):
        self._socket.sendall(f"{command}\n".encode())
        reply = self._replies.readline().strip()
        if not reply.startswith(b"OK"):
            raise OSError(f"input channel replied {reply!r} to '{command}'")

    def close(self):
        self._replies.close()
        self._socket.close()


class AdbBackend(Backend):
    def __init__(self):
        self._serial = None
        self._channel = None
        self._process = None
        self._port = None
        self._video = None
        self._window = None  # (x, y, w, h) of Android's screen on the desktop
        self._last_input = 0.0

    def _adb(self, *args):
        try:
            result = subprocess.run(["adb", *args], capture_output=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise BackendError(f"adb failed: {error}")
        if result.returncode:
            message = (result.stderr or result.stdout).decode(errors="replace").strip()
            raise BackendError(f"adb failed: {message}")
        return result.stdout

    def _device(self, *args):
        if self._serial is None:
            self.check()
        return self._adb("-s", self._serial, *args)

    def check(self):
        serial = waydroid_serial()
        self._adb("connect", serial)
        for line in self._adb("devices").decode().splitlines():
            fields = line.split()
            if fields[:1] == [serial]:
                if fields[1] != "device":
                    raise BackendError(
                        f"adb device is '{fields[1]}'. Accept the USB debugging prompt in Android.")
                self._serial = serial
                return
        raise BackendError("Could not connect. Enable USB debugging in Waydroid.")

    def screenshot(self, region=None):
        if self._window:
            return self._window_shot(region)
        image = None
        if self._video and self._video.alive:
            # Never act twice on a frame from before the last touch.
            image = self._video.latest(newer_than=self._last_input)
        if image is None:  # no feed, or the screen is still
            image = parse_screencap(self._device("exec-out", "screencap"))
        if region:
            x, y, w, h = region
            image = image[y:y + h, x:x + w]
        return image

    def _window_shot(self, region):
        # Give a touch a moment to reach the screen before looking again.
        time.sleep(max(self._last_input + 0.03 - time.monotonic(), 0))
        left, top, width, height = self._window
        x, y, w, h = region or (0, 0, width, height)
        w, h = min(w, width - x), min(h, height - y)
        return grim((left + x, top + y, w, h))

    def prepare(self):
        warnings = [self._prepare_touch(), self._prepare_capture()]
        return " ".join(w for w in warnings if w) or None

    def _prepare_capture(self):
        if self._video:
            self._video.close()
        self._video = self._window = None
        if settings.values["capture"] == "window":
            return self._find_window()
        if settings.values["capture"] != "video":
            return None
        try:
            sizes = re.findall(rb"(\d+)x(\d+)", self._device("shell", "wm", "size"))
            width, height = map(int, sizes[-1])  # an override is listed last
        except (BackendError, IndexError) as error:
            return f"Live video unavailable, using screenshots ({error})."
        self._video = VideoFeed(
            ["adb", "-s", self._serial, "exec-out", "screenrecord",
             "--output-format=h264", "--bit-rate", "8000000", "-"], width, height)
        return None

    def _find_window(self):
        try:
            for _ in range(3):  # the picture may be mid-animation
                android = self.screenshot()
                origin = locate(android, grim())
                if origin:
                    self._window = (*origin, android.shape[1], android.shape[0])
                    return None
        except BackendError as error:
            return f"Window capture unavailable, using screenshots ({error})."
        return ("Could not find the Waydroid window, using slower screenshots. "
                "It must be fully visible, uncovered and at its normal size.")

    def finish(self):
        self._window = None
        # The tap channel serves one client, so release it between runs.
        self._drop_channel()
        if self._video:
            self._video.close()
            self._video = None

    def _prepare_touch(self):
        if not settings.values["fast_taps"]:
            self._drop_channel()
            return None
        if self._channel:
            try:
                self._channel.send("sleep 0")
                return None
            except OSError:
                self._drop_channel()
        try:
            self._open_channel()
        except (OSError, BackendError) as error:
            self._drop_channel()
            return f"Fast taps unavailable, using slower adb input ({error})"
        return None

    def _open_channel(self):
        self._port = int(self._device("forward", "tcp:0", f"tcp:{MONKEY_PORT}"))
        self._process = subprocess.Popen(
            ["adb", "-s", self._serial, "shell", "monkey", "--port", str(MONKEY_PORT)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 10
        while True:
            time.sleep(0.25)
            channel = None
            try:
                channel = TouchChannel(self._port)
                channel.send("sleep 0")
                self._channel = channel
                return
            except OSError:
                if channel:
                    channel.close()
                if time.monotonic() > deadline:
                    raise

    def _drop_channel(self):
        if self._channel:
            try:
                self._channel.send("quit")
            except OSError:
                pass
            self._channel.close()
            self._channel = None
        if self._process:
            self._process.terminate()
            self._process = None
        if self._port:
            try:
                self._adb("-s", self._serial, "forward", "--remove", f"tcp:{self._port}")
            except BackendError:
                pass  # Waydroid has probably stopped
            self._port = None

    def _touch(self, *commands):
        """Send over the fast channel. False means use `input` instead."""
        if not self._channel:
            return False
        try:
            due = time.monotonic()
            for command in commands:
                if isinstance(command, str):
                    self._channel.send(command)
                else:
                    due += command
                    time.sleep(max(due - time.monotonic(), 0))
        except OSError as error:
            self._drop_channel()
            raise BackendError(f"Fast tap channel failed: {error}")
        return True

    def tap(self, x, y):
        x, y = int(x), int(y)
        hold = settings.values["adb_hold_ms"] / 1000
        commands = ((f"touch down {x} {y}", hold, f"touch up {x} {y}") if hold
                    else (f"tap {x} {y}",))
        if not self._touch(*commands):
            self._device("shell", "input", "tap", str(x), str(y))
        self._last_input = time.monotonic()

    def swipe(self, x1, y1, x2, y2, ms, arc=0):
        points = swipe_path(x1, y1, x2, y2, arc, max(2, int(ms) // 10))
        commands = ["touch down %d %d" % points[0]]
        for x, y in points[1:]:
            commands += [ms / 1000 / (len(points) - 1), f"touch move {x} {y}"]
        commands.append("touch up %d %d" % points[-1])
        if not self._touch(*commands):
            if arc:  # `input swipe` can only go in a straight line
                raise BackendError("Curved swipes need Fast taps (Settings > Defaults > Advanced)")
            self._device("shell", "input", "swipe",
                         *(str(int(v)) for v in (x1, y1, x2, y2, ms)))
        self._last_input = time.monotonic()

    def close(self):
        self.finish()
        self._drop_channel()
