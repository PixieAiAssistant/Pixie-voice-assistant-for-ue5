"""Gemini tools for working with Claude and background tasks: claude_delegate, background_tasks.

Pixie decides WHAT to delegate (see DELEGATION_PROMPT); this module packages the task, picks the zone to lock,
starts the background job and reports its state. All runtime pieces are injected (config, job manager,
MCP server, project context), so it is unit-testable without Gemini/Unreal.
"""

from __future__ import annotations

import re
from typing import Any, Callable

import claude_agent
import resource_locks
from job_manager import Job, JobManager

DELEGATION_PROMPT = """
🤝 CLAUDE — YOUR PARTNER FOR HEAVY TASKS (tool `claude_delegate`, status in `background_tasks`):
Claude Code is a strong coding agent that works in the background while you keep talking to the user.
DO IT YOURSELF (never delegate): Windows actions, anything one or a few ue_* calls can do, Blueprint logic you can build
with ue_bp_template or a couple of ue_bp_graph_edit batches, materials, input, level edits, questions and explanations.
DELEGATE to Claude: C++ (new classes, components, edits, compile errors), debugging crashes/log errors, refactoring,
multi-file or project-wide changes, builds and checks, big Blueprint systems that need many graphs, or a Blueprint task
that already failed twice for you. If the user explicitly asks for Claude, delegate.
ASK FIRST: Claude changes project files on its own. Unless the user explicitly asked for Claude in this request,
first say in ONE short sentence what you would hand to Claude and ask if that is OK; call claude_delegate only after
a yes. (A "no" means: do it yourself or explain what is possible.)
How to delegate well:
- `task`: a complete, self-contained brief IN ENGLISH: goal, exact files/classes/assets (real paths from your tools),
  constraints, and what "done" means. Claude cannot see this conversation — include everything it needs.
- `files` / `assets`: the zone Claude may change (folders are fine, e.g. Source/MyGame). Pixie locks it, so you cannot
  edit it either while the task runs. `kind`: cpp | blueprint | debug | refactor | build | analysis.
- After ✅: tell the user in one sentence that Claude is on it in the background and they can keep working with you.
  Do NOT wait, do NOT poll background_tasks in a loop. When Claude finishes you get a [Background task …] message:
  then tell the user the result in 1-2 sentences (what changed, what to do next, e.g. restart the editor).
- A tool result starting with ⛔ BLOCKED means that part of the project is Claude's right now: say so in one short
  sentence (wait for the task or cancel it) and do not retry.
- If claude_delegate says Claude is not connected: do the task yourself if you reasonably can; otherwise tell the user
  they can connect Claude Code on the Pixie home screen ("Claude for heavy tasks").
"""


