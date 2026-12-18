"""Screen vision (vision_stream.py): a steady stream — one JPEG of the primary screen every 3 seconds.

No on-demand vision tools and no mouse control: interval config (clamped 1..30 s), frame capture and
cadence, failure handling, usage summary and the grab path through win_display's DPI scope.
"""

import _boot  # noqa: F401

import types
import unittest
from unittest import mock

import vision_stream as v
import win_display as wd


class ConfigTest(unittest.TestCase):
    def test_default_is_one_frame_every_three_seconds(self):
        self.assertEqual(v.FRAME_INTERVAL_S, 3.0)
        self.assertEqual(v.frame_interval(), 3.0)
        self.assertEqual(v.frame_interval({}), 3.0)
        self.assertEqual(v.ScreenStream().interval, 3.0)

    def test_interval_is_clamped_and_garbage_tolerated(self):
        self.assertEqual(v.frame_interval({"vision_frame_interval_s": 0.1}), 1.0)
        self.assertEqual(v.frame_interval({"vision_frame_interval_s": 999}), 30.0)
        self.assertEqual(v.frame_interval({"vision_frame_interval_s": "5"}), 5.0)
        self.assertEqual(v.frame_interval({"vision_frame_interval_s": "soon"}), 3.0)
        self.assertEqual(v.frame_interval({"vision_frame_interval_s": None}), 3.0)
        self.assertEqual(v.frame_interval({"vision_frame_interval_s": float("nan")}), 3.0)

    def test_configure_applies_the_interval(self):
        svc = v.ScreenStream()
        svc.configure({"vision_frame_interval_s": 10})
        self.assertEqual(svc.interval, 10.0)
        self.assertEqual(svc.next_wait(0.0), 10.0)
        self.assertEqual(svc.next_wait(4.0), 6.0)
        self.assertEqual(svc.next_wait(25.0), 0.05, "a slow capture still yields to the loop")


class StreamTest(unittest.TestCase):
    def test_capture_returns_jpeg_bytes_and_counts(self):
        svc = v.ScreenStream(grabber=lambda: b"\xff\xd8fake")
        self.assertEqual(svc.capture(), b"\xff\xd8fake")
        self.assertEqual((svc.frames, svc.failed), (1, 0))
        self.assertIn("1 frame every 3 s", svc.status())
        self.assertIn("0.33 FPS", svc.status())
        self.assertIn("frames: 1", svc.status())

    def test_failed_capture_is_skipped_without_raising(self):
        def broken():
            raise RuntimeError("no desktop")
        svc = v.ScreenStream(grabber=broken)
        self.assertEqual(svc.capture(), b"")
        self.assertEqual((svc.frames, svc.failed), (0, 1))
        self.assertEqual(svc.last_error, "no desktop")
        self.assertIn("failed captures: 1", svc.status())
        self.assertIn("no desktop", svc.status())
        empty = v.ScreenStream(grabber=lambda: b"")
        self.assertEqual(empty.capture(), b"")
        self.assertIn("no data", empty.last_error)

    def test_reset_session_clears_counters(self):
        svc = v.ScreenStream(grabber=lambda: b"\xff\xd8x")
        svc.capture()
        svc.reset_session()
        self.assertEqual((svc.frames, svc.failed, svc.last_error), (0, 0, ""))
        self.assertEqual(svc.interval, 3.0)

    def test_real_grabber_resizes_inside_the_dpi_scope(self):
        """grab_primary_jpeg: mss grab of the picked primary monitor inside _dpi_scope, -> JPEG <= limit."""
        grabbed = {}

        class FakeShot:
            size = (3840, 2160)
            rgb = bytes(3840 * 2160 * 3)
            def __init__(self):
                if not grabbed.get("in_scope"):
                    raise AssertionError("mss must grab inside the DPI scope")

        class FakeMss:
            monitors = [{"left": 0, "top": 0, "width": 5760, "height": 2160},
                        {"left": -1920, "top": 0, "width": 1920, "height": 1080},
                        {"left": 0, "top": 0, "width": 3840, "height": 2160, "is_primary": True}]
            def __enter__(self):
                return self
            def __exit__(self, *_exc):
                return False
            def grab(self, monitor):
                grabbed["monitor"] = monitor
                return FakeShot()

        class Scope:
            def __enter__(self):
                grabbed["in_scope"] = True
                return self
            def __exit__(self, *_exc):
                grabbed["in_scope"] = False
                return False

        class SmallImage:
            def __init__(self, size):
                self.size = size
            def thumbnail(self, limit, _resample):
                grabbed["limit"] = limit
            def save(self, buffer, format, quality):
                grabbed["format"], grabbed["quality"] = format, quality
                buffer.write(b"\xff\xd8jpeg")

        fake_pil = types.SimpleNamespace(
            Image=types.SimpleNamespace(LANCZOS=1,
                                        frombytes=lambda mode, size, rgb: SmallImage((3840, 2160))))
        with mock.patch.dict("sys.modules", mss=mock.Mock(mss=lambda: FakeMss()), PIL=fake_pil), \
                mock.patch.object(wd, "_dpi_scope", lambda: Scope()), \
                mock.patch.object(wd, "pick_video_monitor", lambda mons: mons[1]):
            data = v.grab_primary_jpeg()
        self.assertTrue(data.startswith(b"\xff\xd8"))
        self.assertEqual(grabbed["monitor"]["width"], 3840, "the primary display is grabbed, not monitor 1")
        self.assertEqual(grabbed["limit"], (1280, 720))
        self.assertEqual((grabbed["format"], grabbed["quality"]), ("JPEG", 45))
        self.assertFalse(grabbed["in_scope"], "the DPI scope is restored after the grab")

    def test_summarize_usage(self):
        self.assertEqual(v.summarize_usage(types.SimpleNamespace(
            prompt_token_count=12, response_token_count=3, total_token_count=15)),
            {"prompt": 12, "response": 3, "total": 15})
        self.assertEqual(v.summarize_usage({"prompt_token_count": 7}), {"prompt": 7, "response": 0, "total": 0})
        self.assertEqual(v.summarize_usage(object()), {"prompt": 0, "response": 0, "total": 0})


if __name__ == "__main__":
    unittest.main()
