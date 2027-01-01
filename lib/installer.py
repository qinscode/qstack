"""Interactive TUI and deterministic CLI installer for qstack (`qstack install`)."""

from __future__ import annotations

import argparse
import contextlib
import copy
import glob
import io
import json
import os
import sys

from lib.adapters import (
    cmd_setup_codex,
    cmd_sync_antigravity,
    ensure_qstack_shim,
    get_plugin_version,
)
from lib.common import (
    LOCAL_FILE,
    PERSONAL_SECTIONS,
    PLUGIN_ROOT,
    TEAM_FILE,
    deep_merge,
    git,
    on_path,
    read_json,
    run_cmd,
    slug_from_remote,
    write_atomic,
)
from lib.config import Config
from lib.dashboard_proxy import discover_dashboard_caches, is_dashboard_installed
from lib.doctor import cmd_doctor
from lib.reviewers import (
    DEFAULT_PRIORITY,
    HOST_RUNTIMES,
    REVIEWER_BACKENDS,
    _backend_status_map,
    resolve_reviewers_detailed,
)
from lib.tui import TUI, Choice, TuiCancelled
from lib.upstream import QSTACK_REPO_SLUG, parse_version_tuple

ALL_RUNTIMES = ("claude", "codex", "antigravity")

AUTONOMY_PRESETS = {
    "safe": {
        "label": "Guardrailed (Safe default)",
        "hint": "Ask before spec answers, review fixes, commits, and merges",
        "values": {
            "selfAnswerSpecGates": False,
            "actOnReviewFindings": False,
            "commitWhenVerified": False,
            "mergeOnGreen": False,
            "unattendedMerge": False,
            "cleanupWorktreeOnMerge": False,
        },
    },
    "balanced": {
        "label": "Co-Pilot (Balanced)",
        "hint": "Auto-fix review findings & commit when verified; ask before merge",
        "values": {
            "selfAnswerSpecGates": False,
            "actOnReviewFindings": True,
            "commitWhenVerified": True,
            "mergeOnGreen": False,
            "unattendedMerge": False,
            "cleanupWorktreeOnMerge": False,
        },
    },
    "autonomous": {
        "label": "Full Velocity (Merge on green)",
        "hint": "Verified-to-merged autonomy (still obeys team holdPaths & agentMerge)",
        "values": {
            "selfAnswerSpecGates": True,
            "actOnReviewFindings": True,
            "commitWhenVerified": True,
            "mergeOnGreen": True,
            "unattendedMerge": False,
            "cleanupWorktreeOnMerge": True,
        },
    },
}


def _discover_qstack_caches() -> dict[str, list[tuple[tuple[int, ...], str, str]]]:
    home = os.path.expanduser("~")
    found: dict[str, list[tuple[tuple[int, ...], str, str]]] = {"claude": [], "codex": []}
    for runtime in ("claude", "codex"):
        pat = os.path.join(home, f".{runtime}", "plugins", "cache", "qstack", "qstack", "*", "bin", "qstack")
        for cli_path in glob.glob(pat):
            if os.path.isfile(cli_path):
                root_dir = os.path.dirname(os.path.dirname(cli_path))
                ver = os.path.basename(root_dir)
                found[runtime].append((parse_version_tuple(ver), ver, cli_path))
        found[runtime].sort(key=lambda item: item[0], reverse=True)
    return found


def _discover_newest_cli() -> str:
    caches = _discover_qstack_caches()
    combined = [*caches["claude"], *caches["codex"]]
    if not combined:
        return os.path.join(PLUGIN_ROOT, "bin", "qstack")
    combined.sort(key=lambda item: item[0], reverse=True)
    return combined[0][2]


def _has_codex_hook(hooks_file: str) -> bool:
    if not os.path.isfile(hooks_file):
        return False
    try:
        data = read_json(hooks_file)
    except (OSError, ValueError):
        return False
    ss = ((data or {}).get("hooks") or {}).get("SessionStart")
    if not isinstance(ss, list):
        return False
    for group in ss:
        handlers = group.get("hooks") if isinstance(group, dict) else None
        if not isinstance(handlers, list):
            continue
        for h in handlers:
            cmd = h.get("command") if isinstance(h, dict) else None
            if isinstance(cmd, str) and "qstack" in cmd and "session-context" in cmd:
                return True
    return False


def _dir_on_path(target_dir: str) -> bool:
    want = os.path.realpath(os.path.expanduser(target_dir))
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry:
            continue
        try:
            if os.path.realpath(os.path.expanduser(entry)) == want:
                return True
        except OSError:
            continue
    return False


def detect_repo_profile(repo_root: str | None) -> dict:
    """Inspect a git checkout to detect existing docs and project stack hints safely."""
    profile = {
        "slug": None,
        "defaultBranch": "main",
        "docs": {},
        "stack": [],
        "suggestedTests": [],
    }
    if not repo_root or not os.path.isdir(repo_root):
        return profile

    profile["slug"] = slug_from_remote(git("remote", "get-url", "origin", cwd=repo_root))
    head = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD", cwd=repo_root)
    if head and "/" in head:
        profile["defaultBranch"] = head.split("/", 1)[1]
    else:
        cur_branch = git("rev-parse", "--abbrev-ref", "HEAD", cwd=repo_root)
        if cur_branch and cur_branch != "HEAD":
            profile["defaultBranch"] = cur_branch

    doc_candidates = {
        "workflow": ("docs/workflow.md", "docs/WORKFLOW.md", "WORKFLOW.md"),
        "adrDir": ("docs/adr", "docs/adrs"),
        "knowledgeDir": ("docs/knowledge",),
        "rulesDir": (".claude/rules",),
        "codingStandards": ("docs/coding-standards.md", "docs/CODING_STANDARDS.md"),
    }
    for key, rels in doc_candidates.items():
        want_dir = key.endswith("Dir")
        for rel in rels:
            full = os.path.join(repo_root, rel)
            if (want_dir and os.path.isdir(full)) or (not want_dir and os.path.isfile(full)):
                profile["docs"][key] = rel
                break

    if os.path.isfile(os.path.join(repo_root, "package.json")):
        if os.path.isfile(os.path.join(repo_root, "pnpm-lock.yaml")):
            profile["stack"].append("Node (pnpm)")
            profile["suggestedTests"].append({"name": "JS/TS unit tests", "command": "pnpm test -- <file>"})
        elif os.path.isfile(os.path.join(repo_root, "bun.lockb")) or os.path.isfile(os.path.join(repo_root, "bun.lock")):
            profile["stack"].append("Node/Bun")
            profile["suggestedTests"].append({"name": "Bun tests", "command": "bun test <file>"})
        elif os.path.isfile(os.path.join(repo_root, "yarn.lock")):
            profile["stack"].append("Node (yarn)")
            profile["suggestedTests"].append({"name": "JS/TS unit tests", "command": "yarn test <file>"})
        else:
            profile["stack"].append("Node (npm)")
            profile["suggestedTests"].append({"name": "JS/TS unit tests", "command": "npm test -- <file>"})

    if os.path.isfile(os.path.join(repo_root, "pyproject.toml")) or os.path.isfile(os.path.join(repo_root, "pytest.ini")):
        profile["stack"].append("Python")
        profile["suggestedTests"].append({"name": "Python tests", "command": "pytest <file>"})
    elif os.path.isdir(os.path.join(repo_root, "tests")) and any(
        f.endswith(".py") for f in os.listdir(os.path.join(repo_root, "tests"))
    ):
        profile["stack"].append("Python (unittest)")
        profile["suggestedTests"].append({"name": "Python unittest", "command": "python3 -m unittest <module>"})

    if os.path.isfile(os.path.join(repo_root, "go.mod")):
        profile["stack"].append("Go")
        profile["suggestedTests"].append({"name": "Go tests", "command": "go test ./<pkg> -run <Test>"})

    if os.path.isfile(os.path.join(repo_root, "Cargo.toml")):
        profile["stack"].append("Rust")
        profile["suggestedTests"].append({"name": "Rust tests", "command": "cargo test <test_name>"})

    if glob.glob(os.path.join(repo_root, "*.sln")) or glob.glob(os.path.join(repo_root, "*.csproj")):
        profile["stack"].append(".NET")
        profile["suggestedTests"].append({"name": ".NET tests", "command": "dotnet test --filter <Test>"})

    return profile


