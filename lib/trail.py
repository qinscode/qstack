"""Append-only TSV decision trail (`qstack trail`), adapted from pstack's show-me-your-work."""

import argparse
import json
import os
import re
import sys

from lib.common import git, parse_positive_int, run_cmd, utc_now_iso
from lib.events import emit_event
from lib.task import extract_issue_number_from_branch

TRAIL_HEADERS = ("ts", "phase", "decision", "why", "evidence", "result")
FORMULA_PREFIXES = ("=", "+", "-", "@")
COMMIT_REF_RE = re.compile(r"\bcommit\s+([0-9a-fA-F]{7,40})\b")
SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_cell(value):
    """Keep each TSV cell single-line and neutralize spreadsheet formula prefixes."""
    text = re.sub(r"[\t\r\n]+", " ", str(value or "")).strip()
    if text and text[0] in FORMULA_PREFIXES:
        text = "'" + text
    return text


def _safe_branch_slug(branch):
    cleaned = SAFE_SLUG_RE.sub("-", str(branch or "detached").strip()).strip("-.")
    return cleaned[:64] or "detached"


def resolve_trail_path(cfg, explicit_file=None, issue=None, fallback_path=None):
    """Resolve the canonical `decisions.tsv` path for this issue, run, or branch."""
    if explicit_file and str(explicit_file).strip():
        raw = os.path.expanduser(str(explicit_file).strip())
        if os.path.isabs(raw):
            return raw
        return os.path.abspath(os.path.join(cfg.cwd, raw))
    if fallback_path and str(fallback_path).strip():
        return os.path.abspath(os.path.expanduser(str(fallback_path).strip()))

    issue_num = None
    if issue is not None and str(issue).strip():
        issue_num = parse_positive_int(issue, "issue")
    elif cfg.checkout:
        branch = git("branch", "--show-current", cwd=cfg.cwd) or ""
        if branch:
            issue_num = extract_issue_number_from_branch(cfg, branch)

    if issue_num and cfg.main_checkout:
        work_dir = (cfg.data.get("task") or {}).get("workDir") or ".work"
        return os.path.join(cfg.main_checkout, work_dir, str(issue_num), "decisions.tsv")

    if cfg.common_dir:
        branch = git("branch", "--show-current", cwd=cfg.cwd) or "detached"
        return os.path.join(cfg.common_dir, "qstack", "trails", f"{_safe_branch_slug(branch)}.tsv")

    return os.path.abspath(os.path.join(cfg.cwd, "decisions.tsv"))


def append_trail_row(path, phase, decision, why, evidence, result, ts=None):
    """Append one sanitized row to an append-only TSV trail, writing the header on first use."""
    clean_phase = sanitize_cell(phase)
    clean_decision = sanitize_cell(decision)
    clean_why = sanitize_cell(why)
    clean_evidence = sanitize_cell(evidence)
    clean_result = sanitize_cell(result)
    if not clean_phase:
        raise ValueError("--phase must be non-empty")
    if not clean_decision:
        raise ValueError("--decision must be non-empty")

    stamp = ts or utc_now_iso()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    need_header = not os.path.exists(path) or os.path.getsize(path) == 0
    row_values = (stamp, clean_phase, clean_decision, clean_why, clean_evidence, clean_result)
    with open(path, "a", encoding="utf-8") as fh:
        if need_header:
            fh.write("\t".join(TRAIL_HEADERS) + "\n")
        fh.write("\t".join(row_values) + "\n")
    return dict(zip(TRAIL_HEADERS, row_values))


def read_trail_rows(path):
    """Read rows from a TSV decision trail. Returns `(rows, structural_errors)`."""
    if not path or not os.path.isfile(path):
        return [], []
    rows = []
    errors = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        lines = [line.rstrip("\r\n") for line in fh]
    non_empty = [(idx + 1, line) for idx, line in enumerate(lines) if line.strip()]
    if not non_empty:
        return [], []

    first_lineno, first_line = non_empty[0]
    header_cols = tuple(first_line.split("\t"))
    if header_cols != TRAIL_HEADERS:
        errors.append(
            f"line {first_lineno}: invalid TSV header {list(header_cols)!r}; expected {list(TRAIL_HEADERS)!r}"
        )
        start_idx = 0
    else:
        start_idx = 1

    for lineno, line in non_empty[start_idx:]:
        cols = line.split("\t")
        if len(cols) != len(TRAIL_HEADERS):
            errors.append(f"line {lineno}: expected {len(TRAIL_HEADERS)} tab-separated columns, got {len(cols)}")
            continue
        item = dict(zip(TRAIL_HEADERS, cols))
        item["_line"] = lineno
        rows.append(item)
    return rows, errors


