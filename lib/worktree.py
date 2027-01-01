"""Worktree inspection, leftover detection, guarded sweep, and post-merge cleanup."""

import argparse
import collections
import contextlib
import datetime
import fnmatch
import json
import os
import subprocess
import sys
import time

from lib import PLUGIN_ROOT
from lib.common import file_lock, gh_json, git, read_json, run_cmd, write_atomic
from lib.config import load_trusted_team_config
from lib.events import emit_event, parse_iso_utc

# A merged worktree that merge-watch did not remove may still serve a follow-up in a live session,
# so the unattended sweep leaves it alone for this long after the merge.
MERGED_SWEEP_GRACE = datetime.timedelta(hours=24)
BACKGROUND_SWEEP_INTERVAL_SECONDS = 60 * 60
# Fewer than this many stuck worktrees is not worth a line in every session.
STUCK_WORKTREES_NOTICE = 5
OWN_WORKTREE_FILE = "qstack-worktree"


def parse_worktree_list_porcelain(output):
    """Parse `git worktree list --porcelain -z` (NUL-delimited; supports newlines in paths)."""
    entries = []
    current = None
    tokens = (output or "").split("\0") if "\0" in (output or "") else (output or "").splitlines()
    for line in tokens:
        if line == "":
            current = None
        elif line.startswith("worktree "):
            current = {"path": line[len("worktree "):], "branch": None, "head": None, "bare": False, "locked": False}
            entries.append(current)
        elif line.startswith("HEAD ") and current is not None:
            current["head"] = line[len("HEAD "):]
        elif line == "bare" and current is not None:
            current["bare"] = True
        elif (line == "locked" or line.startswith("locked ")) and current is not None:
            current["locked"] = True
        elif line.startswith("branch ") and current is not None:
            ref = line[len("branch "):]
            current["branch"] = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
    return entries


def classify_ignored(path, worktree_cfg):
    """Why an ignored path is safe to delete at teardown, or None when it is not known to be."""
    path = path.rstrip("/")
    parts = path.split("/")
    for name in worktree_cfg["regenerable"]:
        if "/" in name:
            if f"/{name}/" in f"/{path}/":
                return "regenerable"
        elif any(fnmatch.fnmatchcase(part, name) for part in parts):
            return "regenerable"
    if any(path == entry.rstrip("/") or path.startswith(entry.rstrip("/") + "/") for entry in worktree_cfg["linked"]):
        return "linked from the main checkout"
    if any(fnmatch.fnmatchcase(path, pattern) for pattern in worktree_cfg["copied"]):
        return "copied from the main checkout"
    return None


def _dir_may_contain_allowed(dir_path, worktree_cfg):
    """True when at least one linked/copied pattern could match a path inside dir_path."""
    dparts = dir_path.rstrip("/").split("/")
    for entry in (*worktree_cfg["linked"], *worktree_cfg["copied"]):
        eparts = entry.rstrip("/").split("/")
        if "**" in eparts[: len(dparts) + 1]:
            return True
        if len(eparts) > len(dparts) and all(
            fnmatch.fnmatchcase(dp, ep) for dp, ep in zip(dparts, eparts)
        ):
            return True
    return False


def find_worktree_leftovers(cfg, wt_path, worktree_cfg=None):
    """Return ignored paths inside `wt_path` that are NOT regenerable, linked, or copied."""
    out = run_cmd(["git", "status", "--porcelain", "-z", "--ignored=matching"], cwd=wt_path)
    if out.returncode != 0:
        raise ValueError(f"{wt_path} is not a git worktree")
    tokens = out.stdout.split("\x00")
    ignored = []
    idx = 0
    while idx < len(tokens):
        entry = tokens[idx]
        if not entry:
            idx += 1
            continue
        code = entry[:2]
        if code == "!!":
            ignored.append(entry[3:])
        idx += 2 if code[0] in ("R", "C") or code[1] in ("R", "C") else 1

    wt_cfg = worktree_cfg if worktree_cfg is not None else load_trusted_team_config(cfg, fetch=False)[0]["worktree"]
    wt_root = os.path.realpath(wt_path)
    leftovers = []
    for p in ignored:
        if classify_ignored(p, wt_cfg) is not None:
            continue
        if p.endswith("/") and _dir_may_contain_allowed(p, wt_cfg):
            full_dir = os.path.join(wt_root, p.rstrip("/"))
            if os.path.isdir(full_dir) and not os.path.islink(full_dir):
                dir_leftovers = []
                found_any = False
                for cur_root, dirnames, filenames in os.walk(full_dir, followlinks=False):
                    rel_root = os.path.relpath(cur_root, wt_root).replace(os.sep, "/")
                    kept_dirs = []
                    for dname in sorted(dirnames):
                        rel_d = f"{rel_root}/{dname}"
                        d_full = os.path.join(cur_root, dname)
                        if classify_ignored(rel_d, wt_cfg) is not None:
                            found_any = True
                            continue
                        if os.path.islink(d_full):
                            found_any = True
                            dir_leftovers.append(rel_d)
                            continue
                        if _dir_may_contain_allowed(rel_d + "/", wt_cfg):
                            kept_dirs.append(dname)
                        else:
                            found_any = True
                            dir_leftovers.append(rel_d + "/")
                    dirnames[:] = kept_dirs
                    for fname in sorted(filenames):
                        found_any = True
                        rel_f = f"{rel_root}/{fname}"
                        if classify_ignored(rel_f, wt_cfg) is None:
                            dir_leftovers.append(rel_f)
                if not found_any:
                    leftovers.append(p)
                else:
                    leftovers.extend(dir_leftovers)
                continue
        leftovers.append(p)
    return leftovers


