"""Tests for v0.9.2: upstream-skills.json manifest, `qstack upstream check|diff|sync`, and `qstack upgrade`."""

import base64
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

FAKE_GH_SCRIPT = """#!/usr/bin/env python3
import base64
import json
import os
import sys

with open(os.environ["FAKE_UPSTREAM_GH"], encoding="utf-8") as fh:
    data = json.load(fh)

if len(sys.argv) < 3 or sys.argv[1] != "api":
    sys.stderr.write(f"unexpected gh call: {sys.argv}\\n")
    sys.exit(2)

endpoint = sys.argv[2]
log_path = os.environ.get("FAKE_UPSTREAM_LOG")
if log_path:
    with open(log_path, "a", encoding="utf-8") as lfh:
        lfh.write(endpoint + "\\n")

endpoints = data.get("endpoints") or {}
if endpoint not in endpoints:
    sys.stderr.write(f"gh: Not Found (HTTP 404) for {endpoint}\\n")
    sys.exit(1)

val = endpoints[endpoint]
if isinstance(val, dict) and "__blobText" in val:
    encoded = base64.b64encode(val["__blobText"].encode("utf-8")).decode("ascii")
    print(json.dumps({"content": encoded + "\\n"}))
else:
    print(json.dumps(val))
"""


def run_qstack(args, cwd, home, extra_env=None):
    env = dict(os.environ, HOME=home)
    for key in RUNTIME_ENV_KEYS:
        env.pop(key, None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-I", QSTACK, *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
    )


class UpstreamAndUpgradeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = self.tmp.name
        self.home = os.path.join(base, "home")
        self.repo = os.path.join(base, "qstack-clone")
        self.other_repo = os.path.join(base, "dust-iq")
        self.bin = os.path.join(base, "bin")
        for d in (os.path.join(self.home, ".claude"), self.repo, self.other_repo, self.bin):
            os.makedirs(d, exist_ok=True)
        for repo in (self.repo, self.other_repo):
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "remote", "add", "origin", "git@github.com:acme/proj.git"], cwd=repo, check=True, capture_output=True)
        with open(os.path.join(self.bin, "gh"), "w", encoding="utf-8") as fh:
            fh.write(FAKE_GH_SCRIPT)
        os.chmod(os.path.join(self.bin, "gh"), 0o755)
        self.gh_file = os.path.join(base, "gh_endpoints.json")
        self.gh_log = os.path.join(base, "gh_calls.log")

    def _write_json(self, path, payload):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)

    def _env(self, extra=None):
        out = {
            "PATH": self.bin + os.pathsep + "/usr/bin:/bin",
            "FAKE_UPSTREAM_GH": self.gh_file,
            "FAKE_UPSTREAM_LOG": self.gh_log,
        }
        if extra:
            out.update(extra)
        return out

    def test_upstream_check_diff_and_three_way_sync(self):
        base_sha = "1111111111111111111111111111111111111111"
        new_sha = "2222222222222222222222222222222222222222"

        manifest = {
            "version": 1,
            "sources": {
                "mattpocock-skills": {
                    "repo": "mattpocock/skills",
                    "track": "releases",
                    "branch": "main",
                    "pinnedRef": "v1.3.1",
                    "pinnedSha": base_sha,
                    "exclude": ["agents/openai.yaml"],
                    "skills": {
                        "tdd": {
                            "localDir": "skills/tdd",
                            "upstreamDir": "skills/engineering/tdd",
                        },
                        "grilling": {
                            "localDir": "skills/grilling",
                            "upstreamDir": "skills/productivity/grilling",
                        },
                    },
                }
            },
        }
        self._write_json(os.path.join(self.repo, "upstream-skills.json"), manifest)

        # Clean merge case in tdd (different hunks from qstack customization),
        # conflict case in grilling (both edited the same line),
        # plus added companion file in tdd.
        tdd_base = "# TDD\n\nSection A\n\n## Process\nOriginal process.\n\n## Footer\nEnd.\n"
        tdd_local = "# TDD\n\nSection A\nConfigured via `.claude/qstack.json`.\n\n## Process\nOriginal process.\n\n## Footer\nEnd.\n"
        tdd_new = "# TDD\n\nSection A\n\n## Process\nOriginal process.\nState what each seam catches.\n\n## Footer\nEnd.\n"

        grill_base = "# Grilling\nPrompt: ask nicely.\n"
        grill_local = "# Grilling\nPrompt: answer from code per qstack.json.\n"
        grill_new = "# Grilling\nPrompt: word questions so yes accepts.\n"

        os.makedirs(os.path.join(self.repo, "skills", "tdd"), exist_ok=True)
        os.makedirs(os.path.join(self.repo, "skills", "grilling"), exist_ok=True)
        with open(os.path.join(self.repo, "skills", "tdd", "SKILL.md"), "w", encoding="utf-8") as fh:
            fh.write(tdd_local)
        with open(os.path.join(self.repo, "skills", "grilling", "SKILL.md"), "w", encoding="utf-8") as fh:
            fh.write(grill_local)

        with open(os.path.join(ROOT, "upstream-skills.json"), encoding="utf-8") as fh:
            real_pin = json.load(fh)["sources"]["mattpocock-skills"]["pinnedSha"]

        compare_payload = {
            "status": "ahead",
            "ahead_by": 4,
            "commits": [{"sha": new_sha, "commit": {"message": "tdd + grilling improvements"}}],
            "files": [
                {"filename": "skills/engineering/tdd/SKILL.md", "status": "modified"},
                {"filename": "skills/engineering/tdd/agents/openai.yaml", "status": "modified"},
                {"filename": "skills/engineering/tdd/seams.md", "status": "added"},
                {"filename": "skills/productivity/grilling/SKILL.md", "status": "modified"},
                {"filename": "skills/in-progress/chief-of-staff/SKILL.md", "status": "added"},
            ],
        }
        self._write_json(self.gh_file, {
            "endpoints": {
                "repos/mattpocock/skills/releases/latest": {"tag_name": "v1.3.2"},
                "repos/mattpocock/skills/commits/v1.3.2": {"sha": new_sha},
                f"repos/mattpocock/skills/compare/{base_sha}...{new_sha}": compare_payload,
                f"repos/mattpocock/skills/compare/{real_pin}...{new_sha}": compare_payload,
                f"repos/mattpocock/skills/contents/skills/engineering/tdd/SKILL.md?ref={base_sha}": {"__blobText": tdd_base},
                f"repos/mattpocock/skills/contents/skills/engineering/tdd/SKILL.md?ref={new_sha}": {"__blobText": tdd_new},
                f"repos/mattpocock/skills/contents/skills/engineering/tdd/seams.md?ref={new_sha}": {"__blobText": "# Seams\n"},
                f"repos/mattpocock/skills/contents/skills/productivity/grilling/SKILL.md?ref={base_sha}": {"__blobText": grill_base},
                f"repos/mattpocock/skills/contents/skills/productivity/grilling/SKILL.md?ref={new_sha}": {"__blobText": grill_new},
            }
        })

        # 1. check inside qstack checkout reads repo's manifest cleanly and filters out excluded openai.yaml.
        chk = run_qstack(["upstream", "check", "--json"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(chk.returncode, 0, chk.stderr)
        srep = json.loads(chk.stdout)["sources"][0]
        self.assertFalse(srep["upToDate"])
        self.assertEqual(srep["targetRef"], "v1.3.2")
        self.assertEqual([x["localPath"] for x in srep["changedSkills"]["tdd"]], ["skills/tdd/SKILL.md", "skills/tdd/seams.md"])
        self.assertEqual(srep["newUpstreamSkills"], ["skills/in-progress/chief-of-staff"])

        # 2. check outside qstack (inside other_repo) falls back read-only to bundled PLUGIN_ROOT/upstream-skills.json,
        #    while `sync --apply` refuses outside qstack so it never mutates plugin cache.
        self._write_json(os.path.join(self.other_repo, ".claude", "qstack.json"), {"version": 1})
        out_chk = run_qstack(["upstream", "check", "--json"], self.other_repo, self.home, extra_env=self._env())
        self.assertEqual(out_chk.returncode, 0, out_chk.stderr)
        self.assertTrue(json.loads(out_chk.stdout)["manifest"].startswith(ROOT))

        refuse = run_qstack(["upstream", "sync", "--apply"], self.other_repo, self.home, extra_env=self._env())
        self.assertEqual(refuse.returncode, 1)
        self.assertIn("never modifies plugin cache", refuse.stderr)

        # 3. `upstream diff tdd` shows pure upstream change (no qstack local wording).
        diff_res = run_qstack(["upstream", "diff", "tdd"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(diff_res.returncode, 0, diff_res.stderr)
        self.assertIn("+State what each seam catches.", diff_res.stdout)
        self.assertNotIn(".claude/qstack.json", diff_res.stdout)

        # 4. Dry-run `sync` leaves files & pinnedSha untouched and classifies CLEAN, ADD, and CONFLICT.
        dry = run_qstack(["upstream", "sync", "--json"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(dry.returncode, 0, dry.stderr)
        dry_data = json.loads(dry.stdout)
        self.assertEqual(dry_data["conflicts"], 1)
        self.assertFalse(dry_data["manifestUpdated"])
        by_path = {f["localPath"]: f["status"] for f in dry_data["files"]}
        self.assertEqual(by_path["skills/tdd/SKILL.md"], "CLEAN")
        self.assertEqual(by_path["skills/tdd/seams.md"], "ADD")
        self.assertEqual(by_path["skills/grilling/SKILL.md"], "CONFLICT")
        with open(os.path.join(self.repo, "skills", "tdd", "SKILL.md"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), tdd_local)

        # 5. `--apply` writes CLEAN + ADD + conflict markers, preserves qstack customizations, saves patches, keeps old pin due to conflict.
        app = run_qstack(["upstream", "sync", "--apply", "--json"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(app.returncode, 0, app.stderr)
        app_data = json.loads(app.stdout)
        self.assertFalse(app_data["manifestUpdated"])
        self.assertEqual(app_data["pinnedSha"], base_sha)
        with open(os.path.join(self.repo, "skills", "tdd", "SKILL.md"), encoding="utf-8") as fh:
            merged_tdd = fh.read()
        self.assertIn("Configured via `.claude/qstack.json`.", merged_tdd)
        self.assertIn("State what each seam catches.", merged_tdd)
        self.assertTrue(os.path.isfile(os.path.join(self.repo, "skills", "tdd", "seams.md")))
        with open(os.path.join(self.repo, "skills", "grilling", "SKILL.md"), encoding="utf-8") as fh:
            merged_grill = fh.read()
        self.assertIn("<<<<<<< local", merged_grill)
        self.assertIn(">>>>>>> upstream-new", merged_grill)

        # 6. After resolving conflicts, `--mark-synced` advances pinnedRef & pinnedSha cleanly; subsequent check is upToDate.
        mark = run_qstack(["upstream", "sync", "--source", "mattpocock-skills", "--to", "v1.3.2", "--mark-synced", "--json"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(mark.returncode, 0, mark.stderr)
        self.assertEqual(json.loads(mark.stdout)["pinnedSha"], new_sha)
        chk2 = run_qstack(["upstream", "check", "--json"], self.repo, self.home, extra_env=self._env())
        self.assertTrue(json.loads(chk2.stdout)["sources"][0]["upToDate"])

        # 7. Clean `--apply` with 0 conflicts updates manifest automatically.
        new_sha2 = "3333333333333333333333333333333333333333"
        tdd_new2 = "# TDD\n\nSection A\n\n## Process\nOriginal process.\nState what each seam catches.\nAnd list what it misses.\n\n## Footer\nEnd.\n"
        self._write_json(self.gh_file, {
            "endpoints": {
                "repos/mattpocock/skills/releases/latest": {"tag_name": "v1.3.3"},
                "repos/mattpocock/skills/commits/v1.3.3": {"sha": new_sha2},
                f"repos/mattpocock/skills/compare/{new_sha}...{new_sha2}": {
                    "status": "ahead",
                    "ahead_by": 1,
                    "commits": [{"sha": new_sha2, "commit": {"message": "tdd note"}}],
                    "files": [{"filename": "skills/engineering/tdd/SKILL.md", "status": "modified"}],
                },
                f"repos/mattpocock/skills/contents/skills/engineering/tdd/SKILL.md?ref={new_sha}": {"__blobText": tdd_new},
                f"repos/mattpocock/skills/contents/skills/engineering/tdd/SKILL.md?ref={new_sha2}": {"__blobText": tdd_new2},
            }
        })
        app_clean = run_qstack(["upstream", "sync", "--apply", "--json"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(app_clean.returncode, 0, app_clean.stderr)
        clean_data = json.loads(app_clean.stdout)
        self.assertTrue(clean_data["manifestUpdated"])
        self.assertEqual(clean_data["pinnedRef"], "v1.3.3")
        self.assertEqual(clean_data["pinnedSha"], new_sha2)

        # 8. Pinned ahead of the latest release (`status: "behind"`, `ahead_by: 0`) reports upToDate cleanly.
        self._write_json(self.gh_file, {
            "endpoints": {
                "repos/mattpocock/skills/releases/latest": {"tag_name": "v1.3.2"},
                "repos/mattpocock/skills/commits/v1.3.2": {"sha": new_sha},
                f"repos/mattpocock/skills/compare/{new_sha2}...{new_sha}": {
                    "status": "behind",
                    "ahead_by": 0,
                    "behind_by": 1,
                    "commits": [],
                    "files": [],
                },
            }
        })
        chk_ahead = run_qstack(["upstream", "check", "--json"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(chk_ahead.returncode, 0, chk_ahead.stderr)
        ahead_rep = json.loads(chk_ahead.stdout)["sources"][0]
        self.assertTrue(ahead_rep["upToDate"])
        self.assertEqual(ahead_rep["compareStatus"], "behind")
        chk_ahead_txt = run_qstack(["upstream", "check"], self.repo, self.home, extra_env=self._env())
        self.assertEqual(chk_ahead_txt.returncode, 0, chk_ahead_txt.stderr)
        self.assertIn("pinned ahead of target ref", chk_ahead_txt.stdout)

    def test_upgrade_check_and_multi_runtime_flow(self):
        # Verify --help under python3 -I for new top-level commands.
        for sub in ("upstream --help", "upgrade --help"):
            h = run_qstack(sub.split(), self.other_repo, self.home, extra_env=self._env())
            self.assertEqual(h.returncode, 0, sub + ": " + h.stderr)

        self._write_json(self.gh_file, {
            "endpoints": {
                "repos/qinscode/qstack/contents/.claude-plugin/plugin.json?ref=main": {
                    "__blobText": json.dumps({"name": "qstack", "version": "9.9.9"}),
                },
                "repos/qinscode/qstack/commits/main": {"sha": "abcdef1234567890"},
            }
        })
        chk = run_qstack(["upgrade", "--check", "--json"], self.other_repo, self.home, extra_env=self._env())
        self.assertEqual(chk.returncode, 0, chk.stderr)
        cdata = json.loads(chk.stdout)
        self.assertEqual(cdata["remoteVersion"], "9.9.9")
        self.assertTrue(cdata["updateAvailable"])

        # Create a target repo with `.agents/` and stub `claude`/`codex` CLIs that copy ROOT to cached `9.9.9`.
        os.makedirs(os.path.join(self.other_repo, ".agents"), exist_ok=True)
        self._write_json(os.path.join(self.other_repo, ".claude", "qstack.json"), {"version": 1})
        self._write_json(os.path.join(self.home, ".codex", "hooks.json"), {"hooks": {}})

        log_path = os.path.join(self.tmp.name, "upgrade_cli.log")
        claude_stub = os.path.join(self.bin, "claude")
        codex_stub = os.path.join(self.bin, "codex")
        stub_body = (
            "#!/bin/sh\n"
            f"echo \"$(basename \"$0\") $*\" >> {json.dumps(log_path)}\n"
            "exit 0\n"
        )
        for p in (claude_stub, codex_stub):
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(stub_body)
            os.chmod(p, stat.S_IRWXU)

        # Pre-seed fake 9.9.9 cache copy pointing at real ROOT so `--repo` sync-antigravity exercises dynamic newest cache lookup!
        cache_999 = os.path.join(self.home, ".claude", "plugins", "cache", "qstack", "qstack", "9.9.9")
        shutil.copytree(ROOT, cache_999, ignore=shutil.ignore_patterns(".git", "__pycache__"))

        up = run_qstack(["upgrade", "--repo", self.other_repo, "--json"], self.other_repo, self.home, extra_env=self._env())
        self.assertEqual(up.returncode, 0, up.stdout + up.stderr)
        udata = json.loads(up.stdout)
        self.assertTrue(udata["ok"])
        self.assertEqual(udata["installedAfter"], "9.9.9")
        step_names = [s["step"] for s in udata["steps"]]
        self.assertEqual(
            step_names,
            ["claude-marketplace", "claude-plugin", "codex-marketplace", "codex-plugin", "setup-codex", "sync-antigravity"],
        )
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".local", "bin", "qstack")))
        self.assertTrue(os.path.isfile(os.path.join(self.other_repo, ".agents", "hooks.json")))
        self.assertFalse(os.path.exists(os.path.join(self.other_repo, ".agents", "skills", "dashboard", "SKILL.md")))

        # When optional `qstack-dashboard` IS installed in Claude/Codex caches, `qstack upgrade` upgrades it too
        # and auto-syncs the dashboard wrapper into `.agents/skills/`.
        dash_src = os.path.join(ROOT, "plugins", "qstack-dashboard")
        shutil.copytree(
            dash_src,
            os.path.join(self.home, ".claude", "plugins", "cache", "qstack", "qstack-dashboard", "0.9.2"),
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        shutil.copytree(
            dash_src,
            os.path.join(self.home, ".codex", "plugins", "cache", "qstack", "qstack-dashboard", "0.9.2"),
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        up2 = run_qstack(["upgrade", "--repo", self.other_repo, "--json"], self.other_repo, self.home, extra_env=self._env())
        self.assertEqual(up2.returncode, 0, up2.stdout + up2.stderr)
        u2_steps = [s["step"] for s in json.loads(up2.stdout)["steps"]]
        self.assertIn("claude-dashboard-plugin", u2_steps)
        self.assertIn("codex-dashboard-plugin", u2_steps)
        self.assertTrue(os.path.isfile(os.path.join(self.other_repo, ".agents", "skills", "dashboard", "SKILL.md")))


if __name__ == "__main__":
    unittest.main()
