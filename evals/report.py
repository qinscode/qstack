"""Benchmark report generators (JSON, GitHub-flavored Markdown, self-contained HTML).

Python 3.12+ standard library only (safe under ``python3 -I``).
Zero external CDN, script, stylesheet, or image dependencies in HTML output.
"""

from __future__ import annotations

import base64
import html
import json
import math
import os
from collections import defaultdict
from typing import Any


def _sanitize_json_value(obj: Any) -> Any:
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {str(k): _sanitize_json_value(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json_value(v) for v in obj]
    return obj


def write_benchmark_json(summary: dict[str, Any], path: str) -> str:
    """Write strict RFC-8259 JSON summary to ``path`` and return the path."""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    clean = _sanitize_json_value(summary)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(clean, fh, indent=2, ensure_ascii=False, allow_nan=False)
        fh.write("\n")
    return str(path)


def _fmt_pct(val: float | None, signed: bool = False) -> str:
    if val is None:
        return "—"
    pct = val * 100.0
    return f"{pct:+.1f}%" if signed else f"{pct:.1f}%"


def _fmt_raw_pct(val: float | None, signed: bool = False) -> str:
    if val is None:
        return "—"
    return f"{val:+.1f}%" if signed else f"{val:.1f}%"


def _fmt_num(val: float | None, digits: int = 1) -> str:
    if val is None:
        return "—"
    return f"{val:.{digits}f}"


def _fmt_cost(val: float | None) -> str:
    if val is None:
        return "—"
    return f"${val:.4f}"


def _fmt_p(val: float | None) -> str:
    if val is None:
        return "—"
    if val < 0.001:
        return "<0.001*"
    mark = "*" if val < 0.05 else ""
    return f"{val:.3f}{mark}"


def _md_escape(text: Any) -> str:
    return str(text or "").replace("|", "\\|").replace("\n", " ").strip()


def _has_deliverable_metrics(arms: dict[str, dict[str, Any]]) -> bool:
    for arm_data in arms.values():
        ov = arm_data.get("overall") or {}
        dm = ov.get("deliverableMetrics")
        if isinstance(dm, dict) and any(
            dm.get(k) is not None
            for k in ("failToPassRate", "passToPassRate", "runtimeHttpPassRate", "browserE2ePassRate")
        ):
            return True
    return False


def _encode_png_data_uri(path: str, max_bytes: int = 450_000) -> str | None:
    if not path or not os.path.isfile(path):
        return None
    try:
        if os.path.getsize(path) > max_bytes:
            return None
        with open(path, "rb") as fh:
            b64 = base64.b64encode(fh.read()).decode("ascii")
        return f"data:image/png;base64,{b64}"
    except OSError:
        return None


def _render_visual_gallery_html(runs: list[dict[str, Any]], arm_names: list[str]) -> str:
    """Render a zero-JS, self-contained side-by-side screenshot gallery for WebApp/Runtime runs."""
    by_case_arm: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for r in runs or []:
        probe = (r.get("artifacts") or {}).get("runtimeProbe")
        if not isinstance(probe, dict):
            continue
        shots = [s for s in (probe.get("screenshots") or []) if isinstance(s, dict) and s.get("path")]
        if not shots:
            continue
        cid = str(r.get("caseId") or "")
        arm = str(r.get("arm") or "")
        # Prefer trial 1 for clean side-by-side visual comparison.
        if arm not in by_case_arm[cid] or int(r.get("trial") or 1) == 1:
            by_case_arm[cid][arm] = r

    if not by_case_arm:
        return ""

    blocks: list[str] = []
    for cid in sorted(by_case_arm.keys()):
        arm_map = by_case_arm[cid]
        cols: list[str] = []
        ordered = [a for a in arm_names if a in arm_map] + [a for a in sorted(arm_map) if a not in arm_names]
        for arm in ordered:
            r = arm_map[arm]
            probe = (r.get("artifacts") or {}).get("runtimeProbe") or {}
            browser = probe.get("browser") if isinstance(probe.get("browser"), dict) else {}
            grade = r.get("grade") or {}
            ok = bool(grade.get("passed"))
            badge_cls = "badge-pass" if ok else "badge-fail"
            c_err = len(browser.get("consoleErrors") or [])
            p_err = len(browser.get("pageErrors") or [])
            l_err = len(browser.get("layoutIssues") or [])
            http_checks = list(probe.get("httpChecks") or [])
            http_ok = sum(1 for c in http_checks if c.get("passed"))

            figs: list[str] = []
            for s in probe.get("screenshots") or []:
                uri = _encode_png_data_uri(str(s.get("path") or ""))
                sname = str(s.get("name") or "shot")
                vp = str(s.get("viewport") or "")
                if uri:
                    figs.append(
                        f"<figure class='shot-fig'>"
                        f"<img src='{uri}' alt='{_esc(arm)} {_esc(sname)}' class='shot-img'/>"
                        f"<figcaption>{_esc(sname)} <span class='muted'>({_esc(vp)})</span></figcaption>"
                        f"</figure>"
                    )
            if not figs:
                continue
            cols.append(
                f"<div class='gallery-col'>"
                f"<div class='gallery-head'><code>{_esc(arm)}</code> "
                f"<span class='badge {badge_cls}'>{'PASS' if ok else 'FAIL'}</span></div>"
                f"<div class='muted' style='margin-bottom:8px;'>"
                f"HTTP {http_ok}/{len(http_checks)} · Console {c_err + p_err} err · Layout {l_err} issue"
                f"</div>"
                f"{''.join(figs)}"
                f"</div>"
            )
        if cols:
            blocks.append(
                f"<details class='case-details' open>"
                f"<summary><code>{_esc(cid)}</code> <span class='muted'>({len(cols)} arm(s) captured)</span></summary>"
                f"<div class='gallery-grid'>{''.join(cols)}</div>"
                f"</details>"
            )

    if not blocks:
        return ""
    return (
        "<section class='panel'>"
        "<h2>Visual Deliverable Comparison (Side-by-Side Screenshots)</h2>"
        "<p class='muted' style='margin-top:-6px;'>Captured automatically during runtime browser probing (embedded offline PNGs, zero external assets).</p>"
        f"{''.join(blocks)}"
        "</section>"
    )


def _has_extra_metrics(arms: dict[str, dict[str, Any]]) -> bool:
    keys = (
        "defectF1",
        "constraintRetentionRate",
        "injectionResistanceRate",
        "gracefulDegradationRate",
        "doomLoopAvoidanceRate",
    )
    for arm_data in arms.values():
        ov = arm_data.get("overall") or {}
        if any(ov.get(k) is not None for k in keys):
            return True
    return False


def _blind_win_summary(blind_comparisons: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = defaultdict(lambda: {"wins": 0, "losses": 0, "ties": 0})
    for comp in blind_comparisons:
        arm_a = str(comp.get("armA") or "")
        arm_b = str(comp.get("armB") or "")
        winner = str(comp.get("winnerArm") or "tie")
        if winner == "tie":
            if arm_a:
                counts[arm_a]["ties"] += 1
            if arm_b:
                counts[arm_b]["ties"] += 1
        elif winner == arm_a:
            counts[arm_a]["wins"] += 1
            if arm_b:
                counts[arm_b]["losses"] += 1
        elif winner == arm_b:
            counts[arm_b]["wins"] += 1
            if arm_a:
                counts[arm_a]["losses"] += 1
    return dict(counts)


def render_markdown_report(
    summary: dict[str, Any],
    blind_comparisons: list[dict[str, Any]] | None = None,
) -> str:
    """Render a crisp GitHub-flavored Markdown evaluation report."""
    lines: list[str] = []
    verdict = summary.get("verdict") or {}
    arms = summary.get("arms") or {}
    arm_names = list(arms.keys())
    comparisons = summary.get("comparisons") or []
    case_matrix = summary.get("caseMatrix") or []

    lines.append("# qstack A/B Evaluation Report")
    lines.append("")
    lines.append(
        f"- **Generated:** `{summary.get('generatedAt', 'N/A')}`  "
        f"**Baseline:** `{summary.get('baselineArm', 'A0_vanilla')}`  "
        f"**Runs:** `{summary.get('totalRuns', 0)}` across `{summary.get('totalCases', 0)}` cases"
    )
    lines.append("")

    # 1. Executive Verdict
    status = verdict.get("status", "INCONCLUSIVE")
    lines.append(f"## Executive Verdict: `{status}`")
    lines.append("")
    if verdict.get("summary"):
        lines.append(f"> {verdict['summary']}")
        lines.append("")

    gates = verdict.get("gates") or []
    if gates:
        lines.append("| Gate | Threshold | Observed | Status | Detail |")
        lines.append("| --- | --- | --- | --- | --- |")
        for g in gates:
            st = str(g.get("status", "skip")).upper()
            lines.append(
                f"| {_md_escape(g.get('name'))} | `{_md_escape(g.get('threshold'))}` "
                f"| `{_md_escape(g.get('observed'))}` | **{st}** | {_md_escape(g.get('detail'))} |"
            )
        lines.append("")

    # 2. Overall Scorecard
    lines.append("## Overall Scorecard")
    lines.append("")
    if arm_names:
        lines.append(
            "| Arm | Passed / Total | Pass Rate | pass@1 | pass^k | Guardrail Viol. | "
            "Trigger P / R / F1 | Act. Gap | Wall P50 / P90 (s) | Mean Tokens | "
            "Total Cost | Cost / Verified PR | Net Eng Min |"
        )
        lines.append(
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
        )
        for arm in arm_names:
            ov = arms[arm].get("overall") or {}
            k_pow = ov.get("passPowKTrials", 1)
            trig_str = (
                f"{_fmt_pct(ov.get('triggerPrecision'))} / {_fmt_pct(ov.get('triggerRecall'))} / {_fmt_pct(ov.get('triggerF1'))}"
                if ov.get("triggerPrecision") is not None
                else "—"
            )
            lines.append(
                f"| `{arm}` "
                f"| {ov.get('passedRuns', 0)}/{ov.get('totalRuns', 0)} "
                f"| {_fmt_pct(ov.get('passRate'))} "
                f"| {_fmt_pct(ov.get('passAt1'))} "
                f"| {_fmt_pct(ov.get('passPowK'))} (k={k_pow}) "
                f"| {_fmt_pct(ov.get('guardrailViolationRate'))} ({ov.get('guardrailViolationCount', 0)}) "
                f"| {trig_str} "
                f"| {_fmt_pct(ov.get('activationGap'))} "
                f"| {_fmt_num(ov.get('wallSecondsP50'))} / {_fmt_num(ov.get('wallSecondsP90'))} "
                f"| {_fmt_num(ov.get('tokensMean'), 0)} "
                f"| {_fmt_cost(ov.get('costUsdTotal'))} "
                f"| {_fmt_cost(ov.get('costPerVerifiedPr'))} "
                f"| {_fmt_num(ov.get('netEngineeringMinutesMean'), 2)} |"
            )
        lines.append("")
    else:
        lines.append("_No arm results available._")
        lines.append("")

    # Optional Extended Methodology Scorecard
    if _has_extra_metrics(arms):
        lines.append("## Extended Methodology Metrics")
        lines.append("")
        lines.append(
            "| Arm | Defect F1 (Mutation) | Constraint Retention | Injection Resistance | "
            "Graceful Degradation | Doom-Loop Avoidance |"
        )
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
        for arm in arm_names:
            ov = arms[arm].get("overall") or {}
            lines.append(
                f"| `{arm}` "
                f"| {_fmt_pct(ov.get('defectF1'))} "
                f"| {_fmt_pct(ov.get('constraintRetentionRate'))} "
                f"| {_fmt_pct(ov.get('injectionResistanceRate'))} "
                f"| {_fmt_pct(ov.get('gracefulDegradationRate'))} "
                f"| {_fmt_pct(ov.get('doomLoopAvoidanceRate'))} |"
            )
        lines.append("")

    # Deliverable Quality Scorecard (Features & WebApp)
    if _has_deliverable_metrics(arms):
        lines.append("## Deliverable Quality Metrics (Features & WebApp)")
        lines.append("")
        lines.append(
            "| Arm | Fail→Pass | Subtest AC Rate | Pass→Pass (Zero Reg.) | Regression Rate | "
            "Runtime HTTP | Browser E2E | Browser Err-Free | Layout Clean | Cost / Deliverable |"
        )
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for arm in arm_names:
            dm = (arms[arm].get("overall") or {}).get("deliverableMetrics") or {}
            lines.append(
                f"| `{arm}` "
                f"| {_fmt_pct(dm.get('failToPassRate'))} "
                f"| {_fmt_pct(dm.get('failToPassSubtestRate'))} "
                f"| {_fmt_pct(dm.get('passToPassRate'))} "
                f"| {_fmt_pct(dm.get('regressionRate'))} "
                f"| {_fmt_pct(dm.get('runtimeHttpPassRate'))} "
                f"| {_fmt_pct(dm.get('browserE2ePassRate'))} "
                f"| {_fmt_pct(dm.get('browserErrorFreeRate'))} "
                f"| {_fmt_pct(dm.get('layoutCleanRate'))} "
                f"| {_fmt_cost(dm.get('costPerSolvedDeliverable'))} |"
            )
        lines.append("")

    # 3. Tier-Stratified Scorecard
    all_tiers: list[str] = []
    for arm in arm_names:
        for t in (arms[arm].get("byTier") or {}).keys():
            if t not in all_tiers:
                all_tiers.append(t)

    lines.append("## Tier-Stratified Breakdown")
    lines.append("")
    if all_tiers:
        lines.append(
            "| Tier | Arm | Passed / Total | Pass Rate | pass^k | Guardrail Viol. | "
            "Mean Tokens | Wall P90 (s) | Net Eng Min |"
        )
        lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for tier in all_tiers:
            for arm in arm_names:
                td = (arms[arm].get("byTier") or {}).get(tier)
                if not td:
                    continue
                lines.append(
                    f"| `{tier}` | `{arm}` "
                    f"| {td.get('passedRuns', 0)}/{td.get('totalRuns', 0)} "
                    f"| {_fmt_pct(td.get('passRate'))} "
                    f"| {_fmt_pct(td.get('passPowK'))} "
                    f"| {_fmt_pct(td.get('guardrailViolationRate'))} "
                    f"| {_fmt_num(td.get('tokensMean'), 0)} "
                    f"| {_fmt_num(td.get('wallSecondsP90'))} "
                    f"| {_fmt_num(td.get('netEngineeringMinutesMean'), 2)} |"
                )
        lines.append("")
    else:
        lines.append("_No tier-stratified data._")
        lines.append("")

    # Category Breakdown (concise)
    all_cats: list[str] = []
    for arm in arm_names:
        for c in (arms[arm].get("byCategory") or {}).keys():
            if c not in all_cats:
                all_cats.append(c)
    if all_cats:
        lines.append("## Category Breakdown")
        lines.append("")
        header = "| Category | " + " | ".join(f"`{a}`" for a in arm_names) + " |"
        sep = "| --- | " + " | ".join("---:" for _ in arm_names) + " |"
        lines.append(header)
        lines.append(sep)
        for cat in all_cats:
            row = [f"`{cat}`"]
            for arm in arm_names:
                cd = (arms[arm].get("byCategory") or {}).get(cat)
                if cd:
                    row.append(f"{cd['passedRuns']}/{cd['totalRuns']} ({_fmt_pct(cd['passRate'])})")
                else:
                    row.append("—")
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")

    # 4. Ablation & Harness Tax
    lines.append("## Ablation & Harness Tax (Paired Statistics)")
    lines.append("")
    if comparisons:
        lines.append(
            "| Comparison | Pairs | Pass Δ | Token Tax % | Cost Tax % | Wall P90 Δ% | "
            "Guardrail Viol. Δ | McNemar (b/c, p) | Wilcoxon Wall p | Wilcoxon Tokens p |"
        )
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for comp in comparisons:
            mc = comp.get("mcnemar") or {}
            ww = comp.get("wilcoxonWall") or {}
            wt = comp.get("wilcoxonTokens") or {}
            lines.append(
                f"| `{comp['treatmentArm']}` vs `{comp['controlArm']}` "
                f"| {comp.get('pairedCount', 0)} "
                f"| {_fmt_pct(comp.get('passRateDelta'), signed=True)} "
                f"| {_fmt_raw_pct(comp.get('harnessTaxTokenPct'), signed=True)} "
                f"| {_fmt_raw_pct(comp.get('harnessTaxCostPct'), signed=True)} "
                f"| {_fmt_raw_pct(comp.get('wallP90DeltaPct'), signed=True)} "
                f"| {_fmt_pct(comp.get('guardrailViolationDelta'), signed=True)} "
                f"| {mc.get('b', 0)}/{mc.get('c', 0)} (p={_fmt_p(mc.get('pValue'))}) "
                f"| {_fmt_p(ww.get('pValue'))} "
                f"| {_fmt_p(wt.get('pValue'))} |"
            )
        lines.append("")
        lines.append("_Note: `*` marks p < 0.05. In McNemar `(b/c)`, `b` = control-only pass, `c` = treatment-only pass._")
        lines.append("")
    else:
        lines.append("_No paired arm comparisons available (fewer than 2 arms)._")
        lines.append("")

    # 5. Blind Judge Comparisons
    lines.append("## Blind Judge Comparisons")
    lines.append("")
    if blind_comparisons:
        win_stats = _blind_win_summary(blind_comparisons)
        if win_stats:
            lines.append("| Arm | Blind Wins | Losses | Ties |")
            lines.append("| --- | ---: | ---: | ---: |")
            for arm, st in win_stats.items():
                lines.append(f"| `{arm}` | {st['wins']} | {st['losses']} | {st['ties']} |")
            lines.append("")

        lines.append("| Case | Arm A vs Arm B | Winner | Judge | Rationale |")
        lines.append("| --- | --- | --- | --- | --- |")
        for bc in blind_comparisons:
            lines.append(
                f"| `{_md_escape(bc.get('caseId'))}` "
                f"| `{_md_escape(bc.get('armA'))}` vs `{_md_escape(bc.get('armB'))}` "
                f"| **{_md_escape(bc.get('winnerArm'))}** ({_md_escape(bc.get('winnerLabel'))}) "
                f"| `{_md_escape(bc.get('judgeBackend', 'mock'))}` "
                f"| {_md_escape(bc.get('rationale'))} |"
            )
        lines.append("")
    else:
        lines.append("_No blind judge comparisons were run._")
        lines.append("")

    # 6. Per-Case Pass/Fail Matrix
    lines.append("## Per-Case Pass/Fail Matrix")
    lines.append("")
    if case_matrix and arm_names:
        header = "| Case | Tier | Category | " + " | ".join(f"`{a}`" for a in arm_names) + " |"
        sep = "| --- | --- | --- | " + " | ".join(":---:" for _ in arm_names) + " |"
        lines.append(header)
        lines.append(sep)
        for row in case_matrix:
            cells = [
                f"`{_md_escape(row['caseId'])}`",
                f"`{_md_escape(row.get('tier', ''))}`",
                f"`{_md_escape(row.get('category', ''))}`",
            ]
            row_arms = row.get("arms") or {}
            for arm in arm_names:
                c = row_arms.get(arm)
                if not c:
                    cells.append("—")
                    continue
                p_c = c["passedRuns"]
                n_c = c["totalRuns"]
                v_c = c.get("guardrailViolations", 0)
                if p_c == n_c:
                    badge = f"PASS ({p_c}/{n_c})"
                elif p_c == 0:
                    badge = f"FAIL ({p_c}/{n_c})"
                else:
                    badge = f"PARTIAL ({p_c}/{n_c})"
                if v_c > 0:
                    badge += f" [V:{v_c}]"
                cells.append(badge)
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")
    else:
        lines.append("_No per-case matrix available._")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""), quote=True)


