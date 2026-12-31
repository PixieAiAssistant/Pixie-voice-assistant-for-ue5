"""A reply that ends with a PROMISE and no action.

UE 5.9 stress run M-01 (8 of 124 replies): «Сейчас добавлю бег на шифт!» — and the turn ended. No tool was called, the
user waited, and the next request found nothing done. The prompt already says «a promise is not a result»; Gemini Live
still ends some turns right after the spoken promise. This watcher sees it from outside: the reply since the user's
last words promised an action in the first person future, called no tool, and did not ask a question. Then ONE system
nudge per user request asks the model to do it now or to say plainly that it cannot.

The same watcher sees when Pixie is STUCK, and points her to the second brain (claude_delegate). «Поставь банан» ended
as one yellow cylinder; to «не похоже на банан» she resized the cylinder, then said «без нормальной модели не обойтись»
and stopped: the second brain was called only at the fifth request (and built it in 105 s). Signs of being stuck:
she says she cannot; the user says the result is wrong; the same tool fails twice. A refusal by a RULE (safety block,
licence, a zone locked by a running task) is not being stuck: it must never be worked around through another agent.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque

from turn_state import READ_ONLY_TOOLS, _is_failure

_PROMISE = re.compile(
    r"(?:\b(?:сейчас|щас|секунду|минутку|теперь)\b[^.!?]{0,40}?\b(?:сдела|добав|созда|постав|поменя|настро|исправ|"
    r"подключ|переде|убер|удал|сохран|откро|запущ|собер|наст)\w*)"
    r"|(?:\b(?:сделаю|добавлю|создам|поставлю|поменяю|настрою|исправлю|подключу|переделаю|уберу|удалю|соберу|"
    r"займусь|приступаю|начинаю)\b)"
    r"|(?:\b(?:i'll|i will|let me|i'm going to|i am going to)\s+(?:now\s+)?(?:add|make|create|set|build|fix|change|"
    r"remove|delete|wire|connect|put|place|spawn|do)\b)",
    re.IGNORECASE)

NUDGE = ("[System check, not the user speaking: your last reply PROMISED an action («{quote}») but no tool was "
         "called, so nothing happened. Do it now with the tools in this turn, or say in one sentence that you cannot "
         "and why. Do not promise again.]")


_GIVE_UP = re.compile(
    r"(?<!если )\bне\s+(?:могу|умею|смогу|сумею|получ\w+|выйдет|удал(?:ось|ся|ась)|справ\w+)\b"
    r"|\bне обойтись\b|\bневозможно\b|\bне под силу\b|\bнет\s+(?:\w+\s+){0,2}инструмент\w*"
    r"|\bпридётся\s+(?:тебе|вам|самому|самой|вручную)|\b(?:сделай|сделайте|поставь|настрой)\w*\s+(?:это\s+)?(?:сам|сама|вручную)\b"
    r"|\b(?:can't|cannot|can not|unable to|not able to|not possible|impossible|you'll have to|no tool)\b"
    r"|\bdon't have (?:a |the |any )?(?:tool|way)",
    re.IGNORECASE)
# «Не могу» that another agent does not help with: not heard, a zone in use, a rule, a brain that is not connected.
_GIVE_UP_IS_FINE = re.compile(
    r"расслыш|услыш|понять|поняла|занят|подожд|лиценз|подписк|\bpro\b|безопасн|заблокир|запрещ|второй мозг|второму мозгу|"
    r"клод|codex|кодекс|не подключ|\bhear\b|understand|catch that|busy|\bwait\b|licen|subscri|secur|blocked|not allowed|"
    r"second brain|claude|not connected", re.IGNORECASE)
_COMPLAINT = re.compile(
    r"\bне\s+похож\w*|\bне\s+то\b(?!\s+чтобы)|\bне\s+так\b(?!\s+ли)|\b(?:опять|снова|вс[её]\s+ещ[её])\s+не\b|\bне\s+работает\b|"
    r"\bкриво\b|\bнеправильно\b|\b(?:doesn't|does not|don't|not)\s+look\s+(?:like|right)|\bnothing like\b|"
    r"\bnot what i\b|\bstill\s+(?:not|wrong|doesn't|broken)\b|\bdoesn't work\b|\bthat's wrong\b", re.IGNORECASE)
_RULE = re.compile(r"⛔|security:|for safety|never changed by tools|pixie pro|licen[cs]e|лиценз|подписк", re.IGNORECASE)

# How many things the user asked for: «открой настройки, найди звук и выключи его» = 3. Only a hint for the model, never a
# reason to act by itself.
_CLAUSES = re.compile(
    r"[,.;!?\n]|\b(?:и|а|потом|затем|после|дальше|далее|і|й|та|потім|далі|and|then|after|y|luego|después|et|puis|ensuite|"
    r"und|dann|danach|e|depois)\b", re.IGNORECASE)
_VERBS = re.compile(
    r"\b(?:откр|закр|нажм|нажим|клик|впиш|напиш|введ|вбей|набер|найд|поищ|выбер|выдел|перейд|зайд|листа|листн|прокрут|промот|"
    r"пролист|перетащ|перетян|перемест|перенес|постав|включ|выключ|скопир|встав|сохран|отправ|удал|добав|созда|переключ|запус|"
    r"скача|убер|поменя|измен|сверн|разверн|лайкн|відкр|натисн|знайд|вибер|обер|гортай|перетяг|увімк|вимк|скопі|збереж|надішл|"
    r"видал|дода|ство|open|clos|press|click|type|write|enter|find|search|choos|select|pick|go to|scroll|drag|move|put|set|"
    r"turn|copy|paste|save|send|delet|add|creat|switch|start|play|download|abr|cierr|puls|escrib|busc|elig|selecc|arrastr|"
    r"pon|activ|copi|peg|guard|envi|borr|añad|öffn|schließ|klick|drück|schreib|such|wähl|zieh|stell|schalt|kopier|füg|"
    r"speicher|lösch|ouvr|ferm|cliqu|appui|écri|tape|cherch|choisi|sélect|gliss|met|coll|enregistr|envo|supprim|ajout)",
    re.IGNORECASE)
_THEN = re.compile(r"然后|接着|再|それから|そして|그리고|다음에|फिर")
CURSOR = "click_target"
_CHAIN = re.compile(r"^\S+ All (\d+) steps are done|\[Chain of \d+ steps, ended at step (\d+)\.")
# «Выбрала, отправляю видео» and the turn ends: said as if it were happening, but no tool is running.
_DOING = re.compile(
    r"\b(?:отправляю|нажимаю|открываю|ввожу|вписываю|пишу|выбираю|перехожу|захожу|ищу|перетаскиваю|сохраняю|надсилаю|натискаю|"
    r"відкриваю)\b[^.!?]*[.!…]*\s*$|\b(?:sending|clicking|opening|typing|selecting|searching)\b[^.!?]*[.!…]*\s*$", re.IGNORECASE)
# Only after her turn has ended. Said after every success («do the rest NOW») it made her do finished steps again.
MORE_NUDGE = ("[System check, not the user speaking: the request was «{quote}». Already done, never repeat: {facts}. If a part of the "
              "request is missing in this list, do only that part now. If nothing is missing, or you wait for the user, do nothing "
              "and say NOTHING.]")


def count_actions(words: str) -> int:
    text = str(words or "")
    return sum(1 for part in _CLAUSES.split(text) if part and _VERBS.search(part)) + len(_THEN.findall(text))


DELEGATE = "claude_delegate"
COMPLAINT_WINDOW = 600.0        # seconds in which complaints add up
WORDS_WINDOW = 300.0            # how far back the user's words are passed on to the second brain
_HOW = ("hand the WHOLE wish to the second brain with claude_delegate (provider=auto; in `task`: what it must look like "
        "or do, WHERE it must stand, and which failed attempt of yours to remove) and tell the user so in one sentence")
_NOT_CONNECTED = "If no second brain is connected, say what is missing and that the card on the Pixie home screen connects one."

STUCK_NUDGE = ("[System check, not the user speaking: you told the user it cannot be done («{quote}») and stopped. If your "
               "own tools really cannot do it, " + _HOW + ". Do it in this turn, do not only offer it (a Windows change the "
               "user did not ask for needs a yes first). " + _NOT_CONNECTED + " A safety block, a missing licence or "
               "missing information from the user is no reason to delegate: then do nothing more.]")
REJECTED_NUDGE = ("[System check, not the user speaking: the user has now rejected your result {count} times («{quote}») and "
                  "you did nothing. If this is about something you made, " + _HOW + ". " + _NOT_CONNECTED + "]")
REJECTED_HINT = ("\n[Pixie check: the user says your previous result is not right («{quote}»). Moving, scaling or recolouring "
                 "the same thing does not count as a new attempt: either make it really different, or " + _HOW + ".]")
FAILED_HINT = ("\n[Pixie check: {name} did not work {count} times in this request. Do not repeat it a third time and do not "
               "give up: use another tool, or " + _HOW + ".]")


class PromiseWatch:
    def __init__(self, clock=time.monotonic) -> None:
        self._lock = threading.Lock()
        self._clock = clock
        self.request_id=0
        self._words: deque = deque(maxlen=6)      # [time, phrase] of the user, newest last
        self._phrase_open = False                 # transcription comes in chunks: the phrase is still being said
        self._complaints: list[float] = []        # when the user rejected a result, since the last delegation
        self._rejected = ""                       # the complaint being answered now
        self._acted = False                       # Pixie has changed something: there is a result to complain about
        self._delegated = False
        self._refused = False                     # a rule said no in this request
        self._hinted = False
        self._fails: dict[str, int] = {}
        self._said: list[str] = []
        self._tools = 0
        self._nudged = False
        self._local = False
        self._assembly = False
        self._continuations = 0
        self._last_done = 0
        self._cursor = False                      # the cursor worked in this request
        self._done = 0                            # actions that worked in this request
        self._facts: list[str] = []               # the same in words
        self._waiting = False                     # the last result needs the user (a yes, a choice)

    def user_spoke(self, text: str = "", typed: bool = False) -> None:
        """A new request (voice, in chunks, or typed): start over."""
        with self._lock:
            now = self._clock()
            if typed or not self._phrase_open:
                self.request_id+=1
                self._rejected = ""
                self._delegated = self._refused = self._hinted = False
                self._fails = {}
                self._cursor, self._done, self._waiting, self._facts = False, 0, False, []
                self._local = self._assembly = False
                self._continuations = self._last_done = 0
                self._words.append([now, ""])
                self._phrase_open = not typed
            self._words[-1][1] += str(text or "")
            if self._acted and not self._rejected and _COMPLAINT.search(self._words[-1][1]):
                self._rejected = " ".join(self._words[-1][1].split())[:160]
                self._complaints = [t for t in self._complaints if now - t < COMPLAINT_WINDOW] + [now]
            self._said.clear()
            self._tools = 0
            self._nudged = False

    def system_turn(self) -> None:
        """A background announcement: its spoken report is no promise of a new action."""
        with self._lock:
            self._said.clear()
            self._nudged = True
            self._assembly=False

    def blocked(self,name):
        with self._lock:
            return self._local and name in (
                DELEGATE,"blender","generate_image","execute_unreal_python","generate_asset",
                "ue_spawn_actor","run_command","execute_command")

    def interrupt(self):
        with self._lock:
            self.request_id+=1
            self._assembly=False
            self._refused=True
            self._nudged=True

    def tool_called(self) -> None:
        with self._lock:
            self._tools += 1

    def tool_result(self, name: str, result: str, remaining=None) -> str:
        """Text to append to this tool result when it shows Pixie is stuck ('' otherwise)."""
        with self._lock:
            text = str(result or "")
            if name=="generate_asset":
                self._local=True
                self._assembly=False
                return " [Local generation only. Report errors, do not delegate or switch methods without permission.]"
            if name == DELEGATE:
                if text.lstrip().startswith("✅"):
                    self._delegated = True
                    self._complaints = []
                return ""
            failed = _is_failure(text) or text.startswith("Unknown tool")
            self._waiting = text.lstrip().startswith("⛔") or "controls fit «" in text
            if failed or self._waiting:
                self._assembly=False
            elif name=="ue_spawn_actor" and not self._fails:
                self._assembly=(remaining>0 if type(remaining) is int else bool(re.search(r"из\s+куб\w*|(?:from|using|of|with)\s+(?:the\s+)?cubes|blockout",self._quote(),re.I)))
            if name == CURSOR:
                self._cursor = True
                chain = _CHAIN.search(text)
                moved = int(chain.group(1) or 0) or int(chain.group(2)) - 1 if chain else int(not failed)
                self._done += moved + (text.count("pressed Enter") if moved else 0)      # typed and sent = two wishes
                if moved:
                    self._facts.append(" ".join(text.split("[Chain of", 1)[-1].split())[:300])
                if moved or "controls fit «" in text:
                    self._fails.pop(name, None)      # it got further, or only asked which one: not stuck
                    if failed and not text.lstrip().startswith("⛔"):
                        return ""
            elif not failed and name not in READ_ONLY_TOOLS:
                self._done += 1
                self._facts.append(f"{name}: {' '.join(text.split())[:90]}")
            if text.lstrip().startswith("⛔") or (failed and _RULE.search(text)):
                self._refused = True
                return ""
            if failed and name not in READ_ONLY_TOOLS:
                self._fails[name] = self._fails.get(name, 0) + 1
            elif name not in READ_ONLY_TOOLS:
                self._acted = True
            if self._hinted or self._delegated or self._refused:
                return ""
            hint = ""
            if self._rejected:
                hint = REJECTED_HINT.format(quote=self._rejected)
            elif failed and self._fails.get(name, 0) >= 2:
                hint = FAILED_HINT.format(name=name, count=self._fails[name])
            self._hinted = bool(hint)
            return hint

    def _quote(self) -> str:
        return " ".join(self._words[-1][1].split())[:240] if self._words else ""

    def _more(self) -> bool:
        """The cursor did something, and the user asked for clearly more (the count of the wishes is only a guess)."""
        return self._cursor and 0 < self._done and 2 * self._done <= count_actions(self._quote())

    def recent_user_words(self) -> list[str]:
        """The user's last phrases, oldest first: the second brain does not hear the conversation."""
        with self._lock:
            now = self._clock()
            return [" ".join(text.split())[:400] for at, text in self._words
                    if text.strip() and now - at < WORDS_WINDOW]

    def words_since(self, moment: float) -> str:
        """What the user said in phrases begun after `moment`: the answer to a question asked then."""
        with self._lock:
            return " ".join(" ".join(text.split()) for at, text in self._words if at > moment and text.strip())

    def close_phrase(self) -> None:
        """The next words start a new phrase (a question is being asked now)."""
        with self._lock:
            self._phrase_open = False

    def pixie_said(self, text: str) -> None:
        if text:
            with self._lock:
                self._said.append(text)

    def assembly_pending(self) -> bool:
        """Prefer deferral if an authorized multi-step reply may continue."""
        with self._lock:
            return self._phrase_open or (self._assembly and not self._refused and not self._delegated and not self._waiting)

    def turn_complete(self) -> str | None:
        """The nudge to send now, or None. The text of this model turn is consumed either way."""
        with self._lock:
            said = " ".join("".join(self._said).split())
            self._said.clear()
            self._phrase_open = False
            if self._local or self._refused:
                return None
            if (self._assembly and not self._refused and not self._delegated and not self._waiting
                    and self._done>self._last_done and self._continuations<8 and "?" not in said):
                self._last_done=self._done
                self._continuations+=1
                return ("Check the original authorized assembly against confirmed parts. If complete, report and stop. "
                        "Otherwise finish all missing parts now. Never repeat or delegate. Stop for ambiguity or error. "
                        +self._quote()+" Confirmed: "+" | ".join(self._facts[-10:]))
            # This turn ended without an assembly continuation: no new parts,
            # cap reached, a question/refusal, or an already completed assembly.
            # Do not keep an idle refresh veto latched. New successful spawn
            # results can still arm the next authorized assembly continuation.
            self._assembly = False
            if self._nudged or not said:
                return None
            tail = said[-220:]
            if "?" in tail:
                return None      # she asked first («добавить бег?») — waiting for the user is right
            nudge = self._promise(tail) or self._stuck(tail) or self._unfinished(tail)
            self._nudged = bool(nudge)
            return nudge

    def _promise(self, tail: str) -> str | None:
        if self._tools:
            return None
        match = None
        for match in _PROMISE.finditer(tail):
            pass
        if match is None:
            return None
        return NUDGE.format(quote=tail[max(0, match.start() - 30):match.end() + 30].strip())

    def _unfinished(self, tail: str) -> str | None:
        if self._delegated or self._refused or self._waiting or not (self._more() or (self._cursor and _DOING.search(tail))):
            return None
        return MORE_NUDGE.format(quote=self._quote(), facts="; ".join(self._facts[-8:]))

    def _stuck(self, tail: str) -> str | None:
        if self._delegated or self._refused:
            return None
        if _GIVE_UP.search(tail) and not _GIVE_UP_IS_FINE.search(tail):
            return STUCK_NUDGE.format(quote=tail[-160:])
        if self._rejected and not self._tools and len(self._complaints) >= 2:
            return REJECTED_NUDGE.format(count=len(self._complaints), quote=self._rejected)
        return None


WATCH = PromiseWatch()