def cmd_worktree_leftovers(cfg, args):
    """Exit 0: every ignored file is regenerable, a link or a copy. Exit 1: leftovers printed."""
    if len(args) != 1:
        print("usage: qstack worktree-leftovers <worktree-path>", file=sys.stderr)
        return 2
    try:
        leftovers = find_worktree_leftovers(cfg, args[0])
    except (ValueError, RuntimeError) as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2

    for path in leftovers:
        print(path)
    if not leftovers:
        print("(none: every ignored file is regenerable, a link or a copy)")
    return 1 if leftovers else 0


def _active_autopilot_worktrees(cfg):
    """Return `(active_map, error_reason)` for all non-terminal autopilot runs in this repo (fail closed)."""
    try:
        from lib.autopilot import resolve_autopilot_dir
        base_dir = resolve_autopilot_dir(cfg)
        if not base_dir:
            return {}, None
        rdir = os.path.join(base_dir, "runs")
        if not os.path.isdir(rdir):
            return {}, None
        active = {}
        corrupt = []
        for name in sorted(os.listdir(rdir)):
            if not name.endswith(".json"):
                continue
            p = os.path.join(rdir, name)
            try:
                with open(p, encoding="utf-8") as fh:
                    run_data = json.load(fh)
            except (OSError, ValueError):
                corrupt.append(name)
                continue
            if not isinstance(run_data, dict) or not run_data.get("id"):
                corrupt.append(name)
                continue
            if run_data.get("status") in ("running", "paused", "parked") and run_data.get("worktree"):
                active[os.path.realpath(run_data["worktree"])] = run_data.get("id") or "active"
        if corrupt:
            return active, f"unreadable/corrupt autopilot run manifest(s): {', '.join(corrupt[:3])}"
        return active, None
    except Exception as err:
        return {}, f"could not inspect autopilot runs ({err})"


def _autopilot_keep_reason(real_wt, active, state_err):
    """Why autopilot state forbids removing `real_wt`, or None. Unreadable state forbids every removal."""
    if real_wt in active:
        return f"bound to active autopilot run '{active[real_wt]}'"
    return f"autopilot protection fail-closed: {state_err}" if state_err else None


def _managed_prefix(main_checkout, wt_cfg):
    return os.path.realpath(os.path.join(main_checkout, wt_cfg.get("dir") or ".worktree")) + os.sep


def _worktree_git_dir(wt_path):
    """The worktree's own git directory, or None when its `.git` file cannot be read."""
    real_wt = os.path.realpath(wt_path)
    try:
        with open(os.path.join(real_wt, ".git"), encoding="utf-8") as fh:
            return os.path.join(real_wt, fh.read().strip().removeprefix("gitdir: "))
    except (OSError, UnicodeDecodeError):
        return None


def mark_own_worktree(wt_path):
    """Record that qstack made this worktree, so a sweep may remove it from a folder it shares with the app."""
    git_dir = _worktree_git_dir(wt_path)
    if git_dir:
        with open(os.path.join(git_dir, OWN_WORKTREE_FILE), "w", encoding="utf-8"):
            pass


def is_desktop_worktree(main_checkout, wt_path):
    """True when Claude Desktop made this worktree, wherever its Worktree location setting put it.

    The app leaves an empty `claude-desktop-worktree` file in the worktree's own git directory. A folder
    under `.claude/worktrees/` counts without it, unless qstack marked it as its own: other tools
    make worktrees there too."""
    git_dir = _worktree_git_dir(wt_path)
    if git_dir and os.path.lexists(os.path.join(git_dir, "claude-desktop-worktree")):
        return True
    app_folder = os.path.realpath(os.path.join(main_checkout, ".claude", "worktrees")) + os.sep
    if not os.path.realpath(wt_path).startswith(app_folder):
        return False
    return not (git_dir and os.path.isfile(os.path.join(git_dir, OWN_WORKTREE_FILE)))


def count_desktop_worktrees(main_checkout):
    """How many worktrees belong to Claude Desktop. No sweep removes them, so its report has to name them."""
    listed = run_cmd(["git", "worktree", "list", "--porcelain", "-z"], cwd=main_checkout)
    return sum(
        os.path.isdir(w["path"]) and is_desktop_worktree(main_checkout, w["path"])  # a missing one is MISSING
        for w in parse_worktree_list_porcelain(listed.stdout)
    )


