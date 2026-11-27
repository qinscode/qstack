"""Tests for `qstack dashboard` (data collectors, static HTML export, local server & security)."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
QSTACK = os.path.join(ROOT, "bin", "qstack")
DASHBOARD_PLUGIN_ROOT = os.path.join(ROOT, "plugins", "qstack-dashboard")
DASHBOARD_CLI = os.path.join(DASHBOARD_PLUGIN_ROOT, "bin", "qstack-dashboard")
for _p in (ROOT, DASHBOARD_PLUGIN_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from lib.config import Config  # noqa: E402
from dashboard_lib.dashboard import start_dashboard_server  # noqa: E402
from dashboard_lib.dashboard_data import parse_markdown_checkboxes  # noqa: E402
from dashboard_lib.dashboard_ui import DASHBOARD_JS  # noqa: E402


def run_cli(args, cwd, home, extra_env=None):
    env = dict(os.environ, HOME=home)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-I", QSTACK, *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
    )


FAKE_GH_SCRIPT = r"""#!/usr/bin/env python3
import json, os, sys
data = json.load(open(os.environ["DASH_FAKE_GH"], encoding="utf-8"))
args = sys.argv[1:]
def flag(name, default=""):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default
if args[:2] == ["project", "view"]:
    print(json.dumps(data["project"]))
elif args[:2] == ["project", "field-list"]:
    print(json.dumps({"fields": data["fields"], "totalCount": len(data["fields"])}))
elif args[:2] == ["api", "graphql"]:
    gvars = {}
    for idx, tok in enumerate(args):
        if tok in ("-f", "-F") and idx + 1 < len(args) and "=" in args[idx + 1]:
            k, v = args[idx + 1].split("=", 1)
            gvars[k] = v
    q = gvars.get("q", "")
    nodes = data["graphqlOpen"] if "is:open" in q else data["graphqlClosed"]
    print(json.dumps({
        "data": {
            "search": {
                "issueCount": len(nodes),
                "pageInfo": {"hasNextPage": False, "endCursor": None},
                "nodes": nodes,
            }
        }
    }))
elif args[:2] == ["issue", "list"]:
    st = flag("--state", "open")
    print(json.dumps(data["cliIssuesOpen"] if st == "open" else data["cliIssuesClosed"]))
elif args[:2] == ["pr", "list"]:
    st = flag("--state", "open")
    print(json.dumps(data["prsOpen"] if st == "open" else data["prsMerged"]))
else:
    print(f"unexpected gh args: {args}", file=sys.stderr)
    sys.exit(1)
