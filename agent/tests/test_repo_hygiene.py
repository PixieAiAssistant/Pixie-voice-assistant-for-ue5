"""Repository hygiene: secret-bearing and runtime files next to the agent must never be committed.

config.json holds the API keys (DPAPI-encrypted) and the licence key; .env may hold raw keys; the MCP console
file holds a live session token while the agent runs. The public repository must never see them, and a dev
run must not leave new untracked files that a `git add -A` would pick up.
"""

import _boot  # noqa: F401

import shutil
import subprocess
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]          # <repo>/agent/tests -> <repo>
GITIGNORE = REPO / ".gitignore"

SECRET_FILES = (
    "agent/config.json",             # API keys (DPAPI) + licence key
    "agent/.env",                    # environment keys
    "agent/pixie_license_state.json",
    "agent/pixie_config.json",
    "agent/pixie_mcp_console.json",  # holds a live MCP bearer token while the agent runs
    "agent/openrouter_models.json",
    "agent/private_key.pem",
)


class RepoHygieneTest(unittest.TestCase):
    def test_gitignore_covers_secret_and_runtime_files(self):
        text = GITIGNORE.read_text(encoding="utf-8")
        patterns = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
        for name in ("config.json", ".env", ".env.*", "pixie_license_state.json", "pixie_config.json",
                     "private_key.pem", "pixie_mcp_console.json", "openrouter_models.json", "*.log"):
            self.assertTrue(any(p in (name, f"agent/{name}") for p in patterns),
                            f".gitignore must ignore {name}")

    @unittest.skipIf(shutil.which("git") is None, "git is not installed")
    def test_git_never_tracks_secrets_and_ignores_them(self):
        if not (REPO / ".git").exists():
            self.skipTest("not a git checkout")
        tracked = subprocess.run(["git", "ls-files"], cwd=str(REPO), capture_output=True, text=True,
                                 encoding="utf-8", errors="replace")
        if tracked.returncode != 0:
            self.skipTest("git ls-files failed")
        names = {line.strip().replace("\\", "/") for line in tracked.stdout.splitlines()}
        for secret in SECRET_FILES:
            self.assertNotIn(secret, names, f"{secret} must never be in git")
            ignored = subprocess.run(["git", "check-ignore", "-q", secret], cwd=str(REPO),
                                     capture_output=True, text=True)
            self.assertEqual(ignored.returncode, 0, f"git must ignore {secret}")


if __name__ == "__main__":
    unittest.main()