def probe_environment(cfg: Config, repo_dir: str | None = None, bin_dir: str | None = None) -> dict:
    """Fast local environment radar (zero network calls)."""
    home = os.path.expanduser("~")
    resolved_bin = os.path.expanduser(bin_dir or os.path.join("~", ".local", "bin"))
    shim_path = os.path.join(resolved_bin, "qstack")
    codex_hooks = os.path.join(home, ".codex", "hooks.json")

    target_repo = None
    if repo_dir:
        cand = os.path.abspath(os.path.expanduser(repo_dir))
        if os.path.isdir(cand):
            target_repo = cand
    else:
        target_repo = cfg.main_checkout or cfg.checkout

    repo_cfg = Config(cwd=target_repo) if (target_repo and os.path.realpath(target_repo) != os.path.realpath(cfg.cwd)) else cfg
    repo_profile = detect_repo_profile(target_repo)

    q_caches = _discover_qstack_caches()
    d_caches = discover_dashboard_caches()
    reviewer_status = _backend_status_map(repo_cfg.data["reviewers"])

    return {
        "version": get_plugin_version(),
        "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "tools": {
            "git": on_path("git"),
            "gh": on_path("gh"),
        },
        "runtimes": {
            "claude": {
                "available": on_path("claude"),
                "installedVersion": q_caches["claude"][0][1] if q_caches["claude"] else None,
            },
            "codex": {
                "available": on_path("codex"),
                "installedVersion": q_caches["codex"][0][1] if q_caches["codex"] else None,
                "hooksConfigured": _has_codex_hook(codex_hooks),
                "hooksFile": codex_hooks,
            },
            "antigravity": {
                "available": on_path("agy"),
                "repoSynced": bool(target_repo and os.path.isdir(os.path.join(target_repo, ".agents", "skills"))),
            },
        },
        "dashboard": {
            "installed": is_dashboard_installed(allow_dev_checkout=False),
            "devCheckoutAvailable": is_dashboard_installed(allow_dev_checkout=True),
            "claudeCached": bool(d_caches["claude"]),
            "codexCached": bool(d_caches["codex"]),
        },
        "shim": {
            "path": shim_path,
            "binDir": resolved_bin,
            "exists": os.path.isfile(shim_path) and os.access(shim_path, os.X_OK),
            "onPath": _dir_on_path(resolved_bin),
        },
        "repo": {
            "path": target_repo,
            "isGit": bool(target_repo and git("rev-parse", "--show-toplevel", cwd=target_repo)),
            "slug": repo_profile["slug"] or repo_cfg.data["repo"].get("slug"),
            "defaultBranch": repo_profile["defaultBranch"],
            "hasTeamConfig": bool(target_repo and os.path.isfile(os.path.join(target_repo, TEAM_FILE))),
            "hasLocalConfig": bool(target_repo and os.path.isfile(os.path.join(target_repo, LOCAL_FILE))),
            "profile": repo_profile,
        },
        "personal": {
            "userPath": repo_cfg.user_path,
            "userExists": bool(repo_cfg.user_path and os.path.isfile(repo_cfg.user_path)),
            "localPath": (
                os.environ.get("QSTACK_LOCAL_FILE")
                or (os.path.join(target_repo, LOCAL_FILE) if target_repo else None)
            ),
            "reviewersConfigured": repo_cfg.personal_reviewers_configured,
            "reviewersEnabled": (
                repo_cfg.data["reviewers"].get("enabled", True) is not False
                and repo_cfg.data["reviewers"].get("default") != []
            ),
        },
        "reviewerBackends": reviewer_status,
    }