def prior_ts_range(rows):
    """Return `'<first>..<last>'` timestamp range for existing rows, or None when empty."""
    stamps = [r.get("ts") for r in rows if r.get("ts")]
    if not stamps:
        return None
    if len(stamps) == 1:
        return stamps[0]
    return f"{stamps[0]}..{stamps[-1]}"


def audit_trail(cfg, path, current_run_only=False):
    """Run deterministic structural and evidence-pointer checks over a decision trail."""
    if not path or not os.path.isfile(path):
        return {
            "path": path,
            "exists": False,
            "totalRows": 0,
            "auditedRows": 0,
            "currentRunOnly": bool(current_run_only),
            "ok": False,
            "structuralErrors": [f"trail file does not exist: {path}"],
            "weakEvidenceRows": [],
            "brokenCommitRefs": [],
            "inconclusiveRows": [],
            "lastStartLine": None,
        }

    rows, structural_errors = read_trail_rows(path)
    weak_evidence = []
    broken_commits = []
    inconclusive = []
    last_start_idx = None
    last_start_line = None

    for idx, row in enumerate(rows):
        if row["phase"].strip().lower() == "start":
            last_start_idx = idx
            last_start_line = row["_line"]

    audited_rows = rows[last_start_idx:] if (current_run_only and last_start_idx is not None) else rows

    for row in audited_rows:
        lineno = row["_line"]
        if not row["evidence"].strip() or not row["why"].strip():
            weak_evidence.append({
                "line": lineno,
                "phase": row["phase"],
                "decision": row["decision"],
                "missing": [k for k in ("why", "evidence") if not row[k].strip()],
            })
        result_lower = row["result"].strip().lower().lstrip("'")
        if "inconclusive" in result_lower:
            inconclusive.append({
                "line": lineno,
                "phase": row["phase"],
                "decision": row["decision"],
                "result": row["result"],
            })
        if cfg.checkout:
            for match in COMMIT_REF_RE.finditer(row["evidence"]):
                sha = match.group(1)
                chk = run_cmd(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=cfg.cwd)
                if chk.returncode != 0:
                    broken_commits.append({
                        "line": lineno,
                        "sha": sha,
                        "decision": row["decision"],
                    })

    ok = not structural_errors and not weak_evidence and not broken_commits and not inconclusive and bool(audited_rows)
    return {
        "path": path,
        "exists": True,
        "totalRows": len(rows),
        "auditedRows": len(audited_rows),
        "currentRunOnly": bool(current_run_only),
        "ok": ok,
        "structuralErrors": structural_errors,
        "weakEvidenceRows": weak_evidence,
        "brokenCommitRefs": broken_commits,
        "inconclusiveRows": inconclusive,
        "lastStartLine": last_start_line,
    }


def _resolve_active_run_trail(cfg, run_id=None):
    """Best-effort lookup of an autopilot run's trailPath without circular top-level imports."""
    try:
        from lib.autopilot import load_run
        run_data, _path = load_run(cfg, run_id=run_id, required=bool(run_id))
        if run_data and run_data.get("trailPath"):
            return run_data["trailPath"]
    except RuntimeError:
        if run_id:
            raise
    return None


