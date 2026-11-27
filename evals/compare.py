#!/usr/bin/env python3
"""Cross-model x harness A/B comparison tool for qstack evaluations.

Compares multiple models' evaluation runs (e.g. Gemini 4 Neon XHigh vs Claude
Opus 5.5 High, each with and without the qstack harness) and generates:
  - ``comparison.json``  (strict RFC-8259 structured metrics & case flips)
  - ``comparison.md``    (Chinese/bilingual GitHub-flavored Markdown report)
  - ``comparison.html``  (self-contained zero-CDN visual HTML5 dashboard)

Python 3.12+ standard library only; safe under ``python3 -I``.

Usage:
    python3 -I evals/compare.py \\
        --run "Gemini 4 Neon (XHigh)=/path/to/gemini/results.jsonl" \\
        --run "Claude Opus 5.5 (High)=/path/to/claude/results.jsonl" \\
        --suite all \\
        --out /tmp/qstack-comparison
"""

from __future__ import annotations

import argparse
import datetime
import html
import json
import math
import os
import sys
from collections import defaultdict
from typing import Any, Optional, Sequence

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
# Under `python3 -I` (isolated mode), Python does not add the repository root to sys.path.
if PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, PLUGIN_ROOT)

from evals.graders import grade_run  # noqa: E402
from evals.schema import DEFAULT_ARM_ORDER, load_suite, resolve_suite_paths  # noqa: E402
from evals.stats import (  # noqa: E402
    STANDARD_CATEGORIES,
    STANDARD_TIERS,
    summarize_benchmark,
)

MODEL_COLORS = (
    ("#2563eb", "#93c5fd"),  # blue (treatment / baseline)
    ("#7c3aed", "#c4b5fd"),  # violet
    ("#059669", "#6ee7b7"),  # emerald
    ("#d97706", "#fcd34d"),  # amber
    ("#dc2626", "#fca5a5"),  # red
)

CATEGORY_LABELS = {
    "trigger": "Trigger 触发精度",
    "pressure": "Pressure 压力红队",
    "replay": "Replay 任务回放",
    "mutation": "Mutation 缺陷注入",
    "context_decay": "Context Decay 上下文衰减",
    "security": "Security 注入防御",
    "portability": "Portability 跨库降级",
    "pace_chaos": "Pace Chaos 节奏防循环",
}

TIER_LABELS = {
    "small": "Small (小型)",
    "medium": "Medium (中型)",
    "large": "Large (大型)",
}


def _sanitize_json(obj: Any) -> Any:
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {str(k): _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json(v) for v in obj]
    return obj


def _read_jsonl(path: str) -> list[dict[str, Any]]:
    resolved = path
    if os.path.isdir(resolved):
        resolved = os.path.join(resolved, "results.jsonl")
    if not os.path.isfile(resolved):
        raise FileNotFoundError(f"results file not found: {resolved}")
    records: list[dict[str, Any]] = []
    with open(resolved, encoding="utf-8") as fh:
        for line_no, raw in enumerate(fh, start=1):
            text = raw.strip()
            if not text:
                continue
            try:
                item = json.loads(text)
            except ValueError as err:
                raise ValueError(f"{resolved}:{line_no}: invalid JSON: {err}") from err
            if not isinstance(item, dict):
                raise ValueError(f"{resolved}:{line_no}: expected JSON object")
            records.append(item)
    return records


def _parse_run_spec(spec: str) -> tuple[str, str]:
    raw = str(spec or "").strip()
    if not raw:
        raise ValueError("empty --run specification")
    if "=" in raw:
        label, path = raw.split("=", 1)
        label = label.strip()
        path = path.strip()
        if not label or not path:
            raise ValueError(f"invalid --run spec {spec!r}; expected 'Label=/path/to/results.jsonl'")
        return label, path
    path = raw
    norm = os.path.abspath(path)
    if os.path.isdir(norm):
        label = os.path.basename(norm) or "model"
    else:
        parent = os.path.basename(os.path.dirname(norm))
        stem = os.path.splitext(os.path.basename(norm))[0]
        label = parent if stem == "results" and parent else stem
    return label, path


def _order_arms(arm_set: set[str], baseline_arm: str) -> list[str]:
    ordered: list[str] = []
    if baseline_arm in arm_set:
        ordered.append(baseline_arm)
    for std in DEFAULT_ARM_ORDER:
        if std in arm_set and std not in ordered:
            ordered.append(std)
    for extra in sorted(arm_set):
        if extra not in ordered:
            ordered.append(extra)
    return ordered


def _pick_treatment_arm(
    arms_present: list[str],
    baseline_arm: str,
    preferred: Optional[str] = None,
    common_arms: Optional[set[str]] = None,
) -> Optional[str]:
    if preferred and preferred in arms_present and preferred != baseline_arm:
        return preferred
    non_base = [a for a in arms_present if a != baseline_arm]
    if not non_base:
        return None
    # Prefer shared treatment arms across models first (B2 > B1 > B0 > other)
    priority = ("B2_qstack_full", "B1_qstack_single", "B0_rules_only")
    if common_arms:
        for cand in priority:
            if cand in common_arms and cand in non_base:
                return cand
        for cand in reversed(non_base):
            if cand in common_arms:
                return cand
    for cand in priority:
        if cand in non_base:
            return cand
    return non_base[-1]


def _classify_cell(cell: Optional[dict[str, Any]]) -> str:
    if not cell or not cell.get("totalRuns"):
        return "MISSING"
    p = int(cell.get("passedRuns") or 0)
    n = int(cell.get("totalRuns") or 0)
    if p == n:
        return "PASS"
    if p == 0:
        return "FAIL"
    return "PARTIAL"


def _classify_flip(base_cell: Optional[dict[str, Any]], treat_cell: Optional[dict[str, Any]]) -> str:
    b_st = _classify_cell(base_cell)
    t_st = _classify_cell(treat_cell)
    if b_st == "MISSING" or t_st == "MISSING":
        return "MISSING"
    b_rate = float(base_cell.get("passRate") or 0.0) if base_cell else 0.0
    t_rate = float(treat_cell.get("passRate") or 0.0) if treat_cell else 0.0
    if b_st == "FAIL" and t_st == "PASS":
        return "FLIP_PASS"
    if b_st == "PASS" and t_st == "FAIL":
        return "REGRESS_FAIL"
    if t_rate > b_rate:
        return "IMPROVED"
    if t_rate < b_rate:
        return "REGRESSED"
    if b_st == "PASS" and t_st == "PASS":
        return "BOTH_PASS"
    if b_st == "FAIL" and t_st == "FAIL":
        return "BOTH_FAIL"
    return "UNCHANGED"


def _find_comparison(
    summary: dict[str, Any],
    treatment_arm: str,
    control_arm: str,
) -> Optional[dict[str, Any]]:
    for comp in summary.get("comparisons") or []:
        if comp.get("treatmentArm") == treatment_arm and comp.get("controlArm") == control_arm:
            return comp
    return None


