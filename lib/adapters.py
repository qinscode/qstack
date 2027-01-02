"""Runtime adapters for Claude Code, Codex, and Antigravity."""

import argparse
import json
import os
import re
import shlex
import sys

from lib.common import PLUGIN_ROOT, read_json, write_atomic
from lib.config import Config, load_trusted_team_config
from lib.dashboard_proxy import format_install_instructions, resolve_dashboard_root
from lib.upstream import maybe_start_background_upgrade

QSTACK_WRAPPER_MARKERS = (
    "<!-- qstack-wrapper:",
    "(Antigravity live wrapper for `qstack:",
)
QSTACK_VERSION_RE = re.compile(r"<!--\s*qstack-version:\s*([^\s>]+)\s*-->")
_TRUSTED_MERGE_KEYS = ("agentMerge", "onlineChecks", "holdPaths", "highRiskPaths", "requireEvidence", "requireVerifiedKinds")


def get_plugin_version(base_root=None):
    """Read `version` from `<base_root>/.claude-plugin/plugin.json` (default: PLUGIN_ROOT)."""
    root = base_root or PLUGIN_ROOT
    try:
        data = read_json(os.path.join(root, ".claude-plugin", "plugin.json"))
        ver = str((data or {}).get("version") or "").strip()
        return ver or "unknown"
    except (OSError, ValueError):
        return "unknown"


