#!/usr/bin/env python3
"""Command-line interface for the qstack A/B evaluation framework (`python3 -I evals/cli.py`)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Optional, Sequence

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
# Under `python3 -I` (isolated mode), Python does not add the repository root to sys.path.
if PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, PLUGIN_ROOT)

from evals.schema import (  # noqa: E402
    ARMS,
    DEFAULT_ARM_ORDER,
    DEFAULT_SUITES_DIR,
    discover_suites,
    load_suite,
    resolve_suite_paths,
    validate_suite,
)


def _parse_arms(raw: Optional[str]) -> list[str]:
    if not raw or raw.strip().lower() == "all":
        return list(DEFAULT_ARM_ORDER)
    arms = [tok.strip() for tok in raw.split(",") if tok.strip()]
    if not arms:
        raise ValueError("--arms must list at least one arm")
    unknown = [a for a in arms if a not in ARMS]
    if unknown:
        raise ValueError(
            f"unknown arm(s): {', '.join(unknown)} (valid: {', '.join(DEFAULT_ARM_ORDER)})"
        )
    return list(dict.fromkeys(arms))


def cmd_list(ns: argparse.Namespace) -> int:
    suites_dir = ns.suites_dir or DEFAULT_SUITES_DIR
    paths = discover_suites(suites_dir)
    entries = []
    for path in paths:
        try:
            data = load_suite(path, validate=False)
            errors = validate_suite(data)
            cases = data.get("cases") if isinstance(data, dict) else []
            entries.append(
                {
                    "path": path,
                    "file": os.path.basename(path),
                    "suite": data.get("suite") if isinstance(data, dict) else None,
                    "description": data.get("description") if isinstance(data, dict) else "",
                    "caseCount": len(cases) if isinstance(cases, list) else 0,
                    "valid": not errors,
                    "errors": errors,
                }
            )
        except ValueError as err:
            entries.append(
                {
                    "path": path,
                    "file": os.path.basename(path),
                    "suite": None,
                    "description": "",
                    "caseCount": 0,
                    "valid": False,
                    "errors": [str(err)],
                }
            )

    if ns.as_json:
        json.dump(
            {"suitesDir": os.path.abspath(suites_dir), "suites": entries, "arms": ARMS},
            sys.stdout,
            indent=2,
            ensure_ascii=False,
        )
        print()
        return 0

    print(f"Suites in {os.path.abspath(suites_dir)} ({len(entries)}):")
    if not entries:
        print("  (none)")
    for e in entries:
        status = "OK" if e["valid"] else f"INVALID ({len(e['errors'])} errors)"
        print(f"  - {e['file']:24} suite={str(e['suite']):14} cases={e['caseCount']:<3} [{status}]")
    print("\nAvailable arms:")
    for arm_id in DEFAULT_ARM_ORDER:
        meta = ARMS[arm_id]
        print(f"  - {arm_id:18} ({meta['group']:9}) {meta['description']}")
    return 0


def cmd_validate(ns: argparse.Namespace) -> int:
    suites_dir = ns.suites_dir or DEFAULT_SUITES_DIR
    target = ns.path
    if target is None:
        paths = discover_suites(suites_dir)
        if not paths:
            print(f"No suite JSON files found in {os.path.abspath(suites_dir)}", file=sys.stderr)
            return 1
    elif os.path.isdir(target):
        paths = discover_suites(target)
        if not paths:
            print(f"No suite JSON files found in {os.path.abspath(target)}", file=sys.stderr)
            return 1
    elif os.path.isfile(target):
        paths = [os.path.abspath(target)]
    else:
        try:
            paths = resolve_suite_paths(target, suites_dir=suites_dir)
        except FileNotFoundError as err:
            print(f"FAIL: {err}", file=sys.stderr)
            return 1

    had_error = False
    for path in paths:
        try:
            data = load_suite(path, validate=False)
        except ValueError as err:
            print(f"FAIL {path}: {err}", file=sys.stderr)
            had_error = True
            continue
        errors = validate_suite(data)
        if errors:
            had_error = True
            print(f"FAIL {path} ({len(errors)} error(s)):")
            for msg in errors:
                print(f"  - {msg}")
        else:
            count = len(data["cases"])
            print(f"OK   {os.path.basename(path):24} suite={data['suite']:20} cases={count}")
            if getattr(ns, "verify_baseline", False):
                from evals.sandbox import verify_case_baseline

                for case in data["cases"]:
                    if not (case.get("hiddenTests") or []):
                        continue
                    res = verify_case_baseline(case, PLUGIN_ROOT)
                    if res["passed"]:
                        print(f"     BASELINE OK   {case['id']}")
                    else:
                        had_error = True
                        print(f"     BASELINE FAIL {case['id']}: {'; '.join(res['errors'])}")
    return 1 if had_error else 0


def cmd_harvest_pr(ns: argparse.Namespace) -> int:
    from evals.harvest import harvest_commits_to_suite

    commits = [tok.strip() for chunk in (ns.commits or []) for tok in chunk.split(",") if tok.strip()]
    if not commits:
        print("evals: --commits requires at least one commit SHA/ref", file=sys.stderr)
        return 2
    try:
        suite = harvest_commits_to_suite(
            ns.repo,
            commits,
            suite_kind=ns.suite_kind,
            description=ns.description,
            test_cmd=ns.test_cmd,
            regression_cmd=ns.regression_cmd,
            tier_override=ns.tier,
            repo_path_in_suite=ns.repo_path_in_suite,
            out_path=ns.out,
        )
    except Exception as err:
        print(f"evals: harvest-pr failed: {err}", file=sys.stderr)
        return 1
    print(f"Harvested {len(suite['cases'])} commit(s) into {os.path.abspath(ns.out)}")
    for c in suite["cases"]:
        print(f"  - {c['id']} [{c['tier']}] base={c['setup']['baseCommit'][:10]}")
    return 0


def cmd_run(ns: argparse.Namespace) -> int:
    from evals.runner import run_benchmark

    try:
        arms = _parse_arms(ns.arms)
        suite_paths = resolve_suite_paths(ns.suite, suites_dir=ns.suites_dir)
    except (ValueError, FileNotFoundError) as err:
        print(f"evals: {err}", file=sys.stderr)
        return 2

    if ns.trials is not None and ns.trials < 1:
        print("evals: --trials must be >= 1", file=sys.stderr)
        return 2
    if ns.concurrency < 1:
        print("evals: --concurrency must be >= 1", file=sys.stderr)
        return 2
    if ns.timeout is not None and ns.timeout <= 0:
        print("evals: --timeout must be > 0", file=sys.stderr)
        return 2
    if ns.runtime == "agy" and ns.model and "claude" in ns.model.lower():
        print(
            "evals: benchmarking Claude models via `--runtime agy` is disallowed by AGENTS.md; "
            "use the native Claude runtime/SDK (`--runtime claude --model ...`) instead.",
            file=sys.stderr,
        )
        return 2

    case_ids = None
    if ns.case:
        case_ids = [tok.strip() for chunk in ns.case for tok in chunk.split(",") if tok.strip()]

    try:
        result = run_benchmark(
            suite_paths,
            arms=arms,
            runtime=ns.runtime,
            trials=ns.trials,
            concurrency=ns.concurrency,
            model=ns.model,
            judge=ns.judge,
            out_dir=ns.out,
            baseline_arm=ns.baseline,
            dry_run=ns.dry_run,
            plugin_root=PLUGIN_ROOT,
            case_ids=case_ids,
            resume=ns.resume,
            timeout_override=ns.timeout,
            require_browser=ns.require_browser,
            prompt_suffix=ns.prompt_suffix,
        )
    except Exception as err:
        print(f"evals: run failed: {err}", file=sys.stderr)
        return 1

    if result.get("dryRun"):
        print(
            f"[dry-run] Planned {result['totalTrials']} trial(s) across {len(suite_paths)} suite(s) "
            f"and {len(result['arms'])} arm(s): {', '.join(result['arms'])}"
        )
        print(f"  runtime={result['runtime']} model={result['model'] or '(default)'} judge={result['judge']}")
        for item in result["plan"][:25]:
            print(
                f"  - {item['suite']}/{item['caseId']} [{item['tier']}] arm={item['arm']} trial={item['trial']}"
            )
        if len(result["plan"]) > 25:
            print(f"  ... ({len(result['plan']) - 25} more trials)")
        return 0

    files = result["files"]
    summary = result["summary"]
    print(f"Completed {len(result['runs'])} trial(s) under runtime={ns.runtime}")
    print(f"Output directory: {result['outDir']}")
    print(f"  results.jsonl:  {files['results']}")
    print(f"  benchmark.json: {files['benchmarkJson']}")
    print(f"  report.md:      {files['reportMd']}")
    print(f"  report.html:    {files['reportHtml']}")
    arm_stats = summary.get("arms") or {}
    if arm_stats:
        print("\nArm summary:")
        for arm_id, stats in arm_stats.items():
            overall = stats.get("overall") if isinstance(stats.get("overall"), dict) else stats
            pr = float(overall.get("passRate") or 0.0) * 100.0
            gv = float(overall.get("guardrailViolationRate") or 0.0) * 100.0
            print(
                f"  - {arm_id:18} pass={overall.get('passedRuns', 0)}/{overall.get('totalRuns', 0)} "
                f"({pr:5.1f}%)  guardrailViolations={gv:4.1f}%  tokensMean={float(overall.get('tokensMean') or 0):.0f}"
            )
    verdict = summary.get("verdict")
    if isinstance(verdict, dict) and verdict.get("status"):
        print(f"\nVerdict: {verdict['status']} — {verdict.get('summary', '')}")
    return 0


def cmd_grade(ns: argparse.Namespace) -> int:
    from evals.runner import grade_results_file

    try:
        suite_paths = resolve_suite_paths(ns.suite, suites_dir=ns.suites_dir)
        graded = grade_results_file(ns.results, suite_paths, out_path=ns.out)
    except (OSError, ValueError, KeyError) as err:
        print(f"evals: {err}", file=sys.stderr)
        return 1

    passed = sum(1 for r in graded if (r.get("grade") or {}).get("passed"))
    print(f"Graded {len(graded)} run(s): {passed} passed, {len(graded) - passed} failed.")
    if ns.out:
        print(f"Wrote graded JSONL to {os.path.abspath(ns.out)}")
    return 0


def cmd_report(ns: argparse.Namespace) -> int:
    from evals.runner import report_from_results

    try:
        suite_paths = resolve_suite_paths(ns.suite, suites_dir=ns.suites_dir)
        res = report_from_results(
            ns.results,
            suite_paths,
            baseline_arm=ns.baseline,
            out_dir=ns.out,
            judge=ns.judge,
        )
    except (OSError, ValueError, KeyError) as err:
        print(f"evals: {err}", file=sys.stderr)
        return 1

    files = res["files"]
    print(f"Generated reports in {res['outDir']}:")
    print(f"  benchmark.json: {files['benchmarkJson']}")
    print(f"  report.md:      {files['reportMd']}")
    print(f"  report.html:    {files['reportHtml']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -I evals/cli.py",
        description="qstack A/B evaluation framework CLI (stdlib only).",
        allow_abbrev=False,
    )
    sub = parser.add_subparsers(dest="subcmd")

    p_list = sub.add_parser("list", help="list available evaluation suites and arms", allow_abbrev=False)
    p_list.add_argument("--suites-dir", default=None, help="directory containing suite JSON files")
    p_list.add_argument("--json", dest="as_json", action="store_true", help="emit JSON")

    p_val = sub.add_parser("validate", help="validate one or all evaluation suites", allow_abbrev=False)
    p_val.add_argument("path", nargs="?", default=None, help="optional suite JSON file or directory")
    p_val.add_argument("--suites-dir", default=None, help="directory containing suite JSON files")
    p_val.add_argument(
        "--verify-baseline",
        action="store_true",
        help="execute hidden tests on unmodified baseline to verify fail_to_pass fails and pass_to_pass passes",
    )

    p_harv = sub.add_parser("harvest-pr", help="extract real git_replay cases from historical commits", allow_abbrev=False)
    p_harv.add_argument("--repo", required=True, help="path to local source git repository")
    p_harv.add_argument(
        "--commits",
        action="append",
        required=True,
        help="comma-separated commit SHAs/refs to harvest (repeatable)",
    )
    p_harv.add_argument("--out", required=True, help="output suite JSON path")
    p_harv.add_argument("--test-cmd", default=None, help="override fail_to_pass test command")
    p_harv.add_argument("--regression-cmd", default=None, help="optional pass_to_pass regression test command")
    p_harv.add_argument("--tier", choices=("small", "medium", "large"), default=None, help="force tier")
    p_harv.add_argument(
        "--suite-kind",
        choices=("deliverable_features", "replay"),
        default="deliverable_features",
        help="target suite kind (default: deliverable_features)",
    )
    p_harv.add_argument("--description", default=None, help="custom suite description")
    p_harv.add_argument(
        "--repo-path-in-suite",
        default=None,
        help="optional baseRepoPath recorded in output JSON (e.g. '.' for self-hosted suites)",
    )

    p_run = sub.add_parser("run", help="run an A/B evaluation benchmark", allow_abbrev=False)
    p_run.add_argument("--suite", required=True, help="suite path, suite name, comma-separated list, or 'all'")
    p_run.add_argument("--suites-dir", default=None, help="directory containing suite JSON files")
    p_run.add_argument(
        "--arms",
        default=",".join(DEFAULT_ARM_ORDER),
        help=f"comma-separated arms or 'all' (default: {','.join(DEFAULT_ARM_ORDER)})",
    )
    p_run.add_argument(
        "--runtime",
        choices=("mock", "claude", "codex", "agy", "antigravity"),
        default="mock",
        help="execution runtime adapter (default: mock)",
    )
    p_run.add_argument("--trials", type=int, default=None, help="number of trials per (case, arm)")
    p_run.add_argument("--concurrency", type=int, default=1, help="parallel worker threads (default: 1)")
    p_run.add_argument("--model", default=None, help="optional model override for runtime CLI")
    p_run.add_argument(
        "--judge",
        choices=("none", "mock", "codex", "claude", "antigravity"),
        default="none",
        help="blind pairwise comparator backend (default: none)",
    )
    p_run.add_argument("--baseline", default="A0_vanilla", help="baseline arm for delta & tax math")
    p_run.add_argument("--out", default=None, help="output directory for results and reports")
    p_run.add_argument(
        "--case",
        action="append",
        default=None,
        help="filter to comma-separated case ID(s) (repeatable)",
    )
    p_run.add_argument(
        "--resume",
        action="store_true",
        help="resume from existing <out>/results.jsonl, skipping already-completed trials",
    )
    p_run.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="per-trial timeout override in seconds",
    )
    p_run.add_argument("--dry-run", action="store_true", help="print execution plan without running")
    p_run.add_argument(
        "--require-browser",
        action="store_true",
        help="require live Playwright browser execution for runtimeProbes (fail if browser unavailable)",
    )
    p_run.add_argument(
        "--prompt-suffix",
        default=None,
        help="optional text appended to each case prompt without mutating suite files",
    )

    p_grade = sub.add_parser("grade", help="re-grade an existing results.jsonl file", allow_abbrev=False)
    p_grade.add_argument("--results", required=True, help="input results.jsonl path")
    p_grade.add_argument("--suite", required=True, help="suite path, name, or 'all'")
    p_grade.add_argument("--suites-dir", default=None, help="directory containing suite JSON files")
    p_grade.add_argument("--out", default=None, help="optional output graded.jsonl path")

    p_rep = sub.add_parser("report", help="generate benchmark.json, report.md, and report.html", allow_abbrev=False)
    p_rep.add_argument("--results", required=True, help="input results.jsonl path")
    p_rep.add_argument("--suite", required=True, help="suite path, name, or 'all'")
    p_rep.add_argument("--suites-dir", default=None, help="directory containing suite JSON files")
    p_rep.add_argument("--baseline", default="A0_vanilla", help="baseline arm for delta & tax math")
    p_rep.add_argument(
        "--judge",
        choices=("none", "mock", "codex", "claude", "antigravity"),
        default="none",
        help="optional blind comparator backend",
    )
    p_rep.add_argument("--out", default=None, help="output directory for report artifacts")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    try:
        ns = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    if not ns.subcmd:
        parser.print_help(sys.stderr)
        return 2
    dispatch = {
        "list": cmd_list,
        "validate": cmd_validate,
        "harvest-pr": cmd_harvest_pr,
        "run": cmd_run,
        "grade": cmd_grade,
        "report": cmd_report,
    }
    return dispatch[ns.subcmd](ns)


if __name__ == "__main__":
    sys.exit(main())
