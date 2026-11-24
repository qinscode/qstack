"""Runtime adapters for Claude Code, Codex, and Antigravity."""

import argparse
import json
import os
import re
import shlex
import sys

from lib.common import PLUGIN_ROOT, read_json, write_atomic
from lib.config import Config


def cmd_session_context(cfg, args):
    """Always-on rules, printed only in a project that has opted in with a team file."""
    parser = argparse.ArgumentParser(prog="qstack session-context", allow_abbrev=False)
    parser.add_argument("--runtime", choices=("claude", "codex"), default="claude")
    parser.add_argument("--format", dest="out_format", choices=("text", "codex-hook"), default="text")
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if ns.out_format == "codex-hook" and not sys.stdin.isatty():
        raw_stdin = sys.stdin.read().strip()
        if raw_stdin:
            try:
                payload = json.loads(raw_stdin)
            except ValueError:
                payload = None
            if isinstance(payload, dict):
                hook_cwd = payload.get("cwd")
                if isinstance(hook_cwd, str) and hook_cwd and os.path.isdir(hook_cwd):
                    if os.path.realpath(hook_cwd) != os.path.realpath(cfg.cwd):
                        cfg = Config(cwd=hook_cwd)

    if not cfg.checkout or not cfg.has_team:
        if ns.out_format == "codex-hook":
            print("{}")
        return 0

    with open(os.path.join(PLUGIN_ROOT, "rules", "session.md"), encoding="utf-8") as fh:
        text = fh.read()
    pace, autonomy = cfg.data["pace"], cfg.data["autonomy"]
    on = [k for k, v in autonomy.items() if v is True]
    off = [k for k, v in autonomy.items() if v is not True]
    text = (text.replace("{{SPEC_BUDGET}}", str(pace["specBudgetMinutes"]))
            .replace("{{PR_BUDGET}}", str(pace["prBudgetMinutes"]))
            .replace("{{ANNOUNCE}}", str(pace["announceOverMinutes"]))
            .replace("{{REQ_LINES}}", str(cfg.data["spec"]["maxRequirementLines"]))
            .replace("{{DESIGN_LINES}}", str(cfg.data["spec"]["maxDesignLines"]))
            .replace("{{AUTONOMY_ON}}", ", ".join(on) or "none")
            .replace("{{AUTONOMY_OFF}}", ", ".join(off) or "none")
            .replace("{{PLUGIN_ROOT}}", PLUGIN_ROOT))
    if ns.runtime == "codex":
        with open(os.path.join(PLUGIN_ROOT, "rules", "codex.md"), encoding="utf-8") as fh:
            codex_text = fh.read().replace("{{PLUGIN_ROOT}}", PLUGIN_ROOT)
        text = text.rstrip("\n") + "\n\n" + codex_text.lstrip("\n")

    if ns.out_format == "codex-hook":
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": text,
            }
        }, ensure_ascii=False))
        return 0

    sys.stdout.write(text)
    return 0


def ensure_qstack_shim(bin_dir, dry_run=False):
    """Create or update an executable `qstack` shim pointing at `PLUGIN_ROOT/bin/qstack`."""
    qstack_cli = os.path.join(PLUGIN_ROOT, "bin", "qstack")
    shim_path = os.path.join(os.path.expanduser(bin_dir), "qstack")
    shim_body = f"#!/bin/sh\nexec python3 -I {shlex.quote(qstack_cli)} \"$@\"\n"
    if os.path.lexists(shim_path) and os.path.isfile(shim_path) and not os.path.islink(shim_path):
        try:
            with open(shim_path, encoding="utf-8") as fh:
                existing_shim = fh.read()
        except OSError:
            existing_shim = None
        if existing_shim == shim_body and os.access(shim_path, os.X_OK):
            shim_action = "unchanged"
        else:
            shim_action = "updated"
    else:
        shim_action = "updated" if os.path.lexists(shim_path) else "created"
    if not dry_run and shim_action in ("created", "updated"):
        write_atomic(shim_path, shim_body, mode=0o755)
    return shim_path, shim_action, qstack_cli


