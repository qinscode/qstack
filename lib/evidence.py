"""SHA-bound local verification evidence ledger (`qstack evidence`, `qstack verify`).

Supports optional `git patch-id --stable` carry-over for clean `review` evidence across
clean rebases when `merge.carryReviewOnPatchId` is enabled. Test/build/verify evidence
and any dirty-tree records always remain strictly bound to the exact commit SHA.
"""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time

from lib.common import git, issue_number_from_branch_name, run_cmd, utc_now_iso
from lib.events import emit_event

KIND_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
PATCH_ID_CARRY_KINDS = ("review",)


def resolve_evidence_path(cfg):
    """Return path to the repo's shared evidence ledger (`<git-common-dir>/qstack/evidence.jsonl`)."""
    if "QSTACK_EVIDENCE_FILE" in os.environ:
        raw = os.environ["QSTACK_EVIDENCE_FILE"].strip()
        return os.path.expanduser(raw) if raw else None
    if cfg.common_dir:
        return os.path.join(cfg.common_dir, "qstack", "evidence.jsonl")
    return None


def resolve_sha(cfg, raw_sha=None):
    """Resolve an explicit commit-ish/hex SHA, or default to HEAD."""
    if raw_sha is None or not str(raw_sha).strip():
        sha = git("rev-parse", "--verify", "HEAD", cwd=cfg.cwd)
        if not sha:
            raise ValueError("cannot resolve HEAD commit SHA (pass --sha explicitly)")
        return sha.lower()
    cand = str(raw_sha).strip()
    resolved = git("rev-parse", "--verify", f"{cand}^{{commit}}", cwd=cfg.cwd)
    if resolved:
        return resolved.lower()
    if HEX_SHA_RE.fullmatch(cand):
        return cand.lower()
    raise ValueError(f"cannot resolve commit SHA {raw_sha!r}")


def resolve_base_ref(cfg, explicit_base=None):
    """Resolve a git base ref for computing a branch's stable patch-id, or `(None, None)`."""
    if explicit_base is not None and str(explicit_base).strip():
        cand = str(explicit_base).strip()
        resolved = git("rev-parse", "--verify", f"{cand}^{{commit}}", cwd=cfg.cwd)
        if not resolved:
            raise ValueError(f"cannot resolve --base ref {explicit_base!r}")
        return cand, resolved.lower()
    default_branch = (cfg.data.get("repo") or {}).get("defaultBranch") or "main"
    for ref in (f"refs/remotes/origin/{default_branch}", f"refs/heads/{default_branch}"):
        resolved = git("rev-parse", "--verify", f"{ref}^{{commit}}", cwd=cfg.cwd)
        if resolved:
            return ref, resolved.lower()
    return None, None


def compute_patch_id(cfg, sha, base_ref=None):
    """Compute `(patch_id, base_ref_name)` for `<base>...<sha>` using `git patch-id --stable`.

    Returns `(None, None)` when `sha` is not a local commit, has no resolvable base, equals
    its base, or produces an empty diff.
    """
    commit_sha = git("rev-parse", "--verify", f"{sha}^{{commit}}", cwd=cfg.cwd)
    if not commit_sha:
        return None, None
    commit_sha = commit_sha.lower()

    ref_name, base_sha = resolve_base_ref(cfg, explicit_base=base_ref)
    if not base_sha or base_sha == commit_sha:
        return None, None

    merge_base = git("merge-base", base_sha, commit_sha, cwd=cfg.cwd)
    if not merge_base or merge_base.lower() == commit_sha:
        return None, None

    diff_res = subprocess.run(
        ["git", "diff", "--binary", f"{merge_base}..{commit_sha}"],
        cwd=cfg.cwd,
        capture_output=True,
    )
    if diff_res.returncode != 0 or not diff_res.stdout.strip():
        return None, None

    pid_res = subprocess.run(
        ["git", "patch-id", "--stable"],
        cwd=cfg.cwd,
        input=diff_res.stdout,
        capture_output=True,
    )
    if pid_res.returncode != 0:
        return None, None
    first_line = pid_res.stdout.decode("utf-8", errors="replace").strip().splitlines()
    if not first_line:
        return None, None
    token = first_line[0].split()[0].strip().lower()
    if not HEX_SHA_RE.fullmatch(token):
        return None, None
    return token, ref_name


