"""Deterministic project intelligence & portfolio management CLI (`qstack pm`).

Subcommands:
  qstack pm status     portfolio health, deterministic delivery risks, and backlog hygiene
  qstack pm graph      DAG dependency analysis (cycles, critical path, transitive unblock impact)
  qstack pm trace      end-to-end REQ -> AC -> Test -> Issue -> PR -> Evidence traceability
  qstack pm next       explainable next-task recommendations with transparent signal breakdown
  qstack pm reconcile  tiered drift audit (default read-only; --apply runs safe-mechanical only)

Standard library only (Python 3.12+ isolated-mode safe). Computes derived state live from
Git, GitHub, Specs, and local evidence/event logs without duplicating workflow state.
"""

import argparse
from collections import deque
import datetime
import json
import os
import re
import sys

from lib.board import resolve_repo_slug, update_board_item_fields
from lib.common import parse_positive_int, run_cmd
from lib.config import load_trusted_team_config
from lib.events import compute_stats, emit_event, parse_iso_utc
from lib.project import (
    AC_REF_RE,
    DONE_STATUS_NAMES,
    _parse_iso_date,
    _safe_pct,
    collect_project_state,
    resolve_pm_setting,
)
from lib.worktree import apply_worktree_sweep, scan_worktrees

PRIORITY_SCORES = {"P0": 100, "P1": 75, "P2": 45, "P3": 20, "P4": 5}
PRIORITY_ALIASES = {"URGENT": "P0", "CRITICAL": "P0", "HIGH": "P1", "MEDIUM": "P2", "LOW": "P3"}
STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "into",
    "is", "it", "of", "on", "or", "the", "to", "with", "add", "fix", "update",
    "support", "implement", "create", "remove", "refactor", "use", "make",
}
TEST_SKIP_DIRS = {
    ".git", ".work", ".worktree", ".claude", ".agents", ".scratch", ".out-of-scope",
    "node_modules", "__pycache__", ".venv", "venv", "dist", "build", "target", "vendor",
}
NON_TEST_EXTENSIONS = {
    ".md", ".markdown", ".txt", ".json", ".yml", ".yaml", ".toml", ".ini", ".cfg",
    ".lock", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".pdf", ".zip", ".gz",
    ".woff", ".woff2", ".ttf", ".eot", ".html", ".css", ".map", ".tsv", ".csv",
}
TEST_FILE_RE = re.compile(
    r"(?:^|/)(?:test_[^/]+|[^/]+_test\.[^/]+|[^/]+\.(?:test|spec)\.[^/]+|[^/]+_spec\.[^/]+|[^/]+Tests?\.[^/]+)$",
    re.I,
)
TEST_DIR_RE = re.compile(r"(?:^|/)(?:tests?|__tests__|spec|specs)(?:/|$)", re.I)
AC_CODE_RE = re.compile(r"\b(AC-\d+[A-Za-z0-9_-]*)\b", re.I)
MAX_TEST_SCAN_BYTES = 512 * 1024


def _normalize_priority(raw):
    if not raw:
        return None
    up = str(raw).strip().upper()
    if up in PRIORITY_SCORES:
        return up
    return PRIORITY_ALIASES.get(up)


def _extract_title_tokens(title):
    raw_tokens = re.findall(r"[a-z0-9]+", str(title or "").lower())
    return {tok for tok in raw_tokens if len(tok) >= 3 and tok not in STOPWORDS}


def _find_duplicate_candidates(tasks, threshold=0.6):
    """Surface deterministic title-similarity candidate duplicates for human/model semantic review."""
    open_tasks = [t for t in tasks if not t.get("completed") and not t.get("isWayfinder")]
    token_sets = [(t, _extract_title_tokens(t.get("title"))) for t in open_tasks]
    pairs = []
    for idx in range(len(token_sets)):
        t1, s1 = token_sets[idx]
        if len(s1) < 3:
            continue
        for jdx in range(idx + 1, len(token_sets)):
            t2, s2 = token_sets[jdx]
            if len(s2) < 3:
                continue
            inter = len(s1 & s2)
            if inter < 2:
                continue
            union = len(s1 | s2)
            if union <= 0:
                continue
            sim = inter / union
            if sim >= threshold:
                a, b = (t1, t2) if t1["number"] < t2["number"] else (t2, t1)
                pairs.append({
                    "issues": [a["number"], b["number"]],
                    "titles": [a["title"], b["title"]],
                    "similarity": round(sim, 2),
                    "sharedTokens": sorted(s1 & s2),
                    "needsSemanticReview": True,
                })
    pairs.sort(key=lambda p: (-p["similarity"], p["issues"][0], p["issues"][1]))
    return pairs[:20]


def _extract_cycle_path(scc_nodes, downstream):
    """Return a deterministic elementary cycle `[n0, ..., n0]` inside a strongly connected component."""
    scc_set = set(scc_nodes)
    start = min(scc_nodes)
    if start in downstream.get(start, ()):
        return [start, start]
    queue = deque([(start, [start])])
    visited = {start}
    while queue:
        cur, path = queue.popleft()
        for nxt in sorted(downstream.get(cur, ())):
            if nxt not in scc_set:
                continue
            if nxt == start:
                return [*path, start]
            if nxt not in visited:
                visited.add(nxt)
                queue.append((nxt, [*path, nxt]))
    ordered = sorted(scc_nodes)
    return [*ordered, ordered[0]]


def _find_sccs(nodes, downstream):
    """Iterative-safe Tarjan SCC algorithm returning list of sorted SCC node lists."""
    index = 0
    indices = {}
    lowlink = {}
    stack = []
    on_stack = set()
    sccs = []

    def strongconnect(v):
        nonlocal index
        indices[v] = index
        lowlink[v] = index
        index += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(downstream.get(v, ())):
            if w not in indices:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])
        if lowlink[v] == indices[v]:
            comp = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            sccs.append(sorted(comp))

    for n in sorted(nodes):
        if n not in indices:
            strongconnect(n)
    return sccs


