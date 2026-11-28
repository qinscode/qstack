"""Deterministic project intelligence, coordination, and tiered portfolio autonomy CLI (`qstack pm`).

Subcommands:
  qstack pm brief      single-fetch unified portfolio snapshot (policy, status, graph, trace, next, reconcile, claims)
  qstack pm status     portfolio health, deterministic delivery risks, and backlog hygiene
  qstack pm graph      DAG dependency analysis (cycles, critical path, transitive unblock impact)
  qstack pm trace      end-to-end REQ -> AC -> Test -> Issue -> PR -> Evidence traceability
  qstack pm next       explainable, strictly gated, layered convergence-first next-task recommendations
  qstack pm reconcile  tiered drift audit (default read-only; --apply runs plan-bound safe-mechanical only)
  qstack pm claim      claim an issue with local TTL lease (+ optional GitHub read-back-verified sync)
  qstack pm heartbeat  extend an active local issue claim lease
  qstack pm release    release an active local issue claim lease
  qstack pm claims     inspect active local claims and active autopilot issue bindings
  qstack pm cycle      deterministic tiered autonomy control-plane step (observe -> gate -> reconcile -> dispatch)

Standard library only (Python 3.12+ isolated-mode safe). Computes derived state live from
Git, GitHub, Specs, and local evidence/event logs without duplicating workflow state;
ephemeral coordination leases live under `<git-common-dir>/qstack/pm/claims/`.
"""

import argparse
from collections import deque
import datetime
import hashlib
import json
import os
import re
import sys

from lib.autopilot import _list_runs as _list_autopilot_runs, resolve_autopilot_dir
from lib.board import resolve_repo_slug, update_board_item_fields
from lib.common import file_lock, git, parse_positive_int, read_json, run_cmd, utc_now_iso, write_atomic
from lib.config import PM_MODES, PM_MODE_RANK, load_trusted_team_config
from lib.events import compute_stats, emit_event, parse_iso_utc
from lib.project import (
    AC_REF_RE,
    DONE_STATUS_NAMES,
    _parse_iso_date,
    _resolve_triage_role_map,
    _safe_pct,
    collect_project_state,
    evidence_matches_issue,
    extract_latest_remote_claim,
    resolve_pm_setting,
    text_mentions_id,
)
from lib.worktree import apply_worktree_sweep, scan_worktrees

PM_APPROVAL_SIGNALS = frozenset({
    "hold_paths",
    "high_risk_paths",
    "dependency_cycle",
    "triage_conflict",
    "ready_for_human",
    "missing_spec",
    "wayfinder",
    "priority_tie",
    "truncated_graph",
    "verify_required_drift",
})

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


def resolve_effective_pm_policy(cfg, requested_mode=None):
    """Resolve effective PM autonomy policy capped by trusted team baseline (`origin/<default>:.claude/qstack.json`)."""
    try:
        trusted_data, policy_source = load_trusted_team_config(cfg, fetch=False)
        trusted_pm = trusted_data.get("pm") or {}
    except RuntimeError as err:
        return {
            "effectiveMode": "advisory",
            "requestedMode": requested_mode or "advisory",
            "personalMode": str((cfg.data.get("autonomy") or {}).get("pmMode") or "assisted").strip().lower(),
            "teamMaxMode": "advisory",
            "clamped": True,
            "policySource": f"fail-closed ({err})",
            "maxConcurrentTasks": 1,
            "maxTasksPerRun": 1,
            "budgetMinutes": 60,
            "claimTtlMinutes": 60,
            "autoReconcile": False,
            "p0PreemptsConvergence": False,
            "requireApprovalFor": sorted(PM_APPROVAL_SIGNALS),
        }

    team_max = str(trusted_pm.get("maxMode") or "assisted").strip().lower()
    if team_max not in PM_MODE_RANK:
        team_max = "advisory"
    personal_mode = str((cfg.data.get("autonomy") or {}).get("pmMode") or "assisted").strip().lower()
    if personal_mode not in PM_MODE_RANK:
        personal_mode = "assisted"
    if requested_mode is not None and str(requested_mode).strip():
        req_mode = str(requested_mode).strip().lower()
        if req_mode not in PM_MODE_RANK:
            raise ValueError(f"invalid PM mode {requested_mode!r}: must be one of {', '.join(PM_MODES)}")
    else:
        req_mode = personal_mode

    effective_mode = team_max if PM_MODE_RANK[req_mode] > PM_MODE_RANK[team_max] else req_mode
    raw_req_app = trusted_pm.get("requireApprovalFor")
    req_approval = [s for s in (raw_req_app if isinstance(raw_req_app, list) else []) if s in PM_APPROVAL_SIGNALS]

    def _pos_int(val, fallback):
        if isinstance(val, bool) or not isinstance(val, int) or val < 1:
            return fallback
        return val

    return {
        "effectiveMode": effective_mode,
        "requestedMode": req_mode,
        "personalMode": personal_mode,
        "teamMaxMode": team_max,
        "clamped": effective_mode != req_mode,
        "policySource": policy_source,
        "maxConcurrentTasks": _pos_int(trusted_pm.get("maxConcurrentTasks"), 1),
        "maxTasksPerRun": _pos_int(trusted_pm.get("maxTasksPerRun"), 5),
        "budgetMinutes": _pos_int(trusted_pm.get("budgetMinutes"), 120),
        "claimTtlMinutes": _pos_int(trusted_pm.get("claimTtlMinutes"), 60),
        "autoReconcile": bool(trusted_pm.get("autoReconcile", False)),
        "p0PreemptsConvergence": bool(trusted_pm.get("p0PreemptsConvergence", False)),
        "requireApprovalFor": req_approval,
    }


def resolve_pm_dir(cfg):
    """Return directory storing ephemeral PM coordination claims (`<git-common-dir>/qstack/pm`)."""
    env_dir = os.environ.get("QSTACK_PM_DIR", "").strip()
    if env_dir:
        return os.path.abspath(os.path.expanduser(env_dir))
    if cfg.common_dir:
        return os.path.join(cfg.common_dir, "qstack", "pm")
    return None


def _claims_dir(base_dir):
    return os.path.join(base_dir, "claims")


def _pm_lock(base_dir):
    return file_lock(os.path.join(base_dir, ".lock"))


def _claim_path(base_dir, issue_num):
    return os.path.join(_claims_dir(base_dir), f"issue-{int(issue_num)}.json")


def _default_agent_id(cfg):
    user = (os.environ.get("USER") or os.environ.get("USERNAME") or "agent").strip()
    wt_name = os.path.basename(cfg.checkout or cfg.cwd or "repo")
    return f"{user}@{wt_name}"


def _active_autopilot_issue_map(cfg, state=None):
    """Return `{issue_num: run_summary}` for all non-terminal autopilot runs with an issue number."""
    out = {}
    if isinstance(state, dict) and "autopilotRuns" in state:
        for r in (state.get("autopilotRuns") or []):
            if r.get("status") in ("running", "paused", "parked") and r.get("issue"):
                inum = int(r["issue"])
                out.setdefault(inum, {
                    "id": r.get("id"),
                    "status": r.get("status"),
                    "worktree": r.get("worktree"),
                    "branch": r.get("branch"),
                })
        return out
    ap_dir = resolve_autopilot_dir(cfg)
    if not ap_dir or not os.path.isdir(ap_dir):
        return out
    for data, _path in _list_autopilot_runs(ap_dir):
        if data.get("status") in ("running", "paused", "parked") and data.get("issue"):
            inum = int(data["issue"])
            out.setdefault(inum, {
                "id": data.get("id"),
                "status": data.get("status"),
                "worktree": data.get("worktree"),
                "branch": data.get("branch"),
            })
    return out


