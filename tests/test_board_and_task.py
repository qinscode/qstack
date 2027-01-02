"""Tests for `qstack board-sync`, `qstack pull-main`, and `qstack task`."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
QSTACK = os.path.join(ROOT, "bin", "qstack")
GIT_ID = ["-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false"]

DEFAULT_BOARD = {
    "enabled": True,
    "number": 6,
    "statusField": "Status",
    "inProgress": "In Progress",
    "statusOrder": ["In Progress", "Todo", "Done"],
    "sprint": {
        "field": "Sprint",
        "weeks": 2,
        "startParity": "odd",
        "format": "Sprint {year}-W{start:02d}-W{end:02d}",
    },
}

DEFAULT_FIELDS = [
    {
        "id": "F_STATUS",
        "name": "Status",
        "type": "ProjectV2SingleSelectField",
        "options": [
            {"id": "OPT_TODO", "name": "Todo"},
            {"id": "OPT_PROG", "name": "In Progress"},
            {"id": "OPT_DONE", "name": "Done"},
        ],
    },
    {
        "id": "F_SPRINT",
        "name": "Sprint",
        "type": "ProjectV2SingleSelectField",
        "options": [
            {"id": "SP_45", "name": "Sprint 2026-W45-W46"},
            {"id": "SP_47", "name": "Sprint 2026-W47-W48"},
        ],
    },
]


def git(cwd, *args):
    return subprocess.run(["git", *GIT_ID, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class FakeGhRepoMixin:
    def init_repo_with_origin(self):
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
        os.makedirs(os.path.join(self.repo, ".claude"), exist_ok=True)
        with open(os.path.join(self.repo, "README.md"), "w", encoding="utf-8") as fh:
            fh.write("init\n")
        git(self.repo, "add", "README.md")
        git(self.repo, "commit", "-q", "-m", "init")
        git(self.repo, "push", "-q", "-u", "origin", "main")
        self.scenario = os.path.join(base, "scenario.json")

    def write_team(self, data, target_repo=None):
        cfg = {"version": 1, "repo": {"slug": "acme/widgets", "defaultBranch": "main"}}
        cfg.update(data)
        path = os.path.join(target_repo or self.repo, ".claude", "qstack.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)

    def run_qstack(self, args, scenario=None, cwd=None, stdin=None, extra_env=None):
        payload = dict(scenario or {})
        payload.setdefault("strictRepo", True)
        with open(self.scenario, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        log = self.scenario + ".log"
        if os.path.exists(log):
            os.unlink(log)
        env = dict(
            os.environ,
            HOME=self.home,
            FAKE_GH=self.scenario,
            PATH=self.bin + os.pathsep + os.environ["PATH"],
        )
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, "-I", QSTACK, *args],
            cwd=cwd or self.repo,
            env=env,
            input=stdin,
            capture_output=True,
            text=True,
        )

    def gh_calls(self):
        log = self.scenario + ".log"
        if not os.path.exists(log):
            return []
        with open(log, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]

    def item_updates(self):
        """(item id, option id) of every field value the batched board mutation sets."""
        calls = [c for c in self.gh_calls() if any("updateProjectV2ItemFieldValue" in tok for tok in c)]
        self.assertLessEqual(len(calls), 1)
        return re.findall(r'itemId: "([^"]+)".*?singleSelectOptionId: "([^"]+)"', calls[0][-1]) if calls else []

    def board_write_calls(self):
        writes = []
        for c in self.gh_calls():
            if c[:2] in (["project", "item-add"], ["project", "item-edit"]):
                writes.append(c)
            elif "graphql" in c and any("mutation" in tok for tok in c):
                writes.append(c)
        return writes


class BoardSyncTest(FakeGhRepoMixin, unittest.TestCase):
    def setUp(self):
        self.init_repo_with_origin()
        self.write_team({"board": DEFAULT_BOARD})

    def test_disabled_board_skips_without_calling_gh(self):
        self.write_team({"board": {"enabled": False}})
        out = self.run_qstack(["board-sync", "--issue", "42", "--pr", "99"])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("BOARD_SKIPPED", out.stdout)
        self.assertEqual(self.gh_calls(), [])

    def test_existing_sprint_syncs_issue_and_pr_in_one_update(self):
        scenario = {
            "projects": [{"number": 6, "title": "Main Board", "id": "PROJ_6", "closed": False}],
            "addedItems": {
                "https://github.com/acme/widgets/issues/42": "ITEM_ISSUE",
                "https://github.com/acme/widgets/pull/99": "ITEM_PR",
            },
            "fields": DEFAULT_FIELDS,
        }
        out = self.run_qstack(["board-sync", "--issue", "42", "--pr", "99", "--date", "2026-11-24"], scenario)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("Board: #6 Main Board | Status: In Progress | Sprint: Sprint 2026-W47-W48", out.stdout)
        self.assertNotIn("(created)", out.stdout)
        calls = self.gh_calls()
        self.assertTrue(any(c[:3] == ["project", "view", "6"] for c in calls))
        self.assertEqual(self.item_updates(), [
            ("ITEM_ISSUE", "OPT_PROG"), ("ITEM_ISSUE", "SP_47"), ("ITEM_PR", "OPT_PROG"), ("ITEM_PR", "SP_47")])

    def test_fails_when_the_board_update_reports_an_error_or_fields_are_cut_off(self):
        scenario = {
            "projects": [{"number": 6, "title": "Main Board", "id": "PROJ_6", "closed": False}],
            "fields": DEFAULT_FIELDS,
        }
        args = ["board-sync", "--issue", "42", "--date", "2026-11-24"]
        out = self.run_qstack(args, dict(scenario, itemUpdate={"errors": [{"message": "no access"}]}))
        self.assertEqual(out.returncode, 1)
        self.assertIn("no access", out.stderr)
        out = self.run_qstack(args, dict(scenario, fieldsTotalCount=101))
        self.assertEqual(out.returncode, 1)
        self.assertIn("of 101 fields", out.stderr)
        self.assertEqual(self.board_write_calls(), [])

    def test_explicit_project_number_and_more_than_30_fields(self):
        # Project #35 + Sprint field at position 35.
        extra_fields = [{"id": f"F_X_{i}", "name": f"Extra {i}", "type": "ProjectV2Field"} for i in range(1, 35)]
        fields = extra_fields + DEFAULT_FIELDS
        self.write_team({"board": dict(DEFAULT_BOARD, number=35)})
        scenario = {
            "projects": [{"number": 35, "title": "Board 35", "id": "PROJ_35", "closed": False}],
            "addedItems": {"https://github.com/acme/widgets/issues/42": "ITEM_ISSUE"},
            "fields": fields,
        }
        out = self.run_qstack(["board-sync", "--issue", "42", "--date", "2026-11-24"], scenario)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("Board: #35 Board 35", out.stdout)

    def test_missing_sprint_creates_option_preserving_exact_fields_and_quotes(self):
        scenario = {
            "projects": [{"number": 6, "title": "Main Board", "id": "PROJ_6", "closed": False}],
            "addedItems": {"https://github.com/acme/widgets/issues/42": "ITEM_ISSUE"},
            "fields": DEFAULT_FIELDS,
            "graphqlNode": {
                "data": {
                    "node": {
                        "id": "F_SPRINT",
                        "name": "Sprint",
                        "options": [
                            {"id": "SP_45", "name": "Sprint 2026-W45-W46", "color": "BLUE", "description": 'Old "quoted" desc'},
                            {"id": "SP_47", "name": "Sprint 2026-W47-W48", "color": "GREEN", "description": ""},
                        ],
                    }
                }
            },
            "graphqlMutation": {
                "data": {
                    "updateProjectV2Field": {
                        "projectV2Field": {
                            "options": [
                                {"id": "SP_45", "name": "Sprint 2026-W45-W46"},
                                {"id": "SP_47", "name": "Sprint 2026-W47-W48"},
                                {"id": "SP_49", "name": "Sprint 2026-W49-W50"},
                            ]
                        }
                    }
                }
            },
        }
        out = self.run_qstack(["board-sync", "--issue", "42", "--date", "2026-12-02"], scenario)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("Sprint: Sprint 2026-W49-W50 (created)", out.stdout)
        creations = [c for c in self.gh_calls() if any("updateProjectV2Field(" in tok for tok in c)]
        self.assertEqual(len(creations), 1)
        mutation_arg = creations[0][-1]
        self.assertIn('{id: "SP_45", name: "Sprint 2026-W45-W46", color: BLUE, description: "Old \\"quoted\\" desc"}', mutation_arg)
        self.assertIn('{id: "SP_47", name: "Sprint 2026-W47-W48", color: GREEN, description: ""}', mutation_arg)
        self.assertIn('{name: "Sprint 2026-W49-W50", color: GRAY, description: "Current sprint"}', mutation_arg)
        self.assertIn(("ITEM_ISSUE", "SP_49"), self.item_updates())

    def test_sprint_guards_refuse_with_zero_board_writes(self):
        base = {
            "projects": [{"number": 6, "title": "Main Board", "id": "PROJ_6", "closed": False}],
            "addedItems": {"https://github.com/acme/widgets/issues/42": "ITEM_ISSUE"},
            "fields": DEFAULT_FIELDS,
        }
        cases = [
            ("empty array", {"data": {"node": {"id": "F_SPRINT", "name": "Sprint", "options": []}}}, "returned 0 option(s), expected 2"),
            ("null node", {"data": {"node": None}}, "returned no options array"),
            (
                "missing id",
                {"data": {"node": {"options": [
                    {"id": "SP_45", "name": "Sprint 2026-W45-W46", "color": "BLUE", "description": ""},
                    {"id": "SP_OTHER", "name": "Sprint X", "color": "GRAY", "description": ""},
                ]}}},
                "missed existing option id(s): SP_47",
            ),
        ]
        for label, gql_node, expected_err in cases:
            out = self.run_qstack(["board-sync", "--issue", "42", "--date", "2026-12-02"], dict(base, graphqlNode=gql_node))
            self.assertEqual(out.returncode, 1, label)
            self.assertIn(expected_err, out.stderr, label)
            # Zero board mutations — not even item-add!
            self.assertEqual(self.board_write_calls(), [], label)


class PullMainTest(FakeGhRepoMixin, unittest.TestCase):
    def setUp(self):
        self.init_repo_with_origin()
        self.write_team({})
        self.peer = os.path.join(self.tmp.name, "peer")
        git(self.tmp.name, "clone", "-q", self.origin, self.peer)

    def push_remote_commit(self, filename="remote.txt", content="v1\n"):
        with open(os.path.join(self.peer, filename), "w", encoding="utf-8") as fh:
            fh.write(content)
        git(self.peer, "add", filename)
        git(self.peer, "commit", "-q", "-m", f"add {filename}")
        git(self.peer, "push", "-q", "origin", "main")
        return git(self.peer, "rev-parse", "HEAD")

    def test_clean_default_branch_fast_forwards_from_worktree(self):
        wt = os.path.join(self.tmp.name, "wt-topic")
        git(self.repo, "worktree", "add", "-q", "-b", "topic", wt)
        remote_sha = self.push_remote_commit()
        out = self.run_qstack(["pull-main"], cwd=wt)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("main fast-forwarded", out.stdout)
        self.assertIn("(1 commits)", out.stdout)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), remote_sha)

    def test_fast_forward_does_not_overwrite_ignored_local_file(self):
        with open(os.path.join(self.repo, ".gitignore"), "w", encoding="utf-8") as fh:
            fh.write("local-secret.json\n")
        git(self.repo, "add", ".gitignore")
        git(self.repo, "commit", "-q", "-m", "ignore local-secret.json")
        git(self.repo, "push", "-q", "origin", "main")
        git(self.peer, "pull", "-q", "--ff-only", "origin", "main")
        # Create ignored local file in main checkout.
        local_secret = os.path.join(self.repo, "local-secret.json")
        with open(local_secret, "w", encoding="utf-8") as fh:
            fh.write("MY_LOCAL_VALUE")
        # Incoming remote commit force-adds the same path.
        with open(os.path.join(self.peer, "local-secret.json"), "w", encoding="utf-8") as fh:
            fh.write("REMOTE_VALUE")
        git(self.peer, "add", "-f", "local-secret.json")
        git(self.peer, "commit", "-q", "-m", "track local-secret.json")
        git(self.peer, "push", "-q", "origin", "main")

        before = git(self.repo, "rev-parse", "HEAD")
        out = self.run_qstack(["pull-main"])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("not fast-forwarded, left untouched", out.stdout)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), before)
        with open(local_secret, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "MY_LOCAL_VALUE")

    def test_local_branch_named_origin_main_does_not_shadow_remote_ref(self):
        # Create a local branch literally named `origin/main` pointing at the old commit.
        git(self.repo, "branch", "origin/main")
        remote_sha = self.push_remote_commit()
        out = self.run_qstack(["pull-main"])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("main fast-forwarded", out.stdout)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), remote_sha)

    def test_dirty_default_branch_skips(self):
        before = git(self.repo, "rev-parse", "HEAD")
        self.push_remote_commit()
        with open(os.path.join(self.repo, "README.md"), "a", encoding="utf-8") as fh:
            fh.write("dirty\n")
        out = self.run_qstack(["pull-main"])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("uncommitted changes - skipped", out.stdout)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), before)

    def test_other_branch_updates_local_main_ref(self):
        git(self.repo, "checkout", "-q", "-b", "feature-x")
        remote_sha = self.push_remote_commit()
        out = self.run_qstack(["pull-main"])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("on 'feature-x'; local main fast-forwarded", out.stdout)
        self.assertEqual(git(self.repo, "rev-parse", "main"), remote_sha)
        self.assertEqual(git(self.repo, "branch", "--show-current"), "feature-x")

    def test_ahead_default_branch_left_untouched(self):
        with open(os.path.join(self.repo, "local.txt"), "w", encoding="utf-8") as fh:
            fh.write("ahead\n")
        git(self.repo, "add", "local.txt")
        git(self.repo, "commit", "-q", "-m", "local ahead")
        ahead_sha = git(self.repo, "rev-parse", "HEAD")
        out = self.run_qstack(["pull-main"])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("AHEAD", out.stdout)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), ahead_sha)

    def pull_with_failing_fetches(self, failures, message):
        """Run pull-main with a `git` whose first `failures` fetches fail with `message`; returns (result, fetches)."""
        count = os.path.join(self.tmp.name, "fetches")
        with open(os.path.join(self.bin, "git"), "w", encoding="utf-8") as fh:
            fh.write(f"""#!/bin/sh
