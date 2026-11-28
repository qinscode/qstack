"""Tests for v0.9.1: cross-vendor auto-selection, priority/availability controls, and guided reviewers setup."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
QSTACK = os.path.join(ROOT, "bin", "qstack")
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
)


def run_qstack(args, cwd, home, extra_env=None, stdin=None):
    env = dict(os.environ, HOME=home)
    for key in RUNTIME_ENV_KEYS:
        env.pop(key, None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-I", QSTACK, *args],
        cwd=cwd,
        env=env,
        input=stdin,
        capture_output=True,
        text=True,
    )


class AutoCrossVendorReviewersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home")
        self.repo = os.path.join(self.tmp.name, "repo")
        os.makedirs(os.path.join(self.home, ".claude"), exist_ok=True)
        os.makedirs(os.path.join(self.repo, ".claude"), exist_ok=True)
        git = lambda *a: subprocess.run(["git", *a], cwd=self.repo, check=True, capture_output=True)
        git("init", "-q", "-b", "main")
        git("remote", "add", "origin", "git@github.com:acme/widgets.git")
        self._write(".claude/qstack.json", {"version": 1})

    def _write(self, rel, data, base=None):
        path = os.path.join(base or self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def _make_bin(self, *names):
        bindir = tempfile.mkdtemp(dir=self.tmp.name)
        for name in names:
            p = os.path.join(bindir, name)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("#!/bin/sh\nexit 0\n")
            os.chmod(p, 0o755)
        return bindir + os.pathsep + "/usr/bin:/bin"

    def test_auto_picks_highest_cross_vendor_and_respects_priority_and_overrides(self):
        all_path = self._make_bin("codex", "claude", "agy")

        # Inside Claude -> picks codex (default priority codex > claude > antigravity).
        res_claude = run_qstack(
            ["reviewers", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": all_path, "CLAUDECODE": "1"},
        )
        self.assertEqual(res_claude.returncode, 0, res_claude.stderr)
        d_claude = json.loads(res_claude.stdout)
        self.assertEqual(d_claude["hostRuntime"], "claude")
        self.assertEqual(d_claude["mode"], "auto")
        self.assertFalse(d_claude["configured"])
        self.assertEqual([r["backend"] for r in d_claude["reviewers"]], ["codex"])
        self.assertEqual(d_claude["matrix"]["codex"]["selected"], "claude")
        self.assertEqual(d_claude["matrix"]["antigravity"]["selected"], "codex")

        # Inside Codex -> skips codex (`same as host runtime`) and auto-picks claude!
        res_codex = run_qstack(
            ["reviewers", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": all_path, "CODEX_THREAD_ID": "t-1"},
        )
        d_codex = json.loads(res_codex.stdout)
        self.assertEqual(d_codex["hostRuntime"], "codex")
        self.assertEqual([r["backend"] for r in d_codex["reviewers"]], ["claude"])
        self.assertEqual(d_codex["skipped"][0]["backend"], "codex")
        self.assertIn("same as host runtime", d_codex["skipped"][0]["reason"])

        # Setting global `reviewers.priority` alone works without being shadowed by null `priorityByRuntime`!
        self._write(".claude/qstack.local.json", {
            "version": 1,
            "reviewers": {"priority": ["claude", "codex", "antigravity"]},
        })
        res_agy = run_qstack(
            ["reviewers", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": all_path, "ANTIGRAVITY_AGENT": "1"},
        )
        d_agy = json.loads(res_agy.stdout)
        self.assertEqual(d_agy["hostRuntime"], "antigravity")
        self.assertTrue(d_agy["configured"])
        self.assertEqual([r["backend"] for r in d_agy["reviewers"]], ["claude"])
        self.assertIsNone(d_agy["setupHint"])

        # Per-runtime `priorityByRuntime` overrides only the matching host runtime.
        self._write(".claude/qstack.local.json", {
            "version": 1,
            "reviewers": {
                "priority": ["codex", "claude", "antigravity"],
                "priorityByRuntime": {
                    "claude": ["antigravity:Claude Opus 5.5 (High)", "codex"],
                },
            },
        })
        res_rt = run_qstack(
            ["reviewers", "--host-runtime", "claude", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": all_path},
        )
        d_rt = json.loads(res_rt.stdout)
        self.assertEqual([(r["backend"], r["model"]) for r in d_rt["reviewers"]], [("antigravity", "Claude Opus 5.5 (High)")])
        self.assertEqual(d_rt["matrix"]["codex"]["selected"], "claude")
        self.assertEqual(d_rt["matrix"]["claude"]["selected"], "antigravity:Claude Opus 5.5 (High)")

    def test_auto_fallback_on_disabled_and_missing_cli_and_no_eligible_error(self):
        # First priority disabled, second missing CLI -> falls back cleanly to third!
        agy_only_path = self._make_bin("agy")
        self._write(".claude/qstack.local.json", {
            "version": 1,
            "reviewers": {
                "default": ["auto"],
                "priority": ["codex", "claude", "antigravity"],
                "codex": {"enabled": False},
            },
        })
        res_fb = run_qstack(
            ["reviewers", "--host-runtime", "none", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": agy_only_path},
        )
        self.assertEqual(res_fb.returncode, 0, res_fb.stderr)
        d_fb = json.loads(res_fb.stdout)
        self.assertEqual([r["backend"] for r in d_fb["reviewers"]], ["antigravity"])
        self.assertEqual(
            [
                (s["backend"], "disabled" in s["reason"] or "not on PATH" in s["reason"])
                for s in d_fb["skipped"]
            ],
            [("codex", True), ("claude", True)],
        )

        # Now run inside Antigravity -> skips codex (disabled), claude (missing CLI), antigravity (same host) -> error!
        res_none = run_qstack(
            ["reviewers", "--host-runtime", "antigravity", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": agy_only_path},
        )
        self.assertEqual(res_none.returncode, 1)
        d_none = json.loads(res_none.stdout)
        self.assertEqual(d_none["reviewers"], [])
        self.assertEqual(len(d_none["skipped"]), 3)
        self.assertIn("no eligible cross-vendor reviewer found", d_none["errors"][0])
        self.assertIn("qstack reviewers setup", d_none["errors"][0])

        # Static override matching active host emits warning; `--select auto` still forces cross-vendor auto.
        all_path = self._make_bin("codex", "claude", "agy")
        self._write(".claude/qstack.local.json", {"version": 1, "reviewers": {"default": ["claude"]}})
        warn_res = run_qstack(
            ["reviewers", "--host-runtime", "claude", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": all_path},
        )
        self.assertEqual(warn_res.returncode, 0)
        d_warn = json.loads(warn_res.stdout)
        self.assertTrue(any("matches active host runtime 'claude'" in w for w in d_warn["warnings"]))

        auto_sel = run_qstack(
            ["reviewers", "--select", "auto", "--host-runtime", "claude", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": all_path},
        )
        self.assertEqual(auto_sel.returncode, 0)
        self.assertEqual([r["backend"] for r in json.loads(auto_sel.stdout)["reviewers"]], ["codex"])

    def test_setup_flags_show_interactive_wizard_and_doctor(self):
        path = self._make_bin("codex", "claude", "agy", "gh")
        # Non-TTY without flags shows status + matrix + setup guidance cleanly without hanging.
        show_res = run_qstack(
            ["reviewers", "setup", "--show"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "ANTIGRAVITY_AGENT": "1"},
        )
        self.assertEqual(show_res.returncode, 0, show_res.stderr)
        self.assertIn("Effective cross-vendor resolution:", show_res.stdout)
        self.assertIn("qstack reviewers setup --mode auto", show_res.stdout)

        # Preserve unrelated keys (autonomy) when saving via flags (`--scope project --yes`).
        self._write(".claude/qstack.local.json", {"version": 1, "autonomy": {"mergeOnGreen": True}})
        flag_res = run_qstack(
            [
                "reviewers", "setup",
                "--scope", "project",
                "--mode", "auto",
                "--priority", "claude,codex,antigravity",
                "--by-runtime", "claude=codex,antigravity",
                "--disable", "antigravity",
                "--model", "claude=opus",
                "--yes", "--json",
            ],
            self.repo,
            self.home,
            extra_env={"PATH": path},
        )
        self.assertEqual(flag_res.returncode, 0, flag_res.stderr)
        with open(os.path.join(self.repo, ".claude", "qstack.local.json"), encoding="utf-8") as fh:
            saved_local = json.load(fh)
        self.assertTrue(saved_local["autonomy"]["mergeOnGreen"])
        self.assertEqual(saved_local["reviewers"]["default"], ["auto"])
        self.assertEqual(saved_local["reviewers"]["priority"], ["claude", "codex", "antigravity"])
        self.assertEqual(saved_local["reviewers"]["priorityByRuntime"]["claude"], ["codex", "antigravity"])
        self.assertFalse(saved_local["reviewers"]["antigravity"]["enabled"])
        self.assertEqual(saved_local["reviewers"]["claude"]["model"], "opus")

        # Interactive wizard saves cleanly to `--scope user` (~/.claude/qstack.json) from piped prompts.
        wizard_input = "\n".join([
            "user",                      # scope
            "auto",                      # mode (asked before CLI selection)
            "codex,claude",              # enabled CLIs
            "codex,claude,antigravity",  # global priority
            "inherit",                   # claude runtime override
            "claude,codex",              # antigravity runtime override
            "inherit",                   # codex runtime override
            "y",                         # confirm save
        ]) + "\n"
        wiz_res = run_qstack(
            ["reviewers", "setup", "--interactive"],
            self.repo,
            self.home,
            extra_env={"PATH": path},
            stdin=wizard_input,
        )
        self.assertEqual(wiz_res.returncode, 0, wiz_res.stdout + wiz_res.stderr)
        with open(os.path.join(self.home, ".claude", "qstack.json"), encoding="utf-8") as fh:
            user_cfg = json.load(fh)
        self.assertTrue(user_cfg["reviewers"]["enabled"])
        self.assertEqual(user_cfg["reviewers"]["default"], ["auto"])
        self.assertTrue(user_cfg["reviewers"]["codex"]["enabled"])
        self.assertFalse(user_cfg["reviewers"]["antigravity"]["enabled"])
        self.assertEqual(user_cfg["reviewers"]["priorityByRuntime"]["antigravity"], ["claude", "codex"])

        # Doctor respects project priority (`claude` first inside Antigravity) and validates bad configs.
        doc_ok = run_qstack(["doctor"], self.repo, self.home, extra_env={"PATH": path, "ANTIGRAVITY_AGENT": "1"})
        self.assertEqual(doc_ok.returncode, 0, doc_ok.stdout + doc_ok.stderr)
        self.assertIn("OK    reviewer 'claude' (claude CLI) found", doc_ok.stdout)

        only_one_cli = self._make_bin("codex", "gh")
        self._write(".claude/qstack.local.json", {"version": 1})
        doc_warn = run_qstack(["doctor"], self.repo, self.home, extra_env={"PATH": only_one_cli, "CLAUDECODE": "1"})
        self.assertIn("WARN  only 1 reviewer CLI enabled/installed", doc_warn.stdout)

        self._write(".claude/qstack.local.json", {"version": 1, "reviewers": {"priority": ["bogus"]}})
        doc_bad = run_qstack(["doctor"], self.repo, self.home, extra_env={"PATH": path})
        self.assertEqual(doc_bad.returncode, 1)
        self.assertIn("FAIL  reviewers.priority:", doc_bad.stdout)

        # `reviewers setup` can recover from an invalid project priority AND `--scope user` honors QSTACK_USER_FILE.
        self._write(".claude/qstack.local.json", {"version": 1})
        custom_user_file = os.path.join(self.tmp.name, "custom-user-qstack.json")
        res_u = run_qstack(
            ["reviewers", "setup", "--scope", "user", "--mode", "auto", "--priority", "claude,codex", "--yes", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": custom_user_file},
        )
        self.assertEqual(res_u.returncode, 0, res_u.stdout + res_u.stderr)
        self.assertEqual(json.loads(res_u.stdout)["targetFile"], custom_user_file)
        self.assertTrue(os.path.isfile(custom_user_file))

    def test_peer_review_enabled_toggle_cli_layers_doctor_and_session_context(self):
        path = self._make_bin("codex", "claude", "agy", "gh")
        user_file = os.path.join(self.home, ".claude", "qstack.json")

        # Seed custom priority & fixed default + unrelated autonomy key to verify non-destructive disable/enable.
        self._write(".claude/qstack.local.json", {
            "version": 1,
            "autonomy": {"commitWhenVerified": True},
            "reviewers": {
                "default": ["codex", "claude"],
                "priority": ["claude", "codex", "antigravity"],
                "claude": {"model": "opus"},
            },
        })

        # 1. `qstack reviewers disable` sets reviewers.enabled = false while preserving default/priority/model/autonomy.
        dis_res = run_qstack(
            ["reviewers", "disable", "--scope", "project", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(dis_res.returncode, 0, dis_res.stdout + dis_res.stderr)
        dis_payload = json.loads(dis_res.stdout)
        self.assertTrue(dis_payload["saved"])
        self.assertFalse(dis_payload["enabled"])
        self.assertEqual(dis_payload["mode"], "disabled")
        self.assertEqual(dis_payload["disabledReason"], "reviewers.enabled is false")

        with open(os.path.join(self.repo, ".claude", "qstack.local.json"), encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertFalse(saved["reviewers"]["enabled"])
        self.assertEqual(saved["reviewers"]["default"], ["codex", "claude"])
        self.assertEqual(saved["reviewers"]["priority"], ["claude", "codex", "antigravity"])
        self.assertEqual(saved["reviewers"]["claude"]["model"], "opus")
        self.assertTrue(saved["autonomy"]["commitWhenVerified"])

        # 2. `qstack reviewers` returns exit 0, empty list, enabled=false, no setupHint; text output explains why.
        rev_json = run_qstack(
            ["reviewers", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(rev_json.returncode, 0, rev_json.stderr)
        rev_data = json.loads(rev_json.stdout)
        self.assertFalse(rev_data["enabled"])
        self.assertEqual(rev_data["mode"], "disabled")
        self.assertEqual(rev_data["disabledReason"], "reviewers.enabled is false")
        self.assertEqual(rev_data["reviewers"], [])
        self.assertEqual(rev_data["errors"], [])
        self.assertIsNone(rev_data["setupHint"])

        rev_txt = run_qstack(
            ["reviewers"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(rev_txt.returncode, 0)
        self.assertIn("reviewers.enabled is false", rev_txt.stdout)

        # 3. Explicit `--select` still works as an ad-hoc override (e.g. codex-debug / codex-discuss / user request).
        sel_res = run_qstack(
            ["reviewers", "--select", "codex", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(sel_res.returncode, 0, sel_res.stderr)
        sel_data = json.loads(sel_res.stdout)
        self.assertFalse(sel_data["enabled"])
        self.assertEqual([r["backend"] for r in sel_data["reviewers"]], ["codex"])

        # 4. `doctor` passes cleanly with OK message and skips missing-CLI warnings even with empty PATH for reviewers.
        gh_only = self._make_bin("gh")
        doc_dis = run_qstack(
            ["doctor"],
            self.repo,
            self.home,
            extra_env={"PATH": gh_only, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(doc_dis.returncode, 0, doc_dis.stdout + doc_dis.stderr)
        self.assertIn("OK    reviewers.enabled is false: external peer review disabled", doc_dis.stdout)
        self.assertNotIn("WARN  only ", doc_dis.stdout)

        # 5. `session-context` reflects disabled status cleanly.
        ctx = run_qstack(
            ["session-context"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(ctx.returncode, 0, ctx.stderr)
        self.assertIn("**Reviewers (`reviewers.default`):** none (disabled) (`reviewers.enabled=false`)", ctx.stdout)

        # 6. `qstack reviewers enable` re-enables and restores the preserved `default` & `priority` intact!
        en_res = run_qstack(
            ["reviewers", "enable", "--scope", "project", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(en_res.returncode, 0, en_res.stdout + en_res.stderr)
        en_data = json.loads(en_res.stdout)
        self.assertTrue(en_data["enabled"])
        self.assertEqual(en_data["mode"], "fixed")

        rev_after = run_qstack(
            ["reviewers", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(rev_after.returncode, 0)
        self.assertEqual([r["backend"] for r in json.loads(rev_after.stdout)["reviewers"]], ["codex", "claude"])

        # 7. `qstack reviewers enable` also recovers cleanly from legacy `default: []`.
        self._write(".claude/qstack.local.json", {"version": 1, "reviewers": {"default": []}})
        en_legacy = run_qstack(
            ["reviewers", "enable", "--scope", "project", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(en_legacy.returncode, 0, en_legacy.stdout + en_legacy.stderr)
        en_legacy_data = json.loads(en_legacy.stdout)
        self.assertTrue(en_legacy_data["enabled"])
        self.assertEqual(en_legacy_data["mode"], "auto")
        self.assertEqual(en_legacy_data["reviewersConfig"]["default"], ["auto"])

        # 8. `reviewers setup --mode off` and `--no-peer-review` / `--peer-review` flags + conflict rejection.
        off_flag = run_qstack(
            ["reviewers", "setup", "--mode", "off", "--yes", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(off_flag.returncode, 0, off_flag.stdout + off_flag.stderr)
        off_data = json.loads(off_flag.stdout)
        self.assertFalse(off_data["enabled"])
        self.assertEqual(off_data["mode"], "disabled")
        self.assertEqual(off_data["reviewersConfig"]["default"], ["auto"])

        on_flag = run_qstack(
            ["reviewers", "setup", "--peer-review", "--yes", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(on_flag.returncode, 0, on_flag.stdout + on_flag.stderr)
        self.assertTrue(json.loads(on_flag.stdout)["enabled"])

        conflict = run_qstack(
            ["reviewers", "setup", "--mode", "auto", "--no-peer-review", "--yes"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(conflict.returncode, 2)

        # 9. Piped interactive wizard selecting `off` skips CLI/priority steps and writes enabled=false non-destructively.
        wiz_off = run_qstack(
            ["reviewers", "setup", "--interactive"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
            stdin="project\noff\ny\n",
        )
        self.assertEqual(wiz_off.returncode, 0, wiz_off.stdout + wiz_off.stderr)
        self.assertIn("Peer review is disabled", wiz_off.stdout)
        with open(os.path.join(self.repo, ".claude", "qstack.local.json"), encoding="utf-8") as fh:
            wiz_saved = json.load(fh)
        self.assertFalse(wiz_saved["reviewers"]["enabled"])
        self.assertEqual(wiz_saved["reviewers"]["default"], ["auto"])

        # 10. Layer precedence: team disables peer review, local re-enables; malformed non-bool fails validation.
        self._write(".claude/qstack.json", {"version": 1, "reviewers": {"enabled": False}})
        os.remove(os.path.join(self.repo, ".claude", "qstack.local.json"))
        team_off = run_qstack(
            ["reviewers", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(team_off.returncode, 0)
        self.assertFalse(json.loads(team_off.stdout)["enabled"])
        self.assertEqual(json.loads(team_off.stdout)["reviewers"], [])

        # setup-codex / sync-antigravity reflect disabled state when team disables peer review.
        sync_dry = run_qstack(
            ["sync-antigravity", "--repo", self.repo, "--no-shim", "--dry-run"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(sync_dry.returncode, 0, sync_dry.stdout + sync_dry.stderr)
        self.assertIn("Reviewers:        disabled", sync_dry.stdout)

        # Non-boolean `reviewers.enabled` fails both `reviewers` (exit 2) and `doctor` (exit 1).
        self._write(".claude/qstack.local.json", {"version": 1, "reviewers": {"enabled": "false"}})
        bad_rev = run_qstack(
            ["reviewers", "--json"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(bad_rev.returncode, 2)
        self.assertIn("must be a boolean", bad_rev.stderr)

        bad_doc = run_qstack(
            ["doctor"],
            self.repo,
            self.home,
            extra_env={"PATH": path, "QSTACK_USER_FILE": user_file},
        )
        self.assertEqual(bad_doc.returncode, 1)
        self.assertIn("FAIL  reviewers.enabled = 'false': must be a boolean", bad_doc.stdout)


if __name__ == "__main__":
    unittest.main()
