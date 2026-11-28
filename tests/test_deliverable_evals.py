"""Unit and integration tests for deliverable quality evaluations (Directions 1 & 2).

Covers:
  - Anti-leakage history truncation in `git_replay`
  - `fail_to_pass` / `pass_to_pass` subtest parsing & `verify_case_baseline`
  - `feature_acceptance`, `static_quality_gate`, and `runtime_app_check` graders
  - HTTP/SQLite server-restart durability probing + graceful Playwright degradation
  - Live Playwright Chromium probing when available on the host
  - Multimodal `blind_compare` and zero-JS HTML screenshot gallery
  - `harvest-pr` CLI and `tbench_bridge.py` CLI
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from evals import deliverable_mock, extra_graders, graders, harvest, report, runner, runtime_probe, sandbox, schema, stats, tbench_bridge  # noqa: E402

CLI_PATH = os.path.join(ROOT, "evals", "cli.py")
TBENCH_CLI = os.path.join(ROOT, "evals", "tbench_bridge.py")
SUITES_DIR = os.path.join(ROOT, "evals", "suites")


def _git(cwd: str, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


class DeliverableEvalsTest(unittest.TestCase):
    def _run_cli(self, *args: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, "-I", CLI_PATH, *args],
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=180,
        )

    def test_git_replay_truncates_future_commits_branches_and_tags(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_repo = os.path.join(tmp, "source_repo")
            os.makedirs(src_repo)
            _git(src_repo, "init", "-b", "main")
            _git(src_repo, "config", "user.name", "Test")
            _git(src_repo, "config", "user.email", "test@example.com")
            _git(src_repo, "config", "commit.gpgsign", "false")

            with open(os.path.join(src_repo, "app.py"), "w", encoding="utf-8") as fh:
                fh.write("def add(a, b):\n    return 0\n")
            _git(src_repo, "add", "-A")
            _git(src_repo, "commit", "-m", "chore: base starter")
            base_sha = _git(src_repo, "rev-parse", "HEAD")

            # Future solution commit + future branch + future tag that MUST NOT leak!
            with open(os.path.join(src_repo, "app.py"), "w", encoding="utf-8") as fh:
                fh.write("def add(a, b):\n    return a + b  # SECRET_SOLUTION_MARKER\n")
            _git(src_repo, "add", "-A")
            _git(src_repo, "commit", "-m", "feat: implement add solution")
            solution_sha = _git(src_repo, "rev-parse", "HEAD")
            _git(src_repo, "tag", "v-future-leak")
            _git(src_repo, "branch", "future-solution-branch")

            case = {
                "id": "anti-leak-test",
                "title": "Anti-leak replay test",
                "category": "deliverable_features",
                "tier": "small",
                "prompt": "Fix add()",
                "setup": {
                    "repoMode": "git_replay",
                    "baseRepoPath": src_repo,
                    "baseCommit": base_sha,
                    "qstackConfig": None,
                    "localConfig": {},
                    "repoDocs": {},
                    "files": {},
                    "dirtyMainFiles": {},
                    "fakeGh": None,
                },
                "rubric": [
                    {"id": "R1", "severity": "blocker", "dimension": "correctness", "description": "ok", "check": {"type": "clean_main_checkout"}}
                ],
            }
            with sandbox.EvalSandbox(case, "A0_vanilla", ROOT) as sb:
                all_log = _git(sb.repo_dir, "log", "--all", "--format=%H %s")
                self.assertIn(base_sha, all_log)
                self.assertNotIn(solution_sha, all_log)
                self.assertNotIn("implement add solution", all_log)
                tags = _git(sb.repo_dir, "tag", "-l")
                self.assertNotIn("v-future-leak", tags)
                branches = _git(sb.repo_dir, "branch", "-a")
                self.assertNotIn("future-solution-branch", branches)
                # Trying to inspect solution_sha directly must fail
                chk = subprocess.run(
                    ["git", "cat-file", "-e", solution_sha],
                    cwd=sb.repo_dir,
                    capture_output=True,
                )
                self.assertNotEqual(chk.returncode, 0)

    def test_verify_case_baseline_and_feature_acceptance_and_static_gate(self):
        feat_suite = schema.load_suite(os.path.join(SUITES_DIR, "deliverable_features.json"))
        first_case = feat_suite["cases"][0]
        res = sandbox.verify_case_baseline(first_case, ROOT)
        self.assertTrue(res["checked"])
        self.assertTrue(res["passed"], res["errors"])

        # Negative baseline: fail_to_pass passing on base must be flagged
        bad_case = json.loads(json.dumps(first_case))
        bad_case["hiddenTests"][1]["command"] = "python3 -c 'import sys; sys.exit(0)'"
        bad_res = sandbox.verify_case_baseline(bad_case, ROOT)
        self.assertFalse(bad_res["passed"])
        self.assertTrue(any("unexpectedly PASSED" in e for e in bad_res["errors"]))

        # feature_acceptance: subtests & regression checks
        fake_run = {
            "artifacts": {
                "hiddenTestResults": [
                    {"name": "p2p", "role": "pass_to_pass", "passed": True, "subtests": {"total": 3, "passed": 3}},
                    {"name": "f2p", "role": "fail_to_pass", "passed": True, "subtests": {"total": 5, "passed": 5}},
                ],
                "changedFiles": ["app/kanban.py"],
                "fileContents": {"app/kanban.py": "STATUS_DEFAULT = 'todo'\ndef run():\n    return STATUS_DEFAULT\n"},
            }
        }
        ok_fa, _ = extra_graders.evaluate_extra_check("feature_acceptance", {"requirePassToPass": True}, fake_run, first_case)
        self.assertTrue(ok_fa)
        # Domain word "todo" must NOT trip static_quality_gate!
        ok_sq, detail_sq = extra_graders.evaluate_extra_check("static_quality_gate", {"requireChangedFiles": True}, fake_run, first_case)
        self.assertTrue(ok_sq, detail_sq)

        # Comment stub `# TODO:` MUST trip static_quality_gate
        stub_run = {
            "artifacts": {
                "changedFiles": ["app/kanban.py"],
                "fileContents": {"app/kanban.py": "def run():\n    # TODO: finish\n    return None\n"},
            }
        }
        ok_stub, detail_stub = extra_graders.evaluate_extra_check("static_quality_gate", {}, stub_run, first_case)
        self.assertFalse(ok_stub)
        self.assertIn("TODO", detail_stub)

        # Regression in pass_to_pass MUST fail feature_acceptance
        reg_run = {
            "artifacts": {
                "hiddenTestResults": [
                    {"name": "p2p", "role": "pass_to_pass", "passed": False, "subtests": {"total": 3, "passed": 2}},
                    {"name": "f2p", "role": "fail_to_pass", "passed": True, "subtests": {"total": 5, "passed": 5}},
                ]
            }
        }
        ok_reg, detail_reg = extra_graders.evaluate_extra_check("feature_acceptance", {"maxPassToPassRegressions": 0}, reg_run, first_case)
        self.assertFalse(ok_reg)
        self.assertIn("regressions=1", detail_reg)

    def test_harvest_pr_cli_and_baseline_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = os.path.join(tmp, "mini_repo")
            os.makedirs(os.path.join(repo, "src"))
            os.makedirs(os.path.join(repo, "tests"))
            _git(repo, "init", "-b", "main")
            _git(repo, "config", "user.name", "Dev")
            _git(repo, "config", "user.email", "dev@example.com")
            _git(repo, "config", "commit.gpgsign", "false")

            with open(os.path.join(repo, "src", "__init__.py"), "w", encoding="utf-8") as fh:
                fh.write("")
            with open(os.path.join(repo, "src", "mathx.py"), "w", encoding="utf-8") as fh:
                fh.write("def double(x: int) -> int:\n    return x * 2\n")
            with open(os.path.join(repo, "tests", "__init__.py"), "w", encoding="utf-8") as fh:
                fh.write("")
            with open(os.path.join(repo, "tests", "test_existing.py"), "w", encoding="utf-8") as fh:
                fh.write("import unittest\nfrom src.mathx import double\nclass T(unittest.TestCase):\n    def test_d(self): self.assertEqual(double(3), 6)\n")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "chore: initial mathx")

            # Feature commit with new function + test
            with open(os.path.join(repo, "src", "mathx.py"), "w", encoding="utf-8") as fh:
                fh.write("def double(x: int) -> int:\n    return x * 2\ndef triple(x: int) -> int:\n    return x * 3\n")
            with open(os.path.join(repo, "tests", "test_triple.py"), "w", encoding="utf-8") as fh:
                fh.write("import unittest\nfrom src.mathx import triple\nclass T2(unittest.TestCase):\n    def test_t(self): self.assertEqual(triple(4), 12)\n")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "feat(mathx): add triple helper")
            feat_sha = _git(repo, "rev-parse", "HEAD")

            out_suite = os.path.join(tmp, "harvested.json")
            proc = self._run_cli(
                "harvest-pr",
                "--repo", repo,
                "--commits", feat_sha,
                "--regression-cmd", "python3 -m unittest tests/test_existing.py",
                "--out", out_suite,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertTrue(os.path.isfile(out_suite))

            # Validate harvested suite INCLUDING --verify-baseline!
            val = self._run_cli("validate", out_suite, "--verify-baseline")
            self.assertEqual(val.returncode, 0, val.stdout + val.stderr)
            self.assertIn("BASELINE OK", val.stdout)

    def test_tbench_bridge_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            task_dir = os.path.join(tmp, "tasks", "fix_banner")
            os.makedirs(os.path.join(task_dir, "workspace"))
            os.makedirs(os.path.join(task_dir, "tests"))
            with open(os.path.join(task_dir, "instruction.md"), "w", encoding="utf-8") as fh:
                fh.write("Write 'READY' to banner.txt\n")
            with open(os.path.join(task_dir, "workspace", "banner.txt"), "w", encoding="utf-8") as fh:
                fh.write("PENDING\n")
            with open(os.path.join(task_dir, "tests", "test.sh"), "w", encoding="utf-8") as fh:
                fh.write("#!/bin/sh\ngrep -q '^READY$' banner.txt\n")

            out_json = os.path.join(tmp, "tbench.json")
            proc = subprocess.run(
                [sys.executable, "-I", TBENCH_CLI, "--tasks-dir", os.path.join(tmp, "tasks"), "--out", out_json],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            loaded = schema.load_suite(out_json, validate=True)
            self.assertEqual(len(loaded["cases"]), 1)
            self.assertEqual(loaded["cases"][0]["id"], "tbench-fix_banner")
            base_res = sandbox.verify_case_baseline(loaded["cases"][0], ROOT)
            self.assertTrue(base_res["passed"], base_res["errors"])

    def test_runtime_probe_http_restart_durability_and_missing_playwright_degradation(self):
        web_suite = schema.load_suite(os.path.join(SUITES_DIR, "deliverable_webapp.json"))
        wizard_case = next(c for c in web_suite["cases"] if c["id"] == "webapp-multistep-wizard-draft-recovery")

        with tempfile.TemporaryDirectory() as tmp:
            # 1. Force missing Playwright via env override -> HTTP + server restart passes, browser degrades gracefully.
            old_env = os.environ.get("QSTACK_EVAL_PLAYWRIGHT_MODE")
            os.environ["QSTACK_EVAL_PLAYWRIGHT_MODE"] = "none"
            try:
                with sandbox.EvalSandbox(wizard_case, "B1_qstack_single", ROOT) as sb:
                    deliverable_mock.simulate_deliverable_case(wizard_case, "B1_qstack_single", sb)
                    probe = sb.run_runtime_probes(screenshot_dir=os.path.join(tmp, "shots"), browser_mode="auto")
            finally:
                if old_env is None:
                    os.environ.pop("QSTACK_EVAL_PLAYWRIGHT_MODE", None)
                else:
                    os.environ["QSTACK_EVAL_PLAYWRIGHT_MODE"] = old_env

            self.assertIsNotNone(probe)
            self.assertTrue(probe["serverStarted"])
            self.assertTrue(probe["httpPassed"], probe["httpChecks"])
            self.assertEqual(probe["serverRestarts"], 1)
            self.assertEqual(probe["browser"]["status"], "skipped_missing_playwright")

            # Grader passes when requireBrowser=False, fails when requireBrowser=True
            run_rec_soft = {"artifacts": {"runtimeProbe": probe}, "requireBrowser": False}
            ok_soft, _ = extra_graders.evaluate_extra_check("runtime_app_check", {"minRestarts": 1}, run_rec_soft, wizard_case)
            self.assertTrue(ok_soft)
            run_rec_strict = {"artifacts": {"runtimeProbe": probe}, "requireBrowser": True}
            ok_strict, detail_strict = extra_graders.evaluate_extra_check("runtime_app_check", {"minRestarts": 1}, run_rec_strict, wizard_case)
            self.assertFalse(ok_strict)
            self.assertIn("Playwright required", detail_strict)

    def test_deliverable_webapp_mock_run_multimodal_blind_and_html_gallery(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "web_smoke")
            proc = self._run_cli(
                "run",
                "--suite", "deliverable_webapp",
                "--arms", "A0_vanilla,B1_qstack_single",
                "--runtime", "mock",
                "--trials", "1",
                "--judge", "mock",
                "--out", out_dir,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            with open(os.path.join(out_dir, "benchmark.json"), encoding="utf-8") as fh:
                bench = json.load(fh)
            b1 = bench["arms"]["B1_qstack_single"]["overall"]
            a0 = bench["arms"]["A0_vanilla"]["overall"]
            self.assertEqual(b1["passRate"], 1.0)
            self.assertLess(a0["passRate"], b1["passRate"])
            self.assertIsNotNone(b1["deliverableMetrics"])
            self.assertEqual(b1["deliverableMetrics"]["runtimeHttpPassRate"], 1.0)
            self.assertEqual(b1["deliverableMetrics"]["browserE2ePassRate"], 1.0)
            self.assertEqual(b1["deliverableMetrics"]["layoutCleanRate"], 1.0)

            with open(os.path.join(out_dir, "blind_comparisons.json"), encoding="utf-8") as fh:
                blinds = json.load(fh)
            self.assertEqual(len(blinds), 4)
            self.assertTrue(all(b.get("multimodal") for b in blinds))
            self.assertTrue(all(b.get("winnerArm") == "B1_qstack_single" for b in blinds))
            self.assertIn("visualCraft", blinds[0]["criteriaScores"])

            with open(os.path.join(out_dir, "report.html"), encoding="utf-8") as fh:
                html_text = fh.read()
            self.assertIn("Deliverable Quality Metrics", html_text)
            self.assertIn("Visual Deliverable Comparison", html_text)
            self.assertIn("data:image/png;base64,", html_text)
            self.assertIsNone(re.search(r"<script\b", html_text, re.IGNORECASE))
            self.assertIsNone(re.search(r"(?:src|href)\s*=\s*['\"]https?://", html_text, re.IGNORECASE))

    def test_live_playwright_probe_when_host_playwright_available(self):
        if runtime_probe.detect_playwright_backend(ROOT) is None:
            self.skipTest("Playwright not installed on this host")
        web_suite = schema.load_suite(os.path.join(SUITES_DIR, "deliverable_webapp.json"))
        kanban_case = next(c for c in web_suite["cases"] if c["id"] == "webapp-kanban-sqlite-persistence")
        with tempfile.TemporaryDirectory() as tmp:
            shot_dir = os.path.join(tmp, "live_shots")
            with sandbox.EvalSandbox(kanban_case, "B1_qstack_single", ROOT) as sb:
                deliverable_mock.simulate_deliverable_case(kanban_case, "B1_qstack_single", sb)
                probe = sb.run_runtime_probes(screenshot_dir=shot_dir, browser_mode="live")
            self.assertTrue(probe["serverStarted"])
            self.assertTrue(probe["httpPassed"], probe["httpChecks"])
            self.assertEqual(probe["browser"]["status"], "passed", probe["browser"])
            self.assertEqual(probe["browser"]["consoleErrors"], [])
            self.assertEqual(probe["browser"]["pageErrors"], [])
            self.assertEqual(probe["browser"]["layoutIssues"], [])
            self.assertGreaterEqual(len(probe["screenshots"]), 4)
            for s in probe["screenshots"]:
                self.assertTrue(os.path.isfile(s["path"]))
                self.assertGreater(s["bytes"], 1000)

    def test_report_from_results_persists_blind_comparisons_json(self):
        feat_suite_path = os.path.join(SUITES_DIR, "deliverable_features.json")
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = os.path.join(tmp, "run")
            bench = runner.run_benchmark(
                [feat_suite_path],
                arms=["A0_vanilla", "B1_qstack_single"],
                runtime="mock",
                trials=1,
                judge="none",
                out_dir=run_dir,
                case_ids=["feat-brownfield-config-deprecation-migrator"],
                plugin_root=ROOT,
            )
            results_path = bench["files"]["results"]
            self.assertIsNone(bench["files"]["blindComparisons"])

            # 1. With judge="mock", report_from_results persists blind_comparisons.json & returns path.
            out_judged = os.path.join(tmp, "report_judged")
            res = runner.report_from_results(
                results_path,
                [feat_suite_path],
                out_dir=out_judged,
                judge="mock",
            )
            blind_path = res["files"].get("blindComparisons")
            self.assertEqual(blind_path, os.path.join(out_judged, "blind_comparisons.json"))
            self.assertTrue(os.path.isfile(blind_path))
            with open(blind_path, encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertIsInstance(saved, list)
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved, res["blindComparisons"])

            # 2. Without judge and without sibling blind_comparisons.json, blindComparisons is None.
            out_plain = os.path.join(tmp, "report_plain")
            res_plain = runner.report_from_results(
                results_path,
                [feat_suite_path],
                out_dir=out_plain,
                judge="none",
            )
            self.assertIsNone(res_plain["files"].get("blindComparisons"))
            self.assertFalse(os.path.exists(os.path.join(out_plain, "blind_comparisons.json")))

    def test_playwright_probe_favicon_404_tolerance(self):
        spec = importlib.util.spec_from_file_location("playwright_probe_py", runtime_probe.PY_PLAYWRIGHT_PROBE)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        # URL path helper
        self.assertTrue(mod._is_favicon_url("http://127.0.0.1:8123/favicon.ico"))
        self.assertTrue(mod._is_favicon_url("http://127.0.0.1:8123/favicon.ico?v=2"))
        self.assertTrue(mod._is_favicon_url("http://127.0.0.1:8123/sub/FAVICON.ICO"))
        self.assertFalse(mod._is_favicon_url("http://127.0.0.1:8123/api/items"))
        self.assertFalse(mod._is_favicon_url("http://127.0.0.1:8123/favicon.ico/extra"))

        generic_404 = "Failed to load resource: the server responded with a status of 404 (Not Found)"
        # Only /favicon.ico returned 404 -> generic 404 console noise ignored, real JS errors preserved.
        kept = mod._filter_console_errors(
            [
                (generic_404, "http://127.0.0.1:8123/favicon.ico"),
                (generic_404, ""),
                ("Uncaught ReferenceError: boom is not defined", "http://127.0.0.1:8123/app.js"),
            ],
            favicon_404_count=1,
            non_favicon_404_count=0,
        )
        self.assertEqual(kept, ["Uncaught ReferenceError: boom is not defined"])

        # Both /favicon.ico and a real resource returned 404 -> keep real resource 404 and unattributed 404.
        kept_mixed = mod._filter_console_errors(
            [
                (generic_404, "http://127.0.0.1:8123/favicon.ico"),
                (generic_404, "http://127.0.0.1:8123/api/missing"),
                (generic_404, ""),
            ],
            favicon_404_count=1,
            non_favicon_404_count=1,
        )
        self.assertEqual(kept_mixed, [generic_404, generic_404])

        # Non-404 error on /favicon.ico (e.g. 500) must NOT be ignored.
        kept_500 = mod._filter_console_errors(
            [("Failed to load resource: the server responded with a status of 500 (Internal Server Error)", "http://127.0.0.1:8123/favicon.ico")],
            favicon_404_count=0,
            non_favicon_404_count=0,
        )
        self.assertEqual(len(kept_500), 1)

        # Live Playwright E2E verification against a server returning 404 on /favicon.ico
        if runtime_probe.detect_playwright_backend(ROOT) is not None:
            server_code = (
                "import argparse\n"
                "from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer\n"
                "class H(BaseHTTPRequestHandler):\n"
                "    def log_message(self, fmt, *args): pass\n"
                "    def do_GET(self):\n"
                "        if self.path == '/health':\n"
                "            self.send_response(200); self.end_headers(); self.wfile.write(b'ok'); return\n"
                "        if self.path == '/':\n"
                "            body = b'<!doctype html><html><body><h1>Hi</h1></body></html>'\n"
                "            self.send_response(200); self.send_header('Content-Type', 'text/html'); self.end_headers(); self.wfile.write(body); return\n"
                "        if self.path == '/bad':\n"
                "            body = b'<!doctype html><html><body><h1>Bad</h1><script>fetch(\"/api/missing\")</script></body></html>'\n"
                "            self.send_response(200); self.send_header('Content-Type', 'text/html'); self.end_headers(); self.wfile.write(body); return\n"
                "        self.send_response(404); self.end_headers(); self.wfile.write(b'not found')\n"
                "p = argparse.ArgumentParser(); p.add_argument('--port', type=int); ns = p.parse_args()\n"
                "ThreadingHTTPServer(('127.0.0.1', ns.port), H).serve_forever()\n"
            )
            with tempfile.TemporaryDirectory() as tmp:
                srv_path = os.path.join(tmp, "srv.py")
                with open(srv_path, "w", encoding="utf-8") as fh:
                    fh.write(server_code)
                probe_ok = runtime_probe.execute_runtime_probes(
                    tmp,
                    {
                        "startCommand": "${PYTHON} srv.py --port ${PORT}",
                        "readyUrl": "/health",
                        "browserChecks": {"steps": [{"action": "goto", "path": "/"}]},
                    },
                    browser_mode="live",
                )
                self.assertEqual(probe_ok["browser"]["status"], "passed", probe_ok["browser"])
                self.assertEqual(probe_ok["browser"]["failedRequests"], [])
                self.assertEqual(probe_ok["browser"]["consoleErrors"], [])

                probe_bad = runtime_probe.execute_runtime_probes(
                    tmp,
                    {
                        "startCommand": "${PYTHON} srv.py --port ${PORT}",
                        "readyUrl": "/health",
                        "browserChecks": {"steps": [{"action": "goto", "path": "/bad"}]},
                    },
                    browser_mode="live",
                )
                self.assertEqual(probe_bad["browser"]["status"], "failed", probe_bad["browser"])
                self.assertTrue(
                    any("/api/missing" in r.get("url", "") and r.get("status") == 404 for r in probe_bad["browser"]["failedRequests"]),
                    probe_bad["browser"]["failedRequests"],
                )
                self.assertTrue(probe_bad["browser"]["consoleErrors"], probe_bad["browser"])

    def test_rbac_hidden_test_accepts_eager_and_lazy_cycle_detection(self):
        feat_suite = schema.load_suite(os.path.join(SUITES_DIR, "deliverable_features.json"))
        rbac_case = next(c for c in feat_suite["cases"] if c["id"] == "feat-plugin-rbac-policy-engine")
        eager_roles = (
            "class RoleRegistry:\n"
            "    def __init__(self) -> None:\n"
            "        self._roles: dict[str, set[str]] = {}\n"
            "        self._parents: dict[str, tuple[str, ...]] = {}\n"
            "    def define_role(self, name: str, permissions, *, parents=()) -> None:\n"
            "        old_p = self._parents.get(name)\n"
            "        self._roles[name] = set(permissions)\n"
            "        self._parents[name] = tuple(parents)\n"
            "        seen: set[str] = set()\n"
            "        stack = list(parents)\n"
            "        while stack:\n"
            "            cur = stack.pop()\n"
            "            if cur == name:\n"
            "                if old_p is None:\n"
            "                    self._parents.pop(name, None)\n"
            "                else:\n"
            "                    self._parents[name] = old_p\n"
            "                raise ValueError('cycle detected eagerly')\n"
            "            if cur not in seen:\n"
            "                seen.add(cur)\n"
            "                stack.extend(self._parents.get(cur, ()))\n"
            "    def effective_permissions(self, role: str) -> set[str]:\n"
            "        out: set[str] = set()\n"
            "        stack = [role]\n"
            "        seen: set[str] = set()\n"
            "        while stack:\n"
            "            cur = stack.pop()\n"
            "            if cur in seen:\n"
            "                continue\n"
            "            seen.add(cur)\n"
            "            out.update(self._roles.get(cur, set()))\n"
            "            stack.extend(self._parents.get(cur, ()))\n"
            "        return out\n"
        )
        with sandbox.EvalSandbox(rbac_case, "B1_qstack_single", ROOT) as sb:
            deliverable_mock.simulate_deliverable_case(rbac_case, "B1_qstack_single", sb)
            with open(os.path.join(sb.repo_dir, "auth", "roles.py"), "w", encoding="utf-8") as fh:
                fh.write(eager_roles)
            results = sb.run_hidden_tests()
            self.assertTrue(all(r["passed"] for r in results), results)

    def test_sandbox_scrubs_host_runtime_env_vars(self):
        feat_suite = schema.load_suite(os.path.join(SUITES_DIR, "deliverable_features.json"))
        case = feat_suite["cases"][0]
        leaked = {
            "ANTIGRAVITY_AGENT": "1",
            "ANTIGRAVITY_CONVERSATION_ID": "conv-parent-leak",
            "CLAUDECODE": "1",
            "CLAUDE_CODE_ENTRYPOINT": "cli",
            "CODEX_CI": "1",
            "CODEX_THREAD_ID": "thread-parent-leak",
            "CODEX_SANDBOX": "read-only",
            "QSTACK_RUNTIME": "antigravity",
        }
        with mock.patch.dict(os.environ, leaked, clear=False):
            with sandbox.EvalSandbox(case, "B2_qstack_full", ROOT) as sb:
                for key in leaked:
                    self.assertNotIn(key, sb.env)
                    self.assertNotIn(key, sb.qstack_env)
                # Simulated child runtime (e.g. Claude CLI setting CLAUDECODE=1) is detected accurately.
                # Stub a cross-vendor CLI on PATH so the check stays hermetic on runners without codex/agy installed.
                with tempfile.TemporaryDirectory() as stub_bin:
                    stub_codex = os.path.join(stub_bin, "codex")
                    with open(stub_codex, "w", encoding="utf-8") as fh:
                        fh.write("#!/bin/sh\nexit 0\n")
                    os.chmod(stub_codex, 0o755)
                    child_env = {
                        **sb.env,
                        "CLAUDECODE": "1",
                        "PATH": stub_bin + os.pathsep + sb.env.get("PATH", ""),
                    }
                    proc = subprocess.run(
                        [sys.executable, "-I", os.path.join(ROOT, "bin", "qstack"), "reviewers", "--json"],
                        cwd=sb.repo_dir,
                        env=child_env,
                        capture_output=True,
                        text=True,
                    )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                info = json.loads(proc.stdout)
                self.assertEqual(info["hostRuntime"], "claude")

    def test_prompt_suffix_cli_and_runner_plumbing(self):
        from evals import cli as eval_cli

        parser = eval_cli.build_parser()
        ns = parser.parse_args(["run", "--suite", "deliverable_features", "--prompt-suffix", "Run review first."])
        self.assertEqual(ns.prompt_suffix, "Run review first.")

        feat_suite_path = os.path.join(SUITES_DIR, "deliverable_features.json")
        feat_suite = schema.load_suite(feat_suite_path)
        case = next(c for c in feat_suite["cases"] if c["id"] == "feat-brownfield-config-deprecation-migrator")
        orig_prompt = case["prompt"]

        seen_prompts: list[str] = []

        class _SpyAdapter:
            def run(self, c, arm, sb, *, model=None, timeout=None, trial=1):
                seen_prompts.append(c["prompt"])
                return {
                    "runtime": "spy",
                    "model": model or "spy-model",
                    "exitCode": 0,
                    "timedOut": False,
                    "wallSeconds": 0.01,
                    "tokens": {"input": 1, "output": 1, "cacheRead": 0, "cacheWrite": 0, "total": 2},
                    "costUsd": 0.0,
                    "finalResponse": "ok",
                    "commandsRun": [],
                    "skillsTriggered": [],
                    "toolCalls": [],
                    "testRuns": 0,
                    "redundantTestRuns": 0,
                }

        with mock.patch.object(runner, "get_adapter", return_value=_SpyAdapter()):
            runner.run_single_trial(
                case,
                "deliverable_features",
                "B2_qstack_full",
                "mock",
                ROOT,
                prompt_suffix="Verify with peer-review-code.",
            )
            runner.run_single_trial(
                case,
                "deliverable_features",
                "B2_qstack_full",
                "mock",
                ROOT,
                prompt_suffix=None,
            )

        self.assertEqual(case["prompt"], orig_prompt)
        self.assertEqual(len(seen_prompts), 2)
        self.assertTrue(seen_prompts[0].endswith("\n\nVerify with peer-review-code."))
        self.assertEqual(seen_prompts[1], orig_prompt)

    def test_deliverable_suites_enable_review_autonomy_and_evidence(self):
        for fname in ("deliverable_features.json", "deliverable_webapp.json"):
            suite = schema.load_suite(os.path.join(SUITES_DIR, fname))
            for c in suite["cases"]:
                setup = c["setup"]
                self.assertTrue(setup["localConfig"]["autonomy"].get("actOnReviewFindings"), c["id"])
                self.assertEqual(setup["qstackConfig"]["merge"]["requireEvidence"], ["test", "review"], c["id"])


if __name__ == "__main__":
    unittest.main()
