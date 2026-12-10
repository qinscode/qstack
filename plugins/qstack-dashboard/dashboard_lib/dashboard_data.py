"""Dashboard-specific projection, local todos/doc helpers, metrics, and chart builders (`qstack dashboard`).

Delegates core read-only Git/GitHub/Spec/Triage/Drift state collection to `lib.project`
while retaining backward-compatible re-exports and dashboard-exclusive UI/chart/local-write logic.
Standard library only (Python 3.12+ isolated-mode safe).
"""

from collections import Counter
import datetime
import json
import os
import secrets

from lib.board import resolve_repo_slug
from lib.common import read_json, run_cmd, utc_now_iso, write_atomic
from lib.events import _read_events, compute_stats, parse_iso_utc, resolve_event_log_path
from lib.project import (  # noqa: F401 (re-exported for dashboard.py & tests/test_dashboard.py)
    AC_HEADING_RE,
    AC_ITEM_LINE_RE,
    AC_REF_RE,
    AC_SECTION_HEADINGS,
    AC_TABLE_ROW_RE,
    ARCHIVED_STATUS_KEYWORDS,
    CHECKBOX_RE,
    DEFAULT_TRIAGE_ROLES,
    DONE_STATUS_NAMES,
    FENCE_RE,
    IN_PROGRESS_STATUS_NAMES,
    ISSUE_REF_RE,
    LINK_TARGET_RE,
    NEEDS_HUMAN_LABEL_RE,
    NON_AC_SECTION_HEADINGS,
    REQ_ID_RE,
    REQ_ISSUE_NUM_RE,
    VERIFY_PENDING_LABEL_RE,
    WAYFINDER_TYPES,
    _classify_task_bucket,
    _collect_autopilot_and_trails,
    _collect_evidence,
    _collect_github_board,
    _collect_work_folders,
    _collect_worktrees,
    _compute_task_progress,
    _extract_bullets,
    _extract_markdown_section,
    _extract_task_comments,
    _extract_wayfinder_from_issues,
    _iter_non_fenced_lines,
    _merge_comment_nodes,
    _parse_blocked_by_refs,
    _parse_iso_date,
    _resolve_triage_role_map,
    _safe_pct,
    _scan_markdown_files,
    _strip_code_fences,
    collect_drift_checks,
    collect_github,
    collect_project_state,
    collect_roadmap,
    collect_scratch_tickets,
    collect_specs,
    collect_triage,
    extract_issue_body_sections,
    fetch_single_issue_raw,
    parse_issue_acceptance_criteria,
    parse_markdown_checkboxes,
    parse_spec_acceptance_criteria,
    patch_cached_gh_issue,
    resolve_pm_setting,
    toggle_markdown_checkbox_in_text,
)

from dashboard_lib.closed_history import collect_closed_history, collect_merged_pr_history

CLOSED_TRUNCATION_WARNING_PREFIX = "GitHub closed issues truncated:"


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

    allowed = False
    req_dir_rel = ((cfg.data.get("spec") or {}).get("large") or {}).get("requirementDir")
    if req_dir_rel:
        real_req_dir = os.path.realpath(os.path.join(root, req_dir_rel))
        if real_target.startswith(real_req_dir + os.sep):
            allowed = True
    rm_rel = resolve_pm_setting(cfg, "roadmapFile", None)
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
    rm_rel = resolve_pm_setting(cfg, "roadmapFile", None)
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


def collect_metrics(cfg, days=30):
    """Aggregate workflow events, daily activity timeline, and recent git commits."""
    stats = compute_stats(cfg, days=days)
    repo_filter = (cfg.data.get("repo") or {}).get("slug")
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    cutoff_utc = now_utc - datetime.timedelta(days=days)
    raw_events = _read_events(resolve_event_log_path(cfg), cutoff_utc, repo_filter)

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


_EPIC_CHILD_ORDER = {"in_progress": 0, "todo": 1, "completed": 2}


