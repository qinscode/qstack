#!/usr/bin/env python3
"""External Playwright (Python) browser probe invoked as a subprocess by evals/runtime_probe.py.

This file is executed ONLY with the host `playwright` CLI's Python interpreter,
keeping qstack/evals itself 100% Python stdlib only under `python3 -I`.
"""

from __future__ import annotations

import glob
import json
import os
import re
import sys
from typing import Any
from urllib.parse import urlsplit

_GENERIC_404_CONSOLE_RE = re.compile(
    r"failed to load resource:.*status of 404\b",
    re.IGNORECASE,
)


def _is_favicon_url(url: Any) -> bool:
    raw = str(url or "").strip()
    if not raw:
        return False
    try:
        path = urlsplit(raw).path
    except ValueError:
        path = raw.split("?", 1)[0].split("#", 1)[0]
    return path.lower().endswith("/favicon.ico")


def _extract_console_location_url(msg: Any) -> str:
    loc = getattr(msg, "location", None)
    if callable(loc):
        try:
            loc = loc()
        except Exception:
            loc = None
    if isinstance(loc, dict):
        return str(loc.get("url") or "")
    return str(getattr(loc, "url", "") or "")


def _filter_console_errors(
    raw_console_errors: list[tuple[str, str]],
    *,
    favicon_404_count: int,
    non_favicon_404_count: int,
) -> list[str]:
    kept: list[str] = []
    for text, loc_url in raw_console_errors:
        if _is_favicon_url(loc_url) and (
            _GENERIC_404_CONSOLE_RE.search(text)
            or (favicon_404_count > 0 and "404" in text)
        ):
            continue
        if (
            favicon_404_count > 0
            and non_favicon_404_count == 0
            and _GENERIC_404_CONSOLE_RE.search(text)
        ):
            continue
        kept.append(text)
    return kept


def _find_fallback_executables() -> list[str]:
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ]
    home = os.path.expanduser("~")
    cache_roots = [
        os.path.join(home, "Library", "Caches", "ms-playwright"),
        os.path.join(home, ".cache", "ms-playwright"),
    ]
    for root in cache_roots:
        if not os.path.isdir(root):
            continue
        for pat in (
            "chromium_headless_shell-*/chrome-headless-shell*/chrome-headless-shell",
            "chromium-*/chrome-*/Chromium.app/Contents/MacOS/Chromium",
            "chromium-*/chrome-linux/chrome",
        ):
            for match in sorted(glob.glob(os.path.join(root, pat)), reverse=True):
                if os.path.isfile(match) and os.access(match, os.X_OK):
                    candidates.append(match)
    return [p for p in candidates if os.path.isfile(p) and os.access(p, os.X_OK)]


def _launch_browser(playwright_obj: Any) -> tuple[Any, str]:
    errors: list[str] = []
    try:
        return playwright_obj.chromium.launch(headless=True), "chromium"
    except Exception as exc:
        errors.append(f"default chromium: {exc}")

    for channel in ("chrome", "msedge"):
        try:
            return playwright_obj.chromium.launch(headless=True, channel=channel), channel
        except Exception as exc:
            errors.append(f"channel={channel}: {exc}")

    for exe in _find_fallback_executables():
        try:
            return playwright_obj.chromium.launch(headless=True, executable_path=exe), f"executable:{os.path.basename(exe)}"
        except Exception as exc:
            errors.append(f"executable={exe}: {exc}")

    raise RuntimeError("unable to launch any Chromium/Chrome browser: " + " | ".join(errors[:3]))


