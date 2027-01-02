"""Local circuit-breaker, pause/pickup checkpoint, and trusted merge-gate helper for `qstack:autopilot`.

Git commits, GitHub Issues/PRs, `evidence.jsonl`, and `decisions.tsv` remain the sources of truth;
files under `<git-common-dir>/qstack/autopilot/` track only local iteration/stagnation/budget guards
for an active autopilot run.
"""

import argparse
import datetime
import json
import os
import re
import subprocess
import sys

from lib.common import file_lock, git, parse_positive_int, read_json, run_cmd, utc_now_iso, write_atomic
from lib.config import load_trusted_team_config
from lib.events import emit_event, parse_iso_utc
from lib.evidence import check_evidence, compute_patch_id, merge_evidence_policy, resolve_base_ref
from lib.merge import held_paths, pr_paths
from lib.task import extract_issue_number_from_branch
from lib.trail import append_trail_row, audit_trail, prior_ts_range, read_trail_rows, resolve_trail_path
from lib.tree import compute_tree_snapshot

VALID_MODES = ("autonomous-run",)
VALID_STATUSES = ("running", "paused", "parked", "completed", "aborted")
SLUG_CLEAN_RE = re.compile(r"[^a-z0-9]+")


def resolve_autopilot_dir(cfg):
    """Return directory storing ephemeral autopilot circuit-breaker runs (`<git-common-dir>/qstack/autopilot`)."""
    env_dir = os.environ.get("QSTACK_AUTOPILOT_DIR", "").strip()
    if env_dir:
        return os.path.abspath(os.path.expanduser(env_dir))
    if cfg.common_dir:
        return os.path.join(cfg.common_dir, "qstack", "autopilot")
    return None


def _runs_dir(base_dir):
    return os.path.join(base_dir, "runs")


def _active_file(base_dir):
    return os.path.join(base_dir, "active.txt")


def _active_map_file(base_dir):
    return os.path.join(base_dir, "active-by-worktree.json")


def _autopilot_lock(base_dir):
    return file_lock(os.path.join(base_dir, ".lock"))


def _worktree_key(path):
    return os.path.realpath(path) if path else ""


def _require_run_worktree(run_data):
    """Validate that `run_data['worktree']` still exists, is a valid git checkout, and matches its branch.

    Never falls back to `cfg.cwd` so deleted or switched worktrees fail closed.
    """
    run_id = run_data.get("id") or "(unknown)"
    wt = run_data.get("worktree")
    if not wt or not os.path.isdir(wt):
        raise RuntimeError(
            f"autopilot run '{run_id}' worktree no longer exists: {wt or '(none)'} "
            f"(recreate the worktree or finalize with `qstack autopilot finish --run {run_id} --outcome aborted`)"
        )
    top = git("rev-parse", "--show-toplevel", cwd=wt)
    if not top or os.path.realpath(top) != os.path.realpath(wt):
        raise RuntimeError(f"autopilot run '{run_id}' worktree is not a valid git checkout: {wt}")
    expected_branch = run_data.get("branch")
    if expected_branch:
        cur_branch = git("branch", "--show-current", cwd=wt) or ""
        if cur_branch != expected_branch:
            raise RuntimeError(
                f"autopilot run '{run_id}' expects branch '{expected_branch}' in {wt}, "
                f"found '{cur_branch or '(detached)'}'"
            )
    return wt


def _patch_id_for_range(cwd, rev_range):
    """Compute stable git patch-id for `rev_range`, or None when empty/unavailable."""
    diff_res = subprocess.run(
        ["git", "diff", "--binary", rev_range],
        cwd=cwd,
        capture_output=True,
    )
    if diff_res.returncode != 0 or not diff_res.stdout.strip():
        return None
    pid_res = subprocess.run(
        ["git", "patch-id", "--stable"],
        cwd=cwd,
        input=diff_res.stdout,
        capture_output=True,
    )
    if pid_res.returncode != 0:
        return None
    lines = pid_res.stdout.decode("utf-8", errors="replace").strip().splitlines()
    if not lines:
        return None
    tok = lines[0].split()[0].strip().lower()
    return tok if re.fullmatch(r"[0-9a-f]{40}", tok) else None


def _ref_recent_patch_ids(cwd, ref, max_commits=50):
    """Return set of stable patch-ids for recent non-merge commits on `ref`."""
    log_res = subprocess.run(
        ["git", "log", "-n", str(max_commits), "--no-merges", "-p", "--binary", ref],
        cwd=cwd,
        capture_output=True,
    )
    if log_res.returncode != 0 or not log_res.stdout.strip():
        return set()
    pid_res = subprocess.run(
        ["git", "patch-id", "--stable"],
        cwd=cwd,
        input=log_res.stdout,
        capture_output=True,
    )
    if pid_res.returncode != 0:
        return set()
    pids = set()
    for line in pid_res.stdout.decode("utf-8", errors="replace").splitlines():
        parts = line.strip().split()
        if parts and re.fullmatch(r"[0-9a-fA-F]{40}", parts[0]):
            pids.add(parts[0].lower())
    return pids


def _commit_merged_into_default(cfg, run_data, commit_sha):
    """Return `(True, ref_name)` if `commit_sha` landed on the default branch (merge, squash, or rebase)."""
    if not commit_sha or commit_sha == "(unborn)":
        return False, None
    check_cwd = cfg.main_checkout or cfg.checkout or cfg.cwd
    if not check_cwd or not os.path.isdir(check_cwd):
        return False, None
    default_branch = (cfg.data.get("repo") or {}).get("defaultBranch") or "main"
    candidates = []
    for ref in (f"refs/remotes/origin/{default_branch}", run_data.get("baseRef"), f"refs/heads/{default_branch}"):
        if ref and ref not in candidates:
            candidates.append(ref)
    valid_refs = [ref for ref in candidates if git("rev-parse", "--verify", f"{ref}^{{commit}}", cwd=check_cwd)]
    for ref in valid_refs:
        if run_cmd(["git", "merge-base", "--is-ancestor", commit_sha, ref], cwd=check_cwd).returncode == 0:
            return True, ref

    # Fallback for squash-merged or rebase-merged branches: match stable patch-id against recent default-branch commits.
    if not git("rev-parse", "--verify", f"{commit_sha}^{{commit}}", cwd=check_cwd):
        return False, None
    target_pids = set()
    for ref in valid_refs:
        mb = git("merge-base", ref, commit_sha, cwd=check_cwd)
        if mb and mb.lower() != commit_sha.lower():
            pid = _patch_id_for_range(check_cwd, f"{mb}..{commit_sha}")
            if pid:
                target_pids.add(pid)
    parent = git("rev-parse", "--verify", f"{commit_sha}^", cwd=check_cwd)
    if parent:
        pid_single = _patch_id_for_range(check_cwd, f"{parent}..{commit_sha}")
        if pid_single:
            target_pids.add(pid_single)
    if not target_pids:
        return False, None

    for ref in valid_refs:
        if target_pids & _ref_recent_patch_ids(check_cwd, ref, max_commits=50):
            return True, f"{ref} (squash/rebase patch-id)"
    return False, None


def _read_active_map(base_dir):
    path = _active_map_file(base_dir)
    if not os.path.isfile(path):
        return {}
    try:
        data = read_json(path)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _run_path(base_dir, run_id):
    if not run_id or "/" in run_id or "\\" in run_id or ".." in run_id:
        raise ValueError(f"invalid --run id {run_id!r}")
    return os.path.join(_runs_dir(base_dir), f"{run_id}.json")


def _slugify(text, limit=32):
    cleaned = SLUG_CLEAN_RE.sub("-", str(text or "").lower()).strip("-")
    return cleaned[:limit].strip("-") or "run"


