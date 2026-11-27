"""Layered configuration loader and basic config/init/worker-rules commands."""

import copy
import json
import os
import sys

from lib.common import (
    LOCAL_FILE,
    META_KEYS,
    PERSONAL_SECTIONS,
    PLUGIN_ROOT,
    TEAM_FILE,
    USER_FILE,
    deep_merge,
    git,
    read_json,
    run_cmd,
    slug_from_remote,
)


class Config:
    def __init__(self, cwd=None):
        self.cwd = cwd or os.getcwd()
        self.warnings = []
        self.sources = []
        self.personal_reviewers_configured = False
        self.checkout = git("rev-parse", "--show-toplevel", cwd=self.cwd)
        common = git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=self.cwd)
        self.common_dir = common
        self.main_checkout = os.path.dirname(common) if common and os.path.basename(common) == ".git" else self.checkout
        # QSTACK_TEAM_FILE / QSTACK_USER_FILE / QSTACK_LOCAL_FILE: override config paths
        # (QSTACK_USER_FILE="" disables reading ~/.claude/qstack.json).
        self.team_path = os.environ.get("QSTACK_TEAM_FILE") or (os.path.join(self.checkout, TEAM_FILE) if self.checkout else None)
        # A project that keeps its configuration untracked has it only in the main checkout:
        # a worktree without the file reads the main checkout's.
        if (self.team_path and not os.path.isfile(self.team_path) and self.main_checkout
                and self.main_checkout != self.checkout and os.path.isfile(os.path.join(self.main_checkout, TEAM_FILE))):
            self.team_path = os.path.join(self.main_checkout, TEAM_FILE)
        if "QSTACK_USER_FILE" in os.environ:
            user_env = os.environ["QSTACK_USER_FILE"].strip()
            self.user_path = os.path.expanduser(user_env) if user_env else None
        else:
            self.user_path = os.path.expanduser(USER_FILE)
        self.local_path = os.environ.get("QSTACK_LOCAL_FILE") or (os.path.join(self.main_checkout, LOCAL_FILE) if self.main_checkout else None)
        self.defaults = read_json(os.path.join(PLUGIN_ROOT, "defaults.json"))
        self.data = self._load()

    def _layer(self, path, kind):
        if not path or not os.path.isfile(path):
            self.sources.append((kind, path, "absent"))
            return {}
        try:
            data = read_json(path)
        except (OSError, ValueError) as err:
            self.sources.append((kind, path, f"unreadable: {err}"))
            self.warnings.append(f"{path}: not valid JSON ({err}); ignored")
            return {}
        if not isinstance(data, dict):
            self.warnings.append(f"{path}: top level must be an object; ignored")
            return {}
        self.sources.append((kind, path, "read"))
        return {k: v for k, v in data.items() if k not in META_KEYS}

    def _load(self):
        data = copy.deepcopy(self.defaults)
        self.sources.append(("defaults", os.path.join(PLUGIN_ROOT, "defaults.json"), "read"))
        team = self._layer(self.team_path, "team")
        self.has_team = bool(team) or bool(self.team_path and os.path.isfile(self.team_path))
        self.has_dashboard_config = "dashboard" in team
        self._warn_unknown(team, self.team_path)
        data = deep_merge(data, team)
        for kind, path in (("personal (all projects)", self.user_path), ("personal (this project)", self.local_path)):
            layer = self._layer(path, kind)
            if "reviewers" in layer:
                self.personal_reviewers_configured = True
            for key in list(layer):
                if key not in PERSONAL_SECTIONS:
                    self.warnings.append(
                        f"{path}: '{key}' is a team section and is ignored here; "
                        f"a personal file may set only {', '.join(PERSONAL_SECTIONS)}"
                    )
                    del layer[key]
            self._warn_unknown(layer, path)
            data = deep_merge(data, layer)
        # Team caps on personal autonomy.
        if data["merge"].get("agentMerge") == "never":
            if data["autonomy"].get("mergeOnGreen"):
                data["autonomy"]["mergeOnGreen"] = False
                self.warnings.append("merge.agentMerge is 'never' for this project: autonomy.mergeOnGreen forced to false")
            if data["autonomy"].get("unattendedMerge"):
                data["autonomy"]["unattendedMerge"] = False
                self.warnings.append("merge.agentMerge is 'never' for this project: autonomy.unattendedMerge forced to false")
        # Facts read from git when the team file does not state them.
        repo = data["repo"]
        if not repo.get("slug"):
            repo["slug"] = slug_from_remote(git("remote", "get-url", "origin", cwd=self.cwd))
        if not repo.get("defaultBranch"):
            head = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD", cwd=self.cwd)
            repo["defaultBranch"] = head.split("/", 1)[1] if head and "/" in head else "main"
        repo["checkout"] = self.checkout
        repo["mainCheckout"] = self.main_checkout
        data["pluginRoot"] = PLUGIN_ROOT
        return data

    def _warn_unknown(self, layer, path, known=None, prefix=""):
        known = self.defaults if known is None else known
        for key, value in layer.items():
            if key not in known:
                self.warnings.append(f"{path}: unknown key '{prefix}{key}' (a typo? see {PLUGIN_ROOT}/README.md)")
            elif isinstance(value, dict) and isinstance(known[key], dict) and known[key]:
                self._warn_unknown(value, path, known[key], f"{prefix}{key}.")

    def get(self, dotted):
        node = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                raise KeyError(dotted)
            node = node[part]
        return node

    def emit_warnings(self):
        for line in self.warnings:
            print(f"qstack: warning: {line}", file=sys.stderr)