"""


class DashboardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home")
        self.origin = os.path.join(self.tmp.name, "origin.git")
        self.repo = os.path.join(self.tmp.name, "repo")
        os.makedirs(os.path.join(self.home, ".claude"))
        os.makedirs(self.repo)
        subprocess.run(["git", "init", "--bare", "-q", "-b", "main", self.origin], check=True)
        self._git("init", "-q", "-b", "main")
        self._git("remote", "add", "origin", self.origin)
        self._git("config", "user.name", "Test Dev")
        self._git("config", "user.email", "dev@example.com")
        self._git("config", "commit.gpgsign", "false")
        self._write_text(".gitignore", ".work/\n.worktree/\n")
        self._write_text("README.md", "# Demo Repo\n")
        self._write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/demo", "defaultBranch": "main"},
            "docs": {"adrDir": "docs/adr"},
            "spec": {
                "large": {
                    "requirementDir": "docs/requirements",
                    "designDir": "docs/designs",
                },
                "maxRequirementLines": 50,
                "maxDesignLines": 100,
            },
            "board": {
                "enabled": True,
                "number": 7,
                "statusField": "Status",
                "inProgress": "In Progress",
                "statusOrder": ["In Progress", "Todo", "Done"],
                "sprint": {
                    "field": "Sprint",
                    "weeks": 2,
                    "startParity": "odd",
                    "format": "Sprint {year}-W{start:02d}-W{end:02d}",
                },
            },
            "merge": {"requireEvidence": ["test"]},
            "dashboard": {
                "title": "Demo Project Progress",
                "outputPath": ".work/dashboard.html",
                "roadmapFile": "docs/ROADMAP.md",
            },
        })
        self._write_text("docs/designs/export.md", "# Export Design\n\nArchitecture details.\n")
        self._write_text("docs/requirements/reports/export.md", (
            "# REQ-42 CSV Export\n\n"
            "**Issue:** #42\n"
            "**Design:** [Export Design](../../designs/export.md)\n"
            "**Status:** In Progress\n\n"
            "## Acceptance Criteria\n"
            "- [x] Export button renders\n"
            "- [ ] Download streams UTF-8 CSV\n"
            "```md\n"
            "- [ ] Code fence checkbox must be ignored\n"
            "```\n"
        ))
        self._write_text("docs/requirements/auth/login.md", (
            "# REQ-10 SSO Login\n\n"
            "**Issue:** #10\n"
            "- [x] OAuth callback verified\n"
        ))
        self._write_text("docs/adr/001-sqlite.md", "# ADR-001 Local State\n\n**Status:** Accepted\n")
        self._write_text("docs/ROADMAP.md", (
            "# Roadmap\n\n"
            "## Phase 1: Foundation\n"
            "- [x] Bootstrap repository #10 [P0]\n"
            "- [ ] Ship CSV export #42 [P1]\n\n"
            "## Phase 2: Polish\n"
            "- [ ] Mobile layout\n"
        ))
        self._git("add", "-A")
        self._git("commit", "-q", "-m", "feat: initial project setup")
        self._git("push", "-q", "-u", "origin", "main")
        self.event_log = os.path.join(self.tmp.name, "events.jsonl")

    def _git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.repo, check=True, capture_output=True, text=True)

    def _write_text(self, rel, text, base=None):
        path = os.path.join(base or self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def _write_json(self, rel, data, base=None):
        return self._write_text(rel, json.dumps(data, indent=2) + "\n", base=base)

    def _make_fake_gh(self, payload):
        bindir = tempfile.mkdtemp(dir=self.tmp.name)
        gh_path = os.path.join(bindir, "gh")
        with open(gh_path, "w", encoding="utf-8") as fh:
            fh.write(FAKE_GH_SCRIPT)
        os.chmod(gh_path, 0o755)
        payload_path = os.path.join(bindir, "payload.json")
        with open(payload_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        return {
            "PATH": bindir + os.pathsep + os.environ.get("PATH", ""),
            "DASH_FAKE_GH": payload_path,
            "QSTACK_EVENT_LOG": self.event_log,
        }

    def test_parse_markdown_checkboxes_skips_fenced_code(self):
        md = "- [x] Done\n```\n- [ ] Not real\n```\n- [ ] Pending\n"
        res = parse_markdown_checkboxes(md)
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["completed"], 1)
        self.assertEqual(res["pct"], 50)

    def test_doctor_validates_dashboard_config(self):
        # Valid config passes doctor.
        ok = run_cli(["doctor"], self.repo, self.home)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertIn("OK    dashboard.outputPath = .work/dashboard.html", ok.stdout)
        self.assertIn("OK    dashboard.roadmapFile = docs/ROADMAP.md", ok.stdout)

        # Escaping outputPath fails doctor.
        with open(os.path.join(self.repo, ".claude/qstack.json"), encoding="utf-8") as fh:
            bad_cfg = json.load(fh)
        bad_cfg["dashboard"]["outputPath"] = "../escape.html"
        self._write_json(".claude/qstack.json", bad_cfg)
        fail = run_cli(["doctor"], self.repo, self.home)
        self.assertEqual(fail.returncode, 1)
        self.assertIn("FAIL  dashboard.outputPath", fail.stdout)

        # Invalid section name fails doctor.
        bad_cfg["dashboard"]["outputPath"] = ".work/dashboard.html"
        bad_cfg["dashboard"]["sections"] = ["overview", "bogus"]
        self._write_json(".claude/qstack.json", bad_cfg)
        fail2 = run_cli(["doctor"], self.repo, self.home)
        self.assertEqual(fail2.returncode, 1)
        self.assertIn("FAIL  dashboard.sections", fail2.stdout)

    def test_dashboard_section_cannot_be_overridden_in_personal_file(self):
        self._write_json(".claude/qstack.local.json", {"dashboard": {"title": "Hijacked"}})
        out = run_cli(["config"], self.repo, self.home)
        self.assertEqual(out.returncode, 0)
        self.assertIn("'dashboard' is a team section", out.stderr)
        self.assertEqual(json.loads(out.stdout)["dashboard"]["title"], "Demo Project Progress")

    def test_offline_data_collects_specs_roadmap_worktrees_autopilot_and_evidence(self):
        # Create one removable (merged) worktree and one active worktree for issue #42.
        wt_merged = os.path.join(self.repo, ".worktree", "10-old-merged")
        self._git("worktree", "add", "-q", "-b", "10-old-merged", wt_merged, "origin/main")
        wt_active = os.path.join(self.repo, ".worktree", "42-export-csv")
        self._git("worktree", "add", "-q", "-b", "42-export-csv", wt_active, "origin/main")
        self._write_text("csv.txt", "wip\n", base=wt_active)

        # Create work folder, evidence, and autopilot run.
        self._write_text(".work/42/notes.md", "investigation notes\n")
        env = {"QSTACK_EVENT_LOG": self.event_log}
        ev_res = run_cli(["evidence", "record", "--kind", "test", "--summary", "unit tests pass"], self.repo, self.home, extra_env=env)
        self.assertEqual(ev_res.returncode, 0, ev_res.stderr)
        ap_res = run_cli(["autopilot", "start", "--goal", "Ship CSV export", "--predicate", "CSV tests green", "--issue", "42"], self.repo, self.home, extra_env=env)
        self.assertEqual(ap_res.returncode, 0, ap_res.stderr)

        out = run_cli(["dashboard", "data", "--offline"], self.repo, self.home, extra_env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        snap = json.loads(out.stdout)

        self.assertEqual(snap["project"]["title"], "Demo Project Progress")
        self.assertTrue(snap["project"]["offline"])
        self.assertEqual(snap["summary"]["specs"]["total"], 2)
        self.assertEqual(snap["summary"]["specs"]["designCount"], 1)
        self.assertEqual(snap["summary"]["specs"]["adrCount"], 1)
        self.assertEqual(snap["summary"]["roadmap"]["total"], 3)
        self.assertEqual(snap["summary"]["roadmap"]["completed"], 1)
        self.assertEqual(snap["summary"]["roadmap"]["completionPct"], 33)
        self.assertEqual(snap["summary"]["workspace"]["worktreesTotal"], 2)
        self.assertEqual(snap["summary"]["workspace"]["worktreesRemovable"], 1)
        self.assertEqual(snap["summary"]["workspace"]["autopilotRunning"], 1)
        self.assertTrue(snap["summary"]["workspace"]["evidenceHeadOk"])
        self.assertGreaterEqual(snap["metrics"]["stats"]["totalEvents"], 2)
        self.assertGreaterEqual(len(snap["metrics"]["recentCommits"]), 1)

    def test_github_graphql_cross_linking_and_wayfinder(self):
        # Also test JSON roadmap format.
        self._write_json("docs/roadmap.json", {
            "phases": [
                {"name": "M1", "items": [{"title": "API", "done": True}, {"title": "UI", "done": False}]}
            ]
        })
        with open(os.path.join(self.repo, ".claude/qstack.json"), encoding="utf-8") as fh:
            cfg_data = json.load(fh)
        cfg_data["dashboard"]["roadmapFile"] = "docs/roadmap.json"
        self._write_json(".claude/qstack.json", cfg_data)

        wt_active = os.path.join(self.repo, ".worktree", "42-export-csv")
        self._git("worktree", "add", "-q", "-b", "42-export-csv", wt_active, "origin/main")

        # Determine today's sprint name so sprint summary matches.
        sp_out = run_cli(["sprint-name"], self.repo, self.home)
        today_sprint = sp_out.stdout.strip()

        fake_payload = {
            "project": {"number": 7, "title": "Acme Board", "id": "PVT_7", "closed": False},
            "fields": [
                {"id": "F_ST", "name": "Status", "options": [
                    {"id": "O1", "name": "In Progress"},
                    {"id": "O2", "name": "Todo"},
                    {"id": "O3", "name": "Done"},
                ]},
                {"id": "F_SP", "name": "Sprint", "options": [{"id": "SP1", "name": today_sprint}]},
            ],
            "graphqlOpen": [
                {
                    "number": 42,
                    "title": "Add CSV export </script><img src=x onerror=alert(1)>",
                    "state": "OPEN",
                    "url": "https://github.com/acme/demo/issues/42",
                    "body": "## Acceptance Criteria\n- [x] API ready\n- [ ] UI button\n",
                    "createdAt": "2026-11-20T00:00:00Z",
                    "updatedAt": "2026-11-26T10:00:00Z",
                    "closedAt": None,
                    "assignees": {"nodes": [{"login": "alice"}]},
                    "labels": {"nodes": [{"name": "feature", "color": "0e8a16"}]},
                    "subIssuesSummary": {"total": 4, "completed": 2},
                    "comments": {"nodes": [
                        {"body": "<!-- task:status -->\n**Done:** API\n**Next:** UI", "updatedAt": "2026-11-26T09:00:00Z", "author": {"login": "alice"}},
                        {"body": "<!-- task:milestone -->\nAPI merged.", "updatedAt": "2026-11-25T09:00:00Z", "author": {"login": "alice"}},
                    ]},
                    "projectItems": {"nodes": [{
                        "project": {"id": "PVT_7"},
                        "statusVal": {"name": "In Progress"},
                        "sprintVal": {"name": today_sprint},
                    }]},
                },
                {
                    "number": 50,
                    "title": "Billing Migration Map",
                    "state": "OPEN",
                    "url": "https://github.com/acme/demo/issues/50",
                    "body": "## Destination\nMigrate to v2 billing.\n## Decisions so far\n- Use Stripe webhooks\n## Not yet specified\n- Tax rounding rules\n",
                    "createdAt": "2026-11-21T00:00:00Z",
                    "updatedAt": "2026-11-26T08:00:00Z",
                    "closedAt": None,
                    "assignees": {"nodes": []},
                    "labels": {"nodes": [{"name": "wayfinder:map", "color": "5319e7"}]},
                    "subIssuesSummary": {"total": 3, "completed": 1},
                    "comments": {"nodes": []},
                    "projectItems": {"nodes": [{
                        "project": {"id": "PVT_7"},
                        "statusVal": {"name": "Todo"},
                        "sprintVal": None,
                    }]},
                },
            ],
            "graphqlClosed": [
                {
                    "number": 10,
                    "title": "SSO Login",
                    "state": "CLOSED",
                    "url": "https://github.com/acme/demo/issues/10",
                    "body": "- [x] Done",
                    "createdAt": "2026-11-01T00:00:00Z",
                    "updatedAt": "2026-11-10T00:00:00Z",
                    "closedAt": "2026-11-10T00:00:00Z",
                    "assignees": {"nodes": [{"login": "bob"}]},
                    "labels": {"nodes": []},
                    "subIssuesSummary": {"total": 0, "completed": 0},
                    "comments": {"nodes": []},
                    "projectItems": {"nodes": [{
                        "project": {"id": "PVT_7"},
                        "statusVal": {"name": "Done"},
                        "sprintVal": {"name": today_sprint},
                    }]},
                },
            ],
            "cliIssuesOpen": [],
            "cliIssuesClosed": [],
            "prsOpen": [
                {
                    "number": 99,
                    "title": "feat: csv export",
                    "state": "OPEN",
                    "url": "https://github.com/acme/demo/pull/99",
                    "headRefName": "42-export-csv",
                    "isDraft": False,
                    "mergeable": "MERGEABLE",
                    "createdAt": "2026-11-25T00:00:00Z",
                    "updatedAt": "2026-11-26T10:00:00Z",
                    "mergedAt": None,
                    "author": {"login": "alice"},
                    "closingIssuesReferences": [{"number": 42}],
                    "statusCheckRollup": [{"conclusion": "SUCCESS", "status": "COMPLETED"}],
                }
            ],
            "prsMerged": [],
        }

        env = self._make_fake_gh(fake_payload)
        out = run_cli(["dashboard", "data"], self.repo, self.home, extra_env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        snap = json.loads(out.stdout)

        self.assertTrue(snap["project"]["githubAvailable"])
        self.assertEqual(snap["summary"]["tasks"]["total"], 3)
        self.assertEqual(snap["summary"]["tasks"]["completed"], 1)
        self.assertEqual(snap["summary"]["tasks"]["incomplete"], 2)
        self.assertEqual(snap["summary"]["currentSprint"]["total"], 2)
        self.assertEqual(snap["summary"]["currentSprint"]["completed"], 1)
        self.assertEqual(snap["summary"]["currentSprint"]["completionPct"], 50)
        self.assertEqual(snap["summary"]["roadmap"]["total"], 2)
        self.assertEqual(snap["summary"]["roadmap"]["completed"], 1)

        t42 = next(t for t in snap["tasks"] if t["number"] == 42)
        self.assertEqual(t42["boardStatus"], "In Progress")
        self.assertEqual(t42["progressPct"], 50)  # (2 sub + 1 ac) / (4 sub + 2 ac) = 50%
        self.assertEqual(t42["progressSource"], "sub-issues+ac")
        self.assertEqual(len(t42["linkedPrs"]), 1)
        self.assertEqual(t42["linkedPrs"][0]["checks"]["state"], "pass")
        self.assertIsNotNone(t42["worktree"])
        self.assertEqual(t42["reqDoc"]["id"], "REQ-42")
        self.assertIn("API", t42["latestStatusNote"]["body"])
        self.assertEqual(len(t42["milestones"]), 1)

        # Wayfinder map parsed accurately.
        self.assertEqual(len(snap["wayfinder"]["maps"]), 1)
        self.assertEqual(snap["wayfinder"]["maps"][0]["decisionsCount"], 1)
        self.assertEqual(snap["wayfinder"]["maps"][0]["fogCount"], 1)

        # PM charts datasets are populated and internally consistent.
        charts = snap["charts"]
        self.assertTrue(charts["sprintWindow"]["isSprint"])
        self.assertEqual(charts["burndown"]["totalScope"], 2)
        self.assertEqual(charts["burndown"]["completedNow"], 1)
        self.assertGreaterEqual(len(charts["burndown"]["series"]), 14)
        self.assertGreaterEqual(len(charts["gantt"]["items"]), 3)
        self.assertGreaterEqual(len(charts["statusDonut"]), 2)
        self.assertEqual(len(charts["funnel"]), 4)
        self.assertEqual(len(charts["velocity"]), 8)
        self.assertEqual(len(charts["heatmap"]["days"]), 84)
        self.assertTrue(any(w["assignee"] == "alice" for w in charts["workload"]))
        self.assertTrue(any(lb["name"] == "feature" for lb in charts["byLabel"]))
        self.assertTrue(any(a["name"] == "reports" for a in charts["byArea"]))

        # Build static HTML and verify security & XSS escaping.
        build_out = run_cli(["dashboard", "build", "--json"], self.repo, self.home, extra_env=env)
        self.assertEqual(build_out.returncode, 0, build_out.stderr)
        meta = json.loads(build_out.stdout)
        self.assertTrue(os.path.isfile(meta["path"]))
        self.assertTrue(meta["path"].endswith(os.path.join(".work", "dashboard.html")))
        with open(meta["path"], encoding="utf-8") as fh:
            html_text = fh.read()
        self.assertNotIn("</script><img", html_text)
        self.assertIn("\\u003c/script\\u003e", html_text)
        self.assertIn('http-equiv="Content-Security-Policy"', html_text)
        self.assertIn("require-trusted-types-for 'script'", html_text)
        self.assertIn("connect-src 'none'", html_text)
        self.assertNotIn("innerHTML", DASHBOARD_JS)
        self.assertNotIn("outerHTML", DASHBOARD_JS)

    def test_live_server_security_refresh_export_and_guarded_sweep(self):
        # Create 1 removable worktree + 1 protected Claude Desktop worktree.
        wt_rem = os.path.join(self.repo, ".worktree", "15-removable")
        self._git("worktree", "add", "-q", "-b", "15-removable", wt_rem, "origin/main")
        wt_desktop = os.path.join(self.repo, ".claude", "worktrees", "desktop-1")
        self._git("worktree", "add", "-q", "-b", "claude/desktop-1", wt_desktop, "origin/main")

        os.environ["QSTACK_EVENT_LOG"] = self.event_log
        self.addCleanup(lambda: os.environ.pop("QSTACK_EVENT_LOG", None))

        cfg = Config(cwd=self.repo)
        server, url = start_dashboard_server(cfg, port=0, offline=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=2)))

        # 1. GET / serves live HTML with strict security headers and fresh CSP nonce.
        with urllib.request.urlopen(url) as resp:
            self.assertEqual(resp.status, 200)
            body = resp.read().decode("utf-8")
            csp = resp.headers.get("Content-Security-Policy") or ""
            self.assertIn("frame-ancestors 'none'", csp)
            self.assertIn("require-trusted-types-for 'script'", csp)
            self.assertIn("'nonce-", csp)
            self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
            self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp.headers.get("Cross-Origin-Resource-Policy"), "same-origin")
            m = re.search(r'<script type="application/json" id="qstack-runtime-config">(.*?)</script>', body)
            self.assertIsNotNone(m)
            runtime_cfg = json.loads(m.group(1))
            self.assertEqual(runtime_cfg["mode"], "live")
            token = runtime_cfg["token"]
            self.assertTrue(token)

        # 2. POST without CSRF token is rejected with 403.
        req_no_tok = urllib.request.Request(
            url + "api/refresh",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req_no_tok)
        self.assertEqual(ctx.exception.code, 403)

        # 3. POST with cross-site Origin is rejected even with valid token.
        req_bad_origin = urllib.request.Request(
            url + "api/refresh",
            data=b"{}",
            headers={
                "Content-Type": "application/json",
                "X-Qstack-Token": token,
                "Origin": "https://evil.example",
            },
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req_bad_origin)
        self.assertEqual(ctx.exception.code, 403)

        # 4. GET /api/snapshot rejects cross-site Sec-Fetch-Site.
        req_cross_get = urllib.request.Request(
            url + "api/snapshot",
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req_cross_get)
        self.assertEqual(ctx.exception.code, 403)

        # 5. Authenticated POST /api/export writes static HTML to configured outputPath.
        req_exp = urllib.request.Request(
            url + "api/export",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-Qstack-Token": token},
            method="POST",
        )
        with urllib.request.urlopen(req_exp) as resp:
            exp_data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(exp_data["ok"])
            self.assertEqual(exp_data["relativePath"], ".work/dashboard.html")
            self.assertTrue(os.path.isfile(exp_data["path"]))

        # 6. Authenticated POST /api/worktree/sweep removes ONLY REMOVABLE non-desktop worktree.
        req_sw = urllib.request.Request(
            url + "api/worktree/sweep",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-Qstack-Token": token},
            method="POST",
        )
        with urllib.request.urlopen(req_sw) as resp:
            sw_data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(sw_data["ok"])
            self.assertEqual(len(sw_data["applied"]["removed"]), 1)
            self.assertFalse(os.path.exists(wt_rem))
            self.assertTrue(os.path.isdir(wt_desktop))  # Desktop App worktree protected!
            self.assertEqual(sw_data["snapshot"]["summary"]["workspace"]["worktreesRemovable"], 0)
            self.assertEqual(sw_data["snapshot"]["summary"]["workspace"]["worktreesDesktop"], 1)

    def test_disabled_dashboard_exits_nonzero(self):
        with open(os.path.join(self.repo, ".claude/qstack.json"), encoding="utf-8") as fh:
            cfg_data = json.load(fh)
        cfg_data["dashboard"]["enabled"] = False
        self._write_json(".claude/qstack.json", cfg_data)
        out = run_cli(["dashboard", "data", "--offline"], self.repo, self.home)
        self.assertEqual(out.returncode, 1)
        self.assertIn("dashboard.enabled is false", out.stderr)

    def test_optional_dashboard_not_installed_shows_install_instructions(self):
        env = {"QSTACK_DASHBOARD_DIR": ""}
        res = run_cli(["dashboard", "data", "--offline"], self.repo, self.home, extra_env=env)
        self.assertEqual(res.returncode, 1)
        self.assertIn("qstack-dashboard", res.stderr)
        self.assertIn("claude plugin install qstack-dashboard@qstack", res.stderr)
        self.assertIn("codex plugin add qstack-dashboard@qstack", res.stderr)
        self.assertIn("qstack sync-antigravity --with-dashboard", res.stderr)

        help_res = run_cli(["dashboard", "--help"], self.repo, self.home, extra_env=env)
        self.assertEqual(help_res.returncode, 0, help_res.stderr)
        self.assertIn("qstack-dashboard@qstack", help_res.stdout)

    def test_cached_qstack_requires_installed_dashboard_plugin_and_standalone_cli_works(self):
        # Simulate an installed Claude Code plugin cache for core `qstack` ONLY (no `.git`, no `qstack-dashboard` cache).
        core_cache = os.path.join(self.home, ".claude", "plugins", "cache", "qstack", "qstack", "0.9.2")
        shutil.copytree(ROOT, core_cache, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        cached_qstack = os.path.join(core_cache, "bin", "qstack")
        env = dict(os.environ, HOME=self.home, QSTACK_EVENT_LOG=self.event_log)
        env.pop("QSTACK_DASHBOARD_DIR", None)
        env.pop("QSTACK_CORE_ROOT", None)

        # Without `qstack-dashboard` cached, even though core cache has `plugins/`, it must NOT auto-enable.
        not_installed = subprocess.run(
            [sys.executable, "-I", cached_qstack, "dashboard", "data", "--offline"],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(not_installed.returncode, 1)
        self.assertIn("claude plugin install qstack-dashboard@qstack", not_installed.stderr)

        # Now install optional `qstack-dashboard` into Claude plugin cache.
        dash_cache = os.path.join(self.home, ".claude", "plugins", "cache", "qstack", "qstack-dashboard", "0.9.2")
        shutil.copytree(DASHBOARD_PLUGIN_ROOT, dash_cache, ignore=shutil.ignore_patterns("__pycache__"))

        proxied = subprocess.run(
            [sys.executable, "-I", cached_qstack, "dashboard", "data", "--offline"],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proxied.returncode, 0, proxied.stderr)
        self.assertEqual(json.loads(proxied.stdout)["project"]["title"], "Demo Project Progress")

        # Standalone `bin/qstack-dashboard` from companion plugin cache resolves core `qstack` automatically.
        standalone = subprocess.run(
            [sys.executable, "-I", os.path.join(dash_cache, "bin", "qstack-dashboard"), "data", "--offline"],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(standalone.returncode, 0, standalone.stderr)
        self.assertEqual(json.loads(standalone.stdout)["project"]["title"], "Demo Project Progress")

    def test_doctor_skips_dashboard_when_unconfigured_and_uninstalled(self):
        bare_repo = os.path.join(self.tmp.name, "bare-repo")
        os.makedirs(bare_repo)
        self._git("init", "-q", "-b", "main", cwd=bare_repo)
        self._git("remote", "add", "origin", "git@github.com:acme/bare.git", cwd=bare_repo)
        init_res = run_cli(["init"], bare_repo, self.home)
        self.assertEqual(init_res.returncode, 0, init_res.stderr)
        with open(os.path.join(bare_repo, ".claude", "qstack.json"), encoding="utf-8") as fh:
            starter = json.load(fh)
        self.assertNotIn("dashboard", starter)

        doc = run_cli(["doctor"], bare_repo, self.home, extra_env={"QSTACK_DASHBOARD_DIR": ""})
        self.assertEqual(doc.returncode, 0, doc.stdout + doc.stderr)
        self.assertNotIn("dashboard.outputPath", doc.stdout)

    def test_status_donut_distinct_tones_for_todo_and_off_board(self):
        from dashboard_lib.dashboard_data import _build_charts_payload

        cfg = Config(cwd=self.repo)
        tasks = [
            {"number": 1, "title": "A", "boardStatus": "In Progress", "bucket": "in_progress", "completed": False, "progressPct": 35, "createdAt": "2026-11-20T00:00:00Z", "updatedAt": "2026-11-26T00:00:00Z", "closedAt": None, "assignees": [], "labels": [], "linkedPrs": []},
            {"number": 2, "title": "B", "boardStatus": "Todo", "bucket": "todo", "completed": False, "progressPct": 0, "createdAt": "2026-11-20T00:00:00Z", "updatedAt": "2026-11-26T00:00:00Z", "closedAt": None, "assignees": [], "labels": [], "linkedPrs": []},
            {"number": 3, "title": "C", "boardStatus": "Done", "bucket": "completed", "completed": True, "progressPct": 100, "createdAt": "2026-11-20T00:00:00Z", "updatedAt": "2026-11-26T00:00:00Z", "closedAt": "2026-11-26T00:00:00Z", "assignees": [], "labels": [], "linkedPrs": []},
            {"number": 4, "title": "D", "boardStatus": "Not on the board", "bucket": "todo", "completed": False, "progressPct": 0, "createdAt": "2026-11-20T00:00:00Z", "updatedAt": "2026-11-26T00:00:00Z", "closedAt": None, "assignees": [], "labels": [], "linkedPrs": []},
            {"number": 5, "title": "E", "boardStatus": "Ready", "bucket": "todo", "completed": False, "progressPct": 0, "createdAt": "2026-11-20T00:00:00Z", "updatedAt": "2026-11-26T00:00:00Z", "closedAt": None, "assignees": [], "labels": [], "linkedPrs": []},
        ]
        charts = _build_charts_payload(
            cfg,
            tasks,
            [],
            {"requirements": []},
            {"phases": [], "total": 0, "completed": 0, "pct": 0},
            None,
            None,
            ["In Progress", "Todo", "Done", "Not on the board", "Ready"],
            {"In Progress": 1, "Todo": 1, "Done": 1, "Not on the board": 1, "Ready": 1},
        )
        tones = {sl["name"]: sl["tone"] for sl in charts["statusDonut"]}
        self.assertEqual(tones["Done"], "ok")
        self.assertEqual(tones["In Progress"], "warn")
        self.assertEqual(tones["Todo"], "info")
        self.assertEqual(tones["Not on the board"], "muted")
        self.assertNotEqual(tones["Todo"], tones["Not on the board"])
        self.assertEqual(len(set(tones.values())), len(tones))

    def test_ui_assets_include_search_dropdown_gantt_labels_clamp_and_stacked_daily(self):
        from dashboard_lib.dashboard_ui import DASHBOARD_CSS, render_dashboard_html

        html_out = render_dashboard_html({"project": {"title": "Demo"}}, live=False)
        self.assertIn('id="search-results"', html_out)
        self.assertIn('id="search-clear-btn"', html_out)
        self.assertIn('role="combobox"', html_out)
        self.assertIn("gantt-bar-text-after", DASHBOARD_CSS)
        self.assertIn("gantt-bar-text-before", DASHBOARD_CSS)
        self.assertIn(".task-note-preview-text", DASHBOARD_CSS)
        self.assertIn(".spec-cell-main", DASHBOARD_CSS)
        self.assertIn(".adr-list", DASHBOARD_CSS)
        self.assertIn("preserveScroll", DASHBOARD_JS)
        self.assertIn("collectGlobalSearchMatches", DASHBOARD_JS)
        self.assertIn("dailyLegendMerged", DASHBOARD_JS)
        self.assertIn("buildAcQueueGroups", DASHBOARD_JS)
        self.assertIn("toggleLocalCheckbox", DASHBOARD_JS)
        self.assertIn("mutateLocalTodoAction", DASHBOARD_JS)
        self.assertNotIn("innerHTML", DASHBOARD_JS)
        self.assertNotIn("outerHTML", DASHBOARD_JS)

    def test_spec_parser_filters_legacy_affected_components_and_reads_index_verify_pending(self):
        # Add Legacy, Abandoned, index.md, evidence/, and Active heading-AC spec with Affected Components checkboxes.
        self._write_text("docs/requirements/evidence/bench.md", "# Benchmark\n- [ ] Ignore me\n")
        self._write_text("docs/requirements/backend/legacy-doc.md", (
            "# REQ-001 Old Legacy\n\n"
            "**Status:** Legacy · **Priority:** P3\n\n"
            "## Affected Components\n"
            "- [ ] Backend\n- [ ] Frontend\n"
        ))
        self._write_text("docs/requirements/backend/abandoned-doc.md", (
            "# REQ-002 Dropped\n\n"
            "**Status:** Abandoned\n"
        ))
        self._write_text("docs/requirements/backend/3798-handover.md", (
            "# REQ-3798 — Weekly Handover Report\n\n"
            "**Status:** Active · **Priority:** P1\n\n"
            "## Acceptance Criteria\n"
            "### AC-01 — covers REQ-3798-01\nGiven data\n\n"
            "### AC-02 — covers REQ-3798-02\nGiven email\n\n"
            "## Affected Components\n"
            "- [ ] Backend\n- [ ] Frontend\n- [ ] Worker\n"
        ))
        self._write_text("docs/requirements/index.md", (
            "# Requirements Index\n\n"
            "| ID | Title | Area | Status | Release |\n"
            "|---|---|---|---|---|\n"
            "| [REQ-3798](./backend/3798-handover.md) | Weekly Handover Report | backend | Shipped · verify pending | v3.295.1 |\n"
        ))

        out = run_cli(["dashboard", "data", "--offline"], self.repo, self.home)
        self.assertEqual(out.returncode, 0, out.stderr)
        snap = json.loads(out.stdout)
        by_id = {r["id"]: r for r in snap["specs"]["requirements"]}

        # index.md and evidence/ must be excluded.
        self.assertNotIn("index", by_id)
        self.assertNotIn("bench", by_id)

        # Legacy & Abandoned classified as archived, excluded from active/unfinished counts.
        self.assertEqual(by_id["REQ-001"]["status"], "archived")
        self.assertEqual(by_id["REQ-001"]["archiveReason"], "Legacy")
        self.assertEqual(by_id["REQ-001"]["acceptanceCriteria"]["total"], 0)
        self.assertEqual(by_id["REQ-002"]["status"], "archived")
        self.assertEqual(by_id["REQ-002"]["archiveReason"], "Abandoned")

        # REQ-3798 parses index.md verify_pending, extracts issue=3798, extracts 2 AC headings, ignores Affected Components checkboxes.
        r3798 = by_id["REQ-3798"]
        self.assertEqual(r3798["status"], "verify_pending")
        self.assertTrue(r3798["verifyPending"])
        self.assertEqual(r3798["issue"], 3798)
        self.assertEqual(r3798["release"], "v3.295.1")
        self.assertEqual(r3798["priority"], "P1")
        self.assertEqual(r3798["acceptanceCriteria"]["total"], 0)
        self.assertEqual(r3798["acceptanceCriteria"]["headingsCount"], 2)
        self.assertEqual(snap["summary"]["specs"]["archived"], 2)
        self.assertEqual(snap["summary"]["specs"]["verifyPending"], 1)

    def test_live_server_local_todos_and_guarded_markdown_checkbox_toggle(self):
        os.environ["QSTACK_EVENT_LOG"] = self.event_log
        self.addCleanup(lambda: os.environ.pop("QSTACK_EVENT_LOG", None))

        cfg = Config(cwd=self.repo)
        server, url = start_dashboard_server(cfg, port=0, offline=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=2)))

        with urllib.request.urlopen(url) as resp:
            body = resp.read().decode("utf-8")
        m = re.search(r'<script type="application/json" id="qstack-runtime-config">(.*?)</script>', body)
        token = json.loads(m.group(1))["token"]

        def post_json(route, payload):
            req = urllib.request.Request(
                url + route.lstrip("/"),
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Qstack-Token": token},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:
                return json.loads(resp.read().decode("utf-8"))

        # 1. Local todos CRUD: add -> toggle -> delete.
        added = post_json("/api/todos", {"action": "add", "text": "Verify CSV UTF-8 in prod", "ref": "REQ-42", "priority": "P1", "category": "verify"})
        self.assertTrue(added["ok"])
        todo_id = added["item"]["id"]
        self.assertEqual(added["snapshot"]["summary"]["todos"]["open"], 1)
        self.assertTrue(os.path.isfile(os.path.join(self.repo, ".work", "dashboard-todos.json")))

        toggled = post_json("/api/todos", {"action": "toggle", "id": todo_id, "done": True})
        self.assertEqual(toggled["snapshot"]["summary"]["todos"]["open"], 0)
        self.assertEqual(toggled["snapshot"]["summary"]["todos"]["completed"], 1)

        deleted = post_json("/api/todos", {"action": "delete", "id": todo_id})
        self.assertEqual(deleted["snapshot"]["summary"]["todos"]["total"], 0)

        # 2. Local Markdown checkbox toggle inside requirementDir works and ignores code fences.
        spec_rel = "docs/requirements/reports/export.md"
        cb_res = post_json("/api/checkbox/toggle", {
            "path": spec_rel,
            "line": 9,
            "expectedText": "Download streams UTF-8 CSV",
            "checked": True,
        })
        self.assertTrue(cb_res["ok"])
        self.assertTrue(cb_res["result"]["checked"])
        with open(os.path.join(self.repo, spec_rel), encoding="utf-8") as fh:
            spec_text = fh.read()
        self.assertIn("- [x] Download streams UTF-8 CSV", spec_text)
        self.assertIn("- [ ] Code fence checkbox must be ignored", spec_text)
        req42 = next(r for r in cb_res["snapshot"]["specs"]["requirements"] if r["id"] == "REQ-42")
        self.assertEqual(req42["acceptanceCriteria"]["completed"], 2)

        # 3. Roadmap checkbox toggle works too.
        rm_res = post_json("/api/checkbox/toggle", {
            "path": "docs/ROADMAP.md",
            "line": 5,
            "expectedText": "Ship CSV export #42 [P1]",
            "checked": True,
        })
        self.assertTrue(rm_res["ok"])
        self.assertEqual(rm_res["snapshot"]["summary"]["roadmap"]["completed"], 2)

        # 4. Path outside requirementDir/roadmapFile (e.g. README.md) is forbidden with 403.
        self._write_text("README.md", "# Demo\n- [ ] Not allowed\n")
        req_bad = urllib.request.Request(
            url + "api/checkbox/toggle",
            data=json.dumps({"path": "README.md", "line": 2, "expectedText": "Not allowed", "checked": True}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Qstack-Token": token},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req_bad)
        self.assertEqual(ctx.exception.code, 403)

        # 5. Stale/mismatched expectedText returns 409 Conflict without corrupting file.
        req_stale = urllib.request.Request(
            url + "api/checkbox/toggle",
            data=json.dumps({"path": spec_rel, "line": 9, "expectedText": "Nonexistent AC", "checked": False}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Qstack-Token": token},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx2:
            urllib.request.urlopen(req_stale)
        self.assertEqual(ctx2.exception.code, 409)


if __name__ == "__main__":
    unittest.main()
