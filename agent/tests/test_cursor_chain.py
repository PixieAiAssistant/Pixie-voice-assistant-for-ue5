"""Several cursor actions in one call, and the watcher that sees an unfinished request."""

import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import _boot  # noqa: F401
import cursor_engine as ce
import promise_watch
import screen_targets
import test_cursor_control as base
import turn_state

el = base.el


class Chain(unittest.TestCase):
    def setUp(self):
        base.Engine.setUp(self)
        self.controls = [el("Поиск", "field"), el("Видео", "tab", rect=(100, 0, 190, 30)), el("Кот", "link", rect=(0, 60, 90, 90))]
        field = mock.Mock(focus=lambda: True)
        self.controls[0]["item"], self.controls[0]["source"] = field, "uia"
        for target, name, value in ((self.engine, "_one", self.one), (self.engine, "_fresh", lambda item: True),
                                    (ce, "SETTLE_SECONDS", 0.5)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def one(self, args, timeout=0):
        try:
            return self.engine._do(args)
        except ce.Refusal as exc:
            return str(exc)

    def run_steps(self, *steps, **args):
        return self.engine.run(dict(args, steps=list(steps)))

    def test_all_in_order(self):
        answer = self.run_steps({"action": "type", "target": "поиск", "text": "секрет", "enter": True}, {"target": "видео"},
                                {"target": "кот"})
        self.assertTrue(answer.startswith("✅ All 3 steps"), answer)
        self.assertEqual(self.pressed, [("text", "секрет"), ("key", "enter"), "Видео", "Кот"])
        self.assertNotIn("секрет", answer)

    def test_stops_at_the_first_failure_and_says_what_is_left(self):
        answer = self.run_steps({"target": "видео"}, {"target": "жираф"}, {"target": "кот"})
        self.assertTrue(answer.startswith("❌"), answer)
        self.assertIn("ended at step 2", answer)
        self.assertIn("NOT done: 2) click «жираф»; 3) click «кот»", answer)
        self.assertEqual(self.pressed, ["Видео"])

    def test_a_serious_step_waits_for_a_yes_and_the_rest_follows(self):
        self.controls.append(el("Отправить", rect=(200, 200, 290, 230)))
        answer = self.run_steps({"target": "кот"}, {"target": "отправить", "confirmed": True}, {"target": "видео"})
        self.assertTrue(answer.startswith("⛔ CONFIRM FIRST"), answer)
        self.assertEqual(self.pressed, ["Кот"])
        self.words = "да"
        answer = self.run_steps({"target": "отправить", "confirmed": True}, {"target": "видео"})
        self.assertTrue(answer.startswith("✅"), answer)
        self.assertEqual(self.pressed, ["Кот", "Отправить", "Видео"])

    def test_one_yes_does_not_cover_a_later_step(self):
        self.controls += [el("Отправить", rect=(200, 200, 290, 230)), el("Удалить", rect=(0, 200, 90, 230))]
        self.run_steps({"target": "отправить"}, {"target": "удалить"})
        self.words = "да"
        answer = self.run_steps({"target": "отправить"}, {"target": "удалить", "confirmed": True}, confirmed=True)
        self.assertIn("CONFIRM FIRST", answer)
        self.assertEqual(self.pressed, ["Отправить"])

    def hear(self, words, after=0.0):
        """The user speaks while the first step runs."""
        def press(item):
            self.pressed.append(item["name"])
            self.engine.new_request(words)
            return "control"
        return mock.patch.object(self.engine, "_press", press), mock.patch.object(ce, "LATE_WORDS", after)

    def test_stop_said_in_the_middle(self):
        a, b = self.hear("Пикси, стоп", after=9.0)
        with a, b:
            answer = self.run_steps({"target": "видео"}, {"target": "кот"})
        self.assertTrue(answer.startswith("⛔ STOPPED"), answer)
        self.assertEqual(self.pressed, ["Видео"])

    def test_other_words_pause_but_the_tail_of_the_request_does_not(self):
        a, b = self.hear("нет, лучше собаку", after=-1.0)
        with a, b:
            self.assertTrue(self.run_steps({"target": "видео"}, {"target": "кот"}).startswith("⚠️ PAUSED"))
        a, b = self.hear("про кота", after=9.0)
        with a, b:
            self.assertTrue(self.run_steps({"target": "видео"}, {"target": "кот"}).startswith("✅"))

    def test_escape_is_not_forgotten_when_the_user_speaks(self):
        def press(item):
            self.engine.stop()
            self.engine.new_request("угу")
            return "control"
        with mock.patch.object(self.engine, "_press", press):
            self.assertIn("STOPPED", self.run_steps({"target": "видео"}, {"target": "кот"}))
        self.engine.new_request("ещё раз")
        self.assertTrue(self.run_steps({"target": "видео"}, {"target": "кот"}).startswith("✅"))

    def test_nothing_is_typed_after_a_press_without_effect(self):
        with mock.patch.object(self.engine, "_changed", lambda *a: ""):
            answer = self.run_steps({"target": "видео"}, {"action": "type", "text": "x"})
            self.assertIn("wrong place", answer)
            self.assertEqual(self.pressed, ["Видео"])
            # A named control is found again, so going on is safe; the answer does not promise success.
            self.assertTrue(self.run_steps({"target": "видео"}, {"target": "кот"}).startswith("⚠️ All 2"))

    def test_waits_for_what_the_step_before_opens(self):
        looks = [0]

        def controls(_surfaces):
            looks[0] += 1
            page = [el(f"строка {n}", "text", rect=(0, 40 * n, 50, 40 * n + 20)) for n in range(6 * min(looks[0], 3))]
            return page + ([el("Готово", rect=(300, 0, 390, 30))] if looks[0] >= 4 else [])
        with mock.patch.object(self.engine, "_controls", controls), mock.patch.object(ce, "SETTLE_SECONDS", 5.0):
            self.assertTrue(self.one({"target": "готово", "_patient": True}).startswith("✅"))

    def test_a_window_at_rest_is_not_waited_for_but_a_loading_one_is(self):
        def seconds():
            started = time.monotonic()
            self.assertTrue(self.one({"target": "жираф", "_patient": True}).startswith("❌"))
            return time.monotonic() - started
        with mock.patch.object(ce, "SETTLE_SECONDS", 2.0), mock.patch.object(ce, "REST_SECONDS", 0.4):
            self.assertLess(seconds(), 1.4)
            self.controls.append(el("Загрузка…", "text", rect=(0, 200, 90, 220)))
            self.assertGreater(seconds(), 1.9)

    def test_a_single_action_is_as_before(self):
        with mock.patch.object(self.engine, "_settled", side_effect=AssertionError):
            self.assertTrue(self.engine.run({"target": "жираф"}).startswith("❌ «жираф»"))
            self.assertTrue(self.engine.run({"target": "видео", "steps": []}).startswith("✅ Pressed"))

    def test_key(self):
        self.assertTrue(self.one({"action": "key", "text": "Ctrl+T"}).startswith("✅"))
        with mock.patch.object(ce.win_apps, "_exe", lambda p: "Telegram.exe"):
            self.assertIn("CONFIRM FIRST", self.one({"action": "key", "text": "enter"}))
        self.assertEqual(self.pressed, [("key", "ctrl+t")])

    def test_bad_steps(self):
        self.assertTrue(self.engine.run({"steps": "x"}).startswith("❌"))
        self.assertTrue(self.engine.run({"steps": ["x", "y"]}).startswith("❌"))
        self.assertTrue(self.engine.run({"steps": [{"target": "видео"}] * 13}).startswith("❌ At most"))
        self.assertEqual(self.pressed, [])


class Sending(unittest.TestCase):
    """Enter that sends something needs a spoken yes, in a program and on a site; Enter in a search does not."""

    def setUp(self):
        base.Engine.setUp(self)

    one = Chain.one

    def at(self, exe, title):
        for name, value in (("_exe", exe), ("_title", title)):
            patcher = mock.patch.object(ce.win_apps, name, lambda _p, value=value: value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_which_fields_send(self):
        for exe, title, field, sends in (
                ("firefox.exe", "Telegram Web — Mozilla Firefox", "Сообщение", True), ("firefox.exe", "Telegram Web", "", True),
                ("firefox.exe", "Telegram Web", "Поиск", False), ("telegram.exe", "Богдаша", "Search", False),
                ("firefox.exe", "Telegram Web", "Найдите в Google или введите адрес", False), ("telegram.exe", "Богдаша", "", True),
                ("chrome.exe", "Кот - YouTube", "Введите комментарий", True), ("chrome.exe", "Кот - YouTube", "Введите запрос", False),
                ("chrome.exe", "ChatGPT", "Message ChatGPT", False), ("unrealeditor.exe", "BP_Door", "Comment", False),
                ("notepad.exe", "Сообщение.txt", "Сообщение", False)):
            with mock.patch.object(ce.win_apps, "_exe", lambda _p, e=exe: e), mock.patch.object(ce.win_apps, "_title", lambda _h, t=title: t):
                self.assertEqual(self.engine._sends(7, field), sends, (exe, title, field))

    def test_a_web_messenger_asks_and_the_yes_is_for_this_text(self):
        self.at("firefox.exe", "Telegram Web")
        self.controls = [el("Сообщение", "field", item=mock.Mock(focus=lambda: True))]
        with mock.patch.object(self.engine, "_focused", lambda: None):
            say = {"action": "type", "target": "сообщение", "text": "привет", "enter": True}
            self.assertIn("CONFIRM FIRST", self.one(say))
            self.assertEqual(self.pressed, [])
            self.words = "да"
            self.assertIn("CONFIRM FIRST", self.one(dict(say, text="другое", confirmed=True)))
            self.one(say)
            self.assertTrue(self.one(dict(say, confirmed=True)).startswith("✅"))
        self.assertEqual([p for p in self.pressed if p[0] in ("text", "key")], [("text", "привет"), ("key", "enter")])

    def test_the_plain_key_tool_is_no_way_around(self):
        self.at("firefox.exe", "Telegram Web")
        with mock.patch.object(self.engine, "_focused", lambda: el("Сообщение", "field")), mock.patch.object(self.engine, "_one", self.one):
            self.assertIn("CONFIRM FIRST", self.engine.before_enter("enter", True))
            self.words = "да"
            self.assertEqual(self.engine.before_enter("enter", True), "")
            self.assertEqual(self.engine.before_enter("ctrl+t", False), "")

    def test_the_paper_plane_is_sending(self):
        self.at("firefox.exe", "Telegram Web")
        plane = dict(el("бумажный самолётик", "icon"), source="icon")
        self.assertEqual(self.engine._risk("самолётик", plane, 7), "send")


class Typing(unittest.TestCase):
    """«Typed» only with a proof."""

    def setUp(self):
        base.Engine.setUp(self)
        patcher = mock.patch.object(self.engine, "_focused", lambda: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    one = Chain.one

    def test_nothing_appeared(self):
        with mock.patch.object(self.engine, "_changed", lambda *a: ""):
            answer = self.one({"action": "type", "text": "привет", "enter": True})
        self.assertTrue(answer.startswith("❌ NOT TYPED"), answer)
        self.assertNotIn(("key", "enter"), self.pressed)

    def test_the_field_tells_it(self):
        field = {"text": ""}
        engine = self.engine
        engine.type_text = lambda t: field.update(text=t) or "✅"
        engine.press_key = lambda k: field.update(text="") or "✅"
        with mock.patch.object(engine, "_changed", lambda *a: ""), mock.patch.object(engine, "_content", lambda f: field["text"]):
            self.assertIn("the text is in the field", self.one({"action": "type", "text": "привет"}))
            field["text"] = ""
            self.assertIn("the field is empty again", self.one({"action": "type", "text": "привет", "enter": True}))

    def test_enter_without_an_effect_is_not_a_reason_to_type_again(self):
        looks = iter(["the picture in the window changed"])
        with mock.patch.object(self.engine, "_changed", lambda *a: next(looks, "")):
            answer = self.one({"action": "type", "text": "привет", "enter": True})
        self.assertTrue(answer.startswith("⚠️"), answer)
        self.assertIn("do not type it again", answer)


class Facts(unittest.TestCase):
    def test_what_is_done_is_told_when_a_step_failed(self):
        reply = turn_state.ReplyTracker()
        reply.tool_starts(now=1.0)
        reply.tool_finished("open_url", "✅ Opened the site", now=1.1)
        reply.tool_finished("click_target", "❌ «x» is not visible", now=1.2)
        text = reply.failure_reminder("open_app")
        self.assertIn("never repeat these: 1) open_url: Opened the site", text)
        self.assertIn("NOT done: click_target", text)
        self.assertEqual(turn_state.ReplyTracker().failure_reminder("open_app"), "")

    def test_what_stops_a_batch(self):
        blocked = turn_state.REPLY.step_blocked
        self.assertTrue(blocked("click_target", "⛔ CONFIRM FIRST"))
        self.assertTrue(blocked("click_target", "⚠️ NOT PRESSED: 2 controls fit"))
        self.assertFalse(blocked("click_target", "⚠️ Pressed «x», but nothing visible changed"))
        self.assertFalse(blocked("window_control", "❌ no such window"))
        self.assertTrue(blocked("ue_load_level", "⚠️ Unsaved changes"))
        self.assertTrue(blocked("ue_delete_asset", "⛔ Not allowed"))
        self.assertFalse(blocked("ue_find_actors", "❌ no match"))
        self.assertTrue(blocked("ue_spawn_actor", "❌ failed"))


class Icons(unittest.TestCase):
    """The model shows a spot; nothing is pressed next to it."""

    def find(self, answer, controls=(), detector=None):
        from unittest.mock import Mock
        engine = ce.CursorEngine(ask_vision=lambda _j, _p: answer, ghost=base.Ghost(), detector=detector)
        return engine._icon("три точки", Mock(width=1000, height=500, save=lambda *a, **k: None), (100, 50), list(controls), [])

    def test_the_spot_itself_not_a_neighbour(self):
        close = el("Закрыть", rect=(1040, 50, 1090, 80))
        found = self.find('{"candidate": "three dots", "same_thing": true, "box_2d": [20, 900, 60, 920]}', [close])
        self.assertEqual((found["rect"], found["source"], found["name"]), ((1000, 60, 1020, 80), "icon", "three dots"))

    def test_a_known_control_at_the_spot_gives_the_frame(self):
        button, page = el("Меню", rect=(995, 55, 1025, 85)), el("Страница", "document", rect=(100, 50, 1100, 550))
        found = self.find('```json\n{"candidate": "three dots", "same_thing": true, "box_2d": [20, 900, 60, 920]}\n```', [page, button])
        self.assertEqual(found["name"], "Меню")

    def test_not_the_same_thing_or_nonsense(self):
        for answer in ('{"candidate": "magnifier", "same_thing": false, "box_2d": [20, 900, 60, 920]}', "", "no", '{"same_thing": true}',
                       '{"candidate": "x", "same_thing": true, "box_2d": [20, 900, 6000, 920]}', '{"same_thing": true, "box_2d": [null]}'):
            self.assertIsNone(self.find(answer), answer)


class OneThing(unittest.TestCase):
    def test_a_picture_with_its_caption(self):
        picture, near, far = (el("quiet cry", "image", rect=(100, 100, 160, 160)), el("quiet cry", "text", rect=(95, 170, 165, 185)),
                              el("quiet cry", "text", rect=(500, 170, 570, 185)))
        self.assertIsNotNone(screen_targets.decide([(1.0, picture), (1.0, near)])[0])
        self.assertIsNone(screen_targets.decide([(1.0, picture), (1.0, far)])[0])


class Unfinished(unittest.TestCase):
    def setUp(self):
        self.watch = promise_watch.PromiseWatch()

    def request(self, words, *results, said="Готово."):
        self.watch.user_spoke(words)
        hints = []
        for result in results:
            self.watch.tool_called()
            hints.append(self.watch.tool_result("click_target", result))
        self.watch.pixie_said(said)
        return hints, self.watch.turn_complete()

    def test_counts_actions(self):
        for words, count in (("Открой настройки, найди звук и выключи его", 3), ("Пикси, поставь лайк.", 1),
                             ("нажми Сохранить", 1), ("Open YouTube, find cats and play the first video", 3),
                             ("Нажми ПКМ и там будет написано поделиться", 1), ("Чёрное и белое", 0),
                             ("відкрий ютуб і знайди котів", 2)):
            self.assertEqual(promise_watch.count_actions(words), count, words)

    def test_reminds_when_stopped_after_the_first_step(self):
        hints, nudge = self.request("открой настройки, найди звук и выключи его", "✅ Pressed «Настройки»")
        self.assertEqual(hints, [""])                             # nothing pushes her while she works
        self.assertIn("never repeat: ✅ Pressed «Настройки»", nudge)
        self.watch.pixie_said("Готово.")
        self.assertIsNone(self.watch.turn_complete())              # one reminder for one request

    def test_silent_when_done_or_waiting(self):
        self.assertEqual(self.request("открой настройки, найди звук и выключи его", "✅ All 3 steps are done: 1) x"), ([""], None))
        self.watch = promise_watch.PromiseWatch()
        self.assertEqual(self.request("нажми Сохранить", "✅ Pressed «Сохранить»"), ([""], None))
        self.watch = promise_watch.PromiseWatch()
        chain = "⛔ CONFIRM FIRST\n[Chain of 3 steps, ended at step 2. Done, do NOT repeat: 1) x. NOT done: 2) y; 3) z.]"
        self.assertIsNone(self.request("открой чат, напиши привет и отправь", chain, said="Отправляю.")[1])

    def test_says_it_is_doing_but_nothing_runs(self):
        self.assertIsNotNone(self.request("Отправь Саше", "✅ Pressed «Саша»", said="Выбрала Сашу, отправляю видео.")[1])
        self.watch = promise_watch.PromiseWatch()
        self.assertIsNone(self.request("нажми Саша", "✅ Pressed «Саша»", said="Открыла чат с Сашей.")[1])

    def test_progress_is_not_being_stuck(self):
        step = "❌ «y» is not visible\n[Chain of 4 steps, ended at step 3. Done, do NOT repeat: 1) x; 2) x. NOT done: 3) y; 4) z.]"
        hints, _nudge = self.request("сделай это", step, step)
        self.assertEqual(hints, ["", ""])
        self.watch = promise_watch.PromiseWatch()
        hints, _nudge = self.request("нажми x", "❌ «x» is not visible", "❌ «x» is not visible")
        self.assertIn("did not work 2 times", hints[1])


IN_MAIN = r"""
import asyncio, json, time, types
from unittest import mock
from pathlib import Path
exec(Path("main_smoke_helper.py").read_text(encoding="utf-8").split("\nreport = {}")[0])      # its stand-ins, not its report
sys.argv = ["main.py", "--agent"]
import main
report = {}
tool = next(d for d in main.tools_list[0].function_declarations if d.name == "click_target").parameters
report["fields"], report["step_fields"] = sorted(tool.properties), sorted(tool.properties["steps"].items.properties)
report["logged"] = str(main._loggable("click_target", {"steps": [{"action": "type", "text": "SECRET"}, {"action": "key", "text": "enter"}]}))

def generate(model, contents):
    if model == "slow":
        time.sleep(7)
    return mock.Mock(text="" if model == "slow" else "number 2")
with mock.patch.object(main, "types", mock.MagicMock()), mock.patch.object(main.genai, "Client", lambda **k: mock.Mock(models=mock.Mock(generate_content=generate))), \
        mock.patch.object(main, "LOCATE_MODELS", ("slow", "fast")):
    started = time.monotonic()
    report["vision"], report["vision_seconds"] = main._ask_vision(b"", "?"), time.monotonic() - started

sent = []
class Session:
    async def send_tool_response(self, function_responses):
        sent.extend(function_responses)
async def dispatch(name, args):
    return "done " + args["target"]
calls = [types.SimpleNamespace(id=str(n), name="click_target", args={"target": n}) for n in ("a", "b")]
with mock.patch.object(main.ROUTER, "dispatch", dispatch):
    asyncio.run(main._answer_tools(Session(), types.SimpleNamespace(function_calls=calls), mock.Mock()))
report["answers"] = [[r.id, r.response["output"][:6]] for r in sent]

ran, sent[:] = [], []
async def screen(name, args):
    ran.append(name)
    return {"click_target": "❌ «x» is not visible", "current_time": "✅ 12:00"}.get(name, "✅ ok")
batch = [types.SimpleNamespace(id=n, name=n, args={}) for n in ("focus_window", "click_target", "window_control", "open_app", "current_time")]
with mock.patch.object(main.ROUTER, "dispatch", screen):
    asyncio.run(main._answer_tools(Session(), types.SimpleNamespace(function_calls=batch), mock.Mock()))
report["batch"] = [ran, [r.id for r in sent if "NOT STARTED" in r.response["output"]], len(sent)]
report["busy"] = main._PLAYBACK_STATE.get("tool_busy")
class LiveFixture(Session):
    async def send_client_content(self,turns,turn_complete):
        assert turn_complete and turns.parts[0].text
        nudges.append(turns.parts[0].text)

async def assembly(request):
    main.PROMISE_WATCH.user_spoke(request,typed=True)
    async def spawn(name,args):
        assert name=="ue_spawn_actor"
        steps.append(args["label"])
        return "✅ "+args["label"]
    def batch(parts):
        return types.SimpleNamespace(function_calls=[
            types.SimpleNamespace(name="ue_spawn_actor",id=str(i),args=dict(
                class_path="cube",label=parts_list[i],remaining_parts=5-i)) for i in parts])
    parts_list=["back","left","right","floor","top","shelf"]
    session=LiveFixture()
    with mock.patch.object(main.ROUTER,"dispatch",spawn):
        await main._answer_tools(session,batch([0]),mock.Mock())
        before=main.PROMISE_WATCH.request_id
        q=asyncio.Queue()
        q.put_nowait(b"stale")
        main._drop_interrupted_audio(q)
        assert q.empty() and main.PROMISE_WATCH.request_id==before
        main.PROMISE_WATCH.pixie_said("Back panel placed.")
        follow=main.PROMISE_WATCH.turn_complete()
        assert follow
        await main._continue_live(session,main.PROMISE_WATCH.request_id,follow)
        assert nudges and "back" in nudges[-1]
        await main._answer_tools(session,batch(range(1,6)),mock.Mock())
        assert not main.PROMISE_WATCH.turn_complete()
        assert [r.id for r in sent]==list("012345")
        assert steps==parts_list
        main.PROMISE_WATCH.user_spoke(request,typed=True)
        stale=main._answer_tools(session,batch([0,1]),mock.Mock())
        old=main.PROMISE_WATCH.request_id
        main.PROMISE_WATCH.interrupt()
        await stale
        await main._continue_live(session,old,follow)
        assert steps==parts_list and len(nudges)==1
        assert all("NOT STARTED" in r.response["output"] for r in sent[-2:])
for request in ("Собери шкаф из кубов","Build a cabinet from cubes"):
    steps,nudges=[],[]
    sent.clear()
    asyncio.run(assembly(request))
print("@@CHAIN@@" + json.dumps(report), flush=True)
import os
os._exit(0)
"""


class InTheAgent(unittest.TestCase):
    """main.py is loaded in a separate process with stand-ins for the libraries (main_smoke_helper)."""

    def test_wiring(self):
        done = subprocess.run([sys.executable, "-c", IN_MAIN], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=90, cwd=Path(__file__).parent, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.assertIn("@@CHAIN@@", done.stdout, (done.stdout + done.stderr)[-2000:])
        report = json.loads(done.stdout.split("@@CHAIN@@", 1)[1].splitlines()[0])
        self.assertEqual(report["step_fields"], sorted(set(report["fields"]) - {"steps"}))
        self.assertNotIn("SECRET", report["logged"])
        self.assertIn("enter", report["logged"])
        self.assertEqual(report["vision"], "number 2")           # a silent model gets a rival after 4 seconds
        self.assertLess(report["vision_seconds"], 6)
        self.assertEqual(report["answers"], [["a", "done a"], ["b", "done b"]])
        # The later steps on the screen were planned for a message that was sent; asking for the time was not.
        self.assertEqual(report["batch"], [["focus_window", "click_target", "current_time"], ["window_control", "open_app"], 5])
        self.assertEqual(report["busy"], 0)


if __name__ == "__main__":
    unittest.main()