def cmd_trail(cfg, args):
    parser = argparse.ArgumentParser(prog="qstack trail", allow_abbrev=False)
    sub = parser.add_subparsers(dest="subcmd")

    p_log = sub.add_parser("log", help="append a decision row to decisions.tsv", allow_abbrev=False)
    p_log.add_argument("--phase", required=True, help="phase or workstream (e.g. start, frame, iter-1, verify, pause)")
    p_log.add_argument("--decision", required=True, help="what was chosen or done (one line)")
    p_log.add_argument("--why", required=True, help="plain-language reason")
    p_log.add_argument("--evidence", required=True, help="concrete pointer (commit SHA, PR, file:line, command)")
    p_log.add_argument("--result", required=True, help="outcome or predicate state")
    p_log.add_argument("--file", dest="trail_file", help="explicit trail TSV path")
    p_log.add_argument("--issue", help="issue number (stores under .work/<N>/decisions.tsv)")
    p_log.add_argument("--run", dest="run_id", help="autopilot run ID whose trail to append to")
    p_log.add_argument("--json", dest="as_json", action="store_true")

    p_show = sub.add_parser("show", help="print rows from the decision trail", allow_abbrev=False)
    p_show.add_argument("--file", dest="trail_file", help="explicit trail TSV path")
    p_show.add_argument("--issue", help="issue number")
    p_show.add_argument("--run", dest="run_id", help="autopilot run ID")
    p_show.add_argument("--tail", type=int, default=0, help="show only the last N rows")
    p_show.add_argument("--json", dest="as_json", action="store_true")

    p_aud = sub.add_parser("audit-check", help="verify trail structure, evidence pointers, and unresolved items", allow_abbrev=False)
    p_aud.add_argument("--file", dest="trail_file", help="explicit trail TSV path")
    p_aud.add_argument("--issue", help="issue number")
    p_aud.add_argument("--run", dest="run_id", help="autopilot run ID")
    p_aud.add_argument("--current-run", action="store_true", help="audit only rows from the latest `start` boundary row onward")
    p_aud.add_argument("--json", dest="as_json", action="store_true")

    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if not ns.subcmd:
        parser.print_help(sys.stderr)
        return 2

    cfg.emit_warnings()
    try:
        fallback = None
        if not ns.trail_file and not ns.issue:
            fallback = _resolve_active_run_trail(cfg, run_id=ns.run_id)
        elif ns.run_id and not ns.trail_file:
            fallback = _resolve_active_run_trail(cfg, run_id=ns.run_id)
        path = resolve_trail_path(cfg, explicit_file=ns.trail_file, issue=ns.issue, fallback_path=fallback)

        if ns.subcmd == "log":
            row = append_trail_row(path, ns.phase, ns.decision, ns.why, ns.evidence, ns.result)
            emit_event(cfg, "trail.logged", {"phase": row["phase"], "result": row["result"], "file": path})
            if ns.as_json:
                json.dump({"file": path, "row": row}, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                print(f"Logged [{row['phase']}] -> {path}: {row['decision']} ({row['result']})")
            return 0

        if ns.subcmd == "show":
            if ns.tail < 0:
                raise ValueError("--tail must be >= 0")
            rows, errors = read_trail_rows(path)
            shown = rows[-ns.tail:] if ns.tail and rows else rows
            clean_shown = [{k: v for k, v in r.items() if k != "_line"} for r in shown]
            if ns.as_json:
                json.dump({"file": path, "totalRows": len(rows), "errors": errors, "rows": clean_shown}, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                if not rows and not errors:
                    print(f"(no trail rows in {path})")
                else:
                    print(f"Trail: {path} ({len(rows)} rows)")
                    for r in clean_shown:
                        print(f"{r['ts']}  [{r['phase']}]  {r['decision']}  | why: {r['why']} | ev: {r['evidence']} | => {r['result']}")
                for err in errors:
                    print(f"WARN: {err}", file=sys.stderr)
            return 0

        if ns.subcmd == "audit-check":
            report = audit_trail(cfg, path, current_run_only=ns.current_run)
            if ns.as_json:
                json.dump(report, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                scope_note = (
                    f"current run: {report['auditedRows']}/{report['totalRows']} rows from line {report['lastStartLine']}"
                    if report["currentRunOnly"] and report["lastStartLine"] is not None
                    else f"{report['totalRows']} rows"
                )
                if report["ok"]:
                    print(f"OK: trail {path} passed structural & evidence-pointer checks ({scope_note})")
                else:
                    print(f"FAIL: trail audit found issues in {path} ({scope_note}):")
                    for err in report["structuralErrors"]:
                        print(f"  - structural: {err}")
                    for item in report["weakEvidenceRows"]:
                        print(f"  - line {item['line']}: missing {', '.join(item['missing'])} ({item['decision']})")
                    for item in report["brokenCommitRefs"]:
                        print(f"  - line {item['line']}: commit {item['sha']} not found in git ({item['decision']})")
                    for item in report["inconclusiveRows"]:
                        print(f"  - line {item['line']}: INCONCLUSIVE result ({item['decision']})")
            return 0 if report["ok"] else 1
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2
    except RuntimeError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 1
    return 2
