"""Offline regression fixtures. No network, editor or model weights."""
import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import content_tools as ct
import local_assets
import ml_install
import ue_bridge
from promise_watch import PromiseWatch


class Routing(unittest.TestCase):
    def test_schemas(self):
        types=SimpleNamespace(Schema=SimpleNamespace,FunctionDeclaration=SimpleNamespace)
        for enabled in (False,True):
            with patch("local_materials.enabled",return_value=enabled), patch("local_assets.runtime",return_value=True):
                mcp={t["name"]:t for t in ct.mcp_tools()}
                live={d.name:d for d in ct.build_declarations(types)}
                for schema in (live,mcp):
                    self.assertEqual(enabled,"generate_asset" in schema)
                if enabled:
                    for prompt in (ct.live_content_prompt(),ct.brain_prompt("5.9")):
                        self.assertIn("first call generate_asset",prompt)
                        self.assertNotIn("blender action=run",prompt)
                    self.assertIn("reference",live["generate_asset"].parameters.properties)
                    self.assertEqual(set(live["generate_asset"].parameters.properties),set(mcp["generate_asset"]["inputSchema"]["properties"]))

    def test_stop_local_failure(self):
        for request in ("Создай шкаф из дерева с металлическими ручками","Make a wood and metal cabinet"):
            w=PromiseWatch()
            w.user_spoke(request,typed=True)
            for _ in range(2):
                w.tool_called()
                self.assertNotIn("claude_delegate",w.tool_result("generate_asset","❌ Select an Unreal project first"))
            self.assertTrue(w.blocked("claude_delegate"))
            self.assertTrue(w.blocked("generate_asset"))
            w.pixie_said("I can't do that")
            self.assertIsNone(w.turn_complete())
            w.user_spoke("Try another method",typed=True)
            self.assertFalse(w.blocked("claude_delegate"))

    def test_assembly(self):
        for request in ("Собери шкаф из кубов","Build a cabinet from cubes"):
            w=PromiseWatch()
            w.user_spoke(request,typed=True)
            for i in range(6):
                w.tool_called()
                w.tool_result("ue_spawn_actor",f"✅ panel {i}",None if not i else 5-i)
                self.assertEqual(bool(w.turn_complete()),i<5)
                self.assertFalse(w.turn_complete())
            w.tool_result("ue_spawn_actor","✅ side",2)
            w.interrupt()
            self.assertFalse(w.turn_complete())

    def test_project(self):
        with TemporaryDirectory() as root:
            up=Path(root)/"Actual.uproject"
            up.write_text("{}")
            data={"project_file":str(up),"engine_version":"5.9.0"}
            with patch("config_loader.load_config",return_value={"ue_project_path":"Z:/missing"}),patch("config_loader.update_config") as update:
                self.assertEqual(up.resolve(),ue_bridge.follow_editor(data))
                update.assert_called_once_with(ue_project_path=str(up.resolve()),ue_version="5.9")
                with self.assertRaises(RuntimeError):
                    ue_bridge._pick_node([{"project_root":"A"},{"project_root":"B"}])

    def test_install_pause_resume(self):
        import threading
        stop=threading.Event()
        with TemporaryDirectory() as root, patch.object(ml_install,"plan",return_value=["flux"]),patch.object(ml_install,"install") as install,patch.object(ml_install,"unpack"),patch("blender_runtime.ensure_blender"),patch("blender_runtime.required_space",return_value=0):
            folder=Path(root)/"PixieLocal"/"sg"
            stop.set()
            with self.assertRaises(InterruptedError):
                ml_install.provision(folder,"sg",stop,print)
            install.assert_not_called()
            stop.clear()
            ml_install.provision(folder,"sg",stop,print)
            install.assert_called_once()
            self.assertTrue((folder/"installed.json").is_file())

    def test_worker_failure_resume(self):
        import json,re,sys
        calls=[]
        class Worker:
            pid=123
            def __init__(self,cmd,**kwargs):
                calls.append(Path(cmd[3]).name)
                self.returncode=1 if len(calls)==2 else 0
                if calls[-1]=="view_pipeline.py" and "combine" in cmd:
                    (kwargs["cwd"]/"Static.glb").write_bytes(b"fixture final mesh")
                if self.returncode:
                    kwargs["stderr"].write(b"x"*5000+b"ValueError: fixture")
            def poll(self):return self.returncode
            def __enter__(self):return self
            def __exit__(self,*args):pass
        with TemporaryDirectory(dir=Path.cwd()) as root, patch("licensing.is_pro_active",return_value=True),patch(
                "local_materials.enabled",return_value=True),patch("content_tools._project_dir",return_value=Path(root)),patch(
                "ml_install.gpu_info",return_value=dict(free=8549,available=4800,commit_free=6500)),patch(
                "local_assets.runtime",return_value=(Path(sys.executable),Path(root),Path("sd"))),patch(
                "local_assets.subprocess.Popen",Worker),patch.object(local_assets.jobs,"attach_process",return_value=True):
            def run(**kwargs):
                reply=ct.run_tool("generate_asset",dict(prompt="cabinet",surface="walnut",import_to_ue=False,**kwargs))
                return local_assets.jobs.wait(int(re.search(r"#([0-9]+)",reply)[1]))
            failed=run()
            self.assertEqual(failed.state,"failed")
            self.assertIn("TripoSG exit 1",failed.result)
            key=failed.result.split()[-1]
            folder=Path(root)/"Saved/PixieGenerated/LocalAssets"/key
            error=(folder/"flux_worker.py.error.txt").read_text()
            self.assertLess(len(error),4250)
            self.assertIn("ValueError: fixture",error)
            self.assertEqual(json.loads((folder/"completed.json").read_text()),["FLUX reference"])
            self.assertEqual(run(resume=key).state,"done")
            self.assertEqual(calls.count("flux_worker.py"),3)

    def test_virtual_12_gib_headroom(self):
        for script,op in [("flux_worker.py","sd"),("flux_worker.py","--mesh"),
                          ("gameasset_worker.py","model"),("view_pipeline.py","estimate")]:
            floor=local_assets.stage_floor(script,op,"sg")
            self.assertLessEqual(floor,12288-4200)
            self.assertGreater(floor,3072)
        self.assertLessEqual(local_assets.stage_floor("flux_worker.py","sd","sg"),8549)

    def test_selected_actor_lost_or_replaced(self):
        from unittest.mock import Mock
        import os
        with TemporaryDirectory() as root:
            up=Path(root)/"Test.uproject"
            up.touch()
            actor=Mock()
            actor.get_path_name.return_value="Map.Cube"
            actor.get_editor_property.return_value.export_text.return_value="first"
            actors=Mock()
            paths=SimpleNamespace(convert_relative_path_to_full=str,project_dir=lambda:root,get_project_file_path=lambda:str(up))
            env=dict(unreal=SimpleNamespace(Paths=paths),_eas=lambda:actors,expected_project=root,
                     expected_file=str(up),target_label="@selected",_output=Mock())
            actors.get_selected_level_actors.return_value=[actor]
            exec(local_assets.IDENTIFY,env)
            env["expected_identity"]=env["identity"]
            actor.get_editor_property.return_value.export_text.return_value="second"
            for selection in ([],[actor],[actor,actor]):
                actors.get_selected_level_actors.return_value=selection
                with self.assertRaises(RuntimeError):
                    exec(local_assets.PLACE,env)
            actors.spawn_actor_from_object.assert_not_called()
            actors.destroy_actor.assert_not_called()

    def test_cancel_before_first_worker(self):
        from unittest.mock import Mock
        import sys
        with TemporaryDirectory(dir=Path.cwd()) as root, patch("licensing.is_pro_active",return_value=True),patch(
                "local_materials.enabled",return_value=True),patch("content_tools._project_dir",return_value=Path(root)),patch(
                "local_assets.runtime",return_value=(Path(sys.executable),Path(root),Path("sd"))),patch(
                "ue_tools.ue_get_project_context",return_value='✅ {"current_map_path":"Map"}'),patch(
                "ue_bridge.follow_editor",return_value=Path(root)/"Test.uproject"),patch(
                "local_assets.subprocess.Popen") as popen,patch("content_tools.ue_import") as ue,patch.object(local_assets.jobs,"submit") as submit:
            ct.run_tool("generate_asset",{"prompt":"cabinet","surface":"wood"})
            run=submit.call_args.args[2]
            self.assertEqual(run(Mock(cancel_requested=True)),(False,"Cancelled by user"))
            popen.assert_not_called()
            ue.assert_not_called()