def scan_worktrees(cfg, fetch=True, worktree_cfg=None, managed_only=False, app_worktrees=False):
    """Scan all linked worktrees and classify each as REMOVABLE, KEEP, DESKTOP-APP, or MISSING.

    With `app_worktrees`, one Claude Desktop made is classified like any other and carries
    `desktopApp`. Only a caller that then applies `keep_unless_pr_merged` may pass it: a session that
    started a minute ago is also "merged, clean, not ahead"."""
    if not cfg.main_checkout:
        raise RuntimeError("not inside a git checkout")
    main_checkout = cfg.main_checkout
    trusted_data, _source = load_trusted_team_config(cfg, fetch=fetch)
    wt_cfg = worktree_cfg if worktree_cfg is not None else trusted_data["worktree"]
    default_branch = trusted_data["repo"]["defaultBranch"]
    remote_ref = f"refs/remotes/origin/{default_branch}"

    ref_check = run_cmd(["git", "rev-parse", "--verify", f"{remote_ref}^{{commit}}"], cwd=main_checkout)
    if ref_check.returncode != 0:
        if fetch:
            fetched = run_cmd(["git", "fetch", "origin", default_branch, "--quiet"], cwd=main_checkout)
            if fetched.returncode == 0:
                ref_check = run_cmd(["git", "rev-parse", "--verify", f"{remote_ref}^{{commit}}"], cwd=main_checkout)
    if ref_check.returncode != 0:
        raise RuntimeError(
            f"remote tracking ref 'origin/{default_branch}' not found; run 'git fetch origin {default_branch}' or check repo.defaultBranch"
        )

    wt_out = run_cmd(["git", "worktree", "list", "--porcelain", "-z"], cwd=main_checkout)
    if wt_out.returncode != 0:
        raise RuntimeError((wt_out.stderr or wt_out.stdout or "git worktree list failed").strip())

    real_main = os.path.realpath(main_checkout)
    antigravity_prefix = os.path.realpath(os.path.expanduser(os.path.join("~", ".gemini", "antigravity", "worktrees"))) + os.sep
    active_autopilot_wts, autopilot_state_err = _active_autopilot_worktrees(cfg)
    entries = []
    for raw in parse_worktree_list_porcelain(wt_out.stdout):
        wt_path = raw["path"]
        if os.path.realpath(wt_path) == real_main:
            continue
        if (
            managed_only
            and not os.path.realpath(wt_path).startswith(_managed_prefix(main_checkout, wt_cfg))
            and not (app_worktrees and is_desktop_worktree(main_checkout, wt_path))
        ):
            continue
        branch = raw.get("branch")
        label = branch or "(detached)"
        if not os.path.isdir(wt_path):
            entries.append({
                "path": wt_path,
                "branch": branch,
                "label": label,
                "status": "MISSING",
                "merged": False,
                "dirty": 0,
                "ahead": None,
                "leftovers": [],
                "reasons": ["directory missing on disk (run 'git worktree prune')"],
            })
            continue

        cur_branch_res = run_cmd(["git", "branch", "--show-current"], cwd=wt_path)
        if cur_branch_res.returncode == 0 and cur_branch_res.stdout.strip():
            branch = cur_branch_res.stdout.strip()
            label = branch
        ref = branch or "HEAD"

        merged = run_cmd(["git", "merge-base", "--is-ancestor", ref, remote_ref], cwd=wt_path).returncode == 0
        dirty_res = run_cmd(["git", "status", "--porcelain"], cwd=wt_path)
        dirty_count = len([ln for ln in dirty_res.stdout.splitlines() if ln.strip()]) if dirty_res.returncode == 0 else -1
        ahead_res = run_cmd(["git", "rev-list", "--count", f"{remote_ref}..{ref}"], cwd=wt_path)
        ahead = int(ahead_res.stdout.strip()) if ahead_res.returncode == 0 and ahead_res.stdout.strip().isdigit() else None
        try:
            leftovers = find_worktree_leftovers(cfg, wt_path, worktree_cfg=wt_cfg)
        except ValueError as err:
            leftovers = [f"(unreadable: {err})"]

        real_wt = os.path.realpath(wt_path)
        app_made = is_desktop_worktree(main_checkout, wt_path)
        if app_made and not app_worktrees:
            entries.append({
                "path": wt_path,
                "branch": branch,
                "label": label,
                "status": "DESKTOP-APP",
                "merged": merged,
                "dirty": dirty_count,
                "ahead": ahead,
                "leftovers": leftovers,
                "reasons": ["owned by Claude Desktop; archive in app"],
            })
            continue

        if real_wt.startswith(antigravity_prefix):
            entries.append({
                "path": wt_path,
                "branch": branch,
                "label": label,
                "status": "KEEP",
                "merged": merged,
                "dirty": dirty_count,
                "ahead": ahead,
                "leftovers": leftovers,
                "reasons": ["owned by Antigravity swarm (~/.gemini/antigravity/worktrees/*)"],
            })
            continue

        reasons = []
        if not merged:
            reasons.append(f"not merged into origin/{default_branch}")
        if dirty_count < 0:
            reasons.append("git status failed")
        elif dirty_count > 0:
            reasons.append(f"{dirty_count} dirty file(s)")
        if ahead is None:
            reasons.append(f"could not count commits ahead of origin/{default_branch}")
        elif ahead > 0:
            reasons.append(f"{ahead} commit(s) ahead of origin/{default_branch}")
        if leftovers:
            reasons.append(f"{len(leftovers)} non-regenerable leftover(s)")
        if raw.get("locked"):
            reasons.append("locked (git worktree lock)")
        autopilot_reason = _autopilot_keep_reason(real_wt, active_autopilot_wts, autopilot_state_err)
        if autopilot_reason:
            reasons.append(autopilot_reason)

        status = "REMOVABLE" if not reasons else "KEEP"
        entries.append({
            "path": wt_path,
            "branch": branch,
            "head": git("rev-parse", "--verify", "HEAD", cwd=wt_path),
            "desktopApp": app_made,
            "label": label,
            "status": status,
            "merged": merged,
            "dirty": dirty_count,
            "ahead": ahead,
            "leftovers": leftovers,
            "reasons": reasons,
        })
    return entries


