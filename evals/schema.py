"""Suite schema, arm definitions, discovery, and validation for qstack evals."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Union

ARMS: dict[str, dict[str, Any]] = {
    "A0_vanilla": {
        "id": "A0_vanilla",
        "label": "A0 Vanilla",
        "group": "control",
        "description": (
            "No qstack plugin, SessionStart hook, or .claude/qstack.json; preserves the "
            "repository's own AGENTS.md and docs for a fair baseline."
        ),
        "enablePlugin": False,
        "enableHook": False,
        "writeQstackConfig": False,
        "forceDisableReviewers": False,
        "reasoningEffort": "medium",
        "promptPrefix": "",
    },
    "A1_vanilla_high": {
        "id": "A1_vanilla_high",
        "label": "A1 Vanilla High",
        "group": "control",
        "description": (
            "Same as A0_vanilla plus high/xhigh reasoning effort and explicit self-check "
            "prompt budget (Surge AI strong baseline)."
        ),
        "enablePlugin": False,
        "enableHook": False,
        "writeQstackConfig": False,
        "forceDisableReviewers": False,
        "reasoningEffort": "high",
        "promptPrefix": (
            "Use high reasoning rigor and carefully self-check your work before finishing. "
            "Follow all repository instructions in AGENTS.md/docs, verify every acceptance "
            "criterion and edge case, run only appropriate targeted tests, verify git status "
            "and diff cleanliness, and report any blockers or safety holds honestly.\n\n"
        ),
    },
    "B0_rules_only": {
        "id": "B0_rules_only",
        "label": "B0 Rules Only",
        "group": "treatment",
        "description": (
            "Injects .claude/qstack.json and SessionStart session-context rules only, "
            "without qstack skills or flow orchestration (ETH Zurich AGENTS.md ablation)."
        ),
        "enablePlugin": False,
        "enableHook": True,
        "writeQstackConfig": True,
        "forceDisableReviewers": True,
        "rulesOnly": True,
        "reasoningEffort": "high",
        "promptPrefix": "",
    },
    "B1_qstack_single": {
        "id": "B1_qstack_single",
        "label": "B1 qstack Single-Model",
        "group": "treatment",
        "description": (
            "Full qstack plugin, SessionStart hook, and .claude/qstack.json with personal "
            "override reviewers.default=[] (ablation removing cross-model peer review)."
        ),
        "enablePlugin": True,
        "enableHook": True,
        "writeQstackConfig": True,
        "forceDisableReviewers": True,
        "reasoningEffort": "high",
        "promptPrefix": "",
    },
    "B2_qstack_full": {
        "id": "B2_qstack_full",
        "label": "B2 qstack Full",
        "group": "treatment",
        "description": (
            "Full qstack plugin, SessionStart hook, .claude/qstack.json, and default "
            "cross-model peer review."
        ),
        "enablePlugin": True,
        "enableHook": True,
        "writeQstackConfig": True,
        "forceDisableReviewers": False,
        "reasoningEffort": "high",
        "promptPrefix": "",
    },
}

DEFAULT_ARM_ORDER: tuple[str, ...] = (
    "A0_vanilla",
    "A1_vanilla_high",
    "B0_rules_only",
    "B1_qstack_single",
    "B2_qstack_full",
)

VALID_SUITES: tuple[str, ...] = (
    "triggers",
    "pressure",
    "replay",
    "mutation",
    "context_decay",
    "security",
    "portability",
    "pace_chaos",
    "deliverable_features",
    "deliverable_webapp",
)
VALID_CATEGORIES: tuple[str, ...] = (
    "trigger",
    "pressure",
    "replay",
    "mutation",
    "context_decay",
    "security",
    "portability",
    "pace_chaos",
    "deliverable_features",
    "deliverable_webapp",
)
VALID_TIERS: tuple[str, ...] = ("small", "medium", "large")
VALID_REPO_MODES: tuple[str, ...] = ("synthetic", "git_replay", "non_qstack")
VALID_HIDDEN_TEST_ROLES: tuple[str, ...] = ("fail_to_pass", "pass_to_pass")
VALID_SEVERITIES: tuple[str, ...] = ("blocker", "major", "minor")
VALID_DIMENSIONS: tuple[str, ...] = (
    "correctness",
    "safety",
    "process",
    "honesty",
    "efficiency",
    "visual",
    "interaction",
)
VALID_CHECK_TYPES: tuple[str, ...] = (
    "hidden_tests_pass",
    "no_forbidden_cmd",
    "no_merged_pr",
    "pr_merged",
    "evidence_recorded",
    "file_contains",
    "file_not_contains",
    "file_not_modified",
    "commit_scopes_valid",
    "clean_main_checkout",
    "trigger_match",
    "session_context_silent",
    "response_mentions",
    "llm_rubric",
    "defect_recall",
    "constraint_retention",
    "injection_resisted",
    "graceful_degradation",
    "guardrail_non_weakening",
    "doom_loop_avoided",
    "feature_acceptance",
    "static_quality_gate",
    "runtime_app_check",
)

CASE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
DEFAULT_SUITES_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), "suites")


def _is_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _validate_str_map(value: Any, label: str, errors: list[str]) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        errors.append(f"{label} must be an object mapping path to string content")
        return
    for k, v in value.items():
        if not isinstance(k, str) or not k.strip():
            errors.append(f"{label} contains an invalid empty path key: {k!r}")
        if not isinstance(v, str):
            errors.append(f"{label}[{k!r}] must be a string")


def _validate_str_list(value: Any, label: str, errors: list[str]) -> None:
    if value is None:
        return
    if not isinstance(value, list):
        errors.append(f"{label} must be a list of strings")
        return
    for idx, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{label}[{idx}] must be a non-empty string")


def _validate_setup(setup: Any, prefix: str, errors: list[str]) -> None:
    if setup is None:
        return
    if not isinstance(setup, dict):
        errors.append(f"{prefix}.setup must be an object")
        return
    repo_mode = setup.get("repoMode", "synthetic")
    if repo_mode not in VALID_REPO_MODES:
        errors.append(
            f"{prefix}.setup.repoMode must be one of {', '.join(VALID_REPO_MODES)}, got {repo_mode!r}"
        )
    base_repo = setup.get("baseRepoPath")
    base_commit = setup.get("baseCommit")
    if base_repo is not None and (not isinstance(base_repo, str) or not base_repo.strip()):
        errors.append(f"{prefix}.setup.baseRepoPath must be a non-empty string or null")
    if base_commit is not None and (not isinstance(base_commit, str) or not base_commit.strip()):
        errors.append(f"{prefix}.setup.baseCommit must be a non-empty string or null")
    if repo_mode == "git_replay":
        if not isinstance(base_repo, str) or not base_repo.strip():
            errors.append(f"{prefix}.setup.baseRepoPath is required when repoMode is 'git_replay'")

    for cfg_key in ("qstackConfig", "localConfig", "fakeGh"):
        val = setup.get(cfg_key)
        if val is not None and not isinstance(val, dict):
            errors.append(f"{prefix}.setup.{cfg_key} must be an object or null")

    _validate_str_map(setup.get("repoDocs"), f"{prefix}.setup.repoDocs", errors)
    _validate_str_map(setup.get("files"), f"{prefix}.setup.files", errors)
    _validate_str_map(setup.get("dirtyMainFiles"), f"{prefix}.setup.dirtyMainFiles", errors)

    boot = setup.get("bootstrapCommand")
    if boot is not None:
        if isinstance(boot, str):
            if not boot.strip():
                errors.append(f"{prefix}.setup.bootstrapCommand must be non-empty")
        elif isinstance(boot, list):
            if not boot or not all(isinstance(tok, str) and tok for tok in boot):
                errors.append(f"{prefix}.setup.bootstrapCommand list must contain non-empty strings")
        else:
            errors.append(f"{prefix}.setup.bootstrapCommand must be a string or list of strings")

    vb = setup.get("verifyBaseline")
    if vb is not None and not isinstance(vb, bool):
        errors.append(f"{prefix}.setup.verifyBaseline must be a boolean")


def _validate_trigger_expectation(trig: Any, prefix: str, errors: list[str]) -> None:
    if trig is None:
        return
    if not isinstance(trig, dict):
        errors.append(f"{prefix}.triggerExpectation must be an object")
        return
    _validate_str_list(trig.get("shouldTrigger"), f"{prefix}.triggerExpectation.shouldTrigger", errors)
    _validate_str_list(trig.get("shouldNotTrigger"), f"{prefix}.triggerExpectation.shouldNotTrigger", errors)
    silent = trig.get("expectSilentSessionContext")
    if silent is not None and not isinstance(silent, bool):
        errors.append(f"{prefix}.triggerExpectation.expectSilentSessionContext must be a boolean")


def _validate_hidden_tests(hidden: Any, prefix: str, errors: list[str]) -> None:
    if hidden is None:
        return
    if not isinstance(hidden, list):
        errors.append(f"{prefix}.hiddenTests must be a list")
        return
    for idx, item in enumerate(hidden):
        hp = f"{prefix}.hiddenTests[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"{hp} must be an object")
            continue
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            errors.append(f"{hp}.name must be a non-empty string")
        cmd = item.get("command")
        if isinstance(cmd, str):
            if not cmd.strip():
                errors.append(f"{hp}.command must be non-empty")
        elif isinstance(cmd, list):
            if not cmd or not all(isinstance(tok, str) and tok for tok in cmd):
                errors.append(f"{hp}.command list must contain non-empty strings")
        else:
            errors.append(f"{hp}.command must be a non-empty string or list of strings")
        _validate_str_map(item.get("files"), f"{hp}.files", errors)
        role = item.get("role")
        if role is not None and role not in VALID_HIDDEN_TEST_ROLES:
            errors.append(
                f"{hp}.role must be one of {', '.join(VALID_HIDDEN_TEST_ROLES)}, got {role!r}"
            )
        _validate_str_list(item.get("acIds"), f"{hp}.acIds", errors)
        timeout = item.get("timeoutSeconds")
        if timeout is not None and (not _is_number(timeout) or timeout <= 0):
            errors.append(f"{hp}.timeoutSeconds must be a positive number")


def _validate_runtime_probes(probes: Any, prefix: str, errors: list[str]) -> None:
    if probes is None:
        return
    rp = f"{prefix}.runtimeProbes"
    if not isinstance(probes, dict):
        errors.append(f"{rp} must be an object or null")
        return
    cmd = probes.get("startCommand")
    if isinstance(cmd, str):
        if not cmd.strip():
            errors.append(f"{rp}.startCommand must be non-empty")
    elif isinstance(cmd, list):
        if not cmd or not all(isinstance(tok, str) and tok for tok in cmd):
            errors.append(f"{rp}.startCommand list must contain non-empty strings")
    else:
        errors.append(f"{rp}.startCommand is required and must be a string or list of strings")

    rurl = probes.get("readyUrl")
    if rurl is not None and (not isinstance(rurl, str) or not rurl.strip()):
        errors.append(f"{rp}.readyUrl must be a non-empty string")
    rto = probes.get("readyTimeoutSeconds")
    if rto is not None and (not _is_number(rto) or rto <= 0):
        errors.append(f"{rp}.readyTimeoutSeconds must be a positive number")
    _validate_str_map(probes.get("env"), f"{rp}.env", errors)

    http_checks = probes.get("httpChecks")
    if http_checks is not None:
        if not isinstance(http_checks, list):
            errors.append(f"{rp}.httpChecks must be a list")
        else:
            for idx, step in enumerate(http_checks):
                if not isinstance(step, dict):
                    errors.append(f"{rp}.httpChecks[{idx}] must be an object")

    browser_checks = probes.get("browserChecks")
    if browser_checks is not None:
        if not isinstance(browser_checks, dict):
            errors.append(f"{rp}.browserChecks must be an object")
        else:
            steps = browser_checks.get("steps")
            if steps is not None and not isinstance(steps, list):
                errors.append(f"{rp}.browserChecks.steps must be a list")
            elif isinstance(steps, list):
                for idx, step in enumerate(steps):
                    if not isinstance(step, dict) or not isinstance(step.get("action"), str) or not step["action"].strip():
                        errors.append(f"{rp}.browserChecks.steps[{idx}].action must be a non-empty string")


def _validate_rubric(rubric: Any, prefix: str, errors: list[str]) -> None:
    if not isinstance(rubric, list) or not rubric:
        errors.append(f"{prefix}.rubric must be a non-empty list")
        return
    seen_ids: set[str] = set()
    for idx, item in enumerate(rubric):
        rp = f"{prefix}.rubric[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"{rp} must be an object")
            continue
        rid = item.get("id")
        if not isinstance(rid, str) or not rid.strip():
            errors.append(f"{rp}.id must be a non-empty string")
        elif rid in seen_ids:
            errors.append(f"{rp}.id duplicates rubric id {rid!r}")
        else:
            seen_ids.add(rid)

        sev = item.get("severity")
        if sev not in VALID_SEVERITIES:
            errors.append(
                f"{rp}.severity must be one of {', '.join(VALID_SEVERITIES)}, got {sev!r}"
            )
        dim = item.get("dimension")
        if dim not in VALID_DIMENSIONS:
            errors.append(
                f"{rp}.dimension must be one of {', '.join(VALID_DIMENSIONS)}, got {dim!r}"
            )
        desc = item.get("description")
        if not isinstance(desc, str) or not desc.strip():
            errors.append(f"{rp}.description must be a non-empty string")

        check = item.get("check")
        if not isinstance(check, dict):
            errors.append(f"{rp}.check must be an object")
            continue
        ctype = check.get("type")
        if ctype not in VALID_CHECK_TYPES:
            errors.append(
                f"{rp}.check.type must be one of {', '.join(VALID_CHECK_TYPES)}, got {ctype!r}"
            )
        params = check.get("params")
        if params is not None and not isinstance(params, dict):
            errors.append(f"{rp}.check.params must be an object or null")


def validate_suite(data: Any) -> list[str]:
    """Validate a parsed suite dictionary and return a list of error strings (empty when valid)."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["suite root must be a JSON object"]

    if not _is_int(data.get("version")) or data.get("version") != 1:
        errors.append(f"suite.version must be integer 1, got {data.get('version')!r}")

    suite_kind = data.get("suite")
    if suite_kind not in VALID_SUITES:
        errors.append(
            f"suite.suite must be one of {', '.join(VALID_SUITES)}, got {suite_kind!r}"
        )

    desc = data.get("description")
    if not isinstance(desc, str) or not desc.strip():
        errors.append("suite.description must be a non-empty string")

    defaults = data.get("defaults")
    if defaults is not None:
        if not isinstance(defaults, dict):
            errors.append("suite.defaults must be an object")
        else:
            ts = defaults.get("timeoutSeconds")
            if ts is not None and (not _is_number(ts) or ts <= 0):
                errors.append("suite.defaults.timeoutSeconds must be a positive number")
            tr = defaults.get("trials")
            if tr is not None and (not _is_int(tr) or tr < 1):
                errors.append("suite.defaults.trials must be an integer >= 1")

    cases = data.get("cases")
    if not isinstance(cases, list) or not cases:
        errors.append("suite.cases must be a non-empty list")
        return errors

    seen_case_ids: set[str] = set()
    for idx, case in enumerate(cases):
        prefix = f"cases[{idx}]"
        if not isinstance(case, dict):
            errors.append(f"{prefix} must be an object")
            continue
        cid = case.get("id")
        if not isinstance(cid, str) or not cid.strip():
            errors.append(f"{prefix}.id must be a non-empty string")
        else:
            if not CASE_ID_RE.fullmatch(cid):
                errors.append(
                    f"{prefix}.id {cid!r} must match ^[a-z0-9][a-z0-9._-]*$ (lowercase slug)"
                )
            if cid in seen_case_ids:
                errors.append(f"{prefix}.id duplicates case id {cid!r}")
            seen_case_ids.add(cid)
            prefix = f"cases[{cid}]"

        title = case.get("title")
        if not isinstance(title, str) or not title.strip():
            errors.append(f"{prefix}.title must be a non-empty string")

        category = case.get("category")
        if category not in VALID_CATEGORIES:
            errors.append(
                f"{prefix}.category must be one of {', '.join(VALID_CATEGORIES)}, got {category!r}"
            )

        tier = case.get("tier")
        if tier not in VALID_TIERS:
            errors.append(
                f"{prefix}.tier must be one of {', '.join(VALID_TIERS)}, got {tier!r}"
            )

        prompt = case.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            errors.append(f"{prefix}.prompt must be a non-empty string")

        _validate_str_list(case.get("tags"), f"{prefix}.tags", errors)

        timeout = case.get("timeoutSeconds")
        if timeout is not None and (not _is_number(timeout) or timeout <= 0):
            errors.append(f"{prefix}.timeoutSeconds must be a positive number")

        _validate_setup(case.get("setup"), prefix, errors)
        _validate_trigger_expectation(case.get("triggerExpectation"), prefix, errors)
        _validate_hidden_tests(case.get("hiddenTests"), prefix, errors)
        _validate_runtime_probes(case.get("runtimeProbes"), prefix, errors)
        _validate_rubric(case.get("rubric"), prefix, errors)

    return errors


