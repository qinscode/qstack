"""SHA-bound local verification evidence ledger (`qstack evidence`, `qstack verify`).

Supports optional `git patch-id --stable` carry-over for clean `review` evidence across
clean rebases when `merge.carryReviewOnPatchId` is enabled. Test/build/verify evidence
and any dirty-tree records always remain strictly bound to the exact commit SHA.
"""

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

from lib.common import git, issue_number_from_branch_name, parse_positive_int, run_cmd, utc_now_iso
from lib.events import emit_event

KIND_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
AC_ID_RE = re.compile(r"\b(AC-\d+[A-Za-z0-9_-]*)\b", re.I)
VERIFY_SKIP_DIRS = {
    ".git", ".work", ".worktree", ".claude", ".agents", ".scratch", ".out-of-scope",
    "node_modules", "__pycache__", ".venv", "venv", "dist", "build", "target", "vendor",
}
VERIFY_NON_TEST_EXTS = {
    ".md", ".markdown", ".txt", ".json", ".yml", ".yaml", ".toml", ".ini", ".cfg",
    ".lock", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".pdf", ".zip", ".gz",
    ".woff", ".woff2", ".ttf", ".eot", ".html", ".css", ".map", ".tsv", ".csv",
}
VERIFY_TEST_FILE_RE = re.compile(
    r"(?:^|/)(?:test_[^/]+|[^/]+_test\.[^/]+|[^/]+\.(?:test|spec)\.[^/]+|[^/]+_spec\.[^/]+|[^/]+Tests?\.[^/]+)$",
    re.I,
)
VERIFY_TEST_DIR_RE = re.compile(r"(?:^|/)(?:tests?|__tests__|spec|specs)(?:/|$)", re.I)
UNITTEST_VERBOSE_RE = re.compile(
    r"^(test_[A-Za-z0-9_]+)\s+\(([^)]+)\)\s+\.\.\.\s+(ok|FAIL|ERROR|skipped\b.*|expected failure|unexpected success)\s*$"
)
UNITTEST_VERBOSE_HEADER_RE = re.compile(r"^(test_[A-Za-z0-9_]+)\s+\(([^)]+)\)\s*$")
UNITTEST_VERBOSE_DOC_RESULT_RE = re.compile(
    r"^.*\.\.\.\s+(ok|FAIL|ERROR|skipped\b.*|expected failure|unexpected success)\s*$"
)
PYTEST_VERBOSE_RE = re.compile(
    r"^([^\s:]+\.py)::([^\s]+)\s+(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b"
)
GOTEST_VERBOSE_RE = re.compile(r"^---\s+(PASS|FAIL|SKIP):\s+([^\s(]+)")
CARGOTEST_RE = re.compile(r"^test\s+([^\s]+)\s+\.\.\.\s+(ok|FAILED|ignored)\s*$")
ZERO_TESTS_RAN_RE = re.compile(
    r"(?:^Ran 0 tests\b|no tests ran\b|collected 0 items\b|\[no test files\]|0 passed,\s*0 failed)",
    re.I | re.M,
)
COLLECT_ONLY_FLAGS = frozenset({"--collect-only", "--co"})
NARROW_FILTER_FLAGS = frozenset({
    "-k", "-t", "-m", "--testNamePattern", "-run", "--filter", "--grep", "-g",
    "--deselect", "--ignore", "--ignore-glob", "--lf", "--last-failed",
    "--ff", "--failed-first", "--maxfail", "-x", "--exitfirst",
})
NARROW_FILTER_VAL_FLAGS = frozenset({
    "-k", "-t", "-m", "--testNamePattern", "-run", "--filter", "--grep", "-g",
    "--deselect", "--ignore", "--ignore-glob", "--maxfail",
})
NARROW_FILTER_PREFIXES = (
    "-k", "-m", "--testNamePattern=", "-run=", "--filter=", "--grep=",
    "--deselect=", "--ignore=", "--ignore-glob=", "--maxfail=",
)
PATCH_ID_CARRY_KINDS = ("review",)
DEPENDENCY_MANIFEST_NAMES = frozenset({
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "bun.lock",
    "bun.lockb",
    "pyproject.toml",
    "poetry.lock",
    "uv.lock",
    "requirements.txt",
    "Pipfile.lock",
    "Cargo.toml",
    "Cargo.lock",
    "go.mod",
    "go.sum",
    "Gemfile.lock",
    "composer.lock",
})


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


