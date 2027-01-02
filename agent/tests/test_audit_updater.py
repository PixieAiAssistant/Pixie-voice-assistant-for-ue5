"""Regression tests for the independent Pixie 2.3.7 updater/site audit.

All subprocesses use synthetic data. No user process, update binary, website
endpoint, payment or GitHub publication is touched.
"""
from pathlib import Path
from unittest import mock
import os
import re
import shutil
import subprocess
import threading
import unittest

import _boot
import updates
from test_home_window_logic import app_shell

REPO = Path(__file__).resolve().parents[2]


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = _boot.tmpdir("audit_updater")

    def test_isolated_default_snapshots_and_legacy_match(self):
        a, b = self.root / "a", self.root / "b"
        a.mkdir()
        b.mkdir()
        (a / "config.json").write_text("only-a", encoding="utf-8")
        (b / "config.json").write_text("only-b", encoding="utf-8")
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.root / "appdata")}):
            self.assertNotEqual(updates.update_download_path(a), updates.update_download_path(a))
            self.assertNotEqual(updates.user_backup_dir(a), updates.user_backup_dir(b))
            updates.backup_user_data(a)
            (a / "config.json").unlink()
            (b / "config.json").unlink()
            self.assertEqual(updates.restore_user_data(b), [])
            self.assertTrue(updates.user_backup_dir(a).exists())
            self.assertFalse((b / "config.json").exists())
            self.assertEqual(updates.restore_user_data(a), ["config.json"])
            self.assertEqual((a / "config.json").read_text(encoding="utf-8"), "only-a")
            # A pre-fix backup is also consumed only by the recorded install.
            root = updates.user_backup_dir()
            updates.backup_user_data(a, backup_dir=root)
            (a / "config.json").unlink()
            self.assertEqual(updates.restore_user_data(b), [])
            self.assertTrue((root / "backup.json").exists())
            self.assertEqual(updates.restore_user_data(a), ["config.json"])

    def test_failed_restore_keeps_recovery_copy_and_no_partial_destination(self):
        app, backup = self.root / "source", self.root / "backup"
        app.mkdir()
        (app / ".env").write_text("synthetic-value", encoding="utf-8")
        updates.backup_user_data(app, backup)
        (app / ".env").unlink()
        with mock.patch("shutil.copy2", side_effect=PermissionError("synthetic")):
            self.assertEqual(updates.restore_user_data(app, backup), [])
            self.assertTrue((backup / "backup.json").exists())
            self.assertTrue((backup / ".env").exists())
            self.assertFalse((app / ".env").exists())
            self.assertEqual(list(app.iterdir()), [])
        self.assertEqual(updates.restore_user_data(app, backup), [".env"])
        self.assertEqual((app / ".env").read_text(encoding="utf-8"), "synthetic-value")
        self.assertFalse(backup.exists())

    def test_failed_restore_is_available_past_normal_expiry(self):
        import time
        app, backup = self.root / "source-old", self.root / "backup-old"
        app.mkdir()
        (app / "config.json").write_text("synthetic-value", encoding="utf-8")
        updates.backup_user_data(app, backup)
        (app / "config.json").unlink()
        with mock.patch("shutil.copy2", side_effect=PermissionError("synthetic")):
            self.assertEqual(updates.restore_user_data(app, backup), [])
        later = time.time() + updates.BACKUP_MAX_AGE_SEC + 600
        self.assertEqual(updates.restore_user_data(app, backup, now=later), ["config.json"])
        self.assertEqual((app / "config.json").read_text(encoding="utf-8"), "synthetic-value")

    def test_expired_downloads_are_pruned_only_for_the_same_install(self):
        import time
        a, b = self.root / "a-download", self.root / "b-download"
        a.mkdir()
        b.mkdir()
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.root / "appdata-downloads")}):
            old_a, old_b = updates.update_download_path(a), updates.update_download_path(b)
            for path in (old_a, old_b):
                path.parent.mkdir(parents=True)
                path.write_bytes(b"synthetic")
                old_time = time.time() - updates.BACKUP_MAX_AGE_SEC - 60
                os.utime(path, (old_time, old_time))
                os.utime(path.parent, (old_time, old_time))
            new_a = updates.update_download_path(a)
            new_a.parent.mkdir(parents=True)
            new_a.write_bytes(b"synthetic")
            updates.restore_user_data(a)
            self.assertFalse(old_a.exists())
            self.assertTrue(old_b.exists())
            self.assertTrue(new_a.exists())

    def test_pending_recovery_is_not_overwritten(self):
        app, backup = self.root / "app", self.root / "backup2"
        app.mkdir()
        (app / "config.json").write_text("synthetic", encoding="utf-8")
        updates.backup_user_data(app, backup)
        (app / "config.json").unlink()
        with mock.patch("shutil.copy2", side_effect=PermissionError("synthetic")):
            with self.assertRaises(OSError):
                updates.backup_user_data(app, backup)
        self.assertEqual((backup / "config.json").read_text(encoding="utf-8"), "synthetic")

    def test_prerelease_draft_and_wrong_redirect_are_not_updates(self):
        for data in (
            {"tag_name": "v99.0.0-rc.1"},
            {"tag_name": "v99.0.0", "prerelease": True},
            {"tag_name": "v99.0.0", "draft": True},
        ):
            self.assertEqual(updates.fetch_latest_release(fetch=lambda *a: data), ("", ""))
        stable = f"https://github.com/{updates.GITHUB_REPO}/releases/tag/v99.0.0"
        self.assertEqual(updates._web_latest_release(lambda *a: stable + "-rc.1"), ("", ""))
        self.assertEqual(updates._web_latest_release(lambda *a: "https://github.com/other/repo/releases/tag/v99.0.0"), ("", ""))
        self.assertEqual(updates._web_latest_release(lambda *a: stable), ("99.0.0", stable))


