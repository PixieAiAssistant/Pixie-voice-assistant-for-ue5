"""Local Blender dependency: no second install, safe resumable extraction and consent sizes."""
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch
import json
import zipfile
import pytest
import blender_runtime as b
import ml_install as ml


def test_existing_blender_reused_without_download(tmp_path):
    existing = tmp_path / "external" / "blender.exe"
    existing.parent.mkdir()
    existing.write_bytes(b"stub")
    with patch("content_tools.find_blender", return_value=str(existing)), patch.object(b, "_version", return_value=(5,3,1)):
        assert b.resolve_blender(tmp_path / "models") == existing
        download = Mock()
        assert b.ensure_blender(tmp_path / "models", Event(), print, download) == existing
        download.assert_not_called()
        assert not (tmp_path / "models").exists()


def test_outdated_path_does_not_hide_compatible_blender(tmp_path):
    old = tmp_path / "old" / "blender.exe"
    new = tmp_path / "new" / "blender.exe"
    for exe in (old,new):
        exe.parent.mkdir()
        exe.write_bytes(b"stub")
    def version(path,*args):
        return (3,6,0) if Path(path)==old else (4,5,9)
    with patch("content_tools.find_blender",return_value=str(old)), patch("content_tools._blender_from_registry",return_value=[new]), patch("content_tools._blender_from_folders",return_value=[]), patch.object(b,"_version",side_effect=version):
        assert b.resolve_blender(tmp_path) == new


def fixture_archive(root, entries=None):
    archive=root/b.ARCHIVE
    archive.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(archive,"w") as z:
        for name,value in (entries or {f"{b.STEM}/blender.exe":b"executable",f"{b.STEM}/license.txt":b"GPL"}).items():
            z.writestr(name,value)
    return archive


def test_download_extract_and_reuse_managed_blender(tmp_path):
    root=tmp_path/"PixieLocal"/"sg"
    root.mkdir(parents=True)
    archive=fixture_archive(root)
    installer=Mock(return_value=None)
    with patch("content_tools.find_blender",return_value=""), patch("content_tools._blender_from_registry",return_value=[]), patch("content_tools._blender_from_folders",return_value=[]), patch("content_tools._local_drives",return_value=[]), patch.dict("os.environ",{"LOCALAPPDATA":str(tmp_path)}), patch.object(b,"_version",return_value=b.VERSION):
        result=b.ensure_blender(root,Event(),lambda _:None,installer)
        installer.assert_called_once()
        assert installer.call_args.args[1] == b.PACKAGE
        expected=root/"blender"/b.STEM/"blender.exe"
        assert result==expected
        assert expected.read_bytes()==b"executable"
        marker=expected.parent/b.MARKER
        assert json.loads(marker.read_text('utf-8')) == {"sha256":b.SHA256}
        assert b.resolve_blender(root)==expected
        # A second local model profile can reuse the same portable installation.
        assert b.resolve_blender(root.parent/"eco")==expected
        assert b.ensure_blender(root,Event(),lambda _:None,installer)==expected
        installer.assert_called_once()


def test_extract_rejects_traversal(tmp_path):
    archive=fixture_archive(tmp_path,{f"{b.STEM}/../../outside.txt":b"oops"})
    with pytest.raises(ValueError,match="Unsafe"):
        b._extract(tmp_path,archive,Event(),print)
    assert not (tmp_path/"outside.txt").exists()
    assert not (tmp_path/"blender"/b.STEM).exists()


def test_cancelled_install_is_not_ready_and_can_resume(tmp_path):
    archive=fixture_archive(tmp_path)
    stop=Event()
    stop.set()
    installer=Mock()
    with pytest.raises(InterruptedError):
        b.ensure_blender(tmp_path,stop,print,installer)
    installer.assert_not_called()
    with pytest.raises(InterruptedError):
        b._extract(tmp_path,archive,stop,print)
    assert b._managed(tmp_path) is None
    stop.clear()
    with patch.object(b,"_version",return_value=b.VERSION):
        result=b._extract(tmp_path,archive,stop,print)
        assert result==tmp_path/"blender"/b.STEM/"blender.exe"
        assert b._managed(tmp_path)==result


