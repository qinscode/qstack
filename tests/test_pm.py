"""Tests for core `lib/project.py` and deterministic `qstack pm` CLI (v0.11.0).

Run: python3 -m unittest tests/test_pm.py -v
"""

import datetime
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
QSTACK = os.path.join(ROOT, "bin", "qstack")

if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _git(cwd, *args):
    return subprocess.run(
        [
            "git",
            "-c", "user.name=tester",
            "-c", "user.email=tester@example.com",
            "-c", "commit.gpgsign=false",
            *args,
        ],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


def _write_fake_gh(bindir, fixture_path, log_path):
    """Write a deterministic fake `gh` executable supporting GraphQL issues, PRs, projects, and mutation logs."""
    gh_path = os.path.join(bindir, "gh")
    script = f"""#!{sys.executable}
import json, os, sys

FIXTURE = {fixture_path!r}
LOG_PATH = {log_path!r}
args = sys.argv[1:]
with open(LOG_PATH, "a", encoding="utf-8") as lf:
    lf.write(json.dumps(args) + "\\n")

with open(FIXTURE, encoding="utf-8") as fh:
    data = json.load(fh)

def emit(obj, code=0):
    sys.stdout.write(json.dumps(obj))
    sys.exit(code)

if args[:2] == ["api", "user"]:
    sys.stdout.write(data.get("viewer", "alice") + "\\n")
    sys.exit(0)

if args[:2] == ["project", "view"]:
    emit(data.get("board", {{"number": 1, "title": "Main Board", "id": "PVT_1", "closed": False}}))

if args[:2] == ["project", "field-list"]:
    emit({{"fields": data.get("boardFields", [])}})

if args[:2] == ["project", "item-add"]:
    url = args[args.index("--url") + 1] if "--url" in args else ""
    num = url.rsplit("/", 1)[-1]
    emit({{"id": f"PVTI_added_{{num}}"}})

if args[:2] == ["project", "item-edit"]:
    emit({{"ok": True}})

if args[:2] == ["api", "graphql"]:
    query_str = ""
    want_state = None
    for i, tok in enumerate(args):
        if tok == "-f" and i + 1 < len(args):
            if args[i + 1].startswith("state="):
                want_state = args[i + 1].split("=", 1)[1].upper()
            elif args[i + 1].startswith("query="):
                query_str = args[i + 1].split("=", 1)[1]
    if want_state is None and "i_" in query_str:
        import re as _re
        by_num = {{int(n["number"]): n for n in data.get("issues", [])}}
        by_num.update({{int(k): v for k, v in (data.get("extraIssues") or {{}}).items()}})
        repo_out = {{}}
        for m in _re.finditer(r"(i_(\\d+)):\\s*issue\\(number:\\s*(\\d+)\\)", query_str):
            alias, n_str = m.group(1), m.group(3)
            node = by_num.get(int(n_str))
            if node:
                repo_out[alias] = {{
                    "number": int(node["number"]),
                    "title": node.get("title", ""),
                    "state": str(node.get("state", "OPEN")).upper(),
                }}
        emit({{"data": {{"repository": repo_out}}}})
    want_state = want_state or "OPEN"
    nodes = [n for n in data.get("issues", []) if str(n.get("state", "OPEN")).upper() == want_state]
    total_key = "openTotalCount" if want_state == "OPEN" else "closedTotalCount"
    total_cnt = data.get(total_key, len(nodes))
    emit({{
        "data": {{
            "repository": {{
                "issues": {{
                    "totalCount": total_cnt,
                    "pageInfo": {{"hasNextPage": False, "endCursor": None}},
                    "nodes": nodes,
                }}
            }}
        }}
    }})

if args[:2] == ["pr", "list"]:
    want = "open"
    if "--state" in args:
        want = args[args.index("--state") + 1].lower()
    prs = [p for p in data.get("prs", []) if str(p.get("state", "OPEN")).lower() == want]
    emit(prs)

if args[:2] == ["issue", "list"]:
    want = "open"
    if "--state" in args:
        want = args[args.index("--state") + 1].lower()
    nodes = [n for n in data.get("issues", []) if str(n.get("state", "OPEN")).lower() == want]
    emit(nodes)

if args[:2] == ["issue", "view"]:
    num_tok = next((a for a in args[2:] if a.isdigit()), None)
    inum = int(num_tok) if num_tok else 0
    state_map = data.get("issueViewState") or {{}}
    cur = state_map.get(str(inum)) or {{"assignees": [], "comments": []}}
    emit(cur)

if args[:2] == ["issue", "edit"]:
    num_tok = next((a for a in args[2:] if a.isdigit()), None)
    inum = int(num_tok) if num_tok else 0
    state_map = data.setdefault("issueViewState", {{}})
    cur = state_map.setdefault(str(inum), {{"assignees": [], "comments": []}})
    if "--add-assignee" in args:
        who = args[args.index("--add-assignee") + 1]
        if not any(a.get("login") == who for a in cur["assignees"]):
            cur["assignees"].append({{"login": who}})
    with open(FIXTURE, "w", encoding="utf-8") as wfh:
        json.dump(data, wfh)
    emit({{"ok": True}})

if args[:2] == ["issue", "comment"]:
    num_tok = next((a for a in args[2:] if a.isdigit()), None)
    inum = int(num_tok) if num_tok else 0
    body_txt = args[args.index("--body") + 1] if "--body" in args else ""
    state_map = data.setdefault("issueViewState", {{}})
    cur = state_map.setdefault(str(inum), {{"assignees": [], "comments": []}})
    race_claim = (data.get("injectRemoteRaceClaim") or {{}}).get(str(inum))
    if race_claim:
        cur["comments"].append(race_claim)
    cur["comments"].append({{
        "body": body_txt,
        "author": {{"login": data.get("viewer", "alice")}},
        "createdAt": "2026-11-28T12:00:00Z",
    }})
    with open(FIXTURE, "w", encoding="utf-8") as wfh:
        json.dump(data, wfh)
    emit({{"ok": True}})

sys.stderr.write("unexpected fake gh args: " + " ".join(args) + "\\n")
sys.exit(1)
"""
    with open(gh_path, "w", encoding="utf-8") as fh:
        fh.write(script)
    os.chmod(gh_path, os.stat(gh_path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return gh_path


def _iso_days_ago(days):
    dt = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    return dt.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _date_in_days(days):
    return (datetime.date.today() + datetime.timedelta(days=days)).isoformat()


def _mk_gql_issue(
    num,
    title,
    *,
    state="OPEN",
    body="",
    board_status="Todo",
    on_board=True,
    labels=None,
    assignees=None,
    priority=None,
    target_date=None,
    estimate=None,
    blocked_by=None,
    blocking=None,
    parent=None,
    sub_issues=None,
    created_days_ago=5,
    updated_days_ago=2,
):
    project_items = []
    if on_board:
        pitem = {
            "id": f"PVTI_{num}",
            "project": {"id": "PVT_1"},
            "statusVal": {"name": board_status} if board_status else {},
            "sprintVal": {},
            "priorityVal": {"name": priority} if priority else {},
            "startDateVal": {},
            "targetDateVal": {"date": target_date} if target_date else {},
            "estimateVal": {"number": estimate} if estimate is not None else {},
        }
        project_items.append(pitem)
    sub_list = sub_issues or []
    return {
        "number": num,
        "title": title,
        "state": state,
        "url": f"https://github.com/acme/widgets/issues/{num}",
        "body": body,
        "author": {"login": "reporter"},
        "createdAt": _iso_days_ago(created_days_ago),
        "updatedAt": _iso_days_ago(updated_days_ago),
        "closedAt": _iso_days_ago(1) if state == "CLOSED" else None,
        "milestone": None,
        "assignees": {"nodes": [{"login": a} for a in (assignees or [])]},
        "labels": {"nodes": [{"name": lb, "color": "cccccc"} for lb in (labels or [])]},
        "parent": parent,
        "subIssuesSummary": {
            "total": len(sub_list),
            "completed": sum(1 for s in sub_list if str(s.get("state", "")).upper() == "CLOSED"),
        },
        "subIssues": {"nodes": sub_list},
        "blockedBy": {"nodes": blocked_by or []},
        "blocking": {"nodes": blocking or []},
        "firstComments": {"nodes": []},
        "comments": {"nodes": []},
        "projectItems": {"nodes": project_items},
    }


class PmCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home")
        self.repo = os.path.join(self.tmp.name, "repo")
        self.origin = os.path.join(self.tmp.name, "origin.git")
        self.bindir = os.path.join(self.tmp.name, "bin")
        os.makedirs(os.path.join(self.home, ".claude"), exist_ok=True)
        os.makedirs(self.repo, exist_ok=True)
        os.makedirs(self.bindir, exist_ok=True)

        _git(self.tmp.name, "init", "--bare", "-q", self.origin)
        _git(self.repo, "init", "-q", "-b", "main")
        _git(self.repo, "remote", "add", "origin", self.origin)

        self.fixture_path = os.path.join(self.tmp.name, "gh_fixture.json")
        self.gh_log_path = os.path.join(self.tmp.name, "gh_calls.jsonl")
        self.event_log_path = os.path.join(self.tmp.name, "events.jsonl")
        _write_fake_gh(self.bindir, self.fixture_path, self.gh_log_path)

        self._write_fixture({"issues": [], "prs": [], "boardFields": self._default_board_fields()})
        self._write_json(
            ".claude/qstack.json",
            {
                "version": 1,
                "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
                "board": {"enabled": True, "number": 1, "statusField": "Status", "inProgress": "In Progress"},
                "spec": {
                    "large": {"requirementDir": "docs/requirements", "designDir": "docs/designs"},
                    "acceptanceIdFormats": ["#<issue> AC-nn"],
                },
                "pm": {"staleInProgressDays": 7, "staleBacklogDays": 30, "roadmapFile": "docs/ROADMAP.md"},
            },
        )
        self._write_text("docs/ROADMAP.md", "# Roadmap\n\n## Phase 1\n- [ ] Ship billing (#10)\n")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-q", "-m", "initial commit")
        _git(self.repo, "push", "-q", "-u", "origin", "main")

    def _default_board_fields(self):
        return [
            {
                "id": "F_STATUS",
                "name": "Status",
                "options": [
                    {"id": "OPT_TODO", "name": "Todo"},
                    {"id": "OPT_IP", "name": "In Progress"},
                    {"id": "OPT_DONE", "name": "Done"},
                ],
            },
            {"id": "F_PRIO", "name": "Priority", "options": [{"id": "P0", "name": "P0"}, {"id": "P1", "name": "P1"}]},
            {"id": "F_TARGET", "name": "Target date"},
            {"id": "F_EST", "name": "Estimate"},
        ]

    def _write_json(self, rel, obj):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, indent=2)

    def _write_text(self, rel, text):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)

    def _write_fixture(self, obj):
        with open(self.fixture_path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh)

    def _read_gh_calls(self):
        if not os.path.isfile(self.gh_log_path):
            return []
        with open(self.gh_log_path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def _run_qstack(self, args, cwd=None, with_fake_gh=True):
        env = dict(os.environ, HOME=self.home, QSTACK_USER_FILE="", QSTACK_EVENT_LOG=self.event_log_path)
        if with_fake_gh:
            env["PATH"] = self.bindir + os.pathsep + env.get("PATH", "/usr/bin:/bin")
        return subprocess.run(
            [sys.executable, "-I", QSTACK, *args],
            cwd=cwd or self.repo,
            env=env,
            capture_output=True,
            text=True,
        )

    def test_pm_graph_dag_critical_path_cycles_and_anomalies(self):
        # Graph: #1 -> #2 -> #4 (chain len 3), #1 -> #3 -> #4 (diamond), plus cycle #10 <-> #11,
        # plus closed parent anomaly #20 whose only child #21 is closed, plus dangling blocker #999 on #5.
        self._write_fixture({
            "boardFields": self._default_board_fields(),
            "issues": [
                _mk_gql_issue(1, "Core schema", estimate=2),
                _mk_gql_issue(2, "API layer", estimate=5, blocked_by=[{"number": 1, "title": "Core schema", "state": "OPEN"}]),
                _mk_gql_issue(3, "CLI wrapper", estimate=1, blocked_by=[{"number": 1, "title": "Core schema", "state": "OPEN"}]),
                _mk_gql_issue(4, "E2E checkout", estimate=3, blocked_by=[
                    {"number": 2, "title": "API layer", "state": "OPEN"},
                    {"number": 3, "title": "CLI wrapper", "state": "OPEN"},
                ]),
                _mk_gql_issue(5, "External wait", blocked_by=[{"number": 999, "title": "Missing", "state": "OPEN"}]),
                _mk_gql_issue(10, "Cycle A", blocked_by=[{"number": 11, "title": "Cycle B", "state": "OPEN"}]),
                _mk_gql_issue(11, "Cycle B", blocked_by=[{"number": 10, "title": "Cycle A", "state": "OPEN"}]),
                _mk_gql_issue(20, "Parent container", sub_issues=[{"number": 21, "title": "Child done", "state": "CLOSED"}]),
                _mk_gql_issue(21, "Child done", state="CLOSED", board_status="Done", parent={"number": 20, "title": "Parent container", "state": "OPEN"}),
            ],
            "prs": [],
        })

        res = self._run_qstack(["pm", "graph", "--json"])
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)

        self.assertTrue(data["hasCycles"])
        self.assertEqual(len(data["cycles"]), 1)
        self.assertEqual(data["cycles"][0]["nodes"], [10, 11])

        # --check must exit 1 when cycles exist.
        check_res = self._run_qstack(["pm", "graph", "--check"])
        self.assertEqual(check_res.returncode, 1)
        self.assertIn("#10 -> #11 -> #10", check_res.stdout)

        # Weighted critical path prefers #1 (2) -> #2 (5) -> #4 (3) = weight 10 over #3 (1).
        # Because #5 and #20 have no estimates while #1..#4 do, weightBasis transparently reports "mixed".
        cp = data["criticalPath"]
        self.assertEqual(cp["weightBasis"], "mixed")
        self.assertEqual(cp["estimatedNodes"], 4)
        self.assertEqual(cp["unestimatedNodes"], 2)
        self.assertEqual([n["number"] for n in cp["nodes"]], [1, 2, 4])
        self.assertEqual(cp["totalWeight"], 10.0)

        # #1 transitively unblocks 3 issues (#2, #3, #4).
        n1 = next(n for n in data["nodes"] if n["number"] == 1)
        self.assertEqual(n1["unblocksDirect"], 2)
        self.assertEqual(n1["unblocksTransitive"], 3)

        # Anomalies detect dangling blocker and parent with all children closed.
        anom_cats = {a["category"] for a in data["anomalies"]}
        self.assertIn("dangling_blocker", anom_cats)
        self.assertIn("parent_all_children_closed", anom_cats)

    def test_pm_trace_links_req_ac_test_pr_and_evidence(self):
        self._write_text(
            "docs/requirements/billing/11-28-invoices.md",
            "# REQ-42: Invoice Export\n\n"
            "**Issue:** #42\n"
            "**Status:** In Progress\n\n"
            "## Acceptance Criteria\n"
            "- [ ] AC-01: Export invoice CSV with UTF-8 header\n"
            "- [ ] AC-02: Escape commas and quotes per RFC-4180\n"
            "- [ ] AC-03: Reject empty date ranges with 400\n",
        )
        # Write a real test file covering AC-01 and AC-02 (leaving AC-03 untested),
        # plus an unrelated #99 AC-03 that must NOT cross-contaminate #42 AC-03!
        self._write_text(
            "tests/test_invoices.py",
            "def test_export_header():\n"
            "    # #42 AC-01\n"
            "    assert True\n\n"
            "def test_rfc4180():\n"
            "    # REQ-42 AC-02\n"
            "    assert True\n\n"
            "def test_other_issue():\n"
            "    # #99 AC-03\n"
            "    assert True\n",
        )
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-q", "-m", "add req and invoice tests")
        head_sha = _git(self.repo, "rev-parse", "HEAD").stdout.strip()

        # Record clean passing evidence referencing #42 AC-01.
        ev_res = self._run_qstack([
            "evidence", "record", "--kind", "test", "--status", "pass",
            "--sha", head_sha, "--summary", "Verified #42 AC-01 invoice header",
        ])
        self.assertEqual(ev_res.returncode, 0, ev_res.stderr)

        self._write_fixture({
            "boardFields": self._default_board_fields(),
            "issues": [
                _mk_gql_issue(42, "Invoice export", board_status="In Progress"),
            ],
            "prs": [
                {
                    "number": 108,
                    "title": "feat: invoice export",
                    "state": "OPEN",
                    "url": "https://github.com/acme/widgets/pull/108",
                    "headRefName": "42-invoice-export",
                    "isDraft": False,
                    "mergeable": "MERGEABLE",
                    "createdAt": _iso_days_ago(2),
                    "updatedAt": _iso_days_ago(1),
                    "mergedAt": None,
                    "author": {"login": "alice"},
                    "closingIssuesReferences": [{"number": 42}],
                    "statusCheckRollup": [{"conclusion": "SUCCESS"}],
                    "body": "## AC -> evidence\n- #42 AC-01\n- #42 AC-02\n",
                }
            ],
        })

        res = self._run_qstack(["pm", "trace", "--issue", "42", "--json"])
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["summary"]["tracedItems"], 1)
        self.assertEqual(data["summary"]["totalAcs"], 3)
        self.assertEqual(data["summary"]["testCoveragePct"], 67)

        acs = {a["acId"]: a for a in data["items"][0]["acs"]}
        self.assertEqual(acs["AC-01"]["coverageStatus"], "verified")
        self.assertEqual(acs["AC-01"]["tests"][0]["file"], "tests/test_invoices.py")
        self.assertEqual(acs["AC-02"]["coverageStatus"], "verified")
        self.assertEqual(acs["AC-02"]["tests"][0]["file"], "tests/test_invoices.py")
        # AC-03 must NOT match #99 AC-03!
        self.assertEqual(acs["AC-03"]["coverageStatus"], "untested")
        self.assertEqual(acs["AC-03"]["tests"], [])
        self.assertTrue(any(g["kind"] == "untested_ac" and g["acId"] == "AC-03" for g in data["gaps"]))

    def test_pm_next_ranking_excludes_blocked_and_ready_for_human(self):
        self._write_fixture({
            "boardFields": self._default_board_fields(),
            "issues": [
                # #10: open PR with conflict -> convergence tier 0 highest
                _mk_gql_issue(10, "Fix conflicting auth PR", board_status="In Progress"),
                # #11: P1 blocker unlocking #12 and #13
                _mk_gql_issue(11, "Build shared token parser", priority="P1", labels=["ready-for-agent"], target_date=_date_in_days(2)),
                # #12: blocked by #11 -> must NOT appear in candidates
                _mk_gql_issue(12, "Use token parser in API", priority="P0", blocked_by=[{"number": 11, "title": "Build shared token parser", "state": "OPEN"}]),
                # #13: blocked by #12 -> transitive downstream of #11
                _mk_gql_issue(13, "Use token parser in UI", blocked_by=[{"number": 12, "title": "Use token parser in API", "state": "OPEN"}]),
                # #14: ready-for-human -> must appear in escalations, NOT candidates
                _mk_gql_issue(14, "Sign enterprise DPA", priority="P0", labels=["ready-for-human"]),
                # #15: wayfinder decision ticket -> decisionFrontier, NOT candidates
                _mk_gql_issue(15, "Explore storage engine", labels=["wayfinder:grilling"]),
                # #16: low-priority ordinary todo
                _mk_gql_issue(16, "Polish footer alignment", priority="P3"),
            ],
            "prs": [
                {
                    "number": 55,
                    "title": "fix: auth flow",
                    "state": "OPEN",
                    "url": "https://github.com/acme/widgets/pull/55",
                    "headRefName": "10-fix-auth",
                    "isDraft": False,
                    "mergeable": "CONFLICTING",
                    "createdAt": _iso_days_ago(3),
                    "updatedAt": _iso_days_ago(1),
                    "mergedAt": None,
                    "author": {"login": "alice"},
                    "closingIssuesReferences": [{"number": 10}],
                    "statusCheckRollup": [{"conclusion": "SUCCESS"}],
                    "body": "Closes #10",
                }
            ],
        })

        res = self._run_qstack(["pm", "next", "--limit", "5", "--json"])
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)

        cand_nums = [c["number"] for c in data["candidates"]]
        # True layered Convergence-First: #10 (PR merge conflict, rankTier=0) STRICTLY outranks
        # #11 (Todo P1 + deadline + critical path + unblocks 2 + ready-for-agent, rankTier=2);
        # #12, #13 (blocked), #14 (ready-for-human), #15 (wayfinder) are strictly excluded from candidates.
        self.assertNotIn(12, cand_nums)
        self.assertNotIn(13, cand_nums)
        self.assertNotIn(14, cand_nums)
        self.assertNotIn(15, cand_nums)
        self.assertEqual(cand_nums[:2], [10, 11])
        self.assertEqual(cand_nums[-1], 16)
        self.assertEqual(data["candidates"][0]["rankTier"], 0)
        self.assertEqual(data["candidates"][0]["rankTierName"], "convergence")
        self.assertEqual(data["candidates"][1]["rankTier"], 2)
        self.assertIn("prConflict", data["candidates"][0]["signals"])
        self.assertIn("unblocksTransitive", data["candidates"][1]["signals"])
        self.assertEqual([d["number"] for d in data["decisionFrontier"]], [15])
        self.assertTrue(any(e["kind"] == "ready_for_human" and e["issueNumber"] == 14 for e in data["escalations"]))

    def test_pm_reconcile_dry_run_and_safe_mechanical_apply_guardrails(self):
        # Create a removable merged worktree and a closed-issue unchecked-spec drift + off-board open issue.
        wt_path = os.path.join(self.repo, ".worktree", "88-merged-cleanup")
        _git(self.repo, "worktree", "add", "-q", "-b", "88-merged-cleanup", wt_path, "origin/main")

        self._write_text(
            "docs/requirements/core/11-28-closed-drift.md",
            "# REQ-77: Closed Drift\n\n**Issue:** #77\n\n## Acceptance Criteria\n- [ ] AC-01: Must NOT be auto-checked\n",
        )
        _git(self.repo, "add", "docs/requirements/core/11-28-closed-drift.md")
        _git(self.repo, "commit", "-q", "-m", "add closed drift spec")
        _git(self.repo, "push", "-q", "origin", "main")

        self._write_fixture({
            "boardFields": self._default_board_fields(),
            "issues": [
                # Off-board open issue -> safe-mechanical
                _mk_gql_issue(31, "Off-board feature", on_board=False),
                # Closed issue with unchecked spec AC -> verify-required (MUST NEVER auto-edit)
                _mk_gql_issue(77, "Closed issue with unchecked spec", state="CLOSED", board_status="Done"),
                # Conflicting triage labels -> escalate-human (MUST NEVER auto-edit)
                _mk_gql_issue(90, "Conflicting triage", labels=["needs-triage", "ready-for-agent"]),
            ],
            "prs": [],
        })

        # 1. Default dry-run performs ZERO mutations.
        dry = self._run_qstack(["pm", "reconcile", "--json"])
        self.assertEqual(dry.returncode, 0, dry.stderr)
        dry_data = json.loads(dry.stdout)
        self.assertIsNone(dry_data["applied"])
        counts = dry_data["plan"]["countsByTier"]
        self.assertEqual(counts["safe-mechanical"], 2)  # off-board #31 + removable worktree
        self.assertGreaterEqual(counts["verify-required"], 1)  # closed #77 spec mismatch
        self.assertEqual(counts["escalate-human"], 1)  # triage label conflict #90
        self.assertTrue(os.path.isdir(wt_path))
        gh_before = self._read_gh_calls()
        self.assertFalse(any(c[:2] == ["project", "item-add"] for c in gh_before))

        # 2. --apply executes ONLY safe-mechanical (adds #31 to board as Todo + removes merged worktree),
        #    NEVER edits spec checkboxes or closes issues.
        applied = self._run_qstack(["pm", "reconcile", "--apply", "--json"])
        self.assertEqual(applied.returncode, 0, applied.stderr)
        app_data = json.loads(applied.stdout)
        self.assertEqual(len(app_data["applied"]["applied"]), 2)
        self.assertEqual(len(app_data["applied"]["failed"]), 0)
        self.assertFalse(os.path.isdir(wt_path))

        # Verify gh project item-add & item-edit were invoked for #31 with Todo option OPT_TODO (NOT In Progress!).
        gh_after = self._read_gh_calls()
        add_calls = [c for c in gh_after if c[:2] == ["project", "item-add"]]
        edit_calls = [c for c in gh_after if c[:2] == ["project", "item-edit"]]
        self.assertEqual(len(add_calls), 1)
        self.assertIn("issues/31", " ".join(add_calls[0]))
        self.assertEqual(len(edit_calls), 1)
        self.assertIn("OPT_TODO", edit_calls[0])

        # Verify spec file remained completely untouched (no silent AC check-off!).
        with open(os.path.join(self.repo, "docs/requirements/core/11-28-closed-drift.md"), encoding="utf-8") as fh:
            self.assertIn("- [ ] AC-01: Must NOT be auto-checked", fh.read())

        # Verify pm.reconcile event logged.
        with open(self.event_log_path, encoding="utf-8") as fh:
            events = [json.loads(line) for line in fh if line.strip()]
        self.assertTrue(any(e.get("event") == "pm.reconcile" and e["data"]["applied"] == 2 for e in events))

    def test_pm_status_risks_duplicates_offline_and_personal_config_guard(self):
        # Seed events.jsonl with 3 merged PRs where 2 failed first -> 33% first-pass merge rate (< 70%).
        now_iso = _iso_days_ago(0)
        with open(self.event_log_path, "w", encoding="utf-8") as fh:
            for pr_num, outcome in (
                (200, "merged"),
                (201, "failed"),
                (201, "merged"),
                (202, "failed"),
                (202, "merged"),
            ):
                fh.write(json.dumps({
                    "ts": now_iso,
                    "event": "merge_watch.result",
                    "repo": "acme/widgets",
                    "data": {"pr": pr_num, "outcome": outcome},
                }) + "\n")

        self._write_fixture({
            "boardFields": self._default_board_fields(),
            "issues": [
                _mk_gql_issue(1, "Export billing invoice CSV report", created_days_ago=45, updated_days_ago=40),
                _mk_gql_issue(2, "Export billing invoice CSV format", created_days_ago=10, updated_days_ago=3),
                _mk_gql_issue(3, "Stale active task", board_status="In Progress", created_days_ago=20, updated_days_ago=12),
            ],
            "prs": [],
        })

        res = self._run_qstack(["pm", "status", "--json"])
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["health"]["tasksOpen"], 3)
        self.assertEqual(len(data["backlog"]["staleOpenIssues"]), 1)
        self.assertEqual(data["backlog"]["staleOpenIssues"][0]["number"], 1)
        self.assertEqual(len(data["backlog"]["duplicateCandidates"]), 1)
        self.assertEqual(data["backlog"]["duplicateCandidates"][0]["issues"], [1, 2])
        self.assertTrue(data["backlog"]["duplicateCandidates"][0]["needsSemanticReview"])
        risk_kinds = {r["kind"] for r in data["risks"]}
        self.assertIn("stale_in_progress", risk_kinds)
        self.assertIn("high_merge_rework", risk_kinds)

        # Offline mode degrades cleanly with zero gh calls.
        offline_res = self._run_qstack(["pm", "status", "--offline", "--json"], with_fake_gh=False)
        self.assertEqual(offline_res.returncode, 0, offline_res.stderr)
        off_data = json.loads(offline_res.stdout)
        self.assertTrue(off_data["project"]["offline"])
        self.assertFalse(off_data["project"]["githubAvailable"])

        # Personal layer cannot override team `pm` section.
        self._write_json(".claude/qstack.local.json", {"pm": {"staleBacklogDays": 1}})
        cfg_res = self._run_qstack(["config"])
        self.assertEqual(cfg_res.returncode, 0)
        self.assertIn("'pm' is a team section", cfg_res.stderr)
        self.assertEqual(json.loads(cfg_res.stdout)["pm"]["staleBacklogDays"], 30)

        # Doctor validates invalid pm config.
        self._write_json(".claude/qstack.json", {"version": 1, "pm": {"staleBacklogDays": 0, "roadmapFile": "missing.md"}})
        doc_res = self._run_qstack(["doctor"])
        self.assertEqual(doc_res.returncode, 1)
        self.assertIn("FAIL  pm.staleBacklogDays", doc_res.stdout)
        self.assertIn("FAIL  pm.roadmapFile = missing.md", doc_res.stdout)

    def test_v0121_trace_strict_verification_boundary_matching_and_full_ledger(self):
        # Set up #4 (REQ-1) and #42 (REQ-12) so substring collisions (#4 in #42, REQ-1 in REQ-12, AC-1 in AC-12) are tested.
        self._write_text(
            "docs/requirements/core/01-auth.md",
            "# REQ-1: Small Auth\n\n**Issue:** #4\n\n## Acceptance Criteria\n- [x] AC-1: Manual checkbox only\n",
        )
        self._write_text(
            "docs/requirements/core/12-billing.md",
            "# REQ-12: Billing Export\n\n**Issue:** #42\n\n## Acceptance Criteria\n- [ ] AC-12: Export CSV\n",
        )
        self._write_text(
            "tests/test_boundary.py",
            "def test_auth():\n    # #4 AC-1\n    assert True\n\ndef test_billing():\n    # REQ-12 AC-12\n    assert True\n",
        )
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-q", "-m", "add boundary specs and tests")
        _git(self.repo, "checkout", "-q", "-b", "42-billing-export")

        # 1. Run real `qstack verify` with default summary (contains NO `#42`, only `issue: 42` from branch!).
        ver_res = self._run_qstack(["verify", "--kind", "test", "--", sys.executable, "-c", "print('ok')"])
        self.assertEqual(ver_res.returncode, 0, ver_res.stderr)

        # 2. Record manual self-reported review/test evidence for #4 (and 65 unrelated records to push #42 past recent[-60:]).
        man_res = self._run_qstack(["evidence", "record", "--kind", "test", "--summary", "Manual note for #4 AC-1"])
        self.assertEqual(man_res.returncode, 0, man_res.stderr)
        ev_file = os.path.join(self.repo, ".git", "qstack", "evidence.jsonl")
        head_sha = _git(self.repo, "rev-parse", "HEAD").stdout.strip()
        with open(ev_file, "a", encoding="utf-8") as fh:
            for idx in range(65):
                fh.write(json.dumps({
                    "ts": _iso_days_ago(0), "sha": head_sha, "kind": "lint", "status": "pass",
                    "source": "manual", "dirty": False, "summary": f"noise #{900 + idx}",
                }) + "\n")

        self._write_fixture({
            "boardFields": self._default_board_fields(),
            "issues": [
                # #4 has checked AC, manual evidence, and a merged PR with NO green checks -> MUST stay test-linked (NOT verified!).
                _mk_gql_issue(4, "Small Auth", board_status="Done", state="OPEN"),
                # #42 has real tool-verified `qstack verify` evidence (>65 entries back, matched by rec['issue']) -> verified!
                _mk_gql_issue(42, "Billing Export", board_status="In Progress", state="OPEN"),
            ],
            "prs": [
                {
                    "number": 200, "title": "feat: auth", "state": "MERGED",
                    "url": "https://github.com/acme/widgets/pull/200", "headRefName": "4-auth",
                    "isDraft": False, "mergeable": "MERGEABLE", "createdAt": _iso_days_ago(3),
                    "updatedAt": _iso_days_ago(2), "mergedAt": _iso_days_ago(1), "author": {"login": "alice"},
                    "closingIssuesReferences": [{"number": 4}], "statusCheckRollup": [],
                    "body": "Refs #42 AC-12",
                }
            ],
        })

        res = self._run_qstack(["pm", "trace", "--json"])
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        by_issue = {it["issueNumber"]: it for it in data["items"]}

        # #4 MUST NOT match #42's verify evidence, MUST NOT match AC-12 as AC-1, and manual evidence + checked box stays test-linked!
        it4 = by_issue[4]
        self.assertFalse(it4["toolVerifiedPass"])
        ac1 = it4["acs"][0]
        self.assertEqual(ac1["coverageStatus"], "test-linked")
        self.assertTrue(ac1["declared"])
        self.assertTrue(ac1["delivered"])
        self.assertEqual(ac1["prNumbers"], [])  # `AC-12` in PR body must NOT match `AC-1`!
        # Board is Done while issue state is OPEN -> must NOT emit false "issue is CLOSED" gap!
        self.assertFalse(any(g["kind"] == "unchecked_closed_ac" and g["issueNumber"] == 4 for g in data["gaps"]))

        # #42 MUST match its >60-record-old `qstack verify` default-summary record via rec['issue'] -> verified!
        it42 = by_issue[42]
        self.assertTrue(it42["toolVerifiedPass"])
        self.assertEqual(it42["acs"][0]["coverageStatus"], "verified")

    def test_v0121_eligibility_gate_layered_convergence_hold_paths_and_truncation(self):
        # Create an active autopilot run bound to a separate worktree for #60.
        wt_ap = os.path.join(self.repo, ".worktree", "60-active-ap")
        _git(self.repo, "worktree", "add", "-q", "-b", "60-active-ap", wt_ap, "origin/main")
        ap_start = self._run_qstack(
            ["autopilot", "start", "--goal", "Work #60", "--predicate", "done", "--issue", "60"],
            cwd=wt_ap,
        )
        self.assertEqual(ap_start.returncode, 0, ap_start.stderr)

        # Configure holdPaths + highRiskPaths on origin/main and explicit pm.staleInProgressDays=7 vs dashboard=14.
        self._write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "board": {"enabled": True, "number": 1, "statusField": "Status", "inProgress": "In Progress"},
            "merge": {"holdPaths": [r"^\.claude/"], "highRiskPaths": [r"^payments/"]},
            "dashboard": {"staleInProgressDays": 14},
            "pm": {"staleInProgressDays": 7, "staleBacklogDays": 30},
        })
        _git(self.repo, "add", ".claude/qstack.json")
        _git(self.repo, "commit", "-q", "-m", "chore: configure holdPaths and pm settings")
        _git(self.repo, "push", "-q", "origin", "main")

        self._write_fixture({
            "boardFields": self._default_board_fields(),
            "closedTotalCount": 200,  # Simulate closed truncation so body blocker #500 is resolved via extraIssues!
            "extraIssues": {
                "500": {"number": 500, "title": "Old closed blocker", "state": "CLOSED"},
            },
            "issues": [
                # #10: PR with merge conflict (score 160, Tier 0) MUST outrank stacked P1 #11 (score 285, Tier 2)!
                _mk_gql_issue(10, "Conflicting PR", board_status="In Progress"),
                # #11: Stacked P1 overdue critical path unlocking #12/#13/#14 + ready-for-agent + spec + old
                _mk_gql_issue(
                    11, "Stacked P1 task", priority="P1", labels=["ready-for-agent"],
                    target_date=_date_in_days(-2), created_days_ago=120,
                    body="## Acceptance Criteria\n- [ ] AC-01\n\n## Blocked by\n- #500\n",
                ),
                _mk_gql_issue(12, "Downstream 1", blocked_by=[{"number": 11, "title": "Stacked P1 task", "state": "OPEN"}]),
                _mk_gql_issue(13, "Downstream 2", blocked_by=[{"number": 12, "title": "Downstream 1", "state": "OPEN"}]),
                _mk_gql_issue(14, "Downstream 3", blocked_by=[{"number": 13, "title": "Downstream 2", "state": "OPEN"}]),
                # Eligibility Gate exclusions:
                _mk_gql_issue(20, "Waiting on user", priority="P0", labels=["needs-info"]),
                _mk_gql_issue(21, "Conflicting triage", priority="P0", labels=["ready-for-agent", "wontfix"]),
                _mk_gql_issue(22, "Explicit wontfix", priority="P0", labels=["wontfix"]),
                # #50: Partial prep PR merged (`Refs #50`) while AC is still unchecked -> must NOT be verifyPending!
                _mk_gql_issue(50, "Multi-PR feature", body="## Acceptance Criteria\n- [ ] AC-01: Remaining work\n"),
                # #60: Active autopilot run in another worktree -> excluded!
                _mk_gql_issue(60, "Autopilot owned elsewhere", priority="P0", board_status="In Progress"),
                # #70: Open PR touching holdPaths + highRiskPaths
                _mk_gql_issue(70, "Touches held and high-risk", board_status="In Progress"),
            ],
            "prs": [
                {
                    "number": 100, "title": "fix: conflict", "state": "OPEN",
                    "url": "https://github.com/acme/widgets/pull/100", "headRefName": "10-conflict",
                    "isDraft": False, "mergeable": "CONFLICTING", "createdAt": _iso_days_ago(2),
                    "updatedAt": _iso_days_ago(1), "mergedAt": None, "author": {"login": "alice"},
                    "closingIssuesReferences": [{"number": 10}], "statusCheckRollup": [{"conclusion": "SUCCESS"}],
                    "body": "Closes #10", "files": [{"path": "src/a.py"}],
                },
                {
                    "number": 150, "title": "chore: prep for #50", "state": "MERGED",
                    "url": "https://github.com/acme/widgets/pull/150", "headRefName": "50-prep",
                    "isDraft": False, "mergeable": "MERGEABLE", "createdAt": _iso_days_ago(3),
                    "updatedAt": _iso_days_ago(2), "mergedAt": _iso_days_ago(1), "author": {"login": "alice"},
                    "closingIssuesReferences": [], "statusCheckRollup": [{"conclusion": "SUCCESS"}],
                    "body": "Refs #50 preparatory refactor", "files": [{"path": "src/prep.py"}],
                },
                {
                    "number": 170, "title": "feat: policy & payments", "state": "OPEN",
                    "url": "https://github.com/acme/widgets/pull/170", "headRefName": "70-risky",
                    "isDraft": False, "mergeable": "MERGEABLE", "createdAt": _iso_days_ago(2),
                    "updatedAt": _iso_days_ago(1), "mergedAt": None, "author": {"login": "alice"},
                    "closingIssuesReferences": [{"number": 70}], "statusCheckRollup": [{"conclusion": "SUCCESS"}],
                    "body": "Closes #70",
                    "files": [{"path": ".claude/qstack.json"}, {"path": "payments/charge.py"}],
                },
            ],
        })

        # Verify resolve_pm_setting honors explicit pm.staleInProgressDays=7 over dashboard=14!
        from lib.config import Config
        from lib.project import resolve_pm_setting
        self.assertEqual(resolve_pm_setting(Config(cwd=self.repo), "staleInProgressDays", 7), 7)

        nxt = json.loads(self._run_qstack(["pm", "next", "--limit", "10", "--json"]).stdout)
        cand_nums = [c["number"] for c in nxt["candidates"]]
        # #11 was NOT falsely blocked by old closed body blocker #500 (resolved via GraphQL batch)!
        self.assertIn(11, cand_nums)
        # #10 (Tier 0, score 160) STRICTLY beats #11 (Tier 2, score 285)!
        c10 = next(c for c in nxt["candidates"] if c["number"] == 10)
        c11 = next(c for c in nxt["candidates"] if c["number"] == 11)
        self.assertEqual(c10["rankTier"], 0)
        self.assertEqual(c11["rankTier"], 2)
        self.assertGreater(c11["score"], c10["score"])
        self.assertLess(cand_nums.index(10), cand_nums.index(11))

        # #20 (needs-info waiting), #21 (conflict), #22 (wontfix), #60 (active autopilot) MUST be excluded!
        for ex_num in (20, 21, 22, 60):
            self.assertNotIn(ex_num, cand_nums)
        ex_reasons = {e["number"]: e["reason"] for e in nxt["excluded"]}
        self.assertEqual(ex_reasons[20], "waiting_for_reporter")
        self.assertEqual(ex_reasons[21], "triage_label_conflict")
        self.assertEqual(ex_reasons[22], "wontfix")
        self.assertEqual(ex_reasons[60], "active_autopilot_run")

        # #50 must NOT get verifyPending (+95) from preparatory Refs-only PR #150!
        c50 = next(c for c in nxt["candidates"] if c["number"] == 50)
        self.assertNotIn("verifyPending", c50["signals"])
        self.assertEqual(c50["rankTier"], 2)

        # Deterministic escalations for triage conflict, holdPaths, and highRiskPaths!
        esc_kinds = {e["kind"] for e in nxt["escalations"]}
        self.assertIn("triage_label_conflict", esc_kinds)
        self.assertIn("pr_hold_path", esc_kinds)
        self.assertIn("pr_high_risk_path", esc_kinds)

        # Graph reports truncation flag cleanly.
        gr = json.loads(self._run_qstack(["pm", "graph", "--json"]).stdout)
        self.assertTrue(gr["truncated"])

    def test_v0121_reconcile_plan_digest_and_scoped_worktree_execution(self):
        wt1 = os.path.join(self.repo, ".worktree", "91-planned")
        wt2 = os.path.join(self.repo, ".worktree", "92-unplanned")
        _git(self.repo, "worktree", "add", "-q", "-b", "91-planned", wt1, "origin/main")
        _git(self.repo, "worktree", "add", "-q", "-b", "92-unplanned", wt2, "origin/main")

        dry = json.loads(self._run_qstack(["pm", "reconcile", "--json"]).stdout)
        digest = dry["plan"]["planDigest"]
        self.assertEqual(len(digest), 16)

        # Wrong --plan-digest refuses to apply (fail closed, both worktrees stay intact).
        bad = self._run_qstack(["pm", "reconcile", "--apply", "--plan-digest", "0000000000000000", "--json"])
        self.assertEqual(bad.returncode, 1)
        self.assertIn("drifted", bad.stdout)
        self.assertTrue(os.path.isdir(wt1))
        self.assertTrue(os.path.isdir(wt2))

        # Scoped apply_reconcile_plan removes ONLY the worktree present in the plan, leaving wt2 untouched!
        from lib.config import Config
        from lib.pm import apply_reconcile_plan
        from lib.project import collect_project_state

        cfg = Config(cwd=self.repo)
        state = collect_project_state(cfg, offline=True)
        scoped_items = [
            it for it in dry["plan"]["items"]
            if it["category"] == "removable_worktree" and os.path.realpath(it["meta"]["path"]) == os.path.realpath(wt1)
        ]
        self.assertEqual(len(scoped_items), 1)
        scoped_plan = {"items": scoped_items}
        res = apply_reconcile_plan(cfg, state, scoped_plan, only={"worktree"})
        self.assertEqual(len(res["applied"]), 1)
        self.assertEqual(res["applied"][0]["id"], scoped_items[0]["id"])
        self.assertFalse(os.path.isdir(wt1))
        self.assertTrue(os.path.isdir(wt2))  # Unplanned removable worktree was NOT swept!

    def test_v0130_pm_brief_single_fetch_trusted_autonomy_ceiling_and_doctor(self):
        self._write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "board": {"enabled": True, "number": 1, "statusField": "Status", "inProgress": "In Progress"},
            "pm": {
                "staleInProgressDays": 7,
                "staleBacklogDays": 30,
                "maxMode": "assisted",
                "maxConcurrentTasks": 2,
                "autoReconcile": False,
            },
        })
        _git(self.repo, "add", ".claude/qstack.json")
        _git(self.repo, "commit", "-q", "-m", "chore: set trusted pm.maxMode=assisted")
        _git(self.repo, "push", "-q", "origin", "main")

        # Personal layer requesting `autonomous` is clamped to trusted `assisted`!
        self._write_json(".claude/qstack.local.json", {"autonomy": {"pmMode": "autonomous"}})
        cfg_res = self._run_qstack(["config"])
        self.assertEqual(cfg_res.returncode, 0, cfg_res.stderr)
        self.assertIn("clamped from 'autonomous' to 'assisted'", cfg_res.stderr)
        self.assertEqual(json.loads(cfg_res.stdout)["autonomy"]["pmMode"], "assisted")

        # Feature worktree weakening pm.maxMode to `autonomous` CANNOT bypass origin/main ceiling!
        wt = os.path.join(self.repo, ".worktree", "80-weaken")
        _git(self.repo, "worktree", "add", "-q", "-b", "80-weaken", wt, "origin/main")
        self._write_json(os.path.relpath(os.path.join(wt, ".claude/qstack.json"), self.repo), {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "board": {"enabled": True, "number": 1, "statusField": "Status", "inProgress": "In Progress"},
            "pm": {"maxMode": "autonomous", "maxConcurrentTasks": 9, "autoReconcile": True},
        })

        self._write_fixture({
            "boardFields": self._default_board_fields(),
            "issues": [_mk_gql_issue(10, "Ship API", priority="P1", body="## Acceptance Criteria\n- [ ] AC-01\n")],
            "prs": [],
        })
        if os.path.isfile(self.gh_log_path):
            os.unlink(self.gh_log_path)

        brief_res = self._run_qstack(["pm", "brief", "--mode", "autonomous", "--json"], cwd=wt)
        self.assertEqual(brief_res.returncode, 0, brief_res.stderr)
        brief = json.loads(brief_res.stdout)
        # Single-fetch guarantee: exactly 2 GraphQL issue queries (open + closed), NOT 4x!
        gql_calls = [c for c in self._read_gh_calls() if c[:2] == ["api", "graphql"]]
        self.assertEqual(len(gql_calls), 2)
        # Trusted ceiling from origin/main enforced!
        self.assertEqual(brief["policy"]["effectiveMode"], "assisted")
        self.assertEqual(brief["policy"]["teamMaxMode"], "assisted")
        self.assertTrue(brief["policy"]["clamped"])
        self.assertEqual(brief["policy"]["maxConcurrentTasks"], 2)
        self.assertFalse(brief["policy"]["autoReconcile"])
        for key in ("status", "graph", "trace", "next", "reconcile", "claims"):
            self.assertIn(key, brief)

        # `session-context` keeps boolean On/Off clean (pmMode must NOT appear under Off!).
        ctx = self._run_qstack(["session-context"])
        self.assertEqual(ctx.returncode, 0, ctx.stderr)
        self.assertNotIn("pmMode", ctx.stdout)

        # Doctor validates invalid v0.13.0 pm & autonomy.pmMode settings.
        self._write_json(".claude/qstack.json", {
            "version": 1,
            "pm": {"maxMode": "yolo", "maxConcurrentTasks": 0, "autoReconcile": "yes", "requireApprovalFor": ["bogus_signal"]},
        })
        self._write_json(".claude/qstack.local.json", {"autonomy": {"pmMode": "invalid"}})
        doc = self._run_qstack(["doctor"])
        self.assertEqual(doc.returncode, 1)
        self.assertIn("FAIL  autonomy.pmMode", doc.stdout)
        self.assertIn("FAIL  pm.maxMode", doc.stdout)
        self.assertIn("FAIL  pm.maxConcurrentTasks", doc.stdout)
        self.assertIn("FAIL  pm.autoReconcile", doc.stdout)
        self.assertIn("FAIL  pm.requireApprovalFor", doc.stdout)

    def test_v0130_two_layer_claims_concurrency_cap_heartbeat_release_and_autopilot_sync(self):
        self._write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "board": {"enabled": True, "number": 1, "statusField": "Status", "inProgress": "In Progress"},
            "pm": {"maxMode": "supervised", "maxConcurrentTasks": 1, "claimTtlMinutes": 30},
        })
        _git(self.repo, "add", ".claude/qstack.json")
        _git(self.repo, "commit", "-q", "-m", "chore: enable pm claims cap=1")
        _git(self.repo, "push", "-q", "origin", "main")

        self._write_fixture({
            "boardFields": self._default_board_fields(),
            "issues": [
                _mk_gql_issue(10, "Task 10", priority="P1", body="## Acceptance Criteria\n- [ ] AC-01\n"),
                _mk_gql_issue(11, "Task 11", priority="P2", body="## Acceptance Criteria\n- [ ] AC-01\n"),
                _mk_gql_issue(12, "Task 12", priority="P2", body="## Acceptance Criteria\n- [ ] AC-01\n"),
            ],
            "prs": [],
        })

        # 1. Worker A claims #10 -> succeeds; Worker B claiming #10 fails; capacity=1 blocks #11!
        c10 = self._run_qstack(["pm", "claim", "10", "--agent-id", "worker-a", "--json"])
        self.assertEqual(c10.returncode, 0, c10.stderr)
        cl_data = json.loads(c10.stdout)["claim"]
        self.assertEqual(cl_data["issue"], 10)
        self.assertEqual(cl_data["agentId"], "worker-a")

        self.assertEqual(self._run_qstack(["pm", "claim", "10", "--agent-id", "worker-b"]).returncode, 1)
        cap_hit = self._run_qstack(["pm", "claim", "11", "--agent-id", "worker-b"])
        self.assertEqual(cap_hit.returncode, 1)
        self.assertIn("maxConcurrentTasks (1) reached", cap_hit.stderr)

        # `pm next` for worker-b excludes #10 (`claimed_by_other_agent`); worker-a and `--include-claimed` still see it!
        nxt_b = json.loads(self._run_qstack(["pm", "next", "--agent-id", "worker-b", "--json"]).stdout)
        self.assertNotIn(10, [c["number"] for c in nxt_b["candidates"]])
        self.assertTrue(any(e["number"] == 10 and e["reason"] == "claimed_by_other_agent" for e in nxt_b["excluded"]))
        nxt_a = json.loads(self._run_qstack(["pm", "next", "--agent-id", "worker-a", "--json"]).stdout)
        self.assertIn(10, [c["number"] for c in nxt_a["candidates"]])

        # 2. Heartbeat extends lease & increments revision; wrong agent rejected.
        self.assertEqual(self._run_qstack(["pm", "heartbeat", "10", "--agent-id", "worker-b"]).returncode, 1)
        hb = self._run_qstack(["pm", "heartbeat", "10", "--agent-id", "worker-a", "--ttl-minutes", "90", "--json"])
        self.assertEqual(hb.returncode, 0, hb.stderr)
        self.assertEqual(json.loads(hb.stdout)["claim"]["revision"], 2)

        # 3. Autopilot tick refreshes local claim heartbeat and finish releases the claim!
        wt_ap = os.path.join(self.repo, ".worktree", "10-ap")
        _git(self.repo, "worktree", "add", "-q", "-b", "10-ap", wt_ap, "origin/main")
        self.assertEqual(self._run_qstack(["pm", "release", "10", "--agent-id", "worker-a"]).returncode, 0)
        self.assertEqual(self._run_qstack(["pm", "claim", "10"], cwd=wt_ap).returncode, 0)
        self.assertEqual(
            self._run_qstack(["autopilot", "start", "--goal", "Ship #10", "--predicate", "ok", "--issue", "10"], cwd=wt_ap).returncode,
            0,
        )
        self.assertEqual(
            self._run_qstack(["autopilot", "tick", "--summary", "step", "--outcome", "verified", "--evidence", "ok", "--predicate-met"], cwd=wt_ap).returncode,
            0,
        )
        claims_mid = json.loads(self._run_qstack(["pm", "claims", "--json"]).stdout)
        self.assertEqual(claims_mid["claims"][0]["revision"], 2)
        self.assertEqual(
            self._run_qstack(["autopilot", "finish", "--outcome", "completed", "--summary", "done"], cwd=wt_ap).returncode,
            0,
        )
        claims_after = json.loads(self._run_qstack(["pm", "claims", "--json"]).stdout)
        self.assertEqual(claims_after["activeCount"], 0)

        # 4. Two-layer `--sync-github` claim succeeds with read-back verification, and rolls back on concurrent remote race!
        sync_ok = self._run_qstack(["pm", "claim", "11", "--agent-id", "worker-local", "--sync-github", "--json"])
        self.assertEqual(sync_ok.returncode, 0, sync_ok.stderr)
        self.assertTrue(json.loads(sync_ok.stdout)["claim"]["remoteSynced"])
        self.assertEqual(self._run_qstack(["pm", "release", "11", "--agent-id", "worker-local"]).returncode, 0)

        # Inject a concurrent earlier remote claim that appears during comment/read-back -> must fail & roll back local lease!
        future_exp = _iso_days_ago(-2)
        earlier_ts = _iso_days_ago(1)
        self._write_fixture({
            "boardFields": self._default_board_fields(),
            "issues": [_mk_gql_issue(12, "Task 12", priority="P2")],
            "prs": [],
            "injectRemoteRaceClaim": {
                "12": {
                    "body": f'<!-- pm:claim {{"agentId":"cloud-bot","claimedAt":"{earlier_ts}","expiresAt":"{future_exp}","issue":12,"viewer":"bob"}} -->',
                    "author": {"login": "bob"},
                    "createdAt": earlier_ts,
                }
            },
        })
        race = self._run_qstack(["pm", "claim", "12", "--agent-id", "worker-local", "--sync-github"])
        self.assertEqual(race.returncode, 1)
        self.assertIn("concurrent remote claim detected", race.stderr)
        # Local claim was rolled back cleanly!
        self.assertEqual(json.loads(self._run_qstack(["pm", "claims", "--json"]).stdout)["activeCount"], 0)

    def test_v0130_pm_cycle_tiered_dispatch_approval_blockers_and_guarded_reconcile(self):
        self._write_json(".claude/qstack.json", {
            "version": 1,
            "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
            "board": {"enabled": True, "number": 1, "statusField": "Status", "inProgress": "In Progress"},
            "pm": {
                "maxMode": "supervised",
                "maxConcurrentTasks": 1,
                "autoReconcile": False,
                "requireApprovalFor": ["dependency_cycle", "missing_spec", "hold_paths"],
            },
        })
        _git(self.repo, "add", ".claude/qstack.json")
        _git(self.repo, "commit", "-q", "-m", "chore: supervised pm cycle config")
        _git(self.repo, "push", "-q", "origin", "main")
        self._write_json(".claude/qstack.local.json", {"autonomy": {"pmMode": "supervised"}})

        # 1. Dependency cycle triggers `escalate` in supervised mode!
        self._write_fixture({
            "boardFields": self._default_board_fields(),
            "issues": [
                _mk_gql_issue(1, "Cycle A", blocked_by=[{"number": 2, "title": "Cycle B", "state": "OPEN"}]),
                _mk_gql_issue(2, "Cycle B", blocked_by=[{"number": 1, "title": "Cycle A", "state": "OPEN"}]),
                _mk_gql_issue(3, "Ready with spec", priority="P1", body="## Acceptance Criteria\n- [ ] AC-01\n"),
            ],
            "prs": [],
        })
        cyc_esc = json.loads(self._run_qstack(["pm", "cycle", "--json"]).stdout)
        self.assertEqual(cyc_esc["action"], "escalate")
        self.assertTrue(any(b["signal"] == "dependency_cycle" for b in cyc_esc["approvalBlockers"]))

        # 2. Advisory mode returns `advise` and skips `--apply-reconcile`; assisted returns `recommend`.
        self._write_fixture({
            "boardFields": self._default_board_fields(),
            "issues": [
                _mk_gql_issue(3, "Ready with spec", priority="P1", labels=["ready-for-agent"], body="## Acceptance Criteria\n- [ ] AC-01\n"),
                _mk_gql_issue(4, "No spec yet", priority="P0", target_date=_date_in_days(-1)),
            ],
            "prs": [],
        })
        adv = json.loads(self._run_qstack(["pm", "cycle", "--mode", "advisory", "--apply-reconcile", "--json"]).stdout)
        self.assertEqual(adv["action"], "advise")
        self.assertIn("forbids mutations", adv["reconcile"]["skippedReason"])

        asst = json.loads(self._run_qstack(["pm", "cycle", "--mode", "assisted", "--json"]).stdout)
        self.assertEqual(asst["action"], "recommend")

        # 3. Supervised mode escalates when top candidate (#4, P0) has `missing_spec`!
        ms = json.loads(self._run_qstack(["pm", "cycle", "--json"]).stdout)
        self.assertEqual(ms["action"], "escalate")
        self.assertTrue(any(b["signal"] == "missing_spec" and b["issueNumber"] == 4 for b in ms["approvalBlockers"]))

        # 4. Once top candidate has spec/ACs, supervised `cycle --claim --apply-reconcile` skips reconcile
        #    (trusted autoReconcile=false), dispatches #3, claims it, and next cycle reports `at_capacity`!
        self._write_fixture({
            "boardFields": self._default_board_fields(),
            "issues": [
                _mk_gql_issue(3, "Ready with spec", priority="P1", labels=["ready-for-agent"], body="## Acceptance Criteria\n- [ ] AC-01\n"),
            ],
            "prs": [],
        })
        disp = json.loads(self._run_qstack(["pm", "cycle", "--claim", "--apply-reconcile", "--agent-id", "pm-bot", "--json"]).stdout)
        self.assertEqual(disp["action"], "dispatch")
        self.assertEqual([c["number"] for c in disp["selected"]], [3])
        self.assertEqual(len(disp["claimed"]), 1)
        self.assertEqual(disp["claimed"][0]["claim"]["issue"], 3)
        self.assertIn("autoReconcile is false", disp["reconcile"]["skippedReason"])

        cap = json.loads(self._run_qstack(["pm", "cycle", "--agent-id", "pm-bot-2", "--json"]).stdout)
        self.assertEqual(cap["action"], "at_capacity")
        self.assertEqual(cap["capacity"]["availableSlots"], 0)


if __name__ == "__main__":
    unittest.main()
