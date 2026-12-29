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
from dashboard_lib.dashboard_data import build_epics, parse_markdown_checkboxes  # noqa: E402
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
import json, os, re, sys
path = os.environ["DASH_FAKE_GH"]
data = json.load(open(path, encoding="utf-8"))
args = sys.argv[1:]

def save():
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)

def flag(name, default=""):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default

def flags_all(name):
    out = []
    for idx, tok in enumerate(args):
        if tok == name and idx + 1 < len(args):
            out.append(args[idx + 1])
    return out

def all_issues():
    return list(data.get("graphqlOpen") or []) + list(data.get("graphqlClosed") or [])

def find_issue(num):
    for grp in ("graphqlOpen", "graphqlClosed"):
        for it in data.get(grp) or []:
            if int(it.get("number", 0)) == int(num):
                return it, grp
    return None, None

if args[:2] == ["project", "view"]:
    print(json.dumps(data["project"]))
elif args[:2] == ["project", "item-add"]:
    url = flag("--url")
    m = re.search(r"/issues/(\d+)", url)
    num = int(m.group(1)) if m else 0
    print(json.dumps({"id": f"PVTI_{num}"}))
elif args[:2] == ["project", "item-edit"]:
    item_id = flag("--id")
    field_id = flag("--field-id")
    opt_id = flag("--single-select-option-id")
    iter_id = flag("--iteration-id")
    m = re.search(r"PVTI_(\d+)", item_id)
    if m:
        it, _ = find_issue(int(m.group(1)))
        if it is not None:
            pnodes = ((it.get("projectItems") or {}).get("nodes")) or []
            if not pnodes:
                pnodes = [{"project": {"id": data["project"]["id"]}, "statusVal": None, "sprintVal": None}]
                it["projectItems"] = {"nodes": pnodes}
            pitem = pnodes[0]
            fld = next((f for f in data.get("fields") or [] if f.get("id") == field_id), None)
            if fld:
                if "--clear" in args:
                    if fld.get("name") == "Sprint":
                        pitem["sprintVal"] = None
                elif opt_id:
                    opt = next((o for o in fld.get("options") or [] if o.get("id") == opt_id), None)
                    if opt:
                        if fld.get("name") == "Status":
                            pitem["statusVal"] = {"name": opt["name"]}
                        elif fld.get("name") == "Sprint":
                            pitem["sprintVal"] = {"name": opt["name"]}
                elif iter_id:
                    cfg_obj = fld.get("configuration") or {}
                    iters = [*(cfg_obj.get("iterations") or []), *(cfg_obj.get("completedIterations") or [])]
                    it_opt = next((x for x in iters if x.get("id") == iter_id), None)
                    if it_opt:
                        pitem["sprintVal"] = {"title": it_opt["title"], "startDate": it_opt.get("startDate"), "duration": it_opt.get("duration")}
            save()
elif args[:2] == ["api", "graphql"]:
    gvars = {}
    for idx, tok in enumerate(args):
        if tok in ("-f", "-F") and idx + 1 < len(args) and "=" in args[idx + 1]:
            k, v = args[idx + 1].split("=", 1)
            gvars[k] = v
    query_str = gvars.get("query", "")
    if "ProjectV2FieldCommon" in query_str:
        print(json.dumps({"data": {"node": {"fields": {"totalCount": len(data["fields"]), "nodes": data["fields"]}}}}))
    elif "issue(number:" in query_str and gvars.get("number"):
        it, _ = find_issue(int(gvars["number"]))
        print(json.dumps({"data": {"repository": {"issue": it}}}))
    else:
        st = gvars.get("state", "")
        q = gvars.get("q", "")
        is_open = (st == "OPEN") or ("is:open" in q)
        nodes = data["graphqlOpen"] if is_open else data["graphqlClosed"]
        total_cnt = data.get("openTotalCount" if is_open else "closedTotalCount", len(nodes))
        print(json.dumps({
            "data": {
                "repository": {
                    "issues": {
                        "totalCount": total_cnt,
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": nodes,
                    }
                }
            }
        }))
elif args[:2] == ["issue", "list"]:
    st = flag("--state", "open")
    print(json.dumps(data["cliIssuesOpen"] if st == "open" else data["cliIssuesClosed"]))
elif args[:2] == ["issue", "view"]:
    num = next((a for a in args[2:] if a.isdigit()), "0")
    it, _ = find_issue(int(num))
    if it is None:
        print(f"issue #{num} not found", file=sys.stderr)
        sys.exit(1)
    print(json.dumps({
        "number": it["number"],
        "title": it.get("title", ""),
        "state": it.get("state", "OPEN"),
        "url": it.get("url", ""),
        "body": it.get("body", ""),
        "updatedAt": it.get("updatedAt", ""),
        "labels": ((it.get("labels") or {}).get("nodes")) or [],
        "assignees": ((it.get("assignees") or {}).get("nodes")) or [],
        "comments": ((it.get("comments") or {}).get("nodes")) or [],
    }))
