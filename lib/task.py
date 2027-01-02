"""GitHub Issues + project board task workflow CLI (`qstack task`)."""

import argparse
import ctypes
import datetime
import errno
import json
import os
import re
import subprocess
import sys

from lib import PLUGIN_ROOT
from lib.board import (
    extract_board_status_from_nodes,
    fetch_issue_board_status,
    resolve_board,
    resolve_repo_slug,
    set_board_status,
)
from lib.common import (
    DATE_BRANCH_RE,
    TEAM_FILE,
    must_run,
    parse_comment_list,
    parse_positive_int,
    read_json,
    run_cmd,
)
from lib.config import load_trusted_team_config
from lib.events import emit_event
from lib.worktree import is_desktop_worktree, mark_own_worktree, parse_worktree_list_porcelain, update_installed_dependencies

SINGLE_SEGMENT_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

# The steps of the `flow` skill (skills/flow/SKILL.md, section 2), by letter.
FLOW_STEPS = {
    "A": "Start",
    "B": "Spec",
    "C": "Spec review",
    "D": "Split",
    "E": "Implement",
    "F": "Peer review",
    "G": "Reconcile",
    "H": "Retro",
    "I": "Ship",
    "J": "Close out",
}
# Steps a tier does not plan. Split is never planned up front: it runs only when warranted.
TIER_SKIPS = {"small": set("BCDFG"), "medium": set("CDG"), "large": set("D")}
# Autonomy switch -> what waits for the developer while it is off, the last step it matters in, tiers it applies to.
FLOW_WAITS = (
    ("selfAnswerSpecGates", "spec questions", "C", ("large",)),
    ("actOnReviewFindings", "review findings", "F", ("medium", "large")),
    ("commitWhenVerified", "commit", "I", ("small", "medium", "large")),
    ("mergeOnGreen", "merge", "J", ("small", "medium", "large")),
)
PROGRESS_RE = re.compile(
    r"^\*\*Progress:\*\* (Small|Medium|Large)(?: \((.+)\))? · flow step ([A-J]) [^·\n]+"
    r" · not planned: (none|[A-J](?:, [A-J])*)[ \t]*\r?$",
    re.M,
)


def derive_slug(title):
    cleaned = re.sub(r"^\[[^\]]*\]\s*", "", str(title or "")).lower()
    cleaned = re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")
    words = [w for w in cleaned.split("-") if w][:6]
    return "-".join(words)


def validate_slug(raw_slug):
    slug = str(raw_slug or "").strip()
    if not slug or "/" in slug or "\\" in slug or ".." in slug or not SINGLE_SEGMENT_SLUG_RE.match(slug):
        raise ValueError(
            f"invalid --slug {raw_slug!r}: must be a single path-free segment matching [A-Za-z0-9][A-Za-z0-9._-]*"
        )
    return slug


def branch_belongs_to_issue(branch_name, issue_num):
    """True when the branch's last path segment starts with '<N>-' and is not an MM-DD- date branch."""
    tail = str(branch_name or "").rsplit("/", 1)[-1]
    return tail.startswith(f"{issue_num}-") and not DATE_BRANCH_RE.match(tail)


def without_app_affixes(branch_name, num):
    """`42-web` for `claude/42-web-2eb8f2`, the name Claude Desktop gives a new session's branch; others unchanged."""
    if not str(branch_name or "").startswith("claude/"):
        return branch_name
    tail = branch_name.rsplit("/", 1)[-1]
    # At least one digit, so that a word such as "facade" stays.
    short = re.sub(r"-(?=[a-f]*[0-9])[0-9a-f]{6}$", "", tail)
    return short if branch_belongs_to_issue(short, num) else tail


def issue_branch_name(num, slug):
    name = f"{num}-{slug}"
    return f"{num}-issue-{slug}" if DATE_BRANCH_RE.match(name) else name


def extract_issue_number_from_branch(cfg, branch):
    tail = str(branch or "").rsplit("/", 1)[-1]
    if DATE_BRANCH_RE.match(tail):
        req_dir = cfg.data["spec"]["large"].get("requirementDir")
        default_branch = cfg.data["repo"]["defaultBranch"]
        if req_dir:
            grep_res = run_cmd(
                [
                    "git", "grep", "-lF", "-e", f"**Task:** `{tail}`",
                    f"refs/remotes/origin/{default_branch}", "--", req_dir,
                ],
                cwd=cfg.cwd,
            )
            if grep_res.returncode == 0:
                docs = [line.strip() for line in grep_res.stdout.splitlines() if line.strip()]
                if len(docs) == 1:
                    doc_text = must_run(["git", "show", docs[0]], cwd=cfg.cwd)
                    match = re.search(r"^\*\*Issue:\*\*\s*#(\d+)", doc_text, re.M)
                    if match:
                        return int(match.group(1))
        return None
    match = re.match(r"^(\d+)-", tail)
    return int(match.group(1)) if match else None


def resolve_current_issue(cfg, explicit_issue=None, allow_closed=False):
    repo_slug = resolve_repo_slug(cfg)
    branch = must_run(["git", "branch", "--show-current"], cwd=cfg.cwd).strip()
    explicit = explicit_issue is not None and str(explicit_issue).strip() != ""
    num = parse_positive_int(explicit_issue, "issue") if explicit else extract_issue_number_from_branch(cfg, branch)
    if not num:
        raise RuntimeError(
            f"No current issue: branch '{branch}' names none. Ask which #n, and pass --issue <n>."
        )
    data = json.loads(must_run(["gh", "api", f"repos/{repo_slug}/issues/{num}"], cwd=cfg.cwd))
    if "pull_request" in data:
        raise RuntimeError(f"#{num} is a pull request, not an issue ({data.get('title', '')}). Pass the issue number.")
    if str(data.get("state") or "").strip().lower() == "closed" and not explicit and not allow_closed:
        raise RuntimeError(
            f"#{num} is closed ({data.get('title', '')}). Pass --issue {num} explicitly to use it anyway."
        )
    return {
        "number": num,
        "repo": repo_slug,
        "owner": repo_slug.split("/", 1)[0],
        "branch": branch,
        "state": data.get("state"),
        "title": data.get("title", ""),
    }


