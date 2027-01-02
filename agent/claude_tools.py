"""Gemini tools for the second ("heavy") agent and background tasks: claude_delegate, background_tasks.

The user connects one or two "brains" for heavy background work on the Pixie home screen: Claude Code CLI, Codex
CLI, Gemini CLI, OpenCode or an OpenRouter model. Pixie decides WHAT to delegate (see DELEGATION_PROMPT); this module
packages the task, picks the zone to lock, starts the background job of the chosen provider and reports its state.
All runtime pieces are injected (config, job manager, MCP server, project context), so it is unit-testable without
Gemini/Unreal.
"""

from __future__ import annotations

import re
import time
from typing import Any, Callable

import brain_settings
import claude_agent
import cli_brains
import openrouter_agent
import resource_locks
from job_manager import Job, JobManager

# English card title on the home screen (localization uses the same wording in every UI language).
CARD_TITLE_EN = "Second brain for heavy tasks"
PROVIDERS = ("claude", "codex", "gemini", "opencode", "openrouter")
CLI_PROVIDERS = ("codex", "gemini", "opencode")   # the same session model as Claude Code (resume by session id)
SESSION_PROVIDERS = ("claude",) + CLI_PROVIDERS

DELEGATION_PROMPT = """
🤝 SECOND BRAIN FOR HEAVY TASKS — INCLUDING WINDOWS WORK (tool `claude_delegate`, status in `background_tasks`):
The user can connect a second brain on the Pixie home screen: Claude Code CLI (their Claude subscription), Codex CLI
(their ChatGPT subscription), Gemini CLI (their Google account), OpenCode (its own connected providers — any model:
ChatGPT, Claude, Google, OpenRouter keys …) or OpenRouter (any tool-capable model: DeepSeek, Qwen, Claude, GPT … paid
per use). Either way it is a strong agent
that works in the background while you keep talking. It works across the WHOLE Windows PC like a desktop IDE agent:
files anywhere on the PC, cmd/PowerShell, installed programs, windows, typing/pressing keys, processes and
screenshots — and the Unreal Editor and project too.
KNOW YOUR LIMITS — judge yourself honestly: do simple things YOURSELF (one or a few quick calls): open an app or a
website, type some text, press keys, switch/focus/close a window, read or write a small file, a single short terminal
command, one or a few ue_* calls, a template or a small Blueprint edit, materials, input, level edits, questions.
DELEGATE to the second brain as soon as the request is beyond that:
- Windows/system work: PowerShell or cmd scripts, installing, updating or configuring software, environment setup,
  services, scheduled tasks, registry (HKCU), drivers, .bat/.ps1 files, bulk file operations (rename/move/clean many
  files), searching logs or files across disks, long multi-step system maintenance, anything needing programming or
  debugging on the PC — even if it has nothing to do with Unreal. Even when the second brain is not connected, do not
  pretend it cannot be done on Windows: offer to connect it.
- Project work: C++ (new classes, components, edits, compile errors), debugging crashes/log errors, refactoring,
  multi-file or project-wide changes, builds and checks, big Blueprint systems that need many graphs (a working
  button/door/pickup with logic, a game mechanic), or any Unreal task your own tools FAILED at once (❌ or ⚠️ after
  you fixed the arguments from the error) or that your tools cannot do at all. The goal is that the user's request
  is done the FIRST time: do not try the same failing thing a third time and do not give up with "I can't".
If the user explicitly asks for Claude, Codex/ChatGPT/OpenAI, Gemini CLI, OpenCode, OpenRouter or a specific model
(e.g. DeepSeek), delegate with that `provider`. For a newly requested static prop with generate_asset available,
use generate_asset first even for multiple finishes or a complex silhouette. This exception takes precedence over
all failure/delegation rules. On local failure stop, report it and obtain explicit permission for any alternative.
For an explicit primitive assembly finish all its parts directly. Use a second brain for functional or rigged assets,
instructing it to use generate_asset for static parts. For all other tasks:
ANYTHING YOU CANNOT DO YOURSELF GOES TO THE SECOND BRAIN — in every area, Unreal, Windows, files, content, research on
the PC: you have no tool for it, your tool cannot express it, it failed twice, or the user says the result is not right
(«не похоже», «не то», «опять не работает»). «Не могу», «не умею», «без модели не обойтись», «сделай вручную» are never
your last words while a second brain is connected: call claude_delegate in the SAME reply. The only exceptions: a safety
block, a missing licence, a locked zone, or information only the user has — never use the second brain to get around those.
WHEN TO ASK: an UNREAL task the user asked you to do (their project, level, Blueprints, materials, C++) is delegated
right away without asking: say in one sentence that you hand it to the second brain because your tools could not do
it, then call claude_delegate. ASK FIRST (one short sentence, call only after a yes) for Windows/system changes
(installs, registry, services, scripts, deleting or moving many files) and anything outside the project the user did
not explicitly ask for. (A "no" means: do it yourself or explain what is possible.) If the second brain is not
connected, say what failed and offer to connect it on the home screen.
How to delegate well:
- `provider`: claude | codex | gemini | opencode | openrouter | auto. `auto` (or leaving it out) uses whichever brain the user selected on the
  Pixie home screen. Use `openrouter` when the user asks for DeepSeek/OpenRouter, `opencode` when the user asks for
  OpenCode, or when Claude is not connected but OpenRouter is.
- `task`: a complete, self-contained brief IN ENGLISH: goal, exact files/classes/assets or Windows paths (from your
  tools and the WINDOWS SYSTEM section), constraints, and what "done" means. The second brain cannot see this
  conversation — include everything it needs. Pass on EVERY detail of the wish, also from earlier phrases: the place
  («перед холодильником» → next to actor Fridge_Body, on the floor), size, colour, style. A model for the level is done
  when it STANDS IN THE LEVEL at that place, not when it lies in a Content folder; name your own failed attempt (its
  actor label) so that it is removed.
- `files` / `assets`: the zone it may change (folders are fine, e.g. Source/MyGame or C:\\Users\\<user>\\Documents\\Proj).
  Pixie locks it, so you cannot edit it either while the task runs. For a system-wide task with no single zone leave
  `files` empty.
- `kind`: cpp | blueprint | debug | refactor | build | analysis | windows | system (windows/system = whole-PC work:
  PowerShell, installs, bulk files, programs; no Unreal zone is locked).
- After ✅: tell the user in one sentence that it is on it in the background and they can keep working with you.
  Do NOT wait, do NOT poll background_tasks in a loop. When it finishes you get a [Background task …] message:
  then tell the user the result in 1-2 sentences (what changed, what to do next, e.g. restart the editor).
- A tool result starting with ⛔ BLOCKED means that part of the project is busy right now: say so in one short
  sentence (wait for the task or cancel it) and do not retry.
- A single word or a bare noun said without an instruction (for example «бочка», «машина», «стол») is NOT a task:
  ask ONE short question what the user wants to do with it. Never invent a task, a 3D model, an asset or a file
  for a bare word and never call claude_delegate for it — that made Pixie start a whole barrel-model task from
  the single word «бочка».
- When you start a second-brain task, tell the user in one sentence EXACTLY what task you sent and that it runs
  in the background; if it is not what they asked, cancel it at once.
- If you tell the user you are cancelling or stopping a background task, you MUST first call `background_tasks`
  with `action=cancel` and its `task_id` and report what that tool answered. Never say «отменяю» / «останавливаю»
  without that tool call, and if the task had already finished, say what it did and that it could not be stopped.
- If claude_delegate says the second brain is not connected: do the task yourself if you reasonably can; otherwise
  tell the user that the card "{card}" on the Pixie home screen connects it.
""".replace("{card}", CARD_TITLE_EN)


