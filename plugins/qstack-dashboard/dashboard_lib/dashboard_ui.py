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

Zero external CDN dependencies. Python 3.12+ stdlib only.
"""

import base64
import hashlib
import html
import json
import os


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


_ASSETS_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), "assets")


def _load_asset(filename):
    with open(os.path.join(_ASSETS_DIR, filename), encoding="utf-8") as fh:
        return fh.read()


DASHBOARD_CSS = _load_asset("dashboard.css")
DASHBOARD_JS = _load_asset("dashboard.js")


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
        ("specs", "Requirements", "cnt-specs"),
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
        '          <div class="search-wrap" id="search-wrap">\n'
        f'            {icon_search}\n'
        '            <input type="search" id="global-search" class="search-input" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="search-results" autocomplete="off" placeholder="Search issues, specs... (⌘K)" aria-label="Global search">\n'
        f'            <button type="button" id="search-clear-btn" class="search-clear-btn" aria-label="Clear search" hidden>{icon_close}</button>\n'
        '            <div id="search-results" class="search-results" role="listbox" aria-label="Search results" hidden></div>\n'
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
        '        <h1 id="detail-title" tabindex="-1"></h1>\n'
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