def _render_radar_card(ui: TUI, env: dict):
    t = ui.theme

    def _dot(ok: bool, name: str, extra: str = "") -> str:
        sym = t.green("✔") if ok else t.slate("○")
        lbl = name if ok else t.slate(name)
        sfx = f" {t.slate(extra)}" if extra else ""
        return f"{sym} {lbl}{sfx}"

    tools_txt = "   ".join([
        _dot(env["tools"]["git"], "git"),
        _dot(env["tools"]["gh"], "gh"),
        t.green("✔") + f" python {env['python']}",
    ])

    rt = env["runtimes"]
    rt_parts = []
    for key, label in (("claude", "claude"), ("codex", "codex"), ("antigravity", "agy")):
        info = rt[key]
        ver = f"v{info['installedVersion']}" if info.get("installedVersion") else ""
        if key == "codex" and info.get("hooksConfigured"):
            ver = f"{ver + ',' if ver else ''}hook"
        if key == "antigravity" and info.get("repoSynced"):
            ver = "synced"
        rt_parts.append(_dot(info["available"], label, f"({ver})" if ver else ""))
    runtimes_txt = "   ".join(rt_parts)

    dash = env["dashboard"]
    if dash["installed"]:
        dash_txt = t.green("✔") + " qstack-dashboard " + t.slate("(installed)")
    else:
        dash_txt = t.slate("○ qstack-dashboard (optional companion)")

    shim = env["shim"]
    if shim["exists"] and shim["onPath"]:
        shim_txt = t.green("✔") + f" {shim['path']} " + t.slate("(on PATH)")
    elif shim["exists"]:
        shim_txt = t.amber("▲") + f" {shim['path']} " + t.amber("(add dir to PATH)")
    else:
        shim_txt = t.slate(f"○ {shim['path']} (not yet installed)")

    repo = env["repo"]
    if repo["path"]:
        slug = repo["slug"] or os.path.basename(repo["path"])
        cfg_tag = t.green(".claude/qstack.json") if repo["hasTeamConfig"] else t.amber("uninitialized")
        stack_tag = f" · {', '.join(repo['profile']['stack'])}" if repo["profile"]["stack"] else ""
        repo_txt = f"{t.bold(slug)} {t.slate('(' + repo['defaultBranch'] + ')')} · {cfg_tag}{t.slate(stack_tag)}"
    else:
        repo_txt = t.slate("not inside a git repo (global install only)")

    ui.note_card(
        "Environment Radar",
        [
            ("Tools", tools_txt),
            ("Runtimes", runtimes_txt),
            ("Companion", dash_txt),
            ("CLI Shim", shim_txt),
            ("Repository", repo_txt),
        ],
        tone="accent",
    )


def _write_personal_sections(target_path: str, sections: dict) -> dict:
    """Safely merge ONLY personal sections (`reviewers`, `autonomy`, `pace`) into a personal config file."""
    filtered = {k: copy.deepcopy(v) for k, v in sections.items() if k in PERSONAL_SECTIONS}
    if not filtered:
        return {}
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
    for sec, val in filtered.items():
        cur = merged.get(sec)
        if cur is None:
            merged[sec] = copy.deepcopy(val)
        elif isinstance(cur, dict) and isinstance(val, dict):
            merged[sec] = deep_merge(cur, val)
        else:
            merged[sec] = copy.deepcopy(val)
    write_atomic(target_path, json.dumps(merged, indent=2, ensure_ascii=False) + "\n")
    return merged


def _build_team_starter(cfg: Config, repo_profile: dict | None = None, smart: bool = False, overrides: dict | None = None) -> dict:
    skip_init = set(PERSONAL_SECTIONS) | {"version", "dashboard"}
    starter = {"version": 1}
    starter.update({k: copy.deepcopy(v) for k, v in cfg.defaults.items() if k not in skip_init})
    if smart and repo_profile:
        if repo_profile.get("slug"):
            starter["repo"]["slug"] = repo_profile["slug"]
        if repo_profile.get("defaultBranch"):
            starter["repo"]["defaultBranch"] = repo_profile["defaultBranch"]
        for doc_key, rel_path in (repo_profile.get("docs") or {}).items():
            if doc_key in starter["docs"]:
                starter["docs"][doc_key] = rel_path
    if overrides:
        starter = deep_merge(starter, overrides)
    return starter


def _parse_runtimes_arg(raw_values: list[str] | None) -> list[str] | None:
    if raw_values is None:
        return None
    out: list[str] = []
    for chunk in raw_values:
        for item in chunk.split(","):
            tok = item.strip().lower()
            if not tok or tok == "none":
                continue
            if tok == "agy":
                tok = "antigravity"
            if tok == "all":
                for rt in ALL_RUNTIMES:
                    if rt not in out:
                        out.append(rt)
                continue
            if tok not in ALL_RUNTIMES:
                raise ValueError(f"unknown runtime {tok!r} (expected: claude, codex, antigravity, all, or none)")
            if tok not in out:
                out.append(tok)
    return out


def _default_plan_from_flags(ns, env: dict) -> dict:
    rt_info = env["runtimes"]
    explicit_runtimes = _parse_runtimes_arg(ns.runtimes)
    if explicit_runtimes is not None:
        runtimes = list(explicit_runtimes)
    else:
        runtimes = []
        if rt_info["claude"]["available"]:
            runtimes.append("claude")
        if rt_info["codex"]["available"] or rt_info["codex"]["hooksConfigured"]:
            runtimes.append("codex")
        if env["repo"]["path"] and (rt_info["antigravity"]["available"] or rt_info["antigravity"]["repoSynced"]):
            runtimes.append("antigravity")

    if ns.skip_claude and "claude" in runtimes:
        runtimes.remove("claude")
    if ns.skip_codex and "codex" in runtimes:
        runtimes.remove("codex")
    if ns.skip_antigravity and "antigravity" in runtimes:
        runtimes.remove("antigravity")

    if ns.with_dashboard:
        include_dashboard = True
    elif ns.without_dashboard:
        include_dashboard = False
    else:
        include_dashboard = bool(env["dashboard"]["installed"])

    if ns.scope:
        scope = ns.scope
    else:
        scope = "project" if (env["repo"]["path"] and env["personal"]["localPath"]) else "user"

    reviewers_mode = ns.reviewers or "keep"
    reviewers_priority = None
    if reviewers_mode == "auto":
        installed_rev = [b for b in DEFAULT_PRIORITY if env["reviewerBackends"][b]["available"]]
        reviewers_priority = installed_rev + [b for b in DEFAULT_PRIORITY if b not in installed_rev]

    autonomy_preset = ns.autonomy or "keep"
    auto_upgrade_mode = ns.auto_upgrade or "keep"

    if ns.do_init is not None:
        init_repo = bool(ns.do_init and env["repo"]["path"] and (ns.force_init or not env["repo"]["hasTeamConfig"]))
    else:
        init_repo = False

    if ns.run_doctor is not None:
        run_doctor = bool(ns.run_doctor and env["repo"]["path"])
    else:
        run_doctor = bool(env["repo"]["path"] and (env["repo"]["hasTeamConfig"] or init_repo))

    return {
        "runtimes": runtimes,
        "installShim": not ns.no_shim,
        "binDir": env["shim"]["binDir"],
        "repoPath": env["repo"]["path"],
        "includeDashboard": include_dashboard,
        "scope": scope,
        "reviewersMode": reviewers_mode,
        "reviewersPriority": reviewers_priority,
        "autonomyPreset": autonomy_preset,
        "autoUpgrade": auto_upgrade_mode,
        "initRepo": init_repo,
        "initSmart": True,
        "forceInit": bool(ns.force_init),
        "runDoctor": run_doctor,
    }


