"""Tests for `lib/upstream.py` auto-upgrade (`qstack upgrade --auto|--status`, `SessionStart` trigger, and `doctor`)."""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
QSTACK = os.path.join(ROOT, "bin", "qstack")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from lib.common import file_lock  # noqa: E402
from lib.upstream import _is_within_cooldown  # noqa: E402

FAKE_GH_SCRIPT = """#!/usr/bin/env python3
import base64
import json
import os
import sys

with open(os.environ["FAKE_UPSTREAM_GH"], encoding="utf-8") as fh:
    data = json.load(fh)

if len(sys.argv) < 3 or sys.argv[1] != "api":
    sys.stderr.write(f"unexpected gh call: {sys.argv}\\n")
    sys.exit(2)

endpoint = sys.argv[2]
log_path = os.environ.get("FAKE_UPSTREAM_LOG")
if log_path:
    with open(log_path, "a", encoding="utf-8") as lfh:
        lfh.write(endpoint + "\\n")

endpoints = data.get("endpoints") or {}
if endpoint not in endpoints:
    sys.stderr.write(f"gh: Not Found (HTTP 404) for {endpoint}\\n")
    sys.exit(1)

val = endpoints[endpoint]
if isinstance(val, dict) and "__blobText" in val:
    encoded = base64.b64encode(val["__blobText"].encode("utf-8")).decode("ascii")
    print(json.dumps({"content": encoded + "\\n"}))
else:
    print(json.dumps(val))
"""

RUNTIME_ENV_KEYS = (
    "QSTACK_RUNTIME",
    "ANTIGRAVITY_AGENT",
    "ANTIGRAVITY_CONVERSATION_ID",
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
    "CODEX_THREAD_ID",
    "CODEX_SANDBOX",
    "CODEX_CI",
    "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
    "QSTACK_NO_AUTO_UPGRADE",
    "QSTACK_AUTO_UPGRADE_ALLOW_DEV",
)


def run_qstack(args, cwd, home, extra_env=None):
    env = dict(os.environ, HOME=home)
    for key in RUNTIME_ENV_KEYS:
        env.pop(key, None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-I", QSTACK, *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
    )


class AutoUpgradeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home")
        self.repo = os.path.join(self.tmp.name, "repo")
        self.bin = os.path.join(self.tmp.name, "bin")
        self.state_dir = os.path.join(self.tmp.name, "upgrade-state")
        self.event_log = os.path.join(self.tmp.name, "events.jsonl")
        self.gh_file = os.path.join(self.tmp.name, "gh.json")
        self.gh_log = self.gh_file + ".log"
        for d in (os.path.join(self.home, ".claude"), self.repo, self.bin):
            os.makedirs(d, exist_ok=True)

        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "remote", "add", "origin", "git@github.com:acme/widgets.git"],
            cwd=self.repo,
            check=True,
            capture_output=True,
        )
        self._write_json(os.path.join(self.repo, ".claude", "qstack.json"), {"version": 1})

        # Install fake `gh` wrapper on test PATH.
        self._install_fake_gh(self.bin)
        self._write_json(self.gh_file, {
            "endpoints": {
                "repos/qinscode/qstack/contents/.claude-plugin/plugin.json?ref=main": {
                    "__blobText": json.dumps({"name": "qstack", "version": "9.9.9"}),
                },
                "repos/qinscode/qstack/commits/main": {"sha": "abcdef1234567890"},
            }
        })

    def _install_fake_gh(self, target_dir):
        gh_py = os.path.join(target_dir, "fake_upstream_gh.py")
        with open(gh_py, "w", encoding="utf-8") as fh:
            fh.write(FAKE_GH_SCRIPT)
        gh_wrap = os.path.join(target_dir, "gh")
        with open(gh_wrap, "w", encoding="utf-8") as fh:
            fh.write(f"#!/bin/sh\nexec {sys.executable} -I {gh_py} \"$@\"\n")
        os.chmod(gh_wrap, stat.S_IRWXU)

    def _write_json(self, path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)

    def _env(self, *, path_dir=None, extra=None):
        pdir = self.bin if path_dir is None else path_dir
        base = {
            "PATH": pdir + os.pathsep + "/usr/bin:/bin",
            "FAKE_UPSTREAM_GH": self.gh_file,
            "FAKE_UPSTREAM_LOG": self.gh_log,
            "QSTACK_UPGRADE_STATE_DIR": self.state_dir,
            "QSTACK_EVENT_LOG": self.event_log,
        }
        if extra:
            base.update(extra)
        return base

    def _make_stub_cli(self, name, exit_code=0, log_path=None):
        path = os.path.join(self.bin, name)
        lines = ["#!/bin/sh"]
        if log_path:
            lines.append(f'echo "{name} $*" >> {json.dumps(log_path)}')
        if exit_code != 0:
            lines.append(f'echo "{name} failed" >&2')
        lines.append(f"exit {exit_code}")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        os.chmod(path, stat.S_IRWXU)
        return path

    def _read_events(self):
        if not os.path.isfile(self.event_log):
            return []
        with open(self.event_log, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def test_upgrade_usage_errors(self):
        for bad_args in (
            ["upgrade", "--check", "--auto"],
            ["upgrade", "--status", "--auto"],
            ["upgrade", "--check", "--status"],
            ["upgrade", "--force"],
            ["upgrade", "--auto", "--repo", os.path.join(self.tmp.name, "missing")],
        ):
            res = run_qstack(bad_args, self.repo, self.home, extra_env=self._env())
            self.assertEqual(res.returncode, 2, f"{bad_args}: {res.stdout} {res.stderr}")

    def test_upgrade_auto_disabled_and_invalid_config(self):
        self._write_json(
            os.path.join(self.home, ".claude", "qstack.json"),
            {"autonomy": {"autoUpgrade": "off"}},
        )
        res = run_qstack(["upgrade", "--auto", "--force", "--json"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["outcome"], "disabled")
        self.assertFalse(os.path.exists(self.gh_log))

        # Invalid autoUpgrade mode fails closed in both `upgrade --auto` and `doctor`.
        self._write_json(
            os.path.join(self.home, ".claude", "qstack.json"),
            {"autonomy": {"autoUpgrade": "invalid", "autoUpgradeIntervalHours": 0}},
        )
        bad = run_qstack(["upgrade", "--auto"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(bad.returncode, 1)
        self.assertIn("invalid autonomy.autoUpgrade", bad.stderr)

        doc = run_qstack(["doctor"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(doc.returncode, 1)
        self.assertIn("autonomy.autoUpgrade", doc.stdout)
        self.assertIn("autonomy.autoUpgradeIntervalHours", doc.stdout)

    def test_upgrade_auto_notify_cooldown_force_and_status(self):
        self._write_json(
            os.path.join(self.home, ".claude", "qstack.json"),
            {"autonomy": {"autoUpgrade": "notify", "autoUpgradeIntervalHours": 12}},
        )
        cli_log = os.path.join(self.tmp.name, "cli.log")
        self._make_stub_cli("claude", log_path=cli_log)
        self._make_stub_cli("codex", log_path=cli_log)

        res1 = run_qstack(["upgrade", "--auto", "--json"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(res1.returncode, 0, res1.stdout + res1.stderr)
        d1 = json.loads(res1.stdout)
        self.assertEqual(d1["outcome"], "notified")
        self.assertEqual(d1["remoteVersion"], "9.9.9")
        self.assertEqual(d1["steps"], [])
        self.assertFalse(os.path.exists(cli_log))

        events = [e for e in self._read_events() if e["event"] == "upgrade.auto"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["data"]["outcome"], "notified")

        # Second call within cooldown must NOT hit gh (verified by empty bin dir).
        empty_bin = os.path.join(self.tmp.name, "empty-bin")
        os.makedirs(empty_bin, exist_ok=True)
        res2 = run_qstack(["upgrade", "--auto", "--json"], self.repo, self.home, extra_env=self._env(path_dir=empty_bin))
        self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
        self.assertEqual(json.loads(res2.stdout)["outcome"], "cooldown")

        # `--force` bypasses cooldown and re-checks remote.
        res3 = run_qstack(["upgrade", "--auto", "--force", "--json"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(res3.returncode, 0, res3.stdout + res3.stderr)
        self.assertEqual(json.loads(res3.stdout)["outcome"], "notified")

        # `--status` reports both JSON and readable text without calling gh.
        st = run_qstack(["upgrade", "--status", "--json"], self.repo, self.home, extra_env=self._env(path_dir=empty_bin))
        self.assertEqual(st.returncode, 0, st.stderr)
        sdata = json.loads(st.stdout)
        self.assertEqual(sdata["mode"], "notify")
        self.assertEqual(sdata["intervalHours"], 12)
        self.assertEqual(sdata["remoteVersion"], "9.9.9")
        self.assertTrue(sdata["updateAvailable"])
        self.assertTrue(sdata["cooldownActive"])
        self.assertEqual(sdata["lastOutcome"], "notified")

        st_txt = run_qstack(["upgrade", "--status"], self.repo, self.home, extra_env=self._env(path_dir=empty_bin))
        self.assertEqual(st_txt.returncode, 0, st_txt.stderr)
        self.assertIn("Auto-upgrade mode: notify", st_txt.stdout)
        self.assertIn("v9.9.9", st_txt.stdout)

    def test_upgrade_auto_mode_updates_plugins_and_antigravity_wrappers(self):
        # Default autonomy.autoUpgrade is "auto".
        os.makedirs(os.path.join(self.repo, ".agents"), exist_ok=True)
        self._write_json(os.path.join(self.home, ".codex", "hooks.json"), {"hooks": {}})
        cli_log = os.path.join(self.tmp.name, "cli.log")
        self._make_stub_cli("codex", log_path=cli_log)

        cache_999 = os.path.join(self.home, ".claude", "plugins", "cache", "qstack", "qstack", "9.9.9")
        claude_path = os.path.join(self.bin, "claude")
        with open(claude_path, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/bin/sh\n"
                f'echo "claude $*" >> {json.dumps(cli_log)}\n'
                'if [ "$2" = "update" ] && [ "$3" = "qstack@qstack" ]; then\n'
                f'  {sys.executable} -c "import json, os, shutil; '
                f'dst={cache_999!r}; '
                f'shutil.copytree({ROOT!r}, dst, ignore=shutil.ignore_patterns(\'.git\', \'__pycache__\')); '
                f'p=os.path.join(dst, \'.claude-plugin\', \'plugin.json\'); '
                f'd=json.load(open(p)); d[\'version\']=\'9.9.9\'; json.dump(d, open(p, \'w\'))"\n'
                "fi\n"
                "exit 0\n"
            )
        os.chmod(claude_path, stat.S_IRWXU)

        res = run_qstack(["upgrade", "--auto", "--repo", self.repo, "--json"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["outcome"], "upgraded")
        self.assertEqual(data["installedAfter"], "9.9.9")
        self.assertTrue(os.path.isfile(os.path.join(self.repo, ".agents", "skills", "task", "SKILL.md")))
        with open(os.path.join(self.repo, ".agents", "skills", "task", "SKILL.md"), encoding="utf-8") as fh:
            self.assertIn("<!-- qstack-version: 9.9.9 -->", fh.read())

        state_file = os.path.join(self.state_dir, "upgrade-state.json")
        with open(state_file, encoding="utf-8") as fh:
            st = json.load(fh)
        self.assertEqual(st["lastOutcome"], "upgraded")
        self.assertEqual(st["upgradedTo"], "9.9.9")
        self.assertEqual(st["syncedRepos"].get(os.path.realpath(self.repo)), "9.9.9")

    def test_upgrade_auto_stale_wrappers_refresh_within_cooldown_without_network(self):
        # Seed fresh cooldown state so network check is skipped, but plant a stale Antigravity wrapper.
        os.makedirs(self.state_dir, exist_ok=True)
        self._write_json(os.path.join(self.state_dir, "upgrade-state.json"), {
            "lastCheckAt": "2026-12-29T00:00:00Z",
            "lastCheckEpoch": time.time(),
            "remoteVersion": "0.26.0",
            "lastOutcome": "up_to_date",
        })
        stale_skill = os.path.join(self.repo, ".agents", "skills", "task", "SKILL.md")
        os.makedirs(os.path.dirname(stale_skill), exist_ok=True)
        with open(stale_skill, "w", encoding="utf-8") as fh:
            fh.write("---\nname: task\n---\n<!-- qstack-wrapper: task -->\n<!-- qstack-version: 0.0.1 -->\n")

        empty_bin = os.path.join(self.tmp.name, "empty-bin")
        os.makedirs(empty_bin, exist_ok=True)
        res = run_qstack(
            ["upgrade", "--auto", "--repo", self.repo, "--json"],
            self.repo,
            self.home,
            extra_env=self._env(path_dir=empty_bin),
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["outcome"], "synced_wrappers")
        with open(stale_skill, encoding="utf-8") as fh:
            self.assertNotIn("0.0.1", fh.read())

    def test_upgrade_auto_failure_lock_backoff_and_dry_run(self):
        # 1. Dry-run writes nothing.
        dr = run_qstack(["upgrade", "--auto", "--dry-run", "--json"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(dr.returncode, 0, dr.stdout + dr.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.state_dir, "upgrade-state.json")))

        # 2. Failed claude update records failure and triggers doctor WARN.
        self._make_stub_cli("claude", exit_code=1)
        fail_res = run_qstack(["upgrade", "--auto", "--json"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(fail_res.returncode, 1, fail_res.stdout + fail_res.stderr)
        fdata = json.loads(fail_res.stdout)
        self.assertEqual(fdata["outcome"], "failed")
        self.assertIn("claude", fdata["error"])

        doc = run_qstack(["doctor"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(doc.returncode, 0, doc.stdout + doc.stderr)
        self.assertIn("WARN  last auto-upgrade failed", doc.stdout)

        # 3. Failure backoff is capped at 1 hour even when intervalHours is 24.
        now_ts = time.time()
        self.assertTrue(_is_within_cooldown({"lastCheckEpoch": now_ts - 1800, "lastOutcome": "failed"}, 24, now=now_ts))
        self.assertFalse(_is_within_cooldown({"lastCheckEpoch": now_ts - 3700, "lastOutcome": "failed"}, 24, now=now_ts))

        # 4. Lock contention skips cleanly with exit 0 and outcome "locked".
        lock_path = os.path.join(self.state_dir, "upgrade.lock")
        with file_lock(lock_path, timeout=1.0):
            locked = run_qstack(["upgrade", "--auto", "--force", "--json"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(locked.returncode, 0, locked.stdout + locked.stderr)
        self.assertEqual(json.loads(locked.stdout)["outcome"], "locked")

        # 5. Missing `gh` records check_failed cleanly.
        empty_bin = os.path.join(self.tmp.name, "empty-bin")
        os.makedirs(empty_bin, exist_ok=True)
        chk_fail = run_qstack(
            ["upgrade", "--auto", "--force", "--json"],
            self.repo,
            self.home,
            extra_env=self._env(path_dir=empty_bin),
        )
        self.assertEqual(chk_fail.returncode, 1)
        self.assertEqual(json.loads(chk_fail.stdout)["outcome"], "check_failed")

    def test_session_context_auto_upgrade_guards_and_background_spawn(self):
        # 1. Non-opted-in repo stays strictly silent and creates no state dir.
        plain_repo = os.path.join(self.tmp.name, "plain")
        os.makedirs(plain_repo, exist_ok=True)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=plain_repo, check=True, capture_output=True)
        out_plain = run_qstack(
            ["session-context"],
            plain_repo,
            self.home,
            extra_env=self._env(extra={"QSTACK_AUTO_UPGRADE_ALLOW_DEV": "1"}),
        )
        self.assertEqual(out_plain.returncode, 0)
        self.assertEqual(out_plain.stdout, "")
        self.assertFalse(os.path.exists(self.state_dir))

        # 2. Dev checkout without ALLOW_DEV does not spawn or inject notices.
        self._write_json(
            os.path.join(self.home, ".claude", "qstack.json"),
            {"autonomy": {"autoUpgrade": "notify"}},
        )
        out_dev = run_qstack(["session-context"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(out_dev.returncode, 0)
        self.assertNotIn("Update available", out_dev.stdout)
        self.assertFalse(os.path.exists(self.state_dir))

        # 3. QSTACK_NO_AUTO_UPGRADE=1 disables trigger even when ALLOW_DEV=1.
        out_kill = run_qstack(
            ["session-context"],
            self.repo,
            self.home,
            extra_env=self._env(extra={"QSTACK_AUTO_UPGRADE_ALLOW_DEV": "1", "QSTACK_NO_AUTO_UPGRADE": "1"}),
        )
        self.assertEqual(out_kill.returncode, 0)
        self.assertFalse(os.path.exists(self.state_dir))

        # 4. With ALLOW_DEV=1 in notify mode, session-context spawns detached background check;
        #    next session-context surfaces the cached 1-line Update available notice.
        out_bg = run_qstack(
            ["session-context"],
            self.repo,
            self.home,
            extra_env=self._env(extra={"QSTACK_AUTO_UPGRADE_ALLOW_DEV": "1"}),
        )
        self.assertEqual(out_bg.returncode, 0, out_bg.stderr)

        state_file = os.path.join(self.state_dir, "upgrade-state.json")
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline and not os.path.isfile(state_file):
            time.sleep(0.05)
        self.assertTrue(os.path.isfile(state_file), "background upgrade --auto did not write state file")
        with open(state_file, encoding="utf-8") as fh:
            st = json.load(fh)
        self.assertEqual(st["lastOutcome"], "notified")
        self.assertEqual(st["remoteVersion"], "9.9.9")

        # Next session-context prints the concise Update available line without network I/O.
        empty_bin = os.path.join(self.tmp.name, "empty-bin")
        os.makedirs(empty_bin, exist_ok=True)
        out_notice = run_qstack(
            ["session-context"],
            self.repo,
            self.home,
            extra_env=self._env(path_dir=empty_bin, extra={"QSTACK_AUTO_UPGRADE_ALLOW_DEV": "1"}),
        )
        self.assertEqual(out_notice.returncode, 0, out_notice.stderr)
        self.assertIn("Update available:", out_notice.stdout)
        self.assertIn("v9.9.9", out_notice.stdout)


if __name__ == "__main__":
    unittest.main()
