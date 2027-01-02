"""Panel attachment and job widgets. All Tk calls stay on the panel thread."""
import ctypes
from collections import deque
import re
import tkinter as tk
from tkinter import filedialog, messagebox
import time, math
import pixie_files as files
from localization import _ as loc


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
            pad.bind("<ButtonRelease-1>",lambda e:picker(panel,getattr(panel,"clip_lang","en")))
        if ctrl.SetWindowSubclass(hwnd,callback,607,0):
            shell.DragAcceptFiles(ptr(hwnd),True)


def follow(panel,lang):
    panel.clip_lang=lang
    pad=getattr(panel,"clip_pad",None)
    if pad is None:
        return
    while panel.drops:
        paths=panel.drops.popleft()
        if paths is None:
            picker(panel,lang)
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


def attachment_error(exc, lang):
    key={
        "Select a local file":"attach_select",
        "Unsupported or missing file":"attach_invalid",
        "File exceeds 64 MiB":"attach_too_large",
        "Maximum 8 files":"attach_limit",
    }.get(str(exc),"attach_error")
    return loc(key,lang)


def enqueue(panel,paths):
    try:
        files.add(paths)
    except (ValueError,OSError) as exc:
        messagebox.showwarning("Pixie",attachment_error(exc,getattr(panel,"clip_lang","en")),parent=panel.root)
    panel.last_key=None


def picker(panel,lang):
    def choose():
        enqueue(panel,filedialog.askopenfilenames(parent=panel.root,title=loc("attach_select",lang),
            filetypes=[(loc("attach_types",lang)," ".join("*"+s for s in sorted(files.ALLOWED)))]))
    if not files.pending():
        choose()
        return
    menu=tk.Menu(panel.root,tearoff=False)
    menu.add_command(label=loc("attach_add",lang),command=choose)
    menu.add_separator()
    for path in files.pending():
        menu.add_command(label="x  "+path.name,command=lambda p=path:files.remove(p))
    menu.add_separator()
    menu.add_command(label=loc("attach_clear",lang),command=files.remove)
    menu.tk_popup(panel.root.winfo_rootx(),panel.root.winfo_rooty()+panel.h)


