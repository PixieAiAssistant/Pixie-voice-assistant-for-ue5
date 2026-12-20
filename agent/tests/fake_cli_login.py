"""A stand-in for `codex login` / `gemini` used by test_cli_setup.py (the real CLIs need an account).

State: $FAKE_CLI_STATE (JSON {"loggedIn": bool, "method": str}), the valid code: $FAKE_CLI_CODE.
$FAKE_CLI_MODE=hang waits after the prompt instead of finishing (for the timeout test).
"""

import json
import os
import sys
import time

state_path = os.environ["FAKE_CLI_STATE"]
valid_code = os.environ.get("FAKE_CLI_CODE", "GOOD-CODE")
mode = os.environ.get("FAKE_CLI_MODE", "ok")
args = sys.argv[1:]


def mark(method: str) -> None:
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump({"loggedIn": True, "method": method}, f)


if args[:1] == ["login"]:
    sys.stdout.write("Starting local login server on http://localhost:1455.\n"
                     "If your browser did not open, navigate to this URL to authenticate: "
                     "https://auth.openai.com/fake-link\n")
    sys.stdout.flush()
    if mode == "hang":
        time.sleep(120)
        sys.exit(1)
    time.sleep(0.05)
    mark("chatgpt")
    sys.exit(0)

# Gemini: the NO_BROWSER flow prints the link and waits for the authorization code.
for _attempt in range(3):
    sys.stdout.write("Please visit the following URL to authorize the application:\n\n"
                     "https://accounts.google.com/o/oauth2/v2/auth?x-FAKE-TOKEN\n\n"
                     "Enter the authorization code: ")
    sys.stdout.flush()
    if mode == "hang":
        time.sleep(120)
        sys.exit(1)
    code = sys.stdin.readline().strip()
    if code == valid_code:
        mark("google")
        sys.stdout.write("\nAuthentication succeeded\n")
        sys.stdout.flush()
        sys.exit(0)
    sys.stdout.write("\nFailed to authenticate with authorization code: invalid\n")
    sys.stdout.flush()

sys.stdout.write("Failed to authenticate with user code.\n")
sys.stdout.flush()
sys.exit(1)
