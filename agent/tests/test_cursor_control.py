"""Cursor control: which control is meant, what needs a spoken yes, what is refused, how it is installed."""

from __future__ import annotations

import _boot  # noqa: F401  (first)

import array
import hashlib
import io
import json
import re
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import cursor_engine as ce
import cursor_setup
import icon_detector
import localization
import promise_watch
import screen_targets as st


def el(name, kind="button", rect=(0, 0, 100, 30), **more):
    return {"name": name, "kind": kind, "rect": rect, "source": "uia", "enabled": True, "hwnd": 7, **more}


class Matching(unittest.TestCase):
    def best(self, target, *names):
        items = [el(n, rect=(i * 200, 0, i * 200 + 100, 30)) for i, n in enumerate(names)]
        chosen, close = st.decide(st.rank(target, items))
        return chosen["name"] if chosen else [c["name"] for c in close]

    def test_same_words_other_language_case_ending_and_shortcut(self):
        self.assertEqual(self.best("кнопка Сохранить", "Save", "Cancel"), "Save")
        self.assertEqual(self.best("save", "Сохранить", "Отмена"), "Сохранить")
        self.assertEqual(self.best("настройку", "Настройка", "Вид"), "Настройка")
        self.assertEqual(self.best("сохранить", "&Save\tCtrl+S", "Save As..."), "&Save\tCtrl+S")
        self.assertEqual(self.best("поиск", "Search", "Settings"), "Search")

    def test_exact_name_beats_a_longer_one(self):
        self.assertEqual(self.best("сохранить", "Сохранить как", "Сохранить", "Сохранить все"), "Сохранить")

    def test_a_caption_is_no_rival_of_its_control(self):
        slider = el("Громкость", "slider", rect=(200, 0, 400, 20))
        self.assertIs(st.decide(st.rank("ползунок громкость", [el("Громкость", "text"), slider]))[0], slider)

    def test_equal_ones_are_not_guessed(self):
        self.assertEqual(self.best("применить", "Применить", "Применить"), ["Применить", "Применить"])

    def test_nothing_similar_is_nothing(self):
        self.assertEqual(self.best("фиолетовый жираф", "Save", "Файл", "OK"), [])
        self.assertEqual(self.best("да", "Дата", "Удалить"), [])

    def test_a_label_inside_its_button_is_one_target(self):
        items = [el("Play", rect=(0, 0, 100, 30)), el("Play", "text", rect=(30, 5, 70, 25))]
        self.assertEqual(st.decide(st.rank("play", items))[0]["kind"], "button")

    def test_ocr_line_is_cut_into_captions(self):
        line = [("File", (0, 0, 30, 12)), ("Edit", (60, 0, 30, 12)), ("Save", (120, 0, 30, 12)), ("all", (155, 0, 15, 12))]
        whole = [p["name"] for p in ce.phrases([line]) if p["extra"] == 0]
        self.assertEqual(sorted(whole), ["Edit", "File", "Save all"])


class Danger(unittest.TestCase):
    def test_serious_names(self):
        for name, kind in (("Удалить", "delete"), ("Delete forever", "delete"), ("Оплатить 500 ₽", "pay"), ("Buy now", "pay"),
                           ("Отправить", "send"), ("Publish", "send"), ("Не сохранять", "discard"), ("Shut down", "power"),
                           ("Format disk", "format"), ("Löschen", "delete"), ("支付", "pay")):
            self.assertEqual(st.danger(name), kind, name)

    def test_ordinary_names(self):
        for name in ("Сохранить", "Open", "Compile", "Настройки", "Format text", "Play", "Да", "Search", "Repost history"):
            self.assertEqual(st.danger(name), "", name)

    def test_yes_means_what_the_dialog_asks(self):
        self.assertEqual(st.danger("Да", "Удалить навсегда?"), "delete")
        self.assertEqual(st.danger("OK", "Файл сохранён"), "")

    def test_spoken_answers(self):
        for words in ("да", "Да, удаляй", "ага давай", "yes please", "sí", "はい", "हाँ"):
            self.assertTrue(st.is_yes(words), words)
        for words in ("", "нет", "не надо", "да нет, стой", "подожди", "no", "yes... no wait", "удали файл", "नहीं"):
            self.assertFalse(st.is_yes(words), words)

    def test_private_windows(self):
        self.assertTrue(st.is_private_window("KeePassXC.exe"))
        self.assertTrue(st.is_private_window(r"C:\x\1Password.exe"))
        self.assertTrue(st.is_private_window("explorer.exe", "Диспетчер учётных данных"))
        self.assertFalse(st.is_private_window("notepad.exe", "пароли.txt"))


