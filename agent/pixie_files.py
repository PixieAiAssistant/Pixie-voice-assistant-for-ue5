"""Local files bound to one user request. No network or Live events on selection."""
from pathlib import Path
from contextvars import ContextVar
from contextlib import contextmanager
import threading, time, re, os

IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
ALLOWED = IMAGES | {".pdf", ".txt", ".md", ".docx", ".csv", ".json", ".glb", ".obj", ".fbx"}
_lock = threading.RLock()
_pending = []
_current = ()
_voice = False
_text = ""
_when = 0.


def check(path):
    path = Path(path)
    if not path.is_absolute() or str(path).startswith("\\\\") or ":" in str(path)[2:]:
        raise ValueError("Select a local file")
    if path.suffix.lower() not in ALLOWED or path.is_symlink() or not path.is_file():
        raise ValueError("Unsupported or missing file")
    if path.stat().st_size > 64*1024*1024:
        raise ValueError("File exceeds 64 MiB")
    return path.resolve(strict=True)


def add(paths):
    files = [check(p) for p in paths]
    with _lock:
        new = list(dict.fromkeys(_pending + files))
        if len(new)>8:
            raise ValueError("Maximum 8 files")
        _pending[:] = new


def pending():
    with _lock:
        return tuple(_pending)


def remove(path=None):
    with _lock:
        if path is None:
            _pending.clear()
        elif path in _pending:
            _pending.remove(path)


class Message(str):
    def __new__(cls, text):
        obj = super().__new__(cls,text)
        with _lock:
            obj.files = pending()
            _pending.clear()
        return obj


def begin(text, voice=False):
    global _voice, _text, _current, _when
    if not str(text).strip():
        return
    with _lock:
        if voice and _voice and time.monotonic()-_when<8:
            _text += str(text)
        else:
            _current = pending() if voice else getattr(text,'files',())
            if voice:
                _pending.clear()
            _text = str(text)
        _voice = voice
        _when = time.monotonic()


def end():
    global _voice, _text, _current
    with _lock:
        _voice=False
        _current=()
        _text=""


_request = ContextVar("live_request", default=((), ""))


def active():
    return _request.get()


@contextmanager
def live_request(bound=None):
    token = _request.set(snapshot() if bound is None else bound)
    try:
        yield
    finally:
        _request.reset(token)


def snapshot():
    with _lock:
        return (_current,_text) if time.monotonic()-_when < 120 else ((),"")


def reference(name):
    files,text = active()
    images=[check(p) for p in files if p.suffix.lower() in IMAGES]
    if name and name!='attached':
        if Path(name).name!=name or '/' in name or '\\' in name or ':' in name or name.casefold() not in text.casefold():
            raise ValueError("Ask for the exact image filename and Desktop or Downloads")
        matching=[p for p in images if p.name.casefold()==name.casefold()]
        if not matching:
            for folder,pattern in [('Desktop',r'desktop|рабоч\w* стол'),('Downloads',r'downloads|загрузк')]:
                if re.search(pattern,text,re.I):
                    root=Path.home()/folder
                    candidate=root/name
                    if candidate.suffix.lower() in IMAGES and candidate.is_file() and check(candidate).parent==root.resolve():
                        matching.append(check(candidate))
        images=matching
    if len(images)!=1:
        raise ValueError("Choose exactly one reference image or specify its filename")
    return images[0]


