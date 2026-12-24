"""The voice model without quota: change at once, come back by itself, speak up only when nothing is left."""

import datetime as dt
import unittest

import _boot  # noqa: F401
import config_loader
import live_quota
import localization

A, B = "gemini-live-1", "gemini-4-live"


class Models(unittest.TestCase):
    def setUp(self):
        self.now = [1000.0]
        self.live = live_quota.LiveModels((A, B), A, clock=lambda: self.now[0])

    def test_changes_at_once_and_comes_back_after_a_rest(self):
        self.assertEqual(self.live.refused(A), (B, None))
        self.now[0] += 600
        self.assertEqual(self.live.at_reconnect(B, "h1"), (B, "h1"))
        self.now[0] += 3000
        self.assertEqual(self.live.at_reconnect(B, "h2"), (A, None))

    def test_a_refused_return_loses_nothing(self):
        self.live.refused(A)
        self.now[0] += 3400
        self.live.at_reconnect(B, "h2")
        self.now[0] += 2
        self.assertEqual(self.live.refused(A), (B, "h2"))

    def test_an_old_session_is_not_continued(self):
        self.live.refused(A)
        self.now[0] += 3400
        self.live.at_reconnect(B, "h2")
        self.now[0] += 4000
        self.assertEqual(self.live.refused(A), (B, None))

    def test_nothing_left(self):
        self.live.refused(A)
        self.now[0] += 5
        self.assertEqual(self.live.refused(B), (None, None))
        self.assertEqual(self.live.longest_refused(), A)
        self.now[0] += 60
        self.assertEqual(self.live.refused(A), (None, None))
        self.assertEqual(self.live.longest_refused(), B)

    def test_the_chosen_model_is_the_second_one(self):
        self.live.prefer(B)
        self.assertEqual(self.live.at_reconnect(B, "h"), (B, "h"))
        self.assertEqual(self.live.refused(B), (A, None))


class Reset(unittest.TestCase):
    def test_midnight_in_california(self):
        kyiv, summer = dt.timezone(dt.timedelta(hours=2)), dt.timezone(dt.timedelta(hours=3))
        for now, expected in (((2026, 12, 24, 3, 11, kyiv), (24, 10)), ((2026, 12, 24, 10, 1, kyiv), (25, 10)),
                              ((2026, 7, 1, 12, 0, summer), (2, 10))):
            *when, zone = now
            reset = live_quota.daily_reset(dt.datetime(*when, tzinfo=zone))
            self.assertEqual((reset.day, reset.hour, reset.minute), (*expected, 0))


class Texts(unittest.TestCase):
    def test_what_is_a_quota_error(self):
        quota = config_loader.is_quota_error
        self.assertTrue(quota("1011 None. You exceeded your current quota, please check your plan and billing details."))
        self.assertTrue(quota("429 RESOURCE_EXHAUSTED"))
        self.assertFalse(quota("1011 None. Deadline expired before operation could complete."))
        self.assertFalse(quota("503 This model is currently experiencing high demand"))

    def test_every_language(self):
        for lang in ("en", "ru", "uk", "es", "zh", "hi", "fr", "de"):
            text = localization._("live_quota_text", lang, time="10:00")
            self.assertIn("10:00", text, lang)
            self.assertNotEqual(localization._("live_quota_title", lang), "live_quota_title")


if __name__ == "__main__":
    unittest.main()
