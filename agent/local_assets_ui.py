"""Dashboard controls for the optional local model packs."""
from pathlib import Path
import queue
import re
import logging
from localization import _ as loc
import tkinter as tk
import threading
from tkinter import filedialog, messagebox
import customtkinter as ctk

import ml_install as ml
from config_loader import update_config
import ui_theme as theme


def _vram_notice(profile, lang):
    return loc("local_asset_eco",lang) if profile == "eco" else ""


def install_progress(raw, lang):
    """Translate installer status at display time; component names are identifiers."""
    raw = str(raw or "")
    if raw.startswith("local_asset_"):
        return loc(raw,lang)
    prefix = ""
    if match := re.match(r"^(\d+/\d+)\s+(.*)$",raw):
        prefix,raw=match[1]+"  ",match[2]
    special={
        "Reusing installed base runtime":"local_asset_base_reuse",
        "Blender: existing installation":"local_asset_blender_found",
        "Blender: ready":"local_asset_blender_ready",
    }
    if raw in special:return prefix+loc(special[raw],lang)
    if match := re.fullmatch(r"Blender extraction (\d+(?:\.\d+)?)%",raw):
        return prefix+loc("local_asset_unpack",lang,percent=match[1])
    if raw.startswith("Repairing "):
        return prefix+loc("local_asset_repair",lang,component=raw[10:])
    if match := re.fullmatch(r"(.+) (\d+(?:\.\d+)?)%",raw):
        return prefix+loc("local_asset_download",lang,component=match[1],percent=match[2])
    return prefix+loc("local_asset_component",lang,component=raw)


def _install_state(shell):
    if not hasattr(shell,"_local_install"):
        shell._local_install=dict(busy=False,events=queue.Queue(),stop=threading.Event())
    return shell._local_install


