"""Self-contained aesthetics-first HTML/CSS/JS renderer for `qstack dashboard`.

Produces a zero-dependency, single-file HTML project management studio with interactive
vector SVG charts (Concentric Multi-Ring Progress Gauge, Sprint Burndown/Burnup Area Chart,
Interactive Gantt Timeline, Status & Merge Donut Charts, Delivery Pipeline Funnel, Weekly
Velocity & Trend Chart, Team Workload & Area/Label Breakdown, and 12-Week Activity Heatmap).

Works identically in:
  1. Live local server mode (`qstack dashboard` / `serve`) with per-request CSP nonce
     and session CSRF token for safe local actions.
  2. Static snapshot export mode (`qstack dashboard build`) with SHA-256 script CSP hashes
     and embedded JSON data, runnable directly via `file://` or static hosting.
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

  /* Refined editorial palette (light porcelain / obsidian night) */
  --bg: light-dark(#f4f6fb, #090d16);
  --surface: light-dark(#ffffff, #111827);
  --surface-elevated: light-dark(#ffffff, #161f33);
  --surface-2: light-dark(#eef2f8, #192235);
  --surface-hover: light-dark(#edf1ff, #1f2b44);
  --border: light-dark(#dfe5f0, #233049);
  --border-strong: light-dark(#c5d0e3, #35476a);
  --text: light-dark(#0f172a, #f1f5f9);
  --text-muted: light-dark(#475569, #94a3b8);
  --text-faint: light-dark(#64748b, #64748b);

  --accent: light-dark(#4f46e5, #818cf8);
  --accent-2: light-dark(#7c3aed, #a78bfa);
  --accent-soft: light-dark(#eef2ff, #232852);
  --accent-text: light-dark(#3730a3, #c7d2fe);

  --ok: light-dark(#059669, #34d399);
  --ok-soft: light-dark(#ecfdf5, #0e2e25);
  --warn: light-dark(#d97706, #fbbf24);
  --warn-soft: light-dark(#fffbeb, #33250e);
  --info: light-dark(#0284c7, #38bdf8);
  --info-soft: light-dark(#f0f9ff, #0e2638);
  --danger: light-dark(#dc2626, #f87171);
  --danger-soft: light-dark(#fef2f2, #38151a);
  --violet: light-dark(#7c3aed, #a78bfa);
  --violet-soft: light-dark(#f5f3ff, #281b45);
  --teal: light-dark(#0d9488, #2dd4bf);

  /* Heatmap intensity tokens */
  --heat-0: light-dark(#e9eef6, #182133);
  --heat-1: light-dark(#c7d2fe, #273266);
  --heat-2: light-dark(#818cf8, #4349a8);
  --heat-3: light-dark(#4f46e5, #6d6cf6);
  --heat-4: light-dark(#312e81, #a5b4fc);

  /* Layered realistic soft shadows using valid light-dark() color tokens */
  --sh-a: light-dark(rgba(15, 23, 42, 0.05), rgba(0, 0, 0, 0.42));
  --sh-b: light-dark(rgba(15, 23, 42, 0.1), rgba(0, 0, 0, 0.6));
  --sh-hi: light-dark(rgba(255, 255, 255, 0.85), rgba(255, 255, 255, 0.055));
  --sh-glow: light-dark(rgba(79, 70, 229, 0.16), rgba(129, 140, 248, 0.24));
  --shadow-sm: 0 1px 2px var(--sh-a);
  --shadow-card: 0 1px 2px var(--sh-a), 0 10px 26px -12px var(--sh-b), 0 1px 0 var(--sh-hi) inset;
  --shadow-hover: 0 4px 14px var(--sh-a), 0 16px 34px -10px var(--sh-glow);
  --shadow-md: 0 14px 38px var(--sh-b), 0 2px 8px var(--sh-a);

  --radius-sm: 9px;
  --radius-md: 14px;
  --radius-lg: 18px;
  --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
  --sans: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;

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
  background: var(--bg);
  color: var(--text);
  line-height: 1.5;
  -webkit-font-smoothing: antialiased;
}

body {
  margin: 0;
  min-block-size: 100dvh;
  color: var(--text);
  background-color: var(--bg);
  background-image:
    radial-gradient(ellipse 70% 42% at 12% -6%, color-mix(in oklab, var(--accent) 13%, transparent), transparent 68%),
    radial-gradient(ellipse 58% 38% at 88% -8%, color-mix(in oklab, var(--teal) 11%, transparent), transparent 66%),
    radial-gradient(ellipse 46% 30% at 52% 4%, color-mix(in oklab, var(--violet) 9%, transparent), transparent 64%);
  background-attachment: fixed;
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
  font-size: 0.86em;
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

/* Sticky Glass Header */
.topbar {
  position: sticky;
  inset-block-start: 0;
  z-index: 20;
  background: color-mix(in oklab, var(--surface) 82%, transparent);
  backdrop-filter: blur(16px) saturate(1.3);
  border-block-end: 1px solid var(--border);
}

.topbar-inner {
  max-inline-size: 1440px;
  margin-inline: auto;
  padding: 0.78rem 1.35rem;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem 1rem;
}

.brand {
  display: flex;
  align-items: center;
  gap: 0.8rem;
  min-inline-size: 0;
}

.brand-mark {
  inline-size: 38px;
  block-size: 38px;
  border-radius: 11px;
  background: linear-gradient(135deg var(--in-oklch), var(--accent), var(--accent-2));
  color: #fff;
  display: grid;
  place-items: center;
  font-weight: 800;
  font-size: 1rem;
  letter-spacing: -0.02em;
  flex: none;
  box-shadow: 0 4px 14px color-mix(in oklab, var(--accent) 36%, transparent);
}

.brand-meta {
  min-inline-size: 0;
}

.brand-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.45rem;
}

.brand-title {
  margin: 0;
  font-size: 1.08rem;
  font-weight: 800;
  letter-spacing: -0.02em;
}

.brand-sub {
  font-size: 0.78rem;
  color: var(--text-muted);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.4rem;
}

.toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.5rem;
}

.search-input {
  inline-size: clamp(165px, 21vw, 265px);
  padding: 0.44rem 0.78rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: color-mix(in oklab, var(--surface-2) 85%, transparent);
  font-size: 0.84rem;
  transition: border-color 0.16s, background 0.16s, box-shadow 0.16s;
}
.search-input:focus {
  outline: none;
  border-color: var(--accent);
  background: var(--surface);
  box-shadow: 0 0 0 3px color-mix(in oklab, var(--accent) 22%, transparent);
}

.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.35rem;
  padding: 0.43rem 0.82rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
  font-size: 0.82rem;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
  transition: background 0.15s, border-color 0.15s, transform 0.12s, box-shadow 0.15s;
}
.btn:hover:not(:disabled) {
  background: var(--surface-2);
  border-color: var(--border-strong);
}
.btn:active:not(:disabled) {
  transform: translateY(1px);
}
.btn:disabled {
  opacity: 0.48;
  cursor: not-allowed;
}
.btn-primary {
  background: linear-gradient(135deg var(--in-oklch), var(--accent), var(--accent-2));
  border-color: transparent;
  color: #fff;
  box-shadow: 0 2px 10px color-mix(in oklab, var(--accent) 30%, transparent);
}
.btn-primary:hover:not(:disabled) {
  filter: brightness(1.06);
}
.btn-danger {
  background: var(--danger);
  border-color: var(--danger);
  color: #fff;
}
.btn-danger:hover:not(:disabled) {
  background: color-mix(in oklab, var(--danger) 88%, #000);
}
.btn-ghost {
  background: transparent;
  border-color: transparent;
}
.btn-ghost:hover:not(:disabled) {
  background: var(--surface-2);
}
.btn-sm {
  padding: 0.26rem 0.58rem;
  font-size: 0.76rem;
}

/* Badges & Pills */
.pill {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  padding: 0.16rem 0.56rem;
  border-radius: 999px;
  font-size: 0.72rem;
  font-weight: 600;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text-muted);
  white-space: nowrap;
}
.pill-live {
  background: var(--ok-soft);
  color: var(--ok);
  border-color: color-mix(in oklab, var(--ok) 35%, transparent);
}
.pill-live::before {
  content: "";
  inline-size: 7px;
  block-size: 7px;
  border-radius: 50%;
  background: var(--ok);
  box-shadow: 0 0 0 3px color-mix(in oklab, var(--ok) 25%, transparent);
}
.pill-static {
  background: var(--info-soft);
  color: var(--info);
  border-color: color-mix(in oklab, var(--info) 35%, transparent);
}
.pill-ok {
  background: var(--ok-soft);
  color: var(--ok);
  border-color: color-mix(in oklab, var(--ok) 30%, transparent);
}
.pill-warn {
  background: var(--warn-soft);
  color: var(--warn);
  border-color: color-mix(in oklab, var(--warn) 32%, transparent);
}
.pill-info {
  background: var(--info-soft);
  color: var(--info);
  border-color: color-mix(in oklab, var(--info) 30%, transparent);
}
.pill-danger {
  background: var(--danger-soft);
  color: var(--danger);
  border-color: color-mix(in oklab, var(--danger) 30%, transparent);
}
.pill-violet {
  background: var(--violet-soft);
  color: var(--violet);
  border-color: color-mix(in oklab, var(--violet) 30%, transparent);
}
.pill-accent {
  background: var(--accent-soft);
  color: var(--accent-text);
  border-color: color-mix(in oklab, var(--accent) 30%, transparent);
}

/* Tabs Bar */
.tabs-bar-wrap {
  background: color-mix(in oklab, var(--surface) 78%, transparent);
  backdrop-filter: blur(12px);
  border-block-end: 1px solid var(--border);
}

.tablist {
  max-inline-size: 1440px;
  margin-inline: auto;
  padding-inline: 1.35rem;
  display: flex;
  align-items: center;
  gap: 0.25rem;
  overflow-x: auto;
  scrollbar-width: none;
  scroll-snap-type: inline proximity;
}
.tablist::-webkit-scrollbar {
  display: none;
}

.tablist [role="tab"] {
  position: relative;
  flex: none;
  scroll-snap-align: start;
  display: inline-flex;
  align-items: center;
  gap: 0.45rem;
  padding: 0.78rem 0.95rem;
  border: 0;
  background: transparent;
  color: var(--text-muted);
  font-size: 0.87rem;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
  transition: color 0.15s;
}
.tablist [role="tab"]:hover {
  color: var(--text);
}
.tablist [role="tab"][aria-selected="true"] {
  color: var(--accent);
}
.tablist [role="tab"][aria-selected="true"]::after {
  content: "";
  position: absolute;
  inset: auto 0 0;
  border-block-end: 2.5px solid var(--accent);
}
.tab-count {
  padding: 0.05rem 0.44rem;
  border-radius: 999px;
  font-size: 0.71rem;
  font-variant-numeric: tabular-nums;
  background: var(--surface-2);
  color: var(--text-muted);
}
.tablist [role="tab"][aria-selected="true"] .tab-count {
  background: var(--accent-soft);
  color: var(--accent-text);
}

/* Main Shell & Panels */
.main-shell {
  max-inline-size: 1440px;
  margin-inline: auto;
  padding: 1.25rem 1.35rem 3.5rem;
}

.warnings-banner {
  margin-block-end: 1.1rem;
  padding: 0.8rem 1.05rem;
  border-radius: var(--radius-md);
  border: 1px solid color-mix(in oklab, var(--warn) 42%, var(--border));
  background: var(--warn-soft);
  color: var(--text);
  font-size: 0.83rem;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.75rem;
}
.warnings-banner ul {
  margin: 0.25rem 0 0;
  padding-inline-start: 1.2rem;
}

/* Never put padding/border/background on [role="tabpanel"] (hidden="until-found") */
.panels-host {
  display: block;
}
.panel-inner {
  display: flex;
  flex-direction: column;
  gap: 1.2rem;
}

/* Premium Cards & Bento Grids */
.card {
  background: color-mix(in oklab, var(--surface) 94%, transparent);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 1.15rem 1.25rem;
  box-shadow: var(--shadow-card);
  transition: border-color 0.18s, box-shadow 0.18s;
}

.card-hero {
  background:
    radial-gradient(ellipse 90% 100% at 0% 0%, color-mix(in oklab, var(--accent) 8%, transparent), transparent 60%),
    radial-gradient(ellipse 80% 90% at 100% 100%, color-mix(in oklab, var(--ok) 7%, transparent), transparent 55%),
    var(--surface);
  border: 1px solid color-mix(in oklab, var(--accent) 22%, var(--border));
  border-radius: var(--radius-lg);
  padding: 1.35rem 1.45rem;
  box-shadow: var(--shadow-card);
}

.card-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.6rem;
  margin-block-end: 0.95rem;
}

.card-title-group {
  display: flex;
  flex-direction: column;
  gap: 0.15rem;
}

.card-title {
  margin: 0;
  font-size: 0.97rem;
  font-weight: 700;
  letter-spacing: -0.015em;
  display: flex;
  align-items: center;
  gap: 0.45rem;
}

.card-sub {
  font-size: 0.78rem;
  color: var(--text-muted);
}

.legend-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
  font-size: 0.76rem;
  color: var(--text-muted);
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
}

.legend-dot {
  inline-size: 9px;
  block-size: 9px;
  border-radius: 50%;
  flex: none;
}

.legend-dash {
  inline-size: 14px;
  block-size: 0;
  border-block-start: 2px dashed var(--text-muted);
  flex: none;
}

/* Responsive Container-Query Grids */
.hero-container,
.kpi-container,
.two-col-container {
  container-type: inline-size;
}

.hero-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 1.2rem;
}

@container (min-width: 820px) {
  .hero-grid {
    grid-template-columns: 390px 1fr;
    align-items: center;
  }
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 0.85rem;
}

@container (min-width: 660px) and (max-width: 1119px) {
  .kpi-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@container (min-width: 1120px) {
  .kpi-grid {
    grid-template-columns: repeat(6, minmax(0, 1fr));
  }
}

.kpi-card {
  position: relative;
  overflow: hidden;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 0.95rem 1.05rem;
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
  box-shadow: var(--shadow-card);
  transition: transform 0.16s, border-color 0.16s, box-shadow 0.16s;
}
.kpi-card:hover {
  transform: translateY(-2px);
  border-color: color-mix(in oklab, var(--accent) 40%, var(--border));
  box-shadow: var(--shadow-hover);
}
.kpi-card::before {
  content: "";
  position: absolute;
  inset: 0 0 auto 0;
  block-size: 3px;
  background: var(--kpi-accent, var(--accent));
  opacity: 0.85;
}

.kpi-label {
  font-size: 0.77rem;
  font-weight: 600;
  color: var(--text-muted);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.35rem;
}

.kpi-main-row {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 0.5rem;
}

.kpi-value {
  font-size: 1.55rem;
  font-weight: 800;
  letter-spacing: -0.03em;
  line-height: 1.1;
  font-variant-numeric: tabular-nums;
}

.kpi-foot {
  font-size: 0.75rem;
  color: var(--text-muted);
}

.two-col {
  display: grid;
  grid-template-columns: 1fr;
  gap: 1.05rem;
}

@container (min-width: 880px) {
  .two-col {
    grid-template-columns: 1.38fr 1fr;
  }
  .two-col-even {
    grid-template-columns: 1fr 1fr;
  }
  .two-col-reverse {
    grid-template-columns: 1fr 1.35fr;
  }
}

/* Concentric Multi-Ring Executive Gauge */
.multi-ring-wrap {
  display: flex;
  align-items: center;
  gap: 1.25rem;
  flex-wrap: wrap;
}

.ring-box {
  position: relative;
  inline-size: 158px;
  block-size: 158px;
  flex: none;
}

.ring-svg {
  display: block;
  filter: drop-shadow(0 4px 14px color-mix(in oklab, var(--accent) 20%, transparent));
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
  font-size: 1.65rem;
  font-weight: 800;
  letter-spacing: -0.03em;
  line-height: 1.05;
  font-variant-numeric: tabular-nums;
}

.ring-label {
  font-size: 0.7rem;
  font-weight: 600;
  color: var(--text-muted);
  margin-block-start: 2px;
}

.ring-legend-list {
  flex: 1;
  min-inline-size: 155px;
  display: flex;
  flex-direction: column;
  gap: 0.65rem;
}

.ring-legend-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  padding: 0.42rem 0.65rem;
  border-radius: var(--radius-sm);
  background: color-mix(in oklab, var(--surface-2) 72%, transparent);
  border: 1px solid var(--border);
  font-size: 0.8rem;
  white-space: nowrap;
}

/* Progress Bars */
.bar-row {
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
}
.bar-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 0.5rem;
  font-size: 0.8rem;
}
.bar-track {
  block-size: 9px;
  border-radius: 999px;
  background: var(--surface-2);
  overflow: hidden;
  display: flex;
}
.bar-track-lg {
  block-size: 12px;
}
.bar-fill {
  block-size: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg var(--in-oklch), var(--accent), var(--accent-2));
  transition: inline-size 0.35s cubic-bezier(0.22, 1, 0.36, 1);
}
.bar-fill-ok { background: linear-gradient(90deg var(--in-oklab), var(--ok), var(--teal)); }
.bar-fill-warn { background: var(--warn); }
.bar-fill-info { background: var(--info); }
.bar-fill-danger { background: var(--danger); }
.bar-fill-violet { background: linear-gradient(90deg var(--in-oklch), var(--violet), var(--accent)); }
.bar-seg { block-size: 100%; }

/* Charts Styling */
.chart-svg {
  display: block;
  inline-size: 100%;
  block-size: auto;
  overflow: visible;
}

.chart-hover-target {
  cursor: pointer;
  transition: opacity 0.15s, filter 0.15s;
}
.chart-hover-target:hover {
  opacity: 0.88;
  filter: brightness(1.08);
}

/* Donut Layout */
.donut-layout {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 1.1rem;
}
.donut-ring-box {
  position: relative;
  inline-size: 168px;
  block-size: 168px;
  margin-inline: auto;
  flex: none;
}
.donut-legend {
  flex: 1;
  min-inline-size: 175px;
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
}
.donut-legend-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  padding: 0.4rem 0.6rem;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  font-size: 0.81rem;
}

/* Gantt Timeline Chart */
.gantt-shell {
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
}

.gantt-inner {
  min-inline-size: 720px;
}

.gantt-header {
  display: grid;
  grid-template-columns: 260px 1fr;
  border-block-end: 1px solid var(--border);
  background: var(--surface-2);
  font-size: 0.75rem;
  font-weight: 700;
  color: var(--text-muted);
}

.gantt-head-label {
  padding: 0.6rem 0.85rem;
  border-inline-end: 1px solid var(--border);
}

.gantt-head-axis {
  position: relative;
  block-size: 46px;
}

.gantt-tick {
  position: absolute;
  inset-block-end: 6px;
  transform: translateX(-50%);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.gantt-tick:first-child { transform: none; inset-inline-start: 6px !important; }
.gantt-tick:last-child { transform: none; inset-inline-start: auto !important; inset-inline-end: 6px; }

.gantt-row {
  display: grid;
  grid-template-columns: 260px 1fr;
  border-block-end: 1px solid var(--border);
  transition: background 0.14s;
}
.gantt-row:last-child {
  border-block-end: 0;
}
.gantt-row:hover {
  background: var(--surface-hover);
}

.gantt-row-label {
  padding: 0.52rem 0.85rem;
  border-inline-end: 1px solid var(--border);
  display: flex;
  align-items: center;
  gap: 0.5rem;
  min-inline-size: 0;
  font-size: 0.81rem;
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
  background: color-mix(in oklab, var(--border) 65%, transparent);
  pointer-events: none;
}

.gantt-today-line {
  position: absolute;
  inset-block: 0;
  inline-size: 2px;
  background: var(--danger);
  z-index: 3;
  pointer-events: none;
}

.gantt-today-pill {
  position: absolute;
  inset-block-start: 3px;
  transform: translateX(-50%);
  padding: 0.05rem 0.4rem;
  border-radius: 999px;
  background: var(--danger);
  color: #fff;
  font-size: 0.66rem;
  font-weight: 700;
  z-index: 4;
  pointer-events: none;
}

.gantt-bar {
  position: absolute;
  block-size: 22px;
  border-radius: 999px;
  overflow: hidden;
  display: flex;
  align-items: center;
  padding: 0;
  border: 1px solid transparent;
  cursor: pointer;
  z-index: 2;
  transition: transform 0.14s, box-shadow 0.14s;
}
.gantt-bar:hover {
  transform: scaleY(1.09);
  box-shadow: 0 3px 12px color-mix(in oklab, var(--accent) 28%, transparent);
}
.gantt-bar-ok {
  background: color-mix(in oklab, var(--ok) 22%, var(--surface-2));
  border-color: color-mix(in oklab, var(--ok) 50%, transparent);
}
.gantt-bar-warn {
  background: color-mix(in oklab, var(--warn) 22%, var(--surface-2));
  border-color: color-mix(in oklab, var(--warn) 50%, transparent);
}
.gantt-bar-info {
  background: color-mix(in oklab, var(--info) 22%, var(--surface-2));
  border-color: color-mix(in oklab, var(--info) 50%, transparent);
}
.gantt-bar-violet {
  background: color-mix(in oklab, var(--violet) 22%, var(--surface-2));
  border-color: color-mix(in oklab, var(--violet) 50%, transparent);
}

.gantt-bar-fill {
  position: absolute;
  inset: 0 auto 0 0;
  border-radius: 999px;
}
.gantt-bar-ok .gantt-bar-fill {
  background: color-mix(in oklab, var(--ok) 46%, var(--surface));
  border-inline-end: 2px solid var(--ok);
}
.gantt-bar-warn .gantt-bar-fill {
  background: color-mix(in oklab, var(--warn) 46%, var(--surface));
  border-inline-end: 2px solid var(--warn);
}
.gantt-bar-info .gantt-bar-fill {
  background: color-mix(in oklab, var(--info) 46%, var(--surface));
  border-inline-end: 2px solid var(--info);
}
.gantt-bar-violet .gantt-bar-fill {
  background: color-mix(in oklab, var(--violet) 46%, var(--surface));
  border-inline-end: 2px solid var(--violet);
}

.gantt-bar-text {
  position: relative;
  z-index: 1;
  padding-inline: 0.5rem;
  font-size: 0.69rem;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  color: var(--text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* Visual Milestone Stepper Track */
.milestone-track {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(185px, 1fr));
  gap: 0.85rem;
  margin-block-end: 0.85rem;
}

.milestone-node {
  position: relative;
  padding: 0.85rem 0.95rem;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  border: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
}
.milestone-node-done {
  border-color: color-mix(in oklab, var(--ok) 45%, var(--border));
  background: color-mix(in oklab, var(--ok-soft) 60%, var(--surface));
}

/* Heatmap */
.heatmap-wrap {
  overflow-x: auto;
}
.heatmap-legend {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 0.3rem;
  font-size: 0.72rem;
  color: var(--text-muted);
  margin-block-start: 0.55rem;
}
.heat-swatch {
  inline-size: 11px;
  block-size: 11px;
  border-radius: 3px;
}

/* Floating Interactive Chart Tooltip */
.chart-tooltip {
  position: fixed;
  z-index: 60;
  pointer-events: none;
  max-inline-size: 280px;
  padding: 0.55rem 0.78rem;
  border-radius: var(--radius-sm);
  background: color-mix(in oklab, var(--surface-elevated) 95%, transparent);
  backdrop-filter: blur(10px);
  border: 1px solid var(--border-strong);
  box-shadow: var(--shadow-md);
  color: var(--text);
  font-size: 0.77rem;
  line-height: 1.45;
}
.chart-tooltip[hidden] {
  display: none;
}
.chart-tooltip-title {
  font-weight: 700;
  margin-block-end: 0.15rem;
}
.chart-tooltip-body {
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
}

/* Filter Bar & Controls */
.filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.65rem;
  padding: 0.75rem 0.95rem;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-sm);
}

.filter-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.45rem;
}

.seg-group {
  display: inline-flex;
  padding: 3px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  border: 1px solid var(--border);
}
.seg-btn {
  border: 0;
  background: transparent;
  padding: 0.27rem 0.66rem;
  border-radius: 6px;
  font-size: 0.79rem;
  font-weight: 600;
  color: var(--text-muted);
  cursor: pointer;
  transition: background 0.14s, color 0.14s;
}
.seg-btn[aria-pressed="true"] {
  background: var(--surface);
  color: var(--text);
  box-shadow: var(--shadow-sm);
}

.select {
  padding: 0.35rem 0.62rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface-2);
  font-size: 0.81rem;
}

/* Kanban Board */
.kanban-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(290px, 1fr));
  gap: 0.95rem;
  align-items: start;
}

.kanban-col {
  background: color-mix(in oklab, var(--surface-2) 82%, transparent);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 0.8rem;
  display: flex;
  flex-direction: column;
  gap: 0.65rem;
  min-block-size: 165px;
}

.kanban-col-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-inline: 0.2rem;
  font-size: 0.85rem;
  font-weight: 700;
}

.task-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.8rem 0.9rem;
  display: flex;
  flex-direction: column;
  gap: 0.52rem;
  cursor: pointer;
  text-align: start;
  inline-size: 100%;
  box-shadow: var(--shadow-sm);
  transition: border-color 0.15s, transform 0.14s, box-shadow 0.15s, background 0.15s;
}
.task-card:hover {
  border-color: var(--accent);
  background: var(--surface-hover);
  transform: translateY(-2px);
  box-shadow: var(--shadow-hover);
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
  font-size: 0.76rem;
  color: var(--text-muted);
}

.task-card-title {
  font-size: 0.88rem;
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
  font-size: 0.76rem;
  color: var(--text-muted);
  background: var(--surface-2);
  padding: 0.38rem 0.58rem;
  border-radius: 6px;
  border-inline-start: 2.5px solid var(--accent);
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
  font-size: 0.83rem;
}

table.data-table caption {
  text-align: start;
  padding: 0.58rem 0.8rem;
  font-size: 0.78rem;
  color: var(--text-muted);
  border-block-end: 1px solid var(--border);
}

table.data-table thead {
  position: sticky;
  inset-block-start: 0;
  z-index: 2;
  background: var(--surface-2);
}

table.data-table th,
table.data-table td {
  padding: 0.62rem 0.78rem;
  text-align: start;
  border-block-end: 1px solid var(--border);
  vertical-align: top;
}

table.data-table thead th {
  font-size: 0.76rem;
  font-weight: 700;
  color: var(--text-muted);
  white-space: nowrap;
}

table.data-table tbody th {
  position: sticky;
  inset-inline-start: 0;
  z-index: 1;
  background: var(--surface);
  font-weight: 600;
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
    background: var(--surface-2);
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

/* Lists & Checklists */
.stack {
  display: flex;
  flex-direction: column;
  gap: 0.7rem;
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
  gap: 0.42rem;
}

.check-item {
  display: flex;
  align-items: flex-start;
  gap: 0.52rem;
  font-size: 0.84rem;
  padding: 0.4rem 0.6rem;
  border-radius: 8px;
  background: var(--surface-2);
}

.check-box {
  inline-size: 18px;
  block-size: 18px;
  border-radius: 5px;
  display: grid;
  place-items: center;
  flex: none;
  margin-block-start: 1px;
  font-size: 0.72rem;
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
  padding: 1.8rem 1.25rem;
  text-align: center;
  color: var(--text-muted);
  border: 1px dashed var(--border-strong);
  border-radius: var(--radius-md);
  background: color-mix(in oklab, var(--surface-2) 70%, transparent);
  font-size: 0.85rem;
}
.empty-state pre {
  text-align: start;
  max-inline-size: 560px;
  margin: 0.85rem auto 0;
  padding: 0.75rem 0.9rem;
  border-radius: var(--radius-sm);
  background: var(--surface);
  border: 1px solid var(--border);
  overflow-x: auto;
  font-size: 0.78rem;
}

/* Native Modal Dialogs (per dialog & light-dismiss-a-dialog) */
dialog {
  padding: 0;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-lg);
  background: var(--surface);
  color: var(--text);
  box-shadow: var(--shadow-md);
  inline-size: min(740px, calc(100vw - 2rem));
  max-block-size: min(86dvh, 840px);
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
  background: rgba(9, 13, 22, 0.58);
  backdrop-filter: blur(5px);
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
  font-size: 1.06rem;
  font-weight: 700;
  line-height: 1.35;
}
.dialog-body {
  padding: 1.1rem 1.25rem;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 1rem;
}
.dialog-foot {
  padding: 0.85rem 1.25rem;
  border-block-start: 1px solid var(--border);
  display: flex;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 0.5rem;
}

.detail-section-title {
  margin: 0 0 0.42rem;
  font-size: 0.8rem;
  font-weight: 700;
  letter-spacing: 0.02em;
  color: var(--text-muted);
}

.note-box {
  padding: 0.75rem 0.9rem;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  border: 1px solid var(--border);
  white-space: pre-wrap;
  font-size: 0.84rem;
  word-break: break-word;
}

.cmd-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  padding: 0.45rem 0.68rem;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  border: 1px solid var(--border);
  font-family: var(--mono);
  font-size: 0.78rem;
  overflow-x: auto;
}

.commit-row {
  display: flex;
  align-items: baseline;
  gap: 0.6rem;
  padding: 0.45rem 0;
  border-block-end: 1px solid var(--border);
  font-size: 0.82rem;
}
.commit-row:last-child {
  border-block-end: 0;
}

/* Toast Region */
.toast-region {
  position: fixed;
  inset-block-end: 1rem;
  inset-inline-end: 1rem;
  z-index: 50;
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  max-inline-size: min(380px, calc(100vw - 2rem));
  pointer-events: none;
}

.toast {
  pointer-events: auto;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.7rem;
  padding: 0.72rem 0.92rem;
  border-radius: var(--radius-sm);
  background: var(--surface-elevated);
  border: 1px solid var(--border-strong);
  box-shadow: var(--shadow-md);
  font-size: 0.83rem;
}
.toast-ok { border-inline-start: 3.5px solid var(--ok); }
.toast-warn { border-inline-start: 3.5px solid var(--warn); }
.toast-danger { border-inline-start: 3.5px solid var(--danger); }

.theme-icon-light,
.theme-icon-dark {
  display: none;
}
@media (prefers-color-scheme: dark) {
  :root:not(:has(> head > meta[name="color-scheme"][content="light"])) .theme-icon-light { display: inline; }
}
@media (prefers-color-scheme: light) {
  :root:not(:has(> head > meta[name="color-scheme"][content="dark"])) .theme-icon-dark { display: inline; }
}
:root:has(> head > meta[name="color-scheme"][content="dark"]) .theme-icon-light { display: inline; }
:root:has(> head > meta[name="color-scheme"][content="light"]) .theme-icon-dark { display: inline; }

@media (forced-colors: active) {
  .card, .card-hero, .kpi-card, .task-card, .gantt-bar, .milestone-node {
    border: 1px solid CanvasText;
    box-shadow: none;
  }
  .tablist [role="tab"][aria-selected="true"]::after {
    border-block-end-color: Highlight;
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

  let snapshot = readJsonScript("qstack-dashboard-data", {});
  const runtime = readJsonScript("qstack-runtime-config", { mode: "static", token: null });

  const state = {
    activeTab: "overview",
    search: "",
    burndownMode: "burndown", // burndown | burnup
    ganttFilter: "all", // all | task | spec | roadmap
    completionFilter: "all", // all | incomplete | completed
    statusFilter: "all",
    sprintFilter: "all",
    assigneeFilter: "all",
    labelFilter: "all",
    sortBy: "number", // number | progress | updated
    boardView: "kanban", // kanban | table
    specFilter: "all", // all | incomplete | completed
    busy: false,
    warningsDismissed: false,
  };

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
    if (/^https?:\/\//i.test(trimmed)) return trimmed;
    return null;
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
      teal: "var(--teal)",
    };
    return map[tone] || "var(--accent)";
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
      return d.toLocaleString(undefined, {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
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
    const map = {
      closed: "已关闭/完成",
      "sub-issues+ac": "子任务 + AC 勾选",
      "sub-issues": "子任务完成率",
      ac: "AC 勾选率",
      "pr-merged": "关联 PR 已合并",
      "pr-open": "关联 PR 评审中",
      "pr-draft": "关联 Draft PR",
      "in-progress": "进行中 / 存在 Worktree",
      todo: "尚未开始",
    };
    return map[src] || src || "";
  }

  function pillForStatus(status, completed) {
    if (completed) return el("span", { className: "pill pill-ok" }, `✓ ${status || "Done"}`);
    const lower = String(status || "").toLowerCase();
    if (lower.includes("progress") || lower.includes("review") || lower.includes("doing")) {
      return el("span", { className: "pill pill-warn" }, `◐ ${status}`);
    }
    if (lower.includes("block") || lower.includes("fail")) {
      return el("span", { className: "pill pill-danger" }, `✕ ${status}`);
    }
    return el("span", { className: "pill pill-info" }, `○ ${status || "Todo"}`);
  }

  function pillForPrChecks(checks) {
    if (!checks || checks.state === "none") return null;
    if (checks.state === "pass") return el("span", { className: "pill pill-ok" }, `CI ✓ ${checks.pass}/${checks.total}`);
    if (checks.state === "fail") return el("span", { className: "pill pill-danger" }, `CI ✕ ${checks.fail} failed`);
    return el("span", { className: "pill pill-warn" }, `CI ⋯ ${checks.pending} pending`);
  }

  function pillForWorktreeStatus(status) {
    if (status === "REMOVABLE") return el("span", { className: "pill pill-ok" }, "✓ REMOVABLE");
    if (status === "DESKTOP-APP") return el("span", { className: "pill pill-violet" }, "◆ DESKTOP-APP");
    if (status === "MISSING") return el("span", { className: "pill pill-danger" }, "✕ MISSING");
    return el("span", { className: "pill pill-warn" }, "● KEEP");
  }

  function pillForAutopilotStatus(status) {
    if (status === "running") return el("span", { className: "pill pill-live" }, "running");
    if (status === "completed") return el("span", { className: "pill pill-ok" }, "✓ completed");
    if (status === "paused" || status === "parked") return el("span", { className: "pill pill-warn" }, `⏸ ${status}`);
    return el("span", { className: "pill pill-danger" }, status || "unknown");
  }

  function barRow(label, rightText, pct, variantClass, large) {
    const safePct = Math.max(0, Math.min(100, Number(pct || 0)));
    return el(
      "div",
      { className: "bar-row" },
      el("div", { className: "bar-head" }, el("span", null, label), el("span", { className: "mono num" }, rightText)),
      el(
        "div",
        {
          className: `bar-track ${large ? "bar-track-lg" : ""}`.trim(),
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
        () => showToast(`已复制${label || "命令"}: ${cmdText}`, "ok"),
        () => showToast(`复制失败，请手动复制: ${cmdText}`, "warn")
      );
    } else {
      showToast(`请手动复制: ${cmdText}`, "warn");
    }
  }

  /* ---- Notifications (per persistent-toast-notifications) ---- */
  function announceSR(message) {
    if (typeof document.ariaNotify === "function") {
      try {
        document.ariaNotify(message);
        return;
      } catch (_e) {}
    }
    const region = document.getElementById("sr-announce");
    if (region) {
      region.textContent = "";
      window.setTimeout(() => {
        region.textContent = message;
      }, 20);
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
      el(
        "button",
        {
          type: "button",
          className: "btn btn-ghost btn-sm",
          "aria-label": "关闭通知",
          onClick: () => toast.remove(),
        },
        "×"
      )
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
      }, 4500);
    };
    scheduleDismiss();
  }

  /* ---- Dark Mode Toggle (per dark-mode-toggle) ---- */
  function initThemeToggle() {
    const meta = document.querySelector('meta[name="color-scheme"]');
    const btn = document.getElementById("theme-toggle-btn");
    if (!meta || !btn) return;

    const getSystemScheme = () =>
      window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";

    const getStored = () => {
      try {
        const val = localStorage.getItem(THEME_KEY);
        return val === "light" || val === "dark" ? val : null;
      } catch (_e) {
        return null;
      }
    };

    const applyScheme = (stored) => {
      meta.content = stored || "light dark";
    };

    btn.addEventListener("click", () => {
      const current = getStored() || getSystemScheme();
      const target = current === "dark" ? "light" : "dark";
      const system = getSystemScheme();
      if (target === system) {
        try { localStorage.removeItem(THEME_KEY); } catch (_e) {}
        applyScheme(null);
        showToast("已恢复跟随系统主题", "ok");
      } else {
        try { localStorage.setItem(THEME_KEY, target); } catch (_e) {}
        applyScheme(target);
        showToast(target === "dark" ? "已切换为深色主题" : "已切换为浅色主题", "ok");
      }
    });

    window.addEventListener("storage", (e) => {
      if (e.key === THEME_KEY) {
        applyScheme(e.newValue === "light" || e.newValue === "dark" ? e.newValue : null);
      }
    });
  }

  /* ---- Dialog Fallbacks (per dialog & light-dismiss-a-dialog) ---- */
  function initDialogFallbacks() {
    if (!("closedBy" in HTMLDialogElement.prototype)) {
      const outside = (e, dialog) => {
        const r = dialog.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
        let pressedOutside = false;
        dialog.addEventListener("pointerdown", (e) => {
          pressedOutside = outside(e, dialog);
        });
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
        if (chosen === "confirm") {
          executeWorktreeSweep();
        }
      });
    }
  }

  /* ---- Tabs (per tabs guide) ---- */
  function selectTab(tabId, focusTab) {
    hideChartTooltip();
    state.activeTab = tabId;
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
      const match = panel.dataset.panel === tabId;
      if (match) {
        panel.removeAttribute("hidden");
      } else {
        panel.hidden = "until-found";
      }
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
        if (e.key === "ArrowRight") next = (idx + 1) % visibleTabs.length;
        else if (e.key === "ArrowLeft") next = (idx - 1 + visibleTabs.length) % visibleTabs.length;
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
    if (runtime.mode !== "live" || !runtime.token) {
      throw new Error("当前为静态快照模式，仅本地实时服务支持此操作。");
    }
    const res = await fetch(path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Qstack-Token": runtime.token,
      },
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
        snapshot = data.snapshot;
        state.warningsDismissed = false;
        renderAll();
        showToast("已刷新项目最新进度数据", "ok");
      }
    } catch (err) {
      showToast(`刷新失败: ${err.message}`, "danger");
    } finally {
      state.busy = false;
      updateActionButtons();
    }
  }

  async function exportStaticHtml() {
    if (runtime.mode !== "live") {
      const blob = new Blob([JSON.stringify(snapshot, null, 2)], { type: "application/json;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = el("a", {
        href: url,
        download: `qstack-snapshot-${(snapshot.project && snapshot.project.title) || "project"}.json`,
      });
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast("已下载项目进度 JSON 快照", "ok");
      return;
    }
    if (state.busy) return;
    state.busy = true;
    updateActionButtons();
    try {
      const data = await apiPost("/api/export", {});
      showToast(`已导出静态展示页到 ${data.relativePath || data.path}`, "ok");
    } catch (err) {
      showToast(`导出失败: ${err.message}`, "danger");
    } finally {
      state.busy = false;
      updateActionButtons();
    }
  }

  function openSweepDialog() {
    const dialog = document.getElementById("sweep-dialog");
    const listHost = document.getElementById("sweep-dialog-list");
    if (!dialog || !listHost) return;
    const removables = ((snapshot.workspace && snapshot.workspace.worktrees) || []).filter(
      (w) => w.status === "REMOVABLE"
    );
    clearNode(listHost);
    if (!removables.length) {
      showToast("当前没有可安全清理的 REMOVABLE worktree", "warn");
      return;
    }
    for (const wt of removables) {
      listHost.appendChild(
        el(
          "li",
          { className: "check-item" },
          el("span", { className: "pill pill-ok" }, "REMOVABLE"),
          el("div", null, el("div", { className: "mono" }, wt.path), el("div", { className: "card-sub" }, `分支: ${wt.label}`))
        )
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
        snapshot = data.snapshot;
        renderAll();
      }
      const rem = ((data.applied && data.applied.removed) || []).length;
      const fail = ((data.applied && data.applied.failed) || []).length;
      showToast(fail > 0 ? `清理完成：移除 ${rem} 个，失败 ${fail} 个` : `已安全清理 ${rem} 个可移除 worktree`, fail > 0 ? "warn" : "ok");
    } catch (err) {
      showToast(`清理 worktree 失败: ${err.message}`, "danger");
    } finally {
      state.busy = false;
      updateActionButtons();
    }
  }

  /* ---- Detail Modals ---- */
  function openDetailDialog(titleText, subtitleNode, bodyNodes, footerNodes) {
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
    for (const n of bodyNodes || []) {
      if (n) bodyEl.appendChild(n);
    }
    clearNode(footEl);
    for (const n of footerNodes || []) {
      if (n) footEl.appendChild(n);
    }
    footEl.appendChild(el("form", { method: "dialog" }, el("button", { type: "submit", className: "btn" }, "关闭")));
    dialog.showModal();
  }

  function openTaskDetail(task) {
    const sub = el(
      "div",
      { className: "task-card-meta", style: { marginBlockStart: "0.35rem" } },
      pillForStatus(task.boardStatus, task.completed),
      task.sprint ? el("span", { className: "pill pill-accent" }, task.sprint) : null,
      el("span", { className: "pill" }, `Tier: ${task.tier}`),
      el("span", { className: "pill num" }, `进度 ${task.progressPct}% (${progressSourceLabel(task.progressSource)})`)
    );

    const sections = [
      barRow(
        `任务完成度（依据：${progressSourceLabel(task.progressSource)}）`,
        `${task.progressPct}%`,
        task.progressPct,
        task.completed ? "bar-fill-ok" : "bar-fill",
        true
      ),
    ];

    if (task.assignees && task.assignees.length) {
      sections.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, "负责人"),
          el("div", { className: "task-card-meta" }, task.assignees.map((a) => el("span", { className: "pill" }, `@${a}`)))
        )
      );
    }

    if (task.linkedPrs && task.linkedPrs.length) {
      sections.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, "关联 Pull Requests"),
          el(
            "div",
            { className: "stack" },
            task.linkedPrs.map((pr) =>
              el(
                "div",
                { className: "check-item row-between" },
                el("div", null, safeLink(`PR #${pr.number} ${pr.title}`, pr.url), el("div", { className: "card-sub mono" }, pr.headRefName)),
                el(
                  "div",
                  { className: "task-card-meta" },
                  el("span", { className: pr.state === "MERGED" ? "pill pill-ok" : pr.isDraft ? "pill" : "pill pill-info" }, pr.isDraft ? "DRAFT" : pr.state),
                  pillForPrChecks(pr.checks)
                )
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
          el("h2", { className: "detail-section-title" }, `验收标准 Acceptance Criteria (${task.acceptanceCriteria.completed}/${task.acceptanceCriteria.total})`),
          el(
            "ul",
            { className: "checklist" },
            task.acceptanceCriteria.items.map((it) =>
              el(
                "li",
                { className: "check-item" },
                el("span", { className: `check-box ${it.checked ? "done" : ""}`, "aria-hidden": "true" }, it.checked ? "✓" : ""),
                el("span", { className: `check-text ${it.checked ? "done" : ""}` }, it.text)
              )
            )
          )
        )
      );
    }

    if (task.latestStatusNote) {
      sections.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, `最新进度说明 (@${task.latestStatusNote.author} · ${formatTime(task.latestStatusNote.updatedAt)})`),
          renderFormattedNote(task.latestStatusNote.body)
        )
      );
    }

    if (task.milestones && task.milestones.length) {
      sections.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, `里程碑记录 (${task.milestones.length})`),
          el(
            "div",
            { className: "stack" },
            task.milestones.map((m) =>
              el(
                "div",
                { className: "stack", style: { gap: "0.2rem" } },
                el("div", { className: "card-sub" }, `@${m.author} · ${formatTime(m.updatedAt)}`),
                renderFormattedNote(m.body)
              )
            )
          )
        )
      );
    }

    if (task.worktree || task.workFolder || task.reqDoc) {
      const localItems = [];
      if (task.worktree) {
        localItems.push(el("div", { className: "check-item" }, pillForWorktreeStatus(task.worktree.status), el("span", { className: "mono" }, `${task.worktree.branch} (${task.worktree.path})`)));
      }
      if (task.reqDoc) {
        localItems.push(el("div", { className: "check-item" }, el("span", { className: "pill pill-violet" }, task.reqDoc.id), el("span", { className: "mono" }, task.reqDoc.path)));
      }
      if (task.workFolder) {
        localItems.push(
          el("div", { className: "check-item" }, el("span", { className: "pill" }, task.workFolder.archived ? "已归档工作目录" : "活跃工作目录"), el("span", { className: "mono" }, `${task.workFolder.path} (${task.workFolder.fileCount} files)`))
        );
      }
      sections.push(el("div", null, el("h2", { className: "detail-section-title" }, "本地关联上下文"), el("div", { className: "stack" }, localItems)));
    }

    const startCmd = `qstack task start ${task.number}`;
    const statusCmd = `qstack task status --issue ${task.number}`;
    sections.push(
      el(
        "div",
        null,
        el("h2", { className: "detail-section-title" }, "快捷 CLI 命令"),
        el(
          "div",
          { className: "stack" },
          el("div", { className: "cmd-row" }, el("code", null, startCmd), el("button", { type: "button", className: "btn btn-sm", onClick: () => copyCommand(startCmd, "启动命令") }, "复制")),
          el("div", { className: "cmd-row" }, el("code", null, statusCmd), el("button", { type: "button", className: "btn btn-sm", onClick: () => copyCommand(statusCmd, "状态命令") }, "复制"))
        )
      )
    );

    const footer = [];
    if (safeHref(task.url)) {
      footer.push(el("a", { href: safeHref(task.url), target: "_blank", rel: "noopener noreferrer", className: "btn btn-primary" }, "在 GitHub 中打开"));
    }
    openDetailDialog(`#${task.number} ${task.title}`, sub, sections, footer);
  }

  function openSpecDetail(req) {
    const sub = el(
      "div",
      { className: "task-card-meta", style: { marginBlockStart: "0.35rem" } },
      el("span", { className: "pill pill-violet" }, req.id),
      req.status === "completed"
        ? el("span", { className: "pill pill-ok" }, "✓ 已完成")
        : req.status === "in_progress"
        ? el("span", { className: "pill pill-warn" }, "◐ 进行中")
        : el("span", { className: "pill pill-info" }, "○ 规划中"),
      el("span", { className: req.overMaxLines ? "pill pill-danger" : "pill" }, `${req.lines} / ${req.maxLines} 行`)
    );
    const body = [
      el("div", { className: "cmd-row" }, el("code", null, req.path), el("button", { type: "button", className: "btn btn-sm", onClick: () => copyCommand(req.path, "路径") }, "复制路径")),
    ];
    if (req.design) {
      body.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, "关联设计文档"),
          el("div", { className: "check-item" }, el("span", { className: req.design.exists ? "pill pill-ok" : "pill pill-danger" }, req.design.exists ? "已关联" : "缺失"), el("span", { className: "mono" }, req.design.path))
        )
      );
    }
    if (req.acceptanceCriteria && req.acceptanceCriteria.total > 0) {
      body.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, `文档内 AC 检查项 (${req.acceptanceCriteria.completed}/${req.acceptanceCriteria.total})`),
          el(
            "ul",
            { className: "checklist" },
            req.acceptanceCriteria.items.map((it) =>
              el(
                "li",
                { className: "check-item" },
                el("span", { className: `check-box ${it.checked ? "done" : ""}`, "aria-hidden": "true" }, it.checked ? "✓" : ""),
                el("span", { className: `check-text ${it.checked ? "done" : ""}` }, it.text)
              )
            )
          )
        )
      );
    }
    const foot = [];
    if (req.linkedIssue && safeHref(req.linkedIssue.url)) {
      foot.push(el("a", { href: safeHref(req.linkedIssue.url), target: "_blank", rel: "noopener noreferrer", className: "btn btn-primary" }, `打开 Issue #${req.linkedIssue.number}`));
    }
    openDetailDialog(req.title, sub, body, foot);
  }

  /* =====================================================================
     PROJECT MANAGEMENT VISUAL CHARTS (100% Vector SVG, Zero CDN)
     ===================================================================== */

  /* 1. Concentric Multi-Ring Executive Progress Gauge */
  function buildMultiRingGauge(rings, centerPct, centerLabel) {
    const size = 158;
    const cx = size / 2;
    const cy = size / 2;
    const radii = [66, 51, 36];
    const strokeW = 10;
    const nodes = [];

    rings.forEach((ring, idx) => {
      const r = radii[idx] || 36;
      const circ = 2 * Math.PI * r;
      const val = ring.pct === null || ring.pct === undefined ? 0 : Math.max(0, Math.min(100, ring.pct));
      const offset = circ * (1 - val / 100);
      nodes.push(
        svgEl("circle", {
          cx: String(cx), cy: String(cy), r: String(r),
          fill: "none", stroke: "var(--surface-2)", "stroke-width": String(strokeW),
        })
      );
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

    const svg = svgEl(
      "svg",
      { class: "ring-svg", viewBox: `0 0 ${size} ${size}`, width: String(size), height: String(size), role: "img", "aria-label": `多维项目进度仪 ${formatPct(centerPct)}` },
      ...nodes
    );

    return el(
      "div",
      { className: "multi-ring-wrap" },
      el(
        "div",
        { className: "ring-box" },
        svg,
        el(
          "div",
          { className: "ring-center" },
          el("span", { className: "ring-pct" }, formatPct(centerPct)),
          el("span", { className: "ring-label" }, centerLabel || "总完成度")
        )
      ),
      el(
        "div",
        { className: "ring-legend-list" },
        rings.map((ring) =>
          el(
            "div",
            { className: "ring-legend-row" },
            el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: toneColor(ring.tone) } }), ring.label),
            el("strong", { className: "mono num" }, `${ring.detail} · ${formatPct(ring.pct)}`)
          )
        )
      )
    );
  }

  /* Mini Inline KPI Sparkline */
  function buildSparkline(values, colorVar) {
    if (!values || values.length < 2) return null;
    const w = 78;
    const h = 26;
    const maxV = Math.max(1, ...values);
    const step = w / Math.max(1, values.length - 1);
    const pts = values.map((v, i) => [i * step, h - 3 - ((v / maxV) * (h - 6))]);
    const lineD = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
    const areaD = `${lineD} L${w},${h} L0,${h} Z`;
    const gid = nextId("spk");
    return svgEl(
      "svg",
      { width: String(w), height: String(h), viewBox: `0 0 ${w} ${h}`, "aria-hidden": "true" },
      svgEl(
        "defs",
        null,
        svgEl(
          "linearGradient",
          { id: gid, x1: "0", y1: "0", x2: "0", y2: "1" },
          svgEl("stop", { offset: "0%", "stop-color": colorVar, "stop-opacity": "0.35" }),
          svgEl("stop", { offset: "100%", "stop-color": colorVar, "stop-opacity": "0" })
        )
      ),
      svgEl("path", { d: areaD, fill: `url(#${gid})` }),
      svgEl("path", { d: lineD, fill: "none", stroke: colorVar, "stroke-width": "2", "stroke-linecap": "round", "stroke-linejoin": "round" })
    );
  }

  /* 2. Sprint Burndown & Burnup Area Chart */
  function buildBurndownChart(burndown, mode) {
    const series = (burndown && burndown.series) || [];
    if (!series.length || !burndown.totalScope) {
      return el("div", { className: "empty-state" }, "暂无任务数据可绘制燃尽/燃起图。连接 GitHub Issues 或配置任务后自动生成趋势曲线。");
    }

    const isBurnup = mode === "burnup";
    const W = 620;
    const H = 228;
    const padL = 36;
    const padR = 16;
    const padT = 18;
    const padB = 30;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const maxY = Math.max(1, burndown.totalScope, ...series.map((d) => Math.max(d.ideal || 0, d.scope || 0, d.remaining || 0, d.completed || 0)));

    const xOf = (idx) => padL + (series.length <= 1 ? plotW / 2 : (idx / (series.length - 1)) * plotW);
    const yOf = (val) => padT + plotH - (Math.max(0, val) / maxY) * plotH;

    const gradId = nextId("bdgrad");
    const primaryColor = isBurnup ? "var(--ok)" : "var(--accent)";

    const defs = svgEl(
      "defs",
      null,
      svgEl(
        "linearGradient",
        { id: gradId, x1: "0", y1: "0", x2: "0", y2: "1" },
        svgEl("stop", { offset: "0%", "stop-color": primaryColor, "stop-opacity": "0.32" }),
        svgEl("stop", { offset: "100%", "stop-color": primaryColor, "stop-opacity": "0.02" })
      )
    );

    const nodes = [defs];

    // Y gridlines & axis labels
    const yTicks = 4;
    for (let i = 0; i <= yTicks; i++) {
      const val = Math.round((maxY * (yTicks - i)) / yTicks);
      const y = padT + (plotH * i) / yTicks;
      nodes.push(svgEl("line", { x1: padL, y1: y.toFixed(1), x2: W - padR, y2: y.toFixed(1), stroke: "var(--border)", "stroke-dasharray": i === yTicks ? "" : "3 4" }));
      const txt = svgEl("text", { x: String(padL - 8), y: (y + 3.5).toFixed(1), "text-anchor": "end", "font-size": "10.5", fill: "var(--text-muted)" });
      txt.textContent = String(val);
      nodes.push(txt);
    }

    // Ideal or Scope line
    const refPts = series.map((d, i) => [xOf(i), yOf(isBurnup ? d.scope : d.ideal)]);
    const refPath = refPts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
    nodes.push(
      svgEl("path", {
        d: refPath,
        fill: "none",
        stroke: isBurnup ? "var(--violet)" : "var(--text-faint)",
        "stroke-width": "2",
        "stroke-dasharray": "5 5",
      })
    );

    // Actual curve (non-future points)
    const actualPts = [];
    series.forEach((d, i) => {
      const val = isBurnup ? d.completed : d.remaining;
      if (val !== null && val !== undefined) {
        actualPts.push({ x: xOf(i), y: yOf(val), d, val });
      }
    });

    if (actualPts.length) {
      const lineD = actualPts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
      const baseY = padT + plotH;
      const areaD = `${lineD} L${actualPts[actualPts.length - 1].x.toFixed(1)},${baseY} L${actualPts[0].x.toFixed(1)},${baseY} Z`;
      nodes.push(svgEl("path", { d: areaD, fill: `url(#${gradId})` }));
      nodes.push(
        svgEl("path", {
          d: lineD,
          fill: "none",
          stroke: primaryColor,
          "stroke-width": "2.8",
          "stroke-linecap": "round",
          "stroke-linejoin": "round",
        })
      );
    }

    // Today marker
    const todayIdx = series.findIndex((d) => d.isToday);
    if (todayIdx >= 0) {
      const tx = xOf(todayIdx);
      nodes.push(svgEl("line", { x1: tx.toFixed(1), y1: padT, x2: tx.toFixed(1), y2: padT + plotH, stroke: "var(--danger)", "stroke-width": "1.5", "stroke-dasharray": "3 3" }));
    }

    // X-axis labels & interactive hover targets
    const labelStep = Math.max(1, Math.ceil(series.length / 7));
    series.forEach((d, i) => {
      const x = xOf(i);
      if (i % labelStep === 0 || i === series.length - 1) {
        const lbl = svgEl("text", { x: x.toFixed(1), y: String(H - 8), "text-anchor": "middle", "font-size": "10.5", fill: d.isToday ? "var(--danger)" : "var(--text-muted)", "font-weight": d.isToday ? "700" : "400" });
        lbl.textContent = d.isToday ? "今日" : d.label;
        nodes.push(lbl);
      }
    });

    for (const pt of actualPts) {
      const dot = svgEl("circle", {
        class: "chart-hover-target",
        cx: pt.x.toFixed(1),
        cy: pt.y.toFixed(1),
        r: pt.d.isToday ? "5.2" : "3.8",
        fill: "var(--surface)",
        stroke: primaryColor,
        "stroke-width": "2.5",
      });
      const tipLines = isBurnup
        ? [`累计完成: ${pt.d.completed} / ${pt.d.scope}`, `剩余未完成: ${pt.d.remaining}`]
        : [`实际剩余: ${pt.d.remaining}`, `理想基线: ${pt.d.ideal}`, `累计完成: ${pt.d.completed}`];
      attachTooltip(dot, `${pt.d.date}${pt.d.isToday ? " (今日)" : ""}`, tipLines);
      nodes.push(dot);
    }

    return svgEl("svg", { class: "chart-svg", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": isBurnup ? "冲刺燃起图" : "冲刺燃尽图" }, ...nodes);
  }

  /* 3. Interactive Multi-Segment Donut Chart (Status / Merge / Wayfinder) */
  function buildDonutChart(slices, centerValue, centerLabel, ariaLabel) {
    const total = (slices || []).reduce((acc, s) => acc + (s.count || 0), 0);
    if (!total) {
      return el("div", { className: "empty-state" }, "暂无分布数据");
    }
    const size = 168;
    const cx = size / 2;
    const cy = size / 2;
    const r = 62;
    const strokeW = 19;
    const circ = 2 * Math.PI * r;
    const gap = slices.length > 1 ? 3.5 : 0;

    let accFrac = 0;
    const nodes = [
      svgEl("circle", { cx: String(cx), cy: String(cy), r: String(r), fill: "none", stroke: "var(--surface-2)", "stroke-width": String(strokeW) }),
    ];

    slices.forEach((sl) => {
      if (!sl.count) return;
      const frac = sl.count / total;
      const segLen = Math.max(2, frac * circ - gap);
      const offset = -accFrac * circ;
      accFrac += frac;
      const arc = svgEl("circle", {
        class: "chart-hover-target",
        cx: String(cx),
        cy: String(cy),
        r: String(r),
        fill: "none",
        stroke: toneColor(sl.tone),
        "stroke-width": String(strokeW),
        "stroke-dasharray": `${segLen.toFixed(2)} ${(circ - segLen).toFixed(2)}`,
        "stroke-dashoffset": offset.toFixed(2),
        transform: `rotate(-90 ${cx} ${cy})`,
      });
      attachTooltip(arc, sl.name, `${sl.count} 项 · 占比 ${sl.pct}%`);
      nodes.push(arc);
    });

    const svg = svgEl(
      "svg",
      { class: "ring-svg", viewBox: `0 0 ${size} ${size}`, width: String(size), height: String(size), role: "img", "aria-label": ariaLabel || "环形分布图" },
      ...nodes
    );

    return el(
      "div",
      { className: "donut-layout" },
      el(
        "div",
        { className: "donut-ring-box" },
        svg,
        el("div", { className: "ring-center" }, el("span", { className: "ring-pct" }, String(centerValue)), el("span", { className: "ring-label" }, centerLabel))
      ),
      el(
        "div",
        { className: "donut-legend" },
        slices.map((sl) =>
          el(
            "div",
            { className: "donut-legend-row" },
            el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: toneColor(sl.tone) } }), sl.name),
            el("span", { className: "mono num" }, `${sl.count} (${sl.pct}%)`)
          )
        )
      )
    );
  }

  /* 4. Delivery Pipeline Tapered Funnel Chart */
  function buildFunnelChart(stages) {
    if (!stages || !stages.length || stages.every((s) => !s.count)) {
      return el("div", { className: "empty-state" }, "暂无交付漏斗数据");
    }
    const W = 540;
    const rowH = 44;
    const gap = 8;
    const H = stages.length * (rowH + gap) + 8;
    const cx = 195;
    const maxW = 310;
    const minW = 86;

    const nodes = [];
    stages.forEach((st, idx) => {
      const y = 4 + idx * (rowH + gap);
      const topFrac = Math.max(0.24, (st.pct || 0) / 100);
      const nextPct = idx + 1 < stages.length ? stages[idx + 1].pct || 0 : Math.max(16, (st.pct || 0) * 0.78);
      const botFrac = Math.max(0.2, nextPct / 100);
      const wTop = minW + (maxW - minW) * topFrac;
      const wBot = minW + (maxW - minW) * Math.min(topFrac, botFrac);

      const x1 = cx - wTop / 2;
      const x2 = cx + wTop / 2;
      const x3 = cx + wBot / 2;
      const x4 = cx - wBot / 2;
      const col = toneColor(st.tone);

      const poly = svgEl("polygon", {
        class: "chart-hover-target",
        points: `${x1.toFixed(1)},${y} ${x2.toFixed(1)},${y} ${x3.toFixed(1)},${y + rowH} ${x4.toFixed(1)},${y + rowH}`,
        fill: col,
        "fill-opacity": "0.22",
        stroke: col,
        "stroke-width": "1.6",
        "stroke-linejoin": "round",
      });
      attachTooltip(poly, st.stage, [`数量: ${st.count} (${st.pct}%)`, st.hint || ""]);
      nodes.push(poly);

      const labelTxt = svgEl("text", { x: String(cx), y: String(y + rowH / 2 - 2), "text-anchor": "middle", "font-size": "12", "font-weight": "700", fill: "var(--text)" });
      labelTxt.textContent = `${st.stage} · ${st.count}`;
      nodes.push(labelTxt);

      const subTxt = svgEl("text", { x: String(cx), y: String(y + rowH / 2 + 13), "text-anchor": "middle", "font-size": "10", fill: "var(--text-muted)" });
      subTxt.textContent = `${st.pct}%`;
      nodes.push(subTxt);

      // Right-hand descriptor callout
      const rightX = 368;
      nodes.push(svgEl("line", { x1: (x2 + 6).toFixed(1), y1: String(y + rowH / 2), x2: String(rightX - 6), y2: String(y + rowH / 2), stroke: "var(--border)", "stroke-dasharray": "2 3" }));
      const hintTxt = svgEl("text", { x: String(rightX), y: String(y + rowH / 2 + 4), "font-size": "11", fill: "var(--text-muted)" });
      hintTxt.textContent = st.hint || `${st.count} 项`;
      nodes.push(hintTxt);
    });

    return svgEl("svg", { class: "chart-svg", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "研发交付漏斗图" }, ...nodes);
  }

  /* 5. 12-Week Activity Heatmap Calendar */
  function buildHeatmapChart(heatmap) {
    const days = (heatmap && heatmap.days) || [];
    if (!days.length) {
      return el("div", { className: "empty-state" }, "暂无活跃热力图记录");
    }
    const cell = 14;
    const gap = 4;
    const padL = 28;
    const padT = 18;
    const cols = heatmap.weeks || 12;
    const W = padL + cols * (cell + gap) + 8;
    const H = padT + 7 * (cell + gap) + 6;
    const nodes = [];

    const wdLabels = ["一", "", "三", "", "五", "", "日"];
    wdLabels.forEach((lbl, idx) => {
      if (!lbl) return;
      const t = svgEl("text", { x: "4", y: String(padT + idx * (cell + gap) + 11), "font-size": "10", fill: "var(--text-muted)" });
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
        x: String(x),
        y: String(y),
        width: String(cell),
        height: String(cell),
        rx: "3.5",
        fill: heatColors[d.level || 0],
        opacity: d.isFuture ? "0.35" : "1",
      });
      attachTooltip(rect, d.date, `提交 ${d.commits} · 工作流事件 ${d.events} (共 ${d.total})`);
      nodes.push(rect);
    });

    const svg = svgEl("svg", { class: "chart-svg", viewBox: `0 0 ${W} ${H}`, style: { maxInlineSize: "340px", marginInline: "auto" }, role: "img", "aria-label": "近 12 周项目活跃热力图" }, ...nodes);
    return el(
      "div",
      { className: "heatmap-wrap" },
      svg,
      el(
        "div",
        { className: "heatmap-legend" },
        el("span", null, `近 12 周共 ${heatmap.totalCommits || 0} 次提交 · ${heatmap.totalEvents || 0} 次工作流事件`),
        el("span", { style: { marginInlineStart: "auto" } }, "少"),
        ...heatColors.map((c) => el("span", { className: "heat-swatch", style: { background: c } })),
        el("span", null, "多")
      )
    );
  }

  /* 6. Interactive Gantt Timeline Chart */
  function buildGanttChart(gantt) {
    const allItems = (gantt && gantt.items) || [];
    const q = state.search.trim().toLowerCase();
    const items = allItems.filter((it) => {
      if (state.ganttFilter !== "all" && it.kind !== state.ganttFilter) return false;
      if (q && !`${it.id} ${it.title} ${it.group} ${it.status}`.toLowerCase().includes(q)) return false;
      return true;
    });

    if (!items.length) {
      return el("div", { className: "empty-state" }, "当前筛选条件下暂无排期项。可在任务、需求文档或 Roadmap 中添加带日期/进度的工作项。");
    }

    const ticks = gantt.ticks || [];
    const todayPct = gantt.todayPct;

    const headAxis = el(
      "div",
      { className: "gantt-head-axis" },
      ticks.map((tk) => el("span", { className: "gantt-tick", style: { insetInlineStart: `${tk.pct}%` } }, tk.label)),
      el("span", { className: "gantt-today-pill", style: { insetInlineStart: `${todayPct}%` } }, "今日")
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

      const dotColor =
        it.kind === "spec"
          ? "var(--violet)"
          : it.bucket === "completed"
          ? "var(--ok)"
          : it.bucket === "in_progress"
          ? "var(--warn)"
          : "var(--info)";

      const bar = el(
        "button",
        {
          type: "button",
          className: `gantt-bar ${barTone}`,
          style: { insetInlineStart: `${it.startPct}%`, inlineSize: `${it.widthPct}%` },
          "aria-label": `${it.id} ${it.title} (${it.startDate} 至 ${it.endDate}, 完成 ${it.progressPct}%)`,
          onClick: () => {
            if (it.issueNumber && taskByNum.has(it.issueNumber)) {
              openTaskDetail(taskByNum.get(it.issueNumber));
            } else if (it.kind === "spec" && reqById.has(it.id)) {
              openSpecDetail(reqById.get(it.id));
            } else {
              showToast(`${it.id} ${it.title}: ${it.startDate} → ${it.endDate} (${it.progressPct}%)`, "ok");
            }
          },
        },
        el("span", { className: "gantt-bar-fill", style: { inlineSize: `${it.progressPct}%` } }),
        el("span", { className: "gantt-bar-text" }, `${it.progressPct}%`)
      );

      attachTooltip(bar, `${it.id} ${it.title}`, [
        `排期: ${it.startDate} → ${it.endDate}`,
        `状态: ${it.status} · 进度 ${it.progressPct}%`,
        it.assignees && it.assignees.length ? `负责人: ${it.assignees.map((a) => "@" + a).join(", ")}` : `分组: ${it.group}`,
      ]);

      return el(
        "div",
        { className: "gantt-row" },
        el(
          "div",
          { className: "gantt-row-label" },
          el("span", { className: "legend-dot", style: { background: dotColor } }),
          el("span", { className: "mono", style: { color: "var(--text-muted)", flex: "none" } }, it.id),
          el("span", { className: "gantt-row-title", title: it.title }, it.title)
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
      { className: "gantt-shell", tabindex: "0", role: "region", "aria-label": "项目甘特排期图" },
      el(
        "div",
        { className: "gantt-inner" },
        el("div", { className: "gantt-header" }, el("div", { className: "gantt-head-label" }, `工作项 (${items.length})`), headAxis),
        ...rows
      )
    );
  }

  /* 7. Weekly Velocity Grouped Bar + Commits Trend Line Chart */
  function buildVelocityChart(weeks) {
    if (!weeks || !weeks.length) {
      return el("div", { className: "empty-state" }, "暂无周交付速度数据");
    }
    const W = 580;
    const H = 220;
    const padL = 34;
    const padR = 26;
    const padT = 18;
    const padB = 30;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const maxBar = Math.max(1, ...weeks.map((w) => Math.max(w.created || 0, w.completed || 0, w.prsMerged || 0)));
    const maxCommit = Math.max(1, ...weeks.map((w) => w.commits || 0));
    const step = plotW / weeks.length;
    const barW = Math.max(8, Math.min(20, step * 0.28));

    const nodes = [];
    for (let i = 0; i <= 3; i++) {
      const y = padT + (plotH * i) / 3;
      nodes.push(svgEl("line", { x1: padL, y1: y.toFixed(1), x2: W - padR, y2: y.toFixed(1), stroke: "var(--border)", "stroke-dasharray": i === 3 ? "" : "3 4" }));
      const lbl = svgEl("text", { x: String(padL - 7), y: (y + 3.5).toFixed(1), "text-anchor": "end", "font-size": "10", fill: "var(--text-muted)" });
      lbl.textContent = String(Math.round((maxBar * (3 - i)) / 3));
      nodes.push(lbl);
    }

    const trendPts = [];
    weeks.forEach((w, idx) => {
      const cx = padL + idx * step + step / 2;
      const hCreated = ((w.created || 0) / maxBar) * plotH;
      const hDone = ((w.completed || 0) / maxBar) * plotH;

      const r1 = svgEl("rect", {
        class: "chart-hover-target",
        x: (cx - barW - 2).toFixed(1),
        y: (padT + plotH - hCreated).toFixed(1),
        width: barW.toFixed(1),
        height: Math.max(2, hCreated).toFixed(1),
        rx: "4",
        fill: "var(--info)",
        opacity: w.created ? "0.85" : "0.25",
      });
      attachTooltip(r1, `${w.week} (${w.startDate})`, [`新增任务: ${w.created}`, `完成任务: ${w.completed}`, `合并 PR: ${w.prsMerged} · 提交: ${w.commits}`]);
      nodes.push(r1);

      const r2 = svgEl("rect", {
        class: "chart-hover-target",
        x: (cx + 2).toFixed(1),
        y: (padT + plotH - hDone).toFixed(1),
        width: barW.toFixed(1),
        height: Math.max(2, hDone).toFixed(1),
        rx: "4",
        fill: "var(--ok)",
        opacity: w.completed ? "0.92" : "0.25",
      });
      attachTooltip(r2, `${w.week} (${w.startDate})`, [`完成任务: ${w.completed}`, `新增任务: ${w.created}`, `合并 PR: ${w.prsMerged} · 提交: ${w.commits}`]);
      nodes.push(r2);

      const ty = padT + plotH - ((w.commits || 0) / maxCommit) * (plotH * 0.88);
      trendPts.push({ x: cx, y: ty, w });

      const xLbl = svgEl("text", { x: cx.toFixed(1), y: String(H - 8), "text-anchor": "middle", "font-size": "10.5", fill: "var(--text-muted)" });
      xLbl.textContent = w.week;
      nodes.push(xLbl);
    });

    const trendD = trendPts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
    nodes.push(svgEl("path", { d: trendD, fill: "none", stroke: "var(--violet)", "stroke-width": "2.4", "stroke-linecap": "round", "stroke-linejoin": "round" }));

    for (const pt of trendPts) {
      const c = svgEl("circle", { class: "chart-hover-target", cx: pt.x.toFixed(1), cy: pt.y.toFixed(1), r: "3.8", fill: "var(--surface)", stroke: "var(--violet)", "stroke-width": "2.2" });
      attachTooltip(c, `${pt.w.week} 代码提交脉搏`, [`Commits: ${pt.w.commits}`, `完成任务: ${pt.w.completed} · 合并 PR: ${pt.w.prsMerged}`]);
      nodes.push(c);
    }

    return svgEl("svg", { class: "chart-svg", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "近 8 周交付速度与提交趋势图" }, ...nodes);
  }

  /* 8. Team Workload Stacked Horizontal Bars */
  function buildWorkloadChart(workload) {
    if (!workload || !workload.length) {
      return el("div", { className: "empty-state" }, "暂无负责人负载数据");
    }
    const maxTotal = Math.max(1, ...workload.map((w) => w.total || 0));
    return el(
      "div",
      { className: "stack" },
      workload.map((w) => {
        const widthPct = (w.total / maxTotal) * 100;
        const doneW = (w.completed / Math.max(1, w.total)) * 100;
        const progW = (w.inProgress / Math.max(1, w.total)) * 100;
        const todoW = (w.todo / Math.max(1, w.total)) * 100;
        const track = el(
          "div",
          { className: "bar-track bar-track-lg", style: { inlineSize: `${Math.max(18, widthPct)}%` } },
          el("div", { className: "bar-seg bar-fill-ok", style: { inlineSize: `${doneW}%` } }),
          el("div", { className: "bar-seg bar-fill-warn", style: { inlineSize: `${progW}%` } }),
          el("div", { className: "bar-seg bar-fill-info", style: { inlineSize: `${todoW}%` } })
        );
        attachTooltip(track, w.assignee === "未分配" ? "未分配任务" : `@${w.assignee}`, [
          `总计: ${w.total} 项 (完成率 ${w.completionPct}%)`,
          `已完成 ${w.completed} · 进行中 ${w.inProgress} · 待开始 ${w.todo}`,
        ]);
        return el(
          "div",
          { className: "bar-row" },
          el(
            "div",
            { className: "bar-head" },
            el("strong", null, w.assignee === "未分配" ? "未分配" : `@${w.assignee}`),
            el("span", { className: "mono num" }, `✓${w.completed} · ◐${w.inProgress} · ○${w.todo} (${w.completionPct}%)`)
          ),
          track
        );
      })
    );
  }

  /* 9. Daily Activity Stacked Bar Chart */
  function buildDailyChart(daily) {
    if (!daily || !daily.length) {
      return el("div", { className: "empty-state" }, "暂无近期工作流事件");
    }
    const maxVal = Math.max(1, ...daily.map((d) => d.total || 0));
    const width = 620;
    const height = 175;
    const padL = 26;
    const padB = 28;
    const padT = 14;
    const chartW = width - padL - 12;
    const chartH = height - padB - padT;
    const step = chartW / daily.length;
    const barW = Math.max(10, step * 0.56);

    const nodes = [];
    for (let i = 0; i <= 2; i++) {
      const y = padT + (chartH * i) / 2;
      nodes.push(svgEl("line", { x1: padL, y1: y, x2: width - 8, y2: y, stroke: "var(--border)", "stroke-dasharray": "3 3" }));
    }

    daily.forEach((d, idx) => {
      const val = d.total || 0;
      const h = (val / maxVal) * chartH;
      const x = padL + idx * step + (step - barW) / 2;
      const y = padT + chartH - h;
      const fill = d.held > 0 ? "var(--warn)" : d.merged > 0 ? "var(--ok)" : "var(--accent)";
      const rect = svgEl("rect", {
        class: "chart-hover-target",
        x: x.toFixed(1),
        y: y.toFixed(1),
        width: barW.toFixed(1),
        height: Math.max(2, h).toFixed(1),
        rx: "4",
        fill: val > 0 ? fill : "var(--surface-2)",
      });
      attachTooltip(rect, d.date, [
        `总事件: ${val}`,
        `Tasks ${d.tasks} · Merged ${d.merged} · Held ${d.held} · Evidence ${d.evidence}`,
      ]);
      nodes.push(rect);

      if (idx % 2 === 0 || idx === daily.length - 1) {
        const lbl = svgEl("text", { x: (x + barW / 2).toFixed(1), y: String(height - 8), "text-anchor": "middle", "font-size": "10", fill: "var(--text-muted)" });
        lbl.textContent = d.date.slice(5);
        nodes.push(lbl);
      }
    });

    return svgEl("svg", { class: "chart-svg", viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": "近期每日工作流事件统计图" }, ...nodes);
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
        if (state.sprintFilter === "__none__") {
          if (t.sprint) return false;
        } else if (t.sprint !== state.sprintFilter) {
          return false;
        }
      }
      if (state.assigneeFilter !== "all" && !(t.assignees || []).includes(state.assigneeFilter)) return false;
      if (state.labelFilter !== "all" && !(t.labels || []).some((lb) => lb.name === state.labelFilter)) return false;
      if (q) {
        const hay = [
          `#${t.number}`,
          t.title,
          t.boardStatus,
          t.sprint || "",
          (t.assignees || []).join(" "),
          (t.labels || []).map((l) => l.name).join(" "),
          t.reqDoc ? `${t.reqDoc.id} ${t.reqDoc.path}` : "",
        ].join(" ").toLowerCase();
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

  /* ---- Header & Warnings ---- */
  function updateActionButtons() {
    const refreshBtn = document.getElementById("refresh-btn");
    const exportBtn = document.getElementById("export-btn");
    const isLive = runtime.mode === "live";
    if (refreshBtn) {
      refreshBtn.hidden = !isLive;
      refreshBtn.disabled = state.busy;
      refreshBtn.textContent = state.busy ? "同步中…" : "↻ 刷新同步";
    }
    if (exportBtn) {
      exportBtn.disabled = state.busy;
      exportBtn.textContent = isLive ? "⬇ 导出静态页" : "⬇ 下载 JSON";
    }
  }

  function renderHeader() {
    const p = snapshot.project || {};
    document.title = `${p.title || "qstack"} · 项目管理进度`;

    const titleEl = document.getElementById("project-title");
    const subEl = document.getElementById("project-subtitle");
    const modePill = document.getElementById("mode-pill");
    const sprintPill = document.getElementById("sprint-pill");

    if (titleEl) titleEl.textContent = p.title || "qstack Project";
    if (modePill) {
      modePill.className = runtime.mode === "live" ? "pill pill-live" : "pill pill-static";
      modePill.textContent = runtime.mode === "live" ? "本地实时服务" : `静态快照 · ${formatTime(snapshot.generatedAt)}`;
    }
    if (sprintPill) {
      if (p.currentSprint) {
        sprintPill.hidden = false;
        sprintPill.textContent = p.currentSprint;
      } else {
        sprintPill.hidden = true;
      }
    }
    if (subEl) {
      clearNode(subEl);
      subEl.appendChild(el("span", { className: "mono" }, p.subtitle || p.slug || ""));
      if (p.currentBranch) {
        subEl.appendChild(el("span", null, "·"));
        subEl.appendChild(el("span", { className: "mono" }, `${p.currentBranch}${p.headShort ? `@${p.headShort.slice(0, 7)}` : ""}`));
      }
      subEl.appendChild(el("span", null, "·"));
      subEl.appendChild(el("span", null, `更新于 ${formatTime(snapshot.generatedAt)}`));
    }

    const enabled = new Set(p.sections || ["overview", "timeline", "board", "specs", "workspace", "metrics"]);
    for (const tab of document.querySelectorAll('#main-tablist [role="tab"]')) {
      tab.hidden = !enabled.has(tab.dataset.tab);
    }
    if (!enabled.has(state.activeTab)) {
      const first = (p.sections || ["overview"])[0] || "overview";
      selectTab(first, false);
    }

    const s = snapshot.summary || {};
    const charts = snapshot.charts || {};
    const setCnt = (id, val) => {
      const n = document.getElementById(id);
      if (n) n.textContent = String(val);
    };
    setCnt("cnt-timeline", ((charts.gantt && charts.gantt.items) || []).length);
    setCnt("cnt-board", (s.tasks && s.tasks.total) || 0);
    setCnt("cnt-specs", ((s.specs && s.specs.total) || 0) + ((s.roadmap && s.roadmap.total) || 0));
    setCnt("cnt-workspace", ((s.workspace && s.workspace.worktreesTotal) || 0) + ((s.workspace && s.workspace.autopilotTotal) || 0));
    setCnt("cnt-metrics", (snapshot.metrics && snapshot.metrics.stats && snapshot.metrics.stats.totalEvents) || 0);

    const warnHost = document.getElementById("warnings-host");
    if (warnHost) {
      clearNode(warnHost);
      const warns = snapshot.warnings || [];
      if (warns.length && !state.warningsDismissed) {
        warnHost.appendChild(
          el(
            "div",
            { className: "warnings-banner", role: "status" },
            el("div", null, el("strong", null, `数据提示 (${warns.length})`), el("ul", null, warns.map((w) => el("li", null, w)))),
            el(
              "button",
              {
                type: "button",
                className: "btn btn-ghost btn-sm",
                "aria-label": "收起提示",
                onClick: () => {
                  state.warningsDismissed = true;
                  clearNode(warnHost);
                },
              },
              "收起"
            )
          )
        );
      }
    }
    updateActionButtons();
  }

  /* ---- Tab 1: Executive Overview ---- */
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

    // Row 1: Executive Hero with Concentric Multi-Ring Gauge + Schedule vs Delivery Bars
    const overallShort = (t.total || 0) > 0
      ? `${t.completed || 0}/${t.total || 0}`
      : (rm.total || 0) > 0
      ? `${rm.completed || 0}/${rm.total || 0}`
      : `${specs.completed || 0}/${specs.total || 0}`;
    const rings = [
      {
        label: "总体进度",
        pct: s.overallProgressPct,
        detail: overallShort,
        tone: "ok",
      },
      {
        label: sp.name ? `当前周期` : "Roadmap 进度",
        pct: sp.name && sp.total > 0 ? sp.completionPct : rm.completionPct,
        detail: sp.name && sp.total > 0 ? `${sp.completed}/${sp.total}` : `${rm.completed || 0}/${rm.total || 0}`,
        tone: "accent",
      },
      {
        label: ac.total > 0 ? "AC 验收进度" : "需求文档进度",
        pct: ac.total > 0 ? ac.completionPct : specs.completionPct,
        detail: ac.total > 0 ? `${ac.completed}/${ac.total}` : `${specs.completed || 0}/${specs.total || 0}`,
        tone: "violet",
      },
    ];

    const heroBars = [
      barRow(
        `${sw.isSprint ? `当前冲刺时间进度 (${sw.startDate} ~ ${sw.endDate})` : `统计周期 (${sw.startDate || ""} ~ ${sw.endDate || ""})`}`,
        `第 ${sw.daysElapsed || 0}/${sw.daysTotal || 14} 天 (${sw.timePct || 0}%)`,
        sw.timePct || 0,
        "bar-fill-info"
      ),
      barRow(
        "任务交付进度 (已完成 / 总计)",
        `${t.completed || 0} / ${t.total || 0} (${formatPct(t.completionPct)})`,
        t.completionPct,
        "bar-fill-ok"
      ),
    ];
    if ((ac.total || 0) > 0) {
      heroBars.push(barRow("验收标准 AC 完成度", `${ac.completed}/${ac.total} (${formatPct(ac.completionPct)})`, ac.completionPct, "bar-fill-violet"));
    }
    if ((specs.total || 0) > 0 || (rm.total || 0) > 0) {
      const combDone = (specs.completed || 0) + (rm.completed || 0);
      const combTot = (specs.total || 0) + (rm.total || 0);
      const combPct = combTot > 0 ? Math.round((combDone / combTot) * 100) : 0;
      heroBars.push(barRow("需求规划与 Roadmap 推进", `${combDone} / ${combTot} (${combPct}%)`, combPct, "bar-fill"));
    }

    const totalT = t.total || 0;
    const distBar = totalT > 0
      ? el(
          "div",
          { className: "bar-row" },
          el("div", { className: "bar-head" }, el("span", null, "状态分布（已完成 / 进行中 / 未开始）"), el("span", { className: "mono num" }, `✓ ${t.completed || 0} · ◐ ${t.inProgress || 0} · ○ ${t.todo || 0}`)),
          el(
            "div",
            { className: "bar-track bar-track-lg" },
            el("div", { className: "bar-seg bar-fill-ok", style: { inlineSize: `${((t.completed || 0) / totalT) * 100}%` } }),
            el("div", { className: "bar-seg bar-fill-warn", style: { inlineSize: `${((t.inProgress || 0) / totalT) * 100}%` } }),
            el("div", { className: "bar-seg bar-fill-info", style: { inlineSize: `${((t.todo || 0) / totalT) * 100}%` } })
          )
        )
      : null;

    host.appendChild(
      el(
        "section",
        { className: "hero-container" },
        el(
          "div",
          { className: "card-hero hero-grid" },
          buildMultiRingGauge(rings, s.overallProgressPct, "总完成度"),
          el("div", { className: "stack" }, ...heroBars, distBar)
        )
      )
    );

    // Row 2: KPI Bento Cards with Inline Sparklines
    const mw = (snapshot.metrics && snapshot.metrics.stats && snapshot.metrics.stats.mergeWatch) || {};
    const vel = charts.velocity || [];
    const dailyTotals = ((snapshot.metrics && snapshot.metrics.dailyActivity) || []).map((d) => d.total || 0);
    const velDone = vel.map((w) => w.completed || 0);
    const velCommits = vel.map((w) => w.commits || 0);

    host.appendChild(
      el(
        "section",
        { className: "kpi-container" },
        el(
          "div",
          { className: "kpi-grid" },
          el(
            "div",
            { className: "kpi-card", style: { "--kpi-accent": "var(--ok)" } },
            el("div", { className: "kpi-label" }, "未完成 / 已完成", el("span", { className: "pill pill-info" }, "Tasks")),
            el("div", { className: "kpi-main-row" }, el("div", { className: "kpi-value" }, `${t.incomplete || 0} / ${t.completed || 0}`), buildSparkline(velDone, "var(--ok)")),
            el("div", { className: "kpi-foot" }, `共 ${t.total || 0} 项 · 进行中 ${t.inProgress || 0}`)
          ),
          el(
            "div",
            { className: "kpi-card", style: { "--kpi-accent": prs.ciFail ? "var(--danger)" : "var(--info)" } },
            el("div", { className: "kpi-label" }, "Pull Requests", el("span", { className: prs.ciFail ? "pill pill-danger" : "pill pill-ok" }, prs.ciFail ? `${prs.ciFail} CI 失败` : "CI 正常")),
            el("div", { className: "kpi-main-row" }, el("div", { className: "kpi-value" }, `${prs.open || 0} 开放`), buildSparkline(vel.map((w) => w.prsMerged || 0), "var(--info)")),
            el("div", { className: "kpi-foot" }, `近期已合并 ${prs.merged || 0} · Draft ${prs.draft || 0}`)
          ),
          el(
            "div",
            { className: "kpi-card", style: { "--kpi-accent": "var(--violet)" } },
            el("div", { className: "kpi-label" }, "需求与规划", el("span", { className: "pill pill-violet" }, "Specs")),
            el("div", { className: "kpi-main-row" }, el("div", { className: "kpi-value" }, `${specs.completed || 0}/${specs.total || 0}`)),
            el("div", { className: "kpi-foot" }, `设计稿 ${specs.designCount || 0} · Roadmap ${rm.completed || 0}/${rm.total || 0}`)
          ),
          el(
            "div",
            { className: "kpi-card", style: { "--kpi-accent": "var(--warn)" } },
            el("div", { className: "kpi-label" }, "本地 Worktree", el("span", { className: ws.worktreesRemovable ? "pill pill-ok" : "pill" }, `${ws.worktreesRemovable || 0} 可清理`)),
            el("div", { className: "kpi-main-row" }, el("div", { className: "kpi-value" }, `${ws.worktreesTotal || 0}`)),
            el("div", { className: "kpi-foot" }, `KEEP ${ws.worktreesKeep || 0} · Desktop ${ws.worktreesDesktop || 0}`)
          ),
          el(
            "div",
            { className: "kpi-card", style: { "--kpi-accent": "var(--accent)" } },
            el("div", { className: "kpi-label" }, "代码脉搏 (8周)", el("span", { className: "pill pill-accent" }, "Git")),
            el("div", { className: "kpi-main-row" }, el("div", { className: "kpi-value" }, `${(charts.heatmap && charts.heatmap.totalCommits) || 0}`), buildSparkline(velCommits, "var(--accent)")),
            el("div", { className: "kpi-foot" }, `Autopilot ${ws.autopilotRunning || 0} 运行 · 证据 ${ws.evidenceTotal || 0}`)
          ),
          el(
            "div",
            { className: "kpi-card", style: { "--kpi-accent": "var(--teal)" } },
            el("div", { className: "kpi-label" }, `近 ${(snapshot.metrics && snapshot.metrics.stats && snapshot.metrics.stats.days) || 30} 天合并`, el("span", { className: "pill" }, "Merge")),
            el("div", { className: "kpi-main-row" }, el("div", { className: "kpi-value" }, `${mw.merged || 0}`), buildSparkline(dailyTotals, "var(--teal)")),
            el("div", { className: "kpi-foot" }, `Held ${mw.held || 0} · Failed ${mw.failed || 0}`)
          )
        )
      )
    );

    // Row 3: Sprint Burndown/Burnup + Status Distribution Donut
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
          el("h2", { className: "card-title" }, state.burndownMode === "burnup" ? "冲刺燃起图 (Burnup)" : "冲刺燃尽图 (Burndown)"),
          el("div", { className: "card-sub" }, `范围: ${bd.scopeName || "—"} · 总计 ${bd.totalScope || 0} · 剩余 ${bd.remainingNow || 0}`)
        ),
        el(
          "div",
          { className: "seg-group", role: "group", "aria-label": "切换燃尽图或燃起图" },
          el("button", { type: "button", className: "seg-btn", "aria-pressed": state.burndownMode === "burndown" ? "true" : "false", onClick: () => { state.burndownMode = "burndown"; renderOverview(); } }, "燃尽图"),
          el("button", { type: "button", className: "seg-btn", "aria-pressed": state.burndownMode === "burnup" ? "true" : "false", onClick: () => { state.burndownMode = "burnup"; renderOverview(); } }, "燃起图")
        )
      ),
      buildBurndownChart(bd, state.burndownMode),
      el(
        "div",
        { className: "legend-row", style: { marginBlockStart: "0.55rem" } },
        el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: state.burndownMode === "burnup" ? "var(--ok)" : "var(--accent)" } }), state.burndownMode === "burnup" ? "累计完成" : "实际剩余"),
        el("span", { className: "legend-item" }, el("span", { className: "legend-dash" }), state.burndownMode === "burnup" ? "范围总量" : "理想燃尽基线"),
        el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--danger)" } }), "今日")
      )
    );

    const donutCard = el(
      "div",
      { className: "card" },
      el(
        "div",
        { className: "card-header" },
        el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, "任务状态分布环"), el("div", { className: "card-sub" }, "悬停色块查看精确数量与占比")),
        el("button", { type: "button", className: "btn btn-sm", onClick: () => selectTab("board", false) }, "进入看板 →")
      ),
      buildDonutChart(charts.statusDonut || [], t.total || (rm.total || 0), "总工作项", "任务状态分布环形图")
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col" }, burndownCard, donutCard)));

    // Row 4: Delivery Pipeline Funnel + 12-Week Activity Heatmap
    const funnelCard = el(
      "div",
      { className: "card" },
      el(
        "div",
        { className: "card-header" },
        el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, "研发交付漏斗图"), el("div", { className: "card-sub" }, "从需求池到执行、PR 评审直至最终交付的转化漏斗")),
        el("button", { type: "button", className: "btn btn-sm", onClick: () => selectTab("timeline", false) }, "甘特与分析 →")
      ),
      buildFunnelChart(charts.funnel || [])
    );

    const heatmapCard = el(
      "div",
      { className: "card" },
      el(
        "div",
        { className: "card-header" },
        el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, "近 12 周项目活跃热力图"), el("div", { className: "card-sub" }, "结合本地 Git 提交与 qstack 工作流事件"))
      ),
      buildHeatmapChart(charts.heatmap || {})
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col two-col-even" }, funnelCard, heatmapCard)));

    // Row 5: Active Tasks Spotlight + Recent Commits
    const activeTasks = (snapshot.tasks || []).filter((x) => !x.completed).slice(0, 6);
    const activeCard = el(
      "div",
      { className: "card" },
      el(
        "div",
        { className: "card-header" },
        el("h2", { className: "card-title" }, "进行中与待推进任务"),
        el("button", { type: "button", className: "btn btn-sm", onClick: () => selectTab("board", false) }, "查看全部 →")
      ),
      activeTasks.length
        ? el("div", { className: "stack" }, activeTasks.map((task) => buildTaskCard(task)))
        : el("div", { className: "empty-state" }, "当前没有未完成的 GitHub 任务（或处于离线模式）。")
    );

    const commits = (snapshot.metrics && snapshot.metrics.recentCommits) || [];
    const commitsCard = el(
      "div",
      { className: "card" },
      el("div", { className: "card-header" }, el("h2", { className: "card-title" }, "近期代码提交脉搏"), el("span", { className: "card-sub mono" }, (snapshot.project && snapshot.project.currentBranch) || "")),
      commits.length
        ? el(
            "div",
            null,
            commits.slice(0, 8).map((c) =>
              el(
                "div",
                { className: "commit-row" },
                el("code", { className: "pill" }, c.shortSha),
                el("span", { style: { flex: "1", minInlineSize: "0" } }, c.subject),
                el("span", { className: "card-sub", style: { whiteSpace: "nowrap" } }, `${c.author} · ${formatTime(c.date)}`)
              )
            )
          )
        : el("div", { className: "empty-state" }, "暂无本地提交历史")
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col" }, activeCard, commitsCard)));
  }

  /* ---- Tab 2: Gantt Timeline & PM Analytics ---- */
  function renderTimeline() {
    const host = document.getElementById("panel-timeline-inner");
    if (!host) return;
    clearNode(host);

    const charts = snapshot.charts || {};
    const gantt = charts.gantt || {};

    // Full-width Interactive Gantt Chart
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
            el("h2", { className: "card-title" }, "项目甘特排期图 (Gantt Timeline)"),
            el("div", { className: "card-sub" }, `时间范围 ${gantt.minDate || "—"} 至 ${gantt.maxDate || "—"} · 点击任意进度条查看任务或需求详情`)
          ),
          el(
            "div",
            { className: "seg-group", role: "group", "aria-label": "筛选甘特图工作项类型" },
            [
              ["all", "全部"],
              ["task", "任务"],
              ["spec", "需求"],
              ["roadmap", "里程碑"],
            ].map(([val, lbl]) =>
              el(
                "button",
                {
                  type: "button",
                  className: "seg-btn",
                  "aria-pressed": state.ganttFilter === val ? "true" : "false",
                  onClick: () => {
                    state.ganttFilter = val;
                    renderTimeline();
                  },
                },
                lbl
              )
            )
          )
        ),
        buildGanttChart(gantt),
        el(
          "div",
          { className: "legend-row", style: { marginBlockStart: "0.65rem" } },
          el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--ok)" } }), "已完成"),
          el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--warn)" } }), "进行中"),
          el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--info)" } }), "待开始"),
          el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--violet)" } }), "需求规格 Spec"),
          el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--danger)" } }), "今日基准线")
        )
      )
    );

    // Weekly Velocity + Team Workload
    const velCard = el(
      "div",
      { className: "card" },
      el(
        "div",
        { className: "card-header" },
        el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, "周交付速度与代码趋势 (Velocity)"), el("div", { className: "card-sub" }, "近 8 个 ISO 周新增 vs 完成任务与提交趋势"))
      ),
      buildVelocityChart(charts.velocity || []),
      el(
        "div",
        { className: "legend-row", style: { marginBlockStart: "0.55rem" } },
        el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--info)" } }), "新增任务"),
        el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--ok)" } }), "完成任务"),
        el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--violet)" } }), "提交趋势曲线")
      )
    );

    const workloadCard = el(
      "div",
      { className: "card" },
      el(
        "div",
        { className: "card-header" },
        el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, "团队成员工作负载分布"), el("div", { className: "card-sub" }, "按负责人统计已完成 / 进行中 / 待开始堆叠条"))
      ),
      buildWorkloadChart(charts.workload || [])
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col" }, velCard, workloadCard)));

    // Area / Phase Progress + Label Distribution
    const areas = charts.byArea || [];
    const areaCard = el(
      "div",
      { className: "card stack" },
      el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, "模块领域 / 阶段完成矩阵"), el("div", { className: "card-sub" }, "来自需求文档子目录或 Roadmap 阶段"))),
      areas.length
        ? el(
            "div",
            { className: "stack" },
            areas.map((a) => barRow(a.name, `${a.completed}/${a.total} (${a.completionPct}%)`, a.completionPct, a.completionPct >= 100 ? "bar-fill-ok" : "bar-fill-violet", true))
          )
        : el("div", { className: "empty-state" }, "暂无领域或阶段数据")
    );

    const labels = charts.byLabel || [];
    const labelCard = el(
      "div",
      { className: "card stack" },
      el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, "任务标签分类进度"), el("div", { className: "card-sub" }, "各类标签的任务总量与完成占比"))),
      labels.length
        ? el(
            "div",
            { className: "stack" },
            labels.map((lb) => barRow(lb.name, `✓ ${lb.completed} / 共 ${lb.total} (${lb.completionPct}%)`, lb.completionPct, lb.completionPct >= 100 ? "bar-fill-ok" : "bar-fill-info", true))
          )
        : el("div", { className: "empty-state" }, "暂无任务标签统计")
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col two-col-even" }, areaCard, labelCard)));
  }

  /* ---- Task Card Builder ---- */
  function buildTaskCard(task) {
    const badges = [];
    if (task.sprint) badges.push(el("span", { className: "pill pill-accent" }, task.sprint));
    if (task.subIssues && task.subIssues.total > 0) {
      badges.push(el("span", { className: "pill num" }, `子任务 ${task.subIssues.completed}/${task.subIssues.total}`));
    }
    if (task.acceptanceCriteria && task.acceptanceCriteria.total > 0) {
      badges.push(el("span", { className: "pill num" }, `AC ${task.acceptanceCriteria.completed}/${task.acceptanceCriteria.total}`));
    }
    if (task.linkedPrs && task.linkedPrs.length) {
      const p = task.linkedPrs[0];
      badges.push(el("span", { className: p.state === "MERGED" ? "pill pill-ok" : "pill pill-info" }, `PR #${p.number}`));
      const ciPill = pillForPrChecks(p.checks);
      if (ciPill) badges.push(ciPill);
    }
    if (task.worktree) badges.push(el("span", { className: "pill pill-violet" }, `WT: ${task.worktree.branch}`));
    if (task.reqDoc) badges.push(el("span", { className: "pill pill-violet" }, task.reqDoc.id));

    return el(
      "button",
      { type: "button", className: "task-card", onClick: () => openTaskDetail(task) },
      el("div", { className: "task-card-top" }, el("span", { className: "mono" }, `#${task.number}`), pillForStatus(task.boardStatus, task.completed)),
      el("div", { className: "task-card-title" }, task.title),
      barRow(progressSourceLabel(task.progressSource), `${task.progressPct}%`, task.progressPct, task.completed ? "bar-fill-ok" : "bar-fill"),
      badges.length ? el("div", { className: "task-card-meta" }, badges) : null,
      task.latestStatusNote ? el("div", { className: "task-note-preview" }, String(task.latestStatusNote.body || "").replace(/\*\*([^*]+)\*\*/g, "$1")) : null
    );
  }

  /* ---- Tab 3: Board & Tasks ---- */
  function renderBoard() {
    const host = document.getElementById("panel-board-inner");
    if (!host) return;
    clearNode(host);

    const filters = snapshot.filters || {};
    const p = snapshot.project || {};

    const mkSelect = (label, value, options, onChange) =>
      el(
        "select",
        {
          className: "select",
          "aria-label": label,
          onChange: (e) => {
            onChange(e.target.value);
            renderBoard();
          },
        },
        options.map((opt) => el("option", { value: opt.value, selected: opt.value === value }, opt.label))
      );

    const statusOpts = [{ value: "all", label: "全部状态" }].concat((filters.statuses || []).map((st) => ({ value: st, label: st })));
    const sprintOpts = [{ value: "all", label: "全部 Sprint" }, { value: "__none__", label: "未分配 Sprint" }].concat(
      (filters.sprints || []).map((sp) => ({ value: sp, label: sp === p.currentSprint ? `${sp} (当前)` : sp }))
    );
    const assigneeOpts = [{ value: "all", label: "全部负责人" }].concat((filters.assignees || []).map((a) => ({ value: a, label: `@${a}` })));
    const labelOpts = [{ value: "all", label: "全部标签" }].concat((filters.labels || []).map((lb) => ({ value: lb, label: lb })));

    const filtered = getFilteredTasks();
    const doneCnt = filtered.filter((x) => x.completed).length;
    const openCnt = filtered.length - doneCnt;

    host.appendChild(
      el(
        "div",
        { className: "filter-bar" },
        el(
          "div",
          { className: "filter-group" },
          el(
            "div",
            { className: "seg-group", role: "group", "aria-label": "按完成度筛选" },
            [
              ["all", `全部 (${(snapshot.tasks || []).length})`],
              ["incomplete", `未完成 (${((snapshot.summary && snapshot.summary.tasks && snapshot.summary.tasks.incomplete) || 0)})`],
              ["completed", `已完成 (${((snapshot.summary && snapshot.summary.tasks && snapshot.summary.tasks.completed) || 0)})`],
            ].map(([val, text]) =>
              el(
                "button",
                {
                  type: "button",
                  className: "seg-btn",
                  "aria-pressed": state.completionFilter === val ? "true" : "false",
                  onClick: () => {
                    state.completionFilter = val;
                    renderBoard();
                  },
                },
                text
              )
            )
          ),
          mkSelect("状态筛选", state.statusFilter, statusOpts, (v) => { state.statusFilter = v; }),
          mkSelect("Sprint 筛选", state.sprintFilter, sprintOpts, (v) => { state.sprintFilter = v; }),
          mkSelect("负责人筛选", state.assigneeFilter, assigneeOpts, (v) => { state.assigneeFilter = v; }),
          mkSelect("标签筛选", state.labelFilter, labelOpts, (v) => { state.labelFilter = v; })
        ),
        el(
          "div",
          { className: "filter-group" },
          mkSelect(
            "排序方式",
            state.sortBy,
            [
              { value: "number", label: "按编号排序" },
              { value: "progress", label: "按进度排序" },
              { value: "updated", label: "按最近更新" },
            ],
            (v) => { state.sortBy = v; }
          ),
          el(
            "div",
            { className: "seg-group", role: "group", "aria-label": "切换看板或表格视图" },
            el("button", { type: "button", className: "seg-btn", "aria-pressed": state.boardView === "kanban" ? "true" : "false", onClick: () => { state.boardView = "kanban"; renderBoard(); } }, "看板"),
            el("button", { type: "button", className: "seg-btn", "aria-pressed": state.boardView === "table" ? "true" : "false", onClick: () => { state.boardView = "table"; renderBoard(); } }, "列表")
          )
        )
      )
    );

    if (!filtered.length) {
      host.appendChild(
        el(
          "div",
          { className: "empty-state" },
          (snapshot.tasks || []).length
            ? "当前筛选条件下没有匹配的任务，请调整筛选条件或搜索词。"
            : "暂无 GitHub Issues 数据。确认已登录 gh CLI 且未开启 --offline，或在「需求与规划」中查看本地 Specs/Roadmap。"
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
            items.length ? items.map((task) => buildTaskCard(task)) : el("div", { className: "card-sub", style: { padding: "0.75rem 0.25rem", textAlign: "center" } }, "空")
          )
        );
      }
      host.appendChild(el("div", { className: "kanban-grid" }, ...cols));
    } else {
      const tableStyle = {
        "--label-2": '"状态"',
        "--label-3": '"进度"',
        "--label-4": '"Sprint"',
        "--label-5": '"AC / 子任务"',
        "--label-6": '"PR / 本地"',
        "--label-7": '"负责人"',
      };
      host.appendChild(
        el(
          "div",
          { className: "table-wrapper", tabindex: "0", role: "region", "aria-labelledby": "tasks-table-cap" },
          el(
            "table",
            { className: "data-table", style: tableStyle },
            el("caption", { id: "tasks-table-cap" }, `匹配 ${filtered.length} 个任务（未完成 ${openCnt} · 已完成 ${doneCnt}），点击任意行查看详情`),
            el(
              "thead",
              null,
              el(
                "tr",
                null,
                el("th", { scope: "col" }, "任务"),
                el("th", { scope: "col" }, "状态"),
                el("th", { scope: "col" }, "进度"),
                el("th", { scope: "col" }, "Sprint"),
                el("th", { scope: "col" }, "AC / 子任务"),
                el("th", { scope: "col" }, "PR / 本地"),
                el("th", { scope: "col" }, "负责人")
              )
            ),
            el(
              "tbody",
              null,
              filtered.map((task) =>
                el(
                  "tr",
                  { className: "clickable", onClick: () => openTaskDetail(task) },
                  el("th", { scope: "row" }, el("span", { className: "mono", style: { marginInlineEnd: "0.4rem" } }, `#${task.number}`), task.title),
                  el("td", null, pillForStatus(task.boardStatus, task.completed)),
                  el("td", { style: { minInlineSize: "135px" } }, barRow(progressSourceLabel(task.progressSource), `${task.progressPct}%`, task.progressPct, task.completed ? "bar-fill-ok" : "bar-fill")),
                  el("td", null, task.sprint ? el("span", { className: "pill pill-accent" }, task.sprint) : "—"),
                  el("td", { className: "num" }, `AC ${task.acceptanceCriteria.completed}/${task.acceptanceCriteria.total} · 子 ${task.subIssues.completed}/${task.subIssues.total}`),
                  el(
                    "td",
                    null,
                    el(
                      "div",
                      { className: "task-card-meta" },
                      (task.linkedPrs || []).slice(0, 2).map((pr) => el("span", { className: pr.state === "MERGED" ? "pill pill-ok" : "pill pill-info" }, `PR #${pr.number}`)),
                      task.worktree ? el("span", { className: "pill pill-violet" }, "WT") : null
                    )
                  ),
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

    // Visual Milestone Stepper for Roadmap
    if (roadmap.phases && roadmap.phases.length) {
      host.appendChild(
        el(
          "div",
          { className: "card" },
          el(
            "div",
            { className: "card-header" },
            el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, "里程碑路线图 (Milestone Roadmap)"), el("div", { className: "card-sub mono" }, roadmap.file || "")),
            el("span", { className: "pill pill-ok num" }, `总完成 ${roadmap.completed}/${roadmap.total} (${formatPct(roadmap.pct)})`)
          ),
          el(
            "div",
            { className: "milestone-track" },
            roadmap.phases.map((ph, idx) =>
              el(
                "div",
                { className: `milestone-node ${(ph.pct || 0) >= 100 ? "milestone-node-done" : ""}` },
                el(
                  "div",
                  { className: "row-between" },
                  el("span", { className: (ph.pct || 0) >= 100 ? "pill pill-ok" : "pill pill-accent" }, `M${idx + 1}`),
                  el("strong", { className: "mono num" }, formatPct(ph.pct || 0))
                ),
                el("div", { style: { fontWeight: "700", fontSize: "0.86rem" } }, ph.name),
                barRow(`${ph.completed}/${ph.total} 项`, formatPct(ph.pct || 0), ph.pct || 0, (ph.pct || 0) >= 100 ? "bar-fill-ok" : "bar-fill")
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
                el("summary", { style: { cursor: "pointer", fontSize: "0.84rem", fontWeight: "700", paddingBlock: "0.3rem" } }, `${ph.name} (${ph.completed}/${ph.total})`),
                el(
                  "ul",
                  { className: "checklist", style: { marginBlockStart: "0.45rem" } },
                  ph.items
                    .filter((it) => !q || it.title.toLowerCase().includes(q))
                    .map((it) =>
                      el(
                        "li",
                        { className: "check-item" },
                        el("span", { className: `check-box ${it.done ? "done" : ""}`, "aria-hidden": "true" }, it.done ? "✓" : ""),
                        el("span", { className: `check-text ${it.done ? "done" : ""}`, style: { flex: "1" } }, it.title),
                        it.tag ? el("span", { className: "pill pill-warn" }, it.tag) : null,
                        it.owner ? el("span", { className: "pill" }, `@${it.owner}`) : null,
                        it.due ? el("span", { className: "pill" }, it.due) : null
                      )
                    )
                )
              )
            )
          )
        )
      );
    }

    // Requirement docs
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
          el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, `需求文档与交付规格 (${reqs.length})`), el("div", { className: "card-sub mono" }, specs.requirementDir || "未配置 spec.large.requirementDir")),
          el(
            "div",
            { className: "seg-group", role: "group", "aria-label": "需求状态筛选" },
            [["all", "全部"], ["incomplete", "未完成"], ["completed", "已完成"]].map(([val, lbl]) =>
              el("button", { type: "button", className: "seg-btn", "aria-pressed": state.specFilter === val ? "true" : "false", onClick: () => { state.specFilter = val; renderSpecs(); } }, lbl)
            )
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
                    "--label-2": '"领域"',
                    "--label-3": '"状态"',
                    "--label-4": '"AC 进度"',
                    "--label-5": '"关联 Issue"',
                    "--label-6": '"规模 / 设计稿"',
                  },
                },
                el("caption", { id: "specs-table-cap" }, `扫描目录 ${specs.requirementDir || ""} · 点击任意行查看完整 AC 列表`),
                el("thead", null, el("tr", null, el("th", { scope: "col" }, "需求文档"), el("th", { scope: "col" }, "领域"), el("th", { scope: "col" }, "状态"), el("th", { scope: "col" }, "AC 进度"), el("th", { scope: "col" }, "关联 Issue"), el("th", { scope: "col" }, "规模 / 设计稿"))),
                el(
                  "tbody",
                  null,
                  filteredReqs.map((r) =>
                    el(
                      "tr",
                      { className: "clickable", onClick: () => openSpecDetail(r) },
                      el("th", { scope: "row" }, el("div", null, el("span", { className: "pill pill-violet", style: { marginInlineEnd: "0.4rem" } }, r.id), r.title), el("div", { className: "card-sub mono" }, r.path)),
                      el("td", null, r.area),
                      el("td", null, r.status === "completed" ? el("span", { className: "pill pill-ok" }, "✓ 已完成") : r.status === "in_progress" ? el("span", { className: "pill pill-warn" }, "◐ 进行中") : el("span", { className: "pill pill-info" }, "○ 规划中")),
                      el("td", { style: { minInlineSize: "130px" } }, r.acceptanceCriteria.total > 0 ? barRow(`${r.acceptanceCriteria.completed}/${r.acceptanceCriteria.total}`, formatPct(r.acceptanceCriteria.pct), r.acceptanceCriteria.pct, "bar-fill-violet") : "—"),
                      el("td", null, r.linkedIssue ? el("span", null, safeLink(`#${r.linkedIssue.number}`, r.linkedIssue.url), " ", pillForStatus(r.linkedIssue.boardStatus, r.linkedIssue.state === "CLOSED")) : r.issue ? el("span", { className: "mono" }, `#${r.issue}`) : "—"),
                      el("td", null, el("div", { className: "task-card-meta" }, el("span", { className: r.overMaxLines ? "pill pill-danger" : "pill" }, `${r.lines}/${r.maxLines}L`), r.design ? el("span", { className: r.design.exists ? "pill pill-ok" : "pill pill-danger" }, r.design.exists ? "Design ✓" : "Design 缺失") : null))
                    )
                  )
                )
              )
            )
          : el("div", { className: "empty-state" }, "未扫描到需求文档。可在 .claude/qstack.json 中配置 spec.large.requirementDir 与 dashboard.roadmapFile。")
      )
    );

    // Wayfinder Frontier Donut & ADRs
    const wfTotal = wf.maps.reduce((a, m) => a + m.decisionsCount + m.fogCount + m.outOfScopeCount, 0);
    const wfSlices = wfTotal > 0
      ? [
          { name: "已决策 (Decisions)", count: wf.maps.reduce((a, m) => a + m.decisionsCount, 0), pct: Math.round((wf.maps.reduce((a, m) => a + m.decisionsCount, 0) / wfTotal) * 100), tone: "ok" },
          { name: "探索迷雾 (Fog)", count: wf.maps.reduce((a, m) => a + m.fogCount, 0), pct: Math.round((wf.maps.reduce((a, m) => a + m.fogCount, 0) / wfTotal) * 100), tone: "violet" },
          { name: "范围外 (Out of scope)", count: wf.maps.reduce((a, m) => a + m.outOfScopeCount, 0), pct: Math.round((wf.maps.reduce((a, m) => a + m.outOfScopeCount, 0) / wfTotal) * 100), tone: "warn" },
        ].filter((x) => x.count > 0)
      : [];

    const wfCard = el(
      "div",
      { className: "card stack" },
      el("div", { className: "card-header" }, el("h2", { className: "card-title" }, "Wayfinder 探索前沿图")),
      wfSlices.length ? buildDonutChart(wfSlices, wfTotal, "决策节点", "Wayfinder 决策前沿环形图") : null,
      wf.maps.length
        ? el(
            "div",
            { className: "stack" },
            wf.maps.map((m) =>
              el(
                "div",
                { className: "note-box" },
                el("div", { className: "row-between" }, safeLink(`#${m.number} ${m.title}`, m.url), el("span", { className: "pill pill-violet" }, `已决 ${m.decisionsCount} · 迷雾 ${m.fogCount}`)),
                m.destination ? el("div", { className: "card-sub", style: { marginBlockStart: "0.3rem" } }, `目标: ${m.destination}`) : null
              )
            )
          )
        : el("div", { className: "card-sub" }, "当前无 wayfinder:map 探索地图。")
    );

    const adrCard = el(
      "div",
      { className: "card stack" },
      el("div", { className: "card-header" }, el("h2", { className: "card-title" }, `架构决策记录 ADRs (${(specs.adrs || []).length})`)),
      (specs.adrs || []).length
        ? el(
            "div",
            { className: "stack" },
            specs.adrs.map((adr) =>
              el("div", { className: "check-item row-between" }, el("div", null, el("div", null, adr.title), el("div", { className: "card-sub mono" }, adr.path)), el("span", { className: "pill pill-ok" }, adr.status))
            )
          )
        : el("div", { className: "card-sub" }, "未配置 docs.adrDir 或目录下无 ADR 文档。")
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
      ? el("button", { type: "button", className: "btn btn-sm btn-primary", disabled: removableCount === 0 || state.busy, onClick: openSweepDialog }, `清理可移除 Worktree (${removableCount})`)
      : el("button", { type: "button", className: "btn btn-sm", onClick: () => copyCommand("qstack worktree sweep --apply", "清理命令") }, "复制清理命令");

    host.appendChild(
      el(
        "div",
        { className: "card stack" },
        el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, `关联 Worktrees (${worktrees.length})`), el("div", { className: "card-sub" }, "自动保护 Desktop App (.claude/worktrees/*) 与未合并改动")), sweepAction),
        worktrees.length
          ? el(
              "div",
              { className: "table-wrapper", tabindex: "0", role: "region", "aria-labelledby": "wt-table-cap" },
              el(
                "table",
                { className: "data-table", style: { "--label-2": '"状态"', "--label-3": '"关联任务"', "--label-4": '"已合并"', "--label-5": '"脏文件 / Ahead"', "--label-6": '"说明"' } },
                el("caption", { id: "wt-table-cap" }, "本地关联 Git Worktree 状态列表"),
                el("thead", null, el("tr", null, el("th", { scope: "col" }, "分支 / 路径"), el("th", { scope: "col" }, "状态"), el("th", { scope: "col" }, "关联任务"), el("th", { scope: "col" }, "已合并"), el("th", { scope: "col" }, "脏文件 / Ahead"), el("th", { scope: "col" }, "原因 / 遗留"))),
                el(
                  "tbody",
                  null,
                  worktrees.map((w) =>
                    el(
                      "tr",
                      null,
                      el("th", { scope: "row" }, el("div", { className: "mono" }, w.label), el("div", { className: "card-sub mono" }, w.path)),
                      el("td", null, pillForWorktreeStatus(w.status)),
                      el("td", null, w.issueNumber ? el("span", { className: "pill pill-accent" }, `#${w.issueNumber}`) : "—"),
                      el("td", null, w.merged ? el("span", { className: "pill pill-ok" }, "Yes") : "No"),
                      el("td", { className: "mono num" }, `dirty=${w.dirty} · ahead=${w.ahead === null || w.ahead === undefined ? "?" : w.ahead}`),
                      el("td", null, (w.reasons || []).join("; ") || "可安全移除")
                    )
                  )
                )
              )
            )
          : el("div", { className: "empty-state" }, "当前主仓库外没有活跃的 linked worktree。")
      )
    );

    host.appendChild(
      el(
        "div",
        { className: "card stack" },
        el("div", { className: "card-header" }, el("h2", { className: "card-title" }, `Autopilot 运行与决策轨迹 (${runs.length})`)),
        runs.length
          ? el(
              "div",
              { className: "stack" },
              runs.map((r) => {
                const c = r.counters || {};
                const lim = r.limits || {};
                return el(
                  "div",
                  { className: "card", style: { background: "var(--surface-2)", boxShadow: "none" } },
                  el(
                    "div",
                    { className: "row-between" },
                    el("div", null, el("strong", { className: "mono" }, r.id), r.issue ? el("span", { className: "pill pill-accent", style: { marginInlineStart: "0.45rem" } }, `#${r.issue}`) : null),
                    el("div", { className: "task-card-meta" }, pillForAutopilotStatus(r.status), r.trailOk === true ? el("span", { className: "pill pill-ok" }, `Trail OK (${r.trailTotalRows})`) : r.trailOk === false ? el("span", { className: "pill pill-danger" }, "Trail 审计异常") : null)
                  ),
                  el("div", { style: { marginBlock: "0.45rem", fontWeight: "600" } }, r.goal),
                  el("div", { className: "card-sub", style: { marginBlockEnd: "0.6rem" } }, `Exit Predicate: ${r.predicate}`),
                  el(
                    "div",
                    { className: "two-col two-col-even" },
                    barRow("迭代进度", `${c.iterations || 0}/${lim.maxIterations || 0} (kept=${c.kept || 0}, reverted=${c.reverted || 0})`, r.iterPct, "bar-fill"),
                    barRow("时间预算", `${r.elapsedMinutes || 0}m / ${lim.budgetMinutes || 0}m`, r.budgetPct, r.budgetPct >= 85 ? "bar-fill-warn" : "bar-fill-info")
                  ),
                  r.stopReason ? el("div", { className: "card-sub", style: { marginBlockStart: "0.45rem", color: "var(--warn)" } }, `暂停/停止原因: ${r.stopReason}`) : null,
                  r.trailRows && r.trailRows.length
                    ? el(
                        "details",
                        { style: { marginBlockStart: "0.65rem" } },
                        el("summary", { style: { cursor: "pointer", fontSize: "0.82rem", fontWeight: "600" } }, `展开 decisions.tsv 决策轨迹 (${r.trailRows.length} 行)`),
                        el(
                          "div",
                          { className: "table-wrapper", tabindex: "0", role: "region", "aria-label": `${r.id} 决策轨迹`, style: { marginBlockStart: "0.5rem" } },
                          el(
                            "table",
                            { className: "data-table", style: { "--label-2": '"阶段"', "--label-3": '"决策"', "--label-4": '"证据"', "--label-5": '"结果"' } },
                            el("thead", null, el("tr", null, el("th", null, "时间"), el("th", null, "阶段"), el("th", null, "决策"), el("th", null, "证据"), el("th", null, "结果"))),
                            el("tbody", null, r.trailRows.map((row) => el("tr", null, el("th", { className: "mono" }, formatTime(row.ts)), el("td", null, el("span", { className: "pill" }, row.phase)), el("td", null, row.decision), el("td", { className: "mono" }, row.evidence), el("td", null, row.result))))
                          )
                        )
                      )
                    : null
                );
              })
            )
          : el("div", { className: "empty-state" }, "尚无 Autopilot 运行记录（使用 ", el("code", null, "qstack autopilot start"), " 启动受控自主循环）。")
      )
    );

    const hc = ev.headCheck;
    const headBadges = [];
    if (hc) {
      headBadges.push(el("span", { className: hc.ok ? "pill pill-ok" : "pill pill-danger" }, hc.ok ? `✓ HEAD ${hc.sha.slice(0, 8)} 证据通过` : `✕ HEAD ${hc.sha.slice(0, 8)} 证据未满足`));
      for (const k of hc.required || []) {
        const matched = (hc.matchedBy || {})[k];
        const failed = (hc.failed || []).includes(k);
        const missing = (hc.missing || []).includes(k);
        headBadges.push(el("span", { className: missing || failed ? "pill pill-danger" : "pill pill-ok" }, missing ? `${k}: 缺失` : failed ? `${k}: 失败` : `${k}: ${matched}`));
      }
    }

    host.appendChild(
      el(
        "div",
        { className: "card stack" },
        el("div", { className: "card-header" }, el("h2", { className: "card-title" }, `SHA 绑定验证证据 Ledger (${ev.total || 0})`), el("div", { className: "task-card-meta" }, headBadges)),
        (ev.recent || []).length
          ? el(
              "div",
              { className: "table-wrapper", tabindex: "0", role: "region", "aria-labelledby": "ev-table-cap" },
              el(
                "table",
                { className: "data-table", style: { "--label-2": '"SHA"', "--label-3": '"类型"', "--label-4": '"结果"', "--label-5": '"摘要"' } },
                el("caption", { id: "ev-table-cap" }, "最近记录的验证证据（支持 clean rebase patch-id 延续）"),
                el("thead", null, el("tr", null, el("th", null, "时间"), el("th", null, "Commit"), el("th", null, "类型"), el("th", null, "状态"), el("th", null, "摘要"))),
                el("tbody", null, ev.recent.slice(0, 25).map((rec) => el("tr", null, el("th", { className: "mono" }, formatTime(rec.ts)), el("td", { className: "mono" }, String(rec.sha || "").slice(0, 10)), el("td", null, el("span", { className: "pill" }, rec.kind)), el("td", null, el("span", { className: rec.status === "pass" ? "pill pill-ok" : "pill pill-danger" }, rec.status)), el("td", null, rec.summary, rec.backend ? el("span", { className: "pill", style: { marginInlineStart: "0.4rem" } }, rec.backend) : null))))
              )
            )
          : el("div", { className: "empty-state" }, "尚无验证证据记录（使用 ", el("code", null, "qstack evidence record --kind test|review ..."), " 记录）。")
      )
    );

    if (trails.length) {
      host.appendChild(
        el(
          "div",
          { className: "card stack" },
          el("div", { className: "card-header" }, el("h2", { className: "card-title" }, `独立决策轨迹 (${trails.length})`)),
          trails.map((tr) => el("div", { className: "check-item row-between" }, el("div", null, el("strong", null, tr.label), el("div", { className: "card-sub mono" }, tr.path)), el("span", { className: tr.ok ? "pill pill-ok" : "pill pill-warn" }, `${tr.totalRows} 行 · ${tr.ok ? "OK" : "需检查"}`)))
        )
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
    const tr = st.trials || {};

    host.appendChild(
      el(
        "section",
        { className: "kpi-container" },
        el(
          "div",
          { className: "kpi-grid" },
          el("div", { className: "kpi-card", style: { "--kpi-accent": "var(--accent)" } }, el("div", { className: "kpi-label" }, `事件总数 (${st.days || 30}天)`), el("div", { className: "kpi-value" }, String(st.totalEvents || 0)), el("div", { className: "kpi-foot" }, `Repo: ${st.repo || "all"}`)),
          el("div", { className: "kpi-card", style: { "--kpi-accent": "var(--info)" } }, el("div", { className: "kpi-label" }, "任务流转"), el("div", { className: "kpi-value" }, `${(st.tasks && st.tasks.completed) || 0} / ${(st.tasks && st.tasks.started) || 0}`), el("div", { className: "kpi-foot" }, `Done / Started · Board sync ${(st.boardSync && st.boardSync.synced) || 0}`)),
          el("div", { className: "kpi-card", style: { "--kpi-accent": "var(--ok)" } }, el("div", { className: "kpi-label" }, "Merge Watch"), el("div", { className: "kpi-value" }, `${mw.merged || 0} 合并`), el("div", { className: "kpi-foot" }, `Held ${mw.held || 0} · Failed ${mw.failed || 0}`)),
          el("div", { className: "kpi-card", style: { "--kpi-accent": "var(--violet)" } }, el("div", { className: "kpi-label" }, "Autopilot 熔断与完成"), el("div", { className: "kpi-value" }, `${ap.completed || 0} 完成`), el("div", { className: "kpi-foot" }, `Ticks ${ap.ticks || 0} · Breakers ${ap.breakers || 0}`)),
          el("div", { className: "kpi-card", style: { "--kpi-accent": "var(--warn)" } }, el("div", { className: "kpi-label" }, "Arena / Swarm 试跑"), el("div", { className: "kpi-value" }, String(tr.total || 0)), el("div", { className: "kpi-foot" }, Object.entries(tr.bySkill || {}).map(([k, v]) => `${k}=${v}`).join(", ") || "无记录"))
        )
      )
    );

    const chartCard = el(
      "div",
      { className: "card" },
      el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, "每日工作流活跃柱状图（近 14 天）"), el("div", { className: "card-sub" }, "绿=含合并 · 橙=含 Hold · 蓝=常规事件"))),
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
      el("div", { className: "card-header" }, el("h2", { className: "card-title" }, "Merge Watch 分布与 Hold 原因")),
      mwSlices.length ? buildDonutChart(mwSlices, mwTot, "Merge 检测", "Merge Watch 结果分布图") : null,
      reasons.length
        ? el("div", { className: "stack" }, reasons.map(([reason, count]) => barRow(reason, `${count}x`, Math.min(100, Math.round((count / Math.max(1, mw.total || count)) * 100)), "bar-fill-warn")))
        : el("div", { className: "card-sub" }, "统计窗口内无 Merge Hold / 失败阻断记录。"),
      Object.keys(ev.byKind || {}).length
        ? el("div", { className: "task-card-meta", style: { marginBlockStart: "0.35rem" } }, Object.entries(ev.byKind).map(([k, v]) => el("span", { className: "pill pill-info" }, `${k}: ${v}`)))
        : null
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col" }, chartCard, reasonsCard)));

    const recentEv = m.recentEvents || [];
    host.appendChild(
      el(
        "div",
        { className: "card stack" },
        el("div", { className: "card-header" }, el("h2", { className: "card-title" }, `最近工作流事件日志 (${recentEv.length})`)),
        recentEv.length
          ? el(
              "div",
              { className: "table-wrapper", tabindex: "0", role: "region", "aria-labelledby": "events-table-cap" },
              el(
                "table",
                { className: "data-table", style: { "--label-2": '"事件"', "--label-3": '"详情"' } },
                el("caption", { id: "events-table-cap" }, "来自本地 events.jsonl 的该项目最近记录"),
                el("thead", null, el("tr", null, el("th", null, "时间"), el("th", null, "事件"), el("th", null, "数据"))),
                el("tbody", null, recentEv.map((e) => el("tr", null, el("th", { className: "mono" }, formatTime(e.ts)), el("td", null, el("span", { className: "pill" }, e.event)), el("td", { className: "mono" }, JSON.stringify(e.data || {})))))
              )
            )
          : el("div", { className: "empty-state" }, "统计窗口内无事件日志记录。")
      )
    );
  }

  function renderAll() {
    renderHeader();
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
        if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test((document.activeElement && document.activeElement.tagName) || "") && !document.querySelector("dialog[open]")) {
          e.preventDefault();
          searchInput.focus();
        }
      });
    }

    const refreshBtn = document.getElementById("refresh-btn");
    if (refreshBtn) refreshBtn.addEventListener("click", () => refreshLive(false));

    const exportBtn = document.getElementById("export-btn");
    if (exportBtn) exportBtn.addEventListener("click", exportStaticHtml);
  }

  initThemeToggle();
  initDialogFallbacks();
  initTabs();
  initControls();
  renderAll();
})();
"""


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
    """Render the complete single-file HTML dashboard page."""
    project = snapshot.get("project") or {}
    title = html.escape(str(project.get("title") or "qstack Project"))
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
        ("overview", "总览与核心图表", None),
        ("timeline", "甘特与分析", "cnt-timeline"),
        ("board", "任务与看板", "cnt-board"),
        ("specs", "需求与规划", "cnt-specs"),
        ("workspace", "工作区与执行", "cnt-workspace"),
        ("metrics", "交付统计", "cnt-metrics"),
    ]
    tab_buttons = []
    tab_panels = []
    for tid, label, cnt_id in tab_defs:
        is_first = tid == first_tab
        hidden_tab = " hidden" if tid not in sections else ""
        selected_attr = ' aria-selected="true" focusgroupstart' if is_first else ' aria-selected="false"'
        cnt_html = f'<span class="tab-count" id="{cnt_id}">0</span>' if cnt_id else ""
        tab_buttons.append(
            f'      <button type="button" role="tab" id="tab-{tid}" data-tab="{tid}"{selected_attr}{hidden_tab}>{label}{cnt_html}</button>'
        )
        panel_hidden = "" if is_first else ' hidden="until-found"'
        tab_panels.append(
            f'      <div role="tabpanel" aria-labelledby="tab-{tid}" data-panel="{tid}"{panel_hidden}>\n'
            f'        <div class="panel-inner" id="panel-{tid}-inner"></div>\n'
            f'      </div>'
        )

    return (
        "<!doctype html>\n"
        '<html lang="zh-CN">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '  <meta name="color-scheme" content="light dark">\n'
        f"{meta_csp}"
        f"  <script{nonce_attr}>{FOUC_SCRIPT}</script>\n"
        f"  <title>{title} · 项目管理进度</title>\n"
        f"  <style>{DASHBOARD_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        '  <header class="topbar">\n'
        '    <div class="topbar-inner">\n'
        '      <div class="brand">\n'
        '        <div class="brand-mark" aria-hidden="true">Q</div>\n'
        '        <div class="brand-meta">\n'
        '          <div class="brand-title-row">\n'
        f'            <h1 class="brand-title" id="project-title">{title}</h1>\n'
        '            <span class="pill" id="mode-pill">加载中</span>\n'
        '            <span class="pill pill-accent" id="sprint-pill" hidden></span>\n'
        '          </div>\n'
        '          <div class="brand-sub" id="project-subtitle"></div>\n'
        '        </div>\n'
        '      </div>\n'
        '      <div class="toolbar">\n'
        '        <div class="search-box">\n'
        '          <input type="search" id="global-search" class="search-input" placeholder="搜索任务 / 需求 / 排期 (按 / )" aria-label="全局搜索">\n'
        '        </div>\n'
        '        <button type="button" id="refresh-btn" class="btn">↻ 刷新同步</button>\n'
        '        <button type="button" id="export-btn" class="btn">⬇ 导出静态页</button>\n'
        '        <button type="button" id="theme-toggle-btn" class="btn">\n'
        '          <span class="theme-icon-light"><span class="sr-only">切换到</span>☀ 浅色</span>\n'
        '          <span class="theme-icon-dark"><span class="sr-only">切换到</span>☾ 深色</span>\n'
        '        </button>\n'
        '      </div>\n'
        '    </div>\n'
        '  </header>\n'
        '  <div class="tabs-bar-wrap">\n'
        '    <div class="tablist" id="main-tablist" role="tablist" focusgroup="tablist nomemory" aria-label="项目进度视图">\n'
        + "\n".join(tab_buttons)
        + "\n    </div>\n"
        '  </div>\n'
        '  <main class="main-shell">\n'
        '    <div id="warnings-host"></div>\n'
        '    <div class="panels-host" id="panels-host">\n'
        + "\n".join(tab_panels)
        + "\n    </div>\n"
        '  </main>\n'
        '  <div class="chart-tooltip" id="chart-tooltip" role="tooltip" hidden></div>\n'
        '  <dialog id="detail-dialog" closedby="any" aria-labelledby="detail-title">\n'
        '    <div class="dialog-head">\n'
        '      <div>\n'
        '        <h1 id="detail-title"></h1>\n'
        '        <div id="detail-subtitle"></div>\n'
        '      </div>\n'
        '      <form method="dialog"><button type="submit" class="btn btn-ghost btn-sm" aria-label="关闭详情">✕</button></form>\n'
        '    </div>\n'
        '    <div class="dialog-body" id="detail-body"></div>\n'
        '    <div class="dialog-foot" id="detail-foot"></div>\n'
        '  </dialog>\n'
        '  <dialog id="sweep-dialog" aria-labelledby="sweep-title">\n'
        '    <div class="dialog-head">\n'
        '      <h1 id="sweep-title">确认清理可移除 Worktree？</h1>\n'
        '    </div>\n'
        '    <div class="dialog-body">\n'
        '      <p style="margin:0;font-size:0.86rem;color:var(--text-muted)">仅移除已合并、工作区干净、无非再生遗留且非 Desktop App 管理的 <code>REMOVABLE</code> worktree（等价于 <code>qstack worktree sweep --apply</code>）：</p>\n'
        '      <ul class="checklist" id="sweep-dialog-list"></ul>\n'
        '    </div>\n'
        '    <form method="dialog" class="dialog-foot">\n'
        '      <button type="submit" value="cancel" class="btn" autofocus>取消</button>\n'
        '      <button type="submit" value="confirm" class="btn btn-danger">确认清理</button>\n'
        '    </form>\n'
        '  </dialog>\n'
        '  <div class="toast-region" id="toast-region" role="region" aria-label="通知"></div>\n'
        '  <p class="sr-only">状态通知</p>\n'
        '  <div id="sr-announce" class="sr-only" aria-live="polite"></div>\n'
        f'  <script type="application/json" id="qstack-dashboard-data">{data_json}</script>\n'
        f'  <script type="application/json" id="qstack-runtime-config">{runtime_json}</script>\n'
        f'  <script{nonce_attr}>{DASHBOARD_JS}</script>\n'
        "</body>\n"
        "</html>\n"
    )
