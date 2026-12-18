"""Mouse control (win_mouse.py): coordinate conversion for scaled multi-monitor desktops (percent / desktop /
pixels / monitor=N), monitor enumeration and the primary-monitor video pick, the closed-loop move verification,
click / drag / scroll with refused-input reporting, and the screenshot pixel mapping."""

import _boot  # noqa: F401

import unittest
from unittest import mock

import win_mouse as m

PRIMARY = m.Rect(0, 0, 3840, 2160)                 # 4K primary at 150 % scaling (physical pixels)
SECOND = m.Rect(-1920, 0, 1920, 1080)              # 1080p monitor on the left (negative origin)
VIRTUAL = m.Rect(-1920, 0, 5760, 2160)
MONS = [m.Monitor(1, PRIMARY, True), m.Monitor(2, SECOND, False)]


class FakeDesktop:
    """A fake pair of Win32 surfaces: the screen rectangles and a cursor the tests move around."""

    def __init__(self, cursor=(0, 0), broken_move=False, broken_set=False, scale_bug=None,
                 broken_buttons=False, broken_wheel=False):
        self.cursor = list(cursor)
        self.buttons = []
        self.wheels = []
        self.moves = []
        self.broken_move = broken_move
        self.broken_set = broken_set
        self.scale_bug = scale_bug          # simulate the old DPI mismatch: cursor lands scaled
        self.broken_buttons = broken_buttons
        self.broken_wheel = broken_wheel

    def primary_rect(self):
        return PRIMARY

    def virtual_rect(self):
        return VIRTUAL

    def monitors(self):
        return MONS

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
        return not self.broken_buttons

    def send_wheel(self, notches):
        self.wheels.append(int(notches))
        return not self.broken_wheel

    def patch(self):
        desk = self
        return mock.patch.multiple(
            m, primary_rect=desk.primary_rect, virtual_rect=desk.virtual_rect, monitors=desk.monitors,
            _get_cursor_pos=desk.get_pos, _set_cursor_pos=desk.set_pos,
            _send_move_absolute=desk.send_abs, _send_button=desk.send_button,
            _send_wheel=desk.send_wheel, _sleep=lambda *_a: None,
            _double_click_gap=lambda: 0.05, dpi_awareness_name=lambda: "per-monitor-aware")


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

    def test_frame_space_maps_the_last_picture_to_the_desktop(self):
        # The 45 % crop the automatic frame shows after a click — reading a point off THIS picture and
        # passing it as "percent" of the screen used to drop the cursor far from the target.
        picture = m.Rect(1056, 594, 1728, 972)
        with mock.patch.object(m, "last_frame_rect", lambda: picture):
            self.assertEqual(m.to_pixels(0, 0, "frame", PRIMARY, VIRTUAL), (1056, 594))
            self.assertEqual(m.to_pixels(1000, 1000, "frame", PRIMARY, VIRTUAL), (2783, 1565))
            self.assertEqual(m.to_pixels(500, 500, "frame", PRIMARY, VIRTUAL),
                             (1056 + round(0.5 * 1727), 594 + round(0.5 * 971)),
                             "the picture centre is the crop centre, not the screen centre")
            self.assertNotEqual(m.to_pixels(600, 300, "frame", PRIMARY, VIRTUAL),
                                m.to_pixels(600, 300, "percent", PRIMARY, VIRTUAL),
                                "the same numbers in percent aim at another place of the screen")
            for alias in ("image", "picture", "view", "last_frame", "crop", "screenshot"):
                self.assertEqual(m.to_pixels(750, 250, alias, PRIMARY, VIRTUAL),
                                 m.to_pixels(750, 250, "frame", PRIMARY, VIRTUAL), alias)
        with mock.patch.object(m, "last_frame_rect", lambda: m.Rect(-1920, 0, 1920, 1080)):
            self.assertEqual(m.to_pixels(500, 500, "frame", PRIMARY, VIRTUAL), (-960, 540),
                             "a picture of the second monitor maps inside that monitor")

    def test_frame_space_without_a_picture_is_refused_with_a_hint(self):
        with mock.patch.object(m, "last_frame_rect", lambda: None):
            with self.assertRaises(m.MouseError) as caught:
                m.to_pixels(500, 500, "frame", PRIMARY, VIRTUAL)
        self.assertIn("see_screen", str(caught.exception))
        with mock.patch.object(m, "last_frame_rect", lambda: m.Rect(0, 0, 100, 100)):
            with self.assertRaises(m.MouseError):
                m.to_pixels(500, 500, "frame", PRIMARY, VIRTUAL, monitor=2, mons=MONS)

    def test_frame_provider_accepts_a_rect_or_a_tuple(self):
        previous = m._FRAME_RECT_PROVIDER
        try:
            m.set_frame_provider(lambda: (10, 20, 100, 50))
            self.assertEqual(m.last_frame_rect(), m.Rect(10, 20, 100, 50))
            m.set_frame_provider(lambda: m.Rect(5, 6, 70, 80))
            self.assertEqual(m.last_frame_rect(), m.Rect(5, 6, 70, 80))
            m.set_frame_provider(lambda: "garbage")
            self.assertIsNone(m.last_frame_rect())
            m.set_frame_provider(lambda: 1 / 0)
            self.assertIsNone(m.last_frame_rect())
            m.set_frame_provider(None)
            self.assertIsNone(m.last_frame_rect())
            self.assertEqual(m._space_name("frame"), "frame")
        finally:
            m.set_frame_provider(previous)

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

    def test_desktop_space_covers_the_whole_virtual_desktop(self):
        self.assertEqual(m.to_pixels(0, 0, "desktop", PRIMARY, VIRTUAL), (-1920, 0))
        self.assertEqual(m.to_pixels(1000, 1000, "desktop", PRIMARY, VIRTUAL), (3839, 2159))
        self.assertEqual(m.to_pixels(500, 500, "desktop", PRIMARY, VIRTUAL), (960, 1080))
        self.assertEqual(m.to_pixels(500, 500, "virtual", PRIMARY, VIRTUAL), (960, 1080), "alias of desktop")

    def test_monitor_parameter_targets_another_display(self):
        self.assertEqual(m.to_pixels(500, 500, "percent", PRIMARY, VIRTUAL, monitor=2, mons=MONS), (-960, 540))
        self.assertEqual(m.to_pixels(0, 0, "percent", PRIMARY, VIRTUAL, monitor=1, mons=MONS), (0, 0))
        self.assertEqual(m.to_pixels(1000, 1000, "percent", PRIMARY, VIRTUAL, monitor=2, mons=MONS), (-1, 1079))
        with self.assertRaises(m.MouseError):
            m.to_pixels(500, 500, "percent", PRIMARY, VIRTUAL, monitor=3, mons=MONS)
        with self.assertRaises(m.MouseError):
            m.to_pixels(500, 500, "percent", PRIMARY, VIRTUAL, monitor="left", mons=MONS)
        with self.assertRaises(m.MouseError):
            m.to_pixels(500, 500, "pixels", PRIMARY, VIRTUAL, monitor=2, mons=MONS)
        with self.assertRaises(m.MouseError):
            m.to_pixels(500, 500, "desktop", PRIMARY, VIRTUAL, monitor=2, mons=MONS)

    def test_gap_between_displays_is_refused_not_silently_moved(self):
        # desktop 0,1000 = (-1920,2159): below the shorter monitor on the left — no display there.
        self.assertEqual(m.to_pixels(0, 1000, "desktop", PRIMARY, VIRTUAL), (-1920, 2159))
        with self.assertRaises(m.MouseError) as caught:
            m.to_pixels(0, 1000, "desktop", PRIMARY, VIRTUAL, mons=MONS)
        self.assertIn("gap between displays", str(caught.exception))
        with self.assertRaises(m.MouseError):
            m.to_pixels(-960, 1900, "pixels", PRIMARY, VIRTUAL, mons=MONS)   # under the left monitor: a gap
        self.assertEqual(m.to_pixels(-960, 540, "pixels", PRIMARY, VIRTUAL, mons=MONS), (-960, 540))


