"""Configuration and environment health checks (`qstack doctor`)."""

import datetime
import os
import re

from lib.board import sprint_name
from lib.common import PLUGIN_ROOT, TEAM_FILE, on_path
from lib.reviewers import REVIEWER_BACKENDS, parse_reviewer_spec


def cmd_doctor(cfg, _args):
    results = []

    def add(level, text):
        results.append((level, text))

    if not cfg.checkout:
        add("FAIL", "not inside a git checkout")
    elif not cfg.has_team:
        add("FAIL", f"no {TEAM_FILE} in {cfg.checkout}: run `qstack init` and fill it in")
    else:
        add("OK", f"team configuration: {cfg.team_path}")
    for line in cfg.warnings:
        add("WARN", line)
    data = cfg.data
    add("OK" if data["repo"]["slug"] else "FAIL", f"repo.slug = {data['repo']['slug']} (default branch {data['repo']['defaultBranch']})")

    def check_path(key, value, want_dir=None):
        if value is None:
            return
        full = os.path.join(cfg.checkout or "", value)
        if not os.path.exists(full):
            add("FAIL", f"{key} = {value}: no such path in this checkout")
        elif want_dir is True and not os.path.isdir(full):
            add("FAIL", f"{key} = {value}: expected a directory")
        else:
            add("OK", f"{key} = {value}")

    for key, value in data["docs"].items():
        check_path(f"docs.{key}", value, want_dir=True if key.endswith("Dir") else None)
    large = data["spec"]["large"]
    for key in ("requirementDir", "requirementContract", "requirementTemplate", "designDir", "designContract"):
        check_path(f"spec.large.{key}", large.get(key), want_dir=True if key.endswith("Dir") else None)
    check_path("worktree.localFilesScript", data["worktree"].get("localFilesScript"))
    if data["merge"]["method"] not in ("merge", "squash", "rebase"):
        add("FAIL", f"merge.method = {data['merge']['method']}: must be merge, squash or rebase")
    sprint = data["board"].get("sprint")
    if sprint:
        try:
            add("OK", f"board.sprint: today is in '{sprint_name(sprint, datetime.date.today())}'")
        except (KeyError, ValueError, IndexError) as err:
            add("FAIL", f"board.sprint: cannot compute a sprint name ({err!r})")
    unset = [k for k, v in data["docs"].items() if v is None]
    if unset:
        add("WARN", "unset docs keys (the skills skip what they describe): " + ", ".join(unset))
    if not data["tests"]["targeted"]:
        add("WARN", "tests.targeted is empty: workers get no targeted test command")

    def find_skill(name):
        if ":" in name:
            plugin, skill = name.split(":", 1)
            path = os.path.join(PLUGIN_ROOT, "skills", skill, "SKILL.md")
            return path if plugin == "qstack" and os.path.isfile(path) else None
        places = [os.path.join(cfg.checkout or "", ".claude", "skills", name, "SKILL.md"),
                  os.path.expanduser(os.path.join("~", ".claude", "skills", name, "SKILL.md")),
                  os.path.join(cfg.checkout or "", ".claude", "commands", name + ".md"),
                  os.path.expanduser(os.path.join("~", ".claude", "commands", name + ".md"))]
        return next((p for p in places if os.path.isfile(p)), None)

    for key in ("task", "ship"):
        name = data[key].get("skill")
        if name:
            found = find_skill(name)
            note = "" if found is None or found.startswith((PLUGIN_ROOT, cfg.checkout or "\0")) else " (personal: teammates do not have it)"
            add("OK" if found and not note else "WARN", f"{key}.skill = {name}: {found or 'not found in this plugin, the project or ~/.claude'}{note}")
    if data["board"]["enabled"] and not on_path("gh"):
        add("WARN", "board.enabled is true but gh is not on PATH")

    add("OK" if on_path("gh") else "WARN", "gh CLI " + ("found" if on_path("gh") else "not on PATH: issue, PR and hold-check steps will fail"))
    rev_cfg = data["reviewers"]
    default_specs = rev_cfg.get("default")
    default_backends = []
    if not isinstance(default_specs, list):
        add("FAIL", f"reviewers.default = {default_specs!r}: must be a list of reviewer specs")
    else:
        for raw in default_specs:
            try:
                backend, _model = parse_reviewer_spec(raw)
                if backend not in default_backends:
                    default_backends.append(backend)
            except ValueError as err:
                add("FAIL", f"reviewers.default: {err}")
        if not default_specs:
            add("OK", "reviewers.default is empty: external peer review disabled")
        for backend in default_backends:
            meta = REVIEWER_BACKENDS[backend]
            bcfg = rev_cfg.get(backend) or {}
            if not bcfg.get("enabled", True):
                add("WARN", f"reviewer '{backend}' is in reviewers.default but reviewers.{backend}.enabled is false")
            elif on_path(meta["cli"]):
                add("OK", f"reviewer '{backend}' ({meta['cli']} CLI) found")
            else:
                add("WARN", f"reviewer '{backend}' ({meta['cli']} CLI) not on PATH: peer-review-* skills will fail until installed or removed from reviewers.default")
        for backend, meta in REVIEWER_BACKENDS.items():
            if backend in default_backends:
                continue
            bcfg = rev_cfg.get(backend) or {}
            if bcfg.get("enabled", True) and on_path(meta["cli"]):
                add("OK", f"optional reviewer '{backend}' ({meta['cli']} CLI) found")
    for pattern in data["merge"]["holdPaths"]:
        try:
            re.compile(pattern)
        except re.error as err:
            add("FAIL", f"merge.holdPaths: '{pattern}' is not a valid regular expression ({err})")
    high_risk_patterns = data["merge"].get("highRiskPaths") or []
    for pattern in high_risk_patterns:
        try:
            re.compile(pattern)
        except re.error as err:
            add("FAIL", f"merge.highRiskPaths: '{pattern}' is not a valid regular expression ({err})")
    if high_risk_patterns and not data["merge"].get("selfApproval"):
        add("WARN", "merge.highRiskPaths is set but merge.selfApproval is null: high-risk PRs will always hold")

    for level, text in results:
        print(f"{level:5} {text}")
    return 1 if any(level == "FAIL" for level, _ in results) else 0
