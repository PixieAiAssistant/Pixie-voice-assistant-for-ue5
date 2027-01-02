"""User-owned approval of a generated 3D reference, before any 3D work."""
from __future__ import annotations

import hashlib
import threading
import time
import re
import json
import shutil
from dataclasses import dataclass
from pathlib import Path

class PreviewRejected(ValueError):
    """Explicit user rejection, distinct from timeouts and technical failures."""


DISPLAY_TIMEOUT = 20.0
ANSWER_TIMEOUT = 600.0


@dataclass(frozen=True)
class Revision:
    instruction: str


@dataclass
class Request:
    image: Path
    prompt: str
    token: object
    shown: bool = False
    announced: bool = False
    announced_at: float = 0.0
    answer: bool | Revision | None = None
    kind: str = 'object'
    user_input: str = ''
    user_at: float = 0.0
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

    def revise(self, req, instruction):
        instruction=" ".join(str(instruction or "").split())
        if not instruction or len(instruction)>1200:
            return False
        with self._lock:
            if self._request is req and req.shown and req.answer is None:
                req.answer=Revision(instruction)
                return True
        return False

    def revise_voice(self, instruction):
        """A model can phrase the edit, but only a real recent user turn
        tied to the currently visible image can authorize a revision."""
        instruction=" ".join(str(instruction or "").split())
        if not instruction or len(instruction)>1200:
            return False
        with self._lock:
            req=self._request
            if (not req or not req.shown or req.answer is not None or not req.user_input
                    or time.monotonic()-req.user_at>60):
                return False
            req.answer=Revision(instruction)
            req.user_input=""
            return True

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
        def normalize(value):
            phrase = re.sub(r"[^\w\s]+", " ", str(value).casefold())
            return " ".join(phrase.split()).replace("\u0451", "\u0435")
        phrase = normalize(text)
        approve = {"confirm generation", "start generation", "generate this", "yes start generation",
                   "\u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0430\u044e \u0433\u0435\u043d\u0435\u0440\u0430\u0446\u0438\u044e",
                   "\u0434\u0430 \u043d\u0430\u0447\u0438\u043d\u0430\u0439 \u0433\u0435\u043d\u0435\u0440\u0430\u0446\u0438\u044e",
                   "\u0434\u0430 \u0437\u0430\u043f\u0443\u0441\u043a\u0430\u0439 \u0433\u0435\u043d\u0435\u0440\u0430\u0446\u0438\u044e",
                   "\u0437\u0430\u043f\u0443\u0441\u043a\u0430\u0439 \u0433\u0435\u043d\u0435\u0440\u0430\u0446\u0438\u044e",
                   "\u043d\u0430\u0447\u0438\u043d\u0430\u0439 \u0433\u0435\u043d\u0435\u0440\u0430\u0446\u0438\u044e"}
        decline = {"cancel generation", "reject reference", "\u043e\u0442\u043c\u0435\u043d\u0438 \u0433\u0435\u043d\u0435\u0440\u0430\u0446\u0438\u044e",
                   "\u043e\u0442\u043c\u0435\u043d\u0430 \u0433\u0435\u043d\u0435\u0440\u0430\u0446\u0438\u0438"}
        from localization import UI_LOCALIZATION, _ as loc
        approve.update(normalize(loc("asset_preview_voice_confirm",lang)) for lang in UI_LOCALIZATION)
        decline.update(normalize(loc("asset_preview_voice_cancel",lang)) for lang in UI_LOCALIZATION)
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
            req.user_input = str(text).strip()[:1500]
            req.user_at = time.monotonic()
            return False

    def wait(self, image, prompt, check, *, kind="object", display_timeout=DISPLAY_TIMEOUT, answer_timeout=ANSWER_TIMEOUT):
        req = Request(Path(image), str(prompt), object(), kind=kind)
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
                    raise ValueError("Preview could not be displayed; generation not started")
                if shown and answer_deadline is None:
                    answer_deadline = time.monotonic()+answer_timeout
                if answer_deadline is not None and time.monotonic() >= answer_deadline:
                    raise ValueError("Reference approval timed out; generation not started")
                time.sleep(.15)
        finally:
            with self._lock:
                if self._request is req:
                    self._request = None


BROKER = Broker()


def reference_identity(folder, kind="object"):
    folder = Path(folder)
    if kind=="texture":
        image=folder/"T_Surface_BaseColor.png"
        companion=folder/"reference.png"
        key="reference_sha256"
    else:
        companion=folder/"cut.png"
        image=next((p for p in (folder/"reference-original.png", folder/"reference.png", companion)
                    if p.is_file()), None)
        key="cut_sha256"
    if image is None or not image.is_file() or not companion.is_file():
        raise ValueError("Generated preview is missing")
    def digest(p):
        if p.stat().st_size>16*1024*1024 or p.is_symlink() or p.resolve().parent!=folder.resolve():
            raise ValueError("Invalid generated preview")
        return hashlib.sha256(p.read_bytes()).hexdigest()
    return image, dict(preview=image.name, sha256=digest(image), **{key:digest(companion)})