def brain_status_line(config: dict | None) -> str:
    """One line for the system prompt: is a second brain usable at all right now (no network or CLI call).
    UE 5.6 stress run B2.1: with both brains off, the model called claude_delegate and SAID «запустила на фоне»
    while the tool answered "not connected"; on «попроси Клода…» it asked questions instead of saying it is off."""
    cfg = config or {}
    reasons = []
    claude_ok = bool(cfg.get("claude_enabled", True))
    if claude_ok:
        try:
            claude_ok = bool(claude_agent.find_cli(cfg))
        except Exception:
            claude_ok = False
        if not claude_ok:
            reasons.append("Claude Code is not installed")
    else:
        reasons.append("Claude is turned off")
    or_ok = bool(cfg.get("openrouter_enabled", True))
    if or_ok:
        try:
            or_ok = bool(openrouter_agent.api_key_from(cfg))
        except Exception:
            or_ok = False
        if not or_ok:
            reasons.append("OpenRouter has no API key")
    else:
        reasons.append("OpenRouter is turned off")
    ready = [n for n, on in (("Claude", claude_ok), ("OpenRouter", or_ok)) if on]
    for provider in ("opencode", "codex", "gemini"):
        label = {"opencode": "OpenCode", "codex": "Codex", "gemini": "Gemini CLI"}[provider]
        if not bool(cfg.get(f"{provider}_enabled", True)):
            reasons.append(f"{label} is turned off")
            continue
        try:
            import cli_brains
            found = bool(cli_brains.find_cli(provider, cfg))
        except Exception:
            found = False
        if found:
            ready.append(label)
        else:
            reasons.append(f"{label} is not installed")
    if ready:
        return (f"SECOND BRAIN RIGHT NOW: set up ({' and '.join(ready)}); claude_delegate's result says whether the task "
                "started.")
    return ("SECOND BRAIN RIGHT NOW: NOT CONNECTED (" + "; ".join(reasons) + "). Do not call claude_delegate and never "
            "say that something runs 'in the background' or that you handed it over. When the user asks for Claude, "
            "OpenRouter, DeepSeek or 'второй мозг', say at once in one sentence that it is not connected and that the "
            f"card \"{CARD_TITLE_EN}\" on the Pixie home screen connects it; then offer what you can do yourself.")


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
            f"in one sentence: on the Pixie home screen, the card \"{CARD_TITLE_EN}\" (with Claude selected in the "
            "switcher) opens the connection page, which installs Claude Code and signs in with their Claude "
            "Pro/Max subscription (no API key).")


