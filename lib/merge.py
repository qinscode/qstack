"""Hold-path enforcement and SHA-pinned PR merge watching."""

import json
import os
import re
import sys
import tempfile
import time

from lib.common import gh_error, gh_retry, issue_number_from_branch_name, run_cmd, snooze
from lib.config import load_trusted_team_config
from lib.events import emit_event
from lib.evidence import check_evidence, merge_evidence_policy
from lib.worktree import cleanup_merged_pr_worktree


POLL_SECONDS = 60
MAX_POLLS = 180  # three hours
ANCHOR_POLLS = 5  # how long the anchor check may take to register
MERGE_ATTEMPTS = 5
# Another merge landed at the same moment: GitHub refuses this one, and the same call works seconds later.
MERGE_RACES = ("Base branch was modified", "Merge already in progress")
# One request per poll (`gh pr checks` makes four). It only decides when to look: the gate reads `gh pr checks`.
PROGRESS_QUERY = """query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    state mergeable headRefOid
    commits(last: 1) { nodes { commit { statusCheckRollup { contexts(first: 100) { nodes {
      ... on CheckRun { name status conclusion }
      ... on StatusContext { context state }
    } } } } } }
  } }
}"""


def _json_answer(out):
    try:
        json.loads(out.stdout)
        return True
    except ValueError:
        return False


def _gh_read(args):
    """(data, None), or (None, why) once gh_retry gives up."""
    out = gh_retry(args, accept=_json_answer)
    try:
        return json.loads(out.stdout), None
    except ValueError:
        return None, gh_error(out)


def _read_checks(repo_args, number):
    """`gh pr checks` rows, or (None, why). It exits non-zero on pending and failed checks, and prints
    no JSON when there are no checks yet: neither is an error, and an error is never "no checks"."""
    out = gh_retry(["pr", "checks", *repo_args, number, "--json", "name,bucket,link"],
                   accept=lambda o: _json_answer(o) or "no checks reported" in o.stderr)
    if "no checks reported" in out.stderr and not _json_answer(out):
        return [], None
    try:
        return json.loads(out.stdout), None
    except ValueError:
        return None, gh_error(out)


def _read_progress(repo_slug, number):
    """The PR's state, mergeable and head SHA, plus its check names, the pending ones, and whether any failed."""
    if repo_slug:
        owner, name = repo_slug.split("/", 1)
        repo_fields = ["-f", f"owner={owner}", "-f", f"name={name}"]
    else:
        repo_fields = ["-F", "owner={owner}", "-F", "name={repo}"]  # gh fills these in; only -F does
    out = gh_retry(["api", "graphql", "-f", f"query={PROGRESS_QUERY}", *repo_fields, "-F", f"number={number}"])
    try:
        pr = json.loads(out.stdout)["data"]["repository"]["pullRequest"]
        commits = pr["commits"]["nodes"]
        rollup = commits[0]["commit"]["statusCheckRollup"] if commits else None
        contexts = rollup["contexts"]["nodes"] if rollup else []
        return {
            "state": pr["state"],
            "mergeable": pr["mergeable"],
            "head": pr["headRefOid"],
            "names": {c.get("name") or c.get("context") for c in contexts},
            "pending": sorted(str(c.get("name") or c.get("context")) for c in contexts
                              if c.get("status", "COMPLETED") != "COMPLETED" or c.get("state") in ("PENDING", "EXPECTED")),
            "failed": any(c.get("conclusion") in ("FAILURE", "TIMED_OUT", "ACTION_REQUIRED")
                          or c.get("state") in ("FAILURE", "ERROR") for c in contexts),
        }, None
    except (ValueError, KeyError, TypeError):
        return None, gh_error(out)


def held_paths(paths, patterns):
    compiled = [re.compile(p) for p in patterns]
    return [p for p in paths if any(c.search(p) for c in compiled)]


def pr_paths(cfg, number, repo_slug=None, retry=False):
    """Changed paths of a PR, rename sources included; None when gh failed (after waiting, with `retry`)."""
    # The files API, not `gh pr diff --name-only`: that drops rename sources and fails above 300 files.
    slug = repo_slug or cfg.data["repo"]["slug"]
    args = ["api", "--paginate", f"repos/{slug}/pulls/{number}/files?per_page=100",
            "-q", ".[] | .filename, (.previous_filename // empty)"]
    out = gh_retry(args) if retry else run_cmd(["gh", *args])
    if out.returncode != 0:
        print(out.stderr.strip() or "qstack: gh api failed", file=sys.stderr)
        return None
    return [line for line in out.stdout.splitlines() if line.strip()]


