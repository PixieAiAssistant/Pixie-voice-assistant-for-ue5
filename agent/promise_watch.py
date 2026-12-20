"""A reply that ends with a PROMISE and no action.

UE 5.9 stress run M-01 (8 of 124 replies): «Сейчас добавлю бег на шифт!» — and the turn ended. No tool was called, the
user waited, and the next request found nothing done. The prompt already says «a promise is not a result»; Gemini Live
still ends some turns right after the spoken promise. This watcher sees it from outside: the reply since the user's
last words promised an action in the first person future, called no tool, and did not ask a question. Then ONE system
nudge per user request asks the model to do it now or to say plainly that it cannot.
"""

from __future__ import annotations

import re
import threading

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


class PromiseWatch:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._said: list[str] = []
        self._tools = 0
        self._nudged = False

    def user_spoke(self) -> None:
        """A new request (voice or typed): start over."""
        with self._lock:
            self._said.clear()
            self._tools = 0
            self._nudged = False

    def system_turn(self) -> None:
        """A background announcement: its spoken report is no promise of a new action."""
        with self._lock:
            self._said.clear()
            self._nudged = True

    def tool_called(self) -> None:
        with self._lock:
            self._tools += 1

    def pixie_said(self, text: str) -> None:
        if text:
            with self._lock:
                self._said.append(text)

    def turn_complete(self) -> str | None:
        """The nudge to send now, or None. The text of this model turn is consumed either way."""
        with self._lock:
            said = " ".join("".join(self._said).split())
            self._said.clear()
            if self._nudged or self._tools or not said:
                return None
            tail = said[-220:]
            if "?" in tail:
                return None      # she asked first («добавить бег?») — waiting for the user is right
            match = None
            for match in _PROMISE.finditer(tail):
                pass
            if match is None:
                return None
            self._nudged = True
            start = max(0, match.start() - 30)
            return NUDGE.format(quote=tail[start:match.end() + 30].strip())


WATCH = PromiseWatch()
