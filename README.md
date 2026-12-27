# Autoclicker for Waydroid

Klick'r-style automation: when a snipped image appears (or disappears), or on a
timer, it taps, swipes or waits.

## Setup

    sudo apt install python3-opencv python3-pil.imagetk python3-evdev

For the **mouse** method, allow the `input` group to create a virtual pointer:

    echo 'KERNEL=="uinput", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"' | sudo tee /etc/udev/rules.d/99-uinput.rules
    sudo modprobe uinput
    sudo udevadm control --reload && sudo udevadm trigger /dev/uinput

This lets any program running as you inject mouse and keyboard input. Delete the
rule file to undo it.

For the **adb** method: start Waydroid, enable Developer options > USB debugging
in Android, and accept the prompt that appears on first connect.

## Use

    python3 app.py

1. **New**, choose the input method, **Add** an event.
2. **Capture screen**, then **Snip image** and drag around the target.
3. Choose **Image search**: **At position** (default, fastest),
   **Within bounds**, or **Within screen**. **Tolerance** is how different a
   match may be: 0% is exact, 4% is the default.
4. Add actions (**Tap image**, **Tap point**, **Swipe**, **Wait**). They are
   numbered and marked on the screenshot. Each swipe has its own duration: you are
   asked when you draw it. **Swipe arc** also sets a curve. Double-click a swipe to
   change its time or arc. Ctrl/Shift-click selects several actions. **Rand. wait** pauses a random time
   between two bounds. **Tap fuzz** makes this event's taps land at random within
   that many pixels (shown as a dotted circle). **Cooldown** is off unless ticked.
Ctrl-click or Shift-click selects several events; **Up**, **Down** and **Remove**
act on all of them.

**Copy** duplicates the selected events or action. The magnifier icon shows a
search field that filters the event list by name. **Rename** renames the scenario.
**Move up** / **Move down** under Actions reorder them.

**Import...** under the event list copies events, with their images, from another
scenario.

5. **Test** shows the match score. **Start** runs it.

Untick **Hide on Start** to keep the window open during a run; then keep it
from covering Waydroid.

**Stop:** Esc on the keyboard (works from anywhere in mouse mode), or the Stop
button. In adb mode Esc only works while this window has focus.

In adb mode, **fast taps** keep Android's `monkey` tool running to inject
touches. Apps can tell a monkey is running; turn it off in **Settings >
Defaults > Advanced** if one misbehaves.

**Screen capture while running** (adb, same tab) has three choices:

- `window` (default): reads the Waydroid window from the Linux desktop. Keep it
  fully visible, uncovered and unmoved during a run. Esc stops the run.
- `screenshot`: Android takes each picture. About 200 ms each, window not needed.
- `video`: a live recording (needs `ffmpeg`). Fast, but Android encodes it on the
  CPU.

`python3 bench.py adb` compares their speed and CPU load.

Images and coordinates from one input method do not carry over to the other.
Mouse mode needs Waydroid visible and assumes a single monitor.

## Defaults

**Settings > Defaults** changes the values the program assumes: what new events,
scenarios and actions start with, plus delays and the adb port. They are saved in
`settings.json`.

## Speed and tests

    python3 bench.py            # capture and match timings
    python3 -m unittest discover -s tests

## Screenshot view

- **Zoom:** Ctrl + mouse wheel over the screenshot (zooms at the pointer), or **Zoom +** / **Zoom -**.
- **Reset:** **Fit** or Ctrl+0.
- **Move around when zoomed:** wheel (up/down), Shift + wheel (sideways), or drag with the middle or right button.
- **Log height:** drag the divider between the screenshot and the log.


## Freeze detection

Tick **Freeze detection** (saved with the scenario, off by default). Every **Detect frequency** seconds Android's
screen is compared with the last one; after **Detect count** unchanged compares in a row, every app in
Android's recent apps is force-stopped and the Home screen is shown. Add an event that taps the
game's icon so the run carries on. The status bar is ignored. A screen that is frozen but still has
an animation running is not detected, and a healthy screen where nothing moves is.
\n

## Adjusting on the screenshot

Press **Capture screen**, pick an event, then drag:

- **Yellow box** (the saved image): move it, or pull an edge or corner. The image is re-snipped from
  the screenshot; you are asked first if the screenshot no longer shows the old image there.
- **Blue box** (search area): move or resize.
- **Tap marker:** move it. Moving a "tap image" marker sets an offset from the image's centre.
- **Swipe:** drag either end, the middle handle to bend it (back to the line to straighten), or
  the line itself to move the whole swipe.

## Git: moving and tracking

The scenarios (`scenarios/`) and your defaults (`settings.json`) are part of the repository.

    git add -A && git commit -m "Update profiles"    # record changes
    git log --oneline                                 # history

On another machine, clone the repository and run `./setup.sh`. adb-mode scenarios need the same
Android screen size; mouse-mode ones need the same desktop layout.