def extract_acceptance_criteria(body):
    lines = str(body or "").replace("\r", "").split("\n")
    in_section = False
    depth = 0
    section = []
    for line in lines:
        hm = re.match(r"^(#+)[ \t]+(.*)$", line)
        if hm:
            lvl = len(hm.group(1))
            if in_section and lvl <= depth:
                in_section = False
            if not in_section and re.match(r"^Acceptance Criteria\b", hm.group(2).strip(), re.I):
                in_section = True
                depth = lvl
                continue
        if in_section:
            section.append(line)
    section_text = "\n".join(section).strip()
    if section_text:
        return section_text
    checkboxes = [line for line in lines if re.match(r"^\s*[-*]\s+\[[ xX]\]", line)]
    return "\n".join(checkboxes) if checkboxes else "  (none in the issue body)"


def list_files_recursive(root_dir):
    if os.path.islink(root_dir):
        raise RuntimeError(f"refusing to inspect symlink work folder: {root_dir}")
    results = []
    for dirpath, _dirnames, filenames in os.walk(root_dir):
        for fname in filenames:
            if fname == ".DS_Store":
                continue
            rel = os.path.relpath(os.path.join(dirpath, fname), root_dir).replace(os.sep, "/")
            results.append(rel)
    results.sort()
    return results


def _atomic_rename_excl(src, dst):
    """Single-syscall exclusive directory rename that fails with FileExistsError if dst exists
    (even as an empty directory). Returns True on success, False if the platform lacks the syscall."""
    src_b, dst_b = os.fsencode(src), os.fsencode(dst)
    if sys.platform == "darwin":
        libc = ctypes.CDLL(None, use_errno=True)
        fn = getattr(libc, "renamex_np", None)
        if fn is None:
            return False
        fn.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        fn.restype = ctypes.c_int
        RENAME_EXCL = 0x00000004
        if fn(src_b, dst_b, RENAME_EXCL) == 0:
            return True
        err = ctypes.get_errno()
        if err in (errno.ENOTSUP, errno.ENOSYS):
            return False
        raise OSError(err, os.strerror(err), src, None, dst)
    if sys.platform.startswith("linux"):
        libc = ctypes.CDLL(None, use_errno=True)
        fn = getattr(libc, "renameat2", None)
        if fn is None:
            return False
        fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        fn.restype = ctypes.c_int
        AT_FDCWD, RENAME_NOREPLACE = -100, 1
        if fn(AT_FDCWD, src_b, AT_FDCWD, dst_b, RENAME_NOREPLACE) == 0:
            return True
        err = ctypes.get_errno()
        if err in (errno.ENOTSUP, errno.ENOSYS, errno.EINVAL):
            return False
        raise OSError(err, os.strerror(err), src, None, dst)
    return False


def archive_directory_no_overwrite(work_dir, archive_dir):
    """Atomically move work_dir -> archive_dir without overwriting an existing destination
    (even an empty directory), rejecting symlinks and never leaving files split across folders."""
    if os.path.islink(work_dir):
        raise RuntimeError(f"refusing to archive symlink work folder: {work_dir}")
    if not os.path.isdir(work_dir):
        raise RuntimeError(f"work folder is not a directory: {work_dir}")
    os.makedirs(os.path.dirname(archive_dir), exist_ok=True)
    try:
        if _atomic_rename_excl(work_dir, archive_dir):
            return
    except FileExistsError:
        raise RuntimeError(f"{archive_dir} already exists; resolve manually before archiving.")
    except OSError as err:
        raise RuntimeError(f"could not archive {work_dir} -> {archive_dir}: {err.strerror or err}")

    # Fallback for platforms/filesystems without RENAME_EXCL / RENAME_NOREPLACE: rollback on partial error.
    try:
        os.mkdir(archive_dir)
    except FileExistsError:
        raise RuntimeError(f"{archive_dir} already exists; resolve manually before archiving.")
    except OSError as err:
        raise RuntimeError(f"could not create archive directory {archive_dir}: {err.strerror or err}")
    moved = []
    try:
        for name in os.listdir(work_dir):
            os.rename(os.path.join(work_dir, name), os.path.join(archive_dir, name))
            moved.append(name)
        os.rmdir(work_dir)
    except OSError as err:
        for name in reversed(moved):
            try:
                os.rename(os.path.join(archive_dir, name), os.path.join(work_dir, name))
            except OSError:
                pass
        try:
            os.rmdir(archive_dir)
        except OSError:
            pass
        raise RuntimeError(f"could not archive {work_dir} -> {archive_dir}: {err.strerror or err}")


def format_task_timestamp():
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")


def _is_comment_edit_permission_error(stderr_text):
    lower = (stderr_text or "").lower()
    return any(
        needle in lower
        for needle in ("403", "forbidden", "resource not accessible", "must have admin rights", "cannot edit")
    )


def parse_progress(body):
    """Read the progress line a status comment carries; None when it has none."""
    m = PROGRESS_RE.search(str(body or ""))
    if not m:
        return None
    return {
        "tier": m.group(1).lower(),
        "reason": m.group(2) or "",
        "step": m.group(3),
        "skip": [] if m.group(4) == "none" else m.group(4).split(", "),
    }


