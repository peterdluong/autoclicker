#!/usr/bin/env python3
"""Time capture, matching and (only if asked) tapping for each input method.

    python3 bench.py [mouse] [adb] [--tap X Y]

--tap really clicks at X,Y ten times, so aim at something harmless.
"""
import argparse
import statistics
import time

import backends
import settings
from engine import find, gray


def timed(label, function, count=10):
    samples = []
    for _ in range(count):
        start = time.perf_counter()
        function()
        samples.append((time.perf_counter() - start) * 1000)
    print(f"  {label:<28} median {statistics.median(samples):7.1f} ms   max {max(samples):7.1f} ms")


def cpu_ticks():
    fields = list(map(int, open("/proc/stat").readline().split()[1:9]))
    return sum(fields), fields[3] + fields[4]


def compare_capture(backend, seconds=8):
    """Speed and whole-system CPU load of each adb capture method."""
    def load(label, step):
        before, end, count, spent = cpu_ticks(), time.monotonic() + seconds, 0, []
        while time.monotonic() < end:
            start = time.perf_counter()
            if step:
                step()
                spent.append((time.perf_counter() - start) * 1000)
                count += 1
            time.sleep(0.01)
        after = cpu_ticks()
        busy = 100 * (1 - (after[1] - before[1]) / (after[0] - before[0]))
        speed = (f"{statistics.median(spent):6.1f} ms  {count / seconds:5.1f}/s"
                 if spent else " " * 18)
        print(f"  {label:<12} {speed}   CPU {busy:5.1f}%")

    print("  capture methods (CPU is the whole Pi, game included)")
    load("idle", None)
    original = settings.values["capture"]
    try:
        for method in ("screenshot", "window", "video"):
            settings.values["capture"] = method
            warning = backend._prepare_capture()
            if warning:
                print(f"  {method}: {warning}")
                continue
            time.sleep(2)
            load(method, backend.screenshot)
            backend.finish()
            time.sleep(3)
    finally:
        settings.values["capture"] = original


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("methods", nargs="*", help="mouse and/or adb (default: both)")
    parser.add_argument("--tap", nargs=2, type=int, metavar=("X", "Y"))
    args = parser.parse_args()
    settings.load()

    for name in args.methods or backends.NAMES:
        print(name)
        backend = None
        try:
            backend = backends.create(name)
            if name == "adb" or args.tap:
                backend.check()
            screen = gray(backend.screenshot())
            height, width = screen.shape
            region = (width // 2 - 150, height // 2 - 150, 300, 300)
            template = screen[height // 2:height // 2 + 64, width // 2:width // 2 + 64].copy()
            print(f"  screen {width}x{height}")
            timed("capture, full screen", backend.screenshot)
            timed("capture, 300x300 region", lambda: backend.screenshot(region))
            timed("match, full screen", lambda: find(screen, template))
            timed("match, 300x300 region", lambda: find(screen, template, region))
            if args.tap:
                print(backend.prepare() or "  input ready")
                backend.tap(*args.tap)  # first one creates the device
                timed("tap", lambda: backend.tap(*args.tap))
            if name == "adb":
                compare_capture(backend)
        except backends.BackendError as error:
            print(f"  skipped: {error}")
        finally:
            if backend:
                backend.close()


if __name__ == "__main__":
    main()