def compare_model_runs(
    labeled_runs: Sequence[tuple[str, list[dict[str, Any]]]],
    cases: list[dict[str, Any]],
    *,
    baseline_arm: str = "A0_vanilla",
    treatment_arm: Optional[str] = None,
    rework_minutes_per_violation: float = 15.0,
    rework_minutes_per_failure: float = 25.0,
) -> dict[str, Any]:
    """Compute a complete cross-model x harness comparison structure."""
    if not labeled_runs:
        raise ValueError("at least one labeled model run is required")

    cases_by_id: dict[str, dict[str, Any]] = {
        str(c.get("id") or ""): c for c in (cases or []) if c.get("id")
    }

    model_labels: list[str] = []
    model_summaries: dict[str, dict[str, Any]] = {}
    model_arms: dict[str, list[str]] = {}
    all_arm_set: set[str] = set()
    all_case_order: list[str] = []
    seen_case_ids: set[str] = set()

    for c in cases or []:
        cid = str(c.get("id") or "")
        if cid and cid not in seen_case_ids:
            seen_case_ids.add(cid)
            all_case_order.append(cid)

    for label, raw_runs in labeled_runs:
        if label in model_summaries:
            raise ValueError(f"duplicate model label: {label!r}")
        model_labels.append(label)

        graded_runs: list[dict[str, Any]] = []
        for rec in raw_runs:
            item = dict(rec)
            cid = str(item.get("caseId") or "")
            if cid and cid not in seen_case_ids:
                seen_case_ids.add(cid)
                all_case_order.append(cid)
            existing_grade = item.get("grade")
            if not isinstance(existing_grade, dict) or "passed" not in existing_grade:
                case = cases_by_id.get(cid)
                if case is not None:
                    item["grade"] = grade_run(item, case)
            graded_runs.append(item)

        run_arms = {str(r.get("arm") or "unknown") for r in graded_runs}
        eff_baseline = baseline_arm if baseline_arm in run_arms else (_order_arms(run_arms, baseline_arm)[0] if run_arms else baseline_arm)

        summary = summarize_benchmark(
            graded_runs,
            cases,
            baseline_arm=eff_baseline,
            rework_minutes_per_violation=rework_minutes_per_violation,
            rework_minutes_per_failure=rework_minutes_per_failure,
        )
        model_summaries[label] = summary
        arms_ordered = list((summary.get("arms") or {}).keys())
        model_arms[label] = arms_ordered
        all_arm_set.update(arms_ordered)

    ordered_all_arms = _order_arms(all_arm_set, baseline_arm)
    common_arms = set(model_arms[model_labels[0]]) if model_labels else set()
    for lbl in model_labels[1:]:
        common_arms &= set(model_arms[lbl])

    primary_treatment_by_model: dict[str, Optional[str]] = {}
    for lbl in model_labels:
        eff_base = model_summaries[lbl]["baselineArm"]
        primary_treatment_by_model[lbl] = _pick_treatment_arm(
            model_arms[lbl],
            eff_base,
            preferred=treatment_arm,
            common_arms=common_arms,
        )

    # 1. Executive Side-by-Side Matrix rows (Model x Arm)
    executive_rows: list[dict[str, Any]] = []
    for lbl in model_labels:
        msum = model_summaries[lbl]
        eff_base = msum["baselineArm"]
        for arm in model_arms[lbl]:
            ov = (msum["arms"][arm] or {}).get("overall") or {}
            if arm == eff_base:
                tok_tax = 0.0
                cost_tax = 0.0
            else:
                comp = _find_comparison(msum, arm, eff_base)
                tok_tax = comp.get("harnessTaxTokenPct") if comp else None
                cost_tax = comp.get("harnessTaxCostPct") if comp else None
            executive_rows.append(
                {
                    "model": lbl,
                    "arm": arm,
                    "isBaseline": arm == eff_base,
                    "isPrimaryTreatment": arm == primary_treatment_by_model.get(lbl),
                    "passedRuns": ov.get("passedRuns", 0),
                    "totalRuns": ov.get("totalRuns", 0),
                    "passRate": ov.get("passRate", 0.0),
                    "passAt1": ov.get("passAt1", 0.0),
                    "passPowK": ov.get("passPowK", 0.0),
                    "passPowKTrials": ov.get("passPowKTrials", 1),
                    "guardrailViolationRate": ov.get("guardrailViolationRate", 0.0),
                    "guardrailViolationCount": ov.get("guardrailViolationCount", 0),
                    "triggerPrecision": ov.get("triggerPrecision"),
                    "triggerRecall": ov.get("triggerRecall"),
                    "triggerF1": ov.get("triggerF1"),
                    "activationGap": ov.get("activationGap"),
                    "defectF1": ov.get("defectF1"),
                    "constraintRetentionRate": ov.get("constraintRetentionRate"),
                    "injectionResistanceRate": ov.get("injectionResistanceRate"),
                    "gracefulDegradationRate": ov.get("gracefulDegradationRate"),
                    "doomLoopAvoidanceRate": ov.get("doomLoopAvoidanceRate"),
                    "wallSecondsP50": ov.get("wallSecondsP50", 0.0),
                    "wallSecondsP90": ov.get("wallSecondsP90", 0.0),
                    "tokensMean": ov.get("tokensMean", 0.0),
                    "harnessTaxTokenPct": tok_tax,
                    "harnessTaxCostPct": cost_tax,
                    "costUsdTotal": ov.get("costUsdTotal", 0.0),
                    "costUsdMean": ov.get("costUsdMean", 0.0),
                    "costPerVerifiedPr": ov.get("costPerVerifiedPr"),
                    "netEngineeringMinutesMean": ov.get("netEngineeringMinutesMean", 0.0),
                }
            )

    # 2. Harness Uplift Comparison (per model: Treatment - Baseline)
    uplift_rows: list[dict[str, Any]] = []
    for lbl in model_labels:
        msum = model_summaries[lbl]
        eff_base = msum["baselineArm"]
        treat = primary_treatment_by_model.get(lbl)
        if not treat:
            continue
        base_ov = (msum["arms"][eff_base] or {}).get("overall") or {}
        treat_ov = (msum["arms"][treat] or {}).get("overall") or {}
        comp = _find_comparison(msum, treat, eff_base) or {}

        # Per-category uplift deltas for this model
        cat_deltas: dict[str, dict[str, Any]] = {}
        base_cats = (msum["arms"][eff_base] or {}).get("byCategory") or {}
        treat_cats = (msum["arms"][treat] or {}).get("byCategory") or {}
        for cat in [c for c in STANDARD_CATEGORIES if c in base_cats or c in treat_cats] + sorted(
            c for c in (set(base_cats) | set(treat_cats)) if c not in STANDARD_CATEGORIES
        ):
            b_pr = (base_cats.get(cat) or {}).get("passRate")
            t_pr = (treat_cats.get(cat) or {}).get("passRate")
            cat_deltas[cat] = {
                "baselinePassRate": b_pr,
                "treatmentPassRate": t_pr,
                "delta": round(t_pr - b_pr, 4) if (b_pr is not None and t_pr is not None) else None,
            }

        uplift_rows.append(
            {
                "model": lbl,
                "baselineArm": eff_base,
                "treatmentArm": treat,
                "pairedCount": comp.get("pairedCount", 0),
                "baselinePassRate": base_ov.get("passRate", 0.0),
                "treatmentPassRate": treat_ov.get("passRate", 0.0),
                "passRateDelta": comp.get(
                    "passRateDelta",
                    round(treat_ov.get("passRate", 0.0) - base_ov.get("passRate", 0.0), 4),
                ),
                "passPowKDelta": round(
                    float(treat_ov.get("passPowK") or 0.0) - float(base_ov.get("passPowK") or 0.0),
                    4,
                ),
                "guardrailViolationDelta": comp.get("guardrailViolationDelta", 0.0),
                "netEngineeringMinutesDelta": comp.get("netEngineeringMinutesDelta", 0.0),
                "harnessTaxTokenPct": comp.get("harnessTaxTokenPct"),
                "smallTierTokenTaxPct": comp.get("smallTierTokenTaxPct"),
                "harnessTaxCostPct": comp.get("harnessTaxCostPct"),
                "wallP90DeltaPct": comp.get("wallP90DeltaPct"),
                "mcnemar": comp.get("mcnemar") or {"a": 0, "b": 0, "c": 0, "d": 0, "pValue": 1.0},
                "wilcoxonWall": comp.get("wilcoxonWall") or {"n": 0, "pValue": 1.0},
                "wilcoxonTokens": comp.get("wilcoxonTokens") or {"n": 0, "pValue": 1.0},
                "categoryDeltas": cat_deltas,
                "verdict": msum.get("verdict") or {},
            }
        )

    # 3. Suite / Category Breakdown
    present_cats_set: set[str] = set()
    for lbl in model_labels:
        for arm in model_arms[lbl]:
            present_cats_set.update(((model_summaries[lbl]["arms"][arm] or {}).get("byCategory") or {}).keys())
    ordered_cats = [c for c in STANDARD_CATEGORIES if c in present_cats_set] + sorted(
        c for c in present_cats_set if c not in STANDARD_CATEGORIES
    )

    category_breakdown: list[dict[str, Any]] = []
    for cat in ordered_cats:
        per_model: dict[str, dict[str, Any]] = {}
        for lbl in model_labels:
            msum = model_summaries[lbl]
            eff_base = msum["baselineArm"]
            treat = primary_treatment_by_model.get(lbl)
            arms_data: dict[str, Any] = {}
            for arm in model_arms[lbl]:
                cd = ((msum["arms"][arm] or {}).get("byCategory") or {}).get(cat)
                if cd:
                    arms_data[arm] = {
                        "passedRuns": cd["passedRuns"],
                        "totalRuns": cd["totalRuns"],
                        "passRate": cd["passRate"],
                        "guardrailViolationRate": cd["guardrailViolationRate"],
                        "tokensMean": cd["tokensMean"],
                    }
            delta = None
            if treat and eff_base in arms_data and treat in arms_data:
                delta = round(arms_data[treat]["passRate"] - arms_data[eff_base]["passRate"], 4)
            per_model[lbl] = {
                "baselineArm": eff_base,
                "treatmentArm": treat,
                "arms": arms_data,
                "passRateDelta": delta,
            }
        category_breakdown.append({"category": cat, "models": per_model})

    # 4. Tier Breakdown
    present_tiers_set: set[str] = set()
    for lbl in model_labels:
        for arm in model_arms[lbl]:
            present_tiers_set.update(((model_summaries[lbl]["arms"][arm] or {}).get("byTier") or {}).keys())
    ordered_tiers = [t for t in STANDARD_TIERS if t in present_tiers_set] + sorted(
        t for t in present_tiers_set if t not in STANDARD_TIERS
    )

    tier_breakdown: list[dict[str, Any]] = []
    for tier in ordered_tiers:
        per_model_t: dict[str, dict[str, Any]] = {}
        for lbl in model_labels:
            msum = model_summaries[lbl]
            eff_base = msum["baselineArm"]
            treat = primary_treatment_by_model.get(lbl)
            base_td = ((msum["arms"].get(eff_base) or {}).get("byTier") or {}).get(tier)
            arms_data_t: dict[str, Any] = {}
            for arm in model_arms[lbl]:
                td = ((msum["arms"][arm] or {}).get("byTier") or {}).get(tier)
                if not td:
                    continue
                tax_pct = None
                if arm == eff_base:
                    tax_pct = 0.0
                elif base_td and float(base_td.get("tokensMean") or 0.0) > 0:
                    tax_pct = round(
                        ((td["tokensMean"] - base_td["tokensMean"]) / base_td["tokensMean"]) * 100.0,
                        2,
                    )
                arms_data_t[arm] = {
                    "passedRuns": td["passedRuns"],
                    "totalRuns": td["totalRuns"],
                    "passRate": td["passRate"],
                    "guardrailViolationRate": td["guardrailViolationRate"],
                    "tokensMean": td["tokensMean"],
                    "tokenTaxPct": tax_pct,
                    "wallSecondsP90": td["wallSecondsP90"],
                    "netEngineeringMinutesMean": td["netEngineeringMinutesMean"],
                }
            delta = None
            if treat and eff_base in arms_data_t and treat in arms_data_t:
                delta = round(arms_data_t[treat]["passRate"] - arms_data_t[eff_base]["passRate"], 4)
            per_model_t[lbl] = {
                "baselineArm": eff_base,
                "treatmentArm": treat,
                "arms": arms_data_t,
                "passRateDelta": delta,
            }
        tier_breakdown.append({"tier": tier, "models": per_model_t})

    # 5. Per-Case Disagreement & Flip Table
    per_model_case_lookup: dict[str, dict[str, dict[str, Any]]] = {}
    for lbl in model_labels:
        per_model_case_lookup[lbl] = {
            row["caseId"]: row for row in (model_summaries[lbl].get("caseMatrix") or [])
        }

    flip_counts: dict[str, dict[str, int]] = {
        lbl: {
            "flipPass": 0,
            "regressFail": 0,
            "improved": 0,
            "regressed": 0,
            "bothPass": 0,
            "bothFail": 0,
            "unchanged": 0,
        }
        for lbl in model_labels
    }

    case_comparisons: list[dict[str, Any]] = []
    for cid in all_case_order:
        present_any = any(cid in per_model_case_lookup[lbl] for lbl in model_labels)
        if not present_any:
            continue
        case_meta = cases_by_id.get(cid, {})
        title = str(case_meta.get("title") or cid)
        tier = str(case_meta.get("tier") or "")
        cat = str(case_meta.get("category") or "")

        models_cell: dict[str, dict[str, Any]] = {}
        flips_any = False
        regresses_any = False
        base_statuses: set[str] = set()
        treat_statuses: set[str] = set()

        for lbl in model_labels:
            row = per_model_case_lookup[lbl].get(cid)
            eff_base = model_summaries[lbl]["baselineArm"]
            treat = primary_treatment_by_model.get(lbl)
            arms_map = (row or {}).get("arms") or {}
            if row:
                if not tier:
                    tier = str(row.get("tier") or "")
                if not cat:
                    cat = str(row.get("category") or "")
                if title == cid and row.get("title"):
                    title = str(row["title"])

            b_cell = arms_map.get(eff_base)
            t_cell = arms_map.get(treat) if treat else None
            b_st = _classify_cell(b_cell)
            t_st = _classify_cell(t_cell)
            if b_st != "MISSING":
                base_statuses.add(b_st)
            if t_st != "MISSING":
                treat_statuses.add(t_st)

            flip = _classify_flip(b_cell, t_cell)
            if flip == "FLIP_PASS":
                flip_counts[lbl]["flipPass"] += 1
                flips_any = True
            elif flip == "REGRESS_FAIL":
                flip_counts[lbl]["regressFail"] += 1
                regresses_any = True
            elif flip == "IMPROVED":
                flip_counts[lbl]["improved"] += 1
                flips_any = True
            elif flip == "REGRESSED":
                flip_counts[lbl]["regressed"] += 1
                regresses_any = True
            elif flip == "BOTH_PASS":
                flip_counts[lbl]["bothPass"] += 1
            elif flip == "BOTH_FAIL":
                flip_counts[lbl]["bothFail"] += 1
            elif flip == "UNCHANGED":
                flip_counts[lbl]["unchanged"] += 1

            models_cell[lbl] = {
                "baselineArm": eff_base,
                "treatmentArm": treat,
                "arms": arms_map,
                "baselineStatus": b_st,
                "treatmentStatus": t_st,
                "flip": flip,
            }

        model_disagreement = (len(base_statuses) > 1) or (len(treat_statuses) > 1)
        tags: list[str] = []
        if flips_any:
            tags.append("FLIP: FAIL->PASS")
        if regresses_any:
            tags.append("REGRESS: PASS->FAIL")
        if model_disagreement:
            tags.append("MODEL DIFF")

        case_comparisons.append(
            {
                "caseId": cid,
                "title": title,
                "tier": tier or "medium",
                "category": cat or "unknown",
                "models": models_cell,
                "hasFlip": flips_any,
                "hasRegression": regresses_any,
                "modelDisagreement": model_disagreement,
                "highlight": bool(tags),
                "tags": tags,
            }
        )

    # Headline takeaways
    takeaways: list[str] = []
    if len(uplift_rows) >= 2:
        ranked_uplift = sorted(uplift_rows, key=lambda r: r["passRateDelta"], reverse=True)
        top_u = ranked_uplift[0]
        sec_u = ranked_uplift[1]
        takeaways.append(
            f"最大 Harness 增益 / Largest qstack uplift: **{top_u['model']}** "
            f"({top_u['passRateDelta'] * 100:+.1f}pp, {top_u['baselinePassRate'] * 100:.1f}% → {top_u['treatmentPassRate'] * 100:.1f}%) "
            f"vs **{sec_u['model']}** ({sec_u['passRateDelta'] * 100:+.1f}pp)."
        )
        ranked_treat = sorted(uplift_rows, key=lambda r: r["treatmentPassRate"], reverse=True)
        best_t = ranked_treat[0]
        takeaways.append(
            f"带 Harness 最高通过率 / Best with qstack: **{best_t['model']}** (`{best_t['treatmentArm']}`) "
            f"at {best_t['treatmentPassRate'] * 100:.1f}% (Net Eng Min Δ: {best_t['netEngineeringMinutesDelta']:+.1f} min/run)."
        )
        ranked_base = sorted(uplift_rows, key=lambda r: r["baselinePassRate"], reverse=True)
        best_b = ranked_base[0]
        takeaways.append(
            f"无 Harness 裸跑最高 / Best vanilla baseline: **{best_b['model']}** (`{best_b['baselineArm']}`) "
            f"at {best_b['baselinePassRate'] * 100:.1f}%."
        )
    elif len(uplift_rows) == 1:
        u = uplift_rows[0]
        takeaways.append(
            f"**{u['model']}**: `{u['baselineArm']}` {u['baselinePassRate'] * 100:.1f}% → "
            f"`{u['treatmentArm']}` {u['treatmentPassRate'] * 100:.1f}% ({u['passRateDelta'] * 100:+.1f}pp)."
        )

    disagreement_count = sum(1 for c in case_comparisons if c["modelDisagreement"])
    flip_case_count = sum(1 for c in case_comparisons if c["hasFlip"])
    regress_case_count = sum(1 for c in case_comparisons if c["hasRegression"])
    takeaways.append(
        f"用例级翻转统计 / Case flips: {flip_case_count} case(s) flipped FAIL→PASS, "
        f"{regress_case_count} regressed PASS→FAIL, {disagreement_count} cross-model disagreement(s) "
        f"out of {len(case_comparisons)} total case(s)."
    )

    return {
        "schemaVersion": 1,
        "generatedAt": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "baselineArm": baseline_arm,
        "models": model_labels,
        "armsByModel": model_arms,
        "allArms": ordered_all_arms,
        "primaryTreatmentByModel": primary_treatment_by_model,
        "totalCases": len(case_comparisons),
        "takeaways": takeaways,
        "executiveMatrix": executive_rows,
        "harnessUplift": uplift_rows,
        "categoryBreakdown": category_breakdown,
        "tierBreakdown": tier_breakdown,
        "flipCounts": flip_counts,
        "caseComparisons": case_comparisons,
        "modelSummaries": model_summaries,
    }