class MonitorLayoutTest(unittest.TestCase):
    def test_primary_is_numbered_first(self):
        ordered = m._order_monitors([(SECOND, False), (PRIMARY, True)])
        self.assertEqual([(mon.index, mon.rect, mon.primary) for mon in ordered],
                         [(1, PRIMARY, True), (2, SECOND, False)])
        ordered = m._order_monitors([(m.Rect(1920, 0, 1920, 1080), False), (PRIMARY, False)])
        self.assertEqual([mon.rect.left for mon in ordered], [0, 1920], "left-to-right without a primary flag")
        ordered = m._order_monitors([(SECOND, False)])          # no flag at all
        self.assertTrue(ordered and ordered[0].primary is False)

    def test_describe_position_names_the_monitor(self):
        self.assertIn("(500,500) of 1000 on the primary screen", m.describe_position(1920, 1080, mons=MONS))
        second = m.describe_position(-960, 540, mons=MONS)
        self.assertIn("(500,500) of 1000 on monitor 2", second)
        self.assertIn("1920x1080 at (-1920,0)", second)
        self.assertIn("not on any monitor", m.describe_position(-100, 2000, mons=MONS))

    def test_live_monitors_match_windows_geometry(self):
        mons = m.monitors()
        self.assertGreaterEqual(len(mons), 1)
        self.assertEqual(mons[0].index, 1)
        self.assertTrue(mons[0].primary)
        self.assertEqual(m.primary_rect(), mons[0].rect)
        for mon in mons:
            self.assertGreater(mon.rect.width, 0)
            self.assertGreater(mon.rect.height, 0)
        v = m.virtual_rect()
        for mon in mons:
            self.assertLessEqual(mon.rect.left, v.right)
            self.assertLessEqual(mon.rect.top, v.bottom)
        self.assertIn("primary screen", m.screen_summary())

    def test_dpi_awareness_helpers_are_safe(self):
        self.assertIn(m.dpi_awareness_name(), ("unaware", "system-aware", "per-monitor-aware", "unknown"))
        self.assertIsInstance(m.ensure_dpi_awareness(), bool)

    def test_pick_video_monitor_prefers_the_primary_flag(self):
        sct_monitors = [{"left": -1920, "top": 0, "width": 1920, "height": 1080},
                        {"left": 0, "top": 0, "width": 3840, "height": 2160, "is_primary": True}]
        self.assertEqual(m.pick_video_monitor(sct_monitors)["left"], 0,
                         "mss.monitors[1] is only the first enumerated display, not always the primary")

    def test_pick_video_monitor_falls_back_to_the_primary_geometry(self):
        sct_monitors = [{"left": -1920, "top": 0, "width": 1920, "height": 1080},
                        {"left": 0, "top": 0, "width": 3840, "height": 2160}]      # older mss: no is_primary
        with mock.patch.object(m, "primary_rect", lambda: PRIMARY):
            self.assertEqual(m.pick_video_monitor(sct_monitors)["left"], 0)
        self.assertEqual(m.pick_video_monitor([{"left": 5, "top": 5, "width": 100, "height": 100}]),
                         {"left": 5, "top": 5, "width": 100, "height": 100}, "single entry wins")
        self.assertIsNone(m.pick_video_monitor([]))
        self.assertIsNone(m.pick_video_monitor(None))

    def test_frame_note_maps_a_picture_to_mouse_control_space(self):
        whole = m.frame_note(PRIMARY, primary=PRIMARY, mons=MONS)
        self.assertIn("0..1000 inside the picture IS space='percent'", whole)
        self.assertNotIn("ONLY A CROP", whole)
        note = m.frame_note(m.Rect(1056, 594, 1728, 972), primary=PRIMARY, mons=MONS)
        self.assertIn("ONLY A CROP", note)
        self.assertIn("space='frame'", note)
        self.assertIn("x=275..725", note)
        self.assertIn("y=275..725", note)
        second = m.frame_note(m.Rect(-960, 0, 1920, 1080), primary=PRIMARY, mons=MONS)
        self.assertIn("ONLY A CROP", second)
        self.assertIn("monitor 2", second)
        self.assertIn("space='frame'", second)
        self.assertEqual(m.frame_note(m.Rect(0, 0, 0, 10), primary=PRIMARY), "")

    def test_screenshot_note_maps_image_pixels_to_desktop_pixels(self):
        with mock.patch.object(m, "virtual_rect", lambda: VIRTUAL), \
                mock.patch.object(m, "primary_rect", lambda: PRIMARY):
            exact = m.screenshot_note(5760, 2160)
            scaled = m.screenshot_note(2880, 1080)
        self.assertIn("(-1920 + image x, 0 + image y)", exact)
        self.assertIn("space='desktop'", exact)
        self.assertIn("3840x2160", exact)
        self.assertIn("-1920 + round(image x * 5760/2880)", scaled)
        self.assertIn("0 + round(image y * 2160/1080)", scaled)
        self.assertEqual(m.screenshot_note(0, 100), "")
        self.assertEqual(m.screenshot_note("x", 100), "")


