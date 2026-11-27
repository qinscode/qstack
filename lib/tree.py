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


def compute_tree_snapshot(target, exclude_paths=None):
    """Compute a deterministic SHA-256 snapshot of tracked diffs and untracked files in `target`.

    Returns `(head, lines, digest)` where `lines` matches `qstack tree-snapshot` stdout and
    `digest` is the SHA-256 hex digest over those lines. Any realpath in `exclude_paths` is
    omitted from untracked/tracked listing (used by autopilot so its own trail/resume files
    never count as code progress). Raises RuntimeError/OSError on failure.
    """
    root = git("rev-parse", "--show-toplevel", cwd=target)
    if not root:
        raise RuntimeError(f"{target} is not inside a git checkout")
    excluded_real = {os.path.realpath(p) for p in (exclude_paths or ()) if p}
    real_root = os.path.realpath(root)
    exclude_specs = []
    for real_p in sorted(excluded_real):
        if real_p != real_root and real_p.startswith(real_root + os.sep):
            rel = os.path.relpath(real_p, real_root).replace(os.sep, "/")
            exclude_specs.append(f":(exclude){rel}")
    diff_tail = ("--", ".", *exclude_specs) if exclude_specs else ()

    head = git("rev-parse", "--verify", "HEAD", cwd=root) or "(unborn)"
    staged_diff = hashlib.sha256(_git_bytes(root, "diff", "--cached", "--binary", *diff_tail)).hexdigest()
    unstaged_diff = hashlib.sha256(_git_bytes(root, "diff", "--binary", *diff_tail)).hexdigest()
    tracked_names = set()
    for gargs in (("diff", "--name-only", "-z"), ("diff", "--cached", "--name-only", "-z")):
        raw = _git_bytes(root, *gargs)
        for chunk in raw.split(b"\x00"):
            if chunk:
                rel = os.fsdecode(chunk)
                if os.path.realpath(os.path.join(root, rel)) not in excluded_real:
                    tracked_names.add(rel)
    untracked_raw = _git_bytes(root, "ls-files", "-o", "--exclude-standard", "-z")
    untracked_names = sorted({
        os.fsdecode(c) for c in untracked_raw.split(b"\x00")
        if c and os.path.realpath(os.path.join(root, os.fsdecode(c))) not in excluded_real
    })

    lines = [
        f"head {head}",
        f"staged-diff {staged_diff}",
        f"unstaged-diff {unstaged_diff}",
    ]
    for rel in sorted(tracked_names):
        lines.append(f"tracked {rel} {_hash_tree_path(os.path.join(root, rel))}")
    for rel in untracked_names:
        lines.append(f"untracked {rel} {_hash_tree_path(os.path.join(root, rel))}")
    digest = hashlib.sha256(("\n".join(lines) + "\n").encode("utf-8")).hexdigest()
    return head, lines, digest


def cmd_tree_snapshot(cfg, args):
    """Print a deterministic SHA-256 snapshot of tracked diffs and untracked files in a checkout."""
    if len(args) > 1 or (args and args[0].startswith("-")):
        print("usage: qstack tree-snapshot [path]", file=sys.stderr)
        return 2
    target = args[0] if args else cfg.cwd
    try:
        _head, lines, _digest = compute_tree_snapshot(target)
    except (OSError, RuntimeError) as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2

    for line in lines:
        print(line)
    return 0