def _render_effective_facts(data, trusted_data=None, policy_source=None):
    """Render a compact (<= 10 lines) summary of effective config facts for session-context."""
    lines = []
    merge = (trusted_data or data).get("merge") or {}
    merge_parts = [
        f"`agentMerge={merge.get('agentMerge', 'allowed')}`",
        f"`method={merge.get('method', 'merge')}`",
    ]
    if merge.get("anchorCheck"):
        merge_parts.append(f"`anchorCheck={merge['anchorCheck']}`")
    req_ev = merge.get("requireEvidence") or []
    if req_ev:
        merge_parts.append("`requireEvidence=" + ",".join(str(x) for x in req_ev) + "`")
    req_ver = merge.get("requireVerifiedKinds") or []
    if req_ver:
        merge_parts.append("`requireVerifiedKinds=" + ",".join(str(x) for x in req_ver) + "`")
    lines.append(f"- **Merge:** {', '.join(merge_parts)}")
    if merge.get("onlineChecks") is False:
        lines.append(
            "- **No online checks (`merge.onlineChecks=false`):** local checks are the gate. After the last commit run all "
            "checks the change needs as one command, `qstack verify --kind test -- sh -c '<a> && <b>'`; `merge-watch` "
            "then merges without waiting, and refuses a head commit without that record."
        )

    hold_paths = merge.get("holdPaths") or []
    hold_str = ", ".join(f"`{p}`" for p in hold_paths) if hold_paths else "none"
    lines.append(f"- **Hold paths (`merge.holdPaths`):** {hold_str}")

    high_risk = merge.get("highRiskPaths") or []
    if high_risk:
        lines.append(f"- **High-risk paths (`merge.highRiskPaths`):** {', '.join(f'`{p}`' for p in high_risk)}")

    if trusted_data is not None:
        wt_merge = data.get("merge") or {}
        if any(wt_merge.get(k) != merge.get(k) for k in _TRUSTED_MERGE_KEYS):
            src_label = policy_source or "trusted baseline"
            lines.append(
                f"- **Trusted policy notice:** worktree `.claude/qstack.json` differs from `{src_label}`; "
                "trusted baseline merge rules above are enforced."
            )

    reviewers = data.get("reviewers") or {}
    reviewers_enabled = reviewers.get("enabled", True)
    reviewers_default = reviewers.get("default")
    if reviewers_enabled is False:
        rev_str = "none (disabled) (`reviewers.enabled=false`)"
    elif isinstance(reviewers_default, list) and reviewers_default:
        rev_str = ", ".join(f"`{r}`" for r in reviewers_default)
    else:
        rev_str = "none (disabled)"
    lines.append(f"- **Reviewers (`reviewers.default`):** {rev_str}")

    tests = data.get("tests") or {}
    trusted_never = ((trusted_data or data).get("tests") or {}).get("never") or []
    never_cmds = []
    for entry in trusted_never:
        cmd = entry.get("command") if isinstance(entry, dict) else entry
        if cmd:
            never_cmds.append(f"`{cmd}`")
    if never_cmds:
        lines.append(f"- **Never run (`tests.never`):** {', '.join(never_cmds)}")

    targeted = tests.get("targeted") or []
    if targeted:
        if len(targeted) <= 5:
            items = []
            for entry in targeted:
                if isinstance(entry, dict):
                    label = entry.get("name") or entry.get("paths") or "tests"
                    cmd = entry.get("command") or ""
                    cwd = entry.get("cwd")
                    part = f"{label}: `{cmd}`" if cmd else str(label)
                    if cwd:
                        part += f" (`{cwd}/`)"
                    items.append(part)
                else:
                    items.append(f"`{entry}`")
            lines.append(f"- **Targeted tests (`tests.targeted`):** {'; '.join(items)}")
        else:
            lines.append(f"- **Targeted tests (`tests.targeted`):** {len(targeted)} entries configured")

    board = data.get("board") or {}
    if board.get("enabled"):
        bnum = board.get("number")
        extra = f" (project #{bnum})" if bnum is not None else ""
        lines.append(f"- **Board:** `board.enabled=true`{extra}")

    workflow_doc = (data.get("docs") or {}).get("workflow")
    if workflow_doc:
        lines.append(f"- **Workflow doc (`docs.workflow`):** `{workflow_doc}`")

    return "\n".join(lines)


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
    trusted_data = None
    policy_source = None
    try:
        trusted_data, policy_source = load_trusted_team_config(cfg, fetch=False)
    except RuntimeError:
        trusted_data = None
        policy_source = None

    pace = cfg.data["pace"]
    autonomy = dict(cfg.data["autonomy"])
    if trusted_data and (trusted_data.get("merge") or {}).get("agentMerge") == "never":
        autonomy["mergeOnGreen"] = False
        autonomy["unattendedMerge"] = False
    # On is the default and changes nothing in the rules, so only off is worth the tokens.
    merge_watch = autonomy.pop("mergeWatch", None) is True
    on = [k for k, v in autonomy.items() if v is True]
    off = [k for k, v in autonomy.items() if isinstance(v, bool) and v is False]
    effective_facts = _render_effective_facts(cfg.data, trusted_data=trusted_data, policy_source=policy_source)
    if not merge_watch:
        effective_facts += (
            "\n- **Merge watch:** off (`autonomy.mergeWatch`). After opening a PR do not run `qstack merge-watch` or wait for "
            "its checks: report it as open and leave checks and merge to the developer. If they tell you to merge "
            "it, run `qstack merge-watch <pr> --approved`."
        )
        for path, switches in cfg.contradicted_merge_switches:
            effective_facts += (
                f" `{path}` also sets {', '.join(f'`{s}`' for s in switches)} to true, which has no effect while "
                "`mergeWatch` is false: tell the developer once."
            )
    upgrade_notice = maybe_start_background_upgrade(cfg)
    if upgrade_notice:
        effective_facts = effective_facts + "\n" + upgrade_notice
    text = (text.replace("{{SPEC_BUDGET}}", str(pace["specBudgetMinutes"]))
            .replace("{{PR_BUDGET}}", str(pace["prBudgetMinutes"]))
            .replace("{{ANNOUNCE}}", str(pace["announceOverMinutes"]))
            .replace("{{REQ_LINES}}", str(cfg.data["spec"]["maxRequirementLines"]))
            .replace("{{DESIGN_LINES}}", str(cfg.data["spec"]["maxDesignLines"]))
            .replace("{{AUTONOMY_ON}}", ", ".join(on) or "none")
            .replace("{{AUTONOMY_OFF}}", ", ".join(off) or "none")
            .replace("{{EFFECTIVE_FACTS}}", effective_facts)
            .replace("{{PLUGIN_ROOT}}", PLUGIN_ROOT))
    if pace.get("detailLog") is True:
        with open(os.path.join(PLUGIN_ROOT, "rules", "detail-log.md"), encoding="utf-8") as fh:
            text = text.rstrip("\n") + "\n\n" + fh.read().replace("{{PLUGIN_ROOT}}", PLUGIN_ROOT)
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
    rev_cfg = cfg.data.get("reviewers") or {}
    if rev_cfg.get("enabled", True) is False or rev_cfg.get("default") == []:
        print(f"{prefix}Reviewers: disabled (enable anytime with `qstack reviewers enable` or `qstack reviewers setup`)")
    elif not getattr(cfg, "personal_reviewers_configured", False):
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


