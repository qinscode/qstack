"""Project-scoped data collection, parsing, and progress aggregation for `qstack dashboard`.

Standard library only (Python 3.12+ safe). Every external or optional source degrades
cleanly with warnings so both GitHub-connected and offline/local-only projects render
complete, accurate progress data.
"""

from collections import Counter
import datetime
import json
import os
import re
import secrets

from lib.adapters import parse_frontmatter
from lib.autopilot import _list_runs, resolve_autopilot_dir
from lib.board import (
    fetch_board_fields,
    resolve_board,
    resolve_repo_slug,
    sprint_name,
)
from lib.common import git, on_path, read_json, run_cmd, utc_now_iso, write_atomic
from lib.events import _read_events, compute_stats, parse_iso_utc, resolve_event_log_path
from lib.evidence import check_evidence, read_evidence_records
from lib.task import (
    extract_acceptance_criteria,
    extract_issue_number_from_branch,
    list_files_recursive,
    _pr_matches_issue,
)
from lib.trail import audit_trail, read_trail_rows
from lib.worktree import parse_worktree_list_porcelain, scan_worktrees

CHECKBOX_RE = re.compile(r"^(\s*(?:[-*+]|\d+\.)\s+\[)([ xX])(\]\s+)(.*)$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
REQ_ID_RE = re.compile(r"\b((?:REQ|BUG|SPEC|RFC|EPIC)-\d+[A-Za-z0-9_-]*)\b")
REQ_ISSUE_NUM_RE = re.compile(r"^(?:REQ|BUG)-(\d+)$", re.I)
AC_HEADING_RE = re.compile(r"^#{3,4}\s+((?:(?:REQ|BUG|SPEC)-\d+\s+)?AC-\d+[A-Za-z0-9_-]*)(?:\s*[—–:\-]\s*(.*))?$", re.I)
ISSUE_REF_RE = re.compile(r"#(\d+)\b")
LINK_TARGET_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)|`([^`\s]+\.md)`")
DONE_STATUS_NAMES = {"done", "completed", "closed", "shipped", "released", "merged"}
IN_PROGRESS_STATUS_NAMES = {"in progress", "in review", "review", "active", "doing", "wip", "verifying"}
ARCHIVED_STATUS_KEYWORDS = ("legacy", "abandoned", "superseded", "deprecated", "withdrawn", "obsolete", "not planned")
VERIFY_PENDING_LABEL_RE = re.compile(
    r"(?:verify[-_ ]?later|verify[-_ ]?pending|needs[-_ ]?verif|pending[-_ ]?verif|awaiting[-_ ]?verif|\buat\b|acceptance[-_ ]?pending)",
    re.I,
)
NEEDS_HUMAN_LABEL_RE = re.compile(r"(?:ready[-_ ]?for[-_ ]?human|needs[-_ ]?human|needs[-_ ]?triage|\bblocked\b)", re.I)
AC_SECTION_HEADINGS = {
    "acceptance criteria",
    "cross-child acceptance criteria",
    "verification",
    "verification checklist",
    "acceptance checklist",
}
NON_AC_SECTION_HEADINGS = {
    "affected components",
    "out of scope",
    "non-goals",
    "compatibility",
}
WAYFINDER_TYPES = ("research", "prototype", "grilling", "task")


def _safe_pct(done, total):
    if not total or total <= 0:
        return None
    return round((done / total) * 100)


def _iter_non_fenced_lines(text):
    """Yield `(line_no_1based, line_text)` for lines outside fenced code blocks."""
    in_fence = False
    for idx, line in enumerate(str(text or "").replace("\r", "").split("\n"), start=1):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            yield idx, line


def _strip_code_fences(text):
    """Yield non-fenced lines from markdown text."""
    for _idx, line in _iter_non_fenced_lines(text):
        yield line


def parse_markdown_checkboxes(text, max_items=80):
    """Extract markdown checkboxes outside fenced code blocks with 1-based line numbers."""
    total = 0
    completed = 0
    items = []
    for line_no, line in _iter_non_fenced_lines(text):
        m = CHECKBOX_RE.match(line)
        if not m:
            continue
        checked = m.group(2).lower() == "x"
        label = m.group(4).strip()
        total += 1
        if checked:
            completed += 1
        if len(items) < max_items:
            items.append({"checked": checked, "text": label, "line": line_no})
    return {
        "total": total,
        "completed": completed,
        "pct": _safe_pct(completed, total),
        "items": items,
    }


def parse_spec_acceptance_criteria(text, max_items=80):
    """Extract acceptance criteria from a requirement doc without counting Affected Components checkboxes.

    Prefers `- [ ]` / `- [x]` checkboxes inside `## Acceptance Criteria` (and related verification
    sections). Also extracts `### AC-nn` Given/When/Then headings when specs define criteria as
    subheadings rather than checkboxes. Falls back to document checkboxes outside non-AC sections
    (`## Affected Components`, `## Out of Scope`) for compact specs that omit an AC heading.
    """
    ac_section_cbs = []
    ac_headings = []
    fallback_cbs = []
    current_h2 = ""
    in_ac_section = False
    in_non_ac_section = False

    for line_no, line in _iter_non_fenced_lines(text):
        hm = re.match(r"^(#{2,4})[ \t]+(.*)$", line.strip())
        if hm:
            lvl = len(hm.group(1))
            heading_text = hm.group(2).strip()
            heading_norm = heading_text.lower()
            if lvl == 2:
                current_h2 = heading_norm
                in_ac_section = heading_norm in AC_SECTION_HEADINGS or "acceptance criteria" in heading_norm
                in_non_ac_section = heading_norm in NON_AC_SECTION_HEADINGS
                continue
            if in_ac_section:
                acm = AC_HEADING_RE.match(line.strip())
                if acm:
                    ac_headings.append({
                        "id": acm.group(1).strip(),
                        "title": (acm.group(2) or "").strip() or acm.group(1).strip(),
                        "line": line_no,
                    })
                continue

        cm = CHECKBOX_RE.match(line)
        if not cm:
            continue
        checked = cm.group(2).lower() == "x"
        label = cm.group(4).strip()
        entry = {"checked": checked, "text": label, "line": line_no, "section": current_h2 or None}
        if in_ac_section:
            ac_section_cbs.append(entry)
        elif not in_non_ac_section:
            fallback_cbs.append(entry)

    if ac_section_cbs:
        chosen = ac_section_cbs
        ac_format = "checkboxes"
    elif ac_headings:
        chosen = []
        ac_format = "headings"
    else:
        chosen = fallback_cbs
        ac_format = "checkboxes" if chosen else "none"

    total = len(chosen)
    completed = sum(1 for item in chosen if item["checked"])
    return {
        "total": total,
        "completed": completed,
        "pct": _safe_pct(completed, total),
        "items": chosen[:max_items],
        "format": ac_format,
        "headingsCount": len(ac_headings),
        "headings": ac_headings[:max_items],
    }


def parse_issue_acceptance_criteria(body):
    """Parse acceptance criteria checkboxes from an issue body, preferring the AC section."""
    ac_text = extract_acceptance_criteria(body)
    if ac_text and not ac_text.strip().startswith("(none"):
        parsed = parse_markdown_checkboxes(ac_text)
        if parsed["total"] > 0:
            return parsed
    return parse_markdown_checkboxes(body)


def _extract_markdown_section(body, heading_name):
    """Return lines inside a `## <heading_name>` section until the next heading of equal/higher level."""
    lines = str(body or "").replace("\r", "").split("\n")
    target = heading_name.strip().lower()
    in_sec = False
    depth = 0
    collected = []
    for line in lines:
        hm = re.match(r"^(#+)[ \t]+(.*)$", line)
        if hm:
            lvl = len(hm.group(1))
            title = hm.group(2).strip().lower()
            if in_sec and lvl <= depth:
                break
            if not in_sec and title == target:
                in_sec = True
                depth = lvl
                continue
        if in_sec:
            collected.append(line)
    # Strip HTML comments.
    cleaned = re.sub(r"<!--.*?-->", "", "\n".join(collected), flags=re.S).strip()
    return cleaned


def _extract_bullets(section_text):
    items = []
    for line in str(section_text or "").splitlines():
        m = re.match(r"^\s*[-*+]\s+(.*)$", line)
        if m and m.group(1).strip():
            items.append(m.group(1).strip())
    return items


def _strip_comment_marker(body):
    text = str(body or "").strip()
    text = re.sub(r"^<!--\s*task:(?:status|milestone)\s*-->\s*", "", text, flags=re.I)
    return text.strip()


def _extract_task_comments(comments):
    """Extract latest `<!-- task:status -->` note and `<!-- task:milestone -->` timeline entries."""
    status_notes = []
    milestones = []
    for c in comments or []:
        if not isinstance(c, dict):
            continue
        body = str(c.get("body") or "")
        author = ((c.get("author") or c.get("user") or {}).get("login")) or "?"
        updated = str(c.get("updatedAt") or c.get("updated_at") or c.get("createdAt") or "")
        if body.startswith("<!-- task:status -->"):
            status_notes.append({
                "author": author,
                "updatedAt": updated,
                "body": _strip_comment_marker(body),
            })
        elif body.startswith("<!-- task:milestone -->"):
            milestones.append({
                "author": author,
                "updatedAt": updated,
                "body": _strip_comment_marker(body),
            })
    status_notes.sort(key=lambda x: x["updatedAt"])
    milestones.sort(key=lambda x: x["updatedAt"], reverse=True)
    return (status_notes[-1] if status_notes else None), milestones[:10]


def _summarize_pr_checks(pr_obj):
    """Summarize PR statusCheckRollup into pass/fail/pending/none."""
    rollup = pr_obj.get("statusCheckRollup")
    if not isinstance(rollup, list) or not rollup:
        return {"state": "none", "pass": 0, "fail": 0, "pending": 0, "total": 0}
    passed = 0
    failed = 0
    pending = 0
    for item in rollup:
        if not isinstance(item, dict):
            continue
        conclusion = str(item.get("conclusion") or "").upper()
        status = str(item.get("status") or item.get("state") or "").upper()
        if conclusion in ("SUCCESS", "SKIPPED", "NEUTRAL") or status == "SUCCESS":
            passed += 1
        elif conclusion in ("FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE") or status in ("FAILURE", "ERROR"):
            failed += 1
        else:
            pending += 1
    total = passed + failed + pending
    if total == 0:
        state = "none"
    elif failed > 0:
        state = "fail"
    elif pending > 0:
        state = "pending"
    else:
        state = "pass"
    return {"state": state, "pass": passed, "fail": failed, "pending": pending, "total": total}


def _collect_github_board(cfg, owner, project_override, warnings):
    if not (cfg.data.get("board") or {}).get("enabled"):
        return None
    try:
        board = resolve_board(cfg, owner, project_override)
        fields = fetch_board_fields(cfg, board["number"], owner)
    except (RuntimeError, ValueError) as err:
        warnings.append(f"GitHub Project board lookup skipped: {err}")
        return None

    board_cfg = cfg.data["board"]
    status_field = next((f for f in fields if f.get("name") == board_cfg["statusField"]), None)
    status_options = [o.get("name") for o in ((status_field or {}).get("options") or []) if o.get("name")]

    sprint_cfg = board_cfg.get("sprint")
    sprint_options = []
    if isinstance(sprint_cfg, dict) and sprint_cfg.get("field"):
        sprint_field = next((f for f in fields if f.get("name") == sprint_cfg["field"]), None)
        sprint_options = [o.get("name") for o in ((sprint_field or {}).get("options") or []) if o.get("name")]

    return {
        "number": board["number"],
        "title": board["title"],
        "id": board["id"],
        "statusField": board_cfg["statusField"],
        "statusOptions": status_options,
        "sprintField": sprint_cfg.get("field") if isinstance(sprint_cfg, dict) else None,
        "sprintOptions": sprint_options,
    }


def _fetch_issues_graphql(cfg, repo_slug, state_qualifier, limit, board_info):
    """Fetch open or closed issues with board fields, sub-issues, and recent comments in paginated GraphQL calls."""
    status_field = board_info["statusField"]
    sprint_field = board_info.get("sprintField")
    sort_part = " sort:updated-desc" if state_qualifier == "closed" else ""
    search_q = f"repo:{repo_slug} is:issue is:{state_qualifier}{sort_part}"

    if sprint_field:
        gql = (
            "query($q: String!, $first: Int!, $after: String, $statusField: String!, $sprintField: String!) { "
            "search(query: $q, type: ISSUE, first: $first, after: $after) { "
            "issueCount pageInfo { hasNextPage endCursor } "
            "nodes { ... on Issue { "
            "number title state url body createdAt updatedAt closedAt "
            "assignees(first: 10) { nodes { login } } "
            "labels(first: 20) { nodes { name color } } "
            "subIssuesSummary { total completed } "
            "comments(last: 15) { nodes { body updatedAt author { login } } } "
            "projectItems(first: 20) { nodes { "
            "project { ... on ProjectV2 { id } } "
            "statusVal: fieldValueByName(name: $statusField) { ... on ProjectV2ItemFieldSingleSelectValue { name } } "
            "sprintVal: fieldValueByName(name: $sprintField) { ... on ProjectV2ItemFieldSingleSelectValue { name } } "
            "} } } } } }"
        )
    else:
        gql = (
            "query($q: String!, $first: Int!, $after: String, $statusField: String!) { "
            "search(query: $q, type: ISSUE, first: $first, after: $after) { "
            "issueCount pageInfo { hasNextPage endCursor } "
            "nodes { ... on Issue { "
            "number title state url body createdAt updatedAt closedAt "
            "assignees(first: 10) { nodes { login } } "
            "labels(first: 20) { nodes { name color } } "
            "subIssuesSummary { total completed } "
            "comments(last: 15) { nodes { body updatedAt author { login } } } "
            "projectItems(first: 20) { nodes { "
            "project { ... on ProjectV2 { id } } "
            "statusVal: fieldValueByName(name: $statusField) { ... on ProjectV2ItemFieldSingleSelectValue { name } } "
            "} } } } } }"
        )

    items = []
    cursor = None
    while len(items) < limit:
        batch = min(50, limit - len(items))
        argv = [
            "gh", "api", "graphql",
            "-f", f"query={gql}",
            "-f", f"q={search_q}",
            "-F", f"first={batch}",
            "-f", f"statusField={status_field}",
        ]
        if sprint_field:
            argv.extend(["-f", f"sprintField={sprint_field}"])
        if cursor is not None:
            argv.extend(["-f", f"after={cursor}"])
        res = run_cmd(argv, cwd=cfg.cwd)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or f"exit {res.returncode}").strip())
        payload = json.loads(res.stdout or "{}")
        if payload.get("errors"):
            raise RuntimeError(json.dumps(payload["errors"]))
        search_data = (payload.get("data") or {}).get("search") or {}
        nodes = [n for n in (search_data.get("nodes") or []) if isinstance(n, dict) and n.get("number")]
        for n in nodes:
            pnodes = ((n.get("projectItems") or {}).get("nodes")) or []
            pitem = next((p for p in pnodes if ((p or {}).get("project") or {}).get("id") == board_info["id"]), None)
            if pitem is None:
                board_status = "Not on the board"
                board_sprint = None
            else:
                st_val = pitem.get("statusVal") or pitem.get("fieldValueByName") or {}
                board_status = st_val.get("name") or "No status"
                sp_val = pitem.get("sprintVal") or {}
                board_sprint = sp_val.get("name") or None
            items.append({
                "number": int(n["number"]),
                "title": n.get("title") or "",
                "state": str(n.get("state") or "OPEN").upper(),
                "url": n.get("url") or f"https://github.com/{repo_slug}/issues/{n['number']}",
                "body": n.get("body") or "",
                "createdAt": n.get("createdAt") or "",
                "updatedAt": n.get("updatedAt") or "",
                "closedAt": n.get("closedAt"),
                "assignees": [a.get("login") for a in ((n.get("assignees") or {}).get("nodes") or []) if a.get("login")],
                "labels": [
                    {"name": lb.get("name") or "", "color": lb.get("color") or ""}
                    for lb in ((n.get("labels") or {}).get("nodes") or [])
                    if lb.get("name")
                ],
                "subIssuesSummary": n.get("subIssuesSummary") or {"total": 0, "completed": 0},
                "comments": ((n.get("comments") or {}).get("nodes")) or [],
                "boardStatus": board_status,
                "sprint": board_sprint,
            })
        page_info = search_data.get("pageInfo") or {}
        if not page_info.get("hasNextPage") or not page_info.get("endCursor") or not nodes:
            break
        cursor = page_info["endCursor"]
    return items


def _fetch_issues_cli(cfg, repo_slug, state_qualifier, limit):
    """Fallback issue fetch via `gh issue list` when board is disabled or GraphQL fields are unsupported."""
    json_fields_full = "number,title,state,url,body,labels,assignees,createdAt,updatedAt,closedAt,subIssuesSummary,comments"
    json_fields_basic = "number,title,state,url,body,labels,assignees,createdAt,updatedAt,closedAt"
    res = run_cmd([
        "gh", "issue", "list", "--repo", repo_slug, "--state", state_qualifier,
        "--limit", str(limit), "--json", json_fields_full,
    ], cwd=cfg.cwd)
    if res.returncode != 0:
        res = run_cmd([
            "gh", "issue", "list", "--repo", repo_slug, "--state", state_qualifier,
            "--limit", str(limit), "--json", json_fields_basic,
        ], cwd=cfg.cwd)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout or f"exit {res.returncode}").strip())
    raw_list = json.loads(res.stdout or "[]") or []
    items = []
    for n in raw_list:
        if not isinstance(n, dict) or not n.get("number"):
            continue
        state = str(n.get("state") or state_qualifier).upper()
        assignees = []
        for a in (n.get("assignees") or []):
            if isinstance(a, dict) and a.get("login"):
                assignees.append(a["login"])
            elif isinstance(a, str) and a:
                assignees.append(a)
        labels = []
        for lb in (n.get("labels") or []):
            if isinstance(lb, dict) and lb.get("name"):
                labels.append({"name": lb["name"], "color": lb.get("color") or ""})
            elif isinstance(lb, str) and lb:
                labels.append({"name": lb, "color": ""})
        items.append({
            "number": int(n["number"]),
            "title": n.get("title") or "",
            "state": state,
            "url": n.get("url") or f"https://github.com/{repo_slug}/issues/{n['number']}",
            "body": n.get("body") or "",
            "createdAt": n.get("createdAt") or "",
            "updatedAt": n.get("updatedAt") or "",
            "closedAt": n.get("closedAt"),
            "assignees": assignees,
            "labels": labels,
            "subIssuesSummary": n.get("subIssuesSummary") or {"total": 0, "completed": 0},
            "comments": n.get("comments") or [],
            "boardStatus": "Done" if state == "CLOSED" else "Todo",
            "sprint": None,
        })
    return items


def _fetch_prs(cfg, repo_slug, warnings):
    """Fetch open and recent merged PRs via `gh pr list`."""
    prs = []
    for state, limit in (("open", 100), ("merged", 50)):
        fields_full = (
            "number,title,state,url,headRefName,isDraft,mergeable,createdAt,updatedAt,"
            "mergedAt,author,closingIssuesReferences,statusCheckRollup"
        )
        fields_basic = "number,title,state,url,headRefName,isDraft,createdAt,updatedAt,mergedAt,author,closingIssuesReferences"
        res = run_cmd([
            "gh", "pr", "list", "--repo", repo_slug, "--state", state,
            "--limit", str(limit), "--json", fields_full,
        ], cwd=cfg.cwd)
        if res.returncode != 0:
            res = run_cmd([
                "gh", "pr", "list", "--repo", repo_slug, "--state", state,
                "--limit", str(limit), "--json", fields_basic,
            ], cwd=cfg.cwd)
        if res.returncode != 0:
            warnings.append(f"GitHub PR list ({state}) unavailable: {(res.stderr or res.stdout).strip()[:160]}")
            continue
        try:
            raw = json.loads(res.stdout or "[]") or []
        except ValueError:
            continue
        for p in raw:
            if not isinstance(p, dict) or not p.get("number"):
                continue
            author_obj = p.get("author")
            author = author_obj.get("login") if isinstance(author_obj, dict) else (str(author_obj) if author_obj else "")
            checks = _summarize_pr_checks(p)
            raw_closing = p.get("closingIssuesReferences")
            if isinstance(raw_closing, dict):
                closing_refs = raw_closing.get("nodes") or []
            elif isinstance(raw_closing, list):
                closing_refs = raw_closing
            else:
                closing_refs = []
            prs.append({
                "number": int(p["number"]),
                "title": p.get("title") or "",
                "state": str(p.get("state") or state).upper(),
                "url": p.get("url") or f"https://github.com/{repo_slug}/pull/{p['number']}",
                "headRefName": p.get("headRefName") or "",
                "isDraft": bool(p.get("isDraft")),
                "mergeable": p.get("mergeable") or "",
                "createdAt": p.get("createdAt") or "",
                "updatedAt": p.get("updatedAt") or "",
                "mergedAt": p.get("mergedAt"),
                "author": author,
                "closingIssuesReferences": closing_refs,
                "checks": checks,
            })
    # Deduplicate by PR number.
    seen = {}
    for p in prs:
        seen[p["number"]] = p
    return sorted(seen.values(), key=lambda x: x["number"], reverse=True)


def collect_github(cfg, offline=False, project_override=None, warnings=None):
    """Collect GitHub Projects v2 board, open+closed issues, PRs, and Wayfinder maps."""
    warnings = warnings if warnings is not None else []
    empty = {"available": False, "board": None, "issues": [], "prs": [], "wayfinder": {"maps": [], "tickets": []}}
    if offline:
        return empty
    if not on_path("gh"):
        warnings.append("gh CLI not on PATH; showing local repository data only.")
        return empty

    try:
        repo_slug = resolve_repo_slug(cfg)
    except (RuntimeError, ValueError) as err:
        warnings.append(f"GitHub repo slug could not be resolved ({err}); showing local data only.")
        return empty
    if not repo_slug or "/" not in repo_slug:
        return empty

    owner = repo_slug.split("/", 1)[0]
    dash_cfg = cfg.data.get("dashboard") or {}
    open_limit = int(dash_cfg.get("issueLimit") or 200)
    closed_limit = int(dash_cfg.get("closedIssueLimit") or 50)

    board_info = _collect_github_board(cfg, owner, project_override, warnings)
    raw_issues = []
    gh_ok = False
    for state_q, lim in (("open", open_limit), ("closed", closed_limit)):
        fetched = None
        if board_info is not None:
            try:
                fetched = _fetch_issues_graphql(cfg, repo_slug, state_q, lim, board_info)
                gh_ok = True
            except (RuntimeError, ValueError) as err:
                warnings.append(f"GraphQL {state_q} issue query failed ({str(err)[:140]}); falling back to `gh issue list`.")
        if fetched is None:
            try:
                fetched = _fetch_issues_cli(cfg, repo_slug, state_q, lim)
                gh_ok = True
            except (RuntimeError, ValueError) as err:
                warnings.append(f"GitHub {state_q} issue list unavailable: {str(err)[:160]}")
                fetched = []
        raw_issues.extend(fetched)

    # Deduplicate by issue number (prefer first/open entry if duplicated).
    by_num = {}
    for item in raw_issues:
        num = item["number"]
        if num not in by_num:
            by_num[num] = item
    issues = sorted(by_num.values(), key=lambda x: x["number"], reverse=True)

    prs = _fetch_prs(cfg, repo_slug, warnings) if gh_ok else []

    # Separate Wayfinder maps & decision tickets (still keep them in issues list as well).
    wf_maps = []
    wf_tickets = []
    for it in issues:
        label_names = {lb["name"].lower() for lb in it["labels"]}
        if "wayfinder:map" in label_names:
            body = it.get("body") or ""
            dest = _extract_markdown_section(body, "Destination")
            decisions = _extract_bullets(_extract_markdown_section(body, "Decisions so far"))
            fog = _extract_bullets(_extract_markdown_section(body, "Not yet specified"))
            out_of_scope = _extract_bullets(_extract_markdown_section(body, "Out of scope"))
            sub = it.get("subIssuesSummary") or {}
            wf_maps.append({
                "number": it["number"],
                "title": it["title"],
                "state": it["state"],
                "url": it["url"],
                "destination": dest,
                "decisionsCount": len(decisions),
                "decisions": decisions[:20],
                "fogCount": len(fog),
                "fog": fog[:20],
                "outOfScopeCount": len(out_of_scope),
                "subIssues": {
                    "total": int(sub.get("total") or 0),
                    "completed": int(sub.get("completed") or 0),
                    "pct": _safe_pct(int(sub.get("completed") or 0), int(sub.get("total") or 0)),
                },
            })
        else:
            for wf_type in WAYFINDER_TYPES:
                if f"wayfinder:{wf_type}" in label_names:
                    wf_tickets.append({
                        "number": it["number"],
                        "title": it["title"],
                        "state": it["state"],
                        "url": it["url"],
                        "type": wf_type,
                        "claimed": bool(it["assignees"]),
                        "assignees": it["assignees"],
                    })
                    break

    return {
        "available": gh_ok,
        "board": board_info,
        "issues": issues,
        "prs": prs,
        "wayfinder": {"maps": wf_maps, "tickets": wf_tickets},
    }


def _scan_markdown_files(root_dir, base_checkout, skip_dirs=None, skip_files=None):
    """Return sorted relative paths of markdown docs (skipping README/templates/hidden)."""
    if not root_dir or not os.path.isdir(root_dir):
        return []
    skip_d = {d.lower() for d in (skip_dirs or ())}
    skip_f = {f.lower() for f in (skip_files or ())}
    found = []
    for cur_root, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = sorted(
            d for d in dirnames
            if not d.startswith(".") and not d.startswith("_") and d.lower() not in skip_d
        )
        for fname in sorted(filenames):
            low_name = fname.lower()
            if not low_name.endswith(".md"):
                continue
            if low_name == "readme.md" or low_name in skip_f or fname.startswith("_") or fname.startswith("."):
                continue
            full = os.path.join(cur_root, fname)
            if os.path.islink(full):
                continue
            found.append((full, os.path.relpath(full, base_checkout).replace(os.sep, "/")))
    return found


def _parse_requirements_index(req_dir, checkout_root):
    """Parse optional `<requirementDir>/index.md` delivery-state table if present."""
    by_path = {}
    by_id = {}
    if not req_dir:
        return by_path, by_id
    idx_file = os.path.join(req_dir, "index.md")
    if not os.path.isfile(idx_file) or os.path.islink(idx_file):
        return by_path, by_id
    try:
        with open(idx_file, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return by_path, by_id

    for line in _strip_code_fences(text):
        stripped = line.strip()
        if not stripped.startswith("|") or stripped.startswith("|---") or stripped.startswith("| ---"):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if len(cells) < 4:
            continue
        lm = re.search(r"\[([^\]]+)\]\(([^)\s]+)\)", cells[0])
        if not lm:
            continue
        req_id = lm.group(1).strip()
        rel_link = lm.group(2).strip().split("#", 1)[0]
        state_val = cells[3].strip()
        if not state_val or state_val.lower() in ("status", "state", "delivery"):
            continue
        release_val = cells[4].strip() if len(cells) >= 5 else ""
        if release_val in ("—", "-", "–", ""):
            release_val = None
        entry = {"computedState": state_val, "release": release_val}
        resolved = os.path.normpath(os.path.join(req_dir, rel_link))
        rel_repo = os.path.relpath(resolved, checkout_root).replace(os.sep, "/")
        by_path[rel_repo] = entry
        by_id[req_id.upper()] = entry
    return by_path, by_id


def _resolve_design_link(raw_line, doc_dir, checkout_root):
    if not raw_line:
        return None
    m = LINK_TARGET_RE.search(raw_line)
    target = (m.group(1) or m.group(2)) if m else None
    if not target:
        return None
    if target.startswith(("http://", "https://")):
        return {"path": target, "exists": True, "lines": None, "external": True}
    target_clean = target.split("#", 1)[0]
    candidates = [
        os.path.normpath(os.path.join(doc_dir, target_clean)),
        os.path.normpath(os.path.join(checkout_root, target_clean)),
    ]
    real_root = os.path.realpath(checkout_root)
    for cand in candidates:
        real_cand = os.path.realpath(cand)
        if not (real_cand == real_root or real_cand.startswith(real_root + os.sep)):
            continue
        if os.path.isfile(cand):
            try:
                with open(cand, encoding="utf-8", errors="replace") as fh:
                    line_count = sum(1 for _ in fh)
            except OSError:
                line_count = None
            return {
                "path": os.path.relpath(cand, checkout_root).replace(os.sep, "/"),
                "exists": True,
                "lines": line_count,
                "external": False,
            }
    return {"path": target_clean, "exists": False, "lines": None, "external": False}


def collect_specs(cfg):
    """Scan requirement docs (`spec.large.requirementDir`), design docs, and ADRs."""
    root = cfg.checkout or cfg.main_checkout or cfg.cwd
    spec_cfg = cfg.data.get("spec") or {}
    large = spec_cfg.get("large") or {}
    docs_cfg = cfg.data.get("docs") or {}
    max_req_lines = int(spec_cfg.get("maxRequirementLines") or 400)
    max_des_lines = int(spec_cfg.get("maxDesignLines") or 800)
    design_prefix = str(large.get("designLinePrefix") or "**Design:**")

    req_dir_rel = large.get("requirementDir")
    req_dir = os.path.join(root, req_dir_rel) if req_dir_rel else None
    index_by_path, index_by_id = _parse_requirements_index(req_dir, root)
    requirements = []
    linked_design_paths = set()

    for full, rel in _scan_markdown_files(req_dir, root, skip_dirs=("evidence",), skip_files=("index.md",)):
        try:
            with open(full, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            mtime = datetime.datetime.fromtimestamp(os.path.getmtime(full), datetime.timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
        except OSError:
            continue

        lines = text.splitlines()
        line_count = len(lines)
        fm = parse_frontmatter(text)

        title = ""
        issue_num = None
        design_info = None
        explicit_status = fm.get("status") or None
        priority = fm.get("priority") or None

        if fm.get("issue") and str(fm["issue"]).lstrip("#").isdigit():
            issue_num = int(str(fm["issue"]).lstrip("#"))

        for line in lines[:80]:
            stripped = line.strip()
            if not title and stripped.startswith("# "):
                title = stripped[2:].strip()
            if issue_num is None:
                im = re.match(r"^\*\*Issue:\*\*\s*#(\d+)\b", stripped, re.I)
                if im:
                    issue_num = int(im.group(1))
            if not explicit_status:
                sm = re.match(r"^\*\*Status:\*\*\s*(.+)$", stripped, re.I)
                if sm:
                    raw_status_line = sm.group(1).strip()
                    # Split metadata fields joined by `·` or `|` on the same header line.
                    first_seg = re.split(r"\s*[·|]\s*", raw_status_line, maxsplit=1)[0].strip()
                    explicit_status = first_seg.strip("* ") or raw_status_line
                    pm = re.search(r"\*\*Priority:\*\*\s*(P[0-4]|high|medium|low)\b", raw_status_line, re.I)
                    if pm and not priority:
                        priority = pm.group(1).upper()
            if not priority:
                pm2 = re.match(r"^\*\*Priority:\*\*\s*(P[0-4]|high|medium|low)\b", stripped, re.I)
                if pm2:
                    priority = pm2.group(1).upper()
            if design_info is None and design_prefix and stripped.startswith(design_prefix):
                design_info = _resolve_design_link(stripped[len(design_prefix):], os.path.dirname(full), root)
                if design_info and design_info.get("exists") and not design_info.get("external"):
                    linked_design_paths.add(design_info["path"])

        if not title:
            title = os.path.splitext(os.path.basename(full))[0]
        id_match = REQ_ID_RE.search(title) or REQ_ID_RE.search(str(fm.get("id") or ""))
        req_id = id_match.group(1) if id_match else (fm.get("id") or os.path.splitext(os.path.basename(full))[0])

        # Issue-numbered requirement documents (e.g. REQ-3798, BUG-3911) imply issue #N when no explicit Issue line is given.
        if issue_num is None:
            rm_num = REQ_ISSUE_NUM_RE.match(req_id)
            if rm_num:
                cand_num = int(rm_num.group(1))
                if cand_num >= 1000:
                    issue_num = cand_num

        rel_under_req = os.path.relpath(full, req_dir).replace(os.sep, "/")
        area = rel_under_req.split("/", 1)[0] if "/" in rel_under_req else "general"
        cbs = parse_spec_acceptance_criteria(text)

        idx_meta = index_by_path.get(rel) or index_by_id.get(req_id.upper()) or {}
        computed_state = idx_meta.get("computedState")
        release_tag = idx_meta.get("release")

        # Derive lifecycle status before cross-linking with live GitHub issues.
        st_lower = str(explicit_status or "").lower()
        comp_lower = str(computed_state or "").lower()
        archive_reason = None
        verify_pending = False

        if any(k in st_lower for k in ARCHIVED_STATUS_KEYWORDS) or any(k in comp_lower for k in ("legacy", "abandoned", "superseded", "not planned")):
            derived_status = "archived"
            if "abandoned" in st_lower or "not planned" in comp_lower:
                archive_reason = "Abandoned"
            elif "superseded" in st_lower or "superseded" in comp_lower:
                archive_reason = "Superseded"
            elif "legacy" in st_lower or "legacy" in comp_lower:
                archive_reason = "Legacy"
            else:
                archive_reason = explicit_status or "Archived"
        elif "verify pending" in comp_lower or "verify-later" in comp_lower or "verify pending" in st_lower:
            derived_status = "verify_pending"
            verify_pending = True
        elif "partly shipped" in comp_lower:
            derived_status = "in_progress"
        elif any(k in comp_lower for k in ("shipped", "merged", "done", "complete", "released")):
            derived_status = "completed"
        elif any(k in st_lower for k in ("done", "complete", "shipped", "merged", "delivered", "closed", "released")):
            derived_status = "completed"
        elif "in progress" in comp_lower or "in review" in comp_lower:
            derived_status = "in_progress"
        elif "planned" in comp_lower:
            derived_status = "planned"
        elif cbs["total"] > 0 and cbs["completed"] == cbs["total"]:
            derived_status = "completed"
        elif any(k in st_lower for k in ("progress", "active", "review", "implement", "wip")) or cbs["completed"] > 0:
            derived_status = "in_progress"
        else:
            derived_status = "planned"

        requirements.append({
            "id": req_id,
            "title": title,
            "path": rel,
            "area": area,
            "issue": issue_num,
            "priority": priority,
            "explicitStatus": explicit_status,
            "computedState": computed_state,
            "release": release_tag,
            "status": derived_status,
            "archiveReason": archive_reason,
            "verifyPending": verify_pending,
            "pendingFollowups": [],
            "lines": line_count,
            "maxLines": max_req_lines,
            "overMaxLines": line_count > max_req_lines,
            "design": design_info,
            "designOverMaxLines": bool(design_info and isinstance(design_info.get("lines"), int) and design_info["lines"] > max_des_lines),
            "acceptanceCriteria": cbs,
            "updatedAt": mtime,
            "linkedIssue": None,
        })

    design_dir_rel = large.get("designDir")
    design_dir = os.path.join(root, design_dir_rel) if design_dir_rel else None
    designs = []
    for full, rel in _scan_markdown_files(design_dir, root):
        try:
            with open(full, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        lines = text.splitlines()
        title = next((ln[2:].strip() for ln in lines[:40] if ln.startswith("# ")), os.path.splitext(os.path.basename(full))[0])
        designs.append({
            "title": title,
            "path": rel,
            "lines": len(lines),
            "maxLines": max_des_lines,
            "overMaxLines": len(lines) > max_des_lines,
            "linkedFromReq": rel in linked_design_paths,
        })

    adr_dir_rel = docs_cfg.get("adrDir")
    adr_dir = os.path.join(root, adr_dir_rel) if adr_dir_rel else None
    adrs = []
    for full, rel in _scan_markdown_files(adr_dir, root):
        try:
            with open(full, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        lines = text.splitlines()
        fm = parse_frontmatter(text)
        title = next((ln[2:].strip() for ln in lines[:40] if ln.startswith("# ")), os.path.splitext(os.path.basename(full))[0])
        status = fm.get("status")
        if not status:
            for idx, ln in enumerate(lines[:50]):
                sm = re.match(r"^\*\*Status:\*\*\s*(.+)$", ln.strip(), re.I)
                if sm:
                    status = sm.group(1).strip()
                    break
                if re.match(r"^##\s+Status\b", ln.strip(), re.I):
                    for nxt in lines[idx + 1:idx + 6]:
                        if nxt.strip():
                            status = nxt.strip()
                            break
                    break
        adrs.append({"title": title, "path": rel, "status": status or "Recorded"})

    return {
        "configured": bool(req_dir_rel or design_dir_rel or adr_dir_rel),
        "requirementDir": req_dir_rel,
        "designDir": design_dir_rel,
        "adrDir": adr_dir_rel,
        "maxRequirementLines": max_req_lines,
        "maxDesignLines": max_des_lines,
        "requirements": requirements,
        "designs": designs,
        "adrs": adrs,
    }


def collect_roadmap(cfg, warnings=None):
    """Parse optional local project roadmap (`dashboard.roadmapFile` in Markdown or JSON)."""
    warnings = warnings if warnings is not None else []
    rel = (cfg.data.get("dashboard") or {}).get("roadmapFile")
    if not rel:
        return {"configured": False, "file": None, "phases": [], "total": 0, "completed": 0, "pct": None}

    root = cfg.checkout or cfg.main_checkout or cfg.cwd
    full = os.path.join(root, rel) if not os.path.isabs(rel) else rel
    if not os.path.isfile(full):
        warnings.append(f"dashboard.roadmapFile '{rel}' was not found.")
        return {"configured": True, "file": rel, "phases": [], "total": 0, "completed": 0, "pct": None}

    phases = []
    try:
        if full.lower().endswith(".json"):
            raw = read_json(full)
            raw_phases = raw.get("phases") if isinstance(raw, dict) else None
            if isinstance(raw_phases, list):
                for ph in raw_phases:
                    if not isinstance(ph, dict):
                        continue
                    items = []
                    for it in (ph.get("items") or ph.get("tasks") or []):
                        if not isinstance(it, dict):
                            continue
                        done = bool(it.get("done") or str(it.get("status") or "").lower() in DONE_STATUS_NAMES)
                        items.append({
                            "title": str(it.get("title") or it.get("name") or "(untitled)"),
                            "done": done,
                            "owner": it.get("owner"),
                            "due": it.get("due"),
                            "issue": it.get("issue"),
                            "tag": it.get("tag") or it.get("priority"),
                        })
                    done_n = sum(1 for x in items if x["done"])
                    phases.append({
                        "name": str(ph.get("name") or ph.get("title") or "Phase"),
                        "total": len(items),
                        "completed": done_n,
                        "pct": _safe_pct(done_n, len(items)),
                        "items": items,
                    })
            elif isinstance(raw, dict) and isinstance(raw.get("tasks"), list):
                items = []
                for it in raw["tasks"]:
                    if not isinstance(it, dict):
                        continue
                    done = bool(it.get("done") or str(it.get("status") or "").lower() in DONE_STATUS_NAMES)
                    items.append({
                        "title": str(it.get("title") or it.get("name") or "(untitled)"),
                        "done": done,
                        "owner": it.get("owner"),
                        "due": it.get("due"),
                        "issue": it.get("issue"),
                        "tag": it.get("tag") or it.get("priority"),
                    })
                done_n = sum(1 for x in items if x["done"])
                phases.append({
                    "name": str(raw.get("title") or "Roadmap"),
                    "total": len(items),
                    "completed": done_n,
                    "pct": _safe_pct(done_n, len(items)),
                    "items": items,
                })
        else:
            with open(full, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            current_name = "General"
            current_items = []
            for line_no, line in _iter_non_fenced_lines(text):
                hm = re.match(r"^#{2,3}\s+(.+)$", line.strip())
                if hm:
                    if current_items:
                        done_n = sum(1 for x in current_items if x["done"])
                        phases.append({
                            "name": current_name,
                            "total": len(current_items),
                            "completed": done_n,
                            "pct": _safe_pct(done_n, len(current_items)),
                            "items": current_items,
                        })
                        current_items = []
                    current_name = hm.group(1).strip()
                    continue
                cm = CHECKBOX_RE.match(line)
                if cm:
                    checked = cm.group(2).lower() == "x"
                    label = cm.group(4).strip()
                    issue_m = ISSUE_REF_RE.search(label)
                    tag_m = re.search(r"\[(P[0-3]|high|medium|low|milestone)\]", label, re.I)
                    current_items.append({
                        "title": label,
                        "done": checked,
                        "line": line_no,
                        "owner": None,
                        "due": None,
                        "issue": int(issue_m.group(1)) if issue_m else None,
                        "tag": tag_m.group(1) if tag_m else None,
                    })
            if current_items:
                done_n = sum(1 for x in current_items if x["done"])
                phases.append({
                    "name": current_name,
                    "total": len(current_items),
                    "completed": done_n,
                    "pct": _safe_pct(done_n, len(current_items)),
                    "items": current_items,
                })
    except (OSError, ValueError) as err:
        warnings.append(f"Could not parse dashboard.roadmapFile '{rel}': {err}")

    total = sum(p["total"] for p in phases)
    completed = sum(p["completed"] for p in phases)
    return {
        "configured": True,
        "file": rel,
        "editable": not full.lower().endswith(".json"),
        "phases": phases,
        "total": total,
        "completed": completed,
        "pct": _safe_pct(completed, total),
    }


def resolve_local_todos_path(cfg):
    """Return `(abs_path, rel_path)` for the gitignored project-local todos store."""
    base_root = cfg.main_checkout or cfg.checkout or cfg.cwd
    work_dir_rel = str((cfg.data.get("task") or {}).get("workDir") or ".work").strip() or ".work"
    if os.path.isabs(work_dir_rel):
        raise ValueError("task.workDir must be a relative path inside the repository")
    dest = os.path.normpath(os.path.join(base_root, work_dir_rel, "dashboard-todos.json"))
    real_root = os.path.realpath(base_root)
    real_parent = os.path.realpath(os.path.dirname(dest))
    if not (real_parent == real_root or real_parent.startswith(real_root + os.sep)):
        raise ValueError("dashboard todos path escapes repository root")
    if os.path.islink(dest):
        raise ValueError("refusing to read/write symlink todos file")
    rel = os.path.relpath(dest, base_root).replace(os.sep, "/")
    return dest, rel


def collect_local_todos(cfg):
    """Read project-local todos stored under `<workDir>/dashboard-todos.json`."""
    try:
        path, rel = resolve_local_todos_path(cfg)
    except ValueError:
        return {"file": None, "items": [], "total": 0, "completed": 0, "open": 0}
    raw_items = []
    if os.path.isfile(path):
        try:
            data = read_json(path)
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                raw_items = data["items"]
        except (OSError, ValueError):
            raw_items = []
    items = []
    for it in raw_items:
        if not isinstance(it, dict) or not str(it.get("text") or "").strip():
            continue
        items.append({
            "id": str(it.get("id") or f"todo-{secrets.token_hex(4)}"),
            "text": str(it["text"]).strip()[:400],
            "done": bool(it.get("done")),
            "ref": (str(it.get("ref") or "").strip()[:60] or None),
            "priority": (str(it.get("priority") or "").strip().upper()[:12] or None),
            "category": (str(it.get("category") or "todo").strip().lower()[:24] or "todo"),
            "createdAt": str(it.get("createdAt") or ""),
            "updatedAt": str(it.get("updatedAt") or ""),
        })
    completed = sum(1 for x in items if x["done"])
    return {
        "file": rel,
        "items": items,
        "total": len(items),
        "completed": completed,
        "open": len(items) - completed,
    }


def mutate_local_todo(cfg, action, payload=None):
    """Add, toggle, update, or delete an item in `<workDir>/dashboard-todos.json`."""
    payload = payload if isinstance(payload, dict) else {}
    path, rel = resolve_local_todos_path(cfg)
    cur = collect_local_todos(cfg)
    items = list(cur["items"])
    now = utc_now_iso()
    changed_item = None

    if action == "add":
        text = str(payload.get("text") or "").strip()
        if not text:
            raise ValueError("todo text cannot be empty")
        if len(text) > 400:
            text = text[:400]
        ref = str(payload.get("ref") or "").strip()[:60] or None
        priority = str(payload.get("priority") or "").strip().upper()[:12] or None
        if priority and priority not in ("P0", "P1", "P2", "P3"):
            priority = None
        category = str(payload.get("category") or "todo").strip().lower()[:24] or "todo"
        if category not in ("todo", "verify", "followup"):
            category = "todo"
        changed_item = {
            "id": f"todo-{secrets.token_hex(5)}",
            "text": text,
            "done": False,
            "ref": ref,
            "priority": priority,
            "category": category,
            "createdAt": now,
            "updatedAt": now,
        }
        items.insert(0, changed_item)
    elif action == "toggle":
        tid = str(payload.get("id") or "").strip()
        target = next((x for x in items if x["id"] == tid), None)
        if target is None:
            raise KeyError(f"todo not found: {tid}")
        target["done"] = bool(payload["done"]) if "done" in payload else (not target["done"])
        target["updatedAt"] = now
        changed_item = target
    elif action == "delete":
        tid = str(payload.get("id") or "").strip()
        before = len(items)
        items = [x for x in items if x["id"] != tid]
        if len(items) == before:
            raise KeyError(f"todo not found: {tid}")
    else:
        raise ValueError(f"unsupported todo action: {action!r}")

    write_atomic(path, json.dumps({"version": 1, "items": items}, indent=2, ensure_ascii=False) + "\n")
    completed = sum(1 for x in items if x["done"])
    return changed_item, {
        "file": rel,
        "items": items,
        "total": len(items),
        "completed": completed,
        "open": len(items) - completed,
    }


def toggle_local_markdown_checkbox(cfg, rel_path, line_no, expected_text, checked):
    """Safely toggle a `- [ ]` / `- [x]` checkbox inside configured local spec or roadmap markdown."""
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise ValueError("path is required")
    rel_clean = rel_path.strip().replace("\\", "/")
    if os.path.isabs(rel_clean) or not rel_clean.lower().endswith(".md"):
        raise ValueError("path must be a relative .md file inside the repository")

    root = cfg.checkout or cfg.main_checkout or cfg.cwd
    if not root:
        raise ValueError("repository checkout root unavailable")
    real_root = os.path.realpath(root)
    abs_path = os.path.normpath(os.path.join(root, rel_clean))
    if os.path.islink(abs_path) or not os.path.isfile(abs_path):
        raise ValueError(f"target markdown file not found or is symlink: {rel_clean}")
    real_target = os.path.realpath(abs_path)
    if not (real_target == real_root or real_target.startswith(real_root + os.sep)):
        raise ValueError("target file escapes repository root")

    # Confine strictly to configured spec.large.requirementDir or dashboard.roadmapFile.
    allowed = False
    req_dir_rel = ((cfg.data.get("spec") or {}).get("large") or {}).get("requirementDir")
    if req_dir_rel:
        real_req_dir = os.path.realpath(os.path.join(root, req_dir_rel))
        if real_target.startswith(real_req_dir + os.sep):
            allowed = True
    rm_rel = (cfg.data.get("dashboard") or {}).get("roadmapFile")
    if rm_rel and not os.path.isabs(rm_rel):
        real_rm = os.path.realpath(os.path.join(root, rm_rel))
        if real_target == real_rm:
            allowed = True
    if not allowed:
        raise PermissionError("checkbox editing is restricted to configured requirementDir or roadmapFile")

    with open(abs_path, encoding="utf-8", errors="replace") as fh:
        raw_text = fh.read()

    has_crlf = "\r\n" in raw_text
    ends_nl = raw_text.endswith("\n")
    lines = raw_text.replace("\r\n", "\n").split("\n")
    if ends_nl and lines and lines[-1] == "":
        lines = lines[:-1]

    # Collect non-fenced checkbox lines so code fences are never edited.
    cb_lines = {}
    in_fence = False
    for idx, ln in enumerate(lines, start=1):
        if FENCE_RE.match(ln):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = CHECKBOX_RE.match(ln)
        if m:
            cb_lines[idx] = m

    want_text = str(expected_text or "").strip()
    target_idx = None
    try:
        req_line = int(line_no) if line_no is not None else None
    except (TypeError, ValueError):
        req_line = None

    if req_line in cb_lines:
        m = cb_lines[req_line]
        if not want_text or m.group(4).strip() == want_text:
            target_idx = req_line
    if target_idx is None and want_text:
        matches = [idx for idx, m in cb_lines.items() if m.group(4).strip() == want_text]
        if len(matches) == 1:
            target_idx = matches[0]
    if target_idx is None:
        raise LookupError("checkbox line moved or no longer matches expected text")

    m = cb_lines[target_idx]
    mark = "x" if bool(checked) else " "
    lines[target_idx - 1] = f"{m.group(1)}{mark}{m.group(3)}{m.group(4)}"
    sep = "\r\n" if has_crlf else "\n"
    new_text = sep.join(lines) + (sep if ends_nl else "")
    write_atomic(abs_path, new_text)
    return {
        "path": os.path.relpath(abs_path, root).replace(os.sep, "/"),
        "line": target_idx,
        "checked": bool(checked),
        "text": m.group(4).strip(),
    }


def _collect_worktrees(cfg, fetch=False, warnings=None):
    warnings = warnings if warnings is not None else []
    if not cfg.main_checkout:
        return []
    try:
        entries = scan_worktrees(cfg, fetch=fetch)
    except RuntimeError as err:
        # Fallback when origin/<defaultBranch> is not fetched yet (e.g. local-only git repo).
        warnings.append(f"Worktree merge-base scan limited ({err}); showing basic worktree list.")
        wt_out = run_cmd(["git", "worktree", "list", "--porcelain", "-z"], cwd=cfg.main_checkout)
        if wt_out.returncode != 0:
            return []
        real_main = os.path.realpath(cfg.main_checkout)
        desktop_prefix = os.path.realpath(os.path.join(cfg.main_checkout, ".claude", "worktrees")) + os.sep
        entries = []
        for raw in parse_worktree_list_porcelain(wt_out.stdout):
            wt_path = raw["path"]
            if os.path.realpath(wt_path) == real_main:
                continue
            branch = raw.get("branch")
            missing = not os.path.isdir(wt_path)
            dirty = 0
            if not missing:
                dr = run_cmd(["git", "status", "--porcelain"], cwd=wt_path)
                dirty = len([ln for ln in dr.stdout.splitlines() if ln.strip()]) if dr.returncode == 0 else -1
            status = "MISSING" if missing else ("DESKTOP-APP" if os.path.realpath(wt_path).startswith(desktop_prefix) else "KEEP")
            entries.append({
                "path": wt_path,
                "branch": branch,
                "label": branch or "(detached)",
                "status": status,
                "merged": False,
                "dirty": dirty,
                "ahead": None,
                "leftovers": [],
                "reasons": ["origin/<defaultBranch> unavailable for merge-base check"] if status == "KEEP" else [],
            })

    for e in entries:
        e["issueNumber"] = extract_issue_number_from_branch(cfg, e.get("branch") or "") if e.get("branch") else None
    return entries


def _collect_work_folders(cfg):
    """Scan `<mainCheckout>/<task.workDir>/` for active and archived issue folders."""
    if not cfg.main_checkout:
        return {}
    work_dir_rel = (cfg.data.get("task") or {}).get("workDir") or ".work"
    root = os.path.join(cfg.main_checkout, work_dir_rel)
    if not os.path.isdir(root) or os.path.islink(root):
        return {}

    folders = {}

    def inspect_parent(parent_dir, archived):
        if not os.path.isdir(parent_dir) or os.path.islink(parent_dir):
            return
        for name in sorted(os.listdir(parent_dir)):
            if not name.isdigit():
                continue
            full = os.path.join(parent_dir, name)
            if not os.path.isdir(full) or os.path.islink(full):
                continue
            try:
                files = list_files_recursive(full)
            except RuntimeError:
                continue
            num = int(name)
            trail_file = os.path.join(full, "decisions.tsv")
            trail_rows = []
            if os.path.isfile(trail_file):
                trail_rows, _ = read_trail_rows(trail_file)
            folders[num] = {
                "issue": num,
                "archived": archived,
                "path": os.path.relpath(full, cfg.main_checkout).replace(os.sep, "/"),
                "fileCount": len(files),
                "files": files[:30],
                "hasResumeNote": "autopilot-resume.md" in files,
                "hasTrail": os.path.isfile(trail_file),
                "trailPath": trail_file if os.path.isfile(trail_file) else None,
                "trailRowCount": len(trail_rows),
            }

    inspect_parent(os.path.join(root, "_archive"), archived=True)
    inspect_parent(root, archived=False)  # active overrides archived if both exist
    return folders


def _collect_autopilot_and_trails(cfg, work_folders):
    runs_out = []
    seen_trails = set()
    base_dir = resolve_autopilot_dir(cfg)
    now_dt = datetime.datetime.now(datetime.timezone.utc)

    if base_dir and os.path.isdir(base_dir):
        raw_runs = _list_runs(base_dir)
        for data, _path in raw_runs:
            start_dt = parse_iso_utc(data.get("startedAt"))
            end_dt = parse_iso_utc(data.get("endedAt")) if data.get("status") in ("completed", "aborted") else None
            ref_dt = end_dt or now_dt
            elapsed = max(0.0, (ref_dt - start_dt).total_seconds() / 60.0) if start_dt else 0.0
            trail_path = data.get("trailPath")
            trail_rows = []
            trail_audit = None
            if trail_path:
                seen_trails.add(os.path.realpath(trail_path))
                rows, _errs = read_trail_rows(trail_path)
                trail_rows = [{k: v for k, v in r.items() if k != "_line"} for r in rows[-40:]]
                trail_audit = audit_trail(cfg, trail_path)
            limits = data.get("limits") or {}
            counters = data.get("counters") or {}
            max_iter = int(limits.get("maxIterations") or 1)
            iters = int(counters.get("iterations") or 0)
            budget_m = int(limits.get("budgetMinutes") or 1)
            runs_out.append({
                "id": data.get("id"),
                "mode": data.get("mode"),
                "status": data.get("status"),
                "goal": data.get("goal"),
                "predicate": data.get("predicate"),
                "issue": data.get("issue"),
                "branch": data.get("branch"),
                "startedAt": data.get("startedAt"),
                "updatedAt": data.get("updatedAt"),
                "endedAt": data.get("endedAt"),
                "elapsedMinutes": round(elapsed, 1),
                "limits": limits,
                "counters": counters,
                "iterPct": min(100, round((iters / max_iter) * 100)) if max_iter > 0 else 0,
                "budgetPct": min(100, round((elapsed / budget_m) * 100)) if budget_m > 0 else 0,
                "stopReason": data.get("stopReason"),
                "trailAuditedBy": data.get("trailAuditedBy"),
                "resumeNotePath": data.get("resumeNotePath"),
                "trailPath": trail_path,
                "trailTotalRows": trail_audit["totalRows"] if trail_audit else len(trail_rows),
                "trailOk": trail_audit["ok"] if trail_audit else None,
                "trailRows": trail_rows,
            })
    runs_out.sort(key=lambda r: str(r.get("updatedAt") or r.get("startedAt") or ""), reverse=True)

    # Standalone trails (not owned by an autopilot run).
    standalone_trails = []
    candidate_trails = []
    for num, wf in sorted(work_folders.items()):
        if wf.get("trailPath"):
            candidate_trails.append((f"Issue #{num}", num, wf["trailPath"]))
    if cfg.common_dir:
        tdir = os.path.join(cfg.common_dir, "qstack", "trails")
        if os.path.isdir(tdir):
            for fname in sorted(os.listdir(tdir)):
                if fname.endswith(".tsv"):
                    candidate_trails.append((fname[:-4], None, os.path.join(tdir, fname)))
    for label, issue_num, tpath in candidate_trails:
        real = os.path.realpath(tpath)
        if real in seen_trails:
            continue
        seen_trails.add(real)
        rows, _ = read_trail_rows(tpath)
        if not rows:
            continue
        aud = audit_trail(cfg, tpath)
        standalone_trails.append({
            "label": label,
            "issue": issue_num,
            "path": tpath,
            "totalRows": len(rows),
            "ok": aud["ok"],
            "rows": [{k: v for k, v in r.items() if k != "_line"} for r in rows[-30:]],
        })

    return runs_out, standalone_trails


def _collect_evidence(cfg):
    records = read_evidence_records(cfg)
    recent = list(reversed(records[-60:]))
    head_check = None
    head = git("rev-parse", "--verify", "HEAD", cwd=cfg.cwd)
    if head:
        try:
            head_check = check_evidence(cfg, sha=head)
        except (RuntimeError, ValueError):
            head_check = None
    return {
        "total": len(records),
        "recent": recent,
        "headCheck": head_check,
    }


def collect_metrics(cfg, days=30):
    """Aggregate workflow events, daily activity timeline, and recent git commits."""
    stats = compute_stats(cfg, days=days)
    repo_filter = (cfg.data.get("repo") or {}).get("slug")
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    cutoff_utc = now_utc - datetime.timedelta(days=days)
    raw_events = _read_events(resolve_event_log_path(cfg), cutoff_utc, repo_filter)

    # Build dense daily buckets for the last min(days, 14) days.
    chart_days = min(days, 14)
    day_keys = [
        (now_utc.date() - datetime.timedelta(days=offset)).isoformat()
        for offset in range(chart_days - 1, -1, -1)
    ]
    buckets = {
        d: {"date": d, "total": 0, "tasks": 0, "merged": 0, "held": 0, "evidence": 0, "autopilot": 0}
        for d in day_keys
    }
    for ev in raw_events:
        dt = parse_iso_utc(ev.get("ts"))
        if dt is None:
            continue
        dkey = dt.date().isoformat()
        if dkey not in buckets:
            continue
        b = buckets[dkey]
        b["total"] += 1
        name = str(ev.get("event") or "")
        data = ev.get("data") or {}
        if name.startswith("task."):
            b["tasks"] += 1
        elif name == "merge_watch.result":
            if data.get("outcome") == "merged":
                b["merged"] += 1
            elif data.get("outcome") == "held":
                b["held"] += 1
        elif name == "evidence.recorded":
            b["evidence"] += 1
        elif name.startswith("autopilot."):
            b["autopilot"] += 1

    recent_events = []
    for ev in reversed(raw_events[-30:]):
        recent_events.append({
            "ts": ev.get("ts"),
            "event": ev.get("event"),
            "data": ev.get("data") or {},
        })

    recent_commits = []
    if cfg.checkout:
        log_res = run_cmd(
            ["git", "log", "-n", "15", "--format=%H%x1f%h%x1f%aI%x1f%an%x1f%s"],
            cwd=cfg.cwd,
        )
        if log_res.returncode == 0:
            for line in log_res.stdout.splitlines():
                parts = line.split("\x1f")
                if len(parts) == 5:
                    recent_commits.append({
                        "sha": parts[0],
                        "shortSha": parts[1],
                        "date": parts[2],
                        "author": parts[3],
                        "subject": parts[4],
                    })

    return {
        "stats": stats,
        "dailyActivity": [buckets[d] for d in day_keys],
        "recentEvents": recent_events,
        "recentCommits": recent_commits,
    }


def _compute_task_progress(issue, in_progress_name):
    """Derive a transparent, evidence-backed progress percentage and its source label."""
    status_lower = str(issue.get("boardStatus") or "").strip().lower()
    if issue["state"] == "CLOSED" or status_lower in DONE_STATUS_NAMES:
        return 100, "closed"

    sub = issue["subIssues"]
    ac = issue["acceptanceCriteria"]
    if sub["total"] > 0 and ac["total"] > 0:
        return round(((sub["completed"] + ac["completed"]) / (sub["total"] + ac["total"])) * 100), "sub-issues+ac"
    if sub["total"] > 0:
        return sub["pct"] or 0, "sub-issues"
    if ac["total"] > 0:
        return ac["pct"] or 0, "ac"

    prs = issue["linkedPrs"]
    if any(p["state"] == "MERGED" for p in prs):
        return 90, "pr-merged"
    if any(p["state"] == "OPEN" and not p.get("isDraft") for p in prs):
        return 75, "pr-open"
    if any(p["state"] == "OPEN" and p.get("isDraft") for p in prs):
        return 55, "pr-draft"
    if issue.get("worktree") or status_lower == in_progress_name.lower() or status_lower in IN_PROGRESS_STATUS_NAMES:
        return 35, "in-progress"
    return 0, "todo"


def _classify_task_bucket(issue, in_progress_name):
    status_lower = str(issue.get("boardStatus") or "").strip().lower()
    if issue["state"] == "CLOSED" or status_lower in DONE_STATUS_NAMES:
        return "completed"
    if status_lower == in_progress_name.lower() or status_lower in IN_PROGRESS_STATUS_NAMES:
        return "in_progress"
    if issue.get("worktree") or any(p["state"] == "OPEN" for p in issue.get("linkedPrs") or []):
        return "in_progress"
    return "todo"


def _parse_iso_date(raw):
    dt = parse_iso_utc(raw)
    if dt is not None:
        return dt.date()
    if isinstance(raw, str) and len(raw.strip()) >= 10:
        try:
            return datetime.date.fromisoformat(raw.strip()[:10])
        except ValueError:
            return None
    return None


def _compute_sprint_window(sprint_cfg, current_sprint_name, today):
    """Return exact `(start_date, end_date, is_sprint)` for the configured sprint or a 14-day window."""
    if isinstance(sprint_cfg, dict) and current_sprint_name:
        try:
            year, week, _ = today.isocalendar()
            weeks = int(sprint_cfg.get("weeks", 2))
            offset = 0 if sprint_cfg.get("startParity", "odd") == "odd" else 1
            start_w = week - ((week - 1 - offset) % weeks)
            if start_w < 1:
                last_w = datetime.date(year - 1, 12, 28).isocalendar()[1]
                year, start_w = year - 1, last_w - ((last_w - 1 - offset) % weeks)
            end_w = min(start_w + weeks - 1, datetime.date(year, 12, 28).isocalendar()[1])
            start_d = datetime.date.fromisocalendar(year, start_w, 1)
            end_d = datetime.date.fromisocalendar(year, end_w, 7)
            return start_d, end_d, True
        except (ValueError, KeyError, TypeError):
            pass
    return today - datetime.timedelta(days=13), today, False


def _build_burndown(tasks, sprint_name_val, win_start, win_end, today):
    """Build daily burndown & burnup points across the sprint/project window."""
    sprint_scoped = [t for t in tasks if sprint_name_val and t.get("sprint") == sprint_name_val]
    scope_tasks = sprint_scoped if sprint_scoped else list(tasks)
    scope_name = sprint_name_val if sprint_scoped else "All project tasks"

    total_days = max(1, (win_end - win_start).days + 1)
    total_scope = len(scope_tasks)
    completed_now = sum(1 for t in scope_tasks if t["completed"])
    remaining_now = total_scope - completed_now

    parsed_dates = []
    for t in scope_tasks:
        c_date = _parse_iso_date(t.get("createdAt")) or win_start
        done_date = _parse_iso_date(t.get("closedAt")) if t["completed"] else None
        if t["completed"] and done_date is None:
            done_date = _parse_iso_date(t.get("updatedAt")) or today
        parsed_dates.append((c_date, done_date, t["completed"]))

    series = []
    for idx in range(total_days):
        day = win_start + datetime.timedelta(days=idx)
        ideal = round(total_scope * (1.0 - (idx / max(1, total_days - 1))), 2) if total_scope > 0 else 0.0
        is_future = day > today
        if is_future:
            remaining = None
            completed = None
            scope_by_day = total_scope
        else:
            scope_by_day = sum(1 for c_d, _d_d, _done in parsed_dates if c_d <= day)
            # Ensure baseline scope never drops below active tasks created before window
            scope_by_day = max(scope_by_day, sum(1 for c_d, _d_d, _done in parsed_dates if c_d <= win_start))
            done_by_day = sum(1 for _c_d, d_d, done in parsed_dates if done and d_d is not None and d_d <= day)
            completed = done_by_day
            remaining = max(0, total_scope - done_by_day)
        series.append({
            "date": day.isoformat(),
            "label": day.strftime("%m-%d"),
            "ideal": ideal,
            "remaining": remaining,
            "completed": completed,
            "scope": scope_by_day if total_scope > 0 else 0,
            "isToday": day == today,
            "isFuture": is_future,
        })

    return {
        "scopeName": scope_name,
        "totalScope": total_scope,
        "completedNow": completed_now,
        "remainingNow": remaining_now,
        "series": series,
    }


def _build_gantt(tasks, specs_data, roadmap_data, win_start, win_end, today):
    """Build interactive Gantt timeline entries from tasks, specs, and roadmap phases."""
    raw_entries = []

    for t in tasks[:32]:
        start_d = _parse_iso_date(t.get("createdAt")) or win_start
        if t["completed"]:
            end_d = _parse_iso_date(t.get("closedAt")) or _parse_iso_date(t.get("updatedAt")) or today
        else:
            pr_dates = [_parse_iso_date(p.get("updatedAt")) for p in (t.get("linkedPrs") or []) if p.get("updatedAt")]
            end_d = max([d for d in [win_end, today + datetime.timedelta(days=3), *pr_dates] if d is not None])
        if end_d < start_d:
            end_d = start_d + datetime.timedelta(days=1)
        elif end_d == start_d:
            end_d = start_d + datetime.timedelta(days=1)
        raw_entries.append({
            "kind": "task",
            "id": f"#{t['number']}",
            "issueNumber": t["number"],
            "title": t["title"],
            "group": t.get("sprint") or t["boardStatus"],
            "status": t["boardStatus"],
            "bucket": t["bucket"],
            "startDate": start_d,
            "endDate": end_d,
            "progressPct": t["progressPct"],
            "assignees": t.get("assignees") or [],
            "url": t.get("url"),
        })

    for req in (specs_data.get("requirements") or []):
        if req.get("status") == "archived":
            continue
        if req.get("linkedIssue"):
            continue  # Already represented as a linked task with richer timeline
        upd = _parse_iso_date(req.get("updatedAt")) or today
        start_d = min(upd - datetime.timedelta(days=4), today - datetime.timedelta(days=2))
        end_d = upd if req["status"] == "completed" else max(win_end, today + datetime.timedelta(days=4))
        if end_d <= start_d:
            end_d = start_d + datetime.timedelta(days=2)
        pct = req["acceptanceCriteria"]["pct"]
        if pct is None:
            pct = 100 if req["status"] == "completed" else (85 if req["status"] == "verify_pending" else (45 if req["status"] == "in_progress" else 10))
        raw_entries.append({
            "kind": "spec",
            "id": req["id"],
            "issueNumber": req.get("issue"),
            "title": req["title"],
            "group": req.get("area") or "spec",
            "status": (
                "Done" if req["status"] == "completed"
                else "Verify Pending" if req["status"] == "verify_pending"
                else ("In Progress" if req["status"] == "in_progress" else "Planned")
            ),
            "bucket": "completed" if req["status"] == "completed" else ("in_progress" if req["status"] in ("in_progress", "verify_pending") else "todo"),
            "startDate": start_d,
            "endDate": end_d,
            "progressPct": pct,
            "assignees": [],
            "url": None,
        })
        if len([e for e in raw_entries if e["kind"] == "spec"]) >= 16:
            break

    phases = (roadmap_data.get("phases") or [])[:10]
    if phases:
        span_days = max(7, (win_end - win_start).days + 1)
        slice_len = max(3, span_days // max(1, len(phases)))
        for idx, ph in enumerate(phases):
            due_dates = [_parse_iso_date(it.get("due")) for it in ph.get("items") or [] if it.get("due")]
            due_dates = [d for d in due_dates if d is not None]
            start_d = win_start + datetime.timedelta(days=idx * slice_len)
            end_d = max(due_dates) if due_dates else (start_d + datetime.timedelta(days=slice_len))
            if end_d <= start_d:
                end_d = start_d + datetime.timedelta(days=2)
            pct = ph.get("pct") or 0
            bucket = "completed" if pct >= 100 else ("in_progress" if pct > 0 else "todo")
            raw_entries.append({
                "kind": "roadmap",
                "id": f"M{idx + 1}",
                "issueNumber": None,
                "title": ph["name"],
                "group": "Roadmap",
                "status": "Done" if bucket == "completed" else ("In Progress" if bucket == "in_progress" else "Planned"),
                "bucket": bucket,
                "startDate": start_d,
                "endDate": end_d,
                "progressPct": pct,
                "assignees": [],
                "url": None,
            })

    if not raw_entries:
        return {
            "minDate": win_start.isoformat(),
            "maxDate": win_end.isoformat(),
            "today": today.isoformat(),
            "todayPct": 50.0,
            "ticks": [],
            "items": [],
        }

    # Clamp timeline to reasonable readable bounds (max 120 days window around active work).
    earliest_allowed = today - datetime.timedelta(days=90)
    latest_allowed = today + datetime.timedelta(days=45)
    min_d = min(min(e["startDate"] for e in raw_entries), win_start, today - datetime.timedelta(days=3))
    max_d = max(max(e["endDate"] for e in raw_entries), win_end, today + datetime.timedelta(days=3))
    min_d = max(min_d, earliest_allowed)
    max_d = min(max_d, latest_allowed)
    if max_d <= min_d:
        max_d = min_d + datetime.timedelta(days=14)

    total_span = max(1, (max_d - min_d).days)

    def to_pct(d):
        clamped = min(max(d, min_d), max_d)
        return round(((clamped - min_d).days / total_span) * 100.0, 2)

    # Generate 5..7 evenly spaced calendar ticks.
    tick_count = 6
    ticks = []
    for i in range(tick_count + 1):
        day = min_d + datetime.timedelta(days=round((total_span * i) / tick_count))
        ticks.append({
            "date": day.isoformat(),
            "label": day.strftime("%m/%d"),
            "pct": round((i / tick_count) * 100.0, 2),
        })

    # Sort: in_progress first, then todo, then completed; by startDate.
    bucket_rank = {"in_progress": 0, "todo": 1, "completed": 2}
    raw_entries.sort(key=lambda e: (bucket_rank.get(e["bucket"], 9), e["startDate"], e["id"]))

    items_out = []
    for e in raw_entries:
        s_pct = to_pct(e["startDate"])
        e_pct = to_pct(e["endDate"])
        w_pct = max(3.5, round(e_pct - s_pct, 2))
        if s_pct + w_pct > 100.0:
            s_pct = max(0.0, round(100.0 - w_pct, 2))
        items_out.append({
            "kind": e["kind"],
            "id": e["id"],
            "issueNumber": e["issueNumber"],
            "title": e["title"],
            "group": e["group"],
            "status": e["status"],
            "bucket": e["bucket"],
            "startDate": e["startDate"].isoformat(),
            "endDate": e["endDate"].isoformat(),
            "startPct": s_pct,
            "widthPct": w_pct,
            "progressPct": e["progressPct"],
            "assignees": e["assignees"],
            "url": e["url"],
        })

    return {
        "minDate": min_d.isoformat(),
        "maxDate": max_d.isoformat(),
        "today": today.isoformat(),
        "todayPct": to_pct(today),
        "ticks": ticks,
        "items": items_out,
    }


def _build_velocity_and_heatmap(cfg, tasks, prs, today):
    """Build 8-week velocity series and 12-week commit+event activity heatmap."""
    # 12-week heatmap aligned Monday..Sunday ending the current ISO week.
    cur_monday = today - datetime.timedelta(days=today.weekday())
    heat_start = cur_monday - datetime.timedelta(weeks=11)
    commit_counts = Counter()

    if cfg.checkout:
        res = run_cmd(
            ["git", "log", f"--since={heat_start.isoformat()} 00:00:00", "--format=%cs"],
            cwd=cfg.cwd,
        )
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                d_str = line.strip()
                if len(d_str) == 10:
                    commit_counts[d_str] += 1

    event_counts = Counter()
    repo_filter = (cfg.data.get("repo") or {}).get("slug")
    cutoff_utc = datetime.datetime.combine(heat_start, datetime.time.min, tzinfo=datetime.timezone.utc)
    for ev in _read_events(resolve_event_log_path(cfg), cutoff_utc, repo_filter):
        dt = parse_iso_utc(ev.get("ts"))
        if dt is not None:
            event_counts[dt.date().isoformat()] += 1

    # 8-week velocity buckets (Monday-based ISO weeks).
    vel_weeks = []
    vel_index = {}
    for w_offset in range(7, -1, -1):
        w_start = cur_monday - datetime.timedelta(weeks=w_offset)
        iso_y, iso_w, _ = w_start.isocalendar()
        entry = {
            "week": f"W{iso_w:02d}",
            "year": iso_y,
            "startDate": w_start.isoformat(),
            "created": 0,
            "completed": 0,
            "prsMerged": 0,
            "commits": 0,
        }
        vel_weeks.append(entry)
        vel_index[w_start] = entry

    def week_monday(d):
        return d - datetime.timedelta(days=d.weekday())

    for t in tasks:
        cd = _parse_iso_date(t.get("createdAt"))
        if cd:
            wm = week_monday(cd)
            if wm in vel_index:
                vel_index[wm]["created"] += 1
        if t["completed"]:
            dd = _parse_iso_date(t.get("closedAt")) or _parse_iso_date(t.get("updatedAt"))
            if dd:
                wm = week_monday(dd)
                if wm in vel_index:
                    vel_index[wm]["completed"] += 1

    for p in prs:
        if p["state"] == "MERGED":
            md = _parse_iso_date(p.get("mergedAt")) or _parse_iso_date(p.get("updatedAt"))
            if md:
                wm = week_monday(md)
                if wm in vel_index:
                    vel_index[wm]["prsMerged"] += 1

    for d_str, cnt in commit_counts.items():
        try:
            d_obj = datetime.date.fromisoformat(d_str)
        except ValueError:
            continue
        wm = week_monday(d_obj)
        if wm in vel_index:
            vel_index[wm]["commits"] += cnt

    # Build 84 heatmap cells (12 weeks x 7 days).
    raw_cells = []
    max_daily = 0
    total_commits = 0
    total_events = 0
    for offset in range(84):
        day = heat_start + datetime.timedelta(days=offset)
        d_str = day.isoformat()
        c_cnt = commit_counts.get(d_str, 0)
        e_cnt = event_counts.get(d_str, 0)
        tot = c_cnt + e_cnt
        total_commits += c_cnt
        total_events += e_cnt
        if tot > max_daily:
            max_daily = tot
        raw_cells.append({
            "date": d_str,
            "weekday": day.weekday(),
            "weekIdx": offset // 7,
            "commits": c_cnt,
            "events": e_cnt,
            "total": tot,
            "isFuture": day > today,
        })

    for cell in raw_cells:
        tot = cell["total"]
        if tot <= 0:
            lvl = 0
        elif max_daily <= 3:
            lvl = min(4, tot + 1)
        else:
            ratio = tot / max_daily
            lvl = 1 if ratio <= 0.25 else (2 if ratio <= 0.5 else (3 if ratio <= 0.78 else 4))
        cell["level"] = lvl

    heatmap = {
        "weeks": 12,
        "startDate": heat_start.isoformat(),
        "totalActivity": total_commits + total_events,
        "totalCommits": total_commits,
        "totalEvents": total_events,
        "maxDaily": max_daily,
        "days": raw_cells,
    }
    return vel_weeks, heatmap


def _build_charts_payload(cfg, tasks, prs, specs_data, roadmap_data, sprint_cfg, current_sprint, seen_statuses, status_counts):
    """Assemble the complete visual PM chart payload."""
    today = datetime.date.today()
    win_start, win_end, is_sprint = _compute_sprint_window(sprint_cfg, current_sprint, today)
    days_total = max(1, (win_end - win_start).days + 1)
    days_elapsed = max(0, min(days_total, (today - win_start).days + 1))

    sprint_window = {
        "name": current_sprint or "14-day window",
        "startDate": win_start.isoformat(),
        "endDate": win_end.isoformat(),
        "today": today.isoformat(),
        "daysTotal": days_total,
        "daysElapsed": days_elapsed,
        "timePct": round((days_elapsed / days_total) * 100),
        "isSprint": is_sprint,
    }

    burndown = _build_burndown(tasks, current_sprint, win_start, win_end, today)
    gantt = _build_gantt(tasks, specs_data, roadmap_data, win_start, win_end, today)
    velocity, heatmap = _build_velocity_and_heatmap(cfg, tasks, prs, today)

    # Status Donut slices (assign distinct semantic tones so Todo vs off-board/custom statuses never collide).
    t_total = len(tasks)
    status_donut = []
    used_tones = set()
    off_board_names = {"not on the board", "unassigned", "none", "no status", "backlog", "triage"}
    fallback_tone_order = ("info", "muted", "violet", "accent", "warn", "ok", "danger")
    for st in seen_statuses:
        cnt = status_counts.get(st, 0)
        if cnt <= 0:
            continue
        low = st.strip().lower()
        if low in DONE_STATUS_NAMES:
            tone = "ok"
        elif low in IN_PROGRESS_STATUS_NAMES or "progress" in low or "review" in low:
            tone = "warn"
        elif "block" in low or "fail" in low:
            tone = "danger"
        elif low in off_board_names or "not on" in low:
            tone = "muted"
        else:
            tone = "info"
        if tone in used_tones:
            for cand in fallback_tone_order:
                if cand not in used_tones:
                    tone = cand
                    break
        used_tones.add(tone)
        status_donut.append({
            "name": st,
            "count": cnt,
            "pct": _safe_pct(cnt, t_total) or 0,
            "tone": tone,
        })
    if not status_donut and (roadmap_data.get("total") or 0) > 0:
        rm_done = roadmap_data["completed"]
        rm_rem = roadmap_data["total"] - rm_done
        if rm_done:
            status_donut.append({"name": "Completed (Roadmap)", "count": rm_done, "pct": _safe_pct(rm_done, roadmap_data["total"]) or 0, "tone": "ok"})
        if rm_rem:
            status_donut.append({"name": "Remaining (Roadmap)", "count": rm_rem, "pct": _safe_pct(rm_rem, roadmap_data["total"]) or 0, "tone": "info"})

    # Delivery Pipeline Funnel (count active non-archived specs).
    active_reqs = [r for r in (specs_data.get("requirements") or []) if r.get("status") != "archived"]
    req_total = len(active_reqs)
    rm_total = roadmap_data.get("total") or 0
    planned_pool = max(t_total, req_total + rm_total, 1)
    in_prog_cnt = sum(1 for t in tasks if t["bucket"] == "in_progress")
    done_cnt = sum(1 for t in tasks if t["completed"])
    open_pr_cnt = sum(1 for p in prs if p["state"] == "OPEN")
    merged_pr_cnt = sum(1 for p in prs if p["state"] == "MERGED")
    funnel_stages = [
        {"stage": "Planned Scope", "count": max(t_total, req_total + rm_total), "tone": "violet", "hint": f"{t_total} tasks · {req_total} active specs · {rm_total} roadmap"},
        {"stage": "In Execution", "count": in_prog_cnt + done_cnt, "tone": "info", "hint": f"{in_prog_cnt} in progress · {done_cnt} done"},
        {"stage": "PRs & Review", "count": open_pr_cnt + merged_pr_cnt, "tone": "warn", "hint": f"{open_pr_cnt} open · {merged_pr_cnt} merged"},
        {"stage": "Delivered", "count": done_cnt if t_total > 0 else (roadmap_data.get("completed") or 0), "tone": "ok", "hint": f"{(_safe_pct(done_cnt, t_total) or 0) if t_total else (roadmap_data.get('pct') or 0)}% completion rate"},
    ]
    base_top = max(1, funnel_stages[0]["count"])
    for st_obj in funnel_stages:
        st_obj["pct"] = min(100, round((st_obj["count"] / base_top) * 100)) if funnel_stages[0]["count"] > 0 else 0

    # Workload by assignee.
    workload_map = {}
    for t in tasks:
        owners = t.get("assignees") or ["Unassigned"]
        for owner in owners:
            w = workload_map.setdefault(owner, {"assignee": owner, "total": 0, "completed": 0, "inProgress": 0, "todo": 0})
            w["total"] += 1
            if t["bucket"] == "completed":
                w["completed"] += 1
            elif t["bucket"] == "in_progress":
                w["inProgress"] += 1
            else:
                w["todo"] += 1
    workload = sorted(workload_map.values(), key=lambda x: (-x["total"], x["assignee"]))[:12]
    for w in workload:
        w["completionPct"] = _safe_pct(w["completed"], w["total"]) or 0

    # Breakdown by label.
    label_map = {}
    for t in tasks:
        for lb in (t.get("labels") or []):
            name = lb.get("name")
            if not name:
                continue
            row = label_map.setdefault(name, {"name": name, "color": lb.get("color") or "", "total": 0, "completed": 0, "incomplete": 0})
            row["total"] += 1
            if t["completed"]:
                row["completed"] += 1
            else:
                row["incomplete"] += 1
    by_label = sorted(label_map.values(), key=lambda x: (-x["total"], x["name"]))[:12]
    for row in by_label:
        row["completionPct"] = _safe_pct(row["completed"], row["total"]) or 0

    # Breakdown by spec area (active non-archived specs, or roadmap phases if no specs).
    area_map = {}
    for req in (specs_data.get("requirements") or []):
        if req.get("status") == "archived":
            continue
        area = req.get("area") or "general"
        a = area_map.setdefault(area, {"name": area, "total": 0, "completed": 0, "inProgress": 0, "planned": 0})
        a["total"] += 1
        if req["status"] == "completed":
            a["completed"] += 1
        elif req["status"] in ("in_progress", "verify_pending"):
            a["inProgress"] += 1
        else:
            a["planned"] += 1
    by_area = sorted(area_map.values(), key=lambda x: (-x["total"], x["name"]))[:12]
    for a in by_area:
        a["completionPct"] = _safe_pct(a["completed"], a["total"]) or 0
    if not by_area and roadmap_data.get("phases"):
        for ph in roadmap_data["phases"]:
            by_area.append({
                "name": ph["name"],
                "total": ph["total"],
                "completed": ph["completed"],
                "inProgress": 0,
                "planned": max(0, ph["total"] - ph["completed"]),
                "completionPct": ph.get("pct") or 0,
            })

    return {
        "sprintWindow": sprint_window,
        "burndown": burndown,
        "gantt": gantt,
        "statusDonut": status_donut,
        "funnel": funnel_stages,
        "velocity": velocity,
        "workload": workload,
        "byLabel": by_label,
        "byArea": by_area,
        "heatmap": heatmap,
    }


def collect_project_snapshot(
    cfg,
    offline=False,
    fetch=False,
    days=None,
    project_override=None,
    cached_gh_data=None,
    gh_out=None,
):
    """Collect the complete, project-scoped progress snapshot for `qstack dashboard`."""
    warnings = list(cfg.warnings)
    dash_cfg = cfg.data.get("dashboard") or {}
    board_cfg = cfg.data.get("board") or {}
    stats_days = int(days if days is not None else (dash_cfg.get("statsDays") or 30))

    sprint_cfg = board_cfg.get("sprint")
    current_sprint = None
    if isinstance(sprint_cfg, dict):
        try:
            current_sprint = sprint_name(sprint_cfg, datetime.date.today())
        except (KeyError, ValueError, IndexError) as err:
            warnings.append(f"board.sprint formatting failed: {err}")

    if cached_gh_data is not None:
        gh_data = cached_gh_data
    else:
        gh_data = collect_github(cfg, offline=offline, project_override=project_override, warnings=warnings)
    if isinstance(gh_out, dict):
        gh_out["data"] = gh_data
    specs_data = collect_specs(cfg)
    roadmap_data = collect_roadmap(cfg, warnings=warnings)
    todos_data = collect_local_todos(cfg)
    worktrees = _collect_worktrees(cfg, fetch=fetch, warnings=warnings)
    work_folders = _collect_work_folders(cfg)
    autopilot_runs, standalone_trails = _collect_autopilot_and_trails(cfg, work_folders)
    evidence_data = _collect_evidence(cfg)
    metrics_data = collect_metrics(cfg, days=stats_days)

    return _assemble_project_snapshot(
        cfg,
        gh_data=gh_data,
        specs_data=specs_data,
        roadmap_data=roadmap_data,
        todos_data=todos_data,
        worktrees=worktrees,
        work_folders=work_folders,
        autopilot_runs=autopilot_runs,
        standalone_trails=standalone_trails,
        evidence_data=evidence_data,
        metrics_data=metrics_data,
        sprint_cfg=sprint_cfg,
        current_sprint=current_sprint,
        offline=offline,
        warnings=warnings,
    )


def _assemble_project_snapshot(
    cfg,
    *,
    gh_data,
    specs_data,
    roadmap_data,
    todos_data,
    worktrees,
    work_folders,
    autopilot_runs,
    standalone_trails,
    evidence_data,
    metrics_data,
    sprint_cfg,
    current_sprint,
    offline,
    warnings,
):
    dash_cfg = cfg.data.get("dashboard") or {}
    board_cfg = cfg.data.get("board") or {}
    repo_cfg = cfg.data.get("repo") or {}

    # Index local artifacts for cross-linking.
    wt_by_issue = {}
    for wt in worktrees:
        inum = wt.get("issueNumber")
        if inum and inum not in wt_by_issue:
            wt_by_issue[inum] = wt
    req_by_issue = {}
    req_by_id = {}
    for req in specs_data["requirements"]:
        req_by_id[str(req["id"]).upper()] = req
        if req.get("issue") and req["issue"] not in req_by_issue:
            req_by_issue[req["issue"]] = req

    in_progress_name = str(board_cfg.get("inProgress") or "In Progress")
    prs = gh_data["prs"]
    tasks = []
    for raw in gh_data["issues"]:
        num = raw["number"]
        sub_raw = raw.get("subIssuesSummary") or {}
        sub_total = int(sub_raw.get("total") or 0)
        sub_completed = int(sub_raw.get("completed") or 0)
        ac = parse_issue_acceptance_criteria(raw.get("body") or "")
        latest_note, milestones = _extract_task_comments(raw.get("comments") or [])

        matched_prs = [
            {
                "number": p["number"],
                "title": p["title"],
                "state": p["state"],
                "url": p["url"],
                "headRefName": p["headRefName"],
                "isDraft": p["isDraft"],
                "updatedAt": p.get("updatedAt") or "",
                "mergedAt": p.get("mergedAt"),
                "checks": p["checks"],
            }
            for p in prs
            if _pr_matches_issue(p, num, cfg)
        ]

        wf = work_folders.get(num)
        wt = wt_by_issue.get(num)
        req_doc = req_by_issue.get(num)
        if req_doc is None:
            # Also match `REQ-<num>` / `BUG-<num>` for issue numbers below 1000.
            req_doc = req_by_id.get(f"REQ-{num}") or req_by_id.get(f"BUG-{num}")
            if req_doc is not None and req_doc.get("issue") is None:
                req_doc["issue"] = num

        # If linked requirement doc has checkboxes and issue body has none, surface spec ACs too.
        if ac["total"] == 0 and req_doc and req_doc["acceptanceCriteria"]["total"] > 0:
            ac = req_doc["acceptanceCriteria"]

        label_names = [lb["name"] for lb in (raw["labels"] or []) if lb.get("name")]
        has_verify_label = any(VERIFY_PENDING_LABEL_RE.search(lb) for lb in label_names)
        needs_human = any(NEEDS_HUMAN_LABEL_RE.search(lb) for lb in label_names)
        title_spec_refs = sorted({m.group(1).upper() for m in REQ_ID_RE.finditer(raw["title"] or "")})

        task_item = {
            "number": num,
            "title": raw["title"],
            "state": raw["state"],
            "url": raw["url"],
            "boardStatus": raw["boardStatus"],
            "sprint": raw["sprint"],
            "assignees": raw["assignees"],
            "labels": raw["labels"],
            "createdAt": raw["createdAt"],
            "updatedAt": raw["updatedAt"],
            "closedAt": raw["closedAt"],
            "subIssues": {
                "total": sub_total,
                "completed": sub_completed,
                "pct": _safe_pct(sub_completed, sub_total),
            },
            "acceptanceCriteria": ac,
            "pendingAcCount": max(0, ac["total"] - ac["completed"]),
            "latestStatusNote": latest_note,
            "milestones": milestones,
            "linkedPrs": matched_prs,
            "worktree": {
                "path": wt["path"],
                "branch": wt["branch"],
                "status": wt["status"],
                "dirty": wt["dirty"],
                "ahead": wt["ahead"],
            } if wt else None,
            "workFolder": {
                "path": wf["path"],
                "archived": wf["archived"],
                "fileCount": wf["fileCount"],
                "files": wf["files"],
                "hasTrail": wf["hasTrail"],
                "trailRowCount": wf["trailRowCount"],
            } if wf else None,
            "reqDoc": {
                "id": req_doc["id"],
                "path": req_doc["path"],
                "title": req_doc["title"],
            } if req_doc else None,
            "specRefs": title_spec_refs,
            "tier": "large" if req_doc else ("medium" if ac["total"] > 0 else "small"),
        }
        pct, source = _compute_task_progress(task_item, in_progress_name)
        bucket = _classify_task_bucket(task_item, in_progress_name)
        completed = (bucket == "completed")
        has_merged_pr = any(p["state"] == "MERGED" for p in matched_prs)
        verify_pending = (not completed) and (has_verify_label or has_merged_pr)

        task_item["progressPct"] = pct
        task_item["progressSource"] = source
        task_item["bucket"] = bucket
        task_item["completed"] = completed
        task_item["verifyPending"] = verify_pending
        task_item["needsHuman"] = (not completed) and needs_human
        tasks.append(task_item)

        # Back-link issue info onto the matching requirement doc.
        if req_doc is not None:
            req_doc["linkedIssue"] = {
                "number": num,
                "state": task_item["state"],
                "boardStatus": task_item["boardStatus"],
                "url": task_item["url"],
                "progressPct": pct,
                "prCount": len(matched_prs),
                "verifyPending": verify_pending,
                "acTotal": ac["total"],
                "acCompleted": ac["completed"],
            }
            if req_doc["status"] != "archived":
                if verify_pending:
                    req_doc["status"] = "verify_pending"
                    req_doc["verifyPending"] = True
                elif task_item["completed"]:
                    req_doc["status"] = "completed"
                    req_doc["verifyPending"] = False
                elif bucket == "in_progress" and req_doc["status"] == "planned":
                    req_doc["status"] = "in_progress"

        # Surface open verification/follow-up issues on any referenced spec doc.
        if not completed:
            for ref_id in title_spec_refs:
                ref_req = req_by_id.get(ref_id)
                if ref_req is not None and (req_doc is None or ref_req["path"] != req_doc["path"]):
                    ref_req["pendingFollowups"].append({
                        "number": num,
                        "title": task_item["title"],
                        "url": task_item["url"],
                        "verifyPending": verify_pending,
                        "pendingAcCount": task_item["pendingAcCount"],
                    })

    # Build status ordering & counts.
    configured_order = list(board_cfg.get("statusOrder") or ["In Progress", "Todo", "Done"])
    seen_statuses = list(configured_order)
    if gh_data["board"]:
        for opt in gh_data["board"].get("statusOptions") or []:
            if opt not in seen_statuses:
                seen_statuses.append(opt)
    for t in tasks:
        if t["boardStatus"] not in seen_statuses:
            seen_statuses.append(t["boardStatus"])

    status_counts = Counter(t["boardStatus"] for t in tasks)
    sprints_seen = sorted({t["sprint"] for t in tasks if t.get("sprint")})
    if current_sprint and current_sprint not in sprints_seen:
        sprints_seen.insert(0, current_sprint)
    assignees_seen = sorted({a for t in tasks for a in (t.get("assignees") or [])})
    labels_seen = sorted({lb["name"] for t in tasks for lb in (t.get("labels") or [])})

    # Summary roll-ups.
    t_total = len(tasks)
    t_completed = sum(1 for t in tasks if t["bucket"] == "completed")
    t_in_progress = sum(1 for t in tasks if t["bucket"] == "in_progress")
    t_todo = sum(1 for t in tasks if t["bucket"] == "todo")
    t_verify_pending = sum(1 for t in tasks if t.get("verifyPending"))
    t_with_unchecked_ac = sum(1 for t in tasks if (not t["completed"]) and t.get("pendingAcCount", 0) > 0)
    t_needs_human = sum(1 for t in tasks if t.get("needsHuman"))

    sprint_tasks = [t for t in tasks if current_sprint and t.get("sprint") == current_sprint]
    sp_total = len(sprint_tasks)
    sp_completed = sum(1 for t in sprint_tasks if t["completed"])
    sp_in_progress = sum(1 for t in sprint_tasks if t["bucket"] == "in_progress")
    sp_todo = sum(1 for t in sprint_tasks if t["bucket"] == "todo")

    # Avoid double-counting ACs when a task inherited its req_doc's checkboxes, and exclude archived docs.
    ac_total = sum(t["acceptanceCriteria"]["total"] for t in tasks)
    ac_completed = sum(t["acceptanceCriteria"]["completed"] for t in tasks)
    for req in specs_data["requirements"]:
        if req.get("status") == "archived":
            continue
        if not req.get("linkedIssue"):
            ac_total += req["acceptanceCriteria"]["total"]
            ac_completed += req["acceptanceCriteria"]["completed"]

    req_list = specs_data["requirements"]
    req_total = len(req_list)
    req_archived = sum(1 for r in req_list if r["status"] == "archived")
    req_active_total = req_total - req_archived
    req_completed = sum(1 for r in req_list if r["status"] == "completed")
    req_verify_pending = sum(1 for r in req_list if r["status"] == "verify_pending")
    req_in_progress = sum(1 for r in req_list if r["status"] == "in_progress")
    req_planned = sum(1 for r in req_list if r["status"] == "planned")
    req_unfinished = req_verify_pending + req_in_progress + req_planned
    req_ac_total = sum(r["acceptanceCriteria"]["total"] for r in req_list if r["status"] != "archived")
    req_ac_completed = sum(r["acceptanceCriteria"]["completed"] for r in req_list if r["status"] != "archived")

    # Unified Action Queue counts (deduplicated across linked specs & open issues).
    unlinked_open_tasks = [t for t in tasks if (not t["completed"]) and not t.get("reqDoc")]
    aq_unfinished = req_unfinished + len(unlinked_open_tasks)
    aq_verify_pending = req_verify_pending + sum(1 for t in unlinked_open_tasks if t.get("verifyPending"))
    aq_pending_acs = (
        sum(t.get("pendingAcCount", 0) for t in tasks if not t["completed"])
        + sum(
            max(0, r["acceptanceCriteria"]["total"] - r["acceptanceCriteria"]["completed"])
            for r in req_list
            if r["status"] not in ("completed", "archived") and not r.get("linkedIssue")
        )
        + max(0, (roadmap_data.get("total") or 0) - (roadmap_data.get("completed") or 0))
    )

    pr_open = [p for p in prs if p["state"] == "OPEN"]
    pr_merged = [p for p in prs if p["state"] == "MERGED"]
    pr_ci_pass = sum(1 for p in pr_open if p["checks"]["state"] == "pass")
    pr_ci_fail = sum(1 for p in pr_open if p["checks"]["state"] == "fail")
    pr_ci_pending = sum(1 for p in pr_open if p["checks"]["state"] == "pending")

    wt_counts = Counter(w["status"] for w in worktrees)
    ap_running = sum(1 for r in autopilot_runs if r.get("status") == "running")
    ap_paused = sum(1 for r in autopilot_runs if r.get("status") in ("paused", "parked"))

    # Overall headline progress (transparently prioritizes richest active tracker).
    if t_total > 0:
        overall_pct = _safe_pct(t_completed, t_total)
        overall_basis = f"{t_completed}/{t_total} tasks completed"
    elif roadmap_data["total"] > 0:
        overall_pct = roadmap_data["pct"]
        overall_basis = f"{roadmap_data['completed']}/{roadmap_data['total']} roadmap items completed"
    elif req_active_total > 0:
        overall_pct = _safe_pct(req_completed, req_active_total)
        overall_basis = f"{req_completed}/{req_active_total} requirement specs completed"
    else:
        overall_pct = None
        overall_basis = "No tracked tasks or specs"

    slug = repo_cfg.get("slug")
    repo_name = slug.split("/")[-1] if slug and "/" in slug else (os.path.basename(cfg.main_checkout or cfg.cwd) or "qstack")
    head_sha = git("rev-parse", "--verify", "HEAD", cwd=cfg.cwd)
    cur_branch = git("branch", "--show-current", cwd=cfg.cwd) or "(detached)"
    autonomy = cfg.data.get("autonomy") or {}
    charts_payload = _build_charts_payload(
        cfg,
        tasks,
        prs,
        specs_data,
        roadmap_data,
        sprint_cfg,
        current_sprint,
        seen_statuses,
        status_counts,
    )

    return {
        "schemaVersion": 1,
        "generatedAt": utc_now_iso(),
        "project": {
            "title": dash_cfg.get("title") or repo_name,
            "subtitle": dash_cfg.get("subtitle") or slug or (cfg.main_checkout or cfg.cwd),
            "slug": slug,
            "defaultBranch": repo_cfg.get("defaultBranch") or "main",
            "currentBranch": cur_branch,
            "headSha": head_sha,
            "headShort": head_sha[:12] if head_sha else None,
            "checkout": cfg.checkout,
            "mainCheckout": cfg.main_checkout,
            "hasTeamConfig": cfg.has_team,
            "teamConfigPath": os.path.relpath(cfg.team_path, cfg.main_checkout).replace(os.sep, "/")
            if (cfg.team_path and cfg.main_checkout and os.path.isfile(cfg.team_path))
            else cfg.team_path,
            "outputPath": dash_cfg.get("outputPath") or ".work/dashboard.html",
            "sections": list(dash_cfg.get("sections") or ["overview", "timeline", "board", "specs", "workspace", "metrics"]),
            "boardEnabled": bool(board_cfg.get("enabled")),
            "board": gh_data["board"],
            "currentSprint": current_sprint,
            "statusOrder": seen_statuses,
            "inProgressStatus": in_progress_name,
            "offline": bool(offline),
            "githubAvailable": gh_data["available"],
            "autonomyOn": [k for k, v in autonomy.items() if v is True],
            "autonomyOff": [k for k, v in autonomy.items() if v is not True],
        },
        "warnings": warnings,
        "summary": {
            "overallProgressPct": overall_pct,
            "overallBasis": overall_basis,
            "tasks": {
                "total": t_total,
                "completed": t_completed,
                "incomplete": t_total - t_completed,
                "inProgress": t_in_progress,
                "todo": t_todo,
                "verifyPending": t_verify_pending,
                "withUncheckedAc": t_with_unchecked_ac,
                "needsHuman": t_needs_human,
                "completionPct": _safe_pct(t_completed, t_total),
                "byStatus": dict(status_counts),
            },
            "currentSprint": {
                "name": current_sprint,
                "total": sp_total,
                "completed": sp_completed,
                "incomplete": sp_total - sp_completed,
                "inProgress": sp_in_progress,
                "todo": sp_todo,
                "completionPct": _safe_pct(sp_completed, sp_total),
            },
            "acceptanceCriteria": {
                "total": ac_total,
                "completed": ac_completed,
                "pending": max(0, ac_total - ac_completed),
                "completionPct": _safe_pct(ac_completed, ac_total),
            },
            "specs": {
                "total": req_total,
                "activeTotal": req_active_total,
                "archived": req_archived,
                "completed": req_completed,
                "verifyPending": req_verify_pending,
                "inProgress": req_in_progress,
                "planned": req_planned,
                "unfinished": req_unfinished,
                "completionPct": _safe_pct(req_completed, req_active_total if req_active_total > 0 else req_total),
                "designCount": len(specs_data["designs"]),
                "adrCount": len(specs_data["adrs"]),
                "acTotal": req_ac_total,
                "acCompleted": req_ac_completed,
                "acPct": _safe_pct(req_ac_completed, req_ac_total),
            },
            "roadmap": {
                "configured": roadmap_data["configured"],
                "file": roadmap_data["file"],
                "phaseCount": len(roadmap_data["phases"]),
                "total": roadmap_data["total"],
                "completed": roadmap_data["completed"],
                "completionPct": roadmap_data["pct"],
            },
            "todos": {
                "total": todos_data["total"],
                "completed": todos_data["completed"],
                "open": todos_data["open"],
            },
            "actionQueue": {
                "unfinished": aq_unfinished,
                "verifyPending": aq_verify_pending,
                "pendingAcs": aq_pending_acs,
                "openTodos": todos_data["open"],
            },
            "prs": {
                "open": len(pr_open),
                "draft": sum(1 for p in pr_open if p.get("isDraft")),
                "merged": len(pr_merged),
                "ciPass": pr_ci_pass,
                "ciFail": pr_ci_fail,
                "ciPending": pr_ci_pending,
            },
            "workspace": {
                "worktreesTotal": len(worktrees),
                "worktreesRemovable": wt_counts.get("REMOVABLE", 0),
                "worktreesKeep": wt_counts.get("KEEP", 0),
                "worktreesDesktop": wt_counts.get("DESKTOP-APP", 0),
                "worktreesMissing": wt_counts.get("MISSING", 0),
                "workFoldersActive": sum(1 for w in work_folders.values() if not w["archived"]),
                "workFoldersArchived": sum(1 for w in work_folders.values() if w["archived"]),
                "autopilotTotal": len(autopilot_runs),
                "autopilotRunning": ap_running,
                "autopilotPaused": ap_paused,
                "evidenceTotal": evidence_data["total"],
                "evidenceHeadOk": (evidence_data["headCheck"] or {}).get("ok"),
            },
        },
        "filters": {
            "statuses": seen_statuses,
            "sprints": sprints_seen,
            "assignees": assignees_seen,
            "labels": labels_seen,
            "areas": sorted({r.get("area") or "general" for r in req_list if r.get("status") != "archived"}),
        },
        "tasks": tasks,
        "prs": prs,
        "specs": specs_data,
        "roadmap": roadmap_data,
        "todos": todos_data,
        "wayfinder": gh_data["wayfinder"],
        "workspace": {
            "worktrees": worktrees,
            "workFolders": sorted(work_folders.values(), key=lambda x: x["issue"], reverse=True),
            "autopilotRuns": autopilot_runs,
            "standaloneTrails": standalone_trails,
            "evidence": evidence_data,
        },
        "metrics": metrics_data,
        "charts": charts_payload,
    }
