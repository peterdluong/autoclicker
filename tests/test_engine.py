import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import settings  # noqa: E402
import freeze  # noqa: E402
import canvas_edit  # noqa: E402
from backends import adb  # noqa: E402
import storage  # noqa: E402
from backends.adb import AdbBackend, TouchChannel, parse_screencap  # noqa: E402
from backends.base import Backend, swipe_path  # noqa: E402
from backends.video import VideoFeed  # noqa: E402
from backends.window import locate, parse_ppm  # noqa: E402
from engine import Engine, capture_region, find, gray, scatter, spell  # noqa: E402

rng = np.random.default_rng(1)
SCREEN = rng.integers(0, 256, (200, 300, 3), np.uint8)
PATCH = SCREEN[50:70, 100:130].copy()  # centre (115, 60)
OTHER = rng.integers(0, 256, (20, 30, 3), np.uint8)


class Fake(Backend):
    def __init__(self):
        self.taps, self.captures = [], []

    def screenshot(self, region=None):
        self.captures.append(region)
        if region:
            x, y, w, h = region
            return SCREEN[y:y + h, x:x + w]
        return SCREEN

    def tap(self, x, y):
        self.taps.append((x, y))


def event(**kwargs):
    kwargs.setdefault("actions", [{"type": "tap_match"}])
    kwargs.setdefault("search", "area" if kwargs.get("region") else "screen")
    return storage.Event(**kwargs)


def engine(events, **kwargs):
    backend = Fake()
    scenario = storage.Scenario("t", events=events, **kwargs)
    images = {"patch": PATCH, "other": OTHER}
    return Engine(backend, scenario, images, log=lambda _: None), backend


class FakeAndroid:
    def __init__(self):
        self.screen, self.closed = SCREEN, 0

    def screenshot(self):
        return self.screen

    def close_apps(self):
        self.closed += 1
        return ["game"]


class Freeze(unittest.TestCase):
    def watch(self, android):
        return freeze.FreezeWatch(1, 3, threading.Event(), log=lambda _: None, android=android)

    def test_closes_after_enough_unchanged_compares_then_starts_over(self):
        android = FakeAndroid()
        watch = self.watch(android)
        for _ in range(3):  # the first frame has nothing to compare with
            watch.check()
        self.assertEqual(android.closed, 0)
        watch.check()
        self.assertEqual((android.closed, watch.unchanged), (1, 0))

    def test_movement_resets_but_status_bar_is_ignored(self):
        android = FakeAndroid()
        watch = self.watch(android)
        watch.check()
        watch.check()
        android.screen = SCREEN.copy()
        android.screen[0:8] = 0
        watch.check()
        self.assertEqual(watch.unchanged, 2)
        android.screen = SCREEN.copy()
        android.screen[100:120] = 0
        watch.check()
        self.assertEqual(watch.unchanged, 0)

    def test_open_apps_skips_home(self):
        text = """
          * Recent #0: Task{dd7 #38 type=standard A=10153:com.Level5.YWP}
          * Recent #1: Task{122 #10 type=home I=com.android.launcher3/.Launcher}
          * Recent #2: Task{d0a #35 type=standard I=org.lineageos.jelly/.MainActivity}
        """
        self.assertEqual(freeze.open_apps(text), ["com.Level5.YWP", "org.lineageos.jelly"])


class Editing(unittest.TestCase):
    def test_spell(self):
        self.assertEqual(spell(3.21), "3.2 seconds")
        self.assertEqual(spell(60), "1 minute")
        self.assertEqual(spell(7205), "2 hours 5 seconds")
        self.assertEqual(spell(90061), "1 day 1 hour 1 minute 1 second")

    def test_box_parts_and_limits(self):
        box = [100, 100, 50, 40]
        self.assertEqual(canvas_edit.box_part(box, (100, 100), 9), "nw")
        self.assertEqual(canvas_edit.box_part(box, (150, 120), 9), "e")
        self.assertEqual(canvas_edit.box_part(box, (125, 120), 9), "move")
        self.assertIsNone(canvas_edit.box_part(box, (20, 20), 9))
        self.assertEqual(canvas_edit.drag_box(box, "move", 999, -999, 300, 200),
                         [250, 0, 50, 40])
        self.assertEqual(canvas_edit.drag_box(box, "nw", 999, 999, 300, 200),
                         [145, 135, 5, 5])

    def test_bending_a_swipe_puts_the_middle_under_the_pointer(self):
        ends = (50, 100, 250, 100)
        for target in ((150, 60), (150, 140)):
            _, arc = canvas_edit.drag_swipe(ends, 0, "arc", (150, 100), target, 300, 200)
            self.assertEqual(canvas_edit.middle(ends, arc), target)
        _, arc = canvas_edit.drag_swipe(ends, 40, "arc", (150, 60), (150, 101), 300, 200)
        self.assertEqual(arc, 0)

    def test_moving_a_swipe_keeps_its_shape_on_screen(self):
        ends, arc = canvas_edit.drag_swipe((10, 10, 60, 30), 20, "move", (0, 0), (-500, 500),
                                           300, 200)
        self.assertEqual((ends, arc), ((0, 179, 50, 199), 20))

    def test_tap_image_offset(self):
        run, backend = engine([event(image="patch",
                                     actions=[{"type": "tap_match", "dx": 10, "dy": -5}])])
        run.step()
        self.assertEqual(backend.taps, [(125, 55)])


