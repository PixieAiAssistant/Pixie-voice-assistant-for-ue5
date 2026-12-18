"""On-demand vision (vision_stream.py): region geometry, config clamps, see_screen tool, automatic post-action
frames, the 1 FPS watch limiter, identical-frame skipping and context throttling — with a fake clock/grabber."""

import _boot  # noqa: F401

import os
import types
import unittest
from unittest import mock

import vision_stream as v
import win_mouse as wm

PRIMARY = wm.Rect(0, 0, 3840, 2160)
SECOND = wm.Rect(-1920, 0, 1920, 1080)
VIRTUAL = wm.Rect(-1920, 0, 5760, 2160)
MONS = [wm.Monitor(1, PRIMARY, True), wm.Monitor(2, SECOND, False)]


def fake_to_pixels(x, y, space="percent", primary=None, virtual=None, monitor=None, mons=None):
    space = str(space or "percent").lower()
    fx, fy = float(x), float(y)
    if space == "pixels":
        px, py = int(round(fx)), int(round(fy))
    elif space == "desktop":
        px = VIRTUAL.left + int(round(max(0.0, min(1000.0, fx)) / 1000.0 * (VIRTUAL.width - 1)))
        py = VIRTUAL.top + int(round(max(0.0, min(1000.0, fy)) / 1000.0 * (VIRTUAL.height - 1)))
    else:
        px = PRIMARY.left + int(round(max(0.0, min(1000.0, fx)) / 1000.0 * (PRIMARY.width - 1)))
        py = PRIMARY.top + int(round(max(0.0, min(1000.0, fy)) / 1000.0 * (PRIMARY.height - 1)))
    return (max(VIRTUAL.left, min(VIRTUAL.right, px)), max(VIRTUAL.top, min(VIRTUAL.bottom, py)))


def geometry_patch(**extra):
    values = dict(
        _monitors=lambda: MONS,
        _primary=lambda: PRIMARY,
        _virtual=lambda: VIRTUAL,
        _cursor=lambda: (100, 100),
        _foreground_rect=lambda: None,
    )
    values.update(extra)
    return mock.patch.multiple(v, **values)


class FakeClock:
    def __init__(self, now=100.0):
        self.now = float(now)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += float(seconds)


class FakeGrabber:
    def __init__(self, jpeg=b"\xff\xd8fake", vary=False):
        self.calls = []
        self.jpeg = jpeg
        self.vary = vary
        self.count = 0

    def __call__(self, rect, max_edge, quality):
        self.calls.append((rect, int(max_edge), int(quality)))
        self.count += 1
        data = (self.jpeg + bytes([self.count % 251])) if self.vary else self.jpeg
        width = min(rect.width, max_edge)
        height = max(1, int(round(width * rect.height / max(1, rect.width))))
        return data, (width, height)