_TRIGGER_SENTENCE_RE = re.compile(
    r"^(?:Start ONLY|Use when|Use after|Use right after|Do NOT|NOT for)\b"
)
_MD_LINK_RE = re.compile(r"(\[[^\]]+\]\()([^)\s]+)(\))")


def _split_frontmatter_and_body(text):
    """Return `(frontmatter_dict, body_text)` for a SKILL.md document."""
    fm = parse_frontmatter(text)
    lines = text.splitlines(keepends=True)
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                return fm, "".join(lines[idx + 1:]).lstrip("\r\n")
    return fm, text.lstrip("\r\n")


def _split_sentences(text):
    """Split prose into sentences while ignoring punctuation inside parentheses or e.g./i.e."""
    sentences = []
    start = 0
    depth = 0
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        elif depth == 0 and ch in ".!?" and (i + 1 == n or text[i + 1].isspace()):
            prefix = text[max(0, i - 3):i + 1].lower()
            if not (prefix.endswith("e.g.") or prefix.endswith("i.e.")):
                seg = text[start:i + 1].strip()
                if seg:
                    sentences.append(seg)
                j = i + 1
                while j < n and text[j].isspace():
                    j += 1
                start = j
                i = j
                continue
        i += 1
    tail = text[start:].strip()
    if tail:
        sentences.append(tail)
    return sentences


def _compact_skill_description(description, max_len=240):
    """Trim verbose body prose from long skill descriptions while keeping trigger & negative cues intact."""
    desc = " ".join(str(description or "").split())
    if len(desc) <= max_len:
        return desc
    sents = _split_sentences(desc)
    if len(sents) <= 1:
        return desc
    kept = [sents[0]]
    for sent in sents[1:]:
        if _TRIGGER_SENTENCE_RE.search(sent) or '"用 ' in sent or '"/' in sent:
            kept.append(sent)
    joined = " ".join(kept)
    return joined if len(joined) < len(desc) else desc


def _resolve_inlined_skill_body(name, raw_body, plugin_root=None):
    """Resolve `${CLAUDE_PLUGIN_ROOT}` and relative companion `.md` links for single-hop inlining."""
    base_root = plugin_root or PLUGIN_ROOT
    skill_dir = os.path.join(base_root, "skills", name)
    body = raw_body.replace("${CLAUDE_PLUGIN_ROOT}", base_root)
    companion_files = set()
    if os.path.isdir(skill_dir):
        companion_files = {
            f for f in os.listdir(skill_dir)
            if f.endswith(".md") and f != "SKILL.md"
        }

    has_companion_ref = False
    out_lines = []
    in_fence = False

    def _rewrite_link(match):
        nonlocal has_companion_ref
        prefix, target, suffix = match.group(1), match.group(2), match.group(3)
        if target.startswith(("http://", "https://", "#", "/")):
            return match.group(0)
        rel_path, _, anchor = target.partition("#")
        if not rel_path.endswith(".md"):
            return match.group(0)
        resolved = os.path.normpath(os.path.join(skill_dir, rel_path))
        if os.path.isfile(resolved):
            has_companion_ref = True
            new_target = f"{resolved}#{anchor}" if anchor else resolved
            return f"{prefix}{new_target}{suffix}"
        return match.group(0)

    for line in body.splitlines(keepends=True):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            out_lines.append(line)
            continue
        if in_fence:
            out_lines.append(line)
            continue
        rewritten = _MD_LINK_RE.sub(_rewrite_link, line)
        if not has_companion_ref and companion_files:
            for comp in companion_files:
                if comp in rewritten:
                    has_companion_ref = True
                    break
        out_lines.append(rewritten)

    return "".join(out_lines).rstrip("\n"), has_companion_ref