@unittest.skipIf(app_shell is None, "Tk unavailable")
class DashboardRecoveryTests(unittest.TestCase):
    def test_other_window_is_not_terminated(self):
        window = mock.MagicMock()
        window._agent_proc = None
        window._update_cancel = None
        with mock.patch.object(app_shell, "_kill_agent_tree") as stop:
            app_shell.Dashboard._on_exit(window)
        stop.assert_not_called()
        window.destroy.assert_called_once()

    def test_only_owned_handle_is_stopped_and_stale_handle_ignored(self):
        window = mock.MagicMock()
        window._agent_proc = mock.MagicMock()
        handle = window._agent_proc
        window._update_cancel = None
        with mock.patch.object(app_shell, "_kill_agent_tree") as stop:
            app_shell.Dashboard._on_exit(window)
        stop.assert_called_once_with(handle)
        handle.poll.return_value = 0
        with mock.patch.object(app_shell.subprocess, "run") as run:
            self.assertFalse(app_shell._kill_agent_tree(handle))
        run.assert_not_called()
        handle.kill.assert_not_called()

    def test_cancelled_download_in_ui_queue_does_not_launch(self):
        window = mock.MagicMock()
        cancel = threading.Event()
        window._update_cancel = cancel
        window._update_phase = "downloading"
        window._app_updating = True
        window.winfo_exists.return_value = True
        app_shell.Dashboard._cancel_app_update(window)
        with mock.patch.object(app_shell.updates, "backup_user_data") as backup, \
                mock.patch.object(app_shell.updates, "_remove_quietly") as remove, \
                mock.patch.object(app_shell.subprocess, "Popen") as launch:
            app_shell.Dashboard._on_update_downloaded(window, Path("synthetic.exe"), cancel)
        backup.assert_not_called()
        launch.assert_not_called()
        remove.assert_called_once()
        window._on_update_failed.assert_called_once_with("", cancel)

    def test_stale_download_cannot_launch_new_update(self):
        window = mock.MagicMock()
        window._update_cancel = threading.Event()
        window._app_updating = True
        with mock.patch.object(app_shell.updates, "_remove_quietly"), \
                mock.patch.object(app_shell.subprocess, "Popen") as launch:
            app_shell.Dashboard._on_update_downloaded(window, Path("synthetic.exe"), threading.Event())
        launch.assert_not_called()
        window._on_update_failed.assert_not_called()

    def test_backup_failure_prevents_install(self):
        window = mock.MagicMock()
        window._update_cancel = threading.Event()
        window._app_updating = True
        window.winfo_exists.return_value = True
        with mock.patch.object(app_shell.updates, "backup_user_data", side_effect=PermissionError), \
                mock.patch.object(app_shell.updates, "_remove_quietly"), \
                mock.patch.object(app_shell.subprocess, "Popen") as launch:
            app_shell.Dashboard._on_update_downloaded(window, Path("synthetic.exe"), window._update_cancel)
        launch.assert_not_called()
        window._on_update_failed.assert_called_once_with("update_start_failed", window._update_cancel)

    def test_auto_version_preserves_manual_project(self):
        window = mock.MagicMock()
        window.data = {"ue_project_path": "synthetic", "ue_project_manual": True, "ue_version_user_set": True}
        merged = {**window.data, "ue_version_user_set": False, "ue_version": "5.9"}
        with mock.patch.object(app_shell.ue_versions, "best_version_for_project", return_value="5.9"), \
                mock.patch.object(app_shell.ue_versions, "selected_version", return_value="5.9"), \
                mock.patch.object(app_shell, "update_config", return_value=merged) as update:
            app_shell.Dashboard._on_ue_version_pick(window, "Auto")
        update.assert_called_once_with(ue_version_user_set=False, ue_version="5.9")
        self.assertTrue(window.data["ue_project_manual"])