def openrouter_not_ready_text(status) -> str:
    """Why OpenRouter cannot run a task right now, as a sentence Pixie can say or act on."""
    reason = {
        "disabled": "the user turned OpenRouter off on the Pixie home screen",
        "no_key": "no OpenRouter API key is saved",
        "invalid_key": "OpenRouter did not accept the saved API key",
        "no_model": "no OpenRouter model is chosen yet",
        "network": f"OpenRouter could not be checked ({status.detail or 'no connection'})",
        "error": f"OpenRouter could not be checked ({status.detail or 'unknown error'})",
    }.get(status.code, status.code)
    return (f"❌ OpenRouter is not connected ({reason}). Do the task yourself if you reasonably can. Otherwise tell the "
            f"user in one sentence: on the Pixie home screen, the card \"{CARD_TITLE_EN}\" switches to OpenRouter and "
            "its connection page saves the API key and the model.")


def provider_for(args: dict, config: dict) -> str:
    """claude | openrouter: an explicit `provider` wins, else the provider selected on the home screen."""
    raw = str((args or {}).get("provider") or "").strip().lower()
    raw = {"openai": "codex", "chatgpt": "codex", "gpt": "codex", "gemini_cli": "gemini", "google": "gemini",
           "claude_code": "claude", "anthropic": "claude", "open_code": "opencode",
           "opencode_cli": "opencode"}.get(raw, raw)
    if raw in PROVIDERS:
        return raw
    chosen = str((config or {}).get("heavy_provider") or "opencode").strip().lower()
    return chosen if chosen in PROVIDERS else "opencode"


def _stand_in(provider: str, args: dict, config: dict):
    """(provider, status) of another connected brain when the selected one cannot work now, else None. Only the user's
    subscriptions: a brain that bills per use is never started without being asked for."""
    asked = str(args.get("provider") or "auto").strip().lower()
    if asked != "auto":
        return None                     # the user named this very brain
    for other in SESSION_PROVIDERS:
        if other == provider:
            continue
        try:
            status, _problem = _status(other, config)
        except Exception:
            continue
        if status.code == "ready":
            return other, status
    return None


