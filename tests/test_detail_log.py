"""Tests for lib/detail_log.py: the `pace.detailLog` switch, what it records and leaves out, and `qstack log`."""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
QSTACK = os.path.join(ROOT, "bin", "qstack")
sys.path.insert(0, ROOT)

from lib.detail_log import loggable_args  # noqa: E402
from lib.events import looks_like_same_problem  # noqa: E402


class DetailLogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = os.path.realpath(tmp.name)
        self.home, self.repo, self.bin = (os.path.join(base, d) for d in ("home", "repo", "bin"))
        for d in (self.home, os.path.join(self.repo, ".claude"), self.bin):
            os.makedirs(d)
        gh = os.path.join(self.bin, "gh")
        shutil.copy(os.path.join(ROOT, "tests", "fake_gh.py"), gh)
        os.chmod(gh, 0o755)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.repo, check=True)
        self.log_path = os.path.join(base, "events.jsonl")
        self.scenario = os.path.join(base, "scenario.json")
        self.write(os.path.join(self.repo, ".claude", "qstack.json"), {
            "version": 1, "repo": {"slug": "acme/widgets", "defaultBranch": "main"}, "merge": {"anchorCheck": "ci/anchor"}})
        self.write(self.scenario, {})
        self.switch(True)

    def write(self, path, data):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def switch(self, on):
        self.write(os.path.join(self.repo, ".claude", "qstack.local.json"),
                   {"pace": {"detailLog": on}, "autonomy": {"mergeOnGreen": True}})

    def run_qstack(self, *args, **extra_env):
        env = dict(os.environ, HOME=self.home, PATH=self.bin + os.pathsep + os.environ["PATH"], FAKE_GH=self.scenario,
                   QSTACK_SLEEP_SCALE="0", QSTACK_EVENT_LOG=self.log_path, QSTACK_RUNTIME="claude",
                   CLAUDE_CODE_SESSION_ID="session-1", **extra_env)
        return subprocess.run([sys.executable, "-I", QSTACK, *args], cwd=self.repo, env=env, capture_output=True, text=True)

    def events(self, name=None):
        if not os.path.exists(self.log_path):
            return []
        with open(self.log_path, encoding="utf-8") as fh:
            items = [json.loads(line) for line in fh]
        return [e for e in items if name in (None, e["event"])]

    def test_off_records_nothing_and_adds_no_rule(self):
        self.switch(False)
        self.run_qstack("get", "repo.slug")
        self.assertNotIn("Detailed log", self.run_qstack("session-context").stdout)
        self.assertEqual(self.events(), [])

    def test_on_adds_the_rule_to_the_session(self):
        text = self.run_qstack("session-context").stdout
        self.assertIn("## Detailed log", text)
        self.assertNotIn("{{", text)
        self.assertLess(len(text), 10000)

    def test_successful_command_keeps_no_output(self):
        out = self.run_qstack("get", "repo.slug")
        self.assertEqual(out.stdout, "acme/widgets\n")
        event = self.events("command.run")[0]
        self.assertEqual((event["data"]["command"], event["data"]["exitCode"], event["data"]["output"]), ("get", 0, None))
        self.assertEqual((event["run"]["session"], event["run"]["runtime"]), ("session-1", "claude"))
        self.assertTrue(event["run"]["version"])
        self.assertEqual(stat.S_IMODE(os.stat(self.log_path).st_mode), 0o600)

    def test_failed_command_keeps_the_end_of_its_output(self):
        out = self.run_qstack("get", "no.such.key")
        data = self.events("command.run")[0]["data"]
        self.assertEqual((out.returncode, data["exitCode"]), (1, 1))
        self.assertIn("no.such.key", out.stderr)
        self.assertIn("no.such.key", data["output"])

    def test_verify_output_is_never_kept(self):
        subprocess.run(["git", "add", "-A"], cwd=self.repo, check=True)
        subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                        "commit", "-q", "-m", "chore: setup"], cwd=self.repo, check=True)
        out = self.run_qstack("verify", "--kind", "test", "--", sys.executable, "-c", "print('project secret'); raise SystemExit(3)")
        self.assertIn("project secret", out.stdout + out.stderr)
        data = self.events("command.run")[0]["data"]
        self.assertEqual((data["exitCode"] != 0, data["output"]), (True, None))

    def test_args_leave_out_values(self):
        self.assertEqual(
            loggable_args(["task", "note", "--body", "private words", "--issue", "12", "--key=secret", "--", "rm", "x"]),
            ["task", "note", "--body", "--issue", "12", "--key"])

    def test_merge_watch_logs_start_retries_and_checks(self):
        checks = [{"name": "ci/anchor", "bucket": "pass", "link": "u"}, {"name": "lint", "bucket": "fail", "link": "u"}]
        running = [{"name": "ci/anchor", "bucket": "pending", "link": "u"}]
        self.write(self.scenario, {"checks": checks, "polls": [{"checks": running}, {"checks": checks}],
                                   "errors": [{"call": "pr view", "stderr": "API rate limit exceeded", "times": 1}]})
        self.assertEqual(self.run_qstack("merge-watch", "42").returncode, 1)
        run_ids = {e["run"]["id"] for e in self.events()}
        self.assertEqual(len(run_ids), 1)
        self.assertEqual([e["event"] for e in self.events()],
                         ["command.start", "gh.retry", "merge_watch.result", "command.run"])
        self.assertIn("rate limit", self.events("gh.retry")[0]["data"]["error"])
        result = self.events("merge_watch.result")[0]["data"]
        self.assertEqual((result["polls"], result["lastPending"], result["failedChecks"]), (2, ["ci/anchor"], ["lint"]))
        text = self.run_qstack("stats").stdout
        self.assertIn("merge-watch: runs=1 nonzero=1", text)
        self.assertIn("rate-limit=1", text)
        self.assertNotIn("No result:", text)

    def test_stats_show_a_command_that_never_ended(self):
        self.run_qstack("get", "repo.slug")
        event = dict(self.events()[0], event="command.start", data={"command": "merge-watch"}, run={"id": "killed"})
        with open(self.log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event) + "\n")
        self.assertIn("No result:      1x merge-watch", self.run_qstack("stats").stdout)

    def test_log_records_a_problem_and_stats_list_it(self):
        out = self.run_qstack("log", "--where", "merge-watch", "--problem", "waited twice", "--cause", "rate limit",
                              "--fix", "ran it again", "--minutes", "5")
        self.assertEqual((out.returncode, out.stdout), (0, "logged\n"))
        self.assertEqual([e["event"] for e in self.events()], ["problem.logged"])
        self.assertEqual(self.events()[0]["data"]["minutes"], 5)
        self.assertIn("[merge-watch] waited twice -> ran it again", self.run_qstack("stats").stdout)

    def log_problem(self, where, problem):
        return self.run_qstack("log", "--where", where, "--problem", problem, "--fix", "open").stdout

    def test_log_names_a_repeat_and_stats_group_it(self):
        self.assertEqual(self.log_problem("qstack worker-rules", "crashes with AttributeError in render_tests"), "logged\n")
        # The same place with another problem is not a repeat.
        self.assertEqual(self.log_problem("qstack worker-rules", "prints the wrong path"), "logged\n")
        out = self.log_problem("worker-rules in the api repo", "AttributeError from render_tests, no rules file")
        self.assertIn("Similar entries in the last 30 days: 1.", out)
        self.assertIn("[qstack worker-rules] crashes with AttributeError in render_tests -> open", out)
        self.assertIn("one more note will not stop it", out)
        groups = json.loads(self.run_qstack("stats", "--json").stdout)["repeatedProblems"]
        self.assertEqual([len(group) for group in groups], [2])
        self.assertIn("    - 2x, ", self.run_qstack("stats").stdout.split("Repeated problems")[1])

    def test_a_repeat_in_another_repository_counts_and_an_old_one_does_not(self):
        self.log_problem("merge-watch", "waited without end for missing checks")
        event = self.events()[0]
        with open(self.log_path, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(event, repo="acme/other")) + "\n")
            fh.write(json.dumps(dict(event, ts="2020-01-01T00:00:00Z")) + "\n")
            fh.write(json.dumps(dict(event, data=None)) + "\n")
        out = self.log_problem("merge-watch", "waited again, no checks came")
        self.assertIn("Similar entries in the last 30 days: 1.", out)
        self.assertIn("acme/other", out)

    def test_same_problem_worded_differently(self):
        def note(where, problem):
            return {"where": where, "problem": problem}

        hook = note("worktree pre-commit hook", "The first commit failed: secretlint did not know --no-gitignore")
        self.assertTrue(looks_like_same_problem(
            hook, note("git-commit step 1", "The pre-commit hook failed: secretlint rejected --no-gitignore.")))
        self.assertFalse(looks_like_same_problem(hook, note("merge-watch", "waited for checks that never came")))
        self.assertFalse(looks_like_same_problem(note("", ""), note("", "")))

    def test_log_refusals(self):
        self.assertEqual(self.run_qstack("log", "--where", "x", "--problem", "y").returncode, 2)
        self.assertEqual(self.run_qstack("log", "--where", "x", "--problem", " ", "--fix", "z").returncode, 2)
        self.log_path = ""
        out = self.run_qstack("log", "--where", "x", "--problem", "y", "--fix", "z")
        self.assertEqual(out.returncode, 1)
        self.assertIn("not logged", out.stderr)


if __name__ == "__main__":
    unittest.main()