def format_progress(progress):
    reason = f" ({progress['reason']})" if progress["reason"] else ""
    return (
        f"**Progress:** {progress['tier'].capitalize()}{reason}"
        f" · flow step {progress['step']} {FLOW_STEPS[progress['step']]}"
        f" · not planned: {', '.join(progress['skip']) or 'none'}"
    )


def merge_progress(stored, update):
    """Apply the `task note` progress flags to what the last note recorded."""
    update = {k: v for k, v in (update or {}).items() if v is not None}
    if not update:
        return stored
    if not stored and not ("tier" in update and "step" in update):
        raise ValueError("this issue has no recorded progress yet: pass both --tier and --step")
    stored = stored or {"tier": update["tier"], "reason": "", "step": update["step"], "skip": TIER_SKIPS[update["tier"]]}
    tier = update.get("tier", stored["tier"])
    skip = set(stored["skip"])
    reason = stored["reason"]
    if tier != stored["tier"]:
        # Keep what differs from the old tier's plan: steps that ran anyway, and steps dropped on purpose.
        ran = TIER_SKIPS[stored["tier"]] - skip
        dropped = skip - TIER_SKIPS[stored["tier"]]
        skip = (TIER_SKIPS[tier] | dropped) - ran
        reason = ""
    step = update.get("step", stored["step"])
    return {
        "tier": tier,
        "reason": update.get("reason", reason),
        "step": step,
        "skip": sorted(set(update.get("skip", skip)) - {step}),
    }


def render_progress(cfg, progress, closed=False):
    """The size / mode / step header that `task note` and `task status` print."""
    reason = f" ({progress['reason']})" if progress["reason"] else ""
    if closed:
        mode = "flow (issue closed)"
    else:
        autonomy = cfg.data.get("autonomy") or {}
        waits = [
            label for key, label, last_step, tiers in FLOW_WAITS
            if not autonomy.get(key) and progress["step"] <= last_step and progress["tier"] in tiers
        ]
        mode = f"flow (waits for you at: {', '.join(waits)})" if waits else "flow (runs on unless a hold or blocker applies)"
    marks = []
    for letter, name in FLOW_STEPS.items():
        if letter in progress["skip"]:
            mark = "–"
        elif closed or letter < progress["step"]:
            mark = "✓"
        else:
            mark = "●" if letter == progress["step"] else "○"
        marks.append(f"{mark} {letter} {name}")
    return "\n".join([
        f"Size: {progress['tier'].capitalize()}{reason}   Mode: {mode}",
        " → ".join(marks),
        "(✓ done  ● now  ○ to do  – not planned)",
    ])


def parse_skip(raw):
    if raw is None:
        return None
    if raw.strip().lower() == "none":
        return set()
    letters = {part.strip().upper() for part in raw.split(",")}
    if not letters <= set(FLOW_STEPS):
        raise ValueError(f"--skip takes flow step letters A-J separated by commas, or none (got '{raw}')")
    return letters


def latest_by_update(comments):
    # On equal timestamps the later comment wins.
    return sorted(comments, key=lambda c: str(c.get("updated_at") or ""))[-1] if comments else None


def post_task_note(cfg, cur, message, milestone=False, progress=None, final=False):
    clean_text = str(message or "").strip()
    if not clean_text:
        raise ValueError("task note requires non-empty text (--message, --stdin, or positional text)")
    stamp = format_task_timestamp()
    if milestone:
        body = f"<!-- task:milestone -->\n**Milestone** ({stamp})\n\n{clean_text}\n"
        url = must_run(
            ["gh", "issue", "comment", "--repo", cur["repo"], str(cur["number"]), "--body", body],
            cwd=cfg.cwd,
        ).strip()
        return {"kind": "milestone", "updated": False, "fallback_new": False, "url": url, "progress": None}

    comments_raw = must_run(
        ["gh", "api", f"repos/{cur['repo']}/issues/{cur['number']}/comments", "--paginate"],
        cwd=cfg.cwd,
    )
    comments = parse_comment_list(comments_raw)
    status_comments = [
        c for c in comments
        if isinstance(c.get("body"), str) and c["body"].startswith("<!-- task:status -->") and c.get("id")
    ]
    stored = parse_progress((latest_by_update(status_comments) or {}).get("body"))
    if final and stored:
        progress = {"step": "J"}
    merged = merge_progress(stored, progress)
    head = f"<!-- task:status -->\n**Status** (updated {stamp})\n\n"
    if merged:
        # A note rewritten from the previous one may have copied its progress line.
        clean_text = PROGRESS_RE.sub("", clean_text).strip()
        head += format_progress(merged) + "\n\n"
    body = f"{head}{clean_text}\n"
    uneditable = False
    for existing in status_comments:
        res = run_cmd([
            "gh", "api", "-X", "PATCH", f"repos/{cur['repo']}/issues/comments/{existing['id']}",
            "-f", f"body={body}", "--jq", ".html_url",
        ], cwd=cfg.cwd)
        if res.returncode == 0:
            return {"kind": "status", "updated": True, "fallback_new": False, "url": res.stdout.strip(), "progress": merged}
        err = (res.stderr or res.stdout).strip()
        if _is_comment_edit_permission_error(err):
            uneditable = True
            continue
        raise RuntimeError(f"PATCH comment {existing['id']} failed: {err}")

    url = must_run(
        ["gh", "issue", "comment", "--repo", cur["repo"], str(cur["number"]), "--body", body],
        cwd=cfg.cwd,
    ).strip()
    return {"kind": "status", "updated": False, "fallback_new": uneditable, "url": url, "progress": merged}


