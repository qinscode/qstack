"""Lightweight, cached history of every closed issue and every merged PR for `qstack dashboard`.

The core fetch (`lib/project.collect_github`) loads only the `dashboard.closedIssueLimit` most
recently updated closed issues and the 50 most recently merged PRs with full detail. The Epics view
and the velocity chart need all of them, but only a few fields of each, so this module keeps them in
local caches (one file per kind and repository):

* the first run (or a run when the last full sweep is older than the kind's full-resync interval)
  pages through every closed issue with a small field set;
* every later run asks only for closed issues updated since the last sync (usually one page);
* closed issues resync in full daily (`CLOSED_ISSUE_FULL_RESYNC`) because linking a sub-issue to a
  closed parent changes neither issue's `updatedAt`, so only a full sweep sees the new link; merged
  PRs, which do not change after the merge, resync weekly (`MERGED_PR_FULL_RESYNC`);
* an issue that is open again is dropped from the issue cache (a merged PR never changes state);
* a failed GitHub call keeps the cached copy and reports one warning.

The caches live at `<mainCheckout>/<task.workDir>/dashboard-cache/` (gitignored work folder):
`closed-issues-<owner>__<repo>.json` and `merged-prs-<owner>__<repo>.json`.
"""

import datetime
import json
import os

from lib.common import run_cmd, write_atomic

CACHE_VERSION = 1
CLOSED_ISSUE_FULL_RESYNC = datetime.timedelta(days=1)
MERGED_PR_FULL_RESYNC = datetime.timedelta(days=7)
PAGE_SIZE = 100
# GitHub's maximum page size for a connection; also its limit of sub-issues per parent.
SUB_ISSUE_LIMIT = 100
# Overlap the incremental window so an issue updated during the previous sync is never missed.
SINCE_OVERLAP = datetime.timedelta(hours=1)

ISSUE_NODE_FIELDS = (
    "number title url createdAt closedAt updatedAt "
    "subIssuesSummary { total completed } "
    f"subIssues(first: {SUB_ISSUE_LIMIT}) {{ nodes {{ number title state }} }} "
    "parent { number }"
)
PR_NODE_FIELDS = "number title url createdAt mergedAt updatedAt"


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def cache_path(cfg, repo_slug, kind="closed-issues"):
    root = cfg.main_checkout or cfg.checkout or cfg.cwd
    work_dir = ((cfg.data.get("task") or {}).get("workDir")) or ".work"
    safe = repo_slug.replace("/", "__")
    return os.path.join(root, work_dir, "dashboard-cache", f"{kind}-{safe}.json")


def _load_cache(path, repo_slug):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != CACHE_VERSION or data.get("repo") != repo_slug:
        return None
    if not isinstance(data.get("issues"), dict):
        return None
    return data


def _normalize_pr(node):
    return {
        "number": int(node["number"]),
        "title": node.get("title") or "",
        "url": node.get("url") or "",
        "createdAt": node.get("createdAt"),
        "mergedAt": node.get("mergedAt"),
        "updatedAt": node.get("updatedAt"),
    }


def _normalize(node):
    sub = node.get("subIssuesSummary") or {}
    parent = node.get("parent") or {}
    return {
        "number": int(node["number"]),
        "title": node.get("title") or "",
        "url": node.get("url") or "",
        "createdAt": node.get("createdAt"),
        "closedAt": node.get("closedAt"),
        "updatedAt": node.get("updatedAt"),
        "subIssues": {"total": int(sub.get("total") or 0), "completed": int(sub.get("completed") or 0)},
        "subIssuesList": [
            {"number": int(s["number"]), "title": s.get("title") or "", "state": str(s.get("state") or "").upper()}
            for s in ((node.get("subIssues") or {}).get("nodes") or [])
            if isinstance(s, dict) and s.get("number")
        ],
        "parentNumber": parent.get("number") if isinstance(parent, dict) else None,
    }


def _run_page(cfg, argv):
    res = run_cmd(argv, cwd=cfg.cwd)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout or f"exit {res.returncode}").strip())
    try:
        payload = json.loads(res.stdout or "{}")
    except ValueError as err:
        raise RuntimeError(f"unreadable GraphQL response: {err}") from err
    if payload.get("errors"):
        raise RuntimeError(json.dumps(payload["errors"])[:300])
    return payload


def _fetch_closed(cfg, repo_slug, since=None):
    """Page through closed issues (all of them, or those updated at or after `since`). Raises RuntimeError."""
    owner, repo_name = repo_slug.split("/", 1)
    filter_arg = ", filterBy: {since: $since}" if since else ""
    var_defs = "$owner: String!, $repo: String!, $first: Int!, $after: String" + (", $since: DateTime!" if since else "")
    gql = (
        f"query({var_defs}) {{ repository(owner: $owner, name: $repo) {{ "
        f"issues(states: [CLOSED], first: $first, after: $after{filter_arg}, orderBy: {{field: UPDATED_AT, direction: DESC}}) {{ "
        f"pageInfo {{ hasNextPage endCursor }} nodes {{ {ISSUE_NODE_FIELDS} }} }} }} }}"
    )
    items = []
    cursor = None
    while True:
        argv = [
            "gh", "api", "graphql",
            "-f", f"query={gql}",
            "-f", f"owner={owner}",
            "-f", f"repo={repo_name}",
            "-F", f"first={PAGE_SIZE}",
        ]
        if since:
            argv.extend(["-f", f"since={since}"])
        if cursor is not None:
            argv.extend(["-f", f"after={cursor}"])
        conn = (((_run_page(cfg, argv).get("data") or {}).get("repository") or {}).get("issues")) or {}
        nodes = [n for n in (conn.get("nodes") or []) if isinstance(n, dict) and n.get("number")]
        items.extend(_normalize(n) for n in nodes)
        page = conn.get("pageInfo") or {}
        if not page.get("hasNextPage") or not page.get("endCursor") or not nodes:
            return items
        cursor = page["endCursor"]