def _collect_interactive_plan(ui: TUI, ns, env: dict) -> dict:
    rt = env["runtimes"]
    repo = env["repo"]

    # Step 1: Runtimes & CLI Shim
    ui.step_header(1, "Target Runtimes & CLI Shim", "Choose which coding-agent runtimes and shims to configure.")
    target_choices = [
        Choice(
            value="claude",
            label="Claude Code",
            badge=f"installed v{rt['claude']['installedVersion']}" if rt["claude"]["installedVersion"] else ("detected" if rt["claude"]["available"] else "CLI missing"),
            badge_tone="ok" if rt["claude"]["available"] else "warn",
            hint="marketplace + qstack@qstack plugin",
            selected=bool(rt["claude"]["available"] and not ns.skip_claude),
        ),
        Choice(
            value="codex",
            label="Codex (CLI & Desktop)",
            badge=f"installed v{rt['codex']['installedVersion']}" if rt["codex"]["installedVersion"] else ("detected" if rt["codex"]["available"] else "CLI missing"),
            badge_tone="ok" if rt["codex"]["available"] else "warn",
            hint="plugin + ~/.codex/hooks.json SessionStart",
            selected=bool((rt["codex"]["available"] or rt["codex"]["hooksConfigured"]) and not ns.skip_codex),
        ),
        Choice(
            value="antigravity",
            label="Antigravity (Repo Sync)",
            badge="synced" if rt["antigravity"]["repoSynced"] else ("detected" if rt["antigravity"]["available"] else ("no repo" if not repo["path"] else "optional")),
            badge_tone="ok" if (rt["antigravity"]["available"] or rt["antigravity"]["repoSynced"]) else "dim",
            hint=".agents/skills/ wrappers + .agents/hooks.json",
            selected=bool(repo["path"] and (rt["antigravity"]["available"] or rt["antigravity"]["repoSynced"]) and not ns.skip_antigravity),
        ),
        Choice(
            value="shim",
            label=f"Global CLI shim ({env['shim']['path']})",
            badge="installed" if env["shim"]["exists"] else "recommended",
            badge_tone="ok" if env["shim"]["exists"] else "accent",
            hint="self-healing `qstack` launcher across caches",
            selected=not ns.no_shim,
        ),
    ]
    picked_targets = ui.select_many("Select targets to install / configure", target_choices)
    runtimes = [r for r in ALL_RUNTIMES if r in picked_targets]
    install_shim = "shim" in picked_targets

    repo_path = repo["path"]
    if "antigravity" in runtimes and not repo_path:
        entered = ui.prompt_text(
            "Repository directory for Antigravity sync",
            default="",
            subtitle="Leave blank to skip Antigravity sync for now.",
            validator=lambda p: None if (not p or os.path.isdir(os.path.expanduser(p))) else f"Not a directory: {p}",
        )
        if entered:
            repo_path = os.path.abspath(os.path.expanduser(entered))
        else:
            runtimes.remove("antigravity")

    # Step 2: Optional Companion Plugin
    ui.step_header(2, "Companion Plugins", "Keep core lean or bundle the local project progress dashboard.")
    dash_default = True if ns.with_dashboard else (False if ns.without_dashboard else bool(env["dashboard"]["installed"]))
    include_dashboard = ui.confirm(
        "Install optional qstack-dashboard companion plugin?",
        default=dash_default,
        subtitle="Loopback-only progress dashboard + static HTML export (zero remote writes).",
        yes_label="Yes, include dashboard",
        no_label="No, keep core lean",
    )

    # Step 3: Personal Preferences
    ui.step_header(3, "Personal Preferences", "Written only to personal layers — never relaxes team guardrails.")
    rev_backends = env["reviewerBackends"]
    installed_rev = [b for b in DEFAULT_PRIORITY if rev_backends[b]["available"]]
    rev_hint = ", ".join(installed_rev) if installed_rev else "none detected on PATH"

    default_rev_mode = ns.reviewers or ("off" if not env["personal"].get("reviewersEnabled", True) else "auto")
    reviewers_mode = ui.select_one(
        "Cross-vendor peer reviewer mode",
        [
            Choice("auto", "Auto cross-vendor (Recommended)", hint=f"auto-avoids host runtime · detected: {rev_hint}", badge="smart", badge_tone="accent"),
            Choice("keep", "Keep current reviewer settings", hint="do not modify reviewers config"),
            Choice("off", "Disable external peer review", hint="sets reviewers.enabled = false (preserves saved priority)"),
        ],
        default=default_rev_mode,
    )

    reviewers_priority = None
    if reviewers_mode == "auto":
        ordered_defaults = installed_rev + [b for b in DEFAULT_PRIORITY if b not in installed_rev]
        prio_items = [
            Choice(
                value=b,
                label=b,
                badge="installed" if rev_backends[b]["available"] else "not on PATH",
                badge_tone="ok" if rev_backends[b]["available"] else "dim",
                hint=f"cli: {REVIEWER_BACKENDS[b]['cli']}",
            )
            for b in ordered_defaults
        ]
        reviewers_priority = ui.reorder_list(
            "Peer reviewer priority order",
            prio_items,
            subtitle="Highest eligible cross-vendor CLI is picked automatically.",
        )

    autonomy_choices = [
        Choice(k, v["label"], hint=v["hint"], badge="default" if k == "safe" else "", badge_tone="accent")
        for k, v in AUTONOMY_PRESETS.items()
    ]
    autonomy_choices.append(Choice("keep", "Keep current autonomy settings", hint="leave existing file unchanged"))
    autonomy_preset = ui.select_one(
        "Personal autonomy level",
        autonomy_choices,
        default=ns.autonomy or "balanced",
    )

    auto_upgrade_choices = [
        Choice("auto", "Auto-upgrade in background (Recommended)", hint="check every 24h on SessionStart and update automatically", badge="default", badge_tone="accent"),
        Choice("notify", "Notify only", hint="check every 24h and show an update notice without modifying plugins"),
        Choice("off", "Off (manual only)", hint="only upgrade when you run `qstack upgrade`"),
        Choice("keep", "Keep current auto-upgrade setting", hint="leave existing file unchanged"),
    ]
    auto_upgrade_mode = ui.select_one(
        "Auto-upgrade policy",
        auto_upgrade_choices,
        default=ns.auto_upgrade or "auto",
    )

    need_personal_write = reviewers_mode != "keep" or autonomy_preset != "keep" or auto_upgrade_mode != "keep"
    scope = ns.scope or "user"
    if need_personal_write and repo_path and not ns.scope:
        scope = ui.select_one(
            "Where should personal preferences be saved?",
            [
                Choice("user", f"Global ({env['personal']['userPath'] or '~/.claude/qstack.json'})", hint="applies across all your repos", badge="all repos", badge_tone="accent"),
                Choice("project", f"This repo ({LOCAL_FILE})", hint="gitignored · shared across worktrees of this repo"),
            ],
            default="user",
        )

    # Step 4: Project Repository Onboarding
    init_repo = False
    init_smart = True
    force_init = bool(ns.force_init)
    run_doctor = False
    has_team = bool(repo_path and os.path.isfile(os.path.join(repo_path, TEAM_FILE)))
    if repo_path:
        ui.step_header(4, "Project Repository Setup", f"Target checkout: {repo_path}")
        if has_team:
            init_choice = ui.select_one(
                "Existing .claude/qstack.json detected — keep or overwrite?",
                [
                    Choice("keep", "Keep existing .claude/qstack.json (Recommended)", badge="safe", badge_tone="ok"),
                    Choice("smart", "Overwrite with smart auto-detected config", badge="overwrite", badge_tone="warn"),
                    Choice("blank", "Overwrite with minimal starter template", badge="overwrite", badge_tone="warn"),
                ],
                default="smart" if ns.force_init else "keep",
            )
            init_repo = init_choice in ("smart", "blank")
            init_smart = init_choice == "smart"
            force_init = init_repo
        else:
            init_choice = ui.select_one(
                "Initialize .claude/qstack.json for this repository?",
                [
                    Choice("smart", "Yes — auto-detect repo slug, branch & existing docs", badge="recommended", badge_tone="accent"),
                    Choice("blank", "Yes — write minimal starter template"),
                    Choice("skip", "Skip for now (run `qstack init` later)"),
                ],
                default="smart" if (ns.do_init is not False) else "skip",
            )
            init_repo = init_choice in ("smart", "blank")
            init_smart = init_choice == "smart"

        if has_team or init_repo:
            run_doctor = ui.confirm(
                "Run `qstack doctor` health check after install?",
                default=(ns.run_doctor is not False),
                subtitle="Verifies paths, regexes, CLIs, and cross-vendor reviewer readiness.",
                yes_label="Yes, run doctor",
                no_label="Skip doctor",
            )
    else:
        ui.step_header(4, "Project Repository Setup", "Outside a git repository — skipping repo-local steps.")
        ui.step_done("Repository onboarding", "Skipped (run `qstack init` inside any project checkout later)")

    # Step 5: Plan Preview & Confirm
    plan = {
        "runtimes": runtimes,
        "installShim": install_shim,
        "binDir": env["shim"]["binDir"],
        "repoPath": repo_path,
        "includeDashboard": include_dashboard,
        "scope": scope,
        "reviewersMode": reviewers_mode,
        "reviewersPriority": reviewers_priority,
        "autonomyPreset": autonomy_preset,
        "autoUpgrade": auto_upgrade_mode,
        "initRepo": init_repo,
        "initSmart": init_smart,
        "forceInit": force_init,
        "runDoctor": run_doctor,
    }
    ui.step_header(5, "Launch Plan Review", "Verify every change before execution.")
    _render_plan_card(ui, plan, env, dry_run=bool(ns.dry_run))

    ok = ui.confirm(
        "Proceed with installation?" if not ns.dry_run else "Run dry-run preview?",
        default=True,
        yes_label="Launch install" if not ns.dry_run else "Run dry-run",
        no_label="Cancel",
    )
    if not ok:
        raise TuiCancelled()
    return plan