def task_list(cfg, ns):
    limit = ns.limit
    if limit <= 0:
        raise ValueError(f"invalid --limit value: {limit}")
    repo_slug = resolve_repo_slug(cfg)
    board_enabled = bool(cfg.data["board"].get("enabled"))

    def sub_suffix(it):
        sub = it.get("subIssuesSummary") or {}
        total = sub.get("total") or 0
        return f"  [{sub.get('completed', 0)}/{total} sub-issues done]" if total > 0 else ""

    lines = []
    truncated = False
    if board_enabled:
        owner = repo_slug.split("/", 1)[0]
        board = resolve_board(cfg, owner, ns.project)
        field_name = cfg.data["board"]["statusField"]
        search_q = f"repo:{repo_slug} is:issue is:open assignee:@me"
        gql = (
            "query($q: String!, $first: Int!, $after: String, $field: String!) { "
            "search(query: $q, type: ISSUE, first: $first, after: $after) { "
            "issueCount pageInfo { hasNextPage endCursor } "
            "nodes { ... on Issue { number title subIssuesSummary { total completed } "
            "projectItems(first: 20) { nodes { "
            "project { ... on ProjectV2 { id } } "
            "fieldValueByName(name: $field) { ... on ProjectV2ItemFieldSingleSelectValue { name } } "
            "} } } } } }"
        )
        issues = []
        cursor = None
        issue_count = 0
        while len(issues) < limit:
            batch = min(100, limit - len(issues))
            argv = [
                "gh", "api", "graphql",
                "-f", f"query={gql}",
                "-f", f"q={search_q}",
                "-F", f"first={batch}",
                "-f", f"field={field_name}",
            ]
            if cursor is not None:
                argv.extend(["-f", f"after={cursor}"])
            res = json.loads(must_run(argv, cwd=cfg.cwd))
            if res.get("errors"):
                raise RuntimeError(f"GraphQL issue list failed: {json.dumps(res['errors'])}")
            search_data = (res.get("data") or {}).get("search") or {}
            issue_count = search_data.get("issueCount") or issue_count
            nodes = [n for n in (search_data.get("nodes") or []) if isinstance(n, dict) and n.get("number")]
            issues.extend(nodes)
            page_info = search_data.get("pageInfo") or {}
            if not page_info.get("hasNextPage") or not page_info.get("endCursor") or not nodes:
                break
            cursor = page_info["endCursor"]
        truncated = len(issues) >= limit or (issue_count > len(issues))

        groups = {}
        for item in issues:
            pnodes = ((item.get("projectItems") or {}).get("nodes")) or []
            status = extract_board_status_from_nodes(
                pnodes, board["id"], missing_label="Not on the board", unset_label="No status"
            )
            groups.setdefault(status, []).append(item)
        order = {name: idx for idx, name in enumerate(cfg.data["board"].get("statusOrder") or [])}

        def sort_key(name):
            if name in order:
                return (0, order[name], name)
            if name == "No status":
                return (2, 0, name)
            if name == "Not on the board":
                return (3, 0, name)
            return (1, 0, name.lower())

        for key in sorted(groups, key=sort_key):
            items = sorted(groups[key], key=lambda x: x["number"])
            lines.append(f"{key} ({len(items)})")
            for it in items:
                lines.append(f"  #{it['number']} {it['title']}{sub_suffix(it)}")
    else:
        raw = must_run([
            "gh", "issue", "list", "--repo", repo_slug, "--assignee", "@me", "--state", "open",
            "--limit", str(limit), "--json", "number,title,subIssuesSummary",
        ], cwd=cfg.cwd)
        issues = json.loads(raw) or []
        truncated = len(issues) >= limit
        for it in sorted(issues, key=lambda x: x["number"]):
            lines.append(f"#{it['number']} {it['title']}{sub_suffix(it)}")

    if not lines:
        lines.append("(no open issues assigned to @me)")
    if truncated:
        lines.append(
            f"Warning: returned {len(issues)} issues (reached --limit {limit}); re-run with a higher --limit."
        )
    print("\n".join(lines))
    return 0


def pr_merged_at(cfg, repo_slug, branch, sha):
    """Number of the PR that merged `branch` at exactly this commit, or None. Raises when `gh` cannot tell.

    Only the exact commit counts, as in `worktree sweep --merged`: a branch that got new work after its PR
    merged is in use again, and a new branch without commits is not finished."""
    prs = json.loads(must_run([
        "gh", "pr", "list", "--repo", repo_slug, "--head", branch, "--state", "merged",
        "--json", "number,headRefOid",
    ], cwd=cfg.cwd))
    return next((pr["number"] for pr in prs if sha and pr.get("headRefOid") == sha), None)


def pick_issue_branch(cfg, repo_slug, heads, num, slug, finished):
    """The first branch of `heads` (name -> commit) that `task start` may continue, or None.

    With an explicit slug, only the branch of that name. Branches whose PR merged go into `finished`."""
    for name, sha in heads.items():
        if not branch_belongs_to_issue(name, num):
            continue
        wanted = issue_branch_name(num, slug) if slug else None
        if wanted and wanted not in (name.rsplit("/", 1)[-1], without_app_affixes(name, num)):
            continue
        if name not in finished:
            pr = pr_merged_at(cfg, repo_slug, name, sha)
            if pr is None:
                return name
            finished[name] = pr
            print(f"Not continuing {name}: PR #{pr} already merged it")
    return None


def drop_app_affixes(cfg, branch, num, local_heads):
    """Rename this worktree's app-made branch to `<n>-<slug>` and return the name it has now.

    A branch that is already on origin keeps its name: a PR may point at it."""
    short = without_app_affixes(branch, num)
    if short == branch or short in local_heads:
        return branch
    if must_run(["git", "ls-remote", "--heads", "origin", f"refs/heads/{branch}", f"refs/heads/{short}"], cwd=cfg.cwd).strip():
        return branch
    must_run(["git", "branch", "-m", branch, short], cwd=cfg.cwd)
    print(f"Renamed branch {branch} to {short}")
    return short


