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
AC_ITEM_LINE_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\*\*)?((?:(?:REQ|BUG|SPEC)-\d+\s+)?AC-\d+[A-Za-z0-9_-]*)(?:\*\*)?(?:\s*[—–:\-]\s*(.*))?$", re.I)
AC_TABLE_ROW_RE = re.compile(r"^\|\s*(?:\*\*)?((?:(?:REQ|BUG|SPEC)-\d+\s+)?AC-\d+[A-Za-z0-9_-]*)(?:\*\*)?\s*\|\s*(.*?)\s*\|", re.I)
AC_REF_RE = re.compile(r"\b((?:(?:REQ|BUG|SPEC)-\d+\s+|#\d+\s+)?AC-\d+[A-Za-z0-9_-]*)\b", re.I)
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
DEFAULT_TRIAGE_ROLES = {
    "needs_triage": ("needs-triage", "triage"),
    "needs_info": ("needs-info", "more-info", "awaiting-info"),
    "ready_for_agent": ("ready-for-agent", "agent-ready"),
    "ready_for_human": ("ready-for-human", "needs-human"),
    "wontfix": ("wontfix", "won't fix", "not planned"),
    "bug": ("bug",),
    "enhancement": ("enhancement", "feature"),
}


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
    """Extract acceptance criteria from a requirement doc or issue body without counting Affected Components checkboxes.

    Prefers `- [ ]` / `- [x]` checkboxes inside `## Acceptance Criteria` (and related verification
    sections). Also extracts `### AC-nn` Given/When/Then headings, numbered/bulleted `AC-nn` items
    (per `qstack:to-spec`), and Markdown table `| AC-nn | ... |` rows when criteria are written
    without checkboxes. Falls back to document checkboxes outside non-AC sections
    (`## Affected Components`, `## Out of Scope`) for compact specs/issues without an AC heading.
    """
    ac_section_cbs = []
    ac_headings = []
    seen_heading_keys = set()
    fallback_cbs = []
    current_h2 = ""
    in_ac_section = False
    in_non_ac_section = False

    def add_heading(ac_id, title_text, line_no):
        key = (ac_id.upper(), line_no)
        if key in seen_heading_keys:
            return
        seen_heading_keys.add(key)
        clean_title = (title_text or "").strip().strip("* ")
        ac_headings.append({
            "id": ac_id.strip(),
            "title": clean_title or ac_id.strip(),
            "line": line_no,
        })

    for line_no, line in _iter_non_fenced_lines(text):
        stripped = line.strip()
        hm = re.match(r"^(#{2,4})[ \t]+(.*)$", stripped)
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
                acm = AC_HEADING_RE.match(stripped)
                if acm:
                    add_heading(acm.group(1), acm.group(2), line_no)
                continue

        cm = CHECKBOX_RE.match(line)
        if cm:
            checked = cm.group(2).lower() == "x"
            label = cm.group(4).strip()
            entry = {"checked": checked, "text": label, "line": line_no, "section": current_h2 or None}
            if in_ac_section:
                ac_section_cbs.append(entry)
            elif not in_non_ac_section:
                fallback_cbs.append(entry)
            continue

        if in_ac_section:
            ilm = AC_ITEM_LINE_RE.match(line)
            if ilm:
                add_heading(ilm.group(1), ilm.group(2), line_no)
                continue
            tm = AC_TABLE_ROW_RE.match(stripped)
            if tm:
                add_heading(tm.group(1), tm.group(2), line_no)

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
    """Parse acceptance criteria checkboxes and AC-nn definitions from an issue body with full-body line numbers."""
    parsed = parse_spec_acceptance_criteria(body)
    if parsed["total"] > 0 or parsed["headingsCount"] > 0:
        return parsed
    ac_text = extract_acceptance_criteria(body)
    if ac_text and not ac_text.strip().startswith("(none"):
        fallback = parse_markdown_checkboxes(ac_text)
        if fallback["total"] > 0:
            fallback["format"] = "checkboxes"
            fallback["headingsCount"] = 0
            fallback["headings"] = []
            return fallback
    return parsed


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


def _merge_comment_nodes(first_nodes, last_nodes):
    """Deduplicate comment lists fetched from both `first: N` and `last: M` GraphQL edges."""
    merged = []
    seen = set()
    for c in [*(first_nodes or []), *(last_nodes or [])]:
        if not isinstance(c, dict):
            continue
        cid = c.get("id")
        if cid:
            key = ("id", str(cid))
        else:
            author = ((c.get("author") or c.get("user") or {}).get("login")) or "?"
            stamp = str(c.get("createdAt") or c.get("created_at") or c.get("updatedAt") or c.get("updated_at") or "")
            key = ("sig", author, stamp, str(c.get("body") or "")[:120])
        if key in seen:
            continue
        seen.add(key)
        merged.append(c)
    return merged


def _extract_task_comments(comments, issue_author=None):
    """Extract latest `<!-- task:status -->` note, `<!-- task:milestone -->` entries, and triage reply signal."""
    status_notes = []
    milestones = []
    latest_triage_ts = ""
    latest_reporter_ts = ""
    author_low = str(issue_author or "").strip().lower()

    for c in comments or []:
        if not isinstance(c, dict):
            continue
        body = str(c.get("body") or "")
        author = ((c.get("author") or c.get("user") or {}).get("login")) or "?"
        created = str(c.get("createdAt") or c.get("created_at") or c.get("updatedAt") or c.get("updated_at") or "")
        updated = str(c.get("updatedAt") or c.get("updated_at") or created)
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
        if "## triage notes" in body.lower() or "this was generated by ai during triage" in body.lower():
            if updated > latest_triage_ts:
                latest_triage_ts = updated
        elif author_low and author.strip().lower() == author_low:
            if created > latest_reporter_ts:
                latest_reporter_ts = created

    status_notes.sort(key=lambda x: x["updatedAt"])
    milestones.sort(key=lambda x: x["updatedAt"], reverse=True)
    reporter_replied = bool(latest_reporter_ts and (not latest_triage_ts or latest_reporter_ts > latest_triage_ts))
    return (status_notes[-1] if status_notes else None), milestones[:10], reporter_replied


def _parse_blocked_by_refs(body):
    """Extract fallback `#N` blocker references from a `## Blocked by` section or `**Blocked by:**` line."""
    refs = []
    sec = _extract_markdown_section(body, "Blocked by")
    if sec and "none" not in sec.lower().split("\n")[0]:
        for m in ISSUE_REF_RE.finditer(sec):
            num = int(m.group(1))
            if num not in refs:
                refs.append(num)
    for _ln_no, line in _iter_non_fenced_lines(body):
        bm = re.match(r"^\s*(?:[-*+]\s+)?\*\*Blocked by:\*\*\s*(.+)$", line, re.I)
        if bm and "none" not in bm.group(1).lower():
            for m in ISSUE_REF_RE.finditer(bm.group(1)):
                num = int(m.group(1))
                if num not in refs:
                    refs.append(num)
    return refs


def extract_issue_body_sections(body, max_preview_chars=3000):
    """Extract high-signal spec sections from a GitHub Issue body for Drawer preview."""
    raw = str(body or "").strip()
    if not raw:
        return {"hasBody": False, "sections": [], "preview": ""}
    wanted = [
        ("Problem Statement", "problem"),
        ("Solution", "solution"),
        ("What to build", "build"),
        ("User Stories", "stories"),
        ("Implementation Decisions", "decisions"),
        ("Testing Decisions", "testing"),
        ("Out of Scope", "out_of_scope"),
        ("Blocked by", "blocked_by"),
    ]
    sections = []
    for heading, key in wanted:
        txt = _extract_markdown_section(raw, heading)
        if txt:
            sections.append({"key": key, "heading": heading, "text": txt[:1200]})
    preview = raw[:max_preview_chars]
    return {
        "hasBody": True,
        "sections": sections,
        "preview": preview,
        "truncated": len(raw) > max_preview_chars,
    }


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
    sprint_iterations = []
    sprint_is_iteration = False
    sprint_field_name = sprint_cfg.get("field") if isinstance(sprint_cfg, dict) else None
    if sprint_field_name:
        sprint_field = next((f for f in fields if f.get("name") == sprint_field_name), None)
        if sprint_field:
            sprint_options = [o.get("name") for o in (sprint_field.get("options") or []) if o.get("name")]
            cfg_obj = sprint_field.get("configuration") or {}
            raw_iters = [*(cfg_obj.get("iterations") or []), *(cfg_obj.get("completedIterations") or [])]
            if raw_iters:
                sprint_is_iteration = True
                for it in raw_iters:
                    title = it.get("title")
                    if title:
                        sprint_iterations.append({
                            "id": it.get("id"),
                            "title": title,
                            "startDate": it.get("startDate"),
                            "duration": it.get("duration"),
                        })
                        if title not in sprint_options:
                            sprint_options.append(title)

    # Detect optional Projects v2 fields (Priority, Start date, Target date, Estimate) when present on board.
    field_names_on_board = {f.get("name"): f for f in fields if f.get("name")}
    pf_cfg = (cfg.data.get("dashboard") or {}).get("projectFields") or {}
    optional_fields = {}
    for role in ("priority", "startDate", "targetDate", "estimate"):
        fname = pf_cfg.get(role)
        if isinstance(fname, str) and fname.strip() and fname.strip() in field_names_on_board:
            optional_fields[role] = fname.strip()

    return {
        "number": board["number"],
        "title": board["title"],
        "id": board["id"],
        "statusField": board_cfg["statusField"],
        "statusOptions": status_options,
        "sprintField": sprint_field_name,
        "sprintOptions": sprint_options,
        "sprintIsIteration": sprint_is_iteration,
        "sprintIterations": sprint_iterations,
        "optionalFields": optional_fields,
    }