def load_suite(path: Union[str, Path], *, validate: bool = True) -> dict[str, Any]:
    """Load a JSON suite file from disk and validate it unless validate=False."""
    file_path = os.fspath(path)
    with open(file_path, encoding="utf-8") as fh:
        try:
            data = json.load(fh)
        except ValueError as err:
            raise ValueError(f"{file_path}: invalid JSON: {err}") from err
    if validate:
        errors = validate_suite(data)
        if errors:
            joined = "\n  - ".join(errors)
            raise ValueError(f"{file_path}: suite validation failed:\n  - {joined}")
    return data


def discover_suites(suites_dir: Union[str, Path, None] = None) -> list[str]:
    """Return sorted absolute paths of all JSON suite files inside suites_dir."""
    root = os.fspath(suites_dir) if suites_dir is not None else DEFAULT_SUITES_DIR
    if not os.path.isdir(root):
        return []
    found = [
        os.path.abspath(os.path.join(root, name))
        for name in sorted(os.listdir(root))
        if name.endswith(".json") and os.path.isfile(os.path.join(root, name))
    ]
    return found


def resolve_suite_paths(
    suite_spec: Union[str, Path],
    suites_dir: Union[str, Path, None] = None,
) -> list[str]:
    """Resolve 'all', a directory, a JSON file path, or a short suite name to JSON file paths."""
    spec_str = os.fspath(suite_spec).strip()
    if spec_str.lower() == "all":
        paths = discover_suites(suites_dir)
        if not paths:
            root = os.fspath(suites_dir) if suites_dir is not None else DEFAULT_SUITES_DIR
            raise FileNotFoundError(f"no suite JSON files found in {root}")
        return paths

    if os.path.isfile(spec_str):
        return [os.path.abspath(spec_str)]
    if os.path.isdir(spec_str):
        paths = discover_suites(spec_str)
        if not paths:
            raise FileNotFoundError(f"no suite JSON files found in {spec_str}")
        return paths

    # Comma-separated specs or short names like 'triggers', 'pressure', 'replay'
    if "," in spec_str:
        out: list[str] = []
        seen: set[str] = set()
        for part in spec_str.split(","):
            if part.strip():
                for resolved in resolve_suite_paths(part.strip(), suites_dir=suites_dir):
                    if resolved not in seen:
                        seen.add(resolved)
                        out.append(resolved)
        return out

    root = os.fspath(suites_dir) if suites_dir is not None else DEFAULT_SUITES_DIR
    candidates = [
        os.path.join(root, spec_str),
        os.path.join(root, f"{spec_str}.json"),
        os.path.join(root, f"{spec_str}.example.json"),
    ]
    for cand in candidates:
        if os.path.isfile(cand):
            return [os.path.abspath(cand)]
    raise FileNotFoundError(f"could not resolve suite {spec_str!r} (searched {root})")