def _run_layout_check(page: Any, step: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    check_overflow = bool(step.get("checkOverflow", True))
    check_images = bool(step.get("checkBrokenImages", True))
    interactive_selectors = list(step.get("interactiveSelectors") or [])

    metrics = page.evaluate(
        """(selectors) => {
            const doc = document.documentElement;
            const body = document.body;
            const scrollW = Math.max(doc ? doc.scrollWidth : 0, body ? body.scrollWidth : 0);
            const clientW = doc ? doc.clientWidth : window.innerWidth;
            const imgs = Array.from(document.querySelectorAll('img')).map((img) => ({
                src: img.getAttribute('src') || '',
                complete: img.complete,
                naturalWidth: img.naturalWidth,
            }));
            const brokenImgs = imgs.filter((i) => !i.complete || i.naturalWidth === 0);
            const invisibleControls = [];
            for (const sel of selectors || []) {
                const el = document.querySelector(sel);
                if (!el) {
                    invisibleControls.push({ selector: sel, reason: 'missing' });
                    continue;
                }
                const rect = el.getBoundingClientRect();
                const style = window.getComputedStyle(el);
                if (style.display === 'none' || style.visibility === 'hidden' || rect.width <= 0 || rect.height <= 0) {
                    invisibleControls.push({ selector: sel, reason: 'zero-size-or-hidden', width: rect.width, height: rect.height });
                }
            }
            const svgs = Array.from(document.querySelectorAll('svg')).map((svg) => {
                const r = svg.getBoundingClientRect();
                return { width: r.width, height: r.height };
            });
            return {
                scrollWidth: scrollW,
                clientWidth: clientW,
                overflowPx: scrollW - clientW,
                brokenImages: brokenImgs,
                invisibleControls,
                svgCount: svgs.length,
            };
        }""",
        interactive_selectors,
    )
    if check_overflow and int(metrics.get("overflowPx", 0)) > 2:
        issues.append(
            f"horizontal overflow detected: scrollWidth={metrics['scrollWidth']} > clientWidth={metrics['clientWidth']}"
        )
    if check_images and metrics.get("brokenImages"):
        issues.append(f"broken image(s) detected: {metrics['brokenImages'][:3]}")
    if metrics.get("invisibleControls"):
        issues.append(f"unusable interactive control(s): {metrics['invisibleControls'][:3]}")
    return issues


def _safe_filename(name: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in str(name))
    return cleaned[:60] or "shot"


def main() -> int:
    if len(sys.argv) < 3 or sys.argv[1] != "--spec":
        print(json.dumps({"status": "error", "error": "usage: playwright_probe_py.py --spec <spec.json>"}))
        return 2

    with open(sys.argv[2], encoding="utf-8") as fh:
        spec = json.load(fh)

    base_url = str(spec["baseUrl"]).rstrip("/")
    screenshot_dir = str(spec.get("screenshotDir") or "")
    if screenshot_dir:
        os.makedirs(screenshot_dir, exist_ok=True)

    viewport = spec.get("viewport") or {"width": 1280, "height": 800}
    allowed_statuses = {int(s) for s in (spec.get("allowedFailedStatuses") or [])}
    step_timeout_ms = int(float(spec.get("stepTimeoutSeconds") or 10) * 1000)
    steps = list(spec.get("steps") or [])

    from playwright.sync_api import sync_playwright  # type: ignore

    raw_console_errors: list[tuple[str, str]] = []
    favicon_404_count = 0
    non_favicon_404_count = 0
    page_errors: list[str] = []
    failed_requests: list[dict[str, Any]] = []
    layout_issues: list[str] = []
    screenshots: list[dict[str, Any]] = []
    step_results: list[dict[str, Any]] = []

    def _current_console_errors() -> list[str]:
        return _filter_console_errors(
            raw_console_errors,
            favicon_404_count=favicon_404_count,
            non_favicon_404_count=non_favicon_404_count,
        )

    try:
        with sync_playwright() as pw:
            browser, channel = _launch_browser(pw)
            context = browser.new_context(
                viewport={"width": int(viewport.get("width", 1280)), "height": int(viewport.get("height", 800))}
            )
            page = context.new_page()
            page.set_default_timeout(step_timeout_ms)

            def _on_console(msg: Any) -> None:
                if msg.type == "error":
                    raw_console_errors.append((str(msg.text), _extract_console_location_url(msg)))

            def _on_pageerror(err: Any) -> None:
                page_errors.append(str(err))

            def _on_response(resp: Any) -> None:
                nonlocal favicon_404_count, non_favicon_404_count
                st = int(resp.status)
                url = str(resp.url or "")
                if st == 404 and _is_favicon_url(url):
                    favicon_404_count += 1
                    return
                if st == 404:
                    non_favicon_404_count += 1
                if st >= 400 and st not in allowed_statuses:
                    failed_requests.append({"url": url, "status": st})

            def _on_req_failed(req: Any) -> None:
                failed_requests.append({"url": req.url, "status": 0, "failure": str(req.failure or "failed")})

            page.on("console", _on_console)
            page.on("pageerror", _on_pageerror)
            page.on("response", _on_response)
            page.on("requestfailed", _on_req_failed)

            for idx, step in enumerate(steps):
                action = str(step.get("action") or "").strip().lower()
                ok = True
                detail = ""
                try:
                    if action == "goto":
                        path = str(step.get("path") or "/")
                        url = path if path.startswith(("http://", "https://")) else f"{base_url}/{path.lstrip('/')}"
                        page.goto(url, wait_until="networkidle")
                        detail = f"navigated to {url}"
                    elif action == "wait_for":
                        sel = str(step["selector"])
                        state = str(step.get("state") or "visible")
                        page.locator(sel).first.wait_for(state=state, timeout=step_timeout_ms)
                        detail = f"waited for {sel} ({state})"
                    elif action == "fill":
                        sel = str(step["selector"])
                        val = str(step.get("value", ""))
                        page.locator(sel).first.fill(val)
                        detail = f"filled {sel}"
                    elif action == "click":
                        sel = str(step["selector"])
                        page.locator(sel).first.click()
                        wait_ms = int(step.get("waitMs") or 150)
                        if wait_ms > 0:
                            page.wait_for_timeout(wait_ms)
                        detail = f"clicked {sel}"
                    elif action == "select":
                        sel = str(step["selector"])
                        val = str(step.get("value", ""))
                        page.locator(sel).first.select_option(val)
                        wait_ms = int(step.get("waitMs") or 100)
                        if wait_ms > 0:
                            page.wait_for_timeout(wait_ms)
                        detail = f"selected {val!r} in {sel}"
                    elif action == "press":
                        sel = step.get("selector")
                        key = str(step["key"])
                        if sel:
                            page.locator(str(sel)).first.press(key)
                        else:
                            page.keyboard.press(key)
                        wait_ms = int(step.get("waitMs") or 150)
                        if wait_ms > 0:
                            page.wait_for_timeout(wait_ms)
                        detail = f"pressed {key}"
                    elif action == "reload":
                        page.reload(wait_until="networkidle")
                        detail = "reloaded page"
                    elif action == "set_viewport":
                        w = int(step.get("width", 1280))
                        h = int(step.get("height", 800))
                        page.set_viewport_size({"width": w, "height": h})
                        page.wait_for_timeout(150)
                        detail = f"viewport set to {w}x{h}"
                    elif action == "assert_text":
                        sel = str(step.get("selector") or "body")
                        text = page.locator(sel).first.inner_text()
                        contains = step.get("contains")
                        not_contains = step.get("notContains")
                        if contains is not None and str(contains) not in text:
                            ok = False
                            detail = f"{sel} text missing {contains!r} (got {text[:160]!r})"
                        elif not_contains is not None and str(not_contains) in text:
                            ok = False
                            detail = f"{sel} text unexpectedly contained {not_contains!r}"
                        else:
                            detail = f"{sel} text assertion passed"
                    elif action == "assert_count":
                        sel = str(step["selector"])
                        cnt = page.locator(sel).count()
                        if "equals" in step and cnt != int(step["equals"]):
                            ok = False
                            detail = f"{sel} count={cnt}, expected == {step['equals']}"
                        elif "min" in step and cnt < int(step["min"]):
                            ok = False
                            detail = f"{sel} count={cnt}, expected >= {step['min']}"
                        elif "max" in step and cnt > int(step["max"]):
                            ok = False
                            detail = f"{sel} count={cnt}, expected <= {step['max']}"
                        else:
                            detail = f"{sel} count={cnt} passed"
                    elif action == "assert_visible":
                        sel = str(step["selector"])
                        vis = page.locator(sel).first.is_visible()
                        ok = bool(vis)
                        detail = f"{sel} visible={vis}"
                    elif action == "assert_hidden":
                        sel = str(step["selector"])
                        vis = page.locator(sel).first.is_visible() if page.locator(sel).count() > 0 else False
                        ok = not vis
                        detail = f"{sel} hidden={not vis}"
                    elif action == "assert_layout":
                        found_issues = _run_layout_check(page, step)
                        if found_issues:
                            ok = False
                            layout_issues.extend(found_issues)
                            detail = "; ".join(found_issues)
                        else:
                            detail = "layout checks passed (0 overflow, 0 broken images)"
                    elif action == "screenshot":
                        shot_name = _safe_filename(str(step.get("name") or f"shot_{idx + 1}"))
                        if screenshot_dir:
                            shot_path = os.path.join(screenshot_dir, f"{shot_name}.png")
                            page.screenshot(path=shot_path, full_page=bool(step.get("fullPage", True)))
                            vp = page.viewport_size or viewport
                            screenshots.append(
                                {
                                    "name": shot_name,
                                    "path": shot_path,
                                    "viewport": f"{vp.get('width', 0)}x{vp.get('height', 0)}",
                                    "bytes": os.path.getsize(shot_path) if os.path.isfile(shot_path) else 0,
                                }
                            )
                            detail = f"captured {shot_name}.png"
                        else:
                            detail = "skipped screenshot (no screenshotDir)"
                    else:
                        ok = False
                        detail = f"unsupported browser step action: {action!r}"
                except Exception as exc:
                    ok = False
                    detail = f"{type(exc).__name__}: {exc}"

                step_results.append({"index": idx, "action": action, "passed": ok, "detail": detail})

            context.close()
            browser.close()

        console_errors = _current_console_errors()
        all_steps_ok = all(s["passed"] for s in step_results)
        status = "passed" if (all_steps_ok and not console_errors and not page_errors and not failed_requests and not layout_issues) else "failed"
        out = {
            "status": status,
            "backend": "python-playwright",
            "browserChannel": channel,
            "steps": step_results,
            "consoleErrors": console_errors,
            "pageErrors": page_errors,
            "failedRequests": failed_requests,
            "layoutIssues": layout_issues,
            "screenshots": screenshots,
        }
        print(json.dumps(out, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(
            json.dumps(
                {
                    "status": "error",
                    "backend": "python-playwright",
                    "error": f"{type(exc).__name__}: {exc}",
                    "steps": step_results,
                    "consoleErrors": _current_console_errors(),
                    "pageErrors": page_errors,
                    "failedRequests": failed_requests,
                    "layoutIssues": layout_issues,
                    "screenshots": screenshots,
                },
                ensure_ascii=False,
            )
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