def _build_issue_gql_fields(board_info, rich=True):
    """Build GraphQL field selection for an Issue node and its Projects v2 items."""
    opt_fields = (board_info or {}).get("optionalFields") or {}
    sprint_field = (board_info or {}).get("sprintField")
    var_defs = ["$statusField: String!"]
    project_sel = [
        "id",
        "project { ... on ProjectV2 { id } }",
        "statusVal: fieldValueByName(name: $statusField) { ... on ProjectV2ItemFieldSingleSelectValue { name } }",
    ]
    if sprint_field:
        var_defs.append("$sprintField: String!")
        if rich:
            project_sel.append(
                "sprintVal: fieldValueByName(name: $sprintField) { "
                "... on ProjectV2ItemFieldSingleSelectValue { name } "
                "... on ProjectV2ItemFieldIterationValue { title startDate duration } }"
            )
        else:
            project_sel.append(
                "sprintVal: fieldValueByName(name: $sprintField) { ... on ProjectV2ItemFieldSingleSelectValue { name } }"
            )
    if rich:
        if opt_fields.get("priority"):
            var_defs.append("$priorityField: String!")
            project_sel.append(
                "priorityVal: fieldValueByName(name: $priorityField) { ... on ProjectV2ItemFieldSingleSelectValue { name } }"
            )
        if opt_fields.get("startDate"):
            var_defs.append("$startDateField: String!")
            project_sel.append(
                "startDateVal: fieldValueByName(name: $startDateField) { ... on ProjectV2ItemFieldDateValue { date } }"
            )
        if opt_fields.get("targetDate"):
            var_defs.append("$targetDateField: String!")
            project_sel.append(
                "targetDateVal: fieldValueByName(name: $targetDateField) { ... on ProjectV2ItemFieldDateValue { date } }"
            )
        if opt_fields.get("estimate"):
            var_defs.append("$estimateField: String!")
            project_sel.append(
                "estimateVal: fieldValueByName(name: $estimateField) { ... on ProjectV2ItemFieldNumberValue { number } }"
            )

    rel_fields = (
        "parent { number title state } "
        "subIssues(first: 20) { nodes { number title state } } "
        "blockedBy(first: 20) { nodes { number title state } } "
        "blocking(first: 20) { nodes { number title state } } "
    ) if rich else ""

    node_fields = (
        "number title state url body createdAt updatedAt closedAt "
        "author { login } "
        "milestone { number title dueOn state } "
        "assignees(first: 10) { nodes { login } } "
        "labels(first: 20) { nodes { name color } } "
        "subIssuesSummary { total completed } "
        f"{rel_fields}"
        "firstComments: comments(first: 10) { nodes { id body createdAt updatedAt author { login } } } "
        "comments(last: 15) { nodes { id body createdAt updatedAt author { login } } } "
        f"projectItems(first: 20) {{ nodes {{ {' '.join(project_sel)} }} }}"
    )
    return var_defs, node_fields


def _normalize_graphql_issue_node(n, repo_slug, board_info):
    """Normalize a raw GraphQL Issue node into the dashboard internal issue dict."""
    pnodes = ((n.get("projectItems") or {}).get("nodes")) or []
    pitem = next(
        (p for p in pnodes if ((p or {}).get("project") or {}).get("id") == board_info["id"]),
        None,
    ) if board_info else None
    iteration_win = None
    priority_val = None
    start_date_val = None
    target_date_val = None
    estimate_val = None
    if pitem is None:
        board_status = "Not on the board" if board_info else ("Done" if str(n.get("state") or "").upper() == "CLOSED" else "Todo")
        board_sprint = None
        board_item_id = None
    else:
        board_item_id = pitem.get("id")
        st_val = pitem.get("statusVal") or pitem.get("fieldValueByName") or {}
        board_status = st_val.get("name") or "No status"
        sp_val = pitem.get("sprintVal") or {}
        board_sprint = sp_val.get("name") or sp_val.get("title") or None
        if sp_val.get("startDate"):
            iteration_win = {
                "title": sp_val.get("title") or board_sprint,
                "startDate": sp_val.get("startDate"),
                "duration": sp_val.get("duration"),
            }
        pr_val = pitem.get("priorityVal") or {}
        priority_val = pr_val.get("name") or None
        sd_val = pitem.get("startDateVal") or {}
        start_date_val = sd_val.get("date") or None
        td_val = pitem.get("targetDateVal") or {}
        target_date_val = td_val.get("date") or None
        est_val = pitem.get("estimateVal") or {}
        if est_val.get("number") is not None:
            estimate_val = est_val.get("number")

    def _norm_rel_nodes(edge):
        raw_nodes = ((edge or {}).get("nodes")) if isinstance(edge, dict) else (edge if isinstance(edge, list) else [])
        out = []
        for rn in raw_nodes or []:
            if isinstance(rn, dict) and rn.get("number"):
                out.append({
                    "number": int(rn["number"]),
                    "title": rn.get("title") or "",
                    "state": str(rn.get("state") or "OPEN").upper(),
                })
        return out

    parent_raw = n.get("parent")
    parent_obj = None
    if isinstance(parent_raw, dict) and parent_raw.get("number"):
        parent_obj = {
            "number": int(parent_raw["number"]),
            "title": parent_raw.get("title") or "",
            "state": str(parent_raw.get("state") or "OPEN").upper(),
        }

    ms_raw = n.get("milestone")
    milestone_obj = None
    if isinstance(ms_raw, dict) and ms_raw.get("title"):
        milestone_obj = {
            "number": ms_raw.get("number"),
            "title": ms_raw.get("title"),
            "dueOn": ms_raw.get("dueOn"),
            "state": str(ms_raw.get("state") or "OPEN").upper(),
        }

    first_comments = ((n.get("firstComments") or {}).get("nodes")) or []
    last_comments = ((n.get("comments") or {}).get("nodes")) or []
    merged_comments = _merge_comment_nodes(first_comments, last_comments)
    author_login = ((n.get("author") or {}).get("login")) or ""

    return {
        "number": int(n["number"]),
        "title": n.get("title") or "",
        "state": str(n.get("state") or "OPEN").upper(),
        "url": n.get("url") or f"https://github.com/{repo_slug}/issues/{n['number']}",
        "body": n.get("body") or "",
        "author": author_login,
        "createdAt": n.get("createdAt") or "",
        "updatedAt": n.get("updatedAt") or "",
        "closedAt": n.get("closedAt"),
        "milestone": milestone_obj,
        "assignees": [a.get("login") for a in ((n.get("assignees") or {}).get("nodes") or []) if a.get("login")],
        "labels": [
            {"name": lb.get("name") or "", "color": lb.get("color") or ""}
            for lb in ((n.get("labels") or {}).get("nodes") or [])
            if lb.get("name")
        ],
        "parent": parent_obj,
        "subIssuesSummary": n.get("subIssuesSummary") or {"total": 0, "completed": 0},
        "subIssuesList": _norm_rel_nodes(n.get("subIssues")),
        "blockedBy": _norm_rel_nodes(n.get("blockedBy")),
        "blocking": _norm_rel_nodes(n.get("blocking")),
        "comments": merged_comments,
        "boardItemId": board_item_id,
        "boardStatus": board_status,
        "sprint": board_sprint,
        "iterationWindow": iteration_win,
        "projectPriority": priority_val,
        "projectStartDate": start_date_val,
        "projectTargetDate": target_date_val,
        "projectEstimate": estimate_val,
    }


def _fetch_issues_graphql(cfg, repo_slug, state_qualifier, limit, board_info, rich=True):
    """Fetch open or closed issues via `repository.issues` GraphQL (avoids 30 req/min Search API limit)."""
    owner, repo_name = repo_slug.split("/", 1)
    state_enum = "CLOSED" if state_qualifier == "closed" else "OPEN"
    var_defs, node_fields = _build_issue_gql_fields(board_info, rich=rich)
    all_vars = ["$owner: String!", "$repo: String!", "$state: IssueState!", "$first: Int!", "$after: String", *var_defs]
    gql = (
        f"query({', '.join(all_vars)}) {{ "
        "repository(owner: $owner, name: $repo) { "
        "issues(states: [$state], first: $first, after: $after, orderBy: {field: UPDATED_AT, direction: DESC}) { "
        "totalCount pageInfo { hasNextPage endCursor } "
        f"nodes {{ {node_fields} }} "
        "} } }"
    )

    opt_fields = board_info.get("optionalFields") or {}
    sprint_field = board_info.get("sprintField")
    items = []
    total_count = 0
    cursor = None
    while len(items) < limit:
        batch = min(50, limit - len(items))
        argv = [
            "gh", "api", "graphql",
            "-f", f"query={gql}",
            "-f", f"owner={owner}",
            "-f", f"repo={repo_name}",
            "-f", f"state={state_enum}",
            "-F", f"first={batch}",
            "-f", f"statusField={board_info['statusField']}",
        ]
        if sprint_field:
            argv.extend(["-f", f"sprintField={sprint_field}"])
        if rich:
            for role, var_name in (
                ("priority", "priorityField"),
                ("startDate", "startDateField"),
                ("targetDate", "targetDateField"),
                ("estimate", "estimateField"),
            ):
                if opt_fields.get(role):
                    argv.extend(["-f", f"{var_name}={opt_fields[role]}"])
        if cursor is not None:
            argv.extend(["-f", f"after={cursor}"])
        res = run_cmd(argv, cwd=cfg.cwd)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or f"exit {res.returncode}").strip())
        payload = json.loads(res.stdout or "{}")
        if payload.get("errors"):
            raise RuntimeError(json.dumps(payload["errors"]))
        data_root = payload.get("data") or {}
        conn = ((data_root.get("repository") or {}).get("issues")) or data_root.get("search") or {}
        cnt = conn.get("totalCount")
        if cnt is None:
            cnt = conn.get("issueCount")
        if isinstance(cnt, int):
            total_count = cnt
        nodes = [n for n in (conn.get("nodes") or []) if isinstance(n, dict) and n.get("number")]
        for n in nodes:
            items.append(_normalize_graphql_issue_node(n, repo_slug, board_info))
        page_info = conn.get("pageInfo") or {}
        if not page_info.get("hasNextPage") or not page_info.get("endCursor") or not nodes:
            break
        cursor = page_info["endCursor"]
    truncated = (total_count > len(items)) if total_count else (len(items) >= limit)
    return items, {"totalCount": total_count or len(items), "fetched": len(items), "limit": limit, "truncated": truncated}