elif args[:2] == ["issue", "edit"]:
    num = next((a for a in args[2:] if a.isdigit()), "0")
    it, _ = find_issue(int(num))
    if it is None:
        print(f"issue #{num} not found", file=sys.stderr)
        sys.exit(1)
    bf = flag("--body-file")
    if bf:
        with open(bf, encoding="utf-8") as fh:
            it["body"] = fh.read()
        it["updatedAt"] = "2026-11-27T12:00:00Z"
    add_lbs = flags_all("--add-label")
    rem_lbs = {x.lower() for x in flags_all("--remove-label")}
    if add_lbs or rem_lbs:
        cur = [lb for lb in (((it.get("labels") or {}).get("nodes")) or []) if lb.get("name", "").lower() not in rem_lbs]
        existing = {lb["name"].lower() for lb in cur}
        for lb in add_lbs:
            if lb.lower() not in existing:
                cur.append({"name": lb, "color": "5319e7"})
        it["labels"] = {"nodes": cur}
        it["updatedAt"] = "2026-11-27T12:01:00Z"
    save()
elif args[:2] == ["issue", "create"]:
    title = flag("--title", "Untitled")
    bf = flag("--body-file")
    body = open(bf, encoding="utf-8").read() if bf else ""
    lbs = [{"name": x, "color": "0e8a16"} for x in flags_all("--label")]
    max_num = max([int(x.get("number", 0)) for x in all_issues()] or [100])
    new_num = max_num + 1
    url = f"https://github.com/acme/demo/issues/{new_num}"
    data.setdefault("graphqlOpen", []).insert(0, {
        "number": new_num,
        "title": title,
        "state": "OPEN",
        "url": url,
        "body": body,
        "author": {"login": "alice"},
        "createdAt": "2026-11-27T12:00:00Z",
        "updatedAt": "2026-11-27T12:00:00Z",
        "closedAt": None,
        "assignees": {"nodes": []},
        "labels": {"nodes": lbs},
        "subIssuesSummary": {"total": 0, "completed": 0},
        "comments": {"nodes": []},
        "projectItems": {"nodes": []},
    })
    save()
    print(url)
elif args[:2] == ["issue", "comment"]:
    num = next((a for a in args[2:] if a.isdigit()), "0")
    body = flag("--body")
    it, _ = find_issue(int(num))
    if it is not None:
        c_nodes = ((it.get("comments") or {}).get("nodes")) or []
        cid = 1000 + len(c_nodes) + 1
        c_nodes.append({"id": cid, "body": body, "createdAt": "2026-11-27T12:05:00Z", "updatedAt": "2026-11-27T12:05:00Z", "author": {"login": "alice"}})
        it["comments"] = {"nodes": c_nodes}
        save()
    print(f"https://github.com/acme/demo/issues/{num}#issuecomment-new")
