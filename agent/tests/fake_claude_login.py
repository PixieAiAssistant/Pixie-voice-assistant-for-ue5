"""A stand-in for `claude auth login` used by test_claude_setup.py (the real CLI needs an account).

State: $FAKE_CLAUDE_STATE (JSON {"loggedIn": bool, "authMethod": str}), the valid code: $FAKE_CLAUDE_CODE.
$FAKE_CLAUDE_MODE=hang: waits after the prompt instead of reading a code (for the timeout test).
$FAKE_CLAUDE_MODE=region: refuses with the "not available in your country" message.
"""

import json
import os
import sys
import time

state_path = os.environ["FAKE_CLAUDE_STATE"]
valid_code = os.environ.get("FAKE_CLAUDE_CODE", "GOOD-CODE")
mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")

args = sys.argv[1:]

if args[:2] == ["auth", "status"]:
    with open(state_path, encoding="utf-8") as f:
        data = json.load(f)
    print(json.dumps(data))
    sys.exit(0 if data.get("loggedIn") else 1)

if args[:2] == ["auth", "login"]:
    sys.stdout.write("Opening browser to sign in…\n"
                     "If the browser didn't open, visit:\n"
                     "https://claude.ai/oauth/authorize?z-FAKE-LINK-TOKEN\n"
                     "Paste code here if prompted > ")
    sys.stdout.flush()
    if mode == "hang":
        time.sleep(120)
        sys.exit(1)
    if mode == "region":
        sys.stdout.write("Claude Code is not available in your country.\n")
        sys.stdout.flush()
        sys.exit(1)
    code = sys.stdin.readline().strip()
    if code == valid_code:
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump({"loggedIn": True, "authMethod": "claude.ai"}, f)
        sys.stdout.write("Logged in as test@example.com\n")
        sys.stdout.flush()
        sys.exit(0)
    sys.stdout.write("Couldn't log in: That code wasn't accepted. It may be incomplete, expired, already used, "
                     "or from an earlier sign-in attempt. Sign in again to get a new code.\n")
    sys.stdout.flush()
    sys.exit(1)

sys.stderr.write(f"fake_claude_login: unexpected arguments {args}\n")
sys.exit(2)