def work_area(panel):
    """Work area (including taskbar exclusion) of the monitor nearest the pill."""
    root=panel.root
    try:
        from ctypes import wintypes as w
        class Info(ctypes.Structure):
            _fields_=[("cbSize",w.DWORD),("rcMonitor",w.RECT),("rcWork",w.RECT),("dwFlags",w.DWORD)]
        user32=ctypes.windll.user32
        user32.MonitorFromPoint.argtypes=[w.POINT,w.DWORD]
        user32.MonitorFromPoint.restype=w.HANDLE
        user32.GetMonitorInfoW.argtypes=[w.HANDLE,ctypes.POINTER(Info)]
        user32.GetMonitorInfoW.restype=w.BOOL
        monitor=user32.MonitorFromPoint(w.POINT(root.winfo_rootx()+panel.w//2,root.winfo_rooty()+panel.h//2),2)
        info=Info()
        info.cbSize=ctypes.sizeof(info)
        if monitor and user32.GetMonitorInfoW(monitor,ctypes.byref(info)):
            r=info.rcWork
            return r.left,r.top,r.right,r.bottom
    except Exception:
        pass
    try:
        x,y,w,h=panel._virtual_screen()
        return x,y,x+w,y+h
    except Exception:
        return 0,0,root.winfo_screenwidth(),root.winfo_screenheight()


def compute_layout(pill, bounds, gap, *, chat=None, strip=None, island=None):
    """Allocate the three floating surfaces in two non-overlapping stacks.

    A chat is given priority and may reduce height on a small monitor.
    The activity strip comes next so long tasks remain visible. In a physically
    too-small work area, hide a lower-priority surface instead of overlapping.
    All geometry uses one monitor's work area, not the primary/virtual screen.
    """
    x,y,pw,ph=map(int,pill)
    left,top,right,bottom=map(int,bounds)
    gap=max(1,int(gap))
    # Distance available above/below the pill, after reserving one gap.
    edges={"above":min(bottom,y)-gap,"below":max(top,y+ph)+gap}
    order=("above","below") if y+ph/2>(top+bottom)/2 else ("below","above")
    layout={}
    def room(side):
        return max(0,edges[side]-top if side=="above" else bottom-edges[side])
    def put(name,size,preferred,*,shrink=False):
        if not size:return
        w,h=map(int,size)
        if w<=0 or h<=0 or right<=left:return
        if w>right-left and not shrink:return
        w=min(w,right-left)
        side=next((v for v in preferred if room(v)>=h),None)
        if side is None and shrink:
            side=max(preferred,key=room)
            h=min(h,room(side))
        if side is None or h<=0:return
        px=x+(pw-w)//2 if name=="chat" else x+pw-w
        px=max(left,min(px,right-w))
        if side=="above":
            yy=edges[side]-h
            edges[side]=yy-gap
        else:
            yy=edges[side]
            edges[side]=yy+h+gap
        layout[name]=(px,yy,w,h)
    put("chat",chat,order,shrink=True)
    put("strip",strip,("below","above"))
    put("island",island,order)
    return layout


def active_jobs(panel):
    from job_manager import jobs, HEAVY_JOB_LABELS
    labels={**HEAVY_JOB_LABELS,"local_asset":"3D","material":"Material"}
    return [j for j in jobs.list(active_only=True)
            if j.kind in labels and time.time()-j.created>=2] if panel.shown else []


def strip_size(panel):
    return panel.w-round(46*panel.scale),round(34*panel.scale)


def layout(panel,island_size=None,include_strip=True,chat_size=None):
    chat=getattr(panel,"chat",None)
    if chat_size is None and chat is not None and (chat.open or chat.shown):
        chat_size=(getattr(chat,"desired_w",chat.w),getattr(chat,"desired_h",chat.h))
    island=getattr(panel,"island",None)
    if island_size is None:
        island_size=island.size if island is not None and island.shown else None
    root=panel.root
    return compute_layout((root.winfo_rootx(),root.winfo_rooty(),panel.w,panel.h),work_area(panel),
                          round(8*panel.scale),chat=chat_size,
                          strip=strip_size(panel) if include_strip and active_jobs(panel) else None,
                          island=island_size)


_STAGE_KEYS={
    "FLUX reference":"asset_stage_reference",
    "Reference image":"asset_stage_reference",
    "TripoSG":"asset_stage_shape",
    "3D shape":"asset_stage_shape",
    "GameAsset-Tex":"asset_stage_paint",
    "Painting views":"asset_stage_paint",
    "Marigold IID":"asset_stage_surface",
    "Surface properties":"asset_stage_surface",
    "UV and high-to-low normal bake":"asset_stage_uv_bake",
    "UV and normals":"asset_stage_uv_bake",
    "PBR atlas":"asset_stage_atlas",
    "Combining textures":"asset_stage_atlas",
    "Visibility":"asset_stage_visibility",
    "Importing and checking mesh/material":"asset_stage_import",
    "Awaiting reference approval":"asset_preview_wait",
    "Revising reference with FLUX":"asset_preview_revision",
    "FLUX reference revision":"asset_preview_revision",
    "FLUX texture revision":"asset_preview_revision",
    "Cleaning temporary generation files":"asset_preview_clean",
    "Prepare photo":"asset_preview_prepare_photo",
    "FLUX remove background":"asset_preview_remove_bg",
    "Prepare texture photo":"asset_preview_prepare_texture",
    "FLUX edit":"asset_preview_edit_photo",
    "Pixie: analyzing reference material":"asset_preview_analyze",
    "Assessing reference material: local fallback":"asset_preview_analyze_fallback",
    "Assessing reference material":"asset_stage_assess",
    "Waiting for memory":"asset_stage_memory",
    "Surface maps":"asset_stage_surface_map",
    "Generating procedural maps":"asset_stage_surface_map",
    "FLUX surface":"asset_stage_swatch",
    "Cleaning hidden shells":"asset_stage_hidden",
    "Direct3D-V3 geometry":"asset_stage_refine",
    "Moderate geometry reduction":"asset_stage_reduce",
    "Cleaning refined geometry":"asset_stage_postclean",
    "Selective mesh optimization":"asset_stage_optimize",
    "Visibility-weighted UV":"asset_stage_unwrap",
    "Blender UV packing":"asset_stage_pack",
    "Validating packed UV":"asset_stage_uv_check",
    "Marigold material maps":"asset_stage_material_maps",
    "PBR tile and normal bake":"asset_stage_tile_bake",
    "Reference alignment":"asset_stage_align",
    "Direct3D-V3 Albedo":"asset_stage_albedo",
    "Canonical surface views":"asset_stage_views",
    "PBR atlas and normal bake":"asset_stage_atlas_bake",
    "Waiting for Unreal Editor":"asset_stage_wait_editor",
    "Keeping local normal map to preserve editor memory":"asset_stage_keep_normals",
    "Keeping local normal map: memory check unavailable":"asset_stage_keep_normals",
    "queued":"asset_job_waiting",
    "pending":"asset_job_waiting",
    "running":"asset_job_working",
}


def stage_label(raw, kind, lang, *, cancelled=False):
    """Localize the stable stage identifier; only numeric progress is exposed."""
    stage=" ".join(str(raw or "").split())
    match=re.search(r"(?<![\d.])(100|\d{1,2})%",stage)
    percent=int(match[1]) if match else None
    if cancelled:
        return loc("asset_job_cancel",lang),None
    if kind not in ("local_asset","material"):
        return loc("asset_job_working",lang),None
    base=stage[:match.start()].strip() if match else stage
    key=_STAGE_KEYS.get(base,"asset_job_working")
    if base.startswith("Importing "):key="asset_stage_import"
    if base=="GameAsset-Tex" and match:
        key="asset_stage_denoise"
    label=loc(key,lang)
    if percent is not None:
        label+=f" {percent}%"
        if match:
            # geometry phase and ETA are numeric metadata, never raw command paths.
            details=stage[match.end():]
            phase=re.search(r"\b(512|1024)\b",details)
            eta=re.search(r"~(\d+)s\b",details)
            if phase:label+=" \u2022 "+phase[1]
            if eta:label+=" \u2022 "+loc("asset_stage_seconds",lang,seconds=eta[1])
    return label,percent


def follow_strip(panel):
    # Reposition the already-rendered strip on intervening animation/drag ticks.
    # Keep expensive image/font rendering on the original three-tick cadence.
    win=getattr(panel,'job_strip',None)
    if win is None or not win.winfo_viewable():
        return
    box=layout(panel).get("strip")
    if box is None:
        win.withdraw()
    else:
        x,y,w,h=box
        win.geometry(f'{w}x{h}+{x}+{y}')


def progress(panel,lang="en"):
    from job_manager import HEAVY_JOB_LABELS
    labels={**HEAVY_JOB_LABELS,'local_asset':'3D','material':loc("asset_job_material",lang)}
    active=active_jobs(panel)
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
    box=layout(panel).get("strip")
    if box is None:
        win.withdraw()
        return
    x,y,w,h=box
    win.geometry(f'{w}x{h}+{x}+{y}')
    if not win.winfo_viewable():win.deiconify()
    c=panel.job_canvas
    c.delete('all')
    stage,percent=stage_label(j.progress[-1] if j.progress else j.state,j.kind,lang,
                              cancelled=j.cancel_requested)
    label=labels[j.kind]+(' +'+str(len(active)-1) if len(active)>1 else '')
    from PIL import Image, ImageDraw, ImageFont, ImageTk
    font=getattr(panel,'strip_font',None)
    font_name={"zh":"msyh.ttc","hi":"Nirmala.ttf"}.get(lang,"segoeui.ttf")
    font_size=round(12*s)
    if font is None or getattr(panel,"strip_font_key",None)!=(font_name,font_size):
        try:
            font=ImageFont.truetype(font_name,font_size)
        except OSError:
            try:font=ImageFont.truetype("segoeui.ttf",font_size)
            except OSError:font=ImageFont.load_default(size=font_size)
        panel.strip_font=font
        panel.strip_font_key=(font_name,font_size)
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
