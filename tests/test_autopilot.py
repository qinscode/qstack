"""Tests for qstack:autopilot, qstack trail, patch-id evidence carry-over, and merge-watch --unattended."""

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
GREEN = [
    {"name": "ci/anchor", "bucket": "pass", "link": "u1"},
    {"name": "build", "bucket": "pass", "link": "u2"},
]
RECORD_WITH_STATEMENT = {
    "heading": "## High-risk self-approval",
    "ciLinePrefix": "- **CI result:**",
    "statementLinePrefix": "- **Author's statement:**",
}


def run(args, cwd, home, stdin=None, extra_env=None):
    env = dict(os.environ, HOME=home)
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


def git_run(repo, *args):
    return subprocess.run(
        [
            "git",
            "-c", "user.name=Test",
            "-c", "user.email=test@example.com",
            "-c", "commit.gpgsign=false",
            *args,
        ],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


class AutopilotTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home")
        self.repo = os.path.join(self.tmp.name, "repo")
        self.bin = os.path.join(self.tmp.name, "bin")
        for d in (os.path.join(self.home, ".claude"), os.path.join(self.repo, ".claude"), self.bin):
            os.makedirs(d, exist_ok=True)
        gh = os.path.join(self.bin, "gh")
        shutil.copy(os.path.join(ROOT, "tests", "fake_gh.py"), gh)
        os.chmod(gh, 0o755)
        self.scenario = os.path.join(self.tmp.name, "scenario.json")

        git_run(self.repo, "init", "-q", "-b", "main")
        git_run(self.repo, "config", "user.name", "Test")
        git_run(self.repo, "config", "user.email", "test@example.com")
        git_run(self.repo, "config", "commit.gpgsign", "false")
        git_run(self.repo, "remote", "add", "origin", "git@github.com:acme/widgets.git")
        self.write_json(".claude/qstack.json", {"version": 1, "repo": {"slug": "acme/widgets", "defaultBranch": "main"}})
        self.write_text("app.py", "def value():\n    return 1\n")
        git_run(self.repo, "add", ".claude/qstack.json", "app.py")
        git_run(self.repo, "commit", "-q", "-m", "chore: initial commit")

    def write_json(self, rel, data, base=None):
        path = os.path.join(base or self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        return path

    def write_text(self, rel, text, base=None):
        path = os.path.join(base or self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def test_patch_id_carries_clean_review_across_rebase_and_rejects_dirty_tests_or_changed_diff(self):
        git_run(self.repo, "checkout", "-q", "-b", "feat/alpha")
        self.write_text("app.py", "def value():\n    return 2\n")
        git_run(self.repo, "add", "app.py")
        git_run(self.repo, "commit", "-q", "-m", "feat: return 2")
        h1 = git_run(self.repo, "rev-parse", "HEAD").stdout.strip()

        rec_rev = run(["evidence", "record", "--kind", "review", "--backend", "codex", "--summary", "clean", "--json"], self.repo, self.home)
        self.assertEqual(rec_rev.returncode, 0, rec_rev.stderr)
        rec_rev_data = json.loads(rec_rev.stdout)["entry"]
        self.assertIsNotNone(rec_rev_data["patchId"])
        self.assertEqual(rec_rev_data["sha"], h1)
        self.assertFalse(rec_rev_data["dirty"])

        ver_test = run(["verify", "--kind", "test", "--", sys.executable, "-c", "print('ok')"], self.repo, self.home)
        self.assertEqual(ver_test.returncode, 0, ver_test.stderr)

        # Advance main with an unrelated file and cleanly rebase feat/alpha.
        git_run(self.repo, "checkout", "-q", "main")
        self.write_text("unrelated.txt", "hello\n")
        git_run(self.repo, "add", "unrelated.txt")
        git_run(self.repo, "commit", "-q", "-m", "docs: add unrelated")
        git_run(self.repo, "checkout", "-q", "feat/alpha")
        git_run(self.repo, "rebase", "-q", "main")
        h2 = git_run(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.assertNotEqual(h1, h2)

        # Clean review carries over via stable patch-id; test NEVER carries over.
        chk_rev = run(["evidence", "check", "--require", "review", "--json"], self.repo, self.home)
        self.assertEqual(chk_rev.returncode, 0, chk_rev.stdout + chk_rev.stderr)
        rev_res = json.loads(chk_rev.stdout)
        self.assertTrue(rev_res["ok"])
        self.assertEqual(rev_res["matchedBy"]["review"], f"patch-id:{h1[:12]}")

        chk_both = run(["evidence", "check", "--require", "review,test", "--json"], self.repo, self.home)
        self.assertEqual(chk_both.returncode, 1)
        both_res = json.loads(chk_both.stdout)
        self.assertEqual(both_res["missing"], ["test"])
        self.assertEqual(both_res["failed"], [])

        # --no-patch-id disables carry-over on demand.
        self.assertEqual(run(["evidence", "check", "--require", "review", "--no-patch-id"], self.repo, self.home).returncode, 1)

        # Team config merge.carryReviewOnPatchId: false disables carry-over.
        self.write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "merge": {"carryReviewOnPatchId": False},
        })
        self.assertEqual(run(["evidence", "check", "--require", "review"], self.repo, self.home).returncode, 1)

        # Restore clean config, then verify explicit exact-SHA fail overrides older carried pass.
        git_run(self.repo, "checkout", "--", ".claude/qstack.json")
        self.assertEqual(run(["evidence", "record", "--kind", "review", "--status", "fail", "--summary", "issue on rebased head"], self.repo, self.home).returncode, 0)
        chk_exact_fail = run(["evidence", "check", "--require", "review", "--json"], self.repo, self.home)
        self.assertEqual(chk_exact_fail.returncode, 1)
        self.assertEqual(json.loads(chk_exact_fail.stdout)["failed"], ["review"])

        # Dirty review record (--allow-dirty) must NOT satisfy check after rebase.
        self.write_text("app.py", "def value():\n    return 3\n")
        git_run(self.repo, "add", "app.py")
        git_run(self.repo, "commit", "-q", "-m", "feat: return 3")
        self.write_text("scratch.tmp", "dirty\n")
        self.assertEqual(
            run(["evidence", "record", "--kind", "review", "--allow-dirty", "--summary", "dirty review"], self.repo, self.home).returncode,
            0,
        )
        os.unlink(os.path.join(self.repo, "scratch.tmp"))
        git_run(self.repo, "checkout", "-q", "main")
        self.write_text("unrelated2.txt", "world\n")
        git_run(self.repo, "add", "unrelated2.txt")
        git_run(self.repo, "commit", "-q", "-m", "docs: add unrelated 2")
        git_run(self.repo, "checkout", "-q", "feat/alpha")
        git_run(self.repo, "rebase", "-q", "main")
        chk_dirty = run(["evidence", "check", "--require", "review", "--json"], self.repo, self.home)
        self.assertEqual(chk_dirty.returncode, 1)
        self.assertEqual(json.loads(chk_dirty.stdout)["dirty"], ["review"])

        # Modifying branch code changes patch-id and invalidates review carry-over completely.
        self.write_text("app.py", "def value():\n    return 4\n")
        git_run(self.repo, "add", "app.py")
        git_run(self.repo, "commit", "-q", "-m", "feat: return 4")
        chk_changed = run(["evidence", "check", "--require", "review", "--json"], self.repo, self.home)
        self.assertEqual(chk_changed.returncode, 1)
        self.assertEqual(json.loads(chk_changed.stdout)["missing"], ["review"])

    def test_trail_log_sanitization_formula_guard_and_audit_check(self):
        head = git_run(self.repo, "rev-parse", "HEAD").stdout.strip()
        trail_file = os.path.join(self.tmp.name, "decisions.tsv")

        r1 = run([
            "trail", "log",
            "--file", trail_file,
            "--phase", "iter-1",
            "--decision", "=CMD('bad')\twith\nnewline",
            "--why", "+reason with tabs\tand lines\n",
            "--evidence", f"commit {head[:12]}",
            "--result", "tests green",
            "--json",
        ], self.repo, self.home)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        row = json.loads(r1.stdout)["row"]
        self.assertTrue(row["decision"].startswith("'="))
        self.assertNotIn("\t", row["decision"])
        self.assertNotIn("\n", row["decision"])
        self.assertTrue(row["why"].startswith("'+"))

        aud_ok = run(["trail", "audit-check", "--file", trail_file, "--json"], self.repo, self.home)
        self.assertEqual(aud_ok.returncode, 0, aud_ok.stdout + aud_ok.stderr)
        self.assertTrue(json.loads(aud_ok.stdout)["ok"])

        self.assertEqual(run([
            "trail", "log",
            "--file", trail_file,
            "--phase", "iter-2",
            "--decision", "tried speculative fix",
            "--why", "testing hypothesis",
            "--evidence", "commit deadbeef1234",
            "--result", "INCONCLUSIVE",
        ], self.repo, self.home).returncode, 0)
        aud_bad = run(["trail", "audit-check", "--file", trail_file, "--json"], self.repo, self.home)
        self.assertEqual(aud_bad.returncode, 1)
        bad_data = json.loads(aud_bad.stdout)
        self.assertFalse(bad_data["ok"])
        self.assertEqual(len(bad_data["brokenCommitRefs"]), 1)
        self.assertEqual(len(bad_data["inconclusiveRows"]), 1)

        shown = run(["trail", "show", "--file", trail_file, "--tail", "1", "--json"], self.repo, self.home)
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertEqual(len(json.loads(shown.stdout)["rows"]), 1)

    def test_autopilot_lifecycle_stagnation_pause_resume_finish_and_stats(self):
        git_run(self.repo, "checkout", "-q", "-b", "42-autopilot-feature")
        started = run([
            "autopilot", "start",
            "--goal", "Implement widget export",
            "--predicate", "targeted tests green and peer review clean",
            "--max-iterations", "5",
            "--max-stagnant", "2",
            "--budget-minutes", "60",
            "--json",
        ], self.repo, self.home)
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        sdata = json.loads(started.stdout)
        run_id = sdata["run"]["id"]
        self.assertEqual(sdata["run"]["issue"], 42)
        self.assertEqual(sdata["mergePolicy"], "merge-ready-only")
        self.assertTrue(sdata["run"]["trailPath"].endswith(os.path.join(".work", "42", "decisions.tsv")))

        dup = run(["autopilot", "start", "--goal", "Other", "--predicate", "ok"], self.repo, self.home)
        self.assertEqual(dup.returncode, 1)
        self.assertIn("already running", dup.stderr)

        self.write_text("app.py", "def value():\n    return 42\n")
        git_run(self.repo, "add", "app.py")
        git_run(self.repo, "commit", "-q", "-m", "feat: return 42")
        c1 = git_run(self.repo, "rev-parse", "HEAD").stdout.strip()
        t1 = run([
            "autopilot", "tick",
            "--summary", "implement value=42",
            "--outcome", "advanced",
            "--evidence", f"commit {c1[:12]}",
            "--json",
        ], self.repo, self.home)
        self.assertEqual(t1.returncode, 0, t1.stdout + t1.stderr)
        t1_data = json.loads(t1.stdout)
        self.assertEqual(t1_data["action"], "continue")
        self.assertTrue(t1_data["treeChanged"])
        self.assertEqual(t1_data["counters"]["stagnantStreak"], 0)

        t2 = run([
            "autopilot", "tick",
            "--summary", "no-op attempt",
            "--outcome", "advanced",
            "--evidence", f"commit {c1[:12]}",
            "--json",
        ], self.repo, self.home)
        self.assertEqual(t2.returncode, 0, t2.stdout + t2.stderr)
        self.assertFalse(json.loads(t2.stdout)["treeChanged"])
        self.assertEqual(json.loads(t2.stdout)["counters"]["stagnantStreak"], 1)

        t3 = run([
            "autopilot", "tick",
            "--summary", "reverted bad hypothesis",
            "--outcome", "reverted",
            "--evidence", "git checkout -- app.py",
            "--json",
        ], self.repo, self.home)
        self.assertEqual(t3.returncode, 1)
        t3_data = json.loads(t3.stdout)
        self.assertEqual(t3_data["action"], "stop_stagnant")
        self.assertEqual(t3_data["status"], "parked")

        resumed = run([
            "autopilot", "resume",
            "--agent-id", "session-2",
            "--extra-iterations", "3",
            "--json",
        ], self.repo, self.home)
        self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr)
        rdata = json.loads(resumed.stdout)
        self.assertEqual(rdata["run"]["status"], "running")
        self.assertEqual(rdata["run"]["counters"]["stagnantStreak"], 0)
        self.assertEqual(rdata["run"]["limits"]["maxIterations"], 8)

        self.write_text("app.py", "def value():\n    return 99\n")
        paused = run([
            "autopilot", "pause",
            "--reason", "context compaction boundary",
            "--next-step", "verify edge cases and open PR",
            "--wip-commit",
            "--json",
        ], self.repo, self.home)
        self.assertEqual(paused.returncode, 0, paused.stdout + paused.stderr)
        pdata = json.loads(paused.stdout)
        self.assertEqual(pdata["status"], "paused")
        self.assertIsNotNone(pdata["wipCommit"])
        self.assertTrue(pdata["treeClean"])
        self.assertTrue(os.path.isfile(pdata["resumeNotePath"]))
        with open(pdata["resumeNotePath"], encoding="utf-8") as fh:
            note_body = fh.read()
        self.assertIn("Implement widget export", note_body)
        self.assertIn("verify edge cases and open PR", note_body)

        self.assertEqual(run(["autopilot", "resume", "--agent-id", "session-3"], self.repo, self.home).returncode, 0)
        c2 = git_run(self.repo, "rev-parse", "HEAD").stdout.strip()
        tv = run([
            "autopilot", "tick",
            "--summary", "all targeted tests and review pass",
            "--outcome", "verified",
            "--evidence", f"commit {c2[:12]}",
            "--predicate-met",
            "--json",
        ], self.repo, self.home)
        self.assertEqual(tv.returncode, 0, tv.stdout + tv.stderr)
        self.assertEqual(json.loads(tv.stdout)["action"], "ready_to_finish")

        fin = run([
            "autopilot", "finish",
            "--outcome", "completed",
            "--summary", "PR #99 merge-ready with tests and review",
            "--evidence", f"commit {c2[:12]}",
            "--audited-by", "codex",
            "--strict-trail",
            "--json",
        ], self.repo, self.home)
        self.assertEqual(fin.returncode, 0, fin.stdout + fin.stderr)
        fdata = json.loads(fin.stdout)
        self.assertEqual(fdata["run"]["status"], "completed")
        self.assertEqual(fdata["run"]["trailAuditedBy"], "codex")
        self.assertTrue(fdata["trailAudit"]["ok"])

        st = json.loads(run(["stats", "--days", "7", "--json"], self.repo, self.home).stdout)
        self.assertEqual(st["autopilot"]["started"], 1)
        self.assertEqual(st["autopilot"]["completed"], 1)
        self.assertEqual(st["autopilot"]["paused"], 1)
        self.assertEqual(st["autopilot"]["ticks"], 4)
        self.assertEqual(st["autopilot"]["breakers"], 1)
        self.assertEqual(run(["autopilot", "status", "--run", run_id], self.repo, self.home).returncode, 0)

    def test_autopilot_iteration_and_wall_clock_breakers(self):
        s = json.loads(run([
            "autopilot", "start",
            "--goal", "Bounded run",
            "--predicate", "done",
            "--max-iterations", "2",
            "--max-stagnant", "5",
            "--json",
        ], self.repo, self.home).stdout)
        run_id = s["run"]["id"]
        self.write_text("app.py", "x = 1\n")
        self.assertEqual(run(["autopilot", "tick", "--summary", "step 1", "--outcome", "advanced", "--evidence", "step1"], self.repo, self.home).returncode, 0)
        self.write_text("app.py", "x = 2\n")
        t2 = run(["autopilot", "tick", "--summary", "step 2", "--outcome", "advanced", "--evidence", "step2", "--json"], self.repo, self.home)
        self.assertEqual(t2.returncode, 1)
        self.assertEqual(json.loads(t2.stdout)["action"], "stop_iterations")

        self.assertEqual(run(["autopilot", "resume", "--run", run_id, "--extra-iterations", "5"], self.repo, self.home).returncode, 0)
        run_file = os.path.join(self.repo, ".git", "qstack", "autopilot", "runs", f"{run_id}.json")
        with open(run_file, encoding="utf-8") as fh:
            manifest = json.load(fh)
        old_ts = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=200)).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
        manifest["startedAt"] = old_ts
        with open(run_file, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh)
        self.write_text("app.py", "x = 3\n")
        tb = run(["autopilot", "tick", "--run", run_id, "--summary", "step 3", "--outcome", "advanced", "--evidence", "step3", "--json"], self.repo, self.home)
        self.assertEqual(tb.returncode, 1)
        self.assertEqual(json.loads(tb.stdout)["action"], "stop_budget")

    def _watch_unattended(self, scenario, team_merge=None, personal_autonomy=None):
        merge = {"anchorCheck": "ci/anchor"}
        merge.update(team_merge or {})
        self.write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "merge": merge,
        })
        self.write_json(".claude/qstack.local.json", {"autonomy": personal_autonomy or {}})
        with open(self.scenario, "w", encoding="utf-8") as fh:
            json.dump(scenario, fh)
        for suffix in (".log", ".merged", ".body"):
            if os.path.exists(self.scenario + suffix):
                os.unlink(self.scenario + suffix)
        env = {
            "FAKE_GH": self.scenario,
            "QSTACK_SLEEP_SCALE": "0",
            "PATH": self.bin + os.pathsep + os.environ["PATH"],
        }
        return run(["merge-watch", "42", "--unattended"], self.repo, self.home, extra_env=env)

    def _merge_calls(self):
        with open(self.scenario + ".log", encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if json.loads(line)[:2] == ["pr", "merge"]]

    def test_unattended_merge_watch_and_trusted_check_gate_guardrails(self):
        out = self._watch_unattended(
            {"checks": GREEN},
            personal_autonomy={"mergeOnGreen": True, "unattendedMerge": False},
        )
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("autonomy.unattendedMerge is off", out.stdout)
        self.assertEqual(self._merge_calls(), [])

        out_ok = self._watch_unattended(
            {"checks": GREEN},
            personal_autonomy={"mergeOnGreen": True, "unattendedMerge": True},
        )
        self.assertEqual(out_ok.returncode, 0, out_ok.stdout + out_ok.stderr)
        self.assertIn("MERGED abc1234", out_ok.stdout)
        self.assertEqual(len(self._merge_calls()), 1)

        out_never = self._watch_unattended(
            {"checks": GREEN},
            team_merge={"agentMerge": "never"},
            personal_autonomy={"mergeOnGreen": True, "unattendedMerge": True},
        )
        self.assertEqual(out_never.returncode, 0)
        self.assertIn("merge.agentMerge is 'never'", out_never.stdout)
        self.assertEqual(self._merge_calls(), [])

        populated_body = (
            "## High-risk self-approval\n"
            "- **Author's statement:** Approved by owner.\n"
            "- **CI result:** pending\n"
        )
        out_hr = self._watch_unattended(
            {"checks": GREEN, "files": [".github/workflows/ci.yml"], "body": populated_body},
            team_merge={"highRiskPaths": ["^\\.github/"], "selfApproval": RECORD_WITH_STATEMENT},
            personal_autonomy={"mergeOnGreen": True, "unattendedMerge": True},
        )
        self.assertEqual(out_hr.returncode, 0, out_hr.stdout + out_hr.stderr)
        self.assertIn("unattended runs never merge high-risk paths", out_hr.stdout)
        self.assertEqual(self._merge_calls(), [])

        # Set up bare origin with trusted policy on origin/main and test check-gate from a worktree.
        bare = os.path.join(self.tmp.name, "origin.git")
        git_run(self.tmp.name, "init", "--bare", "-q", "-b", "main", bare)
        git_run(self.repo, "remote", "set-url", "origin", bare)
        self.write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "merge": {"requireEvidence": ["review", "test"], "highRiskPaths": ["^\\.github/"]},
        })
        git_run(self.repo, "add", ".claude/qstack.json")
        git_run(self.repo, "commit", "-q", "-m", "chore: require review and test evidence")
        git_run(self.repo, "push", "-q", "-u", "origin", "main")
        self.write_json(".claude/qstack.local.json", {"autonomy": {"mergeOnGreen": True, "unattendedMerge": True}})

        wt = os.path.join(self.tmp.name, "wt-gate")
        git_run(self.repo, "worktree", "add", "--no-track", "-b", "feat/gate-check", wt, "origin/main")
        self.write_text("app.py", "def value():\n    return 7\n", base=wt)
        git_run(wt, "add", "app.py")
        git_run(wt, "commit", "-q", "-m", "feat: gate check")

        # Missing evidence -> merge-ready-only (exit 1).
        g1 = run(["autopilot", "check-gate", "--json"], wt, self.home)
        self.assertEqual(g1.returncode, 1)
        g1_data = json.loads(g1.stdout)
        self.assertEqual(g1_data["mergePolicy"], "merge-ready-only")
        self.assertEqual(g1_data["policySource"], "origin/main")

        # Branch attempting to clear requireEvidence cannot bypass trusted origin/main policy!
        self.write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "merge": {"requireEvidence": []},
        }, base=wt)
        g_bypass = run(["autopilot", "check-gate", "--json"], wt, self.home)
        self.assertEqual(g_bypass.returncode, 1)
        self.assertEqual(json.loads(g_bypass.stdout)["mergePolicy"], "merge-ready-only")
        git_run(wt, "checkout", "--", ".claude/qstack.json")

        # Record clean review + clean `qstack verify --kind test` -> auto-merge-eligible (exit 0).
        self.assertEqual(run(["evidence", "record", "--kind", "review", "--summary", "ok"], wt, self.home).returncode, 0)
        self.assertEqual(run(["verify", "--kind", "test", "--", sys.executable, "-c", "print('ok')"], wt, self.home).returncode, 0)
        g2 = run(["autopilot", "check-gate", "--json"], wt, self.home)
        self.assertEqual(g2.returncode, 0, g2.stdout + g2.stderr)
        self.assertEqual(json.loads(g2.stdout)["mergePolicy"], "auto-merge-eligible")

    def test_doctor_validates_autopilot_and_patch_id_config(self):
        env = {"PATH": self.bin + os.pathsep + "/usr/bin:/bin"}
        self.write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "merge": {"carryReviewOnPatchId": "yes"},
            "pace": {"autopilot": {"maxIterations": 0, "crossModelTrailAudit": "nope"}},
        })
        bad = run(["doctor"], self.repo, self.home, extra_env=env)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("FAIL  merge.carryReviewOnPatchId", bad.stdout)
        self.assertIn("FAIL  pace.autopilot.maxIterations", bad.stdout)
        self.assertIn("FAIL  pace.autopilot.crossModelTrailAudit", bad.stdout)

        self.write_json(".claude/qstack.json", {"version": 1, "repo": {"slug": "acme/widgets", "defaultBranch": "main"}})
        self.write_json(".claude/qstack.local.json", {"autonomy": {"unattendedMerge": True, "mergeOnGreen": False}})
        warn = run(["doctor"], self.repo, self.home, extra_env=env)
        self.assertEqual(warn.returncode, 0, warn.stdout + warn.stderr)
        self.assertIn("WARN  autonomy.unattendedMerge is true while autonomy.mergeOnGreen is false", warn.stdout)

    def test_autopilot_predicate_cmd_pause_budget_concurrent_worktrees_and_tracked_trail(self):
        # 1. --predicate-cmd is actually executed on --predicate-met / --outcome verified.
        pred_cmd = f'{sys.executable} -c "import os, sys; sys.exit(0 if os.path.exists(\'done.flag\') else 1)"'
        s = json.loads(run([
            "autopilot", "start",
            "--goal", "Real predicate check",
            "--predicate", "done.flag exists",
            "--predicate-cmd", pred_cmd,
            "--max-iterations", "5",
            "--max-stagnant", "3",
            "--json",
        ], self.repo, self.home).stdout)
        rid = s["run"]["id"]

        # Premature self-declared victory without done.flag must be rejected!
        t_fail = run([
            "autopilot", "tick", "--run", rid,
            "--summary", "claim done prematurely",
            "--outcome", "verified",
            "--evidence", "self-report",
            "--predicate-met",
            "--json",
        ], self.repo, self.home)
        self.assertEqual(t_fail.returncode, 1)
        tf_data = json.loads(t_fail.stdout)
        self.assertEqual(tf_data["action"], "predicate_failed")
        self.assertFalse(tf_data["predicateCmdCheck"]["passed"])

        # Once done.flag exists, predicate-cmd passes and tick transitions to ready_to_finish.
        self.write_text("done.flag", "ok\n")
        t_ok = run([
            "autopilot", "tick", "--run", rid,
            "--summary", "created done.flag",
            "--outcome", "verified",
            "--evidence", "done.flag",
            "--predicate-met",
            "--json",
        ], self.repo, self.home)
        self.assertEqual(t_ok.returncode, 0, t_ok.stdout + t_ok.stderr)
        tok_data = json.loads(t_ok.stdout)
        self.assertEqual(tok_data["action"], "ready_to_finish")
        self.assertTrue(tok_data["predicateCmdCheck"]["passed"])
        self.assertEqual(
            run(["autopilot", "finish", "--run", rid, "--outcome", "completed", "--summary", "done"], self.repo, self.home).returncode,
            0,
        )

        # 2. Pause-aware budget: pausing for 200m and resuming must NOT falsely trip a 30m budget.
        sp = json.loads(run([
            "autopilot", "start",
            "--goal", "Pause budget test",
            "--predicate", "done",
            "--budget-minutes", "30",
            "--json",
        ], self.repo, self.home).stdout)
        pid = sp["run"]["id"]
        self.assertEqual(
            run(["autopilot", "pause", "--run", pid, "--reason", "overnight", "--next-step", "continue"], self.repo, self.home).returncode,
            0,
        )
        run_file = os.path.join(self.repo, ".git", "qstack", "autopilot", "runs", f"{pid}.json")
        with open(run_file, encoding="utf-8") as fh:
            m = json.load(fh)
        old_start = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=205)).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
        old_pause = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=200)).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
        m["startedAt"] = old_start
        m["pausedAt"] = old_pause
        with open(run_file, "w", encoding="utf-8") as fh:
            json.dump(m, fh)
        self.assertEqual(run(["autopilot", "resume", "--run", pid], self.repo, self.home).returncode, 0)
        self.write_text("app.py", "def value():\n    return 99\n")
        tr = run(["autopilot", "tick", "--run", pid, "--summary", "after sleep", "--outcome", "advanced", "--evidence", "edit", "--json"], self.repo, self.home)
        self.assertEqual(tr.returncode, 0, tr.stdout + tr.stderr)
        tr_data = json.loads(tr.stdout)
        self.assertEqual(tr_data["action"], "continue")
        self.assertLess(tr_data["elapsedMinutes"], 10.0)
        self.assertEqual(
            run(["autopilot", "finish", "--run", pid, "--outcome", "completed", "--summary", "done"], self.repo, self.home).returncode,
            0,
        )

        # 3. Concurrent autopilot runs in separate worktrees do not collide, AND start/status honor trusted origin/main.
        bare = os.path.join(self.tmp.name, "concurrent-origin.git")
        git_run(self.tmp.name, "init", "--bare", "-q", "-b", "main", bare)
        git_run(self.repo, "remote", "set-url", "origin", bare)
        self.write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "merge": {"agentMerge": "never"},
        })
        self.write_text("decisions.tsv", "ts\tphase\tdecision\twhy\tevidence\tresult\n")
        git_run(self.repo, "add", ".claude/qstack.json", "decisions.tsv")
        git_run(self.repo, "commit", "-q", "-m", "chore: lock agentMerge=never and track trail")
        git_run(self.repo, "push", "-q", "-u", "origin", "main")
        self.write_json(".claude/qstack.local.json", {"autonomy": {"mergeOnGreen": True, "unattendedMerge": True}})

        wt_a = os.path.join(self.tmp.name, "wt-a")
        wt_b = os.path.join(self.tmp.name, "wt-b")
        git_run(self.repo, "worktree", "add", "--no-track", "-b", "feat/wt-a", wt_a, "origin/main")
        git_run(self.repo, "worktree", "add", "--no-track", "-b", "feat/wt-b", wt_b, "origin/main")

        # Weaken wt_a's branch config to agentMerge=allowed: start/status must still report merge-ready-only!
        self.write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "merge": {"agentMerge": "allowed"},
        }, base=wt_a)

        ra = run(["autopilot", "start", "--goal", "Task A", "--predicate", "A done", "--json"], wt_a, self.home)
        rb = run(["autopilot", "start", "--goal", "Task B", "--predicate", "B done", "--json"], wt_b, self.home)
        self.assertEqual(ra.returncode, 0, ra.stderr)
        self.assertEqual(rb.returncode, 0, rb.stderr)
        ra_data = json.loads(ra.stdout)
        rb_data = json.loads(rb.stdout)
        self.assertNotEqual(ra_data["run"]["id"], rb_data["run"]["id"])
        self.assertEqual(ra_data["mergePolicy"], "merge-ready-only")

        sa = json.loads(run(["autopilot", "status", "--json"], wt_a, self.home).stdout)
        sb = json.loads(run(["autopilot", "status", "--json"], wt_b, self.home).stdout)
        self.assertEqual(sa["run"]["id"], ra_data["run"]["id"])
        self.assertEqual(sb["run"]["id"], rb_data["run"]["id"])
        self.assertEqual(sa["mergePolicy"], "merge-ready-only")

        # 4. Tracked trail file excluded from compute_tree_snapshot unstaged-diff!
        if ROOT not in sys.path:
            sys.path.insert(0, ROOT)
        from lib.tree import compute_tree_snapshot
        trail_tracked = os.path.join(wt_b, "decisions.tsv")
        _, _, d1 = compute_tree_snapshot(wt_b, exclude_paths=[trail_tracked])
        with open(trail_tracked, "a", encoding="utf-8") as fh:
            fh.write("2026-11-27T00:00:00Z\titer-1\tlog\twhy\tev\tok\n")
        _, _, d2 = compute_tree_snapshot(wt_b, exclude_paths=[trail_tracked])
        self.assertEqual(d1, d2)


if __name__ == "__main__":
    unittest.main()
