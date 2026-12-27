"""Read Android's screen straight from the Waydroid window on the desktop.

The compositor already has the picture, so Android does no screenshot or video
encoding. The window has to stay visible, uncovered and in one place.
"""
import subprocess

import cv2
import numpy as np

from .base import BackendError


def grim(region=None):
    """RGB screenshot of the desktop, or of (x, y, w, h) of it."""
    command = ["grim", "-s", "1", "-t", "ppm"]
    if region:
        x, y, w, h = region
        command += ["-g", f"{x},{y} {w}x{h}"]
    try:
        result = subprocess.run(command + ["-"], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise BackendError(f"grim failed: {error}")
    if result.returncode:
        raise BackendError(f"grim failed: {result.stderr.decode(errors='replace').strip()}")
    return parse_ppm(result.stdout)


def parse_ppm(data):
    """Decode the binary PPM that grim writes."""
    parts = data.split(b"\n", 3)
    if len(parts) != 4 or parts[0] != b"P6":
        raise BackendError("Unexpected screenshot format from grim")
    width, height = map(int, parts[1].split())
    return np.frombuffer(parts[3], np.uint8).reshape(height, width, 3)


def locate(android, desktop, size=64, needed=3):
    """Top-left (x, y) on the desktop where the Android screen is shown at 1:1,
    or None. Several patches must agree, so animation in some does not matter."""
    android = cv2.cvtColor(android, cv2.COLOR_RGB2GRAY)
    desktop = cv2.cvtColor(desktop, cv2.COLOR_RGB2GRAY)
    height, width = android.shape
    patches = [(x, y) for y in range(0, height - size + 1, max((height - size) // 6, 1))
               for x in range(0, width - size + 1, max((width - size) // 3, 1))]
    # The most detailed patches give the least ambiguous positions.
    patches.sort(key=lambda p: -android[p[1]:p[1] + size, p[0]:p[0] + size].std())
    votes = {}
    for x, y in patches[:16]:
        patch = android[y:y + size, x:x + size]
        if patch.std() < 8:
            break
        result = cv2.matchTemplate(desktop, patch, cv2.TM_SQDIFF_NORMED)
        best, _, (dx, dy), _ = cv2.minMaxLoc(result)
        origin = (dx - x, dy - y)
        inside = (0 <= origin[0] <= desktop.shape[1] - width
                  and 0 <= origin[1] <= desktop.shape[0] - height)
        if best < 0.02 and inside:
            votes[origin] = votes.get(origin, 0) + 1
            if votes[origin] >= needed:
                return origin
    return None