def cmd_setup_codex(_cfg, args):
    """Install a stable qstack shim and idempotently wire Codex's SessionStart hook."""
    parser = argparse.ArgumentParser(prog="qstack setup-codex", allow_abbrev=False)
    parser.add_argument("--hooks-file", default=os.path.join("~", ".codex", "hooks.json"))
    parser.add_argument("--bin-dir", default=os.path.join("~", ".local", "bin"))
    parser.add_argument("--no-shim", action="store_true", help="do not create the qstack PATH shim")
    parser.add_argument("--dry-run", action="store_true", help="print actions without writing files")
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    qstack_cli = os.path.join(PLUGIN_ROOT, "bin", "qstack")
    shim_action = "skipped"
    shim_path = None
    if not ns.no_shim:
        shim_path, shim_action, qstack_cli = ensure_qstack_shim(ns.bin_dir, dry_run=ns.dry_run)
        hook_cmd = f"{shlex.quote(shim_path)} session-context --runtime codex --format codex-hook"
    else:
        hook_cmd = f"python3 -I {shlex.quote(qstack_cli)} session-context --runtime codex --format codex-hook"

    hooks_path = os.path.expanduser(ns.hooks_file)
    if os.path.exists(hooks_path):
        try:
            hooks_data = read_json(hooks_path)
        except (OSError, ValueError) as err:
            print(f"qstack: {hooks_path}: cannot read JSON ({err})", file=sys.stderr)
            return 1
        if not isinstance(hooks_data, dict):
            print(f"qstack: {hooks_path}: top level must be a JSON object", file=sys.stderr)
            return 1
        hooks_action = "unchanged"
    else:
        hooks_data = {}
        hooks_action = "created"

    hooks_obj = hooks_data.get("hooks")
    if hooks_obj is None:
        hooks_obj = {}
        hooks_data["hooks"] = hooks_obj
    elif not isinstance(hooks_obj, dict):
        print(f"qstack: {hooks_path}: 'hooks' must be an object", file=sys.stderr)
        return 1

    ss = hooks_obj.get("SessionStart")
    if ss is None:
        ss = []
        hooks_obj["SessionStart"] = ss
    elif not isinstance(ss, list):
        print(f"qstack: {hooks_path}: 'hooks.SessionStart' must be an array", file=sys.stderr)
        return 1

    found = False
    for group in ss:
        if not isinstance(group, dict):
            continue
        handlers = group.get("hooks")
        if not isinstance(handlers, list):
            continue
        for handler in handlers:
            if not isinstance(handler, dict):
                continue
            cmd_val = handler.get("command")
            if isinstance(cmd_val, str) and "qstack" in cmd_val and "session-context" in cmd_val:
                found = True
                if (
                    handler.get("type") != "command"
                    or handler.get("command") != hook_cmd
                    or handler.get("timeout") != 10
                ):
                    handler["type"] = "command"
                    handler["command"] = hook_cmd
                    handler["timeout"] = 10
                    if hooks_action != "created":
                        hooks_action = "updated"
                break
        if found:
            break

    if not found:
        ss.append({"hooks": [{"type": "command", "command": hook_cmd, "timeout": 10}]})
        if hooks_action != "created":
            hooks_action = "updated"

    if not ns.dry_run and hooks_action in ("created", "updated"):
        write_atomic(hooks_path, json.dumps(hooks_data, indent=2, ensure_ascii=False) + "\n")

    prefix = "[dry-run] " if ns.dry_run else ""
    if shim_path:
        print(f"{prefix}Shim: {shim_action} {shim_path} -> {qstack_cli}")
    else:
        print(f"{prefix}Shim: skipped (--no-shim)")
    print(f"{prefix}Hooks: {hooks_action} {hooks_path}")
    print(f"{prefix}Command: {hook_cmd}")

    config_toml = os.path.join(os.path.dirname(hooks_path), "config.toml")
    if os.path.isfile(config_toml):
        try:
            with open(config_toml, encoding="utf-8") as fh:
                toml_text = fh.read()
            if not re.search(r"(?m)^\s*hooks\s*=\s*true\b", toml_text):
                print(f"Note: enable `[features] hooks = true` in {config_toml} so Codex runs SessionStart hooks.")
        except OSError:
            pass
    return 0
