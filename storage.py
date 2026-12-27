"""Scenario data model and on-disk format: scenarios/<name>/scenario.json + PNGs."""
import copy
import json
import re
import shutil
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from PIL import Image

import settings

ROOT = Path(__file__).resolve().parent / "scenarios"


@dataclass
class Event:
    name: str = "event"
    enabled: bool = True
    condition: str = "present"  # present | absent | timer
    image: str = ""
    threshold: float = 0.96  # shown in the window as 4% tolerance
    region: list = None  # [x, y, w, h], used when search == "area"
    cooldown: float = 1.0
    cooldown_on: bool = False
    search: str = "location"  # location | area | screen
    location: list = None  # [x, y, w, h] the image was snipped from
    fuzz: int = 0  # taps land at random within this many pixels of the target
    actions: list = field(default_factory=list)


@dataclass
class Scenario:
    name: str
    backend: str = "mouse"
    interval: float = 0.0
    max_runs: int = 0
    max_seconds: float = 0.0
    freeze_on: bool = False
    freeze_interval: float = 1.0  # seconds between screen compares
    freeze_checks: int = 60  # unchanged compares before the apps are closed
    events: list = field(default_factory=list)


def new_event(name):
    s = settings.values
    return Event(name=name, enabled=s["enabled"], condition=s["condition"],
                 threshold=round(1 - s["tolerance"] / 100, 2), search=s["search"],
                 cooldown=s["cooldown"], fuzz=s["fuzz"],
                 # A timer without a cooldown would fire continuously.
                 cooldown_on=s["cooldown_on"] or s["condition"] == "timer")


def new_scenario(name):
    s = settings.values
    return Scenario(name, backend=s["backend"], interval=s["interval"],
                    max_runs=s["max_runs"], max_seconds=s["max_seconds"],
                    freeze_on=s["freeze_on"], freeze_interval=s["freeze_interval"],
                    freeze_checks=s["freeze_checks"])


def folder(name, root=ROOT):
    if not re.fullmatch(r"[\w\- ]+", name or "") or not name.strip():
        raise ValueError("Use only letters, numbers, spaces, - and _ in scenario names")
    return Path(root) / name


def names(root=ROOT):
    return sorted(p.parent.name for p in Path(root).glob("*/scenario.json"))


def save(scenario, root=ROOT):
    path = folder(scenario.name, root)
    path.mkdir(parents=True, exist_ok=True)
    (path / "scenario.json").write_text(json.dumps(asdict(scenario), indent=2))


def load(name, root=ROOT):
    data = json.loads((folder(name, root) / "scenario.json").read_text())
    data["events"] = [Event(**_upgrade(event)) for event in data["events"]]
    data["name"] = name
    return Scenario(**data)


def _upgrade(event):
    """Keep files from earlier versions behaving as they did."""
    event.setdefault("search", "area" if event.get("region") else "screen")
    event.setdefault("cooldown_on", event.get("cooldown", 0) > 0)
    return event


def rename(old, new, root=ROOT):
    target = folder(new, root)
    if target.exists():
        raise ValueError("That name already exists")
    folder(old, root).rename(target)


def delete(name, root=ROOT):
    shutil.rmtree(folder(name, root), ignore_errors=True)


def save_image(name, rgb, root=ROOT):
    path = folder(name, root)
    path.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex[:8]}.png"
    Image.fromarray(rgb).save(path / filename)
    return filename


def copy_events(source, indexes, target, root=ROOT):
    """Append copies of source's events to target, with their own image files.
    Nothing is added if an image cannot be copied; target is not saved."""
    copies, images = [], {}
    for index in indexes:
        event = copy.deepcopy(source.events[index])
        if event.image:
            if event.image not in images:
                filename = f"{uuid.uuid4().hex[:8]}.png"
                folder(target.name, root).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(folder(source.name, root) / event.image,
                                folder(target.name, root) / filename)
                images[event.image] = filename
            event.image = images[event.image]
        copies.append(event)
    target.events.extend(copies)
    return len(copies)


def load_images(scenario, root=ROOT):
    """Return {filename: RGB array} for every image the scenario uses."""
    import numpy as np

    images = {}
    for event in scenario.events:
        if event.image:
            path = folder(scenario.name, root) / event.image
            images[event.image] = np.array(Image.open(path).convert("RGB"))
    return images