def _make_run_id(base_dir, goal):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
    base_id = f"{stamp}-{_slugify(goal)}"
    cand = base_id
    seq = 2
    while os.path.exists(os.path.join(_runs_dir(base_dir), f"{cand}.json")):
        cand = f"{base_id}-{seq}"
        seq += 1
    return cand


def _save_run(base_dir, run_data, set_active=None):
    run_data["revision"] = int(run_data.get("revision") or 0) + 1
    path = _run_path(base_dir, run_data["id"])
    write_atomic(path, json.dumps(run_data, indent=2, ensure_ascii=False) + "\n")
    active_path = _active_file(base_dir)
    wt_key = _worktree_key(run_data.get("worktree"))
    active_map = _read_active_map(base_dir)
    map_changed = False
    if set_active is True:
        write_atomic(active_path, run_data["id"] + "\n")
        if wt_key and active_map.get(wt_key) != run_data["id"]:
            active_map[wt_key] = run_data["id"]
            map_changed = True
    elif set_active is False:
        if os.path.isfile(active_path):
            try:
                with open(active_path, encoding="utf-8") as fh:
                    cur = fh.read().strip()
                if cur == run_data["id"]:
                    os.unlink(active_path)
            except OSError:
                pass
        if wt_key and active_map.get(wt_key) == run_data["id"]:
            del active_map[wt_key]
            map_changed = True
        else:
            stale_keys = [k for k, v in active_map.items() if v == run_data["id"]]
            for k in stale_keys:
                del active_map[k]
                map_changed = True
    if map_changed:
        write_atomic(_active_map_file(base_dir), json.dumps(active_map, indent=2, ensure_ascii=False) + "\n")
    return path


def _list_runs(base_dir):
    rdir = _runs_dir(base_dir)
    if not os.path.isdir(rdir):
        return []
    out = []
    for name in sorted(os.listdir(rdir)):
        if not name.endswith(".json"):
            continue
        p = os.path.join(rdir, name)
        try:
            data = read_json(p)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("id"):
            out.append((data, p))
    return out


def load_run(cfg, run_id=None, required=True, same_worktree_only=False, allow_unique_resumable=False):
    """Load an explicit or active autopilot run manifest. Returns `(data, path)` or `(None, None)`."""
    base_dir = resolve_autopilot_dir(cfg)
    if not base_dir:
        if required:
            raise RuntimeError("not inside a git checkout; cannot locate autopilot state")
        return None, None

    if run_id:
        path = _run_path(base_dir, run_id.strip())
        if not os.path.isfile(path):
            raise RuntimeError(f"autopilot run '{run_id}' not found")
        return read_json(path), path

    cur_wt = _worktree_key(cfg.checkout or cfg.cwd)
    active_map = _read_active_map(base_dir)
    if cur_wt and cur_wt in active_map:
        mapped_id = str(active_map[cur_wt] or "").strip()
        if mapped_id:
            path = _run_path(base_dir, mapped_id)
            if os.path.isfile(path):
                mapped_data = read_json(path)
                if (not same_worktree_only) or (
                    _worktree_key(mapped_data.get("worktree")) == cur_wt
                    and mapped_data.get("status") in ("running", "paused", "parked")
                ):
                    return mapped_data, path

    if same_worktree_only:
        runs = _list_runs(base_dir)
        matching = [
            item for item in runs
            if _worktree_key(item[0].get("worktree")) == cur_wt
            and item[0].get("status") in ("running", "paused", "parked")
        ]
        if matching:
            return matching[-1]
        if allow_unique_resumable:
            resumable = [item for item in runs if item[0].get("status") in ("paused", "parked")]
            if len(resumable) == 1:
                return resumable[0]
            if len(resumable) > 1:
                ids = ", ".join(item[0]["id"] for item in resumable)
                raise RuntimeError(f"multiple paused/parked autopilot runs exist ({ids}); pass --run <id>")
        if required:
            raise RuntimeError("no active autopilot run found for this worktree (pass --run <id> to target another run)")
        return None, None

    active_path = _active_file(base_dir)
    if os.path.isfile(active_path):
        try:
            with open(active_path, encoding="utf-8") as fh:
                active_id = fh.read().strip()
        except OSError:
            active_id = ""
        if active_id:
            path = _run_path(base_dir, active_id)
            if os.path.isfile(path):
                return read_json(path), path

    runs = _list_runs(base_dir)
    if runs:
        non_terminal = [item for item in runs if item[0].get("status") in ("running", "paused", "parked")]
        return (non_terminal or runs)[-1]

    if required:
        raise RuntimeError("no active autopilot run found (start one with `qstack autopilot start`)")
    return None, None


def _elapsed_minutes(run_data_or_iso, now_dt=None):
    """Compute active elapsed minutes, excluding recorded paused/parked durations."""
    now = now_dt or datetime.datetime.now(datetime.timezone.utc)
    if isinstance(run_data_or_iso, dict):
        start_dt = parse_iso_utc(run_data_or_iso.get("startedAt"))
        if start_dt is None:
            return 0.0
        paused_s = float(run_data_or_iso.get("pausedSeconds") or 0.0)
        status = run_data_or_iso.get("status")
        if status in ("paused", "parked") and run_data_or_iso.get("pausedAt"):
            end_dt = parse_iso_utc(run_data_or_iso.get("pausedAt")) or now
        elif status in ("completed", "aborted") and run_data_or_iso.get("endedAt"):
            end_dt = parse_iso_utc(run_data_or_iso.get("endedAt")) or now
        else:
            end_dt = now
        return max(0.0, ((end_dt - start_dt).total_seconds() - paused_s) / 60.0)

    start_dt = parse_iso_utc(run_data_or_iso)
    if start_dt is None:
        return 0.0
    return max(0.0, (now - start_dt).total_seconds() / 60.0)


def _run_predicate_cmd(cmd_str, cwd):
    """Deterministically execute a registered `--predicate-cmd` before accepting predicate completion."""
    try:
        proc = subprocess.run(
            cmd_str,
            shell=True,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
        )
        rc = proc.returncode
        snippet = ((proc.stderr or proc.stdout or "").strip().splitlines() or [""])[0][:200]
    except OSError as err:
        rc = 127
        snippet = str(err)[:200]
    return rc == 0, rc, snippet


def _trusted_merge_policy_summary(cfg):
    """Compute merge policy summary from trusted team baseline, failing closed on unreadable baseline."""
    try:
        trusted_data, _src = load_trusted_team_config(cfg, fetch=False)
        return _merge_policy_summary(cfg, merge_cfg=trusted_data.get("merge") or {})
    except RuntimeError as err:
        return "merge-ready-only", [f"could not load trusted merge policy: {err}"]


def _merge_policy_summary(cfg, merge_cfg=None):
    mcfg = merge_cfg if merge_cfg is not None else (cfg.data.get("merge") or {})
    autonomy = cfg.data.get("autonomy") or {}
    if mcfg.get("agentMerge") == "never":
        return "merge-ready-only", ["merge.agentMerge is 'never' for this project"]
    reasons = []
    if autonomy.get("mergeWatch") is not True:
        reasons.append("autonomy.mergeWatch is off (checks are not watched and nothing is merged)")
    if not autonomy.get("mergeOnGreen"):
        reasons.append("autonomy.mergeOnGreen is off")
    if not autonomy.get("unattendedMerge"):
        reasons.append("autonomy.unattendedMerge is off (unattended autopilot stops at merge-ready)")
    if reasons:
        return "merge-ready-only", reasons
    return "auto-merge-eligible", []


def _changed_paths_against_base(cfg, base_ref_name):
    """Collect changed paths (including rename sources) between `base_ref_name` and HEAD."""
    res = run_cmd(["git", "diff", "-M", "--name-status", "-z", f"{base_ref_name}...HEAD"], cwd=cfg.cwd)
    if res.returncode != 0:
        return None
    tokens = [t for t in res.stdout.split("\x00") if t]
    paths = []
    idx = 0
    while idx < len(tokens):
        status = tokens[idx]
        idx += 1
        if status.startswith(("R", "C")):
            if idx + 1 < len(tokens):
                paths.append(tokens[idx])
                paths.append(tokens[idx + 1])
                idx += 2
        else:
            if idx < len(tokens):
                paths.append(tokens[idx])
                idx += 1
    return sorted(set(paths))


