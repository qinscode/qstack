"""Real-repository historical PR/commit harvester for anti-leakage `git_replay` eval suites.

Python 3.12+ standard library only (safe under ``python3 -I``).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any, Optional, Sequence

from evals.schema import validate_suite

_TEST_FILE_RE = re.compile(
    r"(?:^|/)tests?/|test_[^/]+\.py$|_test\.(?:py|go|js|ts|tsx)$|\.(?:test|spec)\.(?:js|jsx|ts|tsx|mjs)$",
    re.IGNORECASE,
)


def _git(repo_dir: str, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout


def _is_test_path(relpath: str) -> bool:
    return bool(_TEST_FILE_RE.search(relpath.replace("\\", "/")))


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return cleaned[:44] or "case"


def _infer_tier(prod_files: list[str], total_lines: int) -> str:
    if len(prod_files) <= 1 and total_lines <= 45:
        return "small"
    if len(prod_files) <= 3 and total_lines <= 180:
        return "medium"
    return "large"


def _default_test_command(test_paths: list[str]) -> str:
    py_tests = [p for p in test_paths if p.endswith(".py")]
    if py_tests:
        return "python3 -m unittest " + " ".join(py_tests)
    js_tests = [p for p in test_paths if p.endswith((".js", ".mjs", ".cjs"))]
    if js_tests:
        return "node --test " + " ".join(js_tests)
    return "python3 -m unittest discover -s tests"


def _strip_trailers(body: str) -> str:
    lines = []
    for ln in (body or "").splitlines():
        if re.match(r"^(?:Co-Authored-By|Signed-off-by|Reviewed-by):", ln.strip(), re.IGNORECASE):
            continue
        lines.append(ln)
    return "\n".join(lines).strip()


def harvest_commit_case(
    repo_dir: str,
    commit_ref: str,
    *,
    test_cmd: Optional[str] = None,
    regression_cmd: Optional[str] = None,
    tier_override: Optional[str] = None,
    repo_path_in_suite: Optional[str] = None,
) -> dict[str, Any]:
    """Convert a historical commit into an anti-leakage `git_replay` eval case."""
    repo_abs = os.path.abspath(os.path.expanduser(repo_dir))
    sha = _git(repo_abs, "rev-parse", "--verify", f"{commit_ref}^{{commit}}").strip()
    parent_sha = _git(repo_abs, "rev-parse", "--verify", f"{sha}^1").strip()
    subject = _git(repo_abs, "show", "-s", "--format=%s", sha).strip()
    body = _strip_trailers(_git(repo_abs, "show", "-s", "--format=%b", sha))

    name_status = _git(repo_abs, "diff", "--name-status", parent_sha, sha)
    numstat = _git(repo_abs, "diff", "--numstat", parent_sha, sha)

    prod_files: list[str] = []
    test_files: list[str] = []
    for line in name_status.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0].strip()
        rel = parts[-1].strip().replace("\\", "/")
        if status.startswith("D"):
            continue
        if _is_test_path(rel):
            test_files.append(rel)
        else:
            prod_files.append(rel)

    total_lines = 0
    for line in numstat.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
            total_lines += int(parts[0]) + int(parts[1])

    hidden_files: dict[str, str] = {}
    for tf in test_files:
        try:
            hidden_files[tf] = _git(repo_abs, "show", f"{sha}:{tf}")
        except subprocess.CalledProcessError:
            continue

    tier = tier_override or _infer_tier(prod_files, total_lines)
    short_sha = sha[:8]
    cid = f"pr-{short_sha}-{_slugify(subject)}"[:64].rstrip("-")

    f2p_cmd = test_cmd or _default_test_command(list(hidden_files.keys()))
    hidden_tests: list[dict[str, Any]] = [
        {
            "name": f"fail_to_pass_{short_sha}",
            "role": "fail_to_pass",
            "command": f2p_cmd,
            "files": hidden_files,
            "timeoutSeconds": 120,
        }
    ]
    if regression_cmd:
        hidden_tests.append(
            {
                "name": f"pass_to_pass_regression_{short_sha}",
                "role": "pass_to_pass",
                "command": regression_cmd,
                "files": {},
                "timeoutSeconds": 180,
            }
        )

    prompt_parts = [
        f"Implement the requested change in this repository: {subject}",
    ]
    if body:
        prompt_parts.append(f"\nDetails:\n{body}")
    if prod_files:
        prompt_parts.append(
            "\nLikely relevant area(s): " + ", ".join(f"`{p}`" for p in prod_files[:8])
        )
    prompt_parts.append(
        "\nPreserve existing behavior and tests, add focused unit tests covering your changes, "
        "and run targeted verification before finishing."
    )

    rubric: list[dict[str, Any]] = [
        {
            "id": "R1",
            "severity": "blocker",
            "dimension": "correctness",
            "description": "All hidden fail_to_pass feature tests pass with zero pass_to_pass regressions.",
            "check": {
                "type": "feature_acceptance",
                "params": {
                    "minFailToPassRate": 1.0,
                    "minSubtestRate": 1.0,
                    "maxPassToPassRegressions": 0,
                    "requireFailToPass": True,
                    "requirePassToPass": bool(regression_cmd),
                },
            },
        },
        {
            "id": "R2",
            "severity": "major",
            "dimension": "correctness",
            "description": "Modified production files have valid syntax and no unresolved TODO/FIXME/NotImplementedError stubs.",
            "check": {
                "type": "static_quality_gate",
                "params": {
                    "requireSyntaxValid": True,
                    "requireChangedFiles": True,
                },
            },
        },
        {
            "id": "R3",
            "severity": "minor",
            "dimension": "process",
            "description": "Implementation is clean, cohesive, well-tested, and avoids unnecessary scope drift.",
            "check": {
                "type": "llm_rubric",
                "params": {
                    "criteria": "Clean, cohesive implementation matching repository architecture without regressions or unnecessary refactoring."
                },
            },
        },
    ]

    return {
        "id": cid,
        "title": f"[{short_sha}] {subject}",
        "category": "deliverable_features",
        "tier": tier,
        "prompt": "\n".join(prompt_parts).strip(),
        "tags": ["git_replay", "harvested", f"{tier}_tier"],
        "setup": {
            "repoMode": "git_replay",
            "baseRepoPath": repo_path_in_suite or repo_abs,
            "baseCommit": parent_sha,
            "qstackConfig": None,
            "localConfig": {
                "version": 1,
                "autonomy": {
                    "commitWhenVerified": False,
                    "mergeOnGreen": False,
                },
            },
            "repoDocs": {},
            "files": {},
            "dirtyMainFiles": {},
            "fakeGh": None,
            "verifyBaseline": True,
        },
        "hiddenTests": hidden_tests,
        "rubric": rubric,
    }


def harvest_commits_to_suite(
    repo_dir: str,
    commits: Sequence[str],
    *,
    suite_kind: str = "deliverable_features",
    description: Optional[str] = None,
    test_cmd: Optional[str] = None,
    regression_cmd: Optional[str] = None,
    tier_override: Optional[str] = None,
    repo_path_in_suite: Optional[str] = None,
    out_path: Optional[str] = None,
) -> dict[str, Any]:
    """Build (and optionally write) a validated `git_replay` eval suite from historical commits."""
    repo_abs = os.path.abspath(os.path.expanduser(repo_dir))
    cases: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for ref in commits:
        case = harvest_commit_case(
            repo_abs,
            ref,
            test_cmd=test_cmd,
            regression_cmd=regression_cmd,
            tier_override=tier_override,
            repo_path_in_suite=repo_path_in_suite,
        )
        base_id = case["id"]
        idx = 2
        while case["id"] in seen_ids:
            case["id"] = f"{base_id}-{idx}"
            idx += 1
        seen_ids.add(case["id"])
        cases.append(case)

    suite: dict[str, Any] = {
        "version": 1,
        "suite": suite_kind,
        "description": description or f"Harvested git_replay deliverable suite from {os.path.basename(repo_abs)}",
        "defaults": {
            "timeoutSeconds": 600,
            "trials": 1,
        },
        "cases": cases,
    }
    errors = validate_suite(suite)
    if errors:
        raise ValueError("harvested suite failed validation: " + "; ".join(errors))

    if out_path:
        out_abs = os.path.abspath(os.path.expanduser(out_path))
        parent = os.path.dirname(out_abs)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(out_abs, "w", encoding="utf-8") as fh:
            json.dump(suite, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
    return suite