class Matching(unittest.TestCase):
    def test_finds_centre(self):
        score, point = find(gray(SCREEN), gray(PATCH))
        self.assertGreater(score, 0.99)
        self.assertEqual(point, (115, 60))

    def test_region_and_origin_keep_screen_coordinates(self):
        screen = gray(SCREEN)[40:120, 80:200]
        _, point = find(screen, gray(PATCH), [90, 45, 60, 40], origin=(80, 40))
        self.assertEqual(point, (115, 60))

    def test_template_larger_than_region(self):
        self.assertEqual(find(gray(SCREEN), gray(PATCH), [0, 0, 10, 10]), (0.0, None))

    def test_flat_template_does_not_match_noise(self):
        score, _ = find(gray(SCREEN), np.full((20, 20), 255, np.uint8))
        self.assertLess(score, 0.9)

    def test_capture_region(self):
        a, b = event(region=[10, 10, 20, 20]), event(region=[50, 40, 10, 10])
        self.assertEqual(capture_region([a, b]), (10, 10, 50, 40))
        self.assertIsNone(capture_region([a, event()]))


class Running(unittest.TestCase):
    def test_first_match_wins_with_one_capture(self):
        run, backend = engine([event(name="missing", image="other"),
                               event(name="a", image="patch"),
                               event(name="b", image="patch")])
        self.assertEqual(run.step().name, "a")
        self.assertEqual(backend.taps, [(115, 60)])
        self.assertEqual(len(backend.captures), 1)

    def test_region_capture_taps_right_place(self):
        run, backend = engine([event(image="patch", region=[90, 40, 60, 40])])
        run.step()
        self.assertEqual(backend.captures, [(90, 40, 60, 40)])
        self.assertEqual(backend.taps, [(115, 60)])

    def test_absent(self):
        run, backend = engine([event(condition="absent", image="other",
                                     actions=[{"type": "tap", "x": 1, "y": 2}])])
        self.assertIsNotNone(run.step())
        self.assertEqual(backend.taps, [(1, 2)])

    def test_cooldown(self):
        run, backend = engine([event(image="patch", cooldown=60, cooldown_on=True)])
        run.step()
        self.assertIsNone(run.step())
        self.assertEqual(len(backend.taps), 1)
        self.assertEqual(len(backend.captures), 1)

    def test_cooldown_ignored_unless_ticked(self):
        run, backend = engine([event(image="patch", cooldown=60)])
        run.step()
        run.step()
        self.assertEqual(len(backend.taps), 2)

    def test_location_search_captures_around_the_spot(self):
        run, backend = engine([event(image="patch", search="location",
                                     location=[100, 50, 30, 20])])
        run.step()
        self.assertEqual(backend.captures, [(92, 42, 46, 36)])
        self.assertEqual(backend.taps, [(115, 60)])

    def test_missing_spot_or_area_rejected(self):
        for search in ("location", "area"):
            with self.assertRaises(ValueError):
                engine([event(image="patch", search=search)])

    def test_timer_needs_no_capture_and_max_runs_stops(self):
        run, backend = engine([event(condition="timer",
                                     actions=[{"type": "tap", "x": 3, "y": 4}])], max_runs=3)
        run.run()
        self.assertEqual(backend.taps, [(3, 4)] * 3)
        self.assertEqual(backend.captures, [])

    def test_max_seconds_interrupts_a_long_wait(self):
        run, _ = engine([event(condition="timer", actions=[{"type": "wait", "seconds": 30}])],
                        max_seconds=0.1)
        start = time.monotonic()
        run.run()
        self.assertLess(time.monotonic() - start, 2)

    def test_disabled_or_missing_image_rejected(self):
        with self.assertRaises(ValueError):
            engine([event(image="patch", enabled=False)])
        with self.assertRaises(ValueError):
            engine([event()])