def _process_cwds():
    """Real cwd of every visible process, or None when they cannot be listed."""
    if os.path.isdir("/proc/self"):
        cwds = set()
        for pid in os.listdir("/proc"):
            if pid.isdigit():
                try:
                    cwds.add(os.path.realpath(os.readlink(f"/proc/{pid}/cwd")))
                except OSError:
                    continue
        return cwds or None
    # lsof exits 1 when it cannot read some processes; our own cwd is always in a usable listing.
    out = run_cmd(["lsof", "-a", "-d", "cwd", "-Fn"])
    return {os.path.realpath(ln[1:]) for ln in out.stdout.splitlines() if ln.startswith("n/")} or None


def _in_use(wt, cwds):
    """Why the running processes forbid removing `wt`, or None. Fails closed."""
    if cwds is None:
        return "could not list running processes"
    real_wt = os.path.realpath(wt)
    if any(c == real_wt or c.startswith(real_wt + os.sep) for c in cwds):
        return "a running process is using it"
    return None


def _app_reuse_reason(entry):
    """Why a worktree Claude Desktop made may no longer be removed, or None.

    The app hands a finished session's folder to a new session within seconds, under its old name, and
    a sweep that deletes dependencies runs for minutes after its scan. So look again just before."""
    wt = entry["path"]
    head = git("rev-parse", "--verify", "HEAD", cwd=wt)
    if not head or head != entry["head"] or git("branch", "--show-current", cwd=wt) != entry["branch"]:
        return "Claude Desktop gave it to another session since the scan"
    return _in_use(wt, _process_cwds())


def _unattended_keep_reason(entry, repo_slug, cwds, now):
    """Why the unattended sweep must keep a REMOVABLE worktree, or None. Fails closed.

    REMOVABLE alone is not enough without a person reading the list: a worktree created a minute ago
    with no commit yet is also "merged, clean, not ahead". Only a merged PR for this exact HEAD counts.
    """
    wt, branch = entry["path"], entry.get("branch")
    if not branch:
        return "detached HEAD: no branch to match to a merged PR"
    in_use = _in_use(wt, cwds)
    if in_use:
        return in_use
    head = git("rev-parse", "--verify", "HEAD", cwd=wt)
    try:
        prs = gh_json([
            "pr", "list", *(["--repo", repo_slug] if repo_slug else []), "--head", branch, "--state", "merged",
            "--json", "number,headRefOid,mergedAt",
        ])
    except OSError:
        prs = None
    if not isinstance(prs, list):
        return "could not list merged PRs (gh failed)"
    merged = [parse_iso_utc(p.get("mergedAt")) for p in prs if head and p.get("headRefOid") == head]
    if not merged:
        return "no merged PR has this exact HEAD"
    if None in merged or now - max(merged) < MERGED_SWEEP_GRACE:
        return "its PR merged less than 24 hours ago"
    return None


def keep_unless_pr_merged(entries, repo_slug):
    """Turn every REMOVABLE entry the unattended sweep may not touch into KEEP, with the reason."""
    if not any(e["status"] == "REMOVABLE" for e in entries):
        return entries
    cwds = _process_cwds()
    now = datetime.datetime.now(datetime.timezone.utc)
    for entry in entries:
        if entry["status"] == "REMOVABLE":
            reason = _unattended_keep_reason(entry, repo_slug, cwds, now)
            if reason:
                entry["status"] = "KEEP"
                entry["reasons"].append(reason)
    return entries


