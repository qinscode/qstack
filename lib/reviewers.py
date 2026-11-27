"""Reviewer backend resolution, cross-vendor auto-selection, CLI setup, and live probes."""

import argparse
import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import time

from lib.common import LOCAL_FILE, PLUGIN_ROOT, USER_FILE, deep_merge, on_path, read_json, write_atomic

REVIEWER_BACKENDS = {
    "codex": {"cli": "codex", "readOnlySandbox": True},
    "antigravity": {"cli": "agy", "readOnlySandbox": False},
    "claude": {"cli": "claude", "readOnlySandbox": False},
}
REVIEWER_ALIASES = {"agy": "antigravity"}
HOST_RUNTIMES = ("claude", "antigravity", "codex")
DEFAULT_PRIORITY = ["codex", "claude", "antigravity"]
PROBE_PROMPT = "Reply with exactly OK and nothing else."


def _truthy_env(value):
    return str(value or "").strip().lower() not in ("", "0", "false", "no", "off")


def normalize_runtime(raw):
    """Normalize a runtime name ('agy' -> 'antigravity', 'none'/'' -> None)."""
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if not text or text == "none":
        return None
    canonical = REVIEWER_ALIASES.get(text, text)
    if canonical not in HOST_RUNTIMES:
        known = ", ".join(HOST_RUNTIMES)
        raise ValueError(f"unknown host runtime '{raw}' (expected: {known}, or none)")
    return canonical