class FastTaps(unittest.TestCase):
    def test_commands_sent_over_one_connection(self):
        server = socket.create_server(("127.0.0.1", 0))
        received = []

        def serve():
            connection, _ = server.accept()
            with connection, connection.makefile("rwb") as stream:
                for line in stream:
                    received.append(line.decode().strip())
                    stream.write(b"OK\n")
                    stream.flush()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        backend = AdbBackend()
        backend._channel = TouchChannel(server.getsockname()[1])
        backend.tap(10.6, 20)
        backend.swipe(0, 0, 10, 20, 20)
        start = time.monotonic()
        backend.swipe(0, 0, 10, 20, 300)
        self.assertTrue(0.29 <= time.monotonic() - start < 0.45)
        backend._channel.close()
        thread.join(2)
        server.close()
        self.assertEqual(received[:5], ["tap 10 20", "touch down 0 0", "touch move 5 10",
                                    "touch move 10 20", "touch up 10 20"])


class Window(unittest.TestCase):
    def test_locates_screen_on_desktop_despite_changes(self):
        android = rng.integers(0, 256, (400, 240, 3), np.uint8)
        desktop = rng.integers(0, 256, (600, 800, 3), np.uint8)
        desktop[90:490, 310:550] = android
        desktop[90:200, 310:550] = 0  # part of it has changed since
        self.assertEqual(locate(android, desktop), (310, 90))

    def test_not_found(self):
        android = rng.integers(0, 256, (400, 240, 3), np.uint8)
        self.assertIsNone(locate(android, rng.integers(0, 256, (600, 800, 3), np.uint8)))

    def test_capture_is_offset_and_clamped(self):
        backend, asked = AdbBackend(), []
        backend._window = (100, 50, 540, 1008)
        original, adb.grim = adb.grim, asked.append
        try:
            backend.screenshot((500, 1000, 90, 90))
            backend.screenshot()
        finally:
            adb.grim = original
        self.assertEqual(asked, [(600, 1050, 40, 8), (100, 50, 540, 1008)])


class Video(unittest.TestCase):
    def test_latest_frame_and_staleness(self):
        # Two 4x2 frames, then the source stays open but silent.
        source = [sys.executable, "-c",
                  "import sys,time;sys.stdout.buffer.write(bytes([1])*24+bytes([2])*24);"
                  "sys.stdout.flush();time.sleep(5)"]
        feed = VideoFeed(source, 4, 2, decode_command=["cat"])
        try:
            deadline = time.monotonic() + 3
            while feed.frames < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            frame = feed.latest()
            self.assertEqual((frame.shape, int(frame[0, 0, 0])), ((2, 4, 3), 2))
            self.assertIsNone(feed.latest(newer_than=time.monotonic(), wait=0.05))
            time.sleep(0.1)
            self.assertIsNone(feed.latest(max_age=0.05))
        finally:
            feed.close()


class Arc(unittest.TestCase):
    def test_straight(self):
        self.assertEqual(swipe_path(0, 100, 100, 100, 0, 4),
                         [(0, 100), (25, 100), (50, 100), (75, 100), (100, 100)])

    def test_half_circle_each_side(self):
        for arc, top in ((100, 50), (-100, 150), (50, 75)):
            path = swipe_path(0, 100, 100, 100, arc, 20)
            self.assertEqual((path[0], path[10], path[-1]), ((0, 100), (50, top), (100, 100)))
        for x, y in swipe_path(0, 100, 100, 100, 100, 20):
            self.assertAlmostEqual(((x - 50) ** 2 + (y - 100) ** 2) ** 0.5, 50, delta=1)

    def test_zero_length(self):
        self.assertEqual(set(swipe_path(5, 5, 5, 5, 80, 3)), {(5, 5)})


class Randomness(unittest.TestCase):
    def test_scatter_stays_in_radius_and_varies(self):
        points = [scatter(100, 100, 10) for _ in range(300)]
        self.assertTrue(all((x - 100) ** 2 + (y - 100) ** 2 <= 121 for x, y in points))
        self.assertGreater(len(set(points)), 50)
        self.assertEqual(scatter(5, 6, 0), (5, 6))
        self.assertTrue(all(x >= 0 and y >= 0 for x, y in
                            (scatter(0, 0, 20) for _ in range(100))))

    def test_fuzz_applies_to_taps(self):
        run, backend = engine([event(image="patch", fuzz=15)])
        for _ in range(20):
            run.step()
        self.assertGreater(len(set(backend.taps)), 1)
        self.assertTrue(all(abs(x - 115) <= 15 and abs(y - 60) <= 15 for x, y in backend.taps))

    def test_random_wait_uses_bounds(self):
        run, _ = engine([event(condition="timer",
                               actions=[{"type": "wait_random", "min": 0.05, "max": 0.1}])])
        start = time.monotonic()
        run.step()
        self.assertTrue(0.04 <= time.monotonic() - start < 0.5)


