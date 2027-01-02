"""Independent Astra audit regressions, entirely synthetic/no editor access."""
import _boot

import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
import action_journal
import ue_blueprint_tools as bt
import ue_bp_templates as templates
import ue_bridge
import ue_tools
import ue_undo
from resource_locks import LockManager, tool_resources


def test_manual_project_missing_refuses_editor(tmp_path):
    with mock.patch("config_loader.load_config", return_value={"ue_project_path": str(tmp_path/"absent.uproject"), "ue_project_manual": True}):
        with pytest.raises(RuntimeError, match="manually selected"):
            ue_bridge._pick_node([{"project_root": str(tmp_path/"other"), "node_id":"b"}])
        up=tmp_path/"B.uproject"
        up.write_text("{}")
        with pytest.raises(ValueError, match="manual selection"):
            ue_bridge.follow_editor({"project_file":str(up)})


def test_guard_exact_manual_file_even_when_directory_matches(tmp_path):
    a=tmp_path/"A.uproject"
    b=tmp_path/"B.uproject"
    a.write_text("{}")
    b.write_text("{}")
    remote=mock.Mock()
    remote.run_command.return_value={"success":True,"output":"ok"}
    bridge=ue_bridge.UEBridge()
    with mock.patch.object(bridge,"_ensure_connected",return_value=(remote,"b")), mock.patch("config_loader.load_config",return_value={"ue_project_path":str(a),"ue_project_manual":True}), mock.patch.object(ue_bridge,"build_remote_script",side_effect=lambda s,t:s):
        bridge.run("changed.append(True)")
    script=remote.run_command.call_args.args[0]
    result=[]
    changed=[]
    unreal=SimpleNamespace(Paths=SimpleNamespace(convert_relative_path_to_full=str,get_project_file_path=lambda:str(b)))
    exec(script,{"unreal":unreal,"_output":result.append,"changed":changed})
    assert changed==[] and "manual selection" in result[0]["error"]


@pytest.mark.parametrize("paths", ["/Game/A,/Game/B", "/Game/A; /Game/B", ["/Game/A","/Game/B"]])
def test_batch_asset_delete_locks_every_file(paths):
    manager=LockManager()
    manager.hold("other",["asset:/game/b"])
    resources=tool_resources("ue_delete_asset",{"paths":paths})
    assert resources==["asset:/game/a","asset:/game/b"]
    assert manager.conflict_for(resources,owner="pixie") is not None


def fake_level_env(dirty):
    output=[]
    les=mock.Mock()
    les.load_level.return_value=True
    unreal=SimpleNamespace(EditorLoadingAndSavingUtils=SimpleNamespace(get_dirty_map_packages=dirty),EditorAssetLibrary=SimpleNamespace(does_asset_exist=lambda p:True))
    env={"unreal":unreal,"level_path":"/Game/Next","if_unsaved":"stop","create":False,"template":"basic","_normalize_game_path":str,"_pixie_in_pie":lambda:False,"_les":lambda:les,"_output":output.append}
    return env,output,les


def test_load_level_refuses_failed_dirty_check():
    env,out,les=fake_level_env(mock.Mock(side_effect=RuntimeError("registry failed")))
    exec(ue_tools.LOAD_LEVEL_SCRIPT,env)
    assert "NOT switched" in out[0]["error"]
    les.load_level.assert_not_called()


def test_refused_switch_preserves_user_console_global():
    import __main__
    marker=object()
    env,out,les=fake_level_env(lambda:[SimpleNamespace(get_name=lambda:"Unsaved")])
    with mock.patch.object(__main__,"user_selected",marker,create=True):
        exec(ue_tools.LOAD_LEVEL_SCRIPT,env)
        assert __main__.user_selected is marker
    assert "UNSAVED" in out[0]["error"]
    les.load_level.assert_not_called()