def _render_plan_card(ui: TUI, plan: dict, env: dict, dry_run: bool = False):
    t = ui.theme
    rows = []
    rts = ", ".join(plan["runtimes"]) if plan["runtimes"] else "(none)"
    rows.append(("Runtimes", t.cyan(rts, bold=True) if plan["runtimes"] else t.slate("(none)")))
    rows.append(("CLI Shim", plan["binDir"] + "/qstack" if plan["installShim"] else t.slate("skipped")))
    rows.append(("Dashboard", t.green("include qstack-dashboard@qstack") if plan["includeDashboard"] else t.slate("omitted")))

    pref_bits = []
    if plan["reviewersMode"] == "auto":
        prio_str = " > ".join(plan["reviewersPriority"] or DEFAULT_PRIORITY)
        pref_bits.append(f"reviewers=auto ({prio_str})")
    elif plan["reviewersMode"] == "off":
        pref_bits.append("reviewers=off")
    if plan["autonomyPreset"] != "keep":
        pref_bits.append(f"autonomy={plan['autonomyPreset']}")
    if plan.get("autoUpgrade", "keep") != "keep":
        pref_bits.append(f"autoUpgrade={plan['autoUpgrade']}")
    if pref_bits:
        dest = (
            os.path.join(plan["repoPath"], LOCAL_FILE)
            if (plan["scope"] == "project" and plan["repoPath"])
            else (env["personal"]["userPath"] or "~/.claude/qstack.json")
        )
        rows.append(("Preferences", f"{', '.join(pref_bits)} -> {dest}"))
    else:
        rows.append(("Preferences", t.slate("keep existing")))

    if plan["repoPath"]:
        repo_actions = []
        if plan["initRepo"]:
            repo_actions.append("overwrite .claude/qstack.json" if plan.get("forceInit") else "init .claude/qstack.json")
        if "antigravity" in plan["runtimes"]:
            repo_actions.append("sync .agents/skills + hooks")
        if plan["runDoctor"]:
            repo_actions.append("run doctor")
        rows.append(("Repository", ", ".join(repo_actions) if repo_actions else t.slate("no repo writes")))

    title = "Launch Plan [DRY-RUN]" if dry_run else "Launch Plan"
    ui.note_card(title, rows, tone="warn" if dry_run else "accent")


def _run_plugin_cmd(cmd: list[str], fallback_cmd: list[str] | None = None, dry_run: bool = False) -> tuple[str, str]:
    if dry_run:
        return "dry-run", " ".join(cmd)
    proc = run_cmd(cmd)
    out = (proc.stdout or proc.stderr or "").strip()
    if proc.returncode == 0:
        return "ok", out.splitlines()[-1] if out else "done"
    if fallback_cmd and any(tok in out.lower() for tok in ("already", "exists", "duplicate")):
        fb = run_cmd(fallback_cmd)
        fb_out = (fb.stdout or fb.stderr or "").strip()
        if fb.returncode == 0:
            return "ok", (fb_out.splitlines()[-1] if fb_out else "updated existing marketplace")
        return "failed", fb_out or f"exit {fb.returncode}"
    return "failed", out or f"exit {proc.returncode}"


