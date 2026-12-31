"""Tests for lib/worktree.py: the unattended merged-PR sweep, its background start, lock and interruption."""

import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
QSTACK = os.path.join(ROOT, "bin", "qstack")
GIT_ID = ["-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false"]
sys.path.insert(0, ROOT)

from lib import worktree  # noqa: E402
from lib.common import file_lock  # noqa: E402
from lib.config import Config  # noqa: E402


def git(cwd, *args):
    return subprocess.run(["git", *GIT_ID, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def hours_ago(hours):
    then = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)
    return then.strftime("%Y-%m-%dT%H:%M:%SZ")


class MergedSweepTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = os.path.realpath(tmp.name)
        self.home, self.repo, self.bin = (os.path.join(base, d) for d in ("home", "repo", "bin"))
        origin = os.path.join(base, "origin.git")
        os.makedirs(os.path.join(self.home, ".claude"))
        os.makedirs(self.bin)
        shutil.copy(os.path.join(ROOT, "tests", "fake_gh.py"), os.path.join(self.bin, "gh"))
        os.chmod(os.path.join(self.bin, "gh"), 0o755)
        git(base, "init", "--bare", "-q", "-b", "main", origin)
        git(base, "clone", "-q", origin, self.repo)
        os.makedirs(os.path.join(self.repo, ".claude"))
        self.write(os.path.join(self.repo, ".claude", "qstack.json"), json.dumps({
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "worktree": {"dir": ".worktree", "linked": [], "copied": [], "regenerable": ["node_modules"]},
        }))
        self.write(os.path.join(self.repo, ".gitignore"),
                   ".claude/qstack.local.json\n.worktree/\n.claude/worktrees/\nnode_modules/\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "chore: setup")
        git(self.repo, "push", "-q", "-u", "origin", "main")
        self.set_cleanup(True)
        self.sha = git(self.repo, "rev-parse", "HEAD")
        self.scenario = os.path.join(base, "scenario.json")
        self.prs = []
        self.save_scenario()

    def write(self, path, text):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def set_cleanup(self, on):
        self.write(os.path.join(self.repo, ".claude", "qstack.local.json"),
                   json.dumps({"autonomy": {"cleanupWorktreeOnMerge": on}}))

    def save_scenario(self, **extra):
        self.write(self.scenario, json.dumps({"repo": "acme/widgets", "prList": self.prs, **extra}))

    def add(self, branch, merged_hours=48, oid=None, parent=".worktree"):
        wt = os.path.join(self.repo, parent, branch)
        git(self.repo, "worktree", "add", "-q", "--no-track", "-b", branch, wt, "origin/main")
        if merged_hours is not None:
            self.prs.append({"number": len(self.prs) + 1, "state": "MERGED", "headRefName": branch,
                             "headRefOid": oid or self.sha, "mergedAt": hours_ago(merged_hours)})
            self.save_scenario()
        return wt

    def run_qstack(self, *args):
        env = dict(os.environ, HOME=self.home, PATH=self.bin + os.pathsep + os.environ["PATH"],
                   FAKE_GH=self.scenario, QSTACK_SLEEP_SCALE="0")
        return subprocess.run([sys.executable, "-I", QSTACK, *args], cwd=self.repo, env=env,
                              capture_output=True, text=True)

    def assert_kept(self, wt, reason):
        out = self.run_qstack("worktree", "sweep", "--merged", "--apply", "--json")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        entry = next(e for e in json.loads(out.stdout)["worktrees"] if os.path.realpath(e["path"]) == wt)
        self.assertEqual(entry["status"], "KEEP")
        self.assertIn(reason, "; ".join(entry["reasons"]))
        self.assertTrue(os.path.isdir(wt))

    def test_removes_worktree_whose_pr_merged_a_day_ago(self):
        wt = self.add("feat-done")
        os.makedirs(os.path.join(wt, "node_modules", "x"))
        out = self.run_qstack("worktree", "sweep", "--merged", "--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("[1/1] removing", out.stderr)
        self.assertFalse(os.path.exists(wt))
        self.assertEqual(git(self.repo, "branch", "--list", "feat-done"), "")

    def test_keeps_new_worktree_without_a_merged_pr(self):
        self.assert_kept(self.add("feat-new", merged_hours=None), "no merged PR has this exact HEAD")

    def test_keeps_worktree_whose_head_is_not_the_merged_one(self):
        self.assert_kept(self.add("feat-moved", oid="f" * 40), "no merged PR has this exact HEAD")

    def test_keeps_recently_merged_worktree(self):
        self.assert_kept(self.add("feat-recent", merged_hours=1), "less than 24 hours ago")

    def test_keeps_worktree_when_merge_time_is_unreadable(self):
        wt = self.add("feat-no-time")
        self.prs[0]["mergedAt"] = None
        self.save_scenario()
        self.assert_kept(wt, "less than 24 hours ago")

    def test_keeps_worktree_when_gh_fails(self):
        wt = self.add("feat-gh-down")
        self.save_scenario(repo="other/repo")
        self.assert_kept(wt, "gh failed")

    def test_keeps_locked_worktree(self):
        wt = self.add("feat-locked")
        git(self.repo, "worktree", "lock", "--reason", "still needed", wt)
        self.assert_kept(wt, "locked")

    def test_keeps_detached_worktree(self):
        wt = self.add("feat-detached")
        git(wt, "checkout", "-q", "--detach")
        self.assert_kept(wt, "detached HEAD")

    def test_keeps_worktree_a_process_is_using(self):
        wt = self.add("feat-busy")
        proc = subprocess.Popen([sys.executable, "-c", "print('up', flush=True); input()"], cwd=wt,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            proc.stdout.readline()
            self.assert_kept(wt, "a running process is using it")
        finally:
            proc.communicate("\n")

    def test_keeps_worktree_when_processes_cannot_be_listed(self):
        entry = {"path": self.add("feat-blind"), "branch": "feat-blind", "status": "REMOVABLE", "reasons": []}
        with mock.patch.object(worktree, "_process_cwds", return_value=None):
            worktree.keep_unless_pr_merged([entry], "acme/widgets")
        self.assertEqual((entry["status"], entry["reasons"]), ("KEEP", ["could not list running processes"]))

    def clean_up_after_merge(self, wt, manifest):
        """The cleanup merge-watch does after a merge, with one autopilot run manifest on disk."""
        runs = os.path.join(self.repo, ".git", "qstack", "autopilot", "runs")
        os.makedirs(runs, exist_ok=True)
        self.write(os.path.join(runs, "run-1.json"), manifest)
        with mock.patch.dict(os.environ, HOME=self.home, QSTACK_USER_FILE=""):
            cfg = Config(self.repo)
            return worktree.cleanup_merged_pr_worktree(
                cfg, os.path.basename(wt), self.sha, worktree_cfg=cfg.data["worktree"])

    def test_cleanup_after_merge_keeps_the_worktree_of_an_unfinished_autopilot_run(self):
        wt = self.add("feat-auto")
        for status in ("running", "paused", "parked"):
            res = self.clean_up_after_merge(wt, json.dumps({"id": "run-1", "status": status, "worktree": wt}))
            self.assertEqual((res["status"], res["reason"]), ("kept", "bound to active autopilot run 'run-1'"))
            self.assertTrue(os.path.isdir(wt))

    def test_cleanup_after_merge_keeps_the_worktree_when_autopilot_state_is_unreadable(self):
        wt = self.add("feat-auto")
        res = self.clean_up_after_merge(wt, "{not json")
        self.assertEqual(res["status"], "kept")
        self.assertIn("autopilot protection fail-closed", res["reason"])
        self.assertTrue(os.path.isdir(wt))

    def test_cleanup_after_merge_removes_the_worktree_of_a_finished_autopilot_run(self):
        wt = self.add("feat-auto")
        res = self.clean_up_after_merge(wt, json.dumps({"id": "run-1", "status": "completed", "worktree": wt}))
        self.assertEqual(res["status"], "removed", res)
        self.assertFalse(os.path.exists(wt))

    def test_never_touches_desktop_worktrees(self):
        wt = self.add("desk", parent=os.path.join(".claude", "worktrees"))
        out = self.run_qstack("worktree", "sweep", "--merged", "--apply", "--json")
        res = json.loads(out.stdout)
        self.assertEqual((res["worktrees"], res["counts"]["DESKTOP-APP"]), ([], 1))
        self.assertTrue(os.path.isdir(wt))

    def add_app_made(self, branch):
        """A worktree Claude Desktop made in the managed folder: only the file in its git directory tells."""
        wt = self.add(branch)
        self.write(os.path.join(git(wt, "rev-parse", "--absolute-git-dir"), "claude-desktop-worktree"), "")
        return wt

    def test_sweep_never_removes_an_app_made_worktree_in_the_managed_folder(self):
        wt = self.add_app_made("app-made")
        for mode in ([], ["--merged"]):
            out = self.run_qstack("worktree", "sweep", *mode, "--apply", "--json")
            res = json.loads(out.stdout)
            self.assertEqual([e["status"] for e in res["worktrees"]], ["DESKTOP-APP"])
            self.assertEqual((res["counts"]["DESKTOP-APP"], res["applied"]["removed"]), (1, []))
            self.assertTrue(os.path.isdir(wt))

    def test_cleanup_after_merge_keeps_an_app_made_worktree_in_the_managed_folder(self):
        wt = self.add_app_made("app-made")
        res = self.clean_up_after_merge(wt, json.dumps({"id": "run-1", "status": "completed", "worktree": wt}))
        self.assertEqual((res["status"], res["reason"]), ("kept", "owned by Claude Desktop"))
        self.assertTrue(os.path.isdir(wt))

    def test_sweep_in_the_app_folder_removes_only_worktrees_qstack_made(self):
        app = os.path.join(".claude", "worktrees")
        path = os.path.join(self.repo, ".claude", "qstack.json")
        with open(path, encoding="utf-8") as fh:
            team = json.load(fh)
        team["worktree"]["dir"] = app
        self.write(path, json.dumps(team))
        git(self.repo, "commit", "-qam", "chore: share the folder")
        git(self.repo, "push", "-q", "origin", "main")
        self.sha = git(self.repo, "rev-parse", "HEAD")
        own, unmarked, both = (self.add(b, parent=app) for b in ("own", "unmarked", "both"))
        for wt in (own, both):
            worktree.mark_own_worktree(wt)
        self.write(os.path.join(git(both, "rev-parse", "--absolute-git-dir"), "claude-desktop-worktree"), "")
        out = self.run_qstack("worktree", "sweep", "--merged", "--apply", "--json")
        self.assertEqual([os.path.realpath(r["path"]) for r in json.loads(out.stdout)["applied"]["removed"]], [own])
        self.assertEqual([os.path.isdir(w) for w in (own, unmarked, both)], [False, True, True])

    def test_sweep_reports_desktop_worktrees_it_leaves_alone(self):
        self.add("desk", parent=os.path.join(".claude", "worktrees"))
        shutil.rmtree(self.add("desk-gone", parent=os.path.join(".claude", "worktrees")))
        for mode in ([], ["--merged"]):
            out = self.run_qstack("worktree", "sweep", *mode)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertIn("desktop-app=1", out.stdout)
            self.assertIn("are never removed here", out.stdout)

    def sweep_app_worktrees(self, linked=()):
        """Turn `worktree.sweepDesktopApp` on in the policy the sweep reads (`origin/main`)."""
        path = os.path.join(self.repo, ".claude", "qstack.json")
        with open(path, encoding="utf-8") as fh:
            team = json.load(fh)
        team["worktree"].update(sweepDesktopApp=True, linked=list(linked))
        self.write(path, json.dumps(team))
        git(self.repo, "commit", "-qam", "chore: sweep the app's worktrees")
        git(self.repo, "push", "-q", "origin", "main")
        self.sha = git(self.repo, "rev-parse", "HEAD")

    def test_merged_sweep_removes_app_made_worktrees_when_the_switch_is_on(self):
        self.sweep_app_worktrees()
        elsewhere = self.add("desk", parent=os.path.join(".claude", "worktrees"))
        marked = self.add_app_made("app-made")
        fresh = self.add("desk-new", merged_hours=None, parent=os.path.join(".claude", "worktrees"))
        recent = self.add("desk-recent", merged_hours=1, parent=os.path.join(".claude", "worktrees"))
        out = self.run_qstack("worktree", "sweep", "--merged", "--apply", "--json")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual([os.path.isdir(w) for w in (elsewhere, marked, fresh, recent)], [False, False, True, True])
        self.assertEqual(json.loads(out.stdout)["counts"]["DESKTOP-APP"], 0)

    def test_app_made_worktree_goes_with_the_copies_the_app_made_of_linked_files(self):
        self.write(os.path.join(self.repo, ".git", "info", "exclude"), "NOTES.local.md\nlocal-dir/\n")
        self.sweep_app_worktrees(linked=("NOTES.local.md", "local-dir"))
        app, own = self.add_app_made("app-made"), self.add("own")
        for wt in (app, own):
            self.write(os.path.join(wt, "NOTES.local.md"), "copy")
            os.makedirs(os.path.join(wt, "local-dir"))
            self.write(os.path.join(wt, "local-dir", "a"), "copy")
        out = self.run_qstack("worktree", "sweep", "--merged", "--apply")
        self.assertIn("linked path 'NOTES.local.md' is not a symlink", out.stderr)
        self.assertEqual([os.path.isdir(w) for w in (app, own)], [False, True])

    def test_plain_sweep_leaves_app_made_worktrees_alone_with_the_switch_on(self):
        self.sweep_app_worktrees()
        wt = self.add_app_made("app-made")
        out = self.run_qstack("worktree", "sweep", "--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("only removed by `qstack worktree sweep --merged --apply`", out.stdout)
        self.assertTrue(os.path.isdir(wt))

    def test_keeps_an_app_made_worktree_that_changed_hands_after_the_scan(self):
        wt = self.add_app_made("app-made")
        entry = {"path": wt, "branch": "app-made", "head": self.sha, "desktopApp": True}
        with mock.patch.object(worktree, "_process_cwds", return_value={self.home}):
            self.assertIsNone(worktree._app_reuse_reason(entry))
            for changed in ({"head": "f" * 40}, {"branch": "other"}):
                self.assertIn("another session", worktree._app_reuse_reason({**entry, **changed}))
        for cwds, reason in (({wt}, "a running process is using it"), (None, "could not list running processes")):
            with mock.patch.object(worktree, "_process_cwds", return_value=cwds):
                self.assertEqual(worktree._app_reuse_reason(entry), reason)

    def test_sweep_does_not_remove_an_app_made_worktree_that_changed_hands(self):
        self.sweep_app_worktrees()
        wt = self.add_app_made("app-made")
        entry = {"path": wt, "branch": "app-made", "head": "f" * 40, "desktopApp": True,
                 "status": "REMOVABLE", "reasons": []}
        with mock.patch.dict(os.environ, HOME=self.home, QSTACK_USER_FILE=""):
            res = worktree.apply_worktree_sweep(Config(self.repo), [entry])
        self.assertEqual((res["removed"], res["failed"], entry["status"]), ([], [], "KEEP"))
        self.assertTrue(os.path.isdir(wt))

    def test_second_sweep_refuses_while_one_is_running(self):
        wt = self.add("feat-race")
        with file_lock(os.path.join(self.repo, ".git", "qstack-worktree-sweep.lock"), timeout=0):
            out = self.run_qstack("worktree", "sweep", "--apply")
            merged = self.run_qstack("worktree", "sweep", "--merged", "--apply")
        self.assertEqual((out.returncode, merged.returncode), (1, 0))
        for result in (out, merged):
            self.assertIn("already running", result.stderr)
        self.assertTrue(os.path.isdir(wt))

    def test_session_names_the_files_that_keep_finished_worktrees(self):
        ignore = os.path.join(self.repo, ".git", "info", "exclude")
        self.write(ignore, "out/\n")
        for n in range(worktree.STUCK_WORKTREES_NOTICE):
            wt = self.add(f"feat-stuck-{n}")
            os.makedirs(os.path.join(wt, "out"))
            self.write(os.path.join(wt, "out", "a.txt"), "x")
            if n == worktree.STUCK_WORKTREES_NOTICE - 2:
                self.run_qstack("worktree", "sweep", "--merged", "--apply")
                self.assertNotIn("hold no unmerged work", self.run_qstack("pull-main").stdout)
                self.wait_for_background_sweep()
        self.run_qstack("worktree", "sweep", "--merged", "--apply")
        out = self.run_qstack("pull-main")
        self.assertIn(f"{worktree.STUCK_WORKTREES_NOTICE} worktrees hold no unmerged work", out.stdout)
        self.assertIn("out/", out.stdout)
        self.assertTrue(os.path.isdir(wt))

    def wait_for_background_sweep(self):
        log = os.path.join(self.repo, ".git", "qstack-worktree-sweep.log")
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            with open(log, encoding="utf-8") as fh:
                if "Applied:" in fh.read():
                    return
            time.sleep(0.1)
        self.fail("the background sweep did not finish")

    def test_interrupted_sweep_reports_what_it_finished(self):
        entries = [{"path": p, "branch": p, "status": "REMOVABLE"} for p in ("a", "b", "c")]
        done = {"ok": True, "path": "a", "branch": "a", "branchDeleted": True, "branchNote": None}
        with mock.patch.object(worktree, "remove_worktree_safely", side_effect=[done, KeyboardInterrupt]), \
                mock.patch.object(worktree, "emit_event") as emit:
            res = worktree.apply_worktree_sweep(types.SimpleNamespace(), entries, worktree_cfg={})
        self.assertTrue(res["interrupted"])
        self.assertEqual([r["path"] for r in res["removed"]], ["a"])
        self.assertEqual(emit.call_args.args[2]["removed"], 1)

    def test_pull_main_finishes_missed_cleanups_in_the_background(self):
        wt = self.add("feat-held")
        fresh = self.add("feat-fresh", merged_hours=None)
        out = self.run_qstack("pull-main")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("[worktree-sweep]", out.stdout)
        log = os.path.join(self.repo, ".git", "qstack-worktree-sweep.log")
        deadline = time.monotonic() + 60
        text = ""
        while "Applied:" not in text and time.monotonic() < deadline:
            time.sleep(0.1)
            with open(log, encoding="utf-8") as fh:
                text = fh.read()
        self.assertIn("Applied: removed=1 failed=0", text)
        self.assertFalse(os.path.exists(wt))
        self.assertTrue(os.path.isdir(fresh))

    def test_pull_main_sweeps_at_most_once_an_hour(self):
        self.add("feat-recent", merged_hours=1)
        log = os.path.join(self.repo, ".git", "qstack-worktree-sweep.log")
        for minutes, starts in ((5, False), (59, False), (61, True)):
            self.write(log, "Applied: removed=0 failed=0\n")
            then = time.time() - minutes * 60
            os.utime(log, (then, then))
            with mock.patch.object(worktree, "subprocess") as subprocess_, \
                    mock.patch.object(worktree, "load_trusted_team_config",
                                      return_value=({"worktree": {"dir": ".worktree"}}, None)):
                worktree.start_background_cleanup(types.SimpleNamespace(
                    main_checkout=self.repo, data={"autonomy": {"cleanupWorktreeOnMerge": True}}))
            self.assertEqual(subprocess_.Popen.called, starts, f"{minutes} minutes after the last sweep")

    def test_pull_main_starts_nothing_when_the_switch_is_off(self):
        wt = self.add("feat-off")
        self.set_cleanup(False)
        out = self.run_qstack("pull-main")
        self.assertNotIn("[worktree-sweep]", out.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".git", "qstack-worktree-sweep.log")))
        self.assertTrue(os.path.isdir(wt))

    def test_merge_watch_cleans_up_a_pr_merged_elsewhere(self):
        wt = self.add("feat-hand-merged", merged_hours=0)
        self.save_scenario(view={"state": "MERGED", "headRefOid": self.sha, "headRefName": "feat-hand-merged"})
        out = self.run_qstack("merge-watch", "1")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("MERGED already", out.stdout)
        self.assertIn("Worktree removed:", out.stdout)
        self.assertFalse(os.path.exists(wt))


if __name__ == "__main__":
    unittest.main()