def evaluate_autopilot_gate(cfg, pr_number=None, base_ref=None):
    """Deterministically evaluate whether an autopilot PR/branch is eligible for unattended merge.

    Reads team merge policy from the trusted baseline (`load_trusted_team_config`), matching
    `qstack hold-check` and `qstack merge-watch`.
    """
    trusted_data, policy_source = load_trusted_team_config(cfg, fetch=False)
    merge_cfg = trusted_data.get("merge") or {}
    policy, reasons = _merge_policy_summary(cfg, merge_cfg=merge_cfg)
    reasons = list(reasons)

    head = git("rev-parse", "--verify", "HEAD", cwd=cfg.cwd) or ""
    patch_id, resolved_base = (compute_patch_id(cfg, head, base_ref=base_ref) if head else (None, None))
    if not resolved_base:
        resolved_base, _ = resolve_base_ref(cfg, explicit_base=base_ref)

    if pr_number is not None:
        paths = pr_paths(cfg, str(pr_number), repo_slug=(trusted_data.get("repo") or {}).get("slug"))
        path_source = f"pr #{pr_number}"
    elif resolved_base:
        paths = _changed_paths_against_base(cfg, resolved_base)
        path_source = f"diff {resolved_base}...HEAD"
    else:
        paths = None
        path_source = "unresolved"

    held = []
    high_risk = []
    if paths is None:
        reasons.append(f"could not list changed paths ({path_source})")
    elif not paths:
        reasons.append(f"no changed paths found ({path_source})")
    else:
        held = held_paths(paths, merge_cfg.get("holdPaths") or [])
        if held:
            reasons.append("touches merge.holdPaths: " + ", ".join(held))
        high_risk = held_paths(paths, merge_cfg.get("highRiskPaths") or [])
        if high_risk:
            reasons.append("unattended runs never merge merge.highRiskPaths: " + ", ".join(high_risk))

    req_evidence, verified_kinds = merge_evidence_policy(merge_cfg)
    ev_res = None
    if req_evidence:
        if not head:
            reasons.append("cannot check required evidence without HEAD commit")
        else:
            ev_res = check_evidence(
                cfg,
                sha=head,
                required=req_evidence,
                base_ref=base_ref,
                allow_patch_id=bool(merge_cfg.get("carryReviewOnPatchId", True)) and not bool(high_risk),
                verified_kinds=verified_kinds,
                verify_commands=merge_cfg.get("verifyCommands") or {},
            )
            if not ev_res["ok"]:
                unmet = [
                    *ev_res["missing"],
                    *(f"{k}=fail" for k in ev_res["failed"]),
                    *(f"{k}=dirty" for k in ev_res.get("dirty") or []),
                    *(f"{k}=unverified" for k in ev_res.get("unverified") or []),
                    *(f"{k}=command" for k in ev_res.get("unmatchedCommand") or []),
                ]
                reasons.append(f"missing/failed required evidence for {head[:12]}: {', '.join(unmet)}")

    final_policy = "auto-merge-eligible" if not reasons else "merge-ready-only"
    return {
        "mergePolicy": final_policy,
        "configPolicy": policy,
        "policySource": policy_source,
        "head": head or None,
        "patchId": patch_id,
        "baseRef": resolved_base,
        "pathSource": path_source,
        "changedCount": len(paths) if isinstance(paths, list) else 0,
        "heldPaths": held,
        "highRiskPaths": high_risk,
        "evidence": ev_res,
        "reasons": reasons,
    }


def _resolve_resume_note_path(cfg, base_dir, run_data):
    if run_data.get("issue") and cfg.main_checkout:
        work_dir = (cfg.data.get("task") or {}).get("workDir") or ".work"
        return os.path.join(cfg.main_checkout, work_dir, str(run_data["issue"]), "autopilot-resume.md")
    return os.path.join(_runs_dir(base_dir), f"{run_data['id']}-resume.md")


def _write_resume_note(path, run_data, reason, next_step, wip_sha, dirty_lines):
    c = run_data["counters"]
    lim = run_data["limits"]
    lines = [
        f"# Autopilot Resume Note: {run_data['id']}",
        "",
        f"- **Paused at:** {utc_now_iso()}",
        f"- **Mode:** `{run_data['mode']}`",
        "- **Status:** `paused`",
        f"- **Issue:** #{run_data['issue']}" if run_data.get("issue") else "- **Issue:** (none)",
        f"- **Branch:** `{run_data.get('branch') or '(detached)'}`",
        f"- **Worktree:** `{run_data.get('worktree')}`",
        f"- **HEAD at pause:** `{run_data.get('lastHead')}`" + (f" (wip commit `{wip_sha[:12]}`)" if wip_sha else ""),
        f"- **Working tree clean:** {'yes' if not dirty_lines else f'no ({len(dirty_lines)} dirty entries)'}",
        f"- **Progress:** {c['iterations']}/{lim['maxIterations']} iterations (kept={c['kept']}, reverted={c['reverted']})",
        f"- **Decision trail:** `{run_data['trailPath']}`",
        "",
        "## Goal",
        "",
        run_data["goal"],
        "",
        "## Exit Predicate (immutable — never relax)",
        "",
        run_data["predicate"],
    ]
    if run_data.get("predicateCmd"):
        lines += ["", f"- **Predicate command:** `{run_data['predicateCmd']}`"]
    lines += [
        "",
        "## Pause Reason",
        "",
        reason,
        "",
        "## First Action on Resume",
        "",
        next_step,
        "",
    ]
    write_atomic(path, "\n".join(lines))
    return path


def _own_artifacts(run_data, extra=()):
    paths = []
    for p in (run_data.get("trailPath"), run_data.get("resumeNotePath"), *extra):
        if p:
            paths.append(p)
    return paths


def _artifact_exclude_specs(cwd, exclude_paths):
    root = git("rev-parse", "--show-toplevel", cwd=cwd)
    if not root:
        return []
    real_root = os.path.realpath(root)
    specs = []
    for p in (exclude_paths or ()):
        if not p:
            continue
        real_p = os.path.realpath(p)
        if real_p == real_root or real_p.startswith(real_root + os.sep):
            rel = os.path.relpath(real_p, real_root).replace(os.sep, "/")
            specs.append(f":(exclude){rel}")
    return specs


def _dirty_lines(cwd, exclude_paths=()):
    specs = _artifact_exclude_specs(cwd, exclude_paths)
    cmd = ["git", "status", "--porcelain", "-uall"]
    if specs:
        cmd += ["--", ".", *specs]
    res = run_cmd(cmd, cwd=cwd)
    if res.returncode != 0:
        raise RuntimeError(f"git status failed: {res.stderr.strip()}")
    return [line for line in res.stdout.splitlines() if line.strip()]


def _make_wip_commit(cwd, run_id, reason, exclude_paths=()):
    """Commit uncommitted working tree edits as a single `wip:` commit; returns `(sha, dirty_lines)`."""
    dirty = _dirty_lines(cwd, exclude_paths=exclude_paths)
    if not dirty:
        return None, []
    specs = _artifact_exclude_specs(cwd, exclude_paths)
    add_res = run_cmd(["git", "add", "--all", "--", ".", *specs], cwd=cwd)
    if add_res.returncode != 0:
        add_res = run_cmd(["git", "add", "-u"], cwd=cwd)
        if add_res.returncode != 0:
            raise RuntimeError(f"git add failed: {add_res.stderr.strip()}")
    staged = run_cmd(["git", "diff", "--cached", "--quiet"], cwd=cwd)
    if staged.returncode == 0:
        return None, dirty
    short_reason = re.sub(r"[\r\n]+", " ", reason).strip()[:72]
    msg = f"wip: autopilot pause ({run_id})\n\nReason: {short_reason}\n"
    commit_res = run_cmd(["git", "commit", "-m", msg], cwd=cwd)
    if commit_res.returncode != 0:
        raise RuntimeError(f"git commit failed: {(commit_res.stderr or commit_res.stdout).strip()}")
    wip_sha = git("rev-parse", "--verify", "HEAD", cwd=cwd)
    after = _dirty_lines(cwd, exclude_paths=exclude_paths)
    return wip_sha, after


