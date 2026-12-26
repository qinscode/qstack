"""Core read-only project state collection, parsing, triage, and drift detection (`lib/project.py`).

Shared deterministic foundation consumed by both `qstack pm` (core CLI) and the optional
`qstack-dashboard` companion plugin. Standard library only (Python 3.12+ isolated-mode safe).
Performs zero remote or repository writes and degrades cleanly offline or without GitHub.
"""

from collections import Counter
import datetime
import json
import os
import re

from lib.adapters import parse_frontmatter
from lib.autopilot import _list_runs, resolve_autopilot_dir
from lib.board import (
    fetch_board_fields,
    resolve_board,
    resolve_repo_slug,
    sprint_name,
)
from lib.common import git, on_path, read_json, run_cmd, utc_now_iso
from lib.config import load_trusted_team_config
from lib.events import parse_iso_utc
from lib.evidence import check_evidence, read_evidence_records
from lib.merge import held_paths
from lib.task import (
    extract_acceptance_criteria,
    extract_issue_number_from_branch,
    list_files_recursive,
    _pr_matches_issue,
)
from lib.trail import audit_trail, read_trail_rows
from lib.worktree import is_desktop_worktree, parse_worktree_list_porcelain, scan_worktrees

CHECKBOX_RE = re.compile(r"^(\s*(?:[-*+]|\d+\.)\s+\[)([ xX])(\]\s+)(.*)$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
REQ_ID_RE = re.compile(r"\b((?:REQ|BUG|SPEC|RFC|EPIC)-\d+[A-Za-z0-9_-]*)\b")
REQ_ISSUE_NUM_RE = re.compile(r"^(?:REQ|BUG)-(\d+)$", re.I)
AC_HEADING_RE = re.compile(
    r"^#{3,4}\s+((?:(?:REQ|BUG|SPEC)-\d+\s+)?AC-\d+[A-Za-z0-9_-]*)(?:\s*[—–:\-]\s*(.*))?$",
    re.I,
)
AC_ITEM_LINE_RE = re.compile(
    r"^\s*(?:[-*+]|\d+[.)])\s+(?:\*\*)?((?:(?:REQ|BUG|SPEC)-\d+\s+)?AC-\d+[A-Za-z0-9_-]*)(?:\*\*)?(?:\s*[—–:\-]\s*(.*))?$",
    re.I,
)
AC_TABLE_ROW_RE = re.compile(
    r"^\|\s*(?:\*\*)?((?:(?:REQ|BUG|SPEC)-\d+\s+)?AC-\d+[A-Za-z0-9_-]*)(?:\*\*)?\s*\|\s*(.*?)\s*\|",
    re.I,
)
AC_REF_RE = re.compile(r"\b((?:(?:REQ|BUG|SPEC)-\d+\s+|#\d+\s+)?AC-\d+[A-Za-z0-9_-]*)\b", re.I)
ISSUE_REF_RE = re.compile(r"#(\d+)\b")
LINK_TARGET_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)|`([^`\s]+\.md)`")
DONE_STATUS_NAMES = {"done", "completed", "closed", "shipped", "released", "merged"}
IN_PROGRESS_STATUS_NAMES = {"in progress", "in review", "review", "active", "doing", "wip", "verifying"}
ARCHIVED_STATUS_KEYWORDS = (
    "legacy",
    "abandoned",
    "superseded",
    "deprecated",
    "withdrawn",
    "obsolete",
    "not planned",
)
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


def resolve_pm_setting(cfg, key, default):
    """Resolve a shared PM/dashboard setting, honoring explicit `pm.<key>` over `dashboard.<key>`."""
    pm_cfg = cfg.data.get("pm") or {}
    dash_cfg = cfg.data.get("dashboard") or {}
    raw_team = getattr(cfg, "team_layer", None)
    if isinstance(raw_team, dict):
        raw_pm = raw_team.get("pm")
        if isinstance(raw_pm, dict) and key in raw_pm and raw_pm[key] is not None:
            return pm_cfg.get(key)
        raw_dash = raw_team.get("dashboard")
        if isinstance(raw_dash, dict) and key in raw_dash and raw_dash[key] is not None:
            return dash_cfg.get(key)
    pm_val = pm_cfg.get(key)
    dash_val = dash_cfg.get(key)
    if pm_val is not None and pm_val != default:
        return pm_val
    if dash_val is not None and dash_val != default:
        return dash_val
    if pm_val is not None:
        return pm_val
    if dash_val is not None:
        return dash_val
    return default


def text_mentions_issue(text, issue_num):
    """Return True when `text` references `#<issue_num>` as an exact issue number (never `#4` in `#42`)."""
    if not issue_num:
        return False
    return bool(re.search(rf"(?<!\w)#{int(issue_num)}(?!\d)", str(text or "")))