HOLD_CHECK_USAGE = "usage: qstack hold-check <pr-number> | --stdin"
HOLD_CHECK_HELP = f"""{HOLD_CHECK_USAGE}

Does this PR (or the list of paths on stdin) touch a path the agent must not merge (merge.holdPaths
on the default branch)? Prints each holding path.

exit 0  no holding path
exit 1  held
exit 2  no files listed, or the files could not be read: treat it as held"""


def cmd_hold_check(cfg, args):
    """Exit 0: no holding path. Exit 1: held (each holding path printed). Exit 2: no files listed."""
    if args in (["--help"], ["-h"]):
        print(HOLD_CHECK_HELP)
        return 0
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
        print(HOLD_CHECK_USAGE, file=sys.stderr)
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


MERGE_WATCH_USAGE = (
    "usage: qstack merge-watch <pr-number> [--no-merge] [--approved] [--approved-head <sha>] [--unattended] "
    "[--cleanup-worktree|--no-cleanup-worktree]"
)
MERGE_WATCH_HELP = f"""{MERGE_WATCH_USAGE}

Wait for the PR's checks, then merge it when they are green and the configuration allows it.
With merge.onlineChecks false, a PR without any check does not wait: it needs a passing
`qstack verify --kind test -- <cmd>` of its head commit instead.
With autonomy.mergeWatch off it does neither, unless --approved or --approved-head is passed.

  --no-merge              only wait and report
  --approved              the developer told you to merge this PR; stands in for
                          autonomy.mergeOnGreen when it is off. Does not lift a held path
  --approved-head <sha>   the developer, knowing the PR is held, told you to merge it at this head
                          commit (12 to 40 hex digits). Lifts the held paths for that commit only.
                          Not with --unattended or --no-merge
  --unattended            for autopilot: also needs autonomy.unattendedMerge, and holds high-risk
                          PRs. Not with --approved
  --cleanup-worktree      remove the PR's worktree after the merge, whatever
                          autonomy.cleanupWorktreeOnMerge says
  --no-cleanup-worktree   keep it

Read the output, not only the exit code:
  exit 0  MERGED <sha>, GREEN ... - not merged: <why>, or SKIPPED - <why>
  exit 1  NOT MERGED - <why>
  exit 2  wrong arguments"""