if [ "$1" = fetch ]; then
  echo x >> "{count}"
  if [ "$(wc -l < "{count}")" -le {failures} ]; then echo "{message}" >&2; exit 1; fi
fi
exec "{shutil.which('git')}" "$@"
""")
        os.chmod(os.path.join(self.bin, "git"), 0o755)
        out = self.run_qstack(["pull-main"], extra_env={"QSTACK_SLEEP_SCALE": "0"})
        with open(count, encoding="utf-8") as fh:
            return out, len(fh.readlines())

    def test_fetch_is_repeated_after_another_session_moved_the_ref(self):
        sha = self.push_remote_commit()
        out, fetches = self.pull_with_failing_fetches(
            1, "error: fetching ref refs/remotes/origin/main failed: incorrect old value provided")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(fetches, 2)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), sha)

    def test_fetch_gives_up_after_three_tries(self):
        out, fetches = self.pull_with_failing_fetches(9, "error: cannot lock ref 'refs/remotes/origin/main'")
        self.assertEqual((out.returncode, fetches), (1, 3))
        self.assertIn("cannot lock ref", out.stderr)

    def test_other_fetch_failures_are_not_repeated(self):
        out, fetches = self.pull_with_failing_fetches(9, "fatal: could not read from remote repository")
        self.assertEqual((out.returncode, fetches), (1, 1))
        self.assertIn("could not read from remote", out.stderr)

    def test_diverged_default_branch_left_untouched(self):
        with open(os.path.join(self.repo, "local.txt"), "w", encoding="utf-8") as fh:
            fh.write("local\n")
        git(self.repo, "add", "local.txt")
        git(self.repo, "commit", "-q", "-m", "local diverge")
        local_sha = git(self.repo, "rev-parse", "HEAD")
        self.push_remote_commit("other.txt", "remote\n")
        out = self.run_qstack(["pull-main"])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("DIVERGED", out.stdout)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), local_sha)


class TaskCliTest(FakeGhRepoMixin, unittest.TestCase):
    def setUp(self):
        self.init_repo_with_origin()
        self.write_team({"board": DEFAULT_BOARD})

    def test_list_reads_custom_status_field_by_project_id_and_distinguishes_unset(self):
        self.write_team({"board": dict(DEFAULT_BOARD, statusField="Workflow", statusOrder=["Doing", "Backlog"])})
        scenario = {
            "projects": [
                {"number": 6, "title": "Board", "id": "PROJ_6", "closed": False},
                {"number": 9, "title": "Board", "id": "PROJ_9", "closed": False},  # duplicate title
            ],
            "graphqlSearchIssues": [
                {
                    "number": 20,
                    "title": "Backlog item",
                    "projectItems": [
                        {"projectId": "PROJ_9", "fields": {"Workflow": "Doing"}},  # wrong board, same title!
                        {"projectId": "PROJ_6", "fields": {"Workflow": "Backlog"}},
                    ],
                    "subIssuesSummary": {"completed": 1, "total": 3},
                },
                {
                    "number": 10,
                    "title": "Active item",
                    "projectItems": [{"projectId": "PROJ_6", "fields": {"Workflow": "Doing"}}],
                },
                {
                    "number": 25,
                    "title": "On board without status",
                    "projectItems": [{"projectId": "PROJ_6", "fields": {}}],
                },
                {
                    "number": 30,
                    "title": "Unboarded",
                    "projectItems": [],
                },
            ],
        }
        out = self.run_qstack(["task", "list", "--limit", "4"], scenario)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        lines = out.stdout.strip().splitlines()
        self.assertEqual(lines[0], "Doing (1)")
        self.assertEqual(lines[1], "  #10 Active item")
        self.assertEqual(lines[2], "Backlog (1)")
        self.assertEqual(lines[3], "  #20 Backlog item  [1/3 sub-issues done]")
        self.assertEqual(lines[4], "No status (1)")
        self.assertEqual(lines[5], "  #25 On board without status")
        self.assertEqual(lines[6], "Not on the board (1)")
        self.assertEqual(lines[7], "  #30 Unboarded")
        self.assertIn("reached --limit 4", lines[-1])

    def test_list_without_board_prints_ungrouped_with_repo_flag(self):
        self.write_team({"board": {"enabled": False}})
        scenario = {"issueList": [{"number": 5, "title": "Solo", "subIssuesSummary": {"completed": 0, "total": 0}}]}
        out = self.run_qstack(["task", "list"], scenario, extra_env={"GH_REPO": "acme/wrong"})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "#5 Solo")
        self.assertFalse(any(c[0] == "project" for c in self.gh_calls()))

    def test_start_creates_worktree_runs_local_files_and_reuses_next_time(self):
        os.makedirs(os.path.join(self.repo, "scripts"), exist_ok=True)
        script = os.path.join(self.repo, "scripts", "setup-local.sh")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write('#!/usr/bin/env bash\ntouch "$1/.local-marker"\n')
        git(self.repo, "add", "scripts/setup-local.sh")
        git(self.repo, "commit", "-q", "-m", "add setup script")
        git(self.repo, "push", "-q", "origin", "main")
        self.write_team({"board": DEFAULT_BOARD, "worktree": {"localFilesScript": "scripts/setup-local.sh"}})

        scenario = {
            "issues": {"42": {"number": 42, "state": "open", "title": "[Feature] 24 hour report"}},
            "projects": [{"number": 6, "title": "Main Board", "id": "PROJ_6", "closed": False}],
            "addedItems": {"https://github.com/acme/widgets/issues/42": "ITEM_42"},
            "fields": DEFAULT_FIELDS,
        }
        out = self.run_qstack(["task", "start", "#42"], scenario)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("Action: created", out.stdout)
        # Branch 42-24-hour-report must NOT be misclassified as an MM-DD date branch!
        wt = os.path.join(self.repo, ".worktree", "42-24-hour-report")
        self.assertTrue(os.path.isdir(wt))
        self.assertTrue(os.path.isfile(os.path.join(wt, ".local-marker")))
        # The last line sends the session on to the flow skill, by a path that exists.
        last = out.stdout.strip().splitlines()[-1]
        self.assertTrue(last.startswith("Next: do the work as a flow run."), last)
        self.assertTrue(os.path.isfile(last.split("Read ", 1)[1].split(" and go on", 1)[0]), last)

        # Re-running `task start 42` reuses it cleanly.
        out2 = self.run_qstack(["task", "start", "42"], scenario)
        self.assertEqual(out2.returncode, 0, out2.stdout + out2.stderr)
        self.assertIn("Action: reused", out2.stdout)

    def test_start_non_ascii_resume_and_slug_validation(self):
        self.write_team({"board": {"enabled": False}})
        scenario = {"issues": {"55": {"number": 55, "state": "open", "title": "修复中文标题"}}}
        # Multi-segment slug rejected.
        bad = self.run_qstack(["task", "start", "55", "--slug", "fix/widgets"], scenario)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("single path-free segment", bad.stderr)
        # Valid slug creates worktree.
        ok = self.run_qstack(["task", "start", "55", "--slug", "chinese-title"], scenario)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        # Resume WITHOUT --slug succeeds even though the title is non-ASCII!
        resumed = self.run_qstack(["task", "start", "55"], scenario)
        self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr)
        self.assertIn("Action: reused", resumed.stdout)

    def test_start_adopts_clean_desktop_worktree_and_preserves_branch_on_ignored_collision(self):
        self.write_team({"board": {"enabled": False}})
        with open(os.path.join(self.repo, ".gitignore"), "w", encoding="utf-8") as fh:
            fh.write("local.cfg\n")
        git(self.repo, "add", ".gitignore")
        git(self.repo, "commit", "-q", "-m", "ignore local.cfg")
        git(self.repo, "push", "-q", "origin", "main")

        wt = os.path.join(self.repo, ".claude", "worktrees", "happy-turing")
        os.makedirs(os.path.dirname(wt), exist_ok=True)
        git(self.repo, "worktree", "add", "-q", "-b", "claude/happy-turing", wt, "origin/main")
        with open(os.path.join(wt, "local.cfg"), "w", encoding="utf-8") as fh:
            fh.write("KEEP_LOCAL")

        # Remote commit adds local.cfg -> adoption merge must fail WITHOUT renaming branch or clobbering file!
        peer = os.path.join(self.tmp.name, "peer2")
        git(self.tmp.name, "clone", "-q", self.origin, peer)
        with open(os.path.join(peer, "local.cfg"), "w", encoding="utf-8") as fh:
            fh.write("REMOTE_CFG")
        git(peer, "add", "-f", "local.cfg")
        git(peer, "commit", "-q", "-m", "track local.cfg")
        git(peer, "push", "-q", "origin", "main")

        scenario = {"issues": {"43": {"number": 43, "state": "open", "title": "Adopt me"}}}
        collided = self.run_qstack(["task", "start", "43"], scenario, cwd=wt)
        self.assertEqual(collided.returncode, 1)
        self.assertEqual(git(wt, "branch", "--show-current"), "claude/happy-turing")
        with open(os.path.join(wt, "local.cfg"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "KEEP_LOCAL")

        # Removing the colliding local file lets adoption succeed cleanly.
        os.unlink(os.path.join(wt, "local.cfg"))
        ok = self.run_qstack(["task", "start", "43"], scenario, cwd=wt)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertIn("Action: adopted", ok.stdout)
        self.assertEqual(git(wt, "branch", "--show-current"), "43-adopt-me")

    def issue_42_branch(self, branch, keep_worktree=False):
        """A branch of issue 42 with one commit; returns the `prList` entry of a PR that merged that commit."""
        wt = os.path.join(self.repo, ".worktree", branch)
        git(self.repo, "worktree", "add", "-q", "--no-track", "-b", branch, wt, "origin/main")
        git(wt, "commit", "-q", "--allow-empty", "-m", "first part")
        sha = git(wt, "rev-parse", "HEAD")
        if not keep_worktree:
            git(self.repo, "worktree", "remove", wt)
        return {"number": 90, "state": "MERGED", "headRefName": branch, "headRefOid": sha}

    def start_42(self, *args, prs=(), **scenario):
        self.write_team({"board": {"enabled": False}})
        scenario = {"issues": {"42": {"number": 42, "state": "open", "title": "Date range"}}, "prList": list(prs), **scenario}
        return self.run_qstack(["task", "start", "42", *args], scenario)

    def assert_started(self, out, action, branch):
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn(f"Action: {action}\n", out.stdout)
        self.assertIn(f"   Branch: {branch}   ", out.stdout)

    def test_start_does_not_continue_a_merged_local_branch(self):
        pr = self.issue_42_branch("42-web")
        out = self.start_42(prs=[pr])
        self.assert_started(out, "created", "42-date-range")
        self.assertIn("Not continuing 42-web: PR #90 already merged it", out.stdout)

    def test_start_does_not_continue_the_worktree_of_a_merged_branch(self):
        pr = self.issue_42_branch("42-web", keep_worktree=True)
        self.assert_started(self.start_42(prs=[pr]), "created", "42-date-range")

    def test_start_does_not_continue_a_merged_remote_branch(self):
        pr = self.issue_42_branch("42-web")
        git(self.repo, "push", "-q", "origin", "42-web")
        git(self.repo, "branch", "-D", "42-web")
        self.assert_started(self.start_42(prs=[pr]), "created", "42-date-range")

    def test_start_continues_the_unmerged_branch_next_to_a_merged_one(self):
        pr = self.issue_42_branch("42-api")
        self.issue_42_branch("42-web")
        self.assert_started(self.start_42(prs=[pr]), "attached", "42-web")

    def test_start_continues_a_branch_with_new_commits_after_its_merge(self):
        pr = dict(self.issue_42_branch("42-web"), headRefOid=git(self.repo, "rev-parse", "origin/main"))
        self.assert_started(self.start_42(prs=[pr]), "attached", "42-web")

    def test_start_numbers_a_derived_name_that_a_merged_branch_still_holds(self):
        pr = self.issue_42_branch("42-date-range")
        self.assert_started(self.start_42(prs=[pr]), "created", "42-date-range-2")

    def test_start_refuses_an_explicit_slug_whose_branch_is_merged(self):
        pr = self.issue_42_branch("42-web")
        out = self.start_42("--slug", "web", prs=[pr])
        self.assertEqual(out.returncode, 1)
        self.assertIn("branch '42-web' is already merged; pass another --slug", out.stderr)

    def test_start_with_a_slug_continues_only_that_branch(self):
        self.issue_42_branch("42-web")
        self.assert_started(self.start_42("--slug", "api"), "created", "42-api")
        self.assert_started(self.start_42("--slug", "web"), "attached", "42-web")
        self.assert_started(self.start_42("--slug", "api"), "reused", "42-api")

    def test_start_stops_when_merged_prs_cannot_be_read(self):
        self.issue_42_branch("42-web")
        out = self.start_42(prListFails=True)
        self.assertEqual(out.returncode, 1)
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".worktree")) and os.listdir(os.path.join(self.repo, ".worktree")))

    def desktop_worktree(self, worktree_cfg):
        """A clean desktop-app worktree with an installed dependency folder, and the scenario to adopt it."""
        self.write_team({"board": {"enabled": False}, "worktree": worktree_cfg})
        with open(os.path.join(self.repo, ".gitignore"), "w", encoding="utf-8") as fh:
            fh.write("deps\n")
        git(self.repo, "add", ".gitignore", ".claude/qstack.json")
        git(self.repo, "commit", "-q", "-m", "team file")
        git(self.repo, "push", "-q", "origin", "main")
        wt = os.path.join(self.repo, ".claude", "worktrees", "happy-turing")
        git(self.repo, "worktree", "add", "-q", "-b", "claude/happy-turing", wt, "origin/main")
        return wt, {"issues": {"43": {"number": 43, "state": "open", "title": "Adopt me"}}}

    def app_worktree(self, branch, parent=(".claude", "worktrees")):
        """A worktree Claude Desktop made for a session, with its file in the git directory."""
        wt = os.path.join(self.repo, *parent, "happy-turing")
        git(self.repo, "worktree", "add", "-q", "--no-track", "-b", branch, wt, "origin/main")
        with open(os.path.join(git(wt, "rev-parse", "--absolute-git-dir"), "claude-desktop-worktree"), "w", encoding="utf-8"):
            pass
        return wt

    def start_42_in(self, cwd, *args):
        self.write_team({"board": {"enabled": False}})
        scenario = {"issues": {"42": {"number": 42, "state": "open", "title": "Date range"}}, "prList": []}
        return self.run_qstack(["task", "start", "42", *args], scenario, cwd=cwd)

    def test_start_adopts_an_app_made_worktree_outside_the_default_folder(self):
        wt = self.app_worktree("claude/happy-turing", parent=(".worktree",))
        self.assert_started(self.start_42_in(wt), "adopted", "42-date-range")
        self.assertEqual(git(wt, "branch", "--show-current"), "42-date-range")

    def test_start_marks_the_worktrees_it_makes_and_not_the_ones_it_adopts(self):
        def marked(wt):
            return os.path.exists(os.path.join(git(wt, "rev-parse", "--absolute-git-dir"), "qstack-worktree"))

        self.assert_started(self.start_42(), "created", "42-date-range")
        self.assertTrue(marked(os.path.join(self.repo, ".worktree", "42-date-range")))
        wt = self.app_worktree("claude/happy-turing")
        self.assert_started(self.start_42_in(wt, "--slug", "app"), "adopted", "42-app")
        self.assertFalse(marked(wt))

    def test_start_shortens_the_app_made_branch_of_its_own_worktree(self):
        wt = self.app_worktree("claude/42-web-2eb8f2")
        git(wt, "commit", "-q", "--allow-empty", "-m", "work")
        out = self.start_42_in(wt)
        self.assert_started(out, "reused", "42-web")
        self.assertIn("Renamed branch claude/42-web-2eb8f2 to 42-web", out.stdout)
        self.assertEqual(git(wt, "branch", "--show-current"), "42-web")

    def test_start_keeps_a_last_word_that_looks_like_the_app_suffix(self):
        wt = self.app_worktree("claude/42-add-facade")
        self.assert_started(self.start_42_in(wt), "reused", "42-add-facade")

    def test_start_with_a_slug_finds_the_app_made_branch(self):
        wt = self.app_worktree("claude/42-web-2eb8f2")
        self.assert_started(self.start_42_in(wt, "--slug", "web"), "reused", "42-web")

    def test_start_keeps_an_app_made_branch_that_is_on_origin(self):
        wt = self.app_worktree("claude/42-web-2eb8f2")
        git(wt, "push", "-q", "origin", "claude/42-web-2eb8f2")
        self.assert_started(self.start_42_in(wt), "reused", "claude/42-web-2eb8f2")

    def test_start_keeps_an_app_made_branch_whose_short_name_is_taken(self):
        self.issue_42_branch("42-web")
        wt = self.app_worktree("claude/42-web-2eb8f2")
        self.assert_started(self.start_42_in(wt), "reused", "claude/42-web-2eb8f2")

    def test_start_does_not_rename_the_branch_of_another_session(self):
        wt = self.app_worktree("claude/42-web-2eb8f2")
        self.assert_started(self.start_42_in(self.repo), "reused", "claude/42-web-2eb8f2")
        self.assertEqual(git(wt, "branch", "--show-current"), "claude/42-web-2eb8f2")

    def test_start_updates_dependencies_already_installed_in_the_worktree(self):
        wt, scenario = self.desktop_worktree({"installCommand": "echo new > deps/version", "depsProbe": "deps/version"})
        os.makedirs(os.path.join(wt, "deps"))
        version = os.path.join(wt, "deps", "version")
        for action in ("adopted", "reused"):
            with open(version, "w", encoding="utf-8") as fh:
                fh.write("old\n")
            out = self.run_qstack(["task", "start", "43"], scenario, cwd=wt)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertIn(f"Action: {action}", out.stdout)
            with open(version, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "new\n")

    def test_start_installs_nothing_where_nothing_was_installed(self):
        wt, scenario = self.desktop_worktree({"installCommand": "mkdir deps; touch deps/version", "depsProbe": "deps/version"})
        out = self.run_qstack(["task", "start", "43"], scenario, cwd=wt)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertNotIn("ependencies", out.stdout)
        self.assertFalse(os.path.exists(os.path.join(wt, "deps")))

    def test_start_reports_a_failed_dependency_update_and_still_succeeds(self):
        wt, scenario = self.desktop_worktree({"installCommand": "echo lockfile broken >&2; exit 3", "depsProbe": "deps"})
        os.makedirs(os.path.join(wt, "deps"))
        out = self.run_qstack(["task", "start", "43"], scenario, cwd=wt)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("Dependencies NOT updated", out.stdout)
        self.assertIn("lockfile broken", out.stdout)

    def test_start_leaves_a_linked_dependency_folder_alone(self):
        wt, scenario = self.desktop_worktree({"installCommand": "touch deps/changed", "depsProbe": "deps/version"})
        shared = os.path.join(self.tmp.name, "shared")
        os.makedirs(shared)
        with open(os.path.join(shared, "version"), "w", encoding="utf-8") as fh:
            fh.write("shared\n")
        os.symlink(shared, os.path.join(wt, "deps"))
        out = self.run_qstack(["task", "start", "43"], scenario, cwd=wt)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("is linked from another folder", out.stdout)
        self.assertEqual(os.listdir(shared), ["version"])

    def test_start_runs_the_trusted_install_command_not_the_branch_one(self):
        wt, scenario = self.desktop_worktree({"installCommand": "echo trusted > deps/by", "depsProbe": "deps"})
        os.makedirs(os.path.join(wt, "deps"))
        self.assertEqual(self.run_qstack(["task", "start", "43"], scenario, cwd=wt).returncode, 0)
        self.write_team({"board": {"enabled": False}, "worktree": {"installCommand": "echo branch > deps/by", "depsProbe": "deps"}},
                        target_repo=wt)
        self.assertEqual(self.run_qstack(["task", "start", "43"], scenario, cwd=wt).returncode, 0)
        with open(os.path.join(wt, "deps", "by"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "trusted\n")

    def update_deps(self, cwd):
        return self.run_qstack(["worktree", "update-deps"], cwd=cwd)

    def test_update_deps_updates_a_worktree_that_task_start_never_saw(self):
        wt, _ = self.desktop_worktree({"installCommand": "echo new > deps/version", "depsProbe": "deps/version"})
        os.makedirs(os.path.join(wt, "deps", "sub"))
        version = os.path.join(wt, "deps", "version")
        with open(version, "w", encoding="utf-8") as fh:
            fh.write("old\n")
        out = self.update_deps(os.path.join(wt, "deps", "sub"))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        with open(version, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "new\n")

    def test_update_deps_leaves_an_empty_worktree_and_the_main_checkout_alone(self):
        wt, _ = self.desktop_worktree({"installCommand": "touch installed", "depsProbe": "deps"})
        os.makedirs(os.path.join(self.repo, "deps"))
        for cwd, why in ((wt, "none are installed here"), (self.repo, "this is the main checkout")):
            out = self.update_deps(cwd)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertIn(why, out.stdout)
            self.assertFalse(os.path.exists(os.path.join(cwd, "installed")))

    def test_update_deps_fails_when_the_install_fails(self):
        wt, _ = self.desktop_worktree({"installCommand": "echo lockfile broken >&2; exit 3", "depsProbe": "deps"})
        os.makedirs(os.path.join(wt, "deps"))
        out = self.update_deps(wt)
        self.assertEqual(out.returncode, 1)
        self.assertIn("lockfile broken", out.stdout)

    def test_update_deps_refuses_a_linked_dependency_folder(self):
        wt, _ = self.desktop_worktree({"installCommand": "touch deps/changed", "depsProbe": "deps"})
        shared = os.path.join(self.tmp.name, "shared")
        os.makedirs(shared)
        os.symlink(shared, os.path.join(wt, "deps"))
        out = self.update_deps(wt)
        self.assertEqual(out.returncode, 1)
        self.assertIn("is linked from another folder", out.stdout)
        self.assertEqual(os.listdir(shared), [])

    def test_update_deps_outside_a_checkout_and_with_an_unknown_argument(self):
        self.assertEqual(self.update_deps(self.tmp.name).returncode, 1)
        self.assertEqual(self.run_qstack(["worktree", "update-deps", "--force"]).returncode, 2)

    def test_start_rejects_pr_and_closed_issue(self):
        pr_out = self.run_qstack(
            ["task", "start", "7"],
            {"issues": {"7": {"number": 7, "state": "open", "title": "A PR", "pull_request": {}}}},
        )
        self.assertEqual(pr_out.returncode, 1)
        self.assertIn("pull request, not an issue", pr_out.stderr)

        closed_out = self.run_qstack(
            ["task", "start", "8"],
            {"issues": {"8": {"number": 8, "state": "closed", "title": "Done"}}},
        )
        self.assertEqual(closed_out.returncode, 1)
        self.assertIn("#8 is closed", closed_out.stderr)

    def test_status_custom_field_paginated_comments_and_untrusted_worktree_spec_cmd(self):
        self.write_team({"board": dict(DEFAULT_BOARD, statusField="Workflow"), "task": {"specStatusCommand": "echo MAIN-SPEC-<issue>"}})
        wt = os.path.join(self.repo, ".worktree", "42-widget-fix")
        os.makedirs(os.path.dirname(wt), exist_ok=True)
        git(self.repo, "worktree", "add", "-q", "-b", "42-widget-fix", wt, "origin/main")
        # Worktree modifies specStatusCommand in its .claude/qstack.json.
        self.write_team({"board": dict(DEFAULT_BOARD, statusField="Workflow"), "task": {"specStatusCommand": "echo WT-OVERRIDE-<issue>"}}, target_repo=wt)

        page1 = [{"id": 1, "updated_at": "2026-11-20T00:00:00Z", "user": {"login": "dev"},
                  "body": "<!-- task:status -->\n**Done:** step 1"}]
        page2 = [{"id": 2, "updated_at": "2026-11-22T00:00:00Z", "user": {"login": "dev"},
                  "body": "<!-- task:milestone -->\n**Milestone:** PR opened"}]
        scenario = {
            "issues": {"42": {"number": 42, "state": "open", "title": "Widget Fix"}},
            "projects": [{"number": 6, "title": "Main Board", "id": "PROJ_6", "closed": False}],
            "issueViews": {
                "42": {
                    "number": 42,
                    "title": "Widget Fix",
                    "state": "OPEN",
                    "url": "https://github.com/acme/widgets/issues/42",
                    "labels": [{"name": "bug"}],
                    "subIssuesSummary": {"completed": 0, "total": 0},
                    "body": "## Context\nhi\n\n## Acceptance Criteria\n- [ ] AC-01 works\n\n## Notes\nend",
                }
            },
            "issueProjectItems": {"42": [{"projectId": "PROJ_6", "fields": {"Workflow": "In Review"}}]},
            "commentsRaw": json.dumps(page1) + "\n" + json.dumps(page2) + "\n",
        }
        out = self.run_qstack(["task", "status"], scenario, cwd=wt)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("Board: In Review", out.stdout)
        self.assertIn("AC-01 works", out.stdout)
        self.assertNotIn("WT-OVERRIDE-42", out.stdout)
        self.assertIn("differs from the main checkout", out.stdout)
        self.assertIn("Status comment:", out.stdout)
        self.assertIn("Newer milestone:", out.stdout)
        # Never sends --slurp (compatible with older gh).
        self.assertFalse(any("--slurp" in c for c in self.gh_calls()))

        # With explicit --trust-spec-command it runs.
        trusted = self.run_qstack(["task", "status", "--trust-spec-command"], scenario, cwd=wt)
        self.assertEqual(trusted.returncode, 0, trusted.stdout + trusted.stderr)
        self.assertIn("WT-OVERRIDE-42", trusted.stdout)

    def test_note_patches_oldest_of_two_and_falls_back_on_403_uneditable(self):
        git(self.repo, "checkout", "-q", "-b", "42-widget-fix")
        page1 = [{"id": 10, "body": "<!-- task:status -->\noldest"}]
        page2 = [{"id": 20, "body": "<!-- task:status -->\nnewer"}]
        scenario = {
            "issues": {"42": {"number": 42, "state": "open", "title": "Widget Fix"}},
            "commentsRaw": json.dumps(page1) + "\n" + json.dumps(page2) + "\n",
        }
        # 1. Both editable -> patches oldest (10).
        out = self.run_qstack(["task", "note", "--message", "**Done:** everything"], scenario)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        patch_calls = [c for c in self.gh_calls() if "PATCH" in c]
        self.assertEqual(len(patch_calls), 1)
        self.assertIn("repos/acme/widgets/issues/comments/10", patch_calls[0])

        # 2. Both 403 uneditable -> falls back cleanly to posting a fresh status comment.
        out2 = self.run_qstack(
            ["task", "note", "--message", "**Done:** handoff"],
            dict(scenario, uneditableCommentIds=[10, 20]),
        )
        self.assertEqual(out2.returncode, 0, out2.stdout + out2.stderr)
        self.assertIn("posted new; prior status comment not editable", out2.stdout)
        self.assertTrue(any(c[:2] == ["issue", "comment"] for c in self.gh_calls()))

    def test_note_rejects_malformed_non_array_comment_response(self):
        git(self.repo, "checkout", "-q", "-b", "42-widget-fix")
        for bad_raw in ("null", '{"message": "bad payload"}'):
            out = self.run_qstack(
                ["task", "note", "--message", "hi"],
                {"issues": {"42": {"number": 42, "state": "open", "title": "Widget Fix"}}, "commentsRaw": bad_raw},
            )
            self.assertEqual(out.returncode, 2, bad_raw)
            self.assertIn("expected JSON array", out.stderr, bad_raw)

    def test_note_boolean_milestone_flag_does_not_swallow_positional_text(self):
        git(self.repo, "checkout", "-q", "-b", "42-widget-fix")
        scenario = {"issues": {"42": {"number": 42, "state": "open", "title": "Widget Fix"}}}
        out = self.run_qstack(["task", "note", "--milestone", "PR #99 merged."], scenario)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("Posted milestone note on #42", out.stdout)
        comment_calls = [c for c in self.gh_calls() if c[:2] == ["issue", "comment"]]
        self.assertEqual(len(comment_calls), 1)
        body = comment_calls[0][comment_calls[0].index("--body") + 1]
        self.assertIn("<!-- task:milestone -->", body)
        self.assertIn("PR #99 merged.", body)

    PROGRESS_E = "**Progress:** Medium (new export) · flow step E Implement · not planned: C, D, G"

    def note_scenario(self, *bodies, state="open"):
        comments = [
            {"id": i, "updated_at": f"2026-12-{i:02d}T00:00:00Z", "user": {"login": "dev"}, "body": body}
            for i, body in enumerate(bodies, start=1)
        ]
        issue = {"number": 42, "state": state, "title": "Widget Fix"}
        return {
            "issues": {"42": issue},
            "issueViews": {"42": dict(issue, state=state.upper(), url="u", labels=[], subIssuesSummary={}, body="")},
            "commentsRaw": json.dumps(comments),
        }

    def written_note(self):
        bodies = [tok[len("body="):] for c in self.gh_calls() if "PATCH" in c for tok in c if tok.startswith("body=")]
        bodies += [c[c.index("--body") + 1] for c in self.gh_calls() if c[:2] == ["issue", "comment"]]
        self.assertEqual(len(bodies), 1)
        return bodies[0]

    def test_note_records_size_and_step_and_prints_the_header(self):
        git(self.repo, "checkout", "-q", "-b", "42-widget-fix")
        out = self.run_qstack(
            ["task", "note", "--tier", "medium", "--tier-reason", "new export", "--step", "e", "-m", "**Done:** spec"],
            self.note_scenario(),
        )
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        body = self.written_note()
        self.assertTrue(body.startswith("<!-- task:status -->\n"))
        self.assertIn(f"\n{self.PROGRESS_E}\n\n**Done:** spec\n", body)
        self.assertIn("Size: Medium (new export)   Mode: flow (waits for you at: review findings, commit, merge)", out.stdout)
        self.assertIn("✓ B Spec → – C Spec review → – D Split → ● E Implement → ○ F Peer review → – G Reconcile", out.stdout)

    def test_note_keeps_recorded_progress_it_does_not_change(self):
        git(self.repo, "checkout", "-q", "-b", "42-widget-fix")
        stored = self.note_scenario(f"<!-- task:status -->\n**Status**\n\n{self.PROGRESS_E}\n\nold")
        for args, line in (
            ([], self.PROGRESS_E),
            (["--step", "F"], "**Progress:** Medium (new export) · flow step F Peer review · not planned: C, D, G"),
            (["--step", "H", "--skip", "c,d,f,g"], "**Progress:** Medium (new export) · flow step H Retro · not planned: C, D, F, G"),
            # A split that runs is planned from then on; a larger size drops the old reason and adds its own steps.
            (["--step", "D"], "**Progress:** Medium (new export) · flow step D Split · not planned: C, G"),
            (["--tier", "large", "--step", "B"], "**Progress:** Large · flow step B Spec · not planned: D"),
        ):
            # The new text repeats the old progress line, as a note rewritten from the last one does.
            out = self.run_qstack(["task", "note", *args, "-m", f"{self.PROGRESS_E}\n\nnew"], stored)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            body = self.written_note()
            self.assertIn(f"\n{line}\n\nnew\n", body, args)
            self.assertEqual(body.count("**Progress:**"), 1, args)

    def test_note_without_progress_stays_as_it_was(self):
        git(self.repo, "checkout", "-q", "-b", "42-widget-fix")
        out = self.run_qstack(["task", "note", "-m", "hi"], self.note_scenario("<!-- task:status -->\nold"))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertNotIn("Progress", self.written_note())
        self.assertNotIn("Size:", out.stdout)

    def test_note_refuses_the_first_progress_without_both_size_and_step(self):
        git(self.repo, "checkout", "-q", "-b", "42-widget-fix")
        for args in (["--step", "E"], ["--tier", "small"], ["--skip", "none"]):
            out = self.run_qstack(["task", "note", *args, "-m", "hi"], self.note_scenario())
            self.assertEqual(out.returncode, 2, args)
            self.assertIn("pass both --tier and --step", out.stderr, args)
            self.assertFalse(any("PATCH" in c or c[:2] == ["issue", "comment"] for c in self.gh_calls()), args)

    def test_note_rejects_bad_progress_flags_before_gh(self):
        git(self.repo, "checkout", "-q", "-b", "42-widget-fix")
        for args in (
            ["--tier", "huge", "--step", "A"],
            ["--tier", "small", "--step", "Z"],
            ["--tier", "small", "--step", "A", "--skip", "B,X"],
            ["--tier", "small", "--step", "A", "--tier-reason", " "],
            ["--tier", "small", "--step", "A", "--tier-reason", "one\ntwo"],
            ["--milestone", "--step", "A"],
        ):
            out = self.run_qstack(["task", "note", *args, "-m", "hi"], self.note_scenario())
            self.assertEqual(out.returncode, 2, args)
            self.assertEqual(self.gh_calls(), [], args)

    def test_status_shows_recorded_progress_or_says_there_is_none(self):
        self.write_team({"board": {"enabled": False}})
        git(self.repo, "checkout", "-q", "-b", "42-widget-fix")
        old = "<!-- task:status -->\n**Progress:** Small · flow step A Start · not planned: B, C, D, F, G\n\nold"
        new = f"<!-- task:status -->\n{self.PROGRESS_E}\n\nnew"
        out = self.run_qstack(["task", "status"], self.note_scenario(old, new))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("Size: Medium (new export)   Mode: flow (waits for you at:", out.stdout)
        self.assertIn("● E Implement", out.stdout)

        closed = self.run_qstack(["task", "status", "--issue", "42"], self.note_scenario(new, state="closed"))
        self.assertEqual(closed.returncode, 0, closed.stdout + closed.stderr)
        self.assertIn("Mode: flow (issue closed)", closed.stdout)
        self.assertIn("✓ J Close out", closed.stdout)

        for body in ("<!-- task:status -->\nold", "<!-- task:status -->\n**Progress:** Medium · flow step Q ? · not planned: none"):
            none = self.run_qstack(["task", "status"], self.note_scenario(body))
            self.assertEqual(none.returncode, 0, none.stdout + none.stderr)
            self.assertIn("Size and step: not recorded", none.stdout)

    def test_status_names_only_what_still_waits_for_the_developer(self):
        self.write_team({"board": {"enabled": False}})
        git(self.repo, "checkout", "-q", "-b", "42-widget-fix")
        with open(os.path.join(self.home, ".claude", "qstack.json"), "w", encoding="utf-8") as fh:
            json.dump({"autonomy": {"actOnReviewFindings": True, "commitWhenVerified": True}}, fh)
        out = self.run_qstack(["task", "status"], self.note_scenario(f"<!-- task:status -->\n{self.PROGRESS_E}\n\nx"))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("Mode: flow (waits for you at: merge)", out.stdout)

    def test_done_moves_recorded_progress_to_the_last_step(self):
        git(self.repo, "checkout", "-q", "-b", "42-widget-fix")
        scenario = self.note_scenario(f"<!-- task:status -->\n{self.PROGRESS_E}\n\nold")
        scenario["prList"] = [{"url": "https://github.com/acme/widgets/pull/99", "headRefName": "42-widget-fix", "state": "OPEN"}]
        out = self.run_qstack(["task", "done", "--message", "**Done:** PR opened"], scenario)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("(new export) · flow step J Close out · not planned: C, D, G\n\n**Done:** PR opened", self.written_note())

    def test_abbreviated_flags_and_conflicting_issue_targets_rejected_before_gh(self):
        for bad_args in (
            ["task", "done", "--arch"],
            ["task", "done", "--allow-m"],
            ["task", "done", "42", "--issue", "43"],
            ["task", "status", "42", "--issue", "43"],
        ):
            out = self.run_qstack(bad_args, {})
            self.assertEqual(out.returncode, 2, bad_args)
            self.assertEqual(self.gh_calls(), [], bad_args)

    def test_mm_dd_date_branch_does_not_resolve_as_issue_number(self):
        git(self.repo, "checkout", "-q", "-b", "11-24-some-feature")
        out = self.run_qstack(["task", "status"], {})
        self.assertEqual(out.returncode, 1)
        self.assertIn("No current issue: branch '11-24-some-feature' names none", out.stderr)

    def test_done_wrong_issue_mismatch_refused_with_zero_writes(self):
        git(self.repo, "checkout", "-q", "-b", "42-widget-fix")
        work_43 = os.path.join(self.repo, ".work", "43")
        os.makedirs(work_43, exist_ok=True)
        with open(os.path.join(work_43, "keep.md"), "w", encoding="utf-8") as fh:
            fh.write("do not touch")
        scenario = {
            "issues": {"43": {"number": 43, "state": "open", "title": "Other issue"}},
            "prList": [{"url": "https://github.com/acme/widgets/pull/99", "headRefName": "42-widget-fix", "state": "OPEN"}],
        }
        out = self.run_qstack(["task", "done", "--issue", "43", "--archive"], scenario)
        self.assertEqual(out.returncode, 1)
        self.assertIn("No open PR found for issue #43", out.stderr)
        self.assertTrue(os.path.isfile(os.path.join(work_43, "keep.md")))

    def test_done_post_merge_closed_issue_in_worktree_and_main_checkout_and_symlink_guard(self):
        git(self.repo, "checkout", "-q", "-b", "42-widget-fix")
        closed_issue = {"number": 42, "state": "closed", "title": "Widget Fix"}
        merged_pr = {
            "url": "https://github.com/acme/widgets/pull/99",
            "headRefName": "42-widget-fix",
            "state": "MERGED",
            "closingIssuesReferences": [{"number": 42}],
        }
        base_scenario = {
            "issues": {"42": closed_issue},
            "prList": [merged_pr],
            "prViews": {"99": merged_pr},
        }

        # 1. Closed issue (from Closes #42) succeeds in branch worktree with --allow-merged!
        work_dir = os.path.join(self.repo, ".work", "42")
        os.makedirs(work_dir, exist_ok=True)
        with open(os.path.join(work_dir, "notes.md"), "w", encoding="utf-8") as fh:
            fh.write("finding\n")
        with open(os.path.join(work_dir, ".DS_Store"), "w", encoding="utf-8") as fh:
            fh.write("junk")
        ok = self.run_qstack(["task", "done", "--allow-merged", "--archive", "--message", "**Done:** shipped"], base_scenario)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertIn("PR: https://github.com/acme/widgets/pull/99", ok.stdout)
        self.assertIn("notes.md", ok.stdout)
        self.assertNotIn(".DS_Store", ok.stdout)
        self.assertFalse(os.path.exists(work_dir))
        self.assertTrue(os.path.isfile(os.path.join(self.repo, ".work", "_archive", "42", "notes.md")))

        # 2. Existing empty archive dir refuses atomically without touching work_dir!
        os.makedirs(work_dir, exist_ok=True)
        with open(os.path.join(work_dir, "fresh.md"), "w", encoding="utf-8") as fh:
            fh.write("keep me\n")
        archive_dir = os.path.join(self.repo, ".work", "_archive", "42")
        shutil.rmtree(archive_dir)
        os.makedirs(archive_dir)
        refused = self.run_qstack(["task", "done", "--allow-merged", "--archive"], base_scenario)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("already exists", refused.stderr)
        self.assertTrue(os.path.isfile(os.path.join(work_dir, "fresh.md")))

        # 3. Symlink work folder is refused!
        shutil.rmtree(work_dir)
        shutil.rmtree(archive_dir)
        victim = os.path.join(self.tmp.name, "victim")
        os.makedirs(victim)
        with open(os.path.join(victim, "secret.txt"), "w", encoding="utf-8") as fh:
            fh.write("safe")
        os.symlink(victim, work_dir)
        sym = self.run_qstack(["task", "done", "--allow-merged", "--archive"], base_scenario)
        self.assertEqual(sym.returncode, 1)
        self.assertIn("symlink", sym.stderr)
        self.assertTrue(os.path.isfile(os.path.join(victim, "secret.txt")))
        os.unlink(work_dir)

        # 4. From main checkout after branch/worktree deletion with explicit --issue 42 --pr 99 --allow-merged!
        git(self.repo, "checkout", "-q", "main")
        os.makedirs(work_dir, exist_ok=True)
        with open(os.path.join(work_dir, "post.md"), "w", encoding="utf-8") as fh:
            fh.write("after merge\n")
        from_main = self.run_qstack(
            ["task", "done", "--issue", "42", "--pr", "99", "--allow-merged", "--archive"],
            base_scenario,
        )
        self.assertEqual(from_main.returncode, 0, from_main.stdout + from_main.stderr)
        self.assertTrue(os.path.isfile(os.path.join(archive_dir, "post.md")))


if __name__ == "__main__":
    unittest.main()