def compute_patch_context(cfg, sha, base_ref=None):
    """Compute patch-id, base ref, merge-base SHA, and changed file list for `<base>...<sha>`.

    Returns `None` when `sha` is not a local commit, has no resolvable base, equals
    its base, or produces an empty diff.
    """
    commit_sha = git("rev-parse", "--verify", f"{sha}^{{commit}}", cwd=cfg.cwd)
    if not commit_sha:
        return None
    commit_sha = commit_sha.lower()

    ref_name, base_sha = resolve_base_ref(cfg, explicit_base=base_ref)
    if not base_sha or base_sha == commit_sha:
        return None

    merge_base = git("merge-base", base_sha, commit_sha, cwd=cfg.cwd)
    if not merge_base or merge_base.lower() == commit_sha:
        return None
    merge_base = merge_base.lower()

    diff_res = subprocess.run(
        ["git", "diff", "--binary", f"{merge_base}..{commit_sha}"],
        cwd=cfg.cwd,
        capture_output=True,
    )
    if diff_res.returncode != 0 or not diff_res.stdout.strip():
        return None

    pid_res = subprocess.run(
        ["git", "patch-id", "--stable"],
        cwd=cfg.cwd,
        input=diff_res.stdout,
        capture_output=True,
    )
    if pid_res.returncode != 0:
        return None
    first_line = pid_res.stdout.decode("utf-8", errors="replace").strip().splitlines()
    if not first_line:
        return None
    token = first_line[0].split()[0].strip().lower()
    if not HEX_SHA_RE.fullmatch(token):
        return None

    names_res = run_cmd(["git", "diff", "--name-only", "-z", f"{merge_base}..{commit_sha}"], cwd=cfg.cwd)
    changed_files = sorted({p for p in names_res.stdout.split("\x00") if p}) if names_res.returncode == 0 else []
    return {
        "patchId": token,
        "patchBase": ref_name,
        "mergeBase": merge_base,
        "changedFiles": changed_files,
    }


def compute_patch_id(cfg, sha, base_ref=None):
    """Compute `(patch_id, base_ref_name)` for `<base>...<sha>` using `git patch-id --stable`.

    Returns `(None, None)` when `sha` is not a local commit, has no resolvable base, equals
    its base, or produces an empty diff.
    """
    ctx = compute_patch_context(cfg, sha, base_ref=base_ref)
    if not ctx:
        return None, None
    return ctx["patchId"], ctx["patchBase"]


def _patch_id_carry_rejection(cfg, record, target_ctx, current_repo):
    """Return rejection reason if a patch-id review record is out of scope for `target_ctx`, else None."""
    rec_base = (record.get("patchBase") or "").strip()
    tgt_base = (target_ctx.get("patchBase") or "").strip()
    if not rec_base or not tgt_base:
        return "missing patchBase metadata (re-review required)"
    if rec_base != tgt_base:
        return f"base ref changed ({rec_base} -> {tgt_base})"
    rec_repo = (record.get("repo") or "").strip()
    cur_repo = (current_repo or "").strip()
    if cur_repo and not rec_repo:
        return "missing repo metadata (re-review required)"
    if rec_repo and cur_repo and rec_repo != cur_repo:
        return f"repo mismatch ({rec_repo} != {cur_repo})"

    old_mb = (record.get("mergeBase") or "").strip().lower()
    new_mb = (target_ctx.get("mergeBase") or "").strip().lower()
    if not old_mb or not new_mb:
        return "missing mergeBase metadata (re-review required)"
    if old_mb != new_mb:
        diff_res = run_cmd(["git", "diff", "--name-only", "-z", f"{old_mb}..{new_mb}"], cwd=cfg.cwd)
        if diff_res.returncode != 0:
            return f"prior merge-base {old_mb[:12]} unreachable"
        base_changed = [p for p in diff_res.stdout.split("\x00") if p]
        patch_files = set(target_ctx.get("changedFiles") or [])
        overlap = sorted(patch_files.intersection(base_changed))
        if overlap:
            return f"base modified overlapping file(s): {', '.join(overlap[:3])}"
        dep_hits = sorted(p for p in base_changed if os.path.basename(p) in DEPENDENCY_MANIFEST_NAMES)
        if dep_hits:
            return f"base modified dependency manifest(s): {', '.join(dep_hits[:3])}"
    return None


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


def parse_ac_ids(raw_values):
    """Parse repeatable/comma-separated `--ac` arguments into normalized uppercase `AC-*` IDs."""
    if not raw_values:
        return []
    out = []
    seen = set()
    for chunk in raw_values:
        for part in str(chunk or "").split(","):
            tok = part.strip()
            if not tok:
                continue
            m = AC_ID_RE.search(tok)
            if not m:
                raise ValueError(f"invalid --ac value {tok!r}: expected an AC ID like 'AC-01' or '#42 AC-01'")
            ac_id = m.group(1).upper()
            if ac_id not in seen:
                seen.add(ac_id)
                out.append(ac_id)
    return out


