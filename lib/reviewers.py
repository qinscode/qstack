"""Reviewer backend resolution, CLI checks, and live liveness probes."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time

from lib.common import on_path

REVIEWER_BACKENDS = {
    "codex": {"cli": "codex", "readOnlySandbox": True},
    "antigravity": {"cli": "agy", "readOnlySandbox": False},
    "claude": {"cli": "claude", "readOnlySandbox": False},
}
REVIEWER_ALIASES = {"agy": "antigravity"}
PROBE_PROMPT = "Reply with exactly OK and nothing else."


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


def resolve_reviewers(cfg, select_specs=None, large=False):
    """Resolve active peer reviewers from --select or cfg.reviewers.default."""
    rev_cfg = cfg.data["reviewers"]
    if select_specs is None:
        raw_specs = rev_cfg.get("default")
        if not isinstance(raw_specs, list):
            raise ValueError("reviewers.default must be a list of reviewer specs")
    else:
        raw_specs = []
        for chunk in select_specs:
            parts = [p.strip() for p in str(chunk).split(",") if p.strip()]
            if not parts:
                raise ValueError("--select must contain at least one reviewer spec")
            raw_specs.extend(parts)

    resolved = []
    errors = []
    seen = set()
    for raw in raw_specs:
        backend, model_override = parse_reviewer_spec(raw)
        bcfg = rev_cfg.get(backend) or {}
        model = model_override if model_override is not None else bcfg.get("model")
        key = (backend, model)
        if key in seen:
            continue
        seen.add(key)
        meta = REVIEWER_BACKENDS[backend]
        enabled = bool(bcfg.get("enabled", True))
        available = on_path(meta["cli"])
        timeout_key = "largeTimeoutSeconds" if large else "timeoutSeconds"
        timeout_val = int(bcfg.get(timeout_key, 900 if large else 600))
        entry = {
            "spec": f"{backend}:{model}" if model else backend,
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
        resolved.append(entry)
        if not enabled:
            errors.append(f"reviewer '{backend}' is disabled (reviewers.{backend}.enabled = false)")
        elif not available:
            errors.append(f"reviewer '{backend}' requires CLI '{meta['cli']}' on PATH")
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


def cmd_reviewers(cfg, args):
    """Resolve peer reviewers from config or --select and check CLI availability or live liveness."""
    parser = argparse.ArgumentParser(prog="qstack reviewers", allow_abbrev=False)
    parser.add_argument(
        "--select",
        action="append",
        default=None,
        help="comma-separated reviewer specs (e.g. codex,antigravity,claude or claude:opus)",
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
        resolved, errors = resolve_reviewers(cfg, select_specs=ns.select, large=ns.large)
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
            "reviewers": resolved,
            "errors": errors,
            "availableBackends": {
                name: {
                    "cli": meta["cli"],
                    "enabled": bool((cfg.data["reviewers"].get(name) or {}).get("enabled", True)),
                    "available": on_path(meta["cli"]),
                    "defaultModel": (cfg.data["reviewers"].get(name) or {}).get("model"),
                }
                for name, meta in REVIEWER_BACKENDS.items()
            },
        }
        json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
        print()
    else:
        if not resolved:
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
            print(f"{state:5} {r['backend']:12} cli={r['cli']:6} model={model_txt} timeout={r['timeoutSeconds']}s{extra} [{sandbox}]{probe_txt}")
        for err in errors:
            print(f"ERROR {err}", file=sys.stderr)
    return 1 if errors else 0