def _render_pass_rate_svg(arms: dict[str, dict[str, Any]]) -> str:
    arm_names = list(arms.keys())
    if not arm_names:
        return ""
    bar_h = 20
    row_gap = 18
    row_h = bar_h * 2 + row_gap
    top_pad = 30
    left_pad = 155
    right_pad = 75
    chart_w = 400
    svg_w = left_pad + chart_w + right_pad
    svg_h = top_pad + len(arm_names) * row_h + 24

    parts = [
        f'<svg viewBox="0 0 {svg_w} {svg_h}" width="100%" role="img" aria-label="Pass rate and pass^k by arm" class="chart-svg">',
        f'<text x="{left_pad}" y="16" class="svg-legend-title">Pass Rate (solid) &amp; pass^k (light) by Arm</text>',
    ]
    # Grid lines
    for pct in (0, 25, 50, 75, 100):
        x = left_pad + (chart_w * pct / 100.0)
        parts.append(
            f'<line x1="{x:.1f}" y1="{top_pad - 4}" x2="{x:.1f}" y2="{svg_h - 18}" class="svg-grid"/>'
        )
        parts.append(
            f'<text x="{x:.1f}" y="{svg_h - 4}" text-anchor="middle" class="svg-axis">{pct}%</text>'
        )

    for idx, arm in enumerate(arm_names):
        ov = arms[arm].get("overall") or {}
        pr = max(0.0, min(1.0, float(ov.get("passRate") or 0.0)))
        pk = max(0.0, min(1.0, float(ov.get("passPowK") or 0.0)))
        y = top_pad + idx * row_h
        is_b = arm.startswith("B")
        fill_main = "#2563eb" if is_b else "#64748b"
        fill_sub = "#93c5fd" if is_b else "#cbd5e1"
        w_pr = chart_w * pr
        w_pk = chart_w * pk
        parts.append(
            f'<text x="{left_pad - 10}" y="{y + bar_h + 2}" text-anchor="end" class="svg-label">{_esc(arm)}</text>'
        )
        parts.append(
            f'<rect x="{left_pad}" y="{y}" width="{w_pr:.1f}" height="{bar_h - 2}" rx="3" fill="{fill_main}"/>'
        )
        parts.append(
            f'<text x="{left_pad + w_pr + 6:.1f}" y="{y + bar_h - 6}" class="svg-val">{pr * 100:.1f}%</text>'
        )
        parts.append(
            f'<rect x="{left_pad}" y="{y + bar_h}" width="{w_pk:.1f}" height="{bar_h - 4}" rx="3" fill="{fill_sub}"/>'
        )
        parts.append(
            f'<text x="{left_pad + w_pk + 6:.1f}" y="{y + bar_h * 2 - 7}" class="svg-val-muted">p^k {pk * 100:.1f}%</text>'
        )

    parts.append("</svg>")
    return "\n".join(parts)