@pytest.mark.parametrize("failure", ["dirty", "references", "registry"])
def test_asset_delete_aborts_unknown_references(failure):
    eal=mock.Mock()
    eal.does_directory_exist.return_value=False
    eal.does_asset_exist.return_value=True
    eal.find_package_referencers_for_asset.return_value=[]
    registry=mock.Mock()
    dirty=mock.Mock(return_value=[])
    if failure=="dirty": dirty.side_effect=RuntimeError("check failed")
    elif failure=="references": eal.find_package_referencers_for_asset.side_effect=RuntimeError("check failed")
    else: registry.wait_for_completion.side_effect=RuntimeError("check failed")
    unreal=SimpleNamespace(EditorAssetLibrary=eal,AssetRegistryHelpers=SimpleNamespace(get_asset_registry=lambda:registry),EditorLoadingAndSavingUtils=SimpleNamespace(get_dirty_content_packages=dirty))
    outputs=[]
    env=dict(unreal=unreal,paths="/Game/A",force=False,_normalize_game_path=str,_eas=lambda:SimpleNamespace(get_all_level_actors=lambda:[]),_output=outputs.append)
    exec(ue_tools.DELETE_ASSET_SCRIPT,env)
    eal.delete_asset.assert_not_called()
    assert outputs[0]["deleted_count"]==0 and outputs[0]["not_deleted_in_use"]


def test_complete_graph_fetch_pages_beyond_public_cap():
    pages=[]
    for i in range(153):
        pages.append({"id":f"n{i:04}","pins":[],"title":"x"*200})
    pages[-1].update(event="BeginPlay",pins=[{"n":"then","d":"out","t":"exec","to":["n0000.execute"]}])
    calls=[]
    def run(script,**kwargs):
        req=json.loads(kwargs["request_json"])
        calls.append(req["offset"])
        assert kwargs["_max_output"] is None
        o=req["offset"]
        data=dict(ok=True,total_nodes=len(pages),nodes=pages[o:o+150])
        if o+150<len(pages): data["next_offset"]=o+150
        return "\u2705 UE5:\n"+json.dumps(data)
    with mock.patch.object(bt,"_run",side_effect=run):
        result=bt._graph_nodes("/Game/BP","EventGraph")
    assert calls==[0,150] and len(result)==153 and result[-1]["event"]=="BeginPlay"
    ops=[{"op":"add_node","ref":"ev","kind":"event","event":"BeginPlay"},{"op":"connect","from":"ev.then","to":"new.execute"}]
    updated,notes=bt.protect_existing_links(ops,lambda:result)
    assert notes and any(op.get("kind")=="sequence" for op in updated)


def test_unreadable_graph_cannot_dispatch_mutation():
    with mock.patch.object(bt,"_graph_nodes",return_value=None),mock.patch.object(bt,"_plugin") as plugin:
        out=bt.ue_bp_graph_edit({"blueprint_path":"/Game/BP","ops":[{"op":"connect","from":"n1234.then","to":"other.execute"}]})
    plugin.assert_not_called()
    assert "NOT STARTED" in out


def test_enhanced_input_protection_fails_closed_for_old_plugin():
    nodes=[{"id":"abc12345","kind":"EnhancedInputAction","pins":[{"n":"Triggered","t":"exec","d":"out","to":["existing.execute"]}]}]
    ops=[{"op":"add_node","ref":"ia","kind":"enhanced_input","action":"/Game/Input/IA_Run"},{"op":"connect","from":"ia.Triggered","to":"new.execute"}]
    with pytest.raises(ValueError,match="Enhanced Input"):
        bt.protect_existing_links(ops,lambda:nodes)
    protected,notes=bt.protect_existing_links([{"op":"connect","from":"abc12345.Triggered","to":"new.execute"}],lambda:nodes)
    assert notes and any(o.get("kind")=="sequence" for o in protected)