def _sweep_state_path(main_checkout, suffix):
    """Sweep lock and log live in the shared git directory: never tracked, one per repository."""
    common = git("rev-parse", "--git-common-dir", cwd=main_checkout)
    return os.path.join(main_checkout, common, f"qstack-worktree-sweep.{suffix}") if common else None


def _record_stuck(cfg, entries):
    """Note the worktrees that only unknown ignored files keep, for `_report_stuck` in a later session."""
    path = _sweep_state_path(cfg.main_checkout, "json") if cfg.main_checkout else None
    if not path:
        return
    stuck = [e for e in entries
             if e["status"] == "KEEP" and e["leftovers"] and e["merged"] and not e["dirty"] and not e["ahead"]]
    names = collections.Counter(name for e in stuck for name in set(e["leftovers"]))
    try:
        write_atomic(path, json.dumps({"stuck": len(stuck), "leftovers": [n for n, _ in names.most_common(3)]}) + "\n")
    except OSError as err:
        print(f"qstack: [worktree-sweep] could not write {path}: {err}", file=sys.stderr)


def _report_stuck(main_checkout, log_path):
    """Say in the session what the last sweep could only write to its log."""
    try:
        state = read_json(_sweep_state_path(main_checkout, "json"))
        count, names = int(state["stuck"]), ", ".join(state["leftovers"])
    except (OSError, ValueError, KeyError, TypeError):
        return  # no sweep has recorded anything yet
    if count >= STUCK_WORKTREES_NOTICE:
        print(f"[worktree-sweep] {count} worktrees hold no unmerged work but were kept for ignored files that "
              f"worktree.regenerable does not list (most common: {names}). Tell the developer; add only names "
              f"that can be rebuilt. Log: {log_path}")


def start_background_cleanup(cfg):
    """Finish cleanups merge-watch never reached (held, hand-merged or interrupted PRs).

    Detached, because deleting dependencies takes minutes: longer than a SessionStart hook may run, and
    a closed terminal or Ctrl+C must not stop it halfway. Never raises into the caller.

    At most once an hour: a sweep asks GitHub about every clean worktree, and one that waits 24 hours
    after the merge gains nothing from running after each of a day's merges.
    """
    main_checkout = cfg.main_checkout
    if not main_checkout or not cfg.data["autonomy"].get("cleanupWorktreeOnMerge"):
        return
    try:
        wt_cfg = load_trusted_team_config(cfg, fetch=False)[0]["worktree"]
        prefix = _managed_prefix(main_checkout, wt_cfg)
        listed = run_cmd(["git", "worktree", "list", "--porcelain", "-z"], cwd=main_checkout)
        if not any(
            os.path.realpath(w["path"]).startswith(prefix)
            or (wt_cfg.get("sweepDesktopApp") is True and is_desktop_worktree(main_checkout, w["path"]))
            for w in parse_worktree_list_porcelain(listed.stdout)
        ):
            return
        log_path = _sweep_state_path(main_checkout, "log")
        if not log_path:
            return
        _report_stuck(main_checkout, log_path)
        if os.path.isfile(log_path):
            # Every background sweep writes the log, so its age is the time since the last one.
            if 0 <= time.time() - os.path.getmtime(log_path) < BACKGROUND_SWEEP_INTERVAL_SECONDS:
                return
            # Append below: a second start must not truncate the log of a sweep that is still running.
            if os.path.getsize(log_path) > 1_000_000:
                os.unlink(log_path)
        with open(log_path, "a", encoding="utf-8") as log:
            subprocess.Popen(
                [sys.executable, "-I", os.path.join(PLUGIN_ROOT, "bin", "qstack"),
                 "worktree", "sweep", "--merged", "--apply", "--no-fetch"],
                cwd=main_checkout, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
            )
        print(f"[worktree-sweep] removing worktrees of merged PRs in the background (log: {log_path}).")
    except (OSError, RuntimeError) as err:
        print(f"qstack: [worktree-sweep] not started: {err}", file=sys.stderr)