def delegate(args: dict, *, config: dict, jobs: JobManager, context: Callable[[], dict],
             mcp=None, runner=None, status_check=None, openrouter_status_check=None) -> str:
    """claude_delegate: starts a background task on the chosen second brain. Injectables are for tests."""
    task = str(args.get("task") or "").strip()
    if len(task) < 15:
        return ("❌ Give `task`: a complete brief in English (goal, exact files/assets, constraints, what done means). "
                "The second brain cannot see this conversation.")
    provider = provider_for(args, config)
    import pixie_files
    attached = bool(pixie_files.active()[0])
    if attached:
        try:
            task = pixie_files.handoff(provider, task)
        except (ValueError, OSError) as exc:
            return "❌ " + str(exc)
    check = openrouter_status_check if provider == "openrouter" else status_check
    started = start_task(provider, task, args, config=config, jobs=jobs, context=context, mcp=mcp,
                         runner=runner, status_check=check)
    note = ""
    if isinstance(started, str) and not attached and check is None and "Could not start" not in started:
        other = _stand_in(provider, args, config)
        if other is not None:
            note = (f"({cli_brains.LABELS.get(provider, {'claude': 'Claude', 'openrouter': 'OpenRouter'}.get(provider, provider))}"
                    " is not connected, so another connected brain took the task: tell the user which one.) ")
            provider = other[0]
            started = start_task(provider, task, args, config=config, jobs=jobs, context=context, mcp=mcp, runner=runner)
    if isinstance(started, str):
        return started
    job, status = started
    title = job.title
    kind = str(args.get("kind") or "cpp").strip().lower()
    if job.meta.get("zone_pretty"):
        zone_text = ", ".join(job.meta["zone_pretty"])
    elif kind in ("windows", "system", "os", "script", "scripting", "powershell", "install", "maintenance"):
        zone_text = ("none (whole-PC task: files anywhere the user can write, cmd/PowerShell, programs and windows; "
                     "system folders stay protected)")
    else:
        zone_text = "nothing (read-only analysis)"
    if provider == "openrouter":
        model = status.model
        max_cost = float(config.get("openrouter_max_cost_usd") or 0)
        limit = f" Per-task cost limit: ${max_cost:.2f}." if max_cost > 0 else ""
        if job.state == "queued":
            wait = job.progress[-1] if job.progress else "another OpenRouter task is running"
            return (f"✅ Queued for OpenRouter ({model}) as background task #{job.id} \"{title}\" — it starts by itself "
                    f"({wait}). Zone: {zone_text}.{limit} NOTHING is made yet. Tell the user briefly. Do not wait or poll.")
        return (f"✅ OpenRouter ({model}) started background task #{job.id} \"{title}\". Locked zone: {zone_text}.{limit} "
                "Tell the user in one sentence that OpenRouter is working on it in the background and they can keep "
                "working with you; you will announce the result. Do not wait or poll.")
    label = cli_brains.LABELS.get(provider, "Claude")
    billing = (f" (billed per token: {label} is signed in with an API key)" if status.code == "api_billing" else "")
    if job.state == "queued":
        wait = job.progress[-1] if job.progress else f"another {label} task is running"
        return (f"✅ {note}Queued for {label} as background task #{job.id} \"{title}\" — it starts by itself ({wait}). "
                f"Zone: {zone_text}.{billing} NOTHING is made yet. Tell the user briefly. Do not wait or poll.")
    return (f"✅ {note}{label} started background task #{job.id} \"{title}\". Locked zone: {zone_text}.{billing} "
            f"Tell the user in one sentence that {label} is working on it in the background and they can keep working "
            "with you; you will announce the result. NOTHING is made yet: do not say it is ready or added. Do not wait "
            "or poll.")


def _status(provider: str, config: dict, status_check=None):
    if provider in CLI_PROVIDERS:
        status = (status_check or (lambda c: cli_brains.check_status(provider, c)))(config)
        if not status.ready and status_check is None:
            status = cli_brains.check_status(provider, config, use_cache=False)
        return status, (None if status.ready else cli_brains.not_ready_text(status, CARD_TITLE_EN))
    if provider == "openrouter":
        status = (status_check or openrouter_agent.check_status)(config)
        if not status.ready and status_check is None:
            status = openrouter_agent.check_status(config, use_cache=False)
        return status, (None if status.ready else openrouter_not_ready_text(status))
    status = (status_check or claude_agent.check_status)(config)
    if not status.ready and status_check is None:
        # The cached answer may predate a sign-in from the Pixie home screen (another process).
        status = claude_agent.check_status(config, use_cache=False)
    return status, (None if status.ready else not_ready_text(status))


