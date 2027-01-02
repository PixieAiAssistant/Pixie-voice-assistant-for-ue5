"""User-owned approval of a generated 3D reference, before any 3D work."""
from __future__ import annotations

import hashlib
import threading
import time
import re
from dataclasses import dataclass
from pathlib import Path

DISPLAY_TIMEOUT = 20.0
ANSWER_TIMEOUT = 600.0


@dataclass
class Request:
    image: Path
    prompt: str
    token: object
    shown: bool = False
    announced: bool = False
    announced_at: float = 0.0
    answer: bool | None = None
    unavailable: bool = False


class Broker:
    def __init__(self):
        self._lock = threading.Lock()
        self._request = None

    def pending(self):
        with self._lock:
            return self._request

    def mark_shown(self, req):
        with self._lock:
            if self._request is req:
                req.shown = True
                return True
        return False

    def fail_display(self, req):
        with self._lock:
            if self._request is req:
                req.unavailable = True

    def answer(self, req, approved):
        with self._lock:
            if self._request is req and req.shown and req.answer is None:
                req.answer = bool(approved)
                return True
        return False

    def announcement(self):
        with self._lock:
            req = self._request
            if req and req.shown and req.answer is None and not req.announced:
                req.announced = True
                req.announced_at = time.monotonic()
                return req
        return None

    def requeue(self, req):
        with self._lock:
            if self._request is req and req.answer is None:
                req.announced = False
                req.announced_at = 0.0

    def voice_request(self):
        with self._lock:
            req = self._request
            return req if req and req.shown and req.answer is None else None

    def answer_text(self, req, text):
        """Only complete, actual user input; never a model-generated tool call."""
        if req is None:
            return False
        phrase = re.sub(r"[^\w\s]+", " ", str(text).casefold())
        phrase = " ".join(phrase.split()).replace("\u0451", "\u0435")
        approve = {"confirm generation", "start generation", "generate this", "yes start generation",
                   "\u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0430\u044e \u0433\u0435\u043d\u0435\u0440\u0430\u0446\u0438\u044e",
                   "\u0434\u0430 \u043d\u0430\u0447\u0438\u043d\u0430\u0439 \u0433\u0435\u043d\u0435\u0440\u0430\u0446\u0438\u044e",
                   "\u0434\u0430 \u0437\u0430\u043f\u0443\u0441\u043a\u0430\u0439 \u0433\u0435\u043d\u0435\u0440\u0430\u0446\u0438\u044e",
                   "\u0437\u0430\u043f\u0443\u0441\u043a\u0430\u0439 \u0433\u0435\u043d\u0435\u0440\u0430\u0446\u0438\u044e",
                   "\u043d\u0430\u0447\u0438\u043d\u0430\u0439 \u0433\u0435\u043d\u0435\u0440\u0430\u0446\u0438\u044e"}
        decline = {"cancel generation", "reject reference", "\u043e\u0442\u043c\u0435\u043d\u0438 \u0433\u0435\u043d\u0435\u0440\u0430\u0446\u0438\u044e",
                   "\u043e\u0442\u043c\u0435\u043d\u0430 \u0433\u0435\u043d\u0435\u0440\u0430\u0446\u0438\u0438"}
        with self._lock:
            if self._request is not req or not req.shown or req.answer is not None:
                return False
            # A bare yes/no is scoped to the just-announced question. Any
            # intervening unrelated user turn disarms that shorthand.
            fresh = req.announced_at and time.monotonic()-req.announced_at < 45
            yes = {"yes","yes go ahead","yes start","looks good","да","да давай",
                   "да подходит","да устраивает",
                   "да начинай","да запускай",
                   "подходит","устраивает","да меня устраивает"}
            no = {"no","not this","нет","нет не подходит","нет не нравится"}
            if phrase in approve or (fresh and phrase in yes):
                req.answer = True
                return True
            if phrase in decline or (fresh and phrase in no):
                req.answer = False
                return True
            req.announced_at = 0.0
            return False

    def wait(self, image, prompt, check, *, display_timeout=DISPLAY_TIMEOUT, answer_timeout=ANSWER_TIMEOUT):
        req = Request(Path(image), str(prompt), object())
        with self._lock:
            if self._request is not None:
                raise ValueError("Another reference is awaiting approval")
            self._request = req
        deadline = time.monotonic()+display_timeout
        answer_deadline = None
        try:
            while True:
                check()
                with self._lock:
                    approved, shown, unavailable = req.answer, req.shown, req.unavailable
                if approved is not None:
                    return approved
                if unavailable or (not shown and time.monotonic() >= deadline):
                    raise ValueError("Preview could not be displayed; 3D generation not started")
                if shown and answer_deadline is None:
                    answer_deadline = time.monotonic()+answer_timeout
                if answer_deadline is not None and time.monotonic() >= answer_deadline:
                    raise ValueError("Reference approval timed out; 3D generation not started")
                time.sleep(.15)
        finally:
            with self._lock:
                if self._request is req:
                    self._request = None


BROKER = Broker()