def list_pm_claims(cfg, *, include_expired=False, state=None, now_utc=None):
    """List ephemeral local PM task leases alongside active autopilot issue bindings."""
    now = now_utc or datetime.datetime.now(datetime.timezone.utc)
    base_dir = resolve_pm_dir(cfg)
    local_claims = []
    if base_dir:
        cdir = _claims_dir(base_dir)
        if os.path.isdir(cdir):
            for name in sorted(os.listdir(cdir)):
                if not name.endswith(".json"):
                    continue
                p = os.path.join(cdir, name)
                try:
                    rec = read_json(p)
                except (OSError, ValueError):
                    continue
                if not isinstance(rec, dict) or not rec.get("issue"):
                    continue
                exp_dt = parse_iso_utc(rec.get("expiresAt"))
                expired = exp_dt is None or exp_dt <= now
                item = dict(rec)
                item["expired"] = expired
                item["remainingMinutes"] = (
                    round(max(0.0, (exp_dt - now).total_seconds() / 60.0), 1) if exp_dt else 0.0
                )
                if include_expired or not expired:
                    local_claims.append(item)
    local_claims.sort(key=lambda c: int(c["issue"]))
    ap_map = _active_autopilot_issue_map(cfg, state=state)
    ap_bindings = [
        {"issue": inum, **info}
        for inum, info in sorted(ap_map.items())
    ]
    occupied_issues = sorted({
        *(int(c["issue"]) for c in local_claims if not c.get("expired")),
        *ap_map.keys(),
    })
    return {
        "claims": local_claims,
        "autopilotBindings": ap_bindings,
        "activeIssueNumbers": occupied_issues,
        "activeCount": len(occupied_issues),
    }


def _sync_github_claim(cfg, issue_num, claim, *, force=False):
    """Two-layer remote GitHub claim: check existing, assign + post lease comment, then read back to detect races."""
    repo_slug = resolve_repo_slug(cfg)
    viewer = _resolve_gh_login(cfg, offline=False)
    if not viewer:
        raise RuntimeError("could not determine authenticated GitHub login via `gh api user`")

    def _view_issue_claim_state():
        vres = run_cmd(
            ["gh", "issue", "view", "--repo", repo_slug, str(issue_num), "--json", "assignees,comments"],
            cwd=cfg.cwd,
        )
        if vres.returncode != 0:
            raise RuntimeError((vres.stderr or vres.stdout or f"exit {vres.returncode}").strip())
        vdata = json.loads(vres.stdout or "{}")
        assignees = [
            a.get("login")
            for a in (vdata.get("assignees") or [])
            if isinstance(a, dict) and a.get("login")
        ]
        comments = vdata.get("comments") or []
        return assignees, comments

    pre_assignees, pre_comments = _view_issue_claim_state()
    existing_remote = extract_latest_remote_claim(pre_comments)
    if not force:
        if existing_remote and existing_remote.get("agentId") != claim["agentId"]:
            raise RuntimeError(
                f"issue #{issue_num} already has an active remote claim by '{existing_remote['agentId']}' "
                f"(expires {existing_remote['expiresAt']})"
            )
        other_assignees = [a for a in pre_assignees if a.lower() != viewer.lower()]
        if other_assignees:
            raise RuntimeError(
                f"issue #{issue_num} is already assigned on GitHub to {', '.join(other_assignees)} (pass --force to override)"
            )

    if not any(a.lower() == viewer.lower() for a in pre_assignees):
        eres = run_cmd(
            ["gh", "issue", "edit", "--repo", repo_slug, str(issue_num), "--add-assignee", viewer],
            cwd=cfg.cwd,
        )
        if eres.returncode != 0:
            raise RuntimeError(f"failed to assign #{issue_num} on GitHub: {(eres.stderr or eres.stdout).strip()}")

    meta = {
        "issue": int(issue_num),
        "agentId": claim["agentId"],
        "viewer": viewer,
        "claimedAt": claim["claimedAt"],
        "expiresAt": claim["expiresAt"],
    }
    body = (
        f"<!-- pm:claim {json.dumps(meta, sort_keys=True, separators=(',', ':'))} -->\n"
        f"Claimed by `{claim['agentId']}` (@{viewer}) until `{claim['expiresAt']}`."
    )
    cres = run_cmd(
        ["gh", "issue", "comment", "--repo", repo_slug, str(issue_num), "--body", body],
        cwd=cfg.cwd,
    )
    if cres.returncode != 0:
        raise RuntimeError(f"failed to post remote claim comment on #{issue_num}: {(cres.stderr or cres.stdout).strip()}")

    # Read-back verification to catch concurrent remote races.
    post_assignees, post_comments = _view_issue_claim_state()
    winner = extract_latest_remote_claim(post_comments)
    if not force:
        if winner and winner.get("agentId") != claim["agentId"]:
            raise RuntimeError(
                f"concurrent remote claim detected on #{issue_num}: '{winner['agentId']}' won the lease "
                f"(claimedAt={winner['claimedAt']})"
            )
        other_post = [a for a in post_assignees if a.lower() != viewer.lower()]
        if other_post:
            raise RuntimeError(
                f"concurrent GitHub assignee detected on #{issue_num}: {', '.join(other_post)}"
            )
    return {"repo": repo_slug, "viewer": viewer, "verified": True}


