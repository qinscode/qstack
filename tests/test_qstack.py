"""Tests for bin/qstack. Run: python3 -m unittest discover -s tests -v"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
QSTACK = os.path.join(ROOT, "bin", "qstack")


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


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
        self.assertEqual(len(dirs), 30)
        self.assertIn("peer-review-code", dirs)
        self.assertIn("peer-review-prd", dirs)
        self.assertIn("project-manager", dirs)
        self.assertIn("reframe", dirs)
        self.assertIn("sdd", dirs)
        self.assertIn("write-spec", dirs)
        self.assertIn("write-plan", dirs)
        self.assertIn("execute-plan", dirs)
        self.assertNotIn("dashboard", dirs)
        self.assertNotIn("codex-review-code", dirs)
        self.assertNotIn("codex-review-prd", dirs)
        self.assertNotIn("to-spec", dirs)
        self.assertNotIn("to-tickets", dirs)
        self.assertNotIn("implement-spec", dirs)
        link_re = re.compile(r"\]\(([^)\s]+)\)")
        for name in dirs:
            skill_md = os.path.join(skills_dir, name, "SKILL.md")
            self.assertTrue(os.path.isfile(skill_md), f"missing {skill_md}")
            text = read(skill_md)
            self.assertIn(f"name: {name}\n", text, f"frontmatter name mismatch in {skill_md}")
            self.assertNotIn("/setup-matt-pocock-skills", text, skill_md)
            # Claude Code replaces these with the skill's arguments, so an awk field arrives as another word.
            self.assertIsNone(re.search(r"\$\d", text), f"positional placeholder in {skill_md}")
            self.assertNotIn("mattpocock-skills:", text, skill_md)
            self.assertNotIn("qstack resolve", text, skill_md)
            self.assertNotIn("codex-review-code", text, skill_md)
            self.assertNotIn("codex-review-prd", text, skill_md)
            self.assertNotIn("qstack:to-spec", text, skill_md)
            self.assertNotIn("qstack:to-tickets", text, skill_md)
            self.assertNotIn("qstack:implement-spec", text, skill_md)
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
            codex_yaml = os.path.join(skills_dir, name, "agents", "openai.yaml")
            self.assertTrue(os.path.isfile(codex_yaml), f"missing {codex_yaml}")

        # Outward-writing and manual-only skills must stay locked in Claude Code and Codex.
        for locked in ("autopilot", "project-manager", "write-spec", "write-plan", "execute-plan", "triage", "wayfinder", "handoff", "reframe", "create-verification-skill", "sharpen"):
            text = read(os.path.join(skills_dir, locked, "SKILL.md"))
            self.assertIn("disable-model-invocation: true", text, f"{locked} must lock model invocation")
        for explicit_only in ("autopilot", "project-manager", "write-spec", "write-plan", "execute-plan", "triage", "wayfinder", "handoff", "reframe", "create-verification-skill", "sharpen", "sdd", "flow", "arena", "swarm"):
            codex_yaml = os.path.join(skills_dir, explicit_only, "agents", "openai.yaml")
            self.assertIn("allow_implicit_invocation: false", read(codex_yaml), codex_yaml)

        # Optional companion plugin `plugins/qstack-dashboard` must also be self-contained and valid.
        dash_root = os.path.join(ROOT, "plugins", "qstack-dashboard")
        dash_skill_md = os.path.join(dash_root, "skills", "dashboard", "SKILL.md")
        dash_oai = os.path.join(dash_root, "skills", "dashboard", "agents", "openai.yaml")
        dash_bin = os.path.join(dash_root, "bin", "qstack-dashboard")
        self.assertTrue(os.path.isfile(dash_skill_md))
        self.assertIn("name: dashboard\n", read(dash_skill_md))
        self.assertTrue(os.path.isfile(dash_oai))
        self.assertTrue(os.path.isfile(dash_bin) and os.access(dash_bin, os.X_OK))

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

    def test_config_prints_only_the_named_keys(self):
        self.write(".claude/qstack.json", {"merge": {"anchorCheck": "ci/build"}})
        out = run(["config", "merge.anchorCheck", "docs.workflow", "pace.arena.candidates", "pace.arena", "board"], self.repo, self.home)
        self.assertEqual(out.returncode, 0, out.stderr)
        whole, _ = self.config()
        self.assertEqual(json.loads(out.stdout), {
            "merge": {"anchorCheck": "ci/build"},
            "docs": {"workflow": None},  # null is kept: the project does not have it
            "pace": {"arena": whole["pace"]["arena"]},  # a section wins over a key inside it
            "board": whole["board"],
        })

    def test_config_keys_of_a_null_section_are_null(self):
        self.write(".claude/qstack.json", {"spec": {"large": None}})
        out = run(["config", "spec.large.requirementDir", "docs.workflow"], self.repo, self.home)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), {"spec": {"large": {"requirementDir": None}}, "docs": {"workflow": None}})
        out = run(["config", "spec.large.requirementDir", "spec.large"], self.repo, self.home)
        self.assertEqual((out.returncode, json.loads(out.stdout)), (0, {"spec": {"large": None}}))

    def test_config_refuses_an_unknown_key_and_an_option(self):
        self.write(".claude/qstack.json", {"version": 1})
        out = run(["config", "docs.workflow", "docs.workflo", "no.such"], self.repo, self.home)
        self.assertEqual((out.returncode, out.stdout), (1, ""))
        self.assertIn("unknown key 'docs.workflo', 'no.such'", out.stderr)
        self.assertEqual(run(["config", "--keys"], self.repo, self.home).returncode, 2)

    def test_skills_ask_for_the_config_keys_they_use(self):
        """A key a skill mentions but does not ask for would read as "not configured"."""
        import glob
        import re
        self.write(".claude/qstack.json", {"version": 1})
        whole, _ = self.config()
        for skill_md in sorted(glob.glob(os.path.join(ROOT, "skills", "*", "SKILL.md"))):
            name = os.path.basename(os.path.dirname(skill_md))
            calls = re.findall(r'bin/qstack" config\b([^`\n]*)', read(skill_md))
            if not calls:
                continue
            with self.subTest(skill=name):
                asked = {key for call in calls for key in call.split()}
                self.assertTrue(all(call.strip() for call in calls), "prints the whole configuration")
                for key in asked:
                    node = whole
                    for part in key.split("."):
                        self.assertIn(part, node, key)
                        node = node[part]
                folder = os.path.dirname(skill_md)
                text = "".join(read(p) for p in glob.glob(os.path.join(folder, "**", "*.md"), recursive=True))
                used = set(re.findall(r"\bcfg\.([A-Za-z]\w*(?:\.[A-Za-z]\w*)*)", text))
                missing = [u for u in used if not any(u == a or u.startswith(a + ".") for a in asked)]
                self.assertEqual(missing, [])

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

    def test_worker_rules_accept_plain_command_strings(self):
        self.write(".claude/qstack.json", {"tests": {"targeted": ["make test"], "never": ["make test-all"]}})
        out = run(["worker-rules"], self.repo, self.home)
        self.assertEqual(out.returncode, 0, out.stderr)
        text = read(out.stdout.strip())
        self.assertIn("  - `make test`\n", text)
        self.assertIn("Never run `make test-all`.", text)
        self.assertEqual(run(["doctor"], self.repo, self.home).returncode, 0)

    def test_doctor_checks_the_online_checks_switch(self):
        for merge, code, text in (
            ({"onlineChecks": False}, "OK", "merge.onlineChecks = false"),
            ({"onlineChecks": False, "anchorCheck": "ci/x"}, "FAIL", "merge.anchorCheck is set"),
            ({"onlineChecks": "no"}, "FAIL", "must be a boolean"),
        ):
            self.write(".claude/qstack.json", {"merge": merge})
            lines = run(["doctor"], self.repo, self.home).stdout.splitlines()
            self.assertTrue(any(line.startswith(code) and text in line for line in lines), (merge, lines))

    def test_doctor_fails_on_test_entries_without_a_command(self):
        for key, entries in (("targeted", [{"name": "Unit"}]), ("targeted", [3]), ("gates", ["make lint"]),
                             ("gates", [{"paths": "src/**"}]), ("never", [""]), ("targeted", "make test")):
            with self.subTest(key=key, entries=entries):
                self.write(".claude/qstack.json", {"tests": {key: entries}})
                out = run(["doctor"], self.repo, self.home)
                self.assertEqual(out.returncode, 1, out.stdout)
                self.assertIn(f"FAIL  tests.{key}", out.stdout)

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
        self.assertNotIn("dashboard", starter)
        self.assertEqual(run(["init"], self.repo, self.home).returncode, 1)

    def _make_fake_bin(self, *names):
        bindir = tempfile.mkdtemp(dir=self.tmp.name)
        for name in names:
            p = os.path.join(bindir, name)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("#!/bin/sh\nexit 0\n")
            os.chmod(p, 0o755)
        return bindir

    def test_reviewers_default_personal_override_select_and_errors(self):
        self.write(".claude/qstack.json", {"version": 1})
        both_bin = self._make_fake_bin("codex", "agy")
        env_both = {"PATH": both_bin + os.pathsep + "/usr/bin:/bin"}

        # Default is ["codex"] with model=null.
        out = run(["reviewers", "--json"], self.repo, self.home, extra_env=env_both)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        data = json.loads(out.stdout)
        self.assertEqual([r["backend"] for r in data["reviewers"]], ["codex"])
        self.assertIsNone(data["reviewers"][0]["model"])
        self.assertEqual(data["reviewers"][0]["timeoutSeconds"], 600)
        self.assertTrue(data["reviewers"][0]["readOnlySandbox"])

        # Personal override in .claude/qstack.local.json switches default and model.
        self.write(".claude/qstack.local.json", {
            "reviewers": {
                "default": ["antigravity"],
                "antigravity": {"model": "Claude Opus 5.5 (High)"},
            }
        })
        out = run(["reviewers", "--json"], self.repo, self.home, extra_env=env_both)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        data = json.loads(out.stdout)
        self.assertEqual(len(data["reviewers"]), 1)
        self.assertEqual(data["reviewers"][0]["backend"], "antigravity")
        self.assertEqual(data["reviewers"][0]["cli"], "agy")
        self.assertEqual(data["reviewers"][0]["model"], "Claude Opus 5.5 (High)")
        self.assertFalse(data["reviewers"][0]["readOnlySandbox"])

        # Ad-hoc --select supports multi-model, agy alias, inline model pin, dedup, and --large.
        out = run(
            ["reviewers", "--select", "codex,agy:GPT-OSS 120B (Medium),codex", "--large", "--json"],
            self.repo,
            self.home,
            extra_env=env_both,
        )
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        data = json.loads(out.stdout)
        self.assertEqual([(r["backend"], r["model"], r["timeoutSeconds"]) for r in data["reviewers"]], [
            ("codex", None, 900),
            ("antigravity", "GPT-OSS 120B (Medium)", 900),
        ])

        # Missing CLI exits 1 with clear error.
        codex_only_bin = self._make_fake_bin("codex")
        out = run(["reviewers", "--select", "antigravity", "--json"], self.repo, self.home,
                  extra_env={"PATH": codex_only_bin + os.pathsep + "/usr/bin:/bin"})
        self.assertEqual(out.returncode, 1)
        self.assertIn("requires CLI 'agy'", json.loads(out.stdout)["errors"][0])

        # Disabled backend exits 1.
        self.write(".claude/qstack.local.json", {"reviewers": {"antigravity": {"enabled": False}}})
        out = run(["reviewers", "--select", "antigravity"], self.repo, self.home, extra_env=env_both)
        self.assertEqual(out.returncode, 1)
        self.assertIn("disabled", out.stderr)

        # Empty default disables external peer review cleanly (exit 0).
        self.write(".claude/qstack.local.json", {"reviewers": {"default": []}})
        out = run(["reviewers", "--json"], self.repo, self.home, extra_env=env_both)
        self.assertEqual(out.returncode, 0)
        self.assertEqual(json.loads(out.stdout)["reviewers"], [])

        # Unknown backend / empty model after ':' exits 2.
        self.assertEqual(run(["reviewers", "--select", "unknown"], self.repo, self.home, extra_env=env_both).returncode, 2)
        self.assertEqual(run(["reviewers", "--select", "codex:"], self.repo, self.home, extra_env=env_both).returncode, 2)

    def test_doctor_checks_default_reviewers_without_warning_for_missing_optional(self):
        self.write(".claude/qstack.json", {"version": 1})
        codex_only = self._make_fake_bin("codex", "gh")
        env = {"PATH": codex_only + os.pathsep + "/usr/bin:/bin"}
        out = run(["doctor"], self.repo, self.home, extra_env=env)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("OK    reviewer 'codex' (codex CLI) found", out.stdout)
        self.assertNotIn("agy", out.stdout)

        # Switching default to antigravity without agy on PATH warns cleanly.
        self.write(".claude/qstack.local.json", {"reviewers": {"default": ["antigravity"]}})
        out = run(["doctor"], self.repo, self.home, extra_env=env)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("WARN  reviewer 'antigravity' (agy CLI) not on PATH", out.stdout)

        # Invalid backend in reviewers.default fails doctor.
        self.write(".claude/qstack.local.json", {"reviewers": {"default": ["bogus"]}})
        out = run(["doctor"], self.repo, self.home, extra_env=env)
        self.assertEqual(out.returncode, 1)
        self.assertIn("FAIL  reviewers.default: unknown reviewer backend 'bogus'", out.stdout)

    def test_plugin_version_is_synchronized(self):
        plugin = json.loads(read(os.path.join(ROOT, ".claude-plugin", "plugin.json")))
        codex_plugin = json.loads(read(os.path.join(ROOT, ".codex-plugin", "plugin.json")))
        claude_market = json.loads(read(os.path.join(ROOT, ".claude-plugin", "marketplace.json")))
        marketplace = json.loads(read(os.path.join(ROOT, ".agents", "plugins", "marketplace.json")))
        dash_claude = json.loads(read(os.path.join(ROOT, "plugins", "qstack-dashboard", ".claude-plugin", "plugin.json")))
        dash_codex = json.loads(read(os.path.join(ROOT, "plugins", "qstack-dashboard", ".codex-plugin", "plugin.json")))
        ver = plugin["version"]
        self.assertEqual(codex_plugin["version"], ver)
        self.assertEqual(dash_claude["version"], ver)
        self.assertEqual(dash_codex["version"], ver)
        self.assertEqual(marketplace["name"], "qstack")
        self.assertTrue(any(p.get("name") == "qstack" for p in (marketplace.get("plugins") or [])))
        self.assertTrue(any(p.get("name") == "qstack-dashboard" for p in (marketplace.get("plugins") or [])))
        self.assertTrue(any(p.get("name") == "qstack" for p in (claude_market.get("plugins") or [])))
        self.assertTrue(any(p.get("name") == "qstack-dashboard" for p in (claude_market.get("plugins") or [])))
        package = json.loads(read(os.path.join(ROOT, "package.json")))
        self.assertEqual(package["version"], ver)
        readme = read(os.path.join(ROOT, "README.md"))
        self.assertIn(f"**Status:** `v{ver}`", readme)
        # The newest CHANGELOG.md entry is the version being released (AGENTS.md -> Releases).
        changelog = read(os.path.join(ROOT, "CHANGELOG.md"))
        entries = [line for line in changelog.splitlines() if line.startswith("- **`v")]
        self.assertTrue(entries, "CHANGELOG.md has no release entries")
        self.assertTrue(entries[0].startswith(f"- **`v{ver}` ("), entries[0][:40])
        self.assertNotIn("- **`v", readme, "release entries belong in CHANGELOG.md, not README.md")

    def test_tree_snapshot_detects_double_edit_staged_and_untracked_nested(self):
        self.write(".claude/qstack.json", {"version": 1})
        self.write("tracked.txt", {"v": 1})
        subprocess.run(["git", "add", "tracked.txt", ".claude/qstack.json"], cwd=self.repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@e.com", "commit", "-q", "-m", "init"],
            cwd=self.repo,
            check=True,
            capture_output=True,
        )
        # Pre-existing dirty working tree: tracked.txt is already M, untracked_dir/ is already ??.
        with open(os.path.join(self.repo, "tracked.txt"), "w", encoding="utf-8") as fh:
            fh.write("dirty-1\n")
        nested_dir = os.path.join(self.repo, "untracked_dir")
        os.makedirs(nested_dir, exist_ok=True)
        with open(os.path.join(nested_dir, "first.txt"), "w", encoding="utf-8") as fh:
            fh.write("first-v1\n")

        def snap():
            res = run(["tree-snapshot", self.repo], self.repo, self.home)
            self.assertEqual(res.returncode, 0, res.stderr)
            return res.stdout

        baseline = snap()

        # (a) Re-editing an already-M file keeps porcelain status M, but changes tree-snapshot.
        with open(os.path.join(self.repo, "tracked.txt"), "w", encoding="utf-8") as fh:
            fh.write("dirty-2\n")
        self.assertNotEqual(snap(), baseline)
        with open(os.path.join(self.repo, "tracked.txt"), "w", encoding="utf-8") as fh:
            fh.write("dirty-1\n")
        self.assertEqual(snap(), baseline)

        # (b) Staging a change changes tree-snapshot; unstaging restores it.
        subprocess.run(["git", "add", "tracked.txt"], cwd=self.repo, check=True, capture_output=True)
        self.assertNotEqual(snap(), baseline)
        subprocess.run(["git", "reset", "-q", "HEAD", "tracked.txt"], cwd=self.repo, check=True, capture_output=True)
        self.assertEqual(snap(), baseline)

        # (c) Adding a file inside an already-untracked directory changes tree-snapshot.
        second = os.path.join(nested_dir, "second.txt")
        with open(second, "w", encoding="utf-8") as fh:
            fh.write("new\n")
        self.assertNotEqual(snap(), baseline)
        os.unlink(second)
        self.assertEqual(snap(), baseline)

        # (d) Modifying an existing untracked file changes tree-snapshot.
        with open(os.path.join(nested_dir, "first.txt"), "w", encoding="utf-8") as fh:
            fh.write("first-v2\n")
        self.assertNotEqual(snap(), baseline)

    def test_doctor_validates_high_risk_paths_and_warns_without_self_approval(self):
        env = {"PATH": self._make_fake_bin("codex", "gh") + os.pathsep + "/usr/bin:/bin"}
        self.write(".claude/qstack.json", {"version": 1, "merge": {"highRiskPaths": ["["]}})
        out = run(["doctor"], self.repo, self.home, extra_env=env)
        self.assertEqual(out.returncode, 1)
        self.assertIn("FAIL  merge.highRiskPaths:", out.stdout)

        self.write(".claude/qstack.json", {"version": 1, "merge": {"highRiskPaths": ["^\\.github/"]}})
        out = run(["doctor"], self.repo, self.home, extra_env=env)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("WARN  merge.highRiskPaths is set but merge.selfApproval is null", out.stdout)

    def test_session_context_codex_runtime_and_hook_json(self):
        # Outside an opted-in repo: codex-hook format emits {} and exits 0.
        out = run(["session-context", "--runtime", "codex", "--format", "codex-hook"], self.repo, self.home,
                  stdin=json.dumps({"cwd": self.tmp.name}))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), {})

        # Inside an opted-in repo (even when invoked from a non-git dir via stdin cwd):
        self.write(".claude/qstack.json", {"version": 1})
        out = run(["session-context", "--runtime", "codex", "--format", "codex-hook"], self.tmp.name, self.home,
                  stdin=json.dumps({"session_id": "s1", "cwd": self.repo, "hook_event_name": "SessionStart"}))
        self.assertEqual(out.returncode, 0, out.stderr)
        payload = json.loads(out.stdout)
        hso = payload["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "SessionStart")
        self.assertIn("qstack rules for this project", hso["additionalContext"])
        self.assertIn("Codex runtime adapter", hso["additionalContext"])

    def test_setup_codex_merges_hooks_idempotently_and_creates_shim(self):
        hooks_file = os.path.join(self.home, ".codex", "hooks.json")
        bin_dir = os.path.join(self.home, ".local", "bin")
        os.makedirs(os.path.dirname(hooks_file), exist_ok=True)
        existing = {
            "hooks": {
                "SessionStart": [
                    {"hooks": [{"type": "command", "command": "bash '/tmp/herdr.sh' session", "timeout": 10}]}
                ]
            }
        }
        with open(hooks_file, "w", encoding="utf-8") as fh:
            json.dump(existing, fh)

        # Dry run leaves files untouched.
        dry = run(["setup-codex", "--hooks-file", hooks_file, "--bin-dir", bin_dir, "--dry-run"], self.repo, self.home)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("[dry-run]", dry.stdout)
        self.assertFalse(os.path.exists(os.path.join(bin_dir, "qstack")))
        self.assertEqual(len(json.loads(read(hooks_file))["hooks"]["SessionStart"]), 1)

        # Real run creates shim and appends qstack hook while preserving existing hook.
        first = run(["setup-codex", "--hooks-file", hooks_file, "--bin-dir", bin_dir], self.repo, self.home)
        self.assertEqual(first.returncode, 0, first.stderr)
        shim = os.path.join(bin_dir, "qstack")
        self.assertTrue(os.access(shim, os.X_OK))
        data = json.loads(read(hooks_file))
        ss = data["hooks"]["SessionStart"]
        self.assertEqual(len(ss), 2)
        self.assertEqual(ss[0]["hooks"][0]["command"], "bash '/tmp/herdr.sh' session")
        self.assertIn("session-context --runtime codex --format codex-hook", ss[1]["hooks"][0]["command"])

        # Re-running setup-codex is idempotent (still 2 entries, unchanged).
        second = run(["setup-codex", "--hooks-file", hooks_file, "--bin-dir", bin_dir], self.repo, self.home)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("Hooks: unchanged", second.stdout)
        self.assertEqual(len(json.loads(read(hooks_file))["hooks"]["SessionStart"]), 2)

        # Shim itself executes bin/qstack cleanly.
        shim_out = subprocess.run([shim, "--help"], capture_output=True, text=True)
        self.assertEqual(shim_out.returncode, 0, shim_out.stderr)
        self.assertIn("setup-codex", shim_out.stdout)

    def test_reviewers_supports_claude_backend(self):
        self.write(".claude/qstack.json", {"version": 1})
        claude_bin = self._make_fake_bin("claude", "agy")
        env = {"PATH": claude_bin + os.pathsep + "/usr/bin:/bin"}

        out = run(["reviewers", "--select", "claude", "--json"], self.repo, self.home, extra_env=env)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        rev = json.loads(out.stdout)["reviewers"][0]
        self.assertEqual(rev["backend"], "claude")
        self.assertEqual(rev["cli"], "claude")
        self.assertEqual(rev["reasoningEffort"], "high")
        self.assertFalse(rev["readOnlySandbox"])

        out = run(["reviewers", "--select", "claude:opus,antigravity", "--json"], self.repo, self.home, extra_env=env)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        revs = json.loads(out.stdout)["reviewers"]
        self.assertEqual([(r["backend"], r["model"], r["readOnlySandbox"]) for r in revs], [
            ("claude", "opus", False),
            ("antigravity", None, False),
        ])

        agy_only = self._make_fake_bin("agy")
        miss = run(["reviewers", "--select", "claude", "--json"], self.repo, self.home,
                   extra_env={"PATH": agy_only + os.pathsep + "/usr/bin:/bin"})
        self.assertEqual(miss.returncode, 1)
        self.assertIn("requires CLI 'claude'", json.loads(miss.stdout)["errors"][0])


class NewestInstalledCliTest(unittest.TestCase):
    """An installed bin/qstack hands over to the newest version in the same plugin cache."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = os.path.join(self.tmp.name, "cache", "qstack", "qstack")
        self.old = self.install("0.20.2", real=True)

    def install(self, version, real=False, manifest=None):
        root = os.path.join(self.cache, version)
        os.makedirs(os.path.join(root, ".claude-plugin"))
        if real:
            for name in ("bin", "lib"):
                shutil.copytree(os.path.join(ROOT, name), os.path.join(root, name), ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copy(os.path.join(ROOT, "defaults.json"), root)
        else:
            os.makedirs(os.path.join(root, "bin"))
            with open(os.path.join(root, "bin", "qstack"), "w", encoding="utf-8") as fh:
                fh.write(f"import sys\nprint({version!r}, sys.argv[1:], sys.stdin.read())\nsys.exit(7)\n")
        with open(os.path.join(root, ".claude-plugin", "plugin.json"), "w", encoding="utf-8") as fh:
            json.dump({"version": manifest or version}, fh)
        return os.path.join(root, "bin", "qstack")

    def run_old(self, *args, stdin="", **extra_env):
        env = {k: v for k, v in os.environ.items() if k != "QSTACK_CLI"}
        env.update(HOME=self.tmp.name, **extra_env)
        return subprocess.run([sys.executable, "-I", self.old, *args], cwd=self.tmp.name, env=env, input=stdin,
                              capture_output=True, text=True)

    def assert_ran_itself(self, out):
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("qstack merge-watch <pr>", out.stdout)

    def test_hands_over_to_the_highest_version_with_arguments_input_and_exit_code(self):
        self.install("0.20.9")
        self.install("0.100.0")
        out = self.run_old("merge-watch", "42", "--no-merge", stdin="typed")
        self.assertEqual(out.stdout.strip(), "0.100.0 ['merge-watch', '42', '--no-merge'] typed")
        self.assertEqual(out.returncode, 7)

    def test_newest_version_runs_itself(self):
        self.install("0.19.2")
        self.assert_ran_itself(self.run_old("--help"))

    def test_partial_or_foreign_folders_are_ignored(self):
        self.install("0.30.0", manifest="0.29.0")
        os.unlink(self.install("0.31.0"))
        self.install("0.32.0-beta")
        os.makedirs(os.path.join(self.cache, "0.33.0"))
        self.assert_ran_itself(self.run_old("--help"))

    def test_qstack_cli_pins_the_version(self):
        self.install("0.30.0")
        self.assert_ran_itself(self.run_old("--help", QSTACK_CLI=self.old))

    def test_a_checkout_never_hands_over(self):
        self.install("0.30.0")
        checkout = os.path.join(self.cache, "my-checkout")
        shutil.copytree(os.path.join(self.cache, "0.20.2"), checkout)
        self.old = os.path.join(checkout, "bin", "qstack")
        self.assert_ran_itself(self.run_old("--help"))


if __name__ == "__main__":
    unittest.main()