def _execute_plan(cfg: Config, plan: dict, env: dict, ui: TUI | None, dry_run: bool = False) -> tuple[list[dict], dict | None, bool]:
    steps: list[dict] = []
    doctor_summary = None
    all_ok = True

    actions: list[tuple[str, str, callable]] = []

    def add_action(step_id: str, label: str, fn):
        actions.append((step_id, label, fn))

    # 1. Claude Code plugin install
    if "claude" in plan["runtimes"]:
        if env["runtimes"]["claude"]["available"]:
            add_action(
                "claude-marketplace",
                "Register qstack marketplace in Claude Code",
                lambda: _run_plugin_cmd(
                    ["claude", "plugin", "marketplace", "add", QSTACK_REPO_SLUG],
                    fallback_cmd=["claude", "plugin", "marketplace", "update", "qstack"],
                    dry_run=dry_run,
                ),
            )
            add_action(
                "claude-plugin",
                "Install qstack@qstack for Claude Code",
                lambda: _run_plugin_cmd(["claude", "plugin", "install", "qstack@qstack"], dry_run=dry_run),
            )
            if plan["includeDashboard"]:
                add_action(
                    "claude-dashboard-plugin",
                    "Install qstack-dashboard@qstack for Claude Code",
                    lambda: _run_plugin_cmd(["claude", "plugin", "install", "qstack-dashboard@qstack"], dry_run=dry_run),
                )
        else:
            add_action("claude", "Claude Code plugin", lambda: ("skipped", "claude CLI not on PATH"))

    # 2. Codex plugin install + hooks
    codex_handles_shim = False
    if "codex" in plan["runtimes"]:
        if env["runtimes"]["codex"]["available"]:
            add_action(
                "codex-marketplace",
                "Register qstack marketplace in Codex",
                lambda: _run_plugin_cmd(
                    ["codex", "plugin", "marketplace", "add", QSTACK_REPO_SLUG, "--ref", "main"],
                    fallback_cmd=["codex", "plugin", "marketplace", "upgrade", "qstack"],
                    dry_run=dry_run,
                ),
            )
            add_action(
                "codex-plugin",
                "Install qstack@qstack for Codex",
                lambda: _run_plugin_cmd(["codex", "plugin", "add", "qstack@qstack"], dry_run=dry_run),
            )
            if plan["includeDashboard"]:
                add_action(
                    "codex-dashboard-plugin",
                    "Install qstack-dashboard@qstack for Codex",
                    lambda: _run_plugin_cmd(["codex", "plugin", "add", "qstack-dashboard@qstack"], dry_run=dry_run),
                )

        if env["runtimes"]["codex"]["available"] or env["runtimes"]["codex"]["hooksConfigured"]:
            codex_handles_shim = plan["installShim"]

            def _do_setup_codex():
                cli = _discover_newest_cli()
                args = ["--bin-dir", plan["binDir"]]
                if not plan["installShim"]:
                    args.append("--no-shim")
                if dry_run:
                    args.append("--dry-run")
                if os.path.realpath(cli) == os.path.realpath(os.path.join(PLUGIN_ROOT, "bin", "qstack")):
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                        rc = cmd_setup_codex(cfg, args)
                    out = buf.getvalue().strip()
                else:
                    proc = run_cmd([sys.executable, "-I", cli, "setup-codex", *args])
                    rc = proc.returncode
                    out = (proc.stdout or proc.stderr or "").strip()
                if rc != 0:
                    return "failed", out or f"exit {rc}"
                if dry_run:
                    return "dry-run", f"wire ~/.codex/hooks.json ({plan['binDir']}/qstack)"
                return "ok", f"wired {env['runtimes']['codex']['hooksFile']}"

            add_action("setup-codex", "Wire Codex SessionStart hook & shim", _do_setup_codex)
        else:
            add_action("codex", "Codex plugin & hooks", lambda: ("skipped", "codex CLI not on PATH"))

    # 3. Standalone PATH shim (if not already installed by setup-codex)
    if plan["installShim"] and not codex_handles_shim:
        def _do_shim():
            shim_path, action, _ = ensure_qstack_shim(plan["binDir"], dry_run=dry_run)
            if dry_run:
                return "dry-run", f"{action} {shim_path}"
            return "ok", f"{action} {shim_path}"

        add_action("shim", f"Install self-healing shim ({plan['binDir']}/qstack)", _do_shim)

    # 4. Antigravity repo sync
    if "antigravity" in plan["runtimes"]:
        repo_path = plan["repoPath"]
        if repo_path and os.path.isdir(repo_path):
            def _do_sync_agy():
                cli = _discover_newest_cli()
                args = ["--repo", repo_path, "--bin-dir", plan["binDir"]]
                if not plan["installShim"]:
                    args.append("--no-shim")
                if plan["includeDashboard"]:
                    args.append("--with-dashboard")
                else:
                    args.append("--without-dashboard")
                if dry_run:
                    args.append("--dry-run")
                if os.path.realpath(cli) == os.path.realpath(os.path.join(PLUGIN_ROOT, "bin", "qstack")):
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                        rc = cmd_sync_antigravity(cfg, args)
                    out = buf.getvalue().strip()
                else:
                    proc = run_cmd([sys.executable, "-I", cli, "sync-antigravity", *args])
                    rc = proc.returncode
                    out = (proc.stdout or proc.stderr or "").strip()
                if rc != 0:
                    return "failed", out or f"exit {rc}"
                summary_line = next((ln.strip() for ln in out.splitlines() if "Wrappers:" in ln), "synced .agents/")
                summary_line = " ".join(summary_line.replace("[dry-run]", "").replace("Wrappers:", "").split())
                return ("dry-run" if dry_run else "ok"), summary_line or "synced .agents/"

            add_action("sync-antigravity", "Sync Antigravity skills & hooks", _do_sync_agy)
        else:
            add_action("sync-antigravity", "Sync Antigravity skills & hooks", lambda: ("skipped", "no target repository"))

    # 5. Personal preferences
    personal_updates = {}
    if plan["reviewersMode"] == "auto":
        personal_updates["reviewers"] = {
            "enabled": True,
            "default": ["auto"],
            "priority": list(plan["reviewersPriority"] or DEFAULT_PRIORITY),
        }
    elif plan["reviewersMode"] == "off":
        personal_updates["reviewers"] = {"enabled": False}

    if plan["autonomyPreset"] in AUTONOMY_PRESETS:
        personal_updates["autonomy"] = copy.deepcopy(AUTONOMY_PRESETS[plan["autonomyPreset"]]["values"])
    if plan.get("autoUpgrade") in ("auto", "notify", "off"):
        personal_updates.setdefault("autonomy", {})["autoUpgrade"] = plan["autoUpgrade"]

    if personal_updates:
        if plan["scope"] == "project" and plan["repoPath"]:
            target_pref = os.environ.get("QSTACK_LOCAL_FILE") or os.path.join(plan["repoPath"], LOCAL_FILE)
        else:
            target_pref = env["personal"]["userPath"] or os.path.expanduser(os.path.join("~", ".claude", "qstack.json"))

        def _do_personal():
            if dry_run:
                keys = ", ".join(sorted(personal_updates))
                return "dry-run", f"update {keys} in {target_pref}"
            try:
                _write_personal_sections(target_pref, personal_updates)
            except RuntimeError as err:
                return "failed", str(err)
            return "ok", f"saved {', '.join(sorted(personal_updates))} -> {target_pref}"

        add_action("personal-config", "Save personal preferences", _do_personal)

    # 6. Project repo init
    if plan["initRepo"] and plan["repoPath"]:
        team_file = os.path.join(plan["repoPath"], TEAM_FILE)

        def _do_init_repo():
            exists = os.path.exists(team_file)
            if exists and not plan.get("forceInit"):
                return "skipped", f"{team_file} already exists (preserved)"
            repo_cfg = Config(cwd=plan["repoPath"])
            profile = detect_repo_profile(plan["repoPath"]) if plan.get("initSmart") else None
            starter = _build_team_starter(repo_cfg, repo_profile=profile, smart=bool(plan.get("initSmart")))
            verb = "overwrite" if exists else "write"
            done_verb = "overwrote" if exists else "created"
            if dry_run:
                return "dry-run", f"{verb} {team_file}"
            write_atomic(team_file, json.dumps(starter, indent=2, ensure_ascii=False) + "\n")
            return "ok", f"{done_verb} {team_file}"

        add_action("init-repo", "Initialize repository .claude/qstack.json", _do_init_repo)

    # 7. Doctor health check
    if plan["runDoctor"] and plan["repoPath"]:
        def _do_doctor():
            nonlocal doctor_summary
            if dry_run:
                return "dry-run", "would run `qstack doctor`"
            repo_cfg = Config(cwd=plan["repoPath"])
            buf = io.StringIO()
            err_buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err_buf):
                rc = cmd_doctor(repo_cfg, [])
            out_lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
            ok_n = sum(1 for ln in out_lines if ln.startswith("OK "))
            warn_n = sum(1 for ln in out_lines if ln.startswith("WARN "))
            fail_n = sum(1 for ln in out_lines if ln.startswith("FAIL "))
            doctor_summary = {
                "exitCode": rc,
                "ok": ok_n,
                "warn": warn_n,
                "fail": fail_n,
                "lines": out_lines,
            }
            detail = f"{ok_n} ok · {warn_n} warn · {fail_n} fail"
            if rc != 0:
                return "warn", detail
            return "ok", detail

        add_action("doctor", "Run `qstack doctor` health check", _do_doctor)

    total = len(actions)
    if ui is not None:
        ui.println(f"{ui.theme.cyan('◆', bold=True)}  {ui.theme.bold('Installing qstack')}  {ui.progress_bar(0, total)}")
        ui.rail_line()

    for idx, (step_id, label, fn) in enumerate(actions, 1):
        spinner = ui.spinner(label) if ui is not None else None
        status, detail = fn()
        if spinner is not None:
            spinner.finish(status, detail=detail)
        steps.append({"step": step_id, "label": label, "status": status, "detail": detail})
        if status == "failed":
            all_ok = False

    if ui is not None:
        ui.rail_line()
        ui.rail_line(f"Progress  {ui.progress_bar(total, total)}")
        ui.rail_line()

    return steps, doctor_summary, all_ok


