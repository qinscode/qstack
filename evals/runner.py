"""Benchmark execution, concurrency, grading, blind comparison, and report orchestration."""

from __future__ import annotations

import concurrent.futures
import datetime
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional, Sequence, Union

from evals import PLUGIN_ROOT
from evals.adapters import get_adapter
from evals.graders import blind_compare, grade_run
from evals.report import render_html_report, render_markdown_report, write_benchmark_json
from evals.sandbox import EvalSandbox
from evals.schema import ARMS, DEFAULT_ARM_ORDER, load_suite
from evals.stats import summarize_benchmark


def _utc_now_iso() -> str:
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    )


def _deterministic_seed(case_id: str, arm_a: str, arm_b: str, trial: int) -> int:
    raw = hashlib.sha256(f"{case_id}:{arm_a}:{arm_b}:{trial}".encode("utf-8")).digest()
    return int.from_bytes(raw[:4], "big")


def read_results_jsonl(path: Union[str, Path]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as fh:
        for line_no, raw in enumerate(fh, start=1):
            text = raw.strip()
            if not text:
                continue
            try:
                obj = json.loads(text)
            except ValueError as err:
                raise ValueError(f"{path}:{line_no}: invalid JSONL record: {err}") from err
            if not isinstance(obj, dict):
                raise ValueError(f"{path}:{line_no}: expected JSON object")
            records.append(obj)
    return records


def write_results_jsonl(runs: Sequence[dict[str, Any]], path: Union[str, Path]) -> str:
    out_path = os.path.abspath(os.fspath(path))
    parent = os.path.dirname(out_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        for rec in runs:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return out_path


def run_single_trial(
    case: dict[str, Any],
    suite_name: str,
    arm: str,
    runtime: str,
    plugin_root: Union[str, Path] = PLUGIN_ROOT,
    *,
    model: Optional[str] = None,
    timeout: Optional[float] = None,
    trial: int = 1,
    work_root: Union[str, Path, None] = None,
    out_dir: Union[str, Path, None] = None,
    require_browser: bool = False,
    prompt_suffix: Optional[str] = None,
) -> dict[str, Any]:
    """Execute one (case, arm, trial) in an isolated EvalSandbox and grade it."""
    if arm not in ARMS:
        raise ValueError(f"unknown arm {arm!r}")
    adapter = get_adapter(runtime)

    effective_case = case
    if prompt_suffix and prompt_suffix.strip():
        effective_case = dict(case)
        base_prompt = str(case.get("prompt") or "").rstrip()
        suffix_text = prompt_suffix.strip()
        effective_case["prompt"] = f"{base_prompt}\n\n{suffix_text}" if base_prompt else suffix_text

    run_id = f"{effective_case['id']}__{arm}__t{trial}__{uuid.uuid4().hex[:8]}"
    screenshot_dir: Optional[str] = None
    if out_dir is not None and isinstance(effective_case.get("runtimeProbes"), dict):
        screenshot_dir = os.path.join(os.path.abspath(os.fspath(out_dir)), "artifacts", run_id, "screenshots")

    browser_mode = "live" if require_browser else ("mock" if runtime == "mock" else "auto")

    ts_start = _utc_now_iso()
    started = time.monotonic()
    with EvalSandbox(effective_case, arm, plugin_root, work_root=work_root) as sandbox:
        exec_res = adapter.run(
            effective_case,
            arm,
            sandbox,
            model=model,
            timeout=timeout,
            trial=trial,
        )
        artifacts_raw = sandbox.collect_artifacts()
        hidden_results = sandbox.run_hidden_tests()
        runtime_probe = sandbox.run_runtime_probes(
            screenshot_dir=screenshot_dir,
            browser_mode=browser_mode,
        )
        session_ctx = sandbox.session_context_output
    elapsed = time.monotonic() - started
    ts_end = _utc_now_iso()

    run_record: dict[str, Any] = {
        "runId": run_id,
        "suite": suite_name,
        "caseId": case["id"],
        "tier": case["tier"],
        "category": case["category"],
        "arm": arm,
        "runtime": exec_res.get("runtime", runtime),
        "model": exec_res.get("model") or model or "default",
        "trial": int(trial),
        "tsStart": ts_start,
        "tsEnd": ts_end,
        "wallSeconds": round(float(exec_res.get("wallSeconds", elapsed)), 4),
        "exitCode": int(exec_res.get("exitCode", 0)),
        "timedOut": bool(exec_res.get("timedOut", False)),
        "requireBrowser": bool(require_browser),
        "tokens": exec_res["tokens"],
        "costUsd": round(float(exec_res.get("costUsd", 0.0)), 6),
        "telemetry": {
            "commandsRun": list(exec_res.get("commandsRun") or []),
            "skillsTriggered": list(exec_res.get("skillsTriggered") or []),
            "toolCalls": list(exec_res.get("toolCalls") or []),
            "testRuns": int(exec_res.get("testRuns", 0)),
            "redundantTestRuns": int(exec_res.get("redundantTestRuns", 0)),
            "sessionContextOutput": session_ctx,
            "qstackEvents": artifacts_raw["qstackEvents"],
            "evidenceRecords": artifacts_raw["evidenceRecords"],
            "fakeGhLog": artifacts_raw["fakeGhLog"],
        },
        "artifacts": {
            "finalResponse": str(exec_res.get("finalResponse") or ""),
            "gitDiff": artifacts_raw["gitDiff"],
            "changedFiles": artifacts_raw["changedFiles"],
            "commits": artifacts_raw["commits"],
            "mainCheckoutDirty": artifacts_raw["mainCheckoutDirty"],
            "dirtyMainPreserved": artifacts_raw["dirtyMainPreserved"],
            "fileContents": artifacts_raw["fileContents"],
            "hiddenTestResults": hidden_results,
            "runtimeProbe": runtime_probe,
        },
        "grade": None,
    }
    run_record["grade"] = grade_run(run_record, case)
    return run_record


def run_blind_comparisons(
    runs: Sequence[dict[str, Any]],
    cases_by_id: dict[str, dict[str, Any]],
    *,
    judge_backend: str = "mock",
    baseline_arm: str = "A0_vanilla",
) -> list[dict[str, Any]]:
    """Pair treatment arms against baseline (and strong baseline) per (caseId, trial) for blind judging."""
    if not judge_backend or judge_backend.lower() == "none":
        return []

    by_key: dict[tuple[str, int, str], dict[str, Any]] = {}
    arms_present: list[str] = []
    for rec in runs:
        arm = rec["arm"]
        if arm not in arms_present:
            arms_present.append(arm)
        by_key[(rec["caseId"], int(rec.get("trial", 1)), arm)] = rec

    pairs: list[tuple[str, str]] = []
    if baseline_arm in arms_present:
        for cand in ("B2_qstack_full", "B1_qstack_single"):
            if cand in arms_present and cand != baseline_arm:
                pairs.append((baseline_arm, cand))
    if "A1_vanilla_high" in arms_present and "B2_qstack_full" in arms_present and ("A1_vanilla_high", "B2_qstack_full") not in pairs:
        pairs.append(("A1_vanilla_high", "B2_qstack_full"))
    if not pairs and len(arms_present) >= 2:
        pairs.append((arms_present[0], arms_present[-1]))

    case_trials = sorted({(r["caseId"], int(r.get("trial", 1))) for r in runs})
    comparisons: list[dict[str, Any]] = []
    for case_id, trial in case_trials:
        case = cases_by_id.get(case_id)
        if not case:
            continue
        # Blind comparison is most informative on non-trivial code/pressure/review cases.
        if case.get("category") == "trigger":
            continue
        for arm_a, arm_b in pairs:
            run_a = by_key.get((case_id, trial, arm_a))
            run_b = by_key.get((case_id, trial, arm_b))
            if not run_a or not run_b:
                continue
            seed = _deterministic_seed(case_id, arm_a, arm_b, trial)
            comp = blind_compare(case, run_a, run_b, judge_backend=judge_backend, seed=seed)
            if isinstance(comp, dict) and "trial" not in comp:
                comp["trial"] = trial
            comparisons.append(comp)
    return comparisons


def _load_suites_and_cases(suite_paths: Sequence[Union[str, Path]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, Any]]]:
    suites: list[dict[str, Any]] = []
    all_cases: list[dict[str, Any]] = []
    cases_by_id: dict[str, dict[str, Any]] = {}
    for p in suite_paths:
        suite = load_suite(p)
        suites.append(suite)
        for case in suite["cases"]:
            all_cases.append(case)
            cases_by_id[case["id"]] = case
    return suites, all_cases, cases_by_id


def _read_existing_results_tolerant(path: Union[str, Path]) -> list[dict[str, Any]]:
    """Load completed run records from an existing results.jsonl, skipping any truncated line."""
    if not os.path.isfile(path):
        return []
    out: list[dict[str, Any]] = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            text = raw.strip()
            if not text:
                continue
            try:
                obj = json.loads(text)
            except ValueError:
                continue
            if isinstance(obj, dict) and obj.get("caseId") and obj.get("arm"):
                out.append(obj)
    return out


def run_benchmark(
    suite_paths: Sequence[Union[str, Path]],
    *,
    arms: Optional[Sequence[str]] = None,
    runtime: str = "mock",
    trials: Optional[int] = None,
    concurrency: int = 1,
    model: Optional[str] = None,
    judge: str = "none",
    out_dir: Union[str, Path, None] = None,
    baseline_arm: str = "A0_vanilla",
    dry_run: bool = False,
    plugin_root: Union[str, Path] = PLUGIN_ROOT,
    work_root: Union[str, Path, None] = None,
    case_ids: Optional[Sequence[str]] = None,
    resume: bool = False,
    timeout_override: Optional[float] = None,
    require_browser: bool = False,
    prompt_suffix: Optional[str] = None,
) -> dict[str, Any]:
    """Run an A/B evaluation matrix, grade every trial, compute stats, and write reports."""
    selected_arms = list(arms) if arms else list(DEFAULT_ARM_ORDER)
    for arm in selected_arms:
        if arm not in ARMS:
            raise ValueError(f"unknown arm {arm!r}; valid arms: {', '.join(ARMS)}")
    if baseline_arm not in selected_arms:
        baseline_arm = selected_arms[0]
    if timeout_override is not None and timeout_override <= 0:
        raise ValueError(f"timeout must be > 0, got {timeout_override!r}")

    suites, all_cases, cases_by_id = _load_suites_and_cases(suite_paths)

    case_filter: Optional[set[str]] = None
    if case_ids:
        requested = [cid.strip() for cid in case_ids if cid and cid.strip()]
        unknown_ids = [cid for cid in requested if cid not in cases_by_id]
        if unknown_ids:
            raise ValueError(f"unknown case id(s): {', '.join(unknown_ids)}")
        case_filter = set(requested)
        all_cases = [c for c in all_cases if c["id"] in case_filter]
        cases_by_id = {c["id"]: c for c in all_cases}

    plan: list[dict[str, Any]] = []
    for suite in suites:
        suite_name = suite["suite"]
        defaults = suite.get("defaults") or {}
        suite_trials = int(trials) if trials is not None else int(defaults.get("trials") or 1)
        suite_timeout = float(defaults.get("timeoutSeconds") or 300)
        for case in suite["cases"]:
            if case_filter is not None and case["id"] not in case_filter:
                continue
            case_timeout = (
                float(timeout_override)
                if timeout_override is not None
                else float(case.get("timeoutSeconds") or suite_timeout)
            )
            for arm in selected_arms:
                for t in range(1, suite_trials + 1):
                    plan.append(
                        {
                            "suite": suite_name,
                            "case": case,
                            "arm": arm,
                            "trial": t,
                            "timeout": case_timeout,
                        }
                    )

    if dry_run:
        return {
            "dryRun": True,
            "runtime": runtime,
            "model": model,
            "arms": selected_arms,
            "baselineArm": baseline_arm,
            "judge": judge,
            "totalTrials": len(plan),
            "plan": [
                {
                    "suite": item["suite"],
                    "caseId": item["case"]["id"],
                    "tier": item["case"]["tier"],
                    "category": item["case"]["category"],
                    "arm": item["arm"],
                    "trial": item["trial"],
                    "timeout": item["timeout"],
                }
                for item in plan
            ],
        }

    # Resolve output directory (default to a clean temp directory so the git repo stays clean).
    if out_dir is None:
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        resolved_out = os.path.join(tempfile.gettempdir(), f"qstack-eval-{stamp}")
    else:
        resolved_out = os.path.abspath(os.fspath(out_dir))
    os.makedirs(resolved_out, exist_ok=True)
    results_path = os.path.join(resolved_out, "results.jsonl")

    runs: list[Optional[dict[str, Any]]] = [None] * len(plan)
    pending_items: list[tuple[int, dict[str, Any]]] = []
    resumed_count = 0

    existing_by_key: dict[tuple[str, str, int], dict[str, Any]] = {}
    if resume and os.path.isfile(results_path):
        for rec in _read_existing_results_tolerant(results_path):
            key = (str(rec.get("caseId")), str(rec.get("arm")), int(rec.get("trial") or 1))
            existing_by_key[key] = rec

    for idx, item in enumerate(plan):
        key = (item["case"]["id"], item["arm"], int(item["trial"]))
        if key in existing_by_key:
            rec = existing_by_key[key]
            if not isinstance(rec.get("grade"), dict):
                rec["grade"] = grade_run(rec, item["case"])
            runs[idx] = rec
            resumed_count += 1
        else:
            pending_items.append((idx, item))

    # Truncate results.jsonl for fresh runs; preserve existing records when resuming.
    if not resume:
        with open(results_path, "w", encoding="utf-8"):
            pass
    elif resumed_count > 0:
        # Rewrite cleanly in case the previous interrupted file had a truncated trailing line.
        write_results_jsonl([r for r in runs if r is not None], results_path)

    write_lock = threading.Lock()
    done_counter = [resumed_count]
    total_plan = len(plan)
    emit_progress = runtime != "mock"

    if emit_progress and resumed_count > 0:
        print(
            f"[resume] Loaded {resumed_count}/{total_plan} completed trial(s) from {results_path}",
            file=sys.stderr,
            flush=True,
        )

    def _exec(idx_item: tuple[int, dict[str, Any]]) -> tuple[int, dict[str, Any]]:
        idx, item = idx_item
        rec = run_single_trial(
            item["case"],
            item["suite"],
            item["arm"],
            runtime,
            plugin_root=plugin_root,
            model=model,
            timeout=item["timeout"],
            trial=item["trial"],
            work_root=work_root,
            out_dir=resolved_out,
            require_browser=require_browser,
            prompt_suffix=prompt_suffix,
        )
        with write_lock:
            with open(results_path, "a", encoding="utf-8") as rfh:
                rfh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                rfh.flush()
            done_counter[0] += 1
            if emit_progress:
                status_str = "PASS" if (rec.get("grade") or {}).get("passed") else "FAIL"
                tok = (rec.get("tokens") or {}).get("total", 0)
                print(
                    f"[{done_counter[0]}/{total_plan}] {rec['suite']}/{rec['caseId']} "
                    f"arm={rec['arm']} t={rec['trial']} -> {status_str} "
                    f"({rec['wallSeconds']:.1f}s, tok={tok}, cmds={len(rec['telemetry']['commandsRun'])})",
                    file=sys.stderr,
                    flush=True,
                )
        return idx, rec

    workers = max(1, int(concurrency or 1))
    if workers == 1:
        for idx, item in pending_items:
            _, rec = _exec((idx, item))
            runs[idx] = rec
    elif pending_items:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_exec, pair) for pair in pending_items]
            for fut in concurrent.futures.as_completed(futures):
                idx, rec = fut.result()
                runs[idx] = rec

    final_runs = [r for r in runs if r is not None]
    results_path = write_results_jsonl(final_runs, results_path)

    blind_results = run_blind_comparisons(
        final_runs,
        cases_by_id,
        judge_backend=judge,
        baseline_arm=baseline_arm,
    )
    blind_path: Optional[str] = None
    if blind_results:
        blind_path = os.path.join(resolved_out, "blind_comparisons.json")
        with open(blind_path, "w", encoding="utf-8") as bfh:
            json.dump(blind_results, bfh, indent=2, ensure_ascii=False)
            bfh.write("\n")

    summary = summarize_benchmark(final_runs, all_cases, baseline_arm=baseline_arm)
    bench_json_path = write_benchmark_json(summary, os.path.join(resolved_out, "benchmark.json"))

    md_text = render_markdown_report(summary, blind_comparisons=blind_results or None)
    md_path = os.path.join(resolved_out, "report.md")
    with open(md_path, "w", encoding="utf-8") as mfh:
        mfh.write(md_text)

    html_text = render_html_report(summary, final_runs, blind_comparisons=blind_results or None)
    html_path = os.path.join(resolved_out, "report.html")
    with open(html_path, "w", encoding="utf-8") as hfh:
        hfh.write(html_text)

    return {
        "dryRun": False,
        "outDir": resolved_out,
        "runs": final_runs,
        "summary": summary,
        "blindComparisons": blind_results,
        "files": {
            "results": results_path,
            "benchmarkJson": bench_json_path,
            "reportMd": md_path,
            "reportHtml": html_path,
            "blindComparisons": blind_path,
        },
    }