def cmd_autopilot(cfg, args):
    parser = argparse.ArgumentParser(prog="qstack autopilot", allow_abbrev=False)
    sub = parser.add_subparsers(dest="subcmd")

    p_start = sub.add_parser("start", help="start a new tracked autopilot run", allow_abbrev=False)
    p_start.add_argument("--goal", required=True, help="concise goal statement")
    p_start.add_argument("--predicate", required=True, help="falsifiable exit predicate (immutable during run)")
    p_start.add_argument("--predicate-cmd", help="optional shell command verifying the exit predicate")
    p_start.add_argument("--mode", choices=VALID_MODES, default="autonomous-run")
    p_start.add_argument("--issue", help="GitHub issue number (links trail & resume note to .work/<N>/)")
    p_start.add_argument("--max-iterations", type=int, help="override pace.autopilot.maxIterations")
    p_start.add_argument("--max-stagnant", type=int, help="override pace.autopilot.maxStagnant")
    p_start.add_argument("--budget-minutes", type=int, help="override pace.autopilot.budgetMinutes")
    p_start.add_argument("--trail", help="explicit decisions.tsv path")
    p_start.add_argument("--force", action="store_true", help="start even if another run is currently marked running")
    p_start.add_argument("--json", dest="as_json", action="store_true")

    p_tick = sub.add_parser("tick", help="record an iteration checkpoint and evaluate circuit breakers", allow_abbrev=False)
    p_tick.add_argument("--run", dest="run_id", help="autopilot run ID (default: active run)")
    p_tick.add_argument("--summary", required=True, help="one-line description of what this iteration changed")
    p_tick.add_argument("--outcome", required=True, choices=("advanced", "reverted", "blocked", "verified"))
    p_tick.add_argument("--evidence", required=True, help="concrete evidence pointer (commit SHA, test command, file:line)")
    p_tick.add_argument("--why", help="plain-language rationale (defaults to summary)")
    p_tick.add_argument("--phase", help="trail phase label (default: iter-<N>)")
    p_tick.add_argument("--predicate-met", action="store_true", help="mark that the exit predicate is now proven true")
    p_tick.add_argument("--json", dest="as_json", action="store_true")

    p_status = sub.add_parser("status", help="inspect active or historical autopilot run state", allow_abbrev=False)
    p_status.add_argument("--run", dest="run_id", help="autopilot run ID")
    p_status.add_argument("--all", dest="show_all", action="store_true", help="list all runs in this repository")
    p_status.add_argument("--json", dest="as_json", action="store_true")

    p_pause = sub.add_parser("pause", help="pause cleanly at an atomic boundary with a resume note", allow_abbrev=False)
    p_pause.add_argument("--run", dest="run_id", help="autopilot run ID")
    p_pause.add_argument("--reason", required=True, help="why the run is pausing")
    p_pause.add_argument("--next-step", required=True, help="first concrete action for the resuming agent")
    p_pause.add_argument("--wip-commit", action="store_true", help="save uncommitted edits as a local wip: commit")
    p_pause.add_argument("--json", dest="as_json", action="store_true")

    p_resume = sub.add_parser("resume", help="cold-start pickup of a paused or parked run", allow_abbrev=False)
    p_resume.add_argument("--run", dest="run_id", help="autopilot run ID")
    p_resume.add_argument("--agent-id", help="optional identifier for the new session/agent in the start trail row")
    p_resume.add_argument("--extra-iterations", type=int, default=0, help="extend maxIterations when resuming a parked run")
    p_resume.add_argument("--extra-minutes", type=int, default=0, help="extend budgetMinutes when resuming a parked run")
    p_resume.add_argument("--json", dest="as_json", action="store_true")

    p_finish = sub.add_parser("finish", help="finalize an autopilot run after verification and trail audit", allow_abbrev=False)
    p_finish.add_argument("--run", dest="run_id", help="autopilot run ID")
    p_finish.add_argument("--outcome", required=True, choices=("completed", "parked", "aborted"))
    p_finish.add_argument("--summary", required=True, help="concise final summary")
    p_finish.add_argument("--evidence", help="final evidence pointer (PR URL, commit SHA, test command)")
    p_finish.add_argument("--audited-by", help="cross-model reviewer/model that audited the trail")
    p_finish.add_argument("--strict-trail", action="store_true", help="refuse outcome=completed if trail audit-check fails")
    p_finish.add_argument("--json", dest="as_json", action="store_true")

    p_gate = sub.add_parser("check-gate", help="check trusted unattended merge policy, holds, high-risk paths, and evidence", allow_abbrev=False)
    p_gate.add_argument("--pr", type=int, help="PR number (reads PR files via gh api)")
    p_gate.add_argument("--base", help="base ref for local branch diff (default: origin/<defaultBranch>)")
    p_gate.add_argument("--json", dest="as_json", action="store_true")

    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if not ns.subcmd:
        parser.print_help(sys.stderr)
        return 2

    cfg.emit_warnings()
    try:
        if ns.subcmd == "check-gate":
            report = evaluate_autopilot_gate(cfg, pr_number=ns.pr, base_ref=ns.base)
            if ns.as_json:
                json.dump(report, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                print(
                    f"Autopilot merge policy: {report['mergePolicy']} "
                    f"(head: {(report['head'] or 'none')[:12]}, policy: {report['policySource']})"
                )
                if report["patchId"]:
                    print(f"  Patch-ID: {report['patchId'][:12]} (base: {report['baseRef']})")
                if report["reasons"]:
                    for r in report["reasons"]:
                        print(f"  - hold: {r}")
                else:
                    print("  - clear: eligible for `qstack merge-watch <pr> --unattended`")
            return 0 if report["mergePolicy"] == "auto-merge-eligible" else 1

        base_dir = resolve_autopilot_dir(cfg)
        if not base_dir:
            raise RuntimeError("not inside a git checkout; cannot locate autopilot state")

        if ns.subcmd == "start":
            goal = ns.goal.strip()
            predicate = ns.predicate.strip()
            if not goal or not predicate:
                raise ValueError("--goal and --predicate must be non-empty")

            ap_defaults = (cfg.data.get("pace") or {}).get("autopilot") or {}
            max_iter = ns.max_iterations if ns.max_iterations is not None else int(ap_defaults.get("maxIterations", 8))
            max_stag = ns.max_stagnant if ns.max_stagnant is not None else int(ap_defaults.get("maxStagnant", 2))
            budget_m = ns.budget_minutes if ns.budget_minutes is not None else int(ap_defaults.get("budgetMinutes", 120))
            if max_iter < 1 or max_stag < 1 or budget_m < 1:
                raise ValueError("--max-iterations, --max-stagnant, and --budget-minutes must be >= 1")

            branch = git("branch", "--show-current", cwd=cfg.cwd) or ""
            issue_num = None
            if ns.issue:
                issue_num = parse_positive_int(ns.issue, "issue")
            elif branch:
                issue_num = extract_issue_number_from_branch(cfg, branch)

            base_ref_name, _ = resolve_base_ref(cfg)
            trail_path = resolve_trail_path(cfg, explicit_file=ns.trail, issue=issue_num)
            merge_policy, policy_reasons = _trusted_merge_policy_summary(cfg)

            with _autopilot_lock(base_dir):
                existing, _ = load_run(cfg, required=False, same_worktree_only=True)
                if existing and existing.get("status") == "running" and not ns.force:
                    raise RuntimeError(
                        f"autopilot run '{existing['id']}' is already running in this worktree (branch: {existing.get('branch')}); "
                        "use `qstack autopilot status`, `pause`, `finish`, or pass --force"
                    )
                if issue_num is not None and not ns.force:
                    for other, _opath in _list_runs(base_dir):
                        if other.get("issue") == issue_num and other.get("status") in ("running", "paused", "parked"):
                            raise RuntimeError(
                                f"issue #{issue_num} already has active autopilot run '{other['id']}' "
                                f"(status={other.get('status')}, worktree={other.get('worktree')}); "
                                "resume/finish it or pass --force"
                            )

                run_id = _make_run_id(base_dir, goal)
                head, _snap_lines, snap_digest = compute_tree_snapshot(cfg.cwd, exclude_paths=[trail_path])
                now = utc_now_iso()

                prior_rows, _ = read_trail_rows(trail_path)
                prior_span = prior_ts_range(prior_rows)
                start_why = f"Predicate: {predicate}"
                if prior_span:
                    start_why = f"Prior trail {prior_span}; Predicate: {predicate}"
                append_trail_row(
                    trail_path,
                    phase="start",
                    decision=f"Start autopilot ({ns.mode}): {goal}",
                    why=start_why,
                    evidence=f"run:{run_id}, commit {head[:12]}" if head != "(unborn)" else f"run:{run_id}",
                    result="open",
                    ts=now,
                )

                run_data = {
                    "id": run_id,
                    "revision": 0,
                    "mode": ns.mode,
                    "status": "running",
                    "goal": goal,
                    "predicate": predicate,
                    "predicateCmd": ns.predicate_cmd.strip() if ns.predicate_cmd else None,
                    "issue": issue_num,
                    "branch": branch or None,
                    "worktree": cfg.checkout,
                    "baseRef": base_ref_name,
                    "trailPath": trail_path,
                    "resumeNotePath": None,
                    "startedAt": now,
                    "updatedAt": now,
                    "endedAt": None,
                    "pausedAt": None,
                    "pausedSeconds": 0.0,
                    "limits": {
                        "maxIterations": max_iter,
                        "maxStagnant": max_stag,
                        "budgetMinutes": budget_m,
                    },
                    "counters": {
                        "iterations": 0,
                        "kept": 0,
                        "reverted": 0,
                        "stagnantStreak": 0,
                    },
                    "lastHead": head,
                    "lastSnapshotHash": snap_digest,
                    "history": [],
                    "stopReason": None,
                    "trailAuditedBy": None,
                }
                _save_run(base_dir, run_data, set_active=True)

            emit_event(cfg, "autopilot.start", {
                "runId": run_id,
                "mode": ns.mode,
                "issue": issue_num,
                "maxIterations": max_iter,
                "budgetMinutes": budget_m,
                "mergePolicy": merge_policy,
            })

            if ns.as_json:
                json.dump({"run": run_data, "mergePolicy": merge_policy, "policyReasons": policy_reasons}, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                print(f"Started autopilot run: {run_id} (mode: {ns.mode})")
                print(f"  Goal:         {goal}")
                print(f"  Predicate:    {predicate}")
                print(f"  Limits:       maxIterations={max_iter}, maxStagnant={max_stag}, budgetMinutes={budget_m}")
                print(f"  Merge policy: {merge_policy}" + (f" ({'; '.join(policy_reasons)})" if policy_reasons else ""))
                print(f"  Trail:        {trail_path}")
            return 0

        if ns.subcmd == "tick":
            claimed_met = bool(ns.predicate_met or ns.outcome == "verified")
            pred_head_before = None
            pred_snap_before = None
            with _autopilot_lock(base_dir):
                initial_run, _ = load_run(cfg, run_id=ns.run_id, required=True, same_worktree_only=True)
                if initial_run.get("status") != "running":
                    raise RuntimeError(
                        f"autopilot run '{initial_run['id']}' has status '{initial_run.get('status')}', not 'running' "
                        "(use `qstack autopilot resume` first)"
                    )
                resolved_run_id = initial_run["id"]
                expected_rev = int(initial_run.get("revision") or 0)
                target_dir = _require_run_worktree(initial_run)
                pred_cmd = initial_run.get("predicateCmd") if claimed_met else None
                if pred_cmd:
                    pred_head_before, _, pred_snap_before = compute_tree_snapshot(
                        target_dir, exclude_paths=_own_artifacts(initial_run)
                    )

            # Run external predicate command outside the global autopilot lock so parallel worktrees do not block.
            predicate_cmd_check = None
            if pred_cmd:
                cmd_ok, cmd_rc, cmd_snip = _run_predicate_cmd(pred_cmd, target_dir)
                predicate_cmd_check = {
                    "command": pred_cmd,
                    "passed": cmd_ok,
                    "exitCode": cmd_rc,
                    "output": cmd_snip,
                }

            with _autopilot_lock(base_dir):
                run_data, _ = load_run(cfg, run_id=resolved_run_id, required=True)
                if int(run_data.get("revision") or 0) != expected_rev:
                    raise RuntimeError(
                        f"autopilot run '{resolved_run_id}' was modified concurrently "
                        f"(expected revision {expected_rev}, found {run_data.get('revision')}); retry"
                    )
                if run_data.get("status") != "running":
                    raise RuntimeError(
                        f"autopilot run '{run_data['id']}' has status '{run_data.get('status')}', not 'running' "
                        "(use `qstack autopilot resume` first)"
                    )
                target_dir = _require_run_worktree(run_data)
                head, _snap_lines, snap_digest = compute_tree_snapshot(target_dir, exclude_paths=_own_artifacts(run_data))
                if predicate_cmd_check is not None:
                    tree_mutated = (head != pred_head_before) or (snap_digest != pred_snap_before)
                    predicate_cmd_check["headBefore"] = pred_head_before
                    predicate_cmd_check["headAfter"] = head
                    predicate_cmd_check["treeMutated"] = tree_mutated
                    if tree_mutated:
                        predicate_cmd_check["passed"] = False
                        prev_out = predicate_cmd_check.get("output") or ""
                        predicate_cmd_check["output"] = (
                            "HEAD or working tree changed during predicate command"
                            + (f" ({prev_out})" if prev_out else "")
                        )
                tree_changed = (head != run_data.get("lastHead")) or (snap_digest != run_data.get("lastSnapshotHash"))
                now = utc_now_iso()
                elapsed = _elapsed_minutes(run_data)

                counters = run_data["counters"]
                limits = run_data["limits"]
                counters["iterations"] += 1
                iter_n = counters["iterations"]
                predicate_met = claimed_met
                if predicate_cmd_check is not None and not predicate_cmd_check["passed"]:
                    predicate_met = False

                if predicate_met:
                    counters["kept"] += 1
                    counters["stagnantStreak"] = 0
                    stagnant_this = False
                elif predicate_cmd_check is not None and not predicate_cmd_check["passed"]:
                    counters["stagnantStreak"] += 1
                    stagnant_this = True
                elif ns.outcome == "advanced":
                    counters["kept"] += 1
                    if tree_changed:
                        counters["stagnantStreak"] = 0
                        stagnant_this = False
                    else:
                        counters["stagnantStreak"] += 1
                        stagnant_this = True
                elif ns.outcome == "reverted":
                    counters["reverted"] += 1
                    counters["stagnantStreak"] += 1
                    stagnant_this = True
                else:
                    stagnant_this = True

                action = "continue"
                breaker_reason = None
                if predicate_met:
                    action = "ready_to_finish"
                elif ns.outcome == "blocked":
                    action = "park"
                    breaker_reason = f"blocked: {ns.summary.strip()}"
                    run_data["status"] = "parked"
                    run_data["pausedAt"] = now
                    run_data["stopReason"] = breaker_reason
                elif elapsed >= limits["budgetMinutes"]:
                    action = "stop_budget"
                    breaker_reason = f"wall-clock budget reached ({elapsed:.1f}m >= {limits['budgetMinutes']}m)"
                    run_data["status"] = "parked"
                    run_data["pausedAt"] = now
                    run_data["stopReason"] = breaker_reason
                elif counters["iterations"] >= limits["maxIterations"]:
                    action = "stop_iterations"
                    breaker_reason = f"max iterations reached ({counters['iterations']}/{limits['maxIterations']})"
                    run_data["status"] = "parked"
                    run_data["pausedAt"] = now
                    run_data["stopReason"] = breaker_reason
                elif counters["stagnantStreak"] >= limits["maxStagnant"]:
                    action = "stop_stagnant"
                    breaker_reason = f"stagnant for {counters['stagnantStreak']} consecutive iterations (no measurable progress)"
                    run_data["status"] = "parked"
                    run_data["pausedAt"] = now
                    run_data["stopReason"] = breaker_reason
                elif predicate_cmd_check is not None and not predicate_cmd_check["passed"]:
                    action = "predicate_failed"
                    snip = f": {predicate_cmd_check['output']}" if predicate_cmd_check["output"] else ""
                    breaker_reason = (
                        f"predicate command failed (exit {predicate_cmd_check['exitCode']}): "
                        f"{predicate_cmd_check['command']}{snip}"
                    )

                phase = ns.phase.strip() if ns.phase else f"iter-{iter_n}"
                why = ns.why.strip() if ns.why else ns.summary.strip()
                if predicate_met:
                    trail_result = "predicate-met"
                elif predicate_cmd_check is not None and not predicate_cmd_check["passed"]:
                    trail_result = f"predicate-cmd-failed (exit {predicate_cmd_check['exitCode']})"
                elif action != "continue":
                    trail_result = f"{ns.outcome} ({action})"
                else:
                    trail_result = ns.outcome
                append_trail_row(
                    run_data["trailPath"],
                    phase=phase,
                    decision=ns.summary.strip(),
                    why=why,
                    evidence=ns.evidence.strip(),
                    result=trail_result,
                    ts=now,
                )

                run_data["lastHead"] = head
                run_data["lastSnapshotHash"] = snap_digest
                run_data["updatedAt"] = now
                hist_entry = {
                    "n": iter_n,
                    "ts": now,
                    "phase": phase,
                    "outcome": ns.outcome,
                    "predicateMet": predicate_met,
                    "treeChanged": tree_changed,
                    "stagnant": stagnant_this,
                    "action": action,
                    "head": head,
                    "evidence": ns.evidence.strip(),
                    "summary": ns.summary.strip(),
                }
                if predicate_cmd_check is not None:
                    hist_entry["predicateCmdCheck"] = predicate_cmd_check
                run_data["history"].append(hist_entry)
                _save_run(base_dir, run_data, set_active=True)

            if run_data.get("issue"):
                try:
                    from lib.pm import heartbeat_issue_claim
                    heartbeat_issue_claim(cfg, int(run_data["issue"]), quiet_missing=True, remote_if_due=True)
                except Exception:
                    pass

            emit_event(cfg, "autopilot.tick", {
                "runId": run_data["id"],
                "iteration": iter_n,
                "outcome": ns.outcome,
                "action": action,
                "treeChanged": tree_changed,
                "stagnantStreak": counters["stagnantStreak"],
            })
            if action in ("stop_budget", "stop_iterations", "stop_stagnant", "park"):
                emit_event(cfg, "autopilot.breaker", {
                    "runId": run_data["id"],
                    "action": action,
                    "reason": breaker_reason,
                })

            out_payload = {
                "runId": run_data["id"],
                "status": run_data["status"],
                "iteration": iter_n,
                "action": action,
                "reason": breaker_reason,
                "treeChanged": tree_changed,
                "predicateCmdCheck": predicate_cmd_check,
                "elapsedMinutes": round(elapsed, 2),
                "remainingIterations": max(0, limits["maxIterations"] - counters["iterations"]),
                "remainingMinutes": round(max(0.0, limits["budgetMinutes"] - elapsed), 2),
                "counters": counters,
                "trailPath": run_data["trailPath"],
            }
            if ns.as_json:
                json.dump(out_payload, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                print(
                    f"[{run_data['id']}] iter {iter_n}/{limits['maxIterations']} "
                    f"outcome={ns.outcome} treeChanged={tree_changed} stagnant={counters['stagnantStreak']}/{limits['maxStagnant']} "
                    f"=> {action}"
                )
                if breaker_reason:
                    label = "Predicate failed" if action == "predicate_failed" else "Parked"
                    print(f"  {label}: {breaker_reason}")
            return 0 if action in ("continue", "ready_to_finish") else 1

        if ns.subcmd == "status":
            if ns.show_all:
                runs = [data for data, _ in _list_runs(base_dir)]
                if ns.as_json:
                    json.dump({"runs": runs}, sys.stdout, indent=2, ensure_ascii=False)
                    print()
                else:
                    if not runs:
                        print("(no autopilot runs)")
                    for r in runs:
                        c = r["counters"]
                        lim = r["limits"]
                        print(f"{r['id']}  [{r['status']:9}]  {c['iterations']}/{lim['maxIterations']} iters  {r['goal']}")
                return 0

            run_data, _ = load_run(cfg, run_id=ns.run_id, required=False)
            if not run_data:
                if ns.as_json:
                    json.dump({"run": None}, sys.stdout, indent=2, ensure_ascii=False)
                    print()
                else:
                    print("(no active autopilot run)")
                return 0
            elapsed = _elapsed_minutes(run_data)
            merge_policy, policy_reasons = _trusted_merge_policy_summary(cfg)
            rows, _ = read_trail_rows(run_data["trailPath"])
            recent = [{k: v for k, v in r.items() if k != "_line"} for r in rows[-5:]]
            payload = {
                "run": run_data,
                "elapsedMinutes": round(elapsed, 2),
                "remainingIterations": max(0, run_data["limits"]["maxIterations"] - run_data["counters"]["iterations"]),
                "remainingMinutes": round(max(0.0, run_data["limits"]["budgetMinutes"] - elapsed), 2),
                "mergePolicy": merge_policy,
                "policyReasons": policy_reasons,
                "recentTrail": recent,
            }
            if ns.as_json:
                json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                c = run_data["counters"]
                lim = run_data["limits"]
                print(f"Autopilot run: {run_data['id']} [{run_data['status']}]")
                print(f"  Goal:         {run_data['goal']}")
                print(f"  Predicate:    {run_data['predicate']}")
                print(f"  Progress:     {c['iterations']}/{lim['maxIterations']} iters (kept={c['kept']}, reverted={c['reverted']}, stagnant={c['stagnantStreak']}/{lim['maxStagnant']})")
                print(f"  Time:         {elapsed:.1f}/{lim['budgetMinutes']}m")
                print(f"  Merge policy: {merge_policy}" + (f" ({'; '.join(policy_reasons)})" if policy_reasons else ""))
                print(f"  Trail:        {run_data['trailPath']} ({len(rows)} rows)")
                if run_data.get("stopReason"):
                    print(f"  Stop reason:  {run_data['stopReason']}")
                if run_data.get("resumeNotePath"):
                    print(f"  Resume note:  {run_data['resumeNotePath']}")
            return 0

        if ns.subcmd == "pause":
            with _autopilot_lock(base_dir):
                run_data, _ = load_run(cfg, run_id=ns.run_id, required=True, same_worktree_only=True)
                if run_data.get("status") in ("completed", "aborted"):
                    raise RuntimeError(f"cannot pause finished run '{run_data['id']}' (status: {run_data['status']})")
                target_dir = _require_run_worktree(run_data)
                note_path = _resolve_resume_note_path(cfg, base_dir, run_data)
                artifacts = _own_artifacts(run_data, extra=(note_path,))
                wip_sha = None
                if ns.wip_commit:
                    wip_sha, dirty_lines = _make_wip_commit(target_dir, run_data["id"], ns.reason, exclude_paths=artifacts)
                else:
                    dirty_lines = _dirty_lines(target_dir, exclude_paths=artifacts)

                head, _snap_lines, snap_digest = compute_tree_snapshot(target_dir, exclude_paths=artifacts)
                now = utc_now_iso()
                run_data["status"] = "paused"
                run_data["updatedAt"] = now
                if not run_data.get("pausedAt"):
                    run_data["pausedAt"] = now
                run_data["stopReason"] = ns.reason.strip()
                run_data["lastHead"] = head
                run_data["lastSnapshotHash"] = snap_digest
                _write_resume_note(note_path, run_data, ns.reason.strip(), ns.next_step.strip(), wip_sha, dirty_lines)
                run_data["resumeNotePath"] = note_path
                _save_run(base_dir, run_data, set_active=True)

                ev_ptr = f"commit {wip_sha[:12]}, {note_path}" if wip_sha else note_path
                append_trail_row(
                    run_data["trailPath"],
                    phase="pause",
                    decision=f"Pause autopilot: {ns.reason.strip()}",
                    why=f"Next on resume: {ns.next_step.strip()}",
                    evidence=ev_ptr,
                    result="paused",
                    ts=now,
                )
            emit_event(cfg, "autopilot.pause", {"runId": run_data["id"], "wipCommit": wip_sha, "dirty": bool(dirty_lines)})

            out_payload = {
                "runId": run_data["id"],
                "status": "paused",
                "head": head,
                "wipCommit": wip_sha,
                "treeClean": not dirty_lines,
                "resumeNotePath": note_path,
                "trailPath": run_data["trailPath"],
            }
            if ns.as_json:
                json.dump(out_payload, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                print(f"Paused autopilot run: {run_data['id']}")
                print(f"  HEAD:        {head[:12]}" + (f" (new wip commit {wip_sha[:12]})" if wip_sha else ""))
                print(f"  Tree clean:  {'yes' if not dirty_lines else f'no ({len(dirty_lines)} dirty)'}")
                print(f"  Resume note: {note_path}")
                print(f"  Next step:   {ns.next_step.strip()}")
            return 0

        if ns.subcmd == "resume":
            if ns.extra_iterations < 0 or ns.extra_minutes < 0:
                raise ValueError("--extra-iterations and --extra-minutes must be >= 0")

            with _autopilot_lock(base_dir):
                run_data, _ = load_run(
                    cfg,
                    run_id=ns.run_id,
                    required=True,
                    same_worktree_only=True,
                    allow_unique_resumable=True,
                )
                if run_data.get("status") not in ("paused", "parked"):
                    raise RuntimeError(
                        f"autopilot run '{run_data['id']}' has status '{run_data.get('status')}'; only paused or parked runs can be resumed"
                    )

                target_dir = _require_run_worktree(run_data)
                head, _snap_lines, snap_digest = compute_tree_snapshot(target_dir, exclude_paths=_own_artifacts(run_data))
                prior_head = run_data.get("lastHead")
                now = utc_now_iso()

                if ns.extra_iterations:
                    run_data["limits"]["maxIterations"] += ns.extra_iterations
                if ns.extra_minutes:
                    run_data["limits"]["budgetMinutes"] += ns.extra_minutes

                prior_rows, _ = read_trail_rows(run_data["trailPath"])
                span = prior_ts_range(prior_rows)
                agent_label = ns.agent_id.strip() if ns.agent_id else f"resume-{utc_now_iso()}"
                append_trail_row(
                    run_data["trailPath"],
                    phase="start",
                    decision=f"Resume autopilot run {run_data['id']}",
                    why=f"Prior trail range: {span or 'empty'}; inherited prior verified work without redoing it",
                    evidence=f"agent:{agent_label}, commit {head[:12]}" if head != "(unborn)" else f"agent:{agent_label}",
                    result="open",
                    ts=now,
                )

                if run_data.get("pausedAt"):
                    paused_dt = parse_iso_utc(run_data["pausedAt"])
                    now_dt = parse_iso_utc(now)
                    if paused_dt is not None and now_dt is not None and now_dt > paused_dt:
                        run_data["pausedSeconds"] = float(run_data.get("pausedSeconds") or 0.0) + (now_dt - paused_dt).total_seconds()
                run_data["pausedAt"] = None
                run_data["status"] = "running"
                run_data["stopReason"] = None
                run_data["updatedAt"] = now
                run_data["counters"]["stagnantStreak"] = 0
                run_data["lastHead"] = head
                run_data["lastSnapshotHash"] = snap_digest
                _save_run(base_dir, run_data, set_active=True)

            emit_event(cfg, "autopilot.resume", {
                "runId": run_data["id"],
                "extraIterations": ns.extra_iterations,
                "extraMinutes": ns.extra_minutes,
            })

            recent = [{k: v for k, v in r.items() if k != "_line"} for r in prior_rows[-5:]]
            payload = {
                "run": run_data,
                "priorHead": prior_head,
                "currentHead": head,
                "headMovedSincePause": prior_head != head,
                "recentTrail": recent,
            }
            if ns.as_json:
                json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                print(f"Resumed autopilot run: {run_data['id']}")
                print(f"  Goal:        {run_data['goal']}")
                print(f"  Predicate:   {run_data['predicate']}")
                print(f"  HEAD:        {head[:12]}" + (f" (moved from {str(prior_head)[:12]})" if prior_head and prior_head != head else " (unchanged)"))
                print(f"  Limits:      {run_data['counters']['iterations']}/{run_data['limits']['maxIterations']} iters, budget={run_data['limits']['budgetMinutes']}m")
                if run_data.get("resumeNotePath"):
                    print(f"  Resume note: {run_data['resumeNotePath']}")
                print(f"  Trail:       {run_data['trailPath']} ({len(prior_rows)} prior rows)")
            return 0

        if ns.subcmd == "finish":
            pred_cmd_to_run = None
            pred_target_dir = None
            pred_head_before = None
            pred_snap_before = None
            predicate_verified = None
            predicate_cmd_check = None

            with _autopilot_lock(base_dir):
                initial_run, _ = load_run(cfg, run_id=ns.run_id, required=True, same_worktree_only=True)
                resolved_run_id = initial_run["id"]
                expected_rev = int(initial_run.get("revision") or 0)
                cur_status = initial_run.get("status")
                if cur_status in ("completed", "aborted"):
                    raise RuntimeError(f"autopilot run '{resolved_run_id}' is already finalized (status: {cur_status})")

                if ns.outcome == "completed":
                    if cur_status != "running":
                        raise RuntimeError(
                            f"cannot finish autopilot run '{resolved_run_id}' as completed from status '{cur_status}' "
                            "(resume and verify first)"
                        )
                    pred_cmd = initial_run.get("predicateCmd")
                    history = list(initial_run.get("history") or [])
                    if pred_cmd:
                        wt_path = initial_run.get("worktree")
                        if wt_path and os.path.isdir(wt_path):
                            pred_target_dir = _require_run_worktree(initial_run)
                            pred_head_before, _, pred_snap_before = compute_tree_snapshot(
                                pred_target_dir, exclude_paths=_own_artifacts(initial_run)
                            )
                            pred_cmd_to_run = pred_cmd
                        else:
                            last_tick = history[-1] if history else None
                            last_tick_passed = (
                                isinstance(last_tick, dict)
                                and last_tick.get("predicateMet") is True
                                and isinstance(last_tick.get("predicateCmdCheck"), dict)
                                and last_tick["predicateCmdCheck"].get("passed") is True
                                and not last_tick["predicateCmdCheck"].get("treeMutated")
                            )
                            if not last_tick_passed:
                                raise RuntimeError(
                                    f"cannot finish autopilot run '{resolved_run_id}' as completed: "
                                    f"worktree {wt_path or '(none)'} is missing and the latest tick did not cleanly pass --predicate-cmd"
                                )
                            merged_ok, merged_ref = _commit_merged_into_default(cfg, initial_run, last_tick.get("head"))
                            if not merged_ok:
                                raise RuntimeError(
                                    f"cannot finish autopilot run '{resolved_run_id}' as completed: "
                                    f"worktree {wt_path or '(none)'} is missing and verified commit "
                                    f"{str(last_tick.get('head') or '')[:12]} is not merged into the default branch"
                                )
                            predicate_verified = True
                            predicate_cmd_check = dict(last_tick["predicateCmdCheck"])
                            predicate_cmd_check["reusedAfterMergeCleanup"] = True
                            predicate_cmd_check["mergedInto"] = merged_ref
                    else:
                        if not any(h.get("predicateMet") is True for h in history):
                            raise RuntimeError(
                                f"cannot finish autopilot run '{resolved_run_id}' as completed: "
                                "no tick has verified the exit predicate (`--predicate-met` or `--outcome verified`)"
                            )
                        predicate_verified = False

            if pred_cmd_to_run:
                cmd_ok, cmd_rc, cmd_snip = _run_predicate_cmd(pred_cmd_to_run, pred_target_dir)
                predicate_cmd_check = {
                    "command": pred_cmd_to_run,
                    "passed": cmd_ok,
                    "exitCode": cmd_rc,
                    "output": cmd_snip,
                    "headBefore": pred_head_before,
                }
                if not cmd_ok:
                    if ns.as_json:
                        json.dump({
                            "ok": False,
                            "error": "predicate command failed",
                            "predicateCmdCheck": predicate_cmd_check,
                        }, sys.stdout, indent=2, ensure_ascii=False)
                        print()
                    else:
                        snip = f": {cmd_snip}" if cmd_snip else ""
                        print(
                            f"qstack: refusing to finish as completed: predicate command failed "
                            f"(exit {cmd_rc}): {pred_cmd_to_run}{snip}",
                            file=sys.stderr,
                        )
                    return 1
                predicate_verified = True

            with _autopilot_lock(base_dir):
                run_data, _ = load_run(cfg, run_id=resolved_run_id, required=True)
                if int(run_data.get("revision") or 0) != expected_rev:
                    raise RuntimeError(
                        f"autopilot run '{resolved_run_id}' was modified concurrently "
                        f"(expected revision {expected_rev}, found {run_data.get('revision')}); retry"
                    )
                if run_data.get("status") in ("completed", "aborted"):
                    raise RuntimeError(f"autopilot run '{resolved_run_id}' is already finalized (status: {run_data.get('status')})")
                if ns.outcome == "completed" and run_data.get("status") != "running":
                    raise RuntimeError(
                        f"cannot finish autopilot run '{resolved_run_id}' as completed from status '{run_data.get('status')}'"
                    )
                if pred_cmd_to_run:
                    verify_dir = _require_run_worktree(run_data)
                    pred_head_after, _, pred_snap_after = compute_tree_snapshot(
                        verify_dir, exclude_paths=_own_artifacts(run_data)
                    )
                    tree_mutated = (pred_head_after != pred_head_before) or (pred_snap_after != pred_snap_before)
                    predicate_cmd_check["headAfter"] = pred_head_after
                    predicate_cmd_check["treeMutated"] = tree_mutated
                    if tree_mutated:
                        predicate_cmd_check["passed"] = False
                        predicate_cmd_check["output"] = "HEAD or working tree changed during predicate command"
                        if ns.as_json:
                            json.dump({
                                "ok": False,
                                "error": "HEAD or working tree changed during predicate command",
                                "predicateCmdCheck": predicate_cmd_check,
                            }, sys.stdout, indent=2, ensure_ascii=False)
                            print()
                        else:
                            print(
                                "qstack: refusing to finish as completed: HEAD or working tree changed during predicate command",
                                file=sys.stderr,
                            )
                        return 1

                trail_audit = audit_trail(cfg, run_data["trailPath"])
                if ns.strict_trail and ns.outcome == "completed" and not trail_audit["ok"]:
                    if ns.as_json:
                        json.dump({"ok": False, "error": "trail audit-check failed", "trailAudit": trail_audit}, sys.stdout, indent=2, ensure_ascii=False)
                        print()
                    else:
                        print(f"qstack: refusing to finish as completed: trail audit failed for {run_data['trailPath']}", file=sys.stderr)
                    return 1

                now = utc_now_iso()
                ev = ns.evidence.strip() if ns.evidence else f"commit {str(run_data.get('lastHead') or '')[:12]}"
                why = f"Final outcome: {ns.outcome}" + (f"; trail audited by {ns.audited_by.strip()}" if ns.audited_by else "")
                append_trail_row(
                    run_data["trailPath"],
                    phase="finish",
                    decision=ns.summary.strip(),
                    why=why,
                    evidence=ev,
                    result=ns.outcome,
                    ts=now,
                )
                run_data["status"] = ns.outcome
                run_data["stopReason"] = ns.summary.strip()
                run_data["updatedAt"] = now
                if ns.outcome == "parked":
                    if not run_data.get("pausedAt"):
                        run_data["pausedAt"] = now
                else:
                    run_data["endedAt"] = now
                if ns.outcome == "completed":
                    run_data["predicateVerified"] = bool(predicate_verified)
                    if predicate_cmd_check is not None:
                        run_data["finalPredicateCmdCheck"] = predicate_cmd_check
                if ns.audited_by:
                    run_data["trailAuditedBy"] = ns.audited_by.strip()
                _save_run(base_dir, run_data, set_active=(ns.outcome == "parked"))

            if ns.outcome in ("completed", "aborted") and run_data.get("issue"):
                try:
                    from lib.pm import release_issue_claim
                    release_issue_claim(
                        cfg,
                        int(run_data["issue"]),
                        worktree_override=run_data.get("worktree"),
                        quiet_missing=True,
                    )
                except Exception:
                    pass

            emit_event(cfg, "autopilot.finish", {
                "runId": run_data["id"],
                "outcome": ns.outcome,
                "iterations": run_data["counters"]["iterations"],
                "kept": run_data["counters"]["kept"],
                "reverted": run_data["counters"]["reverted"],
                "auditedBy": run_data.get("trailAuditedBy"),
                "predicateVerified": predicate_verified,
            })

            if ns.as_json:
                out_fin = {"run": run_data, "trailAudit": trail_audit}
                if ns.outcome == "completed":
                    out_fin["predicateVerified"] = bool(predicate_verified)
                    if predicate_cmd_check is not None:
                        out_fin["predicateCmdCheck"] = predicate_cmd_check
                json.dump(out_fin, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                print(f"Finished autopilot run: {run_data['id']} [{ns.outcome}]")
                print(f"  Summary:    {ns.summary.strip()}")
                print(f"  Iterations: {run_data['counters']['iterations']} (kept={run_data['counters']['kept']}, reverted={run_data['counters']['reverted']})")
                if ns.outcome == "completed":
                    p_label = "verified (predicateCmd passed)" if predicate_verified else "self-attested (no predicateCmd)"
                    print(f"  Predicate:  {p_label}")
                print(f"  Trail:      {run_data['trailPath']} (audit_ok={trail_audit['ok']})")
                if run_data.get("trailAuditedBy"):
                    print(f"  Audited by: {run_data['trailAuditedBy']}")
            return 0
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2
    except (RuntimeError, TimeoutError) as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 1
    return 2
