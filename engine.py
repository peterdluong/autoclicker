"""The run loop: capture, find the first event whose condition holds, act."""
import math
import random
import threading
import time

import cv2

import settings


def gray(rgb):
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)


def find(screen, template, region=None, origin=(0, 0)):
    """Best match of template in a grayscale screen.

    region and the returned centre are in screen coordinates; origin is where
    the `screen` array starts. Returns (score, (x, y)) or (0.0, None) if the
    template does not fit in the search area.
    """
    ox, oy = origin
    if region:
        x, y, w, h = region
        left, top = max(x - ox, 0), max(y - oy, 0)
        screen = screen[top:max(y - oy + h, 0), left:max(x - ox + w, 0)]
        ox, oy = ox + left, oy + top
    th, tw = template.shape
    if screen.shape[0] < th or screen.shape[1] < tw:
        return 0.0, None
    # Normalised squared difference, unlike correlation coefficient, also
    # works when the snippet is a single flat colour.
    result = cv2.matchTemplate(screen, template, cv2.TM_SQDIFF_NORMED)
    best, _, (x, y), _ = cv2.minMaxLoc(result)
    return 1.0 - best, (ox + x + tw // 2, oy + y + th // 2)


def search_area(event):
    """[x, y, w, h] to look in, or None for the whole screen."""
    if event.search == "location" and event.location:
        x, y, w, h = event.location
        margin = settings.values["margin"]
        left, top = max(x - margin, 0), max(y - margin, 0)
        return [left, top, x + w + margin - left, y + h + margin - top]
    if event.search == "area":
        return event.region
    return None


def capture_region(events):
    """Bounding box of all search regions, or None for the whole screen."""
    regions = [search_area(e) for e in events]
    if not regions or not all(regions):
        return None
    left = min(r[0] for r in regions)
    top = min(r[1] for r in regions)
    right = max(r[0] + r[2] for r in regions)
    bottom = max(r[1] + r[3] for r in regions)
    return (left, top, right - left, bottom - top)


def scatter(x, y, radius):
    """A random point within radius of (x, y), evenly spread over the circle."""
    if radius <= 0:
        return x, y
    distance = radius * math.sqrt(random.random())
    angle = random.uniform(0, 2 * math.pi)
    return (max(round(x + distance * math.cos(angle)), 0),
            max(round(y + distance * math.sin(angle)), 0))


def spell(seconds):
    """3.21 -> '3.2 seconds', 90061 -> '1 day 1 hour 1 minute 1 second'."""
    if seconds < 59.95:
        return f"{seconds:.1f} seconds"
    left, parts = round(seconds), []
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60), ("second", 1)):
        count, left = divmod(left, size)
        if count:
            parts.append(f"{count} {unit}{'s' if count != 1 else ''}")
    return " ".join(parts)


class Engine:
    def __init__(self, backend, scenario, images, log=print):
        self.backend = backend
        self.scenario = scenario
        self.log = log
        self.stop_event = threading.Event()
        self.runs = 0
        self.events = [e for e in scenario.events if e.enabled]
        for event in self.events:
            if event.condition != "timer" and event.image not in images:
                raise ValueError(f"Event '{event.name}' has no image")
            if event.condition != "timer" and event.search != "screen" and not search_area(event):
                what = "no area drawn" if event.search == "area" else \
                    "no recorded spot (press Test or snip it again)"
                raise ValueError(f"Event '{event.name}' has {what}")
        if not self.events:
            raise ValueError("No enabled events")
        self.templates = {name: gray(image) for name, image in images.items()}
        self._ready_at = [0.0] * len(self.events)

    def stop(self):
        self.stop_event.set()

    def step(self):
        """One pass. Returns the event that fired, or None."""
        now = time.monotonic()
        due = [(i, e) for i, e in enumerate(self.events) if now >= self._ready_at[i]]
        screen, origin = None, (0, 0)
        for index, event in due:
            point, score = None, None
            if event.condition != "timer":
                if screen is None:
                    watched = [e for _, e in due if e.condition != "timer"]
                    region = capture_region(watched)
                    screen = gray(self.backend.screenshot(region))
                    origin = region[:2] if region else (0, 0)
                score, point = find(screen, self.templates[event.image], search_area(event), origin)
                if point is None:
                    continue  # snippet larger than the search area
                if (score >= event.threshold) != (event.condition == "present"):
                    continue
            if self.stop_event.is_set():
                return None
            detail = "" if score is None else f" (score {score:.3f})"
            self.log(f"{event.name}{detail}")
            self._act(event, point if event.condition == "present" else None)
            self._ready_at[index] = time.monotonic() + (event.cooldown if event.cooldown_on else 0)
            self.runs += 1
            return event
        return None

    def _act(self, event, match):
        for action in event.actions:
            if self.stop_event.is_set():
                return
            kind = action["type"]
            if kind == "tap_match":
                if match:
                    x = max(match[0] + action.get("dx", 0), 0)
                    y = max(match[1] + action.get("dy", 0), 0)
                    self.backend.tap(*scatter(x, y, event.fuzz))
            elif kind == "tap":
                self.backend.tap(*scatter(action["x"], action["y"], event.fuzz))
            elif kind == "swipe":
                self.backend.swipe(action["x1"], action["y1"], action["x2"],
                                   action["y2"], action["ms"], action.get("arc", 0))
            elif kind == "wait":
                self.stop_event.wait(action["seconds"])
            elif kind == "wait_random":
                self.stop_event.wait(random.uniform(action["min"], action["max"]))
            else:
                raise ValueError(f"Unknown action: {kind}")

    def run(self):
        start = time.monotonic()
        limit_runs, limit_seconds = self.scenario.max_runs, self.scenario.max_seconds
        passes = 0
        deadline = None
        if limit_seconds:
            deadline = threading.Timer(limit_seconds, self.stop)
            deadline.daemon = True
            deadline.start()
        try:
            while not self.stop_event.is_set():
                self.step()
                passes += 1
                if limit_runs and self.runs >= limit_runs:
                    break
                # The minimum pause stops timer-only scenarios spinning the CPU.
                self.stop_event.wait(max(self.scenario.interval, settings.values["min_pause_ms"] / 1000))
        finally:
            if deadline:
                deadline.cancel()
            elapsed = time.monotonic() - start
            self.log(f"Stopped: {self.runs} runs, {passes} passes in {spell(elapsed)}")
