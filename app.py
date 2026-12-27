#!/usr/bin/env python3
"""Small window for editing and running scenarios."""
import copy
import queue
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from PIL import Image, ImageDraw, ImageTk

import backends
import canvas_edit
import settings
from freeze import FreezeWatch
import storage
from backends.base import swipe_path
from engine import Engine, find, gray, search_area
from hotkey import EscWatcher
from settings_dialog import SettingsDialog

MAX_SCALE = 8  # deepest zoom: screen pixels shown 8 times larger
PREVIEW_W, PREVIEW_H = 240, 100


class FlowRow(ttk.Frame):
    """A row whose children wrap onto more lines when the window is narrow."""

    def __init__(self, master, **kwargs):
        super().__init__(master, **kwargs)
        self.items = []
        self.bind("<Configure>", lambda e: self.arrange(e.width))

    def add(self, widget):
        self.items.append(widget)
        return widget

    def arrange(self, width):
        x = y = line = 0
        for widget in self.items:
            w, h = widget.winfo_reqwidth() + 4, widget.winfo_reqheight() + 2
            if x and x + w > width:
                x, y, line = 0, y + line, 0
            widget.place(x=x, y=y)
            x, line = x + w, max(line, h)
        self.configure(height=y + line)


class ScrollColumn(ttk.Frame):
    """A column that scrolls vertically when the window is short."""

    def __init__(self, master):
        super().__init__(master)
        self.view = tk.Canvas(self, highlightthickness=0, width=1, height=1)
        bar = ttk.Scrollbar(self, orient="vertical", command=self.view.yview)
        self.view.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.view.pack(side="left", fill="both", expand=True)
        self.inner = ttk.Frame(self.view)
        window = self.view.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.view.configure(
            scrollregion=(0, 0, e.width, e.height), width=e.width))
        self.view.bind("<Configure>",
                       lambda e: self.view.itemconfigure(window, width=e.width))
        for button, step in (("<Button-4>", -1), ("<Button-5>", 1)):
            self.bind_all(button, lambda e, step=step: self.wheel(e, step), add="+")

    def wheel(self, event, step):
        widget = str(event.widget)
        inside = widget.startswith(str(self))
        if inside and not isinstance(event.widget, (str, tk.Listbox)):
            if self.inner.winfo_height() > self.view.winfo_height():
                self.view.yview_scroll(step * 3, "units")


