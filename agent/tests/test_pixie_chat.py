"""The chat with Pixie (pixie_chat.py): the message store shared by the Live loop and the panel's chat window,
its texts, and the small UI rules that came with it (free Gemini key, no "mic on/off" mode in the settings)."""

import _boot  # noqa: F401

import unittest

import localization as loc
import pixie_chat

LANGS = ("en", "ru", "uk", "es", "zh", "hi", "fr", "de")


class ChatStoreTest(unittest.TestCase):
    def setUp(self):
        pixie_chat.clear()
        pixie_chat.take_outgoing()

    def test_voice_chunks_stream_into_one_bubble_per_speaker(self):
        pixie_chat.note_user("Поставь ")
        pixie_chat.note_user("куб")
        pixie_chat.note_pixie("Го")
        pixie_chat.note_pixie("тово")
        _version, msgs = pixie_chat.snapshot()
        self.assertEqual([(m["who"], pixie_chat.display_text(m["text"])) for m in msgs],
                         [("user", "Поставь куб"), ("pixie", "Готово")])
        self.assertFalse(msgs[0]["open"], "a new speaker closes the previous bubble")
        self.assertTrue(msgs[1]["open"])

    def test_turn_end_starts_a_new_bubble(self):
        pixie_chat.note_pixie("one")
        pixie_chat.end_turn()
        pixie_chat.note_pixie("two")
        _version, msgs = pixie_chat.snapshot()
        self.assertEqual([m["text"] for m in msgs], ["one", "two"])

    def test_typed_message_is_shown_and_queued(self):
        self.assertFalse(pixie_chat.submit("   "))
        self.assertTrue(pixie_chat.submit("  make   it red "))
        _version, msgs = pixie_chat.snapshot()
        self.assertEqual(msgs[-1], {"who": "user", "text": "make it red", "open": False, "typed": True})
        self.assertEqual(pixie_chat.take_outgoing(), ["make it red"])
        self.assertEqual(pixie_chat.take_outgoing(), [])

    def test_unsent_messages_are_requeued_in_order(self):
        pixie_chat.submit("a")
        pixie_chat.submit("b")
        items = pixie_chat.take_outgoing()
        pixie_chat.submit("c")
        pixie_chat.requeue(items)
        self.assertEqual(pixie_chat.take_outgoing(), ["a", "b", "c"])

    def test_history_is_capped(self):
        for i in range(pixie_chat.MAX_MESSAGES + 30):
            pixie_chat.submit(f"m{i}")
        _version, msgs = pixie_chat.snapshot()
        self.assertEqual(len(msgs), pixie_chat.MAX_MESSAGES)
        self.assertEqual(msgs[-1]["text"], f"m{pixie_chat.MAX_MESSAGES + 29}")

    def test_version_changes_with_every_update(self):
        v0, _ = pixie_chat.snapshot()
        pixie_chat.note_user("x")
        v1, _ = pixie_chat.snapshot()
        pixie_chat.end_turn()
        v2, _ = pixie_chat.snapshot()
        self.assertLess(v0, v1)
        self.assertLess(v1, v2)


class ChatWiringTest(unittest.TestCase):
    def test_main_feeds_the_chat_and_sends_typed_messages(self):
        import pathlib
        src = (pathlib.Path(pixie_chat.__file__).parent / "main.py").read_text(encoding="utf-8")
        self.assertIn("pixie_chat.note_user(heard.text)", src)
        self.assertIn("pixie_chat.note_pixie(said.text)", src)
        self.assertIn("pixie_chat.end_turn()", src)
        self.assertIn("typed_chat_sender(session, stop_event)", src)
        self.assertIn("REPLY.typed()", src)


class TextsTest(unittest.TestCase):
    def test_chat_and_free_key_texts_in_every_language(self):
        for lang in LANGS:
            for key in ("chat_placeholder", "chat_you", "chat_empty", "pill_chat_open",
                        "free_badge", "free_key_note", "live_model_free"):
                value = loc.UI_LOCALIZATION[lang].get(key, "")
                self.assertTrue(value.strip(), f"{lang}.{key} is missing")
            # the badge is a short capsule; the note is one short sentence
            self.assertLessEqual(len(loc._("free_badge", lang)), 12, lang)
            self.assertLessEqual(len(loc._("free_key_note", lang)), 120, lang)

    def test_settings_no_longer_offer_the_mic_toggle_mode(self):
        # Read as text: CI runs stdlib-only, without customtkinter for onboarding.py to import.
        import pathlib
        src = (pathlib.Path(pixie_chat.__file__).parent / "onboarding.py").read_text(encoding="utf-8")
        body = src.split("def _build_field_voice_input", 1)[1].split("\n    def ", 1)[0]
        self.assertIn('order = ("free", "ptt")', body)


if __name__ == "__main__":
    unittest.main()