def is_qstack_antigravity_wrapper(content):
    """True when an existing `.agents/skills/<name>/SKILL.md` is managed by qstack."""
    return any(marker in (content or "") for marker in QSTACK_WRAPPER_MARKERS)


def _current_link(root):
    """(link, root) for a root in a plugin cache, whose folder name changes with every version; else None."""
    if os.path.join(os.sep, "plugins", "cache", "") not in os.path.realpath(root):
        return None
    return os.path.join(os.path.expanduser("~"), ".claude", "qstack", "current", os.path.basename(os.path.dirname(root)))


def link_current_version(root):
    """Point `~/.claude/qstack/current/<plugin>` at `root`. Best effort: without it the wrappers name `root` itself."""
    link = _current_link(root)
    if not link or (os.path.islink(link) and os.readlink(link) == root):
        return
    if os.path.lexists(link) and not os.path.islink(link):
        print(f"qstack: warning: {link} is not a link; the wrappers keep this version's own path", file=sys.stderr)
        return
    tmp = f"{link}.{os.getpid()}"
    try:
        os.makedirs(os.path.dirname(link), exist_ok=True)
        os.symlink(root, tmp)
        os.replace(tmp, link)
    except OSError as err:
        print(f"qstack: warning: could not link {link}: {err}", file=sys.stderr)


def render_wrapper_for_repo(name, src_skill_md, root):
    """The wrapper as `sync-antigravity` writes it. It names the `current` link, not the version's folder, so a
    repository that tracks its wrappers sees a change only when a skill's text changed."""
    with open(src_skill_md, encoding="utf-8") as fh:
        fm, raw_body = _split_frontmatter_and_body(fh.read())
    body = _render_antigravity_wrapper(name, fm.get("description") or name, raw_body=raw_body, plugin_root=root)
    link = _current_link(root)
    # Any link counts, also one an upgrade has not moved yet: `doctor` runs before the next sync.
    if link and os.path.islink(link):
        body = body.replace(root + "/", link + "/")
    return body


def same_wrapper(one, other):
    """Equal but for the version stamp, which records the version that last changed the text."""
    return QSTACK_VERSION_RE.sub("", one) == QSTACK_VERSION_RE.sub("", other)


def _render_antigravity_wrapper(name, description, raw_body=None, plugin_root=None):
    base_root = plugin_root or PLUGIN_ROOT
    skill_dir = os.path.join(base_root, "skills", name)
    skill_md = os.path.join(skill_dir, "SKILL.md")
    if raw_body is None and os.path.isfile(skill_md):
        with open(skill_md, encoding="utf-8") as fh:
            _, raw_body = _split_frontmatter_and_body(fh.read())
    compact_desc = _compact_skill_description(description)
    resolved_body, has_companion_ref = _resolve_inlined_skill_body(name, raw_body or "", plugin_root=base_root)

    lines = [
        "---",
        f"name: {name}",
        f"description: {json.dumps(compact_desc, ensure_ascii=False)}",
        "---",
        "",
        f"<!-- qstack-wrapper: {name} -->",
        f"<!-- qstack-version: {get_plugin_version(base_root)} -->",
    ]
    if has_companion_ref:
        lines.append(f"> Companion `.md` files referenced below live in `{skill_dir}/`.")
        lines.append("")
    if resolved_body:
        lines.append(resolved_body)
    lines.append("")
    return "\n".join(lines)


