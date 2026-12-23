"""Safe fast-forward default-branch sync for the main checkout."""

import sys

from lib.common import must_run, run_cmd, snooze
from lib.worktree import start_background_cleanup


# What git prints when another process moved or locked the same ref: that fetch did the work.
REF_RACE_ERRORS = ("incorrect old value provided", "cannot lock ref", ".lock': File exists")


def fetch_origin(main_checkout, *refspec):
    """`git fetch origin`, again when another session's fetch updated the same ref at the same moment."""
    argv = ["git", "fetch", "origin", *refspec]
    out = run_cmd(argv, cwd=main_checkout)
    for _ in range(2):
        if out.returncode == 0 or not any(text in out.stderr for text in REF_RACE_ERRORS):
            break
        snooze(1)
        out = run_cmd(argv, cwd=main_checkout)
    return out


def cmd_pull_main(cfg, args):
    code = _pull_main(cfg, args)
    if code == 0:
        # Runs after every merge, however the PR was merged, so this is where missed cleanups finish.
        start_background_cleanup(cfg)
    return code


def _pull_main(cfg, args):
    if args:
        print("usage: qstack pull-main", file=sys.stderr)
        return 2
    if not cfg.main_checkout:
        print("qstack: not inside a git checkout", file=sys.stderr)
        return 1
    main_checkout = cfg.main_checkout
    default_branch = cfg.data["repo"]["defaultBranch"]
    remote_ref = f"refs/remotes/origin/{default_branch}"
    local_ref = f"refs/heads/{default_branch}"

    try:
        # Fetch BEFORE inspecting checkout state to avoid stale branch/cleanliness snapshots across network wait.
        fetched = fetch_origin(main_checkout)
        if fetched.returncode != 0:
            raise RuntimeError(f"git fetch origin failed: {(fetched.stderr or fetched.stdout).strip()}")
        remote_sha = must_run(["git", "rev-parse", "--verify", f"{remote_ref}^{{commit}}"], cwd=main_checkout).strip()
        branch = must_run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=main_checkout).strip()

        if branch == default_branch:
            dirty = must_run(
                ["git", "status", "--porcelain", "--untracked-files=no"], cwd=main_checkout
            ).strip()
            if dirty:
                print(f"[pull-main] {default_branch} has uncommitted changes - skipped auto-pull.")
                return 0
            before = must_run(["git", "rev-parse", "HEAD"], cwd=main_checkout).strip()
            if before == remote_sha:
                print(f"[pull-main] {default_branch} already up to date ({before[:8]}).")
                return 0
            if run_cmd(["git", "merge-base", "--is-ancestor", remote_sha, before], cwd=main_checkout).returncode == 0:
                ahead = must_run(["git", "rev-list", "--count", f"{remote_sha}..{before}"], cwd=main_checkout).strip()
                print(f"[pull-main] {default_branch} is {ahead} commit(s) AHEAD of origin/{default_branch} - left untouched.")
                return 0
            if run_cmd(["git", "merge-base", "--is-ancestor", before, remote_sha], cwd=main_checkout).returncode == 0:
                # Re-verify branch, HEAD, and tracked cleanliness right before merging.
                if (
                    must_run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=main_checkout).strip() != default_branch
                    or must_run(["git", "rev-parse", "HEAD"], cwd=main_checkout).strip() != before
                    or must_run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=main_checkout).strip()
                ):
                    print(f"[pull-main] {default_branch} changed concurrently - skipped auto-pull.")
                    return 0
                merge = run_cmd(
                    ["git", "merge", "--ff-only", "--no-overwrite-ignore", remote_sha], cwd=main_checkout
                )
                if merge.returncode == 0:
                    after = must_run(["git", "rev-parse", "HEAD"], cwd=main_checkout).strip()
                    count = must_run(["git", "rev-list", "--count", f"{before}..{after}"], cwd=main_checkout).strip()
                    print(f"[pull-main] {default_branch} fast-forwarded {before[:8]} -> {after[:8]} ({count} commits).")
                    return 0
                reason = (merge.stderr or merge.stdout).strip()
                print(f"[pull-main] {default_branch} not fast-forwarded, left untouched: {reason}")
                return 0
            print(f"[pull-main] {default_branch} has DIVERGED from origin/{default_branch} - left untouched.")
            return 0

        # Main checkout is on another branch: update local default branch ref without checkout.
        local_check = run_cmd(["git", "rev-parse", "--verify", f"{local_ref}^{{commit}}"], cwd=main_checkout)
        if local_check.returncode != 0:
            print(f"[pull-main] on '{branch}'; local branch '{default_branch}' does not exist - skipped.")
            return 0
        local_sha = local_check.stdout.strip()
        if local_sha == remote_sha:
            print(f"[pull-main] on '{branch}'; local {default_branch} already up to date.")
            return 0
        if run_cmd(["git", "merge-base", "--is-ancestor", local_sha, remote_sha], cwd=main_checkout).returncode == 0:
            ff = fetch_origin(main_checkout, f"refs/heads/{default_branch}:{local_ref}")
            if ff.returncode == 0:
                after_sha = must_run(["git", "rev-parse", "--verify", f"{local_ref}^{{commit}}"], cwd=main_checkout).strip()
                count = must_run(["git", "rev-list", "--count", f"{local_sha}..{after_sha}"], cwd=main_checkout).strip()
                print(
                    f"[pull-main] on '{branch}'; local {default_branch} fast-forwarded "
                    f"{local_sha[:8]} -> {after_sha[:8]} ({count} commits)."
                )
                return 0
            reason = (ff.stderr or ff.stdout).strip()
            if "checked out at" in reason or "refusing to fetch into branch" in reason:
                print(f"[pull-main] on '{branch}'; local {default_branch} checked out elsewhere - skipped: {reason}")
                return 0
            print(f"qstack: [pull-main] failed to update local {default_branch}: {reason}", file=sys.stderr)
            return 1
        if run_cmd(["git", "merge-base", "--is-ancestor", remote_sha, local_sha], cwd=main_checkout).returncode == 0:
            ahead = must_run(["git", "rev-list", "--count", f"{remote_sha}..{local_sha}"], cwd=main_checkout).strip()
            print(
                f"[pull-main] on '{branch}'; local {default_branch} is {ahead} commit(s) AHEAD "
                f"of origin/{default_branch} - left alone."
            )
            return 0
        print(f"[pull-main] on '{branch}'; local {default_branch} has DIVERGED from origin/{default_branch} - left alone.")
        return 0
    except RuntimeError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 1
