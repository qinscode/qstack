"""Tests for the dashboard's cached closed-issue and merged-PR histories (`dashboard_lib/closed_history.py`)."""

import datetime
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
DASHBOARD_PLUGIN_ROOT = os.path.join(ROOT, "plugins", "qstack-dashboard")
for _p in (ROOT, DASHBOARD_PLUGIN_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from dashboard_lib import closed_history  # noqa: E402
from dashboard_lib.dashboard_data import _build_velocity_and_heatmap, build_epics  # noqa: E402

REPO = "acme/demo"
T0 = datetime.datetime(2026, 12, 1, 9, 0, tzinfo=datetime.timezone.utc)


def read_cache(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def node(num, closed="2026-11-20T00:00:00Z", sub=(0, 0), subs=()):
    return {
        "number": num,
        "title": f"Issue {num}",
        "url": f"https://github.com/{REPO}/issues/{num}",
        "createdAt": "2026-11-01T00:00:00Z",
        "closedAt": closed,
        "updatedAt": closed,
        "subIssuesSummary": {"total": sub[1], "completed": sub[0]},
        "subIssues": {"nodes": [{"number": n, "title": f"Issue {n}", "state": "CLOSED"} for n in subs]},
        "parent": None,
    }


class FakeGh:
    """Stands in for `run_cmd`: serves pages of closed issues and records each call's variables."""

    def __init__(self, pages=None, fail=False, conn="issues"):
        self.pages = pages or [[]]
        self.fail = fail
        self.conn = conn
        self.calls = []

    def __call__(self, argv, cwd=None, input_text=None):
        gvars = {}
        for i, tok in enumerate(argv):
            if tok in ("-f", "-F") and i + 1 < len(argv) and "=" in argv[i + 1]:
                k, v = argv[i + 1].split("=", 1)
                gvars[k] = v
        self.calls.append(gvars)
        if self.fail:
            return subprocess.CompletedProcess(argv, 1, "", "HTTP 502: Bad Gateway")
        page_idx = int(gvars["after"]) if "after" in gvars else 0
        nodes = self.pages[page_idx]
        has_next = page_idx + 1 < len(self.pages)
        body = {"data": {"repository": {self.conn: {
            "pageInfo": {"hasNextPage": has_next, "endCursor": str(page_idx + 1) if has_next else None},
            "nodes": nodes,
        }}}}
        return subprocess.CompletedProcess(argv, 0, json.dumps(body), "")


class ClosedHistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = types.SimpleNamespace(
            main_checkout=self.tmp.name, checkout=self.tmp.name, cwd=self.tmp.name, data={"task": {"workDir": ".work"}}
        )

    def sync(self, gh, now=T0, open_numbers=(), allow_network=True):
        warnings = []
        with mock.patch.object(closed_history, "run_cmd", gh), mock.patch.object(closed_history, "_utc_now", return_value=now):
            res = closed_history.collect_closed_history(self.cfg, REPO, list(open_numbers), allow_network=allow_network, warnings=warnings)
        return res, warnings

    def test_first_run_pages_through_every_closed_issue_and_writes_cache(self):
        gh = FakeGh(pages=[[node(3), node(2)], [node(1)]])
        res, warnings = self.sync(gh)
        self.assertEqual(res["mode"], "full")
        self.assertEqual([i["number"] for i in res["issues"]], [3, 2, 1])
        self.assertEqual(len(gh.calls), 2)
        self.assertNotIn("since", gh.calls[0])
        self.assertEqual(warnings, [])
        path = closed_history.cache_path(self.cfg, REPO)
        self.assertEqual(path, os.path.join(self.tmp.name, ".work", "dashboard-cache", "closed-issues-acme__demo.json"))
        self.assertEqual(sorted(read_cache(path)["issues"]), ["1", "2", "3"])

    def test_later_run_asks_only_for_issues_updated_since_last_sync_with_overlap(self):
        self.sync(FakeGh(pages=[[node(1)]]))
        gh = FakeGh(pages=[[node(4, closed="2026-12-01T10:00:00Z")]])
        res, _ = self.sync(gh, now=T0 + datetime.timedelta(hours=2))
        self.assertEqual(res["mode"], "incremental")
        self.assertEqual(gh.calls[0]["since"], "2026-12-01T08:00:00Z")
        self.assertEqual([i["number"] for i in res["issues"]], [4, 1])

    def test_reopened_issue_is_dropped_from_cache(self):
        self.sync(FakeGh(pages=[[node(2), node(1)]]))
        res, _ = self.sync(FakeGh(pages=[[]]), now=T0 + datetime.timedelta(minutes=5), open_numbers=[2])
        self.assertEqual([i["number"] for i in res["issues"]], [1])
        cached = read_cache(closed_history.cache_path(self.cfg, REPO))
        self.assertEqual(sorted(cached["issues"]), ["1"])

    def test_full_resync_after_a_day_drops_issues_github_no_longer_returns(self):
        self.sync(FakeGh(pages=[[node(2), node(1)]]))
        gh = FakeGh(pages=[[node(1)]])
        res, _ = self.sync(gh, now=T0 + datetime.timedelta(hours=25))
        self.assertEqual(res["mode"], "full")
        self.assertNotIn("since", gh.calls[0])
        self.assertEqual([i["number"] for i in res["issues"]], [1])

    def test_daily_full_resync_picks_up_sub_issues_linked_to_an_old_closed_parent(self):
        # Linking a sub-issue changes neither issue's updatedAt, so the incremental run cannot see it.
        self.sync(FakeGh(pages=[[node(10), node(11)]]))
        res, _ = self.sync(FakeGh(pages=[[]]), now=T0 + datetime.timedelta(hours=23))
        self.assertEqual(res["mode"], "incremental")
        linked = node(10, sub=(1, 1), subs=(11,))
        res, _ = self.sync(FakeGh(pages=[[linked, node(11)]]), now=T0 + datetime.timedelta(hours=25))
        self.assertEqual(res["mode"], "full")
        parent = next(i for i in res["issues"] if i["number"] == 10)
        self.assertEqual(parent["subIssues"], {"total": 1, "completed": 1})
        self.assertEqual([s["number"] for s in parent["subIssuesList"]], [11])

    def test_query_lists_up_to_one_hundred_sub_issues_per_parent(self):
        gh = FakeGh(pages=[[node(1)]])
        self.sync(gh)
        self.assertIn("subIssues(first: 100)", gh.calls[0]["query"])

    def test_github_failure_keeps_cache_and_warns(self):
        self.sync(FakeGh(pages=[[node(1)]]))
        res, warnings = self.sync(FakeGh(fail=True), now=T0 + datetime.timedelta(hours=1))
        self.assertEqual(res["mode"], "stale")
        self.assertEqual([i["number"] for i in res["issues"]], [1])
        self.assertEqual(len(warnings), 1)
        self.assertIn("using the cached copy from 2026-12-01T09:00:00Z", warnings[0])

    def test_github_failure_without_cache_returns_none_and_warns(self):
        res, warnings = self.sync(FakeGh(fail=True))
        self.assertIsNone(res)
        self.assertEqual(len(warnings), 1)
        self.assertIn("Closed-issue history unavailable", warnings[0])

    def test_no_network_reads_cache_only(self):
        self.sync(FakeGh(pages=[[node(1)]]))
        gh = FakeGh(pages=[[node(9)]])
        res, _ = self.sync(gh, now=T0 + datetime.timedelta(days=30), allow_network=False)
        self.assertEqual(res["mode"], "cache")
        self.assertEqual(gh.calls, [])
        self.assertEqual([i["number"] for i in res["issues"]], [1])

    def test_no_network_and_no_cache_returns_none(self):
        res, warnings = self.sync(FakeGh(), allow_network=False)
        self.assertIsNone(res)
        self.assertEqual(warnings, [])

    def test_unreadable_or_foreign_cache_triggers_full_sync(self):
        path = closed_history.cache_path(self.cfg, REPO)
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as fh:
            fh.write("{not json")
        res, _ = self.sync(FakeGh(pages=[[node(1)]]))
        self.assertEqual(res["mode"], "full")
        with open(path, "w") as fh:
            json.dump({"version": closed_history.CACHE_VERSION, "repo": "other/repo", "issues": {}, "syncedAt": "2026-12-01T09:00:00Z", "fullSyncAt": "2026-12-01T09:00:00Z"}, fh)
        res, _ = self.sync(FakeGh(pages=[[node(1)]]), now=T0 + datetime.timedelta(minutes=1))
        self.assertEqual(res["mode"], "full")

    def test_graphql_errors_payload_counts_as_failure(self):
        def gh(argv, cwd=None, input_text=None):
            return subprocess.CompletedProcess(argv, 0, json.dumps({"errors": [{"message": "rate limited"}]}), "")

        res, warnings = self.sync(gh)
        self.assertIsNone(res)
        self.assertIn("rate limited", warnings[0])


def pr_node(num, merged):
    return {"number": num, "title": f"PR {num}", "url": "", "createdAt": merged, "mergedAt": merged, "updatedAt": merged}


class MergedPrHistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = types.SimpleNamespace(
            main_checkout=self.tmp.name, checkout=self.tmp.name, cwd=self.tmp.name, data={"task": {"workDir": ".work"}}
        )

    def sync(self, gh, now=T0, allow_network=True):
        warnings = []
        with mock.patch.object(closed_history, "run_cmd", gh), mock.patch.object(closed_history, "_utc_now", return_value=now):
            res = closed_history.collect_merged_pr_history(self.cfg, REPO, allow_network=allow_network, warnings=warnings)
        return res, warnings

    def test_full_sweep_writes_its_own_cache_file(self):
        gh = FakeGh(pages=[[pr_node(3, "2026-11-30T00:00:00Z")], [pr_node(2, "2026-11-20T00:00:00Z")]], conn="pullRequests")
        res, warnings = self.sync(gh)
        self.assertEqual(res["mode"], "full")
        self.assertEqual([p["number"] for p in res["issues"]], [3, 2])
        self.assertEqual(len(gh.calls), 2)
        self.assertNotIn("since", gh.calls[0])
        self.assertEqual(warnings, [])
        path = closed_history.cache_path(self.cfg, REPO, "merged-prs")
        self.assertTrue(path.endswith("merged-prs-acme__demo.json"))
        self.assertEqual(sorted(read_cache(path)["issues"]), ["2", "3"])

    def test_incremental_run_stops_paging_at_the_first_pr_updated_before_the_last_sync(self):
        self.sync(FakeGh(pages=[[pr_node(1, "2026-11-20T00:00:00Z")]], conn="pullRequests"))
        # Newest first: #5 is new, #4 was updated inside the 1 h overlap, #1 is older (stop), page 2 never requested.
        gh = FakeGh(
            pages=[
                [pr_node(5, "2026-12-01T10:00:00Z"), pr_node(4, "2026-12-01T08:30:00Z"), pr_node(1, "2026-11-20T00:00:00Z")],
                [pr_node(99, "2026-11-01T00:00:00Z")],
            ],
            conn="pullRequests",
        )
        res, _ = self.sync(gh, now=T0 + datetime.timedelta(hours=2))
        self.assertEqual(res["mode"], "incremental")
        self.assertEqual(len(gh.calls), 1)
        self.assertNotIn("since", gh.calls[0])  # pullRequests has no since filter; the cut-off is client-side
        self.assertEqual([p["number"] for p in res["issues"]], [5, 4, 1])

    def test_merged_prs_resync_in_full_weekly_not_daily(self):
        self.sync(FakeGh(pages=[[pr_node(1, "2026-11-20T00:00:00Z")]], conn="pullRequests"))
        res, _ = self.sync(FakeGh(pages=[[]], conn="pullRequests"), now=T0 + datetime.timedelta(days=2))
        self.assertEqual(res["mode"], "incremental")
        res, _ = self.sync(FakeGh(pages=[[pr_node(1, "2026-11-20T00:00:00Z")]], conn="pullRequests"), now=T0 + datetime.timedelta(days=8))
        self.assertEqual(res["mode"], "full")

    def test_github_failure_keeps_cache_and_names_merged_pr_history(self):
        self.sync(FakeGh(pages=[[pr_node(1, "2026-11-20T00:00:00Z")]], conn="pullRequests"))
        res, warnings = self.sync(FakeGh(fail=True), now=T0 + datetime.timedelta(hours=1))
        self.assertEqual(res["mode"], "stale")
        self.assertEqual(len(warnings), 1)
        self.assertTrue(warnings[0].startswith("Merged-PR history sync failed"))

    def test_github_failure_without_cache_returns_none_and_warns(self):
        res, warnings = self.sync(FakeGh(fail=True))
        self.assertIsNone(res)
        self.assertIn("velocity counts recent PRs only", warnings[0])


class HistoryConsumersTest(unittest.TestCase):
    def test_epics_include_closed_epics_known_only_from_history(self):
        history = [
            closed_history._normalize(node(10, sub=(2, 2), subs=(11, 12))),
            closed_history._normalize(node(11)),
            closed_history._normalize(node(12)),
        ]
        epics = build_epics([], history)
        self.assertEqual([e["number"] for e in epics], [10])
        self.assertFalse(epics[0]["open"])
        self.assertEqual([(c["number"], c["bucket"], c["fetched"]) for c in epics[0]["children"]], [(11, "completed", False), (12, "completed", False)])

    def test_velocity_counts_history_issues_not_already_in_tasks(self):
        today = datetime.date.today()
        monday = today - datetime.timedelta(days=today.weekday())
        stamp = f"{monday.isoformat()}T12:00:00Z"
        task = {"number": 1, "createdAt": stamp, "closedAt": stamp, "updatedAt": stamp, "completed": True}
        history = [
            {"number": 1, "createdAt": stamp, "closedAt": stamp},  # already a task: not counted twice
            {"number": 2, "createdAt": stamp, "closedAt": stamp},
            {"number": 3, "createdAt": "2020-01-01T00:00:00Z", "closedAt": stamp},
        ]
        cfg = types.SimpleNamespace(checkout=None, cwd=os.getcwd(), data={"repo": {}}, main_checkout=None)
        with mock.patch("dashboard_lib.dashboard_data.resolve_event_log_path", return_value=os.devnull):
            velocity, _ = _build_velocity_and_heatmap(cfg, [task], [], today, history=history)
        this_week = velocity[-1]
        self.assertEqual(this_week["completed"], 3)
        self.assertEqual(this_week["created"], 2)

    def test_velocity_counts_merged_pr_history_not_already_in_prs(self):
        today = datetime.date.today()
        monday = today - datetime.timedelta(days=today.weekday())
        stamp = f"{monday.isoformat()}T12:00:00Z"
        prs = [{"number": 7, "state": "MERGED", "mergedAt": stamp, "updatedAt": stamp}]
        pr_history = [
            {"number": 7, "mergedAt": stamp},  # already in prs: not counted twice
            {"number": 8, "mergedAt": stamp},
            {"number": 9, "mergedAt": "2020-01-01T00:00:00Z"},  # outside the 8 weeks
        ]
        cfg = types.SimpleNamespace(checkout=None, cwd=os.getcwd(), data={"repo": {}}, main_checkout=None)
        with mock.patch("dashboard_lib.dashboard_data.resolve_event_log_path", return_value=os.devnull):
            velocity, _ = _build_velocity_and_heatmap(cfg, [], prs, today, pr_history=pr_history)
        self.assertEqual(velocity[-1]["prsMerged"], 2)
        self.assertEqual(sum(v["prsMerged"] for v in velocity), 2)


if __name__ == "__main__":
    unittest.main()