def submit_voice_revision(args):
    from tool_router import current_owner,PIXIE
    if current_owner.get()!=PIXIE:
        return "Only Pixie's current user may request a preview correction."
    if BROKER.revise_voice(args.get("instruction","")):
        return "Correction accepted. FLUX will update this exact image and show a new preview. Do not start a new job."
    return "No current preview with a recent user correction. Ask the user to describe the change or use the preview field."


def review_loop(folder, canonical, prompt, kind, revise, check, write, progress, *, downstream_started=False):
    """Review the exact reference repeatedly. Keep immutable revision inputs so
    a failed edit can resume without corrupting the last displayed image."""
    folder,canonical=Path(folder),Path(canonical)
    state_path=folder/"preview-revisions.json"
    revisions=folder/"preview-revisions"
    approved_path=folder/"preview-approved.json"
    names=(("reference.png","T_Surface_BaseColor.png","flux.json") if kind=="texture" else
           ("reference-original.png","reference.png","cut.png","input.png","flux.json"))

    def copy_images(src,dst):
        dst.mkdir(parents=True,exist_ok=True)
        for name in names:
            source=src/name
            if source.is_file():
                if source.is_symlink() or source.resolve().parent!=src.resolve():
                    raise ValueError("Invalid preview source")
                target=dst/name
                temporary=target.with_suffix(target.suffix+".preview-tmp")
                shutil.copyfile(source,temporary)
                temporary.replace(target)
    def version(n):
        path=revisions/f"{n:04d}"
        for d in (revisions,path):
            if d.is_symlink() or getattr(d,"is_junction",lambda:False)():
                raise ValueError("Redirected preview revision folder")
        if path.resolve().parent!=revisions.resolve() or revisions.resolve().parent!=folder.resolve():
            raise ValueError("Invalid preview revision path")
        return path

    if state_path.exists():
        state=json.loads(state_path.read_text("utf8"))
        if (state.get("kind")!=kind or not isinstance(state.get("history"),list)
                or not all(isinstance(t,str) and 0<len(t)<=1200 for t in state["history"])
                or (state.get("pending") is not None and
                    (not isinstance(state["pending"],str) or not 0<len(state["pending"])<=1200))):
            raise ValueError("Invalid preview revision checkpoint")
        current=version(len(state["history"]))
        if not current.is_dir():
            raise ValueError("Preview revision missing")
    else:
        state={"kind":kind,"history":[],"pending":None}
        current=canonical

    while True:
        check()
        if state["pending"] is not None:
            if downstream_started:
                raise ValueError("Cannot revise after generation began; start a new request")
            instruction=state["pending"]
            next_dir=version(len(state["history"])+1)
            source,_=reference_identity(current,kind)
            progress("Revising reference with FLUX")
            revise(source,next_dir,instruction)
            check()
            reference_identity(next_dir,kind)
            state["history"].append(instruction)
            state["pending"]=None
            write(state_path,state)
            current=next_dir
        image,identity=reference_identity(current,kind)
        try:
            approved=json.loads(approved_path.read_text("utf8"))==identity
        except (OSError,ValueError,TypeError):
            approved=False
        if approved:
            if current!=canonical:
                if downstream_started and reference_identity(canonical,kind)[1]!=identity:
                    raise ValueError("Approved reference changed after generation began")
                if not downstream_started:
                    copy_images(current,canonical)
                    if reference_identity(canonical,kind)[1]!=identity:
                        raise ValueError("Could not commit reviewed image")
            return list(state["history"])
        if approved_path.exists() and downstream_started:
            raise ValueError("Approved reference changed after 3D work began; start a new generation")
        progress("Awaiting reference approval")
        decision=BROKER.wait(image,prompt,check,kind=kind)
        check()
        if reference_identity(current,kind)[1]!=identity:
            raise ValueError("Reference changed while awaiting approval")
        if decision is True:
            # Commit the revision to the canonical worker inputs before recording
            # approval; on interruption copy it again from the immutable revision.
            if current!=canonical:
                copy_images(current,canonical)
                if reference_identity(canonical,kind)[1]!=identity:
                    raise ValueError("Could not commit reviewed image")
            write(approved_path,identity)
            return list(state["history"])
        if decision is False:
            raise PreviewRejected("Reference rejected. Generation not started; wait for a new user request.")
        if not isinstance(decision,Revision) or downstream_started:
            raise ValueError("Cannot revise after generation began; start a new request")
        if not state_path.exists():
            copy_images(current,version(0))
            if reference_identity(version(0),kind)[1]!=identity:
                raise ValueError("Could not preserve original reference")
            current=version(0)
        state["pending"]=decision.instruction
        write(state_path,state)