def fetch_single_issue_raw(cfg, repo_slug, issue_num, board_info=None):
    """Fetch a single GitHub issue (with board fields, relations, and comments) for incremental refresh."""
    owner, repo_name = repo_slug.split("/", 1)
    if board_info is not None:
        for rich in (True, False):
            var_defs, node_fields = _build_issue_gql_fields(board_info, rich=rich)
            all_vars = ["$owner: String!", "$repo: String!", "$number: Int!", *var_defs]
            gql = (
                f"query({', '.join(all_vars)}) {{ "
                "repository(owner: $owner, name: $repo) { "
                f"issue(number: $number) {{ {node_fields} }} "
                "} }"
            )
            opt_fields = board_info.get("optionalFields") or {}
            sprint_field = board_info.get("sprintField")
            argv = [
                "gh", "api", "graphql",
                "-f", f"query={gql}",
                "-f", f"owner={owner}",
                "-f", f"repo={repo_name}",
                "-F", f"number={int(issue_num)}",
                "-f", f"statusField={board_info['statusField']}",
            ]
            if sprint_field:
                argv.extend(["-f", f"sprintField={sprint_field}"])
            if rich:
                for role, var_name in (
                    ("priority", "priorityField"),
                    ("startDate", "startDateField"),
                    ("targetDate", "targetDateField"),
                    ("estimate", "estimateField"),
                ):
                    if opt_fields.get(role):
                        argv.extend(["-f", f"{var_name}={opt_fields[role]}"])
            res = run_cmd(argv, cwd=cfg.cwd)
            if res.returncode == 0:
                payload = json.loads(res.stdout or "{}")
                if not payload.get("errors"):
                    node = ((payload.get("data") or {}).get("repository") or {}).get("issue")
                    if isinstance(node, dict) and node.get("number"):
                        return _normalize_graphql_issue_node(node, repo_slug, board_info)

    # CLI fallback (`gh issue view`) when board is disabled or GraphQL unavailable.
    fields_full = "number,title,state,url,body,author,milestone,labels,assignees,createdAt,updatedAt,closedAt,subIssuesSummary,comments"
    fields_basic = "number,title,state,url,body,labels,assignees,createdAt,updatedAt,closedAt,comments"
    res = run_cmd(["gh", "issue", "view", "--repo", repo_slug, str(int(issue_num)), "--json", fields_full], cwd=cfg.cwd)
    if res.returncode != 0:
        res = run_cmd(["gh", "issue", "view", "--repo", repo_slug, str(int(issue_num)), "--json", fields_basic], cwd=cfg.cwd)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout or f"exit {res.returncode}").strip())
    n = json.loads(res.stdout or "{}")
    if not isinstance(n, dict) or not n.get("number"):
        raise RuntimeError(f"issue #{issue_num} not found")
    return _normalize_cli_issue_node(n, repo_slug, str(n.get("state") or "OPEN").lower())


def _normalize_cli_issue_node(n, repo_slug, state_qualifier):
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
    ms_raw = n.get("milestone")
    milestone_obj = None
    if isinstance(ms_raw, dict) and ms_raw.get("title"):
        milestone_obj = {
            "number": ms_raw.get("number"),
            "title": ms_raw.get("title"),
            "dueOn": ms_raw.get("dueOn"),
            "state": str(ms_raw.get("state") or "OPEN").upper(),
        }
    author_obj = n.get("author")
    author_login = author_obj.get("login") if isinstance(author_obj, dict) else (str(author_obj) if author_obj else "")
    return {
        "number": int(n["number"]),
        "title": n.get("title") or "",
        "state": state,
        "url": n.get("url") or f"https://github.com/{repo_slug}/issues/{n['number']}",
        "body": n.get("body") or "",
        "author": author_login,
        "createdAt": n.get("createdAt") or "",
        "updatedAt": n.get("updatedAt") or "",
        "closedAt": n.get("closedAt"),
        "milestone": milestone_obj,
        "assignees": assignees,
        "labels": labels,
        "parent": None,
        "subIssuesSummary": n.get("subIssuesSummary") or {"total": 0, "completed": 0},
        "subIssuesList": [],
        "blockedBy": [],
        "blocking": [],
        "comments": n.get("comments") or [],
        "boardItemId": None,
        "boardStatus": "Done" if state == "CLOSED" else "Todo",
        "sprint": None,
        "iterationWindow": None,
        "projectPriority": None,
        "projectStartDate": None,
        "projectTargetDate": None,
        "projectEstimate": None,
    }


def _fetch_issues_cli(cfg, repo_slug, state_qualifier, limit):
    """Fallback issue fetch via `gh issue list` when board is disabled or GraphQL fields are unsupported."""
    json_fields_full = "number,title,state,url,body,author,milestone,labels,assignees,createdAt,updatedAt,closedAt,subIssuesSummary,comments"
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
    items = [
        _normalize_cli_issue_node(n, repo_slug, state_qualifier)
        for n in raw_list
        if isinstance(n, dict) and n.get("number")
    ]
    return items, {"totalCount": len(items), "fetched": len(items), "limit": limit, "truncated": len(items) >= limit}


def _fetch_prs(cfg, repo_slug, warnings):
    """Fetch open and recent merged PRs via `gh pr list`, including AC evidence refs from PR body."""
    prs = []
    for state, limit in (("open", 100), ("merged", 50)):
        fields_full = (
            "number,title,state,url,headRefName,isDraft,mergeable,createdAt,updatedAt,"
            "mergedAt,author,closingIssuesReferences,statusCheckRollup,body"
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
            pr_body = str(p.get("body") or "")
            ac_refs = sorted({m.group(1).upper() for m in AC_REF_RE.finditer(pr_body)})[:30]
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
                "acRefs": ac_refs,
            })
    # Deduplicate by PR number.
    seen = {}
    for p in prs:
        seen[p["number"]] = p
    return sorted(seen.values(), key=lambda x: x["number"], reverse=True)


def _extract_wayfinder_from_issues(issues):
    """Extract Wayfinder maps and decision tickets from normalized issue dicts."""
    wf_maps = []
    wf_tickets = []
    for it in issues:
        label_names = {lb["name"].lower() for lb in (it.get("labels") or [])}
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
                "outOfScope": out_of_scope[:15],
                "subIssues": {
                    "total": int(sub.get("total") or 0),
                    "completed": int(sub.get("completed") or 0),
                    "pct": _safe_pct(int(sub.get("completed") or 0), int(sub.get("total") or 0)),
                },
            })
        else:
            for wf_type in WAYFINDER_TYPES:
                if f"wayfinder:{wf_type}" in label_names:
                    parent = it.get("parent")
                    wf_tickets.append({
                        "number": it["number"],
                        "title": it["title"],
                        "state": it["state"],
                        "url": it["url"],
                        "type": wf_type,
                        "mode": "AFK" if wf_type == "research" else "HITL",
                        "claimed": bool(it.get("assignees")),
                        "assignees": it.get("assignees") or [],
                        "parentNumber": parent["number"] if isinstance(parent, dict) else None,
                    })
                    break
    return {"maps": wf_maps, "tickets": wf_tickets}


