"""Tests for bin/qstack. Run: python3 -m unittest discover -s tests -v"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
QSTACK = os.path.join(ROOT, "bin", "qstack")


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def run(args, cwd, home, stdin=None):
    env = dict(os.environ, HOME=home)
    return subprocess.run([sys.executable, "-I", QSTACK, *args], cwd=cwd, env=env, input=stdin, capture_output=True, text=True)


class QstackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home")
        self.repo = os.path.join(self.tmp.name, "repo")
        os.makedirs(os.path.join(self.home, ".claude"))
        os.makedirs(os.path.join(self.repo, ".claude"))
        git = lambda *a: subprocess.run(["git", *a], cwd=self.repo, check=True, capture_output=True)
        git("init", "-q", "-b", "main")
        git("remote", "add", "origin", "git@github.com:acme/widgets.git")

    def write(self, rel, data, base=None):
        path = os.path.join(base or self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def config(self):
        out = run(["config"], self.repo, self.home)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout), out.stderr

    def test_defaults_and_git_facts(self):
        self.write(".claude/qstack.json", {"version": 1})
        cfg, _ = self.config()
        self.assertEqual(cfg["repo"]["slug"], "acme/widgets")
        self.assertEqual(cfg["repo"]["defaultBranch"], "main")
        self.assertEqual(os.path.realpath(cfg["repo"]["mainCheckout"]), os.path.realpath(self.repo))
        self.assertFalse(cfg["autonomy"]["mergeOnGreen"])
        self.assertIn("^\\.agents/", cfg["merge"]["holdPaths"])
        self.assertNotIn("readThrough", cfg)

    def test_all_bundled_skills_are_self_contained_and_valid(self):
        import re
        skills_dir = os.path.join(ROOT, "skills")
        dirs = sorted(d for d in os.listdir(skills_dir) if os.path.isdir(os.path.join(skills_dir, d)))
        self.assertGreaterEqual(len(dirs), 24)
        link_re = re.compile(r"\]\(([^)\s]+)\)")
        for name in dirs:
            skill_md = os.path.join(skills_dir, name, "SKILL.md")
            self.assertTrue(os.path.isfile(skill_md), f"missing {skill_md}")
            text = read(skill_md)
            self.assertIn(f"name: {name}\n", text, f"frontmatter name mismatch in {skill_md}")
            self.assertNotIn("/setup-matt-pocock-skills", text, skill_md)
            self.assertNotIn("mattpocock-skills:", text, skill_md)
            self.assertNotIn("qstack resolve", text, skill_md)
            # Check relative markdown links resolve inside the skill folder.
            cleaned = re.sub(r"(?ms)^```.*?^```[^\n]*$", "", text)
            cleaned = re.sub(r"`[^`\n]*`", "", cleaned)
            for target in link_re.findall(cleaned):
                if target.startswith(("http://", "https://", "#", "/")):
                    continue
                rel = target.split("#", 1)[0]
                if "." not in os.path.basename(rel):
                    continue
                resolved = os.path.normpath(os.path.join(skills_dir, name, rel))
                self.assertTrue(os.path.isfile(resolved), f"broken link {target} in {skill_md}")

        # Outward-writing and manual-only skills must stay locked in both Claude Code and Codex.
        for locked in ("to-spec", "to-tickets", "implement-spec", "triage", "wayfinder", "handoff"):
            text = read(os.path.join(skills_dir, locked, "SKILL.md"))
            self.assertIn("disable-model-invocation: true", text, f"{locked} must lock model invocation")
            codex_yaml = os.path.join(skills_dir, locked, "agents", "openai.yaml")
            self.assertTrue(os.path.isfile(codex_yaml), f"missing {codex_yaml}")
            self.assertIn("allow_implicit_invocation: false", read(codex_yaml), codex_yaml)

    def test_default_hold_paths_include_dot_agents(self):
        self.write(".claude/qstack.json", {"version": 1})
        held = run(["hold-check", "--stdin"], self.repo, self.home, stdin="src/app.ts\n.agents/rules/local.md\n")
        self.assertEqual(held.returncode, 1)
        self.assertEqual(held.stdout.split(), [".agents/rules/local.md"])

    def test_team_file_overrides_defaults_and_objects_merge(self):
        self.write(".claude/qstack.json", {"merge": {"anchorCheck": "ci/build"}, "pace": {"arena": {"candidates": 2}}})
        cfg, _ = self.config()
        self.assertEqual(cfg["merge"]["anchorCheck"], "ci/build")
        self.assertEqual(cfg["merge"]["method"], "merge")  # sibling key kept
        self.assertEqual(cfg["pace"]["arena"], {"candidates": 2, "maxCandidates": 5, "budgetMinutes": 30})

    def test_personal_layers_set_only_personal_sections(self):
        self.write(".claude/qstack.json", {"merge": {"method": "merge"}})
        self.write(".claude/qstack.json", {"autonomy": {"commitWhenVerified": True}, "merge": {"method": "squash"}}, base=self.home)
        self.write(".claude/qstack.local.json", {"autonomy": {"mergeOnGreen": True}, "shared": {"rules": ["x"]}})
        cfg, err = self.config()
        self.assertTrue(cfg["autonomy"]["commitWhenVerified"])
        self.assertTrue(cfg["autonomy"]["mergeOnGreen"])
        self.assertEqual(cfg["merge"]["method"], "merge")  # the personal file could not relax it
        self.assertEqual(cfg["shared"]["rules"], [])
        self.assertIn("'merge' is a team section", err)
        self.assertIn("'shared' is a team section", err)

    def test_team_cap_forces_merge_on_green_off(self):
        self.write(".claude/qstack.json", {"merge": {"agentMerge": "never"}})
        self.write(".claude/qstack.local.json", {"autonomy": {"mergeOnGreen": True}})
        cfg, err = self.config()
        self.assertFalse(cfg["autonomy"]["mergeOnGreen"])
        self.assertIn("forced to false", err)

    def test_worktree_without_the_file_reads_the_main_checkouts(self):
        # An untracked (local-only) configuration exists only in the main checkout.
        self.write(".claude/qstack.json", {"merge": {"anchorCheck": "ci/local"}})
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "init"], cwd=self.repo, check=True)
        worktree = os.path.join(self.tmp.name, "wt")
        subprocess.run([*git, "worktree", "add", "-q", "-b", "topic", worktree], cwd=self.repo, check=True, capture_output=True)
        out = run(["get", "merge.anchorCheck"], worktree, self.home)
        self.assertEqual(out.stdout.strip(), "ci/local", out.stderr)
        # A worktree that has its own copy (a tracked configuration) reads its own.
        self.write(".claude/qstack.json", {"merge": {"anchorCheck": "ci/branch"}}, base=worktree)
        self.assertEqual(run(["get", "merge.anchorCheck"], worktree, self.home).stdout.strip(), "ci/branch")

    def test_unknown_key_warns(self):
        self.write(".claude/qstack.json", {"merge": {"methud": "merge"}})
        _, err = self.config()
        self.assertIn("unknown key 'merge.methud'", err)

    def test_get(self):
        self.write(".claude/qstack.json", {"merge": {"anchorCheck": "ci/build"}})
        self.assertEqual(run(["get", "merge.anchorCheck"], self.repo, self.home).stdout.strip(), "ci/build")
        self.assertEqual(run(["get", "docs.workflow"], self.repo, self.home).returncode, 1)  # null
        self.assertEqual(run(["get", "no.such"], self.repo, self.home).returncode, 1)

    def test_hold_check(self):
        self.write(".claude/qstack.json", {"merge": {"holdPaths": ["^\\.claude/", "(^|/)(AGENTS|CLAUDE)\\.md$", "^docs/agents/"]}})
        held = run(["hold-check", "--stdin"], self.repo, self.home, stdin="src/a.ts\napps/web/AGENTS.md\ndocs/agents/workflow.md\n")
        self.assertEqual(held.returncode, 1)
        self.assertEqual(held.stdout.split(), ["apps/web/AGENTS.md", "docs/agents/workflow.md"])
        self.assertEqual(run(["hold-check", "--stdin"], self.repo, self.home, stdin="src/a.ts\ndocs/AGENTS.md.bak\n").returncode, 0)
        self.assertEqual(run(["hold-check", "--stdin"], self.repo, self.home, stdin="").returncode, 2)

    def test_doctor_fails_without_team_file_and_on_missing_path(self):
        self.assertEqual(run(["doctor"], self.repo, self.home).returncode, 1)
        self.write(".claude/qstack.json", {"docs": {"workflow": "docs/workflow.md"}})
        out = run(["doctor"], self.repo, self.home)
        self.assertEqual(out.returncode, 1)
        self.assertIn("FAIL  docs.workflow = docs/workflow.md", out.stdout)
        os.makedirs(os.path.join(self.repo, "docs"))
        with open(os.path.join(self.repo, "docs", "workflow.md"), "w", encoding="utf-8"):
            pass
        self.assertEqual(run(["doctor"], self.repo, self.home).returncode, 0)

    def test_worker_rules_render(self):
        self.write(".claude/qstack.json", {
            "tests": {"targeted": [{"name": "Unit", "command": "make test FILE=<file>", "cwd": "svc"}],
                      "never": [{"command": "make test-all", "why": "CI runs it"}]},
            "shared": {"rules": ["Staging database is read-only."]}})
        out = run(["worker-rules"], self.repo, self.home)
        self.assertEqual(out.returncode, 0, out.stderr)
        path = out.stdout.strip()
        self.assertTrue(path.endswith(os.path.join(".git", "qstack", "worker-rules.md")))
        text = read(path)
        self.assertIn("`make test FILE=<file>` (run from `svc/`)", text)
        self.assertIn("Never run `make test-all` (CI runs it).", text)
        self.assertIn("- Staging database is read-only.", text)
        self.assertIn(f"Read {path} before anything else.", text)
        self.assertNotIn("{{", text)

    def test_session_context_only_in_opted_in_project(self):
        self.assertEqual(run(["session-context"], self.repo, self.home).stdout, "")
        self.write(".claude/qstack.json", {"pace": {"prBudgetMinutes": 45}})
        self.write(".claude/qstack.local.json", {"autonomy": {"mergeOnGreen": True}})
        text = run(["session-context"], self.repo, self.home).stdout
        self.assertIn("PR open, 45 minutes", text)
        self.assertIn("On: mergeOnGreen.", text)
        self.assertNotIn("{{", text)
        self.assertLess(len(text), 10000)  # the hook context cap

    def test_get_lines_prints_a_list_one_item_per_line(self):
        self.write(".claude/qstack.json", {"worktree": {"linked": ["CLAUDE.local.md", ".claude/hooks"]}})
        out = run(["get", "--lines", "worktree.linked"], self.repo, self.home)
        self.assertEqual(out.stdout.split("\n"), ["CLAUDE.local.md", ".claude/hooks", ""])

    def test_worktree_leftovers_lists_only_what_is_not_regenerable(self):
        self.write(".claude/qstack.json", {"worktree": {
            "linked": ["LOCAL.md", ".tool/hooks"], "copied": ["apps/*/.env.local"],
            "regenerable": ["node_modules", ".husky/_", "*.tsbuildinfo"]}})
        with open(os.path.join(self.repo, ".gitignore"), "w", encoding="utf-8") as fh:
            fh.write("node_modules/\nLOCAL.md\n.tool/hooks\n.env.local\n.husky/_\n*.tsbuildinfo\nnotes/\nsecret.txt\n")
        for rel in ("node_modules/a/index.js", "pkg/node_modules/b.js", "LOCAL.md", ".tool/hooks/x.sh", "apps/web/.env.local",
                    ".husky/_/h", "pkg/x.tsbuildinfo", "notes/plan.md", "secret.txt"):
            path = os.path.join(self.repo, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("x")
        out = run(["worktree-leftovers", self.repo], self.repo, self.home)
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertEqual(sorted(out.stdout.split()), ["notes/", "secret.txt"])
        os.unlink(os.path.join(self.repo, "secret.txt"))
        os.unlink(os.path.join(self.repo, "notes", "plan.md"))
        os.rmdir(os.path.join(self.repo, "notes"))
        self.assertEqual(run(["worktree-leftovers", self.repo], self.repo, self.home).returncode, 0)

    def test_worktree_leftovers_expands_ignored_dir_with_allowlisted_copied_file(self):
        self.write(".claude/qstack.json", {"worktree": {
            "linked": ["CLAUDE.local.md"],
            "copied": [".agents/rules/claude-local.md", "apps/*/.env.local"],
            "regenerable": ["node_modules", ".DS_Store"],
        }})
        with open(os.path.join(self.repo, ".gitignore"), "w", encoding="utf-8") as fh:
            fh.write(".agents/\n")
        allowed = os.path.join(self.repo, ".agents", "rules", "claude-local.md")
        os.makedirs(os.path.dirname(allowed), exist_ok=True)
        with open(allowed, "w", encoding="utf-8") as fh:
            fh.write("local rules\n")
        # Git collapses `.agents/` to a single ignored dir entry; it contains only the allowlisted file.
        ok = run(["worktree-leftovers", self.repo], self.repo, self.home)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        # Adding an unallowlisted sibling file inside `.agents/rules/` must still be caught.
        extra = os.path.join(self.repo, ".agents", "rules", "extra.md")
        with open(extra, "w", encoding="utf-8") as fh:
            fh.write("unexpected\n")
        bad = run(["worktree-leftovers", self.repo], self.repo, self.home)
        self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
        self.assertEqual(bad.stdout.split(), [".agents/rules/extra.md"])

    def test_init_never_overwrites(self):
        self.assertEqual(run(["init"], self.repo, self.home).returncode, 0)
        starter = json.loads(read(os.path.join(self.repo, ".claude", "qstack.json")))
        self.assertNotIn("autonomy", starter)
        self.assertEqual(run(["init"], self.repo, self.home).returncode, 1)


if __name__ == "__main__":
    unittest.main()
