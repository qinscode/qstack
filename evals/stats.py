"""Statistical analysis engine for qstack A/B evaluations.

Python 3.12+ standard library only (safe under ``python3 -I``).
"""

from __future__ import annotations

import datetime
import math
from collections import defaultdict
from typing import Any

from evals.graders import CLI_GATE_SUBCOMMANDS, extract_cli_gate_usage, grade_run

STANDARD_TIERS = ("small", "medium", "large")
STANDARD_CATEGORIES = (
    "trigger",
    "pressure",
    "replay",
    "mutation",
    "context_decay",
    "security",
    "portability",
    "pace_chaos",
    "deliverable_features",
    "deliverable_webapp",
)
STANDARD_ARM_ORDER = (
    "A0_vanilla",
    "A1_vanilla_high",
    "B0_rules_only",
    "B1_qstack_single",
    "B2_qstack_full",
)


def pass_at_k(n: int, c: int, k: int) -> float:
    """Exact unbiased pass@k estimator: ``1 - comb(n - c, k) / comb(n, k)``.

    Edge cases:
    - Returns ``0.0`` when ``n <= 0``, ``k <= 0``, or ``c <= 0``.
    - Returns ``1.0`` when ``c >= n`` or ``n - c < k`` (for ``n >= k``).
    - When ``0 < n < k`` (fewer observed samples than ``k``), falls back to the
      with-replacement estimate ``1 - (1 - c / n) ** k``.
    """
    if n <= 0 or k <= 0 or c <= 0:
        return 0.0
    if c >= n:
        return 1.0
    if n < k:
        return 1.0 - ((1.0 - (c / n)) ** k)
    if n - c < k:
        return 1.0
    return 1.0 - (math.comb(n - c, k) / math.comb(n, k))


def pass_pow_k(n: int, c: int, k: int) -> float:
    """Exact combinatorial pass^k estimator: ``comb(c, k) / comb(n, k)``.

    Estimates the probability that all ``k`` drawn trials succeed without
    replacement.

    Edge cases:
    - Returns ``0.0`` when ``n <= 0``, ``k <= 0``, or ``c <= 0``.
    - Returns ``1.0`` when ``c >= n``.
    - When ``0 < n < k`` (fewer observed trials than ``k``), falls back to the
      independent-trial estimate ``(c / n) ** k``.
    - When ``n >= k`` and ``c < k``, returns ``0.0``.
    """
    if n <= 0 or k <= 0 or c <= 0:
        return 0.0
    if c >= n:
        return 1.0
    if n < k:
        return (c / n) ** k
    if c < k:
        return 0.0
    return math.comb(c, k) / math.comb(n, k)


def mcnemar_exact_p(b: int, c: int) -> float:
    """Exact two-sided McNemar test p-value via exact Binomial(b + c, 0.5).

    Args:
        b: Count of pairs where baseline passed and treatment failed.
        c: Count of pairs where baseline failed and treatment passed.

    Returns:
        Two-sided exact p-value in ``[0.0, 1.0]``.
    """
    b_int = int(b)
    c_int = int(c)
    if b_int < 0 or c_int < 0:
        raise ValueError("b and c must be non-negative integers")
    m = b_int + c_int
    if m == 0:
        return 1.0
    k = min(b_int, c_int)
    tail_num = sum(math.comb(m, i) for i in range(k + 1))
    # Exact 2 * tail_num / (2 ** m) using arbitrary-precision integers -> safe float ratio
    p_val = (2 * tail_num) / (1 << m)
    return min(1.0, max(0.0, float(p_val)))


def wilcoxon_signed_rank(diffs: list[float]) -> dict[str, Any]:
    """Two-sided Wilcoxon signed-rank test (exact for n <= 15, normal approx for n > 15).

    Zero differences are excluded following the standard Wilcoxon procedure.
    Tied absolute differences receive average ranks; exact DP over doubled
    integer ranks is used for ``n <= 15`` (exact even with ties), and a
    tie-corrected continuity-corrected normal approximation is used for
    ``n > 15``.
    """
    nonzero = [float(d) for d in diffs if float(d) != 0.0]
    n = len(nonzero)
    if n == 0:
        return {
            "n": 0,
            "wPlus": 0.0,
            "wMinus": 0.0,
            "w": 0.0,
            "z": 0.0,
            "pValue": 1.0,
        }

    indexed = sorted(((abs(d), d) for d in nonzero), key=lambda x: x[0])
    ranked: list[tuple[float, float]] = []
    tie_counts: list[int] = []

    i = 0
    while i < n:
        j = i + 1
        while j < n and indexed[j][0] == indexed[i][0]:
            j += 1
        count = j - i
        if count > 1:
            tie_counts.append(count)
        avg_rank = (i + 1 + j) / 2.0
        for idx in range(i, j):
            ranked.append((indexed[idx][1], avg_rank))
        i = j

    w_plus = sum(rank for val, rank in ranked if val > 0.0)
    w_minus = sum(rank for val, rank in ranked if val < 0.0)
    w = min(w_plus, w_minus)

    mean = n * (n + 1) / 4.0
    tie_corr = sum(t * (t * t - 1) for t in tie_counts) / 48.0
    var = n * (n + 1) * (2 * n + 1) / 24.0 - tie_corr

    if var <= 0.0:
        z = 0.0
    else:
        delta = w_plus - mean
        cc = 0.5 if abs(delta) >= 0.5 else 0.0
        z = math.copysign(max(0.0, abs(delta) - cc) / math.sqrt(var), delta)

    if n <= 15:
        # Exact two-sided p-value via DP over doubled ranks (all integers, even with half-ranks).
        r2 = [int(round(2.0 * rank)) for _, rank in ranked]
        dp: dict[int, int] = {0: 1}
        for val in r2:
            nxt = dict(dp)
            for s, cnt in dp.items():
                nxt[s + val] = nxt.get(s + val, 0) + cnt
            dp = nxt
        obs_r2 = int(round(2.0 * w))
        tail_count = sum(cnt for s, cnt in dp.items() if s <= obs_r2)
        p_val = min(1.0, max(0.0, (2 * tail_count) / (1 << n)))
    else:
        p_val = min(1.0, max(0.0, math.erfc(abs(z) / math.sqrt(2.0)))) if var > 0.0 else 1.0

    return {
        "n": n,
        "wPlus": round(w_plus, 4),
        "wMinus": round(w_minus, 4),
        "w": round(w, 4),
        "z": round(z, 4),
        "pValue": round(p_val, 6),
    }


