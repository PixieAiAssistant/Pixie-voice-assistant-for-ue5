"""Dashboard controls for the optional local model packs."""
from pathlib import Path
import queue
import tkinter as tk
import threading
from tkinter import filedialog, messagebox
import customtkinter as ctk

import ml_install as ml
from config_loader import update_config
import ui_theme as theme


def _vram_notice(profile, ru):
    if profile != "eco":
        return ""
    return ("Экспериментальный режим: 8 ГБ видеопамяти. Возможны остановки из-за нехватки VRAM (Out of Memory). Рекомендуется 12 ГБ и больше." if ru else
            "Experimental mode: 8 GB VRAM. Generation may stop with an out-of-memory error. 12 GB or more recommended.")


def _install_state(shell):
    if not hasattr(shell,"_local_install"):
        shell._local_install=dict(busy=False,events=queue.Queue(),stop=threading.Event())
    return shell._local_install


def build(parent, shell):
    ru = shell._lang=="ru"
    def tr(a,b):
        return a if ru else b
    row = ctk.CTkFrame(parent,corner_radius=theme.RADIUS,fg_color=theme.COLOR_CARD,
                       border_width=1,border_color=theme.COLOR_BORDER)
    row.pack(fill="x",pady=(0,12))
    title = tr("Локальная генерация ассетов","Local asset generation")
    enabled = ctk.BooleanVar(value=bool(shell.data.get("local_materials")))
    texts,right=theme.card_head(row,"asset_cube",title)
    status = ctk.StringVar(value=tr("Создаёт модели и материалы на этом компьютере","Creates models and materials on this computer"))
    state = _install_state(shell)
    events,stop = state["events"],state["stop"]
    state["view"]=status
    def requires_update():
        configured=shell.data.get("local_model_root")
        return (not state["busy"] and bool(shell.data.get("local_materials"))
                and isinstance(configured,(str,Path)) and bool(configured)
                and not ml.ready(Path(configured)))
    if not state["busy"] and requires_update():
        status.set(tr("Требуется обновление компонентов.","Model pack update required."))
    if state["busy"]:
        enabled.set(not stop.is_set())
        status.set(state["message"])

    def save(value, **settings):
        enabled.set(value)
        shell.data = update_config(local_materials=value,**settings)

    def poll():
        if state["view"] is not status:
            return
        while not events.empty():
            kind,value = events.get()
            state["message"]=value
            status.set(value)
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
            status.set(tr("Остановка…","Stopping…"))
            return
        try:
            gpu = ml.gpu_info()
        except Exception:
            if messagebox.askokcancel(title,tr("Для 3D нужна NVIDIA с CUDA 13 и 8 ГБ. Включить только процедурные материалы?",
                    "3D requires NVIDIA CUDA 13 and 8 GB. Enable procedural materials only?"),parent=row):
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
            text=tr("Создаёт 3D-модели и материалы на вашем ПК. Во время работы видеокарта будет сильно загружена.",
                    "Builds 3D models and materials on your PC. Expect heavy GPU use while generating.")
            text+="\n\n"+(tr("Модели уже установлены. Загрузка не нужна.","Installed models will be reused.") if ml.ready(path) else
                tr("Загрузка до ","Download up to ")+f"{download/1e9:.2f} GB · "+tr("на диске ","disk space ")+f"{required/1e9:.2f} GB")
            text+="\n"+tr("Blender найден. Используется установленная версия.","Blender found. Existing installation will be reused.") if ml.resolve_blender(path) else "\n"+tr("Blender 4.5 LTS будет установлен автоматически в эту папку.","Blender 4.5 LTS will be installed automatically in this folder.")
            notice=_vram_notice(profile,ru)
            if notice:
                text+="\n\n"+notice
            return text
        detail=tk.StringVar(value=info_text(root))
        ctk.CTkLabel(box,textvariable=detail,wraplength=390,font=theme.FONT_BODY,text_color=theme.COLOR_TEXT_DIM,
                     justify="center").pack(padx=28,pady=(8,12))
        ctk.CTkLabel(box,textvariable=location,wraplength=390,font=theme.FONT_SMALL).pack()
        ctk.CTkLabel(box,text=tr("Нажимая «Включить», «Установить» или «Обновить», вы принимаете условия сторонних лицензий и обязуетесь соблюдать ограничения использования (Marigold OpenRAIL++-M и DINOv3).",
                    "By selecting Enable, Install or Update, you accept the third-party terms and agree to comply with use restrictions, including Marigold OpenRAIL++-M and DINOv3."),wraplength=390,
                    font=theme.FONT_SMALL,text_color=theme.COLOR_TEXT_DIM).pack(padx=20,pady=(8,2))
        links=ctk.CTkFrame(box,fg_color="transparent")
        links.pack()
        import subprocess
        def read_terms(file):
            path=Path(__file__).parent/"third_party/local_licenses"/file
            try:
                subprocess.Popen(["notepad.exe",str(path.resolve())])
            except OSError:
                messagebox.showerror(title,tr("Не удалось открыть текст лицензии.","Cannot open license text."),parent=win)
        for label,file in (("Marigold", "Marigold-OpenRAIL++-M.txt"),
                           ("DINOv3", "DINOv3-LICENSE.md"),
                           ("Blender", "GPL-3.0.txt"),
                           (tr("Все лицензии","All terms"), "THIRD_PARTY_NOTICES.md")):
            link=ctk.CTkLabel(links,text=label,font=theme.FONT_SMALL,cursor="hand2")
            link.pack(side="left",padx=6)
            link.bind("<Button-1>",lambda event,f=file:read_terms(f))
        import ue_versions
        project = ue_versions.find_uproject(shell.data.get("ue_project_path"))
        consent = ctk.BooleanVar(value=bool(project and str(project)==shell.data.get("local_geometry_project")))
        if project:
            ctk.CTkCheckBox(box, variable=consent, text=tr(
                f"Включать Geometry Script при запуске {project.stem} через Pixie",
                f"Enable Geometry Script when Pixie opens {project.stem}")).pack(pady=5)
            ctk.CTkLabel(box,wraplength=390,font=theme.FONT_SMALL,text_color=theme.COLOR_TEXT_DIM,text=tr(
                "Без плагина останется локальная карта нормалей. Открытый редактор не перезапускается.",
            "Without the plugin the local normal map stays in use. No editor restart.")).pack()
        def choose():
            selected = filedialog.askdirectory(parent=win)
            if selected:
                location.set(str(Path(selected)/"PixieLocal"/profile))
                detail.set(info_text(Path(location.get())))
        if not existing:
            theme.button(box,tr("Изменить папку","Change folder"),"secondary",command=choose).pack(pady=5)

        def start(remove=False):
            path = Path(location.get())
            if remove and not messagebox.askyesno(title,tr("Удалить проверенные загрузки моделей и пакетов?","Remove verified model downloads and packages?"),parent=win):
                return
            if state["busy"] or state["view"] is not status:
                return
            state.update(root=path,busy=True,keep_enabled=bool(shell.data.get("local_materials")) and not remove,message=tr("Проверка…","Checking…"))
            stop.clear()
            close()
            save(state["keep_enabled"],local_model_root=str(path),
                 local_geometry_project=str(project) if project and consent.get() and not remove else "")
            enabled.set(True)
            refresh_update_action()
            status.set(tr("Проверка…","Checking…"))
            def work():
                def report(v):
                    events.put(("progress",v))
                try:
                    if remove:
                        ml.remove_downloads(path,profile,report)
                        events.put(("removed",tr("Загрузки удалены","Downloads removed")))
                    else:
                        if ml.ready(path):
                            ml.install_workers(path/"runtime")
                        else:
                            ml.provision(path,profile,stop,report)
                        events.put(("done",tr("Готово. Для быстрого обновления голосовых инструментов ненадолго выключите микрофон.","Ready. Mute mic briefly for a faster tool refresh.")))
                except InterruptedError:
                    events.put(("pause",tr("Пауза. Включите снова для продолжения.","Paused. Switch on again to resume.")))
                except Exception as exc:
                    events.put(("error",str(exc)[:130]))
            threading.Thread(target=work,daemon=True).start()
            row.after(250,poll)

        if existing:
            theme.button(box,tr("Удалить загрузки","Remove downloads"),"secondary",command=lambda:start(True)).pack(pady=5)
        buttons=ctk.CTkFrame(box,fg_color="transparent")
        buttons.pack(fill="x",padx=24,pady=(16,22))
        buttons.grid_columnconfigure((0,1),weight=1,uniform="half")
        theme.button(buttons,tr("Не сейчас","Not now"),"secondary",command=close).grid(row=0,column=0,sticky="ew",padx=(0,5))
        action=tr("Включить","Enable") if existing else (tr("Обновить","Update") if requires_update() else tr("Установить","Install"))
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
            status.set(tr("Остановка…","Stopping…"))
            enabled.set(False)
        elif not enabled.get():
            save(False)
            refresh_update_action()
            status.set(tr("Выключено","Off"))
        else:
            configure()
    theme.switch(right,enabled,toggle).pack(side="right")
    update_button=None
    def refresh_update_action():
        nonlocal update_button
        needed=requires_update()
        if needed and update_button is None:
            update_button=theme.button(right,tr("Обновить","Update"),"secondary",command=configure)
            update_button.pack(side="right",padx=(0,8))
        elif not needed and update_button is not None:
            update_button.destroy()
            update_button=None
    refresh_update_action()
    theme.autowrap(ctk.CTkLabel(texts,textvariable=status,font=theme.FONT_SMALL,height=16,
                   text_color=theme.COLOR_TEXT_DIM,anchor="w",justify="left"),minimum=90).pack(anchor="w",fill="x")
