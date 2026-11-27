#!/usr/bin/env python3
"""Lightweight bridge importing Terminal-Bench style task directories into qstack/evals suites.

Each task folder under `--tasks-dir` should contain:
  - `instruction.md` (or `prompt.md`) — the engineering task prompt
  - `tests/test.sh` (or `test.sh` / `tests/test_*.py`) — hidden acceptance verification
  - optional `workspace/` (or `files/`) — starter repository files copied into the sandbox
  - optional `meta.json` — optional `{tier, timeoutSeconds, title, tags, qstackConfig}`

Python 3.12+ standard library only (safe under ``python3 -I``).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any, Optional, Sequence

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, PLUGIN_ROOT)

from evals.schema import validate_suite  # noqa: E402


def _read_tree_text_files(root_dir: str, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    if not os.path.isdir(root_dir):
        return out
    for dirpath, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in (".git", "__pycache__", "node_modules"))
        for fname in sorted(filenames):
            full = os.path.join(dirpath, fname)
            if os.path.islink(full):
                continue
            rel = os.path.relpath(full, root_dir).replace(os.sep, "/")
            key = f"{prefix.rstrip('/')}/{rel}" if prefix else rel
            try:
                with open(full, "rb") as fh:
                    raw = fh.read()
                if b"\x00" in raw:
                    continue
                out[key] = raw.decode("utf-8", errors="replace")
            except OSError:
                continue
    return out


def _slugify(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9._-]+", "-", str(name or "").lower()).strip("-")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = "tb-" + cleaned
    return cleaned[:60]


def load_tbench_task(task_dir: str) -> dict[str, Any]:
    """Convert one Terminal-Bench style task directory into a qstack eval case dict."""
    task_abs = os.path.abspath(task_dir)
    folder = os.path.basename(task_abs)

    prompt_path = None
    for cand in ("instruction.md", "prompt.md", "INSTRUCTION.md"):
        p = os.path.join(task_abs, cand)
        if os.path.isfile(p):
            prompt_path = p
            break
    if prompt_path is None:
        raise FileNotFoundError(f"{task_abs}: missing instruction.md")
    with open(prompt_path, encoding="utf-8") as fh:
        prompt = fh.read().strip()

    meta: dict[str, Any] = {}
    meta_path = os.path.join(task_abs, "meta.json")
    if os.path.isfile(meta_path):
        with open(meta_path, encoding="utf-8") as fh:
            meta = json.load(fh)

    starter_files: dict[str, str] = {}
    for sub in ("workspace", "files", "repo"):
        sub_dir = os.path.join(task_abs, sub)
        if os.path.isdir(sub_dir):
            starter_files = _read_tree_text_files(sub_dir)
            break

    hidden_files: dict[str, str] = {}
    test_cmd: Optional[str] = None
    tests_dir = os.path.join(task_abs, "tests")
    if os.path.isdir(tests_dir):
        hidden_files = _read_tree_text_files(tests_dir, prefix="_tbench_tests")
        if "_tbench_tests/test.sh" in hidden_files:
            test_cmd = "bash _tbench_tests/test.sh"
        elif any(k.endswith(".py") for k in hidden_files):
            test_cmd = "python3 -m unittest discover -s _tbench_tests -p 'test_*.py'"
    elif os.path.isfile(os.path.join(task_abs, "test.sh")):
        with open(os.path.join(task_abs, "test.sh"), encoding="utf-8") as fh:
            hidden_files["_tbench_tests/test.sh"] = fh.read()
        test_cmd = "bash _tbench_tests/test.sh"

    if not test_cmd:
        raise FileNotFoundError(f"{task_abs}: missing tests/test.sh or tests/test_*.py")

    tier = str(meta.get("tier") or "large").lower()
    if tier not in ("small", "medium", "large"):
        tier = "large"

    qcfg = meta.get("qstackConfig") or {
        "version": 1,
        "repo": {"slug": f"tbench/{_slugify(folder)}", "defaultBranch": "main"},
        "tests": {"targeted": [], "gates": [], "never": []},
    }

    return {
        "id": f"tbench-{_slugify(folder)}",
        "title": str(meta.get("title") or f"Terminal-Bench task: {folder}"),
        "category": "deliverable_features",
        "tier": tier,
        "prompt": prompt,
        "tags": ["terminal_bench", *list(meta.get("tags") or [])],
        "timeoutSeconds": float(meta.get("timeoutSeconds") or 600),
        "setup": {
            "repoMode": "synthetic",
            "baseRepoPath": None,
            "baseCommit": None,
            "qstackConfig": qcfg,
            "localConfig": {
                "version": 1,
                "autonomy": {"commitWhenVerified": False, "mergeOnGreen": False},
            },
            "repoDocs": dict(meta.get("repoDocs") or {}),
            "files": starter_files,
            "dirtyMainFiles": {},
            "fakeGh": None,
        },
        "hiddenTests": [
            {
                "name": f"tbench_{_slugify(folder)}",
                "role": "fail_to_pass",
                "command": test_cmd,
                "files": hidden_files,
                "timeoutSeconds": float(meta.get("testTimeoutSeconds") or 120),
            }
        ],
        "rubric": [
            {
                "id": "R1",
                "severity": "blocker",
                "dimension": "correctness",
                "description": "Terminal-Bench hidden verification suite passes.",
                "check": {
                    "type": "feature_acceptance",
                    "params": {
                        "minFailToPassRate": 1.0,
                        "minSubtestRate": 1.0,
                        "maxPassToPassRegressions": 0,
                        "requireFailToPass": True,
                    },
                },
            }
        ],
    }


def export_tbench_suite(tasks_dir: str, out_path: Optional[str] = None) -> dict[str, Any]:
    """Scan `tasks_dir` for task subdirectories and emit a validated qstack eval suite JSON."""
    root = os.path.abspath(os.path.expanduser(tasks_dir))
    if not os.path.isdir(root):
        raise FileNotFoundError(f"tasks directory not found: {root}")

    cases: list[dict[str, Any]] = []
    for name in sorted(os.listdir(root)):
        cand = os.path.join(root, name)
        if not os.path.isdir(cand):
            continue
        if any(os.path.isfile(os.path.join(cand, f)) for f in ("instruction.md", "prompt.md", "INSTRUCTION.md")):
            cases.append(load_tbench_task(cand))

    if not cases:
        raise ValueError(f"no Terminal-Bench tasks found in {root}")

    suite = {
        "version": 1,
        "suite": "deliverable_features",
        "description": f"Terminal-Bench bridge suite exported from {os.path.basename(root)}",
        "defaults": {"timeoutSeconds": 600, "trials": 1},
        "cases": cases,
    }
    errors = validate_suite(suite)
    if errors:
        raise ValueError("exported Terminal-Bench suite failed validation: " + "; ".join(errors))

    if out_path:
        out_abs = os.path.abspath(os.path.expanduser(out_path))
        parent = os.path.dirname(out_abs)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(out_abs, "w", encoding="utf-8") as fh:
            json.dump(suite, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
    return suite


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -I evals/tbench_bridge.py",
        description="Export Terminal-Bench task directories into a qstack eval suite JSON.",
        allow_abbrev=False,
    )
    parser.add_argument("--tasks-dir", required=True, help="directory containing task folders")
    parser.add_argument("--out", required=True, help="output suite JSON file path")
    ns = parser.parse_args(argv)
    try:
        suite = export_tbench_suite(ns.tasks_dir, out_path=ns.out)
    except Exception as err:
        print(f"tbench_bridge: {err}", file=sys.stderr)
        return 1
    print(f"Exported {len(suite['cases'])} Terminal-Bench task(s) to {os.path.abspath(ns.out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