def reference_identity(folder):
    folder = Path(folder)
    cut = folder/"cut.png"
    image = next((p for p in (folder/"reference-original.png", folder/"reference.png", cut)
                  if p.is_file()), None)
    if image is None or not cut.is_file():
        raise ValueError("Generated preview is missing")
    def digest(p):
        if p.stat().st_size>16*1024*1024 or p.is_symlink() or p.resolve().parent!=folder.resolve():
            raise ValueError("Invalid generated preview")
        return hashlib.sha256(p.read_bytes()).hexdigest()
    return image, dict(preview=image.name, sha256=digest(image), cut_sha256=digest(cut))


def tick(panel, ru):
    """Called exclusively by the existing Tk panel thread, even if hidden."""
    import tkinter as tk
    from PIL import Image, ImageTk
    req = BROKER.pending()
    current = getattr(panel, "_asset_preview_req", None)
    if req is current:
        return
    old = getattr(panel, "_asset_preview_win", None)
    panel._asset_preview_req = req
    panel._asset_preview_win = None
    if old is not None:
        try: old.destroy()
        except tk.TclError: pass
    if req is None:
        return
    win = None
    try:
        # Keep the existing UI palette and never block the voice or panel loop.
        win = tk.Toplevel(panel.root)
        panel._asset_preview_win = win
        win.withdraw()
        win.title("Pixie | " + ("\u041f\u0440\u0435\u0434\u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440 3D" if ru else "3D preview"))
        win.configure(bg="#1c1c1f")
        win.attributes("-topmost", True)
        win.resizable(False, False)
        scale = max(.8, min(1.7, getattr(panel,"scale",1.0)))
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        size = min(round(480*scale), max(180,sw-100), max(180,sh-260))
        with Image.open(req.image) as original:
            if original.width*original.height>16_000_000:
                raise ValueError("Preview too large")
            im=original.convert("RGBA")
            im.thumbnail((size,size),Image.Resampling.LANCZOS)
        bg=Image.new("RGBA",im.size,"#2b2b30")
        bg.alpha_composite(im)
        photo=ImageTk.PhotoImage(bg.convert("RGB"),master=win)
        win._pixie_photo=photo
        heading="\u041f\u043e\u0434\u0445\u043e\u0434\u0438\u0442 \u0442\u0430\u043a\u043e\u0439 \u043e\u0431\u044a\u0435\u043a\u0442?" if ru else "Does this object look right?"
        tk.Label(win,text=heading,font=("Segoe UI",15,"bold"),fg="#eeeeF2",bg="#1c1c1f").pack(padx=18,pady=(15,5))
        tk.Label(win,image=photo,bg="#1c1c1f").pack(padx=18,pady=8)
        detail=("3D \u043d\u0430\u0447\u043d\u0451\u0442\u0441\u044f \u0442\u043e\u043b\u044c\u043a\u043e \u043f\u043e\u0441\u043b\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0438\u044f." if ru else "3D generation starts only after approval.")
        tk.Label(win,text=detail,fg="#b7b7c1",bg="#1c1c1f",font=("Segoe UI",10)).pack(pady=(0,2))
        voice_hint = ("Скажите «Подтверждаю генерацию» или нажмите кнопку." if ru else "Say 'confirm generation' or use the button.")
        tk.Label(win,text=voice_hint,fg="#b7b7c1",bg="#1c1c1f",font=("Segoe UI",10)).pack(pady=(0,8))
        buttons=tk.Frame(win,bg="#1c1c1f")
        buttons.pack(fill="x",padx=18,pady=(0,15))
        def finish(approved):
            if BROKER.answer(req,approved):
                win.withdraw()
        tk.Button(buttons,text="\u041e\u0442\u043c\u0435\u043d\u0438\u0442\u044c" if ru else "Cancel",command=lambda:finish(False),
                  bg="#36363b",fg="white",activebackground="#49494f",activeforeground="white",relief="flat",
                  font=("Segoe UI",11),padx=12,pady=8).pack(side="left",expand=True,fill="x",padx=(0,5))
        tk.Button(buttons,text="\u041d\u0430\u0447\u0430\u0442\u044c 3D" if ru else "Generate 3D",command=lambda:finish(True),
                  bg="#7b67ee",fg="white",activebackground="#957fff",activeforeground="white",relief="flat",
                  font=("Segoe UI",11,"bold"),padx=12,pady=8).pack(side="right",expand=True,fill="x",padx=(5,0))
        win.protocol("WM_DELETE_WINDOW",lambda:finish(False))
        win.bind("<Escape>",lambda event:finish(False))
        win.update_idletasks()
        win.geometry(f"+{max(0,(sw-win.winfo_reqwidth())//2)}+{max(0,(sh-win.winfo_reqheight())//2)}")
        win.deiconify()
        win.lift()
        win.update_idletasks()
        BROKER.mark_shown(req)
    except Exception:
        if win is not None:
            try: win.destroy()
            except tk.TclError: pass
        panel._asset_preview_win = None
        BROKER.fail_display(req)
