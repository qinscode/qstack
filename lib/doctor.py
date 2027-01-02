"""Configuration and environment health checks (`qstack doctor`)."""

import argparse
import datetime
import os
import re
import sys

from lib.adapters import (
    QSTACK_VERSION_RE,
    get_plugin_version,
    is_qstack_antigravity_wrapper,
    render_wrapper_for_repo,
    same_wrapper,
)
from lib.upstream import AUTO_UPGRADE_MODES, read_upgrade_state
from lib.board import sprint_name
from lib.common import PLUGIN_ROOT, TEAM_FILE, on_path, run_cmd
from lib.dashboard_proxy import is_dashboard_installed, resolve_dashboard_root
from lib.evidence import KIND_RE
from lib.reviewers import (
    HOST_RUNTIMES,
    REVIEWER_BACKENDS,
    normalize_runtime,
    parse_candidate_specs,
    parse_reviewer_spec,
    probe_reviewer,
    resolve_reviewers_detailed,
)
from lib.worktree import is_desktop_worktree, parse_worktree_list_porcelain


def cmd_doctor(cfg, args):
    parser = argparse.ArgumentParser(prog="qstack doctor", allow_abbrev=False)
    parser.add_argument("--probe", action="store_true", help="live-probe enabled default reviewers")
    parser.add_argument("--probe-timeout", type=int, default=60, help="per-backend probe timeout seconds (default: 60)")
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    if ns.probe_timeout < 5:
        print("qstack: --probe-timeout must be at least 5 seconds", file=sys.stderr)
        return 2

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
    for key in ("targeted", "gates", "never"):
        entries = data["tests"][key]
        if not isinstance(entries, list):
            add("FAIL", f"tests.{key} = {entries!r}: must be a list")
            continue
        # A gate needs `paths` or the deliberate lack of it, so only the object form says what it means.
        text_ok = key != "gates"
        for idx, entry in enumerate(entries):
            command = entry.get("command") if isinstance(entry, dict) else entry if text_ok else None
            if not (isinstance(command, str) and command.strip()):
                wanted = "a command string or an object with a `command`" if text_ok else "an object with a `command`"
                add("FAIL", f"tests.{key}[{idx}] = {entry!r}: must be {wanted}")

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
    rev_enabled = rev_cfg.get("enabled", True)
    rev_enabled_ok = isinstance(rev_enabled, bool)
    if not rev_enabled_ok:
        add("FAIL", f"reviewers.enabled = {rev_enabled!r}: must be a boolean")
    prio_val = rev_cfg.get("priority")
    prio_ok = True
    if prio_val is not None:
        try:
            parse_candidate_specs(prio_val, "reviewers.priority")
        except ValueError as err:
            add("FAIL", f"reviewers.priority: {err}")
            prio_ok = False
    by_rt_val = rev_cfg.get("priorityByRuntime")
    by_rt_ok = True
    if by_rt_val is not None:
        if not isinstance(by_rt_val, dict):
            add("FAIL", f"reviewers.priorityByRuntime = {by_rt_val!r}: must be an object")
            by_rt_ok = False
        else:
            for rt_key, rt_specs in by_rt_val.items():
                try:
                    canon_rt = normalize_runtime(rt_key)
                except ValueError as err:
                    add("FAIL", f"reviewers.priorityByRuntime: {err}")
                    by_rt_ok = False
                    continue
                if canon_rt is None or rt_key not in HOST_RUNTIMES:
                    add("FAIL", f"reviewers.priorityByRuntime: unsupported runtime key '{rt_key}'")
                    by_rt_ok = False
                    continue
                if rt_specs is not None:
                    try:
                        parse_candidate_specs(rt_specs, f"reviewers.priorityByRuntime.{canon_rt}")
                    except ValueError as err:
                        add("FAIL", f"reviewers.priorityByRuntime.{canon_rt}: {err}")
                        by_rt_ok = False

    default_specs = rev_cfg.get("default")
    is_auto = (
        isinstance(default_specs, list)
        and len(default_specs) == 1
        and isinstance(default_specs[0], str)
        and default_specs[0].strip().lower() == "auto"
    )
    if not isinstance(default_specs, list):
        add("FAIL", f"reviewers.default = {default_specs!r}: must be a list of reviewer specs")
    elif not rev_enabled_ok:
        pass
    elif rev_enabled is False:
        if default_specs and not is_auto:
            for raw in default_specs:
                try:
                    parse_reviewer_spec(raw)
                except ValueError as err:
                    add("FAIL", f"reviewers.default: {err}")
        add("OK", "reviewers.enabled is false: external peer review disabled")
    elif not default_specs:
        add("OK", "reviewers.default is empty: external peer review disabled")
    elif is_auto:
        printed_backends = []
        if prio_ok and by_rt_ok:
            resolved_auto, auto_errors, auto_meta = resolve_reviewers_detailed(cfg)
            for err in auto_errors:
                add("WARN", err)
            for r in resolved_auto:
                backend = r["backend"]
                printed_backends.append(backend)
                add("OK", f"reviewer '{backend}' ({r['cli']} CLI) found")
                if ns.probe:
                    probe = probe_reviewer(r, timeout_seconds=ns.probe_timeout)
                    if probe["ok"]:
                        add("OK", f"reviewer '{backend}' live probe OK ({probe['latencyMs']}ms)")
                    else:
                        add("FAIL", f"reviewer '{backend}' live probe failed: {probe['error']}")
            ready_count = sum(
                1
                for name, meta in REVIEWER_BACKENDS.items()
                if (rev_cfg.get(name) or {}).get("enabled", True) and on_path(meta["cli"])
            )
            if ready_count < 2:
                add(
                    "WARN",
                    f"only {ready_count} reviewer CLI enabled/installed; install a second reviewer CLI "
                    "or run 'qstack reviewers setup' for cross-vendor review",
                )
            if not getattr(cfg, "personal_reviewers_configured", False):
                add(
                    "OK",
                    "reviewers: auto cross-vendor mode (customize priority/availability with 'qstack reviewers setup')",
                )
        for backend, meta in REVIEWER_BACKENDS.items():
            if backend in printed_backends:
                continue
            bcfg = rev_cfg.get(backend) or {}
            if bcfg.get("enabled", True) and on_path(meta["cli"]):
                add("OK", f"optional reviewer '{backend}' ({meta['cli']} CLI) found")
    else:
        default_backends = []
        default_entries = {}
        for raw in default_specs:
            try:
                backend, model_override = parse_reviewer_spec(raw)
                if backend not in default_backends:
                    default_backends.append(backend)
                    bcfg = rev_cfg.get(backend) or {}
                    default_entries[backend] = {
                        "backend": backend,
                        "model": model_override if model_override is not None else bcfg.get("model"),
                    }
            except ValueError as err:
                add("FAIL", f"reviewers.default: {err}")
        for backend in default_backends:
            meta = REVIEWER_BACKENDS[backend]
            bcfg = rev_cfg.get(backend) or {}
            if not bcfg.get("enabled", True):
                add("WARN", f"reviewer '{backend}' is in reviewers.default but reviewers.{backend}.enabled is false")
            elif on_path(meta["cli"]):
                add("OK", f"reviewer '{backend}' ({meta['cli']} CLI) found")
                if ns.probe:
                    probe = probe_reviewer(default_entries[backend], timeout_seconds=ns.probe_timeout)
                    if probe["ok"]:
                        add("OK", f"reviewer '{backend}' live probe OK ({probe['latencyMs']}ms)")
                    else:
                        add("FAIL", f"reviewer '{backend}' live probe failed: {probe['error']}")
            else:
                add("WARN", f"reviewer '{backend}' ({meta['cli']} CLI) not on PATH: peer-review-* skills will fail until installed or removed from reviewers.default")
        if default_backends and prio_ok and by_rt_ok:
            try:
                _, _, static_meta = resolve_reviewers_detailed(cfg)
                for warn in static_meta["warnings"]:
                    add("WARN", warn)
            except ValueError:
                pass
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
    online_checks = data["merge"].get("onlineChecks")
    if not isinstance(online_checks, bool):
        add("FAIL", f"merge.onlineChecks = {online_checks!r}: must be a boolean (read as on)")
    elif not online_checks and data["merge"].get("anchorCheck"):
        add("FAIL", "merge.onlineChecks is false but merge.anchorCheck is set: merge-watch still waits for that check")
    elif not online_checks:
        add("OK", "merge.onlineChecks = false: a merge needs `qstack verify --kind test` on the head commit")
    req_evidence = data["merge"].get("requireEvidence")
    if req_evidence is not None:
        if not isinstance(req_evidence, list) or any(
            not isinstance(k, str) or not KIND_RE.fullmatch(k.strip()) for k in req_evidence
        ):
            add("FAIL", f"merge.requireEvidence = {req_evidence!r}: must be a list of evidence kind strings (e.g. review, test)")
        elif req_evidence:
            add("OK", f"merge.requireEvidence = {', '.join(req_evidence)}")
    req_verified = data["merge"].get("requireVerifiedKinds")
    if req_verified is not None:
        if not isinstance(req_verified, list) or any(
            not isinstance(k, str) or not KIND_RE.fullmatch(k.strip()) for k in req_verified
        ):
            add("FAIL", f"merge.requireVerifiedKinds = {req_verified!r}: must be a list of evidence kind strings (e.g. test, build)")
        elif req_verified:
            add("OK", f"merge.requireVerifiedKinds = {', '.join(req_verified)}")
    verify_cmds = data["merge"].get("verifyCommands")
    if verify_cmds is not None:
        if not isinstance(verify_cmds, dict):
            add("FAIL", f"merge.verifyCommands = {verify_cmds!r}: must be an object mapping evidence kinds to lists of regex strings")
        else:
            vc_bad = False
            for kind_key, pats in verify_cmds.items():
                if not isinstance(kind_key, str) or not KIND_RE.fullmatch(kind_key.strip()):
                    add("FAIL", f"merge.verifyCommands: invalid evidence kind key {kind_key!r}")
                    vc_bad = True
                    continue
                if not isinstance(pats, list) or any(not isinstance(p, str) or not p.strip() for p in pats):
                    add("FAIL", f"merge.verifyCommands.{kind_key}: must be a list of non-empty regex strings")
                    vc_bad = True
                    continue
                for pat in pats:
                    try:
                        re.compile(pat)
                    except re.error as err:
                        add("FAIL", f"merge.verifyCommands.{kind_key}: '{pat}' is not a valid regular expression ({err})")
                        vc_bad = True
            if verify_cmds and not vc_bad:
                add("OK", f"merge.verifyCommands configured for: {', '.join(sorted(verify_cmds))}")
    carry_review = data["merge"].get("carryReviewOnPatchId", True)
    if not isinstance(carry_review, bool):
        add("FAIL", f"merge.carryReviewOnPatchId = {carry_review!r}: must be a boolean")
    cleanup_wt = data["autonomy"].get("cleanupWorktreeOnMerge")
    if cleanup_wt is not None and not isinstance(cleanup_wt, bool):
        add("FAIL", f"autonomy.cleanupWorktreeOnMerge = {cleanup_wt!r}: must be a boolean")
    merge_watch = data["autonomy"].get("mergeWatch")
    if not isinstance(merge_watch, bool):
        add("FAIL", f"autonomy.mergeWatch = {merge_watch!r}: must be a boolean (read as off)")
    for path, switches in cfg.contradicted_merge_switches:
        add("WARN", f"{path}: {' and '.join(switches)} = true has no effect while the same file sets mergeWatch to false; "
                    "set mergeWatch to true to let the agent merge, or remove the others")
    unattended_merge = data["autonomy"].get("unattendedMerge")
    if unattended_merge is not None and not isinstance(unattended_merge, bool):
        add("FAIL", f"autonomy.unattendedMerge = {unattended_merge!r}: must be a boolean")
    elif unattended_merge and not data["autonomy"].get("mergeOnGreen"):
        add("WARN", "autonomy.unattendedMerge is true while autonomy.mergeOnGreen is false: unattended runs will still stop at merge-ready")
    valid_pm_modes = ("advisory", "assisted", "supervised", "autonomous")
    pm_mode_val = data["autonomy"].get("pmMode")
    if pm_mode_val is not None and (not isinstance(pm_mode_val, str) or pm_mode_val.strip().lower() not in valid_pm_modes):
        add("FAIL", f"autonomy.pmMode = {pm_mode_val!r}: must be one of {', '.join(valid_pm_modes)}")
    auto_up_val = data["autonomy"].get("autoUpgrade")
    if auto_up_val is not None and (not isinstance(auto_up_val, str) or auto_up_val.strip().lower() not in AUTO_UPGRADE_MODES):
        add("FAIL", f"autonomy.autoUpgrade = {auto_up_val!r}: must be one of {', '.join(AUTO_UPGRADE_MODES)}")
    auto_up_hours = data["autonomy"].get("autoUpgradeIntervalHours")
    if auto_up_hours is not None and (isinstance(auto_up_hours, bool) or not isinstance(auto_up_hours, int) or auto_up_hours < 1):
        add("FAIL", f"autonomy.autoUpgradeIntervalHours = {auto_up_hours!r}: must be an integer >= 1")
    up_state = read_upgrade_state()
    if up_state.get("lastOutcome") == "failed" and up_state.get("lastError"):
        add(
            "WARN",
            f"last auto-upgrade failed ({up_state['lastError']}); "
            "run `qstack upgrade --status` or `qstack upgrade`",
        )
    detail_log = (data.get("pace") or {}).get("detailLog")
    if detail_log is not None and not isinstance(detail_log, bool):
        add("FAIL", f"pace.detailLog = {detail_log!r}: must be a boolean")
    ap_cfg = (data.get("pace") or {}).get("autopilot")
    if isinstance(ap_cfg, dict):
        for key, minimum in (("maxIterations", 1), ("maxStagnant", 1), ("budgetMinutes", 5), ("heartbeatMinutes", 1)):
            val = ap_cfg.get(key)
            if isinstance(val, bool) or not isinstance(val, int) or val < minimum:
                add("FAIL", f"pace.autopilot.{key} = {val!r}: must be an integer >= {minimum}")
        audit_flag = ap_cfg.get("crossModelTrailAudit")
        if not isinstance(audit_flag, bool):
            add("FAIL", f"pace.autopilot.crossModelTrailAudit = {audit_flag!r}: must be a boolean")
    elif ap_cfg is not None:
        add("FAIL", f"pace.autopilot = {ap_cfg!r}: must be an object")

    dash_cfg = data.get("dashboard")
    if getattr(cfg, "has_dashboard_config", False) or is_dashboard_installed(allow_dev_checkout=False):
        if isinstance(dash_cfg, dict):
            if not isinstance(dash_cfg.get("enabled", True), bool):
                add("FAIL", f"dashboard.enabled = {dash_cfg.get('enabled')!r}: must be a boolean")
            port_val = dash_cfg.get("defaultPort", 4173)
            if isinstance(port_val, bool) or not isinstance(port_val, int) or not (port_val == 0 or 1024 <= port_val <= 65535):
                add("FAIL", f"dashboard.defaultPort = {port_val!r}: must be 0 or an integer between 1024 and 65535")
            for key in ("statsDays", "issueLimit", "closedIssueLimit", "staleInProgressDays"):
                val = dash_cfg.get(key)
                if isinstance(val, bool) or not isinstance(val, int) or val < 1:
                    add("FAIL", f"dashboard.{key} = {val!r}: must be an integer >= 1")
            allow_writes = dash_cfg.get("allowGitHubWrites", False)
            if not isinstance(allow_writes, bool):
                add("FAIL", f"dashboard.allowGitHubWrites = {allow_writes!r}: must be a boolean")
            proj_fields = dash_cfg.get("projectFields")
            if proj_fields is not None:
                if not isinstance(proj_fields, dict) or any(
                    v is not None and (not isinstance(v, str) or not v.strip())
                    for v in proj_fields.values()
                ):
                    add("FAIL", f"dashboard.projectFields = {proj_fields!r}: must be an object mapping field roles to non-empty strings or null")
            out_path = dash_cfg.get("outputPath")
            if out_path is not None:
                if not isinstance(out_path, str) or not out_path.strip():
                    add("FAIL", f"dashboard.outputPath = {out_path!r}: must be a non-empty relative path or null")
                else:
                    norm_out = os.path.normpath(out_path.strip())
                    if os.path.isabs(out_path.strip()) or norm_out == ".." or norm_out.startswith(".." + os.sep):
                        add("FAIL", f"dashboard.outputPath = {out_path!r}: must stay inside the repository")
                    else:
                        add("OK", f"dashboard.outputPath = {out_path.strip()}")
            check_path("dashboard.roadmapFile", dash_cfg.get("roadmapFile"), want_dir=False)
            sections = dash_cfg.get("sections")
            valid_sections = {"overview", "timeline", "board", "specs", "workspace", "metrics"}
            if not isinstance(sections, list) or not sections or any(s not in valid_sections for s in sections):
                add("FAIL", f"dashboard.sections = {sections!r}: must be a non-empty subset of {sorted(valid_sections)}")
        elif dash_cfg is not None:
            add("FAIL", f"dashboard = {dash_cfg!r}: must be an object")

    pm_cfg = data.get("pm")
    valid_pm_approval = {
        "hold_paths",
        "high_risk_paths",
        "dependency_cycle",
        "triage_conflict",
        "ready_for_human",
        "missing_spec",
        "wayfinder",
        "priority_tie",
        "truncated_graph",
        "verify_required_drift",
    }
    if isinstance(pm_cfg, dict):
        for key in ("staleInProgressDays", "staleBacklogDays", "maxConcurrentTasks", "maxTasksPerRun", "budgetMinutes", "claimTtlMinutes"):
            val = pm_cfg.get(key)
            if isinstance(val, bool) or not isinstance(val, int) or val < 1:
                add("FAIL", f"pm.{key} = {val!r}: must be an integer >= 1")
        max_mode = pm_cfg.get("maxMode", "assisted")
        if not isinstance(max_mode, str) or max_mode.strip().lower() not in valid_pm_modes:
            add("FAIL", f"pm.maxMode = {max_mode!r}: must be one of {', '.join(valid_pm_modes)}")
        for bkey in ("autoReconcile", "p0PreemptsConvergence"):
            bval = pm_cfg.get(bkey, False)
            if not isinstance(bval, bool):
                add("FAIL", f"pm.{bkey} = {bval!r}: must be a boolean")
        req_app = pm_cfg.get("requireApprovalFor")
        if req_app is not None:
            if not isinstance(req_app, list) or any(not isinstance(x, str) or x not in valid_pm_approval for x in req_app):
                add("FAIL", f"pm.requireApprovalFor = {req_app!r}: must be a subset of {sorted(valid_pm_approval)}")
        check_path("pm.roadmapFile", pm_cfg.get("roadmapFile"), want_dir=False)
    elif pm_cfg is not None:
        add("FAIL", f"pm = {pm_cfg!r}: must be an object")

    if cfg.main_checkout:
        wt_out = run_cmd(["git", "worktree", "list", "--porcelain", "-z"], cwd=cfg.main_checkout)
        if wt_out.returncode == 0:
            real_main = os.path.realpath(cfg.main_checkout)
            non_main = [w for w in parse_worktree_list_porcelain(wt_out.stdout) if os.path.realpath(w["path"]) != real_main]
            if non_main:
                desktop_n = sum(1 for w in non_main if is_desktop_worktree(cfg.main_checkout, w["path"]))
                other_n = len(non_main) - desktop_n
                hint = "; run `qstack worktree sweep` to inspect removable ones" if other_n else ""
                add("OK", f"worktrees: {other_n} qstack/manual, {desktop_n} Desktop App{hint}")

    agents_skills_dir = os.path.join(cfg.checkout or "", ".agents", "skills") if cfg.checkout else None
    if agents_skills_dir and os.path.isdir(agents_skills_dir):
        core_ver = get_plugin_version(PLUGIN_ROOT)
        dash_root, _ = resolve_dashboard_root(allow_dev_checkout=True)
        dash_ver = get_plugin_version(dash_root) if dash_root else core_ver
        stale_wrappers = []
        for sname in sorted(os.listdir(agents_skills_dir)):
            wfile = os.path.join(agents_skills_dir, sname, "SKILL.md")
            if not os.path.isfile(wfile):
                continue
            try:
                with open(wfile, encoding="utf-8", errors="replace") as fh:
                    wtext = fh.read()
            except OSError:
                continue
            if not is_qstack_antigravity_wrapper(wtext):
                continue
            root, expected_ver = (dash_root, dash_ver) if sname == "dashboard" else (PLUGIN_ROOT, core_ver)
            src = os.path.join(root, "skills", sname, "SKILL.md") if root else ""
            if os.path.isfile(src) and same_wrapper(wtext, render_wrapper_for_repo(sname, src, root)):
                continue
            vm = QSTACK_VERSION_RE.search(wtext)
            actual_ver = vm.group(1) if vm else "unversioned"
            stale_wrappers.append(f"{sname} ({actual_ver} != {expected_ver})" if actual_ver != expected_ver
                                  else f"{sname} (text differs)")
        if stale_wrappers:
            preview = ", ".join(stale_wrappers[:5]) + ("..." if len(stale_wrappers) > 5 else "")
            add(
                "WARN",
                f".agents/skills/ has {len(stale_wrappers)} stale qstack wrapper(s): {preview}; "
                "run `qstack sync-antigravity` to refresh",
            )

    for level, text in results:
        print(f"{level:5} {text}")
    return 1 if any(level == "FAIL" for level, _ in results) else 0