def text_mentions_id(text, token):
    """Return True when `text` references an identifier like `REQ-1` or `AC-1` with exact token boundaries."""
    if not token:
        return False
    return bool(re.search(rf"(?<![A-Z0-9_-]){re.escape(str(token))}(?![A-Z0-9_-])", str(text or ""), re.I))


def evidence_matches_issue(rec, issue_num=None, req_id=None):
    """Return True when an evidence record belongs to `issue_num` or `req_id` without substring collisions."""
    if not isinstance(rec, dict):
        return False
    if issue_num is not None and rec.get("issue") == int(issue_num):
        return True
    summ = str(rec.get("summary") or "")
    if issue_num is not None and text_mentions_issue(summ, issue_num):
        return True
    if req_id and text_mentions_id(summ, req_id):
        return True
    return False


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
    (per `qstack:write-spec`), and Markdown table `| AC-nn | ... |` rows when criteria are written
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


PM_CLAIM_COMMENT_RE = re.compile(r"<!--\s*pm:claim\s+(\{.*?\})\s*-->", re.S)
PM_HEARTBEAT_COMMENT_RE = re.compile(r"<!--\s*pm:heartbeat\s+(\{.*?\})\s*-->", re.S)
PM_RELEASE_COMMENT_RE = re.compile(r"<!--\s*pm:release\s+(\{.*?\})\s*-->", re.S)
GH_COMMENT_URL_ID_RE = re.compile(r"#issuecomment-(\d+)\b")


def _extract_comment_numeric_id(comment):
    """Extract GitHub's monotonic numeric comment ID when present (`databaseId`, URL anchor, or int `id`)."""
    if not isinstance(comment, dict):
        return None
    dbid = comment.get("databaseId")
    if isinstance(dbid, int) and not isinstance(dbid, bool) and dbid > 0:
        return dbid
    if isinstance(dbid, str) and dbid.strip().isdigit():
        return int(dbid.strip())
    url = str(comment.get("url") or "")
    um = GH_COMMENT_URL_ID_RE.search(url)
    if um:
        return int(um.group(1))
    cid = comment.get("id")
    if isinstance(cid, int) and not isinstance(cid, bool) and cid > 0:
        return cid
    if isinstance(cid, str) and cid.strip().isdigit():
        return int(cid.strip())
    return None


def _parse_pm_comment_events(comments):
    """Parse `pm:claim`, `pm:heartbeat`, and `pm:release` markers ordered strictly by GitHub server order.

    Never orders by client-reported timestamps (`meta["claimedAt"]`), avoiding clock-skew split-brain.
    """
    events = []
    for idx, c in enumerate(comments or []):
        if not isinstance(c, dict):
            continue
        body = str(c.get("body") or "")
        if "pm:" not in body:
            continue
        server_created = str(c.get("createdAt") or c.get("created_at") or "").strip()
        server_dt = parse_iso_utc(server_created) if server_created else None
        num_id = _extract_comment_numeric_id(c)
        author = ((c.get("author") or c.get("user") or {}).get("login")) or ""
        matched_any = []
        for kind, regex in (
            ("claim", PM_CLAIM_COMMENT_RE),
            ("heartbeat", PM_HEARTBEAT_COMMENT_RE),
            ("release", PM_RELEASE_COMMENT_RE),
        ):
            for m in regex.finditer(body):
                try:
                    meta = json.loads(m.group(1))
                except ValueError:
                    continue
                if isinstance(meta, dict):
                    matched_any.append((m.start(), kind, meta))
        matched_any.sort(key=lambda item: item[0])
        for sub_idx, (_pos, kind, meta) in enumerate(matched_any):
            sort_key = (
                0 if server_dt is not None else 1,
                server_dt.timestamp() if server_dt is not None else 0.0,
                0 if num_id is not None else 1,
                num_id if num_id is not None else 0,
                idx,
                sub_idx,
            )
            events.append({
                "sortKey": sort_key,
                "kind": kind,
                "meta": meta,
                "serverCreatedAt": server_created,
                "serverDt": server_dt,
                "commentId": num_id or c.get("id"),
                "author": author,
            })
    events.sort(key=lambda e: e["sortKey"])
    return events


