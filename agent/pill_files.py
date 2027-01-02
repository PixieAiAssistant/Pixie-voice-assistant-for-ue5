"""Panel attachment and job widgets. All Tk calls stay on the panel thread."""
import ctypes
from collections import deque
import re
import tkinter as tk
from tkinter import filedialog, messagebox
import time, math
import pixie_files as files


def install_drop(panel):
    if getattr(panel,"drop_proc",None):
        return
    from ctypes import wintypes as w
    ptr=ctypes.c_size_t
    signed=ctypes.c_ssize_t
    shell=ctypes.windll.shell32
    ctrl=ctypes.windll.comctl32
    cb=ctypes.WINFUNCTYPE(signed,w.HWND,w.UINT,ptr,signed,ptr,ptr)
    ctrl.DefSubclassProc.restype=signed
    ctrl.DefSubclassProc.argtypes=[w.HWND,w.UINT,ptr,signed]
    ctrl.SetWindowSubclass.argtypes=[w.HWND,cb,ptr,ptr]
    shell.DragQueryFileW.argtypes=[ptr,w.UINT,w.LPWSTR,w.UINT]
    panel.drops=deque()
    @cb
    def callback(hwnd,msg,wp,lp,ident,data):
        if msg==0x202 and hwnd==getattr(panel,"clip_client",None):
            panel.drops.append(None)
            return 0
        if msg==0x233:
            try:
                buf=ctypes.create_unicode_buffer(32768)
                paths=[]
                for i in range(min(9,shell.DragQueryFileW(wp,0xffffffff,None,0))):
                    if shell.DragQueryFileW(wp,i,buf,len(buf)):
                        paths.append(buf.value)
                panel.drops.append(paths)  # Do not reenter Tcl from a Win32 callback.
            finally:
                shell.DragFinish(ptr(wp))
            return 0
        return ctrl.DefSubclassProc(hwnd,msg,wp,lp)
    if ctrl.SetWindowSubclass(panel.hwnd,callback,607,0):
        panel.drop_proc=callback
        shell.DragAcceptFiles(ptr(panel.hwnd),True)
        # Color-keyed pixels pass mouse events through. Cover the clip with a
        # virtually invisible layered window, without painting a visible tile.
        pad=panel.clip_pad=tk.Toplevel(panel.root)
        pad.withdraw()
        pad.overrideredirect(True)
        pad.attributes("-topmost",True)
        pad.attributes("-alpha",0.01)
        pad.configure(bg="black",cursor="hand2")

        pad.update_idletasks()
        hwnd=int(pad.wm_frame(),16) or ctypes.windll.user32.GetParent(pad.winfo_id())
        panel.clip_client=pad.winfo_id()
        if not ctrl.SetWindowSubclass(panel.clip_client,callback,607,0):
            pad.bind("<ButtonRelease-1>",lambda e:picker(panel,panel.clip_ru))
        if ctrl.SetWindowSubclass(hwnd,callback,607,0):
            shell.DragAcceptFiles(ptr(hwnd),True)


def follow(panel,ru):
    panel.clip_ru=ru
    pad=getattr(panel,"clip_pad",None)
    if pad is None:
        return
    while panel.drops:
        paths=panel.drops.popleft()
        if paths is None:
            picker(panel,ru)
        else:
            enqueue(panel,paths)
    if not panel.shown:
        pad.withdraw()
        return
    x,y=panel.root.winfo_rootx(),panel.root.winfo_rooty()
    pad.geometry(f"{round(46*panel.scale)}x{panel.h}+{x}+{y}")
    if not pad.winfo_viewable():
        pad.deiconify()
    if not getattr(panel,"pad_raised",False):
        pad.lift()
        panel.pad_raised=True


def enqueue(panel,paths):
    try:
        files.add(paths)
    except (ValueError,OSError) as exc:
        messagebox.showwarning("Pixie",str(exc),parent=panel.root)
    panel.last_key=None


def picker(panel,ru):
    def choose():
        enqueue(panel,filedialog.askopenfilenames(parent=panel.root,title="Pixie",filetypes=[("Pixie"," ".join("*"+s for s in sorted(files.ALLOWED)))]))
    if not files.pending():
        choose()
        return
    menu=tk.Menu(panel.root,tearoff=False)
    menu.add_command(label="+ Ещё файлы" if ru else "+ Add files",command=choose)
    menu.add_separator()
    for path in files.pending():
        menu.add_command(label="×  "+path.name,command=lambda p=path:files.remove(p))
    menu.add_separator()
    menu.add_command(label="Очистить" if ru else "Clear all",command=files.remove)
    menu.tk_popup(panel.root.winfo_rootx(),panel.root.winfo_rooty()+panel.h)