def test_repair_owned_portable_blender_without_touching_unknown_folder(tmp_path):
    archive=fixture_archive(tmp_path)
    target=tmp_path/"blender"/b.STEM
    target.mkdir(parents=True)
    (target/"user-file.txt").write_text("keep")
    with patch.object(b,"_version",return_value=b.VERSION):
        with pytest.raises(ValueError,match="unmanaged"):
            b._extract(tmp_path,archive,Event(),lambda _:None)
        assert (target/"user-file.txt").read_text()=="keep"
        (target/b.MARKER).write_text(json.dumps({"sha256":b.SHA256}))
        result=b._extract(tmp_path,archive,Event(),lambda _:None)
        assert result==target/"blender.exe" and result.read_bytes()==b"executable"
        backup=next(target.parent.glob(b.STEM+".pixie-corrupt-*"))
        assert (backup/"user-file.txt").read_text()=="keep"
        assert b._managed(tmp_path)==result


def test_missing_blender_adds_disk_and_download_cost(tmp_path):
    with patch.object(ml,"resolve_blender",return_value=tmp_path/"existing.exe"):
        present=ml.sizes("sg",tmp_path)
    with patch.object(ml,"resolve_blender",return_value=None):
        absent=ml.sizes("sg",tmp_path)
    assert absent[0]-present[0]==b.SIZE
    assert absent[1]-present[1]>=b.SIZE+b.EXPANSION
    with patch.object(b,"resolve_blender",return_value=None):
        need=b.required_space(tmp_path,lambda *_:(0,0))
    assert need==2*b.SIZE+b.EXPANSION


def test_provision_only_missing_blender_reuses_model_pack(tmp_path):
    stop=Event()
    with patch.object(ml,"models_ready",return_value=True), patch.object(b,"required_space",return_value=0), patch.object(b,"ensure_blender") as ensure, patch.object(ml,"install_workers") as workers, patch.object(ml,"install") as install:
        ml.provision(tmp_path,"sg",stop,print)
        ensure.assert_called_once()
        workers.assert_called_once_with(tmp_path/"runtime")
        install.assert_not_called()


def test_toggle_dialog_discloses_reuse_and_terms(tmp_path):
    """The actual Home-card toggle consults the chosen folder before consent."""
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    import local_assets_ui as ui
    root=tmp_path/"sg"
    shell=SimpleNamespace(_lang="en",data={"local_model_root":str(root)})
    with patch.object(ui,"ctk") as ctk, patch.object(ui,"tk") as tk, patch.object(ui,"theme") as theme, patch("ue_versions.find_uproject",return_value=None), patch.object(ml,"gpu_info",return_value={"profile":"sg"}), patch.object(ml,"ready",return_value=False), patch.object(ml,"resolve_blender",return_value=tmp_path/"blender.exe") as resolve, patch.object(ml,"sizes",return_value=(200,400)) as sizes:
        theme.card_head.return_value=(Mock(),Mock())
        theme._work_area.return_value=(0,0,1920,1080)
        tk.BooleanVar.return_value.get.return_value=True
        win=tk.Toplevel.return_value
        win.winfo_reqwidth.return_value=420
        win.winfo_reqheight.return_value=520
        parent=ctk.CTkFrame.return_value.winfo_toplevel.return_value
        parent.winfo_rootx.return_value=100
        parent.winfo_rooty.return_value=100
        parent.winfo_width.return_value=800
        parent.winfo_height.return_value=700
        ui.build(MagicMock(),shell)
        toggle=theme.switch.call_args.args[2]
        toggle()
        sizes.assert_called_with("sg",root)
        resolve.assert_called_with(root)
        text=[call.kwargs.get("value","") for call in tk.StringVar.call_args_list]
        assert any("Blender found" in value for value in text)
        assert any(call.kwargs.get("text")=="DINOv3" for call in ctk.CTkLabel.call_args_list)
        assert any(call.kwargs.get("text")=="Blender" for call in ctk.CTkLabel.call_args_list)
        assert any(call.kwargs.get("text")=="Marigold" for call in ctk.CTkLabel.call_args_list)
        assert any(call.kwargs.get("text")=="All terms" for call in ctk.CTkLabel.call_args_list)
        assert any("use restrictions" in str(call.kwargs.get("text")) for call in ctk.CTkLabel.call_args_list)



