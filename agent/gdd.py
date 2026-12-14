"""Game Design Document: короткие документы — целиком в промпт, длинные — оглавление + поиск (gdd_search).

Раньше весь текст GDD (PDF) вставлялся в системный промпт на каждое подключение: длинный документ
замедлял старт сессии, съедал контекст Live-модели и размывал её внимание. Теперь:
* документ до INLINE_LIMIT символов идёт в промпт целиком, как раньше (ничего не меняется);
* длиннее — в промпт идут оглавление и начало, а нужные разделы Pixie находит инструментом gdd_search.
"""

from __future__ import annotations

import os
import re

INLINE_LIMIT = 12000      # ~3 тыс. токенов: такие документы выгоднее держать в промпте целиком
CHUNK = 900
_TEXT: str = ""
_CHUNKS: list[tuple[str, str]] = []   # (заголовок раздела, текст)


def load(candidates: list[str]) -> str:
    """Читает первый существующий файл (pdf/txt/md). Возвращает текст или ''."""
    global _TEXT, _CHUNKS
    for name in candidates:
        if not name or not os.path.exists(name):
            continue
        try:
            if name.lower().endswith(".pdf"):
                from pypdf import PdfReader
                text = "\n".join((page.extract_text() or "") for page in PdfReader(name).pages)
            else:
                with open(name, "r", encoding="utf-8", errors="replace") as f:
                    text = f.read()
        except Exception:
            continue
        if text.strip():
            _TEXT = text.strip()
            _CHUNKS = _split(_TEXT)
            return _TEXT
    return ""


def is_large() -> bool:
    return len(_TEXT) > INLINE_LIMIT


def _is_heading(line: str) -> bool:
    s = line.strip()
    if not s or len(s) > 80 or s.endswith((".", ",", ";")):
        return False
    if re.match(r"^(\d+(\.\d+)*[.)]?\s+|#+\s+|[IVX]+\.\s+)", s):
        return True
    letters = [c for c in s if c.isalpha()]
    return len(letters) >= 3 and sum(c.isupper() for c in letters) / len(letters) > 0.8


def _split(text: str) -> list[tuple[str, str]]:
    chunks: list[tuple[str, str]] = []
    heading, buf = "", []
    size = 0
    for line in text.splitlines():
        if _is_heading(line) and buf:
            chunks.append((heading, "\n".join(buf).strip()))
            buf, size = [], 0
        if _is_heading(line):
            heading = line.strip()
        buf.append(line)
        size += len(line)
        if size >= CHUNK:
            chunks.append((heading, "\n".join(buf).strip()))
            buf, size = [], 0
    if buf:
        chunks.append((heading, "\n".join(buf).strip()))
    return [c for c in chunks if c[1]]


def outline(limit: int = 60) -> list[str]:
    seen, out = set(), []
    for line in _TEXT.splitlines():
        if _is_heading(line) and line.strip() not in seen:
            seen.add(line.strip())
            out.append(line.strip())
            if len(out) >= limit:
                break
    return out


def prompt_block() -> str:
    if not _TEXT:
        return ""
    if not is_large():
        return f"\n\n--- GAME DESIGN DOCUMENT ---\n{_TEXT}"
    heads = outline()
    toc = "\n".join(f"- {h}" for h in heads) or "(no headings detected)"
    return (
        "\n\n--- GAME DESIGN DOCUMENT (long: only the outline and the beginning are here) ---\n"
        "For ANY question about the game design (mechanics, characters, levels, numbers, story) call "
        "`gdd_search` with the topic first and answer from what it returns. Do not guess GDD content.\n"
        f"Outline:\n{toc}\n\nBeginning:\n{_TEXT[:1500]}"
    )


def _stems(text: str) -> set[str]:
    # Грубая основа слова (первые 5 букв) — работает и для русских окончаний: «механика/механики».
    return {w[:5] for w in re.findall(r"\w+", text.lower()) if len(w) > 2}


def search(query: str, limit: int = 3) -> str:
    if not _TEXT:
        return "❌ GDD не загружен (укажи файл в настройках Pixie)."
    q = _stems(query or "")
    if not q:
        return "❌ Укажи, что искать в GDD."
    scored = []
    for i, (heading, body) in enumerate(_CHUNKS):
        words = _stems(body)
        score = len(q & words) * 2 + len(q & _stems(heading)) * 3
        if score:
            scored.append((score, i))
    if not scored:
        return f"❌ В GDD нет ничего по запросу «{query}». Разделы: " + "; ".join(outline(25))
    scored.sort(key=lambda x: (-x[0], x[1]))
    parts = []
    for _, i in scored[: max(1, min(int(limit or 3), 6))]:
        heading, body = _CHUNKS[i]
        parts.append(f"[{heading or 'GDD'}]\n{body[:1400]}")
    return "✅ GDD:\n\n" + "\n\n---\n\n".join(parts)
