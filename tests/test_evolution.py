"""Tests for v0.8.0 evolution features: lib/ isolation, --probe, evidence, events/stats, worktree sweep, sync-antigravity."""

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
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from lib.reviewers import probe_reviewer  # noqa: E402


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


def run(args, cwd, home, stdin=None, extra_env=None):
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


class EvolutionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home")
        self.repo = os.path.join(self.tmp.name, "repo")
        os.makedirs(os.path.join(self.home, ".claude"), exist_ok=True)
        os.makedirs(os.path.join(self.repo, ".claude"), exist_ok=True)
        git_run(self.repo, "init", "-q", "-b", "main")
        git_run(self.repo, "remote", "add", "origin", "git@github.com:acme/widgets.git")
        self.write_json(".claude/qstack.json", {"version": 1})
        git_run(self.repo, "add", ".claude/qstack.json")
        git_run(self.repo, "commit", "-q", "-m", "chore: initial qstack config")

    def write_json(self, rel, data, base=None):
        path = os.path.join(base or self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        return path

    def _make_stub_cli(self, name, body_script):
        bindir = os.path.join(self.tmp.name, "stubs")
        os.makedirs(bindir, exist_ok=True)
        path = os.path.join(bindir, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\n" + body_script + "\n")
        os.chmod(path, 0o755)
        return bindir

    def test_python_isolated_mode_runs_all_top_level_commands(self):
        for sub in ("--help", "autopilot --help", "trail --help", "dashboard --help", "evidence --help", "stats --help", "worktree --help", "sync-antigravity --help"):
            parts = sub.split()
            out = run(parts, self.repo, self.home)
            self.assertEqual(out.returncode, 0, f"{sub}: {out.stdout + out.stderr}")

    def test_reviewers_and_doctor_probe_success_and_failures(self):
        bindir = self._make_stub_cli("codex", """
OUT=""
while [ "$#" -gt 0 ]; do
  if [ "$1" = "-o" ]; then OUT="$2"; shift 2; else shift; fi
done
if [ -n "$OUT" ]; then printf 'OK\\n' > "$OUT"; fi
exit 0
""")
        self._make_stub_cli("agy", """
LAST=""
PREV=""
for arg in "$@"; do
  PREV="$LAST"; LAST="$arg"
done
case "$*" in *"--print "*) ;; esac
printf 'OK\\n'
exit 0
""")
        self._make_stub_cli("claude", """
SAW_SEP=no
for arg in "$@"; do
  if [ "$arg" = "--" ]; then SAW_SEP=yes; fi
done
if [ "$SAW_SEP" != "yes" ]; then
  echo "missing -- separator before prompt" >&2
  exit 2
fi
echo "Warning: this sign-in can end at any time" >&2
printf 'OK\\n'
exit 0
""")
        self._make_stub_cli("gh", "exit 0")
        env = {"PATH": bindir + os.pathsep + "/usr/bin:/bin"}

        out = run(["reviewers", "--select", "codex,antigravity,claude", "--probe", "--json"], self.repo, self.home, extra_env=env)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        data = json.loads(out.stdout)
        self.assertEqual(data["errors"], [])
        for r in data["reviewers"]:
            self.assertTrue(r["probe"]["ok"], r)
            self.assertGreaterEqual(r["probe"]["latencyMs"], 0)

        doc_ok = run(["doctor", "--probe"], self.repo, self.home, extra_env=env)
        self.assertEqual(doc_ok.returncode, 0, doc_ok.stdout + doc_ok.stderr)
        self.assertIn("OK    reviewer 'codex' live probe OK", doc_ok.stdout)

        # Simulate HTTP 400 error on codex (what PATH check alone misses).
        self._make_stub_cli("codex", 'echo "unexpected status 400 Bad Request: model_not_found" >&2; exit 1')
        bad_rev = run(["reviewers", "--select", "codex", "--probe", "--json"], self.repo, self.home, extra_env=env)
        self.assertEqual(bad_rev.returncode, 1)
        bad_data = json.loads(bad_rev.stdout)
        self.assertFalse(bad_data["reviewers"][0]["probe"]["ok"])
        self.assertIn("400", bad_data["reviewers"][0]["probe"]["error"])

        doc_bad = run(["doctor", "--probe"], self.repo, self.home, extra_env=env)
        self.assertEqual(doc_bad.returncode, 1)
        self.assertIn("FAIL  reviewer 'codex' live probe failed:", doc_bad.stdout)

        # Empty output after exit 0 must still fail the probe.
        self._make_stub_cli("claude", "exit 0")
        empty_rev = run(["reviewers", "--select", "claude", "--probe", "--json"], self.repo, self.home, extra_env=env)
        self.assertEqual(empty_rev.returncode, 1)
        self.assertIn("empty output", json.loads(empty_rev.stdout)["reviewers"][0]["probe"]["error"])

        # Direct timeout verification (1s cap, fast).
        self._make_stub_cli("codex", "sleep 3; exit 0")
        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = env["PATH"]
            timed = probe_reviewer({"backend": "codex", "model": None}, timeout_seconds=1)
        finally:
            os.environ["PATH"] = old_path
        self.assertFalse(timed["ok"])
        self.assertIn("timed out", timed["error"])

    def test_evidence_record_list_check_and_doctor_validation(self):
        sha1 = git_run(self.repo, "rev-parse", "HEAD").stdout.strip()
        git_run(self.repo, "commit", "--allow-empty", "-q", "-m", "second commit")
        sha2 = git_run(self.repo, "rev-parse", "HEAD").stdout.strip()

        # Record review + test on sha1, then fail->pass on sha2.
        r1 = run(["evidence", "record", "--sha", sha1[:8], "--kind", "review", "--backend", "codex", "--summary", "no findings"], self.repo, self.home)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        r2 = run(["evidence", "record", "--kind", "test", "--status", "fail", "--summary", "1 failure"], self.repo, self.home)
        self.assertEqual(r2.returncode, 0, r2.stderr)

        # HEAD (sha2) lacks 'review' and has latest 'fail' for 'test'.
        chk_fail = run(["evidence", "check", "--require", "review,test", "--json"], self.repo, self.home)
        self.assertEqual(chk_fail.returncode, 1)
        chk_data = json.loads(chk_fail.stdout)
        self.assertEqual(chk_data["sha"], sha2)
        self.assertEqual(chk_data["missing"], ["review"])
        self.assertEqual(chk_data["failed"], ["test"])

        # Recording pass on sha2 fixes both without needing to delete prior fail entry.
        self.assertEqual(run(["evidence", "record", "--kind", "test", "--summary", "all pass"], self.repo, self.home).returncode, 0)
        self.assertEqual(run(["evidence", "record", "--kind", "review", "--backend", "claude", "--summary", "clean"], self.repo, self.home).returncode, 0)
        chk_ok = run(["evidence", "check", "--require", "review,test", "--json"], self.repo, self.home)
        self.assertEqual(chk_ok.returncode, 0, chk_ok.stdout + chk_ok.stderr)
        self.assertTrue(json.loads(chk_ok.stdout)["ok"])

        # Prefix listing for sha1 returns only sha1 entries; --all returns all 4.
        lst1 = json.loads(run(["evidence", "list", "--sha", sha1[:8], "--json"], self.repo, self.home).stdout)["records"]
        self.assertEqual(len(lst1), 1)
        self.assertEqual(lst1[0]["sha"], sha1)
        lst_all = json.loads(run(["evidence", "list", "--all", "--json"], self.repo, self.home).stdout)["records"]
        self.assertEqual(len(lst_all), 4)

        # doctor rejects invalid merge.requireEvidence.
        self.write_json(".claude/qstack.json", {"version": 1, "merge": {"requireEvidence": ["INVALID KIND"]}})
        doc_bad = run(["doctor"], self.repo, self.home)
        self.assertEqual(doc_bad.returncode, 1)
        self.assertIn("FAIL  merge.requireEvidence", doc_bad.stdout)

    def test_events_and_stats_aggregation_and_nonfatal_logging(self):
        # Unwritable QSTACK_EVENT_LOG must never break commands.
        unwritable = {"QSTACK_EVENT_LOG": os.path.join(self.tmp.name, "blocking-file", "events.jsonl")}
        with open(os.path.join(self.tmp.name, "blocking-file"), "w", encoding="utf-8") as fh:
            fh.write("file")
        rec = run(["evidence", "record", "--kind", "test", "--summary", "ok"], self.repo, self.home, extra_env=unwritable)
        self.assertEqual(rec.returncode, 0, rec.stderr)

        # Populate valid events + trial-log.tsv + one malformed line.
        ev_log = os.path.join(self.home, ".claude", "qstack", "events.jsonl")
        now_iso = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
        today_str = datetime.date.today().isoformat()
        self.assertEqual(run(["evidence", "record", "--kind", "review", "--backend", "codex", "--summary", "clean"], self.repo, self.home).returncode, 0)
        with open(ev_log, "a", encoding="utf-8") as fh:
            fh.write("{not-valid-json\n")
            fh.write(json.dumps({
                "ts": now_iso,
                "event": "merge_watch.result",
                "repo": "acme/widgets",
                "data": {"pr": 12, "outcome": "held", "reasons": ["holdPaths matched"]},
            }) + "\n")
            fh.write(json.dumps({
                "ts": now_iso,
                "event": "merge_watch.result",
                "repo": "other/repo",
                "data": {"pr": 9, "outcome": "merged"},
            }) + "\n")
        trial_log = os.path.join(self.home, ".claude", "qstack", "trial-log.tsv")
        with open(trial_log, "w", encoding="utf-8") as fh:
            fh.write("date\tskill\ttask\tagents\tminutes\tfound_beyond_single_path\n")
            fh.write(f"{today_str}\tswarm\tsplit\t6\t20\tok\n")

        st = run(["stats", "--days", "30", "--json"], self.repo, self.home)
        self.assertEqual(st.returncode, 0, st.stderr)
        data = json.loads(st.stdout)
        self.assertEqual(data["repo"], "acme/widgets")
        self.assertEqual(data["evidence"]["total"], 1)
        self.assertEqual(data["mergeWatch"]["held"], 1)
        self.assertEqual(data["mergeWatch"]["merged"], 0)
        self.assertEqual(data["mergeWatch"]["topReasons"], [["holdPaths matched", 1]])
        self.assertEqual(data["trials"]["total"], 1)
        self.assertEqual(data["trials"]["bySkill"], {"swarm": 1})

        st_all = json.loads(run(["stats", "--days", "30", "--all-repos", "--json"], self.repo, self.home).stdout)
        self.assertEqual(st_all["mergeWatch"]["merged"], 1)
        self.assertEqual(st_all["mergeWatch"]["held"], 1)

    def test_worktree_sweep_protects_desktop_dirty_ahead_leftovers_and_cleans_removable(self):
        bare = os.path.join(self.tmp.name, "origin.git")
        git_run(self.tmp.name, "init", "--bare", "-q", bare)
        git_run(self.repo, "remote", "set-url", "origin", bare)

        # Configure worktree rules and gitignore, add shared personal file to main checkout.
        self.write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "worktree": {
                "dir": ".worktree",
                "linked": ["CLAUDE.local.md"],
                "copied": [],
                "regenerable": ["node_modules", ".DS_Store"],
            },
        })
        with open(os.path.join(self.repo, ".gitignore"), "w", encoding="utf-8") as fh:
            fh.write("node_modules/\nCLAUDE.local.md\nnotes/\n")
        git_run(self.repo, "add", ".claude/qstack.json", ".gitignore")
        git_run(self.repo, "commit", "-q", "-m", "chore: configure worktrees")
        git_run(self.repo, "push", "-q", "-u", "origin", "main")

        main_local = os.path.join(self.repo, "CLAUDE.local.md")
        with open(main_local, "w", encoding="utf-8") as fh:
            fh.write("precious-personal-rules\n")

        # 1. REMOVABLE: merged into origin/main, clean, only node_modules + symlink CLAUDE.local.md.
        wt_rem = os.path.join(self.repo, ".worktree", "2026-11-20-fix-merged")
        git_run(self.repo, "worktree", "add", "--no-track", "-b", "fix/merged", wt_rem, "origin/main")
        os.makedirs(os.path.join(wt_rem, "node_modules", "pkg"), exist_ok=True)
        with open(os.path.join(wt_rem, "node_modules", "pkg", "index.js"), "w", encoding="utf-8") as fh:
            fh.write("x\n")
        os.symlink(main_local, os.path.join(wt_rem, "CLAUDE.local.md"))

        # 2. DESKTOP-APP: merged + clean under .claude/worktrees/ -> NEVER removed.
        wt_desk = os.path.join(self.repo, ".claude", "worktrees", "desktop-session-1")
        git_run(self.repo, "worktree", "add", "--no-track", "-b", "claude/desktop-1", wt_desk, "origin/main")

        # 3. KEEP (dirty): merged but has tracked edit.
        wt_dirty = os.path.join(self.repo, ".worktree", "2026-11-20-dirty")
        git_run(self.repo, "worktree", "add", "--no-track", "-b", "fix/dirty", wt_dirty, "origin/main")
        with open(os.path.join(wt_dirty, "wip.txt"), "w", encoding="utf-8") as fh:
            fh.write("uncommitted\n")

        # 4. KEEP (ahead): has unmerged commit ahead of origin/main.
        wt_ahead = os.path.join(self.repo, ".worktree", "2026-11-20-ahead")
        git_run(self.repo, "worktree", "add", "--no-track", "-b", "feat/ahead", wt_ahead, "origin/main")
        git_run(wt_ahead, "commit", "--allow-empty", "-q", "-m", "unmerged work")

        # 5. KEEP (non-regenerable leftovers): merged + clean tracked, but ignored notes/scratch.md.
        wt_left = os.path.join(self.repo, ".worktree", "2026-11-20-leftover")
        git_run(self.repo, "worktree", "add", "--no-track", "-b", "fix/leftover", wt_left, "origin/main")
        os.makedirs(os.path.join(wt_left, "notes"), exist_ok=True)
        with open(os.path.join(wt_left, "notes", "scratch.md"), "w", encoding="utf-8") as fh:
            fh.write("keep me\n")

        # Dry-run scan removes nothing.
        scan = run(["worktree", "sweep", "--json"], self.repo, self.home)
        self.assertEqual(scan.returncode, 0, scan.stderr)
        sdata = json.loads(scan.stdout)
        self.assertEqual(sdata["counts"], {"REMOVABLE": 1, "KEEP": 3, "DESKTOP-APP": 1, "MISSING": 0})
        self.assertTrue(os.path.isdir(wt_rem))

        # Apply removes ONLY wt_rem, leaves main_local intact, preserves all KEEP + DESKTOP-APP worktrees.
        applied = run(["worktree", "sweep", "--apply", "--json"], self.repo, self.home)
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        adata = json.loads(applied.stdout)["applied"]
        self.assertEqual(len(adata["removed"]), 1)
        self.assertEqual(os.path.realpath(adata["removed"][0]["path"]), os.path.realpath(wt_rem))
        self.assertTrue(adata["removed"][0]["branchDeleted"])
        self.assertEqual(adata["failed"], [])
        self.assertFalse(os.path.exists(wt_rem))
        self.assertTrue(os.path.isfile(main_local))
        with open(main_local, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "precious-personal-rules\n")
        for kept in (wt_desk, wt_dirty, wt_ahead, wt_left):
            self.assertTrue(os.path.isdir(kept), f"expected {kept} to survive")

        # Stats recorded the sweep.
        st = json.loads(run(["stats", "--json"], self.repo, self.home).stdout)
        self.assertEqual(st["worktreeSweep"], {"runs": 1, "removed": 1, "failures": 0})

    def test_session_context_antigravity_and_sync_antigravity(self):
        # Outside opted-in repo: emits {}.
        out_outside = run(
            ["session-context", "--runtime", "antigravity", "--format", "antigravity-hook"],
            self.tmp.name,
            self.home,
            stdin=json.dumps({"workspacePaths": [self.tmp.name]}),
        )
        self.assertEqual(out_outside.returncode, 0)
        self.assertEqual(json.loads(out_outside.stdout), {})

        # Inside opted-in repo via workspacePaths[0]: emits injectSteps.
        out_in = run(
            ["session-context", "--runtime", "antigravity", "--format", "antigravity-hook"],
            self.tmp.name,
            self.home,
            stdin=json.dumps({"conversationId": "c1", "workspacePaths": [self.repo]}),
        )
        self.assertEqual(out_in.returncode, 0, out_in.stderr)
        payload = json.loads(out_in.stdout)
        msg = payload["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("qstack rules for this project", msg)
        self.assertIn("Antigravity runtime adapter", msg)

        # Pre-seed .agents/skills (stale locked wrapper + stale flow wrapper + custom skill + custom override) and hooks.json.
        agents_dir = os.path.join(self.repo, ".agents")
        for rel, body in (
            ("skills/write-spec/SKILL.md", "# write-spec (Antigravity live wrapper for `qstack:write-spec`)\nold\n"),
            ("skills/flow/SKILL.md", "# flow (Antigravity live wrapper for `qstack:flow`)\nold\n"),
            ("skills/triage/SKILL.md", "---\nname: triage\ndescription: custom user triage\n---\ncustom override\n"),
            ("skills/my-custom/SKILL.md", "---\nname: my-custom\ndescription: custom\n---\ncustom\n"),
        ):
            p = os.path.join(agents_dir, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(body)
        existing_hooks = {
            "claude-workflow-session-start": {
                "SessionStart": [{"type": "command", "command": "./hooks/session-start.sh", "timeout": 25}]
            }
        }
        hooks_path = os.path.join(agents_dir, "hooks.json")
        with open(hooks_path, "w", encoding="utf-8") as fh:
            json.dump(existing_hooks, fh)

        def read_text(p):
            with open(p, encoding="utf-8") as fh:
                return fh.read()

        bin_dir = os.path.join(self.home, ".local", "bin")
        # Dry run touches nothing.
        dry = run(["sync-antigravity", "--repo", self.repo, "--bin-dir", bin_dir, "--dry-run"], self.repo, self.home)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertTrue(os.path.exists(os.path.join(agents_dir, "skills", "write-spec", "SKILL.md")))
        self.assertNotIn("qstack", json.loads(read_text(hooks_path)))

        # Real sync (default omits optional dashboard unless installed or --with-dashboard).
        # Also pre-seed a stale qstack-managed dashboard wrapper to confirm it gets cleaned up cleanly.
        os.makedirs(os.path.join(agents_dir, "skills", "dashboard"), exist_ok=True)
        with open(os.path.join(agents_dir, "skills", "dashboard", "SKILL.md"), "w", encoding="utf-8") as fh:
            fh.write("<!-- qstack-wrapper: dashboard -->\nstale\n")

        synced = run(["sync-antigravity", "--repo", self.repo, "--bin-dir", bin_dir], self.repo, self.home)
        self.assertEqual(synced.returncode, 0, synced.stderr)
        # 19 core wrappers exist (flow updated, sdd created, stale dashboard removed; locked skills deleted/skipped; triage custom untouched).
        self.assertFalse(os.path.exists(os.path.join(agents_dir, "skills", "write-spec", "SKILL.md")))
        self.assertFalse(os.path.exists(os.path.join(agents_dir, "skills", "dashboard", "SKILL.md")))
        self.assertIn("Removed optional: dashboard", synced.stdout)
        for locked in ("autopilot", "project-manager", "write-plan", "execute-plan", "wayfinder", "handoff", "reframe", "create-verification-skill", "sharpen"):
            self.assertFalse(os.path.exists(os.path.join(agents_dir, "skills", locked, "SKILL.md")))
        self.assertTrue(os.path.isfile(os.path.join(agents_dir, "skills", "flow", "SKILL.md")))
        self.assertIn("<!-- qstack-wrapper: flow -->", read_text(os.path.join(agents_dir, "skills", "flow", "SKILL.md")))
        self.assertTrue(os.path.isfile(os.path.join(agents_dir, "skills", "sdd", "SKILL.md")))
        sdd_wrapper = read_text(os.path.join(agents_dir, "skills", "sdd", "SKILL.md"))
        self.assertIn("<!-- qstack-wrapper: sdd -->", sdd_wrapper)
        self.assertIn(os.path.join(ROOT, "skills", "sdd", "stages.md"), sdd_wrapper)
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", sdd_wrapper)
        self.assertIn("custom override", read_text(os.path.join(agents_dir, "skills", "triage", "SKILL.md")))
        self.assertIn("custom", read_text(os.path.join(agents_dir, "skills", "my-custom", "SKILL.md")))
        self.assertIn("leaving non-qstack skill untouched", synced.stderr)

        # Hooks preserved + qstack hook added.
        hooks_after = json.loads(read_text(hooks_path))
        self.assertIn("claude-workflow-session-start", hooks_after)
        self.assertIn("qstack", hooks_after)
        self.assertIn("--runtime antigravity --format antigravity-hook", hooks_after["qstack"]["SessionStart"][0]["command"])

        # Re-running sync-antigravity is idempotent.
        again = run(["sync-antigravity", "--repo", self.repo, "--bin-dir", bin_dir], self.repo, self.home)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("created=0 updated=0 unchanged=19", again.stdout)
        self.assertIn("Hooks:            unchanged", again.stdout)

        # Opt-in `--with-dashboard` adds the single-hop companion dashboard wrapper pointing to `bin/qstack-dashboard`.
        with_dash = run(["sync-antigravity", "--repo", self.repo, "--bin-dir", bin_dir, "--with-dashboard"], self.repo, self.home)
        self.assertEqual(with_dash.returncode, 0, with_dash.stderr)
        dash_wrapper = os.path.join(agents_dir, "skills", "dashboard", "SKILL.md")
        self.assertTrue(os.path.isfile(dash_wrapper))
        dash_text = read_text(dash_wrapper)
        self.assertIn("<!-- qstack-wrapper: dashboard -->", dash_text)
        self.assertIn(os.path.join(ROOT, "plugins", "qstack-dashboard", "bin", "qstack-dashboard"), dash_text)
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", dash_text)

        # Opt-out `--without-dashboard` removes the managed wrapper again cleanly.
        without_dash = run(["sync-antigravity", "--repo", self.repo, "--bin-dir", bin_dir, "--without-dashboard"], self.repo, self.home)
        self.assertEqual(without_dash.returncode, 0, without_dash.stderr)
        self.assertFalse(os.path.exists(dash_wrapper))

        # Installing qstack-dashboard into plugin cache causes default `sync-antigravity` to auto-include it.
        dash_cache = os.path.join(self.home, ".claude", "plugins", "cache", "qstack", "qstack-dashboard", "0.9.2")
        shutil.copytree(os.path.join(ROOT, "plugins", "qstack-dashboard"), dash_cache, ignore=shutil.ignore_patterns("__pycache__"))
        auto_dash = run(["sync-antigravity", "--repo", self.repo, "--bin-dir", bin_dir], self.repo, self.home)
        self.assertEqual(auto_dash.returncode, 0, auto_dash.stderr)
        self.assertTrue(os.path.isfile(dash_wrapper))
        self.assertIn(os.path.join(dash_cache, "bin", "qstack-dashboard"), read_text(dash_wrapper))

    def test_session_context_inlines_effective_facts_and_economy_rules(self):
        # Default config: compact effective facts + fast-path + deterministic CLI + Pace rules preserved.
        default_out = run(["session-context"], self.repo, self.home)
        self.assertEqual(default_out.returncode, 0, default_out.stderr)
        text = default_out.stdout
        self.assertIn("## Effective project facts", text)
        self.assertIn("`agentMerge=allowed`", text)
        self.assertIn("`method=merge`", text)
        self.assertIn("`^\\.claude/`", text)
        self.assertIn("**Reviewers (`reviewers.default`):** `auto`", text)
        self.assertIn("## Fast-path & tool economy", text)
        self.assertIn("Deterministic CLI first", text)
        self.assertIn("qstack hold-check <pr>", text)
        self.assertIn("qstack merge-watch <pr>", text)
        self.assertIn("qstack evidence record", text)
        self.assertIn("an arena, a swarm or an autopilot", text)
        self.assertNotIn("{{", text)

        # Full config: all optional facts rendered in <= 10 lines, empty reviewers -> none (disabled).
        self.write_json(".claude/qstack.json", {
            "version": 1,
            "docs": {"workflow": "docs/workflow.md"},
            "board": {"enabled": True, "number": 6},
            "merge": {
                "agentMerge": "never",
                "method": "squash",
                "anchorCheck": "ci/build",
                "holdPaths": ["^infra/"],
                "highRiskPaths": ["^db/"],
                "requireEvidence": ["review", "test"],
            },
            "tests": {
                "never": [{"command": "npm run test:all", "why": "CI runs it"}],
                "targeted": [
                    {"name": "Unit", "command": "pytest tests/unit", "cwd": "svc"},
                    {"name": "Lint", "command": "ruff check"},
                ],
            },
        })
        self.write_json(".claude/qstack.local.json", {"reviewers": {"default": []}})
        rich = run(["session-context"], self.repo, self.home).stdout
        self.assertIn("`agentMerge=never`", rich)
        self.assertIn("`method=squash`", rich)
        self.assertIn("`anchorCheck=ci/build`", rich)
        self.assertIn("`requireEvidence=review,test`", rich)
        self.assertIn("`^infra/`", rich)
        self.assertIn("`^db/`", rich)
        self.assertIn("**Reviewers (`reviewers.default`):** none (disabled)", rich)
        self.assertIn("`npm run test:all`", rich)
        self.assertIn("Unit: `pytest tests/unit` (`svc/`)", rich)
        self.assertIn("`board.enabled=true` (project #6)", rich)
        self.assertIn("`docs/workflow.md`", rich)
        self.assertNotIn("{{", rich)
        self.assertLess(len(rich), 10000)

        # Verify Effective project facts block stays <= 10 compact lines.
        facts_section = rich.split("## Effective project facts\n", 1)[1].split("\n## ", 1)[0].strip()
        fact_lines = [ln for ln in facts_section.splitlines() if ln.strip()]
        self.assertLessEqual(len(fact_lines), 10, fact_lines)

        # > 5 targeted entries collapse to a count.
        self.write_json(".claude/qstack.json", {
            "version": 1,
            "tests": {
                "targeted": [{"name": f"Suite {i}", "command": f"pytest t{i}"} for i in range(6)],
            },
        })
        many = run(["session-context"], self.repo, self.home).stdout
        self.assertIn("6 entries configured", many)

    def test_sync_antigravity_inlines_single_hop_skills_and_resolves_paths(self):
        bin_dir = os.path.join(self.home, ".local", "bin")
        res = run(["sync-antigravity", "--repo", self.repo, "--bin-dir", bin_dir, "--no-hooks"], self.repo, self.home)
        self.assertEqual(res.returncode, 0, res.stderr)

        def read_skill(name):
            with open(os.path.join(self.repo, ".agents", "skills", name, "SKILL.md"), encoding="utf-8") as fh:
                return fh.read()

        # flow: single-hop body inlined, ${CLAUDE_PLUGIN_ROOT} resolved, no 2-hop read_file pointer, no companion note.
        flow_text = read_skill("flow")
        self.assertIn("<!-- qstack-wrapper: flow -->", flow_text)
        self.assertIn("# flow", flow_text)
        self.assertNotIn("Call `read_file` on", flow_text)
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", flow_text)
        self.assertIn(os.path.join(ROOT, "bin", "qstack"), flow_text)
        self.assertNotIn("Companion `.md` files", flow_text)
        self.assertIn("Do NOT use for questions about the workflow", flow_text)

        # arena: companion note + resolved backends.md link + empty reviewers.default skip rule.
        arena_text = read_skill("arena")
        self.assertIn("<!-- qstack-wrapper: arena -->", arena_text)
        self.assertIn("Companion `.md` files referenced below live in", arena_text)
        self.assertIn(os.path.join(ROOT, "skills", "peer-review-code", "backends.md"), arena_text)
        self.assertIn("if `cfg.reviewers.default` is empty (`[]`), skip the", arena_text)
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", arena_text)

        # peer-review-code: companion files + compacted description retains trigger cues without broken punctuation.
        pr_code_text = read_skill("peer-review-code")
        self.assertIn("<!-- qstack-wrapper: peer-review-code -->", pr_code_text)
        self.assertIn("Companion `.md` files referenced below live in", pr_code_text)
        self.assertIn(os.path.join(ROOT, "skills", "peer-review-code", "backends.md"), pr_code_text)
        self.assertIn("Use after finishing a feature/task", pr_code_text)
        self.assertIn("用 antigravity review", pr_code_text)

    def test_qstack_user_file_env_override_and_case_insensitive_task_state(self):
        # Write host-like user file under self.home/.claude/qstack.json.
        self.write_json(".claude/qstack.json", {
            "autonomy": {"commitWhenVerified": True},
            "reviewers": {"default": ["antigravity"]},
        }, base=self.home)

        # Unset QSTACK_USER_FILE reads ~/.claude/qstack.json.
        base_cfg = json.loads(run(["config"], self.repo, self.home).stdout)
        self.assertTrue(base_cfg["autonomy"]["commitWhenVerified"])
        self.assertEqual(base_cfg["reviewers"]["default"], ["antigravity"])

        # QSTACK_USER_FILE="" hermetically disables ~/.claude/qstack.json.
        iso_out = run(["config"], self.repo, self.home, extra_env={"QSTACK_USER_FILE": ""})
        self.assertEqual(iso_out.returncode, 0, iso_out.stderr)
        iso_cfg = json.loads(iso_out.stdout)
        self.assertFalse(iso_cfg["autonomy"]["commitWhenVerified"])
        self.assertEqual(iso_cfg["reviewers"]["default"], ["auto"])
        sources_out = run(["sources"], self.repo, self.home, extra_env={"QSTACK_USER_FILE": ""}).stdout
        self.assertIn("absent   personal (all projects)", sources_out)

        # QSTACK_USER_FILE=<path> reads that alternate user config file.
        alt_user = self.write_json("alt-user.json", {
            "autonomy": {"commitWhenVerified": True},
            "reviewers": {"default": ["claude"]},
        }, base=self.tmp.name)
        alt_cfg = json.loads(run(["config"], self.repo, self.home, extra_env={"QSTACK_USER_FILE": alt_user}).stdout)
        self.assertTrue(alt_cfg["autonomy"]["commitWhenVerified"])
        self.assertEqual(alt_cfg["reviewers"]["default"], ["claude"])

        # Case-insensitive issue state check in `qstack task start` / `resolve_current_issue` (OPEN / CLOSED).
        bare = os.path.join(self.tmp.name, "task-origin.git")
        git_run(self.tmp.name, "init", "--bare", "-q", "-b", "main", bare)
        git_run(self.repo, "remote", "set-url", "origin", bare)
        git_run(self.repo, "push", "-q", "-u", "origin", "main")
        self.write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "board": {"enabled": False},
        })

        import shutil
        fake_bin = os.path.join(self.tmp.name, "fake-gh-bin")
        os.makedirs(fake_bin, exist_ok=True)
        gh_path = os.path.join(fake_bin, "gh")
        shutil.copy(os.path.join(ROOT, "tests", "fake_gh.py"), gh_path)
        os.chmod(gh_path, 0o755)
        scenario_path = os.path.join(self.tmp.name, "task-state-scenario.json")
        with open(scenario_path, "w", encoding="utf-8") as fh:
            json.dump({
                "issues": {
                    "42": {"number": 42, "state": "OPEN", "title": "Uppercase open issue"},
                    "43": {"number": 43, "state": "CLOSED", "title": "Uppercase closed issue"},
                }
            }, fh)
        gh_env = {
            "FAKE_GH": scenario_path,
            "PATH": fake_bin + os.pathsep + os.environ["PATH"],
            "QSTACK_USER_FILE": "",
        }
        started = run(["task", "start", "42"], self.repo, self.home, extra_env=gh_env)
        self.assertEqual(started.returncode, 0, started.stdout + started.stderr)
        self.assertIn("Action: created", started.stdout)

        closed = run(["task", "start", "43"], self.repo, self.home, extra_env=gh_env)
        self.assertEqual(closed.returncode, 1)
        self.assertIn("#43 is CLOSED", closed.stderr)

        # resolve_current_issue also rejects uppercase CLOSED when inferred from branch name.
        git_run(self.repo, "checkout", "-q", "-b", "43-uppercase-closed")
        status_closed = run(["task", "status"], self.repo, self.home, extra_env=gh_env)
        self.assertEqual(status_closed.returncode, 1)
        self.assertIn("#43 is closed", status_closed.stderr)

    def test_sync_antigravity_version_stamp_and_doctor_staleness_warning(self):
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
            cur_ver = json.load(fh)["version"]
        bin_dir = os.path.join(self.home, ".local", "bin")
        synced = run(["sync-antigravity", "--repo", self.repo, "--bin-dir", bin_dir], self.repo, self.home)
        self.assertEqual(synced.returncode, 0, synced.stderr)
        flow_wrapper = os.path.join(self.repo, ".agents", "skills", "flow", "SKILL.md")
        with open(flow_wrapper, encoding="utf-8") as fh:
            flow_txt = fh.read()
        self.assertIn(f"<!-- qstack-version: {cur_ver} -->", flow_txt)

        doc_clean = run(["doctor"], self.repo, self.home)
        self.assertEqual(doc_clean.returncode, 0, doc_clean.stdout + doc_clean.stderr)
        self.assertNotIn("stale qstack wrapper", doc_clean.stdout)

        # Simulate stale wrapper left from an older plugin version -> doctor emits WARN.
        with open(flow_wrapper, "w", encoding="utf-8") as fh:
            fh.write(flow_txt.replace(f"<!-- qstack-version: {cur_ver} -->", "<!-- qstack-version: 0.8.0 -->"))
        doc_stale = run(["doctor"], self.repo, self.home)
        self.assertEqual(doc_stale.returncode, 0, doc_stale.stdout + doc_stale.stderr)
        self.assertIn("WARN  .agents/skills/ has 1 stale qstack wrapper(s): flow (0.8.0 !=", doc_stale.stdout)


if __name__ == "__main__":
    unittest.main()
