"""Tests for the runtime adapters: `session-context` for Antigravity and `sync-antigravity`."""

import json
import os
import shutil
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


def run(args, cwd, home, stdin=None, extra_env=None, cli=QSTACK):
    env = dict(os.environ, HOME=home)
    for key in RUNTIME_ENV_KEYS:
        env.pop(key, None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-I", cli, *args],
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


class AdaptersTest(unittest.TestCase):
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
        link = os.path.join(self.home, ".claude", "qstack", "current", "qstack-dashboard")
        self.assertEqual(os.path.realpath(link), os.path.realpath(dash_cache))
        self.assertIn(os.path.join(link, "bin", "qstack-dashboard"), read_text(dash_wrapper))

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
            fh.write(flow_txt.replace(f"<!-- qstack-version: {cur_ver} -->", "<!-- qstack-version: 0.8.0 -->") + "old text\n")
        doc_stale = run(["doctor"], self.repo, self.home)
        self.assertEqual(doc_stale.returncode, 0, doc_stale.stdout + doc_stale.stderr)
        self.assertIn("WARN  .agents/skills/ has 1 stale qstack wrapper(s): flow (0.8.0 !=", doc_stale.stdout)

    def install(self, version, flow_text=""):
        """A copy of this checkout as the plugin cache holds it, with its own version and flow text."""
        root = os.path.join(self.home, ".claude", "plugins", "cache", "qstack", "qstack", version)
        for name in ("bin", "lib", "rules", "skills", ".claude-plugin"):
            shutil.copytree(os.path.join(ROOT, name), os.path.join(root, name), ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(os.path.join(ROOT, "defaults.json"), root)
        with open(os.path.join(root, ".claude-plugin", "plugin.json"), "w", encoding="utf-8") as fh:
            json.dump({"name": "qstack", "version": version}, fh)
        with open(os.path.join(root, "skills", "flow", "SKILL.md"), "a", encoding="utf-8") as fh:
            fh.write(flow_text)
        return root

    def sync(self, root, *args):
        out = run(["sync-antigravity", "--repo", self.repo, "--no-shim", *args], self.repo, self.home,
                  cli=os.path.join(root, "bin", "qstack"))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        return out

    def wrappers(self):
        found = {}
        for folder, _dirs, files in os.walk(os.path.join(self.repo, ".agents", "skills")):
            for name in files:
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    found[os.path.basename(folder)] = fh.read()
        return found

    def test_an_upgrade_changes_only_the_wrappers_whose_skill_changed(self):
        link = os.path.join(self.home, ".claude", "qstack", "current", "qstack")
        self.sync(self.install("90.0.0"))
        first = self.wrappers()
        self.assertIn(os.path.join(link, "bin", "qstack"), first["flow"])
        self.assertFalse([name for name, text in first.items() if "plugins/cache" in text])
        self.assertTrue(os.path.isfile(os.path.join(link, "rules", "pace.md")))

        out = self.sync(self.install("90.0.1"))
        self.assertIn("created=0 updated=0", out.stdout)
        self.assertEqual(self.wrappers(), first)
        self.assertTrue(os.path.realpath(link).endswith("90.0.1"))
        doctor = run(["doctor"], self.repo, self.home, cli=os.path.join(link, "bin", "qstack"))
        self.assertNotIn("stale qstack wrapper", doctor.stdout)

        newest = self.install("90.0.2", flow_text="\nA new rule.\n")
        doctor = run(["doctor"], self.repo, self.home, cli=os.path.join(newest, "bin", "qstack"))
        self.assertIn("1 stale qstack wrapper(s): flow (90.0.0 != 90.0.2)", doctor.stdout)
        self.assertIn("created=0 updated=1", self.sync(newest).stdout)
        changed = {name for name, text in self.wrappers().items() if text != first[name]}
        self.assertEqual(changed, {"flow"})

    def test_a_dry_run_makes_no_link_and_a_folder_in_its_place_is_left_alone(self):
        current = os.path.join(self.home, ".claude", "qstack", "current")
        root = self.install("90.0.0")
        self.sync(root, "--dry-run")
        self.assertFalse(os.path.lexists(current))

        os.makedirs(os.path.join(current, "qstack"))
        out = self.sync(root)
        self.assertIn("is not a link", out.stderr)
        self.assertTrue(os.path.isdir(os.path.join(current, "qstack")))
        self.assertIn(os.path.join(os.path.realpath(root), "bin", "qstack"), self.wrappers()["flow"])


if __name__ == "__main__":
    unittest.main()