def sha_matches(record_sha, target_sha):
    """Match full SHAs or unique unambiguous prefixes >= 7 hex chars."""
    a = str(record_sha or "").lower()
    b = str(target_sha or "").lower()
    if not a or not b:
        return False
    if a == b:
        return True
    return min(len(a), len(b)) >= 7 and (a.startswith(b) or b.startswith(a))


def is_working_tree_dirty(cwd):
    """True when `git status --porcelain` has changes or fails (fail closed)."""
    if not cwd or not os.path.isdir(cwd):
        return True
    res = run_cmd(["git", "status", "--porcelain"], cwd=cwd)
    if res.returncode != 0:
        return True
    return bool(res.stdout.strip())


def read_evidence_records(cfg):
    """Read all valid JSONL records from the evidence ledger in chronological order."""
    path = resolve_evidence_path(cfg)
    if not path or not os.path.isfile(path):
        return []
    records = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            raw = line.strip()
            if not raw:
                continue
            try:
                item = json.loads(raw)
            except ValueError:
                continue
            if isinstance(item, dict) and item.get("sha") and item.get("kind"):
                records.append(item)
    return records


def record_evidence(
    cfg,
    kind,
    summary,
    sha=None,
    status="pass",
    backend=None,
    command=None,
    source="manual",
    allow_dirty=False,
    exit_code=None,
    duration_ms=None,
    dirty_override=None,
    base_ref=None,
):
    """Append a single SHA-bound evidence record (with optional stable patch-id) and emit an audit event."""
    clean_kind = str(kind or "").strip()
    if not KIND_RE.fullmatch(clean_kind):
        raise ValueError(f"invalid --kind {kind!r}: must match ^[a-z0-9][a-z0-9_-]*$ (e.g. review, test, build, verify)")
    clean_status = str(status or "pass").strip().lower()
    if clean_status not in ("pass", "fail"):
        raise ValueError(f"invalid --status {status!r}: must be 'pass' or 'fail'")
    clean_summary = str(summary or "").strip()
    if not clean_summary:
        raise ValueError("--summary must be non-empty")

    path = resolve_evidence_path(cfg)
    if not path:
        raise RuntimeError("not inside a git checkout; cannot locate qstack evidence ledger")
    resolved_sha = resolve_sha(cfg, sha)
    head_sha = git("rev-parse", "--verify", "HEAD", cwd=cfg.cwd)
    targeting_local_head = sha is None or not str(sha).strip() or (head_sha and head_sha.lower() == resolved_sha)

    if dirty_override is not None:
        dirty = bool(dirty_override)
    elif targeting_local_head:
        dirty = is_working_tree_dirty(cfg.checkout or cfg.cwd)
    else:
        dirty = False

    if dirty and not allow_dirty and clean_status == "pass":
        raise ValueError(
            "working tree has uncommitted changes; commit first or pass --allow-dirty "
            "(dirty records do not satisfy merge-watch)"
        )

    patch_id, patch_base = compute_patch_id(cfg, resolved_sha, base_ref=base_ref)
    branch = git("branch", "--show-current", cwd=cfg.cwd) or None
    issue = issue_number_from_branch_name(branch)
    entry = {
        "ts": utc_now_iso(),
        "sha": resolved_sha,
        "patchId": patch_id,
        "patchBase": patch_base,
        "kind": clean_kind,
        "status": clean_status,
        "source": source,
        "dirty": dirty,
        "summary": clean_summary,
        "backend": backend.strip() if isinstance(backend, str) and backend.strip() else None,
        "command": command.strip() if isinstance(command, str) and command.strip() else None,
        "exitCode": exit_code,
        "durationMs": duration_ms,
        "branch": branch,
        "issue": issue,
        "repo": (cfg.data.get("repo") or {}).get("slug"),
    }
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    emit_event(cfg, "evidence.recorded", {
        "sha": resolved_sha,
        "patchId": patch_id,
        "kind": clean_kind,
        "status": clean_status,
        "source": source,
        "dirty": dirty,
        "backend": entry["backend"],
        "exitCode": exit_code,
        "durationMs": duration_ms,
        "branch": branch,
        "issue": issue,
    })
    return entry, path