def _rel_inside_repo(abs_path, git_root):
    if not abs_path or not git_root:
        return None
    root_real = os.path.realpath(git_root)
    cand_real = os.path.realpath(abs_path)
    if cand_real == root_real:
        return "."
    if cand_real.startswith(root_real + os.sep):
        return os.path.relpath(cand_real, root_real).replace(os.sep, "/")
    return None


def _is_verify_test_file(rel_path):
    norm = str(rel_path or "").replace("\\", "/").lstrip("./")
    if not norm or norm == ".":
        return False
    parts = norm.split("/")
    if any(p in VERIFY_SKIP_DIRS for p in parts[:-1]):
        return False
    _, ext = os.path.splitext(norm.lower())
    if ext in VERIFY_NON_TEST_EXTS:
        return False
    return bool(VERIFY_TEST_FILE_RE.search(norm) or VERIFY_TEST_DIR_RE.search(norm))


def _discover_test_files_in_dir(abs_dir, git_root, max_files=500):
    found = []
    if not os.path.isdir(abs_dir):
        return found
    for cur_root, dirnames, filenames in os.walk(abs_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in VERIFY_SKIP_DIRS)
        for fname in sorted(filenames):
            full = os.path.join(cur_root, fname)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            rel = _rel_inside_repo(full, git_root)
            if rel and _is_verify_test_file(rel):
                found.append(rel)
                if len(found) >= max_files:
                    return found
    return found


def _resolve_module_to_rel_file(dotted, git_root, known_files=None):
    """Map a Python dotted module/classname (e.g. `tests.test_invoices.Cls`) to a repo-relative `.py` file."""
    parts = [p for p in str(dotted or "").split(".") if p]
    for end in range(len(parts), 0, -1):
        cand_rel = "/".join(parts[:end]) + ".py"
        cand_abs = os.path.join(git_root, cand_rel)
        if os.path.isfile(cand_abs):
            rel = _rel_inside_repo(cand_abs, git_root)
            if rel:
                return rel, parts[end:]
    if parts and known_files:
        mod_base = parts[0] + ".py"
        matches = [f for f in known_files if os.path.basename(f) == mod_base]
        if len(matches) == 1:
            return matches[0], parts[1:]
    return None, parts


def parse_junit_xml(junit_path, git_root=None):
    """Parse a JUnit XML report into structured pass/fail/skipped test case records (stdlib only)."""
    if not junit_path:
        return []
    full = os.path.abspath(os.path.expanduser(junit_path))
    if not os.path.isfile(full):
        raise ValueError(f"--junit file not found: {junit_path}")
    try:
        tree = ET.parse(full)
    except (OSError, ET.ParseError) as err:
        raise ValueError(f"failed to parse --junit XML {junit_path}: {err}")
    root = tree.getroot()
    cases = []
    for tc in root.iter("testcase"):
        name = str(tc.attrib.get("name") or "").strip()
        if not name:
            continue
        classname = str(tc.attrib.get("classname") or "").strip() or None
        raw_file = str(tc.attrib.get("file") or "").strip() or None
        rel_file = None
        if raw_file and git_root:
            cand = raw_file if os.path.isabs(raw_file) else os.path.join(git_root, raw_file)
            rel_file = _rel_inside_repo(cand, git_root) or raw_file.replace("\\", "/").lstrip("./")
        elif raw_file:
            rel_file = raw_file.replace("\\", "/").lstrip("./")
        elif classname and git_root:
            rel_file, _ = _resolve_module_to_rel_file(classname, git_root)
        if tc.find("failure") is not None or tc.find("error") is not None:
            status = "fail"
        elif tc.find("skipped") is not None:
            status = "skipped"
        else:
            status = "pass"
        short_name = name.split("[", 1)[0].strip()
        cases.append({
            "file": rel_file,
            "classname": classname,
            "name": short_name,
            "fullName": name,
            "status": status,
        })
    return cases