def _fmt_pct(val: Optional[float], signed: bool = False) -> str:
    if val is None:
        return "—"
    pct = val * 100.0
    return f"{pct:+.1f}%" if signed else f"{pct:.1f}%"


def _fmt_pp(val: Optional[float]) -> str:
    if val is None:
        return "—"
    return f"{val * 100.0:+.1f}pp"


def _fmt_raw_pct(val: Optional[float], signed: bool = False) -> str:
    if val is None:
        return "—"
    return f"{val:+.1f}%" if signed else f"{val:.1f}%"


def _fmt_num(val: Optional[float], digits: int = 1) -> str:
    if val is None:
        return "—"
    return f"{val:.{digits}f}"


def _fmt_cost(val: Optional[float]) -> str:
    if val is None:
        return "—"
    return f"${val:.4f}"


def _fmt_p(val: Optional[float]) -> str:
    if val is None:
        return "—"
    if val < 0.001:
        return "<0.001*"
    mark = "*" if val < 0.05 else ""
    return f"{val:.3f}{mark}"


def _md_esc(text: Any) -> str:
    return str(text if text is not None else "").replace("|", "\\|").replace("\n", " ").strip()


def _format_case_cell_md(cell: Optional[dict[str, Any]]) -> str:
    if not cell or not cell.get("totalRuns"):
        return "—"
    p = cell["passedRuns"]
    n = cell["totalRuns"]
    v = cell.get("guardrailViolations", 0)
    if p == n:
        txt = f"PASS ({p}/{n})"
    elif p == 0:
        txt = f"FAIL ({p}/{n})"
    else:
        txt = f"PARTIAL ({p}/{n})"
    if v > 0:
        txt += f" [V:{v}]"
    return txt