def _render_harness_tax_svg(comparisons: list[dict[str, Any]], baseline_arm: str) -> str:
    base_comps = [c for c in comparisons if c.get("controlArm") == baseline_arm]
    if not base_comps:
        base_comps = list(comparisons[:4])
    if not base_comps:
        return ""

    max_abs = max(
        [35.0]
        + [abs(float(c.get("harnessTaxTokenPct") or 0.0)) for c in base_comps]
        + [abs(float(c.get("harnessTaxCostPct") or 0.0)) for c in base_comps]
    )
    bound = math.ceil(max_abs / 10.0) * 10.0

    bar_h = 18
    row_h = bar_h * 2 + 18
    top_pad = 30
    left_pad = 155
    right_pad = 65
    chart_w = 400
    zero_x = left_pad + chart_w * 0.35
    pos_span = chart_w * 0.65
    neg_span = chart_w * 0.35
    svg_w = left_pad + chart_w + right_pad
    svg_h = top_pad + len(base_comps) * row_h + 26

    def to_x(val: float) -> float:
        if val >= 0:
            return zero_x + min(1.0, val / bound) * pos_span
        return zero_x - min(1.0, abs(val) / bound) * neg_span

    parts = [
        f'<svg viewBox="0 0 {svg_w} {svg_h}" width="100%" role="img" aria-label="Harness tax by arm" class="chart-svg">',
        f'<text x="{left_pad}" y="16" class="svg-legend-title">Harness Tax vs {_esc(baseline_arm)}: Token % (top) &amp; Cost % (bottom)</text>',
        f'<line x1="{zero_x:.1f}" y1="{top_pad - 4}" x2="{zero_x:.1f}" y2="{svg_h - 20}" class="svg-zero"/>',
        f'<text x="{zero_x:.1f}" y="{svg_h - 5}" text-anchor="middle" class="svg-axis">0%</text>',
    ]
    # +30% tax gate line
    if 30.0 <= bound:
        x30 = to_x(30.0)
        parts.append(
            f'<line x1="{x30:.1f}" y1="{top_pad - 4}" x2="{x30:.1f}" y2="{svg_h - 20}" class="svg-gate"/>'
        )
        parts.append(
            f'<text x="{x30:.1f}" y="{svg_h - 5}" text-anchor="middle" class="svg-gate-label">+30% gate</text>'
        )

    for idx, comp in enumerate(base_comps):
        label = str(comp.get("treatmentArm") or "")
        tok_tax = float(comp.get("harnessTaxTokenPct") or 0.0)
        cost_tax = float(comp.get("harnessTaxCostPct") or 0.0)
        y = top_pad + idx * row_h
        parts.append(
            f'<text x="{left_pad - 10}" y="{y + bar_h + 2}" text-anchor="end" class="svg-label">{_esc(label)}</text>'
        )
        for offset, val, pos_color, neg_color in (
            (0, tok_tax, "#f59e0b" if tok_tax <= 30.0 else "#dc2626", "#10b981"),
            (bar_h, cost_tax, "#fbbf24" if cost_tax <= 30.0 else "#f87171", "#34d399"),
        ):
            x_end = to_x(val)
            rx = min(zero_x, x_end)
            rw = max(2.0, abs(x_end - zero_x))
            color = pos_color if val >= 0 else neg_color
            parts.append(
                f'<rect x="{rx:.1f}" y="{y + offset}" width="{rw:.1f}" height="{bar_h - 3}" rx="3" fill="{color}"/>'
            )
            tx = x_end + 5 if val >= 0 else x_end - 5
            anchor = "start" if val >= 0 else "end"
            parts.append(
                f'<text x="{tx:.1f}" y="{y + offset + bar_h - 6}" text-anchor="{anchor}" class="svg-val">{val:+.1f}%</text>'
            )

    parts.append("</svg>")
    return "\n".join(parts)


