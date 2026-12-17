"""Mouse control (win_mouse.py): coordinate conversion for scaled multi-monitor desktops, the closed-loop
move verification, and the click / drag / scroll actions with a fake Win32 backend."""

import _boot  # noqa: F401

import unittest
from unittest import mock

import win_mouse as m

PRIMARY = m.Rect(0, 0, 3840, 2160)                 # 4K primary at 150 % scaling (physical pixels)
VIRTUAL = m.Rect(-1920, 0, 5760, 2160)              # plus a 1080p monitor on the left (negative origin)


class FakeDesktop:
    """A fake pair of Win32 surfaces: the screen rectangles and a cursor the tests move around."""

    def __init__(self, cursor=(0, 0), broken_move=False, broken_set=False, scale_bug=None):
        self.cursor = list(cursor)
        self.buttons = []
        self.wheels = []
        self.moves = []
        self.broken_move = broken_move
        self.broken_set = broken_set
        self.scale_bug = scale_bug          # simulate the old DPI mismatch: cursor lands scaled

    def primary_rect(self):
        return PRIMARY

    def virtual_rect(self):
        return VIRTUAL

    def get_pos(self):
        return tuple(self.cursor)

    def set_pos(self, px, py):
        if self.broken_set:
            return False
        self.cursor = [int(px), int(py)]
        return True

    def send_abs(self, px, py):
        self.moves.append((int(px), int(py)))
        if self.broken_move:
            return True
        if self.scale_bug:
            self.cursor = [int(px * self.scale_bug), int(py * self.scale_bug)]
        else:
            self.cursor = [int(px), int(py)]
        return True

    def send_button(self, button, down):
        self.buttons.append((button, down))
        return True

    def send_wheel(self, notches):
        self.wheels.append(int(notches))
        return True

    def patch(self):
        desk = self
        return mock.patch.multiple(
            m, primary_rect=desk.primary_rect, virtual_rect=desk.virtual_rect,
            _get_cursor_pos=desk.get_pos, _set_cursor_pos=desk.set_pos,
            _send_move_absolute=desk.send_abs, _send_button=desk.send_button,
            _send_wheel=desk.send_wheel, time=mock.MagicMock(sleep=lambda *_a: None))


class CoordinateTest(unittest.TestCase):
    def test_percent_maps_to_the_primary_screen(self):
        self.assertEqual(m.to_pixels(0, 0, "percent", PRIMARY, VIRTUAL), (0, 0))
        self.assertEqual(m.to_pixels(500, 500, "percent", PRIMARY, VIRTUAL), (1920, 1080))
        self.assertEqual(m.to_pixels(1000, 1000, "percent", PRIMARY, VIRTUAL), (3839, 2159))
        self.assertEqual(m.to_pixels(-50, 1500, "percent", PRIMARY, VIRTUAL), (0, 2159), "percent is clamped")
        self.assertEqual(m.pixels_to_percent(1920, 1080, PRIMARY), (500, 500))
        self.assertEqual(m.pixels_to_percent(0, 0, PRIMARY), (0, 0))
        self.assertEqual(m.pixels_to_percent(3839, 2159, PRIMARY), (1000, 1000))

    def test_percent_uses_the_screen_origin_when_the_primary_is_elsewhere(self):
        shifted = m.Rect(-1920, 0, 1920, 1080)
        self.assertEqual(m.to_pixels(0, 0, "percent", shifted, shifted), (-1920, 0))
        self.assertEqual(m.to_pixels(500, 500, "percent", shifted, shifted), (-960, 540))
        self.assertEqual(m.to_pixels(1000, 1000, "percent", shifted, shifted), (-1, 1079))
        self.assertEqual(m.pixels_to_percent(-960, 540, shifted), (500, 500))

    def test_pixels_are_clamped_to_the_virtual_desktop(self):
        self.assertEqual(m.to_pixels(300, 250, "pixels", PRIMARY, VIRTUAL), (300, 250))
        self.assertEqual(m.to_pixels(-5000, 0, "pixels", PRIMARY, VIRTUAL), (-1920, 0),
                         "a monitor left of the primary has negative pixels")
        self.assertEqual(m.to_pixels(99999, 99999, "pixels", PRIMARY, VIRTUAL), (3839, 2159))

    def test_conversion_errors_are_model_fixable(self):
        with self.assertRaises(m.MouseError):
            m.to_pixels(None, 10, "percent", PRIMARY, VIRTUAL)
        with self.assertRaises(m.MouseError):
            m.to_pixels("abc", 10, "percent", PRIMARY, VIRTUAL)
        with self.assertRaises(m.MouseError):
            m.to_pixels(10, 10, "inches", PRIMARY, VIRTUAL)

    def test_absolute_move_normalisation(self):
        payloads = []

        def fake_send(payload):
            payloads.append(payload)
            return True

        with mock.patch.object(m, "virtual_rect", lambda: VIRTUAL), mock.patch.object(m, "_send", fake_send):
            m._send_move_absolute(1920, 1080)
            m._send_move_absolute(-1920, 0)
            m._send_move_absolute(3839, 2159)
        for payload in payloads:
            self.assertEqual(payload["dwFlags"],
                             m.MOUSEEVENTF_MOVE | m.MOUSEEVENTF_ABSOLUTE | m.MOUSEEVENTF_VIRTUALDESK)
        self.assertEqual(payloads[0]["dx"], round((1920 + 1920) * 65535 / 5759))
        self.assertEqual(payloads[0]["dy"], round(1080 * 65535 / 2159))
        self.assertEqual((payloads[1]["dx"], payloads[1]["dy"]), (0, 0))
        self.assertEqual((payloads[2]["dx"], payloads[2]["dy"]), (65535, 65535))