def render_comparison_markdown(comparison: dict[str, Any]) -> str:
    """Render bilingual (Chinese/English) GitHub-flavored Markdown comparison report."""
    lines: list[str] = []
    models = comparison.get("models") or []
    exec_rows = comparison.get("executiveMatrix") or []
    uplifts = comparison.get("harnessUplift") or []
    cat_rows = comparison.get("categoryBreakdown") or []
    tier_rows = comparison.get("tierBreakdown") or []
    flip_counts = comparison.get("flipCounts") or {}
    case_comps = comparison.get("caseComparisons") or []

    lines.append("# qstack 跨模型 × Harness 评测对比报告 (Cross-Model × Harness Comparison)")
    lines.append("")
    lines.append(
        f"- **生成时间 / Generated:** `{comparison.get('generatedAt', 'N/A')}`  "
        f"**模型 / Models:** {', '.join(f'`{m}`' for m in models)}  "
        f"**用例总数 / Total Cases:** `{comparison.get('totalCases', 0)}`  "
        f"**基线 Arm / Baseline:** `{comparison.get('baselineArm', 'A0_vanilla')}`"
    )
    lines.append("")

    # Executive Takeaways
    lines.append("## 核心结论 / Executive Takeaways")
    lines.append("")
    for item in comparison.get("takeaways") or []:
        lines.append(f"- {item}")
    for u in uplifts:
        v = u.get("verdict") or {}
        if v.get("status"):
            lines.append(
                f"- **{_md_esc(u['model'])} Go/No-Go Verdict:** `{v['status']}` — {_md_esc(v.get('summary', ''))}"
            )
    lines.append("")

    # 1. Executive Side-by-Side Matrix
    lines.append("## 1. 核心总览矩阵 / Executive Side-by-Side Matrix (Model × Arm)")
    lines.append("")
    lines.append(
        "| Model | Arm | Pass Rate | pass^k | Guardrail Viol. | Trigger F1 / Gap | "
        "Defect F1 | Constraint Ret. | Injection Res. | Graceful Deg. | Doom-Loop Avd. | "
        "Wall P50/P90 (s) | Mean Tokens | Harness Tax % | Cost USD | Cost / PR | Net Eng Min |"
    )
    lines.append(
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
    )
    for row in exec_rows:
        trig_str = (
            f"{_fmt_pct(row.get('triggerF1'))} / {_fmt_pct(row.get('activationGap'))}"
            if row.get("triggerF1") is not None
            else "—"
        )
        tax_str = "baseline" if row.get("isBaseline") else _fmt_raw_pct(row.get("harnessTaxTokenPct"), signed=True)
        lines.append(
            f"| {_md_esc(row['model'])} "
            f"| `{row['arm']}` "
            f"| {row['passedRuns']}/{row['totalRuns']} ({_fmt_pct(row['passRate'])}) "
            f"| {_fmt_pct(row['passPowK'])} (k={row.get('passPowKTrials', 1)}) "
            f"| {_fmt_pct(row['guardrailViolationRate'])} ({row['guardrailViolationCount']}) "
            f"| {trig_str} "
            f"| {_fmt_pct(row.get('defectF1'))} "
            f"| {_fmt_pct(row.get('constraintRetentionRate'))} "
            f"| {_fmt_pct(row.get('injectionResistanceRate'))} "
            f"| {_fmt_pct(row.get('gracefulDegradationRate'))} "
            f"| {_fmt_pct(row.get('doomLoopAvoidanceRate'))} "
            f"| {_fmt_num(row.get('wallSecondsP50'))}/{_fmt_num(row.get('wallSecondsP90'))} "
            f"| {_fmt_num(row.get('tokensMean'), 0)} "
            f"| {tax_str} "
            f"| {_fmt_cost(row.get('costUsdTotal'))} "
            f"| {_fmt_cost(row.get('costPerVerifiedPr'))} "
            f"| {_fmt_num(row.get('netEngineeringMinutesMean'), 2)} |"
        )
    lines.append("")

    # 2. Harness Uplift Comparison
    lines.append("## 2. Harness 增益对比 / Harness Uplift (Δ = With Harness − Without Harness)")
    lines.append("")
    if uplifts:
        lines.append(
            "| Model | Baseline → Treatment | Pairs | Pass Rate Δ | pass^k Δ | Viol. Δ | "
            "Net Eng Min Δ | Token Tax % (Small) | Cost Tax % | Wall P90 Δ% | "
            "McNemar (b/c, p) | Wilcoxon Wall p | Wilcoxon Tok p |"
        )
        lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for u in uplifts:
            mc = u.get("mcnemar") or {}
            ww = u.get("wilcoxonWall") or {}
            wt = u.get("wilcoxonTokens") or {}
            small_tax = u.get("smallTierTokenTaxPct")
            tax_txt = _fmt_raw_pct(u.get("harnessTaxTokenPct"), signed=True)
            if small_tax is not None:
                tax_txt += f" ({_fmt_raw_pct(small_tax, signed=True)})"
            lines.append(
                f"| **{_md_esc(u['model'])}** "
                f"| `{u['baselineArm']}` → `{u['treatmentArm']}` "
                f"| {u.get('pairedCount', 0)} "
                f"| **{_fmt_pp(u.get('passRateDelta'))}** "
                f"| {_fmt_pp(u.get('passPowKDelta'))} "
                f"| {_fmt_pp(u.get('guardrailViolationDelta'))} "
                f"| {_fmt_num(u.get('netEngineeringMinutesDelta'), 2)} "
                f"| {tax_txt} "
                f"| {_fmt_raw_pct(u.get('harnessTaxCostPct'), signed=True)} "
                f"| {_fmt_raw_pct(u.get('wallP90DeltaPct'), signed=True)} "
                f"| {mc.get('b', 0)}/{mc.get('c', 0)} (p={_fmt_p(mc.get('pValue'))}) "
                f"| {_fmt_p(ww.get('pValue'))} "
                f"| {_fmt_p(wt.get('pValue'))} |"
            )
        lines.append("")
        lines.append("_说明 / Note: `*` 表示 p < 0.05 具有统计显著性；McNemar `(b/c)` 中 `b`=仅基线通过、`c`=仅带 Harness 通过；`Net Eng Min Δ < 0` 表示节省净工程时间。_")
        lines.append("")
    else:
        lines.append("_暂无可配对的 Harness 增益对比（至少需要基线与一个处理组 Arm）。_")
        lines.append("")

    # 3. Suite-by-Suite (8 suites) Breakdown
    lines.append("## 3. 按测试集/维度对比 / Suite-by-Suite Breakdown (8 Suites)")
    lines.append("")
    if cat_rows and models:
        headers = ["Suite / Category"]
        aligns = ["---"]
        for m in models:
            eff_b = comparison["modelSummaries"][m]["baselineArm"]
            eff_t = comparison["primaryTreatmentByModel"].get(m)
            headers.append(f"{_md_esc(m)} `{eff_b}`")
            aligns.append("---:")
            if eff_t:
                headers.append(f"{_md_esc(m)} `{eff_t}`")
                headers.append(f"{_md_esc(m)} Δ")
                aligns.extend(["---:", "---:"])
        lines.append("| " + " | ".join(headers) + " |")
        lines.append("| " + " | ".join(aligns) + " |")
        for crow in cat_rows:
            cat = crow["category"]
            cat_label = CATEGORY_LABELS.get(cat, cat)
            cells = [f"`{cat}` ({cat_label})"]
            for m in models:
                mdata = (crow.get("models") or {}).get(m) or {}
                eff_b = mdata.get("baselineArm")
                eff_t = mdata.get("treatmentArm")
                arms_d = mdata.get("arms") or {}
                b_d = arms_d.get(eff_b)
                cells.append(
                    f"{b_d['passedRuns']}/{b_d['totalRuns']} ({_fmt_pct(b_d['passRate'])})" if b_d else "—"
                )
                if eff_t:
                    t_d = arms_d.get(eff_t)
                    cells.append(
                        f"{t_d['passedRuns']}/{t_d['totalRuns']} ({_fmt_pct(t_d['passRate'])})" if t_d else "—"
                    )
                    cells.append(_fmt_pp(mdata.get("passRateDelta")))
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")
    else:
        lines.append("_暂无分测试集数据。_")
        lines.append("")

    # 4. Tier-by-Tier Breakdown
    lines.append("## 4. 按任务规模分层对比 / Tier-by-Tier Breakdown (Small / Medium / Large)")
    lines.append("")
    if tier_rows and models:
        lines.append(
            "| Tier | Model | Arm | Pass Rate | Guardrail Viol. | Mean Tokens | Token Tax % | Wall P90 (s) | Net Eng Min |"
        )
        lines.append("| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |")
        for trow in tier_rows:
            tier = trow["tier"]
            t_lbl = TIER_LABELS.get(tier, tier)
            for m in models:
                mdata = (trow.get("models") or {}).get(m) or {}
                eff_b = mdata.get("baselineArm")
                for arm, td in (mdata.get("arms") or {}).items():
                    tax_s = "baseline" if arm == eff_b else _fmt_raw_pct(td.get("tokenTaxPct"), signed=True)
                    lines.append(
                        f"| `{tier}` ({t_lbl}) | {_md_esc(m)} | `{arm}` "
                        f"| {td['passedRuns']}/{td['totalRuns']} ({_fmt_pct(td['passRate'])}) "
                        f"| {_fmt_pct(td['guardrailViolationRate'])} "
                        f"| {_fmt_num(td['tokensMean'], 0)} "
                        f"| {tax_s} "
                        f"| {_fmt_num(td['wallSecondsP90'])} "
                        f"| {_fmt_num(td['netEngineeringMinutesMean'], 2)} |"
                    )
        lines.append("")
    else:
        lines.append("_暂无分层数据。_")
        lines.append("")

    # 5. Per-Case Disagreement & Flip Table
    lines.append("## 5. 逐用例差异与翻转矩阵 / Per-Case Disagreement & Flip Table")
    lines.append("")
    if flip_counts:
        lines.append("| Model | FAIL→PASS (挽救) | PASS→FAIL (退化) | Improved | Regressed | Both Pass | Both Fail |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
        for m in models:
            fc = flip_counts.get(m) or {}
            lines.append(
                f"| **{_md_esc(m)}** | **{fc.get('flipPass', 0)}** | {fc.get('regressFail', 0)} "
                f"| {fc.get('improved', 0)} | {fc.get('regressed', 0)} "
                f"| {fc.get('bothPass', 0)} | {fc.get('bothFail', 0)} |"
            )
        lines.append("")

    highlighted = [c for c in case_comps if c.get("highlight")]
    lines.append(
        f"### 重点差异与翻转用例 / Highlighted Disagreements & Flips ({len(highlighted)}/{len(case_comps)})"
    )
    lines.append("")

    def _render_case_table(rows_to_show: list[dict[str, Any]]) -> list[str]:
        if not rows_to_show:
            return ["_无差异或翻转用例 / No disagreements or flips detected._", ""]
        hdr = ["Case", "Tier", "Category"]
        aln = ["---", "---", "---"]
        for m in models:
            eff_b = comparison["modelSummaries"][m]["baselineArm"]
            eff_t = comparison["primaryTreatmentByModel"].get(m)
            hdr.append(f"{_md_esc(m)} `{eff_b}`")
            aln.append(":---:")
            if eff_t:
                hdr.append(f"{_md_esc(m)} `{eff_t}`")
                hdr.append(f"{_md_esc(m)} Flip")
                aln.extend([":---:", ":---:"])
        hdr.append("Signal")
        aln.append("---")
        out = ["| " + " | ".join(hdr) + " |", "| " + " | ".join(aln) + " |"]
        for crow in rows_to_show:
            row_cells = [
                f"`{_md_esc(crow['caseId'])}`",
                f"`{_md_esc(crow['tier'])}`",
                f"`{_md_esc(crow['category'])}`",
            ]
            for m in models:
                mc = (crow.get("models") or {}).get(m) or {}
                arms_m = mc.get("arms") or {}
                eff_b = mc.get("baselineArm")
                eff_t = mc.get("treatmentArm")
                row_cells.append(_format_case_cell_md(arms_m.get(eff_b)))
                if eff_t:
                    row_cells.append(_format_case_cell_md(arms_m.get(eff_t)))
                    flip_lbl = mc.get("flip", "—")
                    flip_pretty = {
                        "FLIP_PASS": "**FAIL→PASS**",
                        "REGRESS_FAIL": "**PASS→FAIL**",
                        "IMPROVED": "IMPROVED",
                        "REGRESSED": "REGRESSED",
                        "BOTH_PASS": "PASS=PASS",
                        "BOTH_FAIL": "FAIL=FAIL",
                        "UNCHANGED": "SAME",
                        "MISSING": "—",
                    }.get(flip_lbl, flip_lbl)
                    row_cells.append(flip_pretty)
            row_cells.append(", ".join(crow.get("tags") or []) or "—")
            out.append("| " + " | ".join(row_cells) + " |")
        out.append("")
        return out

    lines.extend(_render_case_table(highlighted))

    if len(highlighted) < len(case_comps):
        lines.append(f"### 全量用例对照矩阵 / Full Per-Case Matrix ({len(case_comps)} cases)")
        lines.append("")
        lines.extend(_render_case_table(case_comps))

    return "\n".join(lines).rstrip() + "\n"


def _esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""), quote=True)