def task_start(cfg, ns):
    if not cfg.main_checkout:
        raise RuntimeError("not inside a git checkout")
    num = parse_positive_int(ns.issue, "issue")
    explicit_slug = validate_slug(ns.slug) if ns.slug is not None else None
    repo_slug = resolve_repo_slug(cfg)
    owner = repo_slug.split("/", 1)[0]
    issue_data = json.loads(must_run(["gh", "api", f"repos/{repo_slug}/issues/{num}"], cwd=cfg.cwd))
    if "pull_request" in issue_data:
        raise RuntimeError(f"#{num} is a pull request, not an issue")
    if str(issue_data.get("state") or "").strip().lower() != "open":
        raise RuntimeError(f"#{num} is {issue_data.get('state')}")

    title = issue_data.get("title", "")
    # Print resolved target BEFORE mutating worktrees, assignees, or board state.
    print(f"Starting #{num} {title}", flush=True)

    default_branch = cfg.data["repo"]["defaultBranch"]
    remote_default = f"refs/remotes/origin/{default_branch}"
    wt_dir = cfg.data["worktree"]["dir"]
    work_dir = cfg.data["task"]["workDir"]
    local_script = cfg.data["worktree"].get("localFilesScript")
    main_repo = cfg.main_checkout

    must_run(["git", "fetch", "origin", default_branch, "--quiet"], cwd=cfg.cwd)

    worktrees = parse_worktree_list_porcelain(
        must_run(["git", "worktree", "list", "--porcelain", "-z"], cwd=cfg.cwd)
    )
    local_heads = dict(
        line.split(" ", 1)
        for line in must_run(
            ["git", "for-each-ref", "--format=%(refname:lstrip=2) %(objectname)", "refs/heads"], cwd=cfg.cwd
        ).splitlines()
    )
    finished = {}  # branch -> number of the PR that merged it
    # A branch with a worktree comes first: work in progress is there.
    in_worktree = {w["branch"]: local_heads.get(w["branch"]) for w in worktrees if w["branch"]}
    wt_branch = pick_issue_branch(cfg, repo_slug, in_worktree, num, explicit_slug, finished)
    found_wt = next((w for w in worktrees if wt_branch and w["branch"] == wt_branch), None)
    exist_branch = None if found_wt else pick_issue_branch(cfg, repo_slug, local_heads, num, explicit_slug, finished)

    remote_heads = {}
    remote_branch = None
    if not found_wt and not exist_branch:
        remote_out = must_run(
            ["git", "ls-remote", "--heads", "origin", f"{num}-*", f"*/{num}-*"], cwd=cfg.cwd
        )
        for line in remote_out.splitlines():
            sha, _, ref = line.partition("\t")
            remote_heads[ref.removeprefix("refs/heads/")] = sha
        remote_branch = pick_issue_branch(cfg, repo_slug, remote_heads, num, explicit_slug, finished)

    here = must_run(["git", "rev-parse", "--show-toplevel"], cwd=cfg.cwd).strip()
    cur_branch = must_run(["git", "branch", "--show-current"], cwd=cfg.cwd).strip()
    real_here = os.path.realpath(here)
    real_main = os.path.realpath(main_repo)

    def make_new_branch():
        slug = explicit_slug or derive_slug(title)
        if not slug:
            raise RuntimeError(f"Could not derive an ASCII slug from title {title!r}; pass --slug <slug>.")
        candidate = issue_branch_name(num, slug)
        # A finished branch may still hold the name, here or on origin.
        taken = set(local_heads) | set(remote_heads)
        if candidate in taken and explicit_slug:
            raise RuntimeError(f"branch '{candidate}' is already merged; pass another --slug")
        name, n = candidate, 2
        while name in taken:
            name, n = f"{candidate}-{n}", n + 1
        return name

    if found_wt:
        branch, wt, action = found_wt["branch"], found_wt["path"], "reused"
        # Only in the caller's own worktree: another session may be working on that branch.
        if os.path.realpath(wt) == real_here and is_desktop_worktree(main_repo, wt):
            branch = drop_app_affixes(cfg, branch, num, local_heads)
    elif exist_branch:
        branch = exist_branch
        os.makedirs(os.path.join(main_repo, wt_dir), exist_ok=True)
        wt = os.path.join(main_repo, wt_dir, exist_branch.replace("/", "-"))
        must_run(["git", "worktree", "add", wt, exist_branch], cwd=cfg.cwd)
        action = "attached"
    elif remote_branch:
        branch = remote_branch
        os.makedirs(os.path.join(main_repo, wt_dir), exist_ok=True)
        wt = os.path.join(main_repo, wt_dir, remote_branch.replace("/", "-"))
        must_run(
            ["git", "fetch", "origin", f"{remote_branch}:refs/remotes/origin/{remote_branch}", "--quiet"],
            cwd=cfg.cwd,
        )
        must_run(["git", "worktree", "add", "--track", "-b", remote_branch, wt, f"refs/remotes/origin/{remote_branch}"], cwd=cfg.cwd)
        action = "tracked_remote"
    elif (
        real_here != real_main
        and is_desktop_worktree(main_repo, here)
        and cur_branch.startswith("claude/")
        and must_run(["git", "status", "--porcelain"], cwd=cfg.cwd).strip() == ""
        and must_run(["git", "rev-list", "--count", f"{remote_default}..HEAD"], cwd=cfg.cwd).strip() == "0"
    ):
        new_branch = make_new_branch()
        # Fast-forward BEFORE renaming the branch, and refuse to overwrite ignored local files.
        must_run(["git", "merge", "--ff-only", "--no-overwrite-ignore", "--quiet", remote_default], cwd=cfg.cwd)
        must_run(["git", "branch", "-m", new_branch], cwd=cfg.cwd)
        branch, wt, action = new_branch, here, "adopted"
    else:
        new_branch = make_new_branch()
        branch = new_branch
        os.makedirs(os.path.join(main_repo, wt_dir), exist_ok=True)
        wt = os.path.join(main_repo, wt_dir, new_branch)
        must_run(["git", "worktree", "add", "--no-track", "-b", new_branch, wt, remote_default], cwd=cfg.cwd)
        action = "created"

    actual_branch = must_run(["git", "-C", wt, "branch", "--show-current"], cwd=cfg.cwd).strip()
    if actual_branch != branch:
        raise RuntimeError(f"Worktree check failed: {wt} is on '{actual_branch}', expected '{branch}'")

    if action in ("attached", "tracked_remote", "created"):
        mark_own_worktree(wt)

    local_files_ok = True
    if os.path.realpath(wt) != real_main and local_script:
        script_res = run_cmd(["git", "show", f"{remote_default}:{local_script}"], cwd=cfg.cwd)
        if script_res.returncode == 0:
            run_res = run_cmd(["bash", "-c", script_res.stdout, "worktree-local-files", wt], cwd=cfg.cwd)
            if run_res.returncode != 0:
                local_files_ok = False
        else:
            local_files_ok = False

    work_folder = os.path.join(main_repo, work_dir, str(num))
    os.makedirs(work_folder, exist_ok=True)
    must_run(["gh", "issue", "edit", "--repo", repo_slug, str(num), "--add-assignee", "@me"], cwd=cfg.cwd)

    print(f"Action: {action}")
    if not local_files_ok:
        print(f"Local files NOT set up in {wt}; run the git-worktree skill's Step 2 on it before working there")
    if cfg.data["board"].get("enabled"):
        _board, board_status = set_board_status(cfg, repo_slug, owner, num, ns.project)
        print(f"#{num} board {cfg.data['board']['statusField']}: {board_status}")
    print(f"Worktree: {wt}   Branch: {branch}   Work folder: {work_folder}")
    emit_event(cfg, "task.start", {"issue": num, "action": action, "branch": branch})
    if os.path.realpath(wt) != real_main:
        # Last: the slowest step, and everything above stands if it is interrupted.
        update_installed_dependencies(cfg, wt)
    print(f"Next: do the work as a flow run. Read {os.path.join(PLUGIN_ROOT, 'skills', 'flow', 'SKILL.md')} and go on from "
          "its section 1 (size the change), or from the step `task status` shows. Not when a flow, sdd or autopilot run "
          "called this, or when the developer asked only for the worktree.")
    return 0


