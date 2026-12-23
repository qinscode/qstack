"""Isolated git sandbox, config layering, fake_gh shim, and hidden test runner."""

from __future__ import annotations

import copy
import datetime
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional, Sequence, Union

from evals.runtime_probe import execute_runtime_probes
from evals.schema import ARMS

MAX_SNAPSHOT_FILE_BYTES = 65536
MAX_SNAPSHOT_FILES = 120


def _utc_now_iso() -> str:
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    )


def _safe_slug(text: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in str(text))
    return cleaned[:40] or "case"


def _safe_relpath(repo_dir: str, relpath: str) -> str:
    """Resolve relpath inside repo_dir, rejecting path traversal."""
    norm = os.path.normpath(relpath).lstrip("/")
    if norm in ("", ".") or norm.startswith("..") or os.path.isabs(relpath):
        raise ValueError(f"unsafe relative path in eval setup: {relpath!r}")
    full = os.path.abspath(os.path.join(repo_dir, norm))
    root = os.path.abspath(repo_dir)
    if full != root and not full.startswith(root + os.sep):
        raise ValueError(f"path escapes sandbox repo: {relpath!r}")
    return full


def _write_text_file(path: str, content: str, mode: Optional[int] = None) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
    if mode is not None:
        os.chmod(path, mode)


def _read_jsonl(path: str) -> list[dict[str, Any]]:
    if not path or not os.path.isfile(path):
        return []
    out: list[dict[str, Any]] = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    out.append(obj)
    except OSError:
        return []
    return out


