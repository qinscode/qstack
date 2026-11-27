"""Self-contained Linear/Plane/Vercel-inspired HTML/CSS/JS renderer for `qstack dashboard`.

Aesthetics-first project management studio with:
  - Structured two-pane App Shell (minimal left navigation rail + crisp 54px topbar + spacious canvas)
  - Bilingual English / Chinese (`EN / 中文`) instant switcher defaulting to English (`lang="en"`)
  - Restrained monochrome architectural surfaces, 1px hairlines, tabular numerals, and custom stroke SVG icons
  - Right-side slide-over Inspector Drawer (`<dialog closedby="any">`) for tasks, specs, and warnings
  - Full interactive vector SVG PM chart suite:
      * Unified Vercel-style KPI Metrics Strip with inline monotone sparklines
      * Concentric Cycle Progress Ring & Schedule-vs-Delivery comparison
      * Smooth-spline Sprint Burndown / Burnup Area Chart with hover tooltips
      * Linear Roadmaps-style Interactive Gantt Timeline with milestones & Today beam
      * Architectural Status, Merge & Wayfinder Donut Charts
      * Stepped Delivery Pipeline Funnel with stage conversion rates
      * 8-Week Velocity (Grouped Bars + Smooth Commit Trend)
      * Team Workload Stacked Bars, Area/Phase Matrix, and Label Distribution
      * 12-Week Activity Heatmap Calendar
  - Optional clearly-labeled Sample Preview toggle to explore populated charts
    even on fresh repositories with 0 GitHub Issues yet.

Zero external CDN dependencies. Python 3.9+ stdlib only.
"""

import base64
import hashlib
import html
import json


def _safe_json_for_script(obj):
    """Serialize JSON safe to embed inside `<script type="application/json">`."""
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _csp_sha256(script_body):
    digest = hashlib.sha256(script_body.encode("utf-8")).digest()
    return "sha256-" + base64.b64encode(digest).decode("ascii")


FOUC_SCRIPT = (
    'try{var s=localStorage.getItem("qstack-color-scheme");'
    'if(s==="light"||s==="dark"){'
    'document.querySelector(\'meta[name="color-scheme"]\').content=s;'
    '}}catch(e){}'
)

DASHBOARD_CSS = r"""
:root {
  color-scheme: light dark;
  --in-oklab: ;
  --in-oklch: ;

  /* True zero-saturation neutral carbon / architectural paper palette (Vercel / GitHub / Linear) */
  --bg: light-dark(#fafafa, #0a0a0a);
  --rail: light-dark(#f4f4f5, #0f0f0f);
  --surface: light-dark(#ffffff, #141414);
  --surface-elevated: light-dark(#ffffff, #191919);
  --surface-subtle: light-dark(#f4f4f5, #1b1b1b);
  --surface-hover: light-dark(#ededef, #212121);

  --border: light-dark(#e4e4e7, #262626);
  --border-strong: light-dark(#d4d4d8, #363636);

  --text: light-dark(#09090b, #ededed);
  --text-secondary: light-dark(#52525b, #a1a1aa);
  --text-muted: light-dark(#71717a, #737373);

  /* High-contrast monochrome primary ink CTA (no purple gradients) */
  --ink-btn-bg: light-dark(#18181b, #fafafa);
  --ink-btn-fg: light-dark(#fafafa, #09090b);
  --ink-btn-hover: light-dark(#27272a, #e4e4e7);

  /* Restrained functional engineering colors (used strictly for data/status, never decoration) */
  --accent: light-dark(#2563eb, #60a5fa);
  --accent-soft: light-dark(rgba(37, 99, 235, 0.08), rgba(96, 165, 250, 0.12));
  --accent-border: light-dark(rgba(37, 99, 235, 0.24), rgba(96, 165, 250, 0.28));

  --ok: light-dark(#15803d, #22c55e);
  --ok-soft: light-dark(rgba(21, 128, 61, 0.08), rgba(34, 197, 94, 0.12));
  --warn: light-dark(#b45309, #eab308);
  --warn-soft: light-dark(rgba(180, 83, 9, 0.09), rgba(234, 179, 8, 0.12));
  --info: light-dark(#0369a1, #38bdf8);
  --info-soft: light-dark(rgba(3, 105, 161, 0.08), rgba(56, 189, 248, 0.12));
  --danger: light-dark(#be123c, #f43f5e);
  --danger-soft: light-dark(rgba(190, 18, 60, 0.08), rgba(244, 63, 94, 0.12));
  --violet: light-dark(#6d28d9, #a78bfa);
  --violet-soft: light-dark(rgba(109, 40, 217, 0.08), rgba(167, 139, 250, 0.12));

  /* Authentic GitHub forest-green heatmap scale */
  --heat-0: light-dark(#ebedf0, #1c1c1c);
  --heat-1: light-dark(#9be9a8, #0e4429);
  --heat-2: light-dark(#40c463, #006d32);
  --heat-3: light-dark(#30a14e, #26a641);
  --heat-4: light-dark(#216e39, #39d353);

  /* Minimal architectural shadows (flat in dark mode, whisper-subtle in light) */
  --sh-1: light-dark(rgba(0, 0, 0, 0.035), rgba(0, 0, 0, 0));
  --sh-pop: light-dark(rgba(0, 0, 0, 0.12), rgba(0, 0, 0, 0.55));
  --shadow-sm: 0 1px 2px var(--sh-1);
  --shadow-card: 0 1px 2px var(--sh-1);
  --shadow-pop: 0 12px 32px -6px var(--sh-pop), 0 0 0 1px var(--border);

  --radius-xs: 4px;
  --radius-sm: 6px;
  --radius-md: 8px;
  --radius-lg: 10px;
  --rail-w: 232px;
  --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
  --sans: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Helvetica Neue", sans-serif;

  &:has(> head > meta[name="color-scheme"][content="dark"]) {
    color-scheme: dark;
  }
  &:has(> head > meta[name="color-scheme"][content="light"]) {
    color-scheme: light;
  }
}

@supports (background: linear-gradient(in oklab, white, black)) {
  :root {
    --in-oklab: in oklab;
    --in-oklch: in oklch;
  }
}

*, *::before, *::after {
  box-sizing: border-box;
}

html {
  font-family: var(--sans);
  font-feature-settings: "cv01" 1, "cv02" 1, "ss03" 1;
  background: var(--bg);
  color: var(--text);
  line-height: 1.5;
  -webkit-font-smoothing: antialiased;
}

body {
  margin: 0;
  min-block-size: 100dvh;
  background: var(--bg);
  color: var(--text);
}

a {
  color: var(--accent);
  text-decoration: none;
}
a:hover {
  text-decoration: underline;
}

button, input, select {
  font: inherit;
  color: inherit;
}

code, .mono {
  font-family: var(--mono);
  font-size: 0.85em;
}

.num {
  font-variant-numeric: tabular-nums;
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
  border: 0;
}

.icon {
  inline-size: 15px;
  block-size: 15px;
  flex: none;
  display: inline-block;
  vertical-align: middle;
}
.icon-sm {
  inline-size: 13px;
  block-size: 13px;
}

/* =========================================================
   TWO-PANE WORKSPACE APP SHELL (Linear / Plane / Vercel)
   ========================================================= */
.app-shell {
  display: grid;
  grid-template-columns: var(--rail-w) minmax(0, 1fr);
  min-block-size: 100dvh;
}

.sidebar {
  position: sticky;
  inset-block-start: 0;
  block-size: 100dvh;
  background: var(--rail);
  border-inline-end: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  padding: 0.9rem 0.7rem 0.85rem;
  gap: 0.85rem;
  overflow-y: auto;
}

.workspace-id {
  display: flex;
  align-items: center;
  gap: 0.65rem;
  padding: 0.3rem 0.45rem;
  border-radius: var(--radius-sm);
}

.workspace-mark {
  inline-size: 26px;
  block-size: 26px;
  border-radius: 6px;
  background: var(--ink-btn-bg);
  color: var(--ink-btn-fg);
  display: grid;
  place-items: center;
  flex: none;
}

.workspace-titles {
  min-inline-size: 0;
  flex: 1;
}

.workspace-name {
  margin: 0;
  font-size: 0.9rem;
  font-weight: 650;
  letter-spacing: -0.015em;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.workspace-slug {
  font-size: 0.72rem;
  color: var(--text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.rail-section-label {
  padding: 0.2rem 0.55rem;
  font-size: 0.68rem;
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--text-muted);
}

.rail-nav {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.rail-nav [role="tab"] {
  position: relative;
  display: flex;
  align-items: center;
  gap: 0.58rem;
  inline-size: 100%;
  padding: 0.5rem 0.62rem;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text-secondary);
  font-size: 0.83rem;
  font-weight: 500;
  cursor: pointer;
  text-align: start;
  transition: background 0.12s, color 0.12s;
}
.rail-nav [role="tab"]:hover {
  background: var(--surface-hover);
  color: var(--text);
}
.rail-nav [role="tab"][aria-selected="true"] {
  background: var(--surface);
  color: var(--text);
  box-shadow: 0 0 0 1px var(--border) inset;
}
.rail-nav [role="tab"][aria-selected="true"]::after {
  content: "";
  position: absolute;
  inset-block: 7px;
  inset-inline-start: 0;
  border-inline-start: 2px solid var(--text);
  border-radius: 0 2px 2px 0;
}
.rail-nav [role="tab"][aria-selected="true"] .icon {
  color: var(--text);
}
.rail-nav [role="tab"][hidden] {
  display: none;
}

.rail-count {
  margin-inline-start: auto;
  font-size: 0.71rem;
  font-variant-numeric: tabular-nums;
  color: var(--text-muted);
}
.rail-nav [role="tab"][aria-selected="true"] .rail-count {
  color: var(--text-secondary);
}

.rail-spacer {
  flex: 1;
}

.rail-pulse {
  padding: 0.72rem 0.78rem;
  border-radius: var(--radius-md);
  background: var(--surface);
  border: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
  font-size: 0.75rem;
}

.rail-pulse-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.4rem;
  color: var(--text-secondary);
}

.rail-footer {
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
  padding-block-start: 0.55rem;
  border-block-start: 1px solid var(--border);
}

.rail-btn {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  inline-size: 100%;
  padding: 0.42rem 0.62rem;
  border-radius: var(--radius-sm);
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-secondary);
  font-size: 0.8rem;
  font-weight: 500;
  cursor: pointer;
  text-align: start;
  transition: background 0.12s, color 0.12s, border-color 0.12s;
}
.rail-btn:hover:not(:disabled) {
  background: var(--surface-hover);
  color: var(--text);
}
.rail-btn[aria-pressed="true"] {
  background: var(--surface);
  color: var(--text);
  border-color: var(--border-strong);
}
.rail-btn-tag {
  margin-inline-start: auto;
  font-family: var(--mono);
  font-size: 0.68rem;
  padding: 0.08rem 0.36rem;
  border-radius: 4px;
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  color: var(--text-muted);
}

/* Main Workspace Column (clean flat surface — zero decorative radial glow) */
.workspace-main {
  display: flex;
  flex-direction: column;
  min-inline-size: 0;
  background: var(--bg);
}

.topbar {
  position: sticky;
  inset-block-start: 0;
  z-index: 20;
  block-size: 52px;
  padding-inline: 1.5rem;
  background: color-mix(in oklab, var(--bg) 90%, transparent);
  backdrop-filter: blur(10px);
  border-block-end: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.85rem;
}

.topbar-left {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  min-inline-size: 0;
}

.view-heading {
  margin: 0;
  font-size: 0.92rem;
  font-weight: 650;
  letter-spacing: -0.01em;
  white-space: nowrap;
}

.topbar-sep {
  color: var(--border-strong);
  user-select: none;
}

.topbar-right {
  display: flex;
  align-items: center;
  gap: 0.45rem;
}

.search-wrap {
  position: relative;
  display: flex;
  align-items: center;
}
.search-wrap .icon {
  position: absolute;
  inset-inline-start: 0.62rem;
  color: var(--text-muted);
  pointer-events: none;
}

.search-input {
  inline-size: clamp(160px, 19vw, 250px);
  padding: 0.34rem 0.65rem 0.34rem 1.95rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface);
  font-size: 0.8rem;
  transition: border-color 0.14s, box-shadow 0.14s;
}
.search-input:focus {
  outline: none;
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}

.content-canvas {
  max-inline-size: 1320px;
  inline-size: 100%;
  margin-inline: auto;
  padding: 1.35rem 1.5rem 3.5rem;
}

/* Sample Preview Quiet Neutral Bar */
.sample-banner {
  margin-block-end: 1rem;
  padding: 0.5rem 0.85rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-secondary);
  font-size: 0.79rem;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
}

/* Never put padding/border/background on [role="tabpanel"] (hidden="until-found") */
.panels-host {
  display: block;
}
.panel-inner {
  display: flex;
  flex-direction: column;
  gap: 1.15rem;
}

/* Buttons & Quiet Pills */
.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.38rem;
  padding: 0.36rem 0.72rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
  font-size: 0.8rem;
  font-weight: 550;
  cursor: pointer;
  white-space: nowrap;
  transition: background 0.13s, border-color 0.13s, color 0.13s;
}
.btn:hover:not(:disabled) {
  background: var(--surface-hover);
  border-color: var(--border-strong);
}
.btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.btn[hidden] {
  display: none;
}
.btn-primary {
  background: var(--ink-btn-bg);
  border-color: var(--ink-btn-bg);
  color: var(--ink-btn-fg);
}
.btn-primary:hover:not(:disabled) {
  background: var(--ink-btn-hover);
  border-color: var(--ink-btn-hover);
}
.btn-danger {
  background: var(--danger);
  border-color: transparent;
  color: #fff;
}
.btn-danger:hover:not(:disabled) {
  filter: brightness(0.92);
}
.btn-ghost {
  background: transparent;
  border-color: transparent;
  color: var(--text-secondary);
}
.btn-ghost:hover:not(:disabled) {
  background: var(--surface-hover);
  color: var(--text);
}
.btn-sm {
  padding: 0.24rem 0.52rem;
  font-size: 0.75rem;
}

.pill {
  display: inline-flex;
  align-items: center;
  gap: 0.32rem;
  padding: 0.14rem 0.48rem;
  border-radius: var(--radius-xs);
  font-size: 0.72rem;
  font-weight: 500;
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  color: var(--text-secondary);
  white-space: nowrap;
}
.pill[hidden] {
  display: none;
}
.pill-dot {
  inline-size: 6px;
  block-size: 6px;
  border-radius: 50%;
  flex: none;
}
.pill-ok {
  color: var(--ok);
  background: var(--ok-soft);
  border-color: transparent;
}
.pill-warn {
  color: var(--warn);
  background: var(--warn-soft);
  border-color: transparent;
}
.pill-info {
  color: var(--info);
  background: var(--info-soft);
  border-color: transparent;
}
.pill-danger {
  color: var(--danger);
  background: var(--danger-soft);
  border-color: transparent;
}
.pill-violet {
  color: var(--violet);
  background: var(--violet-soft);
  border-color: transparent;
}
.pill-accent {
  color: var(--text-secondary);
  background: var(--surface-subtle);
  border-color: var(--border);
}

.warn-trigger {
  color: var(--warn);
  border-color: color-mix(in oklab, var(--warn) 32%, var(--border));
  background: var(--warn-soft);
}

/* =========================================================
   UNIFIED METRICS STRIP (Vercel / Linear Insights Style)
   ========================================================= */
.metrics-strip-wrap {
  container-type: inline-size;
}

.metrics-strip {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-card);
  overflow: hidden;
}

@container (min-width: 720px) {
  .metrics-strip {
    grid-template-columns: repeat(5, minmax(0, 1fr));
  }
}

.metric-cell {
  padding: 1.05rem 1.15rem;
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
  border-inline-end: 1px solid var(--border);
  border-block-end: 1px solid var(--border);
  transition: background 0.14s;
}
.metric-cell:hover {
  background: var(--surface-subtle);
}
@container (min-width: 720px) {
  .metric-cell {
    border-block-end: 0;
  }
  .metric-cell:last-child {
    border-inline-end: 0;
  }
}

.metric-label {
  font-size: 0.75rem;
  font-weight: 500;
  color: var(--text-muted);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.35rem;
}

.metric-val-row {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 0.5rem;
}

.metric-value {
  font-size: 1.65rem;
  font-weight: 700;
  letter-spacing: -0.035em;
  line-height: 1.1;
  font-variant-numeric: tabular-nums;
}

.metric-sub {
  font-size: 0.74rem;
  color: var(--text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* Cards & Grids */
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 1.15rem 1.25rem;
  box-shadow: var(--shadow-card);
  min-inline-size: 0;
}

.card-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.6rem;
  margin-block-end: 1rem;
}

.card-title-group {
  display: flex;
  flex-direction: column;
  gap: 0.12rem;
}

.card-title {
  margin: 0;
  font-size: 0.9rem;
  font-weight: 650;
  letter-spacing: -0.015em;
  color: var(--text);
}

.card-sub {
  font-size: 0.76rem;
  color: var(--text-muted);
}

.two-col-container {
  container-type: inline-size;
}

.two-col {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 1.05rem;
}

@container (min-width: 860px) {
  .two-col {
    grid-template-columns: minmax(0, 1.48fr) minmax(0, 1fr);
  }
  .two-col-even {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  }
}

/* Segmented Controls & Filters */
.seg-group {
  display: inline-flex;
  padding: 2px;
  border-radius: var(--radius-sm);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
}
.seg-btn {
  border: 0;
  background: transparent;
  padding: 0.24rem 0.62rem;
  border-radius: 6px;
  font-size: 0.76rem;
  font-weight: 550;
  color: var(--text-secondary);
  cursor: pointer;
  transition: background 0.12s, color 0.12s;
}
.seg-btn[aria-pressed="true"] {
  background: var(--surface);
  color: var(--text);
  box-shadow: var(--shadow-sm);
}

.select {
  padding: 0.32rem 0.58rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface);
  font-size: 0.79rem;
  color: var(--text-secondary);
}

.filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.6rem;
  padding: 0.65rem 0.85rem;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
}
.filter-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.45rem;
}

/* Progress Bars */
.bar-row {
  display: flex;
  flex-direction: column;
  gap: 0.28rem;
}
.bar-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 0.5rem;
  font-size: 0.78rem;
  color: var(--text-secondary);
}
.bar-track {
  block-size: 6px;
  border-radius: 999px;
  background: var(--surface-subtle);
  overflow: hidden;
  display: flex;
}
.bar-track-md {
  block-size: 8px;
}
.bar-fill {
  block-size: 100%;
  border-radius: 999px;
  background: var(--text-secondary);
  transition: inline-size 0.3s ease;
}
.bar-fill-ok { background: var(--ok); }
.bar-fill-warn { background: var(--warn); }
.bar-fill-info { background: var(--info); }
.bar-fill-danger { background: var(--danger); }
.bar-fill-violet { background: var(--violet); }
.bar-seg { block-size: 100%; }

/* Legend */
.legend-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.85rem;
  font-size: 0.74rem;
  color: var(--text-muted);
}
.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 0.36rem;
}
.legend-dot {
  inline-size: 8px;
  block-size: 8px;
  border-radius: 50%;
  flex: none;
}
.legend-dash {
  inline-size: 14px;
  border-block-start: 1.8px dashed var(--text-muted);
  flex: none;
}

/* Charts */
.chart-svg {
  display: block;
  inline-size: 100%;
  block-size: auto;
  overflow: visible;
}
.chart-hover-target {
  cursor: pointer;
  transition: opacity 0.14s, filter 0.14s;
}
.chart-hover-target:hover {
  opacity: 0.85;
}

/* Concentric Ring & Donut */
.ring-panel {
  display: flex;
  flex-direction: column;
  gap: 0.95rem;
}
.ring-top-row {
  display: flex;
  align-items: center;
  gap: 1.2rem;
  flex-wrap: wrap;
}
.ring-box {
  position: relative;
  inline-size: 146px;
  block-size: 146px;
  flex: none;
}
.ring-svg {
  display: block;
}
.ring-center {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  pointer-events: none;
}
.ring-pct {
  font-size: 1.5rem;
  font-weight: 750;
  letter-spacing: -0.035em;
  line-height: 1.08;
  font-variant-numeric: tabular-nums;
}
.ring-label {
  font-size: 0.69rem;
  color: var(--text-muted);
  margin-block-start: 2px;
}

.hairline-list {
  flex: 1;
  min-inline-size: 165px;
  display: flex;
  flex-direction: column;
}
.hairline-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.6rem;
  padding: 0.48rem 0;
  border-block-end: 1px solid var(--border);
  font-size: 0.8rem;
}
.hairline-row:last-child {
  border-block-end: 0;
}

.donut-layout {
  display: flex;
  align-items: center;
  gap: 1.25rem;
  flex-wrap: wrap;
}
.donut-box {
  position: relative;
  inline-size: 152px;
  block-size: 152px;
  margin-inline: auto;
  flex: none;
}

/* Stepped Delivery Funnel */
.funnel-list {
  display: flex;
  flex-direction: column;
  gap: 0.65rem;
}
.funnel-stage {
  display: grid;
  grid-template-columns: 112px minmax(0, 1fr) 86px;
  align-items: center;
  gap: 0.65rem;
  padding: 0.35rem 0.2rem;
  border-radius: var(--radius-xs);
  cursor: default;
}
.funnel-stage:hover {
  background: var(--surface-subtle);
}
.funnel-stage-name {
  font-size: 0.8rem;
  font-weight: 550;
  color: var(--text);
}
.funnel-bar-bg {
  block-size: 26px;
  border-radius: 6px;
  background: var(--surface-subtle);
  overflow: hidden;
  display: flex;
  align-items: center;
  position: relative;
}
.funnel-bar-fill {
  block-size: 100%;
  border-radius: 6px;
  transition: inline-size 0.3s ease;
}
.funnel-bar-hint {
  position: absolute;
  inset-inline-start: 0.6rem;
  font-size: 0.72rem;
  font-weight: 550;
  color: var(--text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-inline-size: calc(100% - 1rem);
}
.funnel-metric {
  text-align: end;
  font-size: 0.78rem;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

/* Linear-Style Clean Issue List */
.issue-list {
  display: flex;
  flex-direction: column;
}
.issue-row {
  display: flex;
  align-items: center;
  gap: 0.65rem;
  padding: 0.6rem 0.55rem;
  border: 0;
  border-block-end: 1px solid var(--border);
  background: transparent;
  inline-size: 100%;
  text-align: start;
  cursor: pointer;
  border-radius: var(--radius-xs);
  transition: background 0.12s;
}
.issue-row:last-child {
  border-block-end: 0;
}
.issue-row:hover {
  background: var(--surface-hover);
}
.issue-id {
  font-family: var(--mono);
  font-size: 0.76rem;
  color: var(--text-muted);
  min-inline-size: 38px;
}
.issue-title {
  flex: 1;
  min-inline-size: 0;
  font-size: 0.83rem;
  font-weight: 550;
  color: var(--text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.avatar {
  inline-size: 20px;
  block-size: 20px;
  border-radius: 50%;
  background: var(--surface-subtle);
  color: var(--text-secondary);
  border: 1px solid var(--border-strong);
  font-size: 0.65rem;
  font-weight: 600;
  display: inline-grid;
  place-items: center;
  flex: none;
  text-transform: uppercase;
}

/* Cycle Health Card (clean Linear Cycles layout — replaces gimmicky 3-ring watch gauge) */
.cycle-hero-stat {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.75rem;
}
.cycle-big-pct {
  font-size: 2rem;
  font-weight: 700;
  letter-spacing: -0.04em;
  line-height: 1.05;
  font-variant-numeric: tabular-nums;
}
.seg-meter {
  block-size: 10px;
  border-radius: 4px;
  background: var(--surface-subtle);
  overflow: hidden;
  display: flex;
  gap: 2px;
}
.seg-meter-part {
  block-size: 100%;
  border-radius: 2px;
}

/* Linear Roadmaps-Style Gantt Timeline */
.gantt-shell {
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
}
.gantt-inner {
  min-inline-size: 740px;
}
.gantt-header {
  display: grid;
  grid-template-columns: 276px 1fr;
  border-block-end: 1px solid var(--border);
  background: var(--surface-subtle);
  font-size: 0.73rem;
  font-weight: 600;
  color: var(--text-muted);
}
.gantt-head-label {
  padding: 0.65rem 0.9rem;
  border-inline-end: 1px solid var(--border);
  display: flex;
  align-items: flex-end;
}
.gantt-head-axis {
  position: relative;
  block-size: 46px;
}
.gantt-tick {
  position: absolute;
  inset-block-end: 7px;
  transform: translateX(-50%);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.gantt-tick:first-child { transform: none; inset-inline-start: 8px !important; }
.gantt-tick:last-of-type { transform: none; inset-inline-start: auto !important; inset-inline-end: 8px; }

.gantt-today-pill {
  position: absolute;
  inset-block-start: 4px;
  transform: translateX(-50%);
  padding: 0.04rem 0.42rem;
  border-radius: 4px;
  background: var(--danger);
  color: #fff;
  font-size: 0.64rem;
  font-weight: 700;
  z-index: 4;
  pointer-events: none;
}

.gantt-row {
  display: grid;
  grid-template-columns: 276px 1fr;
  border-block-end: 1px solid var(--border);
  transition: background 0.12s;
}
.gantt-row:nth-child(even) {
  background: color-mix(in oklab, var(--surface-subtle) 45%, transparent);
}
.gantt-row:last-child {
  border-block-end: 0;
}
.gantt-row:hover {
  background: var(--surface-hover);
}
.gantt-row-label {
  padding: 0.55rem 0.9rem;
  border-inline-end: 1px solid var(--border);
  display: flex;
  align-items: center;
  gap: 0.5rem;
  min-inline-size: 0;
  font-size: 0.8rem;
}
.gantt-row-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
  font-weight: 500;
}
.gantt-row-track {
  position: relative;
  min-block-size: 40px;
  display: flex;
  align-items: center;
}
.gantt-gridline {
  position: absolute;
  inset-block: 0;
  inline-size: 1px;
  background: var(--border);
  opacity: 0.65;
  pointer-events: none;
}
.gantt-today-line {
  position: absolute;
  inset-block: 0;
  inline-size: 1.5px;
  background: var(--danger);
  opacity: 0.78;
  z-index: 3;
  pointer-events: none;
}
.gantt-bar {
  position: absolute;
  block-size: 22px;
  border-radius: 6px;
  overflow: hidden;
  display: flex;
  align-items: center;
  padding: 0;
  border: 1px solid transparent;
  cursor: pointer;
  z-index: 2;
  transition: transform 0.12s, box-shadow 0.14s;
}
.gantt-bar:hover {
  transform: translateY(-1px);
  box-shadow: var(--shadow-sm);
}
.gantt-bar-ok {
  background: var(--ok-soft);
  border-color: color-mix(in oklab, var(--ok) 40%, transparent);
}
.gantt-bar-warn {
  background: var(--warn-soft);
  border-color: color-mix(in oklab, var(--warn) 40%, transparent);
}
.gantt-bar-info {
  background: var(--info-soft);
  border-color: color-mix(in oklab, var(--info) 40%, transparent);
}
.gantt-bar-violet {
  background: var(--violet-soft);
  border-color: color-mix(in oklab, var(--violet) 40%, transparent);
}
.gantt-bar-fill {
  position: absolute;
  inset: 0 auto 0 0;
  border-radius: 5px;
}
.gantt-bar-ok .gantt-bar-fill {
  background: color-mix(in oklab, var(--ok) 36%, var(--surface));
  border-inline-end: 2px solid var(--ok);
}
.gantt-bar-warn .gantt-bar-fill {
  background: color-mix(in oklab, var(--warn) 36%, var(--surface));
  border-inline-end: 2px solid var(--warn);
}
.gantt-bar-info .gantt-bar-fill {
  background: color-mix(in oklab, var(--info) 36%, var(--surface));
  border-inline-end: 2px solid var(--info);
}
.gantt-bar-violet .gantt-bar-fill {
  background: color-mix(in oklab, var(--violet) 36%, var(--surface));
  border-inline-end: 2px solid var(--violet);
}
.gantt-bar-text {
  position: relative;
  z-index: 1;
  padding-inline: 0.48rem;
  font-size: 0.69rem;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  color: var(--text);
  white-space: nowrap;
}

/* Heatmap */
.heatmap-wrap {
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
}
.heatmap-legend {
  display: flex;
  align-items: center;
  gap: 0.3rem;
  font-size: 0.72rem;
  color: var(--text-muted);
}
.heat-swatch {
  inline-size: 11px;
  block-size: 11px;
  border-radius: 3px;
}

/* Milestone Stepper */
.milestone-track {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(195px, 1fr));
  gap: 0.85rem;
  margin-block-end: 0.9rem;
}
.milestone-node {
  padding: 0.85rem 0.95rem;
  border-radius: var(--radius-sm);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
}
.milestone-node-done {
  border-color: color-mix(in oklab, var(--ok) 35%, var(--border));
}

/* Kanban Board */
.kanban-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(290px, 1fr));
  gap: 0.9rem;
  align-items: start;
}
.kanban-col {
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 0.75rem;
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
  min-block-size: 180px;
}
.kanban-col-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-inline: 0.2rem;
  font-size: 0.82rem;
  font-weight: 650;
  color: var(--text-secondary);
}
.task-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.8rem 0.88rem;
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  cursor: pointer;
  text-align: start;
  inline-size: 100%;
  box-shadow: var(--shadow-sm);
  transition: border-color 0.14s, background 0.14s;
}
.task-card:hover {
  border-color: var(--accent-border);
  background: var(--surface-elevated);
}
.task-card:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
.task-card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.4rem;
  font-size: 0.74rem;
  color: var(--text-muted);
}
.task-card-title {
  font-size: 0.85rem;
  font-weight: 600;
  color: var(--text);
  line-height: 1.4;
  word-break: break-word;
}
.task-card-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 0.34rem;
  align-items: center;
}
.task-note-preview {
  font-size: 0.75rem;
  color: var(--text-secondary);
  background: var(--surface-subtle);
  padding: 0.35rem 0.55rem;
  border-radius: 6px;
  border-inline-start: 2px solid var(--accent);
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}

/* Responsive Tables (per responsive-table guide) */
.table-wrapper {
  overflow: auto;
  max-inline-size: 100%;
  max-block-size: min(560px, 72vh);
  container-type: inline-size;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
}
.table-wrapper:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
table.data-table {
  inline-size: 100%;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 0.82rem;
}
table.data-table caption {
  text-align: start;
  padding: 0.55rem 0.8rem;
  font-size: 0.76rem;
  color: var(--text-muted);
  border-block-end: 1px solid var(--border);
}
table.data-table thead {
  position: sticky;
  inset-block-start: 0;
  z-index: 2;
  background: var(--surface-subtle);
}
table.data-table th,
table.data-table td {
  padding: 0.62rem 0.78rem;
  text-align: start;
  border-block-end: 1px solid var(--border);
  vertical-align: top;
}
table.data-table thead th {
  font-size: 0.74rem;
  font-weight: 600;
  color: var(--text-muted);
  white-space: nowrap;
}
table.data-table tbody th {
  position: sticky;
  inset-inline-start: 0;
  z-index: 1;
  background: var(--surface);
  font-weight: 550;
}
table.data-table tbody tr:hover td,
table.data-table tbody tr:hover th {
  background: var(--surface-hover);
}
table.data-table tbody tr.clickable {
  cursor: pointer;
}

@container (width < 640px) {
  table.data-table,
  table.data-table thead,
  table.data-table tbody,
  table.data-table tr,
  table.data-table th,
  table.data-table td {
    display: block;
  }
  table.data-table thead {
    display: none;
  }
  table.data-table tbody tr {
    margin: 0.55rem;
    border: 1px solid var(--border);
    border-radius: var(--radius-sm);
    overflow: hidden;
  }
  table.data-table tbody th {
    position: sticky;
    inset-block-start: 0;
    z-index: 2;
    background: var(--surface-subtle);
    border-block-end: 1px solid var(--border);
  }
  table.data-table tbody td {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 0.75rem;
    border-block-end: 1px dashed var(--border);
  }
  table.data-table tbody td:last-child {
    border-block-end: 0;
  }
  table.data-table tbody td:nth-child(2)::before { content: var(--label-2, ""); font-weight: 600; color: var(--text-muted); flex: none; }
  table.data-table tbody td:nth-child(3)::before { content: var(--label-3, ""); font-weight: 600; color: var(--text-muted); flex: none; }
  table.data-table tbody td:nth-child(4)::before { content: var(--label-4, ""); font-weight: 600; color: var(--text-muted); flex: none; }
  table.data-table tbody td:nth-child(5)::before { content: var(--label-5, ""); font-weight: 600; color: var(--text-muted); flex: none; }
  table.data-table tbody td:nth-child(6)::before { content: var(--label-6, ""); font-weight: 600; color: var(--text-muted); flex: none; }
  table.data-table tbody td:nth-child(7)::before { content: var(--label-7, ""); font-weight: 600; color: var(--text-muted); flex: none; }
}

/* Lists, Checklists & Calm Empty States */
.stack {
  display: flex;
  flex-direction: column;
  gap: 0.65rem;
}
.row-between {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem;
}
.checklist {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.38rem;
}
.check-item {
  display: flex;
  align-items: flex-start;
  gap: 0.52rem;
  font-size: 0.82rem;
  padding: 0.4rem 0.6rem;
  border-radius: 7px;
  background: var(--surface-subtle);
}
.check-box {
  inline-size: 16px;
  block-size: 16px;
  border-radius: 4px;
  display: grid;
  place-items: center;
  flex: none;
  margin-block-start: 2px;
  font-size: 0.68rem;
  font-weight: 700;
  border: 1.5px solid var(--border-strong);
  color: transparent;
}
.check-box.done {
  background: var(--ok);
  border-color: var(--ok);
  color: #fff;
}
.check-text.done {
  color: var(--text-muted);
  text-decoration: line-through;
}

.empty-state {
  padding: 1.5rem 1.1rem;
  text-align: center;
  color: var(--text-muted);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface-subtle);
  font-size: 0.82rem;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.55rem;
}

.commit-row {
  display: flex;
  align-items: center;
  gap: 0.65rem;
  padding: 0.48rem 0;
  border-block-end: 1px solid var(--border);
  font-size: 0.81rem;
}
.commit-row:last-child {
  border-block-end: 0;
}

/* =========================================================
   RIGHT-SIDE INSPECTOR DRAWER & CONFIRMATION MODAL (<dialog>)
   ========================================================= */
dialog {
  padding: 0;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-lg);
  background: var(--surface-elevated);
  color: var(--text);
  box-shadow: var(--shadow-pop);
  inline-size: min(560px, calc(100vw - 2rem));
  max-block-size: min(86dvh, 800px);
}
dialog[open] {
  display: flex;
  flex-direction: column;
}
dialog:modal {
  overscroll-behavior: contain;
}
dialog::backdrop {
  overflow: hidden;
  overscroll-behavior: contain;
  background: rgba(8, 10, 16, 0.48);
  backdrop-filter: blur(3px);
}

dialog.inspector-drawer {
  margin: 0 0 0 auto;
  inline-size: min(520px, 95vw);
  block-size: 100dvh;
  max-block-size: 100dvh;
  border-radius: var(--radius-lg) 0 0 var(--radius-lg);
  border-inline-end: 0;
  border-block: 0;
}

.dialog-head {
  padding: 1rem 1.25rem;
  border-block-end: 1px solid var(--border);
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.75rem;
}
.dialog-head h1 {
  margin: 0;
  font-size: 1rem;
  font-weight: 650;
  line-height: 1.38;
  letter-spacing: -0.015em;
}
.dialog-body {
  padding: 1.15rem 1.25rem;
  overflow-y: auto;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 1.05rem;
}
.dialog-foot {
  padding: 0.85rem 1.25rem;
  border-block-start: 1px solid var(--border);
  display: flex;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 0.5rem;
}

.prop-grid {
  display: grid;
  grid-template-columns: 96px minmax(0, 1fr);
  row-gap: 0.55rem;
  column-gap: 0.75rem;
  padding: 0.8rem 0.9rem;
  border-radius: var(--radius-sm);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  font-size: 0.8rem;
  align-items: center;
}
.prop-key {
  color: var(--text-muted);
  font-weight: 500;
}

.detail-section-title {
  margin: 0 0 0.42rem;
  font-size: 0.76rem;
  font-weight: 650;
  color: var(--text-muted);
}

.note-box {
  padding: 0.75rem 0.9rem;
  border-radius: var(--radius-sm);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  white-space: pre-wrap;
  font-size: 0.82rem;
  word-break: break-word;
}

.cmd-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  padding: 0.42rem 0.65rem;
  border-radius: var(--radius-xs);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  font-family: var(--mono);
  font-size: 0.77rem;
  overflow-x: auto;
}

/* Floating Chart Tooltip */
.chart-tooltip {
  position: fixed;
  z-index: 60;
  pointer-events: none;
  max-inline-size: 270px;
  padding: 0.5rem 0.72rem;
  border-radius: var(--radius-sm);
  background: color-mix(in oklab, var(--surface-elevated) 96%, transparent);
  backdrop-filter: blur(10px);
  border: 1px solid var(--border-strong);
  box-shadow: var(--shadow-pop);
  color: var(--text);
  font-size: 0.75rem;
  line-height: 1.45;
}
.chart-tooltip[hidden] {
  display: none;
}
.chart-tooltip-title {
  font-weight: 650;
  margin-block-end: 0.14rem;
}
.chart-tooltip-body {
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

/* Toast Region */
.toast-region {
  position: fixed;
  inset-block-end: 1rem;
  inset-inline-end: 1rem;
  z-index: 50;
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
  max-inline-size: min(360px, calc(100vw - 2rem));
  pointer-events: none;
}
.toast {
  pointer-events: auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.65rem;
  padding: 0.65rem 0.85rem;
  border-radius: var(--radius-sm);
  background: var(--surface-elevated);
  border: 1px solid var(--border-strong);
  box-shadow: var(--shadow-pop);
  font-size: 0.8rem;
}
.toast-ok { border-inline-start: 3px solid var(--ok); }
.toast-warn { border-inline-start: 3px solid var(--warn); }
.toast-danger { border-inline-start: 3px solid var(--danger); }

.theme-icon-light,
.theme-icon-dark {
  display: none;
  align-items: center;
  gap: 0.45rem;
}
@media (prefers-color-scheme: dark) {
  :root:not(:has(> head > meta[name="color-scheme"][content="light"])) .theme-icon-light { display: inline-flex; }
}
@media (prefers-color-scheme: light) {
  :root:not(:has(> head > meta[name="color-scheme"][content="dark"])) .theme-icon-dark { display: inline-flex; }
}
:root:has(> head > meta[name="color-scheme"][content="dark"]) .theme-icon-light { display: inline-flex; }
:root:has(> head > meta[name="color-scheme"][content="light"]) .theme-icon-dark { display: inline-flex; }

/* Responsive collapse of Sidebar */
@media (max-width: 960px) {
  .app-shell {
    grid-template-columns: 1fr;
  }
  .sidebar {
    position: static;
    block-size: auto;
    border-inline-end: 0;
    border-block-end: 1px solid var(--border);
    padding: 0.65rem 1rem;
    gap: 0.55rem;
  }
  .rail-section-label,
  .rail-pulse,
  .rail-spacer {
    display: none;
  }
  .rail-nav {
    flex-direction: row;
    overflow-x: auto;
    scrollbar-width: none;
  }
  .rail-nav [role="tab"] {
    flex: none;
    inline-size: auto;
  }
  .rail-nav [role="tab"][aria-selected="true"]::after {
    inset-block: auto 0;
    inset-inline: 6px;
    border-inline-start: 0;
    border-block-end: 2.5px solid var(--accent);
  }
  .rail-footer {
    flex-direction: row;
    border-block-start: 0;
    padding-block-start: 0;
  }
  .rail-btn {
    inline-size: auto;
  }
  .content-canvas {
    padding: 1rem 1rem 3rem;
  }
}

@media (forced-colors: active) {
  .card, .metrics-strip, .task-card, .gantt-bar, .milestone-node, .rail-pulse {
    border: 1px solid CanvasText;
    box-shadow: none;
  }
  .rail-nav [role="tab"][aria-selected="true"]::after {
    border-color: Highlight;
  }
}

@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    transition-duration: 0.01ms !important;
    animation-duration: 0.01ms !important;
  }
}
"""