@unittest.skipUnless(shutil.which("node"), "Node unavailable")
class SiteTests(unittest.TestCase):
    def run_js(self, filename, harness):
        html = (REPO / "site" / filename).read_text(encoding="utf-8")
        script = re.findall(r"<script[^>]*>(.*?)</script>", html, re.DOTALL)[-1]
        folder = _boot.tmpdir("site_test")
        (folder / "page.js").write_text(script, encoding="utf-8")
        test = folder / "test.js"
        test.write_text(harness, encoding="utf-8")
        result = subprocess.run([shutil.which("node"), str(test)], cwd=folder, capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_promo_stale_response_and_ended_code(self):
        self.run_js("promo.html", r"""
const assert = require('assert');
const vm = require('vm');
const fs = require('fs');
const els = {};
const pending = [];
function element(id) {
  return els[id] ||= {value:'', style:{}, textContent:'', disabled:false, listeners:{},
    addEventListener(type, cb){this.listeners[type]=cb;}};
}
const ctx = vm.createContext({
  document:{getElementById:element,querySelectorAll:()=>[]},
  location:{search:'?code=OLD'}, URLSearchParams, sessionStorage:{getItem:()=>null,setItem(){}},
  fetch:url=>new Promise(resolve=>pending.push({url, resolve})),
  addEventListener(){}, IntersectionObserver:class{},setTimeout(){return 1},clearTimeout(){}
});
const flush = () => new Promise(resolve => setImmediate(resolve));
async function run(){
 vm.runInContext(fs.readFileSync('page.js','utf8'),ctx);
 assert.equal(pending.length,1);
 els.code.value='NEW'; els.code.listeners.input();
 const req = vm.runInContext('refreshCounter(false)',ctx);
 assert.equal(pending.length,2);
 pending[1].resolve({ok:true,json:async()=>({available:true,remaining:12,total:100,days:31})});
 await req;
 pending[0].resolve({ok:true,json:async()=>({available:false,reason:'ended'})});
 await flush();
 assert(els.counter.textContent.includes('12 of 100'));
 assert.notEqual(els.formArea?.style.display,'none');
 assert.equal(els.redeemBtn.disabled,false);
 els.code.value='END'; els.code.listeners.input();
 const end = vm.runInContext('refreshCounter(false)',ctx);
 pending[2].resolve({ok:true,json:async()=>({reason:'ended'})});
 await end;
 assert.equal(els.redeemBtn.disabled,true);
 assert.notEqual(els.formArea?.style.display,'none');
 els.code.value='OTHER'; els.code.listeners.input();
 assert.equal(els.redeemBtn.disabled,false);
}
run().catch(e=>{console.error(e);process.exitCode=1;});
""")

    def test_success_hung_fetch_has_immediate_fallback_and_deadline(self):
        self.run_js("success.html", r"""
const assert = require('assert');
const vm = require('vm');
const fs = require('fs');
const els={}; let clock=0, requests=0;
function element(id){return els[id] ||= {value:'',style:{},textContent:'',listeners:{},
 addEventListener(type,cb){this.listeners[type]=cb;}}}
const ctx=vm.createContext({
 document:{getElementById:element},
 window:{location:{search:'?order_id=TEST-ID'}}, URLSearchParams, AbortController,
 Date:{now:()=>clock},
 fetch:()=>{requests++;return new Promise(()=>{});},
 setTimeout(fn,ms){return setTimeout(()=>{clock+=ms;fn();},0)},
 clearTimeout, navigator:{clipboard:{writeText:async()=>{}}}
});
const flow = vm.runInContext(fs.readFileSync('page.js','utf8'),ctx);
assert.equal(els.fallback.style.display,'block');
flow.then(()=>{
 assert(els.keyBox.textContent.includes('Taking longer'));
 assert(requests>1 && requests<20);
 assert(clock>=80000);
}).catch(e=>{console.error(e);process.exitCode=1;});
""")


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell unavailable")
class ReleaseWorkflowTests(unittest.TestCase):
    def test_version_gate_blocks_manual_publish_and_invalid_tags(self):
        yaml = (REPO / ".github/workflows/build.yml").read_text(encoding="utf-8")
        section = yaml.split("name: Resolve version from tag",1)[1].split("      - name: Set up Python",1)[0]
        script = "\n".join(line[10:] for line in section.split("run: |\n",1)[1].splitlines() if line.strip())
        version = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', (REPO/"agent/main.py").read_text(encoding="utf-8"), re.M).group(1)
        folder = _boot.tmpdir("release_gate")
        out = folder / "output.txt"
        path = folder / "version_gate.ps1"
        path.write_text(script, encoding="utf-8")
        for event, ref, expected in (("workflow_dispatch",f"v{version}", "publish=false"),
            ("push", f"v{version}", "publish=true"), ("push", f"v{version}-rc.1", None),
            ("push","v999.999.999",None)):
            with self.subTest(event=event, ref=ref):
                out.unlink(missing_ok=True)
                env = {**os.environ,"RELEASE_REF":ref,"RELEASE_EVENT":event,"RELEASE_REF_TYPE":"tag","GITHUB_OUTPUT":str(out)}
                result = subprocess.run([shutil.which("pwsh"),"-NoProfile","-NonInteractive","-File",str(path)],
                    cwd=REPO/"agent", env=env, capture_output=True,text=True,timeout=10)
                if expected is None:
                    self.assertNotEqual(result.returncode,0, result.stdout + result.stderr)
                    self.assertFalse(out.exists())
                else:
                    self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                    self.assertIn(expected,out.read_text(encoding="utf-8"))
        self.assertIn("github.event_name == 'push' && github.ref_type == 'tag' && steps.ver.outputs.publish == 'true'",yaml)