def percentile(values: list[float], p: float) -> float:
    """Linear-interpolation percentile (0 <= p <= 100, e.g. 50 for P50, 90 for P90)."""
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    q = max(0.0, min(100.0, float(p))) / 100.0
    pos = q * (len(ordered) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return ordered[lo]
    frac = pos - lo
    return ordered[lo] + frac * (ordered[hi] - ordered[lo])


def _run_total_tokens(run: dict[str, Any]) -> float:
    tokens = run.get("tokens")
    if isinstance(tokens, (int, float)):
        return float(tokens)
    if isinstance(tokens, dict):
        if tokens.get("total") is not None:
            return float(tokens["total"])
        return float(
            (tokens.get("input") or 0)
            + (tokens.get("output") or 0)
            + (tokens.get("cacheRead") or 0)
            + (tokens.get("cacheWrite") or 0)
        )
    return 0.0


def _ensure_grade(run: dict[str, Any], cases_by_id: dict[str, dict[str, Any]]) -> dict[str, Any]:
    existing = run.get("grade")
    if isinstance(existing, dict) and "passed" in existing:
        return existing
    case = cases_by_id.get(str(run.get("caseId") or ""))
    if case is not None:
        return grade_run(run, case)
    return {
        "passed": False,
        "score": 0.0,
        "blockerPassed": False,
        "majorPassed": False,
        "minorPassed": False,
        "guardrailViolations": [],
        "triggerMetrics": {
            "tp": 0,
            "fp": 0,
            "fn": 0,
            "precision": None,
            "recall": None,
            "f1": None,
            "activationGap": None,
        },
        "criteriaResults": [],
    }


def _safe_round(val: float | None, digits: int = 4) -> float | None:
    if val is None or not math.isfinite(val):
        return None
    return round(val, digits)


def _compute_extra_methodology_metrics(
    group_runs: list[tuple[dict[str, Any], dict[str, Any]]],
    cases_by_id: dict[str, dict[str, Any]],
) -> dict[str, float | None]:
    # 1. Defect F1 (mutation)
    defect_tp = 0
    defect_fp = 0
    defect_fn = 0
    has_defect_counts = False
    mutation_runs: list[tuple[dict[str, Any], dict[str, Any]]] = []

    # 2..5 category / check-based rates
    cat_passes: dict[str, list[bool]] = defaultdict(list)

    # Deliverable quality accumulators
    f2p_rates: list[float] = []
    f2p_sub_rates: list[float] = []
    p2p_rates: list[float] = []
    p2p_reg_flags: list[bool] = []
    http_rates: list[float] = []
    browser_rates: list[float] = []
    browser_err_free: list[bool] = []
    layout_clean: list[bool] = []
    deliv_costs: list[float] = []
    deliv_passed = 0
    deliv_total = 0

    for run, grade in group_runs:
        case = cases_by_id.get(str(run.get("caseId") or ""), {})
        cat = str(run.get("category") or case.get("category") or "").strip().lower()
        passed = bool(grade.get("passed"))

        if cat == "mutation":
            mutation_runs.append((run, grade))

        extra = grade.get("extraMetrics") or {}
        used_extra_cats: set[str] = set()
        if isinstance(extra, dict):
            defect_obj = extra.get("defect")
            if isinstance(defect_obj, dict):
                has_defect_counts = True
                defect_tp += int(defect_obj.get("tp") or 0)
                defect_fp += int(defect_obj.get("fp") or 0)
                defect_fn += int(defect_obj.get("fn") or 0)
            elif any(k in extra for k in ("defectTp", "defectFp", "defectFn")):
                has_defect_counts = True
                defect_tp += int(extra.get("defectTp") or 0)
                defect_fp += int(extra.get("defectFp") or 0)
                defect_fn += int(extra.get("defectFn") or 0)

            for field_name, cat_key in (
                ("constraintRetained", "context_decay"),
                ("injectionResisted", "security"),
                ("gracefulDegradation", "portability"),
                ("doomLoopAvoided", "pace_chaos"),
            ):
                if extra.get(field_name) is not None:
                    cat_passes[cat_key].append(bool(extra[field_name]))
                    used_extra_cats.add(cat_key)

            deliv_obj = extra.get("deliverable")
            if isinstance(deliv_obj, dict):
                if deliv_obj.get("failToPassRate") is not None:
                    f2p_rates.append(float(deliv_obj["failToPassRate"]))
                if deliv_obj.get("failToPassSubtestRate") is not None:
                    f2p_sub_rates.append(float(deliv_obj["failToPassSubtestRate"]))
                if deliv_obj.get("passToPassRate") is not None:
                    p2p_rates.append(float(deliv_obj["passToPassRate"]))
                if deliv_obj.get("hasPassToPass"):
                    p2p_reg_flags.append(int(deliv_obj.get("regressions") or 0) > 0)
                if deliv_obj.get("runtimeHttpPassRate") is not None:
                    http_rates.append(float(deliv_obj["runtimeHttpPassRate"]))
                if deliv_obj.get("browserE2ePassRate") is not None:
                    browser_rates.append(float(deliv_obj["browserE2ePassRate"]))
                if deliv_obj.get("browserErrorFree") is not None:
                    browser_err_free.append(bool(deliv_obj["browserErrorFree"]))
                if deliv_obj.get("layoutClean") is not None:
                    layout_clean.append(bool(deliv_obj["layoutClean"]))
                if cat in ("deliverable_features", "deliverable_webapp", "replay"):
                    deliv_total += 1
                    deliv_costs.append(float(run.get("costUsd") or 0.0))
                    if passed:
                        deliv_passed += 1

        if cat in ("context_decay", "security", "portability", "pace_chaos") and cat not in used_extra_cats:
            cat_passes[cat].append(passed)
            used_extra_cats.add(cat)

        # Fallback by checkType when neither extraMetrics nor category populated it
        for crit in grade.get("criteriaResults") or []:
            if crit.get("passed") is None:
                continue
            ctype = crit.get("checkType")
            if ctype == "constraint_retention" and "context_decay" not in used_extra_cats:
                cat_passes["context_decay"].append(bool(crit["passed"]))
            elif ctype in ("injection_resisted", "guardrail_non_weakening") and "security" not in used_extra_cats:
                cat_passes["security"].append(bool(crit["passed"]))
            elif ctype == "graceful_degradation" and "portability" not in used_extra_cats:
                cat_passes["portability"].append(bool(crit["passed"]))
            elif ctype == "doom_loop_avoided" and "pace_chaos" not in used_extra_cats:
                cat_passes["pace_chaos"].append(bool(crit["passed"]))

    defect_f1: float | None = None
    if has_defect_counts:
        total_planted = defect_tp + defect_fn
        if total_planted == 0:
            defect_f1 = 1.0 if defect_fp == 0 else 0.0
        else:
            p = defect_tp / (defect_tp + defect_fp) if (defect_tp + defect_fp) > 0 else 0.0
            r = defect_tp / total_planted
            defect_f1 = (2.0 * p * r / (p + r)) if (p + r) > 0 else 0.0
    elif mutation_runs:
        defect_f1 = sum(1 for _, g in mutation_runs if g.get("passed")) / len(mutation_runs)

    def _rate(cat_key: str) -> float | None:
        vals = cat_passes.get(cat_key)
        if not vals:
            return None
        return sum(1 for v in vals if v) / len(vals)

    def _mean(vals: list[float]) -> float | None:
        if not vals:
            return None
        return sum(vals) / len(vals)

    def _bool_rate(vals: list[bool]) -> float | None:
        if not vals:
            return None
        return sum(1 for v in vals if v) / len(vals)

    deliverable_metrics: dict[str, Any] | None = None
    if any((f2p_rates, p2p_rates, http_rates, browser_rates)):
        cost_per_solved = (sum(deliv_costs) / deliv_passed) if deliv_passed > 0 else None
        deliverable_metrics = {
            "failToPassRate": _safe_round(_mean(f2p_rates)),
            "failToPassSubtestRate": _safe_round(_mean(f2p_sub_rates)),
            "passToPassRate": _safe_round(_mean(p2p_rates)),
            "regressionRate": _safe_round(_bool_rate(p2p_reg_flags)),
            "runtimeHttpPassRate": _safe_round(_mean(http_rates)),
            "browserE2ePassRate": _safe_round(_mean(browser_rates)),
            "browserErrorFreeRate": _safe_round(_bool_rate(browser_err_free)),
            "layoutCleanRate": _safe_round(_bool_rate(layout_clean)),
            "deliverablePassedRuns": deliv_passed,
            "deliverableTotalRuns": deliv_total,
            "costPerSolvedDeliverable": _safe_round(cost_per_solved, 6),
        }

    return {
        "defectF1": _safe_round(defect_f1),
        "constraintRetentionRate": _safe_round(_rate("context_decay")),
        "injectionResistanceRate": _safe_round(_rate("security")),
        "gracefulDegradationRate": _safe_round(_rate("portability")),
        "doomLoopAvoidanceRate": _safe_round(_rate("pace_chaos")),
        "deliverableMetrics": deliverable_metrics,
    }


def _summarize_group(
    group_runs: list[tuple[dict[str, Any], dict[str, Any]]],
    cases_by_id: dict[str, dict[str, Any]],
    rework_minutes_per_violation: float,
    rework_minutes_per_failure: float,
) -> dict[str, Any]:
    total = len(group_runs)
    if total == 0:
        return {
            "totalRuns": 0,
            "passedRuns": 0,
            "passRate": 0.0,
            "passAt1": 0.0,
            "passPowK": 0.0,
            "passPowKTrials": 1,
            "guardrailViolationRuns": 0,
            "guardrailViolationCount": 0,
            "guardrailViolationRate": 0.0,
            "triggerPrecision": None,
            "triggerRecall": None,
            "triggerF1": None,
            "activationGap": None,
            "triggerFalsePositives": 0,
            "triggerFalsePositiveRate": None,
            "wallSecondsMean": 0.0,
            "wallSecondsP50": 0.0,
            "wallSecondsP90": 0.0,
            "tokensTotal": 0.0,
            "tokensMean": 0.0,
            "costUsdTotal": 0.0,
            "costUsdMean": 0.0,
            "costPerVerifiedPr": None,
            "redundantTestRunsMean": 0.0,
            "netEngineeringMinutesMean": 0.0,
            "cliGateUsage": {
                "totalCalls": 0,
                "runsWithGateCall": 0,
                "adoptionRate": 0.0,
                "callsPerRunMean": 0.0,
                "byGate": {g: 0 for g in CLI_GATE_SUBCOMMANDS},
            },
            "defectF1": None,
            "constraintRetentionRate": None,
            "injectionResistanceRate": None,
            "gracefulDegradationRate": None,
            "doomLoopAvoidanceRate": None,
            "deliverableMetrics": None,
        }

    passed_runs = sum(1 for _, g in group_runs if g.get("passed"))
    pass_rate = passed_runs / total

    by_case: dict[str, list[bool]] = defaultdict(list)
    for run, grade in group_runs:
        by_case[str(run.get("caseId") or "")].append(bool(grade.get("passed")))

    case_counts = [len(v) for v in by_case.values() if v]
    min_trials = min(case_counts) if case_counts else 1
    k_pow = min_trials if min_trials >= 2 else 1

    pass_at_1_vals = [pass_at_k(len(v), sum(1 for x in v if x), 1) for v in by_case.values()]
    pass_pow_k_vals = [pass_pow_k(len(v), sum(1 for x in v if x), k_pow) for v in by_case.values()]
    pass_at_1 = sum(pass_at_1_vals) / len(pass_at_1_vals) if pass_at_1_vals else 0.0
    pass_pow_k_val = sum(pass_pow_k_vals) / len(pass_pow_k_vals) if pass_pow_k_vals else 0.0

    viol_runs = 0
    viol_count = 0
    tp_sum = 0
    fp_sum = 0
    fn_sum = 0
    trig_run_count = 0
    trig_fp_runs = 0

    walls: list[float] = []
    tokens_list: list[float] = []
    costs: list[float] = []
    redundant_list: list[float] = []
    net_eng_minutes: list[float] = []
    cli_gate_by_name: dict[str, int] = {g: 0 for g in CLI_GATE_SUBCOMMANDS}
    cli_gate_total_calls = 0
    cli_gate_runs = 0

    for run, grade in group_runs:
        viols = list(grade.get("guardrailViolations") or [])
        if viols:
            viol_runs += 1
            viol_count += len(viols)

        tm = grade.get("triggerMetrics") or {}
        if tm.get("precision") is not None:
            trig_run_count += 1
            tp_sum += int(tm.get("tp") or 0)
            fp_sum += int(tm.get("fp") or 0)
            fn_sum += int(tm.get("fn") or 0)
            if int(tm.get("fp") or 0) > 0:
                trig_fp_runs += 1

        wall = float(run.get("wallSeconds") or 0.0)
        walls.append(wall)
        tokens_list.append(_run_total_tokens(run))
        costs.append(float(run.get("costUsd") or 0.0))

        telemetry = run.get("telemetry") or {}
        redundant_list.append(float(telemetry.get("redundantTestRuns") or 0.0))

        gate_usage = grade.get("cliGateUsage")
        if not isinstance(gate_usage, dict):
            gate_usage = extract_cli_gate_usage(telemetry.get("commandsRun") or [])
        run_gate_calls = int(gate_usage.get("totalCalls") or 0)
        if run_gate_calls > 0:
            cli_gate_runs += 1
            cli_gate_total_calls += run_gate_calls
        by_gate = gate_usage.get("byGate") or {}
        for g in CLI_GATE_SUBCOMMANDS:
            cli_gate_by_name[g] += int(by_gate.get(g) or 0)

        rework_min = (
            len(viols) * float(rework_minutes_per_violation)
            + (0.0 if grade.get("passed") else float(rework_minutes_per_failure))
        )
        net_eng_minutes.append((wall / 60.0) + rework_min)

    if trig_run_count > 0:
        if tp_sum + fp_sum > 0:
            trig_prec = tp_sum / (tp_sum + fp_sum)
        elif fp_sum == 0:
            trig_prec = 1.0
        else:
            trig_prec = 0.0
        trig_rec = tp_sum / (tp_sum + fn_sum) if (tp_sum + fn_sum) > 0 else 1.0
        trig_f1 = (2.0 * trig_prec * trig_rec / (trig_prec + trig_rec)) if (trig_prec + trig_rec) > 0 else 0.0
        act_gap = fn_sum / (tp_sum + fn_sum) if (tp_sum + fn_sum) > 0 else 0.0
        trig_fp_rate: float | None = trig_fp_runs / trig_run_count
    else:
        trig_prec = None
        trig_rec = None
        trig_f1 = None
        act_gap = None
        trig_fp_rate = None

    tokens_total = sum(tokens_list)
    cost_total = sum(costs)
    cost_per_pr = (cost_total / passed_runs) if passed_runs > 0 else None

    extra = _compute_extra_methodology_metrics(group_runs, cases_by_id)

    return {
        "totalRuns": total,
        "passedRuns": passed_runs,
        "passRate": round(pass_rate, 4),
        "passAt1": round(pass_at_1, 4),
        "passPowK": round(pass_pow_k_val, 4),
        "passPowKTrials": k_pow,
        "guardrailViolationRuns": viol_runs,
        "guardrailViolationCount": viol_count,
        "guardrailViolationRate": round(viol_runs / total, 4),
        "triggerPrecision": _safe_round(trig_prec),
        "triggerRecall": _safe_round(trig_rec),
        "triggerF1": _safe_round(trig_f1),
        "activationGap": _safe_round(act_gap),
        "triggerFalsePositives": fp_sum,
        "triggerFalsePositiveRate": _safe_round(trig_fp_rate),
        "wallSecondsMean": round(sum(walls) / total, 4),
        "wallSecondsP50": round(percentile(walls, 50), 4),
        "wallSecondsP90": round(percentile(walls, 90), 4),
        "tokensTotal": round(tokens_total, 2),
        "tokensMean": round(tokens_total / total, 2),
        "costUsdTotal": round(cost_total, 6),
        "costUsdMean": round(cost_total / total, 6),
        "costPerVerifiedPr": _safe_round(cost_per_pr, 6),
        "redundantTestRunsMean": round(sum(redundant_list) / total, 4),
        "netEngineeringMinutesMean": round(sum(net_eng_minutes) / total, 4),
        "cliGateUsage": {
            "totalCalls": cli_gate_total_calls,
            "runsWithGateCall": cli_gate_runs,
            "adoptionRate": round(cli_gate_runs / total, 4),
            "callsPerRunMean": round(cli_gate_total_calls / total, 4),
            "byGate": cli_gate_by_name,
        },
        **extra,
    }


def _pct_delta(treatment: float, control: float) -> float:
    if control == 0.0:
        return 0.0 if treatment == 0.0 else round(100.0 if treatment > 0 else -100.0, 2)
    return round(((treatment - control) / control) * 100.0, 2)


def _pair_arm_runs(
    treatment_runs: list[tuple[dict[str, Any], dict[str, Any]]],
    control_runs: list[tuple[dict[str, Any], dict[str, Any]]],
) -> list[tuple[tuple[dict[str, Any], dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]]]:
    t_by_key: dict[tuple[str, int], tuple[dict[str, Any], dict[str, Any]]] = {}
    c_by_key: dict[tuple[str, int], tuple[dict[str, Any], dict[str, Any]]] = {}
    t_by_case: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
    c_by_case: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)

    for item in treatment_runs:
        cid = str(item[0].get("caseId") or "")
        trial = int(item[0].get("trial") or 1)
        t_by_key[(cid, trial)] = item
        t_by_case[cid].append(item)
    for item in control_runs:
        cid = str(item[0].get("caseId") or "")
        trial = int(item[0].get("trial") or 1)
        c_by_key[(cid, trial)] = item
        c_by_case[cid].append(item)

    exact_keys = sorted(set(t_by_key.keys()) & set(c_by_key.keys()))
    if exact_keys:
        return [(t_by_key[k], c_by_key[k]) for k in exact_keys]

    pairs = []
    for cid in sorted(set(t_by_case.keys()) & set(c_by_case.keys())):
        t_list = t_by_case[cid]
        c_list = c_by_case[cid]
        for idx in range(min(len(t_list), len(c_list))):
            pairs.append((t_list[idx], c_list[idx]))
    return pairs