class Ghost:
    def __init__(self):
        self.states = []

    def visible(self):
        return False

    def go(self, x, y, state="move", start=None, took=None):
        self.states.append(state)
        return 0.0

    def show(self, state):
        self.states.append(state)


class Engine(unittest.TestCase):
    """The decisions, with Windows replaced by fakes: no real click happens."""

    def setUp(self):
        self.words, self.pressed = "", []
        self.engine = ce.CursorEngine(type_text=lambda t: self.pressed.append(("text", t)) or "✅",
                                      press_key=lambda k: self.pressed.append(("key", k)) or "✅",
                                      words_since=lambda _t: self.words, ghost=Ghost())
        self.controls = []
        e = self.engine
        for target, name, value in (
                (e, "_window", lambda name: 7), (e, "_surfaces", lambda h: [h]), (e, "_controls", lambda s: self.controls),
                (e, "_snapshot", lambda item: {}), (e, "_changed", lambda *a: "its state changed"),
                (e, "_press", lambda item: self.pressed.append(item["name"]) or "control"), (e, "_hands_off", lambda: None),
                (e, "_picture", lambda s: (None, (0, 0))), (e, "_captions", lambda *a: ([], [])),
                (e, "_icon", lambda *a: None), (e, "_password_focused", lambda: False), (e, "_watch_escape", lambda: None),
                (e, "_mouse", lambda item, *a, **k: self.pressed.append(("mouse", item["name"]))),
                (ce.win_apps, "window_rect", lambda h: (0, 0, 400, 300)), (ce.win_apps, "_title", lambda h: "Test"),
                (ce.win_apps, "_exe", lambda p: "test.exe"), (ce.win_apps, "window_pid", lambda h: 1),
                (ce.win_apps, "_pid", lambda h: 1), (ce, "_pointer", lambda: (0, 0)),
                (ce.win_display, "primary_rect", lambda: mock.Mock(width=1920, height=1080)),
                (ce, "user32", mock.Mock(GetForegroundWindow=lambda: 7))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def do(self, **args):
        try:
            return self.engine._do(args)
        except ce.Refusal as exc:
            return str(exc)

    def test_press(self):
        self.controls = [el("Сохранить")]
        self.assertTrue(self.do(target="save").startswith("✅"))
        self.assertEqual(self.pressed, ["Сохранить"])

    def test_no_change_is_never_a_success(self):
        self.controls = [el("Сохранить")]
        with mock.patch.object(self.engine, "_changed", lambda *a: ""):
            self.assertTrue(self.do(target="сохранить").startswith("⚠️"))

    def test_serious_action_needs_a_spoken_yes(self):
        self.controls = [el("Удалить")]
        self.assertIn("CONFIRM FIRST", self.do(target="удалить"))
        self.assertIn("CONFIRM FIRST", self.do(target="удалить", confirmed=True))     # the model says yes, the user nothing
        self.words = "нет"
        self.assertIn("CONFIRM FIRST", self.do(target="удалить", confirmed=True))
        self.words = "да"
        self.assertTrue(self.do(target="удалить", confirmed=True).startswith("✅"))
        self.assertEqual(self.pressed, ["Удалить"])
        self.assertIn("CONFIRM FIRST", self.do(target="удалить", confirmed=True))     # one yes = one press

    def test_a_yes_for_one_button_does_not_open_another(self):
        self.controls = [el("Удалить"), el("Оплатить", rect=(200, 0, 300, 30))]
        self.do(target="удалить")
        self.words = "да"
        self.assertIn("CONFIRM FIRST", self.do(target="оплатить", confirmed=True))
        self.assertEqual(self.pressed, [])

    def test_yes_in_a_dialog_about_deleting(self):
        self.controls = [el("Да"), el("Удалить навсегда?", "text", rect=(0, 100, 200, 120))]
        self.assertIn("CONFIRM FIRST", self.do(target="да"))

    def test_password_field_and_disabled_button(self):
        self.controls = [el("Пароль", "field", password=True), el("Далее", rect=(0, 50, 90, 80), enabled=False)]
        self.assertIn("password field", self.do(target="пароль", action="type", text="x"))
        self.assertIn("greyed out", self.do(target="далее"))
        self.assertEqual(self.pressed, [])

    def test_enter_in_a_messenger_is_sending(self):
        self.controls = [el("Сообщение", "document")]
        with mock.patch.object(ce.win_apps, "_exe", lambda p: "Telegram.exe"):
            self.assertIn("CONFIRM FIRST", self.do(target="сообщение", action="type", text="привет", enter=True))
        self.assertEqual(self.pressed, [])

    def test_choice_by_number(self):
        self.controls = [el("OK"), el("OK", rect=(300, 200, 380, 230))]
        self.assertIn("2) button «OK», bottom right", self.do(target="ok"))
        self.assertTrue(self.do(target="ok", number=2).startswith("✅"))

    # ------------------------------------------------------------ drag-and-drop
    def drag(self, changed="it is no longer in its old place", **args):
        e, carried = self.engine, []
        with mock.patch.object(e, "_carry", lambda a, b: carried.append((a, b))), \
                mock.patch.object(e, "_dragged", lambda *a: changed), mock.patch.object(ce, "_at", lambda h, p: True), \
                mock.patch.object(ce, "_is_shell", lambda h: False), mock.patch.object(e, "_front", lambda h: None), \
                mock.patch.object(e, "_window", lambda name: 8 if name == "другое" else 7), \
                mock.patch.object(ce.win_apps, "_class", lambda h: "Test"):
            return self.do(action="drag", **args), carried

    def test_drag_onto_a_folder(self):
        self.controls = [el("отчет", "item"), el("Архив", "item", rect=(0, 100, 100, 130))]
        answer, carried = self.drag(target="файл отчет.txt", to="папка Архив")
        self.assertTrue(answer.startswith("✅"), answer)
        self.assertEqual(carried, [((50, 15), (50, 115))])
        self.assertEqual(self.drag(target="отчет", to="Архив", place="below")[1], [((50, 15), (50, 125))])

    def test_drag_without_a_result_is_not_a_success(self):
        self.controls = [el("отчет", "item"), el("Архив", "item", rect=(0, 100, 100, 130))]
        self.assertTrue(self.drag(changed="", target="отчет", to="Архив")[0].startswith("⚠️"))

    def test_drag_needs_a_place(self):
        self.controls = [el("отчет", "item")]
        for args in ({}, {"to": "отчет"}, {"to": "жираф"}, {"direction": "sideways"}, {"to": "отчет", "place": "inside"}):
            answer, carried = self.drag(target="отчет", **args)
            self.assertTrue(answer.startswith("❌"), answer)
            self.assertEqual(carried, [])

    def test_drag_by_direction_stays_in_the_window(self):
        self.controls = [el("Слой", "item")]
        self.assertEqual(self.drag(target="слой", direction="right", amount=50)[1], [((50, 15), (250, 15))])
        self.assertEqual(self.drag(target="слой", direction="up")[1], [((50, 15), (50, 4))])

    def test_dropping_into_the_bin_or_a_messenger_needs_a_yes(self):
        self.controls = [el("отчет", "item"), el("Корзина", "item", rect=(0, 100, 100, 130))]
        answer, carried = self.drag(target="отчет", to="корзина")
        self.assertIn("CONFIRM FIRST", answer)
        self.words = "да"
        self.assertEqual(len(self.drag(target="отчет", to="корзина", confirmed=True)[1]), 1)
        self.words = ""
        with mock.patch.object(ce.win_apps, "_exe", lambda p: "Telegram.exe"), \
                mock.patch.object(self.engine, "_free_spot", lambda *a: (300, 200)):
            answer, carried = self.drag(target="отчет", to_window="другое")
        self.assertIn("sending", answer)
        self.assertEqual(carried, [])

    def test_two_choices_in_one_drag(self):
        self.controls = [el("Слой", "item"), el("Слой", "item", rect=(0, 50, 100, 80)),
                         el("Группа", "item", rect=(0, 100, 100, 130)), el("Группа", "item", rect=(0, 150, 100, 180))]
        self.assertIn("2 controls fit «слой»", self.drag(target="слой", to="группа")[0])
        self.assertIn("2 controls fit «группа»", self.drag(target="слой", to="группа", number=2)[0])
        self.assertEqual(self.drag(target="слой", to="группа", number=1)[1], [((50, 65), (50, 115))])

    def test_a_row_is_held_by_its_name(self):
        row = mock.Mock(rect=(174, 159, 772, 183))
        item = el("Архив", "item", rect=(274, 159, 872, 183), item=row,
                  around=[el("Имя", "field", rect=(196, 162, 432, 181)), el("Тип", "field", rect=(576, 162, 696, 181))])
        self.assertEqual(ce._grip(item), (302, 171))

    def test_slider_knob(self):
        self.assertEqual(ce._slider_point((0, 0, 316, 16), (50, 0, 100)), (158, 8))
        self.assertEqual(ce._slider_point((0, 0, 316, 16), (0, 0, 100)), (8, 8))
        self.assertEqual(ce._slider_point((0, 0, 16, 316), (100, 0, 100)), (8, 8))

    def test_an_interrupted_drag_goes_back_and_lets_go(self):
        for interrupt in ("user", "stop"):
            at, sent, moves, count = [(0, 0)], [], [], [0]

            def move(x, y):
                at[0] = (x, y)
                moves.append((x, y))
                count[0] += 1
                if count[0] == 4:
                    if interrupt == "user":
                        self.engine._check_stop = lambda: at.__setitem__(0, (900, 900))
                    else:
                        self.engine.stop()
            with mock.patch.object(ce, "_move", move), mock.patch.object(ce, "_pointer", lambda: at[0]), \
                    mock.patch.object(ce, "_send", lambda flag, *a, **k: sent.append(flag)):
                with self.assertRaises(ce.Refusal):
                    self.engine._carry((10, 10), (300, 200))
            self.assertEqual(moves[-1], (10, 10))
            self.assertEqual(sent, list(ce._BUTTONS["left"]))
            self.engine.__dict__.pop("_check_stop", None)

    def test_escape_twice_stops_until_the_user_speaks(self):
        self.controls = [el("Сохранить")]
        self.engine.stop()
        self.assertIn("STOPPED", self.do(target="сохранить"))
        self.engine.new_request()
        self.assertTrue(self.do(target="сохранить").startswith("✅"))

    def test_not_found_lists_what_is_there(self):
        self.controls = [el("Файл", "menu item")]
        answer = self.do(target="жираф")
        self.assertTrue(answer.startswith("❌"))
        self.assertIn("Файл", answer)

    def test_switched_off(self):
        self.engine.enabled = lambda: "❌ off"
        self.assertEqual(self.engine.run({"target": "x"}), "❌ off")


class Escape(unittest.TestCase):
    def test_two_presses_within_the_gap(self):
        engine, now, state = ce.CursorEngine(ghost=Ghost()), [100.0], [0]
        with mock.patch.object(ce, "user32", mock.Mock(GetAsyncKeyState=lambda vk: state[0])), \
                mock.patch.object(ce.time, "monotonic", lambda: now[0]):
            def press(at):
                now[0] = at
                state[0] = 0x8000
                engine._watch_escape()
                engine._watch_escape()                      # held for two ticks: still one press
                state[0] = 0
                engine._watch_escape()
            press(100.0)
            press(102.0)
            self.assertEqual(engine._stop_at, 0.0)
            press(102.4)
            self.assertGreater(engine._stop_at, 0)


class WordsSince(unittest.TestCase):
    def test_the_answer_is_not_mixed_with_the_request(self):
        now = [10.0]
        watch = promise_watch.PromiseWatch(clock=lambda: now[0])
        watch.user_spoke("да, удали файл")
        watch.close_phrase()
        self.assertEqual(watch.words_since(10.0), "")
        now[0] = 14.0
        watch.user_spoke("да ")
        watch.user_spoke("конечно")
        self.assertEqual(watch.words_since(10.0), "да конечно")


class Detector(unittest.TestCase):
    def test_letterbox(self):
        scale, w, h, cw, ch = icon_detector.letterbox_size(1920, 1040, 1280)
        self.assertEqual((w, h, cw, ch), (1280, 693, 1280, 704))
        self.assertEqual(icon_detector.letterbox_size(400, 300, 1280)[0], 1.0)

    def test_decode(self):
        outputs = []
        for stride in icon_detector.STRIDES:
            cells = (64 // stride) ** 2
            outputs += [array.array("f", [-20.0] * cells), array.array("f", [1.0] * cells * 4)]
        outputs[0][9], outputs[0][10] = 3.0, 2.0            # x=1,y=1 and its neighbour: 50 % overlap is kept, not more
        outputs[1][10] = 1.9                                # the second box reaches left over the first
        found = icon_detector.decode(outputs, 64, 64)
        self.assertEqual(found[0][1], (4.0, 4.0, 20.0, 20.0))
        self.assertEqual(len(found), 1)


class Reply(io.BytesIO):
    status = 200


class Setup(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(dir=_boot.TMP_ROOT))
        wheel = io.BytesIO()
        with zipfile.ZipFile(wheel, "w") as z:
            for name in cursor_setup._FROM_WHEEL:
                z.writestr(name, name)
        self.files = {"m": b"model" * 1000, "r": wheel.getvalue()}
        for item, key in ((cursor_setup.MODEL, "m"), (cursor_setup.RUNTIME, "r")):
            data = self.files[key]
            patcher = mock.patch.dict(item, url="https://x/" + key, size=len(data), sha256=hashlib.sha256(data).hexdigest())
            patcher.start()
            self.addCleanup(patcher.stop)
        self.ranges = []

    def opener(self, request, timeout=0):
        data, asked = self.files[request.full_url[-1]], request.get_header("Range")
        self.ranges.append(asked)
        reply = Reply(data[int(re.search(r"\d+", asked).group()):] if asked else data)
        reply.status = 206 if asked else 200
        return reply

    def run_it(self, opener=None):
        installer = cursor_setup.Installer(self.base, opener=opener or self.opener, sleep=lambda s: None)
        installer.start()
        installer._thread.join(10)
        return installer

    def test_installs_and_is_ready(self):
        self.assertFalse(cursor_setup.is_installed(self.base))
        self.assertEqual(self.run_it().snapshot()["state"], "ready")
        self.assertTrue(cursor_setup.is_installed(self.base))
        self.assertIn("MIT License", (self.base / "NOTICE.txt").read_text(encoding="utf-8"))

    def test_goes_on_where_it_stopped(self):
        (self.base / "pixie-icon-detector.onnx.part").write_bytes(self.files["m"][:1234])
        self.assertEqual(self.run_it().snapshot()["state"], "ready")
        self.assertIn("bytes=1234-", self.ranges)

    def test_a_damaged_file_is_never_used(self):
        bad = dict(self.files, m=b"x" * len(self.files["m"]))
        with mock.patch.object(self, "files", bad):
            snap = self.run_it().snapshot()
        self.assertEqual((snap["state"], snap["error"]), ("error", "network"))
        self.assertFalse((self.base / "pixie-icon-detector.onnx").exists())

    def test_no_connection(self):
        def fail(*_a, **_k):
            raise OSError("offline")
        self.assertEqual(self.run_it(fail).snapshot()["error"], "network")

    def test_time_left(self):
        now = [0.0]
        eta = cursor_setup.Eta(clock=lambda: now[0])
        self.assertIsNone(eta.left(0, 100))
        now[0] = 2.0
        self.assertAlmostEqual(eta.left(20, 100), 8.0)
        self.assertEqual([cursor_setup.minutes_left(v) for v in (None, 20, 61, 200)], [-1, 0, 1, 3])

    def test_the_published_model_is_pinned(self):
        self.doCleanups()
        self.assertRegex(cursor_setup.MODEL["sha256"], r"^[0-9a-f]{64}$")
        self.assertGreater(cursor_setup.MODEL["size"], 50_000_000)


class Texts(unittest.TestCase):
    def test_every_language_has_every_line(self):
        english = localization._CURSOR["en"]
        for lang, texts in localization._CURSOR.items():
            self.assertEqual(set(texts), set(english), lang)
            for key, text in texts.items():
                self.assertEqual(re.findall(r"{\w+}", text), re.findall(r"{\w+}", english[key]), (lang, key))
        self.assertEqual(set(localization._CURSOR), set(localization._OPENCODE_MODEL))


if __name__ == "__main__":
    unittest.main()
