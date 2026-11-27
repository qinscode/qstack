#!/usr/bin/env node
/**
 * External Playwright (Node.js) browser probe invoked as a subprocess by evals/runtime_probe.py.
 * Supports Playwright or playwright-core resolved from local/global NODE_PATH.
 */

import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

function loadPlaywright() {
  const req = createRequire(import.meta.url);
  for (const modName of ["playwright", "playwright-core"]) {
    try {
      return req(modName);
    } catch {
      // try next
    }
  }
  throw new Error("playwright module not found in Node resolution path");
}

function findFallbackExecutables() {
  const candidates = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
  ];
  return candidates.filter((p) => {
    try {
      fs.accessSync(p, fs.constants.X_OK);
      return true;
    } catch {
      return false;
    }
  });
}

async function launchBrowser(pw) {
  const errors = [];
  try {
    return { browser: await pw.chromium.launch({ headless: true }), channel: "chromium" };
  } catch (err) {
    errors.push(`default chromium: ${err.message}`);
  }
  for (const channel of ["chrome", "msedge"]) {
    try {
      return { browser: await pw.chromium.launch({ headless: true, channel }), channel };
    } catch (err) {
      errors.push(`channel=${channel}: ${err.message}`);
    }
  }
  for (const exe of findFallbackExecutables()) {
    try {
      return {
        browser: await pw.chromium.launch({ headless: true, executablePath: exe }),
        channel: `executable:${path.basename(exe)}`,
      };
    } catch (err) {
      errors.push(`executable=${exe}: ${err.message}`);
    }
  }
  throw new Error(`unable to launch any Chromium/Chrome browser: ${errors.slice(0, 3).join(" | ")}`);
}

async function runLayoutCheck(page, step) {
  const issues = [];
  const checkOverflow = step.checkOverflow !== false;
  const checkImages = step.checkBrokenImages !== false;
  const interactiveSelectors = Array.isArray(step.interactiveSelectors) ? step.interactiveSelectors : [];

  const metrics = await page.evaluate((selectors) => {
    const doc = document.documentElement;
    const body = document.body;
    const scrollW = Math.max(doc ? doc.scrollWidth : 0, body ? body.scrollWidth : 0);
    const clientW = doc ? doc.clientWidth : window.innerWidth;
    const brokenImgs = Array.from(document.querySelectorAll("img"))
      .map((img) => ({ src: img.getAttribute("src") || "", complete: img.complete, naturalWidth: img.naturalWidth }))
      .filter((i) => !i.complete || i.naturalWidth === 0);
    const invisibleControls = [];
    for (const sel of selectors || []) {
      const el = document.querySelector(sel);
      if (!el) {
        invisibleControls.push({ selector: sel, reason: "missing" });
        continue;
      }
      const rect = el.getBoundingClientRect();
      const style = window.getComputedStyle(el);
      if (style.display === "none" || style.visibility === "hidden" || rect.width <= 0 || rect.height <= 0) {
        invisibleControls.push({ selector: sel, reason: "zero-size-or-hidden", width: rect.width, height: rect.height });
      }
    }
    return {
      scrollWidth: scrollW,
      clientWidth: clientW,
      overflowPx: scrollW - clientW,
      brokenImages: brokenImgs,
      invisibleControls,
    };
  }, interactiveSelectors);

  if (checkOverflow && metrics.overflowPx > 2) {
    issues.push(`horizontal overflow detected: scrollWidth=${metrics.scrollWidth} > clientWidth=${metrics.clientWidth}`);
  }
  if (checkImages && metrics.brokenImages.length > 0) {
    issues.push(`broken image(s) detected: ${JSON.stringify(metrics.brokenImages.slice(0, 3))}`);
  }
  if (metrics.invisibleControls.length > 0) {
    issues.push(`unusable interactive control(s): ${JSON.stringify(metrics.invisibleControls.slice(0, 3))}`);
  }
  return issues;
}

function safeName(name) {
  const cleaned = String(name || "").replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 60);
  return cleaned || "shot";
}

const GENERIC_404_CONSOLE_RE = /failed to load resource:.*status of 404\b/i;

function isFaviconUrl(rawUrl) {
  const s = String(rawUrl || "").trim();
  if (!s) return false;
  try {
    return new URL(s).pathname.toLowerCase().endsWith("/favicon.ico");
  } catch {
    return s.split("?")[0].split("#")[0].toLowerCase().endsWith("/favicon.ico");
  }
}

function extractConsoleLocationUrl(msg) {
  try {
    const loc = typeof msg.location === "function" ? msg.location() : msg.location;
    return String(loc?.url || "");
  } catch {
    return "";
  }
}

