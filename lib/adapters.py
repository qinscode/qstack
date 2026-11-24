"""Runtime adapters for Claude Code, Codex, and Antigravity."""

import argparse
import json
import os
import re
import shlex
import sys

from lib.common import PLUGIN_ROOT, read_json, write_atomic
from lib.config import Config

QSTACK_WRAPPER_MARKERS = (
    "<!-- qstack-wrapper:",
    "(Antigravity live wrapper for `qstack:",
)


def cmd_session_context(cfg, args):
    """Always-on rules, printed only in a project that has opted in with a team file."""
    parser = argparse.ArgumentParser(prog="qstack session-context", allow_abbrev=False)
    parser.add_argument("--runtime", choices=("claude", "codex", "antigravity"), default="claude")
    parser.add_argument(
        "--format",
        dest="out_format",
        choices=("text", "codex-hook", "antigravity-hook"),
        default="text",
    )
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if ns.out_format in ("codex-hook", "antigravity-hook") and not sys.stdin.isatty():
        raw_stdin = sys.stdin.read().strip()
        if raw_stdin:
            try:
                payload = json.loads(raw_stdin)
            except ValueError:
                payload = None
            if isinstance(payload, dict):
                hook_cwd = payload.get("cwd")
                if not (isinstance(hook_cwd, str) and hook_cwd):
                    wpaths = payload.get("workspacePaths")
                    if isinstance(wpaths, list) and wpaths and isinstance(wpaths[0], str):
                        hook_cwd = wpaths[0]
                if isinstance(hook_cwd, str) and hook_cwd and os.path.isdir(hook_cwd):
                    if os.path.realpath(hook_cwd) != os.path.realpath(cfg.cwd):
                        cfg = Config(cwd=hook_cwd)

    if not cfg.checkout or not cfg.has_team:
        if ns.out_format in ("codex-hook", "antigravity-hook"):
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
    if ns.runtime in ("codex", "antigravity"):
        with open(os.path.join(PLUGIN_ROOT, "rules", f"{ns.runtime}.md"), encoding="utf-8") as fh:
            adapter_text = fh.read().replace("{{PLUGIN_ROOT}}", PLUGIN_ROOT)
        text = text.rstrip("\n") + "\n\n" + adapter_text.lstrip("\n")

    if ns.out_format == "codex-hook":
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": text,
            }
        }, ensure_ascii=False))
        return 0

    if ns.out_format == "antigravity-hook":
        print(json.dumps({
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": text,
                    }
                }
            ]
        }, ensure_ascii=False))
        return 0

    sys.stdout.write(text)
    return 0


def ensure_qstack_shim(bin_dir, dry_run=False):
    """Create or update a dynamic self-healing `qstack` shim that picks the newest installed version."""
    qstack_cli = os.path.join(PLUGIN_ROOT, "bin", "qstack")
    shim_path = os.path.join(os.path.expanduser(bin_dir), "qstack")
    fallback_quoted = shlex.quote(qstack_cli)
    shim_body = "\n".join([
        "#!/bin/sh",
        'TARGET=""',
        'if [ -n "${QSTACK_CLI:-}" ] && [ -f "$QSTACK_CLI" ]; then',
        '  TARGET="$QSTACK_CLI"',
        "else",
        "  CANDIDATES=$(",
        '    for p in "$HOME/.claude/plugins/cache/qstack/qstack"/*/bin/qstack "$HOME/.codex/plugins/cache/qstack/qstack"/*/bin/qstack; do',
        '      [ -f "$p" ] || continue',
        "      ver=${p%/bin/qstack}",
        "      ver=${ver##*/}",
        "      printf '%s\\t%s\\n' \"$ver\" \"$p\"",
        "    done",
        "  )",
        '  if [ -n "$CANDIDATES" ]; then',
        "    TARGET=$(printf '%s\\n' \"$CANDIDATES\" | LC_ALL=C sort -V | tail -n 1)",
        "    TARGET=${TARGET#*\t}",
        "  fi",
        "fi",
        f'if [ -z "$TARGET" ] && [ -f {fallback_quoted} ]; then',
        f"  TARGET={fallback_quoted}",
        "fi",
        'if [ -z "$TARGET" ] && [ -f "$HOME/Projects/qstack/bin/qstack" ]; then',
        '  TARGET="$HOME/Projects/qstack/bin/qstack"',
        "fi",
        'if [ -z "$TARGET" ]; then',
        '  echo "qstack: CLI not found in plugin cache, install path, or $HOME/Projects/qstack/bin/qstack" >&2',
        "  exit 1",
        "fi",
        'exec python3 -I "$TARGET" "$@"',
        "",
    ])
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


def cmd_setup_codex(cfg, args):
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
    if not getattr(cfg, "personal_reviewers_configured", False):
        print(f"{prefix}Reviewers: auto cross-vendor enabled; customize priority/availability with `qstack reviewers setup`")
    return 0