elif args[0] == "api":
    endpoint = next((a for a in args[1:] if a.startswith("repos/")), "")
    m_c = re.search(r"/issues/(\d+)/comments$", endpoint)
    m_p = re.search(r"/issues/comments/(\d+)$", endpoint)
    if m_c:
        it, _ = find_issue(int(m_c.group(1)))
        c_nodes = ((it.get("comments") or {}).get("nodes")) or [] if it else []
        out = [{"id": c.get("id") or (500 + idx), "body": c.get("body", ""), "updated_at": c.get("updatedAt", ""), "user": {"login": ((c.get("author") or {}).get("login")) or "alice"}} for idx, c in enumerate(c_nodes)]
        print(json.dumps(out))
    elif m_p and "PATCH" in args:
        cid = int(m_p.group(1))
        body = ""
        for idx, tok in enumerate(args):
            if tok == "-f" and idx + 1 < len(args) and args[idx + 1].startswith("body="):
                body = args[idx + 1][5:]
        for it in all_issues():
            c_nodes = ((it.get("comments") or {}).get("nodes")) or []
            for idx_c, c in enumerate(c_nodes):
                if int(c.get("id") or (500 + idx_c)) == cid:
                    c["body"] = body
                    c["updatedAt"] = "2026-11-27T12:10:00Z"
        save()
        print(f"https://github.com/acme/demo/issues/42#issuecomment-{cid}")
    else:
        print(f"unexpected gh api args: {args}", file=sys.stderr)
        sys.exit(1)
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
        # Odd-parity 2-week sprints are 14 days normally, or 7 days in a 53-week ISO year (e.g., 2026-W53).
        self.assertIn(charts["sprintWindow"]["daysTotal"], (7, 14))
        self.assertEqual(len(charts["burndown"]["series"]), charts["sprintWindow"]["daysTotal"])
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
        self.assertIn("triage_drift", DASHBOARD_JS)
        self.assertIn("openDocDetail", DASHBOARD_JS)
        self.assertIn("toggleGithubCheckbox", DASHBOARD_JS)
        self.assertIn("updateGithubBoard", DASHBOARD_JS)
        self.assertIn("postGithubTaskNote", DASHBOARD_JS)
        self.assertIn("createGithubIssueAction", DASHBOARD_JS)
        self.assertIn("initFormValidationSync", DASHBOARD_JS)
        self.assertIn("restoreStateFromHash", DASHBOARD_JS)
        # Velocity draws merged PRs on the issue axis (the axis max includes them) with its own legend entry.
        velocity = DASHBOARD_JS.split("function buildVelocityChart", 1)[1].split("function buildWorkloadChart", 1)[0]
        self.assertIn("w.prsMerged || 0)));", velocity)
        self.assertIn("prLine", velocity)
        self.assertIn('tr("legendPrsMerged")', DASHBOARD_JS)
        # A deep link's board/specs state must be redrawn: the first renderAll() runs before the hash is read.
        restore = DASHBOARD_JS.split("function restoreStateFromHash", 1)[1].split("\n  }\n", 1)[0]
        self.assertIn('if (parts[0] === "board") renderBoard();', restore)
        self.assertIn('if (parts[0] === "specs") renderSpecs();', restore)
        self.assertIn("q-disclosure", DASHBOARD_CSS)
        self.assertIn(":user-invalid", DASHBOARD_CSS)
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

    def test_to_spec_ac_parsing_first_comments_multi_pr_index_headers_and_truncation(self):
        # Custom-ordered index.md columns (Delivery Status at col 4, Release at col 3).
        self._write_text("docs/requirements/index.md", (
            "# Requirements Index\n\n"
            "| ID | Priority | Title | Release | Delivery Status |\n"
            "|---|---|---|---|---|\n"
            "| [REQ-42](./reports/export.md) | P1 | CSV Export | v2.1.0 | Partly shipped |\n"
        ))
        # Add an unlinked spec exceeding maxRequirementLines (50) with missing design link.
        self._write_text("docs/requirements/reports/oversized.md", (
            "# REQ-88 Oversized Spec\n\n"
            "**Status:** Active\n"
            "**Design:** [Missing](../../designs/does-not-exist.md)\n\n"
            + "\n".join(f"Line {i}" for i in range(60)) + "\n"
        ))

        fake_payload = {
            "project": {"number": 7, "title": "Acme Board", "id": "PVT_7", "closed": False},
            "fields": [
                {"id": "F_ST", "name": "Status", "options": [{"id": "O1", "name": "In Progress"}, {"id": "O2", "name": "Todo"}, {"id": "O3", "name": "Done"}]},
            ],
            "openTotalCount": 250,  # Exceeds fetched -> must emit truncation warning!
            "closedTotalCount": 120,
            "graphqlOpen": [
                {
                    "number": 42,
                    "title": "CSV Export (multi-PR)",
                    "state": "OPEN",
                    "url": "https://github.com/acme/demo/issues/42",
                    "body": "Tracks REQ-42 without issue checkboxes (inherits from local spec).",
                    "author": {"login": "alice"},
                    "createdAt": "2026-11-10T00:00:00Z",
                    "updatedAt": "2026-11-26T10:00:00Z",
                    "closedAt": None,
                    "assignees": {"nodes": [{"login": "alice"}]},
                    "labels": {"nodes": [{"name": "enhancement", "color": "a2eeef"}]},
                    "subIssuesSummary": {"total": 0, "completed": 0},
                    # Status comment exists ONLY in firstComments (simulating >15 newer discussion comments).
                    "firstComments": {"nodes": [
                        {"id": "C1", "body": "<!-- task:status -->\n**Done:** Old comment patched in place", "createdAt": "2026-11-10T01:00:00Z", "updatedAt": "2026-11-26T09:00:00Z", "author": {"login": "alice"}},
                    ]},
                    "comments": {"nodes": [
                        {"id": "C20", "body": "Latest chatter comment", "createdAt": "2026-11-26T09:30:00Z", "updatedAt": "2026-11-26T09:30:00Z", "author": {"login": "bob"}},
                    ]},
                    "projectItems": {"nodes": [{"project": {"id": "PVT_7"}, "statusVal": {"name": "In Progress"}}]},
                },
                {
                    "number": 60,
                    "title": "To-Spec Numbered Criteria Feature",
                    "state": "OPEN",
                    "url": "https://github.com/acme/demo/issues/60",
                    "body": (
                        "## Problem Statement\nUsers need filtering.\n\n"
                        "## Acceptance Criteria\n"
                        "1. **AC-01**: Filter by status\n"
                        "2. **AC-02**: Persist filter in hash\n\n"
                        "## Out of Scope\nServer-side pagination.\n"
                    ),
                    "author": {"login": "bob"},
                    "createdAt": "2026-11-25T00:00:00Z",
                    "updatedAt": "2026-11-26T08:00:00Z",
                    "closedAt": None,
                    "assignees": {"nodes": []},
                    "labels": {"nodes": []},
                    "subIssuesSummary": {"total": 0, "completed": 0},
                    "comments": {"nodes": []},
                    "projectItems": {"nodes": []},  # Not on the board -> drift!
                },
            ],
            "graphqlClosed": [],
            "cliIssuesOpen": [],
            "cliIssuesClosed": [],
            "prsOpen": [
                {
                    "number": 102,
                    "title": "feat: csv export part 2",
                    "state": "OPEN",
                    "url": "https://github.com/acme/demo/pull/102",
                    "headRefName": "42-export-part2",
                    "isDraft": False,
                    "mergeable": "CONFLICTING",
                    "createdAt": "2026-11-25T00:00:00Z",
                    "updatedAt": "2026-11-26T10:00:00Z",
                    "mergedAt": None,
                    "author": {"login": "alice"},
                    "closingIssuesReferences": [{"number": 42}],
                    "statusCheckRollup": [],
                    "body": "## AC -> evidence\nCovers AC-01 and REQ-42 AC-02",
                }
            ],
            "prsMerged": [
                {
                    "number": 101,
                    "title": "feat: csv export part 1",
                    "state": "MERGED",
                    "url": "https://github.com/acme/demo/pull/101",
                    "headRefName": "42-export-part1",
                    "isDraft": False,
                    "mergeable": "MERGEABLE",
                    "createdAt": "2026-11-20T00:00:00Z",
                    "updatedAt": "2026-11-22T10:00:00Z",
                    "mergedAt": "2026-11-22T10:00:00Z",
                    "author": {"login": "alice"},
                    "closingIssuesReferences": [{"number": 42}],
                    "statusCheckRollup": [],
                    "body": "Refs #42",
                }
            ],
        }

        env = self._make_fake_gh(fake_payload)
        out = run_cli(["dashboard", "data"], self.repo, self.home, extra_env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        snap = json.loads(out.stdout)

        # Open truncation still warns; the closed one is replaced by the full closed-issue history.
        self.assertTrue(any("open issues truncated" in w for w in snap["warnings"]))
        self.assertFalse(any("closed issues truncated" in w for w in snap["warnings"]))
        self.assertEqual(snap["closedHistory"]["mode"], "full")

        # #42: inherits local spec ACs cleanly, retains firstComments status note, NOT falsely verifyPending because PR #102 is open.
        t42 = next(t for t in snap["tasks"] if t["number"] == 42)
        self.assertTrue(t42["acInheritedFromSpec"])
        self.assertFalse(t42["verifyPending"])
        self.assertIsNotNone(t42["latestStatusNote"])
        self.assertIn("Old comment patched in place", t42["latestStatusNote"]["body"])
        self.assertIn("AC-01", t42["acEvidenceRefs"])

        # #60: to-spec numbered ACs parsed as headings -> classified as medium tier (not small!), bodySummary extracted.
        t60 = next(t for t in snap["tasks"] if t["number"] == 60)
        self.assertEqual(t60["acceptanceCriteria"]["headingsCount"], 2)
        self.assertEqual(t60["tier"], "medium")
        self.assertTrue(t60["bodySummary"]["hasBody"])
        self.assertTrue(any(sec["key"] == "problem" for sec in t60["bodySummary"]["sections"]))

        # Header-driven index.md parsing worked on reordered columns.
        r42 = next(r for r in snap["specs"]["requirements"] if r["id"] == "REQ-42")
        self.assertEqual(r42["computedState"], "Partly shipped")
        self.assertEqual(r42["release"], "v2.1.0")

        # Drift engine detects PR conflict, off-board issue #60, oversized spec & missing design.
        drift_cats = {d["category"] for d in snap["drift"]["items"]}
        self.assertIn("pr_merge_conflict", drift_cats)
        self.assertIn("off_board_open_issue", drift_cats)
        self.assertIn("spec_hygiene", drift_cats)

    def test_build_epics_orders_groups_and_counts_unloaded_children(self):
        def task(num, state="OPEN", sub=(0, 0), subs=(), bucket="todo", updated="2026-12-01", **kw):
            return {
                "number": num, "title": f"T{num}", "state": state, "url": "", "bucket": bucket,
                "updatedAt": updated, "closedAt": "2026-12-02" if state == "CLOSED" else None,
                "subIssues": {"total": sub[1], "completed": sub[0]},
                "subIssuesList": [{"number": n, "title": f"T{n}", "state": st} for n, st in subs],
                **kw,
            }

        tasks = [
            # Idle open epic, newer; one child closed and not fetched, 18 children beyond the 20-node page.
            task(1, sub=(1, 20), subs=[(90, "CLOSED"), (11, "OPEN")], updated="2026-12-05"),
            task(11, bucket="todo"),
            # Open epic with a child in progress, older: still listed first.
            task(2, sub=(0, 1), subs=[(21, "OPEN")], updated="2026-11-01"),
            task(21, bucket="in_progress"),
            task(3, state="CLOSED", sub=(2, 2), subs=[(31, "CLOSED"), (32, "CLOSED")], bucket="completed"),
            task(4, sub=(0, 1), subs=[(41, "OPEN")], isWayfinder=True),
            task(5),
        ]
        epics = build_epics(tasks)
        self.assertEqual([e["number"] for e in epics], [2, 1, 3])
        e1 = next(e for e in epics if e["number"] == 1)
        self.assertEqual((e1["done"], e1["inProgress"], e1["todo"], e1["pct"]), (1, 0, 19, 5))
        self.assertEqual(e1["hiddenChildren"], 18)
        self.assertEqual([(c["number"], c["bucket"], c["fetched"]) for c in e1["children"]], [(11, "todo", True), (90, "completed", False)])
        self.assertEqual(epics[0]["inProgress"], 1)
        self.assertFalse(epics[2]["open"])

    def test_hierarchy_blocking_frontier_triage_projects_v2_and_scratch_tickets(self):
        # Add .out-of-scope rejection record and .scratch local tickets.
        self._write_text(".out-of-scope/graphql-proxy.md", "# GraphQL Caching Proxy\n\nRejected in #33.\n")
        self._write_text(".scratch/billing/issues/01-schema.md", "# 01: Billing schema\n\n**Status:** ready-for-agent\n**Blocked by:** None\n\n- [ ] Add migration\n")

        fake_payload = {
            "project": {"number": 7, "title": "Acme Board", "id": "PVT_7", "closed": False},
            "fields": [
                {"id": "F_ST", "name": "Status", "options": [{"id": "O1", "name": "In Progress"}, {"id": "O2", "name": "Todo"}, {"id": "O3", "name": "Done"}]},
                {"id": "F_SP", "name": "Sprint", "configuration": {"iterations": [{"id": "IT1", "title": "Iter 12", "startDate": "2026-11-23", "duration": 14}]}},
                {"id": "F_PR", "name": "Priority", "options": [{"id": "P1", "name": "P0"}]},
                {"id": "F_SD", "name": "Start date"},
                {"id": "F_TD", "name": "Target date"},
                {"id": "F_ES", "name": "Estimate"},
            ],
            "graphqlOpen": [
                {
                    "number": 200,
                    "title": "Epic: Multi-tenant auth",
                    "state": "OPEN",
                    "url": "https://github.com/acme/demo/issues/200",
                    "body": "Parent epic",
                    "author": {"login": "alice"},
                    "createdAt": "2026-11-20T00:00:00Z",
                    "updatedAt": "2026-11-26T00:00:00Z",
                    "closedAt": None,
                    "assignees": {"nodes": [{"login": "alice"}]},
                    "labels": {"nodes": [{"name": "enhancement", "color": "a2eeef"}]},
                    "subIssuesSummary": {"total": 2, "completed": 0},
                    "subIssues": {"nodes": [
                        {"number": 201, "title": "Child 1 (Frontier)", "state": "OPEN"},
                        {"number": 202, "title": "Child 2 (Blocked)", "state": "OPEN"},
                    ]},
                    "comments": {"nodes": []},
                    "projectItems": {"nodes": [{
                        "project": {"id": "PVT_7"},
                        "statusVal": {"name": "In Progress"},
                        "sprintVal": {"title": "Iter 12", "startDate": "2026-11-23", "duration": 14},
                        "priorityVal": {"name": "P0"},
                        "startDateVal": {"date": "2026-11-24"},
                        "targetDateVal": {"date": "2026-12-03"},
                        "estimateVal": {"number": 5},
                    }]},
                },
                {
                    "number": 201,
                    "title": "Child 1 (Frontier)",
                    "state": "OPEN",
                    "url": "https://github.com/acme/demo/issues/201",
                    "body": "Ready for agent",
                    "author": {"login": "alice"},
                    "milestone": {"number": 1, "title": "v1.0", "dueOn": "2026-12-05T00:00:00Z", "state": "OPEN"},
                    "createdAt": "2026-11-21T00:00:00Z",
                    "updatedAt": "2026-11-26T00:00:00Z",
                    "closedAt": None,
                    "parent": {"number": 200, "title": "Epic: Multi-tenant auth", "state": "OPEN"},
                    "assignees": {"nodes": []},
                    "labels": {"nodes": [{"name": "ready-for-agent", "color": "0e8a16"}]},
                    "subIssuesSummary": {"total": 0, "completed": 0},
                    "comments": {"nodes": []},
                    "projectItems": {"nodes": [{
                        "project": {"id": "PVT_7"},
                        "statusVal": {"name": "Todo"},
                        "sprintVal": {"title": "Iter 12", "startDate": "2026-11-23", "duration": 14},
                    }]},
                },
                {
                    "number": 202,
                    "title": "Child 2 (Blocked)",
                    "state": "OPEN",
                    "url": "https://github.com/acme/demo/issues/202",
                    "body": "## Blocked by\n- #201\n",
                    "author": {"login": "reporter1"},
                    "createdAt": "2026-11-22T00:00:00Z",
                    "updatedAt": "2026-11-26T00:00:00Z",
                    "closedAt": None,
                    "parent": {"number": 200, "title": "Epic: Multi-tenant auth", "state": "OPEN"},
                    "assignees": {"nodes": []},
                    "labels": {"nodes": [{"name": "needs-info", "color": "fbca04"}]},
                    "subIssuesSummary": {"total": 0, "completed": 0},
                    "comments": {"nodes": [
                        {"id": "T1", "body": "## Triage Notes\nNeed repro steps.", "createdAt": "2026-11-23T00:00:00Z", "updatedAt": "2026-11-23T00:00:00Z", "author": {"login": "maintainer"}},
                        {"id": "T2", "body": "Here are the exact steps!", "createdAt": "2026-11-24T00:00:00Z", "updatedAt": "2026-11-24T00:00:00Z", "author": {"login": "reporter1"}},
                    ]},
                    "projectItems": {"nodes": [{
                        "project": {"id": "PVT_7"},
                        "statusVal": {"name": "Todo"},
                        "sprintVal": {"title": "Iter 12", "startDate": "2026-11-23", "duration": 14},
                    }]},
                },
            ],
            "graphqlClosed": [],
            "cliIssuesOpen": [],
            "cliIssuesClosed": [],
            "prsOpen": [],
            "prsMerged": [],
        }

        env = self._make_fake_gh(fake_payload)
        out = run_cli(["dashboard", "data"], self.repo, self.home, extra_env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        snap = json.loads(out.stdout)

        t200 = next(t for t in snap["tasks"] if t["number"] == 200)
        t201 = next(t for t in snap["tasks"] if t["number"] == 201)
        t202 = next(t for t in snap["tasks"] if t["number"] == 202)

        # Projects v2 rich fields & real Gantt date sources.
        self.assertEqual(t200["priority"], "P0")
        self.assertEqual(t200["projectStartDate"], "2026-11-24")
        self.assertEqual(t200["projectTargetDate"], "2026-12-03")
        self.assertEqual(t200["projectEstimate"], 5)
        self.assertEqual(t201["milestone"]["title"], "v1.0")
        g200 = next(g for g in snap["charts"]["gantt"]["items"] if g["issueNumber"] == 200)
        g201 = next(g for g in snap["charts"]["gantt"]["items"] if g["issueNumber"] == 201)
        self.assertEqual(g200["dateSource"], "project-field")
        self.assertEqual(g201["dateSource"], "iteration")

        # Parent/Sub-issue & Blocking Frontier + Burndown deduplication (2 children, not 3!).
        self.assertTrue(t201["isFrontier"])
        self.assertFalse(t201["isBlocked"])
        self.assertTrue(t202["isBlocked"])
        self.assertFalse(t202["isFrontier"])
        self.assertEqual(t202["openBlockers"][0]["number"], 201)
        self.assertEqual(snap["charts"]["burndown"]["totalScope"], 2)

        # Epics roll-up: only issues with sub-issues, counts from subIssuesSummary, children enriched from tasks.
        self.assertEqual([e["number"] for e in snap["epics"]], [200])
        epic = snap["epics"][0]
        self.assertTrue(epic["open"])
        self.assertEqual((epic["done"], epic["total"], epic["pct"]), (0, 2, 0))
        self.assertEqual([c["number"] for c in epic["children"]], [201, 202])
        self.assertTrue(all(c["fetched"] for c in epic["children"]))
        self.assertEqual(epic["blocked"], 1)
        self.assertEqual(epic["hiddenChildren"], 0)

        # Triage intake queue + reporter replied detection + .out-of-scope + .scratch tickets.
        self.assertEqual(len(snap["triage"]["needsInfoReplied"]), 1)
        self.assertEqual(snap["triage"]["needsInfoReplied"][0]["number"], 202)
        self.assertEqual(len(snap["triage"]["readyForAgent"]), 1)
        self.assertEqual(snap["triage"]["readyForAgent"][0]["number"], 201)
        self.assertEqual(len(snap["triage"]["outOfScope"]), 1)
        self.assertEqual(len(snap["scratchTickets"]), 1)
        self.assertEqual(snap["scratchTickets"][0]["feature"], "billing")

    def test_live_server_doc_preview_todo_edit_and_guarded_github_writes(self):
        self._write_text(".out-of-scope/skip.md", "# Skipped Idea\n\nOut of scope.\n")
        fake_payload = {
            "project": {"number": 7, "title": "Acme Board", "id": "PVT_7", "closed": False},
            "fields": [
                {"id": "F_ST", "name": "Status", "options": [{"id": "O1", "name": "In Progress"}, {"id": "O2", "name": "Todo"}, {"id": "O3", "name": "Done"}]},
                {"id": "F_SP", "name": "Sprint", "options": [{"id": "SP1", "name": "Sprint 2026-W47-W48"}]},
            ],
            "graphqlOpen": [
                {
                    "number": 42,
                    "title": "CSV Export",
                    "state": "OPEN",
                    "url": "https://github.com/acme/demo/issues/42",
                    "body": "## Acceptance Criteria\n- [x] API ready\n- [ ] UI button\n",
                    "author": {"login": "alice"},
                    "createdAt": "2026-11-20T00:00:00Z",
                    "updatedAt": "2026-11-26T10:00:00Z",
                    "closedAt": None,
                    "assignees": {"nodes": [{"login": "alice"}]},
                    "labels": {"nodes": [{"name": "needs-triage", "color": "fbca04"}]},
                    "subIssuesSummary": {"total": 0, "completed": 0},
                    "comments": {"nodes": []},
                    "projectItems": {"nodes": [{"project": {"id": "PVT_7"}, "statusVal": {"name": "Todo"}, "sprintVal": None}]},
                }
            ],
            "graphqlClosed": [],
            "cliIssuesOpen": [],
            "cliIssuesClosed": [],
            "prsOpen": [],
            "prsMerged": [],
        }
        env = self._make_fake_gh(fake_payload)
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = env["PATH"]
        os.environ["DASH_FAKE_GH"] = env["DASH_FAKE_GH"]
        os.environ["QSTACK_EVENT_LOG"] = self.event_log
        self.addCleanup(lambda: (
            os.environ.__setitem__("PATH", old_path),
            os.environ.pop("DASH_FAKE_GH", None),
            os.environ.pop("QSTACK_EVENT_LOG", None),
        ))

        def start_srv():
            cfg = Config(cwd=self.repo)
            srv, url = start_dashboard_server(cfg, port=0, offline=False)
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            self.addCleanup(lambda: (srv.shutdown(), srv.server_close(), th.join(timeout=2)))
            with urllib.request.urlopen(url) as r:
                m = re.search(r'<script type="application/json" id="qstack-runtime-config">(.*?)</script>', r.read().decode("utf-8"))
                tok = json.loads(m.group(1))["token"]
            return url, tok

        def post(url, tok, route, body):
            req = urllib.request.Request(
                url + route.lstrip("/"),
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Qstack-Token": tok},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:
                return json.loads(resp.read().decode("utf-8"))

        # 1. With default allowGitHubWrites=false: /api/doc & /api/todos edit work, but /api/github/* is 403!
        url1, tok1 = start_srv()
        with urllib.request.urlopen(url1 + "api/doc?path=docs/designs/export.md") as resp:
            doc_data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(doc_data["ok"])
            self.assertIn("Architecture details", doc_data["doc"]["content"])
        with urllib.request.urlopen(url1 + "api/doc?path=.out-of-scope/skip.md") as resp:
            self.assertTrue(json.loads(resp.read().decode("utf-8"))["ok"])
        with self.assertRaises(urllib.error.HTTPError) as ctx_doc:
            urllib.request.urlopen(url1 + "api/doc?path=README.md")
        self.assertEqual(ctx_doc.exception.code, 403)

        added = post(url1, tok1, "/api/todos", {"action": "add", "text": "Original todo", "priority": "P2"})
        tid = added["item"]["id"]
        edited = post(url1, tok1, "/api/todos", {"action": "edit", "id": tid, "text": "Edited todo text", "priority": "P0", "ref": "#42"})
        self.assertEqual(edited["item"]["text"], "Edited todo text")
        self.assertEqual(edited["item"]["priority"], "P0")

        with self.assertRaises(urllib.error.HTTPError) as ctx_deny:
            post(url1, tok1, "/api/github/task/note", {"number": 42, "message": "Should be blocked"})
        self.assertEqual(ctx_deny.exception.code, 403)

        # 2. Enable dashboard.allowGitHubWrites: true in team config and verify all guarded GitHub writes!
        with open(os.path.join(self.repo, ".claude/qstack.json"), encoding="utf-8") as fh:
            cfg_json = json.load(fh)
        cfg_json["dashboard"]["allowGitHubWrites"] = True
        self._write_json(".claude/qstack.json", cfg_json)
        url2, tok2 = start_srv()

        # 2a. Missing expectedUpdatedAt returns 400; stale updatedAt CAS returns 409 Conflict!
        with self.assertRaises(urllib.error.HTTPError) as ctx_missing_cas:
            post(url2, tok2, "/api/github/checkbox/toggle", {
                "number": 42, "line": 3, "expectedText": "UI button", "checked": True,
            })
        self.assertEqual(ctx_missing_cas.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as ctx_cas:
            post(url2, tok2, "/api/github/checkbox/toggle", {
                "number": 42, "line": 3, "expectedText": "UI button", "checked": True,
                "expectedUpdatedAt": "2020-01-01T00:00:00Z",
            })
        self.assertEqual(ctx_cas.exception.code, 409)

        # 2b. Valid GitHub Issue AC checkbox toggle succeeds & updates snapshot!
        cb_ok = post(url2, tok2, "/api/github/checkbox/toggle", {
            "number": 42, "line": 3, "expectedText": "UI button", "checked": True,
            "expectedUpdatedAt": "2026-11-26T10:00:00Z",
        })
        self.assertTrue(cb_ok["ok"])
        t42 = next(t for t in cb_ok["snapshot"]["tasks"] if t["number"] == 42)
        self.assertEqual(t42["acceptanceCriteria"]["completed"], 2)
        # Checked without linked verify/PR evidence -> explicitly marked `declared` (manual attestation)!
        self.assertEqual(t42["acVerification"]["status"], "declared")
        self.assertEqual(t42["progressVerification"], "declared")

        # Record a FAILED `qstack verify` evidence referencing #42 -> MUST stay `declared` (never `evidenced`)!
        subprocess.run(["git", "add", ".claude/qstack.json", ".out-of-scope/skip.md"], cwd=self.repo, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-q", "-m", "chore: enable github writes"], cwd=self.repo, check=True, capture_output=True)
        fail_42 = run_cli(
            ["verify", "--kind", "test", "--summary", "Failed #42 AC tests", "--", sys.executable, "-c", "import sys; sys.exit(1)"],
            cwd=self.repo,
            home=self.home,
        )
        self.assertEqual(fail_42.returncode, 1)
        refreshed_fail = post(url2, tok2, "/api/refresh", {})
        t42_fail = next(t for t in refreshed_fail["snapshot"]["tasks"] if t["number"] == 42)
        self.assertEqual(t42_fail["acVerification"]["status"], "declared")
        self.assertFalse(t42_fail["acVerification"]["hasCleanVerify"])

        # Record clean passing `qstack verify` evidence referencing #42 -> acVerification upgrades to `evidenced`!
        ver_42 = run_cli(
            ["verify", "--kind", "test", "--summary", "Verified #42 AC tests", "--", sys.executable, "-c", "print('ok')"],
            cwd=self.repo,
            home=self.home,
        )
        self.assertEqual(ver_42.returncode, 0, ver_42.stdout + ver_42.stderr)
        refreshed = post(url2, tok2, "/api/refresh", {})
        t42_ev = next(t for t in refreshed["snapshot"]["tasks"] if t["number"] == 42)
        self.assertEqual(t42_ev["acVerification"]["status"], "evidenced")
        self.assertTrue(t42_ev["acVerification"]["hasCleanVerify"])
        self.assertEqual(t42_ev["progressVerification"], "evidenced")
        self.assertIn("acVerifEvidenced", DASHBOARD_JS)
        self.assertIn("acVerifDeclared", DASHBOARD_JS)

        # 2c. Board Status + Sprint update succeeds!
        bd_ok = post(url2, tok2, "/api/github/board/update", {"number": 42, "status": "In Progress", "sprint": "Sprint 2026-W47-W48"})
        self.assertTrue(bd_ok["ok"])
        t42 = next(t for t in bd_ok["snapshot"]["tasks"] if t["number"] == 42)
        self.assertEqual(t42["boardStatus"], "In Progress")
        self.assertEqual(t42["sprint"], "Sprint 2026-W47-W48")

        # 2d. Task Note & Milestone posting succeeds!
        note_ok = post(url2, tok2, "/api/github/task/note", {"number": 42, "message": "**Done:** Wired dashboard writes"})
        self.assertTrue(note_ok["ok"])
        t42 = next(t for t in note_ok["snapshot"]["tasks"] if t["number"] == 42)
        self.assertIn("Wired dashboard writes", t42["latestStatusNote"]["body"])

        # 2e. Triage Label transition succeeds & flag-like label is rejected with 400!
        lbl_ok = post(url2, tok2, "/api/github/issue/labels", {"number": 42, "add": ["ready-for-agent"], "remove": ["needs-triage"]})
        self.assertTrue(lbl_ok["ok"])
        t42 = next(t for t in lbl_ok["snapshot"]["tasks"] if t["number"] == 42)
        self.assertIn("ready-for-agent", [lb["name"] for lb in t42["labels"]])
        with self.assertRaises(urllib.error.HTTPError) as ctx_bad_lbl:
            post(url2, tok2, "/api/github/issue/labels", {"number": 42, "add": ["--evil-flag"]})
        self.assertEqual(ctx_bad_lbl.exception.code, 400)

        # 2f. Promoting local todo -> GitHub Issue creates issue #43 and marks local todo done with ref #43!
        cr_ok = post(url2, tok2, "/api/github/issue/create", {"title": "Promoted from local todo", "body": "- [ ] Verify", "labels": ["enhancement"], "todoId": tid})
        self.assertTrue(cr_ok["ok"])
        self.assertEqual(cr_ok["created"]["number"], 43)
        self.assertTrue(any(t["number"] == 43 for t in cr_ok["snapshot"]["tasks"]))
        todo_after = next(x for x in cr_ok["snapshot"]["todos"]["items"] if x["id"] == tid)
        self.assertTrue(todo_after["done"])
        self.assertEqual(todo_after["ref"], "#43")


if __name__ == "__main__":
    unittest.main()