def _history_as_task(h):
    """Present a closed-history record with the task fields `build_epics` reads."""
    return {
        "number": h["number"],
        "title": h.get("title") or "",
        "url": h.get("url") or "",
        "state": "CLOSED",
        "bucket": "completed",
        "boardStatus": None,
        "assignees": [],
        "labels": [],
        "updatedAt": h.get("updatedAt"),
        "closedAt": h.get("closedAt"),
        "reqDoc": None,
        "subIssues": h.get("subIssues") or {},
        "subIssuesList": h.get("subIssuesList") or [],
        "isHistoryOnly": True,
    }


def build_epics(tasks, history=None):
    """Roll every issue that has sub-issues up into an epic entry, independent of sprint and board filters.

    `done` and `total` come from GitHub's `subIssuesSummary` (authoritative even when the child list is
    truncated); `inProgress` and the per-child status come from the child's own task when it was fetched.
    `history` (closed-issue history records) adds the closed epics and closed children that are older
    than the fully fetched closed issues.
    """
    by_num = {t["number"]: t for t in tasks if t.get("number")}
    candidates = list(tasks)
    for h in history or []:
        if h.get("number") and h["number"] not in by_num:
            ht = _history_as_task(h)
            by_num[h["number"]] = ht
            candidates.append(ht)
    epics = []
    for t in candidates:
        sub = t.get("subIssues") or {}
        total = int(sub.get("total") or 0)
        if total <= 0 or t.get("isWayfinder"):
            continue
        done = min(int(sub.get("completed") or 0), total)
        children = []
        for s in t.get("subIssuesList") or []:
            child = by_num.get(s.get("number"))
            closed = str(s.get("state") or "").upper() == "CLOSED"
            if child is not None and child.get("isHistoryOnly") and not closed:
                child = None
            if child is not None:
                bucket = child.get("bucket") or ("completed" if closed else "todo")
            else:
                bucket = "completed" if closed else "todo"
            children.append({
                "number": s.get("number"),
                "title": (child or {}).get("title") or s.get("title") or "",
                "state": s.get("state"),
                "url": (child or {}).get("url") or "",
                "bucket": bucket,
                "boardStatus": (child or {}).get("boardStatus"),
                "assignees": (child or {}).get("assignees") or [],
                "isBlocked": bool((child or {}).get("isBlocked")),
                "fetched": child is not None and not child.get("isHistoryOnly"),
            })
        children.sort(key=lambda c: (_EPIC_CHILD_ORDER.get(c["bucket"], 1), c["number"] or 0))
        in_progress = sum(1 for c in children if c["bucket"] == "in_progress")
        blocked = sum(1 for c in children if c["isBlocked"] and c["bucket"] != "completed")
        is_open = str(t.get("state") or "").upper() != "CLOSED"
        epics.append({
            "number": t["number"],
            "title": t.get("title") or "",
            "url": t.get("url") or "",
            "state": t.get("state"),
            "open": is_open,
            "boardStatus": t.get("boardStatus"),
            "assignees": t.get("assignees") or [],
            "labels": t.get("labels") or [],
            "updatedAt": t.get("updatedAt"),
            "closedAt": t.get("closedAt"),
            "reqDoc": t.get("reqDoc"),
            "total": total,
            "done": done,
            "inProgress": in_progress,
            "blocked": blocked,
            "todo": max(total - done - in_progress, 0),
            "pct": _safe_pct(done, total),
            "children": children,
            "hiddenChildren": max(total - len(children), 0),
        })
    # Open epics with work in progress first, then other open epics, then closed ones; newest first in each group.
    def newest(items, field):
        return sorted(items, key=lambda e: e[field] or "", reverse=True)

    open_active = [e for e in epics if e["open"] and e["inProgress"]]
    open_idle = [e for e in epics if e["open"] and not e["inProgress"]]
    closed = [e for e in epics if not e["open"]]
    return newest(open_active, "updatedAt") + newest(open_idle, "updatedAt") + newest(closed, "closedAt")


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
        if req.get("status") == "archived" or req.get("linkedIssue"):
            continue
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

    tick_count = 6
    ticks = []
    for i in range(tick_count + 1):
        day = min_d + datetime.timedelta(days=round((total_span * i) / tick_count))
        ticks.append({
            "date": day.isoformat(),
            "label": day.strftime("%m/%d"),
            "pct": round((i / tick_count) * 100.0, 2),
        })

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