def remove_worktree_safely(cfg, wt, branch, worktree_cfg):
    """Guarded teardown of a verified-clean worktree: unlink links, clean -fdX, remove (no --force), branch -d."""
    main_checkout = cfg.main_checkout
    linked_paths = list(worktree_cfg.get("linked") or [])
    real_wt = os.path.realpath(wt)
    # Claude Desktop copies the local files that qstack links; `git clean` below removes those copies,
    # as it does for `worktree.copied`.
    app_made = is_desktop_worktree(main_checkout, wt)

    try:
        leftovers = find_worktree_leftovers(cfg, wt, worktree_cfg=worktree_cfg)
    except ValueError as err:
        return {"ok": False, "error": str(err)}
    if leftovers:
        return {"ok": False, "error": f"non-regenerable leftovers: {', '.join(leftovers[:5])}"}

    for rel in linked_paths:
        full = os.path.join(wt, rel)
        if os.path.islink(full):
            parent_real = os.path.realpath(os.path.dirname(full))
            if not (parent_real == real_wt or parent_real.startswith(real_wt + os.sep)):
                return {"ok": False, "error": f"linked path '{rel}' escapes worktree via parent symlink"}
            os.unlink(full)
        elif os.path.lexists(full) and not app_made:
            return {"ok": False, "error": f"linked path '{rel}' is not a symlink; refusing to delete"}

    cleaned = run_cmd(["git", "clean", "-fdX"], cwd=wt)
    if cleaned.returncode != 0:
        err = (cleaned.stderr or cleaned.stdout or f"exit {cleaned.returncode}").strip()
        return {"ok": False, "error": f"git clean -fdX failed: {err}"}

    remaining = run_cmd(["git", "status", "--porcelain", "--ignored=matching"], cwd=wt)
    if remaining.returncode != 0 or remaining.stdout.strip():
        details = (remaining.stdout or remaining.stderr).strip().replace("\n", "; ")
        return {"ok": False, "error": f"worktree still not clean after clean -fdX: {details}"}

    try:
        cur_wd = os.path.realpath(os.getcwd())
        if cur_wd == real_wt or cur_wd.startswith(real_wt + os.sep):
            os.chdir(main_checkout)
    except OSError:
        pass

    rem_res = run_cmd(["git", "worktree", "remove", wt], cwd=main_checkout)
    if rem_res.returncode != 0:
        err = (rem_res.stderr or rem_res.stdout or f"exit {rem_res.returncode}").strip()
        return {"ok": False, "error": f"git worktree remove failed: {err}"}

    branch_deleted = False
    branch_note = None
    if branch:
        del_res = run_cmd(["git", "branch", "-d", branch], cwd=main_checkout)
        if del_res.returncode == 0:
            branch_deleted = True
        else:
            branch_note = (del_res.stderr or del_res.stdout or f"exit {del_res.returncode}").strip()

    return {
        "ok": True,
        "path": wt,
        "branch": branch,
        "branchDeleted": branch_deleted,
        "branchNote": branch_note,
    }


def apply_worktree_sweep(cfg, entries, worktree_cfg=None, desktop_count=None):
    """Safely remove ONLY `REMOVABLE` worktrees without `--force` or `branch -D`."""
    wt_cfg = worktree_cfg if worktree_cfg is not None else load_trusted_team_config(cfg, fetch=False)[0]["worktree"]
    removed = []
    failed = []
    if desktop_count is None:
        desktop_count = sum(1 for e in entries if e["status"] == "DESKTOP-APP")
    kept_count = sum(1 for e in entries if e["status"] in ("KEEP", "MISSING"))

    todo = [e for e in entries if e["status"] == "REMOVABLE"]
    interrupted = False
    for idx, entry in enumerate(todo, 1):
        reused = _app_reuse_reason(entry) if entry.get("desktopApp") else None
        if reused:
            entry["status"] = "KEEP"
            entry["reasons"].append(reused)
            kept_count += 1
            continue
        # Deleting dependencies takes a while per worktree; silence looks like a hang and gets Ctrl+C.
        print(f"[{idx}/{len(todo)}] removing {entry['path']} ...", file=sys.stderr, flush=True)
        try:
            res = remove_worktree_safely(cfg, entry["path"], entry.get("branch"), wt_cfg)
        except KeyboardInterrupt:
            interrupted = True
            break
        if res["ok"]:
            removed.append({
                "path": res["path"],
                "branch": res["branch"],
                "branchDeleted": res["branchDeleted"],
                "branchNote": res["branchNote"],
            })
        else:
            failed.append({"path": entry["path"], "branch": entry.get("branch"), "error": res["error"]})

    emit_event(cfg, "worktree.sweep", {
        "removed": len(removed),
        "failed": len(failed),
        "kept": kept_count,
        "desktopApp": desktop_count,
        "interrupted": interrupted,
    })
    return {"removed": removed, "failed": failed, "interrupted": interrupted}