def _safe_int(val, default):
    if isinstance(val, bool) or val is None:
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def extract_latest_remote_claim(comments, now_utc=None):
    """Replay GitHub `pm:claim`/`pm:heartbeat`/`pm:release` comments in server order and return the active lease."""
    now = now_utc or datetime.datetime.now(datetime.timezone.utc)
    events = _parse_pm_comment_events(comments)
    if not events:
        return None

    def _is_expired(holder, ref_dt):
        exp_dt = parse_iso_utc(holder.get("expiresAt"))
        return exp_dt is None or exp_dt <= ref_dt

    def _matches_holder(holder, meta):
        agent_id = str(meta.get("agentId") or "").strip()
        if not agent_id or holder.get("agentId") != agent_id:
            return False
        h_lease = holder.get("leaseId")
        m_lease = str(meta.get("leaseId") or "").strip() or None
        if h_lease and m_lease:
            return h_lease == m_lease
        return True

    active_holder = None
    released_leases = set()
    for ev in events:
        kind = ev["kind"]
        meta = ev["meta"]
        server_dt = ev["serverDt"]
        ref_dt = server_dt if server_dt is not None else now
        author = ev["author"]
        server_ts = ev["serverCreatedAt"]

        if kind == "claim":
            agent_id = str(meta.get("agentId") or "").strip()
            exp_raw = meta.get("expiresAt")
            if not agent_id or parse_iso_utc(exp_raw) is None:
                continue
            lease_id = str(meta.get("leaseId") or "").strip() or None
            if lease_id and (agent_id, lease_id) in released_leases:
                continue
            holder_alive = active_holder is not None and not _is_expired(active_holder, ref_dt)
            same_owner = active_holder is not None and active_holder.get("agentId") == agent_id
            if not holder_alive or same_owner:
                active_holder = {
                    "issue": _safe_int(meta.get("issue"), None),
                    "agentId": agent_id,
                    "leaseId": lease_id,
                    "viewer": str(meta.get("viewer") or author),
                    "claimedAt": server_ts or str(meta.get("claimedAt") or ""),
                    "heartbeatAt": server_ts or str(meta.get("claimedAt") or ""),
                    "expiresAt": str(exp_raw),
                    "revision": _safe_int(meta.get("revision"), 1),
                    "commentId": ev["commentId"],
                    "source": "github-comment",
                }
        elif kind == "heartbeat":
            exp_raw = meta.get("expiresAt")
            if parse_iso_utc(exp_raw) is None:
                continue
            agent_id = str(meta.get("agentId") or "").strip()
            lease_id = str(meta.get("leaseId") or "").strip() or None
            if not agent_id:
                continue
            if active_holder is None:
                # Reconstruct active holder from a self-contained heartbeat if the original `pm:claim`
                # comment was pushed out of the `first:10 + last:15` GraphQL fetch window.
                if lease_id and (agent_id, lease_id) not in released_leases and meta.get("claimedAt"):
                    hb_exp = parse_iso_utc(exp_raw)
                    if hb_exp is not None and hb_exp > ref_dt:
                        active_holder = {
                            "issue": _safe_int(meta.get("issue"), None),
                            "agentId": agent_id,
                            "leaseId": lease_id,
                            "viewer": str(meta.get("viewer") or author),
                            "claimedAt": str(meta.get("claimedAt") or server_ts),
                            "heartbeatAt": server_ts or str(meta.get("heartbeatAt") or ""),
                            "expiresAt": str(exp_raw),
                            "revision": _safe_int(meta.get("revision"), 1),
                            "commentId": ev["commentId"],
                            "lastHeartbeatCommentId": ev["commentId"],
                            "source": "github-comment",
                        }
                continue
            if _is_expired(active_holder, ref_dt):
                continue
            if _matches_holder(active_holder, meta):
                active_holder["expiresAt"] = str(exp_raw)
                active_holder["heartbeatAt"] = server_ts or str(meta.get("heartbeatAt") or active_holder["heartbeatAt"])
                if meta.get("revision") is not None:
                    active_holder["revision"] = _safe_int(meta.get("revision"), active_holder.get("revision", 1))
                if ev["commentId"]:
                    active_holder["lastHeartbeatCommentId"] = ev["commentId"]
        elif kind == "release":
            agent_id = str(meta.get("agentId") or "").strip()
            lease_id = str(meta.get("leaseId") or "").strip() or None
            if agent_id and lease_id:
                released_leases.add((agent_id, lease_id))
            if active_holder is None:
                continue
            # Never honor untrusted `force` flags from remote comments; require exact owner/lease match.
            if _matches_holder(active_holder, meta):
                active_holder = None

    if active_holder is None or _is_expired(active_holder, now):
        return None
    return active_holder


