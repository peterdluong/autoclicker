"""Common interface for the two input methods."""


import math


def swipe_path(x1, y1, x2, y2, arc, steps):
    """steps+1 points from start to end. arc is -100..100: 0 is straight, 100 a
    half circle bulging to the left of the direction of travel, -100 to the right."""
    dx, dy = x2 - x1, y2 - y1
    chord = math.hypot(dx, dy)
    half = 2 * math.atan(arc / 100)  # half the angle the arc sweeps
    points = []
    for i in range(steps + 1):
        t = i / steps
        along, side = t * chord, 0.0
        if chord and abs(half) > 1e-6:
            radius = chord / (2 * math.sin(half))
            angle = half * (2 * t - 1)
            along = chord / 2 + radius * math.sin(angle)
            side = radius * (math.cos(angle) - math.cos(half))
        ux, uy = (dx / chord, dy / chord) if chord else (0, 0)
        points.append((max(round(x1 + ux * along + uy * side), 0),
                       max(round(y1 + uy * along - ux * side), 0)))
    return points


class BackendError(RuntimeError):
    """A problem the user can act on; the message is shown as-is."""


class Backend:
    def check(self):
        """Raise BackendError if this method cannot be used right now."""

    def prepare(self):
        """Get input ready before a run. Returns a warning to show, or None."""

    def finish(self):
        """Release anything only needed while running."""

    def screenshot(self, region=None):
        """Return an RGB uint8 array. region is (x, y, w, h)."""
        raise NotImplementedError

    def tap(self, x, y):
        raise NotImplementedError

    def swipe(self, x1, y1, x2, y2, ms, arc=0):
        raise NotImplementedError

    def close(self):
        pass