def build_dependency_graph(state, include_closed=False):
    """Build deterministic issue dependency DAG with cycle detection, critical path, and unblock leverage."""
    tasks = state.get("tasks") or []
    all_by_num = {t["number"]: t for t in tasks}
    active_tasks = list(tasks) if include_closed else [t for t in tasks if not t.get("completed")]
    active_by_num = {t["number"]: t for t in active_tasks}
    active_nums = sorted(active_by_num)
    active_set = set(active_nums)

    downstream = {n: set() for n in active_nums}
    upstream = {n: set() for n in active_nums}
    edges = []
    seen_edges = set()
    anomalies = []

    def add_edge(blocker_num, blocked_num, source):
        if blocker_num in active_set and blocked_num in active_set:
            downstream[blocker_num].add(blocked_num)
            upstream[blocked_num].add(blocker_num)
            if (blocker_num, blocked_num) not in seen_edges:
                seen_edges.add((blocker_num, blocked_num))
                edges.append({"from": blocker_num, "to": blocked_num, "source": source})

    for t in active_tasks:
        num = t["number"]
        body_blockers = set(t.get("bodyBlockedByNumbers") or [])
        for b in (t.get("blockedBy") or []):
            bnum = b.get("number")
            if not bnum:
                continue
            if bnum == num:
                add_edge(num, num, "self")
                continue
            src = b.get("source") or "native"
            if bnum not in all_by_num:
                if str(b.get("state") or "OPEN").upper() != "CLOSED":
                    anomalies.append({
                        "category": "dangling_blocker",
                        "severity": "medium",
                        "issueNumber": num,
                        "blockerNumber": bnum,
                        "detail": f"Issue #{num} is blocked by #{bnum}, which is not in the fetched issue set.",
                    })
                continue
            if all_by_num[bnum].get("completed") and not t.get("completed") and bnum in body_blockers:
                anomalies.append({
                    "category": "stale_body_blocker",
                    "severity": "low",
                    "issueNumber": num,
                    "blockerNumber": bnum,
                    "detail": f"Issue #{num} still references closed blocker #{bnum} in its body `## Blocked by`.",
                })
            add_edge(bnum, num, src)

        for u in (t.get("blocking") or []):
            unum = u.get("number")
            if unum and unum in active_set:
                add_edge(num, unum, "native")

    # Container parent anomaly: all children closed while parent still open.
    for t in tasks:
        if t.get("completed") or t.get("isWayfinder"):
            continue
        sub = t.get("subIssues") or {}
        sub_list = t.get("subIssuesList") or []
        sub_total = int(sub.get("total") or 0)
        sub_done = int(sub.get("completed") or 0)
        all_list_closed = bool(sub_list) and all(str(c.get("state") or "").upper() == "CLOSED" for c in sub_list)
        if (sub_total > 0 and sub_done >= sub_total) or (sub_total == 0 and all_list_closed):
            anomalies.append({
                "category": "parent_all_children_closed",
                "severity": "medium",
                "issueNumber": t["number"],
                "detail": f"Parent issue #{t['number']} is still OPEN while all {sub_total or len(sub_list)} sub-issue(s) are closed.",
            })

    # Cycle detection via Tarjan SCC.
    sccs = _find_sccs(active_nums, downstream)
    cycles = []
    cyclic_nodes = set()
    for comp in sccs:
        if len(comp) > 1 or (len(comp) == 1 and comp[0] in downstream[comp[0]]):
            cyclic_nodes.update(comp)
            path = _extract_cycle_path(comp, downstream)
            cycles.append({
                "nodes": comp,
                "path": path,
                "display": " -> ".join(f"#{n}" for n in path),
            })
    cycles.sort(key=lambda c: c["nodes"])

    # Transitive unblock counts (reachable downstream open nodes excluding self).
    unblocks_direct = {}
    unblocks_transitive = {}
    for n in active_nums:
        direct = sorted(x for x in downstream[n] if x != n)
        unblocks_direct[n] = len(direct)
        seen = {n}
        q = deque(direct)
        while q:
            cur = q.popleft()
            if cur in seen:
                continue
            seen.add(cur)
            for nxt in downstream.get(cur, ()):
                if nxt not in seen:
                    q.append(nxt)
        unblocks_transitive[n] = max(0, len(seen) - 1)

    # Critical path on acyclic delivery (non-wayfinder) subgraph.
    dag_nodes = [n for n in active_nums if n not in cyclic_nodes and not active_by_num[n].get("isWayfinder")]
    dag_set = set(dag_nodes)
    has_estimates = any(
        isinstance(active_by_num[n].get("projectEstimate"), (int, float))
        and active_by_num[n]["projectEstimate"] > 0
        for n in dag_nodes
    )
    weight_basis = "estimate" if has_estimates else "count"

    def node_weight(n):
        if has_estimates:
            est = active_by_num[n].get("projectEstimate")
            if isinstance(est, (int, float)) and est > 0:
                return float(est)
        return 1.0

    # Topological order via Kahn's algorithm on dag_nodes.
    indeg = {n: 0 for n in dag_nodes}
    dag_down = {n: [] for n in dag_nodes}
    for n in dag_nodes:
        for nxt in sorted(downstream[n]):
            if nxt in dag_set and nxt != n:
                dag_down[n].append(nxt)
                indeg[nxt] += 1
    topo = []
    ready_q = sorted(n for n, d in indeg.items() if d == 0)
    while ready_q:
        cur = ready_q.pop(0)
        topo.append(cur)
        for nxt in dag_down[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                ready_q.append(nxt)
                ready_q.sort()

    # Longest path DP from each node in reverse topo order.
    dp_weight = {}
    dp_len = {}
    dp_next = {}
    for n in reversed(topo):
        best_w = 0.0
        best_l = 0
        best_nxt = None
        for nxt in dag_down[n]:
            cand = (dp_weight[nxt], dp_len[nxt], -nxt)
            cur_best = (best_w, best_l, -(best_nxt or 0))
            if best_nxt is None or cand > cur_best:
                best_w = dp_weight[nxt]
                best_l = dp_len[nxt]
                best_nxt = nxt
        dp_weight[n] = node_weight(n) + best_w
        dp_len[n] = 1 + best_l
        dp_next[n] = best_nxt

    critical_path_nums = []
    critical_weight = 0.0
    if dag_nodes:
        start_best = max(dag_nodes, key=lambda n: (dp_weight[n], dp_len[n], -n))
        critical_weight = round(dp_weight[start_best], 2)
        cur = start_best
        while cur is not None:
            critical_path_nums.append(cur)
            cur = dp_next[cur]
    critical_set = set(critical_path_nums)

    nodes_out = []
    for n in active_nums:
        t = active_by_num[n]
        nodes_out.append({
            "number": n,
            "title": t["title"],
            "state": t["state"],
            "bucket": t["bucket"],
            "boardStatus": t["boardStatus"],
            "priority": _normalize_priority(t.get("priority")),
            "estimate": t.get("projectEstimate"),
            "isWayfinder": bool(t.get("isWayfinder")),
            "isBlocked": bool(t.get("isBlocked")) or bool(upstream[n]),
            "inCycle": n in cyclic_nodes,
            "onCriticalPath": n in critical_set,
            "blockedBy": sorted(upstream[n]),
            "blocking": sorted(x for x in downstream[n] if x != n),
            "unblocksDirect": unblocks_direct[n],
            "unblocksTransitive": unblocks_transitive[n],
        })

    frontier = [
        {
            "number": n["number"],
            "title": n["title"],
            "bucket": n["bucket"],
            "unblocksTransitive": n["unblocksTransitive"],
            "onCriticalPath": n["onCriticalPath"],
        }
        for n in nodes_out
        if not n["isWayfinder"] and not n["isBlocked"] and not n["inCycle"] and n["bucket"] != "completed"
    ]
    decision_frontier = [
        {"number": n["number"], "title": n["title"]}
        for n in nodes_out
        if n["isWayfinder"] and not n["isBlocked"] and not n["inCycle"] and n["bucket"] != "completed"
    ]
    bottlenecks = sorted(
        [n for n in nodes_out if not n["isWayfinder"] and n["unblocksTransitive"] > 0],
        key=lambda x: (-x["unblocksTransitive"], -x["unblocksDirect"], x["number"]),
    )[:10]

    return {
        "includeClosed": bool(include_closed),
        "nodeCount": len(nodes_out),
        "edgeCount": len(edges),
        "hasCycles": bool(cycles),
        "cycles": cycles,
        "criticalPath": {
            "weightBasis": weight_basis,
            "length": len(critical_path_nums),
            "totalWeight": critical_weight,
            "nodes": [
                {
                    "number": n,
                    "title": active_by_num[n]["title"],
                    "bucket": active_by_num[n]["bucket"],
                    "estimate": active_by_num[n].get("projectEstimate"),
                }
                for n in critical_path_nums
            ],
        },
        "frontier": frontier,
        "decisionFrontier": decision_frontier,
        "bottlenecks": bottlenecks,
        "anomalies": anomalies,
        "nodes": nodes_out,
        "edges": edges,
    }


def _compile_acceptance_patterns(cfg):
    """Compile regexes from `spec.acceptanceIdFormats` plus standard `#<N> AC-nn` and `REQ-<N> AC-nn` forms."""
    formats = ((cfg.data.get("spec") or {}).get("acceptanceIdFormats")) or ["#<issue> AC-nn"]
    patterns = []
    seen = set()

    def add_pat(raw_re, kind):
        if raw_re not in seen:
            seen.add(raw_re)
            patterns.append((re.compile(raw_re, re.I), kind))

    # Built-in issue-scoped and req-scoped patterns.
    add_pat(r"#(?P<issue>\d+)\s*[:/\-]?\s*(?P<ac>AC-\d+[A-Za-z0-9_-]*)\b", "issue")
    add_pat(r"\b(?P<req>(?:REQ|BUG|SPEC)-\d+[A-Za-z0-9_-]*)\s*[:/\-]?\s*(?P<ac>AC-\d+[A-Za-z0-9_-]*)\b", "req")

    for fmt in formats:
        if not isinstance(fmt, str) or not fmt.strip():
            continue
        escaped = re.escape(fmt.strip())
        escaped = escaped.replace(re.escape("<issue>"), r"(?P<issue>\d+)")
        escaped = escaped.replace(re.escape("<req>"), r"(?P<req>(?:REQ|BUG|SPEC)-\d+[A-Za-z0-9_-]*)")
        escaped = re.sub(r"\\ +", r"\\s+", escaped)
        escaped = re.sub(r"AC\\-nn", r"(?P<ac>AC-\\d+[A-Za-z0-9_-]*)", escaped, flags=re.I)
        escaped = re.sub(r"AC\\-\\<n\\>", r"(?P<ac>AC-\\d+[A-Za-z0-9_-]*)", escaped, flags=re.I)
        if "(?P<ac>" not in escaped:
            continue
        kind = "issue" if "(?P<issue>" in escaped else ("req" if "(?P<req>" in escaped else "bare")
        try:
            add_pat(escaped, kind)
        except re.error:
            continue
    return patterns


def _is_test_source_file(rel_path, excluded_prefixes):
    norm = rel_path.replace("\\", "/").lstrip("./")
    if not norm:
        return False
    for pref in excluded_prefixes:
        if norm == pref or norm.startswith(pref + "/"):
            return False
    parts = norm.split("/")
    if any(p in TEST_SKIP_DIRS for p in parts[:-1]):
        return False
    _, ext = os.path.splitext(norm.lower())
    if ext in NON_TEST_EXTENSIONS:
        return False
    return bool(TEST_FILE_RE.search(norm) or TEST_DIR_RE.search(norm))


def scan_test_ac_references(cfg):
    """Scan repository test files for AC references matching `spec.acceptanceIdFormats`."""
    root = cfg.checkout or cfg.main_checkout or cfg.cwd
    if not root or not os.path.isdir(root):
        return {"scannedFiles": 0, "byIssueAc": {}, "byReqAc": {}, "matches": []}

    large = (cfg.data.get("spec") or {}).get("large") or {}
    excluded_prefixes = []
    for key in ("requirementDir", "designDir"):
        val = large.get(key)
        if isinstance(val, str) and val.strip():
            excluded_prefixes.append(val.strip().replace("\\", "/").strip("/"))
    docs_cfg = cfg.data.get("docs") or {}
    for key in ("adrDir", "knowledgeDir", "rulesDir"):
        val = docs_cfg.get(key)
        if isinstance(val, str) and val.strip():
            excluded_prefixes.append(val.strip().replace("\\", "/").strip("/"))

    candidates = []
    ls_res = run_cmd(["git", "ls-files", "-z"], cwd=root)
    if ls_res.returncode == 0 and ls_res.stdout:
        for rel in ls_res.stdout.split("\0"):
            if rel and _is_test_source_file(rel, excluded_prefixes):
                candidates.append(rel)
        # Also include untracked test files inside the checkout so local TDD tests are picked up immediately.
        untracked = run_cmd(["git", "ls-files", "--others", "--exclude-standard", "-z"], cwd=root)
        if untracked.returncode == 0 and untracked.stdout:
            seen_c = set(candidates)
            for rel in untracked.stdout.split("\0"):
                if rel and rel not in seen_c and _is_test_source_file(rel, excluded_prefixes):
                    candidates.append(rel)
                    seen_c.add(rel)
    else:
        for cur_root, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in TEST_SKIP_DIRS)
            for fname in sorted(filenames):
                full = os.path.join(cur_root, fname)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                if _is_test_source_file(rel, excluded_prefixes):
                    candidates.append(rel)

    patterns = _compile_acceptance_patterns(cfg)
    by_issue_ac = {}
    by_req_ac = {}
    all_matches = []
    scanned = 0

    for rel in sorted(set(candidates)):
        full = os.path.join(root, rel)
        if os.path.islink(full) or not os.path.isfile(full):
            continue
        try:
            if os.path.getsize(full) > MAX_TEST_SCAN_BYTES:
                continue
            with open(full, encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
        except OSError:
            continue
        scanned += 1
        for line_no, line in enumerate(lines, start=1):
            if "ac-" not in line.lower():
                continue
            for regex, kind in patterns:
                for m in regex.finditer(line):
                    ac_code = m.group("ac").upper()
                    hit = {"file": rel, "line": line_no, "match": m.group(0).strip()}
                    if kind == "issue":
                        inum = int(m.group("issue"))
                        key = (inum, ac_code)
                        bucket = by_issue_ac.setdefault(key, [])
                        if not any(x["file"] == rel and x["line"] == line_no for x in bucket):
                            bucket.append(hit)
                            all_matches.append({**hit, "issue": inum, "ac": ac_code})
                    elif kind == "req":
                        req_id = m.group("req").upper()
                        key = (req_id, ac_code)
                        bucket = by_req_ac.setdefault(key, [])
                        if not any(x["file"] == rel and x["line"] == line_no for x in bucket):
                            bucket.append(hit)
                            all_matches.append({**hit, "req": req_id, "ac": ac_code})
                        rm = re.match(r"^(?:REQ|BUG)-(\d+)$", req_id)
                        if rm and not rm.group(1).startswith("0"):
                            inum = int(rm.group(1))
                            ikey = (inum, ac_code)
                            ibucket = by_issue_ac.setdefault(ikey, [])
                            if not any(x["file"] == rel and x["line"] == line_no for x in ibucket):
                                ibucket.append(hit)

    return {
        "scannedFiles": scanned,
        "byIssueAc": by_issue_ac,
        "byReqAc": by_req_ac,
        "matches": all_matches,
    }


def _extract_ac_entries(ac_obj):
    """Normalize parsed acceptanceCriteria (checkboxes or headings) into a flat AC list."""
    entries = []
    if not isinstance(ac_obj, dict):
        return entries
    items = ac_obj.get("items") or []
    headings = ac_obj.get("headings") or []
    if items:
        for idx, it in enumerate(items, start=1):
            txt = str(it.get("text") or "").strip()
            m = AC_CODE_RE.search(txt)
            ac_id = m.group(1).upper() if m else f"CB-{idx:02d}"
            entries.append({
                "acId": ac_id,
                "explicitAcId": bool(m),
                "text": txt,
                "checked": bool(it.get("checked")),
                "line": it.get("line"),
                "source": "checkbox",
            })
    elif headings:
        for h in headings:
            raw_id = str(h.get("id") or "").strip().upper()
            m = AC_CODE_RE.search(raw_id)
            ac_id = m.group(1).upper() if m else raw_id
            entries.append({
                "acId": ac_id,
                "explicitAcId": True,
                "text": str(h.get("title") or raw_id).strip(),
                "checked": None,
                "line": h.get("line"),
                "source": "heading",
            })
    return entries


def build_traceability_matrix(cfg, state, issue_filter=None, req_filter=None):
    """Build deterministic REQ -> AC -> Test -> Issue -> PR -> Evidence traceability matrix."""
    test_scan = scan_test_ac_references(cfg)
    by_issue_ac = test_scan["byIssueAc"]
    by_req_ac = test_scan["byReqAc"]

    tasks = state.get("tasks") or []
    task_by_num = {t["number"]: t for t in tasks}
    reqs = (state.get("specs") or {}).get("requirements") or []
    evidence_recent = (state.get("evidence") or {}).get("recent") or []

    req_filter_up = str(req_filter).strip().upper() if req_filter else None
    seen_issue_nums = set()
    items = []
    gaps = []

    def eval_item(*, req_doc, task):
        req_id = req_doc["id"].upper() if req_doc else None
        issue_num = task["number"] if task else (req_doc.get("issue") if req_doc else None)

        if issue_filter is not None and issue_num != issue_filter:
            return
        if req_filter_up is not None and (not req_id or req_id != req_filter_up):
            return

        if issue_num:
            seen_issue_nums.add(issue_num)

        ac_src = (
            req_doc["acceptanceCriteria"]
            if (req_doc and (req_doc["acceptanceCriteria"]["total"] > 0 or req_doc["acceptanceCriteria"].get("headingsCount", 0) > 0))
            else (task["acceptanceCriteria"] if task else {})
        )
        ac_entries = _extract_ac_entries(ac_src)
        linked_prs = (task.get("linkedPrs") or []) if task else []
        merged_prs = [p for p in linked_prs if p.get("state") == "MERGED"]
        issue_closed = bool(task and task.get("completed"))

        # Collect evidence records referencing this issue or req.
        item_evidence = []
        num_tok = f"#{issue_num}" if issue_num else None
        for rec in evidence_recent:
            summ = str(rec.get("summary") or "")
            if (num_tok and num_tok in summ) or (req_id and req_id in summ.upper()):
                item_evidence.append({
                    "kind": rec.get("kind"),
                    "status": rec.get("status"),
                    "sha": str(rec.get("sha") or "")[:12],
                    "dirty": bool(rec.get("dirty")),
                    "verifiedByTool": bool(rec.get("verifiedByTool")),
                    "summary": summ[:160],
                })
        has_clean_pass_evidence = any(
            e.get("status") == "pass" and not e.get("dirty")
            for e in item_evidence
        )

        traced_acs = []
        for ac in ac_entries:
            ac_id = ac["acId"]
            test_hits = []
            seen_hits = set()
            if issue_num and ac["explicitAcId"]:
                for h in by_issue_ac.get((issue_num, ac_id), []):
                    k = (h["file"], h["line"])
                    if k not in seen_hits:
                        seen_hits.add(k)
                        test_hits.append(h)
            if req_id and ac["explicitAcId"]:
                for h in by_req_ac.get((req_id, ac_id), []):
                    k = (h["file"], h["line"])
                    if k not in seen_hits:
                        seen_hits.add(k)
                        test_hits.append(h)

            pr_hits = []
            for p in linked_prs:
                p_ac_refs = [r.upper() for r in (p.get("acRefs") or [])]
                if ac["explicitAcId"] and any(ac_id in r for r in p_ac_refs):
                    pr_hits.append(p["number"])

            ev_hits = [
                f"{e['kind']}@{e['sha']}"
                for e in item_evidence
                if ac["explicitAcId"] and ac_id in e["summary"].upper()
            ]

            if issue_closed and ac["checked"] is False:
                cov = "unchecked-closed-drift"
                gaps.append({
                    "kind": "unchecked_closed_ac",
                    "severity": "high",
                    "ref": req_id or f"#{issue_num}",
                    "issueNumber": issue_num,
                    "acId": ac_id,
                    "detail": f"{req_id or f'#{issue_num}'} {ac_id} is unchecked while issue #{issue_num} is CLOSED.",
                })
            elif test_hits and (has_clean_pass_evidence or bool(merged_prs) or ac["checked"] is True):
                cov = "verified"
            elif test_hits:
                cov = "tested"
            elif pr_hits or ev_hits:
                cov = "pr-only"
                gaps.append({
                    "kind": "ac_missing_test_ref",
                    "severity": "low",
                    "ref": req_id or f"#{issue_num}",
                    "issueNumber": issue_num,
                    "acId": ac_id,
                    "detail": f"{req_id or f'#{issue_num}'} {ac_id} appears in PR/evidence but no test code references it.",
                })
            else:
                cov = "untested"
                if ac["explicitAcId"]:
                    gaps.append({
                        "kind": "untested_ac",
                        "severity": "medium" if (linked_prs or issue_closed) else "low",
                        "ref": req_id or f"#{issue_num}",
                        "issueNumber": issue_num,
                        "acId": ac_id,
                        "detail": f"{req_id or f'#{issue_num}'} {ac_id} has no matching test reference in repository tests.",
                    })

            traced_acs.append({
                "acId": ac_id,
                "text": ac["text"],
                "checked": ac["checked"],
                "line": ac["line"],
                "tests": test_hits,
                "prNumbers": pr_hits,
                "evidenceRefs": ev_hits,
                "coverageStatus": cov,
            })

        if merged_prs and not has_clean_pass_evidence and (cfg.data.get("merge") or {}).get("requireEvidence"):
            gaps.append({
                "kind": "merged_pr_without_evidence",
                "severity": "medium",
                "ref": req_id or f"#{issue_num}",
                "issueNumber": issue_num,
                "acId": None,
                "detail": f"{req_id or f'#{issue_num}'} has merged PR(s) {[p['number'] for p in merged_prs]} with no matching clean evidence record.",
            })

        ac_total = len(traced_acs)
        tested_n = sum(1 for a in traced_acs if a["coverageStatus"] in ("verified", "tested"))
        verified_n = sum(1 for a in traced_acs if a["coverageStatus"] == "verified")
        items.append({
            "reqId": req_id,
            "reqPath": req_doc["path"] if req_doc else None,
            "issueNumber": issue_num,
            "title": (task["title"] if task else req_doc["title"]),
            "status": (task["boardStatus"] if task else req_doc["status"]),
            "completed": issue_closed or (bool(req_doc) and req_doc.get("status") == "completed"),
            "verifyPending": bool((task and task.get("verifyPending")) or (req_doc and req_doc.get("verifyPending"))),
            "prs": [{"number": p["number"], "state": p["state"], "checks": p["checks"]["state"]} for p in linked_prs],
            "evidenceCount": len(item_evidence),
            "acTotal": ac_total,
            "acTested": tested_n,
            "acVerified": verified_n,
            "testCoveragePct": _safe_pct(tested_n, ac_total),
            "acs": traced_acs,
        })

    for req in reqs:
        if req.get("status") == "archived":
            continue
        li = req.get("linkedIssue")
        linked_task = task_by_num.get(li["number"]) if li else None
        eval_item(req_doc=req, task=linked_task)

    for t in tasks:
        if t["number"] in seen_issue_nums or t.get("isWayfinder"):
            continue
        ac = t.get("acceptanceCriteria") or {}
        if issue_filter is not None and t["number"] == issue_filter:
            eval_item(req_doc=None, task=t)
        elif ac.get("total", 0) > 0 or ac.get("headingsCount", 0) > 0 or t.get("verifyPending"):
            eval_item(req_doc=None, task=t)

    all_acs = [a for it in items for a in it["acs"]]
    total_acs = len(all_acs)
    verified_acs = sum(1 for a in all_acs if a["coverageStatus"] == "verified")
    tested_acs = sum(1 for a in all_acs if a["coverageStatus"] == "tested")
    pr_only_acs = sum(1 for a in all_acs if a["coverageStatus"] == "pr-only")
    untested_acs = sum(1 for a in all_acs if a["coverageStatus"] == "untested")
    unchecked_closed_acs = sum(1 for a in all_acs if a["coverageStatus"] == "unchecked-closed-drift")

    return {
        "scannedTestFiles": test_scan["scannedFiles"],
        "testMatchCount": len(test_scan["matches"]),
        "summary": {
            "tracedItems": len(items),
            "totalAcs": total_acs,
            "verifiedAcs": verified_acs,
            "testedAcs": tested_acs,
            "prOnlyAcs": pr_only_acs,
            "untestedAcs": untested_acs,
            "uncheckedClosedAcs": unchecked_closed_acs,
            "testCoveragePct": _safe_pct(verified_acs + tested_acs, total_acs),
        },
        "gaps": gaps[:100],
        "items": items,
    }


def _resolve_gh_login(cfg, offline=False):
    if offline:
        return None
    res = run_cmd(["gh", "api", "user", "-q", ".login"], cwd=cfg.cwd)
    if res.returncode == 0 and res.stdout.strip():
        return res.stdout.strip().splitlines()[0].strip()
    return None


def _recommend_route(task, graph_node):
    """Suggest the appropriate native qstack skill/CLI route for a task (advisory only)."""
    num = task["number"]
    linked_prs = task.get("linkedPrs") or []
    open_prs = [p for p in linked_prs if p.get("state") == "OPEN"]
    if any(str(p.get("mergeable") or "").upper() == "CONFLICTING" for p in open_prs):
        return {"skill": "qstack:task", "command": f"qstack task status --issue {num}", "why": "resolve PR merge conflict first"}
    if any((p.get("checks") or {}).get("state") == "fail" for p in open_prs):
        return {"skill": "qstack:diagnosing-bugs", "command": f"qstack task status --issue {num}", "why": "fix failing CI checks on open PR"}
    if task.get("verifyPending"):
        return {"skill": "qstack:task", "command": f"qstack task done --issue {num}", "why": "complete post-merge verification and close out"}
    sub_total = int((task.get("subIssues") or {}).get("total") or 0)
    sub_done = int((task.get("subIssues") or {}).get("completed") or 0)
    if sub_total > 0 and sub_done < sub_total:
        return {"skill": "qstack:implement-spec", "command": f"/qstack:implement-spec #{num}", "why": "multi-ticket spec with open sub-issues"}
    labels_low = {lb["name"].strip().lower() for lb in (task.get("labels") or []) if lb.get("name")}
    if "needs-triage" in labels_low or ("needs-info" in labels_low and task.get("reporterReplied")):
        return {"skill": "qstack:triage", "command": f"/qstack:triage #{num}", "why": "issue requires triage before implementation"}
    if "ready-for-agent" in labels_low or "agent-ready" in labels_low:
        return {"skill": "qstack:flow", "command": f"flow #{num} (or /qstack:autopilot #{num})", "why": "agent-ready specification"}
    return {"skill": "qstack:flow", "command": f"flow #{num}", "why": f"{task.get('tier', 'medium')}-tier end-to-end delivery"}


def compute_next_recommendations(
    cfg,
    state,
    graph,
    *,
    limit=5,
    assignee=None,
    include_in_progress=True,
    offline=False,
):
    """Compute deterministic, fully explainable next-task recommendations from engineering signals."""
    tasks = state.get("tasks") or []
    triage = state.get("triage") or {}
    stale_days = int(resolve_pm_setting(cfg, "staleInProgressDays", 7) or 7)
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    today = now_utc.date()

    node_by_num = {n["number"]: n for n in (graph.get("nodes") or [])}
    ready_agent_nums = {e["number"] for e in (triage.get("readyForAgent") or [])}
    ready_human_nums = {e["number"] for e in (triage.get("readyForHuman") or [])}

    # Detect container parents that already have open actionable child issues in the task set.
    open_nums = {t["number"] for t in tasks if not t.get("completed")}
    parents_with_open_children = set()
    for t in tasks:
        if t.get("completed") or t.get("isWayfinder"):
            continue
        par = t.get("parent")
        if isinstance(par, dict) and par.get("number") in open_nums:
            parents_with_open_children.add(par["number"])

    resolved_assignee = assignee
    if assignee and assignee.lower() == "me":
        resolved_assignee = _resolve_gh_login(cfg, offline=offline)

    candidates = []
    blocked = []
    escalations = []
    decision_frontier = []

    for cyc in (graph.get("cycles") or []):
        escalations.append({
            "kind": "dependency_cycle",
            "severity": "high",
            "title": f"Dependency cycle: {cyc['display']}",
            "reason": "Circular blocking edges prevent automatic scheduling; break the cycle first.",
            "issues": cyc["nodes"],
        })

    for t in tasks:
        if t.get("completed"):
            continue
        num = t["number"]
        gnode = node_by_num.get(num) or {}

        if t.get("isWayfinder"):
            if not gnode.get("isBlocked") and not gnode.get("inCycle") and not t.get("assignees"):
                decision_frontier.append({
                    "number": num,
                    "title": t["title"],
                    "url": t["url"],
                    "recommendedRoute": {"skill": "qstack:wayfinder", "command": f"/qstack:wayfinder #{num}"},
                })
            continue

        if num in ready_human_nums or (t.get("needsHuman") and not t.get("isBlocked") and not gnode.get("inCycle")):
            labels_low = {lb["name"].strip().lower() for lb in (t.get("labels") or []) if lb.get("name")}
            if num in ready_human_nums or "ready-for-human" in labels_low or "needs-human" in labels_low:
                escalations.append({
                    "kind": "ready_for_human",
                    "severity": "medium",
                    "issueNumber": num,
                    "title": f"#{num} {t['title']}",
                    "reason": "Marked ready-for-human / needs-human; requires developer action.",
                })
                continue

        if gnode.get("inCycle") or gnode.get("isBlocked") or t.get("isBlocked"):
            blocked.append({
                "number": num,
                "title": t["title"],
                "inCycle": bool(gnode.get("inCycle")),
                "blockedBy": gnode.get("blockedBy") or [b["number"] for b in (t.get("openBlockers") or [])],
                "unblocksTransitive": int(gnode.get("unblocksTransitive") or 0),
            })
            continue

        if not include_in_progress and t.get("bucket") == "in_progress":
            continue

        # Assignee filtering.
        owners = t.get("assignees") or []
        if resolved_assignee:
            alow = resolved_assignee.lower()
            if alow == "unassigned":
                if owners:
                    continue
            elif alow != "all":
                if not any(o.lower() == alow for o in owners):
                    continue

        # Skip container parents when their concrete open child issues are already present.
        if num in parents_with_open_children and not t.get("verifyPending"):
            continue

        signals = {}
        reasons = []
        linked_prs = t.get("linkedPrs") or []
        open_prs = [p for p in linked_prs if p.get("state") == "OPEN"]

        # Tier 0: Stop-the-bleeding / convergence first.
        if any(str(p.get("mergeable") or "").upper() == "CONFLICTING" for p in open_prs):
            signals["prConflict"] = 120
            reasons.append("open PR has merge conflict (converge first)")
        if any((p.get("checks") or {}).get("state") == "fail" for p in open_prs):
            signals["prCiFail"] = 110
            reasons.append("open PR has failing CI checks")
        if t.get("verifyPending"):
            signals["verifyPending"] = 95
            reasons.append("merged/verify-pending close-out ready")
        if t.get("bucket") == "in_progress":
            ref_ts = (t.get("latestStatusNote") or {}).get("updatedAt") or t.get("updatedAt")
            ref_dt = parse_iso_utc(ref_ts)
            if not open_prs and ref_dt is not None and (now_utc - ref_dt).days >= stale_days:
                age_d = (now_utc - ref_dt).days
                signals["staleInProgress"] = 80
                reasons.append(f"in progress for {age_d}d with no open PR")
            else:
                signals["activeInProgress"] = 40
                reasons.append("already in progress (finish before starting new work)")

        # Tier 1: Explicit human priority & deadlines.
        prio = _normalize_priority(t.get("priority"))
        if prio and prio in PRIORITY_SCORES:
            signals["priority"] = PRIORITY_SCORES[prio]
            reasons.append(f"explicit priority {prio}")

        due_candidates = []
        td = _parse_iso_date(t.get("projectTargetDate"))
        if td:
            due_candidates.append(("target date", td))
        ms_due = _parse_iso_date((t.get("milestone") or {}).get("dueOn"))
        if ms_due:
            due_candidates.append(("milestone due", ms_due))
        if due_candidates:
            due_label, due_d = min(due_candidates, key=lambda x: x[1])
            delta_days = (due_d - today).days
            if delta_days < 0:
                signals["deadlineSoon"] = 70
                reasons.append(f"{due_label} overdue by {-delta_days}d ({due_d.isoformat()})")
            elif delta_days <= 3:
                signals["deadlineSoon"] = 50
                reasons.append(f"{due_label} in {delta_days}d ({due_d.isoformat()})")
            elif delta_days <= 7:
                signals["deadlineSoon"] = 30
                reasons.append(f"{due_label} in {delta_days}d ({due_d.isoformat()})")
            elif delta_days <= 14:
                signals["deadlineSoon"] = 15
                reasons.append(f"{due_label} in {delta_days}d ({due_d.isoformat()})")

        # Tier 2: Dependency leverage.
        if gnode.get("onCriticalPath") and int((graph.get("criticalPath") or {}).get("length") or 0) > 1:
            signals["onCriticalPath"] = 40
            reasons.append("on open dependency critical path")
        unblocks_t = int(gnode.get("unblocksTransitive") or 0)
        if unblocks_t > 0:
            pts = min(50, unblocks_t * 15)
            signals["unblocksTransitive"] = pts
            reasons.append(f"unblocks {unblocks_t} downstream open issue(s)")

        # Tier 3: Readiness & anti-starvation.
        if num in ready_agent_nums:
            signals["readyForAgent"] = 25
            reasons.append("labeled ready-for-agent")
        ac = t.get("acceptanceCriteria") or {}
        if t.get("reqDoc") or ac.get("total", 0) > 0 or ac.get("headingsCount", 0) > 0:
            signals["hasSpecOrAc"] = 10
            reasons.append("has spec / acceptance criteria")
        created_dt = parse_iso_utc(t.get("createdAt"))
        if created_dt is not None:
            age_days = max(0, (now_utc - created_dt).days)
            age_pts = min(15, age_days // 7)
            if age_pts > 0:
                signals["ageDays"] = age_pts

        total_score = sum(signals.values())
        candidates.append({
            "number": num,
            "title": t["title"],
            "url": t["url"],
            "tier": t.get("tier"),
            "bucket": t.get("bucket"),
            "boardStatus": t.get("boardStatus"),
            "priority": prio,
            "assignees": owners,
            "score": total_score,
            "signals": signals,
            "reasons": reasons or ["open unblocked frontier task"],
            "recommendedRoute": _recommend_route(t, gnode),
        })

    candidates.sort(key=lambda c: (-c["score"], c["number"]))
    blocked.sort(key=lambda b: (-int(b["inCycle"]), -b["unblocksTransitive"], b["number"]))

    return {
        "limit": limit,
        "assigneeFilter": resolved_assignee,
        "totalActionable": len(candidates),
        "candidates": candidates[:limit],
        "blockedCount": len(blocked),
        "blocked": blocked[:10],
        "decisionFrontier": decision_frontier[:10],
        "triageAttentionCount": int(triage.get("attentionCount") or 0),
        "escalations": escalations,
    }


def build_pm_status(cfg, state, graph, trace, days=30):
    """Build deterministic portfolio health overview, evidence-backed delivery risks, and backlog hygiene."""
    tasks = state.get("tasks") or []
    prs = state.get("prs") or []
    specs = state.get("specs") or {}
    triage = state.get("triage") or {}
    drift = state.get("drift") or {}
    worktrees = state.get("worktrees") or []
    scratch = state.get("scratchTickets") or []
    stats = compute_stats(cfg, days=days)

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    stale_backlog_days = int(resolve_pm_setting(cfg, "staleBacklogDays", 30) or 30)
    stale_ip_days = int(resolve_pm_setting(cfg, "staleInProgressDays", 7) or 7)

    open_tasks = [t for t in tasks if not t.get("completed")]
    delivery_open = [t for t in open_tasks if not t.get("isWayfinder")]
    open_prs = [p for p in prs if p.get("state") == "OPEN"]
    conflict_prs = [p for p in open_prs if str(p.get("mergeable") or "").upper() == "CONFLICTING"]
    failing_prs = [p for p in open_prs if (p.get("checks") or {}).get("state") == "fail"]
    removable_wts = [w for w in worktrees if w.get("status") == "REMOVABLE"]

    risks = []
    for cyc in (graph.get("cycles") or []):
        risks.append({
            "severity": "high",
            "kind": "dependency_cycle",
            "title": f"Circular dependency detected: {cyc['display']}",
            "evidence": f"issues {cyc['nodes']}",
        })
    for p in conflict_prs:
        risks.append({
            "severity": "high",
            "kind": "pr_merge_conflict",
            "title": f"PR #{p['number']} ({p['title']}) has merge conflicts",
            "evidence": p.get("headRefName") or f"PR #{p['number']}",
        })
    for p in failing_prs:
        risks.append({
            "severity": "high",
            "kind": "pr_ci_fail",
            "title": f"PR #{p['number']} ({p['title']}) has failing CI checks",
            "evidence": f"{p['checks']['fail']} failing check(s)",
        })
    for d in (drift.get("items") or []):
        if d.get("category") == "stale_in_progress":
            risks.append({
                "severity": "medium",
                "kind": "stale_in_progress",
                "title": d["title"],
                "evidence": f"threshold >= {stale_ip_days}d",
            })
        elif d.get("category") == "spec_issue_mismatch" and d.get("severity") == "high":
            risks.append({
                "severity": "high",
                "kind": "spec_issue_mismatch",
                "title": d["title"],
                "evidence": d.get("specPath") or d.get("ref"),
            })

    mw = stats.get("mergeWatch") or {}
    mw_total = int(mw.get("total") or 0)
    first_pass_rate = mw.get("firstPassMergeRate")
    if mw_total >= 3 and first_pass_rate is not None and first_pass_rate < 0.70:
        risks.append({
            "severity": "medium",
            "kind": "high_merge_rework",
            "title": f"Low first-pass merge rate: {round(first_pass_rate * 100)}% across {mw_total} merge-watch runs ({days}d)",
            "evidence": f"events.jsonl ({days}d window)",
        })

    for b in (graph.get("bottlenecks") or []):
        if b["unblocksTransitive"] >= 2:
            risks.append({
                "severity": "medium",
                "kind": "dependency_bottleneck",
                "title": f"Issue #{b['number']} blocks {b['unblocksTransitive']} downstream open issue(s)",
                "evidence": f"direct={b['unblocksDirect']}, transitive={b['unblocksTransitive']}",
            })

    verify_pending_tasks = [t for t in delivery_open if t.get("verifyPending")]
    if len(verify_pending_tasks) >= 3:
        risks.append({
            "severity": "medium",
            "kind": "verify_pending_backlog",
            "title": f"{len(verify_pending_tasks)} open issue(s) awaiting post-merge verification",
            "evidence": ", ".join(f"#{t['number']}" for t in verify_pending_tasks[:6]),
        })

    for req in (specs.get("requirements") or []):
        if req.get("status") != "archived" and req.get("overMaxLines"):
            risks.append({
                "severity": "low",
                "kind": "oversized_spec",
                "title": f"{req['id']} exceeds maxRequirementLines ({req['lines']}/{req['maxLines']})",
                "evidence": req["path"],
            })

    sev_rank = {"high": 0, "medium": 1, "low": 2}
    risks.sort(key=lambda r: (sev_rank.get(r["severity"], 9), r["kind"], r["title"]))

    # Backlog hygiene signals.
    stale_backlog = []
    for t in delivery_open:
        if t.get("bucket") != "todo":
            continue
        ref_dt = parse_iso_utc(t.get("updatedAt") or t.get("createdAt"))
        if ref_dt is not None:
            age_d = (now_utc - ref_dt).days
            if age_d >= stale_backlog_days:
                stale_backlog.append({
                    "number": t["number"],
                    "title": t["title"],
                    "staleDays": age_d,
                    "boardStatus": t["boardStatus"],
                })
    stale_backlog.sort(key=lambda x: (-x["staleDays"], x["number"]))

    unlinked_specs = [
        {"id": r["id"], "title": r["title"], "path": r["path"], "status": r["status"]}
        for r in (specs.get("requirements") or [])
        if r.get("status") not in ("archived", "completed") and not r.get("linkedIssue")
    ]
    unpromoted_scratch = [
        {"feature": f["feature"], "total": f["total"], "completed": f["completed"]}
        for f in scratch
        if f["completed"] < f["total"]
    ]
    duplicate_candidates = _find_duplicate_candidates(tasks)

    active_reqs = [r for r in (specs.get("requirements") or []) if r.get("status") != "archived"]
    return {
        "generatedAt": state["generatedAt"],
        "project": {
            "name": state["project"]["name"],
            "slug": state["project"]["slug"],
            "currentBranch": state["project"]["currentBranch"],
            "offline": state["project"]["offline"],
            "githubAvailable": state["project"]["githubAvailable"],
            "boardEnabled": state["project"]["boardEnabled"],
            "currentSprint": state["project"]["currentSprint"],
        },
        "warnings": state["warnings"],
        "health": {
            "tasksTotal": len(tasks),
            "tasksOpen": len(delivery_open),
            "tasksInProgress": sum(1 for t in delivery_open if t.get("bucket") == "in_progress"),
            "tasksTodo": sum(1 for t in delivery_open if t.get("bucket") == "todo"),
            "tasksFrontier": len(graph.get("frontier") or []),
            "tasksBlocked": sum(1 for t in delivery_open if t.get("isBlocked")),
            "tasksVerifyPending": len(verify_pending_tasks),
            "tasksNeedsHuman": sum(1 for t in delivery_open if t.get("needsHuman")),
            "wayfinderOpen": sum(1 for t in open_tasks if t.get("isWayfinder")),
            "prsOpen": len(open_prs),
            "prsConflicts": len(conflict_prs),
            "prsCiFail": len(failing_prs),
            "specsActive": len(active_reqs),
            "specsUnfinished": sum(1 for r in active_reqs if r.get("status") != "completed"),
            "triageAttention": int(triage.get("attentionCount") or 0),
            "driftHigh": int(drift.get("high") or 0),
            "driftMedium": int(drift.get("medium") or 0),
            "driftLow": int(drift.get("low") or 0),
            "graphCycles": len(graph.get("cycles") or []),
            "criticalPathLength": int((graph.get("criticalPath") or {}).get("length") or 0),
            "acTestCoveragePct": (trace.get("summary") or {}).get("testCoveragePct"),
            "worktreesRemovable": len(removable_wts),
        },
        "risks": risks,
        "backlog": {
            "staleBacklogDaysThreshold": stale_backlog_days,
            "staleOpenIssues": stale_backlog[:25],
            "unlinkedSpecs": unlinked_specs,
            "unpromotedScratch": unpromoted_scratch,
            "duplicateCandidates": duplicate_candidates,
            "triageAttention": {
                "unlabeled": len(triage.get("unlabeled") or []),
                "needsTriage": len(triage.get("needsTriage") or []),
                "needsInfoReplied": len(triage.get("needsInfoReplied") or []),
                "conflicts": len(triage.get("conflicts") or []),
            },
        },
    }


def build_reconcile_plan(cfg, state, graph, trace):
    """Classify all detected consistency drift into safe-mechanical, verify-required, and escalate-human."""
    items = []
    seen_keys = set()

    def add_item(tier, severity, category, title, detail, *, ref=None, issue_num=None, spec_path=None, cli_hint=None, action_kind=None, meta=None):
        key = (category, ref or "", title)
        if key in seen_keys:
            return
        seen_keys.add(key)
        items.append({
            "id": f"rec-{len(items) + 1:03d}",
            "tier": tier,
            "severity": severity,
            "category": category,
            "title": title,
            "detail": detail,
            "ref": ref,
            "issueNumber": issue_num,
            "specPath": spec_path,
            "cliHint": cli_hint,
            "actionKind": action_kind,
            "meta": meta or {},
        })

    # 1. Core drift checks from lib/project.py.
    for d in ((state.get("drift") or {}).get("items") or []):
        cat = d.get("category")
        if cat == "off_board_open_issue":
            tier = "safe-mechanical"
            action_kind = "board"
        elif cat == "spec_hygiene" and (d.get("severity") in ("high", "medium")):
            tier = "escalate-human"
            action_kind = None
        else:
            tier = "verify-required"
            action_kind = None
        add_item(
            tier,
            d.get("severity") or "medium",
            cat,
            d.get("title") or "",
            d.get("detail") or "",
            ref=d.get("ref"),
            issue_num=d.get("issueNumber"),
            spec_path=d.get("specPath"),
            cli_hint=d.get("cliHint"),
            action_kind=action_kind,
        )

    # 2. Removable worktrees (safe-mechanical via guarded sweep).
    for wt in (state.get("worktrees") or []):
        if wt.get("status") == "REMOVABLE":
            add_item(
                "safe-mechanical",
                "low",
                "removable_worktree",
                f"Merged & clean worktree `{wt.get('label')}` can be removed",
                f"Path `{wt['path']}` is merged into default branch with 0 dirty files and 0 leftovers.",
                ref=wt.get("branch") or wt["path"],
                issue_num=wt.get("issueNumber"),
                cli_hint="qstack worktree sweep --apply",
                action_kind="worktree",
                meta={"path": wt["path"], "branch": wt.get("branch")},
            )

    # 3. Graph cycles (escalate-human) & anomalies (verify-required).
    for cyc in (graph.get("cycles") or []):
        add_item(
            "escalate-human",
            "high",
            "dependency_cycle",
            f"Dependency cycle detected: {cyc['display']}",
            "Break the circular blocking edge on GitHub Issues before scheduling.",
            ref=cyc["display"],
            issue_num=cyc["nodes"][0] if cyc["nodes"] else None,
        )
    for anom in (graph.get("anomalies") or []):
        cat = anom.get("category")
        inum = anom.get("issueNumber")
        add_item(
            "verify-required",
            anom.get("severity") or "medium",
            cat,
            anom.get("detail") or cat,
            "Verify issue state and update GitHub manually once confirmed.",
            ref=f"#{inum}" if inum else None,
            issue_num=inum,
            cli_hint=f"qstack task status --issue {inum}" if inum else None,
        )

    # 4. Triage conflicting state labels (escalate-human).
    for conf in ((state.get("triage") or {}).get("conflicts") or []):
        inum = conf["number"]
        add_item(
            "escalate-human",
            "high",
            "triage_label_conflict",
            f"Issue #{inum} has conflicting triage state labels: {', '.join(conf.get('states') or [])}",
            "Resolve conflicting triage labels via `/qstack:triage` or manually.",
            ref=f"#{inum}",
            issue_num=inum,
            cli_hint=f"/qstack:triage #{inum}",
        )

    # 5. Traceability gaps (verify-required: never auto-check ACs or auto-edit tests).
    for gap in (trace.get("gaps") or []):
        if gap.get("kind") in ("untested_ac", "merged_pr_without_evidence"):
            add_item(
                "verify-required",
                gap.get("severity") or "low",
                gap["kind"],
                gap["detail"],
                "Add test AC reference or run `qstack verify` rather than editing specs without proof.",
                ref=gap.get("ref"),
                issue_num=gap.get("issueNumber"),
            )

    tier_rank = {"safe-mechanical": 0, "verify-required": 1, "escalate-human": 2}
    sev_rank = {"high": 0, "medium": 1, "low": 2}
    items.sort(key=lambda x: (tier_rank.get(x["tier"], 9), sev_rank.get(x["severity"], 9), x["category"], x.get("issueNumber") or 0))
    return {
        "total": len(items),
        "countsByTier": {
            "safe-mechanical": sum(1 for x in items if x["tier"] == "safe-mechanical"),
            "verify-required": sum(1 for x in items if x["tier"] == "verify-required"),
            "escalate-human": sum(1 for x in items if x["tier"] == "escalate-human"),
        },
        "items": items,
    }


def _pick_initial_board_status(board_info, board_cfg, task_bucket):
    """Pick a safe Projects v2 status option for an off-board open issue without guessing Done."""
    options = list((board_info or {}).get("statusOptions") or [])
    opt_by_low = {o.strip().lower(): o for o in options if isinstance(o, str) and o.strip()}
    in_prog = str(board_cfg.get("inProgress") or "In Progress").strip()
    if task_bucket == "in_progress":
        return opt_by_low.get(in_prog.lower())
    for cand in (board_cfg.get("statusOrder") or ["Todo", "Backlog", "Ready"]):
        low = str(cand or "").strip().lower()
        if not low or low == in_prog.lower() or low in DONE_STATUS_NAMES:
            continue
        if low in opt_by_low:
            return opt_by_low[low]
    for opt in options:
        low = opt.strip().lower()
        if low != in_prog.lower() and low not in DONE_STATUS_NAMES:
            return opt
    return None


def apply_reconcile_plan(cfg, state, plan, *, only=None, project_override=None):
    """Execute ONLY allowlisted `safe-mechanical` reconcile items under trusted team guardrails."""
    allowed_kinds = set(only) if only else {"board", "worktree"}
    trusted_data, policy_source = load_trusted_team_config(cfg, fetch=False)
    tasks_by_num = {t["number"]: t for t in (state.get("tasks") or [])}

    applied = []
    skipped = []
    failed = []

    safe_items = [it for it in (plan.get("items") or []) if it["tier"] == "safe-mechanical"]
    board_items = [it for it in safe_items if it["actionKind"] == "board" and "board" in allowed_kinds]
    wt_items = [it for it in safe_items if it["actionKind"] == "worktree" and "worktree" in allowed_kinds]

    for it in safe_items:
        if it["actionKind"] not in allowed_kinds:
            skipped.append({"id": it["id"], "category": it["category"], "reason": f"excluded by --only ({','.join(sorted(allowed_kinds))})"})

    # 1. Board sync for off-board open issues (read-only validated in update_board_item_fields).
    if board_items:
        trusted_board_cfg = trusted_data.get("board") or {}
        if not trusted_board_cfg.get("enabled"):
            for it in board_items:
                skipped.append({"id": it["id"], "category": it["category"], "reason": "board.enabled is false in trusted team config"})
        elif not (state.get("project") or {}).get("githubAvailable"):
            for it in board_items:
                skipped.append({"id": it["id"], "category": it["category"], "reason": "GitHub unavailable (offline mode)"})
        else:
            try:
                repo_slug = resolve_repo_slug(cfg)
                owner = repo_slug.split("/", 1)[0]
            except (RuntimeError, ValueError) as err:
                for it in board_items:
                    failed.append({"id": it["id"], "category": it["category"], "error": str(err)})
                repo_slug = None
                owner = None
            if repo_slug and owner:
                board_info = (state.get("project") or {}).get("board")
                for it in board_items:
                    inum = it.get("issueNumber")
                    task = tasks_by_num.get(inum) or {}
                    target_status = _pick_initial_board_status(board_info, trusted_board_cfg, task.get("bucket") or "todo")
                    if not target_status:
                        skipped.append({"id": it["id"], "category": it["category"], "issueNumber": inum, "reason": "no suitable non-Done status option on board"})
                        continue
                    try:
                        res = update_board_item_fields(
                            cfg,
                            repo_slug,
                            owner,
                            inum,
                            status=target_status,
                            project_override=project_override,
                        )
                        applied.append({
                            "id": it["id"],
                            "category": it["category"],
                            "issueNumber": inum,
                            "detail": f"Added #{inum} to board #{res['board']['number']} with Status '{res['status']}'",
                        })
                    except (RuntimeError, ValueError) as err:
                        failed.append({"id": it["id"], "category": it["category"], "issueNumber": inum, "error": str(err)})

    # 2. Guarded worktree sweep for REMOVABLE worktrees only.
    if wt_items:
        try:
            live_entries = scan_worktrees(cfg, fetch=False, worktree_cfg=trusted_data["worktree"])
            sweep_res = apply_worktree_sweep(cfg, live_entries, worktree_cfg=trusted_data["worktree"])
            for rem in sweep_res["removed"]:
                applied.append({
                    "id": "worktree-sweep",
                    "category": "removable_worktree",
                    "detail": f"Removed clean merged worktree `{rem['path']}` (branch={rem.get('branch') or 'detached'})",
                })
            for err_item in sweep_res["failed"]:
                failed.append({
                    "id": "worktree-sweep",
                    "category": "removable_worktree",
                    "error": f"{err_item['path']}: {err_item['error']}",
                })
        except RuntimeError as err:
            failed.append({"id": "worktree-sweep", "category": "removable_worktree", "error": str(err)})

    non_auto_count = sum(1 for it in (plan.get("items") or []) if it["tier"] != "safe-mechanical")
    emit_event(cfg, "pm.reconcile", {
        "applied": len(applied),
        "skipped": len(skipped),
        "failed": len(failed),
        "nonAutoRemaining": non_auto_count,
        "policySource": policy_source,
    })
    return {
        "policySource": policy_source,
        "allowedKinds": sorted(allowed_kinds),
        "applied": applied,
        "skipped": skipped,
        "failed": failed,
        "nonAutoRemaining": non_auto_count,
    }


def _print_status_text(payload):
    proj = payload["project"]
    h = payload["health"]
    print(f"Project: {proj['name']} ({proj['slug'] or 'local'}) | branch={proj['currentBranch']} | sprint={proj['currentSprint'] or '(none)'}")
    print(
        f"Tasks:   {h['tasksOpen']} open ({h['tasksInProgress']} in-progress, {h['tasksTodo']} todo, "
        f"{h['tasksFrontier']} frontier, {h['tasksBlocked']} blocked, {h['tasksVerifyPending']} verify-pending, "
        f"{h['tasksNeedsHuman']} needs-human)"
    )
    print(
        f"PRs:     {h['prsOpen']} open ({h['prsConflicts']} conflicts, {h['prsCiFail']} CI fail) | "
        f"Specs: {h['specsUnfinished']}/{h['specsActive']} unfinished | "
        f"AC test coverage: {h['acTestCoveragePct']}%" if h["acTestCoveragePct"] is not None
        else f"PRs:     {h['prsOpen']} open ({h['prsConflicts']} conflicts, {h['prsCiFail']} CI fail) | Specs: {h['specsUnfinished']}/{h['specsActive']} unfinished"
    )
    print(
        f"Graph:   {h['graphCycles']} cycle(s), critical path len={h['criticalPathLength']} | "
        f"Triage attention: {h['triageAttention']} | "
        f"Drift: {h['driftHigh']}H/{h['driftMedium']}M/{h['driftLow']}L | "
        f"Removable worktrees: {h['worktreesRemovable']}"
    )
    if payload["risks"]:
        print("\nDelivery risks:")
        for r in payload["risks"][:10]:
            print(f"  [{r['severity'].upper():6}] {r['title']} ({r['evidence']})")
    bl = payload["backlog"]
    if bl["staleOpenIssues"] or bl["unlinkedSpecs"] or bl["duplicateCandidates"]:
        print("\nBacklog hygiene:")
        if bl["staleOpenIssues"]:
            print(f"  - {len(bl['staleOpenIssues'])} stale open Todo issue(s) (>= {bl['staleBacklogDaysThreshold']}d)")
        if bl["unlinkedSpecs"]:
            print(f"  - {len(bl['unlinkedSpecs'])} active spec(s) with no linked GitHub issue")
        if bl["duplicateCandidates"]:
            print(f"  - {len(bl['duplicateCandidates'])} candidate duplicate pair(s) (needs semantic review)")
    if payload["warnings"]:
        print("\nWarnings:")
        for w in payload["warnings"]:
            print(f"  - {w}")


def _print_graph_text(payload):
    cp = payload["criticalPath"]
    print(f"Dependency graph: {payload['nodeCount']} node(s), {payload['edgeCount']} edge(s), cycles={len(payload['cycles'])}")
    if payload["cycles"]:
        print("\nCycles (ESCALATE):")
        for c in payload["cycles"]:
            print(f"  - {c['display']}")
    if cp["nodes"]:
        chain = " -> ".join(f"#{n['number']}" for n in cp["nodes"])
        print(f"\nCritical path ({cp['length']} node(s), weight={cp['totalWeight']} by {cp['weightBasis']}):")
        print(f"  {chain}")
    if payload["bottlenecks"]:
        print("\nTop blockers (by transitive unblock leverage):")
        for b in payload["bottlenecks"][:8]:
            print(f"  - #{b['number']} {b['title']} (direct={b['unblocksDirect']}, transitive={b['unblocksTransitive']})")
    print(f"\nActionable frontier ({len(payload['frontier'])}):")
    for f in payload["frontier"][:10]:
        cp_tag = " [critical-path]" if f["onCriticalPath"] else ""
        print(f"  - #{f['number']} {f['title']}{cp_tag}")
    if payload["anomalies"]:
        print(f"\nGraph anomalies ({len(payload['anomalies'])}):")
        for a in payload["anomalies"][:10]:
            print(f"  - [{a['severity'].upper()}] {a['detail']}")


def _print_trace_text(payload):
    s = payload["summary"]
    cov = f"{s['testCoveragePct']}%" if s["testCoveragePct"] is not None else "n/a"
    print(
        f"Traceability: {s['tracedItems']} item(s), {s['totalAcs']} AC(s) "
        f"(verified={s['verifiedAcs']}, tested={s['testedAcs']}, pr-only={s['prOnlyAcs']}, "
        f"untested={s['untestedAcs']}, unchecked-closed={s['uncheckedClosedAcs']}, testCoverage={cov}; "
        f"scanned {payload['scannedTestFiles']} test file(s))"
    )
    for it in payload["items"][:20]:
        label = it["reqId"] or f"#{it['issueNumber']}"
        icov = f"{it['testCoveragePct']}%" if it["testCoveragePct"] is not None else "n/a"
        print(f"  - {label:12} {it['title'][:60]} | ACs {it['acTested']}/{it['acTotal']} tested ({icov}) | PRs={len(it['prs'])} | evidence={it['evidenceCount']}")
    if payload["gaps"]:
        print(f"\nTraceability gaps ({len(payload['gaps'])}):")
        for g in payload["gaps"][:15]:
            print(f"  - [{g['severity'].upper():6}] {g['detail']}")


def _print_next_text(payload):
    print(
        f"Next recommendations: showing {len(payload['candidates'])} of {payload['totalActionable']} actionable "
        f"(blocked={payload['blockedCount']}, triageAttention={payload['triageAttentionCount']}, escalations={len(payload['escalations'])})"
    )
    for idx, c in enumerate(payload["candidates"], start=1):
        prio = f"[{c['priority']}] " if c.get("priority") else ""
        print(f"  {idx}. #{c['number']} {prio}{c['title']} (score={c['score']}, bucket={c['bucket']})")
        print(f"     Why:   {'; '.join(c['reasons'])}")
        print(f"     Route: {c['recommendedRoute']['command']} ({c['recommendedRoute']['why']})")
    if payload["decisionFrontier"]:
        print("\nWayfinder decision frontier:")
        for d in payload["decisionFrontier"][:5]:
            print(f"  - #{d['number']} {d['title']} -> {d['recommendedRoute']['command']}")
    if payload["escalations"]:
        print("\nEscalations (human action required):")
        for e in payload["escalations"][:10]:
            print(f"  - [{e['severity'].upper()}] {e['title']}: {e['reason']}")


def _print_reconcile_text(plan, apply_res=None):
    c = plan["countsByTier"]
    print(
        f"Reconcile audit: {plan['total']} item(s) "
        f"(safe-mechanical={c['safe-mechanical']}, verify-required={c['verify-required']}, escalate-human={c['escalate-human']})"
    )
    for tier in ("safe-mechanical", "verify-required", "escalate-human"):
        group = [it for it in plan["items"] if it["tier"] == tier]
        if not group:
            continue
        print(f"\n[{tier}] ({len(group)}):")
        for it in group:
            hint = f" -> {it['cliHint']}" if it.get("cliHint") else ""
            print(f"  - ({it['severity'].upper()}) {it['title']}{hint}")
    if apply_res is not None:
        print(
            f"\nApply summary (policy={apply_res['policySource']}): "
            f"applied={len(apply_res['applied'])}, skipped={len(apply_res['skipped'])}, "
            f"failed={len(apply_res['failed'])}, non-auto remaining={apply_res['nonAutoRemaining']}"
        )
        for a in apply_res["applied"]:
            print(f"  APPLIED: {a['detail']}")
        for s in apply_res["skipped"]:
            print(f"  SKIPPED: {s['category']} ({s['reason']})")
        for f in apply_res["failed"]:
            print(f"  FAILED:  {f['category']} ({f['error']})")


def _add_common_flags(p):
    p.add_argument("--offline", action="store_true", help="skip GitHub queries and inspect local repo state only")
    p.add_argument("--project", help="override GitHub Project number")
    p.add_argument("--json", dest="as_json", action="store_true", help="output machine-readable JSON")


def cmd_pm(cfg, args):
    parser = argparse.ArgumentParser(prog="qstack pm", allow_abbrev=False)
    sub = parser.add_subparsers(dest="subcmd")

    p_status = sub.add_parser("status", help="portfolio health, delivery risks, and backlog hygiene", allow_abbrev=False)
    _add_common_flags(p_status)
    p_status.add_argument("--days", type=int, default=30, help="event telemetry lookback window in days (default: 30)")

    p_graph = sub.add_parser("graph", help="dependency DAG analysis (cycles, critical path, bottlenecks)", allow_abbrev=False)
    _add_common_flags(p_graph)
    p_graph.add_argument("--include-closed", action="store_true", help="include closed issues in the dependency graph")
    p_graph.add_argument("--check", action="store_true", help="exit 1 if circular dependencies are detected")

    p_trace = sub.add_parser("trace", help="REQ -> AC -> Test -> Issue -> PR -> Evidence traceability", allow_abbrev=False)
    _add_common_flags(p_trace)
    p_trace.add_argument("--issue", help="filter traceability to a specific issue number")
    p_trace.add_argument("--req", help="filter traceability to a specific requirement ID (e.g. REQ-42)")

    p_next = sub.add_parser("next", help="transparent next-task recommendations with signal breakdown", allow_abbrev=False)
    _add_common_flags(p_next)
    p_next.add_argument("--limit", type=int, default=5, help="maximum recommendations to return (default: 5)")
    p_next.add_argument("--assignee", help="filter by assignee login, 'me', 'unassigned', or 'all'")
    p_next.add_argument("--exclude-in-progress", action="store_true", help="exclude tasks already In Progress")

    p_rec = sub.add_parser("reconcile", help="tiered drift audit and guarded safe-mechanical reconciliation", allow_abbrev=False)
    _add_common_flags(p_rec)
    p_rec.add_argument("--apply", action="store_true", help="execute allowlisted safe-mechanical actions only (board, worktree)")
    p_rec.add_argument("--only", help="comma-separated subset of safe-mechanical kinds: board,worktree")

    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if not ns.subcmd:
        parser.print_help(sys.stderr)
        return 2

    if not cfg.checkout:
        print("qstack: pm requires running inside a git repository", file=sys.stderr)
        return 1

    try:
        if ns.subcmd == "status":
            if ns.days < 1:
                raise ValueError("--days must be >= 1")
            state = collect_project_state(cfg, offline=ns.offline, project_override=ns.project)
            graph = build_dependency_graph(state, include_closed=False)
            trace = build_traceability_matrix(cfg, state)
            payload = build_pm_status(cfg, state, graph, trace, days=ns.days)
            if ns.as_json:
                json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                _print_status_text(payload)
            return 0

        if ns.subcmd == "graph":
            state = collect_project_state(cfg, offline=ns.offline, project_override=ns.project)
            payload = build_dependency_graph(state, include_closed=ns.include_closed)
            if ns.as_json:
                json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                _print_graph_text(payload)
            return 1 if (ns.check and payload["hasCycles"]) else 0

        if ns.subcmd == "trace":
            issue_num = parse_positive_int(ns.issue, "issue") if ns.issue else None
            state = collect_project_state(cfg, offline=ns.offline, project_override=ns.project)
            payload = build_traceability_matrix(cfg, state, issue_filter=issue_num, req_filter=ns.req)
            if ns.as_json:
                json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                _print_trace_text(payload)
            return 0

        if ns.subcmd == "next":
            if ns.limit < 1:
                raise ValueError("--limit must be >= 1")
            state = collect_project_state(cfg, offline=ns.offline, project_override=ns.project)
            graph = build_dependency_graph(state, include_closed=False)
            payload = compute_next_recommendations(
                cfg,
                state,
                graph,
                limit=ns.limit,
                assignee=ns.assignee,
                include_in_progress=not ns.exclude_in_progress,
                offline=ns.offline,
            )
            if ns.as_json:
                json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                _print_next_text(payload)
            return 0

        if ns.subcmd == "reconcile":
            only_kinds = None
            if ns.only:
                raw_kinds = [tok.strip().lower() for tok in ns.only.split(",") if tok.strip()]
                valid_kinds = {"board", "worktree"}
                invalid = [k for k in raw_kinds if k not in valid_kinds]
                if invalid or not raw_kinds:
                    raise ValueError(f"--only must be a comma-separated subset of {sorted(valid_kinds)} (got {ns.only!r})")
                only_kinds = set(raw_kinds)
            state = collect_project_state(cfg, offline=ns.offline, project_override=ns.project)
            graph = build_dependency_graph(state, include_closed=False)
            trace = build_traceability_matrix(cfg, state)
            plan = build_reconcile_plan(cfg, state, graph, trace)
            apply_res = None
            if ns.apply:
                apply_res = apply_reconcile_plan(cfg, state, plan, only=only_kinds, project_override=ns.project)
            out = {"plan": plan, "applied": apply_res}
            if ns.as_json:
                json.dump(out, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                _print_reconcile_text(plan, apply_res=apply_res)
            if apply_res and apply_res["failed"]:
                return 1
            return 0
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2
    except RuntimeError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 1
    return 2