def claim_issue(cfg, issue_num, *, agent_id=None, ttl_minutes=None, sync_github=False, force=False, state=None):
    """Acquire an ephemeral local lease for `issue_num` (and optionally read-back-verified GitHub claim)."""
    inum = int(issue_num)
    base_dir = resolve_pm_dir(cfg)
    if not base_dir:
        raise RuntimeError("not inside a git checkout; cannot store PM claims")
    policy = resolve_effective_pm_policy(cfg)
    ttl = int(ttl_minutes) if ttl_minutes is not None else policy["claimTtlMinutes"]
    if ttl < 1:
        raise ValueError("--ttl-minutes must be >= 1")
    max_conc = policy["maxConcurrentTasks"]
    aid = str(agent_id).strip() if agent_id and str(agent_id).strip() else _default_agent_id(cfg)
    cur_wt = cfg.checkout or cfg.cwd
    cur_wt_real = os.path.realpath(cur_wt) if cur_wt else ""
    branch = git("branch", "--show-current", cwd=cfg.cwd) or None

    now_dt = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    exp_iso = (now_dt + datetime.timedelta(minutes=ttl)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cpath = _claim_path(base_dir, inum)

    with _pm_lock(base_dir):
        current = list_pm_claims(cfg, include_expired=False, state=state, now_utc=now_dt)
        existing = next((c for c in current["claims"] if int(c["issue"]) == inum), None)
        if existing and not force:
            explicit_aid = bool(agent_id and str(agent_id).strip())
            if explicit_aid:
                same_owner = existing.get("agentId") == aid
            else:
                same_owner = (
                    existing.get("agentId") == aid
                    or (cur_wt_real and existing.get("worktree") and os.path.realpath(existing["worktree"]) == cur_wt_real)
                )
            if not same_owner:
                raise RuntimeError(
                    f"issue #{inum} is already claimed by '{existing.get('agentId')}' "
                    f"(worktree={existing.get('worktree')}, expires={existing.get('expiresAt')}); pass --force to override"
                )
        ap_bind = next((b for b in current["autopilotBindings"] if int(b["issue"]) == inum), None)
        if ap_bind and not force:
            ap_wt = os.path.realpath(ap_bind["worktree"]) if ap_bind.get("worktree") else ""
            if not cur_wt_real or not ap_wt or ap_wt != cur_wt_real:
                raise RuntimeError(
                    f"issue #{inum} is bound to active autopilot run '{ap_bind.get('id')}' in another worktree ({ap_bind.get('worktree')})"
                )

        already_counted = inum in current["activeIssueNumbers"]
        if not already_counted and not force and current["activeCount"] >= max_conc:
            active_list = ", ".join(f"#{x}" for x in current["activeIssueNumbers"])
            raise RuntimeError(
                f"maxConcurrentTasks ({max_conc}) reached (active: {active_list}); "
                "release/finish a task or pass --force"
            )

        prev_rev = int((existing or {}).get("revision") or 0)
        claim_obj = {
            "issue": inum,
            "agentId": aid,
            "worktree": cur_wt,
            "branch": branch,
            "pid": os.getpid(),
            "claimedAt": (existing or {}).get("claimedAt") or now_iso,
            "heartbeatAt": now_iso,
            "expiresAt": exp_iso,
            "ttlMinutes": ttl,
            "remoteSynced": bool((existing or {}).get("remoteSynced", False)),
            "revision": prev_rev + 1,
        }
        write_atomic(cpath, json.dumps(claim_obj, indent=2, ensure_ascii=False) + "\n")

    remote_info = None
    if sync_github:
        try:
            remote_info = _sync_github_claim(cfg, inum, claim_obj, force=force)
            with _pm_lock(base_dir):
                claim_obj["remoteSynced"] = True
                claim_obj["remoteViewer"] = remote_info["viewer"]
                claim_obj["revision"] += 1
                write_atomic(cpath, json.dumps(claim_obj, indent=2, ensure_ascii=False) + "\n")
        except Exception:
            with _pm_lock(base_dir):
                try:
                    if os.path.isfile(cpath):
                        os.unlink(cpath)
                except OSError:
                    pass
            raise

    emit_event(cfg, "pm.claim", {
        "issue": inum,
        "agentId": aid,
        "ttlMinutes": ttl,
        "remoteSynced": claim_obj["remoteSynced"],
    })
    return {"claim": claim_obj, "remote": remote_info, "policySource": policy["policySource"]}


def heartbeat_issue_claim(cfg, issue_num, *, agent_id=None, ttl_minutes=None, quiet_missing=False):
    """Extend the TTL lease of an existing local PM claim for `issue_num`."""
    inum = int(issue_num)
    base_dir = resolve_pm_dir(cfg)
    if not base_dir:
        if quiet_missing:
            return None
        raise RuntimeError("not inside a git checkout; cannot locate PM claims")
    cpath = _claim_path(base_dir, inum)
    cur_wt_real = os.path.realpath(cfg.checkout or cfg.cwd) if (cfg.checkout or cfg.cwd) else ""

    with _pm_lock(base_dir):
        if not os.path.isfile(cpath):
            if quiet_missing:
                return None
            raise RuntimeError(f"no active local PM claim found for issue #{inum}")
        claim = read_json(cpath)
        if agent_id and str(agent_id).strip() and claim.get("agentId") != str(agent_id).strip():
            raise RuntimeError(
                f"issue #{inum} claim belongs to '{claim.get('agentId')}', not '{str(agent_id).strip()}'"
            )
        if not agent_id and cur_wt_real and claim.get("worktree") and os.path.realpath(claim["worktree"]) != cur_wt_real:
            if quiet_missing:
                return None
            raise RuntimeError(
                f"issue #{inum} claim belongs to worktree {claim.get('worktree')}; pass --agent-id to heartbeat across worktrees"
            )
        ttl = int(ttl_minutes) if ttl_minutes is not None else int(claim.get("ttlMinutes") or 60)
        if ttl < 1:
            raise ValueError("--ttl-minutes must be >= 1")
        now_dt = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
        claim["heartbeatAt"] = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        claim["expiresAt"] = (now_dt + datetime.timedelta(minutes=ttl)).strftime("%Y-%m-%dT%H:%M:%SZ")
        claim["ttlMinutes"] = ttl
        claim["revision"] = int(claim.get("revision") or 0) + 1
        write_atomic(cpath, json.dumps(claim, indent=2, ensure_ascii=False) + "\n")
        return claim


def release_issue_claim(cfg, issue_num, *, agent_id=None, worktree_override=None, force=False, quiet_missing=False):
    """Release an active local PM claim lease for `issue_num`."""
    inum = int(issue_num)
    base_dir = resolve_pm_dir(cfg)
    if not base_dir:
        if quiet_missing:
            return None
        raise RuntimeError("not inside a git checkout; cannot locate PM claims")
    cpath = _claim_path(base_dir, inum)
    check_wt = worktree_override or cfg.checkout or cfg.cwd
    cur_wt_real = os.path.realpath(check_wt) if check_wt else ""

    with _pm_lock(base_dir):
        if not os.path.isfile(cpath):
            if quiet_missing:
                return None
            raise RuntimeError(f"no local PM claim found for issue #{inum}")
        claim = read_json(cpath)
        if not force:
            if agent_id and str(agent_id).strip() and claim.get("agentId") != str(agent_id).strip():
                raise RuntimeError(
                    f"issue #{inum} claim belongs to '{claim.get('agentId')}', not '{str(agent_id).strip()}' (pass --force to override)"
                )
            if not agent_id and cur_wt_real and claim.get("worktree") and os.path.realpath(claim["worktree"]) != cur_wt_real:
                if quiet_missing:
                    return None
                raise RuntimeError(
                    f"issue #{inum} claim belongs to worktree {claim.get('worktree')} (pass --agent-id or --force to release)"
                )
        os.unlink(cpath)

    emit_event(cfg, "pm.release", {"issue": inum, "agentId": claim.get("agentId")})
    return claim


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
    """Iterative Tarjan SCC algorithm returning list of sorted SCC node lists."""
    index = 0
    indices = {}
    lowlink = {}
    stack = []
    on_stack = set()
    sccs = []

    for root in sorted(nodes):
        if root in indices:
            continue
        call_stack = [(root, sorted(downstream.get(root, ())), 0)]
        indices[root] = index
        lowlink[root] = index
        index += 1
        stack.append(root)
        on_stack.add(root)
        while call_stack:
            v, neighbors, pos = call_stack[-1]
            if pos < len(neighbors):
                w = neighbors[pos]
                call_stack[-1] = (v, neighbors, pos + 1)
                if w not in indices:
                    indices[w] = index
                    lowlink[w] = index
                    index += 1
                    stack.append(w)
                    on_stack.add(w)
                    call_stack.append((w, sorted(downstream.get(w, ())), 0))
                elif w in on_stack:
                    lowlink[v] = min(lowlink[v], indices[w])
            else:
                call_stack.pop()
                if call_stack:
                    parent = call_stack[-1][0]
                    lowlink[parent] = min(lowlink[parent], lowlink[v])
                if lowlink[v] == indices[v]:
                    comp = []
                    while True:
                        w = stack.pop()
                        on_stack.remove(w)
                        comp.append(w)
                        if w == v:
                            break
                    sccs.append(sorted(comp))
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
                bstate = str(b.get("state") or "OPEN").upper()
                if bstate == "UNKNOWN":
                    anomalies.append({
                        "category": "truncated_unknown_blocker",
                        "severity": "low",
                        "issueNumber": num,
                        "blockerNumber": bnum,
                        "detail": f"Issue #{num} references blocker #{bnum}, whose state is unknown due to GitHub issue truncation.",
                    })
                elif bstate != "CLOSED":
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
    estimated_count = sum(
        1
        for n in dag_nodes
        if isinstance(active_by_num[n].get("projectEstimate"), (int, float))
        and active_by_num[n]["projectEstimate"] > 0
    )
    unestimated_count = len(dag_nodes) - estimated_count
    has_estimates = estimated_count > 0
    if not has_estimates:
        weight_basis = "count"
    elif unestimated_count == 0:
        weight_basis = "estimate"
    else:
        weight_basis = "mixed"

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

    gh_limits = (state.get("project") or {}).get("githubLimits") or {}
    graph_truncated = any(bool((m or {}).get("truncated")) for m in gh_limits.values())

    return {
        "includeClosed": bool(include_closed),
        "truncated": graph_truncated,
        "githubLimits": gh_limits,
        "nodeCount": len(nodes_out),
        "edgeCount": len(edges),
        "hasCycles": bool(cycles),
        "cycles": cycles,
        "criticalPath": {
            "weightBasis": weight_basis,
            "estimatedNodes": estimated_count,
            "unestimatedNodes": unestimated_count,
            "defaultWeight": 1.0,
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
    evidence_obj = state.get("evidence") or {}
    evidence_records = evidence_obj.get("records")
    if evidence_records is None:
        evidence_records = evidence_obj.get("recent") or []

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
        issue_truly_closed = bool(task and task.get("issueClosed", str(task.get("state") or "").upper() == "CLOSED"))
        issue_completed = bool(task and task.get("completed"))

        # Collect evidence records referencing this issue or req (via rec['issue'] or exact token boundary).
        item_evidence = []
        for rec in evidence_records:
            if evidence_matches_issue(rec, issue_num=issue_num, req_id=req_id):
                summ = str(rec.get("summary") or "")
                rec_source = str(rec.get("source") or "manual")
                item_evidence.append({
                    "kind": rec.get("kind"),
                    "status": rec.get("status"),
                    "source": rec_source,
                    "sha": str(rec.get("sha") or "")[:12],
                    "dirty": bool(rec.get("dirty")),
                    "verifiedByTool": rec_source == "verify",
                    "summary": summ[:160],
                })
        has_clean_pass_evidence = any(
            e.get("status") == "pass" and not e.get("dirty")
            for e in item_evidence
        )
        has_tool_verified_pass = any(
            e.get("verifiedByTool")
            and e.get("status") == "pass"
            and not e.get("dirty")
            and e.get("kind") != "review"
            for e in item_evidence
        )
        has_green_pr_ci = any(
            p.get("state") in ("OPEN", "MERGED") and (p.get("checks") or {}).get("state") == "pass"
            for p in linked_prs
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
                p_ac_refs = p.get("acRefs") or []
                if ac["explicitAcId"] and any(text_mentions_id(r, ac_id) for r in p_ac_refs):
                    pr_hits.append(p["number"])

            ev_hits = [
                f"{e['kind']}@{e['sha']}"
                for e in item_evidence
                if ac["explicitAcId"] and text_mentions_id(e["summary"], ac_id)
            ]

            if issue_truly_closed and ac["checked"] is False:
                cov = "unchecked-closed-drift"
                gaps.append({
                    "kind": "unchecked_closed_ac",
                    "severity": "high",
                    "ref": req_id or f"#{issue_num}",
                    "issueNumber": issue_num,
                    "acId": ac_id,
                    "detail": f"{req_id or f'#{issue_num}'} {ac_id} is unchecked while issue #{issue_num} is CLOSED.",
                })
            elif test_hits and (has_tool_verified_pass or has_green_pr_ci):
                cov = "verified"
            elif test_hits:
                cov = "test-linked"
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
                        "severity": "medium" if (linked_prs or issue_truly_closed) else "low",
                        "ref": req_id or f"#{issue_num}",
                        "issueNumber": issue_num,
                        "acId": ac_id,
                        "detail": f"{req_id or f'#{issue_num}'} {ac_id} has no matching test reference in repository tests.",
                    })

            traced_acs.append({
                "acId": ac_id,
                "text": ac["text"],
                "checked": ac["checked"],
                "declared": bool(ac["checked"] is True),
                "delivered": bool(merged_prs),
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
        tested_n = sum(1 for a in traced_acs if a["coverageStatus"] in ("verified", "test-linked"))
        verified_n = sum(1 for a in traced_acs if a["coverageStatus"] == "verified")
        items.append({
            "reqId": req_id,
            "reqPath": req_doc["path"] if req_doc else None,
            "issueNumber": issue_num,
            "title": (task["title"] if task else req_doc["title"]),
            "status": (task["boardStatus"] if task else req_doc["status"]),
            "completed": issue_completed or (bool(req_doc) and req_doc.get("status") == "completed"),
            "verifyPending": bool((task and task.get("verifyPending")) or (req_doc and req_doc.get("verifyPending"))),
            "prs": [{"number": p["number"], "state": p["state"], "checks": p["checks"]["state"]} for p in linked_prs],
            "evidenceCount": len(item_evidence),
            "toolVerifiedPass": has_tool_verified_pass,
            "acTotal": ac_total,
            "acTested": tested_n,
            "acVerified": verified_n,
            "testCoveragePct": _safe_pct(tested_n, ac_total),
            "verifiedCoveragePct": _safe_pct(verified_n, ac_total),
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
    test_linked_acs = sum(1 for a in all_acs if a["coverageStatus"] == "test-linked")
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
            "testLinkedAcs": test_linked_acs,
            "testedAcs": test_linked_acs,
            "prOnlyAcs": pr_only_acs,
            "untestedAcs": untested_acs,
            "uncheckedClosedAcs": unchecked_closed_acs,
            "testCoveragePct": _safe_pct(verified_acs + test_linked_acs, total_acs),
            "verifiedCoveragePct": _safe_pct(verified_acs, total_acs),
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


def _recommend_route(task, graph_node, role_map=None):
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
        return {"skill": "qstack:execute-plan", "command": f"/qstack:execute-plan #{num}", "why": "multi-ticket spec with open sub-issues"}
    labels_low = {lb["name"].strip().lower() for lb in (task.get("labels") or []) if lb.get("name")}
    triage_labels = role_map.get("needs_triage", {"needs-triage", "triage"}) if role_map else {"needs-triage", "triage"}
    info_labels = role_map.get("needs_info", {"needs-info", "more-info", "awaiting-info"}) if role_map else {"needs-info", "more-info", "awaiting-info"}
    agent_labels = role_map.get("ready_for_agent", {"ready-for-agent", "agent-ready"}) if role_map else {"ready-for-agent", "agent-ready"}
    if (labels_low & triage_labels) or ((labels_low & info_labels) and task.get("reporterReplied")):
        return {"skill": "qstack:triage", "command": f"/qstack:triage #{num}", "why": "issue requires triage before implementation"}
    if labels_low & agent_labels:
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
    include_claimed=False,
    agent_id=None,
    policy=None,
    claims_info=None,
    offline=False,
):
    """Compute deterministic, strictly gated and layered convergence-first next-task recommendations."""
    tasks = state.get("tasks") or []
    prs = state.get("prs") or []
    triage = state.get("triage") or {}
    role_map = _resolve_triage_role_map(cfg)
    eff_policy = policy if policy is not None else resolve_effective_pm_policy(cfg)
    p0_preempts = bool(eff_policy.get("p0PreemptsConvergence", False))
    raw_stale = resolve_pm_setting(cfg, "staleInProgressDays", 7)
    stale_days = int(raw_stale) if raw_stale is not None else 7
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    today = now_utc.date()

    node_by_num = {n["number"]: n for n in (graph.get("nodes") or [])}
    ready_agent_nums = {e["number"] for e in (triage.get("readyForAgent") or [])}
    ready_human_nums = {e["number"] for e in (triage.get("readyForHuman") or [])}
    conflict_by_num = {e["number"]: e for e in (triage.get("conflicts") or [])}
    wontfix_nums = {e["number"] for e in (triage.get("wontfix") or [])}
    needs_info_waiting_nums = {e["number"] for e in (triage.get("needsInfoWaiting") or [])}

    cur_wt_real = os.path.realpath(cfg.checkout or cfg.cwd) if (cfg.checkout or cfg.cwd) else ""
    cur_agent = str(agent_id).strip() if agent_id and str(agent_id).strip() else None
    local_claims_data = claims_info if claims_info is not None else list_pm_claims(cfg, include_expired=False, state=state, now_utc=now_utc)
    local_claim_by_issue = {int(c["issue"]): c for c in (local_claims_data.get("claims") or []) if not c.get("expired")}
    active_autopilot_by_issue = {}
    for run in (state.get("autopilotRuns") or []):
        if run.get("status") in ("running", "paused", "parked") and run.get("issue"):
            inum = int(run["issue"])
            if inum not in active_autopilot_by_issue:
                active_autopilot_by_issue[inum] = run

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
    excluded = []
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

    for p in prs:
        if p.get("state") != "OPEN":
            continue
        if p.get("heldPaths"):
            escalations.append({
                "kind": "pr_hold_path",
                "severity": "high",
                "prNumber": p["number"],
                "title": f"PR #{p['number']} ({p['title']}) touches trusted merge.holdPaths",
                "reason": "Touches held path(s): " + ", ".join(p["heldPaths"][:5]),
                "paths": p["heldPaths"],
            })
        if p.get("highRiskPaths"):
            escalations.append({
                "kind": "pr_high_risk_path",
                "severity": "high",
                "prNumber": p["number"],
                "title": f"PR #{p['number']} ({p['title']}) touches trusted merge.highRiskPaths",
                "reason": "Touches high-risk path(s): " + ", ".join(p["highRiskPaths"][:5]),
                "paths": p["highRiskPaths"],
            })

    human_labels = role_map.get("ready_for_human", {"ready-for-human", "needs-human"})

    for t in tasks:
        if t.get("completed") or t.get("issueClosed"):
            continue
        num = t["number"]
        gnode = node_by_num.get(num) or {}
        labels_low = {lb["name"].strip().lower() for lb in (t.get("labels") or []) if lb.get("name")}

        if t.get("isWayfinder"):
            if not gnode.get("isBlocked") and not gnode.get("inCycle") and not t.get("assignees"):
                decision_frontier.append({
                    "number": num,
                    "title": t["title"],
                    "url": t["url"],
                    "recommendedRoute": {"skill": "qstack:wayfinder", "command": f"/qstack:wayfinder #{num}"},
                })
            continue

        # Strict pre-scoring Eligibility Gate:
        # 1. Conflicting triage state labels -> escalate, never recommend.
        if num in conflict_by_num:
            states_str = ", ".join(conflict_by_num[num].get("states") or [])
            escalations.append({
                "kind": "triage_label_conflict",
                "severity": "high",
                "issueNumber": num,
                "title": f"#{num} {t['title']}",
                "reason": f"Conflicting triage state labels ({states_str}); resolve via `/qstack:triage #{num}` first.",
            })
            excluded.append({"number": num, "title": t["title"], "reason": "triage_label_conflict"})
            continue

        # 2. Explicitly rejected / won't fix -> exclude.
        if num in wontfix_nums or (labels_low & role_map.get("wontfix", set())):
            excluded.append({"number": num, "title": t["title"], "reason": "wontfix"})
            continue

        # 3. Waiting on reporter reply (`needs-info` without reply) -> exclude.
        if num in needs_info_waiting_nums:
            excluded.append({"number": num, "title": t["title"], "reason": "waiting_for_reporter"})
            continue

        # 4. Human-only issues -> escalate.
        if num in ready_human_nums or (labels_low & human_labels):
            escalations.append({
                "kind": "ready_for_human",
                "severity": "medium",
                "issueNumber": num,
                "title": f"#{num} {t['title']}",
                "reason": "Marked ready-for-human / needs-human; requires developer action.",
            })
            continue

        # 5. Blocked or cyclic issues -> blocked list.
        if gnode.get("inCycle") or gnode.get("isBlocked") or t.get("isBlocked"):
            blocked.append({
                "number": num,
                "title": t["title"],
                "inCycle": bool(gnode.get("inCycle")),
                "blockedBy": gnode.get("blockedBy") or [b["number"] for b in (t.get("openBlockers") or [])],
                "unblocksTransitive": int(gnode.get("unblocksTransitive") or 0),
            })
            continue

        # 6. Active autopilot run bound to a different worktree -> exclude to prevent concurrent duplicate pickup.
        ap_run = active_autopilot_by_issue.get(num)
        if ap_run is not None and not include_claimed:
            ap_wt_raw = ap_run.get("worktree") or (t.get("worktree") or {}).get("path") or ""
            ap_wt_real = os.path.realpath(ap_wt_raw) if ap_wt_raw else ""
            if not cur_wt_real or not ap_wt_real or ap_wt_real != cur_wt_real:
                excluded.append({
                    "number": num,
                    "title": t["title"],
                    "reason": "active_autopilot_run",
                    "runId": ap_run.get("id"),
                    "runStatus": ap_run.get("status"),
                })
                continue

        # 7. Active local or remote PM claim held by another agent/worktree -> exclude unless --include-claimed.
        local_cl = local_claim_by_issue.get(num)
        remote_cl = t.get("remoteClaim")
        if not include_claimed:
            if local_cl is not None:
                cl_wt_real = os.path.realpath(local_cl["worktree"]) if local_cl.get("worktree") else ""
                owned_local = (
                    (cur_agent is not None and local_cl.get("agentId") == cur_agent)
                    or (cur_agent is None and cur_wt_real and cl_wt_real and cl_wt_real == cur_wt_real)
                )
                if not owned_local:
                    excluded.append({
                        "number": num,
                        "title": t["title"],
                        "reason": "claimed_by_other_agent",
                        "claimedBy": local_cl.get("agentId"),
                        "expiresAt": local_cl.get("expiresAt"),
                    })
                    continue
            elif isinstance(remote_cl, dict) and remote_cl.get("agentId"):
                owned_remote = cur_agent is not None and remote_cl.get("agentId") == cur_agent
                if not owned_remote:
                    excluded.append({
                        "number": num,
                        "title": t["title"],
                        "reason": "claimed_by_other_agent",
                        "claimedBy": remote_cl.get("agentId"),
                        "expiresAt": remote_cl.get("expiresAt"),
                        "source": "github-comment",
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

        # Tier 0: Stop-the-bleeding / convergence first (strictly outranks lower tiers).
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

        # Tier 1/2 scoring signals: Explicit human priority & deadlines.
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

        # Dependency leverage.
        if gnode.get("onCriticalPath") and int((graph.get("criticalPath") or {}).get("length") or 0) > 1:
            signals["onCriticalPath"] = 40
            reasons.append("on open dependency critical path")
        unblocks_t = int(gnode.get("unblocksTransitive") or 0)
        if unblocks_t > 0:
            pts = min(50, unblocks_t * 15)
            signals["unblocksTransitive"] = pts
            reasons.append(f"unblocks {unblocks_t} downstream open issue(s)")

        # Readiness & anti-starvation.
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

        is_convergence = any(k in signals for k in ("prConflict", "prCiFail", "verifyPending", "staleInProgress")) or (
            p0_preempts and prio == "P0"
        )
        is_active_wip = "activeInProgress" in signals
        rank_tier = 0 if is_convergence else (1 if is_active_wip else 2)
        rank_tier_name = ("convergence", "active-wip", "frontier")[rank_tier]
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
            "hasSpecOrAc": "hasSpecOrAc" in signals,
            "rankTier": rank_tier,
            "rankTierName": rank_tier_name,
            "score": total_score,
            "signals": signals,
            "reasons": reasons or ["open unblocked frontier task"],
            "recommendedRoute": _recommend_route(t, gnode, role_map=role_map),
        })

    candidates.sort(key=lambda c: (c["rankTier"], -c["score"], c["number"]))
    blocked.sort(key=lambda b: (-int(b["inCycle"]), -b["unblocksTransitive"], b["number"]))

    return {
        "limit": limit,
        "assigneeFilter": resolved_assignee,
        "totalActionable": len(candidates),
        "candidates": candidates[:limit],
        "blockedCount": len(blocked),
        "blocked": blocked[:10],
        "excludedCount": len(excluded),
        "excluded": excluded[:20],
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
    raw_bl = resolve_pm_setting(cfg, "staleBacklogDays", 30)
    stale_backlog_days = int(raw_bl) if raw_bl is not None else 30
    raw_ip = resolve_pm_setting(cfg, "staleInProgressDays", 7)
    stale_ip_days = int(raw_ip) if raw_ip is not None else 7

    open_tasks = [t for t in tasks if not t.get("completed")]
    delivery_open = [t for t in open_tasks if not t.get("isWayfinder")]
    open_prs = [p for p in prs if p.get("state") == "OPEN"]
    conflict_prs = [p for p in open_prs if str(p.get("mergeable") or "").upper() == "CONFLICTING"]
    failing_prs = [p for p in open_prs if (p.get("checks") or {}).get("state") == "fail"]
    hold_prs = [p for p in open_prs if p.get("heldPaths")]
    high_risk_prs = [p for p in open_prs if p.get("highRiskPaths")]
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
    for p in hold_prs:
        risks.append({
            "severity": "high",
            "kind": "pr_hold_path",
            "title": f"PR #{p['number']} ({p['title']}) touches trusted merge.holdPaths",
            "evidence": ", ".join(p["heldPaths"][:3]),
        })
    for p in high_risk_prs:
        risks.append({
            "severity": "high",
            "kind": "pr_high_risk_path",
            "title": f"PR #{p['number']} ({p['title']}) touches trusted merge.highRiskPaths",
            "evidence": ", ".join(p["highRiskPaths"][:3]),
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
            "acVerifiedCoveragePct": (trace.get("summary") or {}).get("verifiedCoveragePct"),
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

    # 4b. Open PRs touching trusted merge.holdPaths / merge.highRiskPaths (escalate-human).
    for p in (state.get("prs") or []):
        if p.get("state") != "OPEN":
            continue
        if p.get("heldPaths"):
            add_item(
                "escalate-human",
                "high",
                "pr_hold_path",
                f"PR #{p['number']} touches trusted merge.holdPaths ({', '.join(p['heldPaths'][:3])})",
                "Held paths require explicit human review and merge.",
                ref=f"PR#{p['number']}",
                cli_hint=f"qstack hold-check {p['number']}",
            )
        if p.get("highRiskPaths"):
            add_item(
                "escalate-human",
                "high",
                "pr_high_risk_path",
                f"PR #{p['number']} touches trusted merge.highRiskPaths ({', '.join(p['highRiskPaths'][:3])})",
                "High-risk paths require human review or populated self-approval record.",
                ref=f"PR#{p['number']}",
                cli_hint=f"qstack merge-watch {p['number']} --no-merge",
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
    safe_sig = [
        {
            "actionKind": x.get("actionKind"),
            "category": x.get("category"),
            "issueNumber": x.get("issueNumber"),
            "path": os.path.realpath(x["meta"]["path"]) if x.get("meta", {}).get("path") else None,
            "branch": x.get("meta", {}).get("branch"),
        }
        for x in items
        if x["tier"] == "safe-mechanical"
    ]
    safe_sig.sort(key=lambda s: (s["actionKind"] or "", s["category"] or "", s["issueNumber"] or 0, s["path"] or ""))
    plan_digest = hashlib.sha256(json.dumps(safe_sig, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    return {
        "planDigest": plan_digest,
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

    # 2. Guarded worktree sweep strictly scoped to planned REMOVABLE worktree paths.
    if wt_items:
        planned_wt_by_path = {}
        for it in wt_items:
            p = (it.get("meta") or {}).get("path")
            if p:
                planned_wt_by_path[os.path.realpath(p)] = it
        try:
            live_entries = scan_worktrees(cfg, fetch=False, worktree_cfg=trusted_data["worktree"])
            live_by_path = {os.path.realpath(e["path"]): e for e in live_entries if e.get("path")}
            scoped_entries = []
            for real_p, plan_item in planned_wt_by_path.items():
                live_e = live_by_path.get(real_p)
                if live_e is None:
                    skipped.append({
                        "id": plan_item["id"],
                        "category": "removable_worktree",
                        "reason": f"planned worktree no longer present: {(plan_item.get('meta') or {}).get('path')}",
                    })
                elif live_e.get("status") != "REMOVABLE":
                    why = "; ".join(live_e.get("reasons") or []) or str(live_e.get("status"))
                    skipped.append({
                        "id": plan_item["id"],
                        "category": "removable_worktree",
                        "reason": f"planned worktree is no longer REMOVABLE ({why})",
                    })
                else:
                    scoped_entries.append(live_e)
            if scoped_entries:
                sweep_res = apply_worktree_sweep(cfg, scoped_entries, worktree_cfg=trusted_data["worktree"])
                for rem in sweep_res["removed"]:
                    pit = planned_wt_by_path.get(os.path.realpath(rem["path"]))
                    applied.append({
                        "id": pit["id"] if pit else "worktree-sweep",
                        "category": "removable_worktree",
                        "detail": f"Removed clean merged worktree `{rem['path']}` (branch={rem.get('branch') or 'detached'})",
                    })
                for err_item in sweep_res["failed"]:
                    pit = planned_wt_by_path.get(os.path.realpath(err_item["path"]))
                    failed.append({
                        "id": pit["id"] if pit else "worktree-sweep",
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
    trunc_tag = " [TRUNCATED]" if payload.get("truncated") else ""
    print(f"Dependency graph: {payload['nodeCount']} node(s), {payload['edgeCount']} edge(s), cycles={len(payload['cycles'])}{trunc_tag}")
    if payload["cycles"]:
        print("\nCycles (ESCALATE):")
        for c in payload["cycles"]:
            print(f"  - {c['display']}")
    if cp["nodes"]:
        chain = " -> ".join(f"#{n['number']}" for n in cp["nodes"])
        mixed_note = (
            f"; {cp['unestimatedNodes']}/{cp['estimatedNodes'] + cp['unestimatedNodes']} node(s) defaulted to {cp['defaultWeight']}"
            if cp.get("weightBasis") == "mixed"
            else ""
        )
        print(f"\nCritical path ({cp['length']} node(s), weight={cp['totalWeight']} by {cp['weightBasis']}{mixed_note}):")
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
    vcov = f"{s['verifiedCoveragePct']}%" if s.get("verifiedCoveragePct") is not None else "n/a"
    print(
        f"Traceability: {s['tracedItems']} item(s), {s['totalAcs']} AC(s) "
        f"(verified={s['verifiedAcs']}, test-linked={s.get('testLinkedAcs', s['testedAcs'])}, pr-only={s['prOnlyAcs']}, "
        f"untested={s['untestedAcs']}, unchecked-closed={s['uncheckedClosedAcs']}, testLinkCoverage={cov}, verifiedCoverage={vcov}; "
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
        tier_tag = f"tier={c['rankTierName']}, " if c.get("rankTierName") else ""
        print(f"  {idx}. #{c['number']} {prio}{c['title']} ({tier_tag}score={c['score']}, bucket={c['bucket']})")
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
    digest = f" [planDigest={plan['planDigest']}]" if plan.get("planDigest") else ""
    print(
        f"Reconcile audit: {plan['total']} item(s){digest} "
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


def build_pm_brief(
    cfg,
    *,
    limit=5,
    days=30,
    assignee=None,
    include_in_progress=True,
    include_claimed=False,
    agent_id=None,
    offline=False,
    project_override=None,
    requested_mode=None,
    state=None,
):
    """Build a single-fetch unified portfolio brief (policy, status, graph, trace, next, reconcile, claims)."""
    policy = resolve_effective_pm_policy(cfg, requested_mode=requested_mode)
    proj_state = state if state is not None else collect_project_state(
        cfg, offline=offline, project_override=project_override
    )
    claims = list_pm_claims(cfg, include_expired=False, state=proj_state)
    graph = build_dependency_graph(proj_state, include_closed=False)
    trace = build_traceability_matrix(cfg, proj_state)
    status = build_pm_status(cfg, proj_state, graph, trace, days=days)
    nxt = compute_next_recommendations(
        cfg,
        proj_state,
        graph,
        limit=limit,
        assignee=assignee,
        include_in_progress=include_in_progress,
        include_claimed=include_claimed,
        agent_id=agent_id,
        policy=policy,
        claims_info=claims,
        offline=offline,
    )
    reconcile = build_reconcile_plan(cfg, proj_state, graph, trace)
    return {
        "generatedAt": proj_state["generatedAt"],
        "policy": policy,
        "status": status,
        "graph": graph,
        "trace": trace,
        "next": nxt,
        "reconcile": reconcile,
        "claims": claims,
    }


def run_pm_cycle(
    cfg,
    *,
    requested_mode=None,
    agent_id=None,
    limit=5,
    days=30,
    assignee=None,
    apply_reconcile=False,
    claim_selected=False,
    sync_github=False,
    offline=False,
    project_override=None,
):
    """Deterministic PM control-plane cycle: observe -> gate -> guarded reconcile -> capacity-bounded dispatch plan."""
    policy = resolve_effective_pm_policy(cfg, requested_mode=requested_mode)
    eff_mode = policy["effectiveMode"]
    req_app = set(policy.get("requireApprovalFor") or [])

    state = collect_project_state(cfg, offline=offline, project_override=project_override)
    brief = build_pm_brief(
        cfg,
        limit=limit,
        days=days,
        assignee=assignee,
        include_in_progress=True,
        include_claimed=False,
        agent_id=agent_id,
        offline=offline,
        project_override=project_override,
        requested_mode=requested_mode,
        state=state,
    )
    graph = brief["graph"]
    nxt = brief["next"]
    reconcile_plan = brief["reconcile"]
    claims = brief["claims"]
    tasks_by_num = {t["number"]: t for t in (state.get("tasks") or [])}

    # Optional guarded safe-mechanical reconciliation.
    reconcile_apply = None
    reconcile_skipped_reason = None
    if apply_reconcile:
        if eff_mode == "advisory":
            reconcile_skipped_reason = "effective mode 'advisory' forbids mutations"
        elif eff_mode in ("supervised", "autonomous") and not policy["autoReconcile"]:
            reconcile_skipped_reason = "trusted pm.autoReconcile is false"
        else:
            reconcile_apply = apply_reconcile_plan(
                cfg, state, reconcile_plan, project_override=project_override
            )

    # Evaluate portfolio-level approval blockers.
    portfolio_blockers = []
    if "dependency_cycle" in req_app and graph.get("hasCycles"):
        portfolio_blockers.append({
            "signal": "dependency_cycle",
            "detail": f"{len(graph['cycles'])} circular dependency cycle(s) must be resolved first",
        })
    if "truncated_graph" in req_app and graph.get("truncated"):
        portfolio_blockers.append({
            "signal": "truncated_graph",
            "detail": "GitHub issue set is truncated; dependency graph may be incomplete",
        })

    candidates = list(nxt.get("candidates") or [])
    if (
        "priority_tie" in req_app
        and len(candidates) >= 2
        and candidates[0]["rankTier"] == candidates[1]["rankTier"]
        and candidates[0]["score"] == candidates[1]["score"]
        and candidates[0]["rankTier"] >= 2
    ):
        portfolio_blockers.append({
            "signal": "priority_tie",
            "detail": (
                f"Top frontier candidates #{candidates[0]['number']} and #{candidates[1]['number']} "
                f"are tied (tier={candidates[0]['rankTierName']}, score={candidates[0]['score']})"
            ),
        })

    verify_drift_issues = {
        it["issueNumber"]
        for it in (reconcile_plan.get("items") or [])
        if it.get("tier") == "verify-required" and it.get("issueNumber")
    }

    def _candidate_approval_blockers(cand):
        blockers = []
        num = cand["number"]
        task = tasks_by_num.get(num) or {}
        open_prs = [p for p in (task.get("linkedPrs") or []) if p.get("state") == "OPEN"]
        if "hold_paths" in req_app and any(p.get("heldPaths") for p in open_prs):
            blockers.append({"signal": "hold_paths", "issueNumber": num, "detail": f"#{num} has open PR touching trusted merge.holdPaths"})
        if "high_risk_paths" in req_app and any(p.get("highRiskPaths") for p in open_prs):
            blockers.append({"signal": "high_risk_paths", "issueNumber": num, "detail": f"#{num} has open PR touching trusted merge.highRiskPaths"})
        if "missing_spec" in req_app and not cand.get("hasSpecOrAc") and cand["rankTier"] >= 2:
            blockers.append({"signal": "missing_spec", "issueNumber": num, "detail": f"#{num} has no linked spec or acceptance criteria"})
        if "verify_required_drift" in req_app and num in verify_drift_issues:
            blockers.append({"signal": "verify_required_drift", "issueNumber": num, "detail": f"#{num} has unresolved verify-required drift"})
        return blockers

    active_count = int(claims.get("activeCount") or 0)
    available_slots = max(0, policy["maxConcurrentTasks"] - active_count)
    dispatch_limit = min(available_slots, policy["maxTasksPerRun"])

    selected = []
    candidate_blockers = []
    claimed_results = []

    if eff_mode == "advisory":
        action = "advise"
    elif eff_mode == "assisted":
        action = "recommend"
        selected = candidates[:1]
    else:
        if portfolio_blockers:
            action = "escalate"
        elif dispatch_limit <= 0:
            action = "at_capacity"
        elif not candidates:
            has_esc = bool(nxt.get("escalations")) or bool(nxt.get("decisionFrontier"))
            action = "escalate" if has_esc else "idle"
        else:
            eligible_for_dispatch = []
            for idx_c, cand in enumerate(candidates):
                cblock = _candidate_approval_blockers(cand)
                if cblock:
                    if idx_c == 0:
                        candidate_blockers.extend(cblock)
                    continue
                eligible_for_dispatch.append(cand)
                if len(eligible_for_dispatch) >= dispatch_limit:
                    break
            if candidate_blockers and not eligible_for_dispatch:
                action = "escalate"
            elif candidate_blockers and eff_mode == "supervised":
                action = "escalate"
            elif not eligible_for_dispatch:
                action = "idle"
            else:
                action = "dispatch"
                selected = eligible_for_dispatch
                if claim_selected:
                    for cand in selected:
                        cres = claim_issue(
                            cfg,
                            cand["number"],
                            agent_id=agent_id,
                            sync_github=sync_github,
                            state=state,
                        )
                        claimed_results.append(cres)

    all_blockers = [*portfolio_blockers, *candidate_blockers]
    emit_event(cfg, "pm.cycle", {
        "effectiveMode": eff_mode,
        "action": action,
        "selectedIssues": [c["number"] for c in selected],
        "claimedIssues": [r["claim"]["issue"] for r in claimed_results],
        "blockerCount": len(all_blockers),
        "availableSlots": available_slots,
    })
    return {
        "generatedAt": brief["generatedAt"],
        "policy": policy,
        "action": action,
        "capacity": {
            "maxConcurrentTasks": policy["maxConcurrentTasks"],
            "maxTasksPerRun": policy["maxTasksPerRun"],
            "activeCount": active_count,
            "availableSlots": available_slots,
        },
        "approvalBlockers": all_blockers,
        "selected": selected,
        "claimed": claimed_results,
        "reconcile": {
            "planDigest": reconcile_plan.get("planDigest"),
            "countsByTier": reconcile_plan.get("countsByTier"),
            "applied": reconcile_apply,
            "skippedReason": reconcile_skipped_reason,
        },
        "escalations": nxt.get("escalations") or [],
        "decisionFrontier": nxt.get("decisionFrontier") or [],
        "health": brief["status"]["health"],
    }


def _print_claims_text(payload):
    print(
        f"Active PM occupancy: {payload['activeCount']} issue(s) "
        f"(local claims={len(payload['claims'])}, autopilot bindings={len(payload['autopilotBindings'])})"
    )
    for c in payload["claims"]:
        st = "EXPIRED" if c.get("expired") else f"{c.get('remainingMinutes')}m left"
        rem = " [github]" if c.get("remoteSynced") else ""
        print(f"  - #{c['issue']} agent={c['agentId']} ({st}){rem} worktree={c.get('worktree')}")
    for b in payload["autopilotBindings"]:
        print(f"  - #{b['issue']} autopilot={b['id']} [{b['status']}] worktree={b.get('worktree')}")


def _print_brief_text(payload):
    pol = payload["policy"]
    clamp = f" (clamped from {pol['requestedMode']})" if pol.get("clamped") else ""
    print(
        f"PM Brief | mode={pol['effectiveMode']}{clamp} (team max={pol['teamMaxMode']}, "
        f"maxConcurrent={pol['maxConcurrentTasks']}, policy={pol['policySource']})\n"
    )
    _print_status_text(payload["status"])
    print()
    _print_next_text(payload["next"])
    print()
    _print_reconcile_text(payload["reconcile"])
    if payload["claims"]["activeCount"]:
        print()
        _print_claims_text(payload["claims"])


def _print_cycle_text(payload):
    pol = payload["policy"]
    cap = payload["capacity"]
    print(
        f"PM Cycle => {payload['action'].upper()} "
        f"(mode={pol['effectiveMode']}/{pol['teamMaxMode']}, slots={cap['availableSlots']}/{cap['maxConcurrentTasks']})"
    )
    if payload["approvalBlockers"]:
        print("\nApproval blockers (require human confirmation):")
        for b in payload["approvalBlockers"]:
            print(f"  - [{b['signal']}] {b['detail']}")
    if payload["selected"]:
        print("\nSelected work orders:")
        for c in payload["selected"]:
            print(f"  - #{c['number']} {c['title']} (tier={c['rankTierName']}, score={c['score']}) -> {c['recommendedRoute']['command']}")
    if payload["claimed"]:
        print("\nClaimed leases:")
        for r in payload["claimed"]:
            cl = r["claim"]
            print(f"  - #{cl['issue']} agent={cl['agentId']} expires={cl['expiresAt']}")
    rec = payload["reconcile"]
    if rec.get("applied"):
        print(
            f"\nReconcile applied: {len(rec['applied']['applied'])} applied, "
            f"{len(rec['applied']['skipped'])} skipped, {len(rec['applied']['failed'])} failed"
        )
    elif rec.get("skippedReason"):
        print(f"\nReconcile skipped: {rec['skippedReason']}")


def _add_common_flags(p):
    p.add_argument("--offline", action="store_true", help="skip GitHub queries and inspect local repo state only")
    p.add_argument("--project", help="override GitHub Project number")
    p.add_argument("--json", dest="as_json", action="store_true", help="output machine-readable JSON")


def cmd_pm(cfg, args):
    parser = argparse.ArgumentParser(prog="qstack pm", allow_abbrev=False)
    sub = parser.add_subparsers(dest="subcmd")

    p_brief = sub.add_parser("brief", help="single-fetch unified portfolio brief (policy, status, graph, trace, next, reconcile, claims)", allow_abbrev=False)
    _add_common_flags(p_brief)
    p_brief.add_argument("--limit", type=int, default=5, help="maximum recommendations to return (default: 5)")
    p_brief.add_argument("--days", type=int, default=30, help="event telemetry lookback window in days (default: 30)")
    p_brief.add_argument("--assignee", help="filter recommendations by assignee login, 'me', 'unassigned', or 'all'")
    p_brief.add_argument("--exclude-in-progress", action="store_true", help="exclude tasks already In Progress")
    p_brief.add_argument("--include-claimed", action="store_true", help="include tasks currently claimed by other agents")
    p_brief.add_argument("--agent-id", help="current agent identifier for claim ownership matching")
    p_brief.add_argument("--mode", choices=PM_MODES, help="request a PM autonomy mode (strictly capped by trusted pm.maxMode)")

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
    p_next.add_argument("--include-claimed", action="store_true", help="include tasks currently claimed by other agents")
    p_next.add_argument("--agent-id", help="current agent identifier for claim ownership matching")

    p_rec = sub.add_parser("reconcile", help="tiered drift audit and guarded safe-mechanical reconciliation", allow_abbrev=False)
    _add_common_flags(p_rec)
    p_rec.add_argument("--apply", action="store_true", help="execute allowlisted safe-mechanical actions only (board, worktree)")
    p_rec.add_argument("--only", help="comma-separated subset of safe-mechanical kinds: board,worktree")
    p_rec.add_argument("--plan-digest", help="require live safe-mechanical planDigest to match a prior dry-run before applying")

    p_claim = sub.add_parser("claim", help="claim an issue with a local TTL lease (+ optional GitHub sync)", allow_abbrev=False)
    p_claim.add_argument("issue", help="GitHub issue number (e.g. 42 or #42)")
    p_claim.add_argument("--agent-id", help="unique agent/worker identifier")
    p_claim.add_argument("--ttl-minutes", type=int, help="lease duration in minutes (default: trusted pm.claimTtlMinutes)")
    p_claim.add_argument("--sync-github", action="store_true", help="also assign @me and post read-back-verified pm:claim comment on GitHub")
    p_claim.add_argument("--force", action="store_true", help="override existing claim or maxConcurrentTasks cap")
    p_claim.add_argument("--json", dest="as_json", action="store_true")

    p_hb = sub.add_parser("heartbeat", help="extend an active local issue claim lease", allow_abbrev=False)
    p_hb.add_argument("issue", help="GitHub issue number")
    p_hb.add_argument("--agent-id", help="owning agent identifier")
    p_hb.add_argument("--ttl-minutes", type=int, help="new lease duration in minutes")
    p_hb.add_argument("--json", dest="as_json", action="store_true")

    p_rel = sub.add_parser("release", help="release a local issue claim lease", allow_abbrev=False)
    p_rel.add_argument("issue", help="GitHub issue number")
    p_rel.add_argument("--agent-id", help="owning agent identifier")
    p_rel.add_argument("--force", action="store_true", help="release even if owned by another agent/worktree")
    p_rel.add_argument("--json", dest="as_json", action="store_true")

    p_claims = sub.add_parser("claims", help="list active local PM claims and active autopilot issue bindings", allow_abbrev=False)
    p_claims.add_argument("--include-expired", action="store_true", help="include expired local claim files")
    p_claims.add_argument("--json", dest="as_json", action="store_true")

    p_cycle = sub.add_parser("cycle", help="deterministic tiered autonomy cycle controller", allow_abbrev=False)
    _add_common_flags(p_cycle)
    p_cycle.add_argument("--mode", choices=PM_MODES, help="request PM autonomy mode (strictly capped by trusted pm.maxMode)")
    p_cycle.add_argument("--agent-id", help="agent/worker identifier for claim ownership and claiming")
    p_cycle.add_argument("--limit", type=int, default=5, help="maximum candidates to evaluate (default: 5)")
    p_cycle.add_argument("--days", type=int, default=30, help="event telemetry lookback window in days (default: 30)")
    p_cycle.add_argument("--assignee", help="filter candidates by assignee")
    p_cycle.add_argument("--apply-reconcile", action="store_true", help="apply safe-mechanical reconcile when allowed by effective mode & trusted pm.autoReconcile")
    p_cycle.add_argument("--claim", dest="claim_selected", action="store_true", help="atomically claim selected work order(s) when action == dispatch")
    p_cycle.add_argument("--sync-github", action="store_true", help="pair --claim with read-back-verified GitHub claim sync")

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
        if ns.subcmd == "brief":
            if ns.limit < 1 or ns.days < 1:
                raise ValueError("--limit and --days must be >= 1")
            payload = build_pm_brief(
                cfg,
                limit=ns.limit,
                days=ns.days,
                assignee=ns.assignee,
                include_in_progress=not ns.exclude_in_progress,
                include_claimed=ns.include_claimed,
                agent_id=ns.agent_id,
                offline=ns.offline,
                project_override=ns.project,
                requested_mode=ns.mode,
            )
            if ns.as_json:
                json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                _print_brief_text(payload)
            return 0

        if ns.subcmd == "claims":
            payload = list_pm_claims(cfg, include_expired=ns.include_expired)
            if ns.as_json:
                json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                _print_claims_text(payload)
            return 0

        if ns.subcmd == "claim":
            issue_num = parse_positive_int(ns.issue, "issue")
            payload = claim_issue(
                cfg,
                issue_num,
                agent_id=ns.agent_id,
                ttl_minutes=ns.ttl_minutes,
                sync_github=ns.sync_github,
                force=ns.force,
            )
            if ns.as_json:
                json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                cl = payload["claim"]
                rem = " + GitHub verified" if cl.get("remoteSynced") else ""
                print(f"Claimed #{cl['issue']} as '{cl['agentId']}' until {cl['expiresAt']}{rem}")
            return 0

        if ns.subcmd == "heartbeat":
            issue_num = parse_positive_int(ns.issue, "issue")
            cl = heartbeat_issue_claim(cfg, issue_num, agent_id=ns.agent_id, ttl_minutes=ns.ttl_minutes)
            if ns.as_json:
                json.dump({"claim": cl}, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                print(f"Heartbeat #{cl['issue']} ('{cl['agentId']}') extended until {cl['expiresAt']}")
            return 0

        if ns.subcmd == "release":
            issue_num = parse_positive_int(ns.issue, "issue")
            cl = release_issue_claim(cfg, issue_num, agent_id=ns.agent_id, force=ns.force)
            if ns.as_json:
                json.dump({"released": cl}, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                print(f"Released claim on #{cl['issue']} (was '{cl['agentId']}')")
            return 0

        if ns.subcmd == "cycle":
            if ns.limit < 1 or ns.days < 1:
                raise ValueError("--limit and --days must be >= 1")
            payload = run_pm_cycle(
                cfg,
                requested_mode=ns.mode,
                agent_id=ns.agent_id,
                limit=ns.limit,
                days=ns.days,
                assignee=ns.assignee,
                apply_reconcile=ns.apply_reconcile,
                claim_selected=ns.claim_selected,
                sync_github=ns.sync_github,
                offline=ns.offline,
                project_override=ns.project,
            )
            if ns.as_json:
                json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                _print_cycle_text(payload)
            return 0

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
                include_claimed=ns.include_claimed,
                agent_id=ns.agent_id,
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
                if ns.plan_digest and plan.get("planDigest") != ns.plan_digest.strip().lower():
                    msg = (
                        f"reconcile plan drifted since dry-run "
                        f"(expected planDigest={ns.plan_digest.strip().lower()}, live={plan.get('planDigest')}); "
                        "re-run `qstack pm reconcile` to inspect the updated plan"
                    )
                    if ns.as_json:
                        json.dump({"ok": False, "error": msg, "plan": plan, "applied": None}, sys.stdout, indent=2, ensure_ascii=False)
                        print()
                    else:
                        print(f"qstack: {msg}", file=sys.stderr)
                    return 1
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