def _split(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        items = [str(x) for x in raw]
    else:
        items = re.split(r"[\n;,]+", str(raw))
    return [x.strip().strip('"').strip("'") for x in items if x and x.strip()]


def zone_for(args: dict, project_dir: str) -> list[str]:
    """Resources to lock: explicit files/assets from Pixie, else a default zone for the task kind."""
    import os
    zone: list[str] = []
    for item in _split(args.get("files")):
        if os.path.isabs(item) or project_dir:
            zone.append(resource_locks.file_key(item if os.path.isabs(item) else os.path.join(project_dir, item)))
        else:
            # No project folder known: never resolve against Pixie's own working folder. The relative path
            # still matches the shell commands and files that mention it.
            rel = item.replace("\\", "/").strip("/").lower()
            if rel:
                zone.append("file:" + rel)
    for item in _split(args.get("assets")):
        zone.append(resource_locks.asset_key(item))
    kind = str(args.get("kind") or "cpp").lower()
    if kind in ("cpp", "build", "refactor", "debug", "code") and resource_locks.BUILD not in zone and \
            any(z.startswith("file:") for z in zone):
        zone.append(resource_locks.BUILD)
    if not zone:
        zone = claude_agent.default_zone(kind, project_dir)
    return sorted(set(z for z in zone if z))


def not_ready_text(status: claude_agent.ClaudeStatus) -> str:
    reason = {
        "disabled": "the user turned Claude off on the Pixie home screen",
        "not_installed": "Claude Code is not installed",
        "not_logged_in": "Claude Code is not signed in to a Claude subscription",
    }.get(status.code, status.code)
    return (f"❌ Claude is not connected ({reason}). Do the task yourself if you reasonably can. Otherwise tell the user "
            "in one sentence: on the Pixie home screen, the card \"Claude for heavy tasks\" opens the connection page, "
            "which installs Claude Code and signs in with their Claude Pro/Max subscription (no API key).")


def delegate(args: dict, *, config: dict, jobs: JobManager, context: Callable[[], dict],
             mcp=None, runner=None, status_check=None) -> str:
    """claude_delegate: starts a background Claude task. runner/status_check are injectable for tests."""
    task = str(args.get("task") or "").strip()
    if len(task) < 15:
        return ("❌ Give `task`: a complete brief in English (goal, exact files/assets, constraints, what done means). "
                "Claude cannot see this conversation.")
    status = (status_check or claude_agent.check_status)(config)
    if not status.ready and status_check is None:
        # The cached answer may predate a sign-in from the Pixie home screen (another process).
        status = claude_agent.check_status(config, use_cache=False)
    if not status.ready:
        return not_ready_text(status)
    ctx = dict(context() or {})
    project_dir = str(ctx.get("project_dir") or "")
    zone = zone_for(args, project_dir)
    ctx["zone"] = [resource_locks._pretty(z) for z in zone]
    if args.get("done_when"):
        ctx["acceptance"] = args["done_when"]
    prompt = claude_agent.build_prompt(task, ctx)
    title = str(args.get("title") or "").strip() or _title(task)
    run_cfg = dict(config)
    run_cfg.setdefault("claude_reply_language", ctx.get("reply_language") or "English")

    def work(job: Job) -> tuple[bool, str]:
        token = mcp.issue_token(job.owner) if mcp is not None else None
        try:
            endpoint = {"url": mcp.url, "token": token} if mcp is not None else None
            fn = runner or claude_agent.run_task
            return fn(job, status.cli, prompt, run_cfg, project_dir, endpoint,
                      [d for d in (ctx.get("engine_dir"),) if d])
        finally:
            if token is not None:
                mcp.revoke(token)

    jobs.max_parallel["claude"] = max(1, int(config.get("claude_max_parallel") or 1))
    job = jobs.submit("claude", title, work, resources=zone, announce=True, meta={"task": task})
    if not isinstance(job, Job):
        return f"❌ Could not start: {job.describe()}"
    zone_text = ", ".join(ctx["zone"]) or "nothing (read-only analysis)"
    billing = " (billed per token: Claude Code is signed in with an API key)" if status.code == "api_billing" else ""
    if job.state == "queued":
        wait = job.progress[-1] if job.progress else "another Claude task is running"
        return (f"✅ Queued for Claude as background task #{job.id} \"{title}\" — it starts by itself ({wait}). "
                f"Zone: {zone_text}.{billing} Tell the user briefly; do not wait or poll.")
    return (f"✅ Claude started background task #{job.id} \"{title}\". Locked zone: {zone_text}.{billing} "
            "Tell the user in one sentence that Claude is working on it in the background and they can keep working "
            "with you; you will announce the result. Do not wait or poll.")


def _title(task: str) -> str:
    first = re.split(r"(?<=[.!?])\s|\n", task.strip(), maxsplit=1)[0]
    return (first[:57] + "…") if len(first) > 60 else first


def background_tasks(args: dict, *, jobs: JobManager) -> str:
    action = str(args.get("action") or "list").strip().lower()
    task_id = args.get("task_id")
    if action == "cancel":
        if task_id in (None, ""):
            active = jobs.active()
            if len(active) != 1:
                return "❌ Give task_id (" + (", ".join(f"#{j.id} {j.title}" for j in active) or "no running tasks") + ")."
            task_id = active[0].id
        return jobs.cancel(task_id)
    if action in ("status", "result"):
        if task_id not in (None, "") and jobs.get(str(task_id).strip().lstrip("#")) is None:
            return "❌ No such background task (task_id is the number from background_tasks action=list)."
        job = jobs.get(str(task_id).strip().lstrip("#")) if task_id not in (None, "") else (jobs.list() or [None])[-1]
        if job is None:
            return "❌ No such background task."
        data = job.short()
        if action == "result" and job.result:
            data["result"] = job.result[:3000]
        if job.progress:
            data["recent_steps"] = list(job.progress)[-5:]
        return "✅ " + _fmt(data)
    jobs_list = jobs.list()[-10:]
    if not jobs_list:
        return "✅ No background tasks."
    return "✅ Background tasks:\n" + "\n".join(_fmt(j.short()) for j in jobs_list)


def _fmt(data: dict) -> str:
    parts = [f"#{data['id']} [{data['kind']}] {data['title']}: {data['state']}"]
    if data.get("elapsed_sec"):
        parts.append(f"{int(data['elapsed_sec'])} s")
    if data.get("last_step"):
        parts.append(f"now: {data['last_step']}")
    if data.get("recent_steps"):
        parts.append("steps: " + " | ".join(data["recent_steps"]))
    if data.get("result"):
        parts.append(f"result: {data['result']}")
    return " — ".join(parts)


def build_declarations(types: Any) -> list:
    S = types.Schema
    F = types.FunctionDeclaration
    return [
        F(
            name="claude_delegate",
            description=(
                "Hand a HEAVY task to Claude Code (C++, debugging, refactoring, builds, big multi-graph Blueprint systems). "
                "Runs in the background with the user's Claude subscription; you keep talking. Pixie locks the given zone "
                "for the task. Returns at once; the result arrives later as a [Background task …] message."
            ),
            parameters=S(type="OBJECT", properties={
                "task": S(type="STRING", description="Complete self-contained brief in English: goal, exact files/assets, constraints"),
                "done_when": S(type="STRING", description="How to check the task is done (e.g. 'compiles, BP_Hero takes fall damage')"),
                "files": S(type="STRING", description="Files/folders Claude may change, comma-separated (relative to the project or absolute)"),
                "assets": S(type="STRING", description="UE assets/folders Claude may change: /Game/... comma-separated"),
                "kind": S(type="STRING", format="enum", enum=["cpp", "blueprint", "debug", "refactor", "build", "analysis"]),
                "title": S(type="STRING", description="3-6 word title for the panel and announcements"),
            }, required=["task"]),
        ),
        F(
            name="background_tasks",
            description="Background tasks (Claude, long commands): list, status / result of one task, cancel. Only when the user asks.",
            parameters=S(type="OBJECT", properties={
                "action": S(type="STRING", format="enum", enum=["list", "status", "result", "cancel"]),
                "task_id": S(type="INTEGER"),
            }, required=["action"]),
        ),
    ]
