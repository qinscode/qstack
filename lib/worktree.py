"""Worktree inspection, leftover detection, and guarded worktree sweep."""

import fnmatch
import os
import sys

from lib.common import run_cmd


def parse_worktree_list_porcelain(output):
    """Parse `git worktree list --porcelain -z` (NUL-delimited; supports newlines in paths)."""
    entries = []
    current = None
    tokens = (output or "").split("\0") if "\0" in (output or "") else (output or "").splitlines()
    for line in tokens:
        if line == "":
            current = None
        elif line.startswith("worktree "):
            current = {"path": line[len("worktree "):], "branch": None}
            entries.append(current)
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


def cmd_worktree_leftovers(cfg, args):
    """Exit 0: every ignored file is regenerable, a link or a copy. Exit 1: leftovers printed."""
    if len(args) != 1:
        print("usage: qstack worktree-leftovers <worktree-path>", file=sys.stderr)
        return 2
    out = run_cmd(["git", "status", "--porcelain", "-z", "--ignored=matching"], cwd=args[0])
    if out.returncode != 0:
        print(f"qstack: {args[0]} is not a git worktree", file=sys.stderr)
        return 2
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

    wt_cfg = cfg.data["worktree"]
    wt_root = os.path.realpath(args[0])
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

    for path in leftovers:
        print(path)
    if not leftovers:
        print("(none: every ignored file is regenerable, a link or a copy)")
    return 1 if leftovers else 0
