"""Hold-path enforcement and SHA-pinned PR merge watching."""

import os
import re
import subprocess
import sys
import tempfile
import time

from lib.common import gh_json, issue_number_from_branch_name, snooze
from lib.config import load_trusted_team_config
from lib.events import emit_event
from lib.evidence import check_evidence
from lib.worktree import cleanup_merged_pr_worktree


def held_paths(paths, patterns):
    compiled = [re.compile(p) for p in patterns]
    return [p for p in paths if any(c.search(p) for c in compiled)]


def pr_paths(cfg, number, repo_slug=None):
    """Changed paths of a PR, rename sources included; None when gh failed."""
    # The files API, not `gh pr diff --name-only`: that drops rename sources and fails above 300 files.
    slug = repo_slug or cfg.data["repo"]["slug"]
    out = subprocess.run(
        ["gh", "api", "--paginate", f"repos/{slug}/pulls/{number}/files?per_page=100",
         "-q", ".[] | .filename, (.previous_filename // empty)"],
        capture_output=True, text=True)
    if out.returncode != 0:
        print(out.stderr.strip() or "qstack: gh api failed", file=sys.stderr)
        return None
    return [line for line in out.stdout.splitlines() if line.strip()]


def cmd_hold_check(cfg, args):
    """Exit 0: no holding path. Exit 1: held (each holding path printed). Exit 2: no files listed."""
    try:
        trusted_data, _source = load_trusted_team_config(cfg, fetch=False)
    except RuntimeError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2
    if args == ["--stdin"]:
        paths = [line.strip() for line in sys.stdin if line.strip()]
    elif len(args) == 1 and args[0].isdigit():
        paths = pr_paths(cfg, args[0], repo_slug=trusted_data["repo"].get("slug"))
        if paths is None:
            return 2
    else:
        print("usage: qstack hold-check <pr-number> | --stdin", file=sys.stderr)
        return 2
    if not paths:
        print("(no files listed)")
        return 2
    held = held_paths(paths, trusted_data["merge"]["holdPaths"])
    for path in held:
        print(path)
    return 1 if held else 0


def extract_markdown_section(body, heading):
    """Return the body text under `heading` outside HTML comments, or None if absent."""
    visible = re.sub(r"(?s)<!--.*?-->", "", body or "")
    match = re.search(r"(?m)^" + re.escape(heading) + r"[ \t]*$", visible)
    if not match:
        return None
    stripped = heading.lstrip("#")
    level = len(heading) - len(stripped)
    if level <= 0:
        level = 2
    rest = visible[match.end():]
    end_match = re.search(rf"(?m)^#{{1,{level}}}\s+", rest)
    return rest[:end_match.start()] if end_match else rest


def _html_comment_spans(text):
    return [m.span() for m in re.finditer(r"(?s)<!--.*?-->", text or "")]


def _pos_in_spans(pos, spans):
    return any(start <= pos < end for start, end in spans)


def replace_ci_line_in_section(body, heading, ci_prefix, replacement_line):
    """Replace the first non-commented `ci_prefix` line strictly inside the visible `heading` section."""
    text = body or ""
    comments = _html_comment_spans(text)
    head_pat = re.compile(r"(?m)^" + re.escape(heading) + r"[ \t]*$")
    head_match = next((m for m in head_pat.finditer(text) if not _pos_in_spans(m.start(), comments)), None)
    if head_match is None:
        return text, 0

    stripped = heading.lstrip("#")
    level = len(heading) - len(stripped)
    if level <= 0:
        level = 2

    sec_start = head_match.end()
    next_head_pat = re.compile(rf"(?m)^#{{1,{level}}}\s+")
    end_match = next((m for m in next_head_pat.finditer(text, sec_start) if not _pos_in_spans(m.start(), comments)), None)
    sec_end = end_match.start() if end_match else len(text)

    ci_pat = re.compile(r"(?m)^" + re.escape(ci_prefix) + r".*$")
    ci_match = next((m for m in ci_pat.finditer(text, sec_start, sec_end) if not _pos_in_spans(m.start(), comments)), None)
    if ci_match is None:
        return text, 0

    new_body = text[:ci_match.start()] + replacement_line + text[ci_match.end():]
    return new_body, 1