def check_evidence(cfg, sha=None, required=None, base_ref=None, allow_patch_id=None, verified_kinds=None):
    """Verify each required evidence kind has a clean, latest 'pass' entry bound to `sha`.

    When `allow_patch_id` (defaulting to `merge.carryReviewOnPatchId`) is True, kinds in
    `PATCH_ID_CARRY_KINDS` (`review`) may inherit a clean latest record whose `patchId`
    matches the current commit's stable branch patch-id whenever no exact-SHA record exists.
    Any kind listed in `verified_kinds` (defaulting to `merge.requireVerifiedKinds`) must
    additionally originate from `qstack verify` (`source == "verify"`), rejecting manual
    self-reported `qstack evidence record` entries.
    """
    resolved_sha = resolve_sha(cfg, sha)
    merge_cfg = cfg.data.get("merge") or {}
    req_list = list(required) if required is not None else list(merge_cfg.get("requireEvidence") or [])
    carry_enabled = bool(merge_cfg.get("carryReviewOnPatchId", True)) if allow_patch_id is None else bool(allow_patch_id)
    verified_set = (
        set(verified_kinds)
        if verified_kinds is not None
        else set(merge_cfg.get("requireVerifiedKinds") or [])
    )

    all_records = read_evidence_records(cfg)
    exact_records = [r for r in all_records if sha_matches(r.get("sha"), resolved_sha)]

    need_patch_id = carry_enabled and any(k in PATCH_ID_CARRY_KINDS for k in req_list)
    target_patch_id, patch_base = compute_patch_id(cfg, resolved_sha, base_ref=base_ref) if need_patch_id else (None, None)

    missing = []
    failed = []
    dirty = []
    unverified = []
    latest = {}
    matched_by = {}
    for kind in req_list:
        exact = [r for r in exact_records if r.get("kind") == kind]
        if exact:
            last = exact[-1]
            latest[kind] = last
            matched_by[kind] = "sha"
            if last.get("status") != "pass":
                failed.append(kind)
            elif last.get("dirty") is True:
                dirty.append(kind)
            elif kind in verified_set and last.get("source") != "verify":
                unverified.append(kind)
            continue

        if carry_enabled and kind in PATCH_ID_CARRY_KINDS and target_patch_id:
            carried = [r for r in all_records if r.get("kind") == kind and r.get("patchId") == target_patch_id]
            if carried:
                last = carried[-1]
                latest[kind] = last
                matched_by[kind] = f"patch-id:{str(last.get('sha') or '')[:12]}"
                if last.get("status") != "pass":
                    failed.append(kind)
                elif last.get("dirty") is True:
                    dirty.append(kind)
                elif kind in verified_set and last.get("source") != "verify":
                    unverified.append(kind)
                continue

        missing.append(kind)
        latest[kind] = None
        matched_by[kind] = None

    return {
        "sha": resolved_sha,
        "patchId": target_patch_id,
        "patchBase": patch_base,
        "carryReviewOnPatchId": carry_enabled,
        "required": req_list,
        "requireVerifiedKinds": sorted(verified_set),
        "ok": not missing and not failed and not dirty and not unverified,
        "missing": missing,
        "failed": failed,
        "dirty": dirty,
        "unverified": unverified,
        "latest": latest,
        "matchedBy": matched_by,
    }