def progress(panel,lang="en"):
    from job_manager import jobs, HEAVY_JOB_LABELS
    labels={**HEAVY_JOB_LABELS,'local_asset':'3D','material':'Material'}
    active=[j for j in jobs.list(active_only=True) if j.kind in labels and time.time()-j.created>=2] if panel.shown else []
    win=getattr(panel,'job_strip',None)
    if not active:
        if win:win.withdraw()
        return
    if not win:
        win=panel.job_strip=tk.Toplevel(panel.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes('-topmost',True)
        win.attributes("-transparentcolor","#010203")
        win.attributes("-alpha",.94)
        panel.job_canvas=tk.Canvas(win,bg='#010203',highlightthickness=0)
        panel.job_canvas.pack(fill='both',expand=True)
    j=next((job for job in active if job.id==getattr(panel,'strip_job_id',None)),active[0])
    panel.strip_job_id=j.id
    elapsed=max(0,int(time.time()-j.created))
    s=panel.scale
    offset=round(46*s)
    w,h=panel.w-offset,round(34*s)
    x,y=panel.root.winfo_rootx()+offset,panel.root.winfo_rooty()+panel.h+3
    win.geometry(f'{w}x{h}+{x}+{y}')
    if not win.winfo_viewable():win.deiconify()
    c=panel.job_canvas
    c.delete('all')
    stage=' '.join((j.progress[-1] if j.progress else j.state).split())
    match=re.search(r"(?<![\d.])(100|\d{1,2})%",stage)
    percent=int(match[1]) if match else None
    if j.kind not in ("local_asset","material") or any(c in stage for c in ("/","\\","--","=")):
        stage="В работе" if panel.clip_ru else "Working"
    stage={"FLUX reference":"Reference image","TripoSG":"3D shape","GameAsset-Tex":"Painting views","Marigold IID":"Surface properties","UV and high-to-low normal bake":"UV and normals","PBR atlas":"Combining textures"}.get(stage,stage)
    if panel.clip_ru:
        stage={"Reference image":"Эскиз","3D shape":"Геометрия","Painting views":"Текстурирование",
               "Surface properties":"Свойства поверхности","Combining textures":"Сборка текстур",
               "UV and normals":"Развёртка и нормали","Visibility":"Видимость",
               "Importing and checking mesh/material":"Импорт и проверка"}.get(stage,stage)
    from localization import _ as loc
    stage_key={
        "Awaiting reference approval":"asset_preview_wait",
        "Revising reference with FLUX":"asset_preview_revision",
        "Cleaning temporary generation files":"asset_preview_clean",
        "Prepare photo":"asset_preview_prepare_photo",
        "FLUX remove background":"asset_preview_remove_bg",
        "Prepare texture photo":"asset_preview_prepare_texture",
        "FLUX edit":"asset_preview_edit_photo",
        "Pixie: analyzing reference material":"asset_preview_analyze",
        "Assessing reference material: local fallback":"asset_preview_analyze_fallback",
    }.get(stage)
    if stage_key:
        stage=loc(stage_key,lang)
    if stage.startswith("GameAsset-Tex "):
        stage=("Текстурирование " if panel.clip_ru else "Texture denoising ")+stage.split(" ",1)[1]
    if percent is not None and "%" not in stage:
        stage+=f" {percent}%"
    label=labels[j.kind]+(' +'+str(len(active)-1) if len(active)>1 else '')
    from PIL import Image, ImageDraw, ImageFont, ImageTk
    if j.cancel_requested:
        stage='Отмена…' if panel.clip_ru else 'Cancelling…'
    font=getattr(panel,'strip_font',None)
    if font is None or font.size!=round(12*s):
        try:
            font=ImageFont.truetype('segoeui.ttf',round(12*s))
        except OSError:
            font=ImageFont.load_default(size=round(12*s))
        panel.strip_font=font
    line=f'{label} #{j.id}   {stage}'
    frame=Image.new('RGB',(w,h),'#010203')
    draw=ImageDraw.Draw(frame)
    draw.rounded_rectangle((0,0,w-1,h-1),radius=h//2,fill='#232329',outline='#44444a')
    while line and draw.textlength(line,font=font)>w-83*s:line=line[:-1]
    draw.text((10*s,13*s),line,anchor='lm',font=font,fill='white')
    clock=f"{elapsed//60}:{elapsed%60:02}"
    draw.text((w-10*s,13*s),clock,anchor='rm',font=font,fill='#c7b9ff')
    offset=(w-20*s)*.35*(1+math.sin(time.monotonic()*2.6))
    draw.rectangle((10*s,25*s,w-10*s,28*s),fill='#44444a')
    if percent is not None:
        offset=0
    fraction=.3 if percent is None else percent/100
    draw.rectangle((10*s+offset,25*s,10*s+offset+(w-20*s)*fraction,28*s),fill="#ae91ff")
    panel.strip_photo=ImageTk.PhotoImage(frame,master=win)
    c.create_image(0,0,image=panel.strip_photo,anchor='nw')