def _read_trusted_layer_from_main(main_dir):
    path = os.path.join(main_dir, TEAM_FILE)
    if not os.path.isfile(path):
        return {}
    try:
        raw = read_json(path)
    except (OSError, ValueError) as err:
        raise RuntimeError(f"trusted team config {path} is invalid ({err})")
    if not isinstance(raw, dict):
        raise RuntimeError(f"trusted team config {path} must be a JSON object")
    return {k: v for k, v in raw.items() if k not in META_KEYS}


def load_trusted_team_config(cfg, fetch=False):
    """Load merged defaults + trusted team policy, ignoring worktree edits and QSTACK_TEAM_FILE.

    Prefers `<origin>/<defaultBranch>:.claude/qstack.json`. Only when that ref does not exist
    or does not track `.claude/qstack.json` (solo untracked setup) does it fall back to
    `<mainCheckout>/.claude/qstack.json`. Invalid JSON in the trusted config fails closed.
    """
    main_dir = cfg.main_checkout or cfg.checkout
    data = copy.deepcopy(cfg.defaults)
    source = "defaults"
    if not main_dir:
        return data, source

    head = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD", cwd=main_dir)
    if head and "/" in head:
        default_branch = head.split("/", 1)[1]
    else:
        main_layer = _read_trusted_layer_from_main(main_dir)
        default_branch = ((main_layer.get("repo") or {}).get("defaultBranch")) or "main"

    remote_ref = f"refs/remotes/origin/{default_branch}"
    has_remote_ref = run_cmd(["git", "rev-parse", "--verify", f"{remote_ref}^{{commit}}"], cwd=main_dir).returncode == 0
    if has_remote_ref and fetch and os.environ.get("QSTACK_NO_FETCH") != "1":
        fetched = run_cmd(["git", "fetch", "origin", default_branch, "--quiet"], cwd=main_dir)
        if fetched.returncode != 0:
            err = (fetched.stderr or fetched.stdout or f"exit {fetched.returncode}").strip()
            print(f"qstack: warning: git fetch origin {default_branch} failed ({err}); using cached {remote_ref}", file=sys.stderr)

    team_layer = {}
    if has_remote_ref and run_cmd(["git", "cat-file", "-e", f"{remote_ref}:{TEAM_FILE}"], cwd=main_dir).returncode == 0:
        shown = run_cmd(["git", "show", f"{remote_ref}:{TEAM_FILE}"], cwd=main_dir)
        if shown.returncode != 0:
            err = (shown.stderr or shown.stdout or f"exit {shown.returncode}").strip()
            raise RuntimeError(f"could not read trusted team config from {remote_ref}:{TEAM_FILE}: {err}")
        try:
            raw = json.loads(shown.stdout)
        except ValueError as err:
            raise RuntimeError(f"trusted team config {remote_ref}:{TEAM_FILE} is not valid JSON ({err})")
        if not isinstance(raw, dict):
            raise RuntimeError(f"trusted team config {remote_ref}:{TEAM_FILE} must be a JSON object")
        team_layer = {k: v for k, v in raw.items() if k not in META_KEYS}
        source = f"origin/{default_branch}"
    else:
        team_layer = _read_trusted_layer_from_main(main_dir)
        source = "main"

    data = deep_merge(data, team_layer)
    repo = data["repo"]
    if not repo.get("slug"):
        repo["slug"] = slug_from_remote(git("remote", "get-url", "origin", cwd=main_dir))
    if not repo.get("defaultBranch"):
        repo["defaultBranch"] = default_branch
    repo["checkout"] = cfg.checkout
    repo["mainCheckout"] = cfg.main_checkout
    data["pluginRoot"] = PLUGIN_ROOT
    return data, source


