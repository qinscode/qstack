"""Tests for `qstack merge-watch` and `qstack sprint-name`, against a stand-in `gh` (tests/fake_gh.py)."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
QSTACK = os.path.join(ROOT, "bin", "qstack")
GREEN = [{"name": "ci/anchor", "bucket": "pass", "link": "u1"}, {"name": "build", "bucket": "pass", "link": "u2"},
         {"name": "docs", "bucket": "skipping", "link": "u3"}]
RECORD = {"heading": "## High-risk self-approval", "ciLinePrefix": "- **CI result:**"}
RECORD_WITH_STATEMENT = {
    "heading": "## High-risk self-approval",
    "ciLinePrefix": "- **CI result:**",
    "statementLinePrefix": "- **Author's statement:**",
}
HIGH_RISK_TEAM = {
    "highRiskPaths": ["^\\.github/", "^scripts/ci/"],
    "selfApproval": RECORD_WITH_STATEMENT,
}


class MergeWatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = self.tmp.name
        self.home, self.repo, self.bin = (os.path.join(base, d) for d in ("home", "repo", "bin"))
        for d in (os.path.join(self.home, ".claude"), os.path.join(self.repo, ".claude"), self.bin):
            os.makedirs(d)
        gh = os.path.join(self.bin, "gh")
        shutil.copy(os.path.join(ROOT, "tests", "fake_gh.py"), gh)
        os.chmod(gh, 0o755)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.repo, check=True)
        subprocess.run(["git", "remote", "add", "origin", "git@github.com:acme/widgets.git"], cwd=self.repo, check=True)
        self.scenario = os.path.join(base, "scenario.json")

    def watch(self, scenario, team=None, autonomy=True, args=()):
        merge = {"anchorCheck": "ci/anchor"}
        merge.update(team or {})
        with open(os.path.join(self.repo, ".claude", "qstack.json"), "w", encoding="utf-8") as fh:
            json.dump({"merge": merge}, fh)
        with open(os.path.join(self.repo, ".claude", "qstack.local.json"), "w", encoding="utf-8") as fh:
            json.dump({"autonomy": {"mergeOnGreen": autonomy}}, fh)
        with open(self.scenario, "w", encoding="utf-8") as fh:
            json.dump(scenario, fh)
        for suffix in (".log", ".merged", ".body"):
            if os.path.exists(self.scenario + suffix):
                os.unlink(self.scenario + suffix)
        env = dict(os.environ, HOME=self.home, FAKE_GH=self.scenario, QSTACK_SLEEP_SCALE="0",
                   PATH=self.bin + os.pathsep + os.environ["PATH"])
        return subprocess.run([sys.executable, "-I", QSTACK, "merge-watch", "42", *args], cwd=self.repo, env=env,
                              capture_output=True, text=True)

    def calls(self):
        with open(self.scenario + ".log", encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]

    def merge_calls(self):
        return [c for c in self.calls() if c[:2] == ["pr", "merge"]]

    def test_green_merges_with_the_configured_method(self):
        out = self.watch({"checks": GREEN})
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("MERGED abc1234", out.stdout)
        self.assertEqual(
            self.merge_calls(),
            [["pr", "merge", "--repo", "acme/widgets", "42", "--merge", "--delete-branch", "--match-head-commit", "deadbeef1111"]],
        )
        self.assertFalse(any("--auto" in c for c in self.calls()))

    def test_head_change_during_watch_refuses_before_edit_or_merge(self):
        body = "## High-risk self-approval\n- **CI result:** pending\n"
        out = self.watch(
            {"checks": GREEN, "body": body, "view": {"headRefOid": "aaaa1111"}, "headAfterChecks": "bbbb2222"},
            team={"selfApproval": RECORD},
        )
        self.assertEqual(out.returncode, 1)
        self.assertIn("PR head changed while watching checks (aaaa1111 -> bbbb2222)", out.stdout)
        self.assertEqual(self.merge_calls(), [])
        self.assertFalse(os.path.exists(self.scenario + ".body"))

    def test_concurrent_push_at_merge_time_is_rejected_by_match_head_commit(self):
        out = self.watch({"checks": GREEN, "view": {"headRefOid": "aaaa1111"}, "headAtMerge": "cccc3333"})
        self.assertEqual(out.returncode, 1)
        self.assertIn("NOT MERGED - `gh pr merge` failed", out.stdout)
        self.assertIn("Head branch was modified", out.stdout)
        self.assertEqual(
            self.merge_calls(),
            [["pr", "merge", "--repo", "acme/widgets", "42", "--merge", "--delete-branch", "--match-head-commit", "aaaa1111"]],
        )
        self.assertIn("--repo", self.merge_calls()[0])

    def polls(self):
        return [c for c in self.calls() if c[:2] == ["api", "graphql"]]

    def test_new_push_ends_the_watch_at_once(self):
        running = [{"name": "ci/anchor", "bucket": "pending", "link": "u1"}]
        out = self.watch({"checks": running, "view": {"headRefOid": "aaaa1111"}, "polls": [{}, {"head": "bbbb2222"}]})
        self.assertEqual(out.returncode, 1)
        self.assertIn("PR head changed while watching checks (aaaa1111 -> bbbb2222)", out.stdout)
        self.assertEqual(len(self.polls()), 2)
        self.assertEqual(self.merge_calls(), [])

    def test_conflict_or_close_during_the_watch_ends_it(self):
        running = [{"name": "ci/anchor", "bucket": "pending", "link": "u1"}]
        for change, text in (({"mergeable": "CONFLICTING"}, "NOT MERGED - CONFLICTING"),
                             ({"state": "CLOSED"}, "NOT MERGED - the PR is CLOSED")):
            out = self.watch({"checks": running, "polls": [{}, change]})
            self.assertEqual(out.returncode, 1)
            self.assertIn(text, out.stdout)
            self.assertEqual(len(self.polls()), 2)
            self.assertEqual(self.merge_calls(), [])

    def test_pr_merged_by_someone_else_during_the_watch(self):
        out = self.watch({"checks": GREEN, "polls": [{"state": "MERGED"}]})
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("MERGED already", out.stdout)
        self.assertEqual(self.merge_calls(), [])

    def test_failed_check_is_reported_while_others_still_run(self):
        checks = [{"name": "ci/anchor", "bucket": "pending", "link": "u1"}, {"name": "lint", "bucket": "fail", "link": "u2"}]
        out = self.watch({"checks": checks})
        self.assertEqual(out.returncode, 1)
        self.assertIn("NOT MERGED - a check is not pass/skipping (fail=1, pending=1)", out.stdout)
        self.assertIn("fail\tlint\tu2", out.stdout)
        self.assertIn("pending\tci/anchor\tu1", out.stdout)
        self.assertEqual(len(self.polls()), 1)

    def test_check_that_registers_late_is_waited_for(self):
        late = GREEN + [{"name": "deploy", "bucket": "pending", "link": "u4"}]
        out = self.watch({"checks": GREEN, "polls": [{"checks": GREEN}, {"checks": late}, {"checks": GREEN}]})
        self.assertIn("MERGED abc1234", out.stdout)
        self.assertEqual(len(self.polls()), 4)

    def test_gate_reads_gh_pr_checks_not_the_poll(self):
        checks = GREEN + [{"name": "host-tests", "bucket": "cancel", "link": "u9"}]
        out = self.watch({"checks": checks, "polls": [{"checks": GREEN}]})
        self.assertEqual(out.returncode, 1)
        self.assertIn("cancel\thost-tests\tu9", out.stdout)
        self.assertEqual(self.merge_calls(), [])

    def test_rate_limit_is_waited_out_at_every_step(self):
        limit = "GraphQL: API rate limit already exceeded for user ID 1."
        for call in ("pr view", "api graphql", "pr checks", "api --paginate", "pr merge"):
            out = self.watch({"checks": GREEN, "errors": [{"call": call, "stderr": limit, "times": 5}]})
            self.assertEqual(out.returncode, 0, call + out.stdout + out.stderr)
            self.assertIn("MERGED abc1234", out.stdout, call)
            self.assertIn("rate limit reached", out.stderr, call)

    def test_rate_limit_that_never_ends_refuses_with_its_real_reason(self):
        for call in ("pr view", "api graphql", "pr checks"):
            out = self.watch({"checks": GREEN, "errors": [{"call": call, "stderr": "gh: API rate limit exceeded"}]})
            self.assertEqual(out.returncode, 1, call)
            self.assertIn("API rate limit exceeded", out.stdout, call)
            self.assertNotIn("never registered", out.stdout, call)
            self.assertEqual(self.merge_calls(), [], call)

    def test_other_gh_failures_are_retried_and_then_refuse(self):
        body = "## High-risk self-approval\n- **CI result:** pending\n"
        for call in ("pr view", "api graphql", "pr checks"):
            scenario = {"checks": GREEN, "body": body, "errors": [{"call": call, "stderr": "HTTP 502", "times": 3}]}
            self.assertIn("MERGED abc1234", self.watch(scenario).stdout, call)
            del scenario["errors"][0]["times"]
            out = self.watch(scenario)
            self.assertEqual(out.returncode, 1, call)
            self.assertIn("NOT MERGED - could not read", out.stdout, call)
            self.assertIn("HTTP 502", out.stdout, call)
            self.assertEqual(self.merge_calls(), [], call)

    def test_unknown_pr_is_not_retried(self):
        out = self.watch({"errors": [{"call": "pr view", "stderr": "GraphQL: Could not resolve to a PullRequest"}]})
        self.assertEqual(out.returncode, 1)
        self.assertIn("Could not resolve to a PullRequest", out.stdout)
        self.assertEqual(len(self.calls()), 1)

    def test_merge_race_is_retried_with_the_same_pinned_head(self):
        for text in ("GraphQL: Base branch was modified. Review and try the merge again.", "GraphQL: Merge already in progress"):
            out = self.watch({"checks": GREEN, "errors": [{"call": "pr merge", "stderr": text, "times": 2}]})
            self.assertIn("MERGED abc1234", out.stdout)
            self.assertEqual(len(self.merge_calls()), 3)
            self.assertTrue(all(c[-2:] == ["--match-head-commit", "deadbeef1111"] for c in self.merge_calls()))
        out = self.watch({"checks": GREEN, "errors": [{"call": "pr merge", "stderr": "Base branch was modified"}]})
        self.assertEqual(out.returncode, 1)
        self.assertEqual(len(self.merge_calls()), 5)

    def test_squash_method(self):
        self.watch({"checks": GREEN}, team={"method": "squash"})
        self.assertIn("--squash", self.merge_calls()[0])

    def test_missing_anchor_refuses_even_when_everything_else_passed(self):
        out = self.watch({"checks": [{"name": "pages", "bucket": "pass", "link": "u"}]})
        self.assertEqual(out.returncode, 1)
        self.assertIn("NOT MERGED - anchor check 'ci/anchor' never registered", out.stdout)
        self.assertEqual(self.merge_calls(), [])

    def test_cancelled_failed_or_pending_check_refuses(self):
        for bucket in ("cancel", "fail", "pending"):
            out = self.watch({"checks": GREEN + [{"name": "host-tests", "bucket": bucket, "link": "u9"}]})
            self.assertEqual(out.returncode, 1, bucket)
            self.assertIn(f"{bucket}\thost-tests\tu9", out.stdout)
            self.assertEqual(self.merge_calls(), [], bucket)

    def test_no_checks_at_all_refuses(self):
        out = self.watch({"checks": []}, team={"anchorCheck": None})
        self.assertEqual(out.returncode, 1)
        self.assertIn("no checks reported", out.stdout)

    def head_commit(self):
        """A commit in the test repository, whose SHA the fake PR then has as its head."""
        ident = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        with open(os.path.join(self.repo, ".git", "info", "exclude"), "w", encoding="utf-8") as fh:
            fh.write(".claude/\n")
        subprocess.run(["git", *ident, "commit", "-q", "--allow-empty", "-m", "feat: x"], cwd=self.repo, check=True)
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.repo, check=True, capture_output=True,
                              text=True).stdout.strip()

    def record(self, *args):
        env = dict(os.environ, HOME=self.home)
        return subprocess.run([sys.executable, "-I", QSTACK, *args], cwd=self.repo, env=env, capture_output=True, text=True)

    def watch_offline(self, head, team=None, **scenario):
        return self.watch({"checks": [], "view": {"headRefOid": head}, **scenario},
                          team={"anchorCheck": None, "onlineChecks": False, **(team or {})})

    def test_without_online_checks_a_verified_test_run_merges_at_once(self):
        head = self.head_commit()
        self.assertEqual(self.record("verify", "--kind", "test", "--", "true").returncode, 0)
        out = self.watch_offline(head)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("MERGED abc1234 (no online checks)", out.stdout)
        self.assertEqual(self.merge_calls()[0][-2:], ["--match-head-commit", head])
        self.assertEqual(sum(1 for c in self.calls() if c[:2] == ["api", "graphql"]), 1)

    def test_without_online_checks_refuses_a_head_without_a_verified_pass(self):
        head = self.head_commit()
        out = self.watch_offline(head)
        self.assertIn("missing required evidence", out.stdout)
        self.assertEqual(self.merge_calls(), [])

        self.assertEqual(self.record("evidence", "record", "--kind", "test", "--summary", "by hand").returncode, 0)
        self.assertIn("test=unverified", self.watch_offline(head).stdout)
        self.assertEqual(self.merge_calls(), [])

        self.assertNotEqual(self.record("verify", "--kind", "test", "--", "false").returncode, 0)
        self.assertIn("test=fail", self.watch_offline(head).stdout)
        self.assertEqual(self.merge_calls(), [])

        self.assertEqual(self.record("verify", "--kind", "test", "--", "true").returncode, 0)
        newer = self.head_commit_after()
        self.assertIn("missing required evidence", self.watch_offline(newer).stdout)
        self.assertEqual(self.merge_calls(), [])

    def head_commit_after(self):
        before = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.repo, capture_output=True, text=True).stdout.strip()
        with open(os.path.join(self.repo, "new.txt"), "w", encoding="utf-8") as fh:
            fh.write("x\n")
        subprocess.run(["git", "add", "new.txt"], cwd=self.repo, check=True)
        after = self.head_commit()
        self.assertNotEqual(before, after)
        return after

    def test_without_online_checks_holds_and_appearing_checks_still_decide(self):
        head = self.head_commit()
        self.assertEqual(self.record("verify", "--kind", "test", "--", "true").returncode, 0)
        out = self.watch_offline(head, files=["AGENTS.md"])
        self.assertIn("it changes paths the agent does not merge unreviewed: AGENTS.md", out.stdout)
        self.assertEqual(self.merge_calls(), [])

        for bucket in ("fail", "pending"):
            out = self.watch_offline(head, checks=[{"name": "pages", "bucket": bucket, "link": "u1"}])
            self.assertEqual(out.returncode, 1, bucket)
            self.assertIn(f"{bucket}\tpages", out.stdout)
            self.assertEqual(self.merge_calls(), [])

    def test_online_checks_switch_fails_closed(self):
        head = self.head_commit()
        self.assertEqual(self.record("verify", "--kind", "test", "--", "true").returncode, 0)
        for value in ("false", None, 0):
            out = self.watch_offline(head, team={"onlineChecks": value})
            self.assertEqual(out.returncode, 1, value)
            self.assertIn("no checks reported", out.stdout)
        out = self.watch_offline(head, team={"anchorCheck": "ci/anchor"})
        self.assertIn("anchor check 'ci/anchor' never registered", out.stdout)

    def test_self_approval_ci_line_says_no_online_checks_ran(self):
        head = self.head_commit()
        self.assertEqual(self.record("verify", "--kind", "test", "--", "true").returncode, 0)
        out = self.watch_offline(head, team={"selfApproval": RECORD},
                                 body="## High-risk self-approval\n- **CI result:** pending\n")
        self.assertIn("MERGED", out.stdout, out.stderr)
        with open(self.scenario + ".body", encoding="utf-8") as fh:
            self.assertIn("- **CI result:** no online checks run here;", fh.read())

    def test_conflicting_pr_refuses_before_watching(self):
        out = self.watch({"checks": GREEN, "view": {"mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY", "state": "OPEN"}})
        self.assertEqual(out.returncode, 1)
        self.assertIn("NOT MERGED - CONFLICTING", out.stdout)
        self.assertFalse(any(c[:2] == ["pr", "checks"] for c in self.calls()))

    def test_autonomy_off_reports_green_without_merging(self):
        out = self.watch({"checks": GREEN}, autonomy=False)
        self.assertEqual(out.returncode, 0)
        self.assertIn("GREEN", out.stdout)
        self.assertIn("autonomy.mergeOnGreen is off", out.stdout)
        self.assertEqual(self.merge_calls(), [])

    def write_personal(self, value, home=False):
        path = (os.path.join(self.home, ".claude", "qstack.json") if home
                else os.path.join(self.repo, ".claude", "qstack.local.json"))
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"autonomy": value}, fh)

    def run_qstack(self, *args):
        with open(self.scenario, "w", encoding="utf-8") as fh:
            json.dump({"checks": GREEN}, fh)
        for suffix in (".log", ".merged", ".body"):
            if os.path.exists(self.scenario + suffix):
                os.unlink(self.scenario + suffix)
        env = dict(os.environ, HOME=self.home, FAKE_GH=self.scenario, QSTACK_SLEEP_SCALE="0",
                   PATH=self.bin + os.pathsep + os.environ["PATH"])
        env.pop("QSTACK_USER_FILE", None)
        return subprocess.run([sys.executable, "-I", QSTACK, *args], cwd=self.repo, env=env,
                              capture_output=True, text=True)

    def test_merge_watch_switched_off_globally_or_for_one_project(self):
        self.watch({"checks": GREEN})  # writes the team file
        on, off = {"mergeWatch": True, "mergeOnGreen": True}, {"mergeWatch": False, "mergeOnGreen": True}
        for user, local, skipped in ((off, {}, True), (on, off, True), (off, on, False)):
            self.write_personal(user, home=True)
            self.write_personal(local)
            out = self.run_qstack("merge-watch", "42")
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertEqual("SKIPPED - autonomy.mergeWatch is off" in out.stdout, skipped, out.stdout)
            self.assertEqual(os.path.exists(self.scenario + ".log"), not skipped)  # no gh call at all
            self.assertEqual("MERGED abc1234" in out.stdout, not skipped, out.stdout)

    def test_merge_watch_off_skips_every_unapproved_form_and_bad_values(self):
        self.watch({"checks": GREEN})
        for value in (False, None, "true", 1):
            self.write_personal({"mergeWatch": value, "mergeOnGreen": True, "unattendedMerge": True})
            for args in ((), ("--no-merge",), ("--unattended",)):
                out = self.run_qstack("merge-watch", "42", *args)
                self.assertIn("SKIPPED", out.stdout, (value, args))
                self.assertFalse(os.path.exists(self.scenario + ".log"), (value, args))
        self.assertEqual(self.run_qstack("merge-watch").returncode, 2)

    def test_merge_watch_off_still_gates_an_approved_pr(self):
        self.watch({"checks": GREEN})
        self.write_personal({"mergeWatch": False})
        for args in (("--approved",), ("--approved-head", "deadbeef1111")):
            self.assertIn("MERGED abc1234", self.run_qstack("merge-watch", "42", *args).stdout, args)
        self.watch({"checks": GREEN}, team={"agentMerge": "never"})
        self.write_personal({"mergeWatch": False})
        out = self.run_qstack("merge-watch", "42", "--approved")
        self.assertIn("merge.agentMerge is 'never'", out.stdout)
        self.assertEqual(self.merge_calls(), [])

    def test_merge_watch_off_reaches_config_session_context_and_doctor(self):
        self.watch({"checks": GREEN})
        self.assertNotIn("mergeWatch", self.run_qstack("session-context").stdout)
        self.write_personal({"mergeWatch": False, "mergeOnGreen": True, "unattendedMerge": True})
        autonomy = json.loads(self.run_qstack("config", "autonomy").stdout)["autonomy"]
        self.assertFalse(autonomy["mergeOnGreen"] or autonomy["unattendedMerge"])
        context = self.run_qstack("session-context").stdout
        self.assertIn("**Merge watch:** off", context)
        self.assertIn("On: none.", context)
        self.write_personal({"mergeWatch": "off"})
        self.assertIn("FAIL  autonomy.mergeWatch = 'off'", self.run_qstack("doctor").stdout)

    def test_one_file_that_contradicts_itself_is_reported(self):
        self.watch({"checks": GREEN})
        self.write_personal({"mergeWatch": False, "mergeOnGreen": True})
        note = "mergeOnGreen = true has no effect while the same file sets mergeWatch to false"
        self.assertIn(note, self.run_qstack("doctor").stdout)
        self.assertIn("`mergeOnGreen` to true, which has no effect", self.run_qstack("session-context").stdout)

        # A switch for every project with the watch off in one of them is a choice, not a mistake.
        self.write_personal({"mergeOnGreen": True}, home=True)
        self.write_personal({"mergeWatch": False})
        self.assertNotIn("has no effect", self.run_qstack("doctor").stdout)
        self.assertNotIn("has no effect", self.run_qstack("session-context").stdout)

        # The project's file wins, so a contradiction in the global one does not matter here.
        self.write_personal({"mergeWatch": False, "mergeOnGreen": True}, home=True)
        self.write_personal({"mergeWatch": True})
        self.assertNotIn("has no effect", self.run_qstack("doctor").stdout)

    def test_approved_stands_in_for_the_switch_but_not_for_the_team_cap(self):
        self.watch({"checks": GREEN}, autonomy=False, args=("--approved",))
        self.assertEqual(len(self.merge_calls()), 1)
        out = self.watch({"checks": GREEN}, team={"agentMerge": "never"}, args=("--approved",))
        self.assertIn("merge.agentMerge is 'never'", out.stdout)
        self.assertEqual(self.merge_calls(), [])

    def test_no_merge_flag(self):
        out = self.watch({"checks": GREEN}, args=("--no-merge",))
        self.assertIn("--no-merge was passed", out.stdout)
        self.assertEqual(self.merge_calls(), [])

    def test_held_path_is_never_merged(self):
        out = self.watch({"checks": GREEN, "files": ["src/app.ts", ".claude/rules/api.md", "old/CLAUDE.md"]}, args=("--approved",))
        self.assertEqual(out.returncode, 0)
        self.assertIn("not merged: it changes paths the agent does not merge unreviewed: .claude/rules/api.md, old/CLAUDE.md", out.stdout)
        self.assertEqual(self.merge_calls(), [])

    HELD = {"checks": GREEN, "files": ["src/app.ts", ".claude/rules/api.md"]}

    def test_held_pr_names_the_command_for_an_approved_commit(self):
        command = "qstack merge-watch 42 --approved-head deadbeef1111"
        self.assertIn(command, self.watch(self.HELD).stdout)
        self.assertIn(command, self.watch(self.HELD, args=("--no-merge",)).stdout)
        self.assertNotIn("--approved-head", self.watch(self.HELD, team={"agentMerge": "never"}).stdout)
        self.assertNotIn("--approved-head", self.watch({"checks": GREEN}, args=("--no-merge",)).stdout)

    def test_approved_head_merges_a_held_pr_at_that_commit(self):
        out = self.watch(self.HELD, autonomy=False, args=("--approved-head", "DEADBEEF1111"))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("MERGED abc1234", out.stdout)
        self.assertIn("Held paths merged on the developer's approval: .claude/rules/api.md", out.stdout)
        self.assertEqual(self.merge_calls()[0][-2:], ["--match-head-commit", "deadbeef1111"])
        with open(os.path.join(self.home, ".claude", "qstack", "events.jsonl"), encoding="utf-8") as fh:
            result = [json.loads(line) for line in fh if "merge_watch.result" in line][-1]
        self.assertEqual(result["data"]["heldApproved"], [".claude/rules/api.md"])

    def test_approved_head_refuses_any_other_commit(self):
        out = self.watch(self.HELD, args=("--approved-head", "aaaaaaaaaaaa"))
        self.assertEqual(out.returncode, 1)
        self.assertIn("the new commit needs their approval", out.stdout)
        self.assertEqual(self.merge_calls(), [])
        pushed = self.watch(dict(self.HELD, headAfterChecks="bbbb2222"), args=("--approved-head", "deadbeef1111"))
        self.assertEqual(pushed.returncode, 1)
        self.assertIn("PR head changed while watching checks", pushed.stdout)
        self.assertEqual(self.merge_calls(), [])

    def test_approved_head_lifts_no_other_gate(self):
        approved = ("--approved-head", "deadbeef1111")
        red = [dict(GREEN[0]), {"name": "build", "bucket": "fail", "link": "u2"}]
        for scenario, team, text in (
            (dict(self.HELD, checks=red), None, "a check is not pass/skipping"),
            (dict(self.HELD, files=[]), None, "could not be listed"),
            (self.HELD, {"agentMerge": "never"}, "merge.agentMerge is 'never'"),
            (self.HELD, {"requireEvidence": ["test"]}, "missing required evidence"),
            (dict(self.HELD, files=[".claude/rules/api.md", ".github/ci.yml"]), HIGH_RISK_TEAM, "self-approval record"),
        ):
            out = self.watch(scenario, team=team, args=approved)
            self.assertIn(text, out.stdout)
            self.assertEqual(self.merge_calls(), [], text)

    def test_help_explains_the_options_without_calling_gh(self):
        env = dict(os.environ, HOME=self.home, FAKE_GH=self.scenario, PATH=self.bin + os.pathsep + os.environ["PATH"])
        for command, texts in (("merge-watch", ("--approved-head <sha>", "exit 1")), ("hold-check", ("--stdin", "exit 2"))):
            for flag in ("--help", "-h"):
                out = subprocess.run([sys.executable, "-I", QSTACK, command, flag], cwd=self.repo, env=env,
                                     capture_output=True, text=True)
                self.assertEqual((out.returncode, out.stderr), (0, ""))
                for text in texts:
                    self.assertIn(text, out.stdout)
        self.assertFalse(os.path.exists(self.scenario + ".log"))

    def test_approved_head_usage_errors(self):
        for args in (("--approved-head",), ("--approved-head", "main"), ("--approved-head", "deadbee"),
                     ("--approved-head", "deadbeef1111", "--unattended"), ("--approved-head", "deadbeef1111", "--no-merge")):
            out = self.watch(self.HELD, args=args)
            self.assertEqual(out.returncode, 2, args)
            self.assertIn("--approved-head", out.stderr)
            self.assertFalse(os.path.exists(self.scenario + ".log"), args)

    def test_unlisted_files_hold_the_merge(self):
        out = self.watch({"checks": GREEN, "files": []})
        self.assertIn("could not be listed", out.stdout)
        self.assertEqual(self.merge_calls(), [])

    def test_self_approval_record_gets_its_ci_line_before_the_merge(self):
        body = "## Summary\nx\n\n## High-risk self-approval\n- **Trigger:** .github/**\n- **CI result:** pending\n- **Statement:** I approve.\n"
        out = self.watch({"checks": GREEN, "body": body}, team={"selfApproval": RECORD})
        self.assertIn("MERGED", out.stdout)
        with open(self.scenario + ".body", encoding="utf-8") as fh:
            edited = fh.read()
        self.assertIn("- **CI result:** every check pass or skipping (pass=2, skipping=1), read from `gh pr checks` before the merge.", edited)
        self.assertNotIn("pending", edited)
        order = [c[1] for c in self.calls() if c[0] == "pr" and c[1] in ("edit", "merge")]
        self.assertEqual(order, ["edit", "merge"])

    def test_self_approval_record_without_a_ci_line_refuses(self):
        out = self.watch({"checks": GREEN, "body": "## High-risk self-approval\n- **Trigger:** x\n"}, team={"selfApproval": RECORD})
        self.assertEqual(out.returncode, 1)
        self.assertIn("NOT MERGED - the self-approval record has no", out.stdout)
        self.assertEqual(self.merge_calls(), [])

    def test_record_still_inside_the_template_comment_does_not_count(self):
        body = "## Summary\n<!--\n## High-risk self-approval\n- **CI result:** pending\n-->\n"
        out = self.watch({"checks": GREEN, "body": body}, team={"selfApproval": RECORD})
        self.assertIn("MERGED", out.stdout)
        self.assertFalse(os.path.exists(self.scenario + ".body"))

    def test_branch_cleanup_failure_after_a_landed_merge_is_still_merged(self):
        out = self.watch({"checks": GREEN, "branchCleanupFails": True})
        self.assertEqual(out.returncode, 0)
        self.assertIn("MERGED abc1234", out.stdout)
        self.assertIn("Do not re-run the merge", out.stdout)

    def test_failed_merge_is_reported(self):
        out = self.watch({"checks": GREEN, "mergeFails": True})
        self.assertEqual(out.returncode, 1)
        self.assertIn("NOT MERGED - `gh pr merge` failed: merge refused", out.stdout)

    def test_high_risk_path_without_self_approval_section_holds(self):
        for body in (
            "## Summary\nordinary change\n",
            "## Summary\n<!--\n## High-risk self-approval\n- **CI result:** pending\n- **Author's statement:** ok\n-->\n",
        ):
            out = self.watch({"checks": GREEN, "files": [".github/workflows/ci.yml"], "body": body}, team=HIGH_RISK_TEAM)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertIn("GREEN", out.stdout)
            self.assertIn("without a '## High-risk self-approval' self-approval record", out.stdout)
            self.assertEqual(self.merge_calls(), [])
            self.assertFalse(os.path.exists(self.scenario + ".body"))

    def test_high_risk_path_with_missing_empty_or_pending_statement_holds(self):
        bad_bodies = (
            "## High-risk self-approval\n- **Trigger:** .github/**\n- **CI result:** pending\n",
            "## High-risk self-approval\n- **CI result:** pending\n- **Author's statement:**   \n",
            "## High-risk self-approval\n- **CI result:** pending\n- **Author's statement:** _pending_\n",
            "## High-risk self-approval\n- **CI result:** pending\n- **Author's statement:** <insert statement>\n",
            "## High-risk self-approval\n- **CI result:** pending\n- **Author's statement:** [TBD]\n",
            "## High-risk self-approval\n- **CI result:** pending\n- **Author's statement:** that the change is approved to merge. The author writes or confirms it; an agent never writes it on its own (§6.5)\n",
        )
        for body in bad_bodies:
            out = self.watch({"checks": GREEN, "files": [".github/workflows/ci.yml"], "body": body}, team=HIGH_RISK_TEAM)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertIn("GREEN", out.stdout)
            self.assertIn("missing a non-empty '- **Author's statement:**' author statement", out.stdout)
            self.assertEqual(self.merge_calls(), [])
            self.assertFalse(os.path.exists(self.scenario + ".body"))

    def test_high_risk_path_with_valid_self_approval_fills_ci_and_merges(self):
        body = (
            "## Summary\nCI update\n\n"
            "## High-risk self-approval\n"
            "- **Trigger:** .github/**\n"
            "- **CI result:** pending\n"
            "- **Author's statement:** Approved to merge. — Jack\n"
        )
        out = self.watch({"checks": GREEN, "files": [".github/workflows/ci.yml"], "body": body}, team=HIGH_RISK_TEAM)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("MERGED", out.stdout)
        with open(self.scenario + ".body", encoding="utf-8") as fh:
            edited = fh.read()
        self.assertIn("- **CI result:** every check pass or skipping", edited)
        self.assertEqual(len(self.merge_calls()), 1)

    def test_self_approval_with_empty_statement_holds_even_without_high_risk_path(self):
        body = (
            "## High-risk self-approval\n"
            "- **Trigger:** destructive migration\n"
            "- **CI result:** pending\n"
            "- **Author's statement:** \n"
        )
        out = self.watch({"checks": GREEN, "files": ["apps/api/Migrations/001.cs"], "body": body}, team=HIGH_RISK_TEAM)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("GREEN", out.stdout)
        self.assertIn("missing a non-empty '- **Author's statement:**' author statement", out.stdout)
        self.assertEqual(self.merge_calls(), [])
        self.assertFalse(os.path.exists(self.scenario + ".body"))

    def test_high_risk_path_without_self_approval_config_holds(self):
        out = self.watch(
            {"checks": GREEN, "files": [".github/workflows/ci.yml"]},
            team={"highRiskPaths": ["^\\.github/"], "selfApproval": None},
        )
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("GREEN", out.stdout)
        self.assertIn("merge.selfApproval is not configured", out.stdout)
        self.assertEqual(self.merge_calls(), [])

    def test_require_evidence_holds_until_matching_head_passes(self):
        team = {"requireEvidence": ["review", "test"]}
        # Missing evidence for PR head deadbeef1111 holds cleanly.
        out = self.watch({"checks": GREEN, "view": {"headRefOid": "deadbeef1111"}}, team=team)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("GREEN", out.stdout)
        self.assertIn("missing required evidence for deadbeef1111: review, test", out.stdout)
        self.assertEqual(self.merge_calls(), [])

        env = dict(os.environ, HOME=self.home)
        rec = lambda args: subprocess.run(
            [sys.executable, "-I", QSTACK, "evidence", "record", *args],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        # Stale SHA does not unblock deadbeef1111.
        rec(["--sha", "aaaa1111", "--kind", "review", "--summary", "ok"])
        rec(["--sha", "aaaa1111", "--kind", "test", "--summary", "ok"])
        # Latest failed test for deadbeef1111 still holds.
        rec(["--sha", "deadbeef1111", "--kind", "review", "--summary", "lgtm"])
        rec(["--sha", "deadbeef1111", "--kind", "test", "--status", "fail", "--summary", "unit failed"])
        out = self.watch({"checks": GREEN, "view": {"headRefOid": "deadbeef1111"}}, team=team)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("test=fail", out.stdout)
        self.assertEqual(self.merge_calls(), [])

        # Recording a fresh pass for test on deadbeef1111 satisfies the gate and merges.
        rec(["--sha", "deadbeef1111", "--kind", "test", "--status", "pass", "--summary", "unit passed"])
        out = self.watch({"checks": GREEN, "view": {"headRefOid": "deadbeef1111"}}, team=team)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("MERGED", out.stdout)
        self.assertEqual(len(self.merge_calls()), 1)

    def test_merge_watch_passes_repo_flag_rejects_unattended_approved_and_scopes_self_approval_ci_line(self):
        # 1. --unattended cannot be combined with --approved (usage error exit 2).
        bad = self.watch({"checks": GREEN}, args=("--unattended", "--approved"))
        self.assertEqual(bad.returncode, 2)
        self.assertIn("--unattended cannot be combined with --approved", bad.stderr)

        # 2. strictRepo=True verifies every `gh pr view/checks/edit/merge` passes `--repo acme/widgets`,
        #    AND CI-line replacement updates ONLY the visible line inside `## High-risk self-approval`,
        #    leaving an earlier HTML comment template untouched.
        body = (
            "## Summary\n"
            "<!-- Template example:\n"
            "- **CI result:** DO NOT TOUCH COMMENT\n"
            "-->\n"
            "- **CI result:** unrelated earlier section line\n\n"
            "## High-risk self-approval\n"
            "- **Trigger:** .github/workflows/ci.yml\n"
            "<!-- - **CI result:** commented inside section -->\n"
            "- **CI result:** pending\n"
            "- **Author's statement:** Approved for CI workflow update.\n"
        )
        out = self.watch(
            {"strictRepo": True, "repo": "acme/widgets", "checks": GREEN, "files": [".github/workflows/ci.yml"], "body": body},
            team=HIGH_RISK_TEAM,
        )
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("MERGED", out.stdout)
        with open(self.scenario + ".body", encoding="utf-8") as fh:
            edited = fh.read()
        self.assertIn("- **CI result:** DO NOT TOUCH COMMENT", edited)
        self.assertIn("- **CI result:** unrelated earlier section line", edited)
        self.assertIn("<!-- - **CI result:** commented inside section -->", edited)
        self.assertIn("- **CI result:** every check pass or skipping", edited)
        self.assertNotIn("- **CI result:** pending", edited)


class SprintNameTest(unittest.TestCase):
    def name(self, day, **over):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        import importlib.machinery
        import importlib.util
        import datetime
        loader = importlib.machinery.SourceFileLoader("qstack_cli", QSTACK)
        spec = importlib.util.spec_from_loader("qstack_cli", loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        sprint = {"weeks": 2, "startParity": "odd", "format": "Sprint {year}-W{start:02d}-W{end:02d}"}
        sprint.update(over)
        return module.sprint_name(sprint, datetime.date.fromisoformat(day))

    def test_two_week_sprints_start_on_odd_iso_weeks(self):
        self.assertEqual(self.name("2026-11-19"), "Sprint 2026-W47-W48")  # ISO week 47
        self.assertEqual(self.name("2026-11-26"), "Sprint 2026-W47-W48")  # ISO week 48
        self.assertEqual(self.name("2026-04-08"), "Sprint 2026-W15-W16")  # ISO week 15

    def test_last_sprint_of_a_53_week_year_is_cut_at_the_year_end(self):
        self.assertEqual(self.name("2026-12-30"), "Sprint 2026-W53-W53")  # 2026 has 53 ISO weeks

    def test_even_parity_and_other_lengths(self):
        self.assertEqual(self.name("2026-11-19", startParity="even"), "Sprint 2026-W46-W47")
        self.assertEqual(self.name("2026-11-19", weeks=1), "Sprint 2026-W47-W47")
        self.assertEqual(self.name("2026-01-01", startParity="even"), "Sprint 2025-W52-W52")  # ISO week 1, before the first even sprint


if __name__ == "__main__":
    unittest.main()
