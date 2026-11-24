"""SHA-bound local verification evidence ledger (`qstack evidence`)."""

import argparse
import json
import os
import re
import sys

from lib.common import git, utc_now_iso
from lib.events import emit_event

KIND_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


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


def sha_matches(record_sha, target_sha):
    """Match full SHAs or unique unambiguous prefixes >= 7 hex chars."""
    a = str(record_sha or "").lower()
    b = str(target_sha or "").lower()
    if not a or not b:
        return False
    if a == b:
        return True
    return min(len(a), len(b)) >= 7 and (a.startswith(b) or b.startswith(a))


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


def record_evidence(cfg, kind, summary, sha=None, status="pass", backend=None, command=None):
    """Append a single SHA-bound evidence record and emit an audit event."""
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
    branch = git("branch", "--show-current", cwd=cfg.cwd) or None
    entry = {
        "ts": utc_now_iso(),
        "sha": resolved_sha,
        "kind": clean_kind,
        "status": clean_status,
        "summary": clean_summary,
        "backend": backend.strip() if isinstance(backend, str) and backend.strip() else None,
        "command": command.strip() if isinstance(command, str) and command.strip() else None,
        "branch": branch,
        "repo": (cfg.data.get("repo") or {}).get("slug"),
    }
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    emit_event(cfg, "evidence.recorded", {
        "sha": resolved_sha,
        "kind": clean_kind,
        "status": clean_status,
        "backend": entry["backend"],
    })
    return entry, path


def check_evidence(cfg, sha=None, required=None):
    """Verify each required evidence kind has a latest 'pass' entry bound to `sha`."""
    resolved_sha = resolve_sha(cfg, sha)
    req_list = list(required) if required is not None else list((cfg.data.get("merge") or {}).get("requireEvidence") or [])
    records = [r for r in read_evidence_records(cfg) if sha_matches(r.get("sha"), resolved_sha)]

    missing = []
    failed = []
    latest = {}
    for kind in req_list:
        matches = [r for r in records if r.get("kind") == kind]
        if not matches:
            missing.append(kind)
            latest[kind] = None
            continue
        last = matches[-1]
        latest[kind] = last
        if last.get("status") != "pass":
            failed.append(kind)

    return {
        "sha": resolved_sha,
        "required": req_list,
        "ok": not missing and not failed,
        "missing": missing,
        "failed": failed,
        "latest": latest,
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
    p_rec.add_argument("--status", choices=("pass", "fail"), default="pass")
    p_rec.add_argument("--backend", help="optional reviewer/tool backend name")
    p_rec.add_argument("--command", help="optional exact command run")
    p_rec.add_argument("--json", dest="as_json", action="store_true")

    p_list = sub.add_parser("list", help="list recorded evidence entries", allow_abbrev=False)
    p_list.add_argument("--sha", help="filter to commit SHA (default: HEAD unless --all)")
    p_list.add_argument("--kind", help="filter to evidence kind")
    p_list.add_argument("--all", dest="show_all", action="store_true", help="list entries across all commits")
    p_list.add_argument("--json", dest="as_json", action="store_true")

    p_chk = sub.add_parser("check", help="verify required evidence kinds pass for a SHA", allow_abbrev=False)
    p_chk.add_argument("--sha", help="commit SHA (default: HEAD)")
    p_chk.add_argument("--require", action="append", default=None, help="comma-separated required kinds")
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
            )
            if ns.as_json:
                json.dump({"entry": entry, "file": path}, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                print(f"Recorded {entry['kind']} ({entry['status']}) evidence for {entry['sha'][:12]}: {entry['summary']}")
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
                    print(f"{r['ts']}  {str(r['sha'])[:12]}  {r['kind']:8} {r['status']:4}{backend}  {r['summary']}")
            return 0

        if ns.subcmd == "check":
            required = _parse_require_list(ns.require, cfg)
            result = check_evidence(cfg, sha=ns.sha, required=required)
            if ns.as_json:
                json.dump(result, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                if not required:
                    print(f"OK: no required evidence configured for {result['sha'][:12]}")
                elif result["ok"]:
                    print(f"OK: all required evidence satisfied for {result['sha'][:12]} ({', '.join(required)})")
                else:
                    problems = []
                    if result["missing"]:
                        problems.append("missing: " + ", ".join(result["missing"]))
                    if result["failed"]:
                        problems.append("latest failed: " + ", ".join(result["failed"]))
                    print(f"FAIL: evidence check failed for {result['sha'][:12]} ({'; '.join(problems)})")
            return 0 if result["ok"] else 1
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2
    except RuntimeError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 1
    return 2