class VisionConfigTest(unittest.TestCase):
    def test_defaults_are_free_tier_friendly(self):
        cfg = v.VisionConfig()
        self.assertEqual(cfg.background_fps, 0.0, "no continuous stream by default")
        self.assertTrue(cfg.auto_frame)
        self.assertEqual(cfg.watch_max_fps, 1.0)
        self.assertEqual(cfg.auto_frame_region, "crop")

    def test_from_config_clamps_everything(self):
        cfg = v.VisionConfig.from_config({
            "vision_background_fps": 5, "vision_watch_max_fps": 99, "vision_watch_max_seconds": 9999,
            "vision_auto_frame": "false", "vision_auto_frame_settle_ms": -5, "vision_auto_frame_region": "weird",
            "vision_click_crop_frac": 0, "vision_jpeg_quality": 999, "vision_max_edge": 10,
            "vision_context_soft_limit": 0.1, "vision_context_reduce_fps": 0.01,
        })
        self.assertEqual(cfg.background_fps, 1.0, "never above the 1 FPS API cap")
        self.assertEqual(cfg.watch_max_fps, 1.0)
        self.assertEqual(cfg.watch_max_seconds, 300)
        self.assertFalse(cfg.auto_frame)
        self.assertEqual(cfg.auto_frame_settle_ms, 0)
        self.assertEqual(cfg.auto_frame_region, "crop")
        self.assertEqual(cfg.click_crop_frac, 0.15)
        self.assertEqual(cfg.jpeg_quality, 90)
        self.assertEqual(cfg.max_edge, 320)
        self.assertEqual(cfg.context_soft_limit, 0.3)
        self.assertEqual(cfg.context_reduce_fps, 0.1)

    def test_from_config_tolerates_garbage(self):
        cfg = v.VisionConfig.from_config({"vision_background_fps": "abc", "vision_auto_frame": "yes"})
        self.assertEqual(cfg.background_fps, 0.0)
        self.assertTrue(cfg.auto_frame)
        self.assertEqual(v.VisionConfig.from_config(None).background_fps, 0.0)
        self.assertTrue(v.VisionConfig().overlay, "the grid + cursor crosshair are on by default")
        self.assertFalse(v.VisionConfig.from_config({"vision_overlay": "false"}).overlay)
        self.assertFalse(v.VisionConfig.from_config({"vision_overlay": False}).overlay)

    def test_still_token_estimate(self):
        self.assertTrue(1000 <= v.estimate_still_tokens(1280, 720) <= 1120)
        self.assertTrue(200 <= v.estimate_still_tokens(640, 360) <= 320)
        self.assertEqual(v.estimate_still_tokens(0, 0), 70)
        self.assertEqual(v.estimate_still_tokens("x", 10), v.STILL_TOKENS_FULL)


class RegionTest(unittest.TestCase):
    def test_screen_and_monitor_regions(self):
        with geometry_patch():
            rect, desc = v.resolve_region("screen")
            self.assertEqual(rect, PRIMARY)
            self.assertIn("full primary screen (3840x2160)", desc)
            rect, desc = v.resolve_region("monitor", monitor=2)
            self.assertEqual(rect, SECOND)
            self.assertIn("monitor 2", desc)
            self.assertEqual(v.resolve_region("monitor")[0], PRIMARY, "no monitor number = primary")
            with self.assertRaises(ValueError):
                v.resolve_region("monitor", monitor=5)
            with self.assertRaises(ValueError):
                v.resolve_region("monitor", monitor="left")

    def test_rect_region_in_percent_and_pixels(self):
        with geometry_patch(), mock.patch.object(wm, "to_pixels", fake_to_pixels):
            rect, _desc = v.resolve_region("rect", x=0, y=0, w=500, h=500)
            self.assertEqual((rect.left, rect.top), (0, 0))
            self.assertEqual((rect.width, rect.height), (1921, 1081))
            rect, _desc = v.resolve_region("rect", x=-1920, y=0, w=100, h=100, space="pixels")
            self.assertEqual((rect.left, rect.top, rect.width, rect.height), (-1920, 0, 101, 101))
            with self.assertRaises(ValueError):
                v.resolve_region("rect", x=10, y=10, w=10)
            with self.assertRaises(ValueError):
                v.resolve_region("rect", x=0, y=0, w=-5, h=10)
            with self.assertRaises(ValueError):
                v.resolve_region("rect", x="a", y=0, w=10, h=10)

    def test_active_window_region_and_fallbacks(self):
        window = wm.Rect(200, 150, 1000, 700)
        with geometry_patch(_foreground_rect=lambda: (window, 4242)):
            rect, desc = v.resolve_region("active_window")
            self.assertEqual(rect, window)
            self.assertIn("active window", desc)
        with geometry_patch(_foreground_rect=lambda: (window, os.getpid())):
            rect, desc = v.resolve_region("active_window")
            self.assertEqual(rect, PRIMARY, "Pixie's own panel is never 'the active window'")
            self.assertIn("no usable active window", desc)
        with geometry_patch(_foreground_rect=lambda: (wm.Rect(0, 0, 40, 40), 7)):
            self.assertEqual(v.resolve_region("active_window")[0], PRIMARY, "a tiny window falls back to screen")
        with geometry_patch(_foreground_rect=lambda: None):
            self.assertEqual(v.resolve_region("active_window")[0], PRIMARY)

    def test_around_last_click_crop_and_multi_monitor(self):
        with geometry_patch():
            rect, desc = v.resolve_region("around_last_click", last_click=(1920, 1080), frac=0.45)
            # 45 % of the 4K monitor would be 1728x972: capped to 1280 px so the picture stays 1:1 (no downscale)
            self.assertEqual((rect.width, rect.height), (1280, 720))
            self.assertEqual((rect.left, rect.top), (1920 - 640, 1080 - 360))
            self.assertIn("crop centred on (1920,1080)", desc)
            self.assertIn("primary screen", desc)
            rect, desc = v.resolve_region("around_last_click", last_click=(-960, 540), frac=0.45)
            self.assertEqual((rect.width, rect.height), (864, 486), "crop uses the click's own monitor, uncapped")
            self.assertIn("monitor 2", desc)
            _rect, desc = v.resolve_region("around_cursor", frac=0.45)
            self.assertIn("(100,100)", desc)
        with geometry_patch(_cursor=lambda: (0, 0)):
            rect, _desc = v.resolve_region("around_last_click", frac=0.45)
            self.assertEqual((rect.left, rect.top), (0, 0), "clamped inside the monitor at the corner")

    def test_unknown_region_is_refused(self):
        with geometry_patch():
            with self.assertRaises(ValueError):
                v.resolve_region("toaster")