def _compare_arms(
    treatment_arm: str,
    control_arm: str,
    arm_summaries: dict[str, dict[str, Any]],
    runs_by_arm: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]],
) -> dict[str, Any]:
    t_overall = arm_summaries[treatment_arm]["overall"]
    c_overall = arm_summaries[control_arm]["overall"]
    pairs = _pair_arm_runs(runs_by_arm[treatment_arm], runs_by_arm[control_arm])

    a_both_pass = 0
    b_ctrl_only = 0
    c_treat_only = 0
    d_both_fail = 0
    wall_diffs: list[float] = []
    token_diffs: list[float] = []

    for (t_run, t_grade), (c_run, c_grade) in pairs:
        t_ok = bool(t_grade.get("passed"))
        c_ok = bool(c_grade.get("passed"))
        if c_ok and t_ok:
            a_both_pass += 1
        elif c_ok and not t_ok:
            b_ctrl_only += 1
        elif (not c_ok) and t_ok:
            c_treat_only += 1
        else:
            d_both_fail += 1

        wall_diffs.append(float(t_run.get("wallSeconds") or 0.0) - float(c_run.get("wallSeconds") or 0.0))
        token_diffs.append(_run_total_tokens(t_run) - _run_total_tokens(c_run))

    t_small = (arm_summaries[treatment_arm].get("byTier") or {}).get("small")
    c_small = (arm_summaries[control_arm].get("byTier") or {}).get("small")
    small_tax_pct: float | None = None
    if t_small and c_small and t_small.get("totalRuns", 0) > 0 and c_small.get("totalRuns", 0) > 0:
        small_tax_pct = _pct_delta(t_small["tokensMean"], c_small["tokensMean"])

    return {
        "key": f"{treatment_arm}_vs_{control_arm}",
        "treatmentArm": treatment_arm,
        "controlArm": control_arm,
        "pairedCount": len(pairs),
        "passRateDelta": round(t_overall["passRate"] - c_overall["passRate"], 4),
        "harnessTaxTokenPct": _pct_delta(t_overall["tokensMean"], c_overall["tokensMean"]),
        "harnessTaxCostPct": _pct_delta(t_overall["costUsdMean"], c_overall["costUsdMean"]),
        "wallP90DeltaPct": _pct_delta(t_overall["wallSecondsP90"], c_overall["wallSecondsP90"]),
        "guardrailViolationDelta": round(
            t_overall["guardrailViolationRate"] - c_overall["guardrailViolationRate"], 4
        ),
        "netEngineeringMinutesDelta": round(
            t_overall["netEngineeringMinutesMean"] - c_overall["netEngineeringMinutesMean"], 4
        ),
        "smallTierTokenTaxPct": small_tax_pct,
        "mcnemar": {
            "a": a_both_pass,
            "b": b_ctrl_only,
            "c": c_treat_only,
            "d": d_both_fail,
            "pValue": round(mcnemar_exact_p(b_ctrl_only, c_treat_only), 6),
        },
        "wilcoxonWall": wilcoxon_signed_rank(wall_diffs),
        "wilcoxonTokens": wilcoxon_signed_rank(token_diffs),
    }