def _make_work(provider: str, status, run_cfg: dict, ctx: dict, mcp, runner, first_prompt: str,
               resume: str = "", history: list | None = None) -> Callable[[Job], tuple[bool, str]]:
    """The job body for one run of a conversation. Messages typed in the console after the model already
    finished its answer (job.inbox) are sent as a follow-up in the same run, so nothing typed is ever lost."""
    # The project folder when there is one; otherwise the user profile (system-level Windows tasks).
    project_dir = str(ctx.get("project_dir") or ctx.get("profile_dir") or "")
    extra_dirs = [d for d in (ctx.get("engine_dir"),) if d]

    def work(job: Job) -> tuple[bool, str]:
        token = mcp.issue_token(job.owner) if mcp is not None else None
        try:
            endpoint = {"url": mcp.url, "token": token} if mcp is not None else None
            prompt, sid, past = first_prompt, resume, history
            while True:
                # The console may change reasoning while the current response runs.
                # Apply only this non-secret override to the next provider call.
                reasoning_key = brain_settings.reasoning_key(provider)
                ui_cfg = job.meta.get("run_cfg") or {}
                if reasoning_key in ui_cfg:
                    run_cfg[reasoning_key] = ui_cfg[reasoning_key]
                job.meta["requested_model"] = str(run_cfg.get(brain_settings.model_key(provider)) or "")
                job.meta["reasoning_requested"] = str(run_cfg.get(reasoning_key) or "")
                if provider == "openrouter":
                    job.meta["requested_model"] = status.model
                    fn = runner or openrouter_agent.run_task
                    extra = {"history": past} if past else {}
                    ok, text = fn(job, status.model, prompt, run_cfg, project_dir, endpoint, extra_dirs, **extra)
                    past = job.meta.get("_messages")
                elif provider in CLI_PROVIDERS:
                    extra = {"resume": sid} if sid else {}
                    if runner is not None:
                        ok, text = runner(job, status.cli, prompt, run_cfg, project_dir, endpoint, extra_dirs, **extra)
                    else:
                        ok, text = cli_brains.run_task(job, provider, status.cli, prompt, run_cfg, project_dir,
                                                       endpoint, extra_dirs, **extra)
                    sid = job.meta.get("session_id") or ""
                else:
                    fn = runner or claude_agent.run_task
                    extra = {"resume": sid} if sid else {}
                    ok, text = fn(job, status.cli, prompt, run_cfg, project_dir, endpoint, extra_dirs, **extra)
                    sid = job.meta.get("session_id") or ""
                can_continue = ok and not job.cancel_requested and (provider not in SESSION_PROVIDERS or bool(sid)) and (provider != "openrouter" or bool(past))
                left = job.final_messages(can_continue)
                if not left or not can_continue or job.cancel_requested:
                    job.report_undelivered(left)
                    return ok, text
                prompt = "Message from the user (typed in the Pixie console): " + "\n\n".join(left)
        finally:
            if token is not None:
                mcp.revoke(token)

    return work


def start_task(provider: str, task: str, args: dict, *, config: dict, jobs: JobManager, context: Callable[[], dict],
               mcp=None, runner=None, status_check=None, direct: bool = False):
    """Starts a heavy job on `provider` (claude | openrouter). Returns (job, status) or an error text.

    direct=True: the user typed the task in the heavy-model console themselves — the model answers them there
    (markdown allowed), nothing is locked up front (tools lock what they touch) and nothing is announced by voice.
    """
    status, problem = _status(provider, config, status_check)
    if problem:
        return problem
    ctx = dict(context() or {})
    project_dir = str(ctx.get("project_dir") or "")
    zone = zone_for(args, project_dir) if not direct else []
    ctx["zone"] = [resource_locks._pretty(z) for z in zone]
    if args.get("done_when"):
        ctx["acceptance"] = args["done_when"]
    if direct:
        ctx.pop("user_words", None)      # the user typed the task here: nothing was lost on the way
    prompt = claude_agent.build_prompt(task, ctx)
    title = str(args.get("title") or "").strip() or _title(task)
    run_cfg = dict(config)
    run_cfg.setdefault("claude_reply_language", ctx.get("reply_language") or "English")
    run_cfg["_direct"] = direct
    meta = {"task": task, "provider": provider, "zone_pretty": ctx["zone"], "direct": direct,
            "ctx": ctx, "run_cfg": {}, "requested_model": str(run_cfg.get(brain_settings.model_key(provider)) or ""),
            "reasoning_requested": str(run_cfg.get(brain_settings.reasoning_key(provider)) or "")}  # never store credentials
    if provider == "openrouter":
        run_cfg["task_files"] = _split(args.get("files"))
        meta["task_files"] = list(run_cfg["task_files"])
        meta["model"] = status.model
        jobs.max_parallel["openrouter"] = max(1, int(config.get("openrouter_max_parallel") or 1))
    else:
        jobs.max_parallel[provider] = max(1, int(config.get(f"{provider}_max_parallel") or config.get("claude_max_parallel") or 1))
    work = _make_work(provider, status, run_cfg, ctx, mcp, runner, prompt)
    job = jobs.submit(provider, title, work, resources=zone, announce=not direct, meta=meta,
                      user_message=task, user_source="" if direct else "pixie")
    if not isinstance(job, Job):
        return f"❌ Could not start: {job.describe()}"
    return job, status