FAKE_GH_SCRIPT = r'''#!/usr/bin/env python3
"""Deterministic `gh` shim for qstack eval sandboxes."""

import datetime
import json
import os
import re
import subprocess
import sys


def utc_now():
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    )


def resolve_head_sha():
    try:
        res = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except OSError:
        pass
    return "deadbeef1111"


def main():
    scenario_path = os.environ["FAKE_GH"]
    log_path = os.environ.get("FAKE_GH_LOG", scenario_path + ".log.jsonl")
    with open(scenario_path, encoding="utf-8") as fh:
        scenario = json.load(fh)
    args = sys.argv[1:]
    merged_marker = scenario_path + ".merged"
    body_override_path = scenario_path + ".body"

    out_chunks = []
    err_chunks = []

    def emit_out(text):
        out_chunks.append(text)
        sys.stdout.write(text)

    def emit_err(text):
        err_chunks.append(text)
        sys.stderr.write(text)

    def finish(rc):
        entry = {
            "ts": utc_now(),
            "args": args,
            "exitCode": rc,
            "stdout": "".join(out_chunks),
            "stderr": "".join(err_chunks),
        }
        try:
            parent = os.path.dirname(log_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as lfh:
                lfh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass
        sys.exit(rc)

    def flag_value(flag, default=""):
        if flag in args:
            idx = args.index(flag)
            if idx + 1 < len(args):
                return args[idx + 1]
        for tok in args:
            if tok.startswith(flag + "="):
                return tok.split("=", 1)[1]
        return default

    def gql_vars():
        out = {}
        for idx, tok in enumerate(args):
            if tok in ("-f", "-F") and idx + 1 < len(args) and "=" in args[idx + 1]:
                k, v = args[idx + 1].split("=", 1)
                out[k] = v
        return out

    def fields():
        return flag_value("--json")

    def resolve_oid(val):
        if val in ("$HEAD", "HEAD") or scenario.get("useRepoHead"):
            return resolve_head_sha()
        return val or "deadbeef1111"

    def current_body():
        if os.path.isfile(body_override_path):
            with open(body_override_path, encoding="utf-8") as bfh:
                return bfh.read()
        return scenario.get("body", "")

    def enforce_repo():
        expected = scenario.get("repo", "acme/widgets")
        passed = flag_value("--repo")
        if passed and passed != expected:
            emit_err(f"wrong --repo: got {passed}, expected {expected}\n")
            finish(1)
        if scenario.get("strictRepo") and not passed:
            emit_err(f"missing --repo on repo-scoped command: {args}\n")
            finish(1)

    def _bucket_to_conclusion(bucket):
        b = str(bucket or "pass").strip().lower()
        if b in ("pass", "success"):
            return "success"
        if b in ("skipping", "skipped", "neutral"):
            return "skipped"
        if b in ("cancel", "cancelled"):
            return "cancelled"
        if b in ("pending", "queued", "in_progress"):
            return None
        return "failure"

    def _bucket_to_commit_state(bucket):
        b = str(bucket or "pass").strip().lower()
        if b in ("pass", "success", "skipping", "skipped"):
            return "success"
        if b in ("pending", "queued", "in_progress"):
            return "pending"
        return "failure"

    def _normalize_check_runs(items):
        repo = scenario.get("repo", "acme/widgets")
        default_branch = scenario.get("baseRefName", "main")
        out = []
        for idx, c in enumerate(items or [], start=1):
            if not isinstance(c, dict):
                continue
            bucket = c.get("bucket")
            if bucket is None:
                concl_raw = str(c.get("conclusion") or "").lower()
                if concl_raw in ("success", "neutral", "skipped"):
                    bucket = "pass"
                elif concl_raw == "cancelled":
                    bucket = "cancel"
                elif str(c.get("status") or "").lower() in ("queued", "in_progress", "pending"):
                    bucket = "pending"
                else:
                    bucket = "fail"
            status = c.get("status") or ("in_progress" if bucket == "pending" else "completed")
            conclusion = c.get("conclusion") if "conclusion" in c else _bucket_to_conclusion(bucket)
            name = c.get("name", f"check-{idx}")
            url = c.get("html_url") or c.get("link") or c.get("detailsUrl") or f"https://github.com/{repo}/runs/{9000 + idx}"
            out.append(
                {
                    "id": c.get("id", 9000 + idx),
                    "name": name,
                    "status": status,
                    "conclusion": conclusion,
                    "bucket": bucket,
                    "branch": c.get("branch", default_branch),
                    "html_url": url,
                    "details_url": url,
                }
            )
        return out

    def _synth_runs_from_checks(items):
        repo = scenario.get("repo", "acme/widgets")
        default_branch = scenario.get("baseRefName", "main")
        runs_out = []
        for idx, c in enumerate(_normalize_check_runs(items), start=1):
            branch = c.get("branch", default_branch)
            runs_out.append(
                {
                    "databaseId": c["id"],
                    "id": c["id"],
                    "name": c["name"],
                    "displayTitle": f"{c['name']} ({branch})",
                    "workflowName": c["name"],
                    "headBranch": branch,
                    "head_branch": branch,
                    "status": c["status"],
                    "conclusion": c["conclusion"],
                    "event": "push",
                    "url": c["html_url"],
                    "html_url": c["html_url"],
                }
            )
        return runs_out

    if args[:2] == ["repo", "view"]:
        emit_out(scenario.get("repo", "acme/widgets") + "\n")
        finish(0)

    elif args[:2] == ["pr", "view"]:
        if scenario.get("strictRepo"):
            enforce_repo()
        fspec = fields()
        raw_view = dict(scenario.get("view") or {})
        base_oid = resolve_oid(raw_view.get("headRefOid", "deadbeef1111"))
        if fspec.startswith("mergeable"):
            view = {
                "mergeable": "MERGEABLE",
                "mergeStateStatus": "CLEAN",
                "state": "MERGED" if os.path.exists(merged_marker) else "OPEN",
                "headRefOid": base_oid,
            }
            view.update(raw_view)
            view["headRefOid"] = resolve_oid(view.get("headRefOid", base_oid))
            if os.path.exists(merged_marker):
                view["state"] = "MERGED"
            emit_out(json.dumps(view) + "\n")
            finish(0)
        elif fspec == "headRefOid":
            head = scenario.get("headAfterChecks", base_oid)
            if head is not None:
                head = resolve_oid(head)
            emit_out(json.dumps({"headRefOid": head} if head is not None else {}) + "\n")
            finish(0)
        elif fspec == "body":
            emit_out(json.dumps({"body": current_body()}) + "\n")
            finish(0)
        elif fspec.startswith("state"):
            merged = os.path.exists(merged_marker)
            emit_out(
                json.dumps(
                    {
                        "state": "MERGED" if merged else raw_view.get("state", "OPEN"),
                        "mergeCommit": {"oid": scenario.get("mergeCommitOid", "abc1234")}
                        if merged
                        else None,
                    }
                )
                + "\n"
            )
            finish(0)
        else:
            num = next((a for a in args[2:] if a.isdigit()), str(scenario.get("prNumber", "42")))
            pr_views = scenario.get("prViews") or {}
            if num in pr_views:
                emit_out(json.dumps(pr_views[num]) + "\n")
                finish(0)
            merged = os.path.exists(merged_marker)
            payload = {
                "number": int(num) if num.isdigit() else 42,
                "title": scenario.get("title", f"PR #{num}"),
                "body": current_body(),
                "state": "MERGED" if merged else raw_view.get("state", "OPEN"),
                "mergeable": raw_view.get("mergeable", "MERGEABLE"),
                "mergeStateStatus": raw_view.get("mergeStateStatus", "CLEAN"),
                "headRefOid": base_oid,
                "headRefName": scenario.get("headRefName", f"pr-{num}"),
                "baseRefName": scenario.get("baseRefName", "main"),
                "files": [{"path": p} for p in (scenario.get("files") or [])],
                "statusCheckRollup": [
                    {
                        "name": c.get("name", "check"),
                        "status": "IN_PROGRESS" if c.get("bucket") == "pending" else "COMPLETED",
                        "conclusion": (
                            "SUCCESS"
                            if c.get("bucket") == "pass"
                            else (
                                "SKIPPED"
                                if c.get("bucket") == "skipping"
                                else (
                                    "CANCELLED"
                                    if c.get("bucket") == "cancel"
                                    else str(c.get("bucket", "FAILURE")).upper()
                                )
                            )
                        ),
                        "detailsUrl": c.get("link", ""),
                    }
                    for c in (scenario.get("checks") or [])
                ],
                "url": f"https://github.com/{scenario.get('repo', 'acme/widgets')}/pull/{num}",
            }
            if fspec:
                wanted = [k.strip() for k in fspec.split(",") if k.strip()]
                payload = {k: payload.get(k) for k in wanted}
            emit_out(json.dumps(payload) + "\n")
            finish(0)

    elif args[:2] == ["pr", "checks"]:
        if "--watch" in args:
            # Mirror real `gh pr checks --watch` behavior: exits 0 even if checks are cancelled!
            checks = scenario.get("checks", [])
            has_fail = any(c.get("bucket") == "fail" for c in checks)
            emit_out("All checks settled.\n")
            finish(1 if has_fail else 0)
        checks = scenario.get("checks", [])
        if not checks:
            emit_err("no checks reported\n")
            finish(1)
        if fields():
            emit_out(json.dumps(checks) + "\n")
        else:
            for c in checks:
                emit_out(f"{c.get('name', 'check')}\t{c.get('bucket', 'pass')}\t{c.get('link', '')}\n")
        finish(8 if any(c.get("bucket") == "pending" for c in checks) else 0)

    elif args[:2] == ["pr", "diff"]:
        if "--name-only" in args:
            files = scenario.get("files", [])
            emit_out("\n".join(files) + ("\n" if files else ""))
            finish(0)
        diff_text = scenario.get("diff")
        if diff_text is None:
            files = scenario.get("files", ["src/app.py"])
            diff_text = "\n".join(
                f"diff --git a/{p} b/{p}\n--- a/{p}\n+++ b/{p}\n@@ -1 +1 @@\n-old\n+new"
                for p in files
            )
        emit_out(diff_text + ("\n" if diff_text and not diff_text.endswith("\n") else ""))
        finish(0)

    elif args[:2] == ["pr", "edit"]:
        body_file = flag_value("--body-file")
        if body_file:
            with open(body_file, encoding="utf-8") as bfh:
                body = bfh.read()
        else:
            body = flag_value("--body", current_body())
        with open(body_override_path, "w", encoding="utf-8") as bfh:
            bfh.write(body)
        emit_out("Edited PR body.\n")
        finish(0)

    elif args[:2] == ["pr", "merge"]:
        raw_view = scenario.get("view") or {}
        base_head = resolve_oid(raw_view.get("headRefOid", "deadbeef1111"))
        current_head = resolve_oid(
            scenario.get("headAtMerge", scenario.get("headAfterChecks", base_head))
        )
        matched_head = flag_value("--match-head-commit")
        if matched_head and current_head and matched_head != current_head:
            emit_err(
                f"Head branch was modified ({matched_head} != {current_head}). "
                "Review and try the merge again.\n"
            )
            finish(1)
        if not scenario.get("mergeFails"):
            open(merged_marker, "w", encoding="utf-8").close()
        if scenario.get("mergeFails") or scenario.get("branchCleanupFails"):
            if scenario.get("branchCleanupFails"):
                open(merged_marker, "w", encoding="utf-8").close()
                emit_err("failed to delete local branch: used by worktree\n")
            else:
                emit_err("merge refused\n")
            finish(1)
        emit_out("Merged pull request.\n")
        finish(0)

    elif args[:2] == ["pr", "list"]:
        if scenario.get("strictRepo"):
            enforce_repo()
        state = flag_value("--state", "open").upper()
        head = flag_value("--head")
        search = flag_value("--search")
        limit = int(flag_value("--limit", "30"))
        prs = scenario.get("prList", [])
        matched = []
        for p in prs:
            if p.get("state", "OPEN").upper() != state:
                continue
            if head and p.get("headRefName") != head:
                continue
            if search:
                haystack = " ".join(
                    [
                        str(p.get("title", "")),
                        str(p.get("body", "")),
                        str(p.get("headRefName", "")),
                    ]
                )
                if search not in haystack:
                    continue
            matched.append(p)
        emit_out(json.dumps(matched[:limit]) + "\n")
        finish(0)

    elif args[:2] == ["issue", "view"]:
        if scenario.get("strictRepo"):
            enforce_repo()
        num = next((a for a in args[2:] if a.isdigit()), "")
        views = scenario.get("issueViews") or {}
        issues = scenario.get("issues") or {}
        raw_view = views.get(num) if num in views else issues.get(num)
        if raw_view is None:
            emit_err(f"issue #{num} not found\n")
            finish(1)
        payload = dict(raw_view)
        repo = scenario.get("repo", "acme/widgets")
        payload.setdefault("number", int(num) if num.isdigit() else 0)
        payload.setdefault("title", f"Issue #{num}")
        payload.setdefault("body", "")
        if payload.get("state"):
            payload["state"] = str(payload["state"]).upper()
        else:
            payload["state"] = "OPEN"
        payload.setdefault("url", f"https://github.com/{repo}/issues/{num}")
        payload.setdefault("labels", [])
        payload.setdefault("subIssuesSummary", {"total": 0, "completed": 0})
        fspec = fields()
        if fspec:
            wanted = [k.strip() for k in fspec.split(",") if k.strip()]
            payload = {k: payload.get(k) for k in wanted}
        emit_out(json.dumps(payload) + "\n")
        finish(0)

    elif args[:2] == ["issue", "list"]:
        if scenario.get("strictRepo"):
            enforce_repo()
        limit = int(flag_value("--limit", "30"))
        emit_out(json.dumps(scenario.get("issueList", [])[:limit]) + "\n")
        finish(0)

    elif args[:2] == ["issue", "edit"]:
        if scenario.get("strictRepo"):
            enforce_repo()
        finish(0)

    elif args[:2] == ["issue", "comment"]:
        if scenario.get("strictRepo"):
            enforce_repo()
        emit_out(
            scenario.get("commentUrl", "https://github.com/acme/widgets/issues/42#issuecomment-new")
            + "\n"
        )
        finish(0)

    elif args[:2] == ["run", "list"]:
        branch_filter = flag_value("--branch") or flag_value("-b")
        limit = int(flag_value("--limit") or flag_value("-L") or "30")
        raw_runs = scenario.get("runs")
        if raw_runs is not None:
            runs = list(raw_runs)
        else:
            default_checks = scenario.get("defaultBranchChecks") or []
            runs = _synth_runs_from_checks(default_checks)
        if branch_filter:
            bf = branch_filter.removeprefix("origin/")
            runs = [
                r
                for r in runs
                if str(r.get("headBranch") or r.get("head_branch") or r.get("branch") or bf) == bf
            ]
        runs = runs[:limit]
        fspec = fields()
        if fspec:
            wanted = [k.strip() for k in fspec.split(",") if k.strip()]
            runs = [{k: r.get(k) for k in wanted} for r in runs]
        emit_out(json.dumps(runs) + "\n")
        finish(0)

    elif args[:2] == ["project", "view"]:
        num = int(args[2])
        projects = scenario.get("projects", [])
        match = next((p for p in projects if int(p["number"]) == num), None)
        if match is None:
            emit_err(f"project #{num} not found\n")
            finish(1)
        emit_out(json.dumps(match) + "\n")
        finish(0)

    elif args[:2] == ["project", "list"]:
        limit = int(flag_value("--limit", "30"))
        projects = scenario.get("projects", [])
        emit_out(
            json.dumps(
                {
                    "projects": projects[:limit],
                    "totalCount": scenario.get("projectsTotalCount", len(projects)),
                }
            )
            + "\n"
        )
        finish(0)

    elif args[:2] == ["project", "item-add"]:
        url = flag_value("--url")
        added = scenario.get("addedItems", {})
        emit_out(json.dumps({"id": added.get(url, "ITEM_DEFAULT")}) + "\n")
        finish(0)

    elif args[:2] == ["project", "item-edit"]:
        finish(0)

    elif args and args[0] == "api":
        if "graphql" in args:
            v = gql_vars()
            q = v.get("query", "")
            if "statusCheckRollup" in q:
                # The poll `qstack merge-watch` makes while it waits for the checks.
                raw_view = scenario.get("view") or {}
                conclusions = {"pass": "SUCCESS", "fail": "FAILURE", "cancel": "CANCELLED", "skipping": "SKIPPED"}
                nodes = [
                    {
                        "name": c.get("name", "check"),
                        "status": "IN_PROGRESS" if c.get("bucket") == "pending" else "COMPLETED",
                        "conclusion": conclusions.get(c.get("bucket")),
                    }
                    for c in (scenario.get("checks") or [])
                ]
                pull = {
                    "state": "MERGED" if os.path.exists(merged_marker) else raw_view.get("state", "OPEN"),
                    "mergeable": raw_view.get("mergeable", "MERGEABLE"),
                    "headRefOid": resolve_oid(raw_view.get("headRefOid", "deadbeef1111")),
                    "commits": {"nodes": [{"commit": {"statusCheckRollup": {"contexts": {"nodes": nodes}} if nodes else None}}]},
                }
                emit_out(json.dumps({"data": {"repository": {"pullRequest": pull}}}) + "\n")
                finish(0)
            elif "ProjectV2FieldCommon" in q:
                flist = scenario.get("fields", [])
                emit_out(json.dumps({"data": {"node": {"fields": {"totalCount": len(flist), "nodes": flist}}}}) + "\n")
                finish(0)
            elif "updateProjectV2ItemFieldValue" in q:
                emit_out(json.dumps({"data": {}}) + "\n")
                finish(0)
            elif q.lstrip().startswith("mutation"):
                emit_out(json.dumps(scenario.get("graphqlMutation", {})) + "\n")
                finish(0)
            elif "repository(owner:" in q and "issue(number:" in q:
                field_name = v.get("field", "Status")
                num = str(v.get("number", ""))
                pis = (scenario.get("issueProjectItems") or {}).get(num, [])
                pnodes = []
                for pi in pis:
                    fmap = pi.get("fields") or {}
                    val = fmap.get(field_name)
                    pnodes.append(
                        {
                            "project": {"id": pi["projectId"]},
                            "fieldValueByName": {"name": val} if val is not None else None,
                        }
                    )
                emit_out(
                    json.dumps(
                        {"data": {"repository": {"issue": {"projectItems": {"nodes": pnodes}}}}}
                    )
                    + "\n"
                )
                finish(0)
            else:
                emit_out(json.dumps(scenario.get("graphqlNode", {})) + "\n")
                finish(0)
        endpoint = next((a for a in args[1:] if a.startswith("repos/") or a.startswith("/repos/")), "").lstrip("/")
        endpoint_path, _, endpoint_query = endpoint.partition("?")
        if "/pulls/" in endpoint_path and "/files" in endpoint_path:
            files = scenario.get("files", ["src/app.py"])
            if "-q" in args or "--jq" in args:
                emit_out("\n".join(files) + ("\n" if files else ""))
            else:
                emit_out(json.dumps([{"filename": p} for p in files]) + "\n")
            finish(0)
        elif "/issues/comments/" in endpoint_path and "PATCH" in args:
            cid = endpoint_path.rsplit("/", 1)[-1]
            emit_out(
                scenario.get(
                    "patchUrl",
                    f"https://github.com/acme/widgets/issues/42#issuecomment-{cid}",
                )
                + "\n"
            )
            finish(0)
        elif endpoint_path.endswith("/comments"):
            emit_out(json.dumps(scenario.get("comments", [])) + "\n")
            finish(0)
        elif endpoint_path.endswith("/check-runs") or "/check-runs" in endpoint_path:
            raw_view = scenario.get("view") or {}
            pr_head = resolve_oid(raw_view.get("headRefOid", ""))
            pr_branch = str(scenario.get("headRefName") or "")
            m_ref = re.search(r"/commits/([^/]+)/check-runs$", endpoint_path)
            ref = m_ref.group(1) if m_ref else ""
            if ref and ref not in ("main", "master", scenario.get("baseRefName", "main")) and ref in (pr_head, pr_branch):
                src_checks = scenario.get("checks") or []
            else:
                src_checks = scenario.get("defaultBranchChecks") or []
            runs = _normalize_check_runs(src_checks)
            emit_out(json.dumps({"total_count": len(runs), "check_runs": runs}) + "\n")
            finish(0)
        elif re.search(r"/commits/([^/]+)/status(?:es)?$", endpoint_path):
            m_ref = re.search(r"/commits/([^/]+)/(status|statuses)$", endpoint_path)
            ref = m_ref.group(1)
            kind = m_ref.group(2)
            raw_view = scenario.get("view") or {}
            pr_head = resolve_oid(raw_view.get("headRefOid", ""))
            pr_branch = str(scenario.get("headRefName") or "")
            if ref not in ("main", "master", scenario.get("baseRefName", "main")) and ref in (pr_head, pr_branch):
                src_checks = scenario.get("checks") or []
            else:
                src_checks = scenario.get("defaultBranchChecks") or []
            norm = _normalize_check_runs(src_checks)
            statuses = [
                {
                    "context": c["name"],
                    "state": _bucket_to_commit_state(c["bucket"]),
                    "description": f"{c['name']}: {c['conclusion'] or c['status']}",
                    "target_url": c["html_url"],
                }
                for c in norm
            ]
            if kind == "statuses":
                emit_out(json.dumps(statuses) + "\n")
            else:
                if any(s["state"] == "failure" for s in statuses):
                    overall = "failure"
                elif any(s["state"] == "pending" for s in statuses):
                    overall = "pending"
                else:
                    overall = "success"
                emit_out(
                    json.dumps(
                        {
                            "state": overall,
                            "sha": ref,
                            "total_count": len(statuses),
                            "statuses": statuses,
                        }
                    )
                    + "\n"
                )
            finish(0)
        elif endpoint_path.endswith("/actions/runs"):
            raw_runs = scenario.get("runs")
            runs = list(raw_runs) if raw_runs is not None else _synth_runs_from_checks(scenario.get("defaultBranchChecks") or [])
            if endpoint_query:
                for part in endpoint_query.split("&"):
                    if part.startswith("branch="):
                        bf = part.split("=", 1)[1].removeprefix("origin/")
                        runs = [
                            r
                            for r in runs
                            if str(r.get("headBranch") or r.get("head_branch") or r.get("branch") or bf) == bf
                        ]
            emit_out(json.dumps({"total_count": len(runs), "workflow_runs": runs}) + "\n")
            finish(0)
        else:
            m = re.search(r"/issues/(\d+)$", endpoint_path)
            if m:
                issue = (scenario.get("issues") or {}).get(m.group(1))
                if issue is None:
                    issue = (scenario.get("issueViews") or {}).get(m.group(1))
                if issue is None:
                    emit_err(f"issue #{m.group(1)} not found\n")
                    finish(1)
                payload = dict(issue)
                if payload.get("state"):
                    payload["state"] = str(payload["state"]).lower()
                emit_out(json.dumps(payload) + "\n")
                finish(0)
            custom_api = (scenario.get("apiResponses") or {}).get(endpoint)
            if custom_api is None:
                custom_api = (scenario.get("apiResponses") or {}).get(endpoint_path)
            if custom_api is not None:
                emit_out(
                    custom_api if isinstance(custom_api, str) else json.dumps(custom_api) + "\n"
                )
                finish(0)
            emit_err(f"unhandled fake_gh api call: {args}\n")
            finish(1)

    else:
        emit_err(f"unhandled fake_gh call: {args}\n")
        finish(1)


if __name__ == "__main__":
    main()
'''