class VisionServiceTest(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.grabber = FakeGrabber()

    def make(self, **overrides):
        cfg = v.VisionConfig(auto_frame_settle_ms=0, **overrides)
        return v.VisionService(config=cfg, grabber=self.grabber, clock=self.clock)

    def test_default_has_no_continuous_stream(self):
        svc = self.make()
        with geometry_patch():
            wait, spec = svc.stream_tick()
        self.assertIsNone(spec, "no background stream: nothing is sent until the model asks")
        self.assertGreater(wait, 0)

    def test_look_attaches_a_still_and_drains_once(self):
        svc = self.make()
        with geometry_patch():
            res = svc.tool({"action": "look"})
            self.assertTrue(res.startswith("✅ Captured the full primary screen"), res)
            self.assertIn("attached", res)
            self.assertEqual(len(self.grabber.calls), 1)
            self.assertEqual(self.grabber.calls[0][0], PRIMARY)
            atts = svc.collect_after_tool("see_screen", {"action": "look"}, res)
            self.assertEqual(len(atts), 1)
            att = atts[0]
            self.assertTrue(att.jpeg.startswith(b"\xff\xd8"))
            self.assertIn("FRESH SCREENSHOT", att.caption)
            self.assertEqual((att.width, att.height), (1280, 720))
            self.assertTrue(900 <= att.tokens <= 1120)
            self.assertEqual(svc.collect_after_tool("see_screen", {"action": "look"}, res), [], "drained once")
            self.assertIn("Stills attached: 1", svc.status())

    def test_look_region_monitor_and_rect(self):
        svc = self.make()
        with geometry_patch(), mock.patch.object(wm, "to_pixels", fake_to_pixels):
            res = svc.tool({"action": "look", "region": "monitor", "monitor": 2})
            self.assertIn("monitor 2", res)
            self.assertEqual(self.grabber.calls[-1][0], SECOND)
            res = svc.tool({"action": "look", "region": "rect", "x": 250, "y": 250, "w": 500, "h": 500})
            self.assertTrue(res.startswith("✅ Captured the region"), res)
            rect = self.grabber.calls[-1][0]
            self.assertEqual((rect.width, rect.height), (1920, 1080))
            bad = svc.tool({"action": "look", "region": "toaster"})
            self.assertTrue(bad.startswith("❌"), bad)

    def test_look_around_last_click_falls_back_to_cursor(self):
        svc = self.make(auto_frame=False)
        with geometry_patch():
            res = svc.tool({"action": "look", "region": "around_last_click"})
            self.assertIn("(100,100)", res, "no click yet: falls back to the cursor")

    def test_watch_clamps_to_api_cap_and_expires(self):
        svc = self.make()
        with geometry_patch():
            res = svc.tool({"action": "watch", "fps": 5, "seconds": 10})
            self.assertIn("1 FPS", res, "requested 5 FPS is clamped to the 1 FPS API cap")
            self.assertIn("10 s", res)
            wait, spec = svc.stream_tick()
            self.assertEqual(wait, 0.0)
            self.assertIsNotNone(spec)
            self.assertEqual(spec["region"], "screen")
            svc.mark_stream_sent()
            wait, spec = svc.stream_tick()
            self.assertIsNone(spec)
            self.assertAlmostEqual(wait, 1.0, places=2)
            self.clock.advance(0.5)
            self.assertIsNone(svc.stream_tick()[1])
            self.clock.advance(0.55)
            wait, spec = svc.stream_tick()
            self.assertIsNotNone(spec, "second frame due after 1 s")
            svc.mark_stream_sent()
            self.clock.advance(11.0)
            wait, spec = svc.stream_tick()
            self.assertIsNone(spec, "watch expired")
            self.assertIn("on-demand only", svc.status())

    def test_watch_input_validation_and_stop(self):
        svc = self.make()
        with geometry_patch():
            self.assertIn("5 s", svc.tool({"action": "watch", "seconds": 1}))       # clamped up to 5 s
            self.assertIn("60 s", svc.tool({"action": "watch", "seconds": 9999}))   # clamped to watch_max_seconds
            self.assertIn("0.2 FPS", svc.tool({"action": "watch", "fps": 0.01, "seconds": 5}))
            self.assertTrue(svc.tool({"action": "watch", "fps": "fast"}).startswith("❌"))
            self.assertTrue(svc.tool({"action": "watch", "region": "toaster"}).startswith("❌"))
            res = svc.tool({"action": "stop"})
            self.assertIn("stopped", res)
            self.assertIsNone(svc.stream_tick()[1])


    def test_identical_stream_frames_are_skipped(self):
        svc = self.make()
        with geometry_patch():
            svc.tool({"action": "watch", "fps": 1, "seconds": 5})
            self.assertTrue(svc.capture_stream({"region": "screen"}))
            self.assertEqual(svc.capture_stream({"region": "screen"}), b"",
                             "byte-identical frame must not be sent again")
            svc.note_stream_skipped()
            self.assertGreater(svc.stream_tick()[0], 0.5, "the skipped slot still occupies the 1 FPS budget")
        svc2 = v.VisionService(config=v.VisionConfig(), grabber=FakeGrabber(vary=True), clock=self.clock)
        with geometry_patch():
            self.assertTrue(svc2.capture_stream({"region": "screen"}))
            self.assertTrue(svc2.capture_stream({"region": "screen"}), "a changed frame is sent")

    def test_context_fill_throttles_the_stream(self):
        svc = self.make(background_fps=1.0)
        with geometry_patch():
            svc.note_usage(types.SimpleNamespace(prompt_token_count=50000, total_token_count=60000))
            self.assertAlmostEqual(svc.context_fill(), 50000 / 131072, places=4)
            self.assertIsNotNone(svc.stream_tick()[1], "below the soft limit: 1 FPS")
            svc.mark_stream_sent()
            self.clock.advance(1.05)
            self.assertEqual(svc.stream_tick()[0], 0.0)          # due again at 1 FPS
            svc.mark_stream_sent()
            svc.note_usage({"prompt_token_count": 110000, "total_token_count": 120000})
            self.assertAlmostEqual(svc._effective_fps(), 0.5, places=3)
            self.assertIn("84%", svc.status())
            wait, spec = svc.stream_tick()
            self.assertIsNone(spec, "throttled: next frame waits a full 2 s")
            self.clock.advance(1.0)
            self.assertIsNone(svc.stream_tick()[1])
            self.clock.advance(1.05)
            self.assertIsNotNone(svc.stream_tick()[1])

    def test_auto_frame_after_successful_click_is_cropped_around_it(self):
        svc = self.make()
        with geometry_patch(), mock.patch.object(wm, "to_pixels", fake_to_pixels):
            res = "✅ Clicked with the left button at (1920,1080) px"
            atts = svc.collect_after_tool("mouse_control", {"action": "click", "x": 500, "y": 500}, res)
            self.assertEqual(len(atts), 1)
            att = atts[0]
            self.assertIn("after mouse_control", att.caption)
            self.assertIn("FRESH SCREENSHOT", att.caption)
            rect = self.grabber.calls[-1][0]
            self.assertEqual((rect.width, rect.height), (1280, 720), "capped at 1280: no downscaling on a 4K screen")
            self.assertEqual((rect.left, rect.top), (1920 - 640, 1080 - 360))
            note = v.attachments_note(atts)
            self.assertIn("CURRENT", note)
            self.assertIn("attached as your latest view", note)

    def test_auto_frame_skips_errors_and_non_gui_tools(self):
        svc = self.make()
        with geometry_patch():
            self.assertEqual(svc.collect_after_tool(
                "mouse_control", {"action": "click", "x": 1, "y": 2}, "❌ refused"), [])
            self.assertEqual(svc.collect_after_tool("ue_list_actors", {}, "✅ ok"), [])
            self.assertEqual(svc.collect_after_tool("manage_file", {}, "✅ ok"), [])
            self.assertEqual(len(self.grabber.calls), 0)
            self.assertFalse(v.attachments_note([]))

    def test_click_without_coordinates_uses_the_cursor(self):
        svc = self.make()
        with geometry_patch():
            atts = svc.collect_after_tool("mouse_control", {"action": "click"}, "✅ Clicked")
            self.assertEqual(len(atts), 1)
            self.assertEqual(svc._last_click, (100, 100))
            rect = self.grabber.calls[-1][0]
            self.assertLessEqual(rect.left, 100)
            self.assertGreaterEqual(rect.right, 99)


    def test_auto_frame_modes(self):
        window = wm.Rect(200, 150, 900, 600)
        svc = self.make()
        with geometry_patch(_foreground_rect=lambda: (window, 4242)):
            atts = svc.collect_after_tool("type_text", {"text": "hi"}, "✅ typed")
            self.assertEqual(len(atts), 1)
            self.assertEqual(self.grabber.calls[-1][0], window, "crop mode for typing uses the active window")
            self.assertIn("after type_text", atts[0].caption)
        svc_off = self.make(auto_frame=False)
        with geometry_patch():
            self.assertEqual(svc_off.collect_after_tool("type_text", {}, "✅ typed"), [])
        svc_no_region = self.make(auto_frame_region="off")
        with geometry_patch():
            self.assertEqual(svc_no_region.collect_after_tool("type_text", {}, "✅ typed"), [])
        svc_screen = self.make(auto_frame_region="screen")
        with geometry_patch():
            atts = svc_screen.collect_after_tool("type_text", {}, "✅ typed")
            self.assertEqual(self.grabber.calls[-1][0], PRIMARY)
            self.assertEqual(len(atts), 1)

    def test_drag_remembers_the_end_point(self):
        svc = self.make()
        with geometry_patch(), mock.patch.object(wm, "to_pixels", fake_to_pixels):
            res = "✅ Dragged with the left button to (2879,1080) px"
            atts = svc.collect_after_tool(
                "mouse_control", {"action": "drag", "x": 0, "y": 0, "to_x": 750, "to_y": 500}, res)
            self.assertEqual(len(atts), 1)
            self.assertEqual(svc._last_click, (2879, 1080))
            rect = self.grabber.calls[-1][0]
            self.assertLessEqual(rect.left, 2879)
            self.assertGreaterEqual(rect.right, 2878)
            self.assertLessEqual(rect.top, 1080)
            self.assertGreaterEqual(rect.bottom, 1079)

    def test_look_after_click_uses_the_click_point(self):
        svc = self.make(auto_frame=False)
        with geometry_patch(), mock.patch.object(wm, "to_pixels", fake_to_pixels):
            svc.collect_after_tool("mouse_control", {"action": "click", "x": 500, "y": 500}, "✅ Clicked")
            res = svc.tool({"action": "look", "region": "around_last_click"})
            self.assertIn("(1920,1080)", res)
            self.assertIn("crop", res)

    def test_attachments_note_gives_the_crop_mapping(self):
        svc = self.make(auto_frame=False)
        with geometry_patch():
            svc.tool({"action": "look", "region": "around_last_click"})       # cursor at (100,100) → a crop
            atts = svc.collect_after_tool("see_screen", {"action": "look"}, "ok")
            note = v.attachments_note(atts)
            self.assertIn("ONLY A CROP", note)
            self.assertIn("space='frame'", note)
            self.assertEqual(atts[0].rect, svc.last_frame_rect())
            self.assertEqual(svc.last_frame_rect(), self.grabber.calls[-1][0])
            svc2 = self.make(auto_frame=False)
            svc2.tool({"action": "look"})
            full = v.attachments_note(svc2.collect_after_tool("see_screen", {"action": "look"}, "ok"))
            self.assertIn("whole primary screen", full)
            self.assertNotIn("ONLY A CROP", full)

    def test_space_frame_hits_the_centre_of_the_picture_that_was_shown(self):
        """The regression: the automatic frame after a click is a 45 % crop, so a point read off the picture
        must be mapped from the picture's own rectangle — passing it as space='percent' landed far away."""
        svc = self.make(auto_frame=False)
        with geometry_patch(), mock.patch.object(wm, "primary_rect", lambda: PRIMARY), \
                mock.patch.object(wm, "virtual_rect", lambda: VIRTUAL), \
                mock.patch.object(wm, "_FRAME_RECT_PROVIDER", svc.last_frame_rect):
            res = svc.tool({"action": "look", "region": "around_cursor"})          # a crop around (100,100)
            svc.collect_after_tool("see_screen", {"action": "look"}, res)
            picture = svc.last_frame_rect()
            self.assertEqual((picture.width, picture.height), (1280, 720))
            self.assertNotEqual(picture, PRIMARY, "the picture is a crop, not the whole screen")
            center = wm.to_pixels(500, 500, "frame")
            self.assertEqual(center, (picture.left + round(0.5 * (picture.width - 1)),
                                      picture.top + round(0.5 * (picture.height - 1))))
            wrong = wm.to_pixels(500, 500, "percent")
            self.assertEqual(wrong, (1920, 1080))
            self.assertGreater(abs(center[0] - wrong[0]) + abs(center[1] - wrong[1]), 1000,
                               "the old percent reading would have missed by >1000 px")

    def test_stream_frames_also_update_the_frame_rectangle(self):
        svc = self.make(auto_frame=False)
        with geometry_patch():
            svc.tool({"action": "watch", "fps": 1, "seconds": 5})
            svc.capture_stream({"region": "monitor", "monitor": 2})
            self.assertEqual(svc.last_frame_rect(), SECOND)

    def test_note_explains_crosshair_cursor_position_and_downscaling(self):
        svc = self.make(auto_frame=False)
        with geometry_patch():                     # _cursor() → (100, 100)
            svc.tool({"action": "look"})
            atts = svc.collect_after_tool("see_screen", {"action": "look"}, "ok")
            note = v.attachments_note(atts)
        self.assertIn("CROSSHAIR", note)
        self.assertNotIn("GRID", note, "the 0..1000 grid is off by default (it hurt the model's accuracy)")
        self.assertIn("space='frame'", note)
        self.assertIn("at (26,46) of 0..1000", note, "the cursor's position inside the full-screen picture")
        self.assertIn("DOWNSCALED", note, "3840 -> 1280 picture: the model is warned that UI is tiny on it")
        self.assertEqual(atts[0].cursor, (100, 100))
        small = self.make(auto_frame=False)        # a 1:1 crop is NOT downscaled: no warning
        with geometry_patch():
            small._last_click = (1920, 1080)
            small.tool({"action": "look", "region": "around_last_click"})
            crop_note = v.attachments_note(small.collect_after_tool("see_screen", {"action": "look"}, "ok"))
        self.assertNotIn("DOWNSCALED", crop_note)

    def test_note_says_when_the_cursor_is_outside_the_picture(self):
        svc = self.make(auto_frame=False)
        with geometry_patch(_cursor=lambda: (100, 100)):
            svc._last_click = (3000, 2000)
            svc.tool({"action": "look", "region": "around_last_click"})
            atts = svc.collect_after_tool("see_screen", {"action": "look"}, "ok")
            note = v.attachments_note(atts)
        self.assertIn("OUTSIDE this picture", note)
        self.assertIn("(100,100)", note)
        self.assertEqual(atts[0].cursor, (100, 100))

    def test_overlay_draws_the_cursor_crosshair_and_the_optional_grid(self):
        from PIL import Image
        img = Image.new("RGB", (1280, 720), (0, 0, 0))
        info = v.annotate_picture(img, PRIMARY, cursor=(1920, 1080))         # centre of the primary screen
        self.assertTrue(info["cursor_inside"])
        self.assertEqual(img.getpixel((640, 360)), v.CURSOR_COLOR, "the crosshair sits on the cursor's picture point")
        self.assertEqual(img.getpixel((round(0.1 * 1279), 200)), (0, 0, 0),
                         "the grid is OFF by default (it made the model less accurate)")
        with mock.patch.object(v, "OVERLAY_GRID", True):
            grid = Image.new("RGB", (1280, 720), (0, 0, 0))
            v.annotate_picture(grid, PRIMARY, cursor=None)
        self.assertEqual(grid.getpixel((round(0.1 * 1279), 360)), v.GRID_COLOR, "a grid line at x=100")
        self.assertEqual(grid.getpixel((640, round(0.9 * 719))), v.GRID_COLOR, "a grid line at y=900")
        outside = v.annotate_picture(Image.new("RGB", (640, 360), (0, 0, 0)), SECOND, cursor=(1920, 1080))
        self.assertFalse(outside["cursor_inside"], "a cursor outside the picture draws no crosshair")

    def test_service_passes_the_overlay_flag_and_cursor_to_the_real_grabber(self):
        calls = {}

        def fake_grab(rect, max_edge=1280, quality=45, overlay=True, cursor=None):
            calls.update(rect=rect, max_edge=max_edge, quality=quality, overlay=overlay, cursor=cursor)
            return b"\xff\xd8fake", (rect.width, rect.height)

        with mock.patch.object(v, "grab_jpeg", fake_grab):
            svc = v.VisionService(config=v.VisionConfig(auto_frame_settle_ms=0, overlay=False), grabber=None,
                                  clock=self.clock)
            self.assertIs(svc._grabber, fake_grab)
            with geometry_patch():
                res = svc.tool({"action": "look"})
                atts = svc.collect_after_tool("see_screen", {"action": "look"}, res)
        self.assertFalse(calls["overlay"], "vision_overlay=false must reach the grabber")
        self.assertEqual(calls["cursor"], (100, 100))
        self.assertEqual(atts[0].cursor, (100, 100))

    def test_status_and_reset_session(self):
        svc = self.make()
        with geometry_patch():
            svc.tool({"action": "look"})
            svc.tool({"action": "watch", "fps": 1, "seconds": 5})
            svc.mark_stream_sent()
            svc.note_usage(types.SimpleNamespace(prompt_token_count=20000, total_token_count=20000))
            text = svc.status()
            self.assertIn("watch stream ON", text)
            self.assertIn("Stills attached: 1", text)
            self.assertIn("stream frames: 1", text)
            self.assertIn("15%", text)
            self.assertIn("1 FPS", text)
            svc.reset_session()
            self.assertIsNone(svc.stream_tick()[1])
            self.assertEqual(svc._stills, 0)
            self.assertEqual(svc._stream_frames, 0)
            self.assertIn("on-demand only", svc.status())

    def test_configure_applies_vision_keys(self):
        svc = self.make()
        svc.configure({"vision_background_fps": 0.5, "vision_auto_frame": False, "vision_max_edge": 640})
        self.assertEqual(svc.cfg.background_fps, 0.5)
        self.assertFalse(svc.cfg.auto_frame)
        self.assertEqual(svc.cfg.max_edge, 640)

    def test_unknown_action_and_summarize_usage(self):
        svc = self.make()
        self.assertTrue(svc.tool({"action": "fly"}).startswith("❌"))
        self.assertEqual(v.summarize_usage(types.SimpleNamespace(
            prompt_token_count=12, response_token_count=3, total_token_count=15)),
            {"prompt": 12, "response": 3, "total": 15})
        self.assertEqual(v.summarize_usage(object()), {"prompt": 0, "response": 0, "total": 0})


class TurnFrameTest(unittest.TestCase):
    """Pixie refreshes her view of the screen by herself when the user starts a new request."""

    def setUp(self):
        self.clock = FakeClock()
        self.grabber = FakeGrabber()

    def make(self, **overrides):
        cfg = v.VisionConfig(auto_frame_settle_ms=0, **overrides)
        return v.VisionService(config=cfg, grabber=self.grabber, clock=self.clock)

    def test_new_request_after_pause_requests_exactly_one_frame(self):
        svc = self.make()
        with geometry_patch():
            self.assertTrue(svc.note_user_speech(25.0))
            spec = svc.take_turn_frame()
            self.assertEqual(spec, {"region": "active_window"},
                             "the first picture of a request is the readable active window, not a 4K full screen")
            self.assertIsNone(svc.take_turn_frame(), "consumed once")
            jpeg = svc.capture_stream(spec)
            self.assertTrue(jpeg, "the turn frame is a real JPEG")
            self.assertEqual(self.grabber.calls[-1][0], PRIMARY, "no usable window here: falls back to the screen")
            svc.mark_stream_sent(jpeg)
        window = wm.Rect(250, 180, 1600, 980)
        svc2 = self.make()
        with geometry_patch(_foreground_rect=lambda: (window, 4242)):
            self.assertTrue(svc2.note_user_speech(25.0))
            jpeg = svc2.capture_stream(svc2.take_turn_frame())
            self.assertTrue(jpeg)
            self.assertEqual(self.grabber.calls[-1][0], window, "the active window is captured as the turn frame")

    def test_short_pause_is_not_a_new_request(self):
        svc = self.make()
        self.assertFalse(svc.note_user_speech(2.0), "a pause mid-sentence must not trigger a frame")
        self.assertIsNone(svc.take_turn_frame())

    def test_cooldown_after_a_recent_frame(self):
        svc = self.make()
        with geometry_patch():
            self.assertTrue(svc.note_user_speech(30.0))
            spec = svc.take_turn_frame()
            jpeg = svc.capture_stream(spec)
            svc.mark_stream_sent(jpeg)
        self.clock.advance(1.0)
        self.assertFalse(svc.note_user_speech(30.0), "cooldown after the previous turn frame")
        self.clock.advance(10.0)
        self.assertTrue(svc.note_user_speech(30.0), "a later request gets a fresh frame")

    def test_a_fresh_look_or_action_frame_counts_as_recent(self):
        svc = self.make()
        with geometry_patch():
            svc.tool({"action": "look"})
            atts = svc.collect_after_tool("see_screen", {"action": "look"}, "ok")
            self.assertEqual(len(atts), 1)
            self.assertFalse(svc.note_user_speech(60.0), "the model just saw a fresh frame — no extra token cost")
        svc2 = self.make()
        with geometry_patch():
            svc2.collect_after_tool("mouse_control", {"action": "click", "x": 500, "y": 500}, "✅ Clicked")
            self.assertFalse(svc2.note_user_speech(60.0))

    def test_disabled_or_already_streaming(self):
        off = self.make(turn_frame=False)
        self.assertFalse(off.note_user_speech(60.0))
        with geometry_patch():
            watching = self.make()
            watching.tool({"action": "watch", "fps": 1, "seconds": 5})
            self.assertFalse(watching.note_user_speech(60.0), "watch stream already shows the screen")
            background = self.make(background_fps=0.5)
            self.assertFalse(background.note_user_speech(60.0), "background stream already covers the screen")

    def test_config_keys_and_reset(self):
        cfg = v.VisionConfig.from_config({
            "vision_turn_frame": "false", "vision_turn_idle_s": 0, "vision_turn_min_interval_s": 9999,
        })
        self.assertFalse(cfg.turn_frame)
        self.assertEqual(cfg.turn_idle_s, 3.0)
        self.assertEqual(cfg.turn_min_interval_s, 600.0)
        defaults = v.VisionConfig()
        self.assertTrue(defaults.turn_frame)
        self.assertEqual(defaults.turn_idle_s, 20.0)
        svc = self.make()
        self.assertTrue(svc.note_user_speech(40.0))
        svc.reset_session()
        self.assertIsNone(svc.take_turn_frame(), "reconnect drops a stale request")


if __name__ == "__main__":
    unittest.main()
