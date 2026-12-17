"""A stand-in for the `claude` CLI used by test_claude_agent. Behaviour is picked by `--model <mode>`.

Writes what it received (argv, a few env vars, stdin, the MCP config) to $FAKE_CLAUDE_LOG.
"""

import json
import os
import sys
import time

argv = sys.argv[1:]
mode = argv[argv.index("--model") + 1] if "--model" in argv else "ok"
STREAM = "--input-format" in argv and argv[argv.index("--input-format") + 1] == "stream-json"


def _read_message():
    """stream-json input: one JSON user message per line; None at EOF."""
    line = sys.stdin.readline()
    if not line:
        return None
    data = json.loads(line)
    return "".join(p.get("text", "") for p in data["message"]["content"])


prompt = _read_message() if STREAM else sys.stdin.read()
followups = []
mcp = None
if "--mcp-config" in argv:
    with open(argv[argv.index("--mcp-config") + 1], encoding="utf-8") as f:
        mcp = json.load(f)
system = ""
if "--append-system-prompt-file" in argv:
    with open(argv[argv.index("--append-system-prompt-file") + 1], encoding="utf-8") as f:
        system = f.read()
log = os.environ.get("FAKE_CLAUDE_LOG")
if log:
    with open(log, "w", encoding="utf-8") as f:
        json.dump({"argv": argv, "prompt": prompt, "mcp": mcp, "system": system,
                   "has_api_key": "ANTHROPIC_API_KEY" in os.environ,
                   "task_id": os.environ.get("PIXIE_TASK_ID"),
                   "idle_timeout": os.environ.get("CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT"),
                   "stream": STREAM}, f)


def emit(ev):
    sys.stdout.write(json.dumps(ev) + "\n")
    sys.stdout.flush()


emit({"type": "system", "subtype": "init", "session_id": "s-1",
      "mcp_servers": [{"name": "pixie", "status": "failed" if mode == "mcp_fail" else "connected"}]})
emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "Looking at the code"}]}})
emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Edit",
                                                    "input": {"file_path": "Source/A.cpp"}}]}})
emit({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "mcp__pixie__ue_bp_graph_edit",
                                                    "input": {"blueprint_path": "/Game/BP"}}]}})
if mode == "sleep":
    time.sleep(120)
if mode == "no_result":
    sys.stderr.write("fatal: something broke\n")
    sys.exit(3)
if mode == "limit":
    emit({"type": "result", "subtype": "error_during_execution", "is_error": True,
          "result": "Claude usage limit reached. Resets at 5pm.", "session_id": "s-1"})
    sys.exit(1)
if mode == "auth":
    emit({"type": "result", "subtype": "success", "is_error": True, "result": "Invalid API key · Please run /login"})
    sys.exit(1)
denials = [{"tool_name": "Bash", "tool_input": {}}] if mode == "denied" else []
emit({"type": "result", "subtype": "success", "is_error": False, "result": "Added fall damage to BP_Hero. It compiles.",
      "total_cost_usd": 0.12, "num_turns": 7, "session_id": "s-1", "permission_denials": denials})
if STREAM:
    # Further user messages: one short turn each, until Pixie closes stdin.
    while True:
        extra = _read_message()
        if extra is None:
            break
        followups.append(extra)
        emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "Got it: " + extra}]}})
        emit({"type": "result", "subtype": "success", "is_error": False, "result": "Follow-up done: " + extra,
              "session_id": "s-1", "num_turns": 1})
    if log and followups:
        with open(log, encoding="utf-8") as f:
            data = json.load(f)
        data["followups"] = followups
        with open(log, "w", encoding="utf-8") as f:
            json.dump(data, f)
