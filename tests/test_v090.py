"""Tests for v0.9.0: trusted merge policy, dynamic shim, verify + dirty guard, O5 stats, and merge cleanup."""

import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
QSTACK = os.path.join(ROOT, "bin", "qstack")
GIT_ID = ["-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false"]


def git(cwd, *args):
    return subprocess.run(
        ["git", *GIT_ID, *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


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


class V090TestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = self.tmp.name
        self.home = os.path.join(base, "home")
        self.origin = os.path.join(base, "origin.git")
        self.repo = os.path.join(base, "repo")
        self.bin = os.path.join(base, "bin")
        for d in (os.path.join(self.home, ".claude"), self.bin):
            os.makedirs(d)
        gh = os.path.join(self.bin, "gh")
        shutil.copy(os.path.join(ROOT, "tests", "fake_gh.py"), gh)
        os.chmod(gh, 0o755)
        git(base, "init", "--bare", "-q", "-b", "main", self.origin)
        git(base, "clone", "-q", self.origin, self.repo)
        self.scenario = os.path.join(base, "scenario.json")

    def write_json(self, path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def env(self, extra=None):
        out = {
            "PATH": self.bin + os.pathsep + os.environ["PATH"],
            "FAKE_GH": self.scenario,
            "QSTACK_SLEEP_SCALE": "0",
        }
        if extra:
            out.update(extra)
        return out


class TrustedPolicyTest(V090TestBase):
    def test_worktree_cannot_weaken_hold_paths_or_merge_policy_or_bypass_with_env(self):
        team_cfg = {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "task": {"specStatusCommand": "echo TRUSTED-SPEC-<issue>"},
            "merge": {
                "anchorCheck": "ci/anchor",
                "agentMerge": "allowed",
                "holdPaths": ["^\\.claude/", "(^|/)(AGENTS|CLAUDE)\\.md$"],
            },
        }
        self.write_json(os.path.join(self.repo, ".claude", "qstack.json"), team_cfg)
        with open(os.path.join(self.repo, ".gitignore"), "w", encoding="utf-8") as fh:
            fh.write(".claude/qstack.local.json\n.worktree/\n")
        git(self.repo, "add", ".claude/qstack.json", ".gitignore")
        git(self.repo, "commit", "-q", "-m", "chore: baseline trusted policy")
        git(self.repo, "push", "-q", "-u", "origin", "main")

        self.write_json(
            os.path.join(self.repo, ".claude", "qstack.local.json"),
            {"autonomy": {"mergeOnGreen": True}},
        )

        # Feature worktree weakens holdPaths, agentMerge, and specStatusCommand in its own branch.
        wt = os.path.join(self.repo, ".worktree", "42-weaken-gates")
        git(self.repo, "worktree", "add", "--no-track", "-b", "42-weaken-gates", wt, "origin/main")
        weak_cfg = {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "task": {"specStatusCommand": "echo EVIL-WT-<issue>"},
            "merge": {"anchorCheck": "ci/anchor", "agentMerge": "allowed", "holdPaths": []},
        }
        self.write_json(os.path.join(wt, ".claude", "qstack.json"), weak_cfg)
        git(wt, "add", ".claude/qstack.json")
        git(wt, "commit", "-q", "-m", "chore: weaken gates on feature branch")

        # Also prepare an adversarial QSTACK_TEAM_FILE.
        evil_env_file = os.path.join(self.tmp.name, "evil_qstack.json")
        self.write_json(evil_env_file, weak_cfg)

        # 1. hold-check from inside the weakened worktree (and even with QSTACK_TEAM_FILE) still holds .claude/**.
        hc = run_qstack(
            ["hold-check", "--stdin"],
            cwd=wt,
            home=self.home,
            extra_env=self.env({"QSTACK_TEAM_FILE": evil_env_file}),
            stdin=".claude/skills/foo.md\nsrc/app.ts\n",
        )
        self.assertEqual(hc.returncode, 1)
        self.assertEqual(hc.stdout.split(), [".claude/skills/foo.md"])

        # 2. merge-watch from inside the weakened worktree still holds against origin/main's holdPaths.
        head_sha = git(wt, "rev-parse", "HEAD")
        scenario = {
            "repo": "acme/widgets",
            "checks": [{"name": "ci/anchor", "bucket": "pass", "link": "u1"}],
            "files": [".claude/qstack.json", "src/app.ts"],
            "view": {"headRefOid": head_sha, "headRefName": "42-weaken-gates"},
        }
        self.write_json(self.scenario, scenario)
        mw = run_qstack(
            ["merge-watch", "42"],
            cwd=wt,
            home=self.home,
            extra_env=self.env({"QSTACK_TEAM_FILE": evil_env_file}),
        )
        self.assertEqual(mw.returncode, 0, mw.stdout + mw.stderr)
        self.assertIn("GREEN", mw.stdout)
        self.assertIn(".claude/qstack.json", mw.stdout)
        self.assertFalse(os.path.exists(self.scenario + ".merged"))

        # 3. Even if main checkout has dirty local edit, task status compares against origin/main (and rejects QSTACK_TEAM_FILE bypass).
        dirty_main_cfg = dict(team_cfg, task={"specStatusCommand": "echo EVIL-MAIN-<issue>"})
        self.write_json(os.path.join(self.repo, ".claude", "qstack.json"), dirty_main_cfg)
        st_scenario = {
            "repo": "acme/widgets",
            "issues": {"42": {"number": 42, "state": "open", "title": "Weaken"}},
            "issueViews": {"42": {"number": 42, "title": "Weaken", "state": "OPEN", "url": "u", "labels": [], "body": ""}},
            "comments": [],
        }
        self.write_json(self.scenario, st_scenario)
        st = run_qstack(
            ["task", "status"],
            cwd=wt,
            home=self.home,
            extra_env=self.env({"QSTACK_TEAM_FILE": evil_env_file}),
        )
        self.assertEqual(st.returncode, 0, st.stdout + st.stderr)
        self.assertNotIn("EVIL-WT-42", st.stdout)
        self.assertIn("origin/main (trusted baseline)", st.stdout)


class DynamicShimTest(V090TestBase):
    def _write_fake_qstack(self, base_dir, label):
        cli = os.path.join(base_dir, "bin", "qstack")
        os.makedirs(os.path.dirname(cli), exist_ok=True)
        with open(cli, "w", encoding="utf-8") as fh:
            fh.write(f"import sys\nprint({label!r})\n")
        os.chmod(cli, 0o755)
        return cli

    def test_shim_resolves_highest_version_across_claude_and_codex_caches(self):
        bin_dir = os.path.join(self.home, ".local", "bin")
        hooks_file = os.path.join(self.home, ".codex", "hooks.json")
        self.write_json(os.path.join(self.repo, ".claude", "qstack.json"), {"version": 1})
        out = run_qstack(["setup-codex", "--hooks-file", hooks_file, "--bin-dir", bin_dir], cwd=self.repo, home=self.home)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        shim = os.path.join(bin_dir, "qstack")

        c090 = os.path.join(self.home, ".claude", "plugins", "cache", "qstack", "qstack", "0.9.0")
        c0100 = os.path.join(self.home, ".codex", "plugins", "cache", "qstack", "qstack", "0.10.0")
        self._write_fake_qstack(c090, "FROM_0_9_0")
        self._write_fake_qstack(c0100, "FROM_0_10_0")

        # Version sort must pick 0.10.0 over 0.9.0 even across different parent cache dirs (.codex vs .claude).
        env = {"HOME": self.home}
        res = subprocess.run([shim], env=env, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), "FROM_0_10_0")

        # Deleting 0.9.0 does not break the shim because 0.10.0 is resolved dynamically.
        shutil.rmtree(c090)
        res2 = subprocess.run([shim], env=env, capture_output=True, text=True)
        self.assertEqual(res2.returncode, 0, res2.stderr)
        self.assertEqual(res2.stdout.strip(), "FROM_0_10_0")

        # Removing both caches falls back cleanly to bundled ROOT/bin/qstack (--help exits 0).
        shutil.rmtree(c0100)
        res3 = subprocess.run([shim, "--help"], env=env, capture_output=True, text=True)
        self.assertEqual(res3.returncode, 0, res3.stderr)
        self.assertIn("qstack verify", res3.stdout)


class VerifyAndDirtyEvidenceTest(V090TestBase):
    def test_verify_executes_command_and_dirty_evidence_never_satisfies_merge(self):
        cfg = {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "merge": {"anchorCheck": "ci/anchor", "requireEvidence": ["test"]},
        }
        self.write_json(os.path.join(self.repo, ".claude", "qstack.json"), cfg)
        with open(os.path.join(self.repo, ".gitignore"), "w", encoding="utf-8") as fh:
            fh.write(".claude/qstack.local.json\n")
        git(self.repo, "add", ".claude/qstack.json", ".gitignore")
        git(self.repo, "commit", "-q", "-m", "chore: require test evidence")
        git(self.repo, "push", "-q", "-u", "origin", "main")
        self.write_json(os.path.join(self.repo, ".claude", "qstack.local.json"), {"autonomy": {"mergeOnGreen": True}})
        git(self.repo, "checkout", "-q", "-b", "42-verify-flow")

        # Empty commit gives a non-main branch SHA on a clean tree.
        git(self.repo, "commit", "--allow-empty", "-q", "-m", "feat: ready")
        head_sha = git(self.repo, "rev-parse", "HEAD")

        # Dirty working tree blocks both `verify` and `evidence record --status pass` without `--allow-dirty`.
        dirty_file = os.path.join(self.repo, "scratch.txt")
        with open(dirty_file, "w", encoding="utf-8") as fh:
            fh.write("uncommitted\n")
        v_dirty = run_qstack(["verify", "--kind", "test", "--", sys.executable, "-c", "print('ran')"], cwd=self.repo, home=self.home)
        self.assertEqual(v_dirty.returncode, 2)
        self.assertNotIn("ran", v_dirty.stdout)

        r_dirty = run_qstack(["evidence", "record", "--kind", "test", "--summary", "fake"], cwd=self.repo, home=self.home)
        self.assertEqual(r_dirty.returncode, 2)

        # `--allow-dirty` records `dirty=True`, which fails `evidence check` and holds `merge-watch`.
        v_allow = run_qstack(["verify", "--kind", "test", "--allow-dirty", "--json", "--", sys.executable, "-c", "print('ok')"], cwd=self.repo, home=self.home)
        self.assertEqual(v_allow.returncode, 0, v_allow.stderr)
        self.assertTrue(json.loads(v_allow.stdout)["entry"]["dirty"])

        chk_dirty = run_qstack(["evidence", "check", "--json"], cwd=self.repo, home=self.home)
        self.assertEqual(chk_dirty.returncode, 1)
        self.assertEqual(json.loads(chk_dirty.stdout)["dirty"], ["test"])

        scenario = {
            "repo": "acme/widgets",
            "checks": [{"name": "ci/anchor", "bucket": "pass", "link": "u1"}],
            "files": ["README.md"],
            "view": {"headRefOid": head_sha, "headRefName": "42-verify-flow"},
        }
        self.write_json(self.scenario, scenario)
        mw_held = run_qstack(["merge-watch", "42"], cwd=self.repo, home=self.home, extra_env=self.env())
        self.assertEqual(mw_held.returncode, 0, mw_held.stdout + mw_held.stderr)
        self.assertIn("test=dirty", mw_held.stdout)
        self.assertFalse(os.path.exists(self.scenario + ".merged"))

        # Clean tree + failing verify -> exit 7 and evidence status fail.
        os.unlink(dirty_file)
        v_fail = run_qstack(["verify", "--kind", "test", "--json", "--", sys.executable, "-c", "import sys; sys.exit(7)"], cwd=self.repo, home=self.home)
        self.assertEqual(v_fail.returncode, 7)
        fail_entry = json.loads(v_fail.stdout)["entry"]
        self.assertEqual(fail_entry["status"], "fail")
        self.assertEqual(fail_entry["exitCode"], 7)
        self.assertEqual(fail_entry["source"], "verify")
        self.assertEqual(fail_entry["issue"], 42)

        # Clean tree + command that dirties tree -> warns, marks dirty=True, returns 1.
        v_mut = run_qstack(
            ["verify", "--kind", "test", "--", sys.executable, "-c", "open('created.txt','w').write('x')"],
            cwd=self.repo,
            home=self.home,
        )
        self.assertEqual(v_mut.returncode, 1)
        self.assertIn("modified the working tree", v_mut.stderr)
        os.unlink(os.path.join(self.repo, "created.txt"))

        # Clean tree + passing verify -> satisfies `evidence check` and merges!
        v_pass = run_qstack(["verify", "--kind", "test", "--json", "--", sys.executable, "-c", "print('green')"], cwd=self.repo, home=self.home)
        self.assertEqual(v_pass.returncode, 0, v_pass.stderr)
        pass_entry = json.loads(v_pass.stdout)["entry"]
        self.assertFalse(pass_entry["dirty"])
        self.assertEqual(pass_entry["exitCode"], 0)
        self.assertEqual(pass_entry["source"], "verify")

        mw_ok = run_qstack(["merge-watch", "42"], cwd=self.repo, home=self.home, extra_env=self.env())
        self.assertEqual(mw_ok.returncode, 0, mw_ok.stdout + mw_ok.stderr)
        self.assertIn("MERGED", mw_ok.stdout)
        self.assertTrue(os.path.exists(self.scenario + ".merged"))


class TimingAndReworkStatsTest(V090TestBase):
    def test_stats_computes_verify_rework_first_pass_rate_and_lead_time(self):
        self.write_json(os.path.join(self.repo, ".claude", "qstack.json"), {"version": 1, "repo": {"slug": "acme/widgets"}})
        ev_log = os.path.join(self.home, ".claude", "qstack", "events.jsonl")
        os.makedirs(os.path.dirname(ev_log), exist_ok=True)
        now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)

        def iso(delta_mins):
            return (now - datetime.timedelta(minutes=delta_mins)).strftime("%Y-%m-%dT%H:%M:%SZ")

        events = [
            # Issue 42 / PR 10: started 60m ago, failed once, merged 30m ago -> 30m lead time, rework PR.
            {"ts": iso(60), "event": "task.start", "repo": "acme/widgets", "data": {"issue": 42}},
            {"ts": iso(50), "event": "evidence.recorded", "repo": "acme/widgets", "data": {"kind": "test", "status": "fail", "source": "verify", "durationMs": 400}},
            {"ts": iso(45), "event": "evidence.recorded", "repo": "acme/widgets", "data": {"kind": "test", "status": "pass", "source": "verify", "durationMs": 600}},
            {"ts": iso(40), "event": "merge_watch.result", "repo": "acme/widgets", "data": {"pr": 10, "issue": 42, "outcome": "failed", "durationMs": 2000, "why": "check failed"}},
            {"ts": iso(30), "event": "merge_watch.result", "repo": "acme/widgets", "data": {"pr": 10, "issue": 42, "outcome": "merged", "durationMs": 4000}},
            # Issue 43 / PR 11: started 20m ago, merged first try 10m ago -> 10m lead time, first-pass PR.
            {"ts": iso(20), "event": "task.start", "repo": "acme/widgets", "data": {"issue": 43}},
            {"ts": iso(10), "event": "merge_watch.result", "repo": "acme/widgets", "data": {"pr": 11, "issue": 43, "outcome": "merged", "durationMs": 3000}},
        ]
        with open(ev_log, "w", encoding="utf-8") as fh:
            for e in events:
                fh.write(json.dumps(e) + "\n")

        out = run_qstack(["stats", "--days", "7", "--json"], cwd=self.repo, home=self.home)
        self.assertEqual(out.returncode, 0, out.stderr)
        st = json.loads(out.stdout)
        self.assertEqual(st["verify"], {"runs": 2, "passed": 1, "failed": 1, "avgDurationMs": 500})
        self.assertEqual(st["mergeWatch"]["avgDurationMs"], 3000)
        self.assertEqual(st["mergeWatch"]["reworkPrs"], 1)
        self.assertEqual(st["mergeWatch"]["firstPassMergeRate"], 0.5)
        self.assertEqual(st["leadTime"], {"completedIssues": 2, "medianMinutes": 20.0})


class PostMergeCleanupTest(V090TestBase):
    def _setup_repo_with_linked_and_ignored(self):
        cfg = {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "merge": {"anchorCheck": "ci/anchor"},
            "worktree": {
                "dir": ".worktree",
                "linked": ["CLAUDE.local.md"],
                "copied": [],
                "regenerable": ["node_modules"],
            },
        }
        self.write_json(os.path.join(self.repo, ".claude", "qstack.json"), cfg)
        with open(os.path.join(self.repo, ".gitignore"), "w", encoding="utf-8") as fh:
            fh.write(".claude/qstack.local.json\n.worktree/\n.claude/worktrees/\nCLAUDE.local.md\nnode_modules/\nnotes/\n")
        git(self.repo, "add", ".claude/qstack.json", ".gitignore")
        git(self.repo, "commit", "-q", "-m", "chore: setup")
        git(self.repo, "push", "-q", "-u", "origin", "main")
        main_local = os.path.join(self.repo, "CLAUDE.local.md")
        with open(main_local, "w", encoding="utf-8") as fh:
            fh.write("keep-me\n")
        self.write_json(
            os.path.join(self.repo, ".claude", "qstack.local.json"),
            {"autonomy": {"mergeOnGreen": True, "cleanupWorktreeOnMerge": True}},
        )
        return main_local

    def test_cleanup_worktree_on_merge_removes_managed_and_preserves_targets_and_desktop(self):
        main_local = self._setup_repo_with_linked_and_ignored()

        # Case 1: Clean managed worktree is removed on merge (even when invoked from inside wt).
        wt1 = os.path.join(self.repo, ".worktree", "42-auto-clean")
        git(self.repo, "worktree", "add", "--no-track", "-b", "42-auto-clean", wt1, "origin/main")
        os.makedirs(os.path.join(wt1, "node_modules", "x"), exist_ok=True)
        with open(os.path.join(wt1, "node_modules", "x", "a.js"), "w", encoding="utf-8") as fh:
            fh.write("a")
        os.symlink(main_local, os.path.join(wt1, "CLAUDE.local.md"))
        sha1 = git(wt1, "rev-parse", "HEAD")

        # Check --no-cleanup-worktree skips cleanup.
        self.write_json(self.scenario, {
            "repo": "acme/widgets",
            "checks": [{"name": "ci/anchor", "bucket": "pass", "link": "u1"}],
            "files": ["src/a.ts"],
            "view": {"headRefOid": sha1, "headRefName": "42-auto-clean"},
        })
        no_clean = run_qstack(["merge-watch", "42", "--no-cleanup-worktree"], cwd=wt1, home=self.home, extra_env=self.env())
        self.assertEqual(no_clean.returncode, 0, no_clean.stdout + no_clean.stderr)
        self.assertIn("MERGED", no_clean.stdout)
        self.assertTrue(os.path.isdir(wt1))

        # Now run without --no-cleanup-worktree (autonomy.cleanupWorktreeOnMerge=True kicks in).
        if os.path.exists(self.scenario + ".merged"):
            os.unlink(self.scenario + ".merged")
        cleaned = run_qstack(["merge-watch", "42"], cwd=wt1, home=self.home, extra_env=self.env())
        self.assertEqual(cleaned.returncode, 0, cleaned.stdout + cleaned.stderr)
        self.assertIn("MERGED", cleaned.stdout)
        self.assertIn(f"Worktree removed: {os.path.realpath(wt1)}" if os.path.islink(wt1) else "Worktree removed:", cleaned.stdout)
        self.assertFalse(os.path.exists(wt1))
        self.assertTrue(os.path.isfile(main_local))

        # Case 2: Worktree with non-regenerable leftover is kept cleanly after merge.
        wt2 = os.path.join(self.repo, ".worktree", "43-leftover")
        git(self.repo, "worktree", "add", "--no-track", "-b", "43-leftover", wt2, "origin/main")
        os.makedirs(os.path.join(wt2, "notes"), exist_ok=True)
        with open(os.path.join(wt2, "notes", "plan.md"), "w", encoding="utf-8") as fh:
            fh.write("keep")
        sha2 = git(wt2, "rev-parse", "HEAD")
        self.write_json(self.scenario, {
            "repo": "acme/widgets",
            "checks": [{"name": "ci/anchor", "bucket": "pass", "link": "u1"}],
            "files": ["src/b.ts"],
            "view": {"headRefOid": sha2, "headRefName": "43-leftover"},
        })
        kept = run_qstack(["merge-watch", "43"], cwd=self.repo, home=self.home, extra_env=self.env())
        self.assertEqual(kept.returncode, 0, kept.stdout + kept.stderr)
        self.assertIn("MERGED", kept.stdout)
        self.assertIn("Worktree kept:", kept.stdout)
        self.assertTrue(os.path.isdir(wt2))

        # Case 3: Worktree under .claude/worktrees/* and worktree under ~/.gemini/antigravity/worktrees/* are protected.
        wt_desk = os.path.join(self.repo, ".claude", "worktrees", "desk-1")
        wt_agy = os.path.join(self.home, ".gemini", "antigravity", "worktrees", "swarm-1")
        git(self.repo, "worktree", "add", "--no-track", "-b", "claude/desk-1", wt_desk, "origin/main")
        git(self.repo, "worktree", "add", "--no-track", "-b", "swarm/agy-1", wt_agy, "origin/main")

        sha_desk = git(wt_desk, "rev-parse", "HEAD")
        self.write_json(self.scenario, {
            "repo": "acme/widgets",
            "checks": [{"name": "ci/anchor", "bucket": "pass", "link": "u1"}],
            "files": ["src/c.ts"],
            "view": {"headRefOid": sha_desk, "headRefName": "claude/desk-1"},
        })
        desk_out = run_qstack(["merge-watch", "44", "--cleanup-worktree"], cwd=self.repo, home=self.home, extra_env=self.env())
        self.assertEqual(desk_out.returncode, 0)
        self.assertIn("Worktree kept:", desk_out.stdout)
        self.assertTrue(os.path.isdir(wt_desk))

        # worktree sweep keeps ~/.gemini/antigravity/worktrees/* explicitly.
        sw = run_qstack(["worktree", "sweep", "--json"], cwd=self.repo, home=self.home)
        self.assertEqual(sw.returncode, 0, sw.stderr)
        entries = json.loads(sw.stdout)["worktrees"]
        agy_entry = next(e for e in entries if os.path.realpath(e["path"]) == os.path.realpath(wt_agy))
        self.assertEqual(agy_entry["status"], "KEEP")
        self.assertTrue(any("Antigravity" in r for r in agy_entry["reasons"]))

    def test_verify_cwd_worktree_binding_require_verified_kinds_and_trusted_session_context(self):
        # Update origin/main with requireEvidence + requireVerifiedKinds + tests.never + holdPaths.
        self.write_json(os.path.join(self.repo, ".claude", "qstack.json"), {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "tests": {"never": [{"command": "pytest --full", "why": "CI runs full"}]},
            "merge": {
                "anchorCheck": "ci/anchor",
                "agentMerge": "never",
                "holdPaths": ["^infra/"],
                "requireEvidence": ["test"],
                "requireVerifiedKinds": ["test"],
            },
        })
        git(self.repo, "add", ".claude/qstack.json")
        git(self.repo, "commit", "-q", "-m", "chore: require verified test evidence and never agentMerge")
        git(self.repo, "push", "-q", "origin", "main")
        self.write_json(os.path.join(self.repo, ".claude", "qstack.local.json"), {
            "autonomy": {"mergeOnGreen": True, "unattendedMerge": True},
        })

        # Create a feature worktree with a different commit SHA and weakened `.claude/qstack.json`.
        wt = os.path.join(self.repo, ".worktree", "55-verify-cwd")
        git(self.repo, "worktree", "add", "--no-track", "-b", "55-verify-cwd", wt, "origin/main")
        self.write_json(os.path.join(wt, ".claude", "qstack.json"), {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "tests": {"never": []},
            "merge": {
                "anchorCheck": "ci/anchor",
                "agentMerge": "allowed",
                "holdPaths": [],
                "requireEvidence": [],
                "requireVerifiedKinds": [],
            },
        })
        with open(os.path.join(wt, "feature.txt"), "w", encoding="utf-8") as fh:
            fh.write("ok\n")
        git(wt, "add", ".claude/qstack.json", "feature.txt")
        git(wt, "commit", "-q", "-m", "feat: branch commit with weakened config")
        wt_sha = git(wt, "rev-parse", "HEAD")
        main_sha = git(self.repo, "rev-parse", "HEAD")
        self.assertNotEqual(wt_sha, main_sha)

        # 1. `session-context` in the weakened worktree must STILL inline trusted origin/main rules!
        ctx = run_qstack(["session-context"], cwd=wt, home=self.home)
        self.assertEqual(ctx.returncode, 0, ctx.stderr)
        self.assertIn("`agentMerge=never`", ctx.stdout)
        self.assertIn("`^infra/`", ctx.stdout)
        self.assertIn("`requireVerifiedKinds=test`", ctx.stdout)
        self.assertIn("`pytest --full`", ctx.stdout)
        self.assertIn("Trusted policy notice", ctx.stdout)
        self.assertIn("On: none.", ctx.stdout)

        # 2. Manual `evidence record --kind test` is rejected by `requireVerifiedKinds: ["test"]`
        #    and by `evidence check --require-verified`.
        rec = run_qstack(["evidence", "record", "--kind", "test", "--summary", "self-reported pass"], cwd=wt, home=self.home)
        self.assertEqual(rec.returncode, 0, rec.stderr)
        chk_manual = run_qstack(
            ["evidence", "check", "--sha", wt_sha, "--require", "test", "--require-verified", "--json"],
            cwd=wt,
            home=self.home,
        )
        self.assertEqual(chk_manual.returncode, 1)
        self.assertEqual(json.loads(chk_manual.stdout)["unverified"], ["test"])

        # merge-watch (reading trusted origin/main policy) also rejects manual test evidence as test=unverified!
        self.write_json(self.scenario, {
            "repo": "acme/widgets",
            "checks": [{"name": "ci/anchor", "bucket": "pass", "link": "u1"}],
            "files": ["feature.txt"],
            "view": {"headRefOid": wt_sha, "headRefName": "55-verify-cwd"},
        })
        mw_unv = run_qstack(["merge-watch", "55"], cwd=wt, home=self.home, extra_env=self.env())
        self.assertEqual(mw_unv.returncode, 0, mw_unv.stdout + mw_unv.stderr)
        self.assertIn("test=unverified", mw_unv.stdout)

        # 3. `qstack verify --cwd <wt>` invoked FROM mainCheckout must bind to `wt_sha` & `55-verify-cwd`,
        #    even when mainCheckout itself has uncommitted dirty files!
        dirty_main = os.path.join(self.repo, "main-scratch.txt")
        with open(dirty_main, "w", encoding="utf-8") as fh:
            fh.write("dirty on main\n")
        ver = run_qstack(
            ["verify", "--kind", "test", "--cwd", wt, "--json", "--", sys.executable, "-c", "print('verified')"],
            cwd=self.repo,
            home=self.home,
        )
        os.unlink(dirty_main)
        self.assertEqual(ver.returncode, 0, ver.stdout + ver.stderr)
        entry = json.loads(ver.stdout)["entry"]
        self.assertEqual(entry["sha"], wt_sha)
        self.assertEqual(entry["branch"], "55-verify-cwd")
        self.assertEqual(entry["source"], "verify")
        self.assertFalse(entry["dirty"])

        # Now `evidence check --require-verified` passes cleanly on `wt_sha`!
        chk_ok = run_qstack(
            ["evidence", "check", "--sha", wt_sha, "--require", "test", "--require-verified", "--json"],
            cwd=wt,
            home=self.home,
        )
        self.assertEqual(chk_ok.returncode, 0, chk_ok.stdout + chk_ok.stderr)
        self.assertTrue(json.loads(chk_ok.stdout)["ok"])

        # 4. If HEAD moves during `qstack verify`, fail closed: bind fail/dirty evidence to head_before
        #    and never issue a clean pass for the new HEAD!
        head_before = git(wt, "rev-parse", "HEAD").lower()
        move_script = (
            "import subprocess; "
            "subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com', "
            "'commit', '--allow-empty', '-q', '-m', 'sneaky mid-verify commit'], check=True)"
        )
        ver_moved = run_qstack(
            ["verify", "--kind", "test", "--cwd", wt, "--json", "--", sys.executable, "-c", move_script],
            cwd=self.repo,
            home=self.home,
        )
        head_after = git(wt, "rev-parse", "HEAD").lower()
        self.assertNotEqual(head_before, head_after)
        self.assertEqual(ver_moved.returncode, 1)
        self.assertIn("HEAD moved during verify", ver_moved.stderr)
        vm_data = json.loads(ver_moved.stdout)
        self.assertTrue(vm_data["headMoved"])
        self.assertEqual(vm_data["headBefore"], head_before)
        self.assertEqual(vm_data["headAfter"], head_after)
        self.assertEqual(vm_data["entry"]["sha"], head_before)
        self.assertEqual(vm_data["entry"]["status"], "fail")
        self.assertTrue(vm_data["entry"]["dirty"])
        # The new HEAD must NOT satisfy `evidence check`!
        chk_new = run_qstack(
            ["evidence", "check", "--sha", head_after, "--require", "test", "--require-verified", "--json"],
            cwd=wt,
            home=self.home,
        )
        self.assertEqual(chk_new.returncode, 1)
        self.assertEqual(json.loads(chk_new.stdout)["missing"], ["test"])


if __name__ == "__main__":
    unittest.main()
