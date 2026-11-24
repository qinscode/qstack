"""Reviewer backend resolution, CLI checks, and live liveness probes."""

import argparse
import json
import sys

from lib.common import on_path

REVIEWER_BACKENDS = {
    "codex": {"cli": "codex", "readOnlySandbox": True},
    "antigravity": {"cli": "agy", "readOnlySandbox": False},
    "claude": {"cli": "claude", "readOnlySandbox": False},
}
REVIEWER_ALIASES = {"agy": "antigravity"}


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


def cmd_reviewers(cfg, args):
    """Resolve peer reviewers from config or --select and check CLI availability."""
    parser = argparse.ArgumentParser(prog="qstack reviewers", allow_abbrev=False)
    parser.add_argument(
        "--select",
        action="append",
        default=None,
        help="comma-separated reviewer specs (e.g. codex,antigravity,claude or claude:opus)",
    )
    parser.add_argument("--large", action="store_true", help="use largeTimeoutSeconds")
    parser.add_argument("--json", dest="as_json", action="store_true", help="emit JSON")
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    try:
        resolved, errors = resolve_reviewers(cfg, select_specs=ns.select, large=ns.large)
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2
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
            state = "OK" if (r["enabled"] and r["available"]) else "FAIL"
            model_txt = r["model"] or "(cli default)"
            extra = f" effort={r['reasoningEffort']}" if "reasoningEffort" in r else ""
            sandbox = "read-only" if r["readOnlySandbox"] else "sandbox+clean-check"
            print(f"{state:5} {r['backend']:12} cli={r['cli']:6} model={model_txt} timeout={r['timeoutSeconds']}s{extra} [{sandbox}]")
        for err in errors:
            print(f"ERROR {err}", file=sys.stderr)
    return 1 if errors else 0