DASHBOARD_JS = r"""
(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const THEME_KEY = "qstack-color-scheme";
  const LANG_KEY = "qstack-lang";
  let svgUid = 0;

  function nextId(prefix) {
    svgUid += 1;
    return `${prefix}-${svgUid}`;
  }

  function readJsonScript(id, fallback) {
    const node = document.getElementById(id);
    if (!node) return fallback;
    try {
      return JSON.parse(node.textContent || "");
    } catch (_err) {
      return fallback;
    }
  }

  let liveSnapshot = readJsonScript("qstack-dashboard-data", {});
  let snapshot = liveSnapshot;
  const runtime = readJsonScript("qstack-runtime-config", { mode: "static", token: null });

  function getSavedLang() {
    try {
      return localStorage.getItem(LANG_KEY) === "zh" ? "zh" : "en";
    } catch (_e) {
      return "en";
    }
  }

  /* ---- Full EN / ZH Internationalization Dictionary (default: English) ---- */
  const I18N = {
    en: {
      pageSuffix: "Project Progress",
      viewsLabel: "Views",
      navOverview: "Overview",
      navTimeline: "Timeline",
      navBoard: "Board",
      navSpecs: "Specs",
      navWorkspace: "Workspace",
      navMetrics: "Metrics",
      headOverview: "Overview",
      headTimeline: "Timeline & Analytics",
      headBoard: "Board & Issues",
      headSpecs: "Specs & Roadmap",
      headWorkspace: "Workspace",
      headMetrics: "Delivery Metrics",
      searchPlaceholder: "Search issues, specs... (⌘K)",
      refresh: "Refresh",
      syncing: "Syncing",
      exportHtml: "Export HTML",
      downloadJson: "Download JSON",
      samplePreview: "Sample Preview",
      exitSample: "Exit Sample Preview",
      lightTheme: "Light Theme",
      darkTheme: "Dark Theme",
      langLabel: "Language",
      langBadge: "EN / 中",
      liveLocal: "Live Local",
      samplePill: "Sample Preview",
      snapshotPrefix: "Snapshot",
      noticeOne: "1 Notice",
      noticeMany: "{n} Notices",
      branch: "Branch",
      window: "Window",
      updated: "Updated",
      dayProgress: "Day {d}/{t}",
      sampleBanner: "Previewing built-in sample project data (Gantt, burndown, funnel, workload, and heatmap). Repository files are untouched.",
      returnLive: "Return to Live Data",
      enableSample: "Enable Sample Preview",
      close: "Close",
      cancel: "Cancel",
      copy: "Copy",
      sweepTitle: "Sweep removable worktrees?",
      sweepBodyPrefix: "Only merged, clean, non-Desktop-App ",
      sweepBodyMid: " worktrees with zero non-regenerable leftovers will be removed (equivalent to ",
      sweepBodySuffix: "):",
      sweepConfirm: "Sweep Worktrees",
      noticesTitle: "Config & Data Notices ({n})",
      noticesSub: "Non-blocking notices — all other project data remains available.",
      noticesHealthy: "All configuration and data sources are healthy.",
      kpiOverall: "Overall Progress",
      kpiOpenDone: "Open / Done",
      kpiPrs: "Pull Requests",
      kpiSpecs: "Specs & Roadmap",
      kpiCode: "Code & Worktrees",
      kpiActiveTodo: "{a} active · {t} todo",
      kpiMergedDraft: "{m} merged · {d} draft",
      kpiSpecsRm: "{s} specs · {r} roadmap",
      kpiCommitsWt: "12w commits · {w} worktrees",
      burndownTitle: "Cycle Burndown",
      burnupTitle: "Cycle Burnup",
      burndownTab: "Burndown",
      burnupTab: "Burnup",
      bdSub: "{scope} · {tot} scope · {rem} remaining",
      bdLegendRem: "Remaining",
      bdLegendDone: "Completed",
      bdLegendIdeal: "Ideal guideline",
      bdLegendScope: "Total scope",
      today: "Today",
      bdEmpty: "No tracked issues in this repository yet. Connect GitHub Issues to plot burndown & burnup curves.",
      cycleHealth: "Cycle Health",
      dateTo: "{a} to {b}",
      ringComplete: "Complete",
      ringDelivery: "Delivery",
      ringCycle: "Cycle",
      ringRoadmap: "Roadmap",
      ringAc: "AC Checks",
      ringSpecs: "Specs",
      timeElapsed: "Time elapsed (Day {d}/{t})",
      funnelTitle: "Delivery Pipeline",
      funnelSub: "Conversion from planned scope to execution, review, and ship",
      openTimeline: "Open Timeline →",
      funnelEmpty: "No pipeline funnel data yet",
      heatmapTitle: "12-Week Activity Heatmap",
      heatmapSub: "Combined local git commits & qstack workflow events",
      heatmapEmpty: "No activity heatmap records yet",
      heatmapSummary: "{c} commits · {e} events (12w)",
      less: "Less",
      more: "More",
      weekdays: ["Mon", "", "Wed", "", "Fri", "", "Sun"],
      activeIssuesTitle: "Active & Upcoming Issues",
      activeIssuesSub: "Click any row to open the slide-over inspector",
      viewBoard: "View Board →",
      noOpenIssues: "No open GitHub issues right now.",
      recentCommitsTitle: "Recent Commits",
      noCommits: "No local commit history",
      ganttTitle: "Project Gantt Timeline",
      ganttSub: "{a} to {b} · Click any bar to inspect details",
      filterAll: "All",
      filterTasks: "Tasks",
      filterSpecs: "Specs",
      filterMilestones: "Milestones",
      ganttWorkItems: "Work Items ({n})",
      ganttEmpty: "No scheduled items match the current filter.",
      legendDone: "Done",
      legendInProgress: "In Progress",
      legendTodo: "Todo",
      legendSpec: "Spec",
      velocityTitle: "Weekly Velocity",
      velocitySub: "Last 8 ISO weeks — created vs completed tasks + commit trend",
      velocityEmpty: "No weekly velocity data yet",
      legendCreated: "Created",
      legendCompleted: "Completed",
      legendCommitsTrend: "Commits trend",
      statusBreakdownTitle: "Status Breakdown",
      statusBreakdownSub: "Hover segments for exact counts and share",
      donutItems: "Items",
      donutEmpty: "No status distribution data yet",
      workloadTitle: "Team Workload",
      workloadSub: "Stacked done, in-progress, and todo tasks by assignee",
      workloadEmpty: "No assignee workload data yet",
      unassigned: "Unassigned",
      labelsAreasTitle: "Labels & Domain Areas",
      labelsAreasSub: "Completion rate by label or spec area",
      labelsAreasEmpty: "No labels or domain areas yet",
      boardAll: "All {n}",
      boardOpen: "Open {n}",
      boardDone: "Done {n}",
      allStatuses: "All statuses",
      allCycles: "All cycles",
      noCycle: "No cycle",
      currentSuffix: " (Current)",
      allAssignees: "All assignees",
      allLabels: "All labels",
      sortNum: "Sort: Number",
      sortProg: "Sort: Progress",
      sortUpd: "Sort: Updated",
      viewKanban: "Board",
      viewList: "List",
      emptyFilteredIssues: "No issues match the current filters.",
      emptyRepoIssues: "No GitHub issues found for this repository.",
      emptyCol: "Empty",
      tasksCap: "{n} issues ({o} open · {d} done) — click a row to inspect",
      colIssue: "Issue",
      colStatus: "Status",
      colProgress: "Progress",
      colCycle: "Cycle",
      colAcSub: "AC / Sub",
      colPrLocal: "PR / Local",
      colAssignee: "Assignee",
      roadmapTitle: "Milestone Roadmap",
      roadmapItems: "{c}/{t} items",
      specsTitle: "Requirement Specs ({n})",
      specsNotCfg: "spec.large.requirementDir not configured",
      specsOpen: "Open",
      specsDone: "Done",
      specsCap: "Scanned {dir} — click a row to inspect",
      colSpec: "Spec",
      colArea: "Area",
      colAcProg: "AC Progress",
      colSizeDesign: "Size / Design",
      specsEmpty: "No requirement docs found. Configure spec.large.requirementDir or dashboard.roadmapFile in .claude/qstack.json.",
      wfTitle: "Wayfinder Frontier",
      wfDecided: "Decided",
      wfFog: "Fog of War",
      wfOos: "Out of Scope",
      wfNodes: "Nodes",
      wfEmpty: "No active wayfinder:map issues.",
      adrTitle: "Architecture Decisions ({n})",
      adrEmpty: "docs.adrDir not configured.",
      wtTitle: "Linked Worktrees ({n})",
      wtSub: "Protects Claude Desktop (.claude/worktrees/*) and unmerged branches",
      sweepBtn: "Sweep Removable ({n})",
      copySweepCli: "Copy Sweep CLI",
      wtCap: "Local linked git worktrees",
      colBranchPath: "Branch / Path",
      colMerged: "Merged",
      colDirtyAhead: "Dirty / Ahead",
      colNotes: "Notes",
      safeToRemove: "Safe to remove",
      wtEmpty: "No linked worktrees outside main checkout.",
      apTitle: "Autopilot Runs & Decision Trails ({n})",
      apIterations: "Iterations",
      apBudget: "Time Budget",
      apInspectTrail: "Inspect decisions.tsv ({n} rows)",
      colTime: "Time",
      colPhase: "Phase",
      colDecision: "Decision",
      colEvidence: "Evidence",
      colResult: "Result",
      apEmptyPre: "No autopilot runs recorded yet (start with ",
      apEmptyPost: ").",
      evTitle: "Verification Evidence Ledger ({n})",
      evVerified: "HEAD {s} verified",
      evMissing: "HEAD {s} missing evidence",
      evCap: "SHA-bound verification records (with patch-id carry-over across clean rebases)",
      colCommit: "Commit",
      colKind: "Kind",
      colSummary: "Summary",
      evEmptyPre: "No evidence entries recorded yet (use ",
      evEmptyPost: ").",
      standaloneTrailsTitle: "Standalone Decision Trails ({n})",
      eventsTitle: "Events ({d}d)",
      doneStarted: "Done / Started",
      boardSyncs: "{n} board syncs",
      mergeWatch: "Merge Watch",
      heldFailed: "{h} held · {f} failed",
      apDone: "Autopilot Done",
      ticksBreakers: "{t} ticks · {b} breakers",
      noTrials: "No trials",
      dailyTitle: "Daily Workflow Activity (14d)",
      dailySub: "Green = merged · Amber = held · Indigo = activity",
      dailyEmpty: "No recent workflow events",
      mwHoldTitle: "Merge Watch & Hold Reasons",
      mwChecks: "Checks",
      noHolds: "No merge holds or gate failures in this window.",
      recentEvTitle: "Recent Workflow Events ({n})",
      recentEvCap: "Recent entries from local events.jsonl",
      colEvent: "Event",
      colPayload: "Payload",
      recentEvEmpty: "No workflow events logged in this window.",
      propStatus: "Status",
      propCycle: "Cycle",
      propAssignee: "Assignee",
      propProgress: "Progress",
      propTier: "Tier",
      propId: "ID",
      propLength: "Length",
      propFile: "File",
      linesUnit: "{n} / {m} lines",
      completion: "Completion",
      linkedPrs: "Linked Pull Requests",
      acSection: "Acceptance Criteria ({c}/{t})",
      latestNote: "Latest Status Note (@{a} · {t})",
      milestonesSec: "Milestones ({n})",
      localCtx: "Local Context",
      archived: "Archived",
      workDir: "Work Dir",
      quickCli: "Quick CLI Commands",
      openGithub: "Open on GitHub",
      openIssue: "Open Issue #{n}",
      linkedDesign: "Linked Design Doc",
      specAcSec: "Spec Acceptance Criteria ({c}/{t})",
      linked: "Linked",
      missing: "Missing",
      planned: "Planned",
      inProgress: "In Progress",
      completed: "Completed",
      toastSampleOn: "Sample preview enabled (live project untouched)",
      toastSampleOff: "Returned to live project data",
      toastThemeSys: "Theme set to match system",
      toastThemeDark: "Switched to Dark theme",
      toastThemeLight: "Switched to Light theme",
      toastLangZh: "已切换为中文界面",
      toastLangEn: "Switched to English",
      toastRefreshed: "Synced latest project progress",
      toastRefreshFail: "Refresh failed: {e}",
      toastExported: "Exported static HTML to {p}",
      toastDownloaded: "Downloaded project JSON snapshot",
      toastExportFail: "Export failed: {e}",
      toastSweepNone: "No REMOVABLE worktrees to clean",
      toastSweepOk: "Removed {r} worktree(s)",
      toastSweepPartial: "Sweep finished: {r} removed, {f} failed",
      toastSweepFail: "Sweep failed: {e}",
      toastCopied: "Copied {lbl}",
      toastCopyFail: "Copy failed — select and copy manually",
      progSources: {
        closed: "Closed",
        "sub-issues+ac": "Sub-issues + ACs",
        "sub-issues": "Sub-issues",
        ac: "AC checklist",
        "pr-merged": "PR merged",
        "pr-open": "PR in review",
        "pr-draft": "Draft PR",
        "in-progress": "In progress",
        todo: "Not started",
      },
    },
    zh: {
      pageSuffix: "项目管理进度",
      viewsLabel: "工作视图",
      navOverview: "总览",
      navTimeline: "排期甘特",
      navBoard: "任务看板",
      navSpecs: "需求规划",
      navWorkspace: "本地工作区",
      navMetrics: "交付统计",
      headOverview: "项目总览",
      headTimeline: "排期甘特与分析",
      headBoard: "任务与看板",
      headSpecs: "需求与里程碑",
      headWorkspace: "本地工作区",
      headMetrics: "交付统计",
      searchPlaceholder: "搜索任务 / 需求 (⌘K)",
      refresh: "刷新",
      syncing: "同步中",
      exportHtml: "导出静态页",
      downloadJson: "下载 JSON",
      samplePreview: "示例数据预览",
      exitSample: "退出示例预览",
      lightTheme: "浅色外观",
      darkTheme: "深色外观",
      langLabel: "语言",
      langBadge: "中 / EN",
      liveLocal: "实时本地",
      samplePill: "示例预览",
      snapshotPrefix: "静态快照",
      noticeOne: "1 条提示",
      noticeMany: "{n} 条提示",
      branch: "当前分支",
      window: "周期时间",
      updated: "同步时间",
      dayProgress: "第 {d}/{t} 天",
      sampleBanner: "当前正在预览内置的完整项目示例数据（用于体验甘特排期、燃尽/燃起、漏斗、负载与热力图），不会改动仓库任何文件。",
      returnLive: "返回真实项目数据",
      enableSample: "开启示例数据预览",
      close: "关闭",
      cancel: "取消",
      copy: "复制",
      sweepTitle: "确认清理可移除 Worktree？",
      sweepBodyPrefix: "仅移除已合并、工作区干净、无非再生遗留且非 Desktop App 管理的 ",
      sweepBodyMid: " worktree（等价于 ",
      sweepBodySuffix: "）：",
      sweepConfirm: "确认清理",
      noticesTitle: "配置与数据提示 ({n})",
      noticesSub: "非阻断提示：不影响看板其余数据的正常展示。",
      noticesHealthy: "当前配置与数据源一切正常。",
      kpiOverall: "总完成度",
      kpiOpenDone: "未完成 / 已完成",
      kpiPrs: "Pull Requests",
      kpiSpecs: "需求与规划",
      kpiCode: "代码与工作区",
      kpiActiveTodo: "进行中 {a} · 待开始 {t}",
      kpiMergedDraft: "已合并 {m} · Draft {d}",
      kpiSpecsRm: "Specs {s} · Roadmap {r}",
      kpiCommitsWt: "12 周提交 · Worktree {w}",
      burndownTitle: "周期燃尽曲线",
      burnupTitle: "周期燃起曲线",
      burndownTab: "燃尽",
      burnupTab: "燃起",
      bdSub: "{scope} · 总范围 {tot} · 剩余 {rem}",
      bdLegendRem: "实际剩余",
      bdLegendDone: "累计完成",
      bdLegendIdeal: "理想基线",
      bdLegendScope: "范围总量",
      today: "今日",
      bdEmpty: "当前仓库暂无已追踪的任务记录（连接 GitHub Issues 后自动绘制燃尽/燃起曲线）。",
      cycleHealth: "周期健康与多维进度",
      dateTo: "{a} 至 {b}",
      ringComplete: "总完成度",
      ringDelivery: "总体交付",
      ringCycle: "当前周期",
      ringRoadmap: "Roadmap",
      ringAc: "AC 验收",
      ringSpecs: "需求文档",
      timeElapsed: "周期时间已过 (第 {d}/{t} 天)",
      funnelTitle: "研发交付漏斗",
      funnelSub: "从需求池到执行、评审直至交付的阶段转化",
      openTimeline: "查看排期甘特 →",
      funnelEmpty: "暂无交付漏斗数据",
      heatmapTitle: "12 周研发活跃热力图",
      heatmapSub: "聚合本地 Git 提交与 qstack 工作流事件",
      heatmapEmpty: "暂无活跃热力图记录",
      heatmapSummary: "近 12 周 {c} 次提交 · {e} 次事件",
      less: "少",
      more: "多",
      weekdays: ["一", "", "三", "", "五", "", "日"],
      activeIssuesTitle: "进行中与待推进任务",
      activeIssuesSub: "点击任意条目在右侧展开详情抽屉",
      viewBoard: "全部任务 →",
      noOpenIssues: "当前没有未完成的 GitHub Issues。",
      recentCommitsTitle: "近期代码提交",
      noCommits: "暂无本地提交历史",
      ganttTitle: "项目甘特排期图",
      ganttSub: "{a} 至 {b} · 点击进度条查看右侧详情抽屉",
      filterAll: "全部",
      filterTasks: "任务",
      filterSpecs: "需求",
      filterMilestones: "里程碑",
      ganttWorkItems: "工作项 ({n})",
      ganttEmpty: "当前筛选条件下暂无排期项。",
      legendDone: "已完成",
      legendInProgress: "进行中",
      legendTodo: "待开始",
      legendSpec: "需求规格",
      velocityTitle: "周交付速度与提交趋势",
      velocitySub: "近 8 周新增任务 vs 完成交付 + 提交曲线",
      velocityEmpty: "暂无周交付速度数据",
      legendCreated: "新增任务",
      legendCompleted: "完成任务",
      legendCommitsTrend: "提交趋势",
      statusBreakdownTitle: "任务状态分布环",
      statusBreakdownSub: "悬停查看各状态数量与占比",
      donutItems: "总工作项",
      donutEmpty: "暂无状态分布数据",
      workloadTitle: "团队成员工作负载",
      workloadSub: "按负责人统计已完成 / 进行中 / 待开始",
      workloadEmpty: "暂无负责人负载数据",
      unassigned: "未分配",
      labelsAreasTitle: "模块领域与标签进度",
      labelsAreasSub: "按功能域或标签统计完成率",
      labelsAreasEmpty: "暂无模块领域或标签统计",
      boardAll: "全部 {n}",
      boardOpen: "未完成 {n}",
      boardDone: "已完成 {n}",
      allStatuses: "全部状态",
      allCycles: "全部周期",
      noCycle: "未分配周期",
      currentSuffix: " (当前)",
      allAssignees: "全部负责人",
      allLabels: "全部标签",
      sortNum: "按编号",
      sortProg: "按进度",
      sortUpd: "按最近更新",
      viewKanban: "看板",
      viewList: "列表",
      emptyFilteredIssues: "当前筛选条件下没有匹配的任务。",
      emptyRepoIssues: "当前仓库尚无 GitHub Issues。",
      emptyCol: "空",
      tasksCap: "匹配 {n} 个任务（未完成 {o} · 已完成 {d}），点击打开右侧详情",
      colIssue: "任务",
      colStatus: "状态",
      colProgress: "进度",
      colCycle: "周期",
      colAcSub: "AC / 子任务",
      colPrLocal: "PR / 本地",
      colAssignee: "负责人",
      roadmapTitle: "里程碑路线图",
      roadmapItems: "{c}/{t} 项",
      specsTitle: "需求文档与规格 ({n})",
      specsNotCfg: "未配置 spec.large.requirementDir",
      specsOpen: "未完成",
      specsDone: "已完成",
      specsCap: "扫描目录 {dir} · 点击查看右侧详情",
      colSpec: "需求文档",
      colArea: "领域",
      colAcProg: "AC 进度",
      colSizeDesign: "篇幅 / 设计稿",
      specsEmpty: "未扫描到需求文档，可在 .claude/qstack.json 中配置 spec.large.requirementDir 或 dashboard.roadmapFile。",
      wfTitle: "Wayfinder 探索前沿",
      wfDecided: "已决策",
      wfFog: "探索迷雾",
      wfOos: "范围外",
      wfNodes: "决策节点",
      wfEmpty: "当前无 wayfinder:map 探索地图。",
      adrTitle: "架构决策 ADRs ({n})",
      adrEmpty: "未配置 docs.adrDir。",
      wtTitle: "关联 Worktrees ({n})",
      wtSub: "自动保护 Claude Desktop (.claude/worktrees/*) 与未合并分支",
      sweepBtn: "清理可移除 ({n})",
      copySweepCli: "复制清理命令",
      wtCap: "本地关联 Git Worktree 状态列表",
      colBranchPath: "分支 / 路径",
      colMerged: "已合并",
      colDirtyAhead: "脏文件 / Ahead",
      colNotes: "说明",
      safeToRemove: "可安全移除",
      wtEmpty: "当前主仓库外没有活跃的 linked worktree。",
      apTitle: "Autopilot 运行与决策轨迹 ({n})",
      apIterations: "迭代进度",
      apBudget: "时间预算",
      apInspectTrail: "展开 decisions.tsv ({n} 行)",
      colTime: "时间",
      colPhase: "阶段",
      colDecision: "决策",
      colEvidence: "证据",
      colResult: "结果",
      apEmptyPre: "尚无 Autopilot 运行记录（使用 ",
      apEmptyPost: " 启动）。",
      evTitle: "SHA 验证证据账本 ({n})",
      evVerified: "HEAD {s} 通过",
      evMissing: "HEAD {s} 缺失证据",
      evCap: "SHA 绑定验证记录（支持 clean rebase patch-id 延续）",
      colCommit: "Commit",
      colKind: "类型",
      colSummary: "摘要",
      evEmptyPre: "尚无验证证据记录（使用 ",
      evEmptyPost: " 记录）。",
      standaloneTrailsTitle: "独立决策轨迹 ({n})",
      eventsTitle: "事件总数 ({d}天)",
      doneStarted: "任务完成 / 启动",
      boardSyncs: "Board Sync {n}",
      mergeWatch: "Merge Watch",
      heldFailed: "Held {h} · Failed {f}",
      apDone: "Autopilot 完成",
      ticksBreakers: "Ticks {t} · Breakers {b}",
      noTrials: "无记录",
      dailyTitle: "每日工作流活跃（近 14 天）",
      dailySub: "绿=含合并 · 橙=含 Hold · 蓝=常规事件",
      dailyEmpty: "暂无近期工作流事件",
      mwHoldTitle: "Merge Watch 与 Hold 原因",
      mwChecks: "Merge 检测",
      noHolds: "统计窗口内无 Merge Hold 或阻断记录。",
      recentEvTitle: "最近工作流事件 ({n})",
      recentEvCap: "来自本地 events.jsonl",
      colEvent: "事件",
      colPayload: "数据",
      recentEvEmpty: "统计窗口内无事件日志记录。",
      propStatus: "状态",
      propCycle: "周期",
      propAssignee: "负责人",
      propProgress: "进度依据",
      propTier: "规格层级",
      propId: "标识",
      propLength: "篇幅",
      propFile: "路径",
      linesUnit: "{n} / {m} 行",
      completion: "完成进度",
      linkedPrs: "关联 Pull Requests",
      acSection: "验收标准 AC ({c}/{t})",
      latestNote: "最新进度说明 (@{a} · {t})",
      milestonesSec: "里程碑记录 ({n})",
      localCtx: "本地关联上下文",
      archived: "已归档",
      workDir: "工作目录",
      quickCli: "快捷 CLI 命令",
      openGithub: "在 GitHub 中打开",
      openIssue: "打开 Issue #{n}",
      linkedDesign: "关联设计文档",
      specAcSec: "文档内 AC 检查项 ({c}/{t})",
      linked: "已关联",
      missing: "缺失",
      planned: "规划中",
      inProgress: "进行中",
      completed: "已完成",
      toastSampleOn: "已切换为示例预览数据（不影响真实项目）",
      toastSampleOff: "已恢复真实项目数据",
      toastThemeSys: "主题已恢复跟随系统",
      toastThemeDark: "已切换深色外观",
      toastThemeLight: "已切换浅色外观",
      toastLangZh: "已切换为中文界面",
      toastLangEn: "Switched to English",
      toastRefreshed: "已同步项目最新进度",
      toastRefreshFail: "刷新失败: {e}",
      toastExported: "已导出静态页到 {p}",
      toastDownloaded: "已下载项目 JSON 快照",
      toastExportFail: "导出失败: {e}",
      toastSweepNone: "当前没有可安全清理的 REMOVABLE worktree",
      toastSweepOk: "已安全清理 {r} 个 worktree",
      toastSweepPartial: "清理完成：移除 {r} 个，失败 {f} 个",
      toastSweepFail: "清理失败: {e}",
      toastCopied: "已复制{lbl}",
      toastCopyFail: "复制失败，请手动复制",
      progSources: {
        closed: "已完成",
        "sub-issues+ac": "子任务 + AC",
        "sub-issues": "子任务",
        ac: "AC 勾选",
        "pr-merged": "PR 已合并",
        "pr-open": "PR 评审中",
        "pr-draft": "Draft PR",
        "in-progress": "进行中",
        todo: "未开始",
      },
    },
  };

  const DATA_ZH_MAP = {
    "All project tasks": "全项目任务",
    "14-day window": "近 14 天窗口",
    "Completed (Roadmap)": "已完成 (Roadmap)",
    "Remaining (Roadmap)": "待完成 (Roadmap)",
    "Planned Scope": "需求与任务池",
    "In Execution": "已进入执行",
    "PRs & Review": "PR 评审 / 合并",
    Delivered: "已交付完成",
    Unassigned: "未分配",
    "No tracked tasks or specs": "暂无追踪任务或需求",
  };

  const state = {
    lang: getSavedLang(),
    activeTab: "overview",
    sampleMode: false,
    search: "",
    burndownMode: "burndown",
    ganttFilter: "all",
    completionFilter: "all",
    statusFilter: "all",
    sprintFilter: "all",
    assigneeFilter: "all",
    labelFilter: "all",
    sortBy: "number",
    boardView: "kanban",
    specFilter: "all",
    busy: false,
  };

  function tr(key, vars) {
    const dict = I18N[state.lang] || I18N.en;
    let val = dict[key];
    if (val === undefined) val = I18N.en[key] !== undefined ? I18N.en[key] : key;
    if (typeof val !== "string" || !vars) return val;
    return val.replace(/\{(\w+)\}/g, (_m, k) => (vars[k] !== undefined && vars[k] !== null ? String(vars[k]) : ""));
  }

  function locData(raw) {
    if (state.lang !== "zh" || typeof raw !== "string") return raw;
    return DATA_ZH_MAP[raw] || raw;
  }

  /* ---- Safe DOM Builders (createElement + textContent only) ---- */
  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v === null || v === undefined || v === false) continue;
        if (k === "className") node.className = String(v);
        else if (k === "textContent") node.textContent = String(v);
        else if (k === "style" && typeof v === "object") {
          for (const [sk, sv] of Object.entries(v)) {
            if (sk.startsWith("--")) node.style.setProperty(sk, String(sv));
            else node.style[sk] = String(sv);
          }
        } else if (k.startsWith("on") && typeof v === "function") {
          node.addEventListener(k.slice(2).toLowerCase(), v);
        } else if (v === true) {
          node.setAttribute(k, "");
        } else {
          node.setAttribute(k, String(v));
        }
      }
    }
    for (const child of children) {
      if (child === null || child === undefined || child === false) continue;
      if (Array.isArray(child)) {
        for (const nested of child) {
          if (nested !== null && nested !== undefined && nested !== false) {
            node.appendChild(
              typeof nested === "string" || typeof nested === "number"
                ? document.createTextNode(String(nested))
                : nested
            );
          }
        }
      } else if (typeof child === "string" || typeof child === "number") {
        node.appendChild(document.createTextNode(String(child)));
      } else {
        node.appendChild(child);
      }
    }
    return node;
  }

  function svgEl(tag, attrs, ...children) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v !== null && v !== undefined) node.setAttribute(k, String(v));
      }
    }
    for (const child of children) {
      if (child) node.appendChild(child);
    }
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function safeHref(raw) {
    if (typeof raw !== "string") return null;
    const trimmed = raw.trim();
    return /^https?:\/\//i.test(trimmed) ? trimmed : null;
  }

  function safeLink(text, url, className) {
    const href = safeHref(url);
    if (!href) return el("span", { className }, text);
    return el("a", { href, target: "_blank", rel: "noopener noreferrer", className }, text);
  }

  function toneColor(tone) {
    const map = {
      ok: "var(--ok)",
      warn: "var(--warn)",
      info: "var(--info)",
      danger: "var(--danger)",
      violet: "var(--violet)",
      accent: "var(--accent)",
    };
    return map[tone] || "var(--accent)";
  }

  function statusIcon(bucket) {
    if (bucket === "completed") {
      return svgEl(
        "svg",
        { class: "icon icon-sm", viewBox: "0 0 16 16", fill: "none", "aria-hidden": "true" },
        svgEl("circle", { cx: "8", cy: "8", r: "6.2", fill: "var(--ok)" }),
        svgEl("path", { d: "M5.4 8.2 7.1 9.9 10.8 6.2", stroke: "#fff", "stroke-width": "1.6", "stroke-linecap": "round", "stroke-linejoin": "round" })
      );
    }
    if (bucket === "in_progress") {
      return svgEl(
        "svg",
        { class: "icon icon-sm", viewBox: "0 0 16 16", fill: "none", "aria-hidden": "true" },
        svgEl("circle", { cx: "8", cy: "8", r: "6", stroke: "var(--warn)", "stroke-width": "1.6" }),
        svgEl("path", { d: "M8 4.4A3.6 3.6 0 0 1 11.6 8H8V4.4Z", fill: "var(--warn)" })
      );
    }
    return svgEl(
      "svg",
      { class: "icon icon-sm", viewBox: "0 0 16 16", fill: "none", "aria-hidden": "true" },
      svgEl("circle", { cx: "8", cy: "8", r: "6", stroke: "var(--text-muted)", "stroke-width": "1.5", "stroke-dasharray": "2.4 2.2" })
    );
  }

  /* ---- Interactive Floating Chart Tooltip ---- */
  function showChartTooltip(e, title, lines) {
    const tip = document.getElementById("chart-tooltip");
    if (!tip) return;
    clearNode(tip);
    if (title) tip.appendChild(el("div", { className: "chart-tooltip-title" }, title));
    const list = Array.isArray(lines) ? lines : [lines];
    for (const line of list) {
      if (line) tip.appendChild(el("div", { className: "chart-tooltip-body" }, line));
    }
    tip.hidden = false;
    positionChartTooltip(e, tip);
  }

  function positionChartTooltip(e, tip) {
    const pad = 14;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const rect = tip.getBoundingClientRect();
    let x = (e.clientX || 0) + pad;
    let y = (e.clientY || 0) + pad;
    if (x + rect.width + 12 > vw) x = Math.max(8, (e.clientX || 0) - rect.width - pad);
    if (y + rect.height + 12 > vh) y = Math.max(8, (e.clientY || 0) - rect.height - pad);
    tip.style.left = `${x}px`;
    tip.style.top = `${y}px`;
  }

  function hideChartTooltip() {
    const tip = document.getElementById("chart-tooltip");
    if (tip) tip.hidden = true;
  }

  function attachTooltip(node, title, lines) {
    node.addEventListener("pointerenter", (e) => showChartTooltip(e, title, lines));
    node.addEventListener("pointermove", (e) => {
      const tip = document.getElementById("chart-tooltip");
      if (tip && !tip.hidden) positionChartTooltip(e, tip);
    });
    node.addEventListener("pointerleave", hideChartTooltip);
    node.addEventListener("blur", hideChartTooltip);
    return node;
  }

  function formatTime(iso) {
    if (!iso) return "—";
    try {
      const d = new Date(iso);
      if (Number.isNaN(d.getTime())) return String(iso);
      return d.toLocaleString(state.lang === "zh" ? "zh-CN" : "en-US", {
        month: state.lang === "zh" ? "2-digit" : "short",
        day: state.lang === "zh" ? "2-digit" : "numeric",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });
    } catch (_e) {
      return String(iso);
    }
  }

  function renderFormattedNote(text) {
    const box = el("div", { className: "note-box" });
    const lines = String(text || "").split(/\r?\n/);
    lines.forEach((line, idx) => {
      if (idx > 0) box.appendChild(document.createElement("br"));
      const parts = line.split(/(\*\*[^*]+\*\*)/g);
      for (const part of parts) {
        if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) {
          box.appendChild(el("strong", null, part.slice(2, -2)));
        } else if (part) {
          box.appendChild(document.createTextNode(part));
        }
      }
    });
    return box;
  }

  function formatPct(pct) {
    return pct === null || pct === undefined ? "—" : `${pct}%`;
  }

  function progressSourceLabel(src) {
    const dict = (I18N[state.lang] || I18N.en).progSources;
    return dict[src] || src || "";
  }

  function pillForStatus(status, completed) {
    if (completed) return el("span", { className: "pill pill-ok" }, el("span", { className: "pill-dot", style: { background: "var(--ok)" } }), status || "Done");
    const lower = String(status || "").toLowerCase();
    if (lower.includes("progress") || lower.includes("review") || lower.includes("doing")) {
      return el("span", { className: "pill pill-warn" }, el("span", { className: "pill-dot", style: { background: "var(--warn)" } }), status);
    }
    if (lower.includes("block") || lower.includes("fail")) {
      return el("span", { className: "pill pill-danger" }, el("span", { className: "pill-dot", style: { background: "var(--danger)" } }), status);
    }
    return el("span", { className: "pill" }, el("span", { className: "pill-dot", style: { background: "var(--text-muted)" } }), status || "Todo");
  }

  function pillForPrChecks(checks) {
    if (!checks || checks.state === "none") return null;
    if (checks.state === "pass") return el("span", { className: "pill pill-ok" }, `CI ${checks.pass}/${checks.total}`);
    if (checks.state === "fail") return el("span", { className: "pill pill-danger" }, state.lang === "zh" ? `CI ${checks.fail} 失败` : `CI ${checks.fail} failed`);
    return el("span", { className: "pill pill-warn" }, state.lang === "zh" ? `CI ${checks.pending} 运行中` : `CI ${checks.pending} pending`);
  }

  function pillForWorktreeStatus(status) {
    if (status === "REMOVABLE") return el("span", { className: "pill pill-ok" }, "REMOVABLE");
    if (status === "DESKTOP-APP") return el("span", { className: "pill pill-violet" }, "DESKTOP-APP");
    if (status === "MISSING") return el("span", { className: "pill pill-danger" }, "MISSING");
    return el("span", { className: "pill pill-warn" }, "KEEP");
  }

  function pillForAutopilotStatus(status) {
    if (status === "running") return el("span", { className: "pill pill-ok" }, el("span", { className: "pill-dot", style: { background: "var(--ok)" } }), "running");
    if (status === "completed") return el("span", { className: "pill pill-ok" }, "completed");
    if (status === "paused" || status === "parked") return el("span", { className: "pill pill-warn" }, status);
    return el("span", { className: "pill pill-danger" }, status || "unknown");
  }

  function barRow(label, rightText, pct, variantClass, medium) {
    const safePct = Math.max(0, Math.min(100, Number(pct || 0)));
    return el(
      "div",
      { className: "bar-row" },
      el("div", { className: "bar-head" }, el("span", null, label), el("span", { className: "mono num" }, rightText)),
      el(
        "div",
        {
          className: `bar-track ${medium ? "bar-track-md" : ""}`.trim(),
          role: "progressbar",
          "aria-valuenow": safePct,
          "aria-valuemin": 0,
          "aria-valuemax": 100,
          "aria-label": label,
        },
        el("div", { className: `bar-fill ${variantClass || ""}`.trim(), style: { inlineSize: `${safePct}%` } })
      )
    );
  }

  function copyCommand(cmdText, label) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(cmdText).then(
        () => showToast(tr("toastCopied", { lbl: label || (state.lang === "zh" ? "命令" : "command") }), "ok"),
        () => showToast(tr("toastCopyFail"), "warn")
      );
    } else {
      showToast(cmdText, "warn");
    }
  }

  /* ---- Notifications ---- */
  function announceSR(message) {
    if (typeof document.ariaNotify === "function") {
      try { document.ariaNotify(message); return; } catch (_e) {}
    }
    const region = document.getElementById("sr-announce");
    if (region) {
      region.textContent = "";
      window.setTimeout(() => { region.textContent = message; }, 20);
    }
  }

  function showToast(message, level) {
    if (document.querySelector("dialog[open]")) {
      announceSR(message);
      return;
    }
    const container = document.getElementById("toast-region");
    if (!container) return;
    const toast = el(
      "div",
      { className: `toast toast-${level || "ok"}` },
      el("span", null, message),
      el("button", { type: "button", className: "btn btn-ghost btn-sm", "aria-label": tr("close"), onClick: () => toast.remove() }, "×")
    );
    container.appendChild(toast);
    announceSR(message);
    const scheduleDismiss = () => {
      window.setTimeout(() => {
        if (toast.contains(document.activeElement)) {
          toast.addEventListener("focusout", scheduleDismiss, { once: true });
          return;
        }
        toast.remove();
      }, 4200);
    };
    scheduleDismiss();
  }

  function smoothPath(pts) {
    if (!pts.length) return "";
    if (pts.length === 1) return `M${pts[0].x.toFixed(1)},${pts[0].y.toFixed(1)}`;
    let d = `M${pts[0].x.toFixed(1)},${pts[0].y.toFixed(1)}`;
    for (let i = 0; i < pts.length - 1; i++) {
      const p0 = pts[i];
      const p1 = pts[i + 1];
      const mx = ((p0.x + p1.x) / 2).toFixed(1);
      d += ` C${mx},${p0.y.toFixed(1)} ${mx},${p1.y.toFixed(1)} ${p1.x.toFixed(1)},${p1.y.toFixed(1)}`;
    }
    return d;
  }

  /* ---- Built-in Sample Preview Dataset (bilingual) ---- */
  function buildSampleSnapshot(base, lang) {
    const zh = lang === "zh";
    const today = new Date();
    const fmtD = (offset) => new Date(today.getTime() + offset * 86400000).toISOString().slice(0, 10);
    const sprintName = "Cycle 24 · Q4 Delivery";
    const series = [];
    const totalScope = 12;
    const remainCurve = [12, 12, 11, 10, 10, 9, 8, 7, 6, 5, null, null, null, null];
    for (let i = 0; i < 14; i++) {
      const rem = remainCurve[i];
      const dateStr = fmtD(i - 9);
      series.push({
        date: dateStr,
        label: dateStr.slice(5),
        ideal: Number((totalScope * (1 - i / 13)).toFixed(2)),
        remaining: rem,
        completed: rem === null ? null : totalScope - rem,
        scope: i < 3 ? 10 : totalScope,
        isToday: i === 9,
        isFuture: i > 9,
      });
    }

    const tasks = [
      { number: 142, title: zh ? "重构项目管理展示中心与甘特排期视图" : "Visual PM Studio: Gantt timeline, burndown & delivery insights", state: "OPEN", url: "", boardStatus: "In Progress", sprint: sprintName, assignees: ["jackqin"], labels: [{ name: "frontend", color: "5e6ad2" }, { name: "design", color: "7c3aed" }], createdAt: `${fmtD(-7)}T09:00:00Z`, updatedAt: `${fmtD(0)}T08:00:00Z`, closedAt: null, subIssues: { total: 4, completed: 3, pct: 75 }, acceptanceCriteria: { total: 4, completed: 3, pct: 75, items: [{ checked: true, text: zh ? "Linear 风格侧边栏与一体化指标带" : "Linear-style workspace rail & unified metrics strip" }, { checked: true, text: zh ? "平滑燃尽/燃起图与甘特排期" : "Smooth burndown/burnup & interactive Gantt timeline" }, { checked: true, text: zh ? "右侧滑出详情抽屉" : "Right-side slide-over inspector drawer" }, { checked: false, text: zh ? "静态单页 CI 自动发布" : "Automated CI static HTML export" }] }, latestStatusNote: { author: "jackqin", updatedAt: `${fmtD(0)}T08:00:00Z`, body: zh ? "**Done:** 完成 App Shell 视觉重构与 9 类项目管理图表。\n**Next:** 接入项目 CI 自动构建快照。" : "**Done:** Completed App Shell redesign and all 9 SVG PM charts.\n**Next:** Wire optional CI snapshot export workflow." }, milestones: [{ author: "jackqin", updatedAt: `${fmtD(-2)}T16:00:00Z`, body: zh ? "设计评审通过，确认零外部依赖方案。" : "Design review approved — zero external runtime dependencies." }], linkedPrs: [{ number: 208, title: "feat(dashboard): Linear-inspired visual studio", state: "OPEN", url: "", headRefName: "142-dashboard-ui", isDraft: false, checks: { state: "pass", pass: 6, fail: 0, pending: 0, total: 6 } }], worktree: { path: ".worktree/142-dashboard-ui", branch: "142-dashboard-ui", status: "KEEP", dirty: 2, ahead: 3 }, workFolder: { path: ".work/142", archived: false, fileCount: 3, files: ["plan.md", "decisions.tsv", "notes.md"], hasTrail: true, trailRowCount: 6 }, reqDoc: { id: "REQ-142", path: "docs/requirements/dashboard/studio.md", title: "REQ-142 Visual PM Studio" }, tier: "large", progressPct: 75, progressSource: "sub-issues+ac", bucket: "in_progress", completed: false },
      { number: 145, title: zh ? "GitHub Projects v2 分页缓存与速率保护" : "GitHub Projects v2 pagination cache & rate-limit guard", state: "OPEN", url: "", boardStatus: "In Progress", sprint: sprintName, assignees: ["lin"], labels: [{ name: "backend", color: "0284c7" }], createdAt: `${fmtD(-5)}T10:00:00Z`, updatedAt: `${fmtD(-1)}T11:00:00Z`, closedAt: null, subIssues: { total: 2, completed: 1, pct: 50 }, acceptanceCriteria: { total: 2, completed: 1, pct: 50, items: [{ checked: true, text: zh ? "GraphQL 单次聚合状态与 Sprint" : "Single-pass GraphQL board + sprint lookup" }, { checked: false, text: zh ? "降级至 gh issue list 回归测试" : "Offline fallback regression coverage" }] }, latestStatusNote: { author: "lin", updatedAt: `${fmtD(-1)}T11:00:00Z`, body: zh ? "**Done:** GraphQL 查询上线。\n**Next:** 补全断网降级单测。" : "**Done:** GraphQL single-pass fetch landed.\n**Next:** Add timeout fallback unit tests." }, milestones: [], linkedPrs: [{ number: 211, title: "perf: single-pass board query", state: "OPEN", url: "", headRefName: "145-board-cache", isDraft: true, checks: { state: "pending", pass: 3, fail: 0, pending: 1, total: 4 } }], worktree: null, workFolder: null, reqDoc: null, tier: "medium", progressPct: 50, progressSource: "sub-issues+ac", bucket: "in_progress", completed: false },
      { number: 149, title: zh ? "Autopilot 跨模型 Trail 审计汇总面板" : "Cross-model Autopilot decision trail audit summary panel", state: "OPEN", url: "", boardStatus: "In Progress", sprint: sprintName, assignees: ["maya"], labels: [{ name: "ai", color: "7c3aed" }], createdAt: `${fmtD(-4)}T09:00:00Z`, updatedAt: `${fmtD(0)}T07:30:00Z`, closedAt: null, subIssues: { total: 3, completed: 2, pct: 67 }, acceptanceCriteria: { total: 0, completed: 0, pct: null, items: [] }, latestStatusNote: null, milestones: [], linkedPrs: [], worktree: null, workFolder: null, reqDoc: { id: "REQ-149", path: "docs/requirements/autopilot/trail-audit.md", title: "REQ-149 Cross-Model Trail Audit" }, tier: "large", progressPct: 67, progressSource: "sub-issues", bucket: "in_progress", completed: false },
      { number: 153, title: zh ? "支持导出多项目 Portfolio 聚合周报" : "Multi-repo portfolio weekly digest & print stylesheet", state: "OPEN", url: "", boardStatus: "Todo", sprint: sprintName, assignees: ["maya"], labels: [{ name: "design", color: "7c3aed" }], createdAt: `${fmtD(-2)}T09:00:00Z`, updatedAt: `${fmtD(-1)}T09:00:00Z`, closedAt: null, subIssues: { total: 0, completed: 0, pct: null }, acceptanceCriteria: { total: 2, completed: 0, pct: 0, items: [{ checked: false, text: zh ? "多项目配置索引" : "Multi-repo config index" }, { checked: false, text: zh ? "打印样式优化" : "Print-optimized layout" }] }, latestStatusNote: null, milestones: [], linkedPrs: [], worktree: null, workFolder: null, reqDoc: null, tier: "medium", progressPct: 0, progressSource: "ac", bucket: "todo", completed: false },
      { number: 156, title: zh ? "GitHub Actions 自动刷新 docs/progress.html" : "GitHub Actions auto-publish for static docs/progress.html", state: "OPEN", url: "", boardStatus: "Todo", sprint: sprintName, assignees: ["jackqin"], labels: [{ name: "infra", color: "d97706" }], createdAt: `${fmtD(-1)}T09:00:00Z`, updatedAt: `${fmtD(0)}T06:00:00Z`, closedAt: null, subIssues: { total: 0, completed: 0, pct: null }, acceptanceCriteria: { total: 0, completed: 0, pct: null, items: [] }, latestStatusNote: null, milestones: [], linkedPrs: [], worktree: null, workFolder: null, reqDoc: null, tier: "small", progressPct: 0, progressSource: "todo", bucket: "todo", completed: false },
      { number: 138, title: zh ? "SHA 绑定 Evidence 账本与 patch-id 延续" : "SHA-bound evidence ledger with clean-rebase patch-id carry", state: "CLOSED", url: "", boardStatus: "Done", sprint: sprintName, assignees: ["lin"], labels: [{ name: "backend", color: "0284c7" }, { name: "security", color: "e11d48" }], createdAt: `${fmtD(-11)}T09:00:00Z`, updatedAt: `${fmtD(-2)}T14:00:00Z`, closedAt: `${fmtD(-2)}T14:00:00Z`, subIssues: { total: 3, completed: 3, pct: 100 }, acceptanceCriteria: { total: 3, completed: 3, pct: 100, items: [{ checked: true, text: "Exact SHA matching" }, { checked: true, text: "Clean rebase patch-id carry" }, { checked: true, text: "merge-watch gate enforcement" }] }, latestStatusNote: null, milestones: [], linkedPrs: [{ number: 201, title: "feat: SHA-bound evidence ledger", state: "MERGED", url: "", headRefName: "138-evidence", isDraft: false, checks: { state: "pass", pass: 6, fail: 0, pending: 0, total: 6 } }], worktree: null, workFolder: null, reqDoc: { id: "REQ-138", path: "docs/requirements/core/evidence.md", title: "REQ-138 Evidence Ledger" }, tier: "large", progressPct: 100, progressSource: "closed", bucket: "completed", completed: true },
      { number: 131, title: zh ? "Worktree 安全清扫与 Desktop App 隔离保护" : "Guarded worktree sweep with Claude Desktop isolation", state: "CLOSED", url: "", boardStatus: "Done", sprint: sprintName, assignees: ["jackqin"], labels: [{ name: "infra", color: "d97706" }], createdAt: `${fmtD(-13)}T09:00:00Z`, updatedAt: `${fmtD(-4)}T12:00:00Z`, closedAt: `${fmtD(-4)}T12:00:00Z`, subIssues: { total: 2, completed: 2, pct: 100 }, acceptanceCriteria: { total: 2, completed: 2, pct: 100, items: [{ checked: true, text: "Classify REMOVABLE vs KEEP" }, { checked: true, text: "Never touch .claude/worktrees/*" }] }, latestStatusNote: null, milestones: [], linkedPrs: [{ number: 194, title: "feat: guarded worktree sweep", state: "MERGED", url: "", headRefName: "131-sweep", isDraft: false, checks: { state: "pass", pass: 5, fail: 0, pending: 0, total: 5 } }], worktree: null, workFolder: null, reqDoc: null, tier: "medium", progressPct: 100, progressSource: "closed", bucket: "completed", completed: true },
      { number: 124, title: zh ? "多模型交叉评审路由器（Codex / Claude / AGY）" : "Multi-model peer review router (Codex / Claude / AGY)", state: "CLOSED", url: "", boardStatus: "Done", sprint: sprintName, assignees: ["maya"], labels: [{ name: "ai", color: "7c3aed" }], createdAt: `${fmtD(-16)}T09:00:00Z`, updatedAt: `${fmtD(-6)}T18:00:00Z`, closedAt: `${fmtD(-6)}T18:00:00Z`, subIssues: { total: 3, completed: 3, pct: 100 }, acceptanceCriteria: { total: 2, completed: 2, pct: 100, items: [{ checked: true, text: "Parallel reviewer dispatch" }, { checked: true, text: "Live CLI --probe health check" }] }, latestStatusNote: null, milestones: [], linkedPrs: [{ number: 189, title: "feat: multi-model peer reviewers", state: "MERGED", url: "", headRefName: "124-reviewers", isDraft: false, checks: { state: "pass", pass: 5, fail: 0, pending: 0, total: 5 } }], worktree: null, workFolder: null, reqDoc: null, tier: "medium", progressPct: 100, progressSource: "closed", bucket: "completed", completed: true },
    ];

    const heatDays = [];
    for (let i = 0; i < 84; i++) {
      const seed = (i * 17 + 7) % 11;
      const tot = i > 79 ? 0 : (seed > 7 ? 5 : seed > 4 ? 3 : seed > 2 ? 1 : 0);
      heatDays.push({
        date: fmtD(i - 79),
        weekday: i % 7,
        weekIdx: Math.floor(i / 7),
        commits: tot,
        events: tot ? Math.ceil(tot / 2) : 0,
        total: tot,
        level: tot === 0 ? 0 : tot === 1 ? 1 : tot <= 3 ? 2 : tot <= 4 ? 3 : 4,
        isFuture: i > 79,
      });
    }

    return {
      ...base,
      project: {
        ...(base.project || {}),
        title: `${(base.project && base.project.title) || "qstack"} · ${zh ? "示例预览" : "Sample"}`,
        currentSprint: sprintName,
        sections: ["overview", "timeline", "board", "specs", "workspace", "metrics"],
      },
      warnings: [],
      summary: {
        overallProgressPct: 58,
        overallBasis: zh ? "7/12 项已完成" : "7/12 items completed",
        tasks: { total: 8, completed: 3, incomplete: 5, inProgress: 3, todo: 2, completionPct: 38, byStatus: { "In Progress": 3, Todo: 2, Done: 3 } },
        currentSprint: { name: sprintName, total: 12, completed: 7, incomplete: 5, inProgress: 3, todo: 2, completionPct: 58 },
        acceptanceCriteria: { total: 15, completed: 11, completionPct: 73 },
        specs: { total: 3, completed: 1, inProgress: 2, planned: 0, completionPct: 33, designCount: 2, adrCount: 3, acTotal: 11, acCompleted: 8, acPct: 73 },
        roadmap: { configured: true, file: "docs/ROADMAP.md", phaseCount: 3, total: 8, completed: 5, completionPct: 63 },
        prs: { open: 2, draft: 1, merged: 6, ciPass: 1, ciFail: 0, ciPending: 1 },
        workspace: { ...(base.summary && base.summary.workspace ? base.summary.workspace : {}), worktreesTotal: 2, worktreesRemovable: 1, worktreesKeep: 1, worktreesDesktop: 0, autopilotRunning: 1, autopilotTotal: 2, evidenceTotal: 12, evidenceHeadOk: true },
      },
      filters: {
        statuses: ["In Progress", "Todo", "Done"],
        sprints: [sprintName],
        assignees: ["jackqin", "lin", "maya"],
        labels: ["ai", "backend", "design", "frontend", "infra", "security"],
      },
      tasks,
      specs: {
        configured: true,
        requirementDir: "docs/requirements",
        designDir: "docs/designs",
        adrDir: "docs/adr",
        maxRequirementLines: 400,
        maxDesignLines: 800,
        requirements: [
          { id: "REQ-142", title: "REQ-142 Visual PM Studio", path: "docs/requirements/dashboard/studio.md", area: "dashboard", issue: 142, status: "in_progress", lines: 218, maxLines: 400, overMaxLines: false, design: { path: "docs/designs/studio.md", exists: true, lines: 310 }, acceptanceCriteria: { total: 4, completed: 3, pct: 75, items: tasks[0].acceptanceCriteria.items }, linkedIssue: { number: 142, state: "OPEN", boardStatus: "In Progress", url: "" } },
          { id: "REQ-149", title: "REQ-149 Cross-Model Trail Audit", path: "docs/requirements/autopilot/trail-audit.md", area: "autopilot", issue: 149, status: "in_progress", lines: 184, maxLines: 400, overMaxLines: false, design: { path: "docs/designs/trail-audit.md", exists: true, lines: 240 }, acceptanceCriteria: { total: 3, completed: 2, pct: 67, items: [{ checked: true, text: "TSV schema verifier" }, { checked: true, text: "Commit SHA reachability" }, { checked: false, text: "Cross-vendor report UI" }] }, linkedIssue: { number: 149, state: "OPEN", boardStatus: "In Progress", url: "" } },
          { id: "REQ-138", title: "REQ-138 Evidence Ledger", path: "docs/requirements/core/evidence.md", area: "core", issue: 138, status: "completed", lines: 162, maxLines: 400, overMaxLines: false, design: null, acceptanceCriteria: { total: 3, completed: 3, pct: 100, items: tasks[5].acceptanceCriteria.items }, linkedIssue: { number: 138, state: "CLOSED", boardStatus: "Done", url: "" } },
        ],
        designs: [{ title: "Visual Studio Architecture", path: "docs/designs/studio.md", lines: 310, maxLines: 800, overMaxLines: false, linkedFromReq: true }],
        adrs: [
          { title: "ADR-001 Zero-Dependency Stdlib Runtime", path: "docs/adr/001-stdlib.md", status: "Accepted" },
          { title: "ADR-002 SHA-Bound Evidence & Patch-ID Carry", path: "docs/adr/002-evidence.md", status: "Accepted" },
          { title: "ADR-003 Loopback CSRF & Nonce CSP", path: "docs/adr/003-dashboard-sec.md", status: "Accepted" },
        ],
      },
      roadmap: {
        configured: true,
        file: "docs/ROADMAP.md",
        total: 8,
        completed: 5,
        pct: 63,
        phases: [
          { name: zh ? "Phase 1 · 基础设施与核心门禁" : "Phase 1 · Core CLI & Guardrails", total: 3, completed: 3, pct: 100, items: [{ title: zh ? "四层配置合并与 doctor 校验" : "4-layer config merge & doctor validation", done: true }, { title: zh ? "SHA 绑定 Evidence 与 patch-id 延续" : "SHA-bound evidence ledger & patch-id carry", done: true }, { title: zh ? "Worktree 安全清扫" : "Guarded worktree sweep", done: true }] },
          { name: zh ? "Phase 2 · 可视化项目管理中心" : "Phase 2 · Project Management Studio", total: 3, completed: 2, pct: 67, items: [{ title: zh ? "冲刺燃尽/燃起与活跃热力图" : "Cycle burndown/burnup & 12-week heatmap", done: true }, { title: zh ? "交互甘特排期与交付漏斗" : "Interactive Gantt timeline & delivery funnel", done: true }, { title: zh ? "单文件静态页导出与 CI 集成" : "Static HTML export CI integration", done: false, tag: "P1" }] },
          { name: zh ? "Phase 3 · 跨项目 Portfolio 视图" : "Phase 3 · Multi-Repo Portfolio", total: 2, completed: 0, pct: 0, items: [{ title: zh ? "多仓库进度聚合索引" : "Cross-repo progress aggregator", done: false }, { title: zh ? "周期健康度自动周报" : "Automated weekly health digest", done: false }] },
        ],
      },
      wayfinder: {
        maps: [{ number: 120, title: "Q4 Architecture Evolution Map", state: "OPEN", url: "", destination: zh ? "打通从需求探索、自主执行到可视化交付的端到端研发闭环。" : "Unify discovery, autonomous execution, and visual delivery tracking into one zero-dependency loop.", decisionsCount: 5, fogCount: 2, outOfScopeCount: 1, subIssues: { total: 7, completed: 5, pct: 71 } }],
        tickets: [],
      },
      charts: {
        sprintWindow: { name: sprintName, startDate: fmtD(-9), endDate: fmtD(4), today: fmtD(0), daysTotal: 14, daysElapsed: 10, timePct: 71, isSprint: true },
        burndown: { scopeName: sprintName, totalScope: 12, completedNow: 7, remainingNow: 5, series },
        gantt: {
          minDate: fmtD(-16),
          maxDate: fmtD(6),
          today: fmtD(0),
          todayPct: 72.7,
          ticks: [0, 20, 40, 60, 80, 100].map((p) => ({ date: fmtD(Math.round(-16 + (22 * p) / 100)), label: fmtD(Math.round(-16 + (22 * p) / 100)).slice(5).replace("-", "/"), pct: p })),
          items: [
            { kind: "task", id: "#142", issueNumber: 142, title: tasks[0].title, group: sprintName, status: "In Progress", bucket: "in_progress", startDate: fmtD(-7), endDate: fmtD(4), startPct: 40.9, widthPct: 50, progressPct: 75, assignees: ["jackqin"] },
            { kind: "task", id: "#145", issueNumber: 145, title: tasks[1].title, group: sprintName, status: "In Progress", bucket: "in_progress", startDate: fmtD(-5), endDate: fmtD(4), startPct: 50.0, widthPct: 41, progressPct: 50, assignees: ["lin"] },
            { kind: "task", id: "#149", issueNumber: 149, title: tasks[2].title, group: sprintName, status: "In Progress", bucket: "in_progress", startDate: fmtD(-4), endDate: fmtD(5), startPct: 54.5, widthPct: 40, progressPct: 67, assignees: ["maya"] },
            { kind: "task", id: "#153", issueNumber: 153, title: tasks[3].title, group: sprintName, status: "Todo", bucket: "todo", startDate: fmtD(-2), endDate: fmtD(6), startPct: 63.6, widthPct: 36, progressPct: 10, assignees: ["maya"] },
            { kind: "roadmap", id: "M2", issueNumber: null, title: zh ? "Phase 2 · 可视化项目管理中心" : "Phase 2 · Project Management Studio", group: "Roadmap", status: "In Progress", bucket: "in_progress", startDate: fmtD(-8), endDate: fmtD(4), startPct: 36.4, widthPct: 54.5, progressPct: 67, assignees: [] },
            { kind: "task", id: "#138", issueNumber: 138, title: tasks[5].title, group: sprintName, status: "Done", bucket: "completed", startDate: fmtD(-11), endDate: fmtD(-2), startPct: 22.7, widthPct: 40.9, progressPct: 100, assignees: ["lin"] },
            { kind: "task", id: "#131", issueNumber: 131, title: tasks[6].title, group: sprintName, status: "Done", bucket: "completed", startDate: fmtD(-13), endDate: fmtD(-4), startPct: 13.6, widthPct: 40.9, progressPct: 100, assignees: ["jackqin"] },
            { kind: "task", id: "#124", issueNumber: 124, title: tasks[7].title, group: sprintName, status: "Done", bucket: "completed", startDate: fmtD(-16), endDate: fmtD(-6), startPct: 0, widthPct: 45.5, progressPct: 100, assignees: ["maya"] },
          ],
        },
        statusDonut: [
          { name: "Done", count: 3, pct: 38, tone: "ok" },
          { name: "In Progress", count: 3, pct: 38, tone: "warn" },
          { name: "Todo", count: 2, pct: 25, tone: "info" },
        ],
        funnel: [
          { stage: "Planned Scope", count: 12, pct: 100, tone: "violet", hint: zh ? "任务 8 · Specs 3 · Roadmap 8" : "8 tasks · 3 specs · 8 roadmap" },
          { stage: "In Execution", count: 9, pct: 75, tone: "info", hint: zh ? "进行中 3 · 已完成 6" : "3 in progress · 6 completed" },
          { stage: "PRs & Review", count: 8, pct: 67, tone: "warn", hint: zh ? "开放 PR 2 · 已合并 6" : "2 open · 6 merged" },
          { stage: "Delivered", count: 7, pct: 58, tone: "ok", hint: zh ? "周期完成率 58%" : "58% cycle completion" },
        ],
        velocity: [
          { week: "W41", startDate: fmtD(-49), created: 4, completed: 3, prsMerged: 3, commits: 14 },
          { week: "W42", startDate: fmtD(-42), created: 5, completed: 4, prsMerged: 4, commits: 19 },
          { week: "W43", startDate: fmtD(-35), created: 3, completed: 4, prsMerged: 3, commits: 16 },
          { week: "W44", startDate: fmtD(-28), created: 6, completed: 5, prsMerged: 5, commits: 24 },
          { week: "W45", startDate: fmtD(-21), created: 4, completed: 4, prsMerged: 4, commits: 21 },
          { week: "W46", startDate: fmtD(-14), created: 5, completed: 6, prsMerged: 5, commits: 27 },
          { week: "W47", startDate: fmtD(-7), created: 6, completed: 5, prsMerged: 6, commits: 31 },
          { week: "W48", startDate: fmtD(0), created: 3, completed: 4, prsMerged: 4, commits: 22 },
        ],
        workload: [
          { assignee: "jackqin", total: 3, completed: 1, inProgress: 1, todo: 1, completionPct: 33 },
          { assignee: "maya", total: 3, completed: 1, inProgress: 1, todo: 1, completionPct: 33 },
          { assignee: "lin", total: 2, completed: 1, inProgress: 1, todo: 0, completionPct: 50 },
        ],
        byLabel: [
          { name: "backend", total: 2, completed: 1, incomplete: 1, completionPct: 50 },
          { name: "ai", total: 2, completed: 1, incomplete: 1, completionPct: 50 },
          { name: "infra", total: 2, completed: 1, incomplete: 1, completionPct: 50 },
          { name: "design", total: 2, completed: 0, incomplete: 2, completionPct: 0 },
          { name: "frontend", total: 1, completed: 0, incomplete: 1, completionPct: 0 },
          { name: "security", total: 1, completed: 1, incomplete: 0, completionPct: 100 },
        ],
        byArea: [
          { name: "core", total: 1, completed: 1, inProgress: 0, planned: 0, completionPct: 100 },
          { name: "dashboard", total: 1, completed: 0, inProgress: 1, planned: 0, completionPct: 0 },
          { name: "autopilot", total: 1, completed: 0, inProgress: 1, planned: 0, completionPct: 0 },
        ],
        heatmap: { weeks: 12, totalActivity: 174, totalCommits: 128, totalEvents: 46, maxDaily: 6, days: heatDays },
      },
    };
  }

  function toggleSampleMode(forceVal) {
    state.sampleMode = forceVal !== undefined ? Boolean(forceVal) : !state.sampleMode;
    snapshot = state.sampleMode ? buildSampleSnapshot(liveSnapshot, state.lang) : liveSnapshot;
    renderAll();
    showToast(state.sampleMode ? tr("toastSampleOn") : tr("toastSampleOff"), "ok");
  }

  function setLanguage(nextLang, silent) {
    state.lang = nextLang === "zh" ? "zh" : "en";
    document.documentElement.lang = state.lang === "zh" ? "zh-CN" : "en";
    try { localStorage.setItem(LANG_KEY, state.lang); } catch (_e) {}
    if (state.sampleMode) snapshot = buildSampleSnapshot(liveSnapshot, state.lang);
    renderAll();
    if (!silent) showToast(state.lang === "zh" ? tr("toastLangZh") : tr("toastLangEn"), "ok");
  }

  /* ---- Dark Mode Toggle (per dark-mode-toggle) ---- */
  function initThemeToggle() {
    const meta = document.querySelector('meta[name="color-scheme"]');
    const btn = document.getElementById("theme-toggle-btn");
    if (!meta || !btn) return;

    const getSystem = () => (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    const getStored = () => {
      try {
        const val = localStorage.getItem(THEME_KEY);
        return val === "light" || val === "dark" ? val : null;
      } catch (_e) { return null; }
    };
    const apply = (stored) => { meta.content = stored || "light dark"; };

    btn.addEventListener("click", () => {
      const cur = getStored() || getSystem();
      const target = cur === "dark" ? "light" : "dark";
      const sys = getSystem();
      if (target === sys) {
        try { localStorage.removeItem(THEME_KEY); } catch (_e) {}
        apply(null);
        showToast(tr("toastThemeSys"), "ok");
      } else {
        try { localStorage.setItem(THEME_KEY, target); } catch (_e) {}
        apply(target);
        showToast(target === "dark" ? tr("toastThemeDark") : tr("toastThemeLight"), "ok");
      }
    });

    window.addEventListener("storage", (e) => {
      if (e.key === THEME_KEY) apply(e.newValue === "light" || e.newValue === "dark" ? e.newValue : null);
      if (e.key === LANG_KEY) setLanguage(e.newValue === "zh" ? "zh" : "en", true);
    });
  }

  /* ---- Dialog Fallbacks ---- */
  function initDialogFallbacks() {
    if (!("closedBy" in HTMLDialogElement.prototype)) {
      const outside = (e, dialog) => {
        const r = dialog.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
        let pressedOutside = false;
        dialog.addEventListener("pointerdown", (e) => { pressedOutside = outside(e, dialog); });
        dialog.addEventListener("pointerup", (e) => {
          if (pressedOutside && outside(e, dialog)) dialog.close();
          pressedOutside = false;
        });
      }
    }

    const sweepDialog = document.getElementById("sweep-dialog");
    if (sweepDialog) {
      sweepDialog.addEventListener("close", () => {
        const chosen = sweepDialog.returnValue;
        sweepDialog.returnValue = "";
        if (chosen === "confirm") executeWorktreeSweep();
      });
    }
  }

  /* ---- Tabs ---- */
  function tabHeadingKey(tabId) {
    const map = {
      overview: "headOverview",
      timeline: "headTimeline",
      board: "headBoard",
      specs: "headSpecs",
      workspace: "headWorkspace",
      metrics: "headMetrics",
    };
    return map[tabId] || "headOverview";
  }

  function selectTab(tabId, focusTab) {
    hideChartTooltip();
    state.activeTab = tabId;
    const heading = document.getElementById("view-heading");
    if (heading) heading.textContent = tr(tabHeadingKey(tabId));

    const tabs = Array.from(document.querySelectorAll('#main-tablist [role="tab"]'));
    for (const tab of tabs) {
      const isSelected = tab.dataset.tab === tabId;
      tab.setAttribute("aria-selected", isSelected ? "true" : "false");
      tab.toggleAttribute("focusgroupstart", isSelected);
      if (!Object.hasOwn(HTMLElement.prototype, "focusGroup")) {
        tab.tabIndex = isSelected ? 0 : -1;
      }
      if (isSelected) {
        tab.scrollIntoView({ block: "nearest", inline: "nearest" });
        if (focusTab) tab.focus();
      }
    }
    const panels = Array.from(document.querySelectorAll('#panels-host [role="tabpanel"]'));
    for (const panel of panels) {
      if (panel.dataset.panel === tabId) panel.removeAttribute("hidden");
      else panel.hidden = "until-found";
    }
  }

  function initTabs() {
    const tablist = document.getElementById("main-tablist");
    if (!tablist) return;
    const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
    for (const tab of tabs) {
      tab.addEventListener("click", () => selectTab(tab.dataset.tab, false));
    }

    if (!Object.hasOwn(HTMLElement.prototype, "focusGroup")) {
      tablist.addEventListener("keydown", (e) => {
        const visibleTabs = tabs.filter((t) => !t.hidden);
        const idx = visibleTabs.indexOf(document.activeElement);
        if (idx < 0) return;
        let next = -1;
        if (e.key === "ArrowDown" || e.key === "ArrowRight") next = (idx + 1) % visibleTabs.length;
        else if (e.key === "ArrowUp" || e.key === "ArrowLeft") next = (idx - 1 + visibleTabs.length) % visibleTabs.length;
        else if (e.key === "Home") next = 0;
        else if (e.key === "End") next = visibleTabs.length - 1;
        if (next >= 0) {
          e.preventDefault();
          selectTab(visibleTabs[next].dataset.tab, true);
        }
      });
    }

    for (const panel of document.querySelectorAll('#panels-host [role="tabpanel"]')) {
      panel.addEventListener("beforematch", () => {
        if (panel.dataset.panel) selectTab(panel.dataset.panel, false);
      });
    }
  }

  /* ---- Live Server Safe Actions ---- */
  async function apiPost(path, body) {
    if (runtime.mode !== "live" || !runtime.token) throw new Error("Live server actions are disabled in static snapshot mode");
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Qstack-Token": runtime.token },
      body: JSON.stringify(body || {}),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  async function refreshLive(withFetch) {
    if (state.busy) return;
    state.busy = true;
    updateActionButtons();
    try {
      const data = await apiPost("/api/refresh", { fetch: Boolean(withFetch) });
      if (data.snapshot) {
        liveSnapshot = data.snapshot;
        state.sampleMode = false;
        snapshot = liveSnapshot;
        renderAll();
        showToast(tr("toastRefreshed"), "ok");
      }
    } catch (err) {
      showToast(tr("toastRefreshFail", { e: err.message }), "danger");
    } finally {
      state.busy = false;
      updateActionButtons();
    }
  }

  async function exportStaticHtml() {
    if (runtime.mode !== "live") {
      const blob = new Blob([JSON.stringify(liveSnapshot, null, 2)], { type: "application/json;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = el("a", { href: url, download: `qstack-snapshot-${(liveSnapshot.project && liveSnapshot.project.title) || "project"}.json` });
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast(tr("toastDownloaded"), "ok");
      return;
    }
    if (state.busy) return;
    state.busy = true;
    updateActionButtons();
    try {
      const data = await apiPost("/api/export", {});
      showToast(tr("toastExported", { p: data.relativePath || data.path }), "ok");
    } catch (err) {
      showToast(tr("toastExportFail", { e: err.message }), "danger");
    } finally {
      state.busy = false;
      updateActionButtons();
    }
  }

  function openSweepDialog() {
    const dialog = document.getElementById("sweep-dialog");
    const listHost = document.getElementById("sweep-dialog-list");
    if (!dialog || !listHost) return;
    const removables = ((liveSnapshot.workspace && liveSnapshot.workspace.worktrees) || []).filter((w) => w.status === "REMOVABLE");
    clearNode(listHost);
    if (!removables.length) {
      showToast(tr("toastSweepNone"), "warn");
      return;
    }
    for (const wt of removables) {
      listHost.appendChild(
        el("li", { className: "check-item" }, el("span", { className: "pill pill-ok" }, "REMOVABLE"), el("div", null, el("div", { className: "mono" }, wt.path), el("div", { className: "card-sub" }, `${tr("branch")}: ${wt.label}`)))
      );
    }
    dialog.showModal();
  }

  async function executeWorktreeSweep() {
    if (state.busy) return;
    state.busy = true;
    updateActionButtons();
    try {
      const data = await apiPost("/api/worktree/sweep", {});
      if (data.snapshot) {
        liveSnapshot = data.snapshot;
        if (!state.sampleMode) snapshot = liveSnapshot;
        renderAll();
      }
      const rem = ((data.applied && data.applied.removed) || []).length;
      const fail = ((data.applied && data.applied.failed) || []).length;
      showToast(fail > 0 ? tr("toastSweepPartial", { r: rem, f: fail }) : tr("toastSweepOk", { r: rem }), fail > 0 ? "warn" : "ok");
    } catch (err) {
      showToast(tr("toastSweepFail", { e: err.message }), "danger");
    } finally {
      state.busy = false;
      updateActionButtons();
    }
  }

  /* ---- Right-Side Inspector Drawer ---- */
  function openInspector(titleText, subtitleNode, bodyNodes, footerNodes) {
    hideChartTooltip();
    const dialog = document.getElementById("detail-dialog");
    const titleEl = document.getElementById("detail-title");
    const subEl = document.getElementById("detail-subtitle");
    const bodyEl = document.getElementById("detail-body");
    const footEl = document.getElementById("detail-foot");
    if (!dialog) return;
    titleEl.textContent = titleText;
    clearNode(subEl);
    if (subtitleNode) subEl.appendChild(subtitleNode);
    clearNode(bodyEl);
    for (const n of bodyNodes || []) if (n) bodyEl.appendChild(n);
    clearNode(footEl);
    for (const n of footerNodes || []) if (n) footEl.appendChild(n);
    footEl.appendChild(el("form", { method: "dialog" }, el("button", { type: "submit", className: "btn" }, tr("close"))));
    dialog.showModal();
  }

  function openWarningsInspector() {
    const warns = snapshot.warnings || [];
    openInspector(
      tr("noticesTitle", { n: warns.length }),
      el("div", { className: "card-sub", style: { marginBlockStart: "0.25rem" } }, tr("noticesSub")),
      [
        warns.length
          ? el("ul", { className: "checklist" }, warns.map((w) => el("li", { className: "check-item" }, el("span", { className: "pill pill-warn" }, "WARN"), el("span", null, w))))
          : el("div", { className: "empty-state" }, tr("noticesHealthy")),
      ],
      []
    );
  }

  function openTaskDetail(task) {
    const props = el(
      "div",
      { className: "prop-grid" },
      el("span", { className: "prop-key" }, tr("propStatus")),
      el("div", null, pillForStatus(task.boardStatus, task.completed)),
      el("span", { className: "prop-key" }, tr("propCycle")),
      el("div", null, task.sprint ? el("span", { className: "pill pill-accent" }, task.sprint) : el("span", { className: "card-sub" }, tr("unassigned"))),
      el("span", { className: "prop-key" }, tr("propAssignee")),
      el("div", { className: "task-card-meta" }, (task.assignees || []).length ? task.assignees.map((a) => el("span", { className: "pill" }, `@${a}`)) : el("span", { className: "card-sub" }, tr("unassigned"))),
      el("span", { className: "prop-key" }, tr("propProgress")),
      el("div", { className: "mono num" }, `${task.progressPct}% · ${progressSourceLabel(task.progressSource)}`),
      el("span", { className: "prop-key" }, tr("propTier")),
      el("div", null, el("span", { className: "pill" }, task.tier))
    );

    const sections = [
      props,
      barRow(tr("completion"), `${task.progressPct}%`, task.progressPct, task.completed ? "bar-fill-ok" : "bar-fill", true),
    ];

    if (task.linkedPrs && task.linkedPrs.length) {
      sections.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, tr("linkedPrs")),
          el(
            "div",
            { className: "stack" },
            task.linkedPrs.map((pr) =>
              el(
                "div",
                { className: "check-item row-between" },
                el("div", null, safeLink(`PR #${pr.number} ${pr.title}`, pr.url), el("div", { className: "card-sub mono" }, pr.headRefName)),
                el("div", { className: "task-card-meta" }, el("span", { className: pr.state === "MERGED" ? "pill pill-ok" : "pill pill-info" }, pr.isDraft ? "DRAFT" : pr.state), pillForPrChecks(pr.checks))
              )
            )
          )
        )
      );
    }

    if (task.acceptanceCriteria && task.acceptanceCriteria.total > 0) {
      sections.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, tr("acSection", { c: task.acceptanceCriteria.completed, t: task.acceptanceCriteria.total })),
          el(
            "ul",
            { className: "checklist" },
            task.acceptanceCriteria.items.map((it) =>
              el("li", { className: "check-item" }, el("span", { className: `check-box ${it.checked ? "done" : ""}`, "aria-hidden": "true" }, it.checked ? "✓" : ""), el("span", { className: `check-text ${it.checked ? "done" : ""}` }, it.text))
            )
          )
        )
      );
    }

    if (task.latestStatusNote) {
      sections.push(
        el("div", null, el("h2", { className: "detail-section-title" }, tr("latestNote", { a: task.latestStatusNote.author, t: formatTime(task.latestStatusNote.updatedAt) })), renderFormattedNote(task.latestStatusNote.body))
      );
    }

    if (task.milestones && task.milestones.length) {
      sections.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, tr("milestonesSec", { n: task.milestones.length })),
          el("div", { className: "stack" }, task.milestones.map((m) => el("div", { className: "stack", style: { gap: "0.2rem" } }, el("div", { className: "card-sub" }, `@${m.author} · ${formatTime(m.updatedAt)}`), renderFormattedNote(m.body))))
        )
      );
    }

    if (task.worktree || task.workFolder || task.reqDoc) {
      const localItems = [];
      if (task.worktree) localItems.push(el("div", { className: "check-item" }, pillForWorktreeStatus(task.worktree.status), el("span", { className: "mono" }, task.worktree.branch)));
      if (task.reqDoc) localItems.push(el("div", { className: "check-item" }, el("span", { className: "pill pill-violet" }, task.reqDoc.id), el("span", { className: "mono" }, task.reqDoc.path)));
      if (task.workFolder) localItems.push(el("div", { className: "check-item" }, el("span", { className: "pill" }, task.workFolder.archived ? tr("archived") : tr("workDir")), el("span", { className: "mono" }, `${task.workFolder.path} (${task.workFolder.fileCount} files)`)));
      sections.push(el("div", null, el("h2", { className: "detail-section-title" }, tr("localCtx")), el("div", { className: "stack" }, localItems)));
    }

    const startCmd = `qstack task start ${task.number}`;
    const statusCmd = `qstack task status --issue ${task.number}`;
    sections.push(
      el(
        "div",
        null,
        el("h2", { className: "detail-section-title" }, tr("quickCli")),
        el(
          "div",
          { className: "stack" },
          el("div", { className: "cmd-row" }, el("code", null, startCmd), el("button", { type: "button", className: "btn btn-sm", onClick: () => copyCommand(startCmd, "CLI") }, tr("copy"))),
          el("div", { className: "cmd-row" }, el("code", null, statusCmd), el("button", { type: "button", className: "btn btn-sm", onClick: () => copyCommand(statusCmd, "CLI") }, tr("copy")))
        )
      )
    );

    const footer = [];
    if (safeHref(task.url)) {
      footer.push(el("a", { href: safeHref(task.url), target: "_blank", rel: "noopener noreferrer", className: "btn btn-primary" }, tr("openGithub")));
    }
    openInspector(`#${task.number} ${task.title}`, el("div", { className: "card-sub mono", style: { marginBlockStart: "0.2rem" } }, `${tr("updated")} ${formatTime(task.updatedAt)}`), sections, footer);
  }

  function openSpecDetail(req) {
    const props = el(
      "div",
      { className: "prop-grid" },
      el("span", { className: "prop-key" }, tr("propId")),
      el("div", null, el("span", { className: "pill pill-violet" }, req.id)),
      el("span", { className: "prop-key" }, tr("propStatus")),
      el("div", null, req.status === "completed" ? el("span", { className: "pill pill-ok" }, tr("completed")) : req.status === "in_progress" ? el("span", { className: "pill pill-warn" }, tr("inProgress")) : el("span", { className: "pill" }, tr("planned"))),
      el("span", { className: "prop-key" }, tr("propLength")),
      el("div", { className: "mono num" }, tr("linesUnit", { n: req.lines, m: req.maxLines })),
      el("span", { className: "prop-key" }, tr("propFile")),
      el("div", { className: "mono" }, req.path)
    );
    const body = [props];
    if (req.design) {
      body.push(el("div", null, el("h2", { className: "detail-section-title" }, tr("linkedDesign")), el("div", { className: "check-item" }, el("span", { className: req.design.exists ? "pill pill-ok" : "pill pill-danger" }, req.design.exists ? tr("linked") : tr("missing")), el("span", { className: "mono" }, req.design.path))));
    }
    if (req.acceptanceCriteria && req.acceptanceCriteria.total > 0) {
      body.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, tr("specAcSec", { c: req.acceptanceCriteria.completed, t: req.acceptanceCriteria.total })),
          el("ul", { className: "checklist" }, req.acceptanceCriteria.items.map((it) => el("li", { className: "check-item" }, el("span", { className: `check-box ${it.checked ? "done" : ""}`, "aria-hidden": "true" }, it.checked ? "✓" : ""), el("span", { className: `check-text ${it.checked ? "done" : ""}` }, it.text))))
        )
      );
    }
    const foot = [];
    if (req.linkedIssue && safeHref(req.linkedIssue.url)) {
      foot.push(el("a", { href: safeHref(req.linkedIssue.url), target: "_blank", rel: "noopener noreferrer", className: "btn btn-primary" }, tr("openIssue", { n: req.linkedIssue.number })));
    }
    openInspector(req.title, null, body, foot);
  }

  /* =====================================================================
     PROJECT MANAGEMENT CHARTS
     ===================================================================== */

  function buildSparkline(values, colorVar) {
    if (!values || values.length < 2) return null;
    const w = 68;
    const h = 24;
    const maxV = Math.max(1, ...values);
    const step = w / Math.max(1, values.length - 1);
    const pts = values.map((v, i) => ({ x: i * step, y: h - 3 - ((v / maxV) * (h - 6)) }));
    const lineD = smoothPath(pts);
    const areaD = `${lineD} L${w},${h} L0,${h} Z`;
    const gid = nextId("spk");
    return svgEl(
      "svg",
      { width: String(w), height: String(h), viewBox: `0 0 ${w} ${h}`, "aria-hidden": "true" },
      svgEl("defs", null, svgEl("linearGradient", { id: gid, x1: "0", y1: "0", x2: "0", y2: "1" }, svgEl("stop", { offset: "0%", "stop-color": colorVar, "stop-opacity": "0.24" }), svgEl("stop", { offset: "100%", "stop-color": colorVar, "stop-opacity": "0" }))),
      svgEl("path", { d: areaD, fill: `url(#${gid})` }),
      svgEl("path", { d: lineD, fill: "none", stroke: colorVar, "stroke-width": "1.75", "stroke-linecap": "round" })
    );
  }

  function buildMultiRingGauge(rings, centerPct, centerLabel) {
    const size = 146;
    const cx = size / 2;
    const cy = size / 2;
    const radii = [61, 48, 35];
    const strokeW = 8.5;
    const nodes = [];

    rings.forEach((ring, idx) => {
      const r = radii[idx] || 35;
      const circ = 2 * Math.PI * r;
      const val = ring.pct === null || ring.pct === undefined ? 0 : Math.max(0, Math.min(100, ring.pct));
      const offset = circ * (1 - val / 100);
      nodes.push(svgEl("circle", { cx: String(cx), cy: String(cy), r: String(r), fill: "none", stroke: "var(--surface-subtle)", "stroke-width": String(strokeW) }));
      const arc = svgEl("circle", {
        class: "chart-hover-target",
        cx: String(cx), cy: String(cy), r: String(r),
        fill: "none",
        stroke: toneColor(ring.tone),
        "stroke-width": String(strokeW),
        "stroke-linecap": "round",
        "stroke-dasharray": String(circ),
        "stroke-dashoffset": String(offset),
        transform: `rotate(-90 ${cx} ${cy})`,
      });
      attachTooltip(arc, ring.label, `${ring.detail} (${formatPct(ring.pct)})`);
      nodes.push(arc);
    });

    const svg = svgEl("svg", { class: "ring-svg", viewBox: `0 0 ${size} ${size}`, width: String(size), height: String(size), role: "img", "aria-label": `${tr("kpiOverall")} ${formatPct(centerPct)}` }, ...nodes);
    return el(
      "div",
      { className: "ring-top-row" },
      el("div", { className: "ring-box" }, svg, el("div", { className: "ring-center" }, el("span", { className: "ring-pct" }, formatPct(centerPct)), el("span", { className: "ring-label" }, centerLabel || tr("ringComplete")))),
      el(
        "div",
        { className: "hairline-list" },
        rings.map((ring) =>
          el(
            "div",
            { className: "hairline-row" },
            el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: toneColor(ring.tone) } }), ring.label),
            el("span", { className: "mono num" }, `${ring.detail} · ${formatPct(ring.pct)}`)
          )
        )
      )
    );
  }

  function buildBurndownChart(burndown, mode) {
    const series = (burndown && burndown.series) || [];
    if (!series.length || !burndown.totalScope) {
      return el(
        "div",
        { className: "empty-state" },
        el("div", null, tr("bdEmpty")),
        !state.sampleMode
          ? el("button", { type: "button", className: "btn btn-sm", onClick: () => toggleSampleMode(true) }, tr("enableSample"))
          : null
      );
    }

    const isBurnup = mode === "burnup";
    const W = 620;
    const H = 224;
    const padL = 34;
    const padR = 16;
    const padT = 16;
    const padB = 28;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const maxY = Math.max(1, burndown.totalScope, ...series.map((d) => Math.max(d.ideal || 0, d.scope || 0, d.remaining || 0, d.completed || 0)));

    const xOf = (idx) => padL + (series.length <= 1 ? plotW / 2 : (idx / (series.length - 1)) * plotW);
    const yOf = (val) => padT + plotH - (Math.max(0, val) / maxY) * plotH;

    const gradId = nextId("bdgrad");
    const primaryColor = isBurnup ? "var(--ok)" : "var(--text)";

    const defs = svgEl(
      "defs",
      null,
      svgEl(
        "linearGradient",
        { id: gradId, x1: "0", y1: "0", x2: "0", y2: "1" },
        svgEl("stop", { offset: "0%", "stop-color": primaryColor, "stop-opacity": "0.09" }),
        svgEl("stop", { offset: "100%", "stop-color": primaryColor, "stop-opacity": "0.0" })
      )
    );

    const nodes = [defs];

    const yTicks = 4;
    for (let i = 0; i <= yTicks; i++) {
      const val = Math.round((maxY * (yTicks - i)) / yTicks);
      const y = padT + (plotH * i) / yTicks;
      nodes.push(svgEl("line", { x1: padL, y1: y.toFixed(1), x2: W - padR, y2: y.toFixed(1), stroke: "var(--border)", "stroke-dasharray": i === yTicks ? "" : "2 4" }));
      const txt = svgEl("text", { x: String(padL - 8), y: (y + 3.5).toFixed(1), "text-anchor": "end", "font-size": "10", fill: "var(--text-muted)" });
      txt.textContent = String(val);
      nodes.push(txt);
    }

    const refPts = series.map((d, i) => ({ x: xOf(i), y: yOf(isBurnup ? d.scope : d.ideal) }));
    const refPath = refPts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
    nodes.push(svgEl("path", { d: refPath, fill: "none", stroke: "var(--text-muted)", opacity: "0.45", "stroke-width": "1.25", "stroke-dasharray": "3 4" }));

    const actualPts = [];
    series.forEach((d, i) => {
      const val = isBurnup ? d.completed : d.remaining;
      if (val !== null && val !== undefined) actualPts.push({ x: xOf(i), y: yOf(val), d, val });
    });

    if (actualPts.length) {
      const lineD = actualPts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
      const baseY = padT + plotH;
      const areaD = `${lineD} L${actualPts[actualPts.length - 1].x.toFixed(1)},${baseY} L${actualPts[0].x.toFixed(1)},${baseY} Z`;
      nodes.push(svgEl("path", { d: areaD, fill: `url(#${gradId})` }));
      nodes.push(svgEl("path", { d: lineD, fill: "none", stroke: primaryColor, "stroke-width": "1.85", "stroke-linecap": "round", "stroke-linejoin": "round" }));
    }

    const todayIdx = series.findIndex((d) => d.isToday);
    if (todayIdx >= 0) {
      const tx = xOf(todayIdx);
      nodes.push(svgEl("line", { x1: tx.toFixed(1), y1: padT, x2: tx.toFixed(1), y2: padT + plotH, stroke: "var(--danger)", opacity: "0.55", "stroke-width": "1", "stroke-dasharray": "2 3" }));
    }

    const labelStep = Math.max(1, Math.ceil(series.length / 7));
    series.forEach((d, i) => {
      const x = xOf(i);
      if (i % labelStep === 0 || i === series.length - 1) {
        const lbl = svgEl("text", { x: x.toFixed(1), y: String(H - 6), "text-anchor": "middle", "font-size": "10", fill: d.isToday ? "var(--text)" : "var(--text-muted)", "font-weight": d.isToday ? "600" : "400" });
        lbl.textContent = d.isToday ? tr("today") : d.label;
        nodes.push(lbl);
      }
    });

    actualPts.forEach((pt, idx) => {
      const isLast = idx === actualPts.length - 1;
      if (isLast) {
        nodes.push(svgEl("circle", { cx: pt.x.toFixed(1), cy: pt.y.toFixed(1), r: "3.5", fill: primaryColor }));
      }
      const hit = svgEl("circle", {
        class: "chart-hover-target",
        cx: pt.x.toFixed(1), cy: pt.y.toFixed(1),
        r: "9",
        fill: "transparent",
      });
      const tipLines = isBurnup
        ? [`${tr("bdLegendDone")}: ${pt.d.completed} / ${pt.d.scope}`, `${tr("bdLegendRem")}: ${pt.d.remaining}`]
        : [`${tr("bdLegendRem")}: ${pt.d.remaining}`, `${tr("bdLegendIdeal")}: ${pt.d.ideal} · ${tr("bdLegendDone")}: ${pt.d.completed}`];
      attachTooltip(hit, `${pt.d.date}${pt.d.isToday ? ` · ${tr("today")}` : ""}`, tipLines);
      nodes.push(hit);
    });

    return svgEl("svg", { class: "chart-svg", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": isBurnup ? tr("burnupTitle") : tr("burndownTitle") }, ...nodes);
  }

  function buildDonutChart(slices, centerValue, centerLabel, ariaLabel) {
    const total = (slices || []).reduce((acc, s) => acc + (s.count || 0), 0);
    if (!total) return el("div", { className: "empty-state" }, tr("donutEmpty"));
    const size = 152;
    const cx = size / 2;
    const cy = size / 2;
    const r = 58;
    const strokeW = 14;
    const circ = 2 * Math.PI * r;
    const gap = slices.length > 1 ? 4 : 0;

    let accFrac = 0;
    const nodes = [svgEl("circle", { cx: String(cx), cy: String(cy), r: String(r), fill: "none", stroke: "var(--surface-subtle)", "stroke-width": String(strokeW) })];

    slices.forEach((sl) => {
      if (!sl.count) return;
      const frac = sl.count / total;
      const segLen = Math.max(2, frac * circ - gap);
      const offset = -accFrac * circ;
      accFrac += frac;
      const arc = svgEl("circle", {
        class: "chart-hover-target",
        cx: String(cx), cy: String(cy), r: String(r),
        fill: "none",
        stroke: toneColor(sl.tone),
        "stroke-width": String(strokeW),
        "stroke-dasharray": `${segLen.toFixed(2)} ${(circ - segLen).toFixed(2)}`,
        "stroke-dashoffset": offset.toFixed(2),
        transform: `rotate(-90 ${cx} ${cy})`,
      });
      attachTooltip(arc, locData(sl.name), `${sl.count} · ${sl.pct}%`);
      nodes.push(arc);
    });

    const svg = svgEl("svg", { class: "ring-svg", viewBox: `0 0 ${size} ${size}`, width: String(size), height: String(size), role: "img", "aria-label": ariaLabel || tr("statusBreakdownTitle") }, ...nodes);
    return el(
      "div",
      { className: "donut-layout" },
      el("div", { className: "donut-box" }, svg, el("div", { className: "ring-center" }, el("span", { className: "ring-pct" }, String(centerValue)), el("span", { className: "ring-label" }, centerLabel))),
      el(
        "div",
        { className: "hairline-list" },
        slices.map((sl) =>
          el(
            "div",
            { className: "hairline-row" },
            el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: toneColor(sl.tone) } }), locData(sl.name)),
            el("span", { className: "mono num" }, `${sl.count} (${sl.pct}%)`)
          )
        )
      )
    );
  }

  function buildFunnelChart(stages) {
    if (!stages || !stages.length || stages.every((s) => !s.count)) {
      return el("div", { className: "empty-state" }, tr("funnelEmpty"));
    }
    return el(
      "div",
      { className: "funnel-list" },
      stages.map((st, idx) => {
        const isLast = idx === stages.length - 1;
        const barBg = isLast
          ? "color-mix(in oklab, var(--ok) 22%, var(--surface))"
          : "var(--border)";
        const stageLbl = locData(st.stage);
        const row = el(
          "div",
          { className: "funnel-stage" },
          el("span", { className: "funnel-stage-name" }, stageLbl),
          el(
            "div",
            { className: "funnel-bar-bg" },
            el("div", { className: "funnel-bar-fill", style: { inlineSize: `${Math.max(6, st.pct || 0)}%`, background: barBg } }),
            el("span", { className: "funnel-bar-hint" }, st.hint || "")
          ),
          el("span", { className: "funnel-metric mono" }, `${st.count} · ${st.pct}%`)
        );
        attachTooltip(row, stageLbl, [`${st.count} (${st.pct}%)`, st.hint || ""]);
        return row;
      })
    );
  }

  function buildHeatmapChart(heatmap) {
    const days = (heatmap && heatmap.days) || [];
    if (!days.length) return el("div", { className: "empty-state" }, tr("heatmapEmpty"));
    const cell = 13;
    const gap = 4;
    const padL = 28;
    const padT = 18;
    const cols = heatmap.weeks || 12;
    const W = padL + cols * (cell + gap) + 4;
    const H = padT + 7 * (cell + gap) + 4;
    const nodes = [];

    const wdLabels = tr("weekdays");
    wdLabels.forEach((lbl, idx) => {
      if (!lbl) return;
      const t = svgEl("text", { x: "2", y: String(padT + idx * (cell + gap) + 10), "font-size": "9", fill: "var(--text-muted)" });
      t.textContent = lbl;
      nodes.push(t);
    });

    const heatColors = ["var(--heat-0)", "var(--heat-1)", "var(--heat-2)", "var(--heat-3)", "var(--heat-4)"];
    days.forEach((d) => {
      const x = padL + d.weekIdx * (cell + gap);
      const y = padT + d.weekday * (cell + gap);
      if (d.weekday === 0 && (d.weekIdx % 3 === 0 || d.weekIdx === cols - 1)) {
        const ml = svgEl("text", { x: String(x), y: "11", "font-size": "9.5", fill: "var(--text-muted)" });
        ml.textContent = d.date.slice(5);
        nodes.push(ml);
      }
      const rect = svgEl("rect", {
        class: "chart-hover-target",
        x: String(x), y: String(y), width: String(cell), height: String(cell), rx: "2",
        fill: heatColors[d.level || 0], opacity: d.isFuture ? "0.3" : "1",
      });
      attachTooltip(rect, d.date, state.lang === "zh" ? `提交 ${d.commits} · 事件 ${d.events}` : `${d.commits} commits · ${d.events} events`);
      nodes.push(rect);
    });

    const svg = svgEl("svg", { class: "chart-svg", viewBox: `0 0 ${W} ${H}`, style: { maxInlineSize: "345px" }, role: "img", "aria-label": tr("heatmapTitle") }, ...nodes);
    return el(
      "div",
      { className: "heatmap-wrap" },
      svg,
      el(
        "div",
        { className: "heatmap-legend" },
        el("span", null, tr("heatmapSummary", { c: heatmap.totalCommits || 0, e: heatmap.totalEvents || 0 })),
        el("span", { style: { marginInlineStart: "auto" } }, tr("less")),
        ...heatColors.map((c) => el("span", { className: "heat-swatch", style: { background: c } })),
        el("span", null, tr("more"))
      )
    );
  }

  function buildGanttChart(gantt) {
    const allItems = (gantt && gantt.items) || [];
    const q = state.search.trim().toLowerCase();
    const items = allItems.filter((it) => {
      if (state.ganttFilter !== "all" && it.kind !== state.ganttFilter) return false;
      if (q && !`${it.id} ${it.title} ${it.group} ${it.status}`.toLowerCase().includes(q)) return false;
      return true;
    });

    if (!items.length) {
      return el(
        "div",
        { className: "empty-state" },
        el("div", null, tr("ganttEmpty")),
        !state.sampleMode
          ? el("button", { type: "button", className: "btn btn-sm", onClick: () => toggleSampleMode(true) }, tr("enableSample"))
          : null
      );
    }

    const ticks = gantt.ticks || [];
    const todayPct = gantt.todayPct;
    const headAxis = el(
      "div",
      { className: "gantt-head-axis" },
      ticks.map((tk) => el("span", { className: "gantt-tick", style: { insetInlineStart: `${tk.pct}%` } }, tk.label)),
      el("div", { className: "gantt-today-pill", style: { insetInlineStart: `${todayPct}%` } }, tr("today"))
    );

    const taskByNum = new Map((snapshot.tasks || []).map((t) => [t.number, t]));
    const reqById = new Map(((snapshot.specs && snapshot.specs.requirements) || []).map((r) => [r.id, r]));

    const rows = items.map((it) => {
      const barTone =
        it.kind === "spec"
          ? "gantt-bar-violet"
          : it.bucket === "completed"
          ? "gantt-bar-ok"
          : it.bucket === "in_progress"
          ? "gantt-bar-warn"
          : "gantt-bar-info";

      const bar = el(
        "button",
        {
          type: "button",
          className: `gantt-bar ${barTone}`,
          style: { insetInlineStart: `${it.startPct}%`, inlineSize: `${it.widthPct}%` },
          "aria-label": `${it.id} ${it.title} (${it.startDate} → ${it.endDate}, ${it.progressPct}%)`,
          onClick: () => {
            if (it.issueNumber && taskByNum.has(it.issueNumber)) openTaskDetail(taskByNum.get(it.issueNumber));
            else if (it.kind === "spec" && reqById.has(it.id)) openSpecDetail(reqById.get(it.id));
            else showToast(`${it.id} ${it.title}: ${it.startDate} → ${it.endDate} (${it.progressPct}%)`, "ok");
          },
        },
        el("span", { className: "gantt-bar-fill", style: { inlineSize: `${it.progressPct}%` } }),
        el("span", { className: "gantt-bar-text" }, `${it.progressPct}%`)
      );

      attachTooltip(bar, `${it.id} ${it.title}`, [
        `${it.startDate} → ${it.endDate}`,
        `${it.status} · ${it.progressPct}%`,
        it.assignees && it.assignees.length ? `${tr("propAssignee")}: ${it.assignees.map((a) => "@" + a).join(", ")}` : it.group,
      ]);

      return el(
        "div",
        { className: "gantt-row" },
        el(
          "div",
          { className: "gantt-row-label" },
          statusIcon(it.bucket),
          el("span", { className: "mono", style: { color: "var(--text-muted)", flex: "none" } }, it.id),
          el("span", { className: "gantt-row-title", title: it.title }, it.title),
          it.assignees && it.assignees[0] ? el("span", { className: "avatar", title: `@${it.assignees[0]}` }, it.assignees[0].slice(0, 1)) : null
        ),
        el(
          "div",
          { className: "gantt-row-track" },
          ticks.map((tk) => el("span", { className: "gantt-gridline", style: { insetInlineStart: `${tk.pct}%` } })),
          el("span", { className: "gantt-today-line", style: { insetInlineStart: `${todayPct}%` } }),
          bar
        )
      );
    });

    return el(
      "div",
      { className: "gantt-shell", tabindex: "0", role: "region", "aria-label": tr("ganttTitle") },
      el("div", { className: "gantt-inner" }, el("div", { className: "gantt-header" }, el("div", { className: "gantt-head-label" }, tr("ganttWorkItems", { n: items.length })), headAxis), ...rows)
    );
  }

  function buildVelocityChart(weeks) {
    if (!weeks || !weeks.length) return el("div", { className: "empty-state" }, tr("velocityEmpty"));
    const W = 560;
    const H = 216;
    const padL = 32;
    const padR = 20;
    const padT = 16;
    const padB = 28;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const maxBar = Math.max(1, ...weeks.map((w) => Math.max(w.created || 0, w.completed || 0)));
    const maxCommit = Math.max(1, ...weeks.map((w) => w.commits || 0));
    const step = plotW / weeks.length;
    const barW = Math.max(8, Math.min(18, step * 0.27));

    const nodes = [];
    for (let i = 0; i <= 3; i++) {
      const y = padT + (plotH * i) / 3;
      nodes.push(svgEl("line", { x1: padL, y1: y.toFixed(1), x2: W - padR, y2: y.toFixed(1), stroke: "var(--border)", "stroke-dasharray": i === 3 ? "" : "2 4" }));
      const lbl = svgEl("text", { x: String(padL - 7), y: (y + 3.5).toFixed(1), "text-anchor": "end", "font-size": "10", fill: "var(--text-muted)" });
      lbl.textContent = String(Math.round((maxBar * (3 - i)) / 3));
      nodes.push(lbl);
    }

    const trendPts = [];
    weeks.forEach((w, idx) => {
      const cx = padL + idx * step + step / 2;
      const hCreated = ((w.created || 0) / maxBar) * plotH;
      const hDone = ((w.completed || 0) / maxBar) * plotH;

      const r1 = svgEl("rect", { class: "chart-hover-target", x: (cx - barW - 2).toFixed(1), y: (padT + plotH - hCreated).toFixed(1), width: barW.toFixed(1), height: Math.max(2, hCreated).toFixed(1), rx: "3.5", fill: "var(--text-muted)", opacity: w.created ? "0.35" : "0.14" });
      attachTooltip(r1, `${w.week} (${w.startDate})`, [`${tr("legendCreated")}: ${w.created} · ${tr("legendCompleted")}: ${w.completed}`, `PRs: ${w.prsMerged} · Commits: ${w.commits}`]);
      nodes.push(r1);

      const r2 = svgEl("rect", { class: "chart-hover-target", x: (cx + 2).toFixed(1), y: (padT + plotH - hDone).toFixed(1), width: barW.toFixed(1), height: Math.max(2, hDone).toFixed(1), rx: "3.5", fill: "var(--ok)", opacity: w.completed ? "0.88" : "0.18" });
      attachTooltip(r2, `${w.week} (${w.startDate})`, [`${tr("legendCompleted")}: ${w.completed} · ${tr("legendCreated")}: ${w.created}`, `PRs: ${w.prsMerged} · Commits: ${w.commits}`]);
      nodes.push(r2);

      const ty = padT + plotH - ((w.commits || 0) / maxCommit) * (plotH * 0.86);
      trendPts.push({ x: cx, y: ty, w });

      const xLbl = svgEl("text", { x: cx.toFixed(1), y: String(H - 6), "text-anchor": "middle", "font-size": "10", fill: "var(--text-muted)" });
      xLbl.textContent = w.week;
      nodes.push(xLbl);
    });

    const trendLine = trendPts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
    nodes.push(svgEl("path", { d: trendLine, fill: "none", stroke: "var(--text)", "stroke-width": "1.6", "stroke-linecap": "round", "stroke-linejoin": "round" }));
    for (const pt of trendPts) {
      const c = svgEl("circle", { class: "chart-hover-target", cx: pt.x.toFixed(1), cy: pt.y.toFixed(1), r: "2.4", fill: "var(--text)" });
      attachTooltip(c, `${pt.w.week} ${tr("legendCommitsTrend")}`, [`Commits: ${pt.w.commits}`, `${tr("legendCompleted")}: ${pt.w.completed} · PRs: ${pt.w.prsMerged}`]);
      nodes.push(c);
    }

    return svgEl("svg", { class: "chart-svg", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": tr("velocityTitle") }, ...nodes);
  }

  function buildWorkloadChart(workload) {
    if (!workload || !workload.length) return el("div", { className: "empty-state" }, tr("workloadEmpty"));
    const maxTotal = Math.max(1, ...workload.map((w) => w.total || 0));
    return el(
      "div",
      { className: "stack" },
      workload.map((w) => {
        const widthPct = (w.total / maxTotal) * 100;
        const doneW = (w.completed / Math.max(1, w.total)) * 100;
        const progW = (w.inProgress / Math.max(1, w.total)) * 100;
        const todoW = (w.todo / Math.max(1, w.total)) * 100;
        const isUnassigned = w.assignee === "Unassigned" || w.assignee === "未分配";
        const displayName = isUnassigned ? tr("unassigned") : `@${w.assignee}`;
        const track = el(
          "div",
          { className: "bar-track bar-track-md", style: { inlineSize: `${Math.max(20, widthPct)}%` } },
          el("div", { className: "bar-seg bar-fill-ok", style: { inlineSize: `${doneW}%` } }),
          el("div", { className: "bar-seg bar-fill-warn", style: { inlineSize: `${progW}%` } }),
          el("div", { className: "bar-seg bar-fill-info", style: { inlineSize: `${todoW}%` } })
        );
        attachTooltip(track, displayName, [`${w.completed}/${w.total} (${w.completionPct}%)`, `${tr("legendDone")} ${w.completed} · ${tr("legendInProgress")} ${w.inProgress} · ${tr("legendTodo")} ${w.todo}`]);
        return el(
          "div",
          { className: "bar-row" },
          el(
            "div",
            { className: "bar-head" },
            el("span", { className: "legend-item" }, el("span", { className: "avatar" }, w.assignee.slice(0, 1)), el("strong", { style: { color: "var(--text)" } }, displayName)),
            el("span", { className: "mono num" }, `${w.completed}/${w.total} (${w.completionPct}%)`)
          ),
          track
        );
      })
    );
  }

  function buildDailyChart(daily) {
    if (!daily || !daily.length) return el("div", { className: "empty-state" }, tr("dailyEmpty"));
    const maxVal = Math.max(1, ...daily.map((d) => d.total || 0));
    const width = 600;
    const height = 172;
    const padL = 24;
    const padB = 26;
    const padT = 14;
    const chartW = width - padL - 12;
    const chartH = height - padB - padT;
    const step = chartW / daily.length;
    const barW = Math.max(9, step * 0.52);

    const nodes = [];
    for (let i = 0; i <= 2; i++) {
      const y = padT + (chartH * i) / 2;
      nodes.push(svgEl("line", { x1: padL, y1: y, x2: width - 8, y2: y, stroke: "var(--border)", "stroke-dasharray": "2 4" }));
    }

    daily.forEach((d, idx) => {
      const val = d.total || 0;
      const h = (val / maxVal) * chartH;
      const x = padL + idx * step + (step - barW) / 2;
      const y = padT + chartH - h;
      const fill = d.held > 0 ? "var(--warn)" : d.merged > 0 ? "var(--ok)" : "var(--accent)";
      const rect = svgEl("rect", { class: "chart-hover-target", x: x.toFixed(1), y: y.toFixed(1), width: barW.toFixed(1), height: Math.max(2, h).toFixed(1), rx: "3.5", fill: val > 0 ? fill : "var(--surface-subtle)" });
      attachTooltip(rect, d.date, [`Total: ${val}`, `Tasks ${d.tasks} · Merged ${d.merged} · Held ${d.held}`]);
      nodes.push(rect);
      if (idx % 2 === 0 || idx === daily.length - 1) {
        const lbl = svgEl("text", { x: (x + barW / 2).toFixed(1), y: String(height - 6), "text-anchor": "middle", "font-size": "10", fill: "var(--text-muted)" });
        lbl.textContent = d.date.slice(5);
        nodes.push(lbl);
      }
    });
    return svgEl("svg", { class: "chart-svg", viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": tr("dailyTitle") }, ...nodes);
  }

  /* ---- Filtering Helpers ---- */
  function getFilteredTasks() {
    const q = state.search.trim().toLowerCase();
    const tasks = snapshot.tasks || [];
    const filtered = tasks.filter((t) => {
      if (state.completionFilter === "completed" && !t.completed) return false;
      if (state.completionFilter === "incomplete" && t.completed) return false;
      if (state.statusFilter !== "all" && t.boardStatus !== state.statusFilter) return false;
      if (state.sprintFilter !== "all") {
        if (state.sprintFilter === "__none__") { if (t.sprint) return false; }
        else if (t.sprint !== state.sprintFilter) return false;
      }
      if (state.assigneeFilter !== "all" && !(t.assignees || []).includes(state.assigneeFilter)) return false;
      if (state.labelFilter !== "all" && !(t.labels || []).some((lb) => lb.name === state.labelFilter)) return false;
      if (q) {
        const hay = [`#${t.number}`, t.title, t.boardStatus, t.sprint || "", (t.assignees || []).join(" "), (t.labels || []).map((l) => l.name).join(" "), t.reqDoc ? `${t.reqDoc.id} ${t.reqDoc.path}` : ""].join(" ").toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    filtered.sort((a, b) => {
      if (state.sortBy === "progress") return (b.progressPct - a.progressPct) || (b.number - a.number);
      if (state.sortBy === "updated") return String(b.updatedAt || "").localeCompare(String(a.updatedAt || ""));
      return b.number - a.number;
    });
    return filtered;
  }

  /* ---- Sidebar, Topbar & Static Chrome i18n ---- */
  function updateActionButtons() {
    const refreshBtn = document.getElementById("refresh-btn");
    const exportBtn = document.getElementById("export-btn");
    const sampleBtn = document.getElementById("sample-toggle-btn");
    const langBtn = document.getElementById("lang-toggle-btn");
    const isLive = runtime.mode === "live";
    if (refreshBtn) {
      refreshBtn.hidden = !isLive;
      refreshBtn.disabled = state.busy;
      const lbl = refreshBtn.querySelector(".btn-lbl");
      if (lbl) lbl.textContent = state.busy ? tr("syncing") : tr("refresh");
    }
    if (exportBtn) {
      exportBtn.disabled = state.busy;
      const lbl = exportBtn.querySelector(".btn-lbl");
      if (lbl) lbl.textContent = isLive ? tr("exportHtml") : tr("downloadJson");
    }
    if (sampleBtn) {
      sampleBtn.setAttribute("aria-pressed", state.sampleMode ? "true" : "false");
      const lbl = sampleBtn.querySelector(".btn-lbl");
      if (lbl) lbl.textContent = state.sampleMode ? tr("exitSample") : tr("samplePreview");
    }
    if (langBtn) {
      const lbl = langBtn.querySelector(".btn-lbl");
      const tag = langBtn.querySelector(".rail-btn-tag");
      if (lbl) lbl.textContent = tr("langLabel");
      if (tag) tag.textContent = tr("langBadge");
    }
  }

  function renderChrome() {
    const p = snapshot.project || {};
    const s = snapshot.summary || {};
    const charts = snapshot.charts || {};
    const sw = charts.sprintWindow || {};

    document.documentElement.lang = state.lang === "zh" ? "zh-CN" : "en";
    document.title = `${p.title || "qstack"} · ${tr("pageSuffix")}`;

    const setText = (id, text) => { const n = document.getElementById(id); if (n) n.textContent = text; };
    setText("rail-views-label", tr("viewsLabel"));
    setText("nav-lbl-overview", tr("navOverview"));
    setText("nav-lbl-timeline", tr("navTimeline"));
    setText("nav-lbl-board", tr("navBoard"));
    setText("nav-lbl-specs", tr("navSpecs"));
    setText("nav-lbl-workspace", tr("navWorkspace"));
    setText("nav-lbl-metrics", tr("navMetrics"));
    setText("view-heading", tr(tabHeadingKey(state.activeTab)));
    setText("theme-lbl-light", tr("lightTheme"));
    setText("theme-lbl-dark", tr("darkTheme"));
    setText("sweep-title", tr("sweepTitle"));
    setText("sweep-cancel-btn", tr("cancel"));
    setText("sweep-confirm-btn", tr("sweepConfirm"));

    const sweepDesc = document.getElementById("sweep-desc");
    if (sweepDesc) {
      clearNode(sweepDesc);
      sweepDesc.appendChild(document.createTextNode(tr("sweepBodyPrefix")));
      sweepDesc.appendChild(el("code", null, "REMOVABLE"));
      sweepDesc.appendChild(document.createTextNode(tr("sweepBodyMid")));
      sweepDesc.appendChild(el("code", null, "qstack worktree sweep --apply"));
      sweepDesc.appendChild(document.createTextNode(tr("sweepBodySuffix")));
    }

    const searchInput = document.getElementById("global-search");
    if (searchInput) searchInput.placeholder = tr("searchPlaceholder");

    const wsName = document.getElementById("workspace-name");
    const wsSlug = document.getElementById("workspace-slug");
    const sprintPill = document.getElementById("sprint-pill");
    const modePill = document.getElementById("mode-pill");
    const warnBtn = document.getElementById("warnings-btn");

    if (wsName) wsName.textContent = p.title || "qstack";
    if (wsSlug) wsSlug.textContent = p.subtitle || p.slug || "";

    if (sprintPill) {
      if (p.currentSprint) {
        sprintPill.hidden = false;
        sprintPill.textContent = p.currentSprint;
      } else {
        sprintPill.hidden = true;
        sprintPill.textContent = "";
      }
    }

    if (modePill) {
      clearNode(modePill);
      if (state.sampleMode) {
        modePill.className = "pill pill-accent";
        modePill.appendChild(el("span", { className: "pill-dot", style: { background: "var(--accent)" } }));
        modePill.appendChild(document.createTextNode(tr("samplePill")));
      } else if (runtime.mode === "live") {
        modePill.className = "pill pill-ok";
        modePill.appendChild(el("span", { className: "pill-dot", style: { background: "var(--ok)" } }));
        modePill.appendChild(document.createTextNode(tr("liveLocal")));
      } else {
        modePill.className = "pill";
        modePill.appendChild(document.createTextNode(`${tr("snapshotPrefix")} · ${formatTime(snapshot.generatedAt)}`));
      }
    }

    const warns = snapshot.warnings || [];
    if (warnBtn) {
      warnBtn.hidden = warns.length === 0;
      const wlbl = warnBtn.querySelector(".btn-lbl");
      if (wlbl) wlbl.textContent = warns.length === 1 ? tr("noticeOne") : tr("noticeMany", { n: warns.length });
    }

    const pulseHost = document.getElementById("rail-pulse");
    if (pulseHost) {
      clearNode(pulseHost);
      pulseHost.appendChild(el("div", { className: "rail-pulse-row" }, el("span", null, tr("branch")), el("code", null, p.currentBranch || "main")));
      pulseHost.appendChild(el("div", { className: "rail-pulse-row" }, el("span", null, tr("window")), el("span", { className: "mono num" }, tr("dayProgress", { d: sw.daysElapsed || 0, t: sw.daysTotal || 14 }))));
      pulseHost.appendChild(el("div", { className: "rail-pulse-row" }, el("span", null, tr("updated")), el("span", { className: "mono num" }, formatTime(snapshot.generatedAt))));
    }

    const sampleHost = document.getElementById("sample-banner-host");
    if (sampleHost) {
      clearNode(sampleHost);
      if (state.sampleMode) {
        sampleHost.appendChild(
          el(
            "div",
            { className: "sample-banner", role: "status" },
            el("span", null, tr("sampleBanner")),
            el("button", { type: "button", className: "btn btn-sm", onClick: () => toggleSampleMode(false) }, tr("returnLive"))
          )
        );
      }
    }

    const enabled = new Set(p.sections || ["overview", "timeline", "board", "specs", "workspace", "metrics"]);
    for (const tab of document.querySelectorAll('#main-tablist [role="tab"]')) {
      tab.hidden = !enabled.has(tab.dataset.tab);
    }
    if (!enabled.has(state.activeTab)) selectTab((p.sections || ["overview"])[0] || "overview", false);

    setText("cnt-timeline", String(((charts.gantt && charts.gantt.items) || []).length));
    setText("cnt-board", String((s.tasks && s.tasks.total) || 0));
    setText("cnt-specs", String(((s.specs && s.specs.total) || 0) + ((s.roadmap && s.roadmap.total) || 0)));
    setText("cnt-workspace", String(((s.workspace && s.workspace.worktreesTotal) || 0) + ((s.workspace && s.workspace.autopilotTotal) || 0)));
    setText("cnt-metrics", String((snapshot.metrics && snapshot.metrics.stats && snapshot.metrics.stats.totalEvents) || 0));
    updateActionButtons();
  }

  /* ---- Tab 1: Overview ---- */
  function renderOverview() {
    const host = document.getElementById("panel-overview-inner");
    if (!host) return;
    clearNode(host);

    const s = snapshot.summary || {};
    const t = s.tasks || {};
    const sp = s.currentSprint || {};
    const ac = s.acceptanceCriteria || {};
    const specs = s.specs || {};
    const rm = s.roadmap || {};
    const prs = s.prs || {};
    const ws = s.workspace || {};
    const charts = snapshot.charts || {};
    const sw = charts.sprintWindow || {};
    const vel = charts.velocity || [];

    host.appendChild(
      el(
        "section",
        { className: "metrics-strip-wrap" },
        el(
          "div",
          { className: "metrics-strip" },
          el(
            "div",
            { className: "metric-cell" },
            el("div", { className: "metric-label" }, tr("kpiOverall")),
            el("div", { className: "metric-value" }, formatPct(s.overallProgressPct)),
            el("div", { className: "metric-sub" }, locData(s.overallBasis || "—"))
          ),
          el(
            "div",
            { className: "metric-cell" },
            el("div", { className: "metric-label" }, tr("kpiOpenDone")),
            el("div", { className: "metric-value" }, `${t.incomplete || 0} / ${t.completed || 0}`),
            el("div", { className: "metric-sub" }, tr("kpiActiveTodo", { a: t.inProgress || 0, t: t.todo || 0 }))
          ),
          el(
            "div",
            { className: "metric-cell" },
            el("div", { className: "metric-label" }, tr("kpiPrs")),
            el("div", { className: "metric-value" }, `${prs.open || 0}`),
            el("div", { className: "metric-sub" }, tr("kpiMergedDraft", { m: prs.merged || 0, d: prs.draft || 0 }))
          ),
          el(
            "div",
            { className: "metric-cell" },
            el("div", { className: "metric-label" }, tr("kpiSpecs")),
            el("div", { className: "metric-value" }, `${(specs.completed || 0) + (rm.completed || 0)}/${(specs.total || 0) + (rm.total || 0)}`),
            el("div", { className: "metric-sub" }, tr("kpiSpecsRm", { s: specs.total || 0, r: rm.total || 0 }))
          ),
          el(
            "div",
            { className: "metric-cell" },
            el("div", { className: "metric-label" }, tr("kpiCode")),
            el("div", { className: "metric-value" }, `${(charts.heatmap && charts.heatmap.totalCommits) || 0}`),
            el("div", { className: "metric-sub" }, tr("kpiCommitsWt", { w: ws.worktreesTotal || 0 }))
          )
        )
      )
    );

    const bd = charts.burndown || {};
    const burndownCard = el(
      "div",
      { className: "card" },
      el(
        "div",
        { className: "card-header" },
        el(
          "div",
          { className: "card-title-group" },
          el("h2", { className: "card-title" }, state.burndownMode === "burnup" ? tr("burnupTitle") : tr("burndownTitle")),
          el("div", { className: "card-sub" }, tr("bdSub", { scope: locData(bd.scopeName || sw.name || "—"), tot: bd.totalScope || 0, rem: bd.remainingNow || 0 }))
        ),
        el(
          "div",
          { className: "seg-group", role: "group", "aria-label": tr("burndownTitle") },
          el("button", { type: "button", className: "seg-btn", "aria-pressed": state.burndownMode === "burndown" ? "true" : "false", onClick: () => { state.burndownMode = "burndown"; renderOverview(); } }, tr("burndownTab")),
          el("button", { type: "button", className: "seg-btn", "aria-pressed": state.burndownMode === "burnup" ? "true" : "false", onClick: () => { state.burndownMode = "burnup"; renderOverview(); } }, tr("burnupTab"))
        )
      ),
      buildBurndownChart(bd, state.burndownMode),
      bd.totalScope
        ? el(
            "div",
            { className: "legend-row", style: { marginBlockStart: "0.6rem" } },
            el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: state.burndownMode === "burnup" ? "var(--ok)" : "var(--text)" } }), state.burndownMode === "burnup" ? tr("bdLegendDone") : tr("bdLegendRem")),
            el("span", { className: "legend-item" }, el("span", { className: "legend-dash" }), state.burndownMode === "burnup" ? tr("bdLegendScope") : tr("bdLegendIdeal")),
            el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--danger)" } }), tr("today"))
          )
        : null
    );

    const overallShort = (t.total || 0) > 0 ? `${t.completed || 0}/${t.total || 0}` : (rm.total || 0) > 0 ? `${rm.completed || 0}/${rm.total || 0}` : `${specs.completed || 0}/${specs.total || 0}`;
    const totalTasks = Math.max(1, t.total || 0);
    const doneShare = (t.total || 0) > 0 ? ((t.completed || 0) / totalTasks) * 100 : (s.overallProgressPct || 0);
    const activeShare = (t.total || 0) > 0 ? ((t.inProgress || 0) / totalTasks) * 100 : 0;

    const healthRows = [
      { label: tr("ringDelivery"), detail: overallShort, pct: s.overallProgressPct, color: "var(--ok)" },
      { label: sp.name ? tr("ringCycle") : tr("ringRoadmap"), detail: sp.name && sp.total > 0 ? `${sp.completed}/${sp.total}` : `${rm.completed || 0}/${rm.total || 0}`, pct: sp.name && sp.total > 0 ? sp.completionPct : rm.completionPct, color: "var(--text-secondary)" },
      { label: ac.total > 0 ? tr("ringAc") : tr("ringSpecs"), detail: ac.total > 0 ? `${ac.completed}/${ac.total}` : `${specs.completed || 0}/${specs.total || 0}`, pct: ac.total > 0 ? ac.completionPct : specs.completionPct, color: "var(--text-muted)" },
    ];

    const ringCard = el(
      "div",
      { className: "card ring-panel" },
      el("div", { className: "card-header", style: { marginBlockEnd: "0" } }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("cycleHealth")), el("div", { className: "card-sub" }, tr("dateTo", { a: sw.startDate || "", b: sw.endDate || "" })))),
      el(
        "div",
        { className: "cycle-hero-stat" },
        el("span", { className: "cycle-big-pct" }, formatPct(s.overallProgressPct)),
        el("span", { className: "card-sub mono num" }, locData(s.overallBasis || "—"))
      ),
      el(
        "div",
        { className: "seg-meter", role: "progressbar", "aria-valuenow": s.overallProgressPct || 0, "aria-valuemin": 0, "aria-valuemax": 100, "aria-label": tr("cycleHealth") },
        doneShare > 0 ? el("div", { className: "seg-meter-part", style: { inlineSize: `${doneShare}%`, background: "var(--ok)" } }) : null,
        activeShare > 0 ? el("div", { className: "seg-meter-part", style: { inlineSize: `${activeShare}%`, background: "var(--warn)" } }) : null
      ),
      el(
        "div",
        { className: "hairline-list" },
        healthRows.map((row) =>
          el(
            "div",
            { className: "hairline-row" },
            el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: row.color } }), row.label),
            el("span", { className: "mono num" }, `${row.detail} · ${formatPct(row.pct)}`)
          )
        )
      ),
      barRow(tr("timeElapsed", { d: sw.daysElapsed || 0, t: sw.daysTotal || 14 }), `${sw.timePct || 0}%`, sw.timePct || 0, "bar-fill")
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col" }, burndownCard, ringCard)));

    const funnelCard = el(
      "div",
      { className: "card" },
      el(
        "div",
        { className: "card-header" },
        el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("funnelTitle")), el("div", { className: "card-sub" }, tr("funnelSub"))),
        el("button", { type: "button", className: "btn btn-sm", onClick: () => selectTab("timeline", false) }, tr("openTimeline"))
      ),
      buildFunnelChart(charts.funnel || [])
    );

    const heatmapCard = el(
      "div",
      { className: "card" },
      el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("heatmapTitle")), el("div", { className: "card-sub" }, tr("heatmapSub")))),
      buildHeatmapChart(charts.heatmap || {})
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col two-col-even" }, funnelCard, heatmapCard)));

    const activeTasks = (snapshot.tasks || []).filter((x) => !x.completed).slice(0, 7);
    const activeCard = el(
      "div",
      { className: "card" },
      el(
        "div",
        { className: "card-header" },
        el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("activeIssuesTitle")), el("div", { className: "card-sub" }, tr("activeIssuesSub"))),
        el("button", { type: "button", className: "btn btn-sm", onClick: () => selectTab("board", false) }, tr("viewBoard"))
      ),
      activeTasks.length
        ? el(
            "div",
            { className: "issue-list" },
            activeTasks.map((task) =>
              el(
                "button",
                { type: "button", className: "issue-row", onClick: () => openTaskDetail(task) },
                statusIcon(task.bucket),
                el("span", { className: "issue-id" }, `#${task.number}`),
                el("span", { className: "issue-title" }, task.title),
                task.linkedPrs && task.linkedPrs.length ? el("span", { className: "pill pill-info" }, `PR #${task.linkedPrs[0].number}`) : null,
                el("span", { className: "mono num", style: { fontSize: "0.75rem", color: "var(--text-muted)", minInlineSize: "34px", textAlign: "end" } }, `${task.progressPct}%`),
                task.assignees && task.assignees[0] ? el("span", { className: "avatar", title: `@${task.assignees[0]}` }, task.assignees[0].slice(0, 1)) : null
              )
            )
          )
        : el("div", { className: "empty-state" }, tr("noOpenIssues"))
    );

    const commits = (snapshot.metrics && snapshot.metrics.recentCommits) || [];
    const commitsCard = el(
      "div",
      { className: "card" },
      el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("recentCommitsTitle")), el("div", { className: "card-sub mono" }, (snapshot.project && snapshot.project.currentBranch) || ""))),
      commits.length
        ? el(
            "div",
            null,
            commits.slice(0, 7).map((c) =>
              el(
                "div",
                { className: "commit-row" },
                el("code", { className: "pill" }, c.shortSha),
                el("span", { style: { flex: "1", minInlineSize: "0", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" } }, c.subject),
                el("span", { className: "card-sub num", style: { whiteSpace: "nowrap" } }, formatTime(c.date))
              )
            )
          )
        : el("div", { className: "empty-state" }, tr("noCommits"))
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col" }, activeCard, commitsCard)));
  }

  /* ---- Tab 2: Timeline & Analytics ---- */
  function renderTimeline() {
    const host = document.getElementById("panel-timeline-inner");
    if (!host) return;
    clearNode(host);

    const charts = snapshot.charts || {};
    const gantt = charts.gantt || {};

    host.appendChild(
      el(
        "div",
        { className: "card" },
        el(
          "div",
          { className: "card-header" },
          el(
            "div",
            { className: "card-title-group" },
            el("h2", { className: "card-title" }, tr("ganttTitle")),
            el("div", { className: "card-sub" }, tr("ganttSub", { a: gantt.minDate || "—", b: gantt.maxDate || "—" }))
          ),
          el(
            "div",
            { className: "seg-group", role: "group", "aria-label": tr("ganttTitle") },
            [["all", tr("filterAll")], ["task", tr("filterTasks")], ["spec", tr("filterSpecs")], ["roadmap", tr("filterMilestones")]].map(([val, lbl]) =>
              el("button", { type: "button", className: "seg-btn", "aria-pressed": state.ganttFilter === val ? "true" : "false", onClick: () => { state.ganttFilter = val; renderTimeline(); } }, lbl)
            )
          )
        ),
        buildGanttChart(gantt),
        el(
          "div",
          { className: "legend-row", style: { marginBlockStart: "0.7rem" } },
          el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--ok)" } }), tr("legendDone")),
          el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--warn)" } }), tr("legendInProgress")),
          el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--info)" } }), tr("legendTodo")),
          el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--violet)" } }), tr("legendSpec")),
          el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--danger)" } }), tr("today"))
        )
      )
    );

    const velCard = el(
      "div",
      { className: "card" },
      el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("velocityTitle")), el("div", { className: "card-sub" }, tr("velocitySub")))),
      buildVelocityChart(charts.velocity || []),
      el(
        "div",
        { className: "legend-row", style: { marginBlockStart: "0.55rem" } },
        el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--text-muted)", opacity: "0.55" } }), tr("legendCreated")),
        el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--ok)" } }), tr("legendCompleted")),
        el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--text)" } }), tr("legendCommitsTrend"))
      )
    );

    const donutCard = el(
      "div",
      { className: "card" },
      el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("statusBreakdownTitle")), el("div", { className: "card-sub" }, tr("statusBreakdownSub")))),
      buildDonutChart(charts.statusDonut || [], (snapshot.summary && snapshot.summary.tasks && snapshot.summary.tasks.total) || 0, tr("donutItems"), tr("statusBreakdownTitle"))
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col" }, velCard, donutCard)));

    const workloadCard = el(
      "div",
      { className: "card" },
      el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("workloadTitle")), el("div", { className: "card-sub" }, tr("workloadSub")))),
      buildWorkloadChart(charts.workload || [])
    );

    const labels = charts.byLabel || [];
    const areas = charts.byArea || [];
    const breakdownCard = el(
      "div",
      { className: "card stack" },
      el("div", { className: "card-header", style: { marginBlockEnd: "0.2rem" } }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("labelsAreasTitle")), el("div", { className: "card-sub" }, tr("labelsAreasSub")))),
      labels.length
        ? el("div", { className: "stack" }, labels.map((lb) => barRow(lb.name, `${lb.completed}/${lb.total} (${lb.completionPct}%)`, lb.completionPct, lb.completionPct >= 100 ? "bar-fill-ok" : "bar-fill", true)))
        : areas.length
        ? el("div", { className: "stack" }, areas.map((a) => barRow(a.name, `${a.completed}/${a.total} (${a.completionPct}%)`, a.completionPct, a.completionPct >= 100 ? "bar-fill-ok" : "bar-fill-violet", true)))
        : el("div", { className: "empty-state" }, tr("labelsAreasEmpty"))
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col two-col-even" }, workloadCard, breakdownCard)));
  }

  /* ---- Task Card Builder ---- */
  function buildTaskCard(task) {
    const badges = [];
    if (task.sprint) badges.push(el("span", { className: "pill pill-accent" }, task.sprint));
    if (task.subIssues && task.subIssues.total > 0) badges.push(el("span", { className: "pill num" }, `Sub ${task.subIssues.completed}/${task.subIssues.total}`));
    if (task.acceptanceCriteria && task.acceptanceCriteria.total > 0) badges.push(el("span", { className: "pill num" }, `AC ${task.acceptanceCriteria.completed}/${task.acceptanceCriteria.total}`));
    if (task.linkedPrs && task.linkedPrs.length) {
      const p = task.linkedPrs[0];
      badges.push(el("span", { className: p.state === "MERGED" ? "pill pill-ok" : "pill pill-info" }, `PR #${p.number}`));
      const ciPill = pillForPrChecks(p.checks);
      if (ciPill) badges.push(ciPill);
    }
    if (task.worktree) badges.push(el("span", { className: "pill pill-violet" }, "WT"));

    return el(
      "button",
      { type: "button", className: "task-card", onClick: () => openTaskDetail(task) },
      el("div", { className: "task-card-top" }, el("span", { className: "legend-item" }, statusIcon(task.bucket), el("span", { className: "mono" }, `#${task.number}`)), task.assignees && task.assignees[0] ? el("span", { className: "avatar", title: `@${task.assignees[0]}` }, task.assignees[0].slice(0, 1)) : null),
      el("div", { className: "task-card-title" }, task.title),
      barRow(progressSourceLabel(task.progressSource), `${task.progressPct}%`, task.progressPct, task.completed ? "bar-fill-ok" : "bar-fill"),
      badges.length ? el("div", { className: "task-card-meta" }, badges) : null,
      task.latestStatusNote ? el("div", { className: "task-note-preview" }, String(task.latestStatusNote.body || "").replace(/\*\*([^*]+)\*\*/g, "$1")) : null
    );
  }

  /* ---- Tab 3: Board & Issues ---- */
  function renderBoard() {
    const host = document.getElementById("panel-board-inner");
    if (!host) return;
    clearNode(host);

    const filters = snapshot.filters || {};
    const p = snapshot.project || {};
    const mkSelect = (label, value, options, onChange) =>
      el("select", { className: "select", "aria-label": label, onChange: (e) => { onChange(e.target.value); renderBoard(); } }, options.map((opt) => el("option", { value: opt.value, selected: opt.value === value }, opt.label)));

    const statusOpts = [{ value: "all", label: tr("allStatuses") }].concat((filters.statuses || []).map((st) => ({ value: st, label: st })));
    const sprintOpts = [{ value: "all", label: tr("allCycles") }, { value: "__none__", label: tr("noCycle") }].concat((filters.sprints || []).map((sp) => ({ value: sp, label: sp === p.currentSprint ? `${sp}${tr("currentSuffix")}` : sp })));
    const assigneeOpts = [{ value: "all", label: tr("allAssignees") }].concat((filters.assignees || []).map((a) => ({ value: a, label: `@${a}` })));
    const labelOpts = [{ value: "all", label: tr("allLabels") }].concat((filters.labels || []).map((lb) => ({ value: lb, label: lb })));

    const filtered = getFilteredTasks();
    const doneCnt = filtered.filter((x) => x.completed).length;

    host.appendChild(
      el(
        "div",
        { className: "filter-bar" },
        el(
          "div",
          { className: "filter-group" },
          el(
            "div",
            { className: "seg-group", role: "group", "aria-label": tr("colStatus") },
            [
              ["all", tr("boardAll", { n: (snapshot.tasks || []).length })],
              ["incomplete", tr("boardOpen", { n: (snapshot.summary && snapshot.summary.tasks && snapshot.summary.tasks.incomplete) || 0 })],
              ["completed", tr("boardDone", { n: (snapshot.summary && snapshot.summary.tasks && snapshot.summary.tasks.completed) || 0 })],
            ].map(([val, text]) => el("button", { type: "button", className: "seg-btn", "aria-pressed": state.completionFilter === val ? "true" : "false", onClick: () => { state.completionFilter = val; renderBoard(); } }, text))
          ),
          mkSelect(tr("allStatuses"), state.statusFilter, statusOpts, (v) => { state.statusFilter = v; }),
          mkSelect(tr("allCycles"), state.sprintFilter, sprintOpts, (v) => { state.sprintFilter = v; }),
          mkSelect(tr("allAssignees"), state.assigneeFilter, assigneeOpts, (v) => { state.assigneeFilter = v; }),
          mkSelect(tr("allLabels"), state.labelFilter, labelOpts, (v) => { state.labelFilter = v; })
        ),
        el(
          "div",
          { className: "filter-group" },
          mkSelect(tr("sortNum"), state.sortBy, [{ value: "number", label: tr("sortNum") }, { value: "progress", label: tr("sortProg") }, { value: "updated", label: tr("sortUpd") }], (v) => { state.sortBy = v; }),
          el(
            "div",
            { className: "seg-group", role: "group", "aria-label": tr("viewKanban") },
            el("button", { type: "button", className: "seg-btn", "aria-pressed": state.boardView === "kanban" ? "true" : "false", onClick: () => { state.boardView = "kanban"; renderBoard(); } }, tr("viewKanban")),
            el("button", { type: "button", className: "seg-btn", "aria-pressed": state.boardView === "table" ? "true" : "false", onClick: () => { state.boardView = "table"; renderBoard(); } }, tr("viewList"))
          )
        )
      )
    );

    if (!filtered.length) {
      host.appendChild(
        el(
          "div",
          { className: "empty-state" },
          el("div", null, (snapshot.tasks || []).length ? tr("emptyFilteredIssues") : tr("emptyRepoIssues")),
          !(snapshot.tasks || []).length && !state.sampleMode
            ? el("button", { type: "button", className: "btn btn-sm", onClick: () => toggleSampleMode(true) }, tr("enableSample"))
            : null
        )
      );
      return;
    }

    if (state.boardView === "kanban") {
      const order = p.statusOrder || ["In Progress", "Todo", "Done"];
      const groups = new Map();
      for (const st of order) groups.set(st, []);
      for (const task of filtered) {
        const key = task.boardStatus || "Todo";
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(task);
      }
      const cols = [];
      for (const [st, items] of groups.entries()) {
        if (!items.length && !order.includes(st)) continue;
        cols.push(
          el(
            "section",
            { className: "kanban-col", "aria-label": `${st} (${items.length})` },
            el("div", { className: "kanban-col-head" }, el("span", null, st), el("span", { className: "pill num" }, String(items.length))),
            items.length ? items.map((task) => buildTaskCard(task)) : el("div", { className: "card-sub", style: { padding: "0.75rem 0.25rem", textAlign: "center" } }, tr("emptyCol"))
          )
        );
      }
      host.appendChild(el("div", { className: "kanban-grid" }, ...cols));
    } else {
      const tableStyle = {
        "--label-2": JSON.stringify(tr("colStatus")),
        "--label-3": JSON.stringify(tr("colProgress")),
        "--label-4": JSON.stringify(tr("colCycle")),
        "--label-5": JSON.stringify(tr("colAcSub")),
        "--label-6": JSON.stringify(tr("colPrLocal")),
        "--label-7": JSON.stringify(tr("colAssignee")),
      };
      host.appendChild(
        el(
          "div",
          { className: "table-wrapper", tabindex: "0", role: "region", "aria-labelledby": "tasks-table-cap" },
          el(
            "table",
            { className: "data-table", style: tableStyle },
            el("caption", { id: "tasks-table-cap" }, tr("tasksCap", { n: filtered.length, o: filtered.length - doneCnt, d: doneCnt })),
            el("thead", null, el("tr", null, el("th", { scope: "col" }, tr("colIssue")), el("th", { scope: "col" }, tr("colStatus")), el("th", { scope: "col" }, tr("colProgress")), el("th", { scope: "col" }, tr("colCycle")), el("th", { scope: "col" }, tr("colAcSub")), el("th", { scope: "col" }, tr("colPrLocal")), el("th", { scope: "col" }, tr("colAssignee")))),
            el(
              "tbody",
              null,
              filtered.map((task) =>
                el(
                  "tr",
                  { className: "clickable", onClick: () => openTaskDetail(task) },
                  el("th", { scope: "row" }, el("span", { className: "mono", style: { marginInlineEnd: "0.45rem", color: "var(--text-muted)" } }, `#${task.number}`), task.title),
                  el("td", null, pillForStatus(task.boardStatus, task.completed)),
                  el("td", { style: { minInlineSize: "130px" } }, barRow(progressSourceLabel(task.progressSource), `${task.progressPct}%`, task.progressPct, task.completed ? "bar-fill-ok" : "bar-fill")),
                  el("td", null, task.sprint ? el("span", { className: "pill pill-accent" }, task.sprint) : "—"),
                  el("td", { className: "num" }, `AC ${task.acceptanceCriteria.completed}/${task.acceptanceCriteria.total} · Sub ${task.subIssues.completed}/${task.subIssues.total}`),
                  el("td", null, el("div", { className: "task-card-meta" }, (task.linkedPrs || []).slice(0, 2).map((pr) => el("span", { className: pr.state === "MERGED" ? "pill pill-ok" : "pill pill-info" }, `PR #${pr.number}`)), task.worktree ? el("span", { className: "pill pill-violet" }, "WT") : null)),
                  el("td", null, (task.assignees || []).map((a) => `@${a}`).join(", ") || "—")
                )
              )
            )
          )
        )
      );
    }
  }

  /* ---- Tab 4: Specs, Roadmap & Wayfinder ---- */
  function renderSpecs() {
    const host = document.getElementById("panel-specs-inner");
    if (!host) return;
    clearNode(host);

    const specs = snapshot.specs || {};
    const reqs = specs.requirements || [];
    const roadmap = snapshot.roadmap || {};
    const wf = snapshot.wayfinder || { maps: [], tickets: [] };
    const q = state.search.trim().toLowerCase();

    if (roadmap.phases && roadmap.phases.length) {
      host.appendChild(
        el(
          "div",
          { className: "card" },
          el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("roadmapTitle")), el("div", { className: "card-sub mono" }, roadmap.file || "")), el("span", { className: "pill pill-ok num" }, `${roadmap.completed}/${roadmap.total} (${formatPct(roadmap.pct)})`)),
          el(
            "div",
            { className: "milestone-track" },
            roadmap.phases.map((ph, idx) =>
              el(
                "div",
                { className: `milestone-node ${(ph.pct || 0) >= 100 ? "milestone-node-done" : ""}` },
                el("div", { className: "row-between" }, el("span", { className: (ph.pct || 0) >= 100 ? "pill pill-ok" : "pill pill-accent" }, `M${idx + 1}`), el("strong", { className: "mono num" }, formatPct(ph.pct || 0))),
                el("div", { style: { fontWeight: "600", fontSize: "0.84rem" } }, ph.name),
                barRow(tr("roadmapItems", { c: ph.completed, t: ph.total }), formatPct(ph.pct || 0), ph.pct || 0, (ph.pct || 0) >= 100 ? "bar-fill-ok" : "bar-fill")
              )
            )
          ),
          el(
            "div",
            { className: "stack" },
            roadmap.phases.map((ph) =>
              el(
                "details",
                { open: (ph.pct || 0) < 100 },
                el("summary", { style: { cursor: "pointer", fontSize: "0.82rem", fontWeight: "600", paddingBlock: "0.25rem" } }, `${ph.name} (${ph.completed}/${ph.total})`),
                el(
                  "ul",
                  { className: "checklist", style: { marginBlockStart: "0.4rem" } },
                  ph.items.filter((it) => !q || it.title.toLowerCase().includes(q)).map((it) =>
                    el("li", { className: "check-item" }, el("span", { className: `check-box ${it.done ? "done" : ""}`, "aria-hidden": "true" }, it.done ? "✓" : ""), el("span", { className: `check-text ${it.done ? "done" : ""}`, style: { flex: "1" } }, it.title), it.tag ? el("span", { className: "pill pill-warn" }, it.tag) : null)
                  )
                )
              )
            )
          )
        )
      );
    }

    const filteredReqs = reqs.filter((r) => {
      if (state.specFilter === "completed" && r.status !== "completed") return false;
      if (state.specFilter === "incomplete" && r.status === "completed") return false;
      if (q && !`${r.id} ${r.title} ${r.path} ${r.area}`.toLowerCase().includes(q)) return false;
      return true;
    });

    host.appendChild(
      el(
        "div",
        { className: "card stack" },
        el(
          "div",
          { className: "card-header" },
          el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("specsTitle", { n: reqs.length })), el("div", { className: "card-sub mono" }, specs.requirementDir || tr("specsNotCfg"))),
          el(
            "div",
            { className: "seg-group", role: "group", "aria-label": tr("colStatus") },
            [["all", tr("filterAll")], ["incomplete", tr("specsOpen")], ["completed", tr("specsDone")]].map(([val, lbl]) => el("button", { type: "button", className: "seg-btn", "aria-pressed": state.specFilter === val ? "true" : "false", onClick: () => { state.specFilter = val; renderSpecs(); } }, lbl))
          )
        ),
        filteredReqs.length
          ? el(
              "div",
              { className: "table-wrapper", tabindex: "0", role: "region", "aria-labelledby": "specs-table-cap" },
              el(
                "table",
                {
                  className: "data-table",
                  style: {
                    "--label-2": JSON.stringify(tr("colArea")),
                    "--label-3": JSON.stringify(tr("colStatus")),
                    "--label-4": JSON.stringify(tr("colAcProg")),
                    "--label-5": JSON.stringify(tr("colIssue")),
                    "--label-6": JSON.stringify(tr("colSizeDesign")),
                  },
                },
                el("caption", { id: "specs-table-cap" }, tr("specsCap", { dir: specs.requirementDir || "" })),
                el("thead", null, el("tr", null, el("th", { scope: "col" }, tr("colSpec")), el("th", { scope: "col" }, tr("colArea")), el("th", { scope: "col" }, tr("colStatus")), el("th", { scope: "col" }, tr("colAcProg")), el("th", { scope: "col" }, tr("colIssue")), el("th", { scope: "col" }, tr("colSizeDesign")))),
                el(
                  "tbody",
                  null,
                  filteredReqs.map((r) =>
                    el(
                      "tr",
                      { className: "clickable", onClick: () => openSpecDetail(r) },
                      el("th", { scope: "row" }, el("div", null, el("span", { className: "pill pill-violet", style: { marginInlineEnd: "0.4rem" } }, r.id), r.title), el("div", { className: "card-sub mono" }, r.path)),
                      el("td", null, r.area),
                      el("td", null, r.status === "completed" ? el("span", { className: "pill pill-ok" }, tr("specsDone")) : r.status === "in_progress" ? el("span", { className: "pill pill-warn" }, tr("inProgress")) : el("span", { className: "pill" }, tr("planned"))),
                      el("td", { style: { minInlineSize: "125px" } }, r.acceptanceCriteria.total > 0 ? barRow(`${r.acceptanceCriteria.completed}/${r.acceptanceCriteria.total}`, formatPct(r.acceptanceCriteria.pct), r.acceptanceCriteria.pct, "bar-fill-violet") : "—"),
                      el("td", null, r.linkedIssue ? el("span", null, safeLink(`#${r.linkedIssue.number}`, r.linkedIssue.url)) : r.issue ? el("span", { className: "mono" }, `#${r.issue}`) : "—"),
                      el("td", null, el("div", { className: "task-card-meta" }, el("span", { className: r.overMaxLines ? "pill pill-danger" : "pill" }, `${r.lines}/${r.maxLines}L`), r.design ? el("span", { className: r.design.exists ? "pill pill-ok" : "pill pill-danger" }, r.design.exists ? "Design" : tr("missing")) : null))
                    )
                  )
                )
              )
            )
          : el("div", { className: "empty-state" }, el("div", null, tr("specsEmpty")))
      )
    );

    const wfTotal = wf.maps.reduce((a, m) => a + m.decisionsCount + m.fogCount + m.outOfScopeCount, 0);
    const wfSlices = wfTotal > 0
      ? [
          { name: tr("wfDecided"), count: wf.maps.reduce((a, m) => a + m.decisionsCount, 0), pct: Math.round((wf.maps.reduce((a, m) => a + m.decisionsCount, 0) / wfTotal) * 100), tone: "ok" },
          { name: tr("wfFog"), count: wf.maps.reduce((a, m) => a + m.fogCount, 0), pct: Math.round((wf.maps.reduce((a, m) => a + m.fogCount, 0) / wfTotal) * 100), tone: "violet" },
          { name: tr("wfOos"), count: wf.maps.reduce((a, m) => a + m.outOfScopeCount, 0), pct: Math.round((wf.maps.reduce((a, m) => a + m.outOfScopeCount, 0) / wfTotal) * 100), tone: "warn" },
        ].filter((x) => x.count > 0)
      : [];

    const wfCard = el(
      "div",
      { className: "card stack" },
      el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("wfTitle"))),
      wfSlices.length ? buildDonutChart(wfSlices, wfTotal, tr("wfNodes"), tr("wfTitle")) : null,
      wf.maps.length ? el("div", { className: "stack" }, wf.maps.map((m) => el("div", { className: "note-box" }, el("div", { className: "row-between" }, safeLink(`#${m.number} ${m.title}`, m.url), el("span", { className: "pill pill-violet" }, `${m.decisionsCount} ${tr("wfDecided")} · ${m.fogCount} ${tr("wfFog")}`)), m.destination ? el("div", { className: "card-sub", style: { marginBlockStart: "0.3rem" } }, m.destination) : null))) : el("div", { className: "card-sub" }, tr("wfEmpty"))
    );

    const adrCard = el(
      "div",
      { className: "card stack" },
      el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("adrTitle", { n: (specs.adrs || []).length }))),
      (specs.adrs || []).length ? el("div", { className: "stack" }, specs.adrs.map((adr) => el("div", { className: "check-item row-between" }, el("div", null, el("div", null, adr.title), el("div", { className: "card-sub mono" }, adr.path)), el("span", { className: "pill pill-ok" }, adr.status)))) : el("div", { className: "card-sub" }, tr("adrEmpty"))
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col two-col-even" }, wfCard, adrCard)));
  }

  /* ---- Tab 5: Workspace, Autopilot, Trails & Evidence ---- */
  function renderWorkspace() {
    const host = document.getElementById("panel-workspace-inner");
    if (!host) return;
    clearNode(host);

    const ws = snapshot.workspace || {};
    const worktrees = ws.worktrees || [];
    const removableCount = worktrees.filter((w) => w.status === "REMOVABLE").length;
    const runs = ws.autopilotRuns || [];
    const trails = ws.standaloneTrails || [];
    const ev = ws.evidence || {};

    const sweepAction = runtime.mode === "live"
      ? el("button", { type: "button", className: "btn btn-sm btn-primary", disabled: removableCount === 0 || state.busy, onClick: openSweepDialog }, tr("sweepBtn", { n: removableCount }))
      : el("button", { type: "button", className: "btn btn-sm", onClick: () => copyCommand("qstack worktree sweep --apply", "CLI") }, tr("copySweepCli"));

    host.appendChild(
      el(
        "div",
        { className: "card stack" },
        el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("wtTitle", { n: worktrees.length })), el("div", { className: "card-sub" }, tr("wtSub"))), sweepAction),
        worktrees.length
          ? el(
              "div",
              { className: "table-wrapper", tabindex: "0", role: "region", "aria-labelledby": "wt-table-cap" },
              el(
                "table",
                {
                  className: "data-table",
                  style: {
                    "--label-2": JSON.stringify(tr("colStatus")),
                    "--label-3": JSON.stringify(tr("colIssue")),
                    "--label-4": JSON.stringify(tr("colMerged")),
                    "--label-5": JSON.stringify(tr("colDirtyAhead")),
                    "--label-6": JSON.stringify(tr("colNotes")),
                  },
                },
                el("caption", { id: "wt-table-cap" }, tr("wtCap")),
                el("thead", null, el("tr", null, el("th", { scope: "col" }, tr("colBranchPath")), el("th", { scope: "col" }, tr("colStatus")), el("th", { scope: "col" }, tr("colIssue")), el("th", { scope: "col" }, tr("colMerged")), el("th", { scope: "col" }, tr("colDirtyAhead")), el("th", { scope: "col" }, tr("colNotes")))),
                el("tbody", null, worktrees.map((w) => el("tr", null, el("th", { scope: "row" }, el("div", { className: "mono" }, w.label), el("div", { className: "card-sub mono" }, w.path)), el("td", null, pillForWorktreeStatus(w.status)), el("td", null, w.issueNumber ? el("span", { className: "pill pill-accent" }, `#${w.issueNumber}`) : "—"), el("td", null, w.merged ? el("span", { className: "pill pill-ok" }, "Yes") : "No"), el("td", { className: "mono num" }, `dirty=${w.dirty} · ahead=${w.ahead === null || w.ahead === undefined ? "?" : w.ahead}`), el("td", null, (w.reasons || []).join("; ") || tr("safeToRemove")))))
              )
            )
          : el("div", { className: "empty-state" }, tr("wtEmpty"))
      )
    );

    host.appendChild(
      el(
        "div",
        { className: "card stack" },
        el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("apTitle", { n: runs.length }))),
        runs.length
          ? el(
              "div",
              { className: "stack" },
              runs.map((r) => {
                const c = r.counters || {};
                const lim = r.limits || {};
                return el(
                  "div",
                  { className: "card", style: { background: "var(--surface-subtle)", boxShadow: "none" } },
                  el("div", { className: "row-between" }, el("div", null, el("strong", { className: "mono" }, r.id), r.issue ? el("span", { className: "pill pill-accent", style: { marginInlineStart: "0.45rem" } }, `#${r.issue}`) : null), el("div", { className: "task-card-meta" }, pillForAutopilotStatus(r.status), r.trailOk === true ? el("span", { className: "pill pill-ok" }, `Trail OK (${r.trailTotalRows})`) : r.trailOk === false ? el("span", { className: "pill pill-danger" }, "Trail Check Failed") : null)),
                  el("div", { style: { marginBlock: "0.4rem", fontWeight: "600", fontSize: "0.86rem" } }, r.goal),
                  el("div", { className: "card-sub", style: { marginBlockEnd: "0.55rem" } }, `Exit Predicate: ${r.predicate}`),
                  el("div", { className: "two-col two-col-even" }, barRow(tr("apIterations"), `${c.iterations || 0}/${lim.maxIterations || 0}`, r.iterPct, "bar-fill"), barRow(tr("apBudget"), `${r.elapsedMinutes || 0}m / ${lim.budgetMinutes || 0}m`, r.budgetPct, r.budgetPct >= 85 ? "bar-fill-warn" : "bar-fill-info")),
                  r.trailRows && r.trailRows.length
                    ? el(
                        "details",
                        { style: { marginBlockStart: "0.6rem" } },
                        el("summary", { style: { cursor: "pointer", fontSize: "0.8rem", fontWeight: "600" } }, tr("apInspectTrail", { n: r.trailRows.length })),
                        el(
                          "div",
                          { className: "table-wrapper", tabindex: "0", role: "region", "aria-label": `${r.id} trail`, style: { marginBlockStart: "0.45rem" } },
                          el("table", { className: "data-table", style: { "--label-2": JSON.stringify(tr("colPhase")), "--label-3": JSON.stringify(tr("colDecision")), "--label-4": JSON.stringify(tr("colEvidence")), "--label-5": JSON.stringify(tr("colResult")) } }, el("thead", null, el("tr", null, el("th", null, tr("colTime")), el("th", null, tr("colPhase")), el("th", null, tr("colDecision")), el("th", null, tr("colEvidence")), el("th", null, tr("colResult")))), el("tbody", null, r.trailRows.map((row) => el("tr", null, el("th", { className: "mono" }, formatTime(row.ts)), el("td", null, el("span", { className: "pill" }, row.phase)), el("td", null, row.decision), el("td", { className: "mono" }, row.evidence), el("td", null, row.result)))))
                        )
                      )
                    : null
                );
              })
            )
          : el("div", { className: "empty-state" }, el("div", null, tr("apEmptyPre"), el("code", null, "qstack autopilot start"), tr("apEmptyPost")))
      )
    );

    const hc = ev.headCheck;
    const headBadges = [];
    if (hc) {
      headBadges.push(el("span", { className: hc.ok ? "pill pill-ok" : "pill pill-danger" }, hc.ok ? tr("evVerified", { s: hc.sha.slice(0, 8) }) : tr("evMissing", { s: hc.sha.slice(0, 8) })));
      for (const k of hc.required || []) {
        const matched = (hc.matchedBy || {})[k];
        const failed = (hc.failed || []).includes(k);
        const missing = (hc.missing || []).includes(k);
        headBadges.push(el("span", { className: missing || failed ? "pill pill-danger" : "pill pill-ok" }, missing ? `${k}: missing` : failed ? `${k}: failed` : `${k}: ${matched}`));
      }
    }

    host.appendChild(
      el(
        "div",
        { className: "card stack" },
        el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("evTitle", { n: ev.total || 0 })), el("div", { className: "task-card-meta" }, headBadges)),
        (ev.recent || []).length
          ? el(
              "div",
              { className: "table-wrapper", tabindex: "0", role: "region", "aria-labelledby": "ev-table-cap" },
              el("table", { className: "data-table", style: { "--label-2": JSON.stringify(tr("colCommit")), "--label-3": JSON.stringify(tr("colKind")), "--label-4": JSON.stringify(tr("colStatus")), "--label-5": JSON.stringify(tr("colSummary")) } }, el("caption", { id: "ev-table-cap" }, tr("evCap")), el("thead", null, el("tr", null, el("th", null, tr("colTime")), el("th", null, tr("colCommit")), el("th", null, tr("colKind")), el("th", null, tr("colStatus")), el("th", null, tr("colSummary")))), el("tbody", null, ev.recent.slice(0, 25).map((rec) => el("tr", null, el("th", { className: "mono" }, formatTime(rec.ts)), el("td", { className: "mono" }, String(rec.sha || "").slice(0, 10)), el("td", null, el("span", { className: "pill" }, rec.kind)), el("td", null, el("span", { className: rec.status === "pass" ? "pill pill-ok" : "pill pill-danger" }, rec.status)), el("td", null, rec.summary)))))
            )
          : el("div", { className: "empty-state" }, el("div", null, tr("evEmptyPre"), el("code", null, "qstack evidence record --kind test|review ..."), tr("evEmptyPost")))
      )
    );

    if (trails.length) {
      host.appendChild(
        el("div", { className: "card stack" }, el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("standaloneTrailsTitle", { n: trails.length }))), trails.map((item) => el("div", { className: "check-item row-between" }, el("div", null, el("strong", null, item.label), el("div", { className: "card-sub mono" }, item.path)), el("span", { className: item.ok ? "pill pill-ok" : "pill pill-warn" }, `${item.totalRows} rows`))))
      );
    }
  }

  /* ---- Tab 6: Delivery Metrics ---- */
  function renderMetrics() {
    const host = document.getElementById("panel-metrics-inner");
    if (!host) return;
    clearNode(host);

    const m = snapshot.metrics || {};
    const st = m.stats || {};
    const mw = st.mergeWatch || {};
    const ev = st.evidence || {};
    const ap = st.autopilot || {};
    const trStat = st.trials || {};

    host.appendChild(
      el(
        "section",
        { className: "metrics-strip-wrap" },
        el(
          "div",
          { className: "metrics-strip" },
          el("div", { className: "metric-cell" }, el("div", { className: "metric-label" }, tr("eventsTitle", { d: st.days || 30 })), el("div", { className: "metric-value" }, String(st.totalEvents || 0)), el("div", { className: "metric-sub mono" }, st.repo || "all")),
          el("div", { className: "metric-cell" }, el("div", { className: "metric-label" }, tr("doneStarted")), el("div", { className: "metric-value" }, `${(st.tasks && st.tasks.completed) || 0} / ${(st.tasks && st.tasks.started) || 0}`), el("div", { className: "metric-sub" }, tr("boardSyncs", { n: (st.boardSync && st.boardSync.synced) || 0 }))),
          el("div", { className: "metric-cell" }, el("div", { className: "metric-label" }, tr("mergeWatch")), el("div", { className: "metric-value" }, `${mw.merged || 0}`), el("div", { className: "metric-sub" }, tr("heldFailed", { h: mw.held || 0, f: mw.failed || 0 }))),
          el("div", { className: "metric-cell" }, el("div", { className: "metric-label" }, tr("apDone")), el("div", { className: "metric-value" }, `${ap.completed || 0}`), el("div", { className: "metric-sub" }, tr("ticksBreakers", { t: ap.ticks || 0, b: ap.breakers || 0 }))),
          el("div", { className: "metric-cell" }, el("div", { className: "metric-label" }, "Arena / Swarm"), el("div", { className: "metric-value" }, String(trStat.total || 0)), el("div", { className: "metric-sub" }, Object.entries(trStat.bySkill || {}).map(([k, v]) => `${k}=${v}`).join(", ") || tr("noTrials")))
        )
      )
    );

    const chartCard = el(
      "div",
      { className: "card" },
      el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("dailyTitle")), el("div", { className: "card-sub" }, tr("dailySub")))),
      buildDailyChart(m.dailyActivity)
    );

    const mwTot = (mw.merged || 0) + (mw.held || 0) + (mw.failed || 0);
    const mwSlices = mwTot > 0
      ? [
          { name: "Merged", count: mw.merged || 0, pct: Math.round(((mw.merged || 0) / mwTot) * 100), tone: "ok" },
          { name: "Held", count: mw.held || 0, pct: Math.round(((mw.held || 0) / mwTot) * 100), tone: "warn" },
          { name: "Failed", count: mw.failed || 0, pct: Math.round(((mw.failed || 0) / mwTot) * 100), tone: "danger" },
        ].filter((x) => x.count > 0)
      : [];

    const reasons = mw.topReasons || [];
    const reasonsCard = el(
      "div",
      { className: "card stack" },
      el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("mwHoldTitle"))),
      mwSlices.length ? buildDonutChart(mwSlices, mwTot, tr("mwChecks"), tr("mwHoldTitle")) : null,
      reasons.length
        ? el("div", { className: "stack" }, reasons.map(([reason, count]) => barRow(reason, `${count}x`, Math.min(100, Math.round((count / Math.max(1, mw.total || count)) * 100)), "bar-fill-warn")))
        : el("div", { className: "card-sub" }, tr("noHolds")),
      Object.keys(ev.byKind || {}).length ? el("div", { className: "task-card-meta" }, Object.entries(ev.byKind).map(([k, v]) => el("span", { className: "pill" }, `${k}: ${v}`))) : null
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col" }, chartCard, reasonsCard)));

    const recentEv = m.recentEvents || [];
    host.appendChild(
      el(
        "div",
        { className: "card stack" },
        el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("recentEvTitle", { n: recentEv.length }))),
        recentEv.length
          ? el("div", { className: "table-wrapper", tabindex: "0", role: "region", "aria-labelledby": "events-table-cap" }, el("table", { className: "data-table", style: { "--label-2": JSON.stringify(tr("colEvent")), "--label-3": JSON.stringify(tr("colPayload")) } }, el("caption", { id: "events-table-cap" }, tr("recentEvCap")), el("thead", null, el("tr", null, el("th", null, tr("colTime")), el("th", null, tr("colEvent")), el("th", null, tr("colPayload")))), el("tbody", null, recentEv.map((e) => el("tr", null, el("th", { className: "mono" }, formatTime(e.ts)), el("td", null, el("span", { className: "pill" }, e.event)), el("td", { className: "mono" }, JSON.stringify(e.data || {})))))))
          : el("div", { className: "empty-state" }, tr("recentEvEmpty"))
      )
    );
  }

  function renderAll() {
    renderChrome();
    renderOverview();
    renderTimeline();
    renderBoard();
    renderSpecs();
    renderWorkspace();
    renderMetrics();
  }

  function initControls() {
    const searchInput = document.getElementById("global-search");
    if (searchInput) {
      searchInput.addEventListener("input", (e) => {
        state.search = e.target.value || "";
        renderTimeline();
        renderBoard();
        renderSpecs();
      });
      document.addEventListener("keydown", (e) => {
        const isMetaK = (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k";
        const isSlash = e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test((document.activeElement && document.activeElement.tagName) || "");
        if ((isMetaK || isSlash) && !document.querySelector("dialog[open]")) {
          e.preventDefault();
          searchInput.focus();
          searchInput.select();
        }
      });
    }

    const refreshBtn = document.getElementById("refresh-btn");
    if (refreshBtn) refreshBtn.addEventListener("click", () => refreshLive(false));

    const exportBtn = document.getElementById("export-btn");
    if (exportBtn) exportBtn.addEventListener("click", exportStaticHtml);

    const sampleBtn = document.getElementById("sample-toggle-btn");
    if (sampleBtn) sampleBtn.addEventListener("click", () => toggleSampleMode());

    const langBtn = document.getElementById("lang-toggle-btn");
    if (langBtn) langBtn.addEventListener("click", () => setLanguage(state.lang === "en" ? "zh" : "en", false));

    const warnBtn = document.getElementById("warnings-btn");
    if (warnBtn) warnBtn.addEventListener("click", openWarningsInspector);
  }

  initThemeToggle();
  initDialogFallbacks();
  initTabs();
  initControls();
  renderAll();
})();
"""