def _parse_runner_test_output(output_text, git_root=None, known_files=None):
    """Extract per-test outcomes from verbose unittest/pytest/go/cargo test output."""
    cases = []
    seen = set()

    def _add(rel_file, classname, name, status):
        short_name = str(name or "").split("[", 1)[0].strip()
        if not short_name:
            return
        key = (rel_file or "", classname or "", short_name, status)
        if key in seen:
            return
        seen.add(key)
        cases.append({
            "file": rel_file,
            "classname": classname,
            "name": short_name,
            "status": status,
        })

    def _unittest_outcome_status(outcome):
        if outcome == "ok":
            return "pass"
        if outcome.startswith("skipped") or outcome == "expected failure":
            return "skipped"
        return "fail"

    pending_ut = None
    for raw_line in str(output_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            pending_ut = None
            continue
        if pending_ut is not None:
            dm = UNITTEST_VERBOSE_DOC_RESULT_RE.match(line)
            if dm:
                tname, qual = pending_ut
                pending_ut = None
                rel_file = None
                if git_root:
                    rel_file, _ = _resolve_module_to_rel_file(qual, git_root, known_files=known_files)
                _add(rel_file, qual, tname, _unittest_outcome_status(dm.group(1).strip()))
                continue
            pending_ut = None
        um = UNITTEST_VERBOSE_RE.match(line)
        if um:
            tname, qual, outcome = um.group(1), um.group(2).strip(), um.group(3).strip()
            rel_file = None
            if git_root:
                rel_file, _ = _resolve_module_to_rel_file(qual, git_root, known_files=known_files)
            _add(rel_file, qual, tname, _unittest_outcome_status(outcome))
            continue
        uh = UNITTEST_VERBOSE_HEADER_RE.match(line)
        if uh:
            pending_ut = (uh.group(1), uh.group(2).strip())
            continue
        pm = PYTEST_VERBOSE_RE.match(line)
        if pm:
            fpath, node_tail, outcome = pm.group(1), pm.group(2), pm.group(3)
            rel_file = fpath.replace("\\", "/").lstrip("./")
            if git_root:
                cand = fpath if os.path.isabs(fpath) else os.path.join(git_root, fpath)
                rel_file = _rel_inside_repo(cand, git_root) or rel_file
            leaf = node_tail.split("::")[-1]
            st = "pass" if outcome == "PASSED" else ("skipped" if outcome in ("SKIPPED", "XFAIL") else "fail")
            _add(rel_file, node_tail, leaf, st)
            continue
        gm = GOTEST_VERBOSE_RE.match(line)
        if gm:
            outcome, tname = gm.group(1), gm.group(2)
            st = "pass" if outcome == "PASS" else ("skipped" if outcome == "SKIP" else "fail")
            _add(None, None, tname.split("/", 1)[0], st)
            continue
        cm = CARGOTEST_RE.match(line)
        if cm:
            tname, outcome = cm.group(1), cm.group(2)
            leaf = tname.split("::")[-1]
            st = "pass" if outcome == "ok" else ("skipped" if outcome == "ignored" else "fail")
            _add(None, tname, leaf, st)
    return cases


def _snapshot_file_state(path):
    """Capture `(exists, mtime_ns, size, sha256)` for freshness verification of a generated report file."""
    if not path or os.path.islink(path) or not os.path.isfile(path):
        return None
    try:
        st = os.stat(path)
        with open(path, "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest()
        return {"mtimeNs": st.st_mtime_ns, "size": st.st_size, "sha256": digest}
    except OSError:
        return None


def extract_verify_scope(
    cmd,
    *,
    run_cwd,
    git_root,
    stdout_text="",
    stderr_text="",
    exit_code=0,
    explicit_acs=None,
    junit_path=None,
):
    """Deterministically bind a `qstack verify` invocation to exact AC IDs and observed per-test results.

    Never infers passing test cases purely from CLI arguments or blanket file names without observed
    per-test execution proof (JUnit XML or verbose test-runner output).
    """
    acs = list(explicit_acs or [])
    targeted_files = []
    narrowed = False
    collect_only = False

    cmd_list = [str(tok) for tok in (cmd or [])]
    is_unittest_discover = "unittest" in cmd_list and "discover" in cmd_list
    has_discover_start = False

    idx = 0
    while idx < len(cmd_list):
        tok = cmd_list[idx]
        idx += 1
        if tok in COLLECT_ONLY_FLAGS:
            collect_only = True
            narrowed = True
            continue
        if tok in NARROW_FILTER_FLAGS:
            narrowed = True
            if tok in NARROW_FILTER_VAL_FLAGS and idx < len(cmd_list):
                idx += 1  # skip filter/deselect value so it is never treated as an executed target
            continue
        if any(tok.startswith(pref) and len(tok) > len(pref) for pref in NARROW_FILTER_PREFIXES):
            narrowed = True
            continue
        if is_unittest_discover and tok in ("-s", "--start-directory") and idx < len(cmd_list):
            has_discover_start = True
            start_arg = cmd_list[idx]
            idx += 1
            cand_dir = start_arg if os.path.isabs(start_arg) else os.path.join(run_cwd, start_arg)
            targeted_files.extend(_discover_test_files_in_dir(cand_dir, git_root))
            continue
        if is_unittest_discover and tok in ("-p", "--pattern") and idx < len(cmd_list):
            pat = cmd_list[idx]
            idx += 1
            if pat not in ("test*.py", "test_*.py", "*.py"):
                narrowed = True
            continue
        if tok.startswith("-"):
            continue
        if "::" in tok:
            fpath_part, _node_tail = tok.split("::", 1)
            cand_f = fpath_part if os.path.isabs(fpath_part) else os.path.join(run_cwd, fpath_part)
            if os.path.isfile(cand_f):
                rel_f = _rel_inside_repo(cand_f, git_root)
                if rel_f:
                    targeted_files.append(rel_f)
                    narrowed = True
            continue

        cand_path = tok if os.path.isabs(tok) else os.path.join(run_cwd, tok)
        if os.path.isfile(cand_path):
            rel = _rel_inside_repo(cand_path, git_root)
            if rel and _is_verify_test_file(rel):
                targeted_files.append(rel)
            continue
        if os.path.isdir(cand_path) and tok not in (".", "./"):
            rel_d = _rel_inside_repo(cand_path, git_root)
            if rel_d and rel_d != ".":
                targeted_files.extend(_discover_test_files_in_dir(cand_path, git_root))
            continue

        # Dotted Python unittest selector (e.g. tests.test_invoices or tests.test_invoices.Cls.test_foo).
        if "." in tok and "/" not in tok and "\\" not in tok and "unittest" in cmd_list:
            rel_mod, tail = _resolve_module_to_rel_file(tok, git_root)
            if rel_mod and _is_verify_test_file(rel_mod):
                targeted_files.append(rel_mod)
                if tail:
                    narrowed = True

    if is_unittest_discover and not has_discover_start and not narrowed:
        targeted_files.extend(_discover_test_files_in_dir(run_cwd, git_root))

    unique_files = sorted(set(targeted_files))
    parsed_cases = []
    if junit_path and not collect_only:
        parsed_cases.extend(parse_junit_xml(junit_path, git_root=git_root))
    combined_out = (stdout_text or "") + "\n" + (stderr_text or "")
    zero_tests_ran = bool(collect_only or ZERO_TESTS_RAN_RE.search(combined_out))
    if not collect_only:
        parsed_cases.extend(
            _parse_runner_test_output(
                combined_out,
                git_root=git_root,
                known_files=unique_files,
            )
        )

    # Deduplicate parsed cases, keeping the latest observed status for a given (file, name).
    merged_cases = {}
    for case in parsed_cases:
        ckey = (case.get("file") or "", case.get("name") or "")
        merged_cases[ckey] = case

    passed_tests = [] if zero_tests_ran else [c for c in merged_cases.values() if c["status"] == "pass"]
    failed_tests = [c for c in merged_cases.values() if c["status"] == "fail"]
    skipped_tests = [c for c in merged_cases.values() if c["status"] == "skipped"]

    if passed_tests or failed_tests or skipped_tests:
        scope = "tests"
    elif acs:
        scope = "explicit-ac"
    else:
        scope = "command"

    return {
        "scope": scope,
        "acs": acs,
        "files": unique_files,
        "narrowed": bool(narrowed),
        "zeroTestsRan": zero_tests_ran,
        "tests": passed_tests,
        "failedTests": failed_tests,
        "skippedTests": skipped_tests,
    }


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
    issue_override=None,
    acs=None,
    verification=None,
):
    """Append a single SHA-bound evidence record (with optional stable patch-id & per-AC verification metadata)."""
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

    patch_ctx = compute_patch_context(cfg, resolved_sha, base_ref=base_ref)
    patch_id = patch_ctx["patchId"] if patch_ctx else None
    patch_base = patch_ctx["patchBase"] if patch_ctx else None
    merge_base = patch_ctx["mergeBase"] if patch_ctx else None
    changed_files = patch_ctx["changedFiles"] if patch_ctx else None
    branch = git("branch", "--show-current", cwd=cfg.cwd) or None
    issue = int(issue_override) if issue_override is not None else issue_number_from_branch_name(branch)
    norm_acs = list(acs or [])
    entry = {
        "ts": utc_now_iso(),
        "sha": resolved_sha,
        "patchId": patch_id,
        "patchBase": patch_base,
        "mergeBase": merge_base,
        "changedFiles": changed_files,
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
    if norm_acs:
        entry["acs"] = norm_acs
    if isinstance(verification, dict):
        entry["verification"] = verification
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
        "acs": norm_acs,
    })
    return entry, path