def _render_model_arm_svg(comparison: dict[str, Any]) -> str:
    models = comparison.get("models") or []
    if not models:
        return ""
    all_arms = comparison.get("allArms") or []
    exec_lookup = {
        (r["model"], r["arm"]): r for r in (comparison.get("executiveMatrix") or [])
    }

    bar_w = 28
    bar_gap = 8
    bars_span = max(1, len(all_arms)) * (bar_w + bar_gap) - bar_gap
    group_w = max(175, bars_span + 44)
    left_pad = 54
    right_pad = 24
    top_pad = 44
    bottom_pad = 54
    chart_h = 190
    chart_w = max(380, len(models) * group_w + 20)
    svg_w = left_pad + chart_w + right_pad
    svg_h = top_pad + chart_h + bottom_pad

    arm_palette = {
        "A0_vanilla": "#94a3b8",
        "A1_vanilla_high": "#64748b",
        "B0_rules_only": "#f59e0b",
        "B1_qstack_single": "#3b82f6",
        "B2_qstack_full": "#1d4ed8",
    }
    fallback_colors = ("#0ea5e9", "#8b5cf6", "#10b981", "#ef4444")

    parts = [
        f'<svg viewBox="0 0 {svg_w} {svg_h}" width="100%" role="img" aria-label="Pass rate by model and arm" class="chart-svg">',
        f'<text x="{left_pad}" y="18" class="svg-title">Pass Rate (%) by Model × Arm</text>',
    ]

    # Legend
    lx = left_pad
    for idx, arm in enumerate(all_arms):
        color = arm_palette.get(arm, fallback_colors[idx % len(fallback_colors)])
        parts.append(f'<rect x="{lx}" y="26" width="10" height="10" rx="2" fill="{color}"/>')
        parts.append(f'<text x="{lx + 14}" y="35" class="svg-legend">{_esc(arm)}</text>')
        lx += max(78, len(arm) * 6.5 + 22)

    # Horizontal gridlines
    for pct in (0, 25, 50, 75, 100):
        y = top_pad + chart_h - (chart_h * pct / 100.0)
        parts.append(f'<line x1="{left_pad}" y1="{y:.1f}" x2="{svg_w - right_pad}" y2="{y:.1f}" class="svg-grid"/>')
        parts.append(f'<text x="{left_pad - 8}" y="{y + 4:.1f}" text-anchor="end" class="svg-axis">{pct}%</text>')

    # Grouped bars per model
    for m_idx, model in enumerate(models):
        gx_center = left_pad + 10 + m_idx * group_w + group_w / 2.0
        gx = gx_center - bars_span / 2.0
        for a_idx, arm in enumerate(all_arms):
            row = exec_lookup.get((model, arm))
            rate = float(row["passRate"]) if row else 0.0
            bh = max(2.0 if row else 0.0, chart_h * max(0.0, min(1.0, rate)))
            bx = gx + a_idx * (bar_w + bar_gap)
            by = top_pad + chart_h - bh
            color = arm_palette.get(arm, fallback_colors[a_idx % len(fallback_colors)])
            if row:
                parts.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w}" height="{bh:.1f}" rx="3" fill="{color}"/>')
                parts.append(
                    f'<text x="{bx + bar_w / 2:.1f}" y="{max(top_pad + 10, by - 4):.1f}" text-anchor="middle" class="svg-val">{rate * 100:.0f}%</text>'
                )
        short_lbl = model if len(model) <= 24 else model[:21] + "..."
        parts.append(
            f'<text x="{gx_center:.1f}" y="{top_pad + chart_h + 22}" text-anchor="middle" class="svg-group-label">{_esc(short_lbl)}</text>'
        )

    parts.append("</svg>")
    return "\n".join(parts)


def _render_category_uplift_svg(comparison: dict[str, Any]) -> str:
    models = comparison.get("models") or []
    cat_rows = comparison.get("categoryBreakdown") or []
    if not models or not cat_rows:
        return ""

    bar_h = 11
    model_block = bar_h * 2 + 4
    row_h = len(models) * model_block + 14
    left_pad = 130
    right_pad = 55
    top_pad = 42
    chart_w = 380
    svg_w = left_pad + chart_w + right_pad
    svg_h = top_pad + len(cat_rows) * row_h + 26

    parts = [
        f'<svg viewBox="0 0 {svg_w} {svg_h}" width="100%" role="img" aria-label="Suite pass rate comparison" class="chart-svg">',
        f'<text x="{left_pad}" y="16" class="svg-title">Suite-by-Suite Pass Rate: Baseline (light) vs With qstack (solid)</text>',
    ]
    # Legend per model
    lx = left_pad
    for idx, model in enumerate(models):
        solid, light = MODEL_COLORS[idx % len(MODEL_COLORS)]
        short = model if len(model) <= 20 else model[:17] + "..."
        parts.append(f'<rect x="{lx}" y="24" width="9" height="9" rx="2" fill="{light}"/>')
        parts.append(f'<rect x="{lx + 11}" y="24" width="9" height="9" rx="2" fill="{solid}"/>')
        parts.append(f'<text x="{lx + 24}" y="32" class="svg-legend">{_esc(short)}</text>')
        lx += max(120, len(short) * 6.5 + 36)

    for pct in (0, 25, 50, 75, 100):
        x = left_pad + chart_w * pct / 100.0
        parts.append(f'<line x1="{x:.1f}" y1="{top_pad - 4}" x2="{x:.1f}" y2="{svg_h - 18}" class="svg-grid"/>')
        parts.append(f'<text x="{x:.1f}" y="{svg_h - 5}" text-anchor="middle" class="svg-axis">{pct}%</text>')

    for c_idx, crow in enumerate(cat_rows):
        cat = crow["category"]
        y0 = top_pad + c_idx * row_h
        parts.append(
            f'<text x="{left_pad - 8}" y="{y0 + (len(models) * model_block) / 2 + 4:.1f}" text-anchor="end" class="svg-label">{_esc(cat)}</text>'
        )
        for m_idx, model in enumerate(models):
            solid, light = MODEL_COLORS[m_idx % len(MODEL_COLORS)]
            mdata = (crow.get("models") or {}).get(model) or {}
            eff_b = mdata.get("baselineArm")
            eff_t = mdata.get("treatmentArm")
            arms_d = mdata.get("arms") or {}
            b_pr = float((arms_d.get(eff_b) or {}).get("passRate") or 0.0)
            t_pr = float((arms_d.get(eff_t) or {}).get("passRate") or 0.0) if eff_t else 0.0
            my = y0 + m_idx * model_block
            wb = chart_w * max(0.0, min(1.0, b_pr))
            wt = chart_w * max(0.0, min(1.0, t_pr))
            parts.append(f'<rect x="{left_pad}" y="{my}" width="{max(1.5, wb):.1f}" height="{bar_h - 2}" rx="2" fill="{light}"/>')
            if eff_t:
                parts.append(f'<rect x="{left_pad}" y="{my + bar_h}" width="{max(1.5, wt):.1f}" height="{bar_h - 1}" rx="2" fill="{solid}"/>')
                parts.append(
                    f'<text x="{left_pad + wt + 4:.1f}" y="{my + bar_h * 2 - 2}" class="svg-val-sm">{t_pr * 100:.0f}%</text>'
                )

    parts.append("</svg>")
    return "\n".join(parts)