def duration(seconds):
    """90 -> '1:30', 3600 -> '1:00:00'."""
    minutes, seconds = divmod(int(round(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    head = f"{hours}:{minutes:02d}" if hours else str(minutes)
    return f"{head}:{seconds:02d}"


def button_grid(master, buttons, columns):
    frame = ttk.Frame(master)
    frame.pack(fill="x")
    for i, (text, command) in enumerate(buttons):
        ttk.Button(frame, text=text, width=8, command=command).grid(
            row=i // columns, column=i % columns, sticky="ew")
    for column in range(columns):
        frame.columnconfigure(column, weight=1)


def scrolled_list(master, height):
    """A listbox with its own scroll bar."""
    frame = ttk.Frame(master)
    frame.pack(fill="x")
    box = tk.Listbox(frame, height=height, width=1, exportselection=False)
    bar = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
    box.configure(yscrollcommand=bar.set)
    bar.pack(side="right", fill="y")
    box.pack(side="left", fill="x", expand=True)
    return box


def search_box(master, on_change):
    """A search field with a Clear button. Returns its StringVar."""
    row = ttk.Frame(master)
    row.pack(fill="x", pady=2)
    text = tk.StringVar(row)
    ttk.Label(row, text="Search").pack(side="left")
    ttk.Button(row, text="Clear", width=6, command=lambda: text.set("")).pack(side="right")
    ttk.Entry(row, textvariable=text, width=10).pack(side="left", fill="x", expand=True, padx=4)
    text.trace_add("write", lambda *_: on_change())
    text.row = row  # so callers can show and hide the field
    text.entry = row.winfo_children()[-1]
    return text


def magnifier(master, size=16):
    """A search icon, drawn here because emoji are unreliable in Tk."""
    scale = 4  # draw large, then shrink for smooth edges
    image = Image.new("RGBA", (size * scale, size * scale))
    pen = ImageDraw.Draw(image)
    s = size * scale
    pen.ellipse((s * .08, s * .08, s * .66, s * .66), outline="#222", width=scale * 2)
    pen.line((s * .60, s * .60, s * .92, s * .92), fill="#222", width=scale * 3)
    return ImageTk.PhotoImage(image.resize((size, size), Image.LANCZOS), master=master)


def matching(events, text):
    """Indexes of the events whose name contains text, ignoring case."""
    needle = text.strip().casefold()
    return [i for i, event in enumerate(events) if needle in event.name.casefold()]


def describe(action):
    kind = action["type"]
    if kind == "tap_match":
        dx, dy = action.get("dx", 0), action.get("dy", 0)
        offset = f", offset {dx:+d},{dy:+d}" if dx or dy else ""
        return "tap the found image" + offset
    if kind == "tap":
        return f"tap {action['x']},{action['y']}"
    if kind == "swipe":
        arc = f", arc {action['arc']}" if action.get("arc") else ""
        return (f"swipe {action['ms']} ms{arc}: {action['x1']},{action['y1']} to "
                f"{action['x2']},{action['y2']}")
    if kind == "wait_random":
        return f"wait {action['min']} to {action['max']}s, random"
    return f"wait {action['seconds']}s"


class RangeDialog(simpledialog.Dialog):
    """Ask for the bounds of a random wait; .result is (low, high) or None."""

    def body(self, master):
        self.entries = []
        for row, (label, key) in enumerate((("Shortest seconds", "wait_min"),
                                            ("Longest seconds", "wait_max"))):
            ttk.Label(master, text=label).grid(row=row, column=0, sticky="w")
            entry = ttk.Entry(master, width=10)
            entry.insert(0, settings.values[key])
            entry.grid(row=row, column=1, padx=6, pady=2)
            self.entries.append(entry)
        return self.entries[0]

    def validate(self):
        try:
            low, high = (float(entry.get()) for entry in self.entries)
            if not 0 <= low <= high <= 86400:
                raise ValueError
        except ValueError:
            messagebox.showerror("Random wait", "Enter two numbers from 0 to 86400, "
                                 "shortest first.", parent=self)
            return False
        self.bounds = (low, high)
        return True

    def apply(self):
        self.result = self.bounds


class ImportDialog(simpledialog.Dialog):
    """Pick events from another scenario; .result is (scenario, indexes) or None."""

    def __init__(self, parent, names):
        self.names = names
        super().__init__(parent, "Import events")

    def body(self, master):
        self.source = None
        ttk.Label(master, text="From scenario").pack(anchor="w")
        self.box = ttk.Combobox(master, values=self.names, state="readonly", width=30)
        self.box.pack(fill="x")
        self.box.bind("<<ComboboxSelected>>", lambda _: self.load())
        ttk.Label(master, text="Events (click to pick several)").pack(anchor="w", pady=(6, 0))
        self.picked, self.visible = set(), []
        self.filter_var = search_box(master, self.fill)
        frame = ttk.Frame(master)
        frame.pack(fill="both", expand=True)
        self.events = tk.Listbox(frame, selectmode="multiple", height=10, exportselection=False)
        bar = ttk.Scrollbar(frame, orient="vertical", command=self.events.yview)
        self.events.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.events.pack(side="left", fill="both", expand=True)
        self.events.bind("<<ListboxSelect>>", lambda _: self.remember())
        ttk.Button(master, text="Select all shown", command=self.select_shown).pack(anchor="w")
        self.box.current(0)
        self.load()
        return self.box

    def load(self):
        self.picked.clear()
        try:
            self.source = storage.load(self.box.get())
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.source = None
            messagebox.showerror("Cannot open", str(error), parent=self)
        self.fill()

    def fill(self):
        if not hasattr(self, "events"):
            return
        events = self.source.events if self.source else []
        self.visible = matching(events, self.filter_var.get())
        self.events.delete(0, "end")
        for row, index in enumerate(self.visible):
            self.events.insert("end", events[index].name)
            if index in self.picked:  # picks survive searching
                self.events.selection_set(row)

    def remember(self):
        chosen = set(self.events.curselection())
        for row, index in enumerate(self.visible):
            (self.picked.add if row in chosen else self.picked.discard)(index)

    def select_shown(self):
        self.events.selection_set(0, "end")
        self.remember()

    def validate(self):
        if self.source and self.picked:
            return True
        messagebox.showinfo("Import", "Pick at least one event.", parent=self)
        return False

    def apply(self):
        self.result = (self.source, sorted(self.picked))


class SwipeDialog(simpledialog.Dialog):
    """Duration and curve of a swipe; .result is (ms, arc) or None.
    preview(arc) is called whenever the curve changes."""

    def __init__(self, parent, ms, arc, preview):
        self.initial, self.preview = (ms, arc), preview
        super().__init__(parent, "Swipe")

    def body(self, master):
        ms, arc = self.initial
        ttk.Label(master, text="Time, milliseconds").grid(row=0, column=0, sticky="w")
        self.ms = ttk.Entry(master, width=10)
        self.ms.insert(0, ms)
        self.ms.grid(row=0, column=1, sticky="w", padx=6)
        ttk.Label(master, text="Arc (0 is straight)").grid(row=1, column=0, sticky="sw")
        self.arc = tk.IntVar(self, value=arc)
        tk.Scale(master, variable=self.arc, from_=-100, to=100, orient="horizontal",
                 length=220, command=lambda _: self.preview(self.arc.get())).grid(
                     row=1, column=1, padx=6)
        ttk.Label(master, text="100 or -100 is a half circle, one to each side.").grid(
            row=2, column=0, columnspan=2, sticky="w")
        self.preview(arc)
        return self.ms

    def validate(self):
        try:
            ms = int(self.ms.get())
            if not 20 <= ms <= 60000:
                raise ValueError
        except ValueError:
            messagebox.showerror("Swipe", "Time must be a whole number from 20 to 60000.",
                                 parent=self)
            return False
        self.checked = (ms, self.arc.get())
        return True

    def apply(self):
        self.result = self.checked


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Autoclicker")
        self.scenario = None
        self.backend = None
        self.engine = None
        self.watcher = None
        self.freeze = None  # freeze detection for the current run
        self.hidden = False  # hidden for the current run
        self.screen = None  # last captured RGB screenshot
        self.photo = None
        self.scale = 1.0
        self.zoom = 1.0  # 1 fits the screenshot to the canvas
        self.match_box = None  # (x, y, w, h, colour) in screen pixels
        self.preview_photo = None
        self.mode = None  # what the next click or drag on the canvas means
        self.drag_start = None
        self.edit = None  # the thing on the screenshot being dragged
        self.shown = None  # index of the event currently in the form
        self.visible = []  # event index of each row in the list
        self.selected = set()  # indexes of all highlighted events
        self.messages = queue.Queue()
        problems = settings.load()
        self._build()
        self.geometry(f"{min(1200, self.winfo_screenwidth() - 40)}x"
                      f"{min(700, self.winfo_screenheight() - 100)}")
        self.minsize(640, 420)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh_names()
        existing = storage.names()
        if existing:
            self.open(existing[0])
        else:
            self.backend_var.set(settings.values["backend"])
        for problem in problems:
            self.log(problem)
        self.after(100, self.poll)

    # ---- layout -----------------------------------------------------------
    def _build(self):
        menu = tk.Menu(self)
        options = tk.Menu(menu, tearoff=False)
        options.add_command(label="Defaults...", command=self.edit_defaults)
        menu.add_cascade(label="Settings", menu=options)
        self.configure(menu=menu)
        top = FlowRow(self, padding=4)
        top.pack(fill="x", padx=4, pady=2)

        def group():
            return top.add(ttk.Frame(top))

        files = group()
        self.name_box = ttk.Combobox(files, state="readonly", width=18)
        self.name_box.pack(side="left")
        self.name_box.bind("<<ComboboxSelected>>", lambda _: self.open(self.name_box.get()))
        for text, command in (("New", self.new), ("Rename", self.rename),
                              ("Save", self.save), ("Delete", self.delete)):
            ttk.Button(files, text=text, command=command).pack(side="left", padx=2)
        self.backend_var = tk.StringVar(value="mouse")
        inputs = group()
        ttk.Label(inputs, text="Input:").pack(side="left", padx=(6, 2))
        for name in backends.NAMES:
            ttk.Radiobutton(inputs, text=name, value=name, variable=self.backend_var,
                            command=self.backend_changed).pack(side="left")
        self.interval_var = tk.StringVar(value="0")
        self.runs_var = tk.StringVar(value="0")
        self.seconds_var = tk.StringVar(value="0")
        for text, var in (("Interval s", self.interval_var), ("Max runs", self.runs_var),
                          ("Max s", self.seconds_var)):
            limit = group()
            ttk.Label(limit, text=text).pack(side="left", padx=(6, 2))
            ttk.Entry(limit, textvariable=var, width=6).pack(side="left")

        freeze = FlowRow(self)
        freeze.pack(fill="x", padx=4)
        self.freeze_on = tk.BooleanVar()
        self.freeze_interval = tk.StringVar(value="1.0")
        self.freeze_checks = tk.StringVar(value="60")
        freeze.add(ttk.Checkbutton(freeze, text="Freeze detection", variable=self.freeze_on))
        for before, var, after in (("Detect frequency", self.freeze_interval, "s"),
                                   ("Detect count", self.freeze_checks, "")):
            part = freeze.add(ttk.Frame(freeze))
            ttk.Label(part, text=before).pack(side="left", padx=(6, 2))
            ttk.Entry(part, textvariable=var, width=6).pack(side="left")
            ttk.Label(part, text=after).pack(side="left", padx=2)
            var.trace_add("write", lambda *_: self.show_freeze())
        self.freeze_label = freeze.add(ttk.Label(freeze, text="", width=28))

        body = ttk.PanedWindow(self, orient="horizontal")
        body.pack(fill="both", expand=True, padx=4, pady=4)
        column = ScrollColumn(body)
        body.add(column, weight=0)
        left = column.inner

        heading = ttk.Frame(left)
        heading.pack(fill="x")
        ttk.Label(heading, text="Events (first match wins)").pack(side="left")
        self.search_icon = magnifier(self)
        ttk.Button(heading, image=self.search_icon, command=self.toggle_search).pack(side="right")
        self.filter_var = search_box(left, self.filter_changed)
        self.filter_var.row.pack_forget()  # until the icon is clicked
        self.event_list = scrolled_list(left, 8)
        self.event_list.configure(selectmode="extended")  # Ctrl/Shift click
        self.event_list.bind("<<ListboxSelect>>", lambda _: self.select_event())
        button_grid(left, (("Add", self.add_event), ("Copy", self.copy_events),
                           ("Remove", self.remove_event),
                           ("Up", lambda: self.move_event(-1)),
                           ("Down", lambda: self.move_event(1)),
                           ("Import...", self.import_events)), 3)

        form = ttk.Frame(left)
        form.pack(fill="x", pady=4)
        form.columnconfigure(1, weight=1)
        self.event_name = tk.StringVar()
        self.enabled = tk.BooleanVar()
        self.condition = tk.StringVar()
        self.tolerance = tk.IntVar()
        self.cooldown_on = tk.BooleanVar()
        self.cooldown = tk.StringVar()
        self.search = tk.StringVar()
        self.fuzz = tk.IntVar()
        self.event_name.trace_add("write", lambda *_: self.name_typed())
        ttk.Label(form, text="Name").grid(row=0, column=0, sticky="w")
        ttk.Entry(form, textvariable=self.event_name, width=14).grid(row=0, column=1, sticky="ew")
        ttk.Checkbutton(form, text="Enabled", variable=self.enabled).grid(
            row=1, column=1, sticky="w")
        ttk.Label(form, text="Visibility").grid(row=2, column=0, sticky="w")
        condition = ttk.Combobox(form, textvariable=self.condition, state="readonly", width=12,
                                 values=("present", "absent", "timer"))
        condition.grid(row=2, column=1, sticky="ew")
        condition.bind("<<ComboboxSelected>>", lambda _: self.condition_changed())
        ttk.Label(form, text="Tolerance %").grid(row=3, column=0, sticky="sw")
        tk.Scale(form, variable=self.tolerance, from_=0, to=50, orient="horizontal",
                 highlightthickness=0).grid(row=3, column=1, sticky="ew")
        ttk.Checkbutton(form, text="Cooldown s", variable=self.cooldown_on,
                        command=self.cooldown_toggled).grid(row=4, column=0, sticky="w")
        self.cooldown_entry = ttk.Entry(form, textvariable=self.cooldown, width=14)
        self.cooldown_entry.grid(row=4, column=1, sticky="ew")
        ttk.Label(form, text="Tap fuzz px").grid(row=5, column=0, sticky="sw")
        tk.Scale(form, variable=self.fuzz, from_=0, to=100, orient="horizontal",
                 highlightthickness=0, command=lambda _: self.draw_marks()).grid(
                     row=5, column=1, sticky="ew")

        self.image_info = ttk.Label(left, text="", wraplength=PREVIEW_W)
        self.image_info.pack(anchor="w")
        box = tk.Frame(left, width=PREVIEW_W, height=PREVIEW_H, bg="#222")
        box.pack(anchor="w", pady=2)
        box.pack_propagate(False)
        self.preview = tk.Label(box, bg="#222", fg="white")
        self.preview.pack(expand=True)

        button_grid(left, (("Snip image", lambda: self.pick("snip")),
                           ("Test", self.test_match)), 2)
        ttk.Label(left, text="Image search:").pack(anchor="w", pady=(6, 0))
        for value, text in (("location", "At position"),
                            ("area", "Within bounds"),
                            ("screen", "Within screen")):
            choice = ttk.Radiobutton(left, text=text, value=value, variable=self.search,
                                     command=self.search_changed)
            choice.pack(anchor="w")
        self.last_choice = choice
        self.area_button = ttk.Button(left, text="Draw area",
                                      command=lambda: self.pick("region"))

        ttk.Label(left, text="Actions").pack(anchor="w", pady=(6, 0))
        self.action_list = scrolled_list(left, 7)
        self.action_list.configure(selectmode="extended")  # Ctrl/Shift click
        self.action_list.bind("<<ListboxSelect>>", lambda _: self.draw_marks())
        self.action_list.bind("<Double-Button-1>", lambda _: self.edit_swipe())
        button_grid(left, (("Tap image", lambda: self.add_action({"type": "tap_match"})),
                           ("Tap point", lambda: self.pick("tap")),
                           ("Swipe", lambda: self.pick("swipe")),
                           ("Swipe arc", lambda: self.pick("arc")),
                           ("Wait", self.add_wait),
                           ("Rand. wait", self.add_random_wait),
                           ("Move up", lambda: self.move_action(-1)),
                           ("Move down", lambda: self.move_action(1)),
                           ("Copy", self.copy_action),
                           ("Remove", self.remove_action)), 3)

        right = ttk.Frame(body)
        body.add(right, weight=1)
        row = FlowRow(right)
        row.pack(fill="x", padx=(6, 0))
        row.add(ttk.Button(row, text="Capture screen", command=self.capture))
        self.start_button = row.add(ttk.Button(row, text="Start", width=10,
                                               command=self.toggle_run))
        self.minimize_var = tk.BooleanVar(value=settings.values["minimize_on_start"])
        row.add(ttk.Checkbutton(row, text="Hide on Start", variable=self.minimize_var,
                                command=self.minimize_toggled))
        row.add(ttk.Button(row, text="Zoom -", width=7, command=lambda: self.zoom_by(0.8)))
        row.add(ttk.Button(row, text="Zoom +", width=7, command=lambda: self.zoom_by(1.25)))
        row.add(ttk.Button(row, text="Fit", width=4, command=self.zoom_reset))
        self.zoom_label = row.add(ttk.Label(row, text="", width=5))
        self.status = row.add(ttk.Label(row, text="", width=22))
        # Screenshot above, log below, with a divider that can be dragged.
        self.split = tk.PanedWindow(right, orient="vertical", sashwidth=7,
                                    sashrelief="raised", borderwidth=0)
        self.split.pack(fill="both", expand=True, padx=(6, 0), pady=2)
        self.canvas = tk.Canvas(self.split, width=1, height=1, bg="#222", highlightthickness=0,
                                xscrollincrement=1, yscrollincrement=1)
        self.split.add(self.canvas, stretch="always", minsize=80)
        log = ttk.Frame(self.split)
        bar = ttk.Scrollbar(log, orient="vertical")
        bar.pack(side="right", fill="y")
        self.log_box = tk.Text(log, height=1, width=1, state="disabled",
                               yscrollcommand=bar.set)
        self.log_box.pack(side="left", fill="both", expand=True)
        bar.configure(command=self.log_box.yview)
        self.split.add(log, stretch="never", minsize=30, height=110)
        self.canvas.bind("<Configure>", lambda _: self.redraw())
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.canvas.bind("<Motion>", self.hover)
        # Ctrl+wheel zooms; wheel and Shift+wheel move; middle or right drag pans.
        for button, step in ((4, -1), (5, 1)):
            self.canvas.bind(f"<Control-Button-{button}>", lambda e, step=step:
                             self.zoom_by(1.25 if step < 0 else 0.8, (e.x, e.y)))
            self.canvas.bind(f"<Button-{button}>",
                             lambda e, step=step: self.pan(0, step * 60))
            self.canvas.bind(f"<Shift-Button-{button}>",
                             lambda e, step=step: self.pan(step * 60, 0))
        for button in (2, 3):
            self.canvas.bind(f"<ButtonPress-{button}>",
                             lambda e: self.canvas.scan_mark(e.x, e.y))
            self.canvas.bind(f"<B{button}-Motion>", self.pan_drag)
        self.bind("<Control-Key-0>", lambda _: self.zoom_reset())

    def log(self, text):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text + "\n")
        if int(self.log_box.index("end-1c").split(".")[0]) > 500:
            self.log_box.delete("1.0", "100.0")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def edit_defaults(self):
        if self.engine:
            self.log("Stop the run before changing settings.")
            return
        self.wait_window(SettingsDialog(self))
        self.minimize_var.set(settings.values["minimize_on_start"])

    def minimize_toggled(self):
        try:
            settings.save({"minimize_on_start": self.minimize_var.get()})
        except (OSError, ValueError) as error:
            self.log(f"Could not remember that: {error}")

    # ---- scenarios ----------------------------------------------------------
    def refresh_names(self):
        self.name_box["values"] = storage.names()

    def open(self, name):
        if self.engine:
            self.name_box.set(self.scenario.name)
            return
        try:
            self.scenario = storage.load(name)
        except (OSError, ValueError, TypeError, KeyError) as error:
            messagebox.showerror("Cannot open", str(error))
            return
        self.name_box.set(name)
        self.backend_var.set(self.scenario.backend)
        self.interval_var.set(self.scenario.interval)
        self.runs_var.set(self.scenario.max_runs)
        self.seconds_var.set(self.scenario.max_seconds)
        self.freeze_on.set(self.scenario.freeze_on)
        self.freeze_interval.set(self.scenario.freeze_interval)
        self.freeze_checks.set(self.scenario.freeze_checks)
        self.reset_backend()
        self.shown = None
        self.filter_var.set("")
        self.refresh_events(0)

    def new(self):
        if self.engine:
            return
        name = simpledialog.askstring("New scenario", "Name:", parent=self)
        if not name:
            return
        name = name.strip()
        try:
            if name in storage.names():
                raise ValueError("That name already exists")
            storage.save(storage.new_scenario(name))
        except (OSError, ValueError) as error:
            messagebox.showerror("Cannot create", str(error))
            return
        self.refresh_names()
        self.open(name)

    def rename(self):
        if self.engine or not self.scenario or not self.save():
            return
        old = self.scenario.name
        new = simpledialog.askstring("Rename scenario", "New name:", initialvalue=old,
                                     parent=self)
        if not new or new.strip() == old:
            return
        try:
            storage.rename(old, new.strip())
        except (OSError, ValueError) as error:
            messagebox.showerror("Cannot rename", str(error))
            return
        self.scenario.name = new.strip()
        self.refresh_names()
        self.name_box.set(self.scenario.name)

    def save(self):
        """Store the form into the scenario and write it. False on bad input."""
        if not self.scenario:
            messagebox.showinfo("No scenario", "Press New first.")
            return False
        try:
            self.store_event()
            self.scenario.backend = self.backend_var.get()
            self.scenario.interval = float(self.interval_var.get())
            self.scenario.max_runs = int(self.runs_var.get())
            self.scenario.max_seconds = float(self.seconds_var.get())
            self.scenario.freeze_on = self.freeze_on.get()
            self.scenario.freeze_interval = settings.parse(
                "freeze_interval", self.freeze_interval.get())
            self.scenario.freeze_checks = settings.parse(
                "freeze_checks", self.freeze_checks.get())
            storage.save(self.scenario)
        except (OSError, ValueError) as error:
            messagebox.showerror("Cannot save", str(error))
            return False
        return True

    def delete(self):
        if self.engine or not self.scenario:
            return
        if messagebox.askyesno("Delete", f"Delete '{self.scenario.name}' and its images?"):
            storage.delete(self.scenario.name)
            self.scenario, self.shown = None, None
            self.name_box.set("")
            self.refresh_names()
            self.refresh_events()

    def backend_changed(self):
        self.reset_backend()
        if self.scenario and self.scenario.events:
            self.log("Note: images and points differ between mouse and adb. "
                     "Snip and pick them again after switching.")

    def reset_backend(self):
        if self.backend:
            self.backend.close()
        self.backend = None
        self.screen = None
        self.match_box = None
        self.canvas.delete("all")

    def get_backend(self):
        if not self.backend:
            backend = backends.create(self.backend_var.get())
            backend.check()
            self.backend = backend
        return self.backend

    # ---- events and actions -------------------------------------------------
    def current(self):
        if self.scenario and self.shown is not None:
            return self.scenario.events[self.shown]
        return None

    def store_event(self):
        event = self.current()
        if event:
            cooldown = float(self.cooldown.get())
            event.name = self.event_name.get() or "event"
            event.enabled = self.enabled.get()
            event.condition = self.condition.get()
            # Leave finer values from older files alone unless the slider moved.
            if self.tolerance.get() != round((1 - event.threshold) * 100):
                event.threshold = round(1 - self.tolerance.get() / 100, 2)
            event.cooldown, event.cooldown_on = cooldown, self.cooldown_on.get()
            event.search = self.search.get()
            event.fuzz = self.fuzz.get()

    def name_typed(self):
        event = self.current()
        name = self.event_name.get() or "event"
        if not event or self.shown not in self.visible:
            return
        row = self.visible.index(self.shown)
        if name == self.event_list.get(row):
            return
        event.name = name
        top = self.event_list.yview()[0]
        self.event_list.delete(row)
        self.event_list.insert(row, name)
        self.event_list.selection_set(row)
        self.event_list.yview_moveto(top)

    def cooldown_toggled(self):
        self.cooldown_entry["state"] = "normal" if self.cooldown_on.get() else "disabled"

    def condition_changed(self):
        # A timer without a cooldown would fire continuously.
        if self.condition.get() == "timer":
            self.cooldown_on.set(True)
            self.cooldown_toggled()

    def show_area_button(self, wanted):
        if wanted:
            self.area_button.pack(fill="x", after=self.last_choice)
        else:
            self.area_button.pack_forget()

    def toggle_search(self):
        row = self.filter_var.row
        if row.winfo_manager():
            self.filter_var.set("")  # a hidden search must not keep filtering
            row.pack_forget()
        else:
            row.pack(fill="x", pady=2, before=self.event_list.master)
            self.filter_var.entry.focus_set()

    def search_changed(self):
        event = self.current()
        if not event:
            return
        event.search = self.search.get()
        self.show_area_button(event.search == "area")
        self.draw_marks()
        if event.search == "area" and not event.region:
            self.pick("region")
        elif event.search == "location" and event.image and not event.location:
            self.log("This image has no recorded spot. Press Test to find it, "
                     "or snip it again.")

    def fill_event_list(self):
        events = self.scenario.events if self.scenario else []
        self.visible = matching(events, self.filter_var.get())
        self.event_list.delete(0, "end")
        for index in self.visible:
            self.event_list.insert("end", events[index].name)
        # Keep a row selected: the current event if listed, else the nearest match.
        if self.visible and self.shown not in self.visible:
            self.shown = next((i for i in self.visible if i >= (self.shown or 0)),
                              self.visible[-1])
        self.selected &= set(self.visible)  # never act on hidden events
        if self.shown in self.visible:
            self.selected.add(self.shown)
            self.event_list.see(self.visible.index(self.shown))
        for row, index in enumerate(self.visible):
            if index in self.selected:
                self.event_list.selection_set(row)

    def refresh_events(self, select=None):
        events = self.scenario.events if self.scenario else []
        self.shown = min(select or 0, len(events) - 1) if events else None
        self.match_box = None
        self.selected = set()
        self.fill_event_list()
        self.show_event()

    def filter_changed(self):
        try:
            self.store_event()
        except ValueError:
            pass  # a half-typed cooldown keeps its old value
        before = self.shown
        self.fill_event_list()
        if self.shown != before:
            self.match_box = None
            self.show_event()

    def select_event(self):
        # Change the form only: rebuilding the list would lose the scroll position.
        chosen = {self.visible[row] for row in self.event_list.curselection()}
        added, self.selected = chosen - self.selected, chosen
        if not chosen:  # Ctrl-click removed the last one; keep the current event
            if self.shown in self.visible:
                self.selected = {self.shown}
                self.event_list.selection_set(self.visible.index(self.shown))
            return
        # The form follows the newest pick.
        if added:
            target = max(added, key=lambda i: abs(i - (self.shown or 0)))
        elif self.shown in chosen:
            return
        else:
            target = min(chosen)
        if target == self.shown:
            return
        try:
            self.store_event()
        except ValueError:
            self.log("Cooldown must be a number; kept the old values.")
        self.shown = target
        self.match_box = None
        self.mode, self.drag_start = None, None
        self.status["text"] = ""
        self.show_event()

    def show_event(self):
        event = self.current()
        self.event_name.set(event.name if event else "")
        self.enabled.set(event.enabled if event else False)
        self.condition.set(event.condition if event else "")
        self.tolerance.set(round((1 - event.threshold) * 100) if event else 4)
        self.cooldown_on.set(event.cooldown_on if event else False)
        self.cooldown.set(event.cooldown if event else "")
        self.cooldown_toggled()
        self.search.set(event.search if event else "")
        self.fuzz.set(event.fuzz if event else 0)
        self.show_area_button(bool(event) and event.search == "area")
        self.image_info["text"] = f"Image: {event.image or 'none'}" if event else ""
        self.show_preview(event)
        self.action_list.delete(0, "end")
        for number, action in enumerate(event.actions if event else [], 1):
            self.action_list.insert("end", f"{number}. {describe(action)}")
        self.draw_marks()

    def add_event(self):
        if self.engine or not self.save():
            return
        self.filter_var.set("")
        number = len(self.scenario.events) + 1
        self.scenario.events.append(storage.new_event(f"event {number}"))
        self.refresh_events(number - 1)
        self.save()

    def import_events(self):
        if self.engine or not self.save():
            return
        others = [name for name in storage.names() if name != self.scenario.name]
        if not others:
            self.log("There are no other scenarios to import from.")
            return
        chosen = ImportDialog(self, others).result
        if not chosen:
            return
        source, indexes = chosen
        self.filter_var.set("")
        first = len(self.scenario.events)
        try:
            count = storage.copy_events(source, indexes, self.scenario)
        except OSError as error:
            messagebox.showerror("Cannot import", str(error))
            return
        self.refresh_events(first)
        self.save()
        self.log(f"Imported {count} event(s) from {source.name} at the end of the list.")
        if source.backend != self.scenario.backend:
            self.log(f"Note: they were made for {source.backend} input; snip images and "
                     f"pick points again for {self.scenario.backend}.")

    def copy_events(self):
        """Duplicate the selected events, placing the copies below them."""
        if self.engine or not self.selected or not self.save():
            return
        events = self.scenario.events
        chosen = sorted(self.selected)
        copies = [copy.deepcopy(events[i]) for i in chosen]
        for event in copies:
            event.name += " copy"
        first = chosen[-1] + 1
        events[first:first] = copies
        self.refresh_events(first)
        # Leave all the copies selected, ready to be moved together.
        self.selected = set(range(first, first + len(copies))) & set(self.visible)
        self.fill_event_list()
        self.save()

    def remove_event(self):
        if self.engine or not self.current() or not self.selected:
            return
        chosen = sorted(self.selected)
        what = (f"the event '{self.scenario.events[chosen[0]].name}'" if len(chosen) == 1
                else f"these {len(chosen)} events")
        if not messagebox.askyesno("Remove", f"Remove {what}?"):
            return
        for index in reversed(chosen):
            del self.scenario.events[index]
        self.refresh_events(chosen[0])
        self.save()

    def move_event(self, offset):
        """Shift every selected event one row. While searching, hidden events
        stay put. Nothing moves if any of them is already at the edge."""
        if self.engine or not self.selected or not self.save():
            return
        rows = sorted((self.visible.index(i) for i in self.selected), reverse=offset > 0)
        if not all(0 <= row + offset < len(self.visible) for row in rows):
            return
        events = self.scenario.events
        shown_row = self.visible.index(self.shown)
        for row in rows:  # leading one first, so they do not overtake each other
            here, there = self.visible[row], self.visible[row + offset]
            events[here], events[there] = events[there], events[here]
        self.selected = {self.visible[row + offset] for row in rows}
        self.shown = self.visible[shown_row + offset]
        self.match_box = None
        top = self.event_list.yview()[0]
        self.fill_event_list()
        self.event_list.yview_moveto(top)
        # Keep the leading edge of the selection in view.
        self.event_list.see(rows[0] + offset)
        self.show_event()
        self.save()

    def add_action(self, action):
        if self.current() and self.save():
            self.current().actions.append(action)
            self.show_event()
            self.action_list.see("end")
            self.save()

    def add_wait(self):
        seconds = simpledialog.askfloat("Wait", "Seconds:", minvalue=0, parent=self,
                                        initialvalue=settings.values["wait_seconds"])
        if seconds is not None:
            self.add_action({"type": "wait", "seconds": seconds})

    def add_random_wait(self):
        if not self.current():
            return
        bounds = RangeDialog(self, "Random wait").result
        if bounds:
            self.add_action({"type": "wait_random", "min": bounds[0], "max": bounds[1]})

    def ask_swipe_ms(self, current):
        """Duration in milliseconds, or None if cancelled."""
        return simpledialog.askinteger(
            "Swipe time", "How long should this swipe take, in milliseconds?",
            initialvalue=current, minvalue=20, maxvalue=60000, parent=self)

    def edit_swipe(self):
        """Double-click on a swipe: change its time and arc."""
        chosen = self.action_list.curselection()
        event = self.current()
        if self.engine or not event or len(chosen) != 1:
            return
        index = chosen[0]
        action = event.actions[index]
        if action["type"] != "swipe":
            return
        ends = (action["x1"], action["y1"], action["x2"], action["y2"])
        preview = (lambda arc: self.preview_swipe(ends, arc)) if self.screen is not None \
            else (lambda arc: None)
        result = SwipeDialog(self, action["ms"], action.get("arc", 0), preview).result
        self.canvas.delete("mark")
        if result and self.save():
            action["ms"], action["arc"] = result
            self.show_actions([index])
            self.save()

    def show_actions(self, selected):
        """Refresh the action list and highlight the given rows."""
        self.show_event()
        for index in selected:
            self.action_list.selection_set(index)
        if selected:
            self.action_list.see(selected[0])
        self.draw_marks()

    def copy_action(self):
        """Duplicate the selected actions, placing the copies below them."""
        chosen = list(self.action_list.curselection())
        event = self.current()
        if self.engine or not event or not chosen or not self.save():
            return
        first = chosen[-1] + 1
        event.actions[first:first] = [dict(event.actions[i]) for i in chosen]
        self.show_actions(list(range(first, first + len(chosen))))
        self.save()

    def move_action(self, offset):
        """Shift every selected action one place, unless one is at the edge."""
        chosen = sorted(self.action_list.curselection(), reverse=offset > 0)
        event = self.current()
        if self.engine or not event or not chosen:
            return
        if not all(0 <= i + offset < len(event.actions) for i in chosen) or not self.save():
            return
        actions = event.actions
        for i in chosen:  # leading one first, so they do not overtake each other
            actions[i], actions[i + offset] = actions[i + offset], actions[i]
        self.show_actions(sorted(i + offset for i in chosen))
        self.save()

    def remove_action(self):
        chosen = self.action_list.curselection()
        if self.current() and chosen and not self.engine and self.save():
            for index in sorted(chosen, reverse=True):
                del self.current().actions[index]
            self.show_event()
            self.action_list.see(max(chosen[0] - 1, 0))
            self.save()

    # ---- screenshot view ----------------------------------------------------
    def grab(self, done):
        """Capture the screen, hiding the window first in mouse mode so we are not in it."""
        hide = self.backend_var.get() == "mouse"

        def shoot():
            try:
                image = self.get_backend().screenshot()
            except backends.BackendError as error:
                if hide:
                    self.deiconify()
                messagebox.showerror("Cannot capture", str(error))
                return
            if hide:
                self.deiconify()
            done(image)

        if hide:
            self.withdraw()
        self.after(settings.values["capture_delay_ms"] if hide else 10, shoot)

    def capture(self):
        if not self.engine:
            self.grab(self.show_screen)

    def show_screen(self, image):
        self.screen = image
        self.match_box = None
        self.redraw()

    def redraw(self):
        """Fit the last screenshot to the canvas, times the zoom."""
        self.canvas.delete("all")
        if self.screen is None:
            self.zoom_label["text"] = ""
            return
        height, width = self.screen.shape[:2]
        fit = self.fit_scale()
        self.scale = min(fit * self.zoom, max(MAX_SCALE, fit))
        self.zoom = self.scale / fit
        self.canvas.configure(scrollregion=(0, 0, int(width * self.scale),
                                            int(height * self.scale)))
        self.zoom_label["text"] = f"{self.scale * 100:.0f}%"
        self.draw_view()

    def fit_scale(self):
        height, width = self.screen.shape[:2]
        room_w, room_h = self.canvas.winfo_width(), self.canvas.winfo_height()
        return max(min(room_w / width, room_h / height, 1.0), 0.05)

    def draw_view(self):
        """Render only the part in view, so deep zooms stay light on memory."""
        self.canvas.delete("image")
        if self.screen is None:
            return
        height, width = self.screen.shape[:2]
        k = self.scale
        x, y = self.canvas.canvasx(0), self.canvas.canvasy(0)
        left, top = max(int(x / k), 0), max(int(y / k), 0)
        right = min(int((x + self.canvas.winfo_width()) / k) + 2, width)
        bottom = min(int((y + self.canvas.winfo_height()) / k) + 2, height)
        if right <= left or bottom <= top:
            return
        part = Image.fromarray(self.screen[top:bottom, left:right])
        size = (max(round((right - left) * k), 1), max(round((bottom - top) * k), 1))
        # Past actual size, keep pixels sharp for precise snipping.
        part = part.resize(size, Image.NEAREST) if k > 1 else part.resize(size)
        self.photo = ImageTk.PhotoImage(part)
        self.canvas.create_image(left * k, top * k, image=self.photo, anchor="nw",
                                 tags="image")
        self.canvas.tag_lower("image")
        self.draw_marks()

    def zoom_by(self, factor, at=None):
        """Zoom, keeping the screen point under `at` (else the middle) still."""
        if self.screen is None:
            return "break"
        ex, ey = at or (self.canvas.winfo_width() / 2, self.canvas.winfo_height() / 2)
        old = self.scale
        x, y = self.canvas.canvasx(ex) / old, self.canvas.canvasy(ey) / old
        fit = self.fit_scale()
        self.zoom = min(max(self.zoom * factor, 1.0), max(MAX_SCALE / fit, 1.0))
        self.redraw()
        height, width = self.screen.shape[:2]
        self.canvas.xview_moveto(max(x * self.scale - ex, 0) / (width * self.scale))
        self.canvas.yview_moveto(max(y * self.scale - ey, 0) / (height * self.scale))
        self.draw_view()
        return "break"

    def zoom_reset(self):
        self.zoom = 1.0
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)
        self.redraw()

    def pan(self, dx, dy):
        self.canvas.xview_scroll(dx, "units")
        self.canvas.yview_scroll(dy, "units")
        self.draw_view()

    def pan_drag(self, event):
        self.canvas.scan_dragto(event.x, event.y, gain=1)
        self.draw_view()

    def draw_marks(self):
        """Show where the selected event looks and where its actions land."""
        self.canvas.delete("overlay")
        event = self.current()
        if self.screen is None or not event:
            return
        k = self.scale

        def rect(x, y, w, h, **options):
            self.canvas.create_rectangle(x * k, y * k, (x + w) * k, (y + h) * k,
                                         tags="overlay", width=2, **options)

        def label(x, y, text, colour):
            item = self.canvas.create_text(x, y, text=text, fill="white", anchor="sw",
                                           tags="overlay")
            back = self.canvas.create_rectangle(self.canvas.bbox(item), fill=colour,
                                                outline=colour, tags="overlay")
            self.canvas.tag_lower(back, item)

        def handle(x, y, colour):
            self.canvas.create_rectangle(x * k - 4, y * k - 4, x * k + 4, y * k + 4,
                                         fill="white", outline=colour, tags="overlay")

        for name, box in self.boxes(event):
            colour = "yellow" if name == "location" else "deepskyblue"
            rect(*box, outline=colour, dash=(4, 2))
            x, y, w, h = box
            for corner in ((x, y), (x + w, y), (x, y + h), (x + w, y + h)):
                handle(*corner, colour)
        if self.match_box:
            x, y, w, h, colour = self.match_box
            rect(x, y, w, h, outline=colour)

        chosen = self.action_list.curselection()
        for index, action in enumerate(event.actions):
            if action["type"] != "swipe":
                continue
            selected = index in chosen
            ends = (action["x1"], action["y1"], action["x2"], action["y2"])
            self.draw_swipe(ends, action.get("arc", 0), "overlay",
                            width=5 if selected else 3, fill="white" if selected else "magenta")
            for point in (ends[:2], ends[2:], canvas_edit.middle(ends, action.get("arc", 0))):
                handle(*point, "magenta")
            label(action["x1"] * k + 7, action["y1"] * k - 7, f"{index + 1} swipe", "magenta")
        taps, unknown = self.tap_points(event)
        points = {}
        for index, key in taps.items():
            points.setdefault(key, []).append((index + 1, index in chosen))

        # Several actions on one spot share a marker.
        for (x, y, colour), hits in points.items():
            selected = any(s for _, s in hits)
            r = 11 if selected else 8
            self.canvas.create_oval(x * k - r, y * k - r, x * k + r, y * k + r, tags="overlay",
                                    outline="white" if selected else colour, width=3)
            self.canvas.create_oval(x * k - 2, y * k - 2, x * k + 2, y * k + 2, tags="overlay",
                                    fill=colour, outline=colour)
            spread = self.fuzz.get() * k
            if spread:  # where fuzzy taps can land
                self.canvas.create_oval(x * k - spread, y * k - spread, x * k + spread,
                                        y * k + spread, outline=colour, dash=(2, 3),
                                        tags="overlay")
            numbers = ",".join(str(n) for n, _ in hits[:4]) + ("..." if len(hits) > 4 else "")
            kind = "tap image" if colour == "darkorange" else "tap"
            label(x * k + r, y * k - r, f"{numbers} {kind}", colour)
        if unknown:
            label(self.canvas.canvasx(6), self.canvas.canvasy(22), "Press Test to see where 'tap image' lands", "darkorange")

    def boxes(self, event):
        """The draggable boxes: where the image was snipped, and the search area."""
        found = []
        if event.condition != "timer":
            if event.location:
                found.append(("location", event.location))
            if event.search == "area" and event.region:
                found.append(("region", event.region))
        return found

    def image_centre(self, event):
        """Where 'tap image' is expected to find the image, or None."""
        if self.match_box:
            x, y, w, h, colour = self.match_box
            return (x + w // 2, y + h // 2) if colour == "lime" else None
        if event.location:
            x, y, w, h = event.location
            return x + w // 2, y + h // 2
        return None

    def tap_points(self, event):
        """{action index: (x, y, colour)}, and whether a 'tap image' is unplaced."""
        points, unknown = {}, False
        centre = self.image_centre(event)
        for index, action in enumerate(event.actions):
            if action["type"] == "tap":
                points[index] = (action["x"], action["y"], "red")
            elif action["type"] == "tap_match" and event.condition == "present":
                if centre:
                    points[index] = (centre[0] + action.get("dx", 0),
                                     centre[1] + action.get("dy", 0), "darkorange")
                else:
                    unknown = True
        return points, unknown

    # ---- dragging things on the screenshot ----------------------------------
    def hit(self, p):
        """What is under screen point p: (kind, action index or box name, part)."""
        event = self.current()
        if self.screen is None or not event:
            return None
        tol = 9 / self.scale
        chosen = self.action_list.curselection()
        taps, _ = self.tap_points(event)
        # Actions sit on top of boxes, and selected ones on top of the rest.
        for index in sorted(range(len(event.actions)), key=lambda i: i not in chosen):
            action = event.actions[index]
            if index in taps and abs(p[0] - taps[index][0]) <= tol \
                    and abs(p[1] - taps[index][1]) <= tol:
                return "tap", index, "move"
            if action["type"] == "swipe":
                ends = (action["x1"], action["y1"], action["x2"], action["y2"])
                part = canvas_edit.swipe_part(ends, action.get("arc", 0), p, tol)
                if part:
                    return "swipe", index, part
        under = []
        for name, box in self.boxes(event):
            part = canvas_edit.box_part(box, p, tol)
            if part:  # an edge beats an inside; then the smaller box
                under.append((part == "move", box[2] * box[3], name, part))
        if under:
            _, _, name, part = min(under)
            return "box", name, part
        return None

    def hover(self, event):
        found = None
        if not (self.mode or self.edit or self.engine):
            found = self.hit(self.screen_point(event)) if self.screen is not None else None
        cursor = ""
        if found:
            part = found[2]
            cursor = {"move": "fleur", "start": "crosshair", "end": "crosshair",
                      "arc": "exchange", "n": "sb_v_double_arrow", "s": "sb_v_double_arrow",
                      "e": "sb_h_double_arrow", "w": "sb_h_double_arrow",
                      "nw": "top_left_corner", "ne": "top_right_corner",
                      "sw": "bottom_left_corner", "se": "bottom_right_corner"}[part]
        if str(self.canvas["cursor"]) != cursor:
            self.canvas["cursor"] = cursor

    def begin_edit(self, event):
        point = self.screen_point(event)
        found = self.hit(point)
        if not found or not self.save():
            return
        kind, key, part = found
        current = self.current()
        if kind == "box":
            original = list(getattr(current, key))
        else:
            original = dict(current.actions[key])
            self.action_list.selection_clear(0, "end")
            self.action_list.selection_set(key)
            self.action_list.see(key)
        self.edit = {"kind": kind, "key": key, "part": part, "start": point,
                     "from": (event.x, event.y), "original": original, "moved": False,
                     "match_box": self.match_box, "event": current}
        self.draw_marks()

    def drag_edit(self, event):
        edit = self.edit
        if not edit["moved"]:  # a plain click must not nudge anything
            if abs(event.x - edit["from"][0]) < 3 and abs(event.y - edit["from"][1]) < 3:
                return
            edit["moved"] = True
        point = self.screen_point(event)
        dx, dy = point[0] - edit["start"][0], point[1] - edit["start"][1]
        height, width = self.screen.shape[:2]
        current, key, original = edit["event"], edit["key"], edit["original"]
        if edit["kind"] == "box":
            if key == "location":
                self.match_box = None  # a test result for the old spot
            setattr(current, key,
                    canvas_edit.drag_box(original, edit["part"], dx, dy, width, height))
        elif edit["kind"] == "swipe":
            ends = (original["x1"], original["y1"], original["x2"], original["y2"])
            ends, arc = canvas_edit.drag_swipe(ends, original.get("arc", 0), edit["part"],
                                               edit["start"], point, width, height)
            action = current.actions[key]
            action.update(zip(("x1", "y1", "x2", "y2"), ends))
            action.pop("arc", None)
            if arc:
                action["arc"] = arc
        else:
            action = current.actions[key]
            x = min(max(dx, -width), width)
            y = min(max(dy, -height), height)
            if action["type"] == "tap":
                action["x"] = min(max(original["x"] + x, 0), width - 1)
                action["y"] = min(max(original["y"] + y, 0), height - 1)
            else:  # 'tap image' keeps its distance from wherever the image is
                action["dx"] = original.get("dx", 0) + x
                action["dy"] = original.get("dy", 0) + y
        self.draw_marks()

    def end_edit(self):
        edit, self.edit = self.edit, None
        if not edit["moved"]:
            return
        if edit["kind"] == "box":
            if edit["key"] == "location" and not self.resnip(edit):
                edit["event"].location = edit["original"]
                self.match_box = edit["match_box"]
            self.show_event()
        else:
            self.show_actions([edit["key"]])
        self.save()

    def resnip(self, edit):
        """The image box moved: take the image from the screenshot again."""
        event = edit["event"]
        if event.location == edit["original"]:
            return True
        if event.image and not self.shows_image(event, edit["original"]):
            if not messagebox.askyesno(
                    "Replace image",
                    "The screenshot does not show the saved image where the box was.\n"
                    "Replace the saved image with what is in the box now?", parent=self):
                return False
        x, y, w, h = event.location
        try:
            event.image = storage.save_image(self.scenario.name,
                                             self.screen[y:y + h, x:x + w].copy())
        except OSError as error:
            self.log(f"Could not save the image: {error}")
            return False
        return True

    def shows_image(self, event, box):
        """Does the screenshot still show the event's image inside `box`?"""
        try:
            template = gray(storage.load_images(self.scenario)[event.image])
        except OSError:
            return False
        margin = settings.values["margin"]
        x, y, w, h = box
        area = [max(x - margin, 0), max(y - margin, 0), w + 2 * margin, h + 2 * margin]
        score, point = find(gray(self.screen), template, area)
        return point is not None and score >= event.threshold

    def draw_swipe(self, ends, arc, tag, **options):
        path = swipe_path(*ends, arc, 24)
        self.canvas.create_line(*(v * self.scale for point in path for v in point),
                                arrow="last", tags=tag, **options)

    def preview_swipe(self, ends, arc):
        self.canvas.delete("mark")
        self.draw_swipe(ends, arc, "mark", width=3, fill="red")

    def show_preview(self, event):
        """Thumbnail of the selected event's saved image."""
        self.preview_photo = None
        text = ""
        if event and event.image:
            try:
                path = storage.folder(self.scenario.name) / event.image
                with Image.open(path) as saved:
                    image = saved.convert("RGB")
                width, height = image.size
                # Shrink large snippets; enlarge tiny ones so they can be seen.
                scale = min(PREVIEW_W / width, PREVIEW_H / height, 4)
                image = image.resize((max(int(width * scale), 1), max(int(height * scale), 1)))
                self.preview_photo = ImageTk.PhotoImage(image)
            except OSError:
                text = "Image file is missing"
        elif event:
            text = "No image yet"
        self.preview.configure(image=self.preview_photo or "", text=text)

    def pick(self, mode):
        if self.engine or not self.current():
            return
        if self.screen is None:
            self.log("Press 'Capture screen' first.")
            return
        self.mode = mode
        hint = "Click the point" if mode == "tap" else "Drag on the screenshot"
        self.status["text"] = hint

    def screen_point(self, event):
        height, width = self.screen.shape[:2]
        x = min(max(round(self.canvas.canvasx(event.x) / self.scale), 0), width - 1)
        y = min(max(round(self.canvas.canvasy(event.y) / self.scale), 0), height - 1)
        return x, y

    def press(self, event):
        if self.screen is None or self.engine:
            return
        if self.mode:
            self.drag_start = self.screen_point(event)
        else:
            self.begin_edit(event)

    def drag(self, event):
        if self.edit:
            self.drag_edit(event)
            return
        if not self.drag_start or self.mode == "tap":
            return
        x, y = (v * self.scale for v in self.drag_start)
        self.canvas.delete("mark")
        line = self.mode in ("swipe", "arc")
        draw = self.canvas.create_line if line else self.canvas.create_rectangle
        option = {"fill": "red"} if line else {"outline": "red"}
        draw(x, y, self.canvas.canvasx(event.x), self.canvas.canvasy(event.y),
             width=2, tags="mark", **option)

    def release(self, event):
        if self.edit:
            self.end_edit()
            return
        if not self.drag_start:
            return
        mode, (x1, y1) = self.mode, self.drag_start
        x2, y2 = self.screen_point(event)
        self.mode, self.drag_start = None, None
        self.status["text"] = ""
        if mode == "tap":
            self.add_action({"type": "tap", "x": x1, "y": y1})
        elif mode in ("swipe", "arc"):
            ends = (x1, y1, x2, y2)
            if mode == "swipe":
                ms = self.ask_swipe_ms(settings.values["swipe_ms"])
                chosen = (ms, 0) if ms else None
            else:
                chosen = SwipeDialog(self, settings.values["swipe_ms"],
                                     settings.values["swipe_arc"],
                                     lambda arc: self.preview_swipe(ends, arc)).result
            self.canvas.delete("mark")
            if chosen:
                action = {"type": "swipe", "x1": x1, "y1": y1, "x2": x2, "y2": y2,
                          "ms": chosen[0]}
                if chosen[1]:
                    action["arc"] = chosen[1]
                self.add_action(action)
        else:
            left, top = min(x1, x2), min(y1, y2)
            width, height = abs(x2 - x1), abs(y2 - y1)
            if width < 5 or height < 5 or not self.save():
                return
            if mode == "snip":
                crop = self.screen[top:top + height, left:left + width].copy()
                self.current().image = storage.save_image(self.scenario.name, crop)
                self.current().location = [left, top, width, height]
                self.match_box = None
            else:
                self.current().region = [left, top, width, height]
            self.show_event()
            self.save()

    def test_match(self):
        if self.engine or not self.current() or not self.save():
            return
        event = self.current()
        if not event.image:
            self.log("Snip an image first.")
            return

        def check(image):
            self.show_screen(image)
            template = gray(storage.load_images(self.scenario)[event.image])
            unrecorded = event.search == "location" and not event.location
            score, point = find(gray(image), template, search_area(event))
            if point is None:
                self.log("The image is larger than the search area.")
                return
            found = score >= event.threshold
            self.log(f"Best match is {(1 - score) * 100:.1f}% off (allowed "
                     f"{(1 - event.threshold) * 100:.0f}%): {'found' if found else 'not found'}")
            h, w = template.shape
            spot = [point[0] - w // 2, point[1] - h // 2, w, h]
            if unrecorded and found:
                event.location = spot
                self.save()
                self.log("Recorded this as the image's spot.")
            self.match_box = (*spot, "lime" if found else "orange")
            self.draw_marks()

        self.grab(check)

    # ---- running ------------------------------------------------------------
    def start(self):
        if self.engine or not self.save():
            return
        mouse = self.scenario.backend == "mouse"
        # These read or click the desktop, where our window could be in the way.
        uses_desktop = mouse or settings.values["capture"] == "window"
        hide = uses_desktop and self.minimize_var.get()
        try:
            backend = self.get_backend()
            engine = Engine(backend, self.scenario, storage.load_images(self.scenario),
                            log=self.messages.put)
            if self.scenario.freeze_on:
                self.freeze = FreezeWatch(self.scenario.freeze_interval,
                                          self.scenario.freeze_checks,
                                          engine.stop_event, log=self.messages.put)
            if uses_desktop:  # Esc must work while Waydroid has the focus
                self.watcher = EscWatcher(engine.stop)
        except (backends.BackendError, ValueError, OSError, ImportError) as error:
            messagebox.showerror("Cannot start", str(error))
            return
        self.engine = engine
        watch = self.freeze
        self.edit = None
        self.canvas["cursor"] = ""
        self.start_button["text"] = "Stop (Esc)"
        self.status["text"] = "Running"
        self.hidden = hide
        if hide:
            self.withdraw()
        elif uses_desktop:
            self.log("Keep this window from covering Waydroid.")

        def work():
            if hide:
                engine.stop_event.wait(settings.values["start_delay_ms"] / 1000)  # let the window get out of the way
            try:
                warning = backend.prepare()
                if warning:
                    self.messages.put(warning)
                if watch:
                    watch.start()
                engine.run()
            except Exception as error:  # report anything, never die silently
                self.messages.put(f"Error: {error}")
            finally:
                if watch:
                    watch.stop()
                backend.finish()
            self.messages.put(None)

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def toggle_run(self):
        if not self.engine:
            self.start()
            return
        self.start_button.configure(text="Stopping...", state="disabled")
        self.stop()

    def stop(self):
        if self.engine:
            self.engine.stop()

    def poll(self):
        while not self.messages.empty():
            message = self.messages.get()
            if message is None:
                self.finished()
            else:
                self.log(message)
        if self.freeze:
            self.show_freeze()
        self.after(100, self.poll)

    def show_freeze(self):
        """The time the two settings add up to and, in a run, how far along it is."""
        try:
            interval = float(self.freeze_interval.get())
            total = duration(interval * int(self.freeze_checks.get()))
        except (ValueError, OverflowError):
            self.freeze_label["text"] = ""
            return
        if self.freeze:
            still = duration(self.freeze.unchanged * self.freeze.interval)
            self.freeze_label["text"] = f"Unchanged {still} of {total}"
        else:
            self.freeze_label["text"] = f"= restart after {total}"

    def finished(self):
        if self.watcher:
            self.watcher.close()
            self.watcher = None
        if self.hidden:
            self.deiconify()
            self.hidden = False
        self.engine = None
        self.freeze = None
        self.show_freeze()
        self.start_button.configure(text="Start", state="normal")
        self.status["text"] = ""

    def close(self):
        if self.engine:
            self.engine.stop()
            self.worker.join(timeout=5)
        if self.backend:
            self.backend.close()
        self.destroy()


if __name__ == "__main__":
    app = App()
    app.bind("<Escape>", lambda _: app.stop())
    app.mainloop()