def _fetch_merged_prs(cfg, repo_slug, since=None):
    """Page through merged PRs, newest update first. `pullRequests` has no `since` filter, so an
    incremental run stops at the first PR updated before `since`. Raises RuntimeError."""
    owner, repo_name = repo_slug.split("/", 1)
    gql = (
        "query($owner: String!, $repo: String!, $first: Int!, $after: String) { "
        "repository(owner: $owner, name: $repo) { "
        "pullRequests(states: [MERGED], first: $first, after: $after, orderBy: {field: UPDATED_AT, direction: DESC}) { "
        f"pageInfo {{ hasNextPage endCursor }} nodes {{ {PR_NODE_FIELDS} }} }} }} }}"
    )
    since_dt = _parse_iso(since) if since else None
    items = []
    cursor = None
    while True:
        argv = [
            "gh", "api", "graphql",
            "-f", f"query={gql}",
            "-f", f"owner={owner}",
            "-f", f"repo={repo_name}",
            "-F", f"first={PAGE_SIZE}",
        ]
        if cursor is not None:
            argv.extend(["-f", f"after={cursor}"])
        conn = (((_run_page(cfg, argv).get("data") or {}).get("repository") or {}).get("pullRequests")) or {}
        nodes = [n for n in (conn.get("nodes") or []) if isinstance(n, dict) and n.get("number")]
        for n in nodes:
            upd = _parse_iso(n.get("updatedAt"))
            if since_dt is not None and upd is not None and upd < since_dt:
                return items
            items.append(_normalize_pr(n))
        page = conn.get("pageInfo") or {}
        if not page.get("hasNextPage") or not page.get("endCursor") or not nodes:
            return items
        cursor = page["endCursor"]


def collect_closed_history(cfg, repo_slug, open_numbers, allow_network=True, warnings=None):
    """Return `{"issues": [...], "syncedAt", "mode", "count"}` or None when there is neither cache nor GitHub.

    `open_numbers` are issues known to be open now; they are removed from the cache (reopened issues).
    `mode` is `full`, `incremental`, `cache` (no network allowed) or `stale` (GitHub failed, cache kept).
    """
    return _sync_history(
        cfg, repo_slug, "closed-issues", _fetch_closed, "Closed-issue history",
        "Epics and velocity show recent issues only", CLOSED_ISSUE_FULL_RESYNC, drop_numbers=open_numbers,
        allow_network=allow_network, warnings=warnings,
    )


def collect_merged_pr_history(cfg, repo_slug, allow_network=True, warnings=None):
    """Return `{"issues": [<merged PR records>], "syncedAt", "mode", "count"}` or None; same rules as
    `collect_closed_history` (the list key is `issues` for both kinds)."""
    return _sync_history(
        cfg, repo_slug, "merged-prs", _fetch_merged_prs, "Merged-PR history",
        "velocity counts recent PRs only", MERGED_PR_FULL_RESYNC, drop_numbers=(),
        allow_network=allow_network, warnings=warnings,
    )


def _sync_history(cfg, repo_slug, kind, fetch, label, fallback_note, full_resync, drop_numbers, allow_network, warnings):
    warnings = warnings if warnings is not None else []
    if not repo_slug or "/" not in repo_slug:
        return None
    path = cache_path(cfg, repo_slug, kind)
    cache = _load_cache(path, repo_slug)
    now = _utc_now()
    mode = "cache"

    if allow_network:
        full_at = _parse_iso((cache or {}).get("fullSyncAt"))
        synced_at = _parse_iso((cache or {}).get("syncedAt"))
        need_full = cache is None or full_at is None or synced_at is None or (now - full_at) > full_resync
        try:
            if need_full:
                fetched = fetch(cfg, repo_slug)
                issues = {str(i["number"]): i for i in fetched}
                cache = {"version": CACHE_VERSION, "repo": repo_slug, "fullSyncAt": _iso(now), "issues": issues}
                mode = "full"
            else:
                fetched = fetch(cfg, repo_slug, since=_iso(synced_at - SINCE_OVERLAP))
                for i in fetched:
                    cache["issues"][str(i["number"])] = i
                mode = "incremental"
            cache["syncedAt"] = _iso(now)
        except RuntimeError as err:
            if cache is None:
                warnings.append(f"{label} unavailable ({str(err)[:160]}); {fallback_note}.")
                return None
            warnings.append(
                f"{label} sync failed ({str(err)[:160]}); using the cached copy from {cache.get('syncedAt')}."
            )
            mode = "stale"

    if cache is None:
        return None

    removed = False
    for num in drop_numbers or ():
        if cache["issues"].pop(str(num), None) is not None:
            removed = True

    if mode in ("full", "incremental") or removed:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            write_atomic(path, json.dumps(cache, separators=(",", ":"), sort_keys=True))
        except OSError as err:
            warnings.append(f"{label} cache not saved ({err}).")

    issues = sorted(cache["issues"].values(), key=lambda i: i["number"], reverse=True)
    return {"issues": issues, "syncedAt": cache.get("syncedAt"), "mode": mode, "count": len(issues)}