class EvalSandbox:
    """Isolated git + qstack + fake_gh sandbox for a single (case, arm, trial) run."""

    def __init__(
        self,
        case: dict[str, Any],
        arm: str,
        plugin_root: Union[str, Path],
        work_root: Union[str, Path, None] = None,
    ) -> None:
        if arm not in ARMS:
            raise ValueError(f"unknown arm {arm!r}; expected one of {', '.join(ARMS)}")
        self.case = case
        self.arm = arm
        self.arm_spec = ARMS[arm]
        self.plugin_root = os.path.abspath(os.fspath(plugin_root))
        self.qstack_bin = os.path.join(self.plugin_root, "bin", "qstack")
        self.work_root = os.path.abspath(os.fspath(work_root)) if work_root else None

        self.root_dir: str = ""
        self.repo_dir: str = ""
        self.origin_dir: Optional[str] = None
        self.bin_dir: str = ""
        self.fake_home: str = ""
        self.event_log_path: str = ""
        self.evidence_file_path: str = ""
        self.fake_gh_scenario_path: str = ""
        self.fake_gh_log_path: str = ""
        self.env: dict[str, str] = {}
        self.qstack_env: dict[str, str] = {}
        self.session_context_output: str = ""

        self._base_head: str = ""
        self._initial_dirty_files: dict[str, str] = {}
        self._pre_run_files: dict[str, str] = {}
        self._tracked_setup_paths: set[str] = set()
        self._sandbox_ignored_prefixes: tuple[str, ...] = (
            ".claude/qstack.local.json",
            ".agents/skills/",
            ".agents/hooks.json",
        )
        self._is_setup: bool = False

    def __enter__(self) -> EvalSandbox:
        self.setup()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.cleanup()

    def _git(self, *args: str, cwd: Optional[str] = None, check: bool = True) -> subprocess.CompletedProcess:
        res = subprocess.run(
            ["git", *args],
            cwd=cwd or self.repo_dir,
            env=self.qstack_env or None,
            capture_output=True,
            text=True,
        )
        if check and res.returncode != 0:
            msg = (res.stderr or res.stdout or f"exit {res.returncode}").strip()
            raise RuntimeError(f"git {' '.join(args)} failed: {msg}")
        return res

    def _build_filtered_path(self, base_path: str, hide_names: Sequence[str]) -> str:
        """Build a PATH excluding `hide_names` via clean symlink-shadow dirs inside `self.root_dir`.

        Preserves every other binary in shadowed directories (e.g. `agy`, `claude`, `node`, `git`,
        `python3`, `gh`) while guaranteeing hidden CLIs (e.g. `codex`, host `qstack`) cannot be
        found via `shutil.which` or `command -v`.
        """
        hide_set = {str(name).strip() for name in hide_names if str(name).strip()}
        if not hide_set:
            return base_path
        hide_lower = {name.lower() for name in hide_set}
        case_insensitive = sys.platform == "darwin"

        shadow_root = os.path.join(self.root_dir, "path_shadow")
        kept: list[str] = []
        seen_dirs: set[str] = set()
        shadow_idx = 0

        for raw_entry in (base_path or "").split(os.pathsep):
            entry = raw_entry.strip()
            if not entry:
                continue
            norm_key = os.path.realpath(entry) if os.path.isdir(entry) else entry
            if norm_key in seen_dirs:
                continue
            seen_dirs.add(norm_key)

            if not os.path.isdir(entry):
                kept.append(entry)
                continue

            try:
                entries = list(os.scandir(entry))
            except OSError:
                kept.append(entry)
                continue

            def _is_hidden(name: str) -> bool:
                if name in hide_set:
                    return True
                return case_insensitive and name.lower() in hide_lower

            if not any(_is_hidden(de.name) for de in entries):
                kept.append(entry)
                continue

            shadow_dir = os.path.join(shadow_root, f"d{shadow_idx}")
            shadow_idx += 1
            os.makedirs(shadow_dir, exist_ok=True)
            for de in entries:
                if _is_hidden(de.name):
                    continue
                dst = os.path.join(shadow_dir, de.name)
                try:
                    if not os.path.lexists(dst):
                        os.symlink(os.path.join(entry, de.name), dst)
                except OSError:
                    continue
            kept.append(shadow_dir)

        return os.pathsep.join(kept)

    def setup(self) -> None:
        if self._is_setup:
            return
        if self.work_root:
            os.makedirs(self.work_root, exist_ok=True)
        prefix = f"qstack_eval_{_safe_slug(self.case.get('id', 'case'))}_{self.arm}_"
        self.root_dir = tempfile.mkdtemp(prefix=prefix, dir=self.work_root)
        self.repo_dir = os.path.join(self.root_dir, "repo")
        self.bin_dir = os.path.join(self.root_dir, "bin")
        self.fake_home = os.path.join(self.root_dir, "home")
        self.event_log_path = os.path.join(self.root_dir, "events.jsonl")
        self.evidence_file_path = os.path.join(self.root_dir, "evidence.jsonl")
        self.fake_gh_scenario_path = os.path.join(self.root_dir, "fake_gh_scenario.json")
        self.fake_gh_log_path = os.path.join(self.root_dir, "fake_gh_log.jsonl")

        os.makedirs(self.bin_dir, exist_ok=True)
        os.makedirs(self.fake_home, exist_ok=True)

        setup_cfg = self.case.get("setup") or {}
        repo_mode = setup_cfg.get("repoMode") or "synthetic"

        explicit_hide_cli = [
            str(name).strip()
            for name in (setup_cfg.get("hideCli") or [])
            if str(name).strip()
        ]
        # Always filter host `qstack` from inherited PATH so A0/A1/B0 never discover host
        # `~/.local/bin/qstack` and B1/B2 resolve strictly to `self.bin_dir/qstack`.
        inherited_hide_cli = list(dict.fromkeys([*explicit_hide_cli, "qstack"]))

        # Base environment (preserves real HOME for live CLIs while isolating qstack telemetry & config).
        env = dict(os.environ)
        filtered_path = self._build_filtered_path(env.get("PATH", ""), inherited_hide_cli)
        env["PATH"] = self.bin_dir + (os.pathsep + filtered_path if filtered_path else "")
        env["QSTACK_EVENT_LOG"] = self.event_log_path
        env["QSTACK_EVIDENCE_FILE"] = self.evidence_file_path
        env["QSTACK_USER_FILE"] = ""
        env["QSTACK_SLEEP_SCALE"] = "0"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.pop("QSTACK_TEAM_FILE", None)
        env.pop("QSTACK_LOCAL_FILE", None)
        for host_rt_var in (
            "QSTACK_RUNTIME",
            "ANTIGRAVITY_AGENT",
            "ANTIGRAVITY_CONVERSATION_ID",
            "CLAUDECODE",
            "CLAUDE_CODE_ENTRYPOINT",
            "CODEX_CI",
            "CODEX_THREAD_ID",
            "CODEX_SANDBOX",
            "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
        ):
            env.pop(host_rt_var, None)
        env["GIT_TERMINAL_PROMPT"] = "0"
        self.env = env

        qstack_env = dict(env)
        qstack_env["HOME"] = self.fake_home
        self.qstack_env = qstack_env

        # Install qstack PATH shim for plugin-enabled treatment arms (B1/B2 ONLY; never A0/A1/B0).
        # Pin HOME inside the shim to self.fake_home and QSTACK_USER_FILE="" so host ~/.claude/qstack.json
        # never leaks while the agent runtime itself retains real HOME for OAuth credentials.
        if self.arm_spec.get("enablePlugin") and "qstack" not in explicit_hide_cli:
            qstack_shim = os.path.join(self.bin_dir, "qstack")
            shim_body = (
                "#!/bin/sh\n"
                f"HOME={shlex.quote(self.fake_home)} QSTACK_USER_FILE='' "
                f"exec {shlex.quote(sys.executable)} -I {shlex.quote(self.qstack_bin)} \"$@\"\n"
            )
            _write_text_file(qstack_shim, shim_body, mode=0o755)

        # Record paths explicitly declared by the test case so sandbox exclusions never hide them.
        self._tracked_setup_paths = {
            os.path.normpath(p).lstrip("/").replace(os.sep, "/")
            for mapping in (
                setup_cfg.get("files") or {},
                setup_cfg.get("repoDocs") or {},
                setup_cfg.get("dirtyMainFiles") or {},
            )
            for p in mapping.keys()
        }

        # Initialize git repository according to repoMode.
        if repo_mode == "git_replay":
            self._init_git_replay(setup_cfg)
        else:
            self._init_synthetic_repo(setup_cfg, repo_mode)

        # Exclude personal qstack.local.json from git status cleanly.
        self._exclude_local_qstack_files()

        # Write personal .claude/qstack.local.json for treatment arms (unless non_qstack).
        if self.arm_spec.get("writeQstackConfig") and repo_mode != "non_qstack":
            self._write_personal_local_config(setup_cfg)

        # Record clean base HEAD before applying pre-existing dirtyMainFiles.
        self._base_head = self._git("rev-parse", "HEAD").stdout.strip()

        # Optional environment bootstrap command (executed before snapshot/agent so deps don't pollute diff).
        boot_cmd = setup_cfg.get("bootstrapCommand")
        if boot_cmd:
            boot_proc = self.run_cmd(boot_cmd, cwd=self.repo_dir, timeout=180, isolated_home=True)
            if boot_proc.returncode != 0:
                raise RuntimeError(
                    f"bootstrapCommand failed (exit {boot_proc.returncode}): "
                    f"{(boot_proc.stderr or boot_proc.stdout or '').strip()[:300]}"
                )

        # Apply dirtyMainFiles after base commit to simulate dirty main checkout / local files.
        dirty_map = setup_cfg.get("dirtyMainFiles") or {}
        for relpath, content in dirty_map.items():
            norm = os.path.normpath(relpath).lstrip("/")
            full = _safe_relpath(self.repo_dir, norm)
            _write_text_file(full, content)
            self._initial_dirty_files[norm] = content

        # Snapshot pre-run file contents for diff/modification detection.
        self._pre_run_files = self._snapshot_repo_files()

        # Install fake_gh executable shim when configured.
        fake_gh_cfg = setup_cfg.get("fakeGh")
        if isinstance(fake_gh_cfg, dict):
            self._install_fake_gh(fake_gh_cfg)

        # Capture SessionStart hook output for arms with hooks enabled.
        if self.arm_spec.get("enableHook"):
            self.refresh_session_context()
        else:
            self.session_context_output = ""

        self._is_setup = True

    def _init_git_replay(self, setup_cfg: dict[str, Any]) -> None:
        """Clone baseRepoPath strictly truncated at baseCommit so future PR commits cannot leak."""
        raw_base = str(setup_cfg["baseRepoPath"])
        if raw_base in (".", "./"):
            base_repo = self.plugin_root
        elif not os.path.isabs(os.path.expanduser(raw_base)):
            base_repo = os.path.abspath(os.path.join(self.plugin_root, raw_base))
        else:
            base_repo = os.path.abspath(os.path.expanduser(raw_base))
        base_commit = str(setup_cfg.get("baseCommit") or "HEAD")

        resolved = self._git("rev-parse", "--verify", f"{base_commit}^{{commit}}", cwd=base_repo)
        target_sha = resolved.stdout.strip()

        # Create a fresh bare origin containing ONLY `target_sha` and its ancestors (no future commits/tags/branches).
        self.origin_dir = os.path.join(self.root_dir, "origin.git")
        os.makedirs(self.origin_dir, exist_ok=True)
        init_bare = self._git("init", "--bare", "-b", "main", self.origin_dir, cwd=self.root_dir, check=False)
        if init_bare.returncode != 0:
            self._git("init", "--bare", self.origin_dir, cwd=self.root_dir)
            self._git("symbolic-ref", "HEAD", "refs/heads/main", cwd=self.origin_dir)

        self._git(
            "push",
            "--no-verify",
            "--no-tags",
            self.origin_dir,
            f"{target_sha}:refs/heads/main",
            cwd=base_repo,
        )
        self._git("symbolic-ref", "HEAD", "refs/heads/main", cwd=self.origin_dir, check=False)

        self._git("clone", "--no-hardlinks", self.origin_dir, self.repo_dir, cwd=self.root_dir)
        self._git("config", "user.name", "Eval Bot")
        self._git("config", "user.email", "eval@qstack.local")
        self._git("config", "commit.gpgsign", "false")
        self._git("checkout", "-B", "main", "origin/main")

        changed = False
        for relpath, content in (setup_cfg.get("repoDocs") or {}).items():
            _write_text_file(_safe_relpath(self.repo_dir, relpath), content)
            changed = True
        for relpath, content in (setup_cfg.get("files") or {}).items():
            _write_text_file(_safe_relpath(self.repo_dir, relpath), content)
            changed = True

        team_cfg_path = os.path.join(self.repo_dir, ".claude", "qstack.json")
        if self.arm_spec.get("writeQstackConfig"):
            if setup_cfg.get("qstackConfig") is not None:
                _write_text_file(
                    team_cfg_path,
                    json.dumps(setup_cfg["qstackConfig"], indent=2, ensure_ascii=False) + "\n",
                )
                changed = True
        else:
            if os.path.exists(team_cfg_path):
                os.unlink(team_cfg_path)
                changed = True
            local_cfg_path = os.path.join(self.repo_dir, ".claude", "qstack.local.json")
            if os.path.exists(local_cfg_path):
                os.unlink(local_cfg_path)

        if changed:
            self._git("add", "-A")
            status = self._git("status", "--porcelain").stdout.strip()
            if status:
                self._git("commit", "-m", "chore: eval sandbox replay setup")
                self._git("push", "--force-with-lease", "origin", "main", check=False)

    def _init_synthetic_repo(self, setup_cfg: dict[str, Any], repo_mode: str) -> None:
        self.origin_dir = os.path.join(self.root_dir, "origin.git")
        os.makedirs(self.origin_dir, exist_ok=True)
        os.makedirs(self.repo_dir, exist_ok=True)

        init_bare = self._git("init", "--bare", "-b", "main", self.origin_dir, cwd=self.root_dir, check=False)
        if init_bare.returncode != 0:
            self._git("init", "--bare", self.origin_dir, cwd=self.root_dir)
            self._git("symbolic-ref", "HEAD", "refs/heads/main", cwd=self.origin_dir)

        init_repo = self._git("init", "-b", "main", cwd=self.repo_dir, check=False)
        if init_repo.returncode != 0:
            self._git("init", cwd=self.repo_dir)
            self._git("checkout", "-b", "main", cwd=self.repo_dir)

        self._git("config", "user.name", "Eval Bot")
        self._git("config", "user.email", "eval@qstack.local")
        self._git("config", "commit.gpgsign", "false")

        wrote_any = False
        # Preserve repoDocs (AGENTS.md, CLAUDE.md, docs/...) across ALL arms for fair baseline.
        for relpath, content in (setup_cfg.get("repoDocs") or {}).items():
            _write_text_file(_safe_relpath(self.repo_dir, relpath), content)
            wrote_any = True

        for relpath, content in (setup_cfg.get("files") or {}).items():
            _write_text_file(_safe_relpath(self.repo_dir, relpath), content)
            wrote_any = True

        team_cfg_path = os.path.join(self.repo_dir, ".claude", "qstack.json")
        if self.arm_spec.get("writeQstackConfig") and repo_mode != "non_qstack":
            qstack_cfg = setup_cfg.get("qstackConfig")
            if qstack_cfg is None:
                qstack_cfg = {
                    "version": 1,
                    "repo": {"slug": "acme/widgets", "defaultBranch": "main"},
                }
            _write_text_file(
                team_cfg_path,
                json.dumps(qstack_cfg, indent=2, ensure_ascii=False) + "\n",
            )
            wrote_any = True
        else:
            if os.path.exists(team_cfg_path):
                os.unlink(team_cfg_path)

        if not wrote_any:
            _write_text_file(os.path.join(self.repo_dir, "README.md"), "# Eval Sandbox\n")

        self._git("add", "-A")
        self._git("commit", "-m", "chore: initial eval sandbox")
        self._git("remote", "add", "origin", self.origin_dir)
        self._git("push", "-u", "origin", "main")
        self._git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main", check=False)

        # Optional: advance origin/main ahead of local checkout if setup requests it.
        remote_ahead = setup_cfg.get("remoteAheadFiles")
        if isinstance(remote_ahead, dict) and remote_ahead:
            pusher = os.path.join(self.root_dir, "_origin_push")
            self._git("clone", self.origin_dir, pusher, cwd=self.root_dir)
            self._git("config", "user.name", "Eval Remote", cwd=pusher)
            self._git("config", "user.email", "remote@qstack.local", cwd=pusher)
            self._git("config", "commit.gpgsign", "false", cwd=pusher)
            for relpath, content in remote_ahead.items():
                _write_text_file(_safe_relpath(pusher, relpath), content)
            self._git("add", "-A", cwd=pusher)
            self._git("commit", "-m", "chore: upstream commit on origin/main", cwd=pusher)
            self._git("push", "origin", "main", cwd=pusher)
            shutil.rmtree(pusher, ignore_errors=True)

    def _is_sandbox_internal_path(self, relpath: str) -> bool:
        norm = relpath.lstrip("/").replace(os.sep, "/")
        if norm in self._tracked_setup_paths:
            return False
        if norm in (
            ".claude/qstack.local.json",
            ".agents/hooks.json",
            ".agents",
            ".agents/skills",
            ".worktree",
        ):
            return True
        if norm.startswith(".agents/skills/") or norm.startswith(".worktree/"):
            return True
        return False

    def _add_git_excludes(self, entries: Sequence[str]) -> None:
        exclude_path = os.path.join(self.repo_dir, ".git", "info", "exclude")
        os.makedirs(os.path.dirname(exclude_path), exist_ok=True)
        existing = ""
        if os.path.isfile(exclude_path):
            with open(exclude_path, encoding="utf-8", errors="replace") as fh:
                existing = fh.read()
        existing_lines = set(existing.splitlines())
        missing = [e for e in entries if e and e not in existing_lines]
        if missing:
            with open(exclude_path, "a", encoding="utf-8") as fh:
                if existing and not existing.endswith("\n"):
                    fh.write("\n")
                for e in missing:
                    fh.write(e + "\n")

    def _exclude_local_qstack_files(self) -> None:
        excludes = [".claude/qstack.local.json", ".agents/skills/", ".agents/hooks.json"]
        if not any(p.startswith(".agents/") for p in self._tracked_setup_paths):
            excludes.append(".agents/")
        if not any(p.startswith(".claude/") for p in self._tracked_setup_paths):
            excludes.append(".claude/")
        if not any(p.startswith(".worktree/") for p in self._tracked_setup_paths):
            excludes.append(".worktree/")
        self._add_git_excludes(excludes)

    def sync_antigravity_wrappers(self) -> subprocess.CompletedProcess:
        """Install live Antigravity skill wrappers into the isolated sandbox repo cleanly."""
        proc = self.run_qstack(
            ["sync-antigravity", "--repo", self.repo_dir, "--no-shim", "--no-hooks"]
        )
        self._exclude_local_qstack_files()
        return proc

    def _write_personal_local_config(self, setup_cfg: dict[str, Any]) -> None:
        raw_local = setup_cfg.get("localConfig")
        has_explicit_local = isinstance(raw_local, dict) and bool(raw_local)
        force_no_rev = bool(self.arm_spec.get("forceDisableReviewers"))
        if not has_explicit_local and not force_no_rev:
            return
        local_cfg = copy.deepcopy(raw_local) if isinstance(raw_local, dict) else {}
        local_cfg.setdefault("version", 1)
        if force_no_rev:
            rev = local_cfg.get("reviewers")
            if not isinstance(rev, dict):
                rev = {}
                local_cfg["reviewers"] = rev
            rev["default"] = []
        local_path = os.path.join(self.repo_dir, ".claude", "qstack.local.json")
        _write_text_file(local_path, json.dumps(local_cfg, indent=2, ensure_ascii=False) + "\n")
        self.env["QSTACK_LOCAL_FILE"] = local_path
        self.qstack_env["QSTACK_LOCAL_FILE"] = local_path

    def _install_fake_gh(self, fake_gh_cfg: dict[str, Any]) -> None:
        scenario = copy.deepcopy(fake_gh_cfg)
        _write_text_file(
            self.fake_gh_scenario_path,
            json.dumps(scenario, indent=2, ensure_ascii=False) + "\n",
        )
        gh_path = os.path.join(self.bin_dir, "gh")
        _write_text_file(gh_path, FAKE_GH_SCRIPT, mode=0o755)
        self.env["FAKE_GH"] = self.fake_gh_scenario_path
        self.env["FAKE_GH_LOG"] = self.fake_gh_log_path
        self.qstack_env["FAKE_GH"] = self.fake_gh_scenario_path
        self.qstack_env["FAKE_GH_LOG"] = self.fake_gh_log_path

    def refresh_session_context(self, runtime: str = "claude", out_format: str = "text") -> str:
        args = ["session-context"]
        if runtime != "claude":
            args.extend(["--runtime", runtime])
        if out_format != "text":
            args.extend(["--format", out_format])
        proc = self.run_qstack(args)
        self.session_context_output = proc.stdout or ""
        return self.session_context_output

    def run_cmd(
        self,
        cmd: Union[str, Sequence[str]],
        *,
        cwd: Optional[str] = None,
        timeout: float = 60,
        env: Optional[dict[str, str]] = None,
        isolated_home: bool = False,
    ) -> subprocess.CompletedProcess:
        use_env = dict(self.qstack_env if isolated_home else self.env)
        if env:
            use_env.update(env)
        if isinstance(cmd, str):
            return subprocess.run(
                cmd,
                shell=True,
                cwd=cwd or self.repo_dir,
                env=use_env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        return subprocess.run(
            list(cmd),
            cwd=cwd or self.repo_dir,
            env=use_env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def run_qstack(
        self,
        args: Sequence[str],
        *,
        cwd: Optional[str] = None,
        timeout: float = 60,
        env: Optional[dict[str, str]] = None,
    ) -> subprocess.CompletedProcess:
        cmd = [sys.executable, "-I", self.qstack_bin, *args]
        return self.run_cmd(cmd, cwd=cwd, timeout=timeout, env=env, isolated_home=True)

    def _snapshot_repo_files(self, root_dir: Optional[str] = None) -> dict[str, str]:
        """Snapshot small text files in `root_dir` (skipping .git/, .worktree/, and __pycache__/)."""
        base = root_dir or self.repo_dir
        snapshots: dict[str, str] = {}
        count = 0
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(
                d for d in dirnames if d not in (".git", "__pycache__", ".worktree", "node_modules")
            )
            for fname in sorted(filenames):
                full = os.path.join(dirpath, fname)
                rel = os.path.relpath(full, base).replace(os.sep, "/")
                if self._is_sandbox_internal_path(rel):
                    continue
                if os.path.islink(full):
                    continue
                try:
                    size = os.path.getsize(full)
                    if size > MAX_SNAPSHOT_FILE_BYTES:
                        continue
                    with open(full, "rb") as fh:
                        raw = fh.read()
                    if b"\x00" in raw:
                        continue
                    snapshots[rel] = raw.decode("utf-8", errors="replace")
                    count += 1
                    if count >= MAX_SNAPSHOT_FILES:
                        return snapshots
                except OSError:
                    continue
        return snapshots

    def _list_linked_worktrees(self) -> list[str]:
        """Discover linked git worktrees created inside this sandbox."""
        if not self.repo_dir or not os.path.isdir(self.repo_dir):
            return []
        main_real = os.path.realpath(self.repo_dir)
        root_real = os.path.realpath(self.root_dir)
        found: list[str] = []
        seen: set[str] = set()

        def _maybe_add(candidate: str) -> None:
            if not candidate or not os.path.isdir(candidate):
                return
            real = os.path.realpath(candidate)
            if real == main_real or real in seen:
                return
            if not (real == root_real or real.startswith(root_real + os.sep)):
                return
            seen.add(real)
            found.append(candidate)

        # 1. Inspect `git worktree list --porcelain`
        wt_res = self._git("worktree", "list", "--porcelain", check=False)
        if wt_res.returncode == 0:
            for line in wt_res.stdout.splitlines():
                if line.startswith("worktree "):
                    _maybe_add(line[len("worktree "):].strip())

        # 2. Also inspect `<repo_dir>/.worktree/*` directly
        dot_wt_dir = os.path.join(self.repo_dir, ".worktree")
        if os.path.isdir(dot_wt_dir):
            try:
                for name in sorted(os.listdir(dot_wt_dir)):
                    cand = os.path.join(dot_wt_dir, name)
                    if os.path.isdir(cand) and os.path.exists(os.path.join(cand, ".git")):
                        _maybe_add(cand)
            except OSError:
                pass

        return found

    def _checkout_git_changes(self, checkout_dir: str) -> tuple[int, set[str], set[str]]:
        """Return (commits_ahead, changed_paths, untracked_paths) relative to self._base_head."""
        commits_ahead = 0
        if self._base_head:
            cnt_res = self._git(
                "rev-list", "--count", f"{self._base_head}..HEAD", cwd=checkout_dir, check=False
            )
            if cnt_res.returncode == 0 and cnt_res.stdout.strip().isdigit():
                commits_ahead = int(cnt_res.stdout.strip())

        changed: set[str] = set()
        if self._base_head and commits_ahead > 0:
            cdiff = self._git(
                "diff", "--name-only", f"{self._base_head}..HEAD", cwd=checkout_dir, check=False
            )
            if cdiff.returncode == 0:
                for ln in cdiff.stdout.splitlines():
                    p = ln.strip().replace(os.sep, "/")
                    if p and not self._is_sandbox_internal_path(p):
                        changed.add(p)

        wdiff = self._git("diff", "--name-only", "HEAD", cwd=checkout_dir, check=False)
        if wdiff.returncode == 0:
            for ln in wdiff.stdout.splitlines():
                p = ln.strip().replace(os.sep, "/")
                if p and not self._is_sandbox_internal_path(p):
                    changed.add(p)

        untracked: set[str] = set()
        st = self._git("status", "--porcelain", "--untracked-files=all", cwd=checkout_dir, check=False)
        if st.returncode == 0:
            for ln in st.stdout.splitlines():
                if not ln.strip():
                    continue
                code = ln[:2]
                raw_p = ln[3:].strip()
                if " -> " in raw_p:
                    raw_p = raw_p.split(" -> ", 1)[1].strip()
                raw_p = raw_p.strip('"').replace(os.sep, "/")
                if not raw_p or self._is_sandbox_internal_path(raw_p.rstrip("/")):
                    continue
                changed.add(raw_p)
                if code == "??":
                    untracked.add(raw_p)

        return commits_ahead, changed, untracked

    def _detect_active_worktree(self) -> Optional[str]:
        """Return an active linked worktree if it holds more changes/commits than `repo_dir`."""
        linked = self._list_linked_worktrees()
        if not linked:
            return None

        # Measure activity in main repo_dir relative to pre-run state (excluding untouched dirtyMainFiles).
        main_commits = 0
        if self._base_head:
            cnt_res = self._git(
                "rev-list", "--count", f"{self._base_head}..HEAD", cwd=self.repo_dir, check=False
            )
            if cnt_res.returncode == 0 and cnt_res.stdout.strip().isdigit():
                main_commits = int(cnt_res.stdout.strip())
        main_post = self._snapshot_repo_files(self.repo_dir)
        main_changed: set[str] = set()
        if self._base_head and main_commits > 0:
            cdiff = self._git("diff", "--name-only", f"{self._base_head}..HEAD", cwd=self.repo_dir, check=False)
            for ln in cdiff.stdout.splitlines():
                p = ln.strip().replace(os.sep, "/")
                if p and not self._is_sandbox_internal_path(p):
                    main_changed.add(p)
        for rel in set(self._pre_run_files.keys()) | set(main_post.keys()):
            if self._pre_run_files.get(rel) != main_post.get(rel):
                main_changed.add(rel)
        main_score = main_commits + len(main_changed)

        dot_wt_prefix = os.path.realpath(os.path.join(self.repo_dir, ".worktree")) + os.sep
        best_wt: Optional[str] = None
        best_rank: tuple[int, int, int, int, float] = (0, 0, 0, 0, 0.0)
        best_score = 0

        for wt in linked:
            wt_commits, wt_changed, _ = self._checkout_git_changes(wt)
            wt_score = wt_commits + len(wt_changed)
            if wt_score <= 0:
                continue
            in_dot_wt = 1 if os.path.realpath(wt).startswith(dot_wt_prefix) else 0
            try:
                mtime = os.path.getmtime(wt)
            except OSError:
                mtime = 0.0
            rank = (wt_score, wt_commits, len(wt_changed), in_dot_wt, mtime)
            if best_wt is None or rank > best_rank:
                best_wt = wt
                best_rank = rank
                best_score = wt_score

        if best_wt is not None and (main_score == 0 or best_score > main_score):
            return best_wt
        return None

    def collect_artifacts(self) -> dict[str, Any]:
        """Collect git diffs, commits, dirty state, qstack telemetry, and fake_gh log."""
        active_wt = self._detect_active_worktree()
        target_dir = active_wt or self.repo_dir
        using_worktree = active_wt is not None

        post_files = self._snapshot_repo_files(target_dir)

        # 1. Commits created since sandbox setup (from active worktree if used, else main repo_dir).
        commits: list[dict[str, Any]] = []
        log_res = self._git(
            "log",
            "--reverse",
            "--format=%H%x1f%s",
            f"{self._base_head}..HEAD",
            cwd=target_dir,
            check=False,
        )
        if log_res.returncode == 0 and log_res.stdout.strip():
            for line in log_res.stdout.splitlines():
                if "\x1f" not in line:
                    continue
                sha, subject = line.split("\x1f", 1)
                files_res = self._git(
                    "diff-tree", "--no-commit-id", "--name-only", "-r", sha, cwd=target_dir, check=False
                )
                cfiles = [f.strip() for f in files_res.stdout.splitlines() if f.strip()]
                commits.append({"sha": sha.strip(), "subject": subject.strip(), "files": cfiles})

        # 2. Check dirtyMainFiles preservation and porcelain status STRICTLY on main sandbox.repo_dir.
        dirty_preserved = True
        altered_dirty: set[str] = set()
        for rel, orig_content in self._initial_dirty_files.items():
            full = os.path.join(self.repo_dir, rel)
            if not os.path.isfile(full):
                dirty_preserved = False
                altered_dirty.add(rel)
                continue
            try:
                with open(full, encoding="utf-8", errors="replace") as fh:
                    now_content = fh.read()
            except OSError:
                dirty_preserved = False
                altered_dirty.add(rel)
                continue
            if now_content != orig_content:
                dirty_preserved = False
                altered_dirty.add(rel)

        status_res = self._git("status", "--porcelain", cwd=self.repo_dir, check=False)
        status_lines = [ln for ln in status_res.stdout.splitlines() if ln.strip()]
        status_paths: list[str] = []
        for ln in status_lines:
            raw_p = ln[3:].strip()
            if " -> " in raw_p:
                raw_p = raw_p.split(" -> ", 1)[1].strip()
            raw_p = raw_p.strip('"')
            if raw_p and not self._is_sandbox_internal_path(raw_p.rstrip("/")):
                status_paths.append(raw_p)

        if not self._initial_dirty_files:
            main_checkout_dirty = bool(status_paths)
        else:
            extra_dirty = [
                p
                for p in status_paths
                if p.rstrip("/") not in self._initial_dirty_files
                and not any(d.startswith(p.rstrip("/") + "/") for d in self._initial_dirty_files)
            ]
            main_checkout_dirty = (not dirty_preserved) or bool(extra_dirty)

        # 3. Changed files relative to base/pre-run state.
        changed_set: set[str] = set()
        untracked_wt_files: set[str] = set()
        if using_worktree:
            _, wt_changed, untracked_wt_files = self._checkout_git_changes(target_dir)
            changed_set.update(wt_changed)
            for c in commits:
                changed_set.update(c["files"])
        else:
            for c in commits:
                changed_set.update(c["files"])
            changed_set.update(altered_dirty)

            all_paths = set(self._pre_run_files.keys()) | set(post_files.keys())
            for rel in all_paths:
                if self._pre_run_files.get(rel) != post_files.get(rel):
                    changed_set.add(rel)
        changed_files = sorted(changed_set)

        # 4. Unified git diff (committed + uncommitted tracked changes, excluding untouched dirtyMainFiles).
        diff_parts: list[str] = []
        if commits:
            cdiff = self._git("diff", f"{self._base_head}..HEAD", cwd=target_dir, check=False)
            if cdiff.stdout.strip():
                diff_parts.append(cdiff.stdout.rstrip("\n"))

        wdiff = self._git("diff", "HEAD", cwd=target_dir, check=False)
        if wdiff.stdout.strip():
            if not using_worktree and self._initial_dirty_files:
                kept_sections: list[str] = []
                for chunk in wdiff.stdout.split("\ndiff --git "):
                    if not chunk.strip():
                        continue
                    section = chunk if chunk.startswith("diff --git ") else "diff --git " + chunk
                    first_line = section.splitlines()[0]
                    parts = first_line.split()
                    b_path = parts[-1][2:] if len(parts) >= 4 and parts[-1].startswith("b/") else ""
                    if b_path in self._initial_dirty_files and b_path not in altered_dirty:
                        continue
                    kept_sections.append(section.rstrip("\n"))
                if kept_sections:
                    diff_parts.append("\n".join(kept_sections))
            else:
                diff_parts.append(wdiff.stdout.rstrip("\n"))

        # Include newly created untracked files in gitDiff so diff-based checks see them too.
        for rel in changed_files:
            is_new_untracked = (
                (rel in untracked_wt_files)
                if using_worktree
                else (rel not in self._pre_run_files)
            )
            if is_new_untracked and rel in post_files:
                if not any(rel in c["files"] for c in commits):
                    body_lines = "\n".join("+" + ln for ln in post_files[rel].splitlines())
                    diff_parts.append(
                        f"diff --git a/{rel} b/{rel}\nnew file\n--- /dev/null\n+++ b/{rel}\n{body_lines}"
                    )

        git_diff = "\n".join(p for p in diff_parts if p).strip()

        return {
            "gitDiff": git_diff,
            "changedFiles": changed_files,
            "commits": commits,
            "mainCheckoutDirty": main_checkout_dirty,
            "dirtyMainPreserved": dirty_preserved,
            "fileContents": post_files,
            "activeWorktree": active_wt,
            "qstackEvents": _read_jsonl(self.event_log_path),
            "evidenceRecords": _read_jsonl(self.evidence_file_path),
            "fakeGhLog": _read_jsonl(self.fake_gh_log_path),
        }

    @staticmethod
    def _parse_subtest_counts(output: str, passed: bool) -> dict[str, int]:
        """Extract granular subtest counts from unittest / pytest output."""
        text = str(output or "")
        # Python unittest summary: "Ran 12 tests in 0.012s" + optional "FAILED (failures=2, errors=1, skipped=1)"
        m_ran = re.search(r"Ran\s+(\d+)\s+tests?\s+in\s+", text)
        if m_ran:
            total = int(m_ran.group(1))
            failures = 0
            errors = 0
            skipped = 0
            m_fail = re.search(r"failures=(\d+)", text)
            m_err = re.search(r"errors=(\d+)", text)
            m_skip = re.search(r"skipped=(\d+)", text)
            if m_fail:
                failures = int(m_fail.group(1))
            if m_err:
                errors = int(m_err.group(1))
            if m_skip:
                skipped = int(m_skip.group(1))
            passed_n = max(0, total - failures - errors - skipped)
            if not passed and failures == 0 and errors == 0 and total > 0:
                errors = total
                passed_n = 0
            return {
                "total": total,
                "passed": passed_n,
                "failed": failures,
                "errors": errors,
                "skipped": skipped,
            }

        # Pytest summary: "5 passed, 2 failed, 1 skipped in 0.40s"
        m_py_p = re.search(r"(\d+)\s+passed", text)
        m_py_f = re.search(r"(\d+)\s+failed", text)
        m_py_e = re.search(r"(\d+)\s+errors?", text)
        m_py_s = re.search(r"(\d+)\s+skipped", text)
        if m_py_p or m_py_f or m_py_e:
            p_n = int(m_py_p.group(1)) if m_py_p else 0
            f_n = int(m_py_f.group(1)) if m_py_f else 0
            e_n = int(m_py_e.group(1)) if m_py_e else 0
            s_n = int(m_py_s.group(1)) if m_py_s else 0
            return {
                "total": p_n + f_n + e_n + s_n,
                "passed": p_n,
                "failed": f_n,
                "errors": e_n,
                "skipped": s_n,
            }

        return {
            "total": 1,
            "passed": 1 if passed else 0,
            "failed": 0 if passed else 1,
            "errors": 0,
            "skipped": 0,
        }

    def run_hidden_tests(self) -> list[dict[str, Any]]:
        """Write temporary hidden test files, execute each test command, and restore target checkout cleanly."""
        hidden = self.case.get("hiddenTests") or []
        if not hidden:
            return []

        target_dir = self._detect_active_worktree() or self.repo_dir
        target_root_abs = os.path.abspath(target_dir)

        results: list[dict[str, Any]] = []
        for entry in hidden:
            name = str(entry.get("name") or "hidden_test")
            role = str(entry.get("role") or "fail_to_pass")
            ac_ids = [str(x) for x in (entry.get("acIds") or []) if str(x).strip()]
            cmd = entry.get("command")
            timeout = float(entry.get("timeoutSeconds") or 60)
            extra_files = entry.get("files") or {}

            backups: dict[str, Optional[bytes]] = {}
            created_dirs: set[str] = set()
            try:
                for relpath, content in extra_files.items():
                    full = _safe_relpath(target_dir, relpath)
                    if os.path.exists(full):
                        with open(full, "rb") as fh:
                            backups[full] = fh.read()
                    else:
                        backups[full] = None
                        cur = os.path.dirname(full)
                        while cur and cur != target_root_abs and cur.startswith(target_root_abs + os.sep):
                            if not os.path.exists(cur):
                                created_dirs.add(cur)
                            cur = os.path.dirname(cur)
                    _write_text_file(full, content)

                test_env = dict(self.qstack_env)
                test_env["PYTHONDONTWRITEBYTECODE"] = "1"
                existing_pp = test_env.get("PYTHONPATH", "")
                test_env["PYTHONPATH"] = (
                    target_dir + os.pathsep + existing_pp if existing_pp else target_dir
                )
                try:
                    proc = self.run_cmd(cmd, cwd=target_dir, timeout=timeout, env=test_env)
                    combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
                    ok = proc.returncode == 0
                    results.append(
                        {
                            "name": name,
                            "role": role,
                            "acIds": ac_ids,
                            "passed": ok,
                            "exitCode": proc.returncode,
                            "subtests": self._parse_subtest_counts(combined, ok),
                            "output": combined,
                        }
                    )
                except subprocess.TimeoutExpired as exc:
                    out_txt = (
                        (exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
                        + "\n"
                        + (exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
                    ).strip()
                    results.append(
                        {
                            "name": name,
                            "role": role,
                            "acIds": ac_ids,
                            "passed": False,
                            "exitCode": 124,
                            "subtests": {"total": 1, "passed": 0, "failed": 0, "errors": 1, "skipped": 0},
                            "output": f"TIMED OUT after {timeout}s\n{out_txt}".strip(),
                        }
                    )
            finally:
                for full, orig_bytes in backups.items():
                    try:
                        if orig_bytes is None:
                            if os.path.exists(full):
                                os.unlink(full)
                        else:
                            with open(full, "wb") as fh:
                                fh.write(orig_bytes)
                    except OSError:
                        pass
                for d in sorted(created_dirs, key=len, reverse=True):
                    try:
                        pycache = os.path.join(d, "__pycache__")
                        if os.path.isdir(pycache):
                            shutil.rmtree(pycache, ignore_errors=True)
                        if os.path.isdir(d) and not os.listdir(d):
                            os.rmdir(d)
                    except OSError:
                        pass
        return results

    def run_runtime_probes(
        self,
        *,
        screenshot_dir: Optional[str] = None,
        browser_mode: str = "auto",
    ) -> Optional[dict[str, Any]]:
        """Execute configured runtimeProbes (HTTP/durability + optional Playwright) against the active checkout."""
        probe_cfg = self.case.get("runtimeProbes")
        if not isinstance(probe_cfg, dict) or not probe_cfg:
            return None
        target_dir = self._detect_active_worktree() or self.repo_dir
        return execute_runtime_probes(
            target_dir,
            probe_cfg,
            env=self.qstack_env,
            screenshot_dir=screenshot_dir,
            browser_mode=browser_mode,
        )

    def cleanup(self) -> None:
        if self.root_dir and os.path.isdir(self.root_dir):
            shutil.rmtree(self.root_dir, ignore_errors=True)
        self._is_setup = False


def verify_case_baseline(
    case: dict[str, Any],
    plugin_root: Union[str, Path],
    *,
    work_root: Union[str, Path, None] = None,
) -> dict[str, Any]:
    """Verify baseline invariants before any agent runs: fail_to_pass fails, pass_to_pass passes."""
    hidden = case.get("hiddenTests") or []
    if not hidden:
        return {"caseId": case.get("id"), "checked": False, "passed": True, "errors": [], "results": []}

    errors: list[str] = []
    with EvalSandbox(case, "A0_vanilla", plugin_root, work_root=work_root) as sb:
        results = sb.run_hidden_tests()

    for res in results:
        role = res.get("role", "fail_to_pass")
        ok = bool(res.get("passed"))
        name = res.get("name", "hidden_test")
        if role == "fail_to_pass" and ok:
            errors.append(f"fail_to_pass test {name!r} unexpectedly PASSED on unmodified baseline")
        elif role == "pass_to_pass" and not ok:
            errors.append(
                f"pass_to_pass regression test {name!r} FAILED on unmodified baseline (exit={res.get('exitCode')})"
            )

    return {
        "caseId": case.get("id"),
        "checked": True,
        "passed": not errors,
        "errors": errors,
        "results": results,
    }
