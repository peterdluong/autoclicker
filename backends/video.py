"""Latest screen frame from a running Android screen recording.

`screencap` takes about 200 ms per shot on Waydroid. A recording delivers
frames as the screen changes, so the newest one is already waiting.
"""
import subprocess
import threading
import time

import numpy as np

DECODE = ["ffmpeg", "-loglevel", "quiet", "-probesize", "32", "-analyzeduration", "0",
          # Not "-fflags nobuffer": it makes ffmpeg drop every frame here.
          "-flags", "low_delay", "-threads", "1",
          "-f", "h264", "-i", "pipe:0",
          "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]


class VideoFeed:
    def __init__(self, record_command, width, height, decode_command=DECODE):
        self._record_command = record_command
        self._decode_command = decode_command
        self._shape = (height, width, 3)
        self._fresh = threading.Condition()
        self._frame, self._at = None, 0.0
        self._stopped = False
        self._processes = []
        self.frames = 0
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    @property
    def alive(self):
        return self._thread.is_alive()

    def _read(self):
        size = self._shape[0] * self._shape[1] * 3
        failures = 0
        # Android ends a recording after 3 minutes, so start another each time.
        while not self._stopped and failures < 3:
            before = self.frames
            try:
                record = subprocess.Popen(self._record_command, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL)
                self._processes = [record]
                decode = subprocess.Popen(self._decode_command, stdin=record.stdout,
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                self._processes = [record, decode]
                record.stdout.close()
                while not self._stopped:
                    data = decode.stdout.read(size)
                    if len(data) < size:
                        break
                    with self._fresh:
                        self._frame = np.frombuffer(data, np.uint8).reshape(self._shape)
                        self._at = time.monotonic()
                        self.frames += 1
                        self._fresh.notify_all()
                decode.stdout.close()
            except OSError:
                pass
            finally:
                self._kill()
            failures = 0 if self.frames > before else failures + 1

    def _kill(self):
        for process in self._processes:
            process.kill()
            process.wait()

    def latest(self, newer_than=0.0, wait=0.1, max_age=0.3):
        """Newest frame received after `newer_than` and at most `max_age` seconds
        old, waiting up to `wait` for one. None if there is no such frame."""
        with self._fresh:
            self._fresh.wait_for(lambda: self._at > newer_than, wait)
            if self._at > newer_than and time.monotonic() - self._at <= max_age:
                return self._frame
        return None

    def close(self):
        self._stopped = True
        for process in list(self._processes):
            process.kill()
        self._thread.join(timeout=3)