def _unquote_yaml_scalar(raw):
    val = raw.strip()
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        inner = val[1:-1]
        try:
            return json.loads(f'"{inner}"') if "\\" in inner else inner
        except ValueError:
            return inner
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1].replace("''", "'")
    return val


def parse_frontmatter(text):
    """Parse ONLY the top-level keys inside the leading `---` ... `---` YAML frontmatter."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    fm_lines = []
    closed = False
    for line in lines[1:]:
        if line.strip() == "---":
            closed = True
            break
        fm_lines.append(line)
    if not closed:
        return {}

    result = {}
    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        m = re.match(r"^([A-Za-z0-9_-]+):(.*)$", line)
        if not m:
            i += 1
            continue
        key = m.group(1)
        rest = m.group(2).strip()
        if rest in ("|", ">", "|-", ">-"):
            block = []
            j = i + 1
            while j < len(fm_lines) and (fm_lines[j].startswith((" ", "\t")) or fm_lines[j].strip() == ""):
                block.append(fm_lines[j].strip())
                j += 1
            sep = "\n" if rest.startswith("|") else " "
            result[key] = sep.join(part for part in block if part).strip()
            i = j
            continue
        if rest == "":
            # Nested mapping (e.g. metadata:) or multiline indented scalar; collect plain indented text.
            j = i + 1
            parts = []
            while j < len(fm_lines) and (fm_lines[j].startswith((" ", "\t")) or fm_lines[j].strip() == ""):
                parts.append(fm_lines[j].strip())
                j += 1
            result[key] = " ".join(p for p in parts if p)
            i = j
            continue
        parts = [rest]
        j = i + 1
        while j < len(fm_lines) and fm_lines[j].startswith((" ", "\t")):
            parts.append(fm_lines[j].strip())
            j += 1
        result[key] = _unquote_yaml_scalar(" ".join(parts))
        i = j
    return result


def is_qstack_antigravity_wrapper(content):
    """True when an existing `.agents/skills/<name>/SKILL.md` is managed by qstack."""
    return any(marker in (content or "") for marker in QSTACK_WRAPPER_MARKERS)


def _render_antigravity_wrapper(name, description):
    skill_dir = os.path.join(PLUGIN_ROOT, "skills", name)
    skill_md = os.path.join(skill_dir, "SKILL.md")
    cache_root = os.path.dirname(PLUGIN_ROOT)
    cur_ver = os.path.basename(PLUGIN_ROOT)
    has_version_dir = os.path.basename(cache_root) == "qstack" and bool(re.match(r"^\d+\.\d+\.\d+", cur_ver))
    lines = [
        "---",
        f"name: {name}",
        f"description: {json.dumps(description, ensure_ascii=False)}",
        "---",
        "",
        f"<!-- qstack-wrapper: {name} -->",
        f"# {name} (Antigravity live wrapper for `qstack:{name}`)",
        "",
        f"This skill live-wraps your installed `qstack` plugin skill (`{skill_md}`) so Antigravity, Codex, and Claude Code share one source of truth.",
        "",
        f"1. Call `read_file` on `{skill_md}` in full (and any companion `.md` or reference files it links to in `{skill_dir}/`).",
    ]
    next_step = 2
    if has_version_dir:
        lines.append(
            f"2. If `{cache_root}/` has a newer version directory than `{cur_ver}`, "
            f"read that newest version's `skills/{name}/SKILL.md` instead."
        )
        next_step = 3
    lines.append(
        f"{next_step}. Resolve `${{CLAUDE_PLUGIN_ROOT}}` to that `qstack` directory and follow those instructions verbatim, "
        f"applying the Antigravity tool mappings in `rules/antigravity.md` (and the project's `.agents/rules/` adapter if present)."
    )
    lines.append("")
    return "\n".join(lines)


def cmd_sync_antigravity(cfg, args):
    """Generate live `.agents/skills/` wrappers (skipping locked skills) and wire `.agents/hooks.json`."""
    parser = argparse.ArgumentParser(prog="qstack sync-antigravity", allow_abbrev=False)
    parser.add_argument("--repo", help="target repository directory (default: main checkout)")
    parser.add_argument("--bin-dir", default=os.path.join("~", ".local", "bin"))
    parser.add_argument("--no-shim", action="store_true", help="do not create/update the qstack PATH shim")
    parser.add_argument("--no-hooks", action="store_true", help="do not write/update .agents/hooks.json")
    parser.add_argument("--dry-run", action="store_true", help="print planned actions without writing files")
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if ns.repo:
        repo_root = os.path.abspath(os.path.expanduser(ns.repo))
        if not os.path.isdir(repo_root):
            print(f"qstack: --repo {ns.repo!r} is not an existing directory", file=sys.stderr)
            return 2
    else:
        repo_root = cfg.main_checkout or cfg.checkout
        if not repo_root:
            print("qstack: not inside a git checkout; pass --repo <dir>", file=sys.stderr)
            return 1

    qstack_cli = os.path.join(PLUGIN_ROOT, "bin", "qstack")
    shim_action = "skipped"
    shim_path = None
    if not ns.no_shim and not ns.no_hooks:
        shim_path, shim_action, qstack_cli = ensure_qstack_shim(ns.bin_dir, dry_run=ns.dry_run)
        hook_cmd = f"{shlex.quote(shim_path)} session-context --runtime antigravity --format antigravity-hook"
    else:
        hook_cmd = f"python3 -I {shlex.quote(qstack_cli)} session-context --runtime antigravity --format antigravity-hook"

    skills_src_root = os.path.join(PLUGIN_ROOT, "skills")
    agents_dir = os.path.join(repo_root, ".agents")
    agents_skills_dir = os.path.join(agents_dir, "skills")
    bundled_names = sorted(
        d for d in os.listdir(skills_src_root)
        if os.path.isdir(os.path.join(skills_src_root, d))
        and os.path.isfile(os.path.join(skills_src_root, d, "SKILL.md"))
    )

    created = []
    updated = []
    unchanged = []
    removed_locked = []
    skipped_locked = []
    skipped_custom = []

    for name in bundled_names:
        with open(os.path.join(skills_src_root, name, "SKILL.md"), encoding="utf-8") as fh:
            raw_skill = fh.read()
        fm = parse_frontmatter(raw_skill)
        locked = str(fm.get("disable-model-invocation", "")).strip().lower() == "true"
        desc = fm.get("description") or name
        wrapper_dir = os.path.join(agents_skills_dir, name)
        wrapper_file = os.path.join(wrapper_dir, "SKILL.md")

        if locked:
            if os.path.isfile(wrapper_file):
                try:
                    with open(wrapper_file, encoding="utf-8") as fh:
                        existing = fh.read()
                except OSError:
                    existing = ""
                if is_qstack_antigravity_wrapper(existing):
                    if not ns.dry_run:
                        os.unlink(wrapper_file)
                        try:
                            if not os.listdir(wrapper_dir):
                                os.rmdir(wrapper_dir)
                        except OSError:
                            pass
                    removed_locked.append(name)
                else:
                    print(f"qstack: warning: leaving non-qstack skill untouched: {wrapper_file}", file=sys.stderr)
                    skipped_custom.append(name)
            else:
                skipped_locked.append(name)
            continue

        body = _render_antigravity_wrapper(name, desc)
        if os.path.isfile(wrapper_file):
            try:
                with open(wrapper_file, encoding="utf-8") as fh:
                    existing = fh.read()
            except OSError:
                existing = ""
            if not is_qstack_antigravity_wrapper(existing):
                print(f"qstack: warning: leaving non-qstack skill untouched: {wrapper_file}", file=sys.stderr)
                skipped_custom.append(name)
                continue
            if existing == body:
                unchanged.append(name)
                continue
            if not ns.dry_run:
                write_atomic(wrapper_file, body)
            updated.append(name)
        else:
            if not ns.dry_run:
                write_atomic(wrapper_file, body)
            created.append(name)

    hooks_path = os.path.join(agents_dir, "hooks.json")
    hooks_action = "skipped"
    if not ns.no_hooks:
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

        desired_ss = [{"type": "command", "command": hook_cmd, "timeout": 10}]
        existing_qstack = hooks_data.get("qstack")
        if existing_qstack is None:
            hooks_data["qstack"] = {"SessionStart": desired_ss}
            if hooks_action != "created":
                hooks_action = "updated"
        elif not isinstance(existing_qstack, dict):
            print(f"qstack: {hooks_path}: 'qstack' entry must be an object", file=sys.stderr)
            return 1
        elif existing_qstack.get("SessionStart") != desired_ss:
            existing_qstack["SessionStart"] = desired_ss
            if hooks_action != "created":
                hooks_action = "updated"

        if not ns.dry_run and hooks_action in ("created", "updated"):
            write_atomic(hooks_path, json.dumps(hooks_data, indent=2, ensure_ascii=False) + "\n")

    prefix = "[dry-run] " if ns.dry_run else ""
    print(f"{prefix}Repo:             {repo_root}")
    if shim_path:
        print(f"{prefix}Shim:             {shim_action} {shim_path} -> {qstack_cli}")
    print(
        f"{prefix}Wrappers:         created={len(created)} updated={len(updated)} unchanged={len(unchanged)} "
        f"removed_locked={len(removed_locked)} skipped_locked={len(skipped_locked)} skipped_custom={len(skipped_custom)}"
    )
    if removed_locked:
        print(f"{prefix}Removed locked:   {', '.join(removed_locked)}")
    if skipped_locked:
        print(f"{prefix}Skipped locked:   {', '.join(skipped_locked)}")
    if not ns.no_hooks:
        print(f"{prefix}Hooks:            {hooks_action} {hooks_path}")
        print(f"{prefix}Command:          {hook_cmd}")
    if not getattr(cfg, "personal_reviewers_configured", False):
        print(f"{prefix}Reviewers:        auto cross-vendor enabled; customize priority/availability with `qstack reviewers setup`")
    return 0