def statement_is_populated(section_text, prefix):
    """True when `prefix` appears in section_text with a non-empty, non-placeholder value."""
    match = re.search(r"(?m)^" + re.escape(prefix) + r"(.*)$", section_text or "")
    if not match:
        return False
    val = match.group(1).strip().strip("`*_ ").strip()
    if not val:
        return False
    if val.lower() in {"pending", "tbd", "todo", "n/a", "none", "-", "—"}:
        return False
    if (val.startswith("<") and val.endswith(">")) or (val.startswith("[") and val.endswith("]")):
        return False
    if val.lower().startswith("that the change is approved to merge"):
        return False
    return True


def cmd_merge_watch(cfg, args):
    """One command to run in the background. Read its OUTPUT, not the wrapper's exit code:
    `MERGED <sha>`, `GREEN ... not merged: <why>` (exit 0), or `NOT MERGED ...` (exit 1)."""
    flags = {a for a in args if a.startswith("--")}
    numbers = [a for a in args if a.isdigit()]
    allowed_flags = {"--no-merge", "--approved", "--unattended", "--cleanup-worktree", "--no-cleanup-worktree"}
    if (
        len(numbers) != 1
        or (flags - allowed_flags)
        or len(args) != len(flags) + 1
        or ("--cleanup-worktree" in flags and "--no-cleanup-worktree" in flags)
        or ("--unattended" in flags and "--approved" in flags)
    ):
        if "--unattended" in flags and "--approved" in flags:
            print("qstack: --unattended cannot be combined with --approved", file=sys.stderr)
        print(
            "usage: qstack merge-watch <pr-number> [--no-merge] [--approved] [--unattended] [--cleanup-worktree|--no-cleanup-worktree]",
            file=sys.stderr,
        )
        return 2
    n = numbers[0]
    pr_int = int(n)
    unattended = "--unattended" in flags
    started = time.monotonic()
    head_branch = ""

    def log_outcome(outcome, head_oid="", reasons=None, why=None, merge_sha=None, worktree_cleanup=None):
        emit_event(cfg, "merge_watch.result", {
            "pr": pr_int,
            "outcome": outcome,
            "unattended": unattended,
            "headOid": head_oid or None,
            "branch": head_branch or None,
            "issue": issue_number_from_branch_name(head_branch),
            "durationMs": int((time.monotonic() - started) * 1000),
            "reasons": list(reasons) if reasons else [],
            "why": why,
            "mergeSha": merge_sha,
            "worktreeCleanup": worktree_cleanup,
        })

    try:
        trusted_data, _policy_source = load_trusted_team_config(cfg, fetch=True)
    except RuntimeError as err:
        why = f"could not load trusted merge policy: {err}"
        print(f"NOT MERGED - {why}")
        log_outcome("failed", why=why)
        return 1

    merge_cfg = trusted_data["merge"]
    anchor = merge_cfg.get("anchorCheck")
    repo_slug = (trusted_data.get("repo") or {}).get("slug") or (cfg.data.get("repo") or {}).get("slug")
    repo_args = ["--repo", repo_slug] if repo_slug else []

    def clean_up_worktree(branch, oid):
        want_cleanup = (
            "--cleanup-worktree" in flags
            or (bool(cfg.data["autonomy"].get("cleanupWorktreeOnMerge")) and "--no-cleanup-worktree" not in flags)
        )
        if not want_cleanup:
            return None
        cleanup = cleanup_merged_pr_worktree(cfg, branch, oid, worktree_cfg=trusted_data["worktree"])
        if cleanup["status"] == "removed":
            note = f" ({cleanup['branchNote']})" if cleanup.get("branchNote") else ""
            print(f"Worktree removed: {cleanup['path']}{note}")
        elif cleanup["status"] == "kept" and cleanup.get("path"):
            print(f"Worktree kept: {cleanup['path']} ({cleanup['reason']})")
        return cleanup.get("status")

    # 1. A conflicting PR dispatches no pull_request workflow, so only webhook checks would ever
    #    show and it would look green. Refuse before watching. Also pin headRefOid so a concurrent
    #    push after checks start cannot sneak an unverified commit into the merge.
    view = None
    for _ in range(10):
        view = gh_json(["pr", "view", *repo_args, n, "--json", "mergeable,mergeStateStatus,state,headRefOid,headRefName"])
        if view is None:
            why = "could not read the PR (gh failed; check `gh auth status`)"
            print(f"NOT MERGED - {why}")
            log_outcome("failed", why=why)
            return 1
        if view.get("headRefName"):
            head_branch = (view.get("headRefName") or "").strip()
        merged_oid = (view.get("headRefOid") or "").strip()
        if view.get("state") == "MERGED" and merged_oid:
            # Merged elsewhere (a held PR the developer merged): the cleanup step still has to run.
            print(f"MERGED already (PR #{n}); nothing to merge")
            cleanup_summary = clean_up_worktree(head_branch, merged_oid)
            log_outcome("already-merged", head_oid=merged_oid, worktree_cleanup=cleanup_summary)
            return 0
        if view.get("state") != "OPEN":
            why = f"the PR is {view.get('state')}"
            print(f"NOT MERGED - {why}")
            log_outcome("failed", why=why)
            return 1
        if view.get("mergeable") != "UNKNOWN":
            break
        snooze(30)
    if view.get("mergeable") == "CONFLICTING":
        why = "CONFLICTING: merge the default branch into the PR branch, resolve, push, then run this again. Close/reopen or an empty commit does not dispatch the workflows."
        print(f"NOT MERGED - {why}")
        log_outcome("failed", why="CONFLICTING")
        return 1
    if view.get("mergeable") == "UNKNOWN":
        why = "GitHub still reports mergeable=UNKNOWN after 5 minutes"
        print(f"NOT MERGED - {why}")
        log_outcome("failed", why=why)
        return 1
    head_oid = (view.get("headRefOid") or "").strip()
    if not head_oid:
        why = "could not determine the PR's head commit SHA"
        print(f"NOT MERGED - {why}")
        log_outcome("failed", why=why)
        return 1

    def checks():
        return gh_json(["pr", "checks", *repo_args, n, "--json", "name,bucket,link"]) or []

    def registered(current):
        return any(c.get("name") == anchor for c in current) if anchor else bool(current)

    # 2. Wait up to 5 minutes for the anchor check to register: webhook checks register first and
    #    pass on their own.
    current = checks()
    for _ in range(10):
        if registered(current):
            break
        snooze(30)
        current = checks()

    # 3. Block until the checks settle. The watch's exit code is not a gate (it exits 0 with a
    #    cancelled check); re-watch while anything is pending, since a check can register late.
    for _ in range(3):
        subprocess.run(["gh", "pr", "checks", *repo_args, n, "--watch", "--interval", "60"], capture_output=True)
        snooze(60)
        current = checks()
        if not any(c.get("bucket") == "pending" for c in current):
            break

    # 4. The gate: anchor present (or, with no anchor configured, at least one check) and every
    #    check pass or skipping.
    counts = {}
    for c in current:
        counts[c.get("bucket")] = counts.get(c.get("bucket"), 0) + 1
    tally = ", ".join(f"{bucket}={count}" for bucket, count in sorted(counts.items())) or "no checks"
    bad = [c for c in current if c.get("bucket") not in ("pass", "skipping")]
    if not registered(current) or bad:
        why = f"anchor check '{anchor}' never registered" if anchor and not registered(current) else (
            "no checks reported" if not current else "a check is not pass/skipping")
        print(f"NOT MERGED - {why} ({tally}):")
        for c in bad:
            print(f"{c.get('bucket')}\t{c.get('name')}\t{c.get('link')}")
        log_outcome("failed", head_oid=head_oid, why=why)
        return 1

    # 4b. Re-verify head SHA did not move while watching checks (catches concurrent pushes before
    #     editing any self-approval body or attempting the merge).
    latest_head = ((gh_json(["pr", "view", *repo_args, n, "--json", "headRefOid"]) or {}).get("headRefOid") or "").strip()
    if not latest_head:
        why = "could not re-verify the PR's head commit SHA after checks settled"
        print(f"NOT MERGED - {why}")
        log_outcome("failed", head_oid=head_oid, why=why)
        return 1
    if latest_head != head_oid:
        why = f"PR head changed while watching checks ({head_oid} -> {latest_head}); re-run merge-watch"
        print(f"NOT MERGED - {why}")
        log_outcome("failed", head_oid=head_oid, why="PR head changed while watching checks")
        return 1

    # 5. Green. Merge only when trusted configuration, evidence, and holds allow it.
    reasons = []
    if "--no-merge" in flags:
        reasons.append("--no-merge was passed")
    if merge_cfg.get("agentMerge") == "never":
        reasons.append("merge.agentMerge is 'never' for this project")
    elif "--approved" not in flags:
        if not cfg.data["autonomy"].get("mergeOnGreen"):
            reasons.append("autonomy.mergeOnGreen is off")
        if unattended and not cfg.data["autonomy"].get("unattendedMerge"):
            reasons.append("autonomy.unattendedMerge is off (unattended autopilot stops at merge-ready)")
    paths = pr_paths(cfg, n, repo_slug=repo_slug)
    held = held_paths(paths, merge_cfg["holdPaths"]) if paths else []
    high_risk = held_paths(paths, merge_cfg.get("highRiskPaths") or []) if paths else []
    req_evidence = merge_cfg.get("requireEvidence") or []
    if req_evidence:
        ev_res = check_evidence(
            cfg,
            sha=head_oid,
            required=req_evidence,
            allow_patch_id=bool(merge_cfg.get("carryReviewOnPatchId", True)) and not bool(high_risk),
            verified_kinds=merge_cfg.get("requireVerifiedKinds") or [],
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
            reasons.append(
                f"missing required evidence for {head_oid[:12]}: {', '.join(unmet)} "
                "(record cleanly with 'qstack verify' or 'qstack evidence record')"
            )
    if not paths:
        reasons.append("the PR's changed files could not be listed, so the hold check did not run")
    elif held:
        reasons.append("it changes paths the agent does not merge unreviewed: " + ", ".join(held))
    record = merge_cfg.get("selfApproval")
    body = None
    section = None
    if high_risk and unattended:
        reasons.append(
            f"unattended runs never merge high-risk paths ({', '.join(high_risk)})"
        )
    elif high_risk and not record:
        reasons.append(
            f"it touches high-risk paths ({', '.join(high_risk)}) and merge.selfApproval is not configured"
        )
    elif record and (high_risk or not reasons):
        body = (gh_json(["pr", "view", *repo_args, n, "--json", "body"]) or {}).get("body") or ""
        section = extract_markdown_section(body, record["heading"])
        if high_risk and section is None:
            reasons.append(
                f"it touches high-risk paths ({', '.join(high_risk)}) without a '{record['heading']}' self-approval record"
            )
        elif section is not None and record.get("statementLinePrefix"):
            if not statement_is_populated(section, record["statementLinePrefix"]):
                reasons.append(
                    f"the '{record['heading']}' record is missing a non-empty '{record['statementLinePrefix']}' author statement"
                )
    if reasons:
        print(f"GREEN ({tally}) - not merged: " + "; ".join(reasons))
        log_outcome("held", head_oid=head_oid, reasons=reasons)
        return 0

    # 6. A self-approval record gets its CI line before the merge; one that cannot be completed refuses.
    if record and section is not None:
        line = f"{record['ciLinePrefix']} every check pass or skipping ({tally}), read from `gh pr checks` before the merge."
        new_body, count = replace_ci_line_in_section(body, record["heading"], record["ciLinePrefix"], line)
        if count != 1:
            why = f"the self-approval record has no '{record['ciLinePrefix']}' line to fill in"
            print(f"NOT MERGED - {why}")
            log_outcome("failed", head_oid=head_oid, why=why)
            return 1
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as fh:
                tmp_path = fh.name
                fh.write(new_body)
            edited = subprocess.run(["gh", "pr", "edit", *repo_args, n, "--body-file", tmp_path], capture_output=True, text=True)
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)
        if edited.returncode != 0:
            why = "could not write the CI result into the self-approval record: " + edited.stderr.strip()
            print(f"NOT MERGED - {why}")
            log_outcome("failed", head_oid=head_oid, why="could not write self-approval CI line")
            return 1

    # 7. Merge. Never --auto: without required status checks on the target branch it merges at once with checks pending.
    #    Pin --match-head-commit so a concurrent push between check verification and merge is rejected atomically by GitHub.
    merged = subprocess.run(
        ["gh", "pr", "merge", *repo_args, n, f"--{merge_cfg['method']}", "--delete-branch", "--match-head-commit", head_oid],
        capture_output=True,
        text=True,
    )
    after = gh_json(["pr", "view", *repo_args, n, "--json", "state,mergeCommit"]) or {}
    if after.get("state") == "MERGED":
        merge_sha = (after.get("mergeCommit") or {}).get("oid", "")
        print(f"MERGED {merge_sha} ({tally})")
        if merged.returncode != 0:
            # --delete-branch fails when a worktree still holds the branch; the merge has landed.
            print("The merge landed; only the local branch cleanup failed. Do not re-run the merge. " + merged.stderr.strip())
        cleanup_summary = clean_up_worktree(head_branch, head_oid)
        log_outcome("merged", head_oid=head_oid, merge_sha=merge_sha, worktree_cleanup=cleanup_summary)
        return 0
    why = "`gh pr merge` failed: " + (merged.stderr.strip() or merged.stdout.strip())
    print(f"NOT MERGED - {why}")
    log_outcome("failed", head_oid=head_oid, why="`gh pr merge` failed")
    return 1