# ---------------------------------------------------------------------------
# The heavy-model console (brain_console.py): the user talks to the second brain directly
# ---------------------------------------------------------------------------

_console: dict[str, Any] = {}


def configure_console(*, config: Callable[[], dict], jobs: JobManager, context: Callable[[], dict],
                      mcp: Callable[[], Any]) -> None:
    """main.py wires the live pieces once; the console thread then only calls console_send/heavy_jobs."""
    _console.update(config=config, jobs=jobs, context=context, mcp=mcp)


def console_ready() -> bool:
    return bool(_console)


def heavy_jobs(jobs: JobManager | None = None) -> list[Job]:
    jobs = jobs or _console.get("jobs")
    if jobs is None:
        return []
    return [j for j in jobs.list() if j.kind in PROVIDERS]


def console_send(text: str, job_id: int | None = None, provider: str | None = None):
    """A message typed in the console. Returns (ok, info text, job or None).

    * no job / a new chat → a new direct task on the selected (or given) provider;
    * a running job → the message goes into its inbox: the model reads it at its next step;
    * a finished job → the same conversation continues (Claude: --resume, OpenRouter: the saved history).
    """
    text = str(text or "").strip()
    if not text:
        return False, "empty", None
    if not _console:
        return False, "Pixie is still starting: the console is not connected yet.", None
    jobs: JobManager = _console["jobs"]
    config = dict(_console["config"]() or {})
    job = jobs.get(job_id) if job_id is not None else None
    if job_id is not None and job is None:
        return False, "This session no longer exists. Select a chat or start a new one.", None
    expected_run = job.run_number if job is not None else None
    if job is not None and job.active:
        if not job.push_message(text, expected_run=expected_run):
            return False, "The current run is stopping or finishing. Wait for it to finish, then send again.", job
        return True, "sent", job
    mcp = _console["mcp"]()
    if job is not None:
        meta = job.meta
        provider = job.kind
        run_cfg = dict(config)  # refresh credentials and limits; keep this conversation on its own model.
        model_key=brain_settings.model_key(provider)
        reasoning_key=brain_settings.reasoning_key(provider)
        if "requested_model" in meta:
            requested=str(meta.get("requested_model") or "")
            if provider!="gemini" and not requested and meta.get("model"):
                requested=str(meta["model"])
            run_cfg[model_key]=requested
        if "reasoning_requested" in meta or "next_reasoning" in meta:
            run_cfg[reasoning_key]=str(meta.get("next_reasoning",meta.get("reasoning_requested","")) or "")
        run_cfg["_direct"] = True
        ctx = dict(meta.get("ctx") or _console["context"]() or {})
        run_cfg.setdefault("claude_reply_language", ctx.get("reply_language") or "English")
        if provider == "openrouter":
            run_cfg["task_files"] = list(meta.get("task_files") or (meta.get("run_cfg") or {}).get("task_files") or [])
        status, problem = _status(provider, run_cfg)
        if problem:
            return False, problem, job
        if provider == "openrouter":
            history = meta.get("_messages")
            if not history:
                return False, "This OpenRouter task kept no conversation to continue: start a new chat.", job
            work = _make_work(provider, status, run_cfg, ctx, mcp, None, text, history=history)
        else:
            sid = str(meta.get("session_id") or "")
            if not sid:
                label = cli_brains.LABELS.get(provider, "Claude")
                return False, f"This {label} task has no session to continue: start a new chat.", job
            work = _make_work(provider, status, run_cfg, ctx, mcp, None, text, resume=sid)
        # Only the winner of the resume transition may modify this conversation or append a message.
        resumed = jobs.resume(job.id, work, announce=False, direct=True, user_message=text,
                              expected_run=expected_run, clear_run_cfg=True)
        if isinstance(resumed, str):
            return False, resumed, job
        return True, "resumed", job
    chosen = provider if provider in PROVIDERS else provider_for({}, config)
    started = start_task(chosen, text, {"kind": "analysis"}, config=config, jobs=jobs, context=_console["context"],
                         mcp=mcp, direct=True)
    if isinstance(started, str):
        return False, started, None
    return True, "started", started[0]