def _command_satisfies_policy(kind, record, verify_commands_map):
    """Return True when `kind` has no command policy or `record['command']` matches a configured regex."""
    patterns = (verify_commands_map or {}).get(kind) or []
    if not patterns:
        return True
    cmd = record.get("command")
    if not isinstance(cmd, str) or not cmd.strip():
        return False
    for pat in patterns:
        if not isinstance(pat, str) or not pat.strip():
            continue
        try:
            if re.search(pat, cmd):
                return True
        except re.error:
            return False
    return False


def merge_evidence_policy(merge_cfg):
    """(required kinds, kinds that must come from `qstack verify`) for a merge.

    With `merge.onlineChecks: false` no CI vouches for the commit, so a test run recorded by `qstack verify`
    always has to, whatever the two lists say.
    """
    required = list(merge_cfg.get("requireEvidence") or [])
    verified = list(merge_cfg.get("requireVerifiedKinds") or [])
    if merge_cfg.get("onlineChecks") is False:
        required += [k for k in ("test",) if k not in required]
        verified += [k for k in ("test",) if k not in verified]
    return required, verified


def check_evidence(
    cfg,
    sha=None,
    required=None,
    base_ref=None,
    allow_patch_id=None,
    verified_kinds=None,
    verify_commands=None,
):
    """Verify each required evidence kind has a clean, latest 'pass' entry bound to `sha`.

    When `allow_patch_id` (defaulting to `merge.carryReviewOnPatchId`) is True, kinds in
    `PATCH_ID_CARRY_KINDS` (`review`) may inherit a clean latest record whose `patchId`
    matches the current commit's stable branch patch-id whenever no exact-SHA record exists
    and the base branch has not diverged across overlapping files or dependency manifests.
    Any kind listed in `verified_kinds` (defaulting to `merge.requireVerifiedKinds`) must
    additionally originate from `qstack verify` (`source == "verify"`), rejecting manual
    self-reported `qstack evidence record` entries. Any kind configured in `verify_commands`
    (defaulting to `merge.verifyCommands`) must match at least one allowed command regex.
    """
    resolved_sha = resolve_sha(cfg, sha)
    merge_cfg = cfg.data.get("merge") or {}
    policy_required, policy_verified = merge_evidence_policy(merge_cfg)
    req_list = list(required) if required is not None else policy_required
    carry_enabled = bool(merge_cfg.get("carryReviewOnPatchId", True)) if allow_patch_id is None else bool(allow_patch_id)
    verified_set = (
        set(verified_kinds)
        if verified_kinds is not None
        else set(policy_verified)
    )
    verify_cmds_map = (
        dict(verify_commands)
        if verify_commands is not None
        else dict(merge_cfg.get("verifyCommands") or {})
    )

    all_records = read_evidence_records(cfg)
    exact_records = [r for r in all_records if sha_matches(r.get("sha"), resolved_sha)]

    need_patch_id = carry_enabled and any(k in PATCH_ID_CARRY_KINDS for k in req_list)
    target_ctx = compute_patch_context(cfg, resolved_sha, base_ref=base_ref) if need_patch_id else None
    target_patch_id = target_ctx["patchId"] if target_ctx else None
    patch_base = target_ctx["patchBase"] if target_ctx else None
    current_repo = (cfg.data.get("repo") or {}).get("slug")

    missing = []
    failed = []
    dirty = []
    unverified = []
    unmatched_command = []
    patch_id_rejected = {}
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
            elif not _command_satisfies_policy(kind, last, verify_cmds_map):
                unmatched_command.append(kind)
            continue

        if carry_enabled and kind in PATCH_ID_CARRY_KINDS and target_patch_id and target_ctx:
            carried = [r for r in all_records if r.get("kind") == kind and r.get("patchId") == target_patch_id]
            eligible = []
            last_reject = None
            for rec in carried:
                rej = _patch_id_carry_rejection(cfg, rec, target_ctx, current_repo)
                if rej is None:
                    eligible.append(rec)
                else:
                    last_reject = rej
            if eligible:
                last = eligible[-1]
                latest[kind] = last
                matched_by[kind] = f"patch-id:{str(last.get('sha') or '')[:12]}"
                if last.get("status") != "pass":
                    failed.append(kind)
                elif last.get("dirty") is True:
                    dirty.append(kind)
                elif kind in verified_set and last.get("source") != "verify":
                    unverified.append(kind)
                elif not _command_satisfies_policy(kind, last, verify_cmds_map):
                    unmatched_command.append(kind)
                continue
            if last_reject:
                patch_id_rejected[kind] = last_reject

        missing.append(kind)
        latest[kind] = None
        matched_by[kind] = None

    return {
        "sha": resolved_sha,
        "patchId": target_patch_id,
        "patchBase": patch_base,
        "mergeBase": target_ctx["mergeBase"] if target_ctx else None,
        "carryReviewOnPatchId": carry_enabled,
        "required": req_list,
        "requireVerifiedKinds": sorted(verified_set),
        "verifyCommands": verify_cmds_map,
        "ok": not missing and not failed and not dirty and not unverified and not unmatched_command,
        "missing": missing,
        "failed": failed,
        "dirty": dirty,
        "unverified": unverified,
        "unmatchedCommand": unmatched_command,
        "patchIdRejected": patch_id_rejected,
        "latest": latest,
        "matchedBy": matched_by,
    }


