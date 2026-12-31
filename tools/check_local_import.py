"""Build an isolated commandlet fixture using the real Pixie import script."""
from pathlib import Path
import os
import json
import uuid
from content_tools import IMPORT_SCRIPT
from ue58_core import PIXIE_COMMON_HELPERS

root = Path(os.environ.get("PIXIE_TEST_ROOT","reports/UETest")).resolve()
root.mkdir(parents=True,exist_ok=True)
(root/"Content").mkdir(exist_ok=True)
(root/"UETest.uproject").write_text(json.dumps(dict(FileVersion=3,Plugins=[
    dict(Name="PythonScriptPlugin",Enabled=True),dict(Name="EditorScriptingUtilities",Enabled=True)])))
mesh = (Path(os.environ["PIXIE_TEST_GLB"]).resolve() if os.environ.get("PIXIE_TEST_GLB")
        else next(Path("reports/LocalAssets").resolve().glob("*/Static.glb")))
params = dict(expected_project=str(root),destination="/Game/Test/A_"+uuid.uuid4().hex[:8],
              files_json=json.dumps([str(mesh)]),asset_name="",replace=False,make_material=False,
              material_name="",skeletal=False,combine=True)
script = "import unreal, json, os\n"+PIXIE_COMMON_HELPERS+"\n"
script += "\n".join(f"{k} = {v!r}" for k,v in params.items())+"\n"+IMPORT_SCRIPT

from local_assets import PLACE
from ue_tools import PLACE_HELPER, pie_guarded
script += """
mesh_path = next(i['asset'] for i in result if i['class']=='StaticMesh')
target_label = 'PixieTestAnchor'
direction = 'above'
anchor = _eas().spawn_actor_from_object(unreal.load_asset('/Engine/BasicShapes/Cube'), unreal.Vector(0,0,0))
anchor.set_actor_label(target_label)
"""
script += pie_guarded(PLACE_HELPER + PLACE)

if os.environ.get("PIXIE_MESH_ONLY") == "1":
    (root/"check.py").write_text(script, encoding="utf8")
    raise SystemExit(0)

from content_tools import write_png
oak = root/"files"
oak.mkdir(exist_ok=True)
from shutil import copyfile
base = Path("reports/oak/T_Surface_BaseColor.png")
if not base.exists():
    base = mesh.parent/"surface/T_Surface_BaseColor.png"
copyfile(base,oak/"T_Surface_BaseColor.png")
for role, value in (("Metallic",0),("Roughness",166)):
    write_png(oak/f"T_Surface_{role}.png",512,512,[bytes([value])*512]*512,channels=1)
params.update(destination="/Game/Test/W_"+uuid.uuid4().hex[:8],
              files_json=json.dumps([str(f) for f in oak.glob("T_Surface*.png")]),make_material=True)
script += "\n"+"\n".join(f"{k} = {v!r}" for k,v in params.items())+"\n"+IMPORT_SCRIPT


script += """
assert all(eal.does_asset_exist(i['asset']) for i in result)
assert eal.does_asset_exist(out['material'])
for role, path in textures.items():
    tex = eal.load_asset(path)
    assert tex.get_editor_property('srgb') == (role == 'basecolor'), role
for channel in ('MP_BASE_COLOR','MP_METALLIC','MP_ROUGHNESS'):
    assert mel.get_material_property_input_node(mat,getattr(unreal.MaterialProperty,channel)), channel
print("PIXIE_LOCAL_IMPORT_OK")
"""
(root/"check.py").write_text(script,encoding="utf8")