def detect_host_runtime(explicit=None):
    """Detect the active agent runtime hosting qstack (explicit -> QSTACK_RUNTIME -> host env vars)."""
    if explicit is not None:
        return normalize_runtime(explicit)
    override = os.environ.get("QSTACK_RUNTIME")
    if override is not None and override.strip():
        return normalize_runtime(override)
    if _truthy_env(os.environ.get("ANTIGRAVITY_AGENT")) or (os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip():
        return "antigravity"
    if _truthy_env(os.environ.get("CLAUDECODE")) or (os.environ.get("CLAUDE_CODE_ENTRYPOINT") or "").strip():
        return "claude"
    for key in ("CODEX_THREAD_ID", "CODEX_SANDBOX", "CODEX_CI", "CODEX_INTERNAL_ORIGINATOR_OVERRIDE"):
        if (os.environ.get(key) or "").strip():
            return "codex"
    return None


def parse_reviewer_spec(raw):
    """Parse '<backend>' or '<backend>:<model>' into (canonical_backend, model_or_None)."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"invalid reviewer spec: {raw!r}")
    text = raw.strip()
    if ":" in text:
        backend_raw, model_raw = text.split(":", 1)
        model = model_raw.strip()
        if not model:
            raise ValueError(f"empty model name after ':' in reviewer spec {raw!r}")
    else:
        backend_raw, model = text, None
    backend = REVIEWER_ALIASES.get(backend_raw.strip().lower(), backend_raw.strip().lower())
    if backend not in REVIEWER_BACKENDS:
        known = ", ".join(sorted(REVIEWER_BACKENDS))
        raise ValueError(f"unknown reviewer backend '{backend_raw.strip()}' (known: {known})")
    return backend, model


def _split_csv_items(raw_values):
    items = []
    for chunk in raw_values:
        parts = [p.strip() for p in str(chunk).split(",") if p.strip()]
        if not parts:
            raise ValueError("empty comma-separated value")
        items.extend(parts)
    return items


def _canonical_spec(backend, model):
    return f"{backend}:{model}" if model else backend


def _build_reviewer_entry(backend, model_override, rev_cfg, large=False):
    bcfg = rev_cfg.get(backend) or {}
    model = model_override if model_override is not None else bcfg.get("model")
    meta = REVIEWER_BACKENDS[backend]
    enabled = bool(bcfg.get("enabled", True))
    available = on_path(meta["cli"])
    timeout_key = "largeTimeoutSeconds" if large else "timeoutSeconds"
    timeout_val = int(bcfg.get(timeout_key, 900 if large else 600))
    entry = {
        "spec": _canonical_spec(backend, model),
        "backend": backend,
        "cli": meta["cli"],
        "model": model,
        "enabled": enabled,
        "available": available,
        "timeoutSeconds": timeout_val,
        "readOnlySandbox": meta["readOnlySandbox"],
    }
    if backend in ("codex", "claude"):
        entry["reasoningEffort"] = bcfg.get("reasoningEffort", "high")
    return entry


def parse_candidate_specs(specs, key_name):
    """Validate a non-empty list of reviewer spec strings and return parsed [(spec, backend, model)]."""
    if not isinstance(specs, list) or not specs:
        raise ValueError(f"{key_name} must be a non-empty list of reviewer specs")
    parsed = []
    for raw in specs:
        backend, model_override = parse_reviewer_spec(raw)
        parsed.append((backend, model_override))
    return parsed


def _auto_candidates_for_host(rev_cfg, host):
    by_rt = rev_cfg.get("priorityByRuntime")
    if by_rt is not None and not isinstance(by_rt, dict):
        raise ValueError("reviewers.priorityByRuntime must be an object")
    rt_specs = (by_rt or {}).get(host) if host in HOST_RUNTIMES else None
    if rt_specs is not None:
        return parse_candidate_specs(rt_specs, f"reviewers.priorityByRuntime.{host}")
    prio = rev_cfg.get("priority")
    if prio is None:
        prio = list(DEFAULT_PRIORITY)
    return parse_candidate_specs(prio, "reviewers.priority")


def _select_first_eligible_auto(rev_cfg, host, large=False):
    candidates = _auto_candidates_for_host(rev_cfg, host)
    seen = set()
    skipped = []
    ordered_specs = []
    selected = None
    for backend, model_override in candidates:
        entry = _build_reviewer_entry(backend, model_override, rev_cfg, large=large)
        key = (backend, entry["model"])
        if key in seen:
            continue
        seen.add(key)
        ordered_specs.append(entry["spec"])
        if selected is not None:
            continue
        if host is not None and backend == host:
            skipped.append({"spec": entry["spec"], "backend": backend, "reason": f"same as host runtime ({host})"})
            continue
        if not entry["enabled"]:
            skipped.append({
                "spec": entry["spec"],
                "backend": backend,
                "reason": f"disabled (reviewers.{backend}.enabled = false)",
            })
            continue
        if not entry["available"]:
            skipped.append({"spec": entry["spec"], "backend": backend, "reason": f"CLI '{entry['cli']}' not on PATH"})
            continue
        selected = entry
    return selected, ordered_specs, skipped


def resolve_reviewers_detailed(cfg, select_specs=None, large=False, host_runtime=None):
    """Resolve active reviewers, errors, and cross-vendor metadata (`(resolved, errors, meta)`)."""
    rev_cfg = cfg.data["reviewers"]
    host = detect_host_runtime(host_runtime)

    if select_specs is None:
        raw_default = rev_cfg.get("default")
        if not isinstance(raw_default, list):
            raise ValueError("reviewers.default must be a list of reviewer specs")
        raw_specs = raw_default
        if not raw_specs:
            mode = "disabled"
        elif len(raw_specs) == 1 and isinstance(raw_specs[0], str) and raw_specs[0].strip().lower() == "auto":
            mode = "auto"
        else:
            mode = "fixed"
    else:
        try:
            raw_specs = _split_csv_items(select_specs)
        except ValueError:
            raise ValueError("--select must contain at least one reviewer spec")
        if len(raw_specs) == 1 and raw_specs[0].strip().lower() == "auto":
            mode = "auto"
        else:
            mode = "select"

    resolved = []
    errors = []
    skipped = []
    warnings = []
    priority_used = None

    if mode == "disabled":
        pass
    elif mode == "auto":
        selected, priority_used, skipped = _select_first_eligible_auto(rev_cfg, host, large=large)
        if selected is not None:
            resolved.append(selected)
        else:
            host_txt = f" for host '{host}'" if host else ""
            reasons_txt = "; ".join(f"{item['spec']}: {item['reason']}" for item in skipped) or "no candidates configured"
            errors.append(
                f"no eligible cross-vendor reviewer found{host_txt} ({reasons_txt}). "
                "Run 'qstack reviewers setup' to configure priority/enabled CLIs, install another reviewer CLI, "
                "or set reviewers.default to [] to disable."
            )
    else:
        seen = set()
        for raw in raw_specs:
            backend, model_override = parse_reviewer_spec(raw)
            bcfg = rev_cfg.get(backend) or {}
            model = model_override if model_override is not None else bcfg.get("model")
            key = (backend, model)
            if key in seen:
                continue
            seen.add(key)
            entry = _build_reviewer_entry(backend, model_override, rev_cfg, large=large)
            resolved.append(entry)
            if not entry["enabled"]:
                errors.append(f"reviewer '{backend}' is disabled (reviewers.{backend}.enabled = false)")
            elif not entry["available"]:
                errors.append(f"reviewer '{backend}' requires CLI '{entry['cli']}' on PATH")
            elif host is not None and backend == host:
                warnings.append(
                    f"reviewer '{backend}' matches active host runtime '{host}'; "
                    "use 'qstack reviewers setup --mode auto' (or --select) for cross-vendor review"
                )

    matrix = {}
    for rt in HOST_RUNTIMES:
        rt_sel, rt_prio, rt_skip = _select_first_eligible_auto(rev_cfg, rt, large=large)
        matrix[rt] = {
            "priority": rt_prio,
            "selected": rt_sel["spec"] if rt_sel else None,
            "skipped": rt_skip,
        }

    configured = bool(getattr(cfg, "personal_reviewers_configured", False))
    setup_hint = (
        None
        if (configured and not errors and not warnings)
        else "Run 'qstack reviewers setup' to customize reviewer priority and availability."
    )
    meta = {
        "hostRuntime": host,
        "mode": mode,
        "configured": configured,
        "priority": priority_used,
        "skipped": skipped,
        "warnings": warnings,
        "matrix": matrix,
        "setupHint": setup_hint,
    }
    return resolved, errors, meta


def resolve_reviewers(cfg, select_specs=None, large=False):
    """Resolve active peer reviewers `(resolved, errors)` from `--select` or `cfg.reviewers`."""
    resolved, errors, _meta = resolve_reviewers_detailed(cfg, select_specs=select_specs, large=large)
    return resolved, errors


def _first_diagnostic_line(*texts):
    lines = []
    for text in texts:
        for raw_line in (text or "").splitlines():
            line = raw_line.strip()
            if line:
                lines.append(line)
    if not lines:
        return None
    non_warning = [line for line in lines if not line.lower().startswith("warning: this sign-in")]
    chosen = (non_warning or lines)[0]
    return chosen if len(chosen) <= 200 else chosen[:197] + "..."


def probe_reviewer(entry, timeout_seconds=30):
    """Run a minimal read-only live probe against a reviewer CLI backend."""
    backend = entry["backend"]
    model = entry.get("model")
    started = time.monotonic()

    def elapsed_ms():
        return int((time.monotonic() - started) * 1000)

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = os.path.join(tmpdir, "reply.txt")
            if backend == "codex":
                cmd = [
                    "codex", "exec", "--skip-git-repo-check", "-s", "read-only", "--color", "never",
                    *(["-m", model] if model else []),
                    "-c", 'model_reasoning_effort="low"',
                    "-o", out_file, "-C", tmpdir, PROBE_PROMPT,
                ]
            elif backend == "antigravity":
                cmd = [
                    "agy", "--sandbox",
                    *(["--model", model] if model else []),
                    "--print-timeout", f"{timeout_seconds}s",
                    "--print", PROBE_PROMPT,
                ]
            elif backend == "claude":
                cmd = [
                    "claude", "-p",
                    "--permission-mode", "plan",
                    "--permission-prompts", "none",
                    "--no-session-persistence",
                    "--output-format", "text",
                    "--disallowedTools", "Edit,Write,NotebookEdit",
                    "--allowedTools", "Read",
                    *(["--model", model] if model else []),
                    "--", PROBE_PROMPT,
                ]
            else:
                return {"ok": False, "latencyMs": elapsed_ms(), "error": f"unsupported backend: {backend}", "reply": None}

            res = subprocess.run(
                cmd,
                cwd=tmpdir,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
            if backend == "codex":
                reply = ""
                if os.path.isfile(out_file):
                    with open(out_file, encoding="utf-8", errors="replace") as fh:
                        reply = fh.read().strip()
            else:
                reply = (res.stdout or "").strip()

            if res.returncode != 0:
                diag = _first_diagnostic_line(res.stderr, res.stdout, reply) or f"exit {res.returncode}"
                return {"ok": False, "latencyMs": elapsed_ms(), "error": diag, "reply": reply or None}
            if not reply:
                diag = _first_diagnostic_line(res.stderr, res.stdout)
                err = f"empty output ({diag})" if diag else "empty output"
                return {"ok": False, "latencyMs": elapsed_ms(), "error": err, "reply": None}
            if not re.search(r"\bOK\b", reply, re.IGNORECASE):
                snippet = _first_diagnostic_line(reply) or "(no text)"
                return {"ok": False, "latencyMs": elapsed_ms(), "error": f"unexpected reply: {snippet}", "reply": reply}
            return {"ok": True, "latencyMs": elapsed_ms(), "error": None, "reply": reply}
    except subprocess.TimeoutExpired:
        return {"ok": False, "latencyMs": elapsed_ms(), "error": f"timed out after {timeout_seconds}s", "reply": None}
    except OSError as err:
        return {"ok": False, "latencyMs": elapsed_ms(), "error": str(err), "reply": None}


def _backend_status_map(rev_cfg, run_probe=False, probe_timeout=30):
    status = {}
    for name in ("codex", "claude", "antigravity"):
        meta = REVIEWER_BACKENDS[name]
        bcfg = rev_cfg.get(name) or {}
        enabled = bool(bcfg.get("enabled", True))
        available = on_path(meta["cli"])
        entry = {
            "cli": meta["cli"],
            "enabled": enabled,
            "available": available,
            "defaultModel": bcfg.get("model"),
        }
        if run_probe and enabled and available:
            entry["probe"] = probe_reviewer({"backend": name, "model": entry["defaultModel"]}, timeout_seconds=probe_timeout)
        status[name] = entry
    return status


def _setup_target_path(cfg, scope):
    if scope == "project":
        if not cfg.main_checkout:
            raise ValueError("--scope project requires being inside a git checkout (pass --scope user for global settings)")
        return os.environ.get("QSTACK_LOCAL_FILE") or os.path.join(cfg.main_checkout, LOCAL_FILE)
    if scope == "user":
        env_user = os.environ.get("QSTACK_USER_FILE")
        if env_user is not None and env_user.strip():
            return os.path.expanduser(env_user.strip())
        return os.path.expanduser(USER_FILE)
    raise ValueError(f"unknown scope '{scope}' (expected: project or user)")


def _parse_backend_name(raw):
    backend, model = parse_reviewer_spec(raw)
    if model is not None:
        raise ValueError(f"expected backend name without ':model', got {raw!r}")
    return backend


def _build_updates_from_flags(ns, cfg):
    updates = {}
    rev_cfg = cfg.data["reviewers"]

    enabled_set = set()
    disabled_set = set()
    if ns.enable is not None:
        for item in _split_csv_items(ns.enable):
            enabled_set.add(_parse_backend_name(item))
    if ns.disable is not None:
        for item in _split_csv_items(ns.disable):
            disabled_set.add(_parse_backend_name(item))
    overlap = enabled_set & disabled_set
    if overlap:
        raise ValueError(f"backend(s) cannot be both enabled and disabled: {', '.join(sorted(overlap))}")
    for b in sorted(enabled_set):
        updates.setdefault(b, {})["enabled"] = True
    for b in sorted(disabled_set):
        updates.setdefault(b, {})["enabled"] = False

    if ns.model is not None:
        for item in ns.model:
            if "=" not in item:
                raise ValueError(f"--model value {item!r} must look like <backend>=<model|default>")
            raw_b, raw_m = item.split("=", 1)
            b = _parse_backend_name(raw_b)
            val = raw_m.strip()
            updates.setdefault(b, {})["model"] = None if val.lower() in ("", "none", "null", "default") else val

    if ns.priority is not None:
        prio_specs = _split_csv_items(ns.priority)
        parsed_prio = parse_candidate_specs(prio_specs, "--priority")
        updates["priority"] = [_canonical_spec(b, m) for b, m in parsed_prio]

    if ns.by_runtime is not None:
        by_rt = {}
        for item in ns.by_runtime:
            if "=" not in item:
                raise ValueError(f"--by-runtime value {item!r} must look like <runtime>=<spec1,spec2|clear>")
            raw_rt, raw_specs = item.split("=", 1)
            rt = normalize_runtime(raw_rt)
            if rt is None:
                raise ValueError(f"--by-runtime runtime cannot be empty/'none': {raw_rt!r}")
            val = raw_specs.strip()
            if val.lower() in ("clear", "inherit", "default", "none"):
                by_rt[rt] = None
            else:
                specs = _split_csv_items([val])
                parsed = parse_candidate_specs(specs, f"--by-runtime {rt}")
                by_rt[rt] = [_canonical_spec(b, m) for b, m in parsed]
        updates["priorityByRuntime"] = by_rt

    if ns.mode == "auto":
        updates["default"] = ["auto"]
    elif ns.mode == "off":
        updates["default"] = []
    elif ns.mode == "fixed":
        if ns.default is not None:
            def_specs = _split_csv_items(ns.default)
            parsed = parse_candidate_specs(def_specs, "--default")
            updates["default"] = [_canonical_spec(b, m) for b, m in parsed]
        else:
            existing = rev_cfg.get("default") or []
            non_auto = [s for s in existing if str(s).strip().lower() != "auto"]
            if not non_auto:
                raise ValueError("--mode fixed requires --default <spec1,spec2,...>")
            updates["default"] = non_auto
    elif ns.default is not None:
        def_specs = _split_csv_items(ns.default)
        parsed = parse_candidate_specs(def_specs, "--default")
        updates["default"] = [_canonical_spec(b, m) for b, m in parsed]
    return updates


def _prompt_line(prompt, default=None):
    suffix = f" [{default}]" if default is not None else ""
    sys.stdout.write(f"{prompt}{suffix}: ")
    sys.stdout.flush()
    line = sys.stdin.readline()
    if line == "":
        raise EOFError("end of input")
    val = line.strip()
    return val if val else default


def _interactive_setup_wizard(cfg, status):
    has_proj = bool(cfg.main_checkout)
    scope = "project" if has_proj else "user"
    if has_proj:
        choice = _prompt_line("Target scope (project = .claude/qstack.local.json, user = ~/.claude/qstack.json)", "project")
        scope = (choice or "project").strip().lower()
        if scope not in ("project", "user"):
            raise ValueError(f"invalid scope {scope!r} (expected: project or user)")

    installed = [name for name in ("codex", "claude", "antigravity") if status[name]["available"]]
    default_enabled = ",".join(installed) if installed else ",".join(
        name for name in ("codex", "claude", "antigravity") if status[name]["enabled"]
    )
    raw_enabled = _prompt_line("Enabled reviewer CLIs (comma-separated, or 'none')", default_enabled or "none")
    enabled_set = set()
    if (raw_enabled or "").strip().lower() not in ("", "none"):
        for item in _split_csv_items([raw_enabled]):
            enabled_set.add(_parse_backend_name(item))

    mode = (_prompt_line("Selection mode (auto = pick highest cross-vendor CLI, fixed, off)", "auto") or "auto").strip().lower()
    if mode not in ("auto", "fixed", "off"):
        raise ValueError(f"invalid mode {mode!r} (expected: auto, fixed, or off)")

    updates = {
        b: {"enabled": (b in enabled_set)} for b in ("codex", "claude", "antigravity")
    }
    if mode == "off":
        updates["default"] = []
    elif mode == "fixed":
        cur_default = ",".join(s for s in (cfg.data["reviewers"].get("default") or []) if s != "auto") or default_enabled
        raw_def = _prompt_line("Fixed reviewer(s) (comma-separated)", cur_default)
        parsed = parse_candidate_specs(_split_csv_items([raw_def or ""]), "default")
        updates["default"] = [_canonical_spec(b, m) for b, m in parsed]
    else:
        updates["default"] = ["auto"]
        cur_prio = list(cfg.data["reviewers"].get("priority") or DEFAULT_PRIORITY)
        prioritized = [s for s in cur_prio if parse_reviewer_spec(s)[0] in enabled_set]
        seen_backends = {parse_reviewer_spec(s)[0] for s in prioritized}
        for b in DEFAULT_PRIORITY:
            if b not in seen_backends and all(parse_reviewer_spec(s)[0] != b for s in cur_prio):
                cur_prio.append(b)
        for s in cur_prio:
            if s not in prioritized:
                prioritized.append(s)
        raw_prio = _prompt_line("Global priority order (comma-separated)", ",".join(prioritized))
        parsed_prio = parse_candidate_specs(_split_csv_items([raw_prio or ""]), "priority")
        updates["priority"] = [_canonical_spec(b, m) for b, m in parsed_prio]

        by_rt = {}
        existing_by_rt = cfg.data["reviewers"].get("priorityByRuntime") or {}
        for rt in HOST_RUNTIMES:
            cur_rt = existing_by_rt.get(rt)
            cur_rt_txt = ",".join(cur_rt) if cur_rt else "inherit"
            ans = (_prompt_line(f"Optional priority inside {rt} ('inherit' or comma list)", cur_rt_txt) or "inherit").strip()
            if ans.lower() in ("inherit", "clear", "default", "none"):
                by_rt[rt] = None
            else:
                parsed_rt = parse_candidate_specs(_split_csv_items([ans]), f"priorityByRuntime.{rt}")
                by_rt[rt] = [_canonical_spec(b, m) for b, m in parsed_rt]
        updates["priorityByRuntime"] = by_rt

    return scope, updates


def _tui_setup_wizard(cfg, status, meta, no_color=False):
    from lib.adapters import get_plugin_version
    from lib.tui import TUI, Choice, TuiCancelled

    ui = TUI(force_color=False if no_color else None, force_plain=bool(no_color), total_steps=4)
    ui.hero(get_plugin_version(), "CROSS-VENDOR PEER REVIEWER SETUP")
    ui.intro("REVIEWERS SETUP", tag=f"mode={meta['mode']}")

    avail_rows = []
    for name in ("codex", "claude", "antigravity"):
        info = status[name]
        state_badge = ui.theme.green("installed") if info["available"] else ui.theme.slate("missing")
        en_badge = ui.theme.cyan("enabled") if info["enabled"] else ui.theme.slate("disabled")
        mod_txt = info["defaultModel"] or "(cli default)"
        extra = ""
        if "probe" in info:
            p = info["probe"]
            extra = ui.theme.green(f" · probe OK ({p['latencyMs']}ms)") if p["ok"] else ui.theme.coral(f" · probe FAIL ({p['error']})")
        avail_rows.append((name, f"{state_badge} · {en_badge} · cli={info['cli']} · model={mod_txt}{extra}"))
    ui.note_card("Reviewer CLI Availability", avail_rows, tone="accent")

    matrix_rows = [
        (f"inside {rt}", f"{meta['matrix'][rt]['selected'] or '(none eligible)'}  {ui.theme.slate('(' + ', '.join(meta['matrix'][rt]['priority']) + ')')}")
        for rt in HOST_RUNTIMES
    ]
    ui.note_card("Current Cross-Vendor Matrix", matrix_rows, tone="dim")

    has_proj = bool(cfg.main_checkout)
    scope = "project" if has_proj else "user"
    ui.step_header(1, "Configuration Scope", "Personal preference layer — never modifies team guardrails.")
    if has_proj:
        scope = ui.select_one(
            "Where should reviewer preferences be saved?",
            [
                Choice("project", "This project (.claude/qstack.local.json)", hint="gitignored · shared across worktrees", badge="project", badge_tone="accent"),
                Choice("user", f"Global ({cfg.user_path or '~/.claude/qstack.json'})", hint="applies to every qstack project"),
            ],
            default="project",
        )
    else:
        ui.step_done("Configuration Scope", f"Global ({cfg.user_path or '~/.claude/qstack.json'})")

    ui.step_header(2, "Enabled Reviewer CLIs", "Toggle which installed CLIs may act as peer reviewers.")
    installed = [name for name in ("codex", "claude", "antigravity") if status[name]["available"]]
    default_on = set(installed) if installed else {name for name in ("codex", "claude", "antigravity") if status[name]["enabled"]}
    cli_choices = [
        Choice(
            value=b,
            label=f"{b} ({status[b]['cli']})",
            badge="installed" if status[b]["available"] else "not on PATH",
            badge_tone="ok" if status[b]["available"] else "warn",
            hint=f"model: {status[b]['defaultModel'] or 'cli default'}",
            selected=(b in default_on),
        )
        for b in ("codex", "claude", "antigravity")
    ]
    enabled_list = ui.select_many("Enabled reviewer backends", cli_choices)
    enabled_set = set(enabled_list)

    ui.step_header(3, "Selection Mode", "Auto cross-vendor avoids matching your active host runtime.")
    mode = ui.select_one(
        "Reviewer resolution mode",
        [
            Choice("auto", "Auto cross-vendor (Recommended)", hint="automatically picks highest eligible non-host CLI", badge="smart", badge_tone="accent"),
            Choice("fixed", "Fixed reviewer(s)", hint="always run a specific backend or multi-model list"),
            Choice("off", "Off (disable external peer review)", hint="sets reviewers.default = []"),
        ],
        default="auto",
    )

    updates = {
        b: {"enabled": (b in enabled_set)} for b in ("codex", "claude", "antigravity")
    }

    ui.step_header(4, "Priority & Routing", "Order preferred cross-vendor backends.")
    if mode == "off":
        updates["default"] = []
        ui.step_done("Priority & Routing", "External peer review disabled")
    elif mode == "fixed":
        cur_default = ",".join(s for s in (cfg.data["reviewers"].get("default") or []) if s != "auto") or ",".join(enabled_list)
        raw_def = ui.prompt_text(
            "Fixed reviewer spec(s) (comma-separated, e.g. codex,claude:opus)",
            default=cur_default,
        )
        parsed = parse_candidate_specs(_split_csv_items([raw_def or ""]), "default")
        updates["default"] = [_canonical_spec(b, m) for b, m in parsed]
    else:
        updates["default"] = ["auto"]
        cur_prio = list(cfg.data["reviewers"].get("priority") or DEFAULT_PRIORITY)
        ordered = [s for s in cur_prio if parse_reviewer_spec(s)[0] in enabled_set]
        for b in DEFAULT_PRIORITY:
            if all(parse_reviewer_spec(s)[0] != b for s in ordered):
                ordered.append(b)
        for s in cur_prio:
            if s not in ordered:
                ordered.append(s)

        prio_choices = [
            Choice(
                value=spec,
                label=spec,
                badge="enabled" if parse_reviewer_spec(spec)[0] in enabled_set else "disabled",
                badge_tone="ok" if parse_reviewer_spec(spec)[0] in enabled_set else "dim",
            )
            for spec in ordered
        ]
        new_prio = ui.reorder_list(
            "Global priority order",
            prio_choices,
            subtitle="Highest enabled & installed non-host backend wins.",
        )
        parsed_prio = parse_candidate_specs(new_prio, "priority")
        updates["priority"] = [_canonical_spec(b, m) for b, m in parsed_prio]

        want_overrides = ui.confirm(
            "Customize per-runtime priority overrides?",
            default=False,
            subtitle="Optional: e.g. prefer claude first when running inside Antigravity.",
            yes_label="Yes, customize",
            no_label="Inherit global order",
        )
        by_rt = {}
        existing_by_rt = cfg.data["reviewers"].get("priorityByRuntime") or {}
        if want_overrides:
            for rt in HOST_RUNTIMES:
                cur_rt = existing_by_rt.get(rt)
                cur_rt_txt = ",".join(cur_rt) if cur_rt else "inherit"
                ans = ui.prompt_text(f"Priority inside {rt} ('inherit' or comma list)", default=cur_rt_txt).strip()
                if ans.lower() in ("inherit", "clear", "default", "none", ""):
                    by_rt[rt] = None
                else:
                    parsed_rt = parse_candidate_specs(_split_csv_items([ans]), f"priorityByRuntime.{rt}")
                    by_rt[rt] = [_canonical_spec(b, m) for b, m in parsed_rt]
        else:
            for rt in HOST_RUNTIMES:
                by_rt[rt] = None
        updates["priorityByRuntime"] = by_rt

    target_path = _setup_target_path(cfg, scope)
    if not ui.confirm(f"Save settings to {target_path}?", default=True, yes_label="Save settings", no_label="Cancel"):
        raise TuiCancelled()
    return ui, scope, target_path, updates


def _write_reviewer_settings(target_path, updates):
    if os.path.exists(target_path):
        try:
            existing = read_json(target_path)
        except (OSError, ValueError) as err:
            raise RuntimeError(f"{target_path}: cannot read JSON ({err})")
        if not isinstance(existing, dict):
            raise RuntimeError(f"{target_path}: top level must be a JSON object")
    else:
        existing = {"version": 1}

    merged = copy.deepcopy(existing)
    if "version" not in merged:
        merged["version"] = 1
    current_rev = merged.get("reviewers")
    if current_rev is None:
        current_rev = {}
    elif not isinstance(current_rev, dict):
        raise RuntimeError(f"{target_path}: 'reviewers' must be a JSON object")
    merged["reviewers"] = deep_merge(current_rev, updates)
    write_atomic(target_path, json.dumps(merged, indent=2, ensure_ascii=False) + "\n")
    return merged


def _format_matrix_lines(matrix):
    lines = []
    for rt in HOST_RUNTIMES:
        info = matrix[rt]
        picked = info["selected"] or "(none eligible)"
        lines.append(f"  inside {rt:11} -> {picked}  (order: {', '.join(info['priority'])})")
    return lines


def _print_setup_overview(cfg, status, matrix, meta):
    print("Reviewer CLI availability:")
    for name in ("codex", "claude", "antigravity"):
        info = status[name]
        path_txt = "installed" if info["available"] else "missing"
        en_txt = "enabled" if info["enabled"] else "disabled"
        mod_txt = info["defaultModel"] or "(cli default)"
        probe_txt = ""
        if "probe" in info:
            p = info["probe"]
            probe_txt = f"  probe=OK ({p['latencyMs']}ms)" if p["ok"] else f"  probe=FAIL ({p['error']})"
        print(f"  {name:11} cli={info['cli']:6} {path_txt:9} {en_txt:8} model={mod_txt}{probe_txt}")

    rev_cfg = cfg.data["reviewers"]
    prio = rev_cfg.get("priority") or DEFAULT_PRIORITY
    print()
    print(f"Current mode: {meta['mode']} (configured={'yes' if meta['configured'] else 'defaults'})")
    print(f"Global priority: {', '.join(prio)}")
    print("Effective cross-vendor resolution:")
    for line in _format_matrix_lines(matrix):
        print(line)


def cmd_reviewers_setup(cfg, args):
    """Inspect or write personal cross-vendor reviewer priority and availability settings."""
    parser = argparse.ArgumentParser(prog="qstack reviewers setup", allow_abbrev=False)
    parser.add_argument("--scope", choices=("project", "user"), default=None, help="write target (.claude/qstack.local.json or ~/.claude/qstack.json)")
    parser.add_argument("--mode", choices=("auto", "fixed", "off"), default=None, help="reviewer resolution mode")
    parser.add_argument("--priority", action="append", default=None, help="comma-separated global priority list (e.g. codex,claude,antigravity)")
    parser.add_argument("--default", action="append", default=None, help="comma-separated static reviewers when --mode fixed")
    parser.add_argument("--by-runtime", action="append", default=None, help="per-runtime override '<runtime>=<spec1,spec2|clear>'")
    parser.add_argument("--enable", action="append", default=None, help="comma-separated reviewer backends to enable")
    parser.add_argument("--disable", action="append", default=None, help="comma-separated reviewer backends to disable")
    parser.add_argument("--model", action="append", default=None, help="override default model '<backend>=<model|default>'")
    parser.add_argument("--probe", action="store_true", help="live-probe installed CLIs before configuring")
    parser.add_argument("--probe-timeout", type=int, default=30, help="per-backend probe timeout seconds (default: 30)")
    parser.add_argument("--show", action="store_true", help="print status, matrix, and setup guidance without writing")
    parser.add_argument("--yes", action="store_true", help="apply flag updates without prompting")
    parser.add_argument("--interactive", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--no-color", action="store_true", help="disable ANSI colors in interactive mode")
    parser.add_argument("--json", dest="as_json", action="store_true", help="emit JSON")
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if ns.probe_timeout < 5:
        print("qstack: --probe-timeout must be at least 5 seconds", file=sys.stderr)
        return 2

    has_mutating_flags = any(
        val is not None
        for val in (ns.mode, ns.priority, ns.default, ns.by_runtime, ns.enable, ns.disable, ns.model)
    )
    status = _backend_status_map(cfg.data["reviewers"], run_probe=ns.probe, probe_timeout=ns.probe_timeout)
    meta = None
    if not (has_mutating_flags and not ns.show):
        try:
            _, _, meta = resolve_reviewers_detailed(cfg)
        except ValueError as err:
            print(f"qstack: {err}", file=sys.stderr)
            return 2

    try:
        if has_mutating_flags and not ns.show:
            scope = ns.scope or ("project" if cfg.main_checkout else "user")
            target_path = _setup_target_path(cfg, scope)
            updates = _build_updates_from_flags(ns, cfg)
            if not ns.yes and sys.stdin.isatty() and not ns.as_json:
                ans = _prompt_line(f"Write reviewer settings to {target_path}? [Y/n]", "y")
                if ans.strip().lower() not in ("y", "yes"):
                    print("Aborted.")
                    return 1
            written_doc = _write_reviewer_settings(target_path, updates)
            from lib.config import Config
            new_cfg = Config(cwd=cfg.cwd)
            _, _, new_meta = resolve_reviewers_detailed(new_cfg)
            if ns.as_json:
                json.dump({
                    "saved": True,
                    "scope": scope,
                    "targetFile": target_path,
                    "reviewersConfig": written_doc.get("reviewers"),
                    "matrix": new_meta["matrix"],
                    "availableBackends": _backend_status_map(new_cfg.data["reviewers"]),
                }, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                print(f"Saved reviewer preferences to {target_path}")
                print("Effective cross-vendor resolution:")
                for line in _format_matrix_lines(new_meta["matrix"]):
                    print(line)
            return 0

        if not ns.show and not has_mutating_flags and (ns.interactive or sys.stdin.isatty()) and not ns.as_json:
            from lib.tui import TuiCancelled, can_use_raw_tty

            if can_use_raw_tty():
                try:
                    ui, scope, target_path, updates = _tui_setup_wizard(cfg, status, meta, no_color=ns.no_color)
                except (TuiCancelled, KeyboardInterrupt, EOFError):
                    print("\nAborted.", file=sys.stderr)
                    return 1
                _write_reviewer_settings(target_path, updates)
                from lib.config import Config
                new_cfg = Config(cwd=cfg.cwd)
                _, _, new_meta = resolve_reviewers_detailed(new_cfg)
                ui.note_card(
                    "Effective Cross-Vendor Resolution",
                    [
                        (f"inside {rt}", f"{new_meta['matrix'][rt]['selected'] or '(none eligible)'}  ({', '.join(new_meta['matrix'][rt]['priority'])})")
                        for rt in HOST_RUNTIMES
                    ],
                    tone="ok",
                )
                ui.outro(f"Saved reviewer preferences to {target_path}", tone="ok")
                return 0

            _print_setup_overview(cfg, status, meta["matrix"], meta)
            print()
            try:
                scope, updates = _interactive_setup_wizard(cfg, status)
            except EOFError:
                print("\nAborted.", file=sys.stderr)
                return 1
            target_path = _setup_target_path(cfg, scope)
            confirm = _prompt_line(f"Save settings to {target_path}? [Y/n]", "y")
            if confirm.strip().lower() not in ("y", "yes"):
                print("Aborted.")
                return 1
            _write_reviewer_settings(target_path, updates)
            from lib.config import Config
            new_cfg = Config(cwd=cfg.cwd)
            _, _, new_meta = resolve_reviewers_detailed(new_cfg)
            print(f"Saved reviewer preferences to {target_path}")
            for line in _format_matrix_lines(new_meta["matrix"]):
                print(line)
            return 0
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2
    except RuntimeError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 1

    # `--show` or non-TTY inspection: print status, matrix, and exact setup command examples.
    installed = [name for name in ("codex", "claude", "antigravity") if status[name]["available"]]
    example_prio = ",".join(installed) if len(installed) >= 2 else "codex,claude,antigravity"
    example_cmd = f"qstack reviewers setup --mode auto --priority {example_prio} --yes"
    if ns.as_json:
        json.dump({
            "saved": False,
            "mode": meta["mode"],
            "configured": meta["configured"],
            "hostRuntime": meta["hostRuntime"],
            "availableBackends": status,
            "matrix": meta["matrix"],
            "exampleCommand": example_cmd,
        }, sys.stdout, indent=2, ensure_ascii=False)
        print()
    else:
        _print_setup_overview(cfg, status, meta["matrix"], meta)
        print()
        print("Configure non-interactively with:")
        print(f"  {example_cmd}")
        print("  (add --by-runtime antigravity=claude,codex --disable antigravity --scope user|project as needed)")
    return 0


def cmd_reviewers(cfg, args):
    """Resolve peer reviewers from config or --select and check CLI availability or live liveness."""
    if args and args[0] == "setup":
        return cmd_reviewers_setup(cfg, args[1:])

    parser = argparse.ArgumentParser(prog="qstack reviewers", allow_abbrev=False)
    parser.add_argument(
        "--select",
        action="append",
        default=None,
        help="comma-separated reviewer specs (e.g. auto, codex, antigravity, claude:opus)",
    )
    parser.add_argument(
        "--host-runtime",
        default=None,
        help="override detected host runtime (claude, antigravity, codex, or none)",
    )
    parser.add_argument("--large", action="store_true", help="use largeTimeoutSeconds")
    parser.add_argument("--probe", action="store_true", help="run a minimal live prompt against each reviewer")
    parser.add_argument("--probe-timeout", type=int, default=30, help="per-backend probe timeout seconds (default: 30)")
    parser.add_argument("--json", dest="as_json", action="store_true", help="emit JSON")
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    if ns.probe_timeout < 5:
        print("qstack: --probe-timeout must be at least 5 seconds", file=sys.stderr)
        return 2
    try:
        resolved, errors, meta = resolve_reviewers_detailed(
            cfg,
            select_specs=ns.select,
            large=ns.large,
            host_runtime=ns.host_runtime,
        )
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2
    if ns.probe:
        for r in resolved:
            if r["enabled"] and r["available"]:
                probe = probe_reviewer(r, timeout_seconds=ns.probe_timeout)
                r["probe"] = probe
                if not probe["ok"]:
                    errors.append(f"reviewer '{r['spec']}' probe failed: {probe['error']}")
    cfg.emit_warnings()
    if ns.as_json:
        payload = {
            "hostRuntime": meta["hostRuntime"],
            "mode": meta["mode"],
            "configured": meta["configured"],
            "priority": meta["priority"],
            "skipped": meta["skipped"],
            "warnings": meta["warnings"],
            "setupHint": meta["setupHint"],
            "matrix": meta["matrix"],
            "reviewers": resolved,
            "errors": errors,
            "availableBackends": _backend_status_map(cfg.data["reviewers"]),
        }
        json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
        print()
    else:
        if not resolved and not errors:
            print("(none: peer review disabled because reviewers.default is empty)")
        for r in resolved:
            probe = r.get("probe")
            is_ok = r["enabled"] and r["available"] and (probe["ok"] if probe is not None else True)
            state = "OK" if is_ok else "FAIL"
            model_txt = r["model"] or "(cli default)"
            extra = f" effort={r['reasoningEffort']}" if "reasoningEffort" in r else ""
            sandbox = "read-only" if r["readOnlySandbox"] else "sandbox+clean-check"
            probe_txt = ""
            if probe is not None:
                probe_txt = f" probe=OK ({probe['latencyMs']}ms)" if probe["ok"] else f" probe=FAIL ({probe['error']})"
            host_note = f" [auto for {meta['hostRuntime']}]" if (meta["mode"] == "auto" and meta["hostRuntime"]) else ""
            print(f"{state:5} {r['backend']:12} cli={r['cli']:6} model={model_txt} timeout={r['timeoutSeconds']}s{extra} [{sandbox}]{host_note}{probe_txt}")
        if meta["skipped"]:
            skip_summary = "; ".join(f"{item['spec']} ({item['reason']})" for item in meta["skipped"])
            print(f"SKIPPED: {skip_summary}")
        for warn in meta["warnings"]:
            print(f"WARNING {warn}", file=sys.stderr)
        if meta["setupHint"] and not errors:
            print(f"HINT: {meta['setupHint']}")
        for err in errors:
            print(f"ERROR {err}", file=sys.stderr)
    return 1 if errors else 0