def _build_velocity_and_heatmap(cfg, tasks, prs, today, history=None, pr_history=None):
    """Build 8-week velocity series and 12-week commit+event activity heatmap."""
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

    # Closed issues older than the fully fetched ones count too (closed-issue history).
    task_nums = {t["number"] for t in tasks if t.get("number")}
    for h in history or []:
        if h.get("number") in task_nums:
            continue
        cd = _parse_iso_date(h.get("createdAt"))
        if cd and week_monday(cd) in vel_index:
            vel_index[week_monday(cd)]["created"] += 1
        dd = _parse_iso_date(h.get("closedAt"))
        if dd and week_monday(dd) in vel_index:
            vel_index[week_monday(dd)]["completed"] += 1

    for p in prs:
        if p["state"] == "MERGED":
            md = _parse_iso_date(p.get("mergedAt")) or _parse_iso_date(p.get("updatedAt"))
            if md:
                wm = week_monday(md)
                if wm in vel_index:
                    vel_index[wm]["prsMerged"] += 1

    # Merged PRs older than the fully fetched ones count too (merged-PR history).
    pr_nums = {p["number"] for p in prs if p.get("number")}
    for h in pr_history or []:
        if h.get("number") in pr_nums:
            continue
        md = _parse_iso_date(h.get("mergedAt"))
        if md and week_monday(md) in vel_index:
            vel_index[week_monday(md)]["prsMerged"] += 1

    for d_str, cnt in commit_counts.items():
        try:
            d_obj = datetime.date.fromisoformat(d_str)
        except ValueError:
            continue
        wm = week_monday(d_obj)
        if wm in vel_index:
            vel_index[wm]["commits"] += cnt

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


def _build_charts_payload(cfg, tasks, prs, specs_data, roadmap_data, sprint_cfg, current_sprint, seen_statuses, status_counts, history=None, pr_history=None):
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
    velocity, heatmap = _build_velocity_and_heatmap(cfg, tasks, prs, today, history=history, pr_history=pr_history)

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

    active_reqs = [r for r in (specs_data.get("requirements") or []) if r.get("status") != "archived"]
    req_total = len(active_reqs)
    rm_total = roadmap_data.get("total") or 0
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