def _svg_icon(path_markup, cls="icon"):
    return f'<svg class="{cls}" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{path_markup}</svg>'


NAV_ICONS = {
    "overview": _svg_icon('<rect x="2" y="2" width="5" height="5" rx="1.2"/><rect x="9" y="2" width="5" height="5" rx="1.2"/><rect x="2" y="9" width="5" height="5" rx="1.2"/><rect x="9" y="9" width="5" height="5" rx="1.2"/>'),
    "timeline": _svg_icon('<path d="M2 4h7M5 8h8M3 12h6"/><circle cx="11.5" cy="4" r="1.2" fill="currentColor" stroke="none"/><circle cx="11.5" cy="12" r="1.2" fill="currentColor" stroke="none"/>'),
    "board": _svg_icon('<rect x="2" y="2.5" width="3.2" height="11" rx="0.9"/><rect x="6.4" y="2.5" width="3.2" height="8" rx="0.9"/><rect x="10.8" y="2.5" width="3.2" height="9.5" rx="0.9"/>'),
    "specs": _svg_icon('<path d="M4 2.5h5.5L13 6v7.5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1Z"/><path d="M9.5 2.5V6H13M5.5 9h5M5.5 11.5h3.5"/>'),
    "workspace": _svg_icon('<circle cx="4.5" cy="4" r="1.7"/><circle cx="11.5" cy="4" r="1.7"/><circle cx="4.5" cy="12" r="1.7"/><path d="M4.5 5.7v4.6M11.5 5.7c0 2.6-2 3.3-7 3.3"/>'),
    "metrics": _svg_icon('<path d="M2.5 13V9.5M6.2 13V6M9.8 13V8M13.5 13V3.5"/>'),
}