def console_delete(job_id) -> tuple[bool, str]:
    """Delete one session from the second-brain window (a running one is stopped first).

    Returns (ok, message). Used by brain_console.py for the ✕ button on a session row.
    """
    if not _console:
        return False, "Pixie is still starting: the console is not connected yet."
    jobs: JobManager = _console["jobs"]
    job = jobs.get(job_id)
    if job is None:
        return False, f"❌ No such session: #{job_id}."
    if job.kind not in PROVIDERS:
        return False, f"❌ Session #{job_id} is not a second-brain session."
    message = jobs.delete(job.id)
    return message.startswith("✅"), message


def console_clear_finished() -> tuple[bool, str, int]:
    """Delete every finished second-brain session (running and queued ones stay). Returns (ok, text, count)."""
    if not _console:
        return False, "Pixie is still starting: the console is not connected yet.", 0
    jobs: JobManager = _console["jobs"]
    removed = 0
    for job in list(heavy_jobs(jobs)):
        if not job.active:
            if str(jobs.delete(job.id)).startswith("✅"):
                removed += 1
    return True, f"✅ Removed {removed} finished session(s).", removed


def heavy_state(config: dict | None = None) -> str:
    """The second-brain lamp on the floating panel: working | ready | failed | off."""
    jobs_list = heavy_jobs()
    if any(j.state == "running" for j in jobs_list):
        return "working"
    if any(j.state == "queued" for j in jobs_list):
        return "queued"
    last = jobs_list[-1] if jobs_list else None
    if last is not None and last.state == "failed" and last.finished and time.time() - last.finished < 120:
        return "failed"
    return "ready"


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
                "Hand a HEAVY task to the user's second brain: Claude Code, Codex (ChatGPT), Gemini CLI, OpenCode or an "
                "OpenRouter model. It works across the whole Windows PC like a desktop IDE agent (files, cmd/PowerShell, programs, "
                "windows, processes, screenshots) and in the Unreal project. Runs in the background; you keep talking. "
                "Pixie locks the given zone for the task. Returns at once; the result arrives later as a "
                "[Background task …] message."
            ),
            parameters=S(type="OBJECT", properties={
                "task": S(type="STRING", description="Complete self-contained brief in English: goal, exact files/assets or Windows paths, constraints"),
                "done_when": S(type="STRING", description="How to check the task is done (e.g. 'compiles, BP_Hero takes fall damage, report file exists')"),
                "files": S(type="STRING", description="Files/folders the second brain may change, comma-separated (relative to the project or absolute Windows paths like C:\\Users\\me\\Documents\\Proj). Empty for a system-wide task"),
                "assets": S(type="STRING", description="UE assets/folders the second brain may change: /Game/... comma-separated"),
                "kind": S(type="STRING", format="enum", enum=["cpp", "blueprint", "debug", "refactor", "build", "analysis",
                                                                 "windows", "system"],
                          description="windows/system = whole-PC Windows work (PowerShell scripts, installs, bulk files, programs); no Unreal zone is locked"),
                "provider": S(type="STRING", format="enum", enum=["auto", "claude", "codex", "gemini", "opencode",
                                                                   "openrouter"],
                              description="auto = the brain selected on the Pixie home screen; claude = Claude Code; codex = OpenAI Codex (ChatGPT); gemini = Gemini CLI; opencode = OpenCode; openrouter for DeepSeek/OpenRouter requests"),
                "title": S(type="STRING", description="3-6 word title for the panel and announcements"),
            }, required=["task"]),
        ),
        F(
            name="background_tasks",
            description="Background tasks (heavy agent, long commands): list, status / result of one task, cancel. Only when the user asks.",
            parameters=S(type="OBJECT", properties={
                "action": S(type="STRING", format="enum", enum=["list", "status", "result", "cancel"]),
                "task_id": S(type="INTEGER"),
            }, required=["action"]),
        ),
    ]