class Formats(unittest.TestCase):
    def test_ppm(self):
        data = b"P6\n300 200\n255\n" + SCREEN.tobytes()
        np.testing.assert_array_equal(parse_ppm(data), SCREEN)

    def test_screencap_both_header_sizes(self):
        rgba = np.dstack([SCREEN, np.full((200, 300), 255, np.uint8)])
        for header in (struct.pack("<III", 300, 200, 1), struct.pack("<IIII", 300, 200, 1, 0)):
            np.testing.assert_array_equal(parse_screencap(header + rgba.tobytes()), SCREEN)


class Storage(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as root:
            name = storage.save_image("demo", PATCH, root)
            saved = storage.Scenario("demo", events=[event(image=name)])
            storage.save(saved, root)
            self.assertEqual(storage.names(root), ["demo"])
            loaded = storage.load("demo", root)
            self.assertEqual(loaded, saved)
            np.testing.assert_array_equal(storage.load_images(loaded, root)[name], PATCH)

    def test_older_files_keep_their_behaviour(self):
        old = storage._upgrade({"region": None, "cooldown": 0.5})
        self.assertEqual((old["search"], old["cooldown_on"]), ("screen", True))
        old = storage._upgrade({"region": [1, 2, 3, 4], "cooldown": 0.0})
        self.assertEqual((old["search"], old["cooldown_on"]), ("area", False))

    def test_copy_events_between_scenarios(self):
        with tempfile.TemporaryDirectory() as root:
            image = storage.save_image("a", PATCH, root)
            source = storage.Scenario("a", events=[
                event(name="one", image=image, actions=[{"type": "tap", "x": 1, "y": 2}]),
                event(name="two", image=image), event(name="skipped")])
            target = storage.Scenario("b", events=[event(name="own")])
            self.assertEqual(storage.copy_events(source, (0, 1), target, root), 2)
            self.assertEqual([e.name for e in target.events], ["own", "one", "two"])
            copied = target.events[1]
            self.assertNotEqual(copied.image, image)
            self.assertEqual(copied.image, target.events[2].image)
            storage.delete("a", root)  # the copy must not depend on the source
            np.testing.assert_array_equal(
                storage.load_images(target, root)[copied.image], PATCH)
            copied.actions[0]["x"] = 9
            self.assertEqual(source.events[0].actions[0]["x"], 1)

    def test_rename(self):
        with tempfile.TemporaryDirectory() as root:
            image = storage.save_image("old", PATCH, root)
            storage.save(storage.Scenario("old", events=[event(image=image)]), root)
            storage.save(storage.Scenario("taken"), root)
            for bad in ("taken", "../x", ""):
                with self.assertRaises(ValueError):
                    storage.rename("old", bad, root)
            storage.rename("old", "new", root)
            self.assertEqual(storage.names(root), ["new", "taken"])
            loaded = storage.load("new", root)
            self.assertEqual(loaded.name, "new")
            self.assertIn(image, storage.load_images(loaded, root))

    def test_rejects_path_names(self):
        for bad in ("", " ", "../x", "a/b"):
            with self.assertRaises(ValueError):
                storage.folder(bad)


class Settings(unittest.TestCase):
    def tearDown(self):
        settings.values.update(settings.ORIGINAL)

    def test_save_load_and_use(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "s.json"
            settings.save({"tolerance": "7", "condition": "timer"}, path)
            settings.values.update(settings.ORIGINAL)
            self.assertEqual(settings.load(path), [])
            new = storage.new_event("n")
            self.assertEqual((new.threshold, new.cooldown_on), (0.93, True))

    def test_bad_values_rejected_without_writing(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "s.json"
            for bad in ({"tolerance": "99"}, {"adb_port": "x"}, {"backend": "usb"}):
                with self.assertRaises(ValueError):
                    settings.save(bad, path)
            self.assertFalse(path.exists())
            path.write_text('{"margin": -1, "hold_ms": 50}')
            self.assertEqual(len(settings.load(path)), 1)
            self.assertEqual((settings.values["margin"], settings.values["hold_ms"]), (8, 50))


if __name__ == "__main__":
    unittest.main()
