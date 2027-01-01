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
        # The developer's own settings (`merge.ff = false` breaks `merge --squash`) must not reach the tests.
        env=dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull),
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

        # `--current-run` scopes audit checks to the stretch starting at the latest `start` boundary row.
        self.assertEqual(run([
            "trail", "log",
            "--file", trail_file,
            "--phase", "start",
            "--decision", "Resumed in fresh session",
            "--why", "Prior run left unresolved items; start a clean stretch",
            "--evidence", "agent:session-2",
            "--result", "resumed",
        ], self.repo, self.home).returncode, 0)
        self.assertEqual(run([
            "trail", "log",
            "--file", trail_file,
            "--phase", "iter-3",
            "--decision", "Superseded speculative fix with verified change",
            "--why", "Verified against real commit",
            "--evidence", f"commit {head[:12]}",
            "--result", "tests green",
        ], self.repo, self.home).returncode, 0)

        aud_cur = run(["trail", "audit-check", "--file", trail_file, "--current-run", "--json"], self.repo, self.home)
        self.assertEqual(aud_cur.returncode, 0, aud_cur.stdout + aud_cur.stderr)
        cur_data = json.loads(aud_cur.stdout)
        self.assertTrue(cur_data["ok"])
        self.assertTrue(cur_data["currentRunOnly"])
        self.assertEqual(cur_data["totalRows"], 4)
        self.assertEqual(cur_data["auditedRows"], 2)
        self.assertEqual(cur_data["lastStartLine"], 4)
        # Full audit (without --current-run) still surfaces the pre-start issues.
        self.assertEqual(run(["trail", "audit-check", "--file", trail_file], self.repo, self.home).returncode, 1)

        # An issue logged AFTER the latest `start` row fails `--current-run` too.
        self.assertEqual(run([
            "trail", "log",
            "--file", trail_file,
            "--phase", "iter-4",
            "--decision", "Unverified guess",
            "--why", "Need follow-up",
            "--evidence", "commit deadbeef5678",
            "--result", "INCONCLUSIVE",
        ], self.repo, self.home).returncode, 0)
        aud_cur_bad = run(["trail", "audit-check", "--file", trail_file, "--current-run", "--json"], self.repo, self.home)
        self.assertEqual(aud_cur_bad.returncode, 1)
        cur_bad = json.loads(aud_cur_bad.stdout)
        self.assertFalse(cur_bad["ok"])
        self.assertEqual(len(cur_bad["brokenCommitRefs"]), 1)
        self.assertEqual(len(cur_bad["inconclusiveRows"]), 1)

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
        # Without any predicate-met tick, finish --outcome completed must be refused.
        fin_premature = run(["autopilot", "finish", "--run", pid, "--outcome", "completed", "--summary", "too early"], self.repo, self.home)
        self.assertEqual(fin_premature.returncode, 1)
        self.assertEqual(
            run([
                "autopilot", "tick", "--run", pid,
                "--summary", "verified done", "--outcome", "verified", "--evidence", "tests", "--predicate-met",
            ], self.repo, self.home).returncode,
            0,
        )
        fin_ok = run(["autopilot", "finish", "--run", pid, "--outcome", "completed", "--summary", "done", "--json"], self.repo, self.home)
        self.assertEqual(fin_ok.returncode, 0, fin_ok.stdout + fin_ok.stderr)
        self.assertFalse(json.loads(fin_ok.stdout)["predicateVerified"])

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

    def test_hardening_worktree_binding_locking_predicate_finish_and_sweep_protection(self):
        bare = os.path.join(self.tmp.name, "hardening-origin.git")
        git_run(self.tmp.name, "init", "--bare", "-q", "-b", "main", bare)
        git_run(self.repo, "remote", "set-url", "origin", bare)
        self.write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "worktree": {"dir": ".worktree", "linked": [], "copied": [], "regenerable": ["node_modules"]},
        })
        git_run(self.repo, "add", ".claude/qstack.json")
        git_run(self.repo, "commit", "-q", "-m", "chore: setup hardening origin")
        git_run(self.repo, "push", "-q", "-u", "origin", "main")

        wt_a = os.path.join(self.repo, ".worktree", "wt-a")
        wt_b = os.path.join(self.repo, ".worktree", "wt-b")
        git_run(self.repo, "worktree", "add", "--no-track", "-b", "feat/hard-a", wt_a, "origin/main")
        git_run(self.repo, "worktree", "add", "--no-track", "-b", "feat/hard-b", wt_b, "origin/main")

        # 1. Parallel `autopilot start` in two worktrees preserves BOTH mappings in active-by-worktree.json.
        env = dict(os.environ, HOME=self.home, QSTACK_USER_FILE="")
        p_a = subprocess.Popen(
            [sys.executable, "-I", QSTACK, "autopilot", "start", "--goal", "Alpha", "--predicate", "A", "--json"],
            cwd=wt_a, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
        )
        p_b = subprocess.Popen(
            [sys.executable, "-I", QSTACK, "autopilot", "start", "--goal", "Beta", "--predicate", "B", "--json"],
            cwd=wt_b, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
        )
        out_a, err_a = p_a.communicate(timeout=20)
        out_b, err_b = p_b.communicate(timeout=20)
        self.assertEqual(p_a.returncode, 0, out_a + err_a)
        self.assertEqual(p_b.returncode, 0, out_b + err_b)
        run_a = json.loads(out_a)["run"]
        run_b = json.loads(out_b)["run"]
        self.assertEqual(run_a["revision"], 1)
        self.assertEqual(run_b["revision"], 1)

        active_map_path = os.path.join(self.repo, ".git", "qstack", "autopilot", "active-by-worktree.json")
        with open(active_map_path, encoding="utf-8") as fh:
            amap = json.load(fh)
        self.assertEqual(amap.get(os.path.realpath(wt_a)), run_a["id"])
        self.assertEqual(amap.get(os.path.realpath(wt_b)), run_b["id"])

        # 2. `worktree sweep` protects worktrees bound to non-terminal autopilot runs!
        sw_active = json.loads(run(["worktree", "sweep", "--json"], self.repo, self.home).stdout)
        ent_a = next(e for e in sw_active["worktrees"] if os.path.realpath(e["path"]) == os.path.realpath(wt_a))
        self.assertEqual(ent_a["status"], "KEEP")
        self.assertTrue(any(run_a["id"] in r for r in ent_a["reasons"]))

        # 3. Mutating command in main checkout (no active run) must NOT silently mutate wt_a/wt_b's runs!
        cross_tick = run(["autopilot", "tick", "--summary", "wrong wt", "--outcome", "advanced", "--evidence", "x"], self.repo, self.home)
        self.assertEqual(cross_tick.returncode, 1)
        self.assertIn("no active autopilot run found for this worktree", cross_tick.stderr)

        # 4. Branch mismatch inside bound worktree refuses tick/pause; restoring branch succeeds.
        git_run(wt_a, "checkout", "-q", "-b", "feat/wrong-branch")
        bad_branch_tick = run(["autopilot", "tick", "--summary", "on wrong branch", "--outcome", "advanced", "--evidence", "x"], wt_a, self.home)
        self.assertEqual(bad_branch_tick.returncode, 1)
        self.assertIn("expects branch 'feat/hard-a'", bad_branch_tick.stderr)
        git_run(wt_a, "checkout", "-q", "feat/hard-a")

        # 5. Resume cold-start rules: unique paused run can resume without --run; ambiguous >=2 requires --run.
        self.assertEqual(run(["autopilot", "pause", "--reason", "p1", "--next-step", "n1"], wt_a, self.home).returncode, 0)
        # Cannot finish a paused run as completed!
        self.assertEqual(
            run(["autopilot", "finish", "--run", run_a["id"], "--outcome", "completed", "--summary", "nope"], self.repo, self.home).returncode,
            1,
        )
        # Pause wt_b too -> now 2 paused runs -> `resume` without --run from main must refuse as ambiguous!
        self.assertEqual(run(["autopilot", "pause", "--reason", "p2", "--next-step", "n2"], wt_b, self.home).returncode, 0)
        ambig = run(["autopilot", "resume"], self.repo, self.home)
        self.assertEqual(ambig.returncode, 1)
        self.assertIn("multiple paused/parked", ambig.stderr)

        # Abort wt_b -> now wt_a is the ONLY paused run -> cold-start `resume` from main without --run works!
        self.assertEqual(run(["autopilot", "finish", "--run", run_b["id"], "--outcome", "aborted", "--summary", "drop"], self.repo, self.home).returncode, 0)
        # Re-finishing an already aborted run must be refused!
        self.assertEqual(run(["autopilot", "finish", "--run", run_b["id"], "--outcome", "completed", "--summary", "reopen"], self.repo, self.home).returncode, 1)
        # wt_b is now REMOVABLE in worktree sweep!
        sw_after_abort = json.loads(run(["worktree", "sweep", "--json"], self.repo, self.home).stdout)
        ent_b = next(e for e in sw_after_abort["worktrees"] if os.path.realpath(e["path"]) == os.path.realpath(wt_b))
        self.assertEqual(ent_b["status"], "REMOVABLE")
        # Unique paused run resumes cleanly from mainCheckout without --run!
        res_unique = run(["autopilot", "resume", "--json"], self.repo, self.home)
        self.assertEqual(res_unique.returncode, 0, res_unique.stdout + res_unique.stderr)
        self.assertEqual(json.loads(res_unique.stdout)["run"]["id"], run_a["id"])

        # 6. Deleting wt_a on disk: tick and `pause --wip-commit` MUST fail closed and NEVER touch mainCheckout!
        self.write_text("main-dirty.txt", "do not commit me\n")
        main_head_before = git_run(self.repo, "rev-parse", "HEAD").stdout.strip()
        git_run(self.repo, "worktree", "remove", "--force", wt_a)
        miss_tick = run(["autopilot", "tick", "--run", run_a["id"], "--summary", "lost wt", "--outcome", "advanced", "--evidence", "x"], self.repo, self.home)
        self.assertEqual(miss_tick.returncode, 1)
        self.assertIn("worktree no longer exists", miss_tick.stderr)
        miss_pause = run(
            ["autopilot", "pause", "--run", run_a["id"], "--reason", "lost", "--next-step", "none", "--wip-commit"],
            self.repo, self.home,
        )
        self.assertEqual(miss_pause.returncode, 1)
        self.assertIn("worktree no longer exists", miss_pause.stderr)
        # Main checkout HEAD MUST be completely untouched!
        self.assertEqual(git_run(self.repo, "rev-parse", "HEAD").stdout.strip(), main_head_before)
        os.unlink(os.path.join(self.repo, "main-dirty.txt"))
        # Status and `finish --outcome aborted` STILL work for cleanup of dead runs.
        self.assertEqual(run(["autopilot", "status", "--run", run_a["id"]], self.repo, self.home).returncode, 0)
        self.assertEqual(run(["autopilot", "finish", "--run", run_a["id"], "--outcome", "aborted", "--summary", "wt gone"], self.repo, self.home).returncode, 0)

        # 7. `finish --outcome completed` re-verifies `--predicate-cmd` AND supports post-merge cleaned worktrees!
        wt_pred = os.path.join(self.repo, ".worktree", "wt-pred")
        git_run(self.repo, "worktree", "add", "--no-track", "-b", "feat/pred-finish", wt_pred, "origin/main")
        pred_cmd = f'{sys.executable} -c "import os, sys; sys.exit(0 if os.path.exists(\'done.flag\') else 1)"'
        sp = json.loads(run([
            "autopilot", "start", "--goal", "Verify finish", "--predicate", "done.flag",
            "--predicate-cmd", pred_cmd, "--json",
        ], wt_pred, self.home).stdout)
        pid = sp["run"]["id"]

        # Premature finish without done.flag fails.
        self.assertEqual(run(["autopilot", "finish", "--outcome", "completed", "--summary", "cheat"], wt_pred, self.home).returncode, 1)
        # Create done.flag, commit, tick --predicate-met -> passes.
        self.write_text("done.flag", "ready\n", base=wt_pred)
        git_run(wt_pred, "add", "done.flag")
        git_run(wt_pred, "commit", "-q", "-m", "feat: add done.flag")
        self.assertEqual(
            run(["autopilot", "tick", "--summary", "flag added", "--outcome", "verified", "--evidence", "flag", "--predicate-met"], wt_pred, self.home).returncode,
            0,
        )
        # Remove done.flag after tick -> finish MUST re-run predicateCmd and reject!
        os.unlink(os.path.join(wt_pred, "done.flag"))
        fin_regressed = run(["autopilot", "finish", "--outcome", "completed", "--summary", "regressed", "--json"], wt_pred, self.home)
        self.assertEqual(fin_regressed.returncode, 1)
        self.assertFalse(json.loads(fin_regressed.stdout)["predicateCmdCheck"]["passed"])

        # Restore done.flag cleanly, delete worktree BEFORE merging -> finish MUST refuse (unmerged)!
        git_run(wt_pred, "checkout", "--", "done.flag")
        git_run(self.repo, "worktree", "remove", wt_pred)
        fin_unmerged = run(["autopilot", "finish", "--run", pid, "--outcome", "completed", "--summary", "unmerged"], self.repo, self.home)
        self.assertEqual(fin_unmerged.returncode, 1)
        self.assertIn("not merged into the default branch", fin_unmerged.stderr)

        # Merge feat/pred-finish into main & push origin/main -> now finish --outcome completed succeeds!
        git_run(self.repo, "merge", "-q", "--no-ff", "feat/pred-finish", "-m", "Merge feat/pred-finish")
        git_run(self.repo, "push", "-q", "origin", "main")
        fin_merged = run(["autopilot", "finish", "--run", pid, "--outcome", "completed", "--summary", "merged", "--json"], self.repo, self.home)
        self.assertEqual(fin_merged.returncode, 0, fin_merged.stdout + fin_merged.stderr)
        fm_data = json.loads(fin_merged.stdout)
        self.assertTrue(fm_data["predicateVerified"])
        self.assertTrue(fm_data["predicateCmdCheck"]["reusedAfterMergeCleanup"])

    def test_patch_id_scope_overlap_dependency_high_risk_and_verify_commands(self):
        bare = os.path.join(self.tmp.name, "scope-origin.git")
        git_run(self.tmp.name, "init", "--bare", "-q", "-b", "main", bare)
        git_run(self.repo, "remote", "set-url", "origin", bare)
        self.write_text("app.py", "HEADER = 1\n\n\n\n\n\ndef value():\n    return 1\n")
        self.write_text("pyproject.toml", "[project]\nname = 'demo'\nversion = '0.1.0'\n")
        self.write_text(".gitignore", ".claude/qstack.local.json\n")
        self.write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "merge": {
                "requireEvidence": ["review", "test"],
                "requireVerifiedKinds": ["test"],
                "verifyCommands": {"test": [r"unittest\b"]},
                "highRiskPaths": [r"^\.github/"],
                "carryReviewOnPatchId": True,
            },
        })
        git_run(self.repo, "add", "app.py", "pyproject.toml", ".gitignore", ".claude/qstack.json")
        git_run(self.repo, "commit", "-q", "-m", "chore: baseline")
        git_run(self.repo, "push", "-q", "-u", "origin", "main")
        self.write_json(".claude/qstack.local.json", {"autonomy": {"mergeOnGreen": True, "unattendedMerge": True}})

        # 1. Branch edits bottom of app.py and records clean review (stores mergeBase & changedFiles).
        git_run(self.repo, "checkout", "-q", "-b", "feat/scope")
        self.write_text("app.py", "HEADER = 1\n\n\n\n\n\ndef value():\n    return 2\n")
        git_run(self.repo, "add", "app.py")
        git_run(self.repo, "commit", "-q", "-m", "feat: return 2")
        rec = json.loads(run(["evidence", "record", "--kind", "review", "--summary", "clean review", "--json"], self.repo, self.home).stdout)["entry"]
        self.assertIsNotNone(rec["mergeBase"])
        self.assertIn("app.py", rec["changedFiles"])

        # Advance main on the TOP of app.py (non-conflicting hunk -> clean rebase keeps identical patch-id!).
        git_run(self.repo, "checkout", "-q", "main")
        self.write_text("app.py", "HEADER = 999\n\n\n\n\n\ndef value():\n    return 1\n")
        git_run(self.repo, "add", "app.py")
        git_run(self.repo, "commit", "-q", "-m", "refactor: update header in app.py")
        git_run(self.repo, "push", "-q", "origin", "main")
        git_run(self.repo, "checkout", "-q", "feat/scope")
        git_run(self.repo, "rebase", "-q", "origin/main")

        # Patch-ID carry-over MUST be rejected because base modified overlapping file `app.py`!
        chk_overlap = run(["evidence", "check", "--require", "review", "--json"], self.repo, self.home)
        self.assertEqual(chk_overlap.returncode, 1)
        ov_data = json.loads(chk_overlap.stdout)
        self.assertEqual(ov_data["missing"], ["review"])
        self.assertIn("app.py", ov_data["patchIdRejected"]["review"])

        # Record fresh review on rebased head, then advance main on pyproject.toml (dependency manifest).
        self.assertEqual(run(["evidence", "record", "--kind", "review", "--summary", "fresh review"], self.repo, self.home).returncode, 0)
        git_run(self.repo, "checkout", "-q", "main")
        self.write_text("pyproject.toml", "[project]\nname = 'demo'\nversion = '0.2.0'\n")
        git_run(self.repo, "add", "pyproject.toml")
        git_run(self.repo, "commit", "-q", "-m", "chore: bump deps")
        git_run(self.repo, "push", "-q", "origin", "main")
        git_run(self.repo, "checkout", "-q", "feat/scope")
        git_run(self.repo, "rebase", "-q", "origin/main")

        # Patch-ID carry-over MUST be rejected because base modified dependency manifest `pyproject.toml`!
        chk_dep = run(["evidence", "check", "--require", "review", "--json"], self.repo, self.home)
        self.assertEqual(chk_dep.returncode, 1)
        dep_data = json.loads(chk_dep.stdout)
        self.assertEqual(dep_data["missing"], ["review"])
        self.assertIn("pyproject.toml", dep_data["patchIdRejected"]["review"])

        # 2. `merge.verifyCommands` rejects `qstack verify --kind test -- python -c true`, accepts matching command!
        self.assertEqual(run(["evidence", "record", "--kind", "review", "--summary", "ok"], self.repo, self.home).returncode, 0)
        self.assertEqual(
            run(["verify", "--kind", "test", "--", sys.executable, "-c", "print('cheat')"], self.repo, self.home).returncode,
            0,
        )
        chk_bad_cmd = run(["evidence", "check", "--require", "review,test", "--json"], self.repo, self.home)
        self.assertEqual(chk_bad_cmd.returncode, 1)
        self.assertEqual(json.loads(chk_bad_cmd.stdout)["unmatchedCommand"], ["test"])
        gate_bad = run(["autopilot", "check-gate", "--json"], self.repo, self.home)
        self.assertEqual(gate_bad.returncode, 1)
        self.assertTrue(any("test=command" in r for r in json.loads(gate_bad.stdout)["reasons"]))

        # Matching unittest command satisfies both `evidence check` and `autopilot check-gate`!
        self.assertEqual(
            run(["verify", "--kind", "test", "--", sys.executable, "-m", "unittest", "--help"], self.repo, self.home).returncode,
            0,
        )
        chk_good_cmd = run(["evidence", "check", "--require", "review,test", "--json"], self.repo, self.home)
        self.assertEqual(chk_good_cmd.returncode, 0, chk_good_cmd.stdout + chk_good_cmd.stderr)
        gate_good = run(["autopilot", "check-gate", "--json"], self.repo, self.home)
        self.assertEqual(gate_good.returncode, 0, gate_good.stdout + gate_good.stderr)

        # 3. High-risk paths disable patch-id review carry-over in check-gate even across unrelated main changes!
        git_run(self.repo, "checkout", "-q", "-b", "feat/high-risk", "origin/main")
        self.write_text(".github/workflows/ci.yml", "name: ci\n")
        git_run(self.repo, "add", ".github/workflows/ci.yml")
        git_run(self.repo, "commit", "-q", "-m", "ci: add workflow")
        self.assertEqual(run(["evidence", "record", "--kind", "review", "--summary", "hr review"], self.repo, self.home).returncode, 0)
        git_run(self.repo, "checkout", "-q", "main")
        self.write_text("docs.txt", "unrelated\n")
        git_run(self.repo, "add", "docs.txt")
        git_run(self.repo, "commit", "-q", "-m", "docs: unrelated")
        git_run(self.repo, "push", "-q", "origin", "main")
        git_run(self.repo, "checkout", "-q", "feat/high-risk")
        git_run(self.repo, "rebase", "-q", "origin/main")
        self.assertEqual(
            run(["verify", "--kind", "test", "--", sys.executable, "-m", "unittest", "--help"], self.repo, self.home).returncode,
            0,
        )
        gate_hr = json.loads(run(["autopilot", "check-gate", "--json"], self.repo, self.home).stdout)
        self.assertEqual(gate_hr["mergePolicy"], "merge-ready-only")
        self.assertFalse(gate_hr["evidence"]["carryReviewOnPatchId"])
        self.assertIn("review", gate_hr["evidence"]["missing"])

        # 4. doctor validates merge.verifyCommands.
        env = {"PATH": self.bin + os.pathsep + "/usr/bin:/bin"}
        doc_ok = run(["doctor"], self.repo, self.home, extra_env=env)
        self.assertIn("OK    merge.verifyCommands configured for: test", doc_ok.stdout)
        self.write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "merge": {"verifyCommands": {"test": ["[unclosed-regex"]}},
        })
        doc_bad = run(["doctor"], self.repo, self.home, extra_env=env)
        self.assertEqual(doc_bad.returncode, 1)
        self.assertIn("FAIL  merge.verifyCommands.test", doc_bad.stdout)

    def test_v0121_security_hardening_legacy_patch_id_predicate_snapshot_squash_merge_and_corrupt_sweep(self):
        bare = os.path.join(self.tmp.name, "v0121-origin.git")
        git_run(self.tmp.name, "init", "--bare", "-q", "-b", "main", bare)
        git_run(self.repo, "remote", "set-url", "origin", bare)
        self.write_text("app.py", "def f():\n    return 1\n")
        self.write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "merge": {"method": "squash", "requireEvidence": ["review"], "carryReviewOnPatchId": True},
            "worktree": {"dir": ".worktree", "linked": [], "copied": [], "regenerable": ["node_modules"]},
        })
        git_run(self.repo, "add", "app.py", ".claude/qstack.json")
        git_run(self.repo, "commit", "-q", "-m", "chore: baseline")
        git_run(self.repo, "push", "-q", "-u", "origin", "main")

        # 1. Legacy patch-id record missing `mergeBase` fails closed (rejected instead of bypassing overlap checks)!
        git_run(self.repo, "checkout", "-q", "-b", "feat/legacy-pid")
        self.write_text("app.py", "def f():\n    return 2\n")
        git_run(self.repo, "add", "app.py")
        git_run(self.repo, "commit", "-q", "-m", "feat: return 2")
        rec = json.loads(run(["evidence", "record", "--kind", "review", "--summary", "old", "--json"], self.repo, self.home).stdout)["entry"]
        ev_path = os.path.join(self.repo, ".git", "qstack", "evidence.jsonl")
        # Rewrite evidence entry without `mergeBase` and rebase onto a new main commit.
        legacy = dict(rec)
        legacy.pop("mergeBase", None)
        with open(ev_path, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(legacy) + "\n")
        git_run(self.repo, "checkout", "-q", "main")
        self.write_text("other.txt", "bump\n")
        git_run(self.repo, "add", "other.txt")
        git_run(self.repo, "commit", "-q", "-m", "chore: other")
        git_run(self.repo, "push", "-q", "origin", "main")
        git_run(self.repo, "checkout", "-q", "feat/legacy-pid")
        git_run(self.repo, "rebase", "-q", "origin/main")
        chk_legacy = run(["evidence", "check", "--require", "review", "--json"], self.repo, self.home)
        self.assertEqual(chk_legacy.returncode, 1)
        self.assertIn("missing mergeBase metadata", json.loads(chk_legacy.stdout)["patchIdRejected"]["review"])
        git_run(self.repo, "checkout", "-q", "main")

        # 2. Cross-worktree per-issue dedup in `autopilot start` & predicateCmd pre/post snapshot binding!
        wt1 = os.path.join(self.repo, ".worktree", "55-first")
        wt2 = os.path.join(self.repo, ".worktree", "55-second")
        git_run(self.repo, "worktree", "add", "--no-track", "-b", "55-first", wt1, "origin/main")
        git_run(self.repo, "worktree", "add", "--no-track", "-b", "55-second", wt2, "origin/main")

        dirty_pred = f'{sys.executable} -c "open(\'mutated.tmp\', \'w\').write(\'dirty\')"'
        s1 = json.loads(run([
            "autopilot", "start", "--goal", "Fix #55", "--predicate", "clean",
            "--predicate-cmd", dirty_pred, "--issue", "55", "--json",
        ], wt1, self.home).stdout)
        # Second worktree targeting the same issue #55 must be refused without --force!
        dup = run(["autopilot", "start", "--goal", "Dup #55", "--predicate", "clean", "--issue", "55"], wt2, self.home)
        self.assertEqual(dup.returncode, 1)
        self.assertIn("issue #55 already has active autopilot run", dup.stderr)

        # Predicate command mutating the tree during tick MUST fail closed (`treeMutated: True`)!
        t_mut = run([
            "autopilot", "tick", "--summary", "check", "--outcome", "verified",
            "--evidence", "x", "--predicate-met", "--json",
        ], wt1, self.home)
        self.assertEqual(t_mut.returncode, 1)
        tm_data = json.loads(t_mut.stdout)
        self.assertTrue(tm_data["predicateCmdCheck"]["treeMutated"])
        self.assertFalse(tm_data["predicateCmdCheck"]["passed"])
        os.unlink(os.path.join(wt1, "mutated.tmp"))
        # Finish also rejects a mutating predicateCmd!
        f_mut = run(["autopilot", "finish", "--outcome", "completed", "--summary", "done", "--json"], wt1, self.home)
        self.assertEqual(f_mut.returncode, 1)
        self.assertTrue(json.loads(f_mut.stdout)["predicateCmdCheck"]["treeMutated"])
        os.unlink(os.path.join(wt1, "mutated.tmp"))
        self.assertEqual(run(["autopilot", "finish", "--outcome", "aborted", "--summary", "abort"], wt1, self.home).returncode, 0)

        # 3. Squash-merged branch after worktree removal succeeds in `finish --outcome completed`,
        #    while a later failed tick (regression) prevents reusing an earlier passing tick!
        wt_sq = os.path.join(self.repo, ".worktree", "77-squash")
        git_run(self.repo, "worktree", "add", "--no-track", "-b", "77-squash", wt_sq, "origin/main")
        clean_pred = f'{sys.executable} -c "import os, sys; sys.exit(0 if os.path.exists(\'sq.txt\') else 1)"'
        sq_run = json.loads(run([
            "autopilot", "start", "--goal", "Squash feature", "--predicate", "sq.txt",
            "--predicate-cmd", clean_pred, "--issue", "77", "--json",
        ], wt_sq, self.home).stdout)["run"]
        self.write_text("sq.txt", "v1\n", base=wt_sq)
        git_run(wt_sq, "add", "sq.txt")
        git_run(wt_sq, "commit", "-q", "-m", "feat: add sq.txt")
        self.assertEqual(run([
            "autopilot", "tick", "--summary", "pass", "--outcome", "verified", "--evidence", "sq", "--predicate-met",
        ], wt_sq, self.home).returncode, 0)
        # Squash-merge 77-squash into main and delete worktree!
        git_run(self.repo, "merge", "--squash", "77-squash")
        git_run(self.repo, "commit", "-q", "-m", "feat: squash #77")
        git_run(self.repo, "push", "-q", "origin", "main")
        git_run(self.repo, "worktree", "remove", wt_sq)
        fin_sq = run(["autopilot", "finish", "--run", sq_run["id"], "--outcome", "completed", "--summary", "squashed", "--json"], self.repo, self.home)
        self.assertEqual(fin_sq.returncode, 0, fin_sq.stdout + fin_sq.stderr)
        self.assertIn("squash/rebase patch-id", json.loads(fin_sq.stdout)["predicateCmdCheck"]["mergedInto"])

        # 4. Corrupt autopilot manifest makes `worktree sweep` fail closed (wt2 protected as KEEP)!
        corrupt_path = os.path.join(self.repo, ".git", "qstack", "autopilot", "runs", "corrupt.json")
        with open(corrupt_path, "w", encoding="utf-8") as fh:
            fh.write("{not valid json")
        sw = json.loads(run(["worktree", "sweep", "--json"], self.repo, self.home).stdout)
        ent2 = next(e for e in sw["worktrees"] if os.path.realpath(e["path"]) == os.path.realpath(wt2))
        self.assertEqual(ent2["status"], "KEEP")
        self.assertTrue(any("fail-closed" in r for r in ent2["reasons"]))
        os.unlink(corrupt_path)


if __name__ == "__main__":
    unittest.main()