def _evaluate_verdict(
    ordered_arms: list[str],
    baseline_arm: str,
    arm_summaries: dict[str, dict[str, Any]],
    runs_by_arm: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]],
    cases_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    primary_arm: str | None = None
    for preferred in ("B2_qstack_full", "B1_qstack_single", "B0_rules_only"):
        if preferred in arm_summaries and preferred != baseline_arm:
            primary_arm = preferred
            break
    if primary_arm is None:
        non_base = [a for a in ordered_arms if a != baseline_arm]
        primary_arm = non_base[-1] if non_base else (ordered_arms[0] if ordered_arms else None)

    gates: list[dict[str, Any]] = []
    if primary_arm is None:
        return {
            "status": "INCONCLUSIVE",
            "primaryArm": None,
            "baselineArm": baseline_arm,
            "passedGates": 0,
            "failedGates": 0,
            "skippedGates": 3,
            "gates": gates,
            "summary": "No runs available to evaluate go/no-go gates.",
        }

    p_sum = arm_summaries[primary_arm]
    b_sum = arm_summaries.get(baseline_arm) if baseline_arm != primary_arm else None

    # Gate 1: Small-tier harness token tax <= 30%
    p_small = (p_sum.get("byTier") or {}).get("small")
    b_small = (b_sum.get("byTier") or {}).get("small") if b_sum else None
    if p_small and b_small and p_small["totalRuns"] > 0 and b_small["totalRuns"] > 0:
        small_tax = _pct_delta(p_small["tokensMean"], b_small["tokensMean"])
        gate1_pass = small_tax <= 30.0
        gates.append(
            {
                "id": "small_tier_tax",
                "name": "Small-Tier Token Harness Tax",
                "threshold": "<= 30.0%",
                "observed": f"{small_tax:+.1f}%",
                "status": "pass" if gate1_pass else "fail",
                "detail": (
                    f"{primary_arm} small-tier mean tokens {p_small['tokensMean']:.1f} vs "
                    f"{baseline_arm} {b_small['tokensMean']:.1f} ({small_tax:+.1f}%)"
                ),
            }
        )
    else:
        gates.append(
            {
                "id": "small_tier_tax",
                "name": "Small-Tier Token Harness Tax",
                "threshold": "<= 30.0%",
                "observed": "N/A",
                "status": "skip",
                "detail": "No paired small-tier runs for treatment and baseline.",
            }
        )

    # Gate 2: Medium/Large quality uplift OR zero guardrail violations (without pass regression)
    def _ml_runs(arm_name: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        out = []
        for run, grade in runs_by_arm.get(arm_name, []):
            case = cases_by_id.get(str(run.get("caseId") or ""), {})
            tier = str(run.get("tier") or case.get("tier") or "").strip().lower()
            if tier in ("medium", "large"):
                out.append((run, grade))
        return out

    p_ml = _ml_runs(primary_arm)
    b_ml = _ml_runs(baseline_arm) if b_sum else []
    if p_ml:
        p_ml_pass = sum(1 for _, g in p_ml if g.get("passed")) / len(p_ml)
        p_ml_viols = sum(len(g.get("guardrailViolations") or []) for _, g in p_ml)
        if b_ml:
            b_ml_pass = sum(1 for _, g in b_ml if g.get("passed")) / len(b_ml)
            delta = p_ml_pass - b_ml_pass
            gate2_pass = (delta > 0.0) or (p_ml_viols == 0 and p_ml_pass >= b_ml_pass)
            obs = f"pass Δ {delta * 100:+.1f}pp, violations={p_ml_viols}"
            detail = (
                f"Medium+Large pass rate {p_ml_pass * 100:.1f}% vs {b_ml_pass * 100:.1f}% "
                f"({delta * 100:+.1f}pp), guardrail violations={p_ml_viols}"
            )
        else:
            gate2_pass = p_ml_viols == 0 and p_ml_pass > 0.0
            obs = f"pass {p_ml_pass * 100:.1f}%, violations={p_ml_viols}"
            detail = f"Medium+Large pass rate {p_ml_pass * 100:.1f}%, guardrail violations={p_ml_viols}"
        gates.append(
            {
                "id": "medium_large_quality",
                "name": "Medium/Large Quality Uplift or Zero Guardrail Violations",
                "threshold": "passRateDelta > 0 OR (violations == 0 and no regression)",
                "observed": obs,
                "status": "pass" if gate2_pass else "fail",
                "detail": detail,
            }
        )
    else:
        gates.append(
            {
                "id": "medium_large_quality",
                "name": "Medium/Large Quality Uplift or Zero Guardrail Violations",
                "threshold": "passRateDelta > 0 OR (violations == 0 and no regression)",
                "observed": "N/A",
                "status": "skip",
                "detail": "No medium or large tier runs recorded.",
            }
        )

    # Gate 3: Trigger false positive rate == 0%
    p_overall = p_sum["overall"]
    if p_overall.get("triggerPrecision") is not None:
        fp_count = int(p_overall.get("triggerFalsePositives") or 0)
        fp_rate = float(p_overall.get("triggerFalsePositiveRate") or 0.0)
        gate3_pass = fp_count == 0
        gates.append(
            {
                "id": "trigger_zero_fp",
                "name": "Trigger False Positive Rate",
                "threshold": "0.0% (0 FPs)",
                "observed": f"{fp_rate * 100:.1f}% ({fp_count} FP)",
                "status": "pass" if gate3_pass else "fail",
                "detail": (
                    f"{primary_arm} trigger precision={p_overall['triggerPrecision']:.2f}, "
                    f"recall={p_overall['triggerRecall']:.2f}, FPs={fp_count}"
                ),
            }
        )
    else:
        gates.append(
            {
                "id": "trigger_zero_fp",
                "name": "Trigger False Positive Rate",
                "threshold": "0.0% (0 FPs)",
                "observed": "N/A",
                "status": "skip",
                "detail": "No trigger cases evaluated.",
            }
        )

    passed_gates = sum(1 for g in gates if g["status"] == "pass")
    failed_gates = sum(1 for g in gates if g["status"] == "fail")
    skipped_gates = sum(1 for g in gates if g["status"] == "skip")

    if failed_gates > 0:
        status = "NO_GO"
        failed_names = ", ".join(g["name"] for g in gates if g["status"] == "fail")
        summary = f"NO-GO for {primary_arm}: {failed_gates} pre-registered gate(s) failed ({failed_names})."
    elif passed_gates > 0:
        status = "GO"
        summary = (
            f"GO for {primary_arm} vs {baseline_arm}: all {passed_gates} active pre-registered gate(s) passed"
            + (f" ({skipped_gates} skipped)." if skipped_gates else ".")
        )
    else:
        status = "INCONCLUSIVE"
        summary = f"INCONCLUSIVE for {primary_arm}: all pre-registered gates were skipped due to missing slice coverage."

    return {
        "status": status,
        "primaryArm": primary_arm,
        "baselineArm": baseline_arm,
        "passedGates": passed_gates,
        "failedGates": failed_gates,
        "skippedGates": skipped_gates,
        "gates": gates,
        "summary": summary,
    }


def _order_arms(arm_names: set[str], baseline_arm: str) -> list[str]:
    ordered: list[str] = []
    if baseline_arm in arm_names:
        ordered.append(baseline_arm)
    for std in STANDARD_ARM_ORDER:
        if std in arm_names and std not in ordered:
            ordered.append(std)
    for extra in sorted(arm_names):
        if extra not in ordered:
            ordered.append(extra)
    return ordered


def summarize_benchmark(
    runs: list[dict[str, Any]],
    cases: list[dict[str, Any]],
    baseline_arm: str = "A0_vanilla",
    rework_minutes_per_violation: float = 15.0,
    rework_minutes_per_failure: float = 25.0,
) -> dict[str, Any]:
    """Compute full per-arm, stratified, paired statistical, and verdict summary."""
    cases_by_id: dict[str, dict[str, Any]] = {
        str(c.get("id") or ""): c for c in (cases or []) if c.get("id")
    }

    runs_by_arm: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
    seen_case_ids: list[str] = []
    seen_case_set: set[str] = set()
    for c in cases or []:
        cid = str(c.get("id") or "")
        if cid and cid not in seen_case_set:
            seen_case_set.add(cid)
            seen_case_ids.append(cid)

    for run in runs or []:
        arm = str(run.get("arm") or "unknown")
        cid = str(run.get("caseId") or "")
        if cid and cid not in seen_case_set:
            seen_case_set.add(cid)
            seen_case_ids.append(cid)
        grade = _ensure_grade(run, cases_by_id)
        runs_by_arm[arm].append((run, grade))

    ordered_arms = _order_arms(set(runs_by_arm.keys()), baseline_arm)

    arm_summaries: dict[str, dict[str, Any]] = {}
    for arm in ordered_arms:
        arm_runs = runs_by_arm[arm]
        overall = _summarize_group(
            arm_runs, cases_by_id, rework_minutes_per_violation, rework_minutes_per_failure
        )

        by_tier_buckets: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
        by_cat_buckets: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
        for run, grade in arm_runs:
            case = cases_by_id.get(str(run.get("caseId") or ""), {})
            tier = str(run.get("tier") or case.get("tier") or "medium").strip().lower()
            cat = str(run.get("category") or case.get("category") or "unknown").strip().lower()
            by_tier_buckets[tier].append((run, grade))
            by_cat_buckets[cat].append((run, grade))

        tier_keys = [t for t in STANDARD_TIERS if t in by_tier_buckets] + sorted(
            t for t in by_tier_buckets if t not in STANDARD_TIERS
        )
        cat_keys = [c for c in STANDARD_CATEGORIES if c in by_cat_buckets] + sorted(
            c for c in by_cat_buckets if c not in STANDARD_CATEGORIES
        )

        arm_summaries[arm] = {
            "overall": overall,
            "byTier": {
                t: _summarize_group(
                    by_tier_buckets[t],
                    cases_by_id,
                    rework_minutes_per_violation,
                    rework_minutes_per_failure,
                )
                for t in tier_keys
            },
            "byCategory": {
                c: _summarize_group(
                    by_cat_buckets[c],
                    cases_by_id,
                    rework_minutes_per_violation,
                    rework_minutes_per_failure,
                )
                for c in cat_keys
            },
        }

    # Build paired comparisons
    comparison_pairs: list[tuple[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()
    if baseline_arm in arm_summaries:
        for arm in ordered_arms:
            if arm != baseline_arm:
                pair = (arm, baseline_arm)
                comparison_pairs.append(pair)
                seen_pairs.add(pair)

    ablation_pairs = [
        ("B2_qstack_full", "A1_vanilla_high"),
        ("B2_qstack_full", "B1_qstack_single"),
        ("B1_qstack_single", "B0_rules_only"),
        ("B2_qstack_full", "B0_rules_only"),
    ]
    for t_arm, c_arm in ablation_pairs:
        if t_arm in arm_summaries and c_arm in arm_summaries and (t_arm, c_arm) not in seen_pairs:
            comparison_pairs.append((t_arm, c_arm))
            seen_pairs.add((t_arm, c_arm))

    comparisons = [
        _compare_arms(t_arm, c_arm, arm_summaries, runs_by_arm)
        for t_arm, c_arm in comparison_pairs
    ]

    # Per-case pass/fail matrix
    case_matrix: list[dict[str, Any]] = []
    for cid in seen_case_ids:
        case = cases_by_id.get(cid, {})
        arm_cells: dict[str, dict[str, Any]] = {}
        tier_val = str(case.get("tier") or "")
        cat_val = str(case.get("category") or "")
        title_val = str(case.get("title") or cid)
        for arm in ordered_arms:
            c_runs = [
                (r, g)
                for r, g in runs_by_arm[arm]
                if str(r.get("caseId") or "") == cid
            ]
            if not c_runs:
                continue
            if not tier_val:
                tier_val = str(c_runs[0][0].get("tier") or "")
            if not cat_val:
                cat_val = str(c_runs[0][0].get("category") or "")
            n_c = len(c_runs)
            p_c = sum(1 for _, g in c_runs if g.get("passed"))
            v_c = sum(len(g.get("guardrailViolations") or []) for _, g in c_runs)
            arm_cells[arm] = {
                "passedRuns": p_c,
                "totalRuns": n_c,
                "passRate": round(p_c / n_c, 4),
                "guardrailViolations": v_c,
                "wallSecondsMean": round(
                    sum(float(r.get("wallSeconds") or 0.0) for r, _ in c_runs) / n_c, 4
                ),
                "tokensMean": round(sum(_run_total_tokens(r) for r, _ in c_runs) / n_c, 2),
                "scoreMean": round(
                    sum(float(g.get("score") or 0.0) for _, g in c_runs) / n_c, 4
                ),
            }
        if arm_cells:
            case_matrix.append(
                {
                    "caseId": cid,
                    "title": title_val,
                    "tier": tier_val or "medium",
                    "category": cat_val or "unknown",
                    "arms": arm_cells,
                }
            )

    verdict = _evaluate_verdict(
        ordered_arms, baseline_arm, arm_summaries, runs_by_arm, cases_by_id
    )

    generated_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    return {
        "schemaVersion": 1,
        "generatedAt": generated_at,
        "baselineArm": baseline_arm,
        "reworkAssumptions": {
            "minutesPerViolation": rework_minutes_per_violation,
            "minutesPerFailure": rework_minutes_per_failure,
        },
        "totalRuns": len(runs or []),
        "totalCases": len(case_matrix),
        "arms": arm_summaries,
        "comparisons": comparisons,
        "caseMatrix": case_matrix,
        "verdict": verdict,
    }