def build_csp_header(nonce):
    """Build strict HTTP Content-Security-Policy header for live local server HTML responses."""
    return "; ".join([
        "default-src 'self'",
        f"script-src 'nonce-{nonce}' 'strict-dynamic'",
        "style-src 'unsafe-inline'",
        "img-src 'self' data:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
        "require-trusted-types-for 'script'",
    ])


def render_dashboard_html(snapshot, live=False, csrf_token=None, csp_nonce=None):
    """Render the complete single-file HTML dashboard page (defaults to English, with EN/ZH toggle)."""
    project = snapshot.get("project") or {}
    title = html.escape(str(project.get("title") or "qstack"))
    sections = list(project.get("sections") or ["overview", "timeline", "board", "specs", "workspace", "metrics"])
    first_tab = sections[0] if sections else "overview"

    runtime_cfg = {
        "mode": "live" if live else "static",
        "token": csrf_token if live else None,
    }

    data_json = _safe_json_for_script(snapshot)
    runtime_json = _safe_json_for_script(runtime_cfg)

    nonce_attr = f' nonce="{html.escape(csp_nonce, quote=True)}"' if (live and csp_nonce) else ""
    meta_csp = ""
    if not live:
        h_fouc = _csp_sha256(FOUC_SCRIPT)
        h_main = _csp_sha256(DASHBOARD_JS)
        csp_val = "; ".join([
            "default-src 'none'",
            f"script-src '{h_fouc}' '{h_main}'",
            "style-src 'unsafe-inline'",
            "img-src data:",
            "connect-src 'none'",
            "object-src 'none'",
            "base-uri 'none'",
            "form-action 'none'",
            "require-trusted-types-for 'script'",
        ])
        csp_attr = csp_val.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")
        meta_csp = f'  <meta http-equiv="Content-Security-Policy" content="{csp_attr}">\n'

    tab_defs = [
        ("overview", "Overview", None),
        ("timeline", "Timeline", "cnt-timeline"),
        ("board", "Board", "cnt-board"),
        ("specs", "Specs", "cnt-specs"),
        ("workspace", "Workspace", "cnt-workspace"),
        ("metrics", "Metrics", "cnt-metrics"),
    ]
    tab_buttons = []
    tab_panels = []
    for tid, label, cnt_id in tab_defs:
        is_first = tid == first_tab
        hidden_tab = " hidden" if tid not in sections else ""
        selected_attr = ' aria-selected="true" focusgroupstart' if is_first else ' aria-selected="false"'
        cnt_html = f'<span class="rail-count" id="{cnt_id}">0</span>' if cnt_id else ""
        tab_buttons.append(
            f'          <button type="button" role="tab" id="tab-{tid}" data-tab="{tid}"{selected_attr}{hidden_tab}>{NAV_ICONS[tid]}<span id="nav-lbl-{tid}">{label}</span>{cnt_html}</button>'
        )
        panel_hidden = "" if is_first else ' hidden="until-found"'
        tab_panels.append(
            f'          <div role="tabpanel" aria-labelledby="tab-{tid}" data-panel="{tid}"{panel_hidden}>\n'
            f'            <div class="panel-inner" id="panel-{tid}-inner"></div>\n'
            f'          </div>'
        )

    icon_search = _svg_icon('<circle cx="7" cy="7" r="4.5"/><path d="m10.5 10.5 3 3"/>')
    icon_refresh = _svg_icon('<path d="M13 8a5 5 0 1 1-1.2-3.2M13 2.5v2.8h-2.8"/>')
    icon_export = _svg_icon('<path d="M8 2.5v7.5M5.2 7.5 8 10.3l2.8-2.8M3 12.8h10"/>')
    icon_sun = _svg_icon('<circle cx="8" cy="8" r="2.8"/><path d="M8 1.8v1.4M8 12.8v1.4M1.8 8h1.4M12.8 8h1.4M3.6 3.6l1 1M11.4 11.4l1 1M12.4 3.6l-1 1M4.6 11.4l-1 1"/>')
    icon_moon = _svg_icon('<path d="M12.8 9.6A5.2 5.2 0 0 1 6.4 3.2 5.4 5.4 0 1 0 12.8 9.6Z"/>')
    icon_spark = _svg_icon('<path d="M8 2.6 13.4 5.5 8 8.4 2.6 5.5 8 2.6ZM2.6 8.4 8 11.3l5.4-2.9M2.6 11.1 8 14l5.4-2.9"/>')
    icon_brand = _svg_icon('<rect x="3" y="3" width="4.2" height="4.2" rx="0.8" fill="currentColor" stroke="none"/><rect x="8.8" y="3" width="4.2" height="4.2" rx="0.8" fill="currentColor" opacity="0.45" stroke="none"/><rect x="3" y="8.8" width="4.2" height="4.2" rx="0.8" fill="currentColor" opacity="0.45" stroke="none"/><rect x="8.8" y="8.8" width="4.2" height="4.2" rx="0.8" fill="currentColor" stroke="none"/>')
    icon_globe = _svg_icon('<circle cx="8" cy="8" r="5.6"/><path d="M2.6 8h10.8M8 2.4c1.6 1.6 2.4 3.5 2.4 5.6S9.6 12 8 13.6C6.4 12 5.6 10.1 5.6 8S6.4 4 8 2.4Z"/>')
    icon_warn = _svg_icon('<path d="M8 2.3 14 13H2L8 2.3ZM8 6.4v2.8M8 11.2h.01"/>')
    icon_close = _svg_icon('<path d="m4 4 8 8M12 4l-8 8"/>')

    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '  <meta name="color-scheme" content="light dark">\n'
        f"{meta_csp}"
        f"  <script{nonce_attr}>{FOUC_SCRIPT}</script>\n"
        f"  <title>{title} · Project Progress</title>\n"
        f"  <style>{DASHBOARD_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        '  <div class="app-shell">\n'
        '    <aside class="sidebar" aria-label="Workspace navigation">\n'
        '      <div class="workspace-id">\n'
        f'        <div class="workspace-mark" aria-hidden="true">{icon_brand}</div>\n'
        '        <div class="workspace-titles">\n'
        f'          <div class="workspace-name" id="workspace-name">{title}</div>\n'
        '          <div class="workspace-slug mono" id="workspace-slug"></div>\n'
        '        </div>\n'
        '      </div>\n'
        '      <div>\n'
        '        <div class="rail-section-label" id="rail-views-label">Views</div>\n'
        '        <div class="rail-nav" id="main-tablist" role="tablist" focusgroup="tablist nomemory" aria-label="Project views">\n'
        + "\n".join(tab_buttons)
        + "\n        </div>\n"
        '      </div>\n'
        '      <div class="rail-spacer"></div>\n'
        '      <div class="rail-pulse" id="rail-pulse"></div>\n'
        '      <div class="rail-footer">\n'
        f'        <button type="button" id="sample-toggle-btn" class="rail-btn" aria-pressed="false">{icon_spark}<span class="btn-lbl">Sample Preview</span></button>\n'
        f'        <button type="button" id="lang-toggle-btn" class="rail-btn">{icon_globe}<span class="btn-lbl">Language</span><span class="rail-btn-tag">EN / 中</span></button>\n'
        '        <button type="button" id="theme-toggle-btn" class="rail-btn">\n'
        f'          <span class="theme-icon-light">{icon_sun}<span id="theme-lbl-light">Light Theme</span></span>\n'
        f'          <span class="theme-icon-dark">{icon_moon}<span id="theme-lbl-dark">Dark Theme</span></span>\n'
        '        </button>\n'
        '      </div>\n'
        '    </aside>\n'
        '    <div class="workspace-main">\n'
        '      <header class="topbar">\n'
        '        <div class="topbar-left">\n'
        '          <h1 class="view-heading" id="view-heading">Overview</h1>\n'
        '          <span class="topbar-sep" aria-hidden="true">/</span>\n'
        '          <span class="pill" id="mode-pill">Loading</span>\n'
        '          <span class="pill pill-accent" id="sprint-pill" hidden></span>\n'
        '        </div>\n'
        '        <div class="topbar-right">\n'
        '          <div class="search-wrap">\n'
        f'            {icon_search}\n'
        '            <input type="search" id="global-search" class="search-input" placeholder="Search issues, specs... (⌘K)" aria-label="Global search">\n'
        '          </div>\n'
        f'          <button type="button" id="warnings-btn" class="btn btn-sm warn-trigger" hidden>{icon_warn}<span class="btn-lbl">Notices</span></button>\n'
        f'          <button type="button" id="refresh-btn" class="btn btn-sm">{icon_refresh}<span class="btn-lbl">Refresh</span></button>\n'
        f'          <button type="button" id="export-btn" class="btn btn-sm btn-primary">{icon_export}<span class="btn-lbl">Export HTML</span></button>\n'
        '        </div>\n'
        '      </header>\n'
        '      <main class="content-canvas">\n'
        '        <div id="sample-banner-host"></div>\n'
        '        <div class="panels-host" id="panels-host">\n'
        + "\n".join(tab_panels)
        + "\n        </div>\n"
        '      </main>\n'
        '    </div>\n'
        '  </div>\n'
        '  <div class="chart-tooltip" id="chart-tooltip" role="tooltip" hidden></div>\n'
        '  <dialog id="detail-dialog" class="inspector-drawer" closedby="any" aria-labelledby="detail-title">\n'
        '    <div class="dialog-head">\n'
        '      <div>\n'
        '        <h1 id="detail-title"></h1>\n'
        '        <div id="detail-subtitle"></div>\n'
        '      </div>\n'
        f'      <form method="dialog"><button type="submit" class="btn btn-ghost btn-sm" aria-label="Close inspector">{icon_close}</button></form>\n'
        '    </div>\n'
        '    <div class="dialog-body" id="detail-body"></div>\n'
        '    <div class="dialog-foot" id="detail-foot"></div>\n'
        '  </dialog>\n'
        '  <dialog id="sweep-dialog" aria-labelledby="sweep-title">\n'
        '    <div class="dialog-head">\n'
        '      <h1 id="sweep-title">Sweep removable worktrees?</h1>\n'
        '    </div>\n'
        '    <div class="dialog-body">\n'
        '      <p id="sweep-desc" style="margin:0;font-size:0.84rem;color:var(--text-secondary)">Only merged, clean, non-Desktop-App <code>REMOVABLE</code> worktrees with zero non-regenerable leftovers will be removed (equivalent to <code>qstack worktree sweep --apply</code>):</p>\n'
        '      <ul class="checklist" id="sweep-dialog-list"></ul>\n'
        '    </div>\n'
        '    <form method="dialog" class="dialog-foot">\n'
        '      <button type="submit" value="cancel" id="sweep-cancel-btn" class="btn" autofocus>Cancel</button>\n'
        '      <button type="submit" value="confirm" id="sweep-confirm-btn" class="btn btn-danger">Sweep Worktrees</button>\n'
        '    </form>\n'
        '  </dialog>\n'
        '  <div class="toast-region" id="toast-region" role="region" aria-label="Notifications"></div>\n'
        '  <p class="sr-only">Status notifications</p>\n'
        '  <div id="sr-announce" class="sr-only" aria-live="polite"></div>\n'
        f'  <script type="application/json" id="qstack-dashboard-data">{data_json}</script>\n'
        f'  <script type="application/json" id="qstack-runtime-config">{runtime_json}</script>\n'
        f'  <script{nonce_attr}>{DASHBOARD_JS}</script>\n'
        "</body>\n"
        "</html>\n"
    )