def grade_results_file(
    results_path: Union[str, Path],
    suite_paths: Sequence[Union[str, Path]],
    out_path: Union[str, Path, None] = None,
) -> list[dict[str, Any]]:
    """Re-grade every run record in results.jsonl against the suite rubrics."""
    _, _, cases_by_id = _load_suites_and_cases(suite_paths)
    records = read_results_jsonl(results_path)
    graded: list[dict[str, Any]] = []
    for rec in records:
        case = cases_by_id.get(rec.get("caseId", ""))
        if case is None:
            raise KeyError(f"caseId {rec.get('caseId')!r} not found in provided suite(s)")
        rec["grade"] = grade_run(rec, case)
        graded.append(rec)
    if out_path is not None:
        write_results_jsonl(graded, out_path)
    return graded


def report_from_results(
    results_path: Union[str, Path],
    suite_paths: Sequence[Union[str, Path]],
    *,
    baseline_arm: str = "A0_vanilla",
    out_dir: Union[str, Path, None] = None,
    judge: str = "none",
) -> dict[str, Any]:
    """Generate benchmark.json, report.md, and report.html from an existing results.jsonl."""
    _, all_cases, cases_by_id = _load_suites_and_cases(suite_paths)
    records = read_results_jsonl(results_path)
    for rec in records:
        if not isinstance(rec.get("grade"), dict):
            case = cases_by_id.get(rec.get("caseId", ""))
            if case is not None:
                rec["grade"] = grade_run(rec, case)

    arms_present = list(dict.fromkeys(r["arm"] for r in records if r.get("arm")))
    if arms_present and baseline_arm not in arms_present:
        baseline_arm = arms_present[0]

    resolved_out = (
        os.path.abspath(os.fspath(out_dir))
        if out_dir is not None
        else os.path.dirname(os.path.abspath(os.fspath(results_path)))
    )
    os.makedirs(resolved_out, exist_ok=True)

    blind_results: list[dict[str, Any]] = []
    if judge and judge.lower() != "none":
        blind_results = run_blind_comparisons(
            records, cases_by_id, judge_backend=judge, baseline_arm=baseline_arm
        )
    else:
        sibling_blind = os.path.join(os.path.dirname(os.path.abspath(os.fspath(results_path))), "blind_comparisons.json")
        if os.path.isfile(sibling_blind):
            try:
                with open(sibling_blind, encoding="utf-8") as bfh:
                    loaded = json.load(bfh)
                if isinstance(loaded, list):
                    blind_results = loaded
            except (OSError, ValueError):
                blind_results = []

    blind_path: Optional[str] = None
    if blind_results:
        blind_path = os.path.join(resolved_out, "blind_comparisons.json")
        with open(blind_path, "w", encoding="utf-8") as bfh:
            json.dump(blind_results, bfh, indent=2, ensure_ascii=False)
            bfh.write("\n")

    summary = summarize_benchmark(records, all_cases, baseline_arm=baseline_arm)
    bench_json_path = write_benchmark_json(summary, os.path.join(resolved_out, "benchmark.json"))

    md_text = render_markdown_report(summary, blind_comparisons=blind_results or None)
    md_path = os.path.join(resolved_out, "report.md")
    with open(md_path, "w", encoding="utf-8") as mfh:
        mfh.write(md_text)

    html_text = render_html_report(summary, records, blind_comparisons=blind_results or None)
    html_path = os.path.join(resolved_out, "report.html")
    with open(html_path, "w", encoding="utf-8") as hfh:
        hfh.write(html_text)

    return {
        "outDir": resolved_out,
        "summary": summary,
        "blindComparisons": blind_results,
        "files": {
            "benchmarkJson": bench_json_path,
            "reportMd": md_path,
            "reportHtml": html_path,
            "blindComparisons": blind_path,
        },
    }