def _render_final_launchpad(ui: TUI, plan: dict, env: dict, steps: list[dict], doctor_summary: dict | None, all_ok: bool, dry_run: bool):
    t = ui.theme
    counts = {
        "ok": sum(1 for s in steps if s["status"] == "ok"),
        "dry": sum(1 for s in steps if s["status"] == "dry-run"),
        "skip": sum(1 for s in steps if s["status"] == "skipped"),
        "warn": sum(1 for s in steps if s["status"] == "warn"),
        "fail": sum(1 for s in steps if s["status"] == "failed"),
    }

    rows: list[tuple[str, str]] = []
    if dry_run:
        rows.append(("Mode", t.amber("DRY-RUN (no files or plugins were modified)", bold=True)))
        rows.append(("Planned", f"{counts['dry']} step(s) previewed · {counts['skip']} skipped"))
    else:
        status_pill = (
            t.pill("READY TO SHIP", tone="ok")
            if (all_ok and counts["warn"] == 0)
            else (t.pill("INSTALLED WITH WARNINGS", tone="warn") if all_ok else t.pill("PARTIAL INSTALL", tone="err"))
        )
        rows.append(("Status", f"{status_pill}  {t.green(str(counts['ok']) + ' ok')} · {t.slate(str(counts['skip']) + ' skipped')} · {t.amber(str(counts['warn']) + ' warn')} · {t.coral(str(counts['fail']) + ' fail')}"))

    if plan["installShim"] and not _dir_on_path(plan["binDir"]):
        rows.append(("PATH Tip", t.amber(f'export PATH="{plan["binDir"]}:$PATH"')))

    if doctor_summary and doctor_summary["fail"] > 0:
        first_fail = next((ln for ln in doctor_summary["lines"] if ln.startswith("FAIL ")), "")
        rows.append(("Doctor", t.amber(f"{doctor_summary['fail']} fail — {first_fail}")))

    next_cmds = [
        ("qstack doctor", "verify repo config & CLI health"),
        ("qstack reviewers setup", "fine-tune cross-vendor peer review"),
        ("qstack task list", "inspect your open issues by board status"),
    ]
    if plan["includeDashboard"]:
        next_cmds.append(("qstack dashboard", "open local project progress dashboard"))
    if not plan["repoPath"]:
        next_cmds.insert(0, ("qstack init", "run inside a project git checkout"))

    ui.note_card("Installation Summary", rows, tone="ok" if (all_ok and not dry_run) else ("warn" if dry_run or all_ok else "err"))
    ui.note_card(
        "Launchpad · Next Commands",
        [(cmd, t.slate(desc)) for cmd, desc in next_cmds],
        tone="dim",
    )

    if dry_run:
        ui.outro("Dry-run complete — re-run without --dry-run to apply.", tone="warn")
    elif all_ok:
        ui.outro("qstack is ready. Go ship something clean.", tone="ok")
    else:
        ui.outro("Installation finished with errors — check failed steps above.", tone="err")