def collect_github(cfg, offline=False, project_override=None, warnings=None):
    """Collect GitHub Projects v2 board, open+closed issues, PRs, and Wayfinder maps."""
    warnings = warnings if warnings is not None else []
    empty = {
        "available": False,
        "board": None,
        "issues": [],
        "prs": [],
        "wayfinder": {"maps": [], "tickets": []},
        "limits": {},
    }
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
    limits_meta = {}
    gh_ok = False
    for state_q, lim in (("open", open_limit), ("closed", closed_limit)):
        fetched = None
        meta = None
        if board_info is not None:
            try:
                fetched, meta = _fetch_issues_graphql(cfg, repo_slug, state_q, lim, board_info, rich=True)
                gh_ok = True
            except (RuntimeError, ValueError) as err:
                try:
                    fetched, meta = _fetch_issues_graphql(cfg, repo_slug, state_q, lim, board_info, rich=False)
                    gh_ok = True
                except (RuntimeError, ValueError):
                    warnings.append(f"GraphQL {state_q} issue query failed ({str(err)[:140]}); falling back to `gh issue list`.")
        if fetched is None:
            try:
                fetched, meta = _fetch_issues_cli(cfg, repo_slug, state_q, lim)
                gh_ok = True
            except (RuntimeError, ValueError) as err:
                warnings.append(f"GitHub {state_q} issue list unavailable: {str(err)[:160]}")
                fetched = []
                meta = {"totalCount": 0, "fetched": 0, "limit": lim, "truncated": False}
        limits_meta[state_q] = meta
        if meta and meta.get("truncated"):
            total_c = meta.get("totalCount") or meta.get("fetched")
            cfg_key = "dashboard.issueLimit" if state_q == "open" else "dashboard.closedIssueLimit"
            warnings.append(
                f"GitHub {state_q} issues truncated: showing {meta['fetched']} of {total_c} "
                f"(raise {cfg_key} in .claude/qstack.json for wider history)."
            )
        raw_issues.extend(fetched)

    # Deduplicate by issue number (prefer first/open entry if duplicated).
    by_num = {}
    for item in raw_issues:
        num = item["number"]
        if num not in by_num:
            by_num[num] = item
    issues = sorted(by_num.values(), key=lambda x: x["number"], reverse=True)

    prs = _fetch_prs(cfg, repo_slug, warnings) if gh_ok else []
    wayfinder = _extract_wayfinder_from_issues(issues)

    return {
        "available": gh_ok,
        "board": board_info,
        "issues": issues,
        "prs": prs,
        "wayfinder": wayfinder,
        "limits": limits_meta,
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
    """Parse optional `<requirementDir>/index.md` delivery-state table using header-name column detection."""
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

    id_col = 0
    status_col = 3
    release_col = 4
    for line in _strip_code_fences(text):
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if not cells:
            continue
        # Separator row (`|---|---|`)
        if all(re.match(r"^:?-{2,}:?$", c) for c in cells if c):
            continue
        # Header row detection (no markdown link in first cell and contains status/state/delivery column name)
        low_cells = [c.lower() for c in cells]
        if not re.search(r"\[[^\]]+\]\([^)\s]+\)", cells[0]) and any(
            any(k in lc for k in ("status", "state", "delivery")) for lc in low_cells
        ):
            for idx_c, lc in enumerate(low_cells):
                if lc in ("id", "req", "requirement", "spec") or lc.startswith("id "):
                    id_col = idx_c
                elif any(k in lc for k in ("status", "state", "delivery")):
                    status_col = idx_c
                elif any(k in lc for k in ("release", "version", "tag")):
                    release_col = idx_c
            continue
        if len(cells) <= max(id_col, status_col):
            continue
        lm = re.search(r"\[([^\]]+)\]\(([^)\s]+)\)", cells[id_col])
        if not lm:
            continue
        req_id = lm.group(1).strip()
        rel_link = lm.group(2).strip().split("#", 1)[0]
        state_val = cells[status_col].strip()
        if not state_val or state_val.lower() in ("status", "state", "delivery"):
            continue
        release_val = cells[release_col].strip() if release_col is not None and len(cells) > release_col else ""
        if release_val in ("—", "-", "–", ""):
            release_val = None
        entry = {"computedState": state_val, "release": release_val}
        resolved = os.path.normpath(os.path.join(req_dir, rel_link))
        rel_repo = os.path.relpath(resolved, checkout_root).replace(os.sep, "/")
        by_path[rel_repo] = entry
        by_id[req_id.upper()] = entry
    return by_path, by_id


def _collect_spec_git_dates(root, req_dir_rel):
    """Collect `(first_commit_date, last_commit_date)` per requirement file in one `git log` pass."""
    dates = {}
    if not root or not req_dir_rel:
        return dates
    res = run_cmd(
        ["git", "log", "--format=COMMIT\x1f%cs", "--name-only", "--", req_dir_rel],
        cwd=root,
    )
    if res.returncode != 0:
        return dates
    cur_date = None
    for raw_ln in res.stdout.splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        if ln.startswith("COMMIT\x1f"):
            cur_date = ln.split("\x1f", 1)[1].strip()
            continue
        if cur_date:
            rel = ln.replace("\\", "/")
            if rel not in dates:
                dates[rel] = [cur_date, cur_date]  # [first, last] - log is newest-first
            else:
                dates[rel][0] = cur_date
    return {k: (v[0], v[1]) for k, v in dates.items()}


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
    spec_git_dates = _collect_spec_git_dates(root, req_dir_rel) if req_dir_rel else {}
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
        issue_nums = []
        design_info = None
        explicit_status = fm.get("status") or None
        priority = fm.get("priority") or None

        if fm.get("issue") and str(fm["issue"]).lstrip("#").isdigit():
            issue_nums.append(int(str(fm["issue"]).lstrip("#")))
        if fm.get("issues"):
            for m_fm in ISSUE_REF_RE.finditer(str(fm["issues"])):
                n_fm = int(m_fm.group(1))
                if n_fm not in issue_nums:
                    issue_nums.append(n_fm)

        for line in lines[:80]:
            stripped = line.strip()
            if not title and stripped.startswith("# "):
                title = stripped[2:].strip()
            im = re.match(r"^\*\*Issues?:\*\*\s*(.+)$", stripped, re.I)
            if im:
                for ref_m in ISSUE_REF_RE.finditer(im.group(1)):
                    n_ref = int(ref_m.group(1))
                    if n_ref not in issue_nums:
                        issue_nums.append(n_ref)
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

        # Issue-numbered requirement documents (e.g. REQ-42, REQ-3798, BUG-3911) imply issue #N when no leading zero.
        if not issue_nums:
            rm_num = REQ_ISSUE_NUM_RE.match(req_id)
            if rm_num:
                raw_digits = rm_num.group(1)
                if not raw_digits.startswith("0"):
                    issue_nums.append(int(raw_digits))
        issue_num = issue_nums[0] if issue_nums else None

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

        git_first, git_last = spec_git_dates.get(rel, (None, None))
        requirements.append({
            "id": req_id,
            "title": title,
            "path": rel,
            "area": area,
            "issue": issue_num,
            "issues": issue_nums,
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
            "acEvidenceRefs": [],
            "createdDate": git_first,
            "updatedAt": (f"{git_last}T00:00:00Z" if git_last else mtime),
            "linkedIssue": None,
            "linkedIssues": [],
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
    elif action == "edit":
        tid = str(payload.get("id") or "").strip()
        target = next((x for x in items if x["id"] == tid), None)
        if target is None:
            raise KeyError(f"todo not found: {tid}")
        if "text" in payload:
            new_text = str(payload.get("text") or "").strip()
            if not new_text:
                raise ValueError("todo text cannot be empty")
            target["text"] = new_text[:400]
        if "ref" in payload:
            target["ref"] = str(payload.get("ref") or "").strip()[:60] or None
        if "priority" in payload:
            pr = str(payload.get("priority") or "").strip().upper()[:12] or None
            target["priority"] = pr if pr in ("P0", "P1", "P2", "P3") else None
        if "category" in payload:
            cat = str(payload.get("category") or "todo").strip().lower()[:24] or "todo"
            target["category"] = cat if cat in ("todo", "verify", "followup") else "todo"
        if "done" in payload:
            target["done"] = bool(payload["done"])
        target["updatedAt"] = now
        changed_item = target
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


def toggle_markdown_checkbox_in_text(raw_text, line_no, expected_text, checked):
    """Toggle a single non-fenced `- [ ]`/`- [x]` line in markdown text with drift protection.

    Returns `(new_text, matched_line_no, matched_label)`. Raises `LookupError` when drifted.
    """
    has_crlf = "\r\n" in raw_text
    ends_nl = raw_text.endswith("\n")
    lines = raw_text.replace("\r\n", "\n").split("\n")
    if ends_nl and lines and lines[-1] == "":
        lines = lines[:-1]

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
    return new_text, target_idx, m.group(4).strip()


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

    new_text, target_idx, matched_label = toggle_markdown_checkbox_in_text(
        raw_text, line_no=line_no, expected_text=expected_text, checked=checked,
    )
    write_atomic(abs_path, new_text)
    return {
        "path": os.path.relpath(abs_path, root).replace(os.sep, "/"),
        "line": target_idx,
        "checked": bool(checked),
        "text": matched_label,
    }


def read_local_doc_preview(cfg, rel_path, max_bytes=24576):
    """Safely read a repo-confined markdown doc (spec, design, ADR, roadmap, out-of-scope, scratch)."""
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
        raise FileNotFoundError(f"document not found: {rel_clean}")
    real_target = os.path.realpath(abs_path)
    if not (real_target == real_root or real_target.startswith(real_root + os.sep)):
        raise PermissionError("document path escapes repository root")

    allowed = False
    large = (cfg.data.get("spec") or {}).get("large") or {}
    docs_cfg = cfg.data.get("docs") or {}
    allowed_dirs = [
        large.get("requirementDir"),
        large.get("designDir"),
        docs_cfg.get("adrDir"),
        ".out-of-scope",
        ".scratch",
    ]
    for d in allowed_dirs:
        if isinstance(d, str) and d.strip() and not os.path.isabs(d):
            real_d = os.path.realpath(os.path.join(root, d.strip()))
            if real_target.startswith(real_d + os.sep):
                allowed = True
                break
    rm_rel = (cfg.data.get("dashboard") or {}).get("roadmapFile")
    if not allowed and isinstance(rm_rel, str) and rm_rel.strip() and not os.path.isabs(rm_rel):
        if real_target == os.path.realpath(os.path.join(root, rm_rel.strip())):
            allowed = True
    if not allowed:
        raise PermissionError("document preview is confined to configured spec/design/ADR/roadmap/.out-of-scope/.scratch docs")

    with open(abs_path, encoding="utf-8", errors="replace") as fh:
        raw = fh.read()
    lines = raw.splitlines()
    title = next((ln[2:].strip() for ln in lines[:40] if ln.startswith("# ")), os.path.basename(abs_path))
    encoded = raw.encode("utf-8")
    truncated = len(encoded) > max_bytes
    content = encoded[:max_bytes].decode("utf-8", errors="ignore") if truncated else raw
    return {
        "path": os.path.relpath(abs_path, root).replace(os.sep, "/"),
        "title": title,
        "lines": len(lines),
        "truncated": truncated,
        "content": content,
    }


def _resolve_triage_role_map(cfg):
    """Return mapping of canonical triage roles to lowercase label sets, honoring `docs.triageLabels` if present."""
    roles = {k: set(v) for k, v in DEFAULT_TRIAGE_ROLES.items()}
    root = cfg.checkout or cfg.main_checkout or cfg.cwd
    tl_rel = (cfg.data.get("docs") or {}).get("triageLabels")
    if root and isinstance(tl_rel, str) and tl_rel.strip() and not os.path.isabs(tl_rel):
        tl_path = os.path.normpath(os.path.join(root, tl_rel.strip()))
        if os.path.isfile(tl_path) and not os.path.islink(tl_path):
            try:
                with open(tl_path, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
                for line in _strip_code_fences(text):
                    # Support markdown tables `| ready-for-agent | `agent-ready` |` or bullets `- `needs-triage`: `triage``
                    for role_key, canonical in (
                        ("needs_triage", "needs-triage"),
                        ("needs_info", "needs-info"),
                        ("ready_for_agent", "ready-for-agent"),
                        ("ready_for_human", "ready-for-human"),
                        ("wontfix", "wontfix"),
                        ("bug", "bug"),
                        ("enhancement", "enhancement"),
                    ):
                        if canonical in line.lower():
                            for bt in re.findall(r"`([^`\n]{1,40})`", line):
                                cand = bt.strip().lower()
                                if cand and " " not in cand and not cand.startswith(("gh ", "qstack")):
                                    roles[role_key].add(cand)
            except OSError:
                pass
    return roles


def collect_triage(cfg, tasks):
    """Classify open non-wayfinder GitHub issues into qstack:triage buckets and scan `.out-of-scope/`."""
    role_map = _resolve_triage_role_map(cfg)
    state_roles = ("needs_triage", "needs_info", "ready_for_agent", "ready_for_human", "wontfix")
    cat_roles = ("bug", "enhancement")

    buckets = {
        "unlabeled": [],
        "needsTriage": [],
        "needsInfoReplied": [],
        "needsInfoWaiting": [],
        "readyForAgent": [],
        "readyForHuman": [],
        "conflicts": [],
    }

    for t in tasks:
        if t.get("completed") or t.get("isWayfinder"):
            continue
        labels_low = {lb["name"].strip().lower() for lb in (t.get("labels") or []) if lb.get("name")}
        matched_states = [r for r in state_roles if labels_low & role_map[r]]
        matched_cats = [r for r in cat_roles if labels_low & role_map[r]]
        entry = {
            "number": t["number"],
            "title": t["title"],
            "url": t["url"],
            "author": t.get("author") or "",
            "createdAt": t.get("createdAt") or "",
            "updatedAt": t.get("updatedAt") or "",
            "labels": [lb["name"] for lb in (t.get("labels") or []) if lb.get("name")],
            "assignees": t.get("assignees") or [],
            "states": matched_states,
            "categories": matched_cats,
            "reporterReplied": bool(t.get("reporterReplied")),
            "isBlocked": bool(t.get("isBlocked")),
        }
        if len(matched_states) > 1:
            buckets["conflicts"].append(entry)
        if not matched_states and not matched_cats:
            buckets["unlabeled"].append(entry)
        elif "needs_triage" in matched_states:
            buckets["needsTriage"].append(entry)
        elif "needs_info" in matched_states:
            if t.get("reporterReplied"):
                buckets["needsInfoReplied"].append(entry)
            else:
                buckets["needsInfoWaiting"].append(entry)
        elif "ready_for_agent" in matched_states:
            buckets["readyForAgent"].append(entry)
        elif "ready_for_human" in matched_states:
            buckets["readyForHuman"].append(entry)

    # Sort triage attention buckets oldest-first (matching `skills/triage/SKILL.md`).
    for k in ("unlabeled", "needsTriage", "needsInfoReplied", "needsInfoWaiting", "conflicts"):
        buckets[k].sort(key=lambda x: (x.get("createdAt") or "", x["number"]))
    for k in ("readyForAgent", "readyForHuman"):
        buckets[k].sort(key=lambda x: x["number"], reverse=True)

    # Scan optional `.out-of-scope/*.md` rejected-enhancement records.
    out_of_scope = []
    root = cfg.checkout or cfg.main_checkout or cfg.cwd
    if root:
        oos_dir = os.path.join(root, ".out-of-scope")
        for full, rel in _scan_markdown_files(oos_dir, root):
            try:
                with open(full, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            except OSError:
                continue
            lines = text.splitlines()
            title = next((ln[2:].strip() for ln in lines[:30] if ln.startswith("# ")), os.path.splitext(os.path.basename(full))[0])
            issue_refs = sorted({int(m.group(1)) for m in ISSUE_REF_RE.finditer("\n".join(lines[:40]))})
            out_of_scope.append({
                "title": title,
                "path": rel,
                "issues": issue_refs[:5],
            })

    attention_count = len(buckets["unlabeled"]) + len(buckets["needsTriage"]) + len(buckets["needsInfoReplied"]) + len(buckets["conflicts"])
    return {
        "attentionCount": attention_count,
        "readyForAgentCount": len(buckets["readyForAgent"]),
        "readyForHumanCount": len(buckets["readyForHuman"]),
        "needsInfoWaitingCount": len(buckets["needsInfoWaiting"]),
        "outOfScopeCount": len(out_of_scope),
        **buckets,
        "outOfScope": out_of_scope,
    }


def collect_scratch_tickets(cfg):
    """Scan local-only `qstack:to-tickets` files under `.scratch/<feature>/issues/*.md`."""
    root = cfg.checkout or cfg.main_checkout or cfg.cwd
    if not root:
        return []
    scratch_root = os.path.join(root, ".scratch")
    if not os.path.isdir(scratch_root) or os.path.islink(scratch_root):
        return []
    features = []
    for feat in sorted(os.listdir(scratch_root)):
        issues_dir = os.path.join(scratch_root, feat, "issues")
        if not os.path.isdir(issues_dir) or os.path.islink(issues_dir):
            continue
        tickets = []
        for full, rel in _scan_markdown_files(issues_dir, root):
            try:
                with open(full, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            except OSError:
                continue
            lines = text.splitlines()
            title = next((ln[2:].strip() for ln in lines[:20] if ln.startswith("# ")), os.path.splitext(os.path.basename(full))[0])
            status = "ready"
            blocked_by = ""
            for ln in lines[:30]:
                sm = re.match(r"^\*\*Status:\*\*\s*(.+)$", ln.strip(), re.I)
                if sm:
                    status = sm.group(1).strip()
                bm = re.match(r"^\*\*Blocked by:\*\*\s*(.+)$", ln.strip(), re.I)
                if bm:
                    blocked_by = bm.group(1).strip()
            ac = parse_markdown_checkboxes(text)
            done = status.lower() in DONE_STATUS_NAMES or (ac["total"] > 0 and ac["completed"] == ac["total"])
            tickets.append({
                "title": title,
                "path": rel,
                "status": status,
                "blockedBy": blocked_by,
                "done": done,
                "acceptanceCriteria": ac,
            })
        if tickets:
            done_n = sum(1 for x in tickets if x["done"])
            features.append({
                "feature": feat,
                "total": len(tickets),
                "completed": done_n,
                "pct": _safe_pct(done_n, len(tickets)),
                "tickets": tickets,
            })
    return features


def collect_drift_checks(cfg, tasks, specs_data, roadmap_data, prs, gh_available):
    """Detect consistency drift across Local Specs, GitHub Issues, Projects v2 Board, PRs, and Roadmap."""
    items = []
    board_enabled = bool((cfg.data.get("board") or {}).get("enabled"))
    stale_days = int((cfg.data.get("dashboard") or {}).get("staleInProgressDays") or 7)
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    task_by_num = {t["number"]: t for t in tasks}

    def add(severity, category, title, detail, *, ref=None, issue_num=None, spec_path=None, cli_hint=None):
        items.append({
            "severity": severity,
            "category": category,
            "title": title,
            "detail": detail,
            "ref": ref,
            "issueNumber": issue_num,
            "specPath": spec_path,
            "cliHint": cli_hint,
        })

    # 1. Spec <-> Issue consistency & spec hygiene.
    for req in (specs_data.get("requirements") or []):
        if req.get("status") == "archived":
            continue
        li = req.get("linkedIssue")
        ac = req.get("acceptanceCriteria") or {}
        pending_spec_ac = max(0, (ac.get("total") or 0) - (ac.get("completed") or 0))
        if li:
            inum = li["number"]
            task_closed = (li.get("state") == "CLOSED")
            if task_closed and pending_spec_ac > 0:
                add(
                    "high", "spec_issue_mismatch",
                    f"{req['id']} has {pending_spec_ac} unchecked AC(s) while Issue #{inum} is CLOSED",
                    f"Spec `{req['path']}` still has unchecked ACs after #{inum} closed. Reconcile spec checkboxes.",
                    ref=req["id"], issue_num=inum, spec_path=req["path"],
                )
            elif (not task_closed) and req.get("status") == "completed" and not req.get("verifyPending"):
                add(
                    "medium", "spec_issue_mismatch",
                    f"{req['id']} is marked Completed while Issue #{inum} is still OPEN",
                    f"Close #{inum} or mark it verify-later if post-release verification remains.",
                    ref=f"#{inum}", issue_num=inum, spec_path=req["path"],
                )
        elif gh_available and req.get("status") in ("in_progress", "planned", "verify_pending"):
            add(
                "low", "spec_hygiene",
                f"{req['id']} has no linked GitHub Issue",
                f"Add `**Issue:** #<N>` to `{req['path']}` so progress tracks with GitHub.",
                ref=req["id"], spec_path=req["path"],
            )

        if req.get("overMaxLines"):
            add(
                "medium", "spec_hygiene",
                f"{req['id']} exceeds maxRequirementLines ({req['lines']}/{req['maxLines']})",
                f"`{req['path']}` is over the configured requirement length budget; consider splitting.",
                ref=req["id"], spec_path=req["path"],
            )
        des = req.get("design")
        if des and not des.get("exists"):
            add(
                "high", "spec_hygiene",
                f"{req['id']} references missing design doc",
                f"Broken design link `{des.get('path')}` in `{req['path']}`.",
                ref=req["id"], spec_path=req["path"],
            )
        elif req.get("designOverMaxLines"):
            add(
                "low", "spec_hygiene",
                f"Design doc for {req['id']} exceeds maxDesignLines",
                f"`{des.get('path')}` has {des.get('lines')} lines (max {specs_data.get('maxDesignLines')}).",
                ref=req["id"], spec_path=req["path"],
            )

    # 2. Issue <-> Board / PR / Staleness drift.
    for t in tasks:
        if t.get("completed") or t.get("isWayfinder"):
            continue
        num = t["number"]
        linked_prs = t.get("linkedPrs") or []
        has_open_pr = any(p["state"] == "OPEN" for p in linked_prs)
        has_merged_pr = any(p["state"] == "MERGED" for p in linked_prs)

        if board_enabled and gh_available and t.get("boardStatus") == "Not on the board":
            add(
                "medium", "off_board_open_issue",
                f"Issue #{num} is not on the GitHub Project board",
                f"Open issue `{t['title']}` is missing from the configured board.",
                ref=f"#{num}", issue_num=num, cli_hint=f"qstack board-sync --issue {num}",
            )

        if has_merged_pr and not has_open_pr and not t.get("hasVerifyLabel") and t.get("pendingAcCount", 0) == 0:
            add(
                "high", "pr_merged_issue_open",
                f"Issue #{num} has a merged PR and 0 pending ACs but is still OPEN",
                "PR may have used `Refs` instead of `Closes` — verify and close or label `verify-later`.",
                ref=f"#{num}", issue_num=num,
            )

        for p in linked_prs:
            if p["state"] == "OPEN" and str(p.get("mergeable") or "").upper() == "CONFLICTING":
                add(
                    "high", "pr_merge_conflict",
                    f"PR #{p['number']} (for #{num}) has merge conflicts",
                    f"Branch `{p.get('headRefName')}` conflicts with default branch.",
                    ref=f"#{num}", issue_num=num,
                )

        if t.get("bucket") == "in_progress" and not has_open_pr:
            ref_ts = (t.get("latestStatusNote") or {}).get("updatedAt") or t.get("updatedAt")
            ref_dt = parse_iso_utc(ref_ts)
            if ref_dt is not None:
                age_days = (now_utc - ref_dt).days
                if age_days >= stale_days:
                    add(
                        "medium", "stale_in_progress",
                        f"Issue #{num} has been In Progress for {age_days}d with no open PR",
                        "Post a `qstack task note` update or move back to Todo if paused.",
                        ref=f"#{num}", issue_num=num, cli_hint=f"qstack task status --issue {num}",
                    )

    # 3. Roadmap <-> Issue drift.
    for ph in (roadmap_data.get("phases") or []):
        for it in (ph.get("items") or []):
            inum = it.get("issue")
            if not inum or inum not in task_by_num:
                continue
            linked = task_by_num[inum]
            if linked.get("completed") and not it.get("done"):
                add(
                    "medium", "roadmap_issue_drift",
                    f"Roadmap item for #{inum} is unchecked while Issue #{inum} is Done",
                    f"Phase '{ph['name']}': `{it['title']}` can be checked off in `{roadmap_data.get('file')}`.",
                    ref=f"#{inum}", issue_num=inum,
                )
            elif (not linked.get("completed")) and it.get("done"):
                add(
                    "low", "roadmap_issue_drift",
                    f"Roadmap item for #{inum} is checked while Issue #{inum} is still OPEN",
                    f"Phase '{ph['name']}': verify whether #{inum} should be closed.",
                    ref=f"#{inum}", issue_num=inum,
                )

    sev_rank = {"high": 0, "medium": 1, "low": 2}
    items.sort(key=lambda x: (sev_rank.get(x["severity"], 9), x["category"], x.get("issueNumber") or 0))
    return {
        "total": len(items),
        "high": sum(1 for x in items if x["severity"] == "high"),
        "medium": sum(1 for x in items if x["severity"] == "medium"),
        "low": sum(1 for x in items if x["severity"] == "low"),
        "items": items[:100],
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


def _dedupe_parent_tasks(task_list):
    """Avoid double-counting container parent issues when their child sub-issues are also present in `task_list`."""
    present_nums = {t["number"] for t in task_list if t.get("number")}
    parent_nums_with_children_present = set()
    for t in task_list:
        par = t.get("parent")
        if isinstance(par, dict) and par.get("number") in present_nums:
            parent_nums_with_children_present.add(par["number"])
    if not parent_nums_with_children_present:
        return list(task_list)
    return [t for t in task_list if t["number"] not in parent_nums_with_children_present]


def _build_burndown(tasks, sprint_name_val, win_start, win_end, today):
    """Build daily burndown & burnup points across the sprint/project window (deduplicating container parents)."""
    delivery_tasks = [t for t in tasks if not t.get("isWayfinder")]
    sprint_scoped = [t for t in delivery_tasks if sprint_name_val and t.get("sprint") == sprint_name_val]
    scope_tasks = _dedupe_parent_tasks(sprint_scoped if sprint_scoped else list(delivery_tasks))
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


def _resolve_task_gantt_dates(t, win_start, win_end, today):
    """Resolve Gantt `(start_d, end_d, date_source)` preferring real Projects v2 / Iteration / Milestone dates."""
    proj_start = _parse_iso_date(t.get("projectStartDate"))
    proj_target = _parse_iso_date(t.get("projectTargetDate"))
    iter_win = t.get("iterationWindow") or {}
    iter_start = _parse_iso_date(iter_win.get("startDate"))
    iter_dur = iter_win.get("duration")
    iter_end = (iter_start + datetime.timedelta(days=max(1, int(iter_dur) - 1))) if (iter_start and isinstance(iter_dur, int) and iter_dur > 0) else None
    ms = t.get("milestone") or {}
    ms_due = _parse_iso_date(ms.get("dueOn"))
    created_d = _parse_iso_date(t.get("createdAt")) or win_start

    date_source = "estimated"
    if proj_start or proj_target:
        start_d = proj_start or created_d
        end_d = proj_target or (_parse_iso_date(t.get("closedAt")) if t["completed"] else max(win_end, start_d + datetime.timedelta(days=3)))
        date_source = "project-field"
    elif iter_start and iter_end:
        start_d = iter_start
        end_d = (_parse_iso_date(t.get("closedAt")) or iter_end) if t["completed"] else iter_end
        date_source = "iteration"
    elif ms_due:
        start_d = created_d
        end_d = (_parse_iso_date(t.get("closedAt")) or ms_due) if t["completed"] else ms_due
        date_source = "milestone"
    else:
        start_d = created_d
        if t["completed"]:
            end_d = _parse_iso_date(t.get("closedAt")) or _parse_iso_date(t.get("updatedAt")) or today
        else:
            pr_dates = [_parse_iso_date(p.get("updatedAt")) for p in (t.get("linkedPrs") or []) if p.get("updatedAt")]
            end_d = max([d for d in [win_end, today + datetime.timedelta(days=3), *pr_dates] if d is not None])
    if end_d <= start_d:
        end_d = start_d + datetime.timedelta(days=1)
    return start_d, end_d, date_source


def _build_gantt(tasks, specs_data, roadmap_data, win_start, win_end, today):
    """Build interactive Gantt timeline entries from tasks, specs, and roadmap phases."""
    raw_entries = []

    for t in tasks[:32]:
        start_d, end_d, date_source = _resolve_task_gantt_dates(t, win_start, win_end, today)
        raw_entries.append({
            "kind": "task",
            "id": f"#{t['number']}",
            "issueNumber": t["number"],
            "title": t["title"],
            "group": (t.get("milestone") or {}).get("title") or t.get("sprint") or t["boardStatus"],
            "status": t["boardStatus"],
            "bucket": t["bucket"],
            "startDate": start_d,
            "endDate": end_d,
            "dateSource": date_source,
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
        created_spec = _parse_iso_date(req.get("createdDate"))
        start_d = created_spec or min(upd - datetime.timedelta(days=4), today - datetime.timedelta(days=2))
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
            "dateSource": "git-history" if created_spec else "estimated",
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
                "dateSource": "milestone" if due_dates else "estimated",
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
            "dateSource": e.get("dateSource") or "estimated",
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

    # Workload by assignee (deduplicate container parents & exclude wayfinder decision maps).
    workload_map = {}
    for t in _dedupe_parent_tasks([x for x in tasks if not x.get("isWayfinder")]):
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


def patch_cached_gh_issue(cached_gh_data, updated_raw_issue):
    """Return a shallow-copied `gh_data` dict with `updated_raw_issue` inserted/replaced and wayfinder rebuilt."""
    if not isinstance(cached_gh_data, dict):
        return cached_gh_data
    num = updated_raw_issue["number"]
    prev_issues = list(cached_gh_data.get("issues") or [])
    new_issues = [it for it in prev_issues if it.get("number") != num]
    new_issues.append(updated_raw_issue)
    new_issues.sort(key=lambda x: x["number"], reverse=True)
    patched = dict(cached_gh_data)
    patched["available"] = True
    patched["issues"] = new_issues
    patched["wayfinder"] = _extract_wayfinder_from_issues(new_issues)
    return patched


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

    # When Projects v2 uses native Iterations, match today's active iteration if `board.sprint.format` isn't set.
    if not current_sprint and isinstance(gh_data.get("board"), dict):
        today_d = datetime.date.today()
        for it in (gh_data["board"].get("sprintIterations") or []):
            sd = _parse_iso_date(it.get("startDate"))
            dur = it.get("duration")
            if sd and isinstance(dur, int) and dur > 0:
                if sd <= today_d <= sd + datetime.timedelta(days=dur - 1):
                    current_sprint = it.get("title")
                    break

    specs_data = collect_specs(cfg)
    roadmap_data = collect_roadmap(cfg, warnings=warnings)
    todos_data = collect_local_todos(cfg)
    scratch_tickets = collect_scratch_tickets(cfg)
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
        scratch_tickets=scratch_tickets,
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
    scratch_tickets=None,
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
    scratch_tickets = scratch_tickets or []

    # Index local artifacts for cross-linking (1-to-N Spec <-> Issues).
    wt_by_issue = {}
    for wt in worktrees:
        inum = wt.get("issueNumber")
        if inum and inum not in wt_by_issue:
            wt_by_issue[inum] = wt
    req_by_issue = {}
    req_by_id = {}
    req_by_path = {}
    for req in specs_data["requirements"]:
        req_by_id[str(req["id"]).upper()] = req
        req_by_path[req["path"]] = req
        for inum in (req.get("issues") or ([req["issue"]] if req.get("issue") else [])):
            if inum and inum not in req_by_issue:
                req_by_issue[inum] = req

    raw_issues = gh_data.get("issues") or []
    raw_by_num = {r["number"]: r for r in raw_issues if r.get("number")}
    evidence_recent = (evidence_data or {}).get("recent") or []

    in_progress_name = str(board_cfg.get("inProgress") or "In Progress")
    prs = gh_data.get("prs") or []
    tasks = []
    for raw in raw_issues:
        num = raw["number"]
        body_text = raw.get("body") or ""
        sub_raw = raw.get("subIssuesSummary") or {}
        sub_total = int(sub_raw.get("total") or 0)
        sub_completed = int(sub_raw.get("completed") or 0)
        ac = parse_issue_acceptance_criteria(body_text)
        latest_note, milestones, reporter_replied = _extract_task_comments(
            raw.get("comments") or [], issue_author=raw.get("author"),
        )

        matched_prs = [
            {
                "number": p["number"],
                "title": p["title"],
                "state": p["state"],
                "url": p["url"],
                "headRefName": p["headRefName"],
                "isDraft": p["isDraft"],
                "mergeable": p.get("mergeable") or "",
                "updatedAt": p.get("updatedAt") or "",
                "mergedAt": p.get("mergedAt"),
                "checks": p["checks"],
                "acRefs": p.get("acRefs") or [],
            }
            for p in prs
            if _pr_matches_issue(p, num, cfg)
        ]

        wf = work_folders.get(num)
        wt = wt_by_issue.get(num)
        req_doc = req_by_issue.get(num)
        if req_doc is None:
            req_doc = req_by_id.get(f"REQ-{num}") or req_by_id.get(f"BUG-{num}")
            if req_doc is not None:
                if req_doc.get("issue") is None:
                    req_doc["issue"] = num
                if num not in (req_doc.get("issues") or []):
                    req_doc.setdefault("issues", []).append(num)

        # If linked requirement doc has checkboxes and issue body has none, surface spec ACs too,
        # and mark `acInheritedFromSpec` so AC Queue never duplicates them.
        ac_inherited = False
        if ac["total"] == 0 and req_doc and req_doc["acceptanceCriteria"]["total"] > 0:
            ac = req_doc["acceptanceCriteria"]
            ac_inherited = True

        label_names = [lb["name"] for lb in (raw.get("labels") or []) if lb.get("name")]
        label_lows = {lb.lower() for lb in label_names}
        is_wayfinder = ("wayfinder:map" in label_lows) or any(f"wayfinder:{wt_t}" in label_lows for wt_t in WAYFINDER_TYPES)
        has_verify_label = any(VERIFY_PENDING_LABEL_RE.search(lb) for lb in label_names)
        needs_human = any(NEEDS_HUMAN_LABEL_RE.search(lb) for lb in label_names)

        # Scan BOTH issue title and body for REQ-IDs and direct spec file path links.
        spec_refs_set = {m.group(1).upper() for m in REQ_ID_RE.finditer(raw.get("title") or "")}
        spec_refs_set.update(m.group(1).upper() for m in REQ_ID_RE.finditer(body_text))
        for sp_path, sp_obj in req_by_path.items():
            if sp_path in body_text:
                spec_refs_set.add(str(sp_obj["id"]).upper())
        title_spec_refs = sorted(spec_refs_set)

        # Resolve native + body-fallback blocking edges.
        blocked_by = list(raw.get("blockedBy") or [])
        blocked_nums = {b["number"] for b in blocked_by}
        for bnum in _parse_blocked_by_refs(body_text):
            if bnum != num and bnum not in blocked_nums:
                braw = raw_by_num.get(bnum)
                blocked_by.append({
                    "number": bnum,
                    "title": (braw.get("title") if braw else f"Issue #{bnum}"),
                    "state": (braw.get("state") if braw else "OPEN"),
                })
                blocked_nums.add(bnum)
        # Refresh blocker states from fetched issue map when available.
        for b in blocked_by:
            braw = raw_by_num.get(b["number"])
            if braw:
                b["state"] = braw["state"]
                b["title"] = braw["title"]
        open_blockers = [b for b in blocked_by if str(b.get("state") or "OPEN").upper() != "CLOSED"]

        # Priority from Projects v2 field or P0..P4 label.
        priority = raw.get("projectPriority")
        if not priority:
            for lb in label_names:
                pm = re.match(r"^(P[0-4])$", lb.strip(), re.I)
                if pm:
                    priority = pm.group(1).upper()
                    break

        # AC -> PR / Evidence traceability refs and verification backing status.
        ac_ev_refs = set()
        for p in matched_prs:
            ac_ev_refs.update(p.get("acRefs") or [])
        num_token = f"#{num}"
        req_id_token = req_doc["id"].upper() if req_doc else None
        has_clean_verify = False
        for rec in evidence_recent:
            summ = str(rec.get("summary") or "")
            matches_task = (
                rec.get("issue") == num
                or num_token in summ
                or (req_id_token and req_id_token in summ.upper())
            )
            if matches_task:
                if rec.get("source") == "verify" and rec.get("status") == "pass" and rec.get("dirty") is not True:
                    has_clean_verify = True
                ac_ev_refs.add(f"evidence:{rec.get('kind', 'check')}@{str(rec.get('sha') or '')[:8]}")
                for m_ac in AC_REF_RE.finditer(summ):
                    ac_ev_refs.add(m_ac.group(1).upper())
        has_green_pr = any((p.get("checks") or {}).get("state") == "pass" for p in matched_prs)
        ac_ev_backed = has_clean_verify or has_green_pr or bool(ac_ev_refs)
        if ac["total"] == 0:
            ac_verif_status = "none"
        elif ac["completed"] == 0:
            ac_verif_status = "pending"
        elif ac_ev_backed:
            ac_verif_status = "evidenced"
        else:
            ac_verif_status = "declared"
        ac_verification = {
            "status": ac_verif_status,
            "hasCleanVerify": has_clean_verify,
            "hasGreenPr": has_green_pr,
            "evidenceRefCount": len(ac_ev_refs),
        }

        sub_list = list(raw.get("subIssuesList") or [])
        if sub_total == 0 and sub_list:
            sub_total = len(sub_list)
            sub_completed = sum(1 for s_it in sub_list if str(s_it.get("state") or "").upper() == "CLOSED")

        task_item = {
            "number": num,
            "title": raw["title"],
            "state": raw["state"],
            "url": raw["url"],
            "author": raw.get("author") or "",
            "boardStatus": raw["boardStatus"],
            "sprint": raw["sprint"],
            "iterationWindow": raw.get("iterationWindow"),
            "milestone": raw.get("milestone"),
            "priority": priority,
            "projectStartDate": raw.get("projectStartDate"),
            "projectTargetDate": raw.get("projectTargetDate"),
            "projectEstimate": raw.get("projectEstimate"),
            "assignees": raw["assignees"],
            "labels": raw["labels"],
            "createdAt": raw["createdAt"],
            "updatedAt": raw["updatedAt"],
            "closedAt": raw["closedAt"],
            "parent": raw.get("parent"),
            "subIssues": {
                "total": sub_total,
                "completed": sub_completed,
                "pct": _safe_pct(sub_completed, sub_total),
            },
            "subIssuesList": sub_list,
            "blockedBy": blocked_by,
            "blocking": list(raw.get("blocking") or []),
            "openBlockers": open_blockers,
            "acceptanceCriteria": ac,
            "acInheritedFromSpec": ac_inherited,
            "pendingAcCount": max(0, ac["total"] - ac["completed"]),
            "acEvidenceRefs": sorted(ac_ev_refs)[:20],
            "acVerification": ac_verification,
            "bodySummary": extract_issue_body_sections(body_text),
            "latestStatusNote": latest_note,
            "milestones": milestones,
            "reporterReplied": reporter_replied,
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
            "tier": "large" if req_doc else ("medium" if (ac["total"] > 0 or ac.get("headingsCount", 0) > 0) else "small"),
            "isWayfinder": is_wayfinder,
            "hasVerifyLabel": has_verify_label,
        }
        pct, source = _compute_task_progress(task_item, in_progress_name)
        bucket = _classify_task_bucket(task_item, in_progress_name)
        completed = (bucket == "completed")
        has_open_pr = any(p["state"] == "OPEN" for p in matched_prs)
        has_merged_pr = any(p["state"] == "MERGED" for p in matched_prs)
        verify_pending = (not completed) and (has_verify_label or (has_merged_pr and not has_open_pr))
        is_blocked = (not completed) and (bool(open_blockers) or ("blocked" in label_lows))
        is_frontier = (not completed) and (not is_blocked) and (not raw["assignees"]) and (not is_wayfinder) and (bucket == "todo")

        task_item["progressPct"] = pct
        task_item["progressSource"] = source
        task_item["progressVerification"] = "closed" if source == "closed" else ac_verif_status
        task_item["bucket"] = bucket
        task_item["completed"] = completed
        task_item["verifyPending"] = verify_pending
        task_item["needsHuman"] = (not completed) and needs_human
        task_item["isBlocked"] = is_blocked
        task_item["isFrontier"] = is_frontier
        tasks.append(task_item)

        # Back-link issue info onto the matching requirement doc (1-to-N `linkedIssues` + primary `linkedIssue`).
        if req_doc is not None:
            link_obj = {
                "number": num,
                "title": task_item["title"],
                "state": task_item["state"],
                "boardStatus": task_item["boardStatus"],
                "url": task_item["url"],
                "progressPct": pct,
                "prCount": len(matched_prs),
                "verifyPending": verify_pending,
                "acTotal": ac["total"],
                "acCompleted": ac["completed"],
            }
            req_doc.setdefault("linkedIssues", []).append(link_obj)
            if req_doc["linkedIssue"] is None or req_doc.get("issue") == num:
                req_doc["linkedIssue"] = link_obj
            if ac_ev_refs:
                existing_ev = set(req_doc.get("acEvidenceRefs") or [])
                existing_ev.update(ac_ev_refs)
                req_doc["acEvidenceRefs"] = sorted(existing_ev)[:25]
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

    # Re-populate reverse `parent` -> `subIssuesList` links from fetched child issues when GraphQL omitted `subIssues`.
    task_by_num = {t["number"]: t for t in tasks}
    for req_item in specs_data.get("requirements") or []:
        r_ac = req_item.get("acceptanceCriteria") or {"total": 0, "completed": 0}
        r_id_up = str(req_item.get("id") or "").upper()
        r_ev_refs = list(req_item.get("acEvidenceRefs") or [])
        linked_nums = [lk.get("number") for lk in (req_item.get("linkedIssues") or []) if lk.get("number")]
        r_has_verify = any(
            (task_by_num.get(n, {}).get("acVerification") or {}).get("hasCleanVerify")
            for n in linked_nums
        ) or any(
            rec.get("source") == "verify"
            and rec.get("status") == "pass"
            and rec.get("dirty") is not True
            and r_id_up
            and r_id_up in str(rec.get("summary") or "").upper()
            for rec in evidence_recent
        )
        r_has_green_pr = any(
            (task_by_num.get(n, {}).get("acVerification") or {}).get("hasGreenPr")
            for n in linked_nums
        )
        r_backed = r_has_verify or r_has_green_pr or bool(r_ev_refs)
        if r_ac.get("total", 0) == 0:
            r_status = "none"
        elif r_ac.get("completed", 0) == 0:
            r_status = "pending"
        elif r_backed:
            r_status = "evidenced"
        else:
            r_status = "declared"
        req_item["acVerification"] = {
            "status": r_status,
            "hasCleanVerify": r_has_verify,
            "hasGreenPr": r_has_green_pr,
            "evidenceRefCount": len(r_ev_refs),
        }
    for t in tasks:
        par = t.get("parent")
        if isinstance(par, dict) and par.get("number") in task_by_num:
            pt = task_by_num[par["number"]]
            existing_sub_nums = {s["number"] for s in pt["subIssuesList"]}
            if t["number"] not in existing_sub_nums:
                pt["subIssuesList"].append({"number": t["number"], "title": t["title"], "state": t["state"]})

    # Enrich wayfinder tickets with blocker/frontier state.
    wf_data = gh_data.get("wayfinder") or {"maps": [], "tickets": []}
    for wft in wf_data.get("tickets") or []:
        t_match = task_by_num.get(wft["number"])
        if t_match:
            wft["isBlocked"] = bool(t_match.get("isBlocked"))
            wft["openBlockers"] = t_match.get("openBlockers") or []
            wft["isFrontier"] = (wft["state"] == "OPEN") and (not wft["claimed"]) and (not wft["isBlocked"])

    # Triage intake queue & consistency drift checks.
    triage_data = collect_triage(cfg, tasks)
    drift_data = collect_drift_checks(cfg, tasks, specs_data, roadmap_data, prs, gh_data.get("available"))

    # Build status ordering & counts.
    configured_order = list(board_cfg.get("statusOrder") or ["In Progress", "Todo", "Done"])
    seen_statuses = list(configured_order)
    if gh_data.get("board"):
        for opt in gh_data["board"].get("statusOptions") or []:
            if opt not in seen_statuses:
                seen_statuses.append(opt)
    for t in tasks:
        if t["boardStatus"] not in seen_statuses:
            seen_statuses.append(t["boardStatus"])

    status_counts = Counter(t["boardStatus"] for t in tasks)
    sprints_seen = sorted({t["sprint"] for t in tasks if t.get("sprint")})
    if gh_data.get("board"):
        for s_opt in gh_data["board"].get("sprintOptions") or []:
            if s_opt and s_opt not in sprints_seen:
                sprints_seen.append(s_opt)
    if current_sprint and current_sprint not in sprints_seen:
        sprints_seen.insert(0, current_sprint)
    assignees_seen = sorted({a for t in tasks for a in (t.get("assignees") or [])})
    labels_seen = sorted({lb["name"] for t in tasks for lb in (t.get("labels") or [])})
    milestones_seen = sorted({(t.get("milestone") or {}).get("title") for t in tasks if (t.get("milestone") or {}).get("title")})

    # Summary roll-ups.
    t_total = len(tasks)
    t_completed = sum(1 for t in tasks if t["bucket"] == "completed")
    t_in_progress = sum(1 for t in tasks if t["bucket"] == "in_progress")
    t_todo = sum(1 for t in tasks if t["bucket"] == "todo")
    t_verify_pending = sum(1 for t in tasks if t.get("verifyPending"))
    t_with_unchecked_ac = sum(1 for t in tasks if (not t["completed"]) and t.get("pendingAcCount", 0) > 0)
    t_needs_human = sum(1 for t in tasks if t.get("needsHuman"))
    t_blocked = sum(1 for t in tasks if t.get("isBlocked"))
    t_frontier = sum(1 for t in tasks if t.get("isFrontier"))
    t_wayfinder = sum(1 for t in tasks if t.get("isWayfinder"))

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
    unlinked_open_tasks = [t for t in tasks if (not t["completed"]) and not t.get("reqDoc") and not t.get("isWayfinder")]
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
    pr_conflicts = sum(1 for p in pr_open if str(p.get("mergeable") or "").upper() == "CONFLICTING")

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
            "board": gh_data.get("board"),
            "currentSprint": current_sprint,
            "statusOrder": seen_statuses,
            "inProgressStatus": in_progress_name,
            "offline": bool(offline),
            "githubAvailable": bool(gh_data.get("available")),
            "githubLimits": gh_data.get("limits") or {},
            "allowGitHubWrites": bool(dash_cfg.get("allowGitHubWrites", False)),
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
                "blocked": t_blocked,
                "frontier": t_frontier,
                "wayfinderCount": t_wayfinder,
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
            "triage": {
                "attention": triage_data["attentionCount"],
                "readyForAgent": triage_data["readyForAgentCount"],
                "readyForHuman": triage_data["readyForHumanCount"],
                "outOfScope": triage_data["outOfScopeCount"],
            },
            "drift": {
                "total": drift_data["total"],
                "high": drift_data["high"],
                "medium": drift_data["medium"],
                "low": drift_data["low"],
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
                "conflicts": pr_conflicts,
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
            "milestones": milestones_seen,
            "areas": sorted({r.get("area") or "general" for r in req_list if r.get("status") != "archived"}),
        },
        "tasks": tasks,
        "prs": prs,
        "specs": specs_data,
        "roadmap": roadmap_data,
        "todos": todos_data,
        "scratchTickets": scratch_tickets,
        "triage": triage_data,
        "drift": drift_data,
        "wayfinder": wf_data,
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