def _spec_command_is_untrusted_worktree_override(cfg, spec_cmd):
    """Compare configured `task.specStatusCommand` against trusted baseline (`origin/<default>` or main)."""
    try:
        trusted_data, source = load_trusted_team_config(cfg, fetch=False)
    except RuntimeError:
        return True, "trusted baseline (unreadable)"
    trusted_cmd = (trusted_data.get("task") or {}).get("specStatusCommand")
    return (spec_cmd != trusted_cmd), source


def task_status(cfg, ns):
    cur = resolve_current_issue(cfg, ns.issue)
    board_enabled = bool(cfg.data["board"].get("enabled"))
    board = resolve_board(cfg, cur["owner"], ns.project) if board_enabled else None

    view_raw = must_run([
        "gh", "issue", "view", "--repo", cur["repo"], str(cur["number"]), "--json",
        "number,title,state,url,labels,subIssuesSummary,body",
    ], cwd=cfg.cwd)
    view = json.loads(view_raw)
    labels = ", ".join(lb.get("name", "") for lb in (view.get("labels") or []))
    if board_enabled:
        board_status = fetch_issue_board_status(cfg, cur["repo"], cur["number"], board)
        meta = f"State: {view.get('state')}   Board: {board_status}   Labels: {labels}"
    else:
        meta = f"State: {view.get('state')}   Labels: {labels}"

    out = [f"#{view['number']} {view['title']}", view.get("url", ""), meta]
    comments_raw = must_run(
        ["gh", "api", f"repos/{cur['repo']}/issues/{cur['number']}/comments", "--paginate"],
        cwd=cfg.cwd,
    )
    comments = parse_comment_list(comments_raw)
    latest_status = latest_by_update(
        [c for c in comments if isinstance(c.get("body"), str) and c["body"].startswith("<!-- task:status -->")]
    )
    latest_milestone = latest_by_update(
        [c for c in comments if isinstance(c.get("body"), str) and c["body"].startswith("<!-- task:milestone -->")]
    )
    progress = parse_progress((latest_status or {}).get("body"))
    if progress:
        closed = str(view.get("state") or "").upper() == "CLOSED"
        out.extend(["", render_progress(cfg, progress, closed=closed), ""])
    else:
        out.append("Size and step: not recorded (a flow run records them with its notes)")
    sub = view.get("subIssuesSummary") or {}
    if (sub.get("total") or 0) > 0:
        out.append(f"Sub-issues: {sub.get('completed', 0)}/{sub['total']} done")
    out.extend(["", "Acceptance criteria:", extract_acceptance_criteria(view.get("body"))])

    spec_cmd = cfg.data["task"].get("specStatusCommand")
    if spec_cmd:
        out.extend(["", "Requirement document:"])
        is_untrusted, baseline_source = _spec_command_is_untrusted_worktree_override(cfg, spec_cmd)
        if not ns.trust_spec_command and is_untrusted:
            label = "the main checkout" if baseline_source == "main" else f"{baseline_source} (trusted baseline)"
            out.append(
                f"  (skipped: task.specStatusCommand in this worktree differs from {label}; "
                "pass --trust-spec-command to run it)"
            )
        else:
            cmd_str = spec_cmd.replace("<issue>", str(cur["number"]))
            spec_res = subprocess.run(cmd_str, shell=True, cwd=cfg.checkout or cfg.cwd, capture_output=True, text=True)
            if spec_res.returncode == 0:
                out.append(spec_res.stdout.strip())
            else:
                err = (spec_res.stderr or spec_res.stdout).strip()
                out.append(f"  (not read: {err}; the rest of the status still stands)")

    def fmt(comment):
        user = (comment.get("user") or {}).get("login") or "?"
        return f"{user}, {comment.get('updated_at', '')}\n{comment.get('body', '')}"

    if latest_status:
        out.extend(["", "Status comment:", fmt(latest_status)])
    if latest_milestone and (
        not latest_status or str(latest_milestone.get("updated_at") or "") > str(latest_status.get("updated_at") or "")
    ):
        out.extend(["", "Newer milestone:", fmt(latest_milestone)])
    if not latest_status and not latest_milestone:
        last = comments[-1] if comments else None
        out.extend(["", "Last comment (no task note yet):", fmt(last) if last else "(no comments)"])
    print("\n".join(out))
    return 0