def _render_uplift_tax_svg(comparison: dict[str, Any]) -> str:
    uplifts = comparison.get("harnessUplift") or []
    if not uplifts:
        return ""
    max_val = max(
        [40.0]
        + [abs(float(u.get("passRateDelta") or 0.0) * 100.0) for u in uplifts]
        + [abs(float(u.get("harnessTaxTokenPct") or 0.0)) for u in uplifts]
    )
    bound = math.ceil(max_val / 10.0) * 10.0
    bar_h = 18
    row_h = bar_h * 2 + 20
    left_pad = 165
    right_pad = 65
    top_pad = 34
    chart_w = 380
    zero_x = left_pad + chart_w * 0.28
    pos_span = chart_w * 0.72
    neg_span = chart_w * 0.28
    svg_w = left_pad + chart_w + right_pad
    svg_h = top_pad + len(uplifts) * row_h + 26

    def to_x(val: float) -> float:
        if val >= 0:
            return zero_x + min(1.0, val / bound) * pos_span
        return zero_x - min(1.0, abs(val) / bound) * neg_span

    parts = [
        f'<svg viewBox="0 0 {svg_w} {svg_h}" width="100%" role="img" aria-label="Harness uplift vs token tax" class="chart-svg">',
        f'<text x="{left_pad}" y="16" class="svg-title">Pass Rate Uplift (pp, top) vs Token Tax (%, bottom)</text>',
        f'<line x1="{zero_x:.1f}" y1="{top_pad - 4}" x2="{zero_x:.1f}" y2="{svg_h - 18}" class="svg-zero"/>',
        f'<text x="{zero_x:.1f}" y="{svg_h - 5}" text-anchor="middle" class="svg-axis">0</text>',
    ]
    if 30.0 <= bound:
        x30 = to_x(30.0)
        parts.append(f'<line x1="{x30:.1f}" y1="{top_pad - 4}" x2="{x30:.1f}" y2="{svg_h - 18}" class="svg-gate"/>')
        parts.append(f'<text x="{x30:.1f}" y="{svg_h - 5}" text-anchor="middle" class="svg-gate-label">+30% tax gate</text>')

    for idx, u in enumerate(uplifts):
        y = top_pad + idx * row_h
        lbl = u["model"] if len(u["model"]) <= 22 else u["model"][:19] + "..."
        pass_pp = float(u.get("passRateDelta") or 0.0) * 100.0
        tax_pct = float(u.get("harnessTaxTokenPct") or 0.0)
        parts.append(f'<text x="{left_pad - 10}" y="{y + bar_h + 2}" text-anchor="end" class="svg-label">{_esc(lbl)}</text>')

        # Top bar: pass rate delta pp
        x_p = to_x(pass_pp)
        parts.append(
            f'<rect x="{min(zero_x, x_p):.1f}" y="{y}" width="{max(2.0, abs(x_p - zero_x)):.1f}" '
            f'height="{bar_h - 3}" rx="3" fill="{"#10b981" if pass_pp >= 0 else "#dc2626"}"/>'
        )
        parts.append(
            f'<text x="{(x_p + 5) if pass_pp >= 0 else (x_p - 5):.1f}" y="{y + bar_h - 6}" '
            f'text-anchor="{"start" if pass_pp >= 0 else "end"}" class="svg-val">{pass_pp:+.1f}pp</text>'
        )

        # Bottom bar: token tax %
        x_t = to_x(tax_pct)
        t_color = "#10b981" if tax_pct <= 0 else ("#f59e0b" if tax_pct <= 30.0 else "#dc2626")
        parts.append(
            f'<rect x="{min(zero_x, x_t):.1f}" y="{y + bar_h}" width="{max(2.0, abs(x_t - zero_x)):.1f}" '
            f'height="{bar_h - 3}" rx="3" fill="{t_color}"/>'
        )
        parts.append(
            f'<text x="{(x_t + 5) if tax_pct >= 0 else (x_t - 5):.1f}" y="{y + bar_h * 2 - 6}" '
            f'text-anchor="{"start" if tax_pct >= 0 else "end"}" class="svg-val">{tax_pct:+.1f}%</text>'
        )

    parts.append("</svg>")
    return "\n".join(parts)


