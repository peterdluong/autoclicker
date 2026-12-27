"""The window behind Settings > Defaults."""
import tkinter as tk
from tkinter import messagebox, ttk

import settings


class SettingsDialog(tk.Toplevel):
    def __init__(self, master):
        super().__init__(master)
        self.title("Defaults")
        self.resizable(False, False)
        self.transient(master)
        self.vars = {}
        tabs = ttk.Notebook(self)
        tabs.pack(fill="both", expand=True, padx=8, pady=8)
        for title, fields in settings.TABS.items():
            page = ttk.Frame(tabs, padding=8)
            tabs.add(page, text=title)
            for row, (key, label, original, allowed) in enumerate(fields):
                ttk.Label(page, text=label).grid(row=row, column=0, sticky="w", pady=2)
                if isinstance(original, bool):
                    var = tk.BooleanVar(self)
                    widget = ttk.Checkbutton(page, variable=var)
                else:
                    var = tk.StringVar(self)
                    if isinstance(allowed, list):
                        widget = ttk.Combobox(page, textvariable=var, values=allowed,
                                              state="readonly", width=10)
                    else:
                        widget = ttk.Entry(page, textvariable=var, width=12)
                widget.grid(row=row, column=1, sticky="w", padx=(10, 0))
                self.vars[key] = var
        ttk.Label(self, wraplength=360, text="New events, scenarios, swipes and waits "
                  "use these values; existing ones are not changed. Tap hold and Advanced "
                  "apply to everything.").pack(padx=8, anchor="w")
        row = ttk.Frame(self, padding=8)
        row.pack(fill="x")
        ttk.Button(row, text="Restore originals",
                   command=lambda: self.fill(settings.ORIGINAL)).pack(side="left")
        ttk.Button(row, text="Save", command=self.apply).pack(side="right")
        ttk.Button(row, text="Cancel", command=self.destroy).pack(side="right", padx=4)
        self.fill(settings.values)
        self.bind("<Escape>", lambda _: self.destroy())
        self.wait_visibility()
        self.grab_set()

    def fill(self, source):
        for key, var in self.vars.items():
            var.set(source[key])

    def apply(self):
        try:
            settings.save({key: var.get() for key, var in self.vars.items()})
        except (OSError, ValueError) as error:
            messagebox.showerror("Not saved", str(error), parent=self)
            return
        self.destroy()