def task_note(cfg, ns):
    if ns.stdin and (ns.message is not None or ns.text):
        raise ValueError("pass only one of --stdin, --message, or positional text")
    if ns.message is not None and ns.text:
        raise ValueError("pass either --message or positional text, not both")
    if ns.stdin:
        message = sys.stdin.read()
    elif ns.message is not None:
        message = ns.message
    else:
        message = " ".join(ns.text)
    if not message.strip():
        raise ValueError("task note requires non-empty text (--message, --stdin, or positional text)")

    if ns.tier_reason is not None and len(ns.tier_reason.strip().splitlines()) != 1:
        raise ValueError("--tier-reason takes one non-empty line")
    progress = {
        "tier": ns.tier,
        "reason": ns.tier_reason.strip() if ns.tier_reason is not None else None,
        "step": ns.step,
        "skip": parse_skip(ns.skip),
    }
    if ns.milestone and any(v is not None for v in progress.values()):
        raise ValueError("--tier, --tier-reason, --step and --skip belong to the status note, not to --milestone")

    cur = resolve_current_issue(cfg, ns.issue)
    print(f"Current issue: #{cur['number']} {cur['title']}", flush=True)
    res = post_task_note(cfg, cur, message, milestone=ns.milestone, progress=progress)
    if res["updated"]:
        suffix = " (updated in place)"
    elif res.get("fallback_new"):
        suffix = " (posted new; prior status comment not editable)"
    else:
        suffix = ""
    print(f"Posted {res['kind']} note on #{cur['number']}{suffix}: {res['url']}")
    if res["progress"]:
        print("\n" + render_progress(cfg, res["progress"]))
    return 0


def _pr_matches_issue(pr_obj, issue_num, cfg):
    head = pr_obj.get("headRefName") or ""
    if branch_belongs_to_issue(head, issue_num):
        return True
    if head and extract_issue_number_from_branch(cfg, head) == issue_num:
        return True
    closing = pr_obj.get("closingIssuesReferences") or []
    return any(isinstance(ref, dict) and ref.get("number") == issue_num for ref in closing)