def _parse_require_list(require_args, cfg):
    if not require_args:
        return merge_evidence_policy(cfg.data.get("merge") or {})[0]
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
    p_rec.add_argument("--issue", help="explicit GitHub issue number (default: parsed from branch name)")
    p_rec.add_argument("--ac", action="append", default=None, help="comma-separated AC IDs (e.g. AC-01,AC-02)")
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
            issue_num = parse_positive_int(ns.issue, "issue") if ns.issue else None
            ac_ids = parse_ac_ids(ns.ac)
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
                issue_override=issue_num,
                acs=ac_ids,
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
                configured_vk = merge_evidence_policy(cfg.data.get("merge") or {})[1]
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
                    if result.get("unmatchedCommand"):
                        problems.append("command does not match merge.verifyCommands: " + ", ".join(result["unmatchedCommand"]))
                    if result.get("patchIdRejected"):
                        rej_parts = [f"{k}: {why}" for k, why in result["patchIdRejected"].items()]
                        problems.append("patch-id carry rejected (" + "; ".join(rej_parts) + ")")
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
    """Run a verification command and record SHA-bound evidence with real exitCode, durationMs, and per-AC/test scope."""
    parser = argparse.ArgumentParser(prog="qstack verify", allow_abbrev=False)
    parser.add_argument("--kind", required=True, help="evidence kind (test, build, verify, ...)")
    parser.add_argument("--cwd", help="working directory for the command (default: current directory)")
    parser.add_argument("--issue", help="explicit GitHub issue number (default: parsed from branch name)")
    parser.add_argument("--ac", action="append", default=None, help="comma-separated AC IDs verified by this command (e.g. AC-01,AC-02)")
    parser.add_argument("--junit", help="optional JUnit XML report path written by the test command for per-test proof")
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
        print("usage: qstack verify --kind <kind> [--cwd DIR] [--issue N] [--ac AC-01] [--junit PATH] [--allow-dirty] [--summary TEXT] [--json] -- <cmd...>", file=sys.stderr)
        return 2
    if not KIND_RE.fullmatch(str(ns.kind or "").strip()):
        print(f"qstack: invalid --kind {ns.kind!r}: must match ^[a-z0-9][a-z0-9_-]*$", file=sys.stderr)
        return 2
    try:
        issue_override = parse_positive_int(ns.issue, "issue") if ns.issue else None
        explicit_acs = parse_ac_ids(ns.ac)
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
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
    head_before_raw = git("rev-parse", "--verify", "HEAD", cwd=git_root)
    if head_before_raw is None:
        print("qstack: cannot verify on an unborn HEAD; create an initial commit first", file=sys.stderr)
        return 2
    head_before = head_before_raw.lower()

    target_cfg.emit_warnings()
    dirty_before = is_working_tree_dirty(git_root)
    if dirty_before and not ns.allow_dirty:
        print(
            "qstack: working tree has uncommitted changes; commit first or pass --allow-dirty "
            "(dirty records do not satisfy merge-watch)",
            file=sys.stderr,
        )
        return 2

    junit_resolved = None
    junit_before = None
    if ns.junit:
        raw_j = os.path.expanduser(ns.junit)
        junit_resolved = os.path.abspath(raw_j if os.path.isabs(raw_j) else os.path.join(run_cwd, raw_j))
        if os.path.islink(junit_resolved):
            print(f"qstack: --junit path must not be a symlink: {ns.junit}", file=sys.stderr)
            return 2
        junit_before = _snapshot_file_state(junit_resolved)

    cmd_str = shlex.join(cmd)
    wall_started_ns = time.time_ns()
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

    head_after_raw = git("rev-parse", "--verify", "HEAD", cwd=git_root)
    head_after = head_after_raw.lower() if head_after_raw else None
    head_moved = head_after != head_before

    dirty_after = is_working_tree_dirty(git_root)
    dirty = dirty_before or dirty_after or head_moved

    junit_for_parse = None
    junit_missing_on_fail = False
    if junit_resolved:
        if os.path.islink(junit_resolved):
            print(f"qstack: --junit path must not be a symlink: {ns.junit}", file=sys.stderr)
            return 2
        junit_after = _snapshot_file_state(junit_resolved)
        if junit_after is None:
            if exit_code != 0:
                junit_missing_on_fail = True
            else:
                print(f"qstack: --junit file not found after command succeeded: {ns.junit}", file=sys.stderr)
                return 2
        else:
            # Verify the JUnit XML was actually created or modified during this command run (reject stale/pre-written XML).
            updated_during_run = (
                (junit_before is None and junit_after["mtimeNs"] >= wall_started_ns - 50_000_000)
                or (junit_before is not None and (
                    junit_after["mtimeNs"] > junit_before["mtimeNs"]
                    or junit_after["sha256"] != junit_before["sha256"]
                ))
            )
            if not updated_during_run:
                print(
                    f"qstack: --junit file was not written during this verify run (stale/pre-existing): {ns.junit}",
                    file=sys.stderr,
                )
                return 2
            junit_for_parse = junit_resolved
    try:
        verify_scope = extract_verify_scope(
            cmd,
            run_cwd=run_cwd,
            git_root=git_root,
            stdout_text=stdout_text,
            stderr_text=stderr_text,
            exit_code=exit_code,
            explicit_acs=explicit_acs,
            junit_path=junit_for_parse,
        )
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2
    if junit_missing_on_fail:
        verify_scope["junitMissing"] = True

    zero_tests_fail = bool(verify_scope.get("zeroTestsRan")) and str(ns.kind or "").strip() == "test"
    status = "fail" if (head_moved or zero_tests_fail) else ("pass" if exit_code == 0 else "fail")
    if ns.summary and ns.summary.strip():
        summary = ns.summary.strip()
    else:
        shown_cmd = cmd_str if len(cmd_str) <= 120 else cmd_str[:117] + "..."
        summary = f"{shown_cmd} -> exit {exit_code} ({duration_ms}ms)"
    if head_moved:
        summary = f"HEAD moved during verify ({head_before[:12]} -> {(head_after or 'none')[:12]}): {summary}"
    elif zero_tests_fail:
        summary = f"0 tests executed: {summary}"

    entry, path = record_evidence(
        target_cfg,
        kind=ns.kind,
        summary=summary,
        sha=head_before,
        status=status,
        command=cmd_str,
        source="verify",
        allow_dirty=(ns.allow_dirty or dirty_after or head_moved),
        exit_code=exit_code,
        duration_ms=duration_ms,
        dirty_override=dirty,
        issue_override=issue_override,
        acs=explicit_acs,
        verification=verify_scope,
    )

    dirtied_during_run = dirty_after and not dirty_before and not ns.allow_dirty
    if head_moved:
        print(
            f"qstack: error: HEAD moved during verify ({head_before[:12]} -> {(head_after or 'none')[:12]}); "
            f"recorded fail evidence for {head_before[:12]} (excluded from merge-watch)",
            file=sys.stderr,
        )
    elif zero_tests_fail:
        print(
            "qstack: error: test command executed 0 tests; recorded fail evidence",
            file=sys.stderr,
        )
    elif dirtied_during_run:
        print(
            "qstack: warning: verification command modified the working tree; recorded with dirty=true (excluded from merge-watch)",
            file=sys.stderr,
        )
    effective_exit = 1 if ((head_moved or dirtied_during_run or zero_tests_fail) and exit_code == 0) else exit_code

    if ns.as_json:
        json.dump({
            "entry": entry,
            "file": path,
            "exitCode": exit_code,
            "effectiveExitCode": effective_exit,
            "durationMs": duration_ms,
            "dirty": dirty,
            "headBefore": head_before,
            "headAfter": head_after,
            "headMoved": head_moved,
            "stdout": stdout_text,
            "stderr": stderr_text,
        }, sys.stdout, indent=2, ensure_ascii=False)
        print()
    else:
        dirty_tag = " [dirty]" if dirty else ""
        print(f"Verified {entry['kind']} ({entry['status']}{dirty_tag}) for {entry['sha'][:12]} in {duration_ms}ms")
    return effective_exit