def cmd_sync_antigravity(cfg, args):
    """Generate live `.agents/skills/` wrappers (skipping locked skills) and wire `.agents/hooks.json`."""
    parser = argparse.ArgumentParser(prog="qstack sync-antigravity", allow_abbrev=False)
    parser.add_argument("--repo", help="target repository directory (default: main checkout)")
    parser.add_argument("--bin-dir", default=os.path.join("~", ".local", "bin"))
    parser.add_argument("--with-dashboard", action="store_true", help="include optional qstack-dashboard skill wrapper")
    parser.add_argument("--without-dashboard", action="store_true", help="exclude optional qstack-dashboard skill wrapper")
    parser.add_argument("--no-shim", action="store_true", help="do not create/update the qstack PATH shim")
    parser.add_argument("--no-hooks", action="store_true", help="do not write/update .agents/hooks.json")
    parser.add_argument("--dry-run", action="store_true", help="print planned actions without writing files")
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if ns.with_dashboard and ns.without_dashboard:
        print("qstack: pass either --with-dashboard or --without-dashboard, not both", file=sys.stderr)
        return 2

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

    if ns.with_dashboard:
        dash_root, _ = resolve_dashboard_root(allow_dev_checkout=True)
        dash_skill_md = os.path.join(dash_root, "skills", "dashboard", "SKILL.md") if dash_root else None
        if not dash_skill_md or not os.path.isfile(dash_skill_md):
            print(f"qstack: --with-dashboard requested, but {format_install_instructions()}", file=sys.stderr)
            return 1
        include_dashboard = True
    elif ns.without_dashboard:
        dash_root = None
        dash_skill_md = None
        include_dashboard = False
    else:
        dash_root, _ = resolve_dashboard_root(allow_dev_checkout=False)
        dash_skill_md = os.path.join(dash_root, "skills", "dashboard", "SKILL.md") if dash_root else None
        include_dashboard = bool(dash_skill_md and os.path.isfile(dash_skill_md))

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
    skill_entries = [
        (name, os.path.join(skills_src_root, name, "SKILL.md"), PLUGIN_ROOT)
        for name in bundled_names
    ]
    if include_dashboard and "dashboard" not in bundled_names:
        skill_entries.append(("dashboard", dash_skill_md, dash_root))
        skill_entries.sort(key=lambda item: item[0])

    if not ns.dry_run:
        for root in {entry[2] for entry in skill_entries}:
            link_current_version(root)

    created = []
    updated = []
    unchanged = []
    removed_locked = []
    removed_optional = []
    skipped_locked = []
    skipped_custom = []

    for name, src_skill_md, src_plugin_root in skill_entries:
        with open(src_skill_md, encoding="utf-8") as fh:
            raw_skill = fh.read()
        fm, _raw_body = _split_frontmatter_and_body(raw_skill)
        locked = str(fm.get("disable-model-invocation", "")).strip().lower() == "true"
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

        body = render_wrapper_for_repo(name, src_skill_md, src_plugin_root)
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
            if same_wrapper(existing, body):
                unchanged.append(name)
                continue
            if not ns.dry_run:
                write_atomic(wrapper_file, body)
            updated.append(name)
        else:
            if not ns.dry_run:
                write_atomic(wrapper_file, body)
            created.append(name)

    if not include_dashboard and "dashboard" not in bundled_names:
        opt_dir = os.path.join(agents_skills_dir, "dashboard")
        opt_file = os.path.join(opt_dir, "SKILL.md")
        if os.path.isfile(opt_file):
            try:
                with open(opt_file, encoding="utf-8") as fh:
                    existing = fh.read()
            except OSError:
                existing = ""
            if is_qstack_antigravity_wrapper(existing):
                if not ns.dry_run:
                    os.unlink(opt_file)
                    try:
                        if not os.listdir(opt_dir):
                            os.rmdir(opt_dir)
                    except OSError:
                        pass
                removed_optional.append("dashboard")
            else:
                print(f"qstack: warning: leaving non-qstack skill untouched: {opt_file}", file=sys.stderr)
                skipped_custom.append("dashboard")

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
    if removed_optional:
        print(f"{prefix}Removed optional: {', '.join(removed_optional)}")
    if skipped_locked:
        print(f"{prefix}Skipped locked:   {', '.join(skipped_locked)}")
    print(f"{prefix}Dashboard skill:  {'included' if include_dashboard else 'omitted (pass --with-dashboard to include)'}")
    if not ns.no_hooks:
        print(f"{prefix}Hooks:            {hooks_action} {hooks_path}")
        print(f"{prefix}Command:          {hook_cmd}")
    rev_cfg = cfg.data.get("reviewers") or {}
    if rev_cfg.get("enabled", True) is False or rev_cfg.get("default") == []:
        print(f"{prefix}Reviewers:        disabled (enable anytime with `qstack reviewers enable` or `qstack reviewers setup`)")
    elif not getattr(cfg, "personal_reviewers_configured", False):
        print(f"{prefix}Reviewers:        auto cross-vendor enabled; customize priority/availability with `qstack reviewers setup`")
    return 0