def task_done(cfg, ns):
    if ns.stdin and ns.message is not None:
        raise ValueError("pass either --stdin or --message, not both")
    message = sys.stdin.read() if ns.stdin else ns.message

    # --allow-merged allows a closed issue (e.g. closed automatically by `Closes #N` on merge).
    cur = resolve_current_issue(cfg, ns.issue, allow_closed=ns.allow_merged)
    print(f"Current issue: #{cur['number']} {cur['title']}", flush=True)

    pr_url = None
    branch_issue = extract_issue_number_from_branch(cfg, cur["branch"]) if cur["branch"] else None
    branch_matches_issue = branch_issue == cur["number"]

    if ns.pr:
        pr_num = parse_positive_int(ns.pr, "pr")
        pr_view = json.loads(
            must_run([
                "gh", "pr", "view", "--repo", cur["repo"], str(pr_num),
                "--json", "url,state,headRefName,closingIssuesReferences",
            ], cwd=cfg.cwd)
        )
        state = (pr_view.get("state") or "").upper()
        allowed_states = {"OPEN", "MERGED"} if ns.allow_merged else {"OPEN"}
        if state not in allowed_states:
            raise RuntimeError(f"PR #{pr_num} is {state}; expected {' or '.join(sorted(allowed_states))}.")
        if not _pr_matches_issue(pr_view, cur["number"], cfg):
            raise RuntimeError(
                f"PR #{pr_num} (branch '{pr_view.get('headRefName', '')}') is not linked to issue #{cur['number']}."
            )
        pr_url = pr_view.get("url")
    elif branch_matches_issue:
        open_prs = json.loads(
            must_run([
                "gh", "pr", "list", "--repo", cur["repo"],
                "--head", cur["branch"], "--state", "open", "--json", "url,headRefName",
            ], cwd=cfg.cwd) or "[]"
        )
        pr_url = open_prs[0].get("url") if open_prs else None
        if not pr_url and ns.allow_merged:
            merged_prs = json.loads(
                must_run([
                    "gh", "pr", "list", "--repo", cur["repo"],
                    "--head", cur["branch"], "--state", "merged", "--json", "url,headRefName",
                ], cwd=cfg.cwd) or "[]"
            )
            pr_url = merged_prs[0].get("url") if merged_prs else None
    else:
        # Current branch does NOT belong to cur['number'] (main, detached, or a different issue's branch):
        # never accept another branch's PR; only match a PR verified to belong to cur['number'].
        open_prs = json.loads(
            must_run([
                "gh", "pr", "list", "--repo", cur["repo"],
                "--state", "open", "--limit", "100", "--json", "url,headRefName,closingIssuesReferences",
            ], cwd=cfg.cwd) or "[]"
        )
        match = next((p for p in open_prs if _pr_matches_issue(p, cur["number"], cfg)), None)
        pr_url = match.get("url") if match else None
        if not pr_url and ns.allow_merged:
            merged_prs = json.loads(
                must_run([
                    "gh", "pr", "list", "--repo", cur["repo"],
                    "--state", "merged", "--search", f"#{cur['number']}", "--limit", "100",
                    "--json", "url,headRefName,closingIssuesReferences",
                ], cwd=cfg.cwd) or "[]"
            )
            match = next((p for p in merged_prs if _pr_matches_issue(p, cur["number"], cfg)), None)
            pr_url = match.get("url") if match else None

    if not pr_url:
        if ns.allow_merged:
            raise RuntimeError(
                f"No open or merged PR found for issue #{cur['number']} (current branch '{cur['branch']}'): "
                "open the PR first, or pass --pr <M>."
            )
        raise RuntimeError(
            f"No open PR found for issue #{cur['number']} (current branch '{cur['branch']}'): "
            "open the PR first (or pass --allow-merged / --pr <M>)."
        )

    work_dir_rel = cfg.data["task"]["workDir"]
    work_dir = os.path.join(cfg.main_checkout, work_dir_rel, str(cur["number"]))
    archive_dir = os.path.join(cfg.main_checkout, work_dir_rel, "_archive", str(cur["number"]))
    if os.path.islink(work_dir):
        raise RuntimeError(f"refusing to process symlink work folder: {work_dir}")
    files = list_files_recursive(work_dir) if os.path.isdir(work_dir) else []

    archived_to = None
    if ns.archive and os.path.isdir(work_dir):
        archive_directory_no_overwrite(work_dir, archive_dir)
        archived_to = archive_dir

    note_res = None
    if message and message.strip():
        note_res = post_task_note(cfg, cur, message, milestone=False, final=True)

    print(f"PR: {pr_url}")
    if files:
        print("Work folder files:\n" + "\n".join(f"  {f}" for f in files))
    else:
        print("Work folder: empty or absent")
    if archived_to:
        print(f"Archived to {archived_to}")
    if note_res:
        print(f"Final note posted: {note_res['url']}")
    emit_event(cfg, "task.done", {
        "issue": cur["number"],
        "archived": bool(archived_to),
        "hasNote": bool(note_res),
    })
    return 0


def cmd_task(cfg, args):
    parser = argparse.ArgumentParser(prog="qstack task", allow_abbrev=False)
    sub = parser.add_subparsers(dest="subcmd")

    p_list = sub.add_parser("list", help="list open issues assigned to @me", allow_abbrev=False)
    p_list.add_argument("--project")
    p_list.add_argument("--limit", type=int, default=1000)

    p_start = sub.add_parser("start", help="create/reuse issue worktree, assign issue, set board status", allow_abbrev=False)
    p_start.add_argument("issue")
    p_start.add_argument("--slug")
    p_start.add_argument("--project")

    p_status = sub.add_parser("status", help="show current issue status, ACs, spec status, and latest note", allow_abbrev=False)
    p_status.add_argument("issue_pos", nargs="?")
    p_status.add_argument("--issue")
    p_status.add_argument("--project")
    p_status.add_argument("--trust-spec-command", action="store_true")

    p_note = sub.add_parser("note", help="update status comment in place (or append --milestone)", allow_abbrev=False)
    p_note.add_argument("--milestone", action="store_true")
    p_note.add_argument("--issue")
    p_note.add_argument("--message", "-m")
    p_note.add_argument("--stdin", action="store_true")
    p_note.add_argument("--tier", choices=sorted(TIER_SKIPS), help="size of the change; kept from the last note when omitted")
    p_note.add_argument("--tier-reason", help="one line: the trigger that decided the size")
    p_note.add_argument("--step", type=str.upper, choices=list(FLOW_STEPS), help="flow step the change is at; kept when omitted")
    p_note.add_argument("--skip", help="flow steps this change does not run, e.g. C,D,G, or none (default: by size)")
    p_note.add_argument("text", nargs="*")

    p_done = sub.add_parser("done", help="verify PR, list/archive work folder, post final note", allow_abbrev=False)
    p_done.add_argument("issue_pos", nargs="?")
    p_done.add_argument("--issue")
    p_done.add_argument("--pr")
    p_done.add_argument("--archive", action="store_true")
    p_done.add_argument("--allow-merged", action="store_true")
    p_done.add_argument("--message", "-m")
    p_done.add_argument("--stdin", action="store_true")

    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1

    if not ns.subcmd:
        parser.print_help(sys.stderr)
        return 2

    try:
        if ns.subcmd == "list":
            return task_list(cfg, ns)
        if ns.subcmd == "start":
            return task_start(cfg, ns)
        if ns.subcmd == "status":
            if ns.issue and ns.issue_pos:
                raise ValueError("pass either positional issue or --issue, not both")
            if not ns.issue and ns.issue_pos:
                ns.issue = ns.issue_pos
            return task_status(cfg, ns)
        if ns.subcmd == "note":
            return task_note(cfg, ns)
        if ns.subcmd == "done":
            if ns.issue and ns.issue_pos:
                raise ValueError("pass either positional issue or --issue, not both")
            if not ns.issue and ns.issue_pos:
                ns.issue = ns.issue_pos
            return task_done(cfg, ns)
        return 2
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2
    except RuntimeError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 1