class ActionTest(unittest.TestCase):
    def test_move_verifies_and_reports_the_real_position(self):
        desk = FakeDesktop()
        with desk.patch():
            res = m.run({"action": "move", "x": 500, "y": 500})
        self.assertIn("✅", res)
        self.assertEqual(desk.cursor, [1920, 1080], "percent 500,500 lands in the centre of the 4K primary")
        self.assertIn("(1920,1080)", res)
        self.assertIn("primary screen 3840x2160", res)
        self.assertIn("on the primary screen", res)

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
        self.assertIn("Windows refused the input", res)
        self.assertIn("administrator", res)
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
        self.assertIn("per-monitor-aware", res)


    def test_cursor_moves_to_the_point_seen_in_the_last_picture(self):
        desk = FakeDesktop()
        picture = m.Rect(1056, 594, 1728, 972)
        with desk.patch(), mock.patch.object(m, "last_frame_rect", lambda: picture):
            res = m.run({"action": "click", "x": 250, "y": 750, "space": "frame"})
        self.assertIn("✅ Clicked", res)
        self.assertEqual(desk.cursor, [1056 + round(0.25 * 1727), 594 + round(0.75 * 971)],
                         "the point inside the crop is clicked on the real screen")
        self.assertEqual(len(desk.buttons), 2)
        self.assertIn("space='frame' mapped through the picture", res)
        self.assertIn("(1056,594)-(2783,1565)", res)

    def test_pixel_like_numbers_in_the_grid_get_a_correcting_hint(self):
        desk = FakeDesktop()
        with desk.patch():
            res = m.run({"action": "move", "x": 1500, "y": 800})
            self.assertIn("✅", res)
            self.assertIn("clamped", res)
            self.assertIn("space='pixels'", res)
            clean = m.run({"action": "move", "x": 1500, "y": 800, "space": "pixels"})
            self.assertNotIn("clamped", clean)
            self.assertNotIn("clamped", m.run({"action": "move", "x": 500, "y": 500}))
            self.assertNotIn("clamped", m.run({"action": "screens"}))

    def test_screens_action_lists_monitors_with_coordinates(self):
        desk = FakeDesktop()
        with desk.patch():
            res = m.run({"action": "screens"})
        self.assertTrue(res.startswith("✅ 2 monitor(s)"), res)
        self.assertIn("1 [primary]: 3840x2160 px at (0,0)", res)
        self.assertIn("2: 1920x1080 px at (-1920,0)", res)
        self.assertIn("monitor=2", res)
        self.assertIn("space='desktop'", res)
        self.assertIn("Virtual desktop: 5760x2160 at (-1920,0)", res)

    def test_move_by_desktop_grid_and_monitor_number(self):
        desk = FakeDesktop()
        with desk.patch():
            res = m.run({"action": "move", "x": 500, "y": 500, "space": "desktop"})
            self.assertIn("✅", res)
            self.assertEqual(desk.cursor, [960, 1080])
            res = m.run({"action": "click", "x": 500, "y": 500, "monitor": 2})
            self.assertIn("✅ Clicked", res)
            self.assertEqual(desk.buttons, [("left", True), ("left", False)])
            self.assertIn("monitor 2", res)
            self.assertEqual(desk.cursor, [-960, 540])
            res = m.run({"action": "move", "x": 1920, "y": 1080, "space": "pixels"})
            self.assertIn("✅", res)
            self.assertEqual(desk.cursor, [1920, 1080])

    def test_position_on_a_secondary_monitor_is_reported_as_such(self):
        desk = FakeDesktop(cursor=(-960, 540))
        with desk.patch():
            res = m.run({"action": "position"})
        self.assertIn("(500,500) of 1000 on monitor 2", res)
        self.assertNotIn("on the primary screen", res)

    def test_click_in_a_gap_is_refused_without_pressing_anything(self):
        desk = FakeDesktop()
        with desk.patch():
            res = m.run({"action": "click", "x": 0, "y": 1000, "space": "desktop"})
        self.assertTrue(res.startswith("❌"), res)
        self.assertIn("gap between displays", res)
        self.assertEqual(desk.buttons, [])
        self.assertEqual(desk.moves, [])

    def test_refused_click_is_a_warning_not_a_success(self):
        desk = FakeDesktop(cursor=(300, 250), broken_buttons=True)
        with desk.patch():
            res = m.run({"action": "click", "x": 300, "y": 250, "space": "pixels"})
        self.assertTrue(res.startswith("⚠️"), res)
        self.assertNotIn("✅", res)
        self.assertIn("click was NOT delivered", res)
        self.assertIn("Windows refused the input", res)
        self.assertIn("administrator", res)
        self.assertEqual(desk.buttons, [("left", True), ("left", False)], "the release is still attempted")

    def test_refused_drag_press_and_scroll_are_warnings(self):
        desk = FakeDesktop(cursor=(300, 250), broken_buttons=True, broken_wheel=True)
        with desk.patch():
            res = m.run({"action": "drag", "x": 300, "y": 250, "to_x": 400, "to_y": 350,
                         "space": "pixels", "duration_ms": 50})
            self.assertTrue(res.startswith("⚠️"), res)
            self.assertIn("nothing was dragged", res)
            self.assertEqual(desk.moves, [], "never drags with a button that could not be pressed")
            res = m.run({"action": "scroll", "clicks": 3})
            self.assertTrue(res.startswith("⚠️"), res)
            self.assertIn("nothing was scrolled", res)

    def test_bad_arguments_are_reported_as_text(self):
        desk = FakeDesktop()
        with desk.patch():
            self.assertTrue(m.run({"action": "move"}).startswith("❌"), "x/y are required")
            self.assertTrue(m.run({"action": "fly", "x": 1, "y": 2}).startswith("❌"))
            self.assertTrue(m.run({"action": "move", "x": 1, "y": 2, "space": "miles"}).startswith("❌"))
            self.assertTrue(m.run({"action": "click", "x": 1, "y": 2, "button": "side"}).startswith("❌"))
            self.assertTrue(m.run({"action": "scroll", "clicks": 0}).startswith("❌"))
            self.assertTrue(m.run({"action": "drag", "x": 1, "y": 2}).startswith("❌"))
            self.assertTrue(m.run({"action": "move", "x": 1, "y": 2, "monitor": 9}).startswith("❌"))
        self.assertEqual(desk.buttons, [])