_DUE_LINE_RE = re.compile(r"^(?:Due:|\*\*Due:\*\*)[ \t]*(\d{4}-\d{2}-\d{2})\b", re.MULTILINE)


def parse_due_line(body):
    """Date of the first `Due: YYYY-MM-DD` line of an issue body (`**Due:**` too), or None."""
    match = _DUE_LINE_RE.search(str(body or "").replace("\r", ""))
    if not match:
        return None
    try:
        return datetime.date.fromisoformat(match[1]).isoformat()
    except ValueError:
        return None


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
        elif conclusion in (
            "FAILURE",
            "ERROR",
            "TIMED_OUT",
            "CANCELLED",
            "ACTION_REQUIRED",
            "STARTUP_FAILURE",
        ) or status in ("FAILURE", "ERROR"):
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
        fields = fetch_board_fields(cfg, board)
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
        "subIssues(first: 100) { nodes { number title state } } "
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
        "firstComments: comments(first: 10) { nodes { id url body createdAt updatedAt author { login } } } "
        "comments(last: 15) { nodes { id url body createdAt updatedAt author { login } } } "
        f"projectItems(first: 20) {{ nodes {{ {' '.join(project_sel)} }} }}"
    )
    return var_defs, node_fields


def _normalize_graphql_issue_node(n, repo_slug, board_info):
    """Normalize a raw GraphQL Issue node into the shared internal issue dict."""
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
    """Fetch open and recent merged PRs via `gh pr list`, including changed files and AC evidence refs."""
    closing_re = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)\b", re.I)
    prs = []
    for state, limit in (("open", 100), ("merged", 50)):
        fields_full = (
            "number,title,state,url,headRefName,headRefOid,mergeCommit,isDraft,mergeable,createdAt,updatedAt,"
            "mergedAt,author,closingIssuesReferences,statusCheckRollup,body,files"
        )
        fields_mid = (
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
                "--limit", str(limit), "--json", fields_mid,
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
            closes_nums = set()
            for cref in closing_refs:
                if isinstance(cref, dict) and cref.get("number"):
                    try:
                        closes_nums.add(int(cref["number"]))
                    except (TypeError, ValueError):
                        pass
            for cm in closing_re.finditer(pr_body):
                closes_nums.add(int(cm.group(1)))
            raw_files = p.get("files")
            file_paths = []
            if isinstance(raw_files, list):
                for fobj in raw_files:
                    if isinstance(fobj, dict):
                        fp = fobj.get("path") or fobj.get("filename")
                        if fp:
                            file_paths.append(str(fp))
                        prev = fobj.get("previous_filename") or fobj.get("previousPath")
                        if prev:
                            file_paths.append(str(prev))
                    elif isinstance(fobj, str) and fobj.strip():
                        file_paths.append(fobj.strip())
            ac_refs = sorted({m.group(1).upper() for m in AC_REF_RE.finditer(pr_body)})[:30]
            head_oid = str(p.get("headRefOid") or "").strip().lower() or None
            mc_raw = p.get("mergeCommit")
            merge_oid = (
                str(mc_raw.get("oid") or "").strip().lower() or None
                if isinstance(mc_raw, dict)
                else (str(mc_raw).strip().lower() or None if mc_raw else None)
            )
            prs.append({
                "number": int(p["number"]),
                "title": p.get("title") or "",
                "state": str(p.get("state") or state).upper(),
                "url": p.get("url") or f"https://github.com/{repo_slug}/pull/{p['number']}",
                "headRefName": p.get("headRefName") or "",
                "headRefOid": head_oid,
                "mergeCommitOid": merge_oid,
                "isDraft": bool(p.get("isDraft")),
                "mergeable": p.get("mergeable") or "",
                "createdAt": p.get("createdAt") or "",
                "updatedAt": p.get("updatedAt") or "",
                "mergedAt": p.get("mergedAt"),
                "author": author,
                "closingIssuesReferences": closing_refs,
                "closesIssueNumbers": sorted(closes_nums),
                "files": sorted(set(file_paths)),
                "checks": checks,
                "acRefs": ac_refs,
            })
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

    by_num = {}
    for item in raw_issues:
        num = item["number"]
        if num not in by_num:
            by_num[num] = item
    issues = sorted(by_num.values(), key=lambda x: x["number"], reverse=True)

    resolved_blockers = {}
    any_truncated = any(bool((m or {}).get("truncated")) for m in limits_meta.values())
    if gh_ok and any_truncated:
        missing_nums = []
        seen_missing = set()
        for it in issues:
            if str(it.get("state") or "").upper() == "CLOSED":
                continue
            for bnum in _parse_blocked_by_refs(it.get("body") or ""):
                if bnum != it["number"] and bnum not in by_num and bnum not in seen_missing:
                    seen_missing.add(bnum)
                    missing_nums.append(bnum)
        if missing_nums:
            owner_s, repo_s = repo_slug.split("/", 1)
            batch_nums = sorted(missing_nums)[:30]
            aliases = " ".join(f"i_{n}: issue(number: {n}) {{ number title state }}" for n in batch_nums)
            q = f"query($owner: String!, $repo: String!) {{ repository(owner: $owner, name: $repo) {{ {aliases} }} }}"
            bres = run_cmd(
                ["gh", "api", "graphql", "-f", f"query={q}", "-f", f"owner={owner_s}", "-f", f"repo={repo_s}"],
                cwd=cfg.cwd,
            )
            if bres.returncode == 0:
                try:
                    bpayload = json.loads(bres.stdout or "{}")
                    repo_node = (bpayload.get("data") or {}).get("repository") or {}
                    for n in batch_nums:
                        node = repo_node.get(f"i_{n}")
                        if isinstance(node, dict) and node.get("number"):
                            resolved_blockers[int(node["number"])] = {
                                "number": int(node["number"]),
                                "title": node.get("title") or f"Issue #{n}",
                                "state": str(node.get("state") or "UNKNOWN").upper(),
                            }
                except ValueError:
                    pass

    prs = _fetch_prs(cfg, repo_slug, warnings) if gh_ok else []
    wayfinder = _extract_wayfinder_from_issues(issues)

    return {
        "available": gh_ok,
        "board": board_info,
        "issues": issues,
        "prs": prs,
        "wayfinder": wayfinder,
        "limits": limits_meta,
        "resolvedBlockers": resolved_blockers,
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
        if all(re.match(r"^:?-{2,}:?$", c) for c in cells if c):
            continue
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
                dates[rel] = [cur_date, cur_date]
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

        st_lower = str(explicit_status or "").lower()
        comp_lower = str(computed_state or "").lower()
        archive_reason = None
        verify_pending = False

        if any(k in st_lower for k in ARCHIVED_STATUS_KEYWORDS) or any(
            k in comp_lower for k in ("legacy", "abandoned", "superseded", "not planned")
        ):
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
    """Parse optional local project roadmap (`pm.roadmapFile` or `dashboard.roadmapFile` in Markdown or JSON)."""
    warnings = warnings if warnings is not None else []
    rel = resolve_pm_setting(cfg, "roadmapFile", None)
    if not rel:
        return {"configured": False, "file": None, "phases": [], "total": 0, "completed": 0, "pct": None}

    root = cfg.checkout or cfg.main_checkout or cfg.cwd
    full = os.path.join(root, rel) if not os.path.isabs(rel) else rel
    if not os.path.isfile(full):
        warnings.append(f"roadmapFile '{rel}' was not found.")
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
        warnings.append(f"Could not parse roadmapFile '{rel}': {err}")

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
                                # A label may hold a space (`status: ready-for-human`). In prose, a space
                                # more likely means a command, so only a table row may name such a label.
                                spaced_ok = " " not in cand or line.lstrip().startswith("|")
                                if cand and spaced_ok and not cand.startswith(("gh ", "qstack")):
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
        "wontfix": [],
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
            continue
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
        elif "wontfix" in matched_states:
            buckets["wontfix"].append(entry)

    for k in ("unlabeled", "needsTriage", "needsInfoReplied", "needsInfoWaiting", "wontfix", "conflicts"):
        buckets[k].sort(key=lambda x: (x.get("createdAt") or "", x["number"]))
    for k in ("readyForAgent", "readyForHuman"):
        buckets[k].sort(key=lambda x: x["number"], reverse=True)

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
        "wontfixCount": len(buckets["wontfix"]),
        "outOfScopeCount": len(out_of_scope),
        **buckets,
        "outOfScope": out_of_scope,
    }


def collect_scratch_tickets(cfg):
    """Scan local-only `qstack:write-plan` files under `.scratch/<feature>/issues/*.md` (and optional `spec.md`)."""
    root = cfg.checkout or cfg.main_checkout or cfg.cwd
    if not root:
        return []
    scratch_root = os.path.join(root, ".scratch")
    if not os.path.isdir(scratch_root) or os.path.islink(scratch_root):
        return []
    features = []
    for feat in sorted(os.listdir(scratch_root)):
        feat_dir = os.path.join(scratch_root, feat)
        issues_dir = os.path.join(feat_dir, "issues")
        if not os.path.isdir(issues_dir) or os.path.islink(issues_dir):
            continue
        spec_full = os.path.join(feat_dir, "spec.md")
        spec_rel = os.path.relpath(spec_full, root).replace(os.sep, "/") if os.path.isfile(spec_full) else None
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
            entry = {
                "feature": feat,
                "total": len(tickets),
                "completed": done_n,
                "pct": _safe_pct(done_n, len(tickets)),
                "tickets": tickets,
            }
            if spec_rel:
                entry["specPath"] = spec_rel
            features.append(entry)
    return features


def collect_drift_checks(cfg, tasks, specs_data, roadmap_data, prs, gh_available):
    """Detect consistency drift across Local Specs, GitHub Issues, Projects v2 Board, PRs, and Roadmap."""
    items = []
    board_enabled = bool((cfg.data.get("board") or {}).get("enabled"))
    raw_stale = resolve_pm_setting(cfg, "staleInProgressDays", 7)
    stale_days = int(raw_stale) if raw_stale is not None else 7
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
        warnings.append(f"Worktree merge-base scan limited ({err}); showing basic worktree list.")
        wt_out = run_cmd(["git", "worktree", "list", "--porcelain", "-z"], cwd=cfg.main_checkout)
        if wt_out.returncode != 0:
            return []
        real_main = os.path.realpath(cfg.main_checkout)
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
            status = "MISSING" if missing else ("DESKTOP-APP" if is_desktop_worktree(cfg.main_checkout, wt_path) else "KEEP")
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
    inspect_parent(root, archived=False)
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
                "worktree": data.get("worktree"),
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
        "records": records,
        "recent": recent,
        "headCheck": head_check,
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


def assemble_project_state(
    cfg,
    *,
    gh_data,
    specs_data,
    roadmap_data,
    scratch_tickets=None,
    worktrees,
    work_folders,
    autopilot_runs,
    standalone_trails,
    evidence_data,
    sprint_cfg,
    current_sprint,
    offline,
    warnings,
):
    """Assemble the canonical normalized read-only project state shared by `qstack pm` and `qstack-dashboard`."""
    board_cfg = cfg.data.get("board") or {}
    repo_cfg = cfg.data.get("repo") or {}
    scratch_tickets = scratch_tickets or []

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
    resolved_blockers = gh_data.get("resolvedBlockers") or {}
    gh_limits = gh_data.get("limits") or {}
    any_issues_truncated = any(bool((m or {}).get("truncated")) for m in gh_limits.values())
    evidence_records = (evidence_data or {}).get("records")
    if evidence_records is None:
        evidence_records = (evidence_data or {}).get("recent") or []

    try:
        trusted_data, _trusted_src = load_trusted_team_config(cfg, fetch=False)
        trusted_merge = trusted_data.get("merge") or {}
    except RuntimeError:
        trusted_merge = cfg.data.get("merge") or {}
    hold_patterns = trusted_merge.get("holdPaths") or []
    high_risk_patterns = trusted_merge.get("highRiskPaths") or []

    in_progress_name = str(board_cfg.get("inProgress") or "In Progress")
    prs = []
    for p in (gh_data.get("prs") or []):
        p_copy = dict(p)
        p_files = list(p_copy.get("files") or [])
        p_copy["heldPaths"] = held_paths(p_files, hold_patterns) if (p_files and hold_patterns) else []
        p_copy["highRiskPaths"] = held_paths(p_files, high_risk_patterns) if (p_files and high_risk_patterns) else []
        prs.append(p_copy)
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
        remote_claim = extract_latest_remote_claim(raw.get("comments") or [])

        matched_prs = [
            {
                "number": p["number"],
                "title": p["title"],
                "state": p["state"],
                "url": p["url"],
                "headRefName": p["headRefName"],
                "headRefOid": p.get("headRefOid"),
                "mergeCommitOid": p.get("mergeCommitOid"),
                "isDraft": p["isDraft"],
                "mergeable": p.get("mergeable") or "",
                "updatedAt": p.get("updatedAt") or "",
                "mergedAt": p.get("mergedAt"),
                "checks": p["checks"],
                "acRefs": p.get("acRefs") or [],
                "closesIssueNumbers": p.get("closesIssueNumbers") or [],
                "files": p.get("files") or [],
                "heldPaths": p.get("heldPaths") or [],
                "highRiskPaths": p.get("highRiskPaths") or [],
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

        ac_inherited = False
        if ac["total"] == 0 and req_doc and req_doc["acceptanceCriteria"]["total"] > 0:
            ac = req_doc["acceptanceCriteria"]
            ac_inherited = True

        label_names = [lb["name"] for lb in (raw.get("labels") or []) if lb.get("name")]
        label_lows = {lb.lower() for lb in label_names}
        is_wayfinder = ("wayfinder:map" in label_lows) or any(f"wayfinder:{wt_t}" in label_lows for wt_t in WAYFINDER_TYPES)
        has_verify_label = any(VERIFY_PENDING_LABEL_RE.search(lb) for lb in label_names)
        needs_human = any(NEEDS_HUMAN_LABEL_RE.search(lb) for lb in label_names)

        spec_refs_set = {m.group(1).upper() for m in REQ_ID_RE.finditer(raw.get("title") or "")}
        spec_refs_set.update(m.group(1).upper() for m in REQ_ID_RE.finditer(body_text))
        for sp_path, sp_obj in req_by_path.items():
            if sp_path in body_text:
                spec_refs_set.add(str(sp_obj["id"]).upper())
        title_spec_refs = sorted(spec_refs_set)

        blocked_by = list(raw.get("blockedBy") or [])
        blocked_nums = {b["number"] for b in blocked_by}
        body_blocked_nums = []
        for bnum in _parse_blocked_by_refs(body_text):
            if bnum != num:
                body_blocked_nums.append(bnum)
                if bnum not in blocked_nums:
                    braw = raw_by_num.get(bnum) or resolved_blockers.get(bnum)
                    default_state = "UNKNOWN" if (braw is None and any_issues_truncated) else "OPEN"
                    blocked_by.append({
                        "number": bnum,
                        "title": (braw.get("title") if braw else f"Issue #{bnum}"),
                        "state": (braw.get("state") if braw else default_state),
                        "source": "body",
                    })
                    blocked_nums.add(bnum)
        for b in blocked_by:
            braw = raw_by_num.get(b["number"]) or resolved_blockers.get(b["number"])
            if braw:
                b["state"] = braw["state"]
                b["title"] = braw["title"]
        open_blockers = [b for b in blocked_by if str(b.get("state") or "OPEN").upper() == "OPEN"]

        priority = raw.get("projectPriority")
        if not priority:
            for lb in label_names:
                pm = re.match(r"^(P[0-4])$", lb.strip(), re.I)
                if pm:
                    priority = pm.group(1).upper()
                    break

        ac_ev_refs = set()
        for p in matched_prs:
            if p.get("state") in ("OPEN", "MERGED"):
                ac_ev_refs.update(p.get("acRefs") or [])
        req_id_token = req_doc["id"].upper() if req_doc else None
        has_clean_verify = False
        for rec in evidence_records:
            if not evidence_matches_issue(rec, issue_num=num, req_id=req_id_token):
                continue
            if rec.get("status") != "pass" or rec.get("dirty") is True:
                continue
            if rec.get("source") == "verify":
                has_clean_verify = True
            ac_ev_refs.add(f"evidence:{rec.get('kind', 'check')}@{str(rec.get('sha') or '')[:8]}")
            summ = str(rec.get("summary") or "")
            for m_ac in AC_REF_RE.finditer(summ):
                ac_ev_refs.add(m_ac.group(1).upper())
        has_green_pr = any(
            p.get("state") in ("OPEN", "MERGED") and (p.get("checks") or {}).get("state") == "pass"
            for p in matched_prs
        )
        ac_ev_backed = has_clean_verify or has_green_pr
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
            "bodyBlockedByNumbers": body_blocked_nums,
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
            "remoteClaim": remote_claim,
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
            "verifyDue": parse_due_line(raw.get("body")) if has_verify_label else None,
        }
        pct, source = _compute_task_progress(task_item, in_progress_name)
        bucket = _classify_task_bucket(task_item, in_progress_name)
        completed = (bucket == "completed")
        issue_closed = str(raw["state"]).upper() == "CLOSED"
        has_open_pr = any(p["state"] == "OPEN" for p in matched_prs)
        has_merged_pr = any(p["state"] == "MERGED" for p in matched_prs)
        has_closing_merged_pr = any(
            p["state"] == "MERGED" and num in (p.get("closesIssueNumbers") or [])
            for p in matched_prs
        )
        has_open_sub_issues = sub_total > 0 and sub_completed < sub_total
        inferred_verify_pending = (
            has_merged_pr
            and not has_open_pr
            and not has_open_sub_issues
            and (has_closing_merged_pr or task_item["pendingAcCount"] == 0)
        )
        verify_pending = (not completed) and (has_verify_label or inferred_verify_pending)
        is_blocked = (not completed) and (bool(open_blockers) or ("blocked" in label_lows))
        is_frontier = (not completed) and (not is_blocked) and (not raw["assignees"]) and (not is_wayfinder) and (bucket == "todo")

        task_item["progressPct"] = pct
        task_item["progressSource"] = source
        task_item["progressVerification"] = "closed" if source == "closed" else ac_verif_status
        task_item["bucket"] = bucket
        task_item["completed"] = completed
        task_item["issueClosed"] = issue_closed
        task_item["verifyPending"] = verify_pending
        task_item["needsHuman"] = (not completed) and needs_human
        task_item["isBlocked"] = is_blocked
        task_item["isFrontier"] = is_frontier
        tasks.append(task_item)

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
            and text_mentions_id(rec.get("summary") or "", r_id_up)
            for rec in evidence_records
        )
        r_has_green_pr = any(
            (task_by_num.get(n, {}).get("acVerification") or {}).get("hasGreenPr")
            for n in linked_nums
        )
        r_backed = r_has_verify or r_has_green_pr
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

    wf_data = gh_data.get("wayfinder") or {"maps": [], "tickets": []}
    for wft in wf_data.get("tickets") or []:
        t_match = task_by_num.get(wft["number"])
        if t_match:
            wft["isBlocked"] = bool(t_match.get("isBlocked"))
            wft["openBlockers"] = t_match.get("openBlockers") or []
            wft["isFrontier"] = (wft["state"] == "OPEN") and (not wft["claimed"]) and (not wft["isBlocked"])

    triage_data = collect_triage(cfg, tasks)
    drift_data = collect_drift_checks(cfg, tasks, specs_data, roadmap_data, prs, gh_data.get("available"))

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
    slug = repo_cfg.get("slug")
    repo_name = slug.split("/")[-1] if slug and "/" in slug else (os.path.basename(cfg.main_checkout or cfg.cwd) or "qstack")
    head_sha = git("rev-parse", "--verify", "HEAD", cwd=cfg.cwd)
    cur_branch = git("branch", "--show-current", cwd=cfg.cwd) or "(detached)"
    autonomy = cfg.data.get("autonomy") or {}

    return {
        "generatedAt": utc_now_iso(),
        "project": {
            "name": repo_name,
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
            "boardEnabled": bool(board_cfg.get("enabled")),
            "board": gh_data.get("board"),
            "currentSprint": current_sprint,
            "statusOrder": seen_statuses,
            "inProgressStatus": in_progress_name,
            "offline": bool(offline),
            "githubAvailable": bool(gh_data.get("available")),
            "githubLimits": gh_data.get("limits") or {},
            "autonomyOn": [k for k, v in autonomy.items() if v is True],
            "autonomyOff": [k for k, v in autonomy.items() if isinstance(v, bool) and v is False],
            "pmMode": autonomy.get("pmMode", "assisted"),
            "pmMaxMode": (cfg.data.get("pm") or {}).get("maxMode", "assisted"),
        },
        "warnings": warnings,
        "ghData": gh_data,
        "sprintCfg": sprint_cfg,
        "statusCounts": status_counts,
        "tasks": tasks,
        "prs": prs,
        "specs": specs_data,
        "roadmap": roadmap_data,
        "scratchTickets": scratch_tickets,
        "triage": triage_data,
        "drift": drift_data,
        "wayfinder": wf_data,
        "worktrees": worktrees,
        "workFolders": work_folders,
        "autopilotRuns": autopilot_runs,
        "standaloneTrails": standalone_trails,
        "evidence": evidence_data,
    }


def collect_project_state(
    cfg,
    offline=False,
    fetch=False,
    project_override=None,
    cached_gh_data=None,
    gh_out=None,
):
    """Collect the complete read-only canonical project state from Git, GitHub, Specs, and local logs."""
    warnings = list(cfg.warnings)
    board_cfg = cfg.data.get("board") or {}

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
    scratch_tickets = collect_scratch_tickets(cfg)
    worktrees = _collect_worktrees(cfg, fetch=fetch, warnings=warnings)
    work_folders = _collect_work_folders(cfg)
    autopilot_runs, standalone_trails = _collect_autopilot_and_trails(cfg, work_folders)
    evidence_data = _collect_evidence(cfg)

    return assemble_project_state(
        cfg,
        gh_data=gh_data,
        specs_data=specs_data,
        roadmap_data=roadmap_data,
        scratch_tickets=scratch_tickets,
        worktrees=worktrees,
        work_folders=work_folders,
        autopilot_runs=autopilot_runs,
        standalone_trails=standalone_trails,
        evidence_data=evidence_data,
        sprint_cfg=sprint_cfg,
        current_sprint=current_sprint,
        offline=offline,
        warnings=warnings,
    )