def cmd_merge_watch(cfg, args):
    """One command to run in the background. Read its OUTPUT, not the wrapper's exit code:
    `MERGED <sha>`, `GREEN ... not merged: <why>`, `SKIPPED ...` (exit 0), or `NOT MERGED ...` (exit 1)."""
    if args in (["--help"], ["-h"]):
        print(MERGE_WATCH_HELP)
        return 0
    args = list(args)
    approved_head = None
    approved_head_ok = True
    if "--approved-head" in args:
        at = args.index("--approved-head")
        approved_head = args[at + 1].lower() if at + 1 < len(args) else ""
        del args[at:at + 2]
        # A shorter prefix could also match a later commit.
        approved_head_ok = re.fullmatch(r"[0-9a-f]{12,40}", approved_head) is not None
        if not approved_head_ok:
            print("qstack: --approved-head needs the commit SHA the developer approved (12 to 40 hex digits)", file=sys.stderr)
        for other in ("--unattended", "--no-merge"):
            if other in args:
                approved_head_ok = False
                print(f"qstack: {other} cannot be combined with --approved-head", file=sys.stderr)
    flags = {a for a in args if a.startswith("--")}
    numbers = [a for a in args if a.isdigit()]
    allowed_flags = {"--no-merge", "--approved", "--unattended", "--cleanup-worktree", "--no-cleanup-worktree"}
    if (
        not approved_head_ok
        or len(numbers) != 1
        or (flags - allowed_flags)
        or len(args) != len(flags) + 1
        or ("--cleanup-worktree" in flags and "--no-cleanup-worktree" in flags)
        or ("--unattended" in flags and "--approved" in flags)
    ):
        if "--unattended" in flags and "--approved" in flags:
            print("qstack: --unattended cannot be combined with --approved", file=sys.stderr)
        print(MERGE_WATCH_USAGE, file=sys.stderr)
        return 2
    n = numbers[0]
    # The developer's own word for this PR still goes through the whole gate below.
    if cfg.data["autonomy"].get("mergeWatch") is not True and "--approved" not in flags and not approved_head:
        print(f"SKIPPED - autonomy.mergeWatch is off: the checks of PR #{n} were not watched and it was not merged")
        print(f"Once the developer tells you to merge this PR: qstack merge-watch {n} --approved")
        return 0
    pr_int = int(n)
    unattended = "--unattended" in flags
    started = time.monotonic()
    head_branch = ""
    # For the event log: what the wait was spent on. `lastPending` are the checks that finished last.
    watched = {"polls": 0, "lastPending": [], "failedChecks": []}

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
            **watched,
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
    # A configured anchor says CI does run here, so it wins over the switch.
    no_online_checks = merge_cfg.get("onlineChecks") is False and not anchor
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

    def already_merged(oid):
        # Merged elsewhere (a held PR the developer merged): the cleanup step still has to run.
        print(f"MERGED already (PR #{n}); nothing to merge")
        cleanup_summary = clean_up_worktree(head_branch, oid)
        log_outcome("already-merged", head_oid=oid, worktree_cleanup=cleanup_summary)
        return 0

    def conflicting(oid=""):
        why = "CONFLICTING: merge the default branch into the PR branch, resolve, push, then run this again. Close/reopen or an empty commit does not dispatch the workflows."
        print(f"NOT MERGED - {why}")
        log_outcome("failed", head_oid=oid, why="CONFLICTING")
        return 1

    def head_changed(new_oid):
        print(f"NOT MERGED - PR head changed while watching checks ({head_oid} -> {new_oid}); re-run merge-watch")
        log_outcome("failed", head_oid=head_oid, why="PR head changed while watching checks")
        return 1

    def unreadable(what, err):
        why = f"could not read {what}: {err}"
        print(f"NOT MERGED - {why}")
        log_outcome("failed", head_oid=head_oid, why=why)
        return 1

    # 1. A conflicting PR dispatches no pull_request workflow, so only webhook checks would ever
    #    show and it would look green. Refuse before watching. Also pin headRefOid so a concurrent
    #    push after checks start cannot sneak an unverified commit into the merge.
    view = None
    for _ in range(10):
        view, err = _gh_read(["pr", "view", *repo_args, n, "--json", "mergeable,mergeStateStatus,state,headRefOid,headRefName"])
        if view is None:
            why = f"could not read the PR: {err}"
            print(f"NOT MERGED - {why}")
            log_outcome("failed", why=why)
            return 1
        if view.get("headRefName"):
            head_branch = (view.get("headRefName") or "").strip()
        merged_oid = (view.get("headRefOid") or "").strip()
        if view.get("state") == "MERGED" and merged_oid:
            return already_merged(merged_oid)
        if view.get("state") != "OPEN":
            why = f"the PR is {view.get('state')}"
            print(f"NOT MERGED - {why}")
            log_outcome("failed", why=why)
            return 1
        if view.get("mergeable") != "UNKNOWN":
            break
        snooze(30)
    if view.get("mergeable") == "CONFLICTING":
        return conflicting()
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

    if approved_head and not head_oid.lower().startswith(approved_head):
        why = f"the developer approved commit {approved_head[:12]}, but the PR's head is {head_oid[:12]}; the new commit needs their approval"
        print(f"NOT MERGED - {why}")
        log_outcome("failed", head_oid=head_oid, why="PR head is not the approved commit")
        return 1

    def registered(names):
        return anchor in names if anchor else bool(names)

    # 2. Wait until the checks settle: none pending on two polls in a row, since a check can register
    #    late, and the anchor check registered or given its time (webhook checks register first and pass
    #    on their own). A merged, closed, conflicting or newly pushed PR and a failed check end the wait.
    quiet = 0
    current = None
    for poll in range(MAX_POLLS):
        if poll:
            snooze(POLL_SECONDS)
        pr, err = _read_progress(repo_slug, n)
        if pr is None:
            return unreadable("the PR", err)
        if pr["state"] == "MERGED":
            return already_merged(pr["head"])
        if pr["state"] != "OPEN":
            why = f"the PR is {pr['state']}"
            print(f"NOT MERGED - {why}")
            log_outcome("failed", head_oid=head_oid, why=why)
            return 1
        if pr["head"] != head_oid:
            return head_changed(pr["head"])
        if pr["mergeable"] == "CONFLICTING":
            return conflicting(head_oid)
        watched["polls"] = poll + 1
        watched["lastPending"] = pr["pending"] or watched["lastPending"]
        quiet = 0 if pr["pending"] else quiet + 1
        settled = (no_online_checks and not pr["names"]) or (
            quiet >= 2 and (registered(pr["names"]) or poll >= ANCHOR_POLLS))
        if not (settled or pr["failed"]):
            continue
        current, err = _read_checks(repo_args, n)
        if current is None:
            return unreadable("the checks", err)
        buckets = {c.get("bucket") for c in current}
        if "fail" in buckets or (settled and "pending" not in buckets):
            break
    else:
        current, err = _read_checks(repo_args, n)
        if current is None:
            return unreadable("the checks", err)

    # 3. The gate: anchor present (or, with no anchor configured, at least one check, unless the project
    #    runs none: step 5 then asks for a verified test run) and every check pass or skipping.
    counts = {}
    for c in current:
        counts[c.get("bucket")] = counts.get(c.get("bucket"), 0) + 1
    tally = ", ".join(f"{bucket}={count}" for bucket, count in sorted(counts.items())) or (
        "no online checks" if no_online_checks else "no checks")
    bad = [c for c in current if c.get("bucket") not in ("pass", "skipping")]
    watched["failedChecks"] = [c.get("name") for c in bad if c.get("bucket") != "pending"]
    if bad or not (registered({c.get("name") for c in current}) or (no_online_checks and not current)):
        why = "a check is not pass/skipping" if bad else (
            f"anchor check '{anchor}' never registered" if anchor else "no checks reported")
        print(f"NOT MERGED - {why} ({tally}):")
        for c in bad:
            print(f"{c.get('bucket')}\t{c.get('name')}\t{c.get('link')}")
        log_outcome("failed", head_oid=head_oid, why=why)
        return 1

    # 4. Re-verify head SHA did not move while watching checks (catches concurrent pushes before
    #     editing any self-approval body or attempting the merge).
    latest, err = _gh_read(["pr", "view", *repo_args, n, "--json", "headRefOid"])
    if latest is None:
        return unreadable("the PR's head commit after checks settled", err)
    latest_head = (latest.get("headRefOid") or "").strip()
    if not latest_head:
        why = "could not re-verify the PR's head commit SHA after checks settled"
        print(f"NOT MERGED - {why}")
        log_outcome("failed", head_oid=head_oid, why=why)
        return 1
    if latest_head != head_oid:
        return head_changed(latest_head)

    # 5. Green. Merge only when trusted configuration, evidence, and holds allow it.
    reasons = []
    if "--no-merge" in flags:
        reasons.append("--no-merge was passed")
    if merge_cfg.get("agentMerge") == "never":
        reasons.append("merge.agentMerge is 'never' for this project")
    elif "--approved" not in flags and not approved_head:
        if not cfg.data["autonomy"].get("mergeOnGreen"):
            reasons.append("autonomy.mergeOnGreen is off")
        if unattended and not cfg.data["autonomy"].get("unattendedMerge"):
            reasons.append("autonomy.unattendedMerge is off (unattended autopilot stops at merge-ready)")
    paths = pr_paths(cfg, n, repo_slug=repo_slug, retry=True)
    held = held_paths(paths, merge_cfg["holdPaths"]) if paths else []
    high_risk = held_paths(paths, merge_cfg.get("highRiskPaths") or []) if paths else []
    req_evidence, verified_kinds = merge_evidence_policy(merge_cfg)
    if req_evidence:
        ev_res = check_evidence(
            cfg,
            sha=head_oid,
            required=req_evidence,
            allow_patch_id=bool(merge_cfg.get("carryReviewOnPatchId", True)) and not bool(high_risk),
            verified_kinds=verified_kinds,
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
    elif held and not approved_head:  # an approved head was compared above and stays pinned until the merge call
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
        view, err = _gh_read(["pr", "view", *repo_args, n, "--json", "body"])
        if view is None:
            return unreadable("the PR body for its self-approval record", err)
        body = view.get("body") or ""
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
        if held and not approved_head and merge_cfg.get("agentMerge") != "never" and not unattended:
            print(f"Once the developer approves this commit: qstack merge-watch {n} --approved-head {head_oid}")
        log_outcome("held", head_oid=head_oid, reasons=reasons)
        return 0

    # 6. A self-approval record gets its CI line before the merge; one that cannot be completed refuses.
    if record and section is not None:
        proof = (f"every check pass or skipping ({tally}), read from `gh pr checks` before the merge." if current
                 else "no online checks run here; `qstack verify` recorded a passing test run of this commit.")
        line = f"{record['ciLinePrefix']} {proof}"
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
            edited = gh_retry(["pr", "edit", *repo_args, n, "--body-file", tmp_path])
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
    for attempt in range(MERGE_ATTEMPTS):
        if attempt:
            snooze(15)
        merged = gh_retry(
            ["pr", "merge", *repo_args, n, f"--{merge_cfg['method']}", "--delete-branch", "--match-head-commit", head_oid],
            retries=0,
        )
        after, err = _gh_read(["pr", "view", *repo_args, n, "--json", "state,mergeCommit"])
        if after is None:
            return unreadable("the PR after the merge call, so the merge may have landed (look at the PR first)", err)
        if after.get("state") == "MERGED" or not any(text in merged.stderr for text in MERGE_RACES):
            break
    if after.get("state") == "MERGED":
        merge_sha = (after.get("mergeCommit") or {}).get("oid", "")
        print(f"MERGED {merge_sha} ({tally})")
        if held:
            watched["heldApproved"] = held
            print("Held paths merged on the developer's approval: " + ", ".join(held))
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
