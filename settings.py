"""Every value the program assumes, editable from the Settings menu."""
import json
from pathlib import Path

PATH = Path(__file__).resolve().parent / "settings.json"

# tab -> (key, label, original value, allowed: (min, max) or list of choices)
TABS = {
    "New events": (
        ("enabled", "Enabled", True, None),
        ("condition", "Visibility", "present", ["present", "absent", "timer"]),
        ("tolerance", "Tolerance %", 4, (0, 50)),
        ("cooldown_on", "Cooldown ticked", False, None),
        ("cooldown", "Cooldown seconds", 1.0, (0.0, 86400.0)),
        ("fuzz", "Tap fuzz px", 0, (0, 100)),
        ("search", "Image search", "location", ["location", "area", "screen"]),
    ),
    "New scenarios": (
        ("backend", "Input method", "mouse", ["mouse", "adb"]),
        ("interval", "Interval seconds", 0.0, (0.0, 86400.0)),
        ("max_runs", "Max runs (0 = no limit)", 0, (0, 1000000000)),
        ("max_seconds", "Max seconds (0 = no limit)", 0.0, (0.0, 31536000.0)),
        ("freeze_on", "Freeze detection", False, None),
        ("freeze_interval", "Freeze: detect frequency s", 1.0, (0.2, 3600.0)),
        ("freeze_checks", "Freeze: detect count", 60, (2, 100000)),
    ),
    "Actions": (
        ("swipe_ms", "Swipe duration ms (new swipes)", 300, (20, 60000)),
        ("swipe_arc", "Arc for new Swipe arc, -100 to 100", 40, (-100, 100)),
        ("wait_seconds", "Wait seconds (new waits)", 1.0, (0.0, 86400.0)),
        ("wait_min", "Random wait, shortest seconds", 0.5, (0.0, 86400.0)),
        ("wait_max", "Random wait, longest seconds", 1.5, (0.0, 86400.0)),
        ("hold_ms", "Tap hold ms (mouse only)", 30, (1, 5000)),
    ),
    "Advanced": (
        ("margin", "Slack around snipped spot, px", 8, (0, 500)),
        ("min_pause_ms", "Shortest pause between checks ms", 10, (1, 60000)),
        ("capture_delay_ms", "Delay after hiding, capture ms", 600, (0, 10000)),
        ("start_delay_ms", "Delay after hiding, Start ms", 800, (0, 60000)),
        ("adb_port", "adb port", 5555, (1, 65535)),
        ("minimize_on_start", "Hide this window on Start", True, None),
        ("fast_taps", "Fast taps (adb, uses monkey)", True, None),
        ("adb_hold_ms", "Tap hold ms (adb fast taps)", 0, (0, 5000)),
        ("capture", "Screen capture while running (adb)", "window",
         ["window", "screenshot", "video"]),
    ),
}
FIELDS = {field[0]: field for fields in TABS.values() for field in fields}
ORIGINAL = {key: field[2] for key, field in FIELDS.items()}

values = dict(ORIGINAL)


def parse(key, raw):
    """Convert and range-check one value; ValueError names the field."""
    _, label, original, allowed = FIELDS[key]
    if isinstance(original, bool):
        return bool(raw)
    if isinstance(allowed, list):
        if raw not in allowed:
            raise ValueError(f"{label}: choose one of {', '.join(allowed)}")
        return raw
    low, high = allowed
    try:
        number = type(original)(raw)
    except (TypeError, ValueError):
        kind = "a whole number" if isinstance(original, int) else "a number"
        raise ValueError(f"{label}: enter {kind}")
    if not low <= number <= high:
        raise ValueError(f"{label}: must be between {low} and {high}")
    return number


def load(path=PATH):
    """Read saved settings. Returns a list of problems; bad entries are skipped."""
    values.update(ORIGINAL)
    try:
        saved = json.loads(Path(path).read_text())
        items = saved.items()
    except FileNotFoundError:
        return []
    except (OSError, ValueError, AttributeError) as error:
        return [f"Could not read settings: {error}"]
    problems = []
    for key, raw in items:
        if key in FIELDS:
            try:
                values[key] = parse(key, raw)
            except ValueError as error:
                problems.append(str(error))
    return problems


def save(new, path=PATH):
    checked = {key: parse(key, raw) for key, raw in new.items()}
    merged = {**values, **checked}
    if merged["wait_min"] > merged["wait_max"]:
        raise ValueError("Random wait: the shortest is longer than the longest")
    Path(path).write_text(json.dumps(merged, indent=2))
    values.update(checked)
