"""Game Design Document: short documents go into the prompt whole, long ones as a table of contents + search (gdd_search).

The whole GDD text (PDF) used to be inserted into the system prompt on every connection: a long document
slowed down session start, ate the Live model's context and diluted its attention. Now:
* a document up to INLINE_LIMIT characters goes into the prompt whole, as before (nothing changes);
* a longer one puts its table of contents and opening into the prompt, and Pixie finds the sections she needs with the gdd_search tool.
"""

from __future__ import annotations

import os
import re

INLINE_LIMIT = 12000      # ~3k tokens: documents this size are better kept in the prompt whole
CHUNK = 900
_TEXT: str = ""
_CHUNKS: list[tuple[str, str]] = []   # (section heading, text)
_CACHE: dict = {"path": "", "mtime_ns": 0, "size": 0}


def load(candidates: list[str]) -> str:
    """Reads the first existing file (pdf/txt/md). Returns the text or ''.

    A large PDF is parsed once: a reconnect or a second call with the SAME file (path, mtime and size) reuses the
    text and chunks already in memory. Pixie reconnects on GoAway; parsing a big GDD again delayed every reconnect.
    """
    global _TEXT, _CHUNKS
    for name in candidates:
        if not name or not os.path.exists(name):
            continue
        try:
            stat = os.stat(name)
        except OSError:
            continue
        if (_TEXT and _CACHE.get("path") == os.path.abspath(name)
                and _CACHE.get("mtime_ns") == stat.st_mtime_ns and _CACHE.get("size") == stat.st_size):
            return _TEXT
        try:
            if name.lower().endswith(".pdf"):
                from pypdf import PdfReader
                text = "\n".join((page.extract_text() or "") for page in PdfReader(name).pages)
            else:
                from win_system import decode_text      # a cp1251 or UTF-16 .txt used to reach Pixie as "?????"
                with open(name, "rb") as f:
                    text = decode_text(f.read()) or ""
        except Exception:
            continue
        if text.strip():
            _TEXT = text.strip()
            _CHUNKS = _split(_TEXT)
            _CACHE.update(path=os.path.abspath(name), mtime_ns=stat.st_mtime_ns, size=stat.st_size)
            return _TEXT
    # Missing/unreadable selected document must not leave the old project's
    # text reachable through search or the next session prompt.
    _TEXT=""
    _CHUNKS=[]
    _CACHE.update(path="",mtime_ns=0,size=0)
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
    # Rough word stem (first 5 letters): also works for Russian endings: «механика/механики».
    return {w[:5] for w in re.findall(r"\w+", text.lower()) if len(w) > 2}


def search(query: str, limit: int = 3) -> str:
    if not _TEXT:
        return "❌ No GDD loaded (set the file in Pixie's settings)."
    q = _stems(query or "")
    if not q:
        return "❌ Say what to search for in the GDD."
    scored = []
    for i, (heading, body) in enumerate(_CHUNKS):
        words = _stems(body)
        score = len(q & words) * 2 + len(q & _stems(heading)) * 3
        if score:
            scored.append((score, i))
    if not scored:
        return f"❌ Nothing in the GDD for «{query}». Sections: " + "; ".join(outline(25))
    scored.sort(key=lambda x: (-x[0], x[1]))
    parts = []
    for _, i in scored[: max(1, min(int(limit or 3), 6))]:
        heading, body = _CHUNKS[i]
        parts.append(f"[{heading or 'GDD'}]\n{body[:1400]}")
    return "✅ GDD:\n\n" + "\n\n---\n\n".join(parts)