def tick(panel, lang="en"):
    """Render the review card on the existing panel Tk thread, with no voice notification."""
    import tkinter as tk
    import customtkinter as ctk
    import ui_theme as theme
    from config_loader import load_config
    from PIL import Image, ImageDraw, ImageOps

    from localization import _ as loc
    def tr(key):
        return loc(key,lang)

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
        theme.apply_theme(load_config().get("theme","system"))
        win = ctk.CTkToplevel(panel.root,fg_color=theme.COLOR_BG)
        panel._asset_preview_win = win
        win.withdraw()
        texture=req.kind=="texture"
        title=tr("asset_preview_texture_title" if texture else "asset_preview_object_title")
        win.title("Pixie | "+title)
        win.attributes("-topmost", True)
        win.resizable(False, False)
        scale=max(0.8,min(2.0,getattr(panel,"scale",1.0)))
        sw,sh=win.winfo_screenwidth(),win.winfo_screenheight()
        size=min(390,max(180,int(sw/scale)-100),max(180,int(sh/scale)-330))
        card=theme.card(win)
        card.pack(fill="both",expand=True,padx=16,pady=16)
        heading=ctk.CTkFrame(card,fg_color="transparent")
        heading.pack(fill="x",padx=18,pady=(16,8))
        badge=ctk.CTkLabel(heading,text="FLUX",font=theme.FONT_CAPS,
                           fg_color=theme.ACCENT_SOFT,text_color=theme.ACCENT_2,
                           corner_radius=8,width=56,height=26)
        badge.pack(side="right",anchor="n")
        ctk.CTkLabel(heading,text=title,wraplength=max(140,size-65),justify="left",
                     font=theme.FONT_TITLE,text_color=theme.COLOR_TEXT,anchor="w").pack(side="left")
        with Image.open(req.image) as original:
            if original.width*original.height>16_000_000:
                raise ValueError("Preview too large")
            im=original.convert("RGBA")
            im=ImageOps.contain(im,(size*2,size*2),Image.Resampling.LANCZOS)
        bg=Image.new("RGBA",(size*2,size*2),theme.current_color(theme.COLOR_ENTRY))
        bg.alpha_composite(im,((bg.width-im.width)//2,(bg.height-im.height)//2))
        mask=Image.new("L",bg.size,0)
        ImageDraw.Draw(mask).rounded_rectangle((0,0,bg.width-1,bg.height-1),radius=24,fill=255)
        bg.putalpha(mask)
        photo=ctk.CTkImage(light_image=bg,dark_image=bg,size=(size,size))
        win._pixie_photo=photo
        ctk.CTkLabel(card,image=photo,text="",fg_color="transparent").pack(padx=18,pady=(4,12))
        hint=tr("asset_preview_hint")
        ctk.CTkLabel(card,text=hint,font=theme.FONT_SMALL,text_color=theme.COLOR_TEXT_DIM,
                     anchor="w",wraplength=size,justify="left").pack(fill="x",padx=18,pady=(0,6))
        row=ctk.CTkFrame(card,fg_color="transparent")
        row.pack(fill="x",padx=18,pady=(0,12))
        entry=ctk.CTkEntry(row,placeholder_text=tr("asset_preview_placeholder"),
                           height=40,font=theme.FONT_BODY)
        entry.pack(side="left",expand=True,fill="x",padx=(0,8))
        def revise():
            if BROKER.revise(req,entry.get()):
                win.withdraw()
        theme.button(row,tr("asset_preview_revise"),kind="secondary",height=40,width=105,command=revise).pack(side="right")
        entry.bind("<Return>",lambda event:revise())
        buttons=ctk.CTkFrame(card,fg_color="transparent")
        buttons.pack(fill="x",padx=18,pady=(0,16))
        def finish(approved):
            if BROKER.answer(req,approved):
                win.withdraw()
        theme.button(buttons,tr("asset_preview_cancel"),kind="secondary",height=42,command=lambda:finish(False)).pack(
            side="left",expand=True,fill="x",padx=(0,6))
        theme.button(buttons,tr("asset_preview_apply" if texture else "asset_preview_generate"),
                     kind="primary",height=42,command=lambda:finish(True)).pack(
            side="right",expand=True,fill="x",padx=(6,0))
        win.protocol("WM_DELETE_WINDOW",lambda:finish(False))
        win.bind("<Escape>",lambda event:finish(False))
        win.update_idletasks()
        win.geometry(f"+{max(0,(sw-win.winfo_reqwidth())//2)}+{max(0,(sh-win.winfo_reqheight())//2)}")
        theme.style_frame(win)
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