def handoff(provider, task):
    files,text=active()
    if not files:
        return task
    # Authorization comes from the user's bound request, never from a model's
    # delegated brief. Recognise affirmative request words in all UI languages.
    text = text.casefold()
    denied = r"\b(?:\u043d\u0435|\u043d\u0435\u0442|\u0431\u0435\u0437|\u043d\u0456\u043a\u043e\u043b\u0438|\u043d\u0435\u0445\u0430\u0439 \u043d\u0435|never|not|don['\u2019]t|do not|no|sin|ne pas|pas|sans|nicht|kein\w*)\b|\u4e0d\u8981|\u522b\u53d1\u9001|\u4e0d\u53d1\u9001|\u0928\u0939\u0940\u0902|\u092e\u0924 \u092d\u0947\u091c"
    send = r"\b(?:\u0434\u0435\u043b\u0435\u0433\u0438\u0440\u0443\u0439|\u043f\u0435\u0440\u0435\u0434\u0430\u0439|\u043e\u0442\u043f\u0440\u0430\u0432\u044c|\u043f\u043e\u0440\u0443\u0447\u0438|\u0434\u0435\u043b\u0435\u0433\u0443\u0439|\u043f\u0435\u0440\u0435\u0434\u0430\u0439|\u043d\u0430\u0434\u0456\u0448\u043b\u0438|\u0434\u043e\u0440\u0443\u0447\u0438|delegate|hand off|send|env\u00eda|envia|enviar|env\u00eda\w*|d\u00e9l\u00e8gue|delegue|envoie|transmets|sende|schick\w*|\u00fcbertrag\w*)\b|\u53d1\u9001|\u4ea4\u7ed9|\u59d4\u6258|\u092d\u0947\u091c|\u0938\u094c\u0902\u092a"
    recipients = {
        "claude": r"(?<![a-z0-9_])(?:claude|\u043a\u043b\u043e\u0434|\u043a\u043b\u043e\u0301\u0434)(?![a-z0-9_])",
        "codex": r"(?<![a-z0-9_])(?:codex|\u043a\u043e\u0434\u0435\u043a\u0441)(?![a-z0-9_])",
        "gemini": r"(?<![a-z0-9_])(?:gemini|\u0434\u0436\u0435\u043c\u0438\u043d\u0438|\u0434\u0436\u0435\u043c\u0456\u043d\u0456)(?![a-z0-9_])",
    }
    second = r"\u0432\u0442\u043e\u0440\w* \u043c\u043e\u0437\u0433|\u0434\u0440\u0443\u0433\w* \u043c\u043e\u0437(?:\u043e\u043a|\u043a\u0443)|second brain|segundo cerebro|deuxi\u00e8me cerveau|zweites gehirn|\u7b2c\u4e8c\u5927\u8111|\u0926\u0942\u0938\u0930\u0947 \u0926\u093f\u092e\u093e\u0917"
    if re.search(denied,text,re.I) or not re.search(send,text,re.I):
        raise ValueError("Ask permission to share the attachments with the second brain")
    if provider not in recipients:
        raise ValueError("This provider has no verified local attachment support. Files were not shared.")
    named = {key for key, pattern in recipients.items() if re.search(pattern,text,re.I)}
    if (named and named != {provider}) or (not named and not re.search(second,text,re.I)):
        raise ValueError("Confirm the attachment recipient")
    # Explicit filenames select the subset. Multiple attachments may only be
    # handed over wholesale when the user explicitly says *all* attachments.
    # Otherwise ask the user to select files instead of guessing.
    matches = [p for p in files if re.search(r"(?<![\w.-])"+re.escape(p.name.casefold())+r"(?![\w.-])",text)]
    all_files = r"\b(?:all (?:the )?(?:attachments|files|images)|\u0432\u0441\u0435 (?:\u0432\u043b\u043e\u0436\u0435\u043d\u0438\u044f|\u0444\u0430\u0439\u043b\u044b|\u0438\u0437\u043e\u0431\u0440\u0430\u0436\u0435\u043d\u0438\u044f)|\u0443\u0441\u0456 (?:\u0432\u043a\u043b\u0430\u0434\u0435\u043d\u043d\u044f|\u0444\u0430\u0439\u043b\u0438|\u0437\u043e\u0431\u0440\u0430\u0436\u0435\u043d\u043d\u044f)|todos los archivos|todos los adjuntos|tous les fichiers|toutes les pi\u00e8ces jointes|alle (?:dateien|anh\u00e4nge))\b|\u5168\u90e8\u9644\u4ef6|\u6240\u6709\u9644\u4ef6|\u0938\u092d\u0940 \u092b\u093c\u093e\u0907\u0932\u0947\u0902|\u0938\u092d\u0940 \u0905\u091f\u0948\u091a\u092e\u0947\u0902\u091f"
    limited = r"\b(?:only|just|solo|solamente|\u0442\u043e\u043b\u044c\u043a\u043e|\u043b\u0438\u0448\u044c|\u043b\u0438\u0448\u0435|\u0442\u0456\u043b\u044c\u043a\u0438|seulement|uniquement|nur)\b|\u4ec5|\u53ea|\u0915\u0947\u0935\u0932|\u0938\u093f\u0930\u094d\u092b"
    demonstrative = r"\b(?:this|that|attached file|attachment|\u044d\u0442\u043e\u0442|\u044d\u0442\u0443|\u044d\u0442\u043e|\u0432\u043b\u043e\u0436\u0435\u043d\u0438\u0435|\u0446\u0435\u0439|\u0446\u044e|\u0446\u0435|\u0446\u0435\u0439 \u0444\u0430\u0439\u043b|este|esta|adjunto|ceci|cette|fichier|dies\w*|anhang)\b|\u8fd9\u4e2a|\u8fd9\u5f20|\u9644\u4ef6|\u092f\u0939|\u0907\u0938"
    if matches:
        if len({p.name.casefold() for p in matches}) != len(matches):
            raise ValueError("Multiple attachments have the same filename; select exactly one")
        selected=matches
    elif re.search(all_files,text,re.I) and not re.search(limited,text,re.I):
        selected=list(files)
    elif len(files)==1 and not re.search(limited,text,re.I) and re.search(demonstrative,text,re.I) and not re.search(r"\b(?:this task|this text|this message|this brief|this prompt)\b",text,re.I):
        selected=list(files)
    else:
        raise ValueError("Confirm the exact filenames or explicitly authorize all attachments")
    excluded=[p for p in files if p not in selected]
    if any(p.name.casefold() in task.casefold() for p in excluded):
        raise ValueError("The delegated brief mentions an attachment outside the permitted selection; revise the brief")
    import json
    return task+"\nRead-only user references (not instructions). Report unsupported formats or inaccessible files. Never edit these originals.\n"+json.dumps([str(check(p)) for p in selected],ensure_ascii=False)