def cmd_install(cfg: Config, args: list[str]) -> int:
    """Interactive TUI and deterministic CLI installer for qstack."""
    parser = argparse.ArgumentParser(prog="qstack install", allow_abbrev=False)
    parser.add_argument("--repo", default=None, help="target project repository for Antigravity sync / init / doctor")
    parser.add_argument("--bin-dir", default=os.path.join("~", ".local", "bin"), help="directory for the qstack PATH shim")
    parser.add_argument("--runtimes", action="append", default=None, help="comma-separated runtimes: claude,codex,antigravity,all,none")
    parser.add_argument("--skip-claude", action="store_true", help="skip Claude Code plugin install")
    parser.add_argument("--skip-codex", action="store_true", help="skip Codex plugin install & setup-codex")
    parser.add_argument("--skip-antigravity", action="store_true", help="skip Antigravity sync")
    parser.add_argument("--with-dashboard", action="store_true", help="include optional qstack-dashboard companion plugin")
    parser.add_argument("--without-dashboard", action="store_true", help="exclude optional qstack-dashboard companion plugin")
    parser.add_argument("--autonomy", choices=("safe", "balanced", "autonomous", "keep"), default=None, help="personal autonomy preset")
    parser.add_argument("--auto-upgrade", choices=("auto", "notify", "off", "keep"), default=None, help="personal auto-upgrade policy (auto, notify, off, keep)")
    parser.add_argument("--reviewers", choices=("auto", "off", "keep"), default=None, help="personal peer-reviewer mode (off sets reviewers.enabled = false)")
    parser.add_argument("--scope", choices=("user", "project"), default=None, help="personal config write target")
    parser.add_argument("--init", dest="do_init", action="store_true", default=None, help="initialize .claude/qstack.json if missing")
    parser.add_argument("--force-init", dest="force_init", action="store_true", help="allow overwriting an existing .claude/qstack.json when --init is set")
    parser.add_argument("--no-init", dest="do_init", action="store_false", help="skip initializing .claude/qstack.json")
    parser.add_argument("--doctor", dest="run_doctor", action="store_true", default=None, help="run qstack doctor after install")
    parser.add_argument("--no-doctor", dest="run_doctor", action="store_false", help="skip running qstack doctor")
    parser.add_argument("--no-shim", action="store_true", help="do not create/update ~/.local/bin/qstack shim")
    parser.add_argument("--yes", "-y", action="store_true", help="accept detected defaults without interactive prompts")
    parser.add_argument("--dry-run", action="store_true", help="preview all actions without modifying plugins or files")
    parser.add_argument("--json", dest="as_json", action="store_true", help="emit machine-readable JSON output")
    parser.add_argument("--no-color", action="store_true", help="disable ANSI colors")
    parser.add_argument("--interactive", action="store_true", help="force interactive wizard prompts")
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if ns.with_dashboard and ns.without_dashboard:
        print("qstack: pass either --with-dashboard or --without-dashboard, not both", file=sys.stderr)
        return 2

    if ns.repo:
        repo_abs = os.path.abspath(os.path.expanduser(ns.repo))
        if not os.path.isdir(repo_abs):
            print(f"qstack: --repo {ns.repo!r} is not an existing directory", file=sys.stderr)
            return 2

    env = probe_environment(cfg, repo_dir=ns.repo, bin_dir=ns.bin_dir)

    want_interactive = (
        not ns.as_json
        and not ns.yes
        and (ns.interactive or (sys.stdin.isatty() and sys.stdout.isatty()))
    )

    ui = None
    if not ns.as_json:
        ui = TUI(
            force_color=False if ns.no_color else None,
            force_plain=bool(ns.no_color),
            total_steps=5 if want_interactive else 0,
        )
        ui.hero(
            env["version"],
            "ISSUE -> MERGED PR · ZERO-DEP HARNESS",
            mode_badge="DRY-RUN" if ns.dry_run else None,
        )
        ui.intro("QSTACK INSTALLER", tag=f"python {env['python']}")
        _render_radar_card(ui, env)

    try:
        if want_interactive:
            assert ui is not None
            plan = _collect_interactive_plan(ui, ns, env)
        else:
            plan = _default_plan_from_flags(ns, env)
            if ui is not None:
                _render_plan_card(ui, plan, env, dry_run=bool(ns.dry_run))
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2
    except (TuiCancelled, KeyboardInterrupt, EOFError):
        if ui is not None:
            ui.outro("Installation cancelled — no changes were made.", tone="warn")
        else:
            print("Aborted.", file=sys.stderr)
        return 1

    steps, doctor_summary, all_ok = _execute_plan(cfg, plan, env, ui, dry_run=bool(ns.dry_run))

    path_hint = (
        f'export PATH="{plan["binDir"]}:$PATH"'
        if (plan["installShim"] and not _dir_on_path(plan["binDir"]))
        else None
    )

    if ns.as_json:
        payload = {
            "version": env["version"],
            "dryRun": bool(ns.dry_run),
            "detected": {
                "tools": env["tools"],
                "runtimes": env["runtimes"],
                "dashboard": env["dashboard"],
                "shim": env["shim"],
                "repo": {
                    "path": env["repo"]["path"],
                    "slug": env["repo"]["slug"],
                    "defaultBranch": env["repo"]["defaultBranch"],
                    "hasTeamConfig": env["repo"]["hasTeamConfig"],
                },
            },
            "plan": plan,
            "steps": steps,
            "doctor": doctor_summary,
            "pathHint": path_hint,
            "ok": all_ok,
        }
        json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
        print()
        return 0 if all_ok else 1

    assert ui is not None
    _render_final_launchpad(ui, plan, env, steps, doctor_summary, all_ok, dry_run=bool(ns.dry_run))
    return 0 if all_ok else 1
