"""Deterministic working-tree fingerprinting for clean-tree verification."""

import hashlib
import os
import subprocess
import sys

from lib.common import git


def _hash_tree_path(full_path):
    """Content/type fingerprint for a single worktree path (binary-safe)."""
    if not os.path.lexists(full_path):
        return "DELETED"
    if os.path.islink(full_path):
        target = os.fsencode(os.readlink(full_path))
        return "SYMLINK:" + hashlib.sha256(target).hexdigest()
    if os.path.isdir(full_path):
        return "DIR"
    digest = hashlib.sha256()
    with open(full_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_bytes(root, *gargs):
    out = subprocess.run(["git", *gargs], cwd=root, capture_output=True)
    if out.returncode != 0:
        err = out.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git {' '.join(gargs)} failed: {err or f'exit {out.returncode}'}")
    return out.stdout


def cmd_tree_snapshot(cfg, args):
    """Print a deterministic SHA-256 snapshot of tracked diffs and untracked files in a checkout."""
    if len(args) > 1 or (args and args[0].startswith("-")):
        print("usage: qstack tree-snapshot [path]", file=sys.stderr)
        return 2
    target = args[0] if args else cfg.cwd
    root = git("rev-parse", "--show-toplevel", cwd=target)
    if not root:
        print(f"qstack: {target} is not inside a git checkout", file=sys.stderr)
        return 2
    try:
        head = git("rev-parse", "--verify", "HEAD", cwd=root) or "(unborn)"
        staged_diff = hashlib.sha256(_git_bytes(root, "diff", "--cached", "--binary")).hexdigest()
        unstaged_diff = hashlib.sha256(_git_bytes(root, "diff", "--binary")).hexdigest()
        tracked_names = set()
        for gargs in (("diff", "--name-only", "-z"), ("diff", "--cached", "--name-only", "-z")):
            raw = _git_bytes(root, *gargs)
            for chunk in raw.split(b"\x00"):
                if chunk:
                    tracked_names.add(os.fsdecode(chunk))
        untracked_raw = _git_bytes(root, "ls-files", "-o", "--exclude-standard", "-z")
        untracked_names = sorted({os.fsdecode(c) for c in untracked_raw.split(b"\x00") if c})
    except (OSError, RuntimeError) as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2

    print(f"head {head}")
    print(f"staged-diff {staged_diff}")
    print(f"unstaged-diff {unstaged_diff}")
    for rel in sorted(tracked_names):
        print(f"tracked {rel} {_hash_tree_path(os.path.join(root, rel))}")
    for rel in untracked_names:
        print(f"untracked {rel} {_hash_tree_path(os.path.join(root, rel))}")
    return 0