class ActionTest(unittest.TestCase):
    def test_move_verifies_and_reports_the_real_position(self):
        desk = FakeDesktop()
        with desk.patch():
            res = m.run({"action": "move", "x": 500, "y": 500})
        self.assertIn("✅", res)
        self.assertEqual(desk.cursor, [1920, 1080], "percent 500,500 lands in the centre of the 4K primary")
        self.assertIn("(1920,1080)", res)
        self.assertIn("primary screen 3840x2160", res)

    def test_move_falls_back_to_setcursorpos_when_sendinput_does_nothing(self):
        desk = FakeDesktop(broken_move=True)
        with desk.patch():
            res = m.run({"action": "move", "x": 250, "y": 750})
        self.assertIn("✅", res)
        self.assertEqual(desk.cursor, [960, 1619], "SetCursorPos saved the move after a silent SendInput")

    def test_move_failure_is_reported_and_no_click_is_sent(self):
        desk = FakeDesktop(cursor=(7, 9), broken_move=True, broken_set=True)
        with desk.patch():
            res = m.run({"action": "click", "x": 500, "y": 500})
        self.assertTrue(res.startswith("⚠️"), res)
        self.assertIn("click was NOT sent", res)
        self.assertIn("(7,9)", res)
        self.assertEqual(desk.buttons, [], "never click at an unverified position")

    def test_pixel_click_and_buttons(self):
        desk = FakeDesktop(cursor=(300, 250))
        with desk.patch():
            res = m.run({"action": "click", "x": 300, "y": 250, "space": "pixels"})
            self.assertIn("✅ Clicked with the left button", res)
            self.assertEqual(desk.buttons, [("left", True), ("left", False)])
            desk.buttons.clear()
            m.run({"action": "double_click", "x": 500, "y": 500})
            self.assertEqual(desk.buttons, [("left", True), ("left", False)] * 2)
            self.assertEqual(desk.cursor, [1920, 1080])
            desk.buttons.clear()
            m.run({"action": "right_click", "x": 100, "y": 100})
            self.assertEqual(desk.buttons, [("right", True), ("right", False)])
            desk.buttons.clear()
            m.run({"action": "middle_click", "x": 100, "y": 100})
            self.assertEqual(desk.buttons, [("middle", True), ("middle", False)])

    def test_click_without_coordinates_clicks_where_the_cursor_is(self):
        desk = FakeDesktop(cursor=(42, 84))
        with desk.patch():
            res = m.run({"action": "click"})
        self.assertIn("✅ Clicked", res)
        self.assertEqual(desk.buttons, [("left", True), ("left", False)])
        self.assertIn("(42,84)", res)

    def test_drag_holds_the_button_and_moves_to_the_end(self):
        desk = FakeDesktop()
        with desk.patch():
            res = m.run({"action": "drag", "x": 100, "y": 200, "to_x": 400, "to_y": 600,
                         "space": "pixels", "duration_ms": 80})
        self.assertIn("✅ Dragged", res)
        self.assertEqual(desk.cursor, [400, 600])
        self.assertEqual(desk.buttons[0], ("left", True))
        self.assertEqual(desk.buttons[-1], ("left", False))
        self.assertGreaterEqual(len(desk.moves), 8, "the drag is interpolated, not a teleport")
        self.assertIn((400, 600), desk.moves)

    def test_drag_releases_the_button_on_error(self):
        desk = FakeDesktop(cursor=(700, 400))

        def boom(_px, _py):
            raise RuntimeError("boom")

        desk.send_abs = boom
        with desk.patch():
            res = m.run({"action": "drag", "x": 700, "y": 400, "to_x": 900, "to_y": 500,
                         "space": "pixels", "duration_ms": 50})
        self.assertTrue(res.startswith("❌"), res)
        self.assertEqual(desk.buttons[0], ("left", True))
        self.assertEqual(desk.buttons[-1], ("left", False), "the button is never left pressed")

    def test_drag_does_not_start_when_the_cursor_cannot_reach_the_start(self):
        desk = FakeDesktop(cursor=(1, 1), broken_move=True, broken_set=True)
        with desk.patch():
            res = m.run({"action": "drag", "x": 500, "y": 500, "to_x": 600, "to_y": 600})
        self.assertTrue(res.startswith("⚠️"), res)
        self.assertEqual(desk.buttons, [], "nothing was pressed")

    def test_scroll(self):
        desk = FakeDesktop(cursor=(100, 100))
        with desk.patch():
            res = m.run({"action": "scroll", "x": 500, "y": 500, "clicks": 5})
            self.assertIn("Scrolled up 5 notch(es)", res)
            self.assertEqual(sum(desk.wheels), 5)
            self.assertEqual(desk.cursor, [1920, 1080])
            desk.wheels.clear()
            res = m.run({"action": "scroll", "clicks": -3})
            self.assertIn("Scrolled down 3 notch(es)", res)
            self.assertEqual(sum(desk.wheels), -3)
            desk.wheels.clear()
            res = m.run({"action": "scroll"})
            self.assertEqual(sum(desk.wheels), 3, "default is 3 notches up")

    def test_position_reports_the_cursor(self):
        desk = FakeDesktop(cursor=(1920, 1080))
        with desk.patch():
            res = m.run({"action": "position"})
        self.assertIn("(1920,1080) px = (500,500) of 1000", res)

    def test_bad_arguments_are_reported_as_text(self):
        desk = FakeDesktop()
        with desk.patch():
            self.assertTrue(m.run({"action": "move"}).startswith("❌"), "x/y are required")
            self.assertTrue(m.run({"action": "fly", "x": 1, "y": 2}).startswith("❌"))
            self.assertTrue(m.run({"action": "move", "x": 1, "y": 2, "space": "miles"}).startswith("❌"))
            self.assertTrue(m.run({"action": "click", "x": 1, "y": 2, "button": "side"}).startswith("❌"))
            self.assertTrue(m.run({"action": "scroll", "clicks": 0}).startswith("❌"))
            self.assertTrue(m.run({"action": "drag", "x": 1, "y": 2}).startswith("❌"))
        self.assertEqual(desk.buttons, [])


if __name__ == "__main__":
    unittest.main()