class ResolutionMatrixTest(unittest.TestCase):
    """The coordinate math must behave the SAME on every display size, orientation, monitor layout and Windows
    scaling — no per-user tuning. The mouse works in PHYSICAL pixels, so a Windows scale (125/150/200 %) does
    not change any number here; it only changes how big the UI looks inside those pixels."""

    # (name, primary rect, all monitors) — the union of the monitors is the virtual desktop.
    LAYOUTS = [
        ("1366x768 laptop", m.Rect(0, 0, 1366, 768), [m.Rect(0, 0, 1366, 768)]),
        ("1920x1080 (any Windows scaling)", m.Rect(0, 0, 1920, 1080), [m.Rect(0, 0, 1920, 1080)]),
        ("2560x1440", m.Rect(0, 0, 2560, 1440), [m.Rect(0, 0, 2560, 1440)]),
        ("2880x1800 surface", m.Rect(0, 0, 2880, 1800), [m.Rect(0, 0, 2880, 1800)]),
        ("3840x2160 4K", m.Rect(0, 0, 3840, 2160), [m.Rect(0, 0, 3840, 2160)]),
        ("5120x2880 5K", m.Rect(0, 0, 5120, 2880), [m.Rect(0, 0, 5120, 2880)]),
        ("7680x4320 8K", m.Rect(0, 0, 7680, 4320), [m.Rect(0, 0, 7680, 4320)]),
        ("portrait 1080x1920", m.Rect(0, 0, 1080, 1920), [m.Rect(0, 0, 1080, 1920)]),
        ("ultrawide 5120x1440", m.Rect(0, 0, 5120, 1440), [m.Rect(0, 0, 5120, 1440)]),
        ("4K primary + 1080p on the left", m.Rect(0, 0, 3840, 2160),
         [m.Rect(0, 0, 3840, 2160), m.Rect(-1920, 0, 1920, 1080)]),
        ("laptop 1080p + monitor above", m.Rect(0, 0, 1920, 1080),
         [m.Rect(0, 0, 1920, 1080), m.Rect(0, -1080, 1920, 1080)]),
        ("three monitors, mixed sizes/scales", m.Rect(0, 0, 2880, 1620),
         [m.Rect(0, 0, 2880, 1620), m.Rect(-1920, 0, 1920, 1080), m.Rect(2880, 200, 1920, 1080)]),
    ]
    GRID = (0, 1, 125, 250, 500, 750, 999, 1000)

    @staticmethod
    def virtual_of(rects):
        left = min(r.left for r in rects)
        top = min(r.top for r in rects)
        right = max(r.right for r in rects)
        bottom = max(r.bottom for r in rects)
        return m.Rect(left, top, right - left + 1, bottom - top + 1)

    def test_percent_grid_hits_the_same_relative_place_on_every_resolution(self):
        for name, primary, rects in self.LAYOUTS:
            virtual = self.virtual_of(rects)
            with self.subTest(layout=name):
                self.assertEqual(m.to_pixels(0, 0, "percent", primary, virtual),
                                 (primary.left, primary.top), "top-left corner")
                self.assertEqual(m.to_pixels(1000, 1000, "percent", primary, virtual),
                                 (primary.right, primary.bottom), "bottom-right corner")
                self.assertEqual(m.to_pixels(500, 500, "percent", primary, virtual),
                                 (primary.left + round(0.5 * (primary.width - 1)),
                                  primary.top + round(0.5 * (primary.height - 1))), "exact centre")
                for fx in self.GRID:
                    for fy in self.GRID:
                        px, py = m.to_pixels(fx, fy, "percent", primary, virtual)
                        self.assertTrue(primary.contains(px, py), (fx, fy, px, py))
                        back = m.pixels_to_percent(px, py, primary)
                        self.assertLessEqual(abs(back[0] - fx), 1, (fx, fy, px, py, back))
                        self.assertLessEqual(abs(back[1] - fy), 1, (fx, fy, px, py, back))
                # monotonic: a larger model coordinate never lands to the left / above
                xs = [m.to_pixels(v, 500, "percent", primary, virtual)[0] for v in self.GRID]
                ys = [m.to_pixels(500, v, "percent", primary, virtual)[1] for v in self.GRID]
                self.assertEqual(xs, sorted(xs))
                self.assertEqual(ys, sorted(ys))

    def test_percent_is_physical_pixels_not_logical_ones(self):
        # 1920x1080 at 150 % Windows scaling: the mouse must use the real 1920x1080 panel, never the 1280x720
        # logical grid (the classic DPI mismatch that misses by the scale factor).
        primary = m.Rect(0, 0, 1920, 1080)
        self.assertEqual(m.to_pixels(500, 500, "percent", primary, primary), (960, 540))
        self.assertNotEqual(m.to_pixels(500, 500, "percent", primary, primary), (640, 360))

    def test_desktop_and_monitor_grids_on_multi_monitor_layouts(self):
        for name, primary, rects in self.LAYOUTS:
            virtual = self.virtual_of(rects)
            mons = [m.Monitor(i + 1, r, r == primary) for i, r in enumerate(rects)]
            with self.subTest(layout=name):
                self.assertEqual(m.to_pixels(0, 0, "desktop", primary, virtual), (virtual.left, virtual.top))
                self.assertEqual(m.to_pixels(1000, 1000, "desktop", primary, virtual),
                                 (virtual.right, virtual.bottom))
                for mon in mons:
                    self.assertEqual(m.to_pixels(0, 0, "percent", primary, virtual, monitor=mon.index, mons=mons),
                                     (mon.rect.left, mon.rect.top))
                    self.assertEqual(
                        m.to_pixels(1000, 1000, "percent", primary, virtual, monitor=mon.index, mons=mons),
                        (mon.rect.right, mon.rect.bottom))
                    self.assertEqual(m.to_pixels(500, 500, "percent", primary, virtual, monitor=mon.index, mons=mons),
                                     (mon.rect.left + round(0.5 * (mon.rect.width - 1)),
                                      mon.rect.top + round(0.5 * (mon.rect.height - 1))))

    def test_frame_space_is_exact_for_any_crop_on_any_resolution(self):
        for name, primary, _rects in self.LAYOUTS:
            with self.subTest(layout=name):
                for frac in (0.45, 0.3, 1.0):
                    width = max(320, min(primary.width, int(round(primary.width * frac))))
                    height = max(180, min(primary.height, int(round(primary.height * frac))))
                    frame = m.Rect(primary.left + (primary.width - width) // 3,
                                   primary.top + (primary.height - height) // 3, width, height)
                    with mock.patch.object(m, "last_frame_rect", lambda frame=frame: frame):
                        self.assertEqual(m.to_pixels(0, 0, "frame", primary, primary), (frame.left, frame.top))
                        self.assertEqual(m.to_pixels(1000, 1000, "frame", primary, primary),
                                         (frame.right, frame.bottom))
                        for fx, fy in ((500, 500), (250, 750), (900, 100), (1000, 0)):
                            px, py = m.to_pixels(fx, fy, "frame", primary, primary)
                            self.assertTrue(frame.contains(px, py), (name, fx, fy, px, py))
                            self.assertEqual((px, py), (frame.left + round(fx / 1000 * (frame.width - 1)),
                                                        frame.top + round(fy / 1000 * (frame.height - 1))))

    def test_sendinput_normalisation_round_trips_within_one_pixel_on_every_layout(self):
        for name, primary, rects in self.LAYOUTS:
            virtual = self.virtual_of(rects)
            payloads = []
            with self.subTest(layout=name), mock.patch.object(m, "virtual_rect", lambda v=virtual: v), \
                    mock.patch.object(m, "_send", lambda payload: payloads.append(payload) or True):
                points = [(virtual.left, virtual.top), (virtual.right, virtual.bottom),
                          (virtual.left, virtual.bottom), (primary.left, primary.top),
                          (primary.right, primary.bottom),
                          (virtual.left + virtual.width // 3, virtual.top + virtual.height // 7),
                          (virtual.left + 2 * virtual.width // 3, virtual.top + 5 * virtual.height // 6)]
                for px, py in points:
                    payloads.clear()
                    m._send_move_absolute(px, py)
                    self.assertEqual(len(payloads), 1)
                    dx, dy = payloads[0]["dx"], payloads[0]["dy"]
                    self.assertTrue(0 <= dx <= 65535 and 0 <= dy <= 65535)
                    # Windows maps the normalised value back over the virtual desktop's width-1 / height-1
                    back_x = virtual.left + round(dx * (virtual.width - 1) / 65535)
                    back_y = virtual.top + round(dy * (virtual.height - 1) / 65535)
                    self.assertLessEqual(abs(back_x - px), 1, (name, px, py, dx, back_x))
                    self.assertLessEqual(abs(back_y - py), 1, (name, px, py, dy, back_y))
                m._send_move_absolute(virtual.right, virtual.bottom)
                self.assertEqual((payloads[-1]["dx"], payloads[-1]["dy"]), (65535, 65535),
                                 "the bottom-right target must clamp to the maximum normalised value")


if __name__ == "__main__":
    unittest.main()
