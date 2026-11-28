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
    # Determine OPEN vs CLOSED from -f state=...
    want_state = "OPEN"
    for i, tok in enumerate(args):
        if tok == "-f" and i + 1 < len(args) and args[i + 1].startswith("state="):
            want_state = args[i + 1].split("=", 1)[1].upper()
    nodes = [n for n in data.get("issues", []) if str(n.get("state", "OPEN")).upper() == want_state]
    emit({{
        "data": {{
            "repository": {{
                "issues": {{
                    "totalCount": len(nodes),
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
        cp = data["criticalPath"]
        self.assertEqual(cp["weightBasis"], "estimate")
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
        # #11 (P1 + deadline + critical path + unblocks 2 + ready-for-agent = 220) and #10 (conflict + inProgress = 160) lead;
        # #12, #13 (blocked), #14 (ready-for-human), #15 (wayfinder) are strictly excluded from candidates.
        self.assertNotIn(12, cand_nums)
        self.assertNotIn(13, cand_nums)
        self.assertNotIn(14, cand_nums)
        self.assertNotIn(15, cand_nums)
        self.assertEqual(cand_nums[:2], [11, 10])
        self.assertEqual(cand_nums[-1], 16)
        self.assertIn("unblocksTransitive", data["candidates"][0]["signals"])
        self.assertIn("prConflict", data["candidates"][1]["signals"])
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


if __name__ == "__main__":
    unittest.main()