def cleanup_merged_pr_worktree(cfg, head_branch, head_oid, worktree_cfg=None):
    """Guard-checked removal of the single managed worktree matching a newly merged PR."""
    main_checkout = cfg.main_checkout
    if not main_checkout:
        return {"status": "skipped", "path": None, "reason": "no main checkout"}
    wt_cfg = worktree_cfg if worktree_cfg is not None else load_trusted_team_config(cfg, fetch=False)[0]["worktree"]
    managed_rel = wt_cfg.get("dir") or ".worktree"
    managed_prefix = os.path.realpath(os.path.join(main_checkout, managed_rel)) + os.sep
    real_main = os.path.realpath(main_checkout)
    antigravity_prefix = os.path.realpath(os.path.expanduser(os.path.join("~", ".gemini", "antigravity", "worktrees"))) + os.sep

    wt_out = run_cmd(["git", "worktree", "list", "--porcelain", "-z"], cwd=main_checkout)
    if wt_out.returncode != 0:
        err = (wt_out.stderr or wt_out.stdout or "git worktree list failed").strip()
        return {"status": "kept", "path": None, "reason": err}

    match = None
    for raw in parse_worktree_list_porcelain(wt_out.stdout):
        wt_path = raw["path"]
        if not os.path.isdir(wt_path):
            continue
        real_wt = os.path.realpath(wt_path)
        if real_wt == real_main:
            continue
        if head_branch and raw.get("branch") == head_branch:
            match = raw
            break
        if (
            not raw.get("branch")
            and head_oid
            and raw.get("head")
            and raw["head"].lower() == head_oid.lower()
            and real_wt.startswith(managed_prefix)
        ):
            match = raw
            break

    if match is None:
        return {"status": "absent", "path": None, "reason": "no matching local worktree"}

    wt_path = match["path"]
    branch = match.get("branch")
    real_wt = os.path.realpath(wt_path)

    # Guard 1: only clean managed `<mainCheckout>/<worktree.dir>/*`, never Desktop/Antigravity/external.
    if is_desktop_worktree(main_checkout, wt_path):
        return {"status": "kept", "path": wt_path, "reason": "owned by Claude Desktop"}
    if real_wt.startswith(antigravity_prefix):
        return {"status": "kept", "path": wt_path, "reason": "owned by Antigravity swarm"}
    if not real_wt.startswith(managed_prefix):
        return {"status": "kept", "path": wt_path, "reason": f"outside managed worktree dir '{managed_rel}'"}

    # An autopilot run that ships several PRs still ticks and finishes in the worktree it started in.
    autopilot_reason = _autopilot_keep_reason(real_wt, *_active_autopilot_worktrees(cfg))
    if autopilot_reason:
        return {"status": "kept", "path": wt_path, "reason": autopilot_reason}

    # Guard 2: worktree HEAD must match the exact merged PR headRefOid.
    live_head = git("rev-parse", "--verify", "HEAD", cwd=wt_path)
    if not live_head or (head_oid and live_head.lower() != head_oid.lower()):
        return {
            "status": "kept",
            "path": wt_path,
            "reason": f"worktree HEAD ({(live_head or '?')[:12]}) differs from merged SHA ({head_oid[:12]})",
        }

    # Guard 3: working tree must be clean (tracked & untracked).
    dirty_res = run_cmd(["git", "status", "--porcelain"], cwd=wt_path)
    if dirty_res.returncode != 0 or dirty_res.stdout.strip():
        return {"status": "kept", "path": wt_path, "reason": "worktree has uncommitted changes"}

    # Guard 4 & 5: zero non-regenerable leftovers + guarded removal (no --force, no -D).
    res = remove_worktree_safely(cfg, wt_path, branch, wt_cfg)
    if not res["ok"]:
        return {"status": "kept", "path": wt_path, "reason": res["error"]}

    # Post-merge delete of remote-merged branch if local main lagged origin/main:
    # remove_worktree_safely already tried `git branch -d` without `-D`; report its note cleanly.
    return {
        "status": "removed",
        "path": wt_path,
        "branch": branch,
        "branchDeleted": res["branchDeleted"],
        "branchNote": res["branchNote"],
    }


def update_installed_dependencies(cfg, wt):
    """Bring dependencies that are already installed in `wt` up to date with the branch it is on now.

    A worktree adopted or reused from an earlier day keeps the packages of its old commit, so the first
    commit fails in a hook that needs a newer one. One with nothing installed is left alone.
    Returns True when they are up to date, False when that failed, None when there is nothing to update."""
    try:
        # The trusted copy: this command runs in a shell, and a branch may have changed its own file.
        wt_cfg = load_trusted_team_config(cfg, fetch=False)[0]["worktree"]
    except RuntimeError as err:
        print(f"Dependencies NOT checked in {wt}: {err}")
        return False
    install, probe = wt_cfg.get("installCommand"), wt_cfg.get("depsProbe")
    if not install or not probe:
        return None
    probe_path = os.path.join(wt, probe)
    if not os.path.exists(probe_path):
        return None
    if not os.path.realpath(probe_path).startswith(os.path.realpath(wt) + os.sep):
        print(f"Dependencies NOT updated in {wt}: {probe} is linked from another folder")
        return False
    print(f"Updating installed dependencies: {install}", flush=True)
    res = run_cmd(["bash", "-c", install], cwd=wt)
    if res.returncode != 0:
        tail = "\n".join((res.stderr.strip() or res.stdout.strip()).splitlines()[-5:])
        print(f"Dependencies NOT updated in {wt}; run `{install}` there before working:\n{tail}")
        return False
    return True


def cmd_update_deps(cfg):
    if not cfg.main_checkout:
        print("qstack: not inside a git checkout", file=sys.stderr)
        return 1
    here = git("rev-parse", "--show-toplevel", cwd=cfg.cwd)
    if not here:
        print("qstack: could not find the top folder of this checkout", file=sys.stderr)
        return 1
    if os.path.realpath(here) == os.path.realpath(cfg.main_checkout):
        print("Dependencies left alone: this is the main checkout, which other sessions share")
        return 0
    updated = update_installed_dependencies(cfg, here)
    if updated is None:
        print("Dependencies left alone: none are installed here, or the project names no install command and probe")
    return 1 if updated is False else 0