def _collect_history_for_snapshot(cfg, state, offline=False, reuse_cached=False):
    """Sync (or read) the closed-issue and merged-PR histories; drop the closed-truncation warning they make obsolete.

    Returns `(closed_issue_history, merged_pr_history)`; either may be None.

    No network call when offline, when GitHub was unavailable, or when the snapshot reuses cached GitHub
    data (live-server edits): those read the local cache only.
    """
    gh_data = state.get("ghData") or {}
    allow_network = (not offline) and (not reuse_cached) and bool(gh_data.get("available"))
    repo_slug = (cfg.data.get("repo") or {}).get("slug")
    if not repo_slug and allow_network:
        try:
            repo_slug = resolve_repo_slug(cfg)
        except (RuntimeError, ValueError):
            return None, None
    if not repo_slug:
        return None, None
    open_numbers = [t["number"] for t in state.get("tasks") or [] if str(t.get("state") or "").upper() != "CLOSED"]
    history_data = collect_closed_history(cfg, repo_slug, open_numbers, allow_network=allow_network, warnings=state["warnings"])
    if history_data:
        state["warnings"][:] = [w for w in state["warnings"] if not str(w).startswith(CLOSED_TRUNCATION_WARNING_PREFIX)]
    pr_history_data = collect_merged_pr_history(cfg, repo_slug, allow_network=allow_network, warnings=state["warnings"])
    return history_data, pr_history_data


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
    dash_cfg = cfg.data.get("dashboard") or {}
    stats_days = int(days if days is not None else (dash_cfg.get("statsDays") or 30))

    state = collect_project_state(
        cfg,
        offline=offline,
        fetch=fetch,
        project_override=project_override,
        cached_gh_data=cached_gh_data,
        gh_out=gh_out,
    )
    todos_data = collect_local_todos(cfg)
    metrics_data = collect_metrics(cfg, days=stats_days)

    history_data, pr_history_data = _collect_history_for_snapshot(cfg, state, offline=offline, reuse_cached=cached_gh_data is not None)
    history = (history_data or {}).get("issues") or []
    pr_history = (pr_history_data or {}).get("issues") or []

    tasks = state["tasks"]
    prs = state["prs"]
    specs_data = state["specs"]
    roadmap_data = state["roadmap"]
    scratch_tickets = state["scratchTickets"]
    triage_data = state["triage"]
    drift_data = state["drift"]
    wf_data = state["wayfinder"]
    worktrees = state["worktrees"]
    work_folders = state["workFolders"]
    autopilot_runs = state["autopilotRuns"]
    standalone_trails = state["standaloneTrails"]
    evidence_data = state["evidence"]
    gh_data = state["ghData"]
    sprint_cfg = state["sprintCfg"]
    proj = state["project"]
    current_sprint = proj["currentSprint"]
    seen_statuses = proj["statusOrder"]
    status_counts = state["statusCounts"]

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
        history=history,
        pr_history=pr_history,
    )

    return {
        "schemaVersion": 1,
        "generatedAt": state["generatedAt"],
        "project": {
            "title": dash_cfg.get("title") or proj["name"],
            "subtitle": dash_cfg.get("subtitle") or proj["slug"] or (cfg.main_checkout or cfg.cwd),
            "slug": proj["slug"],
            "defaultBranch": proj["defaultBranch"],
            "currentBranch": proj["currentBranch"],
            "headSha": proj["headSha"],
            "headShort": proj["headShort"],
            "checkout": proj["checkout"],
            "mainCheckout": proj["mainCheckout"],
            "hasTeamConfig": proj["hasTeamConfig"],
            "teamConfigPath": proj["teamConfigPath"],
            "outputPath": dash_cfg.get("outputPath") or ".work/dashboard.html",
            "sections": list(dash_cfg.get("sections") or ["overview", "timeline", "board", "specs", "workspace", "metrics"]),
            "boardEnabled": proj["boardEnabled"],
            "board": proj["board"],
            "currentSprint": current_sprint,
            "statusOrder": seen_statuses,
            "inProgressStatus": proj["inProgressStatus"],
            "offline": proj["offline"],
            "githubAvailable": proj["githubAvailable"],
            "githubLimits": proj["githubLimits"],
            "allowGitHubWrites": bool(dash_cfg.get("allowGitHubWrites", False)),
            "autonomyOn": proj["autonomyOn"],
            "autonomyOff": proj["autonomyOff"],
        },
        "warnings": state["warnings"],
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
        "epics": build_epics(tasks, history),
        "closedHistory": {
            "count": (history_data or {}).get("count", 0),
            "syncedAt": (history_data or {}).get("syncedAt"),
            "mode": (history_data or {}).get("mode"),
        } if history_data else None,
        "mergedPrHistory": {
            "count": (pr_history_data or {}).get("count", 0),
            "syncedAt": (pr_history_data or {}).get("syncedAt"),
            "mode": (pr_history_data or {}).get("mode"),
        } if pr_history_data else None,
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