def cmd_config(cfg, _args):
    cfg.emit_warnings()
    json.dump(cfg.data, sys.stdout, indent=2, ensure_ascii=False)
    print()
    return 0


def cmd_get(cfg, args):
    lines = "--lines" in args
    args = [a for a in args if a != "--lines"]
    if len(args) != 1:
        print("usage: qstack get [--lines] <dotted.key>", file=sys.stderr)
        return 2
    try:
        value = cfg.get(args[0])
    except KeyError:
        print(f"qstack: unknown key '{args[0]}'", file=sys.stderr)
        return 1
    if value is None:
        return 1
    if lines and isinstance(value, list):
        for item in value:
            print(item if isinstance(item, str) else json.dumps(item, ensure_ascii=False))
        return 0
    print(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
    return 0


def cmd_sources(cfg, _args):
    for kind, path, state in cfg.sources:
        print(f"{state:8} {kind:24} {path}")
    cfg.emit_warnings()
    return 0


def cmd_init(cfg, _args):
    if not cfg.checkout:
        print("qstack: not inside a git checkout", file=sys.stderr)
        return 1
    if os.path.exists(cfg.team_path):
        print(f"qstack: {cfg.team_path} already exists; not overwritten", file=sys.stderr)
        return 1
    skip_init = set(PERSONAL_SECTIONS) | {"version", "dashboard"}
    starter = {"version": 1}
    starter.update({k: copy.deepcopy(v) for k, v in cfg.defaults.items() if k not in skip_init})
    os.makedirs(os.path.dirname(cfg.team_path), exist_ok=True)
    with open(cfg.team_path, "w", encoding="utf-8") as fh:
        json.dump(starter, fh, indent=2)
        fh.write("\n")
    print(
        f"wrote {cfg.team_path}\n"
        "Fill in the null values this project has, delete the sections it does not use, then run `qstack doctor`.\n"
        "Run `qstack reviewers setup` to configure peer-review model priority and enabled CLIs."
    )
    return 0


def render_tests(data):
    tests = data["tests"]
    lines = []
    if tests["targeted"]:
        lines.append("- Run only the tests this change touches; CI runs the rest:")
        for entry in tests["targeted"]:
            where = f" (run from `{entry['cwd']}/`)" if entry.get("cwd") else ""
            note = f" {entry['note']}" if entry.get("note") else ""
            lines.append(f"  - {entry.get('name', entry.get('paths', 'tests'))}: `{entry['command']}`{where}.{note}")
    else:
        lines.append("- Run only the tests this change touches, with the project's own test command for one file or class; CI runs the rest.")
    for entry in tests["never"]:
        reason = f" ({entry['why']})" if isinstance(entry, dict) and entry.get("why") else ""
        command = entry["command"] if isinstance(entry, dict) else entry
        lines.append(f"- Never run `{command}`{reason}.")
    for entry in tests["wholeProjectWhen"]:
        lines.append(f"- The one case that needs more than the touched tests: {entry} Run it once, and only when your brief names you as the one who runs it.")
    return "\n".join(lines)


def cmd_worker_rules(cfg, args):
    if not cfg.common_dir:
        print("qstack: not inside a git checkout", file=sys.stderr)
        return 1
    with open(os.path.join(PLUGIN_ROOT, "rules", "worker.md"), encoding="utf-8") as fh:
        text = fh.read()
    out_dir = os.path.join(cfg.common_dir, "qstack")
    out_path = os.path.join(out_dir, "worker-rules.md")
    shared = "\n".join(f"- {rule}" for rule in cfg.data["shared"]["rules"]) or "- (this project lists no shared-resource rules)"
    text = (text.replace("{{SELF_PATH}}", out_path)
            .replace("{{REPO}}", cfg.data["repo"]["slug"] or "this project")
            .replace("{{MAIN_CHECKOUT}}", cfg.main_checkout or "")
            .replace("{{TESTS}}", render_tests(cfg.data))
            .replace("{{SHARED_RULES}}", shared))
    if "--print" in args:
        sys.stdout.write(text)
        return 0
    os.makedirs(out_dir, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(out_path)
    return 0