def test_undo_without_plugin_refuses_and_no_console_call():
    out=[]
    unreal=SimpleNamespace(SystemLibrary=mock.Mock())
    exec(ue_undo._UNDO_SCRIPT,{"unreal":unreal,"_output":out.append})
    assert out==[{"error":"no_plugin"}]
    unreal.SystemLibrary.execute_console_command.assert_not_called()


def test_undo_repeated_selection_and_partial_manual_barrier():
    stack=["Clicking on Elements","Clicking on Elements","Pixie B","Move Actors","Pixie A"]
    calls=[]
    class Lib:
        @staticmethod
        def execute(raw):
            req=json.loads(raw)
            if req["cmd"]=="history": return json.dumps({"ok":True,"undo":stack,"redo":[]})
            wanted=req["expect_title"]
            calls.append(wanted)
            actual=[]
            while stack and stack[0]==wanted:
                actual.append(stack.pop(0))
            return json.dumps({"ok":bool(actual),"undone":actual})
    out=[]
    exec(ue_undo._UNDO_SCRIPT,dict(unreal=SimpleNamespace(PixieBlueprintLibrary=Lib),json=json,mode="undo",titles=["Pixie B","Pixie A"],selection_titles=["Clicking on Elements"],_output=out.append))
    assert out[0]["done"]==["Pixie B"] and out[0]["blocker"]=="Move Actors"
    assert calls==["Clicking on Elements","Pixie B"]


def test_partial_undo_only_marks_verified_and_redo_preserves_other_group():
    j=action_journal.Journal()
    with mock.patch.object(j,"check_project",return_value=True):
        a=j.begin("ue_spawn_actor",{"label":"A"}); j.finish(a,"\u2705 ok")
        b=j.begin("ue_spawn_actor",{"label":"B"}); j.finish(b,"\u2705 ok")
        j.end_turn()
        with mock.patch.object(ue_undo,"journal",j),mock.patch.object(ue_undo,"_run",return_value={"done":[b.title],"top":b.title,"blocker":"Move"}):
            result=ue_undo.undo_last()
        assert "Partial" in result and a.state=="done" and b.state=="undone"
        assert j.undo_group()==[a]
        j.mark_undone([a])
        assert j.redo_group()==[a]
        j.mark_redone([a])
        assert j.redo_group()==[b]


def test_rotator_existing_user_variable_is_not_modified_without_graph_proof():
    tools=mock.Mock()
    tools.ue_bp_describe.return_value="\u2705 UE5:\n"+json.dumps({"plugin_installed":True,"variables":[{"name":"RotationSpeed"}]})
    tools._graph_nodes.return_value=[]
    out=templates.ue_bp_template({"template":"rotator","blueprint_path":"/Game/BP","params":{"speed_deg_per_sec":120}},tools)
    assert "nothing was changed" in out
    tools.ue_bp_variables.assert_not_called()
    tools.ue_bp_graph_edit.assert_not_called()


def test_rotator_existing_verified_connected_graph_is_recognized():
    def node(id, pins, **fields):
        return dict(id=id, pins=[dict(n=n,d="out",to=to) for n,to in pins], **fields)
    tools=mock.Mock()
    tools._graph_nodes.return_value=[
        node("T",[("then",["S.execute"]),("DeltaSeconds",["M.A"])],event="ReceiveTick"),
        node("S",[("then_1",["R.execute"])],kind="ExecutionSequence"),
        node("V",[("RotationSpeed",["M.B"])],kind="VariableGet",variable="RotationSpeed"),
        node("M",[("ReturnValue",["K.Yaw"])],function="KismetMathLibrary.Multiply_DoubleDouble"),
        node("K",[("ReturnValue",["R.DeltaRotation"])],function="KismetMathLibrary.MakeRotator"),
        node("R",[],function="Actor.K2_AddActorLocalRotation"),
    ]
    assert templates._rotator_is_installed(tools,"/Game/BP","EventGraph")
    tools._graph_nodes.return_value[4]["pins"][0]["to"]=[]
    assert not templates._rotator_is_installed(tools,"/Game/BP","EventGraph")
