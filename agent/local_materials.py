"""Opt-in local procedural material jobs. No network or AI provider."""
import json
import uuid

import licensing
from config_loader import load_config
from job_manager import jobs
from resource_locks import truthy


def enabled():
    return load_config().get("local_materials") is True


def import_payload(reply):
    if reply.startswith("✅"):
        for line in reversed(reply.splitlines()):
            try:
                payload = json.loads(line)
            except ValueError:
                continue
            if isinstance(payload,dict) and isinstance(payload.get("imported"),list):
                return payload
    raise ValueError("Unconfirmed UE import: "+reply[:240])


def validate_import(reply, files):
    if not reply.startswith("✅"):
        raise ValueError(reply)
    data = import_payload(reply)
    roles = {item.get("role") for item in data.get("imported", []) if item.get("asset")}
    if not data.get("material") or not set(files).issubset(roles):
        raise ValueError("Incomplete UE import. Check the destination before retrying.")
    return data


@licensing.requires_pro("UE content tools")
def submit(args):
    import content_tools as ct
    if not enabled():
        raise ValueError("Local materials disabled")
    pattern = args["pattern"]
    if pattern not in ct.PATTERNS:
        raise ValueError("Unsupported surface")
    project = ct._project_dir()
    importing = truthy(args.get("import_to_ue", True))
    if importing and not project:
        raise ValueError("Select an Unreal project first")
    key = pattern + "_" + uuid.uuid4().hex[:12]
    folder = ct.output_dir() / key
    dest = "/Game/Pixie/Materials/" + key

    def run(job):
        import asset_ledger
        def check():
            if job.cancel_requested or not enabled() or ct._project_dir() != project:
                raise ValueError("Stopped or project changed")
        check()
        job.add_progress("Generating procedural maps")
        info = ct.make_texture(pattern, key, 512, args.get("color1", ""), args.get("color2", ""),
                               maps="all", folder=str(folder))
        check()
        if pattern == "metal":
            # A homogeneous bare conductor. Oxides and paint are separate presets.
            path = folder / ("T_" + key + "_Metallic.png")
            ct.write_png(path, 512, 512, [bytes([255]) * 512] * 512, channels=1)
            info["files"]["metallic"] = str(path)
        check()
        if not importing:
            return True, json.dumps(info)
        job.add_progress("Importing " + dest)
        reply = ct.ue_import({"files": list(info["files"].values()), "destination": dest,
                              "make_material": True, "replace": False}, expected_project=str(project))
        data = validate_import(reply, info["files"])
        asset_ledger.note("ue_import", {"destination": dest}, reply)
        return True, "Procedural material: " + data["material"]

    result = jobs.submit("material", pattern, run, resources=["local:material"] + (
        ["ue:editor"] if importing else []), queue_if_busy=False)
    if not hasattr(result, "id"):
        return "❌ " + result.describe()
    return f"Queued material job #{result.id}. Wait for completion."