def _parse_require_list(require_args, cfg):
    if not require_args:
        return list((cfg.data.get("merge") or {}).get("requireEvidence") or [])
    out = []
    seen = set()
    for chunk in require_args:
        for part in str(chunk).split(","):
            k = part.strip()
            if not k:
                continue
            if not KIND_RE.fullmatch(k):
                raise ValueError(f"invalid evidence kind in --require: {k!r}")
            if k not in seen:
                seen.add(k)
                out.append(k)
    if not out:
        raise ValueError("--require must contain at least one evidence kind")
    return out


def cmd_evidence(cfg, args):
    parser = argparse.ArgumentParser(prog="qstack evidence", allow_abbrev=False)
    sub = parser.add_subparsers(dest="subcmd")

    p_rec = sub.add_parser("record", help="record SHA-bound verification evidence", allow_abbrev=False)
    p_rec.add_argument("--kind", required=True, help="evidence kind (review, test, build, verify, ...)")
    p_rec.add_argument("--summary", required=True, help="concise verification result summary")
    p_rec.add_argument("--sha", help="commit SHA (default: HEAD)")
    p_rec.add_argument("--base", help="base ref for computing branch patch-id (default: origin/<defaultBranch>)")
    p_rec.add_argument("--status", choices=("pass", "fail"), default="pass")
    p_rec.add_argument("--backend", help="optional reviewer/tool backend name")
    p_rec.add_argument("--command", help="optional exact command run")
    p_rec.add_argument("--allow-dirty", action="store_true", help="allow recording on a dirty working tree (marked dirty=true; excluded from merge-watch)")
    p_rec.add_argument("--json", dest="as_json", action="store_true")

    p_list = sub.add_parser("list", help="list recorded evidence entries", allow_abbrev=False)
    p_list.add_argument("--sha", help="filter to commit SHA (default: HEAD unless --all)")
    p_list.add_argument("--kind", help="filter to evidence kind")
    p_list.add_argument("--all", dest="show_all", action="store_true", help="list entries across all commits")
    p_list.add_argument("--json", dest="as_json", action="store_true")

    p_chk = sub.add_parser("check", help="verify required evidence kinds pass for a SHA", allow_abbrev=False)
    p_chk.add_argument("--sha", help="commit SHA (default: HEAD)")
    p_chk.add_argument("--base", help="base ref for patch-id review carry-over")
    p_chk.add_argument("--no-patch-id", action="store_true", help="require exact SHA match even for review evidence")
    p_chk.add_argument("--require", action="append", default=None, help="comma-separated required kinds")
    p_chk.add_argument(
        "--require-verified",
        action="store_true",
        help="require non-review kinds to come from `qstack verify` rather than manual `evidence record`",
    )
    p_chk.add_argument("--json", dest="as_json", action="store_true")

    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if not ns.subcmd:
        parser.print_help(sys.stderr)
        return 2

    cfg.emit_warnings()
    try:
        if ns.subcmd == "record":
            entry, path = record_evidence(
                cfg,
                kind=ns.kind,
                summary=ns.summary,
                sha=ns.sha,
                status=ns.status,
                backend=ns.backend,
                command=ns.command,
                allow_dirty=ns.allow_dirty,
                base_ref=ns.base,
            )
            if ns.as_json:
                json.dump({"entry": entry, "file": path}, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                dirty_tag = " [dirty]" if entry.get("dirty") else ""
                pid = f" [patch-id {entry['patchId'][:12]}]" if entry.get("patchId") else ""
                print(f"Recorded {entry['kind']} ({entry['status']}{dirty_tag}) evidence for {entry['sha'][:12]}{pid}: {entry['summary']}")
            return 0

        if ns.subcmd == "list":
            if ns.show_all and ns.sha:
                raise ValueError("pass either --sha or --all, not both")
            target_sha = None
            if ns.sha:
                target_sha = resolve_sha(cfg, ns.sha)
            elif not ns.show_all:
                target_sha = git("rev-parse", "--verify", "HEAD", cwd=cfg.cwd)
                if target_sha:
                    target_sha = target_sha.lower()
                elif not resolve_evidence_path(cfg):
                    raise ValueError("not inside a git checkout")
            records = read_evidence_records(cfg)
            if target_sha is not None:
                records = [r for r in records if sha_matches(r.get("sha"), target_sha)]
            elif not ns.show_all:
                records = []
            if ns.kind:
                records = [r for r in records if r.get("kind") == ns.kind]
            if ns.as_json:
                json.dump({"records": records}, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                if not records:
                    print("(none)")
                for r in records:
                    backend = f" [{r['backend']}]" if r.get("backend") else ""
                    dirty_tag = " [dirty]" if r.get("dirty") else ""
                    pid = f" (patch:{str(r['patchId'])[:8]})" if r.get("patchId") else ""
                    src = r.get("source") or "manual"
                    print(f"{r['ts']}  {str(r['sha'])[:12]}  {r['kind']:8} {r['status']:4} ({src}{dirty_tag}){backend}{pid}  {r['summary']}")
            return 0

        if ns.subcmd == "check":
            required = _parse_require_list(ns.require, cfg)
            allow_pid = False if ns.no_patch_id else None
            verified_kinds = None
            if ns.require_verified:
                configured_vk = list((cfg.data.get("merge") or {}).get("requireVerifiedKinds") or [])
                verified_kinds = sorted(set(configured_vk) | {k for k in required if k not in PATCH_ID_CARRY_KINDS})
            result = check_evidence(
                cfg,
                sha=ns.sha,
                required=required,
                base_ref=ns.base,
                allow_patch_id=allow_pid,
                verified_kinds=verified_kinds,
            )
            if ns.as_json:
                json.dump(result, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                if not required:
                    print(f"OK: no required evidence configured for {result['sha'][:12]}")
                elif result["ok"]:
                    details = []
                    for k in required:
                        via = result["matchedBy"].get(k)
                        details.append(f"{k} ({via})" if via and via != "sha" else k)
                    print(f"OK: all required evidence satisfied for {result['sha'][:12]} ({', '.join(details)})")
                else:
                    problems = []
                    if result["missing"]:
                        problems.append("missing: " + ", ".join(result["missing"]))
                    if result["failed"]:
                        problems.append("latest failed: " + ", ".join(result["failed"]))
                    if result["dirty"]:
                        problems.append("dirty tree: " + ", ".join(result["dirty"]))
                    if result.get("unverified"):
                        problems.append("manual self-report rejected (run `qstack verify`): " + ", ".join(result["unverified"]))
                    print(f"FAIL: evidence check failed for {result['sha'][:12]} ({'; '.join(problems)})")
            return 0 if result["ok"] else 1
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2
    except RuntimeError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 1
    return 2


def cmd_verify(cfg, args):
    """Run a verification command and record SHA-bound evidence with real exitCode and durationMs."""
    parser = argparse.ArgumentParser(prog="qstack verify", allow_abbrev=False)
    parser.add_argument("--kind", required=True, help="evidence kind (test, build, verify, ...)")
    parser.add_argument("--cwd", help="working directory for the command (default: current directory)")
    parser.add_argument("--allow-dirty", action="store_true", help="allow running on dirty tree (marks evidence dirty=true)")
    parser.add_argument("--summary", help="optional custom summary")
    parser.add_argument("--json", dest="as_json", action="store_true")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="command to run after --")

    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    cmd = list(ns.command or [])
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        print("usage: qstack verify --kind <kind> [--cwd DIR] [--allow-dirty] [--summary TEXT] [--json] -- <cmd...>", file=sys.stderr)
        return 2
    if not KIND_RE.fullmatch(str(ns.kind or "").strip()):
        print(f"qstack: invalid --kind {ns.kind!r}: must match ^[a-z0-9][a-z0-9_-]*$", file=sys.stderr)
        return 2

    run_cwd = os.path.abspath(os.path.expanduser(ns.cwd)) if ns.cwd else cfg.cwd
    if not os.path.isdir(run_cwd):
        print(f"qstack: --cwd {ns.cwd!r} is not an existing directory", file=sys.stderr)
        return 2

    if ns.cwd and os.path.realpath(run_cwd) != os.path.realpath(cfg.cwd):
        from lib.config import Config
        target_cfg = Config(cwd=run_cwd)
    else:
        target_cfg = cfg

    git_root = target_cfg.checkout or git("rev-parse", "--show-toplevel", cwd=run_cwd) or run_cwd
    if not resolve_evidence_path(target_cfg):
        print("qstack: not inside a git checkout; cannot locate qstack evidence ledger", file=sys.stderr)
        return 1
    if git("rev-parse", "--verify", "HEAD", cwd=git_root) is None:
        print("qstack: cannot verify on an unborn HEAD; create an initial commit first", file=sys.stderr)
        return 2

    target_cfg.emit_warnings()
    dirty_before = is_working_tree_dirty(git_root)
    if dirty_before and not ns.allow_dirty:
        print(
            "qstack: working tree has uncommitted changes; commit first or pass --allow-dirty "
            "(dirty records do not satisfy merge-watch)",
            file=sys.stderr,
        )
        return 2

    cmd_str = shlex.join(cmd)
    started = time.monotonic()
    try:
        proc = subprocess.run(cmd, cwd=run_cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True)
        exit_code = proc.returncode
        stdout_text = proc.stdout or ""
        stderr_text = proc.stderr or ""
    except OSError as err:
        exit_code = 127
        stdout_text = ""
        stderr_text = str(err) + "\n"
    duration_ms = int((time.monotonic() - started) * 1000)

    if not ns.as_json:
        if stdout_text:
            sys.stdout.write(stdout_text)
        if stderr_text:
            sys.stderr.write(stderr_text)

    dirty_after = is_working_tree_dirty(git_root)
    dirty = dirty_before or dirty_after
    status = "pass" if exit_code == 0 else "fail"
    if ns.summary and ns.summary.strip():
        summary = ns.summary.strip()
    else:
        shown_cmd = cmd_str if len(cmd_str) <= 120 else cmd_str[:117] + "..."
        summary = f"{shown_cmd} -> exit {exit_code} ({duration_ms}ms)"

    entry, path = record_evidence(
        target_cfg,
        kind=ns.kind,
        summary=summary,
        status=status,
        command=cmd_str,
        source="verify",
        allow_dirty=(ns.allow_dirty or dirty_after),
        exit_code=exit_code,
        duration_ms=duration_ms,
        dirty_override=dirty,
    )

    dirtied_during_run = dirty_after and not dirty_before and not ns.allow_dirty
    if dirtied_during_run:
        print(
            "qstack: warning: verification command modified the working tree; recorded with dirty=true (excluded from merge-watch)",
            file=sys.stderr,
        )
    effective_exit = 1 if (dirtied_during_run and exit_code == 0) else exit_code

    if ns.as_json:
        json.dump({
            "entry": entry,
            "file": path,
            "exitCode": exit_code,
            "effectiveExitCode": effective_exit,
            "durationMs": duration_ms,
            "dirty": dirty,
            "stdout": stdout_text,
            "stderr": stderr_text,
        }, sys.stdout, indent=2, ensure_ascii=False)
        print()
    else:
        dirty_tag = " [dirty]" if dirty else ""
        print(f"Verified {entry['kind']} ({entry['status']}{dirty_tag}) for {entry['sha'][:12]} in {duration_ms}ms")
    return effective_exit
