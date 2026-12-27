"""Geometry for moving and resizing things on the screenshot. All coordinates
are screen pixels; `tol` is how close a click must be to count."""
import math

from backends.base import swipe_path

SMALLEST = 5  # a box cannot be resized below this


def box_part(box, p, tol):
    """'n', 's', 'e', 'w' or a corner like 'nw' to resize, 'move', or None."""
    x, y, w, h = box
    px, py = p
    if not (x - tol <= px <= x + w + tol and y - tol <= py <= y + h + tol):
        return None
    # Keep the middle of a small box free for moving it.
    tx, ty = min(tol, w / 4), min(tol, h / 4)
    part = "n" if py <= y + ty else "s" if py >= y + h - ty else ""
    part += "w" if px <= x + tx else "e" if px >= x + w - tx else ""
    return part or "move"


def drag_box(box, part, dx, dy, width, height):
    """The box after dragging `part` by (dx, dy), kept inside the screen."""
    x, y, w, h = box
    if part == "move":
        return [min(max(x + dx, 0), width - w), min(max(y + dy, 0), height - h), w, h]
    left, top, right, bottom = x, y, x + w, y + h
    if "w" in part:
        left = min(max(left + dx, 0), right - SMALLEST)
    if "e" in part:
        right = max(min(right + dx, width), left + SMALLEST)
    if "n" in part:
        top = min(max(top + dy, 0), bottom - SMALLEST)
    if "s" in part:
        bottom = max(min(bottom + dy, height), top + SMALLEST)
    return [left, top, right - left, bottom - top]


def middle(ends, arc):
    """The point half way along a swipe: the handle that bends it."""
    return swipe_path(*ends, arc, 2)[1]


def swipe_part(ends, arc, p, tol):
    """'start', 'end', 'arc' (the middle handle), 'move' (elsewhere on the line)."""
    x1, y1, x2, y2 = ends
    for part, point in (("end", (x2, y2)), ("start", (x1, y1)), ("arc", middle(ends, arc))):
        if math.dist(p, point) <= tol:
            return part
    path = swipe_path(*ends, arc, 24)
    if any(_from_segment(p, a, b) <= tol for a, b in zip(path, path[1:])):
        return "move"
    return None


def drag_swipe(ends, arc, part, start, now, width, height):
    """(ends, arc) after dragging `part` from `start` to `now`."""
    x1, y1, x2, y2 = ends
    dx, dy = now[0] - start[0], now[1] - start[1]
    if part == "start":
        return (_clamp(x1 + dx, width), _clamp(y1 + dy, height), x2, y2), arc
    if part == "end":
        return (x1, y1, _clamp(x2 + dx, width), _clamp(y2 + dy, height)), arc
    if part == "move":
        dx = min(max(dx, -min(x1, x2)), width - 1 - max(x1, x2))
        dy = min(max(dy, -min(y1, y2)), height - 1 - max(y1, y2))
        return (x1 + dx, y1 + dy, x2 + dx, y2 + dy), arc
    chord = math.hypot(x2 - x1, y2 - y1)
    if not chord:
        return ends, arc
    # Distance of the pointer to the side of the straight line, as in swipe_path.
    side = ((now[0] - (x1 + x2) / 2) * (y2 - y1) - (now[1] - (y1 + y2) / 2) * (x2 - x1)) / chord
    bent = min(max(round(200 * side / chord), -100), 100)
    return ends, 0 if abs(bent) < 4 else bent  # easy to straighten again


def _clamp(value, size):
    return min(max(value, 0), size - 1)


def _from_segment(p, a, b):
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    length = dx * dx + dy * dy
    t = min(max(((p[0] - ax) * dx + (p[1] - ay) * dy) / length, 0), 1) if length else 0
    return math.dist(p, (ax + t * dx, ay + t * dy))