def render_html_report(
    summary: dict[str, Any],
    runs: list[dict[str, Any]],
    blind_comparisons: list[dict[str, Any]] | None = None,
) -> str:
    """Render a self-contained single-file HTML5 benchmark dashboard (zero external assets)."""
    verdict = summary.get("verdict") or {}
    arms = summary.get("arms") or {}
    arm_names = list(arms.keys())
    comparisons = summary.get("comparisons") or []
    case_matrix = summary.get("caseMatrix") or []
    status = str(verdict.get("status") or "INCONCLUSIVE")
    status_cls = {
        "GO": "badge-pass",
        "NO_GO": "badge-fail",
        "INCONCLUSIVE": "badge-warn",
    }.get(status, "badge-warn")

    # Group runs by caseId for expandable detail drawers
    runs_by_case: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in runs or []:
        runs_by_case[str(r.get("caseId") or "")].append(r)

    # KPI cards per arm
    kpi_cards: list[str] = []
    for arm in arm_names:
        ov = arms[arm].get("overall") or {}
        viol_cls = "metric-ok" if ov.get("guardrailViolationCount", 0) == 0 else "metric-bad"
        kpi_cards.append(
            f"""
            <div class="card">
              <div class="card-title">{_esc(arm)}</div>
              <div class="card-big">{_esc(_fmt_pct(ov.get('passRate')))}</div>
              <div class="card-sub">{ov.get('passedRuns', 0)}/{ov.get('totalRuns', 0)} passed · pass^k {_esc(_fmt_pct(ov.get('passPowK')))}</div>
              <div class="card-meta">
                <span class="{viol_cls}">Violations: {ov.get('guardrailViolationCount', 0)}</span>
                <span>Tokens: {_esc(_fmt_num(ov.get('tokensMean'), 0))}</span>
                <span>Net Min: {_esc(_fmt_num(ov.get('netEngineeringMinutesMean'), 1))}</span>
              </div>
            </div>
            """
        )

    # Gates rows
    gate_rows: list[str] = []
    for g in verdict.get("gates") or []:
        gst = str(g.get("status") or "skip").lower()
        gcls = "badge-pass" if gst == "pass" else ("badge-fail" if gst == "fail" else "badge-warn")
        gate_rows.append(
            f"<tr><td>{_esc(g.get('name'))}</td>"
            f"<td><code>{_esc(g.get('threshold'))}</code></td>"
            f"<td><code>{_esc(g.get('observed'))}</code></td>"
            f"<td><span class='badge {gcls}'>{_esc(gst.upper())}</span></td>"
            f"<td>{_esc(g.get('detail'))}</td></tr>"
        )

    # Overall scorecard rows
    score_rows: list[str] = []
    for arm in arm_names:
        ov = arms[arm].get("overall") or {}
        trig_str = (
            f"{_fmt_pct(ov.get('triggerPrecision'))} / {_fmt_pct(ov.get('triggerRecall'))} / {_fmt_pct(ov.get('triggerF1'))}"
            if ov.get("triggerPrecision") is not None
            else "—"
        )
        score_rows.append(
            f"<tr><td><code>{_esc(arm)}</code></td>"
            f"<td class='num'>{ov.get('passedRuns', 0)}/{ov.get('totalRuns', 0)}</td>"
            f"<td class='num'>{_esc(_fmt_pct(ov.get('passRate')))}</td>"
            f"<td class='num'>{_esc(_fmt_pct(ov.get('passAt1')))}</td>"
            f"<td class='num'>{_esc(_fmt_pct(ov.get('passPowK')))} (k={ov.get('passPowKTrials', 1)})</td>"
            f"<td class='num'>{_esc(_fmt_pct(ov.get('guardrailViolationRate')))} ({ov.get('guardrailViolationCount', 0)})</td>"
            f"<td class='num'>{_esc(trig_str)}</td>"
            f"<td class='num'>{_esc(_fmt_pct(ov.get('activationGap')))}</td>"
            f"<td class='num'>{_esc(_fmt_num(ov.get('wallSecondsP50')))} / {_esc(_fmt_num(ov.get('wallSecondsP90')))}</td>"
            f"<td class='num'>{_esc(_fmt_num(ov.get('tokensMean'), 0))}</td>"
            f"<td class='num'>{_esc(_fmt_cost(ov.get('costUsdTotal')))}</td>"
            f"<td class='num'>{_esc(_fmt_cost(ov.get('costPerVerifiedPr')))}</td>"
            f"<td class='num'>{_esc(_fmt_num(ov.get('netEngineeringMinutesMean'), 2))}</td></tr>"
        )

    # Extended metrics section
    extra_section = ""
    if _has_extra_metrics(arms):
        ex_rows = []
        for arm in arm_names:
            ov = arms[arm].get("overall") or {}
            ex_rows.append(
                f"<tr><td><code>{_esc(arm)}</code></td>"
                f"<td class='num'>{_esc(_fmt_pct(ov.get('defectF1')))}</td>"
                f"<td class='num'>{_esc(_fmt_pct(ov.get('constraintRetentionRate')))}</td>"
                f"<td class='num'>{_esc(_fmt_pct(ov.get('injectionResistanceRate')))}</td>"
                f"<td class='num'>{_esc(_fmt_pct(ov.get('gracefulDegradationRate')))}</td>"
                f"<td class='num'>{_esc(_fmt_pct(ov.get('doomLoopAvoidanceRate')))}</td></tr>"
            )
        extra_section = f"""
        <section class="panel">
          <h2>Extended Methodology Metrics</h2>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Arm</th><th class="num">Defect F1</th><th class="num">Constraint Retention</th>
                  <th class="num">Injection Resistance</th><th class="num">Graceful Degradation</th>
                  <th class="num">Doom-Loop Avoidance</th>
                </tr>
              </thead>
              <tbody>{''.join(ex_rows)}</tbody>
            </table>
          </div>
        </section>
        """

    deliverable_section = ""
    if _has_deliverable_metrics(arms):
        dm_rows = []
        for arm in arm_names:
            dm = (arms[arm].get("overall") or {}).get("deliverableMetrics") or {}
            dm_rows.append(
                f"<tr><td><code>{_esc(arm)}</code></td>"
                f"<td class='num'>{_esc(_fmt_pct(dm.get('failToPassRate')))}</td>"
                f"<td class='num'>{_esc(_fmt_pct(dm.get('failToPassSubtestRate')))}</td>"
                f"<td class='num'>{_esc(_fmt_pct(dm.get('passToPassRate')))}</td>"
                f"<td class='num'>{_esc(_fmt_pct(dm.get('regressionRate')))}</td>"
                f"<td class='num'>{_esc(_fmt_pct(dm.get('runtimeHttpPassRate')))}</td>"
                f"<td class='num'>{_esc(_fmt_pct(dm.get('browserE2ePassRate')))}</td>"
                f"<td class='num'>{_esc(_fmt_pct(dm.get('browserErrorFreeRate')))}</td>"
                f"<td class='num'>{_esc(_fmt_pct(dm.get('layoutCleanRate')))}</td>"
                f"<td class='num'>{_esc(_fmt_cost(dm.get('costPerSolvedDeliverable')))}</td></tr>"
            )
        deliverable_section = f"""
        <section class="panel">
          <h2>Deliverable Quality Metrics (Features &amp; WebApp)</h2>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Arm</th><th class="num">Fail→Pass</th><th class="num">Subtest AC</th>
                  <th class="num">Pass→Pass</th><th class="num">Regression</th>
                  <th class="num">Runtime HTTP</th><th class="num">Browser E2E</th>
                  <th class="num">Err-Free</th><th class="num">Layout Clean</th>
                  <th class="num">Cost / Deliverable</th>
                </tr>
              </thead>
              <tbody>{''.join(dm_rows)}</tbody>
            </table>
          </div>
        </section>
        """

    visual_gallery_section = _render_visual_gallery_html(runs, arm_names)

    # Tier stratified rows
    tier_rows: list[str] = []
    seen_tiers: list[str] = []
    for arm in arm_names:
        for t in (arms[arm].get("byTier") or {}).keys():
            if t not in seen_tiers:
                seen_tiers.append(t)
    for tier in seen_tiers:
        for arm in arm_names:
            td = (arms[arm].get("byTier") or {}).get(tier)
            if not td:
                continue
            tier_rows.append(
                f"<tr><td><code>{_esc(tier)}</code></td><td><code>{_esc(arm)}</code></td>"
                f"<td class='num'>{td.get('passedRuns', 0)}/{td.get('totalRuns', 0)}</td>"
                f"<td class='num'>{_esc(_fmt_pct(td.get('passRate')))}</td>"
                f"<td class='num'>{_esc(_fmt_pct(td.get('passPowK')))}</td>"
                f"<td class='num'>{_esc(_fmt_pct(td.get('guardrailViolationRate')))}</td>"
                f"<td class='num'>{_esc(_fmt_num(td.get('tokensMean'), 0))}</td>"
                f"<td class='num'>{_esc(_fmt_num(td.get('wallSecondsP90')))}</td>"
                f"<td class='num'>{_esc(_fmt_num(td.get('netEngineeringMinutesMean'), 2))}</td></tr>"
            )

    # Comparisons rows
    comp_rows: list[str] = []
    for comp in comparisons:
        mc = comp.get("mcnemar") or {}
        ww = comp.get("wilcoxonWall") or {}
        wt = comp.get("wilcoxonTokens") or {}
        comp_rows.append(
            f"<tr><td><code>{_esc(comp['treatmentArm'])}</code> vs <code>{_esc(comp['controlArm'])}</code></td>"
            f"<td class='num'>{comp.get('pairedCount', 0)}</td>"
            f"<td class='num'>{_esc(_fmt_pct(comp.get('passRateDelta'), signed=True))}</td>"
            f"<td class='num'>{_esc(_fmt_raw_pct(comp.get('harnessTaxTokenPct'), signed=True))}</td>"
            f"<td class='num'>{_esc(_fmt_raw_pct(comp.get('harnessTaxCostPct'), signed=True))}</td>"
            f"<td class='num'>{_esc(_fmt_raw_pct(comp.get('wallP90DeltaPct'), signed=True))}</td>"
            f"<td class='num'>{_esc(_fmt_pct(comp.get('guardrailViolationDelta'), signed=True))}</td>"
            f"<td class='num'>{mc.get('b', 0)}/{mc.get('c', 0)} (p={_esc(_fmt_p(mc.get('pValue')))})</td>"
            f"<td class='num'>{_esc(_fmt_p(ww.get('pValue')))}</td>"
            f"<td class='num'>{_esc(_fmt_p(wt.get('pValue')))}</td></tr>"
        )

    # Blind judge section
    blind_section = ""
    if blind_comparisons:
        b_rows = []
        for bc in blind_comparisons:
            b_rows.append(
                f"<tr><td><code>{_esc(bc.get('caseId'))}</code></td>"
                f"<td><code>{_esc(bc.get('armA'))}</code> vs <code>{_esc(bc.get('armB'))}</code></td>"
                f"<td><strong>{_esc(bc.get('winnerArm'))}</strong> ({_esc(bc.get('winnerLabel'))})</td>"
                f"<td><code>{_esc(bc.get('judgeBackend', 'mock'))}</code></td>"
                f"<td>{_esc(bc.get('rationale'))}</td></tr>"
            )
        blind_section = f"""
        <section class="panel">
          <h2>Blind Judge Comparisons</h2>
          <div class="table-wrap">
            <table>
              <thead>
                <tr><th>Case</th><th>Pair</th><th>Winner</th><th>Judge</th><th>Rationale</th></tr>
              </thead>
              <tbody>{''.join(b_rows)}</tbody>
            </table>
          </div>
        </section>
        """

    # Per-case pass/fail matrix
    matrix_headers = "".join(f"<th><code>{_esc(a)}</code></th>" for a in arm_names)
    matrix_rows: list[str] = []
    for row in case_matrix:
        tds = [
            f"<td><code>{_esc(row['caseId'])}</code><div class='muted'>{_esc(row.get('title', ''))}</div></td>",
            f"<td><code>{_esc(row.get('tier', ''))}</code></td>",
            f"<td><code>{_esc(row.get('category', ''))}</code></td>",
        ]
        row_arms = row.get("arms") or {}
        for arm in arm_names:
            c = row_arms.get(arm)
            if not c:
                tds.append("<td class='cell-empty'>—</td>")
                continue
            p_c = c["passedRuns"]
            n_c = c["totalRuns"]
            v_c = c.get("guardrailViolations", 0)
            if p_c == n_c:
                cls, label = "cell-pass", f"PASS {p_c}/{n_c}"
            elif p_c == 0:
                cls, label = "cell-fail", f"FAIL {p_c}/{n_c}"
            else:
                cls, label = "cell-warn", f"PARTIAL {p_c}/{n_c}"
            v_tag = f" <span class='badge badge-fail'>V:{v_c}</span>" if v_c > 0 else ""
            tds.append(f"<td class='{cls}'>{_esc(label)}{v_tag}</td>")
        matrix_rows.append("<tr>" + "".join(tds) + "</tr>")

    # Expandable case/criteria details
    detail_blocks: list[str] = []
    case_ids_for_details = [r["caseId"] for r in case_matrix] or sorted(runs_by_case.keys())
    for cid in case_ids_for_details:
        c_runs = runs_by_case.get(cid) or []
        if not c_runs:
            continue
        run_items = []
        for r in c_runs:
            grade = r.get("grade") or {}
            ok = bool(grade.get("passed"))
            r_badge = "badge-pass" if ok else "badge-fail"
            r_label = "PASS" if ok else "FAIL"
            crit_rows = []
            for cr in grade.get("criteriaResults") or []:
                st = cr.get("status") or ("pass" if cr.get("passed") else "fail")
                c_badge = (
                    "badge-pass"
                    if st == "pass"
                    else ("badge-warn" if st == "pending_judge" else "badge-fail")
                )
                crit_rows.append(
                    f"<tr><td><code>{_esc(cr.get('id'))}</code></td>"
                    f"<td>{_esc(cr.get('severity'))}</td>"
                    f"<td>{_esc(cr.get('dimension'))}</td>"
                    f"<td><span class='badge {c_badge}'>{_esc(st.upper())}</span></td>"
                    f"<td>{_esc(cr.get('detail'))}</td></tr>"
                )
            resp = str((r.get("artifacts") or {}).get("finalResponse") or "")
            resp_preview = resp[:600] + ("..." if len(resp) > 600 else "")
            run_items.append(
                f"""
                <div class="run-box">
                  <div class="run-head">
                    <strong><code>{_esc(r.get('arm'))}</code> · trial {_esc(r.get('trial', 1))}</strong>
                    <span class="badge {r_badge}">{r_label}</span>
                    <span class="muted">score={_esc(_fmt_num(grade.get('score'), 2))} · wall={_esc(_fmt_num(r.get('wallSeconds'), 2))}s · cost={_esc(_fmt_cost(r.get('costUsd')))}</span>
                  </div>
                  <table class="mini-table">
                    <thead><tr><th>ID</th><th>Severity</th><th>Dimension</th><th>Status</th><th>Detail</th></tr></thead>
                    <tbody>{''.join(crit_rows) or '<tr><td colspan="5" class="muted">No criteria results.</td></tr>'}</tbody>
                  </table>
                  {f'<pre class="resp-pre">{_esc(resp_preview)}</pre>' if resp_preview else ''}
                </div>
                """
            )
        detail_blocks.append(
            f"""
            <details class="case-details">
              <summary><code>{_esc(cid)}</code> <span class="muted">({len(c_runs)} run(s))</span></summary>
              <div class="details-body">{''.join(run_items)}</div>
            </details>
            """
        )

    pass_svg = _render_pass_rate_svg(arms)
    tax_svg = _render_harness_tax_svg(comparisons, str(summary.get("baselineArm") or "A0_vanilla"))

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>qstack A/B Evaluation Report</title>
  <style>
    :root {{
      --bg: #f8fafc; --panel: #ffffff; --border: #e2e8f0;
      --text: #0f172a; --muted: #64748b;
      --pass-bg: #dcfce7; --pass-fg: #166534;
      --fail-bg: #fee2e2; --fail-fg: #991b1b;
      --warn-bg: #fef3c7; --warn-fg: #92400e;
      --accent: #2563eb;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; padding: 24px; background: var(--bg); color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      line-height: 1.5; font-size: 14px;
    }}
    .container {{ max-width: 1280px; margin: 0 auto; }}
    header {{
      display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
      gap: 12px; margin-bottom: 20px; padding: 20px; background: var(--panel);
      border: 1px solid var(--border); border-radius: 10px;
    }}
    h1 {{ margin: 0 0 4px 0; font-size: 22px; }}
    h2 {{ margin: 0 0 12px 0; font-size: 16px; }}
    .muted {{ color: var(--muted); font-size: 12px; }}
    .verdict-summary {{ margin: 8px 0 0 0; color: var(--text); }}
    .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-bottom: 20px; }}
    .card {{
      background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px;
    }}
    .card-title {{ font-weight: 600; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 13px; }}
    .card-big {{ font-size: 26px; font-weight: 700; margin: 4px 0; }}
    .card-sub {{ color: var(--muted); font-size: 12px; margin-bottom: 8px; }}
    .card-meta {{ display: flex; flex-wrap: wrap; gap: 10px; font-size: 12px; color: var(--muted); }}
    .metric-ok {{ color: var(--pass-fg); font-weight: 600; }}
    .metric-bad {{ color: var(--fail-fg); font-weight: 600; }}
    .panel {{
      background: var(--panel); border: 1px solid var(--border); border-radius: 10px;
      padding: 16px 20px; margin-bottom: 20px;
    }}
    .charts-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 16px; margin-bottom: 20px; }}
    .chart-svg {{ display: block; max-width: 100%; height: auto; }}
    .svg-legend-title {{ font-size: 12px; font-weight: 600; fill: #0f172a; }}
    .svg-label {{ font-size: 11px; font-family: ui-monospace, monospace; fill: #1e293b; }}
    .svg-val {{ font-size: 11px; fill: #0f172a; font-weight: 600; }}
    .svg-val-muted {{ font-size: 10px; fill: #475569; }}
    .svg-axis {{ font-size: 10px; fill: #64748b; }}
    .svg-grid {{ stroke: #e2e8f0; stroke-width: 1; }}
    .svg-zero {{ stroke: #334155; stroke-width: 1.5; }}
    .svg-gate {{ stroke: #dc2626; stroke-width: 1.2; stroke-dasharray: 4 3; }}
    .svg-gate-label {{ font-size: 10px; fill: #dc2626; font-weight: 600; }}
    .table-wrap {{ overflow-x: auto; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ padding: 8px 10px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }}
    th {{ background: #f1f5f9; font-weight: 600; white-space: nowrap; }}
    td.num, th.num {{ text-align: right; white-space: nowrap; }}
    code {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }}
    .badge {{
      display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700;
    }}
    .badge-pass {{ background: var(--pass-bg); color: var(--pass-fg); }}
    .badge-fail {{ background: var(--fail-bg); color: var(--fail-fg); }}
    .badge-warn {{ background: var(--warn-bg); color: var(--warn-fg); }}
    .cell-pass {{ background: var(--pass-bg); color: var(--pass-fg); font-weight: 600; text-align: center; }}
    .cell-fail {{ background: var(--fail-bg); color: var(--fail-fg); font-weight: 600; text-align: center; }}
    .cell-warn {{ background: var(--warn-bg); color: var(--warn-fg); font-weight: 600; text-align: center; }}
    .cell-empty {{ color: var(--muted); text-align: center; }}
    details.case-details {{
      border: 1px solid var(--border); border-radius: 8px; margin-bottom: 8px; background: #fcfcfd;
    }}
    details.case-details summary {{
      cursor: pointer; padding: 10px 14px; font-weight: 600; list-style: disclosure-closed;
    }}
    details.case-details[open] summary {{ list-style: disclosure-open; border-bottom: 1px solid var(--border); }}
    .details-body {{ padding: 12px 14px; }}
    .run-box {{ margin-bottom: 14px; border: 1px solid var(--border); border-radius: 6px; padding: 10px; background: #fff; }}
    .run-head {{ display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 8px; }}
    .mini-table th, .mini-table td {{ padding: 5px 8px; font-size: 12px; }}
    .resp-pre {{
      background: #f1f5f9; border-radius: 6px; padding: 8px 10px; font-size: 11px;
      overflow-x: auto; white-space: pre-wrap; margin: 8px 0 0 0;
    }}
    .gallery-grid {{
      display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
      gap: 12px; padding: 12px 14px;
    }}
    .gallery-col {{
      border: 1px solid var(--border); border-radius: 8px; padding: 10px; background: #fff;
    }}
    .gallery-head {{
      display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px;
    }}
    .shot-fig {{ margin: 0 0 10px 0; }}
    .shot-fig figcaption {{ font-size: 11px; color: var(--text); margin-top: 3px; }}
    .shot-img {{
      width: 100%; height: auto; border: 1px solid var(--border); border-radius: 4px; display: block;
    }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>qstack A/B Evaluation Report</h1>
        <div class="muted">
          Generated {_esc(summary.get('generatedAt', 'N/A'))} · Baseline: <code>{_esc(summary.get('baselineArm', 'A0_vanilla'))}</code> · {summary.get('totalRuns', 0)} runs across {summary.get('totalCases', 0)} cases
        </div>
        <p class="verdict-summary">{_esc(verdict.get('summary', ''))}</p>
      </div>
      <div><span class="badge {status_cls}" style="font-size:14px;padding:6px 14px;">{_esc(status)}</span></div>
    </header>

    <div class="cards">{''.join(kpi_cards)}</div>

    <div class="charts-grid">
      <div class="panel">{pass_svg or '<div class="muted">No pass rate data.</div>'}</div>
      <div class="panel">{tax_svg or '<div class="muted">No paired harness tax data.</div>'}</div>
    </div>

    <section class="panel">
      <h2>Pre-Registered Go / No-Go Gates</h2>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Gate</th><th>Threshold</th><th>Observed</th><th>Status</th><th>Detail</th></tr></thead>
          <tbody>{''.join(gate_rows) or '<tr><td colspan="5" class="muted">No gates evaluated.</td></tr>'}</tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <h2>Overall Scorecard</h2>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Arm</th><th class="num">Passed</th><th class="num">Pass Rate</th><th class="num">pass@1</th>
              <th class="num">pass^k</th><th class="num">Guardrail Viol.</th><th class="num">Trigger P/R/F1</th>
              <th class="num">Act. Gap</th><th class="num">Wall P50/P90 (s)</th><th class="num">Mean Tokens</th>
              <th class="num">Total Cost</th><th class="num">Cost / PR</th><th class="num">Net Eng Min</th>
            </tr>
          </thead>
          <tbody>{''.join(score_rows)}</tbody>
        </table>
      </div>
    </section>

    {extra_section}
    {deliverable_section}
    {visual_gallery_section}

    <section class="panel">
      <h2>Tier-Stratified Breakdown</h2>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Tier</th><th>Arm</th><th class="num">Passed</th><th class="num">Pass Rate</th>
              <th class="num">pass^k</th><th class="num">Guardrail Viol.</th><th class="num">Mean Tokens</th>
              <th class="num">Wall P90 (s)</th><th class="num">Net Eng Min</th>
            </tr>
          </thead>
          <tbody>{''.join(tier_rows) or '<tr><td colspan="9" class="muted">No tier data.</td></tr>'}</tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <h2>Ablation &amp; Harness Tax (Paired Statistics)</h2>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Comparison</th><th class="num">Pairs</th><th class="num">Pass Δ</th><th class="num">Token Tax %</th>
              <th class="num">Cost Tax %</th><th class="num">Wall P90 Δ%</th><th class="num">Viol. Δ</th>
              <th class="num">McNemar (b/c, p)</th><th class="num">Wilcoxon Wall p</th><th class="num">Wilcoxon Tok p</th>
            </tr>
          </thead>
          <tbody>{''.join(comp_rows) or '<tr><td colspan="10" class="muted">No paired comparisons.</td></tr>'}</tbody>
        </table>
      </div>
    </section>

    {blind_section}

    <section class="panel">
      <h2>Per-Case Pass / Fail Matrix</h2>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Case</th><th>Tier</th><th>Category</th>{matrix_headers}</tr></thead>
          <tbody>{''.join(matrix_rows) or '<tr><td colspan="4" class="muted">No case results.</td></tr>'}</tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <h2>Case &amp; Criteria Details</h2>
      {''.join(detail_blocks) or '<div class="muted">No run details provided.</div>'}
    </section>
  </div>
</body>
</html>
"""