def cmd_worktree(cfg, args):
    parser = argparse.ArgumentParser(prog="qstack worktree", allow_abbrev=False)
    sub = parser.add_subparsers(dest="subcmd")

    p_sweep = sub.add_parser("sweep", help="classify and safely tear down merged/clean worktrees", allow_abbrev=False)
    p_sweep.add_argument("--apply", action="store_true", help="remove the REMOVABLE worktrees")
    p_sweep.add_argument(
        "--merged", action="store_true",
        help="only managed worktrees whose exact HEAD a PR merged over 24 hours ago and no process is using; "
             "with worktree.sweepDesktopApp also those Claude Desktop made",
    )
    p_sweep.add_argument("--no-fetch", action="store_true", help="skip git fetch origin <defaultBranch>")
    p_sweep.add_argument("--json", dest="as_json", action="store_true", help="emit JSON")

    sub.add_parser(
        "update-deps", allow_abbrev=False,
        help="bring dependencies already installed in this worktree up to date with its lockfile",
    )

    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if ns.subcmd == "update-deps":
        cfg.emit_warnings()
        return cmd_update_deps(cfg)
    if ns.subcmd != "sweep":
        parser.print_help(sys.stderr)
        return 2

    cfg.emit_warnings()
    lock_path = _sweep_state_path(cfg.main_checkout, "lock") if ns.apply and cfg.main_checkout else None
    try:
        with file_lock(lock_path, timeout=0) if lock_path else contextlib.nullcontext():
            trusted_data, _source = load_trusted_team_config(cfg, fetch=False)
            wt_cfg = trusted_data["worktree"]
            sweeps_app = wt_cfg.get("sweepDesktopApp") is True
            entries = scan_worktrees(cfg, fetch=not ns.no_fetch, worktree_cfg=wt_cfg, managed_only=ns.merged,
                                     app_worktrees=ns.merged and sweeps_app)
            if ns.merged:
                keep_unless_pr_merged(entries, (trusted_data.get("repo") or {}).get("slug"))
            # Those this sweep classified itself are in `entries`; the rest it left alone.
            desktop_count = 0 if ns.merged and sweeps_app else count_desktop_worktrees(cfg.main_checkout)
            apply_res = apply_worktree_sweep(cfg, entries, wt_cfg, desktop_count) if ns.apply else None
            if ns.apply and ns.merged:
                _record_stuck(cfg, entries)
    except TimeoutError:
        print("qstack: another worktree sweep is already running; nothing done here", file=sys.stderr)
        # Sessions that start together each launch the background sweep; the one running does the work.
        return 0 if ns.merged else 1
    except RuntimeError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 1

    counts = {k: sum(1 for e in entries if e["status"] == k) for k in ("REMOVABLE", "KEEP", "MISSING")}
    counts["DESKTOP-APP"] = desktop_count  # `--merged` does not list them one by one

    if ns.as_json:
        payload = {"worktrees": entries, "counts": counts}
        if apply_res is not None:
            payload["applied"] = apply_res
        json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
        print()
    else:
        if not entries:
            print("(no linked worktrees outside the main checkout)")
        for e in entries:
            why = f" — {'; '.join(e['reasons'])}" if e["reasons"] else ""
            if e["leftovers"]:
                why += f" [{', '.join(e['leftovers'][:3])}{'...' if len(e['leftovers']) > 3 else ''}]"
            print(f"{e['status']:11} {e['path']} ({e['label']}) merged={'yes' if e['merged'] else 'no'} dirty={e['dirty']} ahead={e['ahead']}{why}")
        print(
            f"Summary: removable={counts['REMOVABLE']} keep={counts['KEEP']} "
            f"desktop-app={counts['DESKTOP-APP']} missing={counts['MISSING']}"
        )
        if desktop_count and sweeps_app:
            print("Desktop-app worktrees are only removed by `qstack worktree sweep --merged --apply`, "
                  "24 hours after their PR merged.")
        elif desktop_count:
            print("Desktop-app worktrees are never removed here: archive the session in the app, "
                  "then run `git worktree remove <path>` once no session uses the folder.")
        if apply_res is not None:
            print(f"Applied: removed={len(apply_res['removed'])} failed={len(apply_res['failed'])}")
            for r in apply_res["removed"]:
                note = f" (note: {r['branchNote']})" if r.get("branchNote") else (" (branch deleted)" if r["branchDeleted"] else "")
                print(f"  REMOVED {r['path']}{note}")
            for f in apply_res["failed"]:
                print(f"  FAILED  {f['path']}: {f['error']}", file=sys.stderr)
    if apply_res and apply_res["interrupted"]:
        print("qstack: sweep interrupted; run the same command again to finish", file=sys.stderr)
        return 130
    if apply_res and apply_res["failed"]:
        return 1
    return 0