function filterConsoleErrors(rawConsoleErrors, favicon404Count, nonFavicon404Count) {
  const kept = [];
  for (const { text, locationUrl } of rawConsoleErrors) {
    if (
      isFaviconUrl(locationUrl) &&
      (GENERIC_404_CONSOLE_RE.test(text) || (favicon404Count > 0 && text.includes("404")))
    ) {
      continue;
    }
    if (favicon404Count > 0 && nonFavicon404Count === 0 && GENERIC_404_CONSOLE_RE.test(text)) {
      continue;
    }
    kept.push(text);
  }
  return kept;
}

async function main() {
  if (process.argv.length < 4 || process.argv[2] !== "--spec") {
    console.log(JSON.stringify({ status: "error", error: "usage: playwright_probe.mjs --spec <spec.json>" }));
    process.exit(2);
  }
  const spec = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
  const baseUrl = String(spec.baseUrl || "").replace(/\/+$/, "");
  const screenshotDir = String(spec.screenshotDir || "");
  if (screenshotDir) {
    fs.mkdirSync(screenshotDir, { recursive: true });
  }
  const viewport = spec.viewport || { width: 1280, height: 800 };
  const allowedStatuses = new Set((spec.allowedFailedStatuses || []).map((n) => Number(n)));
  const stepTimeoutMs = Math.round(Number(spec.stepTimeoutSeconds || 10) * 1000);
  const steps = Array.isArray(spec.steps) ? spec.steps : [];

  const rawConsoleErrors = [];
  let favicon404Count = 0;
  let nonFavicon404Count = 0;
  const pageErrors = [];
  const failedRequests = [];
  const layoutIssues = [];
  const screenshots = [];
  const stepResults = [];

  try {
    const pw = loadPlaywright();
    const { browser, channel } = await launchBrowser(pw);
    const context = await browser.newContext({
      viewport: { width: Number(viewport.width || 1280), height: Number(viewport.height || 800) },
    });
    const page = await context.newPage();
    page.setDefaultTimeout(stepTimeoutMs);

    page.on("console", (msg) => {
      if (msg.type() === "error") {
        rawConsoleErrors.push({ text: String(msg.text()), locationUrl: extractConsoleLocationUrl(msg) });
      }
    });
    page.on("pageerror", (err) => {
      pageErrors.push(String(err));
    });
    page.on("response", (resp) => {
      const st = Number(resp.status());
      const url = String(resp.url() || "");
      if (st === 404 && isFaviconUrl(url)) {
        favicon404Count += 1;
        return;
      }
      if (st === 404) {
        nonFavicon404Count += 1;
      }
      if (st >= 400 && !allowedStatuses.has(st)) {
        failedRequests.push({ url, status: st });
      }
    });
    page.on("requestfailed", (req) => {
      failedRequests.push({ url: req.url(), status: 0, failure: String(req.failure()?.errorText || "failed") });
    });

    for (let idx = 0; idx < steps.length; idx++) {
      const step = steps[idx] || {};
      const action = String(step.action || "").trim().toLowerCase();
      let ok = true;
      let detail = "";
      try {
        if (action === "goto") {
          const p = String(step.path || "/");
          const url = /^https?:\/\//.test(p) ? p : `${baseUrl}/${p.replace(/^\/+/, "")}`;
          await page.goto(url, { waitUntil: "networkidle" });
          detail = `navigated to ${url}`;
        } else if (action === "wait_for") {
          await page.locator(String(step.selector)).first().waitFor({ state: step.state || "visible", timeout: stepTimeoutMs });
          detail = `waited for ${step.selector}`;
        } else if (action === "fill") {
          await page.locator(String(step.selector)).first().fill(String(step.value ?? ""));
          detail = `filled ${step.selector}`;
        } else if (action === "click") {
          await page.locator(String(step.selector)).first().click();
          const waitMs = Number(step.waitMs ?? 150);
          if (waitMs > 0) await page.waitForTimeout(waitMs);
          detail = `clicked ${step.selector}`;
        } else if (action === "select") {
          await page.locator(String(step.selector)).first().selectOption(String(step.value ?? ""));
          const waitMs = Number(step.waitMs ?? 100);
          if (waitMs > 0) await page.waitForTimeout(waitMs);
          detail = `selected ${step.value} in ${step.selector}`;
        } else if (action === "press") {
          if (step.selector) {
            await page.locator(String(step.selector)).first().press(String(step.key));
          } else {
            await page.keyboard.press(String(step.key));
          }
          const waitMs = Number(step.waitMs ?? 150);
          if (waitMs > 0) await page.waitForTimeout(waitMs);
          detail = `pressed ${step.key}`;
        } else if (action === "reload") {
          await page.reload({ waitUntil: "networkidle" });
          detail = "reloaded page";
        } else if (action === "set_viewport") {
          const w = Number(step.width || 1280);
          const h = Number(step.height || 800);
          await page.setViewportSize({ width: w, height: h });
          await page.waitForTimeout(150);
          detail = `viewport set to ${w}x${h}`;
        } else if (action === "assert_text") {
          const sel = String(step.selector || "body");
          const text = await page.locator(sel).first().innerText();
          if (step.contains !== undefined && !text.includes(String(step.contains))) {
            ok = false;
            detail = `${sel} text missing ${JSON.stringify(step.contains)}`;
          } else if (step.notContains !== undefined && text.includes(String(step.notContains))) {
            ok = false;
            detail = `${sel} text unexpectedly contained ${JSON.stringify(step.notContains)}`;
          } else {
            detail = `${sel} text assertion passed`;
          }
        } else if (action === "assert_count") {
          const sel = String(step.selector);
          const cnt = await page.locator(sel).count();
          if (step.equals !== undefined && cnt !== Number(step.equals)) {
            ok = false;
            detail = `${sel} count=${cnt}, expected == ${step.equals}`;
          } else if (step.min !== undefined && cnt < Number(step.min)) {
            ok = false;
            detail = `${sel} count=${cnt}, expected >= ${step.min}`;
          } else if (step.max !== undefined && cnt > Number(step.max)) {
            ok = false;
            detail = `${sel} count=${cnt}, expected <= ${step.max}`;
          } else {
            detail = `${sel} count=${cnt} passed`;
          }
        } else if (action === "assert_visible") {
          const vis = await page.locator(String(step.selector)).first().isVisible();
          ok = Boolean(vis);
          detail = `${step.selector} visible=${vis}`;
        } else if (action === "assert_hidden") {
          const loc = page.locator(String(step.selector));
          const vis = (await loc.count()) > 0 ? await loc.first().isVisible() : false;
          ok = !vis;
          detail = `${step.selector} hidden=${!vis}`;
        } else if (action === "assert_layout") {
          const issues = await runLayoutCheck(page, step);
          if (issues.length > 0) {
            ok = false;
            layoutIssues.push(...issues);
            detail = issues.join("; ");
          } else {
            detail = "layout checks passed (0 overflow, 0 broken images)";
          }
        } else if (action === "screenshot") {
          const name = safeName(step.name || `shot_${idx + 1}`);
          if (screenshotDir) {
            const shotPath = path.join(screenshotDir, `${name}.png`);
            await page.screenshot({ path: shotPath, fullPage: step.fullPage !== false });
            const vp = page.viewportSize() || viewport;
            const st = fs.existsSync(shotPath) ? fs.statSync(shotPath).size : 0;
            screenshots.push({ name, path: shotPath, viewport: `${vp.width}x${vp.height}`, bytes: st });
            detail = `captured ${name}.png`;
          } else {
            detail = "skipped screenshot (no screenshotDir)";
          }
        } else {
          ok = false;
          detail = `unsupported browser step action: ${action}`;
        }
      } catch (err) {
        ok = false;
        detail = `${err.name || "Error"}: ${err.message || String(err)}`;
      }
      stepResults.push({ index: idx, action, passed: ok, detail });
    }

    await context.close();
    await browser.close();

    const consoleErrors = filterConsoleErrors(rawConsoleErrors, favicon404Count, nonFavicon404Count);
    const allOk = stepResults.every((s) => s.passed);
    const status =
      allOk && consoleErrors.length === 0 && pageErrors.length === 0 && failedRequests.length === 0 && layoutIssues.length === 0
        ? "passed"
        : "failed";
    console.log(
      JSON.stringify({
        status,
        backend: "node-playwright",
        browserChannel: channel,
        steps: stepResults,
        consoleErrors,
        pageErrors,
        failedRequests,
        layoutIssues,
        screenshots,
      })
    );
    process.exit(0);
  } catch (err) {
    const consoleErrors = filterConsoleErrors(rawConsoleErrors, favicon404Count, nonFavicon404Count);
    console.log(
      JSON.stringify({
        status: "error",
        backend: "node-playwright",
        error: `${err.name || "Error"}: ${err.message || String(err)}`,
        steps: stepResults,
        consoleErrors,
        pageErrors,
        failedRequests,
        layoutIssues,
        screenshots,
      })
    );
    process.exit(1);
  }
}

main();