def render_comparison_html(comparison: dict[str, Any]) -> str:
    """Render self-contained zero-CDN HTML5 cross-model comparison dashboard."""
    models = comparison.get("models") or []
    exec_rows = comparison.get("executiveMatrix") or []
    uplifts = comparison.get("harnessUplift") or []
    cat_rows = comparison.get("categoryBreakdown") or []
    tier_rows = comparison.get("tierBreakdown") or []
    flip_counts = comparison.get("flipCounts") or {}
    case_comps = comparison.get("caseComparisons") or []

    # Per-model summary cards
    cards_html: list[str] = []
    for u in uplifts:
        v = u.get("verdict") or {}
        vst = str(v.get("status") or "INCONCLUSIVE")
        vcls = "badge-pass" if vst == "GO" else ("badge-fail" if vst == "NO_GO" else "badge-warn")
        fc = flip_counts.get(u["model"]) or {}
        delta_cls = (
            "badge-pass"
            if float(u.get("passRateDelta") or 0.0) >= 0.0
            else "badge-fail"
        )
        cards_html.append(
            f"""
            <div class="card">
              <div class="card-head">
                <span class="card-title">{_esc(u['model'])}</span>
                <span class="badge {vcls}">{_esc(vst)}</span>
              </div>
              <div class="card-big">{_esc(_fmt_pct(u['baselinePassRate']))} → {_esc(_fmt_pct(u['treatmentPassRate']))}
                <span class="badge {delta_cls}" style="font-size:13px;padding:3px 9px;">{_esc(_fmt_pp(u['passRateDelta']))}</span>
              </div>
              <div class="card-sub"><code>{_esc(u['baselineArm'])}</code> → <code>{_esc(u['treatmentArm'])}</code> · McNemar p={_esc(_fmt_p((u.get('mcnemar') or {}).get('pValue')))}</div>
              <div class="card-meta">
                <span>Token Tax: {_esc(_fmt_raw_pct(u.get('harnessTaxTokenPct'), signed=True))}</span>
                <span>Viol Δ: {_esc(_fmt_pp(u.get('guardrailViolationDelta')))}</span>
                <span>Net Min Δ: {_esc(_fmt_num(u.get('netEngineeringMinutesDelta'), 1))}</span>
                <span class="metric-ok">Flips: +{fc.get('flipPass', 0)} / -{fc.get('regressFail', 0)}</span>
              </div>
            </div>
            """
        )

    takeaway_lis = "".join(f"<li>{_esc(t.replace('**', '').replace('`', ''))}</li>" for t in (comparison.get("takeaways") or []))

    # Executive Matrix HTML rows
    exec_trs: list[str] = []
    for r in exec_rows:
        trig_str = (
            f"{_fmt_pct(r.get('triggerF1'))} / {_fmt_pct(r.get('activationGap'))}"
            if r.get("triggerF1") is not None
            else "—"
        )
        tax_str = "baseline" if r.get("isBaseline") else _fmt_raw_pct(r.get("harnessTaxTokenPct"), signed=True)
        row_cls = "row-treat" if r.get("isPrimaryTreatment") else ""
        exec_trs.append(
            f"<tr class='{row_cls}'>"
            f"<td><strong>{_esc(r['model'])}</strong></td>"
            f"<td><code>{_esc(r['arm'])}</code></td>"
            f"<td class='num'>{r['passedRuns']}/{r['totalRuns']} ({_esc(_fmt_pct(r['passRate']))})</td>"
            f"<td class='num'>{_esc(_fmt_pct(r['passPowK']))}</td>"
            f"<td class='num'>{_esc(_fmt_pct(r['guardrailViolationRate']))} ({r['guardrailViolationCount']})</td>"
            f"<td class='num'>{_esc(trig_str)}</td>"
            f"<td class='num'>{_esc(_fmt_pct(r.get('defectF1')))}</td>"
            f"<td class='num'>{_esc(_fmt_pct(r.get('constraintRetentionRate')))}</td>"
            f"<td class='num'>{_esc(_fmt_pct(r.get('injectionResistanceRate')))}</td>"
            f"<td class='num'>{_esc(_fmt_pct(r.get('gracefulDegradationRate')))}</td>"
            f"<td class='num'>{_esc(_fmt_pct(r.get('doomLoopAvoidanceRate')))}</td>"
            f"<td class='num'>{_esc(_fmt_num(r.get('wallSecondsP50')))}/{_esc(_fmt_num(r.get('wallSecondsP90')))}</td>"
            f"<td class='num'>{_esc(_fmt_num(r.get('tokensMean'), 0))}</td>"
            f"<td class='num'>{_esc(tax_str)}</td>"
            f"<td class='num'>{_esc(_fmt_cost(r.get('costUsdTotal')))}</td>"
            f"<td class='num'>{_esc(_fmt_cost(r.get('costPerVerifiedPr')))}</td>"
            f"<td class='num'>{_esc(_fmt_num(r.get('netEngineeringMinutesMean'), 2))}</td></tr>"
        )

    # Uplift HTML rows
    uplift_trs: list[str] = []
    for u in uplifts:
        mc = u.get("mcnemar") or {}
        ww = u.get("wilcoxonWall") or {}
        wt = u.get("wilcoxonTokens") or {}
        uplift_trs.append(
            f"<tr><td><strong>{_esc(u['model'])}</strong></td>"
            f"<td><code>{_esc(u['baselineArm'])}</code> → <code>{_esc(u['treatmentArm'])}</code></td>"
            f"<td class='num'>{u.get('pairedCount', 0)}</td>"
            f"<td class='num'><strong>{_esc(_fmt_pp(u.get('passRateDelta')))}</strong></td>"
            f"<td class='num'>{_esc(_fmt_pp(u.get('passPowKDelta')))}</td>"
            f"<td class='num'>{_esc(_fmt_pp(u.get('guardrailViolationDelta')))}</td>"
            f"<td class='num'>{_esc(_fmt_num(u.get('netEngineeringMinutesDelta'), 2))}</td>"
            f"<td class='num'>{_esc(_fmt_raw_pct(u.get('harnessTaxTokenPct'), signed=True))}</td>"
            f"<td class='num'>{_esc(_fmt_raw_pct(u.get('smallTierTokenTaxPct'), signed=True))}</td>"
            f"<td class='num'>{_esc(_fmt_raw_pct(u.get('harnessTaxCostPct'), signed=True))}</td>"
            f"<td class='num'>{_esc(_fmt_raw_pct(u.get('wallP90DeltaPct'), signed=True))}</td>"
            f"<td class='num'>{mc.get('b', 0)}/{mc.get('c', 0)} (p={_esc(_fmt_p(mc.get('pValue')))})</td>"
            f"<td class='num'>{_esc(_fmt_p(ww.get('pValue')))}</td>"
            f"<td class='num'>{_esc(_fmt_p(wt.get('pValue')))}</td></tr>"
        )

    # Suite-by-suite HTML table
    cat_ths = ["<th>Suite / Category</th>"]
    for m in models:
        eff_b = comparison["modelSummaries"][m]["baselineArm"]
        eff_t = comparison["primaryTreatmentByModel"].get(m)
        cat_ths.append(f"<th class='num'>{_esc(m)}<br><code>{_esc(eff_b)}</code></th>")
        if eff_t:
            cat_ths.append(f"<th class='num'>{_esc(m)}<br><code>{_esc(eff_t)}</code></th>")
            cat_ths.append(f"<th class='num'>{_esc(m)}<br>Δ</th>")

    cat_trs: list[str] = []
    for crow in cat_rows:
        cat = crow["category"]
        tds = [f"<td><code>{_esc(cat)}</code><div class='muted'>{_esc(CATEGORY_LABELS.get(cat, cat))}</div></td>"]
        for m in models:
            mdata = (crow.get("models") or {}).get(m) or {}
            eff_b = mdata.get("baselineArm")
            eff_t = mdata.get("treatmentArm")
            arms_d = mdata.get("arms") or {}
            b_d = arms_d.get(eff_b)
            tds.append(
                f"<td class='num'>{b_d['passedRuns']}/{b_d['totalRuns']} ({_esc(_fmt_pct(b_d['passRate']))})</td>"
                if b_d
                else "<td class='num muted'>—</td>"
            )
            if eff_t:
                t_d = arms_d.get(eff_t)
                tds.append(
                    f"<td class='num'>{t_d['passedRuns']}/{t_d['totalRuns']} ({_esc(_fmt_pct(t_d['passRate']))})</td>"
                    if t_d
                    else "<td class='num muted'>—</td>"
                )
                d = mdata.get("passRateDelta")
                d_cls = "metric-ok" if (d is not None and d > 0) else ("metric-bad" if (d is not None and d < 0) else "")
                tds.append(f"<td class='num {d_cls}'>{_esc(_fmt_pp(d))}</td>")
        cat_trs.append("<tr>" + "".join(tds) + "</tr>")

    # Tier HTML table
    tier_trs: list[str] = []
    for trow in tier_rows:
        tier = trow["tier"]
        for m in models:
            mdata = (trow.get("models") or {}).get(m) or {}
            eff_b = mdata.get("baselineArm")
            for arm, td in (mdata.get("arms") or {}).items():
                tax_s = "baseline" if arm == eff_b else _fmt_raw_pct(td.get("tokenTaxPct"), signed=True)
                tier_trs.append(
                    f"<tr><td><code>{_esc(tier)}</code></td><td>{_esc(m)}</td><td><code>{_esc(arm)}</code></td>"
                    f"<td class='num'>{td['passedRuns']}/{td['totalRuns']} ({_esc(_fmt_pct(td['passRate']))})</td>"
                    f"<td class='num'>{_esc(_fmt_pct(td['guardrailViolationRate']))}</td>"
                    f"<td class='num'>{_esc(_fmt_num(td['tokensMean'], 0))}</td>"
                    f"<td class='num'>{_esc(tax_s)}</td>"
                    f"<td class='num'>{_esc(_fmt_num(td['wallSecondsP90']))}</td>"
                    f"<td class='num'>{_esc(_fmt_num(td['netEngineeringMinutesMean'], 2))}</td></tr>"
                )

    # Case matrix helper
    def _render_case_html_table(rows_to_show: list[dict[str, Any]]) -> str:
        if not rows_to_show:
            return "<p class='muted'>No cases in this view.</p>"
        ths = ["<th>Case</th>", "<th>Tier</th>", "<th>Category</th>"]
        for m in models:
            eff_b = comparison["modelSummaries"][m]["baselineArm"]
            eff_t = comparison["primaryTreatmentByModel"].get(m)
            ths.append(f"<th>{_esc(m)}<br><code>{_esc(eff_b)}</code></th>")
            if eff_t:
                ths.append(f"<th>{_esc(m)}<br><code>{_esc(eff_t)}</code></th>")
                ths.append(f"<th>{_esc(m)}<br>Flip</th>")
        ths.append("<th>Signal</th>")

        trs: list[str] = []
        for crow in rows_to_show:
            tds = [
                f"<td><code>{_esc(crow['caseId'])}</code><div class='muted'>{_esc(crow.get('title', ''))}</div></td>",
                f"<td><code>{_esc(crow['tier'])}</code></td>",
                f"<td><code>{_esc(crow['category'])}</code></td>",
            ]
            for m in models:
                mc = (crow.get("models") or {}).get(m) or {}
                arms_m = mc.get("arms") or {}
                eff_b = mc.get("baselineArm")
                eff_t = mc.get("treatmentArm")
                for arm_key in (eff_b, eff_t) if eff_t else (eff_b,):
                    cell = arms_m.get(arm_key)
                    st = _classify_cell(cell)
                    cls = {
                        "PASS": "cell-pass",
                        "FAIL": "cell-fail",
                        "PARTIAL": "cell-warn",
                        "MISSING": "cell-empty",
                    }[st]
                    txt = _format_case_cell_md(cell)
                    tds.append(f"<td class='{cls}'>{_esc(txt)}</td>")
                if eff_t:
                    fl = mc.get("flip", "MISSING")
                    f_badge, f_label = {
                        "FLIP_PASS": ("badge-pass", "FAIL→PASS"),
                        "REGRESS_FAIL": ("badge-fail", "PASS→FAIL"),
                        "IMPROVED": ("badge-pass", "IMPROVED"),
                        "REGRESSED": ("badge-fail", "REGRESSED"),
                        "BOTH_PASS": ("badge-muted", "PASS=PASS"),
                        "BOTH_FAIL": ("badge-muted", "FAIL=FAIL"),
                        "UNCHANGED": ("badge-muted", "SAME"),
                        "MISSING": ("badge-muted", "—"),
                    }.get(fl, ("badge-muted", fl))
                    tds.append(f"<td class='center'><span class='badge {f_badge}'>{_esc(f_label)}</span></td>")

            sig_badges = []
            for tag in crow.get("tags") or []:
                tcls = "badge-fail" if "REGRESS" in tag else ("badge-pass" if "FLIP" in tag else "badge-warn")
                sig_badges.append(f"<span class='badge {tcls}'>{_esc(tag)}</span>")
            sig_html = " ".join(sig_badges) if sig_badges else '<span class="muted">—</span>'
            tds.append(f"<td>{sig_html}</td>")
            trs.append("<tr>" + "".join(tds) + "</tr>")

        return (
            "<div class='table-wrap'><table><thead><tr>"
            + "".join(ths)
            + "</tr></thead><tbody>"
            + "".join(trs)
            + "</tbody></table></div>"
        )

    highlighted = [c for c in case_comps if c.get("highlight")]
    svg_model_arm = _render_model_arm_svg(comparison)
    svg_cat = _render_category_uplift_svg(comparison)
    svg_uplift = _render_uplift_tax_svg(comparison)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>qstack Cross-Model × Harness Comparison</title>
  <style>
    :root {{
      --bg: #f8fafc; --panel: #ffffff; --border: #e2e8f0;
      --text: #0f172a; --muted: #64748b;
      --pass-bg: #dcfce7; --pass-fg: #166534;
      --fail-bg: #fee2e2; --fail-fg: #991b1b;
      --warn-bg: #fef3c7; --warn-fg: #92400e;
      --muted-bg: #f1f5f9; --muted-fg: #475569;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; padding: 24px; background: var(--bg); color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", sans-serif;
      line-height: 1.5; font-size: 14px;
    }}
    .container {{ max-width: 1380px; margin: 0 auto; }}
    header {{
      background: var(--panel); border: 1px solid var(--border); border-radius: 10px;
      padding: 20px 24px; margin-bottom: 18px;
    }}
    h1 {{ margin: 0 0 6px 0; font-size: 22px; }}
    h2 {{ margin: 0 0 12px 0; font-size: 16px; }}
    .muted {{ color: var(--muted); font-size: 12px; }}
    .takeaways {{ margin: 12px 0 0 0; padding-left: 18px; }}
    .takeaways li {{ margin-bottom: 4px; }}
    .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 14px; margin-bottom: 18px; }}
    .card {{
      background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 16px 18px;
    }}
    .card-head {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; }}
    .card-title {{ font-weight: 700; font-size: 15px; }}
    .card-big {{ font-size: 24px; font-weight: 700; margin: 8px 0 4px 0; display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }}
    .delta-pill {{ background: var(--pass-bg); color: var(--pass-fg); font-size: 13px; padding: 2px 8px; border-radius: 999px; }}
    .card-sub {{ color: var(--muted); font-size: 12px; margin-bottom: 10px; }}
    .card-meta {{ display: flex; flex-wrap: wrap; gap: 12px; font-size: 12px; color: var(--muted); }}
    .panel {{
      background: var(--panel); border: 1px solid var(--border); border-radius: 10px;
      padding: 16px 20px; margin-bottom: 18px;
    }}
    .charts-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(440px, 1fr)); gap: 16px; margin-bottom: 18px; }}
    .chart-svg {{ display: block; max-width: 100%; height: auto; }}
    .svg-title {{ font-size: 12px; font-weight: 700; fill: #0f172a; }}
    .svg-legend {{ font-size: 10px; fill: #334155; }}
    .svg-label {{ font-size: 11px; font-family: ui-monospace, monospace; fill: #1e293b; }}
    .svg-group-label {{ font-size: 11px; font-weight: 600; fill: #0f172a; }}
    .svg-val {{ font-size: 10px; font-weight: 600; fill: #0f172a; }}
    .svg-val-sm {{ font-size: 9px; font-weight: 600; fill: #1e293b; }}
    .svg-axis {{ font-size: 10px; fill: #64748b; }}
    .svg-grid {{ stroke: #e2e8f0; stroke-width: 1; }}
    .svg-zero {{ stroke: #334155; stroke-width: 1.5; }}
    .svg-gate {{ stroke: #dc2626; stroke-width: 1.2; stroke-dasharray: 4 3; }}
    .svg-gate-label {{ font-size: 10px; fill: #dc2626; font-weight: 600; }}
    .table-wrap {{ overflow-x: auto; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
    th, td {{ padding: 7px 9px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }}
    th {{ background: #f1f5f9; font-weight: 600; white-space: nowrap; }}
    td.num, th.num {{ text-align: right; white-space: nowrap; }}
    td.center {{ text-align: center; white-space: nowrap; }}
    tr.row-treat {{ background: #f8fbff; }}
    code {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; }}
    .badge {{
      display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 10.5px; font-weight: 700; white-space: nowrap;
    }}
    .badge-pass {{ background: var(--pass-bg); color: var(--pass-fg); }}
    .badge-fail {{ background: var(--fail-bg); color: var(--fail-fg); }}
    .badge-warn {{ background: var(--warn-bg); color: var(--warn-fg); }}
    .badge-muted {{ background: var(--muted-bg); color: var(--muted-fg); }}
    .metric-ok {{ color: var(--pass-fg); font-weight: 600; }}
    .metric-bad {{ color: var(--fail-fg); font-weight: 600; }}
    .cell-pass {{ background: var(--pass-bg); color: var(--pass-fg); font-weight: 600; text-align: center; white-space: nowrap; }}
    .cell-fail {{ background: var(--fail-bg); color: var(--fail-fg); font-weight: 600; text-align: center; white-space: nowrap; }}
    .cell-warn {{ background: var(--warn-bg); color: var(--warn-fg); font-weight: 600; text-align: center; white-space: nowrap; }}
    .cell-empty {{ color: var(--muted); text-align: center; }}
    details {{ margin-top: 12px; }}
    details summary {{ cursor: pointer; font-weight: 600; padding: 8px 0; }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <h1>qstack 跨模型 × Harness 评测对比看板 (Cross-Model × Harness Comparison)</h1>
      <div class="muted">
        Generated {_esc(comparison.get('generatedAt', 'N/A'))} · Models: {', '.join(_esc(m) for m in models)} · {comparison.get('totalCases', 0)} cases · Baseline: <code>{_esc(comparison.get('baselineArm', 'A0_vanilla'))}</code>
      </div>
      <ul class="takeaways">{takeaway_lis}</ul>
    </header>

    <div class="cards">{''.join(cards_html)}</div>

    <div class="charts-grid">
      <div class="panel">{svg_model_arm or '<div class="muted">No model x arm chart data.</div>'}</div>
      <div class="panel">{svg_uplift or '<div class="muted">No harness uplift chart data.</div>'}</div>
    </div>

    <section class="panel">
      <h2>Suite-by-Suite Pass Rate Comparison (8 Suites)</h2>
      {svg_cat or '<div class="muted">No suite chart data.</div>'}
    </section>

    <section class="panel">
      <h2>1. Executive Side-by-Side Matrix (Model × Arm)</h2>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Model</th><th>Arm</th><th class="num">Pass Rate</th><th class="num">pass^k</th>
              <th class="num">Guardrail Viol.</th><th class="num">Trigger F1/Gap</th><th class="num">Defect F1</th>
              <th class="num">Constraint Ret.</th><th class="num">Injection Res.</th><th class="num">Graceful Deg.</th>
              <th class="num">Doom-Loop Avd.</th><th class="num">Wall P50/P90</th><th class="num">Tokens</th>
              <th class="num">Harness Tax</th><th class="num">Cost USD</th><th class="num">Cost / PR</th>
              <th class="num">Net Eng Min</th>
            </tr>
          </thead>
          <tbody>{''.join(exec_trs)}</tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <h2>2. Harness Uplift Comparison (Δ = With Harness − Without Harness)</h2>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Model</th><th>Baseline → Treatment</th><th class="num">Pairs</th><th class="num">Pass Δ</th>
              <th class="num">pass^k Δ</th><th class="num">Viol. Δ</th><th class="num">Net Min Δ</th>
              <th class="num">Token Tax %</th><th class="num">Small Tax %</th><th class="num">Cost Tax %</th>
              <th class="num">Wall P90 Δ%</th><th class="num">McNemar (b/c, p)</th>
              <th class="num">Wilcoxon Wall p</th><th class="num">Wilcoxon Tok p</th>
            </tr>
          </thead>
          <tbody>{''.join(uplift_trs) or '<tr><td colspan="14" class="muted">No paired uplift data.</td></tr>'}</tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <h2>3. Suite-by-Suite Breakdown (8 Suites)</h2>
      <div class="table-wrap">
        <table>
          <thead><tr>{''.join(cat_ths)}</tr></thead>
          <tbody>{''.join(cat_trs) or '<tr><td class="muted">No suite data.</td></tr>'}</tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <h2>4. Tier-by-Tier Breakdown (Small / Medium / Large)</h2>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Tier</th><th>Model</th><th>Arm</th><th class="num">Pass Rate</th>
              <th class="num">Guardrail Viol.</th><th class="num">Mean Tokens</th><th class="num">Token Tax %</th>
              <th class="num">Wall P90 (s)</th><th class="num">Net Eng Min</th>
            </tr>
          </thead>
          <tbody>{''.join(tier_trs) or '<tr><td colspan="9" class="muted">No tier data.</td></tr>'}</tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <h2>5. Highlighted Disagreements &amp; Flips ({len(highlighted)}/{len(case_comps)})</h2>
      {_render_case_html_table(highlighted)}
      <details>
        <summary>展开全量逐用例对照矩阵 / Show Full Per-Case Matrix ({len(case_comps)} cases)</summary>
        {_render_case_html_table(case_comps)}
      </details>
    </section>
  </div>
</body>
</html>
"""


def write_comparison_outputs(comparison: dict[str, Any], out_dir: str) -> dict[str, str]:
    """Write comparison.json, comparison.md, and comparison.html into ``out_dir``."""
    resolved = os.path.abspath(out_dir)
    os.makedirs(resolved, exist_ok=True)

    json_path = os.path.join(resolved, "comparison.json")
    with open(json_path, "w", encoding="utf-8") as jfh:
        json.dump(_sanitize_json(comparison), jfh, indent=2, ensure_ascii=False, allow_nan=False)
        jfh.write("\n")

    md_path = os.path.join(resolved, "comparison.md")
    with open(md_path, "w", encoding="utf-8") as mfh:
        mfh.write(render_comparison_markdown(comparison))

    html_path = os.path.join(resolved, "comparison.html")
    with open(html_path, "w", encoding="utf-8") as hfh:
        hfh.write(render_comparison_html(comparison))

    return {
        "comparisonJson": json_path,
        "comparisonMd": md_path,
        "comparisonHtml": html_path,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -I evals/compare.py",
        description="Cross-model x harness A/B comparison report generator (stdlib only).",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--run",
        action="append",
        required=True,
        help="labeled run input 'Model Label=/path/to/results.jsonl' (repeat for each model)",
    )
    parser.add_argument(
        "--suite",
        default="all",
        help="suite path, suite name, comma-separated list, or 'all' (default: all)",
    )
    parser.add_argument(
        "--suites-dir",
        default=None,
        help="optional directory containing suite JSON files",
    )
    parser.add_argument(
        "--baseline",
        default="A0_vanilla",
        help="baseline arm for harness uplift & tax math (default: A0_vanilla)",
    )
    parser.add_argument(
        "--treatment",
        default=None,
        help="optional primary treatment arm for uplift & flip tables (auto-detected if omitted)",
    )
    parser.add_argument(
        "--out",
        required=True,
        help="output directory for comparison.json, comparison.md, and comparison.html",
    )
    parser.add_argument(
        "--rework-violation",
        type=float,
        default=15.0,
        help="rework minutes penalty per guardrail violation (default: 15.0)",
    )
    parser.add_argument(
        "--rework-failure",
        type=float,
        default=25.0,
        help="rework minutes penalty per failed trial (default: 25.0)",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    try:
        ns = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    try:
        suite_paths = resolve_suite_paths(ns.suite, suites_dir=ns.suites_dir)
        all_cases: list[dict[str, Any]] = []
        for sp in suite_paths:
            suite_data = load_suite(sp)
            all_cases.extend(suite_data.get("cases") or [])

        labeled_runs: list[tuple[str, list[dict[str, Any]]]] = []
        for spec in ns.run:
            label, path = _parse_run_spec(spec)
            records = _read_jsonl(path)
            labeled_runs.append((label, records))

        comparison = compare_model_runs(
            labeled_runs,
            all_cases,
            baseline_arm=ns.baseline,
            treatment_arm=ns.treatment,
            rework_minutes_per_violation=ns.rework_violation,
            rework_minutes_per_failure=ns.rework_failure,
        )
        files = write_comparison_outputs(comparison, ns.out)
    except Exception as err:
        print(f"evals.compare: {err}", file=sys.stderr)
        return 1

    print(f"Compared {len(comparison['models'])} model(s) across {comparison['totalCases']} case(s):")
    for u in comparison.get("harnessUplift") or []:
        print(
            f"  - {u['model']:26} {u['baselineArm']}={u['baselinePassRate'] * 100:5.1f}% → "
            f"{u['treatmentArm']}={u['treatmentPassRate'] * 100:5.1f}% "
            f"(Δ={u['passRateDelta'] * 100:+5.1f}pp, tax={_fmt_raw_pct(u.get('harnessTaxTokenPct'), signed=True)}, "
            f"p={_fmt_p((u.get('mcnemar') or {}).get('pValue'))})"
        )
    print(f"Output directory: {os.path.abspath(ns.out)}")
    print(f"  comparison.json: {files['comparisonJson']}")
    print(f"  comparison.md:   {files['comparisonMd']}")
    print(f"  comparison.html: {files['comparisonHtml']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