@pytest.mark.parametrize("fail",[False,True])
def test_old_enabled_pack_offers_update_without_silent_config_change(tmp_path,fail):
    """Existing opt-in remains ON; update opens consent and never starts downloads silently."""
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    import local_assets_ui as ui
    root=tmp_path/"sg"
    shell=SimpleNamespace(_lang="en",data={"local_model_root":str(root),"local_materials":True})
    with patch.object(ui,"ctk") as ctk, patch.object(ui,"tk") as tk, patch.object(ui,"theme") as theme, patch("ue_versions.find_uproject",return_value=None), patch.object(ml,"gpu_info",return_value={"profile":"sg"}), patch.object(ml,"ready",return_value=False) as ready, patch.object(ml,"resolve_blender",return_value=tmp_path/"blender.exe"), patch.object(ml,"sizes",return_value=(200,400)), patch.object(ui,"update_config",side_effect=lambda **changes:{**shell.data,**changes}) as save, patch.object(ui.threading,"Thread") as thread, patch.object(ml,"provision") as provision:
        theme.card_head.return_value=(Mock(),Mock())
        theme._work_area.return_value=(0,0,1920,1080)
        tk.Toplevel.return_value.winfo_reqwidth.return_value=420
        tk.Toplevel.return_value.winfo_reqheight.return_value=520
        parent=ctk.CTkFrame.return_value.winfo_toplevel.return_value
        parent.winfo_rootx.return_value=100
        parent.winfo_rooty.return_value=100
        parent.winfo_width.return_value=800
        parent.winfo_height.return_value=700
        ctk.StringVar.return_value.get.return_value=str(root)
        ui.build(MagicMock(),shell)
        assert ctk.BooleanVar.call_args_list[0].kwargs["value"] is True
        assert ctk.StringVar.return_value.set.call_args_list[0].args[0]=="Model pack update required."
        update=next(call for call in theme.button.call_args_list if call.args[1]=="Update")
        save.assert_not_called(); thread.assert_not_called(); provision.assert_not_called()
        # Launches consent dialog, but not a background install.
        update.kwargs["command"]()
        save.assert_not_called(); thread.assert_not_called(); provision.assert_not_called()
        accept=[call for call in theme.button.call_args_list if call.args[1]=="Update"][-1]
        assert accept.args[2]=="primary"
        accept.kwargs["command"]()
        assert save.call_args.kwargs["local_materials"] is True
        assert shell._local_install["busy"]
        target=thread.call_args.kwargs["target"]
        if fail:
            provision.side_effect=RuntimeError("fixture failure")
        target()
        provision.assert_called_once()
        assert provision.call_args.args[0]==root
        if not fail:
            ready.return_value=True
        # Terminal event from the installer updates the current Home view.
        poll=ctk.CTkFrame.return_value.after.call_args.args[1]
        poll()
        assert shell.data["local_materials"] is True
        assert not shell._local_install["busy"]
        if fail:
            assert ctk.StringVar.return_value.set.call_args_list[-1].args[0]=="Setup failed. Switch on again to retry."
            assert theme.button.call_args_list[-1].args[1]=="Update"


def test_eco_mode_vram_warning():
    import local_assets_ui as ui
    assert "8 GB" in ui._vram_notice("eco","en")
    assert "out-of-memory" in ui._vram_notice("eco","en")
    assert "12 GB" in ui._vram_notice("eco","en")
    assert "VRAM" in ui._vram_notice("eco","ru")
    assert ui._vram_notice("sg","en") == ""