def build(parent, shell):
    lang = shell._lang
    def tr(key,**kwargs):
        return loc(key,lang,**kwargs)
    row = ctk.CTkFrame(parent,corner_radius=theme.RADIUS,fg_color=theme.COLOR_CARD,
                       border_width=1,border_color=theme.COLOR_BORDER)
    row.pack(fill="x",pady=(0,12))
    title = tr('local_asset_title')
    enabled = ctk.BooleanVar(value=bool(shell.data.get("local_materials")))
    texts,right=theme.card_head(row,"asset_cube",title)
    status = ctk.StringVar(value=tr('local_asset_description'))
    state = _install_state(shell)
    events,stop = state["events"],state["stop"]
    state["view"]=status
    def requires_update():
        configured=shell.data.get("local_model_root")
        return (not state["busy"] and bool(shell.data.get("local_materials"))
                and isinstance(configured,(str,Path)) and bool(configured)
                and not ml.ready(Path(configured)))
    if not state["busy"] and requires_update():
        status.set(tr('local_asset_update_required'))
    if state["busy"]:
        enabled.set(not stop.is_set())
        status.set(install_progress(state["message"],lang))

    def save(value, **settings):
        expected={"local_materials":value,**settings}
        shell.data = update_config(**expected)
        enabled.set(bool(shell.data.get("local_materials")))
        ok=all(shell.data.get(key)==wanted for key,wanted in expected.items())
        if not ok:
            status.set(tr("settings_save_failed"))
        return ok

    def poll():
        if state["view"] is not status:
            return
        while not events.empty():
            kind,value = events.get()
            state["message"]=value
            status.set(install_progress(value,lang))
            if kind!="progress":
                state["busy"]=False

                if kind=="done" and not stop.is_set():
                    save(True,local_model_root=str(state["root"]))
                else:
                    save(bool(state.get("keep_enabled")) if kind in ("pause","error") else False)
                refresh_update_action()
                return
        if state["busy"]:
            row.after(250,poll)

    if state["busy"]:
        row.after(250,poll)

    def configure():
        if state["busy"]:
            stop.set()
            status.set(tr('local_asset_stopping'))
            return
        try:
            gpu = ml.gpu_info()
        except Exception:
            if messagebox.askokcancel(title,tr('local_asset_gpu_required'),parent=row):
                save(True)
            else:
                enabled.set(False)
            return
        profile = gpu["profile"]
        configured = shell.data.get("local_model_root")
        root = Path(configured) if configured else ml.default_root(profile)
        if root.name!=profile:
            root = ml.default_root(profile)
        existing = ml.ready(root)
        parent_window=row.winfo_toplevel()
        win=tk.Toplevel(parent_window)
        win.withdraw()
        win.overrideredirect(True)
        win.transient(parent_window)
        win.configure(bg=theme.current_color(theme.COLOR_CARD))
        box=ctk.CTkFrame(win,fg_color=theme.COLOR_CARD,corner_radius=0)
        box.pack(fill="both",expand=True)
        theme.icon_tile(box,"asset_cube",size=52).pack(pady=(24,12))
        ctk.CTkLabel(box,text=title,font=theme.FONT_TITLE,text_color=theme.COLOR_TEXT,wraplength=390).pack(padx=28)
        location = ctk.StringVar(value=str(root))
        def close():
            enabled.set(bool(shell.data.get("local_materials")))
            win.destroy()
        win.protocol("WM_DELETE_WINDOW",close)
        def info_text(path):
            download,required=ml.sizes(profile,path)
            text=tr('local_asset_install_info')
            text+="\n\n"+(tr('local_asset_reuse') if ml.ready(path) else
                tr("local_asset_sizes",download=f"{download/1e9:.2f}",required=f"{required/1e9:.2f}"))
            text+="\n"+tr('local_asset_blender_found') if ml.resolve_blender(path) else "\n"+tr('local_asset_blender_install')
            notice=_vram_notice(profile,lang)
            if notice:
                text+="\n\n"+notice
            return text
        detail=tk.StringVar(value=info_text(root))
        ctk.CTkLabel(box,textvariable=detail,wraplength=390,font=theme.FONT_BODY,text_color=theme.COLOR_TEXT_DIM,
                     justify="center").pack(padx=28,pady=(8,12))
        ctk.CTkLabel(box,textvariable=location,wraplength=390,font=theme.FONT_SMALL).pack()
        ctk.CTkLabel(box,text=tr('local_asset_terms'),wraplength=390,
                    font=theme.FONT_SMALL,text_color=theme.COLOR_TEXT_DIM).pack(padx=20,pady=(8,2))
        links=ctk.CTkFrame(box,fg_color="transparent")
        links.pack()
        import subprocess
        def read_terms(file):
            path=Path(__file__).parent/"third_party/local_licenses"/file
            try:
                subprocess.Popen(["notepad.exe",str(path.resolve())])
            except OSError:
                messagebox.showerror(title,tr('local_asset_license_failed'),parent=win)
        for label,file in (("Marigold", "Marigold-OpenRAIL++-M.txt"),
                           ("DINOv3", "DINOv3-LICENSE.md"),
                           ("Blender", "GPL-3.0.txt"),
                           (tr('local_asset_all_terms'), "THIRD_PARTY_NOTICES.md")):
            link=ctk.CTkLabel(links,text=label,font=theme.FONT_SMALL,cursor="hand2")
            link.pack(side="left",padx=6)
            link.bind("<Button-1>",lambda event,f=file:read_terms(f))
        import ue_versions
        project = ue_versions.find_uproject(shell.data.get("ue_project_path"))
        consent = ctk.BooleanVar(value=bool(project and str(project)==shell.data.get("local_geometry_project")))
        if project:
            ctk.CTkCheckBox(box, variable=consent, text=tr("local_asset_geometry_enable",project=project.stem)).pack(pady=5)
            ctk.CTkLabel(box,wraplength=390,font=theme.FONT_SMALL,text_color=theme.COLOR_TEXT_DIM,text=tr('local_asset_geometry_hint')).pack()
        def choose():
            selected = filedialog.askdirectory(parent=win)
            if selected:
                location.set(str(Path(selected)/"PixieLocal"/profile))
                detail.set(info_text(Path(location.get())))
        if not existing:
            theme.button(box,tr('local_asset_folder'),"secondary",command=choose).pack(pady=5)

        def start(remove=False):
            path = Path(location.get())
            if remove and not messagebox.askyesno(title,tr('local_asset_remove_question'),parent=win):
                return
            if state["busy"] or state["view"] is not status:
                return
            state.update(root=path,busy=True,keep_enabled=bool(shell.data.get("local_materials")) and not remove,message='local_asset_checking')
            stop.clear()
            if not save(state["keep_enabled"],local_model_root=str(path),
                        local_geometry_project=str(project) if project and consent.get() and not remove else ""):
                state["busy"]=False
                messagebox.showwarning(title,tr("settings_save_failed"),parent=win)
                return
            close()
            enabled.set(True)
            refresh_update_action()
            status.set(tr('local_asset_checking'))
            def work():
                def report(v):
                    events.put(("progress",v))
                try:
                    if remove:
                        ml.remove_downloads(path,profile,report)
                        events.put(("removed",'local_asset_removed'))
                    else:
                        if ml.ready(path):
                            ml.install_workers(path/"runtime")
                        else:
                            ml.provision(path,profile,stop,report)
                        events.put(("done",'local_asset_ready'))
                except InterruptedError:
                    events.put(("pause",'local_asset_paused'))
                except Exception as exc:
                    logging.getLogger("pixie").exception("Local model setup failed")
                    events.put(("error","local_asset_error"))
            threading.Thread(target=work,daemon=True).start()
            row.after(250,poll)

        if existing:
            theme.button(box,tr('local_asset_remove'),"secondary",command=lambda:start(True)).pack(pady=5)
        buttons=ctk.CTkFrame(box,fg_color="transparent")
        buttons.pack(fill="x",padx=24,pady=(16,22))
        buttons.grid_columnconfigure((0,1),weight=1,uniform="half")
        theme.button(buttons,tr('local_asset_not_now'),"secondary",command=close).grid(row=0,column=0,sticky="ew",padx=(0,5))
        action=tr('local_asset_enable') if existing else (tr('local_asset_update') if requires_update() else tr('local_asset_install'))
        theme.button(buttons,action,"primary",command=start).grid(row=0,column=1,sticky="ew",padx=(5,0))
        win.update_idletasks()
        w,h=win.winfo_reqwidth(),win.winfo_reqheight()
        left,top,right,bottom=theme._work_area(parent_window)
        x=max(left,min(parent_window.winfo_rootx()+(parent_window.winfo_width()-w)//2,right-w))
        y=max(top,min(parent_window.winfo_rooty()+(parent_window.winfo_height()-h)//2,bottom-h))
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.deiconify()
        theme._round_window(win,theme.current_color(theme.COLOR_BORDER_STRONG),large=True)
        win.grab_set()
        win.bind("<Escape>",lambda event:close())

    def toggle():
        if state["busy"]:
            stop.set()
            status.set(tr('local_asset_stopping'))
            enabled.set(False)
        elif not enabled.get():
            if save(False):
                status.set(tr('local_asset_off'))
            refresh_update_action()
        else:
            configure()
    theme.switch(right,enabled,toggle).pack(side="right")
    update_button=None
    def refresh_update_action():
        nonlocal update_button
        needed=requires_update()
        if needed and update_button is None:
            update_button=theme.button(right,tr('local_asset_update'),"secondary",command=configure)
            update_button.pack(side="right",padx=(0,8))
        elif not needed and update_button is not None:
            update_button.destroy()
            update_button=None
    refresh_update_action()
    theme.autowrap(ctk.CTkLabel(texts,textvariable=status,font=theme.FONT_SMALL,height=16,
                   text_color=theme.COLOR_TEXT_DIM,anchor="w",justify="left"),minimum=90).pack(anchor="w",fill="x")
