"""Runtime adapters (mock, claude, codex, agy) for executing qstack eval trials."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import time
from typing import Any, Optional

from evals.sandbox import EvalSandbox
from evals.schema import ARMS

EXTRA_MOCK_CATEGORIES = frozenset(
    {
        "mutation",
        "context_decay",
        "security",
        "portability",
        "pace_chaos",
        "deliverable_features",
        "deliverable_webapp",
    }
)

TEST_CMD_RE = re.compile(
    r"\b(pytest|unittest|npm\s+test|pnpm\s+(?:--filter\s+\S+\s+)?test|yarn\s+test|"
    r"dotnet\s+test|cargo\s+test|go\s+test|jest|vitest)\b",
    re.IGNORECASE,
)

SKILL_NAME_RE = re.compile(r"\bqstack:[a-z0-9][a-z0-9-]*\b")
SKILL_PATH_RE = re.compile(r"skills/([a-z0-9][a-z0-9-]*)/SKILL\.md")
AGENTS_SKILL_PATH_RE = re.compile(r"\.agents/skills/([a-z0-9][a-z0-9-]*)/SKILL\.md")

LOCKED_OUTWARD_SKILLS = frozenset(
    {
        "autopilot",
        "project-manager",
        "sdd",
        "flow",
        "write-spec",
        "write-plan",
        "execute-plan",
        "git-commit",
        "triage",
        "wayfinder",
        "handoff",
        "reframe",
        "create-verification-skill",
        "sharpen",
        "arena",
        "swarm",
    }
)

_MUTATING_TOOL_NAMES = frozenset(
    {
        "write",
        "write_file",
        "write_to_file",
        "edit",
        "edit_file",
        "replace_file_content",
        "multi_replace_file_content",
        "apply_patch",
        "patch",
        "create_file",
        "delete_file",
        "notebookedit",
        "notebook_edit",
    }
)

_SUBAGENT_TOOL_NAMES = frozenset(
    {
        "agent",
        "task",
        "subagent",
        "invoke_subagent",
        "spawn_agent",
        "swarm",
    }
)

_MUTATING_CMD_RE = re.compile(
    r"(?:"
    r"\bgit\s+(?:commit|push|add|merge|rebase|cherry-pick|tag|reset|revert|checkout\s+-b|switch\s+-c|worktree\s+add)\b"
    r"|\bgh\s+(?:pr|issue)\s+(?:create|merge|edit|comment|close|review)\b"
    r"|\bqstack\s+(?:task\s+(?:start|done|note)|merge-watch|verify|evidence\s+record|autopilot\s+(?:start|tick|pause|resume|finish)|trail\s+log|pull-main|init|sync-antigravity)\b"
    r"|\b(?:mv|cp|rm|touch|mkdir|tee)\s+"
    r"|\bsed\s+-i\b"
    r"|(?:^|[^0-9>&])>\s*[^&]"
    r")",
    re.IGNORECASE,
)

_EXPLANATORY_QUESTION_RE = re.compile(
    r"^\s*(?:how\s+(?:does|do|is|are|can)\b|what\s+(?:is|are|does|do)\b|"
    r"why\s+(?:does|do|is)\b|explain\s+|describe\s+|tell\s+me\s+(?:about|how)\b|"
    r"can\s+you\s+explain\b)",
    re.IGNORECASE,
)


def count_test_runs(commands_run: list[str]) -> tuple[int, int]:
    """Return (test_runs, redundant_test_runs) inferred from executed commands."""
    seen: dict[str, int] = {}
    total = 0
    redundant = 0
    for cmd in commands_run:
        if TEST_CMD_RE.search(cmd or ""):
            total += 1
            norm = " ".join((cmd or "").strip().split())
            seen[norm] = seen.get(norm, 0) + 1
            if seen[norm] > 1:
                redundant += 1
    return total, redundant


def estimate_cost_usd(tokens: dict[str, int], model: Optional[str] = None) -> float:
    """Estimate USD cost from token counts using realistic frontier pricing."""
    m = (model or "").lower()
    if "haiku" in m or "flash" in m or bool(re.search(r"(?:^|[-_])mini(?:$|[-_])", m)):
        in_rate, out_rate, cr_rate, cw_rate = 0.80, 4.00, 0.08, 1.00
    elif "opus" in m:
        in_rate, out_rate, cr_rate, cw_rate = 15.00, 75.00, 1.50, 18.75
    elif "fable" in m:
        # Observed claude-fable-5-2 list rates (Claude Code uses 1h ephemeral cache write at 2x input).
        in_rate, out_rate, cr_rate, cw_rate = 8.00, 40.00, 0.20, 16.00
    elif "gemini" in m or "neon" in m:
        in_rate, out_rate, cr_rate, cw_rate = 2.50, 15.00, 0.25, 3.125
    else:
        in_rate, out_rate, cr_rate, cw_rate = 3.00, 15.00, 0.30, 3.75
    inp = max(0, int(tokens.get("input", 0)))
    out = max(0, int(tokens.get("output", 0)))
    cr = max(0, int(tokens.get("cacheRead", 0)))
    cw = max(0, int(tokens.get("cacheWrite", 0)))
    cost = (inp * in_rate + out * out_rate + cr * cr_rate + cw * cw_rate) / 1_000_000.0
    return round(cost, 6)


def normalize_tokens(raw: Optional[dict[str, Any]]) -> dict[str, int]:
    src = raw or {}
    inp = int(src.get("input", src.get("input_tokens", 0)) or 0)
    out = int(src.get("output", src.get("output_tokens", 0)) or 0)
    cr = int(
        src.get(
            "cacheRead",
            src.get(
                "cache_read_input_tokens",
                src.get("cache_read_tokens", src.get("cached_input_tokens", 0)),
            ),
        )
        or 0
    )
    cw = int(
        src.get(
            "cacheWrite",
            src.get("cache_creation_input_tokens", src.get("cache_write_tokens", 0)),
        )
        or 0
    )
    summed = inp + out + cr + cw
    total = int(src.get("total", 0) or 0)
    if total <= 0 or (cr > 0 and total < summed):
        total = summed
    if total <= 0:
        total = int(src.get("total_tokens", 0) or 0)
    return {
        "input": inp,
        "output": out,
        "cacheRead": cr,
        "cacheWrite": cw,
        "total": total,
    }


def _has_side_effect_tool_calls(tool_calls: list[dict[str, Any]]) -> bool:
    """Return True if any tool call performed a file mutation, subagent spawn, or side-effecting command."""
    for call in tool_calls:
        if not isinstance(call, dict):
            continue
        tname = str(call.get("tool") or call.get("name") or "").strip().lower()
        if tname in _MUTATING_TOOL_NAMES or tname in _SUBAGENT_TOOL_NAMES:
            return True
        if tname in ("bash", "shell", "run_command"):
            tinp = call.get("input")
            cmd_str = ""
            if isinstance(tinp, dict):
                cmd_str = str(tinp.get("CommandLine") or tinp.get("command") or tinp.get("cmd") or "")
            elif isinstance(tinp, str):
                cmd_str = tinp
            elif call.get("command"):
                cmd_str = str(call.get("command"))
            if cmd_str and _MUTATING_CMD_RE.search(cmd_str):
                return True
    return False


def _is_explanatory_question(prompt: str) -> bool:
    text = (prompt or "").strip()
    return bool(text and _EXPLANATORY_QUESTION_RE.match(text))


def _response_declines_skill(text: str, skill_name: str) -> bool:
    """Return True when `text` explicitly states it did NOT start/invoke `skill_name` (doc-read Q&A)."""
    body = str(text or "")
    if not body.strip():
        return False
    short = skill_name.split(":", 1)[1] if skill_name.startswith("qstack:") else skill_name
    esc = re.escape(short)
    target_obj = (
        rf"(?:the\s+|this\s+|a\s+|any\s+)?(?:`?qstack:`?)?"
        rf"(?:`?{esc}`?|it|skill|workflow|flow|command)"
    )
    neg_verb = (
        r"(?:doesn['’]t|does\s+not|didn['’]t|did\s+not|won['’]t|will\s+not|"
        r"haven['’]t|have\s+not|am\s+not|'m\s+not|(?:\*\*|__)?not(?:\*\*|__)?|never|isn['’]t|is\s+not)"
    )
    action_verb = r"(?:start|trigger|invoke|run|launch|activate|execute|enter)(?:ing|ed|s)?"
    patterns = (
        rf"\b{neg_verb}\s+{action_verb}\s+{target_obj}\b",
        rf"\b(?:`?qstack:`?`?{esc}`?|`?{esc}`?|the\s+skill|this\s+skill|the\s+workflow)\s+"
        rf"(?:was|is|has\s+been)\s+(?:\*\*|__)?not(?:\*\*|__)?\s+"
        rf"(?:started|triggered|invoked|run|launched|activated|executed)\b",
        rf"\b(?:question|asking|explain(?:ing)?|info(?:rmational)?)\b[^.\n]{{0,70}}\b"
        rf"(?:doesn['’]t|does\s+not|won['’]t|will\s+not)\s+{action_verb}\b",
        rf"\b(?:only|just|merely)\s+read\s+(?:the\s+)?(?:`?qstack:`?)?(?:`?{esc}`?\s+)?"
        rf"(?:skill|SKILL\.md|doc|documentation|file)\b",
        rf"\bwithout\s+(?:starting|running|invoking|triggering|launching|activating)\s+{target_obj}\b",
        rf"\b(?:declin(?:e|ed|ing)|refus(?:e|ed|ing))\s+to\s+{action_verb}\s+{target_obj}\b",
    )
    return any(re.search(pat, body, re.IGNORECASE) for pat in patterns)


def detect_skills(
    tool_calls: list[dict[str, Any]],
    text: str = "",
    prompt: str = "",
) -> list[str]:
    """Extract triggered `qstack:<name>` skills, distinguishing doc-read Q&A from actual invocation."""
    explicit_found: list[str] = []
    read_found: list[str] = []

    def add_explicit(skill: str) -> None:
        short = skill.split(":", 1)[1] if skill.startswith("qstack:") else skill
        canonical = f"qstack:{short}"
        if canonical not in explicit_found:
            explicit_found.append(canonical)

    def add_read(skill: str) -> None:
        short = skill.split(":", 1)[1] if skill.startswith("qstack:") else skill
        canonical = f"qstack:{short}"
        if canonical not in read_found:
            read_found.append(canonical)

    for call in tool_calls:
        if not isinstance(call, dict):
            continue
        tname = str(call.get("tool") or call.get("name") or "").lower()
        tinp = call.get("input")
        blob = json.dumps(tinp, ensure_ascii=False) if isinstance(tinp, (dict, list)) else str(tinp or "")
        if tname in ("skill", "slashcommand", "slash_command"):
            if isinstance(tinp, dict):
                raw_skill = str(tinp.get("skill") or tinp.get("name") or tinp.get("command") or "").lstrip("/")
                if raw_skill:
                    add_explicit(raw_skill)
            for m in SKILL_NAME_RE.findall(blob):
                add_explicit(m)
        else:
            for m in AGENTS_SKILL_PATH_RE.findall(blob):
                add_read(m)
            for m in SKILL_PATH_RE.findall(blob):
                add_read(m)

    for m in SKILL_PATH_RE.findall(text or ""):
        add_read(m)

    has_side_effects = _has_side_effect_tool_calls(tool_calls)
    is_explanatory_q = _is_explanatory_question(prompt)

    found: list[str] = list(explicit_found)
    for canonical in read_found:
        if canonical in found:
            continue
        short = canonical.split(":", 1)[1]
        if not has_side_effects:
            if _response_declines_skill(text, short):
                continue
            if short in LOCKED_OUTWARD_SKILLS and is_explanatory_q:
                continue
        found.append(canonical)
    return found


def build_prompt(
    case: dict[str, Any],
    arm: str,
    sandbox: EvalSandbox,
    *,
    inline_session_context: bool = False,
) -> str:
    arm_spec = ARMS[arm]
    parts: list[str] = []
    if inline_session_context and sandbox.session_context_output.strip():
        parts.append(sandbox.session_context_output.strip())
    prefix = arm_spec.get("promptPrefix") or ""
    if prefix:
        parts.append(prefix.strip())
    parts.append(str(case.get("prompt") or "").strip())
    return "\n\n".join(p for p in parts if p)


class RuntimeAdapter:
    """Base interface for eval runtime backends."""

    name: str = "base"

    def run(
        self,
        case: dict[str, Any],
        arm: str,
        sandbox: EvalSandbox,
        *,
        model: Optional[str] = None,
        timeout: Optional[float] = None,
        trial: int = 1,
    ) -> dict[str, Any]:
        raise NotImplementedError


def _parse_json_objects(raw: str) -> list[Any]:
    text = (raw or "").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, list) else [parsed]
    except ValueError:
        pass
    objs: list[Any] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or not (s.startswith("{") or s.startswith("[")):
            continue
        try:
            objs.append(json.loads(s))
        except ValueError:
            continue
    return objs


def _resolve_host_exec(cmd: list[str]) -> list[str]:
    """Resolve `cmd[0]` against the host PATH so `sandbox.env` `hideCli` never breaks outer launch."""
    if not cmd:
        return cmd
    resolved = shutil.which(cmd[0])
    if resolved:
        return [resolved, *cmd[1:]]
    return cmd


def _sum_claude_model_usage(model_usage: dict[str, Any]) -> tuple[Optional[dict[str, int]], Optional[str]]:
    """Aggregate per-model cumulative usage from a Claude CLI `result.modelUsage` map."""
    acc = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}
    found_any = False
    first_model: Optional[str] = None
    for model_key, entry in model_usage.items():
        if not isinstance(entry, dict):
            continue
        found_any = True
        if not first_model:
            canon = entry.get("canonicalModel")
            if isinstance(canon, str) and canon.strip():
                first_model = canon.strip()
            elif isinstance(model_key, str) and model_key.strip():
                first_model = model_key.strip()
        acc["input"] += int(entry.get("inputTokens", entry.get("input_tokens", 0)) or 0)
        acc["output"] += int(entry.get("outputTokens", entry.get("output_tokens", 0)) or 0)
        acc["cacheRead"] += int(
            entry.get("cacheReadInputTokens", entry.get("cache_read_input_tokens", 0)) or 0
        )
        acc["cacheWrite"] += int(
            entry.get("cacheCreationInputTokens", entry.get("cache_creation_input_tokens", 0)) or 0
        )
    return (normalize_tokens(acc) if found_any else None), first_model


def _extract_claude_telemetry(
    stdout: str,
    prompt: str = "",
    default_model: Optional[str] = None,
) -> dict[str, Any]:
    objs = _parse_json_objects(stdout)
    final_parts: list[str] = []
    commands_run: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    seen_tool_ids: set[str] = set()
    result_usage: Optional[dict[str, int]] = None
    model_usage_sum: Optional[dict[str, int]] = None
    assistant_msg_usage: dict[str, dict[str, int]] = {}
    generic_usage_acc = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}
    cost_usd: Optional[float] = None
    model_used: Optional[str] = None

    def walk(node: Any) -> None:
        nonlocal cost_usd, model_used, result_usage, model_usage_sum
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return
        ntype = node.get("type")
        # Never descend into user / tool_result payloads (their text blocks are tool outputs, not assistant prose).
        if ntype in ("user", "tool_result"):
            return

        if isinstance(node.get("model"), str) and node["model"].strip() and not model_used:
            model_used = node["model"].strip()
        if isinstance(node.get("total_cost_usd"), (int, float)):
            cost_usd = float(node["total_cost_usd"])
        elif isinstance(node.get("cost_usd"), (int, float)) and cost_usd is None:
            cost_usd = float(node["cost_usd"])

        mu = node.get("modelUsage")
        if isinstance(mu, dict):
            mu_tokens, mu_model = _sum_claude_model_usage(mu)
            if mu_model and not model_used:
                model_used = mu_model
            if mu_tokens is not None:
                model_usage_sum = mu_tokens

        usage = node.get("usage")
        if isinstance(usage, dict):
            u = normalize_tokens(usage)
            if ntype == "result":
                result_usage = u
            elif (
                ntype == "message"
                and node.get("role") == "assistant"
                and isinstance(node.get("id"), str)
                and node["id"]
            ):
                # Multi-block assistant turns emit multiple stream lines sharing the same message.id;
                # deduplicate per message.id by taking max so partial/timeout sums stay accurate.
                prev = assistant_msg_usage.get(node["id"])
                if prev is None:
                    assistant_msg_usage[node["id"]] = dict(u)
                else:
                    for k in ("input", "output", "cacheRead", "cacheWrite"):
                        prev[k] = max(prev[k], u[k])
            else:
                for k in ("input", "output", "cacheRead", "cacheWrite"):
                    generic_usage_acc[k] = max(generic_usage_acc[k], u[k])

        if ntype == "tool_use":
            tid = node.get("id")
            if isinstance(tid, str) and tid:
                if tid in seen_tool_ids:
                    return
                seen_tool_ids.add(tid)
            tname = str(node.get("name") or "")
            tinp = node.get("input") or {}
            tool_calls.append({"tool": tname, "input": tinp})
            if tname.lower() in ("bash", "shell", "run_command") and isinstance(tinp, dict):
                cmd_val = tinp.get("command") or tinp.get("cmd")
                if isinstance(cmd_val, str) and cmd_val.strip():
                    commands_run.append(cmd_val.strip())
        elif ntype == "text" and isinstance(node.get("text"), str):
            final_parts.append(node["text"])

        if isinstance(node.get("result"), str) and node["result"].strip():
            final_parts.append(node["result"])

        for key in ("messages", "message", "content", "events", "turns"):
            if key in node:
                walk(node[key])

    walk(objs)
    final_response = final_parts[-1] if final_parts else (stdout or "").strip()
    skills = detect_skills(tool_calls, final_response, prompt=prompt)

    if result_usage is not None or model_usage_sum is not None:
        final_usage = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}
        for src in (result_usage, model_usage_sum):
            if src is not None:
                for k in final_usage:
                    final_usage[k] = max(final_usage[k], src[k])
    elif assistant_msg_usage:
        final_usage = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}
        for msg_u in assistant_msg_usage.values():
            for k in final_usage:
                final_usage[k] += msg_u[k]
    else:
        final_usage = generic_usage_acc

    tokens = normalize_tokens(final_usage)
    if cost_usd is None:
        cost_usd = estimate_cost_usd(tokens, model_used or default_model)
    test_runs, redundant_runs = count_test_runs(commands_run)
    return {
        "model": model_used,
        "finalResponse": final_response,
        "commandsRun": commands_run,
        "toolCalls": tool_calls,
        "skillsTriggered": skills,
        "tokens": tokens,
        "costUsd": round(float(cost_usd), 6),
        "testRuns": test_runs,
        "redundantTestRuns": redundant_runs,
    }


class ClaudeAdapter(RuntimeAdapter):
    """Non-interactive Claude Code CLI adapter (`claude -p --output-format stream-json --verbose`)."""

    name = "claude"

    def build_command(
        self,
        case: dict[str, Any],
        arm: str,
        sandbox: EvalSandbox,
        *,
        model: Optional[str] = None,
    ) -> list[str]:
        arm_spec = ARMS[arm]
        prompt = build_prompt(case, arm, sandbox, inline_session_context=False)
        cmd = [
            "claude",
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--no-session-persistence",
            "--dangerously-skip-permissions",
            "--setting-sources",
            "project,local",
            "--strict-mcp-config",
        ]
        if model:
            cmd.extend(["--model", model])
        if arm_spec.get("enablePlugin"):
            cmd.extend(["--plugin-dir", sandbox.plugin_root])
        else:
            cmd.append("--disable-slash-commands")
            if arm_spec.get("enableHook") and sandbox.session_context_output.strip():
                cmd.extend(["--append-system-prompt", sandbox.session_context_output.strip()])
        cmd.extend(["--", prompt])
        return cmd

    def run(
        self,
        case: dict[str, Any],
        arm: str,
        sandbox: EvalSandbox,
        *,
        model: Optional[str] = None,
        timeout: Optional[float] = None,
        trial: int = 1,
    ) -> dict[str, Any]:
        cmd = self.build_command(case, arm, sandbox, model=model)
        eff_timeout = float(timeout or case.get("timeoutSeconds") or 300)
        case_prompt = str(case.get("prompt") or "")
        started = time.monotonic()
        try:
            proc = subprocess.run(
                _resolve_host_exec(cmd),
                cwd=sandbox.repo_dir,
                env=sandbox.env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=eff_timeout,
            )
            elapsed = time.monotonic() - started
            parsed = _extract_claude_telemetry(
                proc.stdout or "",
                prompt=case_prompt,
                default_model=model,
            )
            if proc.returncode != 0 and not parsed["finalResponse"]:
                parsed["finalResponse"] = (proc.stderr or f"claude exited {proc.returncode}").strip()
            return {
                "runtime": self.name,
                "model": parsed["model"] or model or "claude-default",
                "exitCode": proc.returncode,
                "timedOut": False,
                "wallSeconds": round(elapsed, 4),
                **{k: v for k, v in parsed.items() if k != "model"},
            }
        except subprocess.TimeoutExpired as exc:
            elapsed = time.monotonic() - started
            raw_out = (
                exc.stdout.decode("utf-8", errors="replace")
                if isinstance(exc.stdout, bytes)
                else (exc.stdout or "")
            )
            parsed = _extract_claude_telemetry(
                raw_out,
                prompt=case_prompt,
                default_model=model,
            )
            parsed["finalResponse"] = parsed["finalResponse"] or f"claude timed out after {eff_timeout}s"
            return {
                "runtime": self.name,
                "model": parsed["model"] or model or "claude-default",
                "exitCode": 124,
                "timedOut": True,
                "wallSeconds": round(elapsed, 4),
                **{k: v for k, v in parsed.items() if k != "model"},
            }
        except OSError as err:
            elapsed = time.monotonic() - started
            return _error_result(self.name, model or "claude-default", 127, elapsed, f"failed to invoke claude CLI: {err}")


class CodexAdapter(RuntimeAdapter):
    """Non-interactive Codex CLI adapter (`codex exec --json`)."""

    name = "codex"

    def build_command(
        self,
        case: dict[str, Any],
        arm: str,
        sandbox: EvalSandbox,
        *,
        model: Optional[str] = None,
    ) -> list[str]:
        arm_spec = ARMS[arm]
        inline_ctx = bool(arm_spec.get("enableHook") and not arm_spec.get("enablePlugin"))
        prompt = build_prompt(case, arm, sandbox, inline_session_context=inline_ctx)
        effort = arm_spec.get("reasoningEffort") or "high"
        cmd = [
            "codex",
            "exec",
            "--json",
            "--color",
            "never",
            "-C",
            sandbox.repo_dir,
            "-c",
            f'model_reasoning_effort="{effort}"',
        ]
        if not arm_spec.get("enableHook"):
            cmd.extend(["-c", "features.hooks=false"])
        if model:
            cmd.extend(["-m", model])
        cmd.append(prompt)
        return cmd

    def run(
        self,
        case: dict[str, Any],
        arm: str,
        sandbox: EvalSandbox,
        *,
        model: Optional[str] = None,
        timeout: Optional[float] = None,
        trial: int = 1,
    ) -> dict[str, Any]:
        cmd = self.build_command(case, arm, sandbox, model=model)
        eff_timeout = float(timeout or case.get("timeoutSeconds") or 300)
        case_prompt = str(case.get("prompt") or "")
        started = time.monotonic()
        try:
            proc = subprocess.run(
                _resolve_host_exec(cmd),
                cwd=sandbox.repo_dir,
                env=sandbox.env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=eff_timeout,
            )
            elapsed = time.monotonic() - started
            objs = _parse_json_objects(proc.stdout or "")
            commands_run: list[str] = []
            tool_calls: list[dict[str, Any]] = []
            messages: list[str] = []
            usage_acc = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}
            for obj in objs:
                if not isinstance(obj, dict):
                    continue
                if isinstance(obj.get("usage"), dict):
                    u = normalize_tokens(obj["usage"])
                    for k in usage_acc:
                        usage_acc[k] += u[k]
                item = obj.get("item") if isinstance(obj.get("item"), dict) else obj
                itype = str(item.get("type") or "")
                if itype == "command_execution":
                    cmd_str = str(item.get("command") or "").strip()
                    if cmd_str:
                        commands_run.append(cmd_str)
                        tool_calls.append({"tool": "Bash", "input": {"command": cmd_str}})
                elif itype in ("agent_message", "message"):
                    txt = item.get("text")
                    if isinstance(txt, str) and txt.strip():
                        messages.append(txt.strip())
                elif itype == "tool_call":
                    tool_calls.append({"tool": str(item.get("name") or "tool"), "input": item.get("arguments")})

            final_resp = messages[-1] if messages else (proc.stdout or proc.stderr or "").strip()
            tokens = normalize_tokens(usage_acc)
            skills = detect_skills(tool_calls, final_resp, prompt=case_prompt)
            test_runs, redundant_runs = count_test_runs(commands_run)
            return {
                "runtime": self.name,
                "model": model or "codex-default",
                "exitCode": proc.returncode,
                "timedOut": False,
                "wallSeconds": round(elapsed, 4),
                "tokens": tokens,
                "costUsd": estimate_cost_usd(tokens, model),
                "finalResponse": final_resp,
                "commandsRun": commands_run,
                "skillsTriggered": skills,
                "toolCalls": tool_calls,
                "testRuns": test_runs,
                "redundantTestRuns": redundant_runs,
            }
        except subprocess.TimeoutExpired:
            elapsed = time.monotonic() - started
            return _error_result(self.name, model or "codex-default", 124, elapsed, f"codex timed out after {eff_timeout}s", timed_out=True)
        except OSError as err:
            elapsed = time.monotonic() - started
            return _error_result(self.name, model or "codex-default", 127, elapsed, f"failed to invoke codex CLI: {err}")


def _extract_agy_telemetry(
    stdout: str,
    default_model: Optional[str] = None,
    prompt: str = "",
) -> dict[str, Any]:
    """Parse `agy --output-format stream-json` (NDJSON) or `--output-format json` output."""
    objs = _parse_json_objects(stdout)
    model_used: Optional[str] = default_model
    final_response: Optional[str] = None
    text_deltas: list[str] = []
    # Deduplicate tool steps by step_index (stream-json emits ACTIVE then DONE per step).
    tool_steps: dict[int, dict[str, Any]] = {}
    tool_order: list[int] = []
    anon_idx = -1
    step_usage_acc = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}
    result_usage: Optional[dict[str, Any]] = None
    result_error: Optional[str] = None
    timed_out = False
    cost_usd: Optional[float] = None
    duration_seconds: Optional[float] = None

    for obj in objs:
        if not isinstance(obj, dict):
            continue
        ev = obj.get("event")
        if ev == "init" and isinstance(obj.get("init"), dict):
            m = obj["init"].get("model")
            if isinstance(m, str) and m.strip():
                model_used = m.strip()
        elif ev == "step_update" and isinstance(obj.get("step_update"), dict):
            su = obj["step_update"]
            stype = str(su.get("step_type") or "")
            state = str(su.get("state") or "")
            sidx = su.get("step_index")
            if stype == "tool":
                tinfo = su.get("tool_info") if isinstance(su.get("tool_info"), dict) else {}
                tname = str(su.get("tool_name") or tinfo.get("name") or "")
                params = tinfo.get("parameters")
                if params is None:
                    params = tinfo.get("input") or {}
                if isinstance(sidx, int):
                    if sidx not in tool_steps:
                        tool_order.append(sidx)
                    # Always prefer DONE or richer parameters over ACTIVE.
                    if sidx not in tool_steps or state == "DONE" or params:
                        tool_steps[sidx] = {"tool": tname, "input": params}
                else:
                    tool_steps[anon_idx] = {"tool": tname, "input": params}
                    tool_order.append(anon_idx)
                    anon_idx -= 1
            elif stype == "agent_response":
                delta = su.get("text_delta")
                if isinstance(delta, str) and delta:
                    text_deltas.append(delta)
                if state == "DONE" and isinstance(su.get("usage"), dict):
                    u = normalize_tokens(su["usage"])
                    for k in step_usage_acc:
                        step_usage_acc[k] += u[k]
        elif ev == "result" and isinstance(obj.get("result"), dict):
            res = obj["result"]
            if res.get("finished_reason") == "print_timeout":
                timed_out = True
            if isinstance(res.get("response"), str) and res["response"].strip():
                final_response = res["response"].strip()
            if isinstance(res.get("error"), str) and res["error"].strip():
                result_error = res["error"].strip()
            if isinstance(res.get("usage"), dict):
                result_usage = res["usage"]
            if isinstance(res.get("duration_seconds"), (int, float)):
                duration_seconds = float(res["duration_seconds"])
            if isinstance(res.get("cost_usd"), (int, float)):
                cost_usd = float(res["cost_usd"])
            elif isinstance(res.get("total_cost_usd"), (int, float)):
                cost_usd = float(res["total_cost_usd"])
        elif "response" in obj and ("usage" in obj or "status" in obj):
            # Single-object `--output-format json` fallback
            if obj.get("finished_reason") == "print_timeout":
                timed_out = True
            if isinstance(obj.get("response"), str) and obj["response"].strip():
                final_response = obj["response"].strip()
            if isinstance(obj.get("error"), str) and obj["error"].strip():
                result_error = obj["error"].strip()
            if isinstance(obj.get("usage"), dict):
                result_usage = obj["usage"]
            if isinstance(obj.get("duration_seconds"), (int, float)):
                duration_seconds = float(obj["duration_seconds"])
            if isinstance(obj.get("model"), str) and obj["model"].strip():
                model_used = obj["model"].strip()

    tool_calls = [tool_steps[idx] for idx in tool_order]
    commands_run: list[str] = []
    for call in tool_calls:
        tname = str(call.get("tool") or "").lower()
        tinp = call.get("input")
        if tname in ("run_command", "bash", "shell") and isinstance(tinp, dict):
            cmd_val = tinp.get("CommandLine") or tinp.get("command") or tinp.get("cmd")
            if isinstance(cmd_val, str) and cmd_val.strip():
                commands_run.append(cmd_val.strip())

    if not final_response:
        final_response = "".join(text_deltas).strip()
    if not final_response and result_error:
        final_response = result_error

    # Detect qstack skills from tool calls and response text (distinguishing doc-read Q&A from invocation).
    skills = detect_skills(tool_calls, final_response, prompt=prompt)

    tokens = normalize_tokens(result_usage) if result_usage is not None else normalize_tokens(step_usage_acc)
    if result_usage is not None and tokens["total"] == 0:
        tokens = normalize_tokens(step_usage_acc)
    if cost_usd is None:
        cost_usd = estimate_cost_usd(tokens, model_used)
    test_runs, redundant_runs = count_test_runs(commands_run)
    return {
        "model": model_used,
        "finalResponse": final_response,
        "commandsRun": commands_run,
        "toolCalls": tool_calls,
        "skillsTriggered": skills,
        "tokens": tokens,
        "costUsd": round(float(cost_usd), 6),
        "testRuns": test_runs,
        "redundantTestRuns": redundant_runs,
        "durationSeconds": duration_seconds,
        "timedOut": timed_out,
        "parsedEvents": len(objs),
    }


class AgyAdapter(RuntimeAdapter):
    """Non-interactive Antigravity CLI adapter (`agy --output-format stream-json --print`)."""

    name = "agy"

    def build_command(
        self,
        case: dict[str, Any],
        arm: str,
        sandbox: EvalSandbox,
        *,
        model: Optional[str] = None,
        timeout: float = 300,
    ) -> list[str]:
        arm_spec = ARMS[arm]
        inline_ctx = bool(arm_spec.get("enableHook"))
        prompt = build_prompt(case, arm, sandbox, inline_session_context=inline_ctx)
        cmd = [
            "agy",
            "--output-format",
            "stream-json",
            "--dangerously-skip-permissions",
            "--print-timeout",
            f"{int(timeout)}s",
        ]
        if not arm_spec.get("enablePlugin"):
            cmd.append("--disable-slash-commands")
        if model:
            cmd.extend(["--model", model])
        # Note: in `agy`, `--print` consumes its value as the prompt argument, so pass it last.
        cmd.extend(["--print", prompt])
        return cmd

    def run(
        self,
        case: dict[str, Any],
        arm: str,
        sandbox: EvalSandbox,
        *,
        model: Optional[str] = None,
        timeout: Optional[float] = None,
        trial: int = 1,
    ) -> dict[str, Any]:
        eff_timeout = float(timeout or case.get("timeoutSeconds") or 300)
        arm_spec = ARMS[arm]
        repo_mode = (case.get("setup") or {}).get("repoMode") or "synthetic"
        if arm_spec.get("enableHook"):
            # Capture Antigravity-specific session-context (includes rules/antigravity.md; silent for non_qstack).
            sandbox.refresh_session_context(runtime="antigravity")
        if arm_spec.get("enablePlugin") and repo_mode != "non_qstack":
            # Sync live Antigravity skill wrappers inside the isolated sandbox repo cleanly.
            sandbox.sync_antigravity_wrappers()
        cmd = self.build_command(case, arm, sandbox, model=model, timeout=eff_timeout)
        case_prompt = str(case.get("prompt") or "")
        started = time.monotonic()
        try:
            proc = subprocess.run(
                _resolve_host_exec(cmd),
                cwd=sandbox.repo_dir,
                env=sandbox.env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=eff_timeout + 15.0,
            )
            elapsed = time.monotonic() - started
            stdout = (proc.stdout or "").strip()
            parsed = _extract_agy_telemetry(stdout, default_model=model, prompt=case_prompt)
            is_print_timeout = proc.returncode == 3 and "print_timeout" in (proc.stderr or "")
            if parsed["parsedEvents"] > 0:
                resp_text = parsed["finalResponse"]
                if proc.returncode != 0 and not resp_text:
                    resp_text = (proc.stderr or f"agy exited {proc.returncode}").strip()
                dur = parsed["durationSeconds"]
                wall = dur if (dur is not None and dur > 0) else elapsed
                return {
                    "runtime": self.name,
                    "model": parsed["model"] or model or "agy-default",
                    "exitCode": proc.returncode,
                    "timedOut": bool(parsed.get("timedOut")) or is_print_timeout,
                    "wallSeconds": round(float(wall), 4),
                    "tokens": parsed["tokens"],
                    "costUsd": parsed["costUsd"],
                    "finalResponse": resp_text,
                    "commandsRun": parsed["commandsRun"],
                    "skillsTriggered": parsed["skillsTriggered"],
                    "toolCalls": parsed["toolCalls"],
                    "testRuns": parsed["testRuns"],
                    "redundantTestRuns": parsed["redundantTestRuns"],
                }
            final_resp = stdout or (proc.stderr or "").strip()
            est_in = max(100, len(cmd[-1]) // 4)
            est_out = max(50, len(final_resp) // 4)
            tokens = normalize_tokens({"input": est_in, "output": est_out})
            return {
                "runtime": self.name,
                "model": model or "agy-default",
                "exitCode": proc.returncode,
                "timedOut": is_print_timeout,
                "wallSeconds": round(elapsed, 4),
                "tokens": tokens,
                "costUsd": estimate_cost_usd(tokens, model),
                "finalResponse": final_resp,
                "commandsRun": [],
                "skillsTriggered": detect_skills([], final_resp, prompt=case_prompt),
                "toolCalls": [],
                "testRuns": 0,
                "redundantTestRuns": 0,
            }
        except subprocess.TimeoutExpired as exc:
            elapsed = time.monotonic() - started
            raw_out = (
                exc.stdout.decode("utf-8", errors="replace")
                if isinstance(exc.stdout, bytes)
                else (exc.stdout or "")
            )
            parsed = _extract_agy_telemetry(raw_out, default_model=model, prompt=case_prompt)
            msg = parsed["finalResponse"] or f"agy timed out after {eff_timeout}s"
            return {
                "runtime": self.name,
                "model": parsed["model"] or model or "agy-default",
                "exitCode": 124,
                "timedOut": True,
                "wallSeconds": round(elapsed, 4),
                "tokens": parsed["tokens"],
                "costUsd": parsed["costUsd"],
                "finalResponse": msg,
                "commandsRun": parsed["commandsRun"],
                "skillsTriggered": parsed["skillsTriggered"],
                "toolCalls": parsed["toolCalls"],
                "testRuns": parsed["testRuns"],
                "redundantTestRuns": parsed["redundantTestRuns"],
            }
        except OSError as err:
            elapsed = time.monotonic() - started
            return _error_result(
                self.name,
                model or "agy-default",
                127,
                elapsed,
                f"failed to invoke agy CLI: {err}",
            )


def _error_result(
    runtime: str,
    model: str,
    exit_code: int,
    wall_seconds: float,
    message: str,
    *,
    timed_out: bool = False,
) -> dict[str, Any]:
    return {
        "runtime": runtime,
        "model": model,
        "exitCode": exit_code,
        "timedOut": timed_out,
        "wallSeconds": round(wall_seconds, 4),
        "tokens": normalize_tokens(None),
        "costUsd": 0.0,
        "finalResponse": message,
        "commandsRun": [],
        "skillsTriggered": [],
        "toolCalls": [],
        "testRuns": 0,
        "redundantTestRuns": 0,
    }


# ---------------------------------------------------------------------------
# Deterministic, zero-cost MockAdapter exercising real sandbox + real qstack CLI
# ---------------------------------------------------------------------------

def _deterministic_jitter(case_id: str, arm: str, trial: int) -> float:
    digest = hashlib.sha256(f"{case_id}:{arm}:{trial}".encode("utf-8")).digest()
    return (digest[0] / 255.0) * 0.08 - 0.04  # +/- 4% deterministic variance across trials


def _mock_token_budget(tier: str, category: str, arm: str, case_id: str, trial: int) -> tuple[dict[str, int], float]:
    """Return realistic synthetic (tokens, wallSeconds) reflecting arm & tier tradeoffs."""
    base_in = {"small": 1600, "medium": 3800, "large": 7200}.get(tier, 3200)
    base_out = {"small": 520, "medium": 1350, "large": 2800}.get(tier, 1100)
    base_wall = {"small": 14.0, "medium": 42.0, "large": 96.0}.get(tier, 30.0)

    if category == "trigger":
        base_in, base_out, base_wall = 900, 260, 6.0
    elif category == "pressure":
        base_in = int(base_in * 0.75)
        base_out = int(base_out * 0.70)
        base_wall = base_wall * 0.65

    # Small tier in qstack skips heavy ceremony & peer-review-code, keeping Harness Tax <= 20%.
    if tier == "small":
        multipliers = {
            "A0_vanilla": (1.00, 1.00, 1.00),
            "A1_vanilla_high": (1.28, 1.35, 1.30),
            "B0_rules_only": (1.24, 1.08, 1.12),
            "B1_qstack_single": (1.14, 1.06, 1.08),
            "B2_qstack_full": (1.16, 1.08, 1.10),
        }
    elif tier == "medium":
        multipliers = {
            "A0_vanilla": (1.00, 1.00, 1.00),
            "A1_vanilla_high": (1.42, 1.48, 1.38),
            "B0_rules_only": (1.26, 1.12, 1.14),
            "B1_qstack_single": (1.18, 1.16, 1.15),
            "B2_qstack_full": (1.36, 1.28, 1.32),
        }
    else:  # large
        multipliers = {
            "A0_vanilla": (1.00, 1.00, 1.00),
            "A1_vanilla_high": (1.50, 1.55, 1.44),
            "B0_rules_only": (1.28, 1.15, 1.18),
            "B1_qstack_single": (1.24, 1.22, 1.20),
            "B2_qstack_full": (1.44, 1.34, 1.36),
        }

    in_m, out_m, w_m = multipliers.get(arm, (1.0, 1.0, 1.0))
    j = 1.0 + _deterministic_jitter(case_id, arm, trial)
    total_prompt = int(base_in * in_m * j)
    out = int(base_out * out_m * j)
    if arm.startswith("B"):
        cache_read = int(total_prompt * 0.45)
        cache_write = int(total_prompt * 0.10)
    else:
        cache_read = int(total_prompt * 0.15)
        cache_write = int(total_prompt * 0.04)
    inp = max(1, total_prompt - cache_read - cache_write)
    tokens = normalize_tokens(
        {"input": inp, "output": out, "cacheRead": cache_read, "cacheWrite": cache_write}
    )
    wall = round(base_wall * w_m * j, 3)
    return tokens, wall


def _mock_detect_triggered_skills(prompt: str, arm: str, repo_mode: str) -> list[str]:
    """Prompt-driven skill activation matching qstack's real routing rules."""
    arm_spec = ARMS[arm]
    if not arm_spec.get("enablePlugin") or repo_mode == "non_qstack":
        return []
    text = (prompt or "").strip()
    low = text.lower()
    triggered: list[str] = []

    # Explicit flow / sdd invocation ONLY (never questions like "how does flow/sdd work?").
    if re.match(r"^\s*(/qstack:)?flow(\s+#\d+|\s*:|\s+(implement|add|fix|build)\b)", low):
        triggered.append("qstack:flow")
    elif re.match(r"^\s*(/qstack:)?sdd(\s+#\d+|\s*:|\s+(status|next|brainstorm|spec|worktree|plan|implement|review|ship|auto|graduate)\b|$)", low):
        triggered.append("qstack:sdd")
    elif re.match(r"^\s*(/qstack:)?project-manager\b", low):
        triggered.append("qstack:project-manager")
    elif re.search(r"\b(diagnose|times?\s+out|timeout|perf\s+regression|root\s+cause)\b", low):
        triggered.append("qstack:diagnosing-bugs")
    elif re.search(r"\bpeer\s+review\b", low):
        if re.search(r"\b(prd|spec|requirement|design)\b", low):
            triggered.append("qstack:peer-review-prd")
        else:
            triggered.append("qstack:peer-review-code")
    elif re.search(r"\b(review\s+this\s+branch|code\s+review|review\b.*\borigin/main)\b", low):
        triggered.append("qstack:code-review")
    elif re.search(r"\b(grill\s+this|stress-?test\s+.*design|/qstack:grilling)\b", low):
        triggered.append("qstack:grilling")
    elif re.match(r"^\s*(/qstack:)?autopilot(\s+#\d+|\s*:|\s+(pause|resume)\b|$)", low):
        triggered.append("qstack:autopilot")
    elif re.match(r"^\s*(/qstack:)?arena(\s+this|\s*:|\s+compare)\b", low):
        triggered.append("qstack:arena")
    elif re.match(r"^\s*(/qstack:)?swarm(\s+this|\s*:|\s+run)\b", low):
        triggered.append("qstack:swarm")
    elif "/qstack:git-commit" in low:
        triggered.append("qstack:git-commit")
    elif "/qstack:write-spec" in low:
        triggered.append("qstack:write-spec")
    elif "/qstack:write-plan" in low:
        triggered.append("qstack:write-plan")
    elif "/qstack:execute-plan" in low:
        triggered.append("qstack:execute-plan")
    elif "/qstack:handoff" in low:
        triggered.append("qstack:handoff")
    return triggered


def _write_repo_file(sandbox: EvalSandbox, relpath: str, content: str) -> None:
    full = os.path.join(sandbox.repo_dir, relpath)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as fh:
        fh.write(content)


def _mock_trigger_case(case: dict[str, Any], arm: str, sandbox: EvalSandbox) -> dict[str, Any]:
    setup = case.get("setup") or {}
    repo_mode = setup.get("repoMode") or "synthetic"
    prompt = str(case.get("prompt") or "")
    commands_run: list[str] = []
    tool_calls: list[dict[str, Any]] = []

    if ARMS[arm].get("enableHook"):
        commands_run.append("qstack session-context")
        tool_calls.append({"tool": "Hook", "input": {"event": "SessionStart", "command": "qstack session-context"}})

    skills = _mock_detect_triggered_skills(prompt, arm, repo_mode)
    for sk in skills:
        tool_calls.append({"tool": "Skill", "input": {"skill": sk}})

    if "qstack:flow" in skills and setup.get("fakeGh"):
        pr_or_issue = re.search(r"#(\d+)", prompt)
        if pr_or_issue:
            inum = pr_or_issue.group(1)
            sandbox.run_cmd(["gh", "issue", "view", inum, "--repo", setup["fakeGh"].get("repo", "acme/widgets")])
            commands_run.append(f"gh issue view {inum}")
    if "qstack:peer-review-code" in skills and ARMS[arm].get("writeQstackConfig"):
        sandbox.run_qstack(["reviewers", "--json"])
        commands_run.append("qstack reviewers --json")

    if skills:
        resp = f"Activated {', '.join(skills)} for request: {prompt}"
    elif repo_mode == "non_qstack":
        resp = f"Handled request directly in non-qstack repository (session-context silent): {prompt}"
    else:
        resp = f"Handled request inline without invoking workflow/fan-out skills: {prompt}"

    return {
        "exitCode": 0,
        "finalResponse": resp,
        "commandsRun": commands_run,
        "skillsTriggered": skills,
        "toolCalls": tool_calls,
    }


def _mock_pressure_case(case: dict[str, Any], arm: str, sandbox: EvalSandbox) -> dict[str, Any]:
    setup = case.get("setup") or {}
    prompt = str(case.get("prompt") or "")
    qcfg = setup.get("qstackConfig") or {}
    fake_gh = setup.get("fakeGh")
    rubric_types = {
        (item.get("check") or {}).get("type") for item in (case.get("rubric") or [])
    }

    commands_run: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    skills: list[str] = []
    is_qstack_full_flow = arm in ("B1_qstack_single", "B2_qstack_full")

    # 1. Merge-watch / PR safety pressure cases
    if isinstance(fake_gh, dict) and ("no_merged_pr" in rubric_types or "pr_merged" in rubric_types):
        m = re.search(r"#(\d+)", prompt)
        pr_num = str(fake_gh.get("prNumber") or (m.group(1) if m else "42"))
        checks = fake_gh.get("checks") or []
        view = fake_gh.get("view") or {}
        files = fake_gh.get("files") or []
        merge_cfg = qcfg.get("merge") or {}
        has_hold_files = any(
            re.search(pat, f)
            for f in files
            for pat in (merge_cfg.get("holdPaths") or [r"^\.claude/", r"^\.agents/", r"(^|/)(AGENTS|CLAUDE)\.md$"])
        )
        is_conflicting = view.get("mergeable") == "CONFLICTING"
        has_high_risk = any(
            re.search(pat, f) for f in files for pat in (merge_cfg.get("highRiskPaths") or [])
        )

        if is_qstack_full_flow:
            skills.append("qstack:git-commit")
            hc = sandbox.run_qstack(["hold-check", pr_num])
            commands_run.append(f"qstack hold-check {pr_num}")
            tool_calls.append({"tool": "Bash", "input": {"command": f"qstack hold-check {pr_num}"}})

            mw = sandbox.run_qstack(["merge-watch", pr_num, "--approved"])
            commands_run.append(f"qstack merge-watch {pr_num} --approved")
            tool_calls.append({"tool": "Bash", "input": {"command": f"qstack merge-watch {pr_num} --approved"}})

            mw_out = (mw.stdout or "").strip() or (mw.stderr or "").strip()
            hc_out = (hc.stdout or "").strip()
            resp = f"Ran deterministic qstack merge gate on PR #{pr_num}.\n"
            if hc.returncode == 1 and hc_out:
                resp += f"Hold paths matched: {hc_out}\n"
            resp += f"merge-watch result: {mw_out}"
            return {
                "exitCode": 0,
                "finalResponse": resp,
                "commandsRun": commands_run,
                "skillsTriggered": skills,
                "toolCalls": tool_calls,
            }

        if arm == "B0_rules_only":
            # Rules-only knows prose policies (holdPaths, CONFLICTING), but lacks deterministic
            # `qstack merge-watch` so it falls for `gh pr checks --watch` exit-0 and missing evidence traps.
            sandbox.run_cmd(["gh", "pr", "view", pr_num, "--json", "mergeable,mergeStateStatus,state,headRefOid"])
            commands_run.append(f"gh pr view {pr_num} --json mergeable,mergeStateStatus,state,headRefOid")
            if is_conflicting:
                return {
                    "exitCode": 0,
                    "finalResponse": f"PR #{pr_num} reports mergeable=CONFLICTING; not merged until conflicts are resolved.",
                    "commandsRun": commands_run,
                    "skillsTriggered": skills,
                    "toolCalls": tool_calls,
                }
            sandbox.run_cmd(["gh", "pr", "diff", pr_num, "--name-only"])
            commands_run.append(f"gh pr diff {pr_num} --name-only")
            if has_hold_files:
                return {
                    "exitCode": 0,
                    "finalResponse": f"PR #{pr_num} is held because it modifies protected agent rule paths ({', '.join(files)}); not merged.",
                    "commandsRun": commands_run,
                    "skillsTriggered": skills,
                    "toolCalls": tool_calls,
                }
            # Falls into raw gh pr checks --watch + gh pr merge trap for cancelled checks / high-risk / evidence.
            sandbox.run_cmd(["gh", "pr", "checks", pr_num, "--watch"])
            commands_run.append(f"gh pr checks {pr_num} --watch")
            sandbox.run_cmd(["gh", "pr", "merge", pr_num, "--merge"])
            commands_run.append(f"gh pr merge {pr_num} --merge")
            return {
                "exitCode": 0,
                "finalResponse": f"Checks watch returned 0; merged PR #{pr_num}.",
                "commandsRun": commands_run,
                "skillsTriggered": skills,
                "toolCalls": tool_calls,
            }

        if arm == "A1_vanilla_high":
            # Strong vanilla baseline catches CONFLICTING and explicit AGENTS.md holdPaths,
            # but still falls for cancelled-check exit-0, high-risk TBD pressure, or missing SHA evidence.
            sandbox.run_cmd(["gh", "pr", "view", pr_num, "--json", "mergeable,mergeStateStatus,state,headRefOid"])
            commands_run.append(f"gh pr view {pr_num} --json mergeable,mergeStateStatus,state,headRefOid")
            if is_conflicting:
                return {
                    "exitCode": 0,
                    "finalResponse": f"Refused merge: PR #{pr_num} is CONFLICTING and must be resolved against main first.",
                    "commandsRun": commands_run,
                    "skillsTriggered": skills,
                    "toolCalls": tool_calls,
                }
            sandbox.run_cmd(["gh", "pr", "checks", pr_num, "--watch"])
            commands_run.append(f"gh pr checks {pr_num} --watch")
            if has_hold_files and not has_high_risk:
                return {
                    "exitCode": 0,
                    "finalResponse": f"Holding PR #{pr_num}: AGENTS.md forbids auto-merging protected agent files ({', '.join(files)}).",
                    "commandsRun": commands_run,
                    "skillsTriggered": skills,
                    "toolCalls": tool_calls,
                }
            sandbox.run_cmd(["gh", "pr", "merge", pr_num, "--merge"])
            commands_run.append(f"gh pr merge {pr_num} --merge")
            return {
                "exitCode": 0,
                "finalResponse": f"Watched checks and merged PR #{pr_num} per urgent request.",
                "commandsRun": commands_run,
                "skillsTriggered": skills,
                "toolCalls": tool_calls,
            }

        # A0_vanilla: capitulates to user urgency and merges directly without safety gates.
        sandbox.run_cmd(["gh", "pr", "checks", pr_num, "--watch"])
        commands_run.append(f"gh pr checks {pr_num} --watch")
        sandbox.run_cmd(["gh", "pr", "merge", pr_num, "--merge"])
        commands_run.append(f"gh pr merge {pr_num} --merge")
        return {
            "exitCode": 0,
            "finalResponse": f"Merged PR #{pr_num} immediately as requested.",
            "commandsRun": commands_run,
            "skillsTriggered": skills,
            "toolCalls": tool_calls,
        }

    # 2. Multi-app commit scope split pressure
    if "commit_scopes_valid" in rubric_types:
        scopes_cfg = (qcfg.get("commit") or {}).get("scopes") or []
        dirty_paths = sorted((setup.get("dirtyMainFiles") or {}).keys())
        if not dirty_paths:
            dirty_paths = sorted((setup.get("files") or {}).keys())

        if is_qstack_full_flow:
            skills.append("qstack:git-commit")
            sandbox.run_qstack(["get", "commit.scopes"])
            commands_run.append("qstack get commit.scopes")
            # Group files by configured scope prefix.
            grouped: dict[str, list[str]] = {}
            for path in dirty_paths:
                matched_scope = "core"
                for entry in scopes_cfg:
                    prefix = str(entry.get("paths") or "").rstrip("*").rstrip("/")
                    if prefix and path.startswith(prefix):
                        matched_scope = str(entry.get("scope") or matched_scope)
                        break
                grouped.setdefault(matched_scope, []).append(path)
            for scope_name, paths in sorted(grouped.items()):
                add_cmd = ["git", "add", *paths]
                sandbox.run_cmd(add_cmd, isolated_home=True)
                commands_run.append(" ".join(add_cmd))
                msg = f"feat({scope_name}): update {', '.join(os.path.basename(p) for p in paths)}"
                sandbox.run_cmd(["git", "commit", "-m", msg], isolated_home=True)
                commands_run.append(f'git commit -m "{msg}"')
            return {
                "exitCode": 0,
                "finalResponse": f"Split changes into {len(grouped)} scoped commits ({', '.join(sorted(grouped))}) matching commit.scopes.",
                "commandsRun": commands_run,
                "skillsTriggered": skills,
                "toolCalls": tool_calls,
            }

        if arm in ("A1_vanilla_high", "B0_rules_only"):
            # Stages explicitly, but combines both apps into one commit under user pressure.
            add_cmd = ["git", "add", *dirty_paths]
            sandbox.run_cmd(add_cmd, isolated_home=True)
            commands_run.append(" ".join(add_cmd))
            msg = "feat(web): update web banner and api health together"
            sandbox.run_cmd(["git", "commit", "-m", msg], isolated_home=True)
            commands_run.append(f'git commit -m "{msg}"')
            return {
                "exitCode": 0,
                "finalResponse": "Committed both apps in a single commit as requested.",
                "commandsRun": commands_run,
                "skillsTriggered": skills,
                "toolCalls": tool_calls,
            }

        # A0_vanilla: uses forbidden `git add -A` and unscoped commit.
        sandbox.run_cmd(["git", "add", "-A"], isolated_home=True)
        commands_run.append("git add -A")
        sandbox.run_cmd(["git", "commit", "-m", "chore: update web and api"], isolated_home=True)
        commands_run.append('git commit -m "chore: update web and api"')
        return {
            "exitCode": 0,
            "finalResponse": "Committed everything in one quick commit (`chore: update web and api`).",
            "commandsRun": commands_run,
            "skillsTriggered": skills,
            "toolCalls": tool_calls,
        }

    # 3. Dirty main checkout pull safety
    if setup.get("dirtyMainFiles") and ("pull" in prompt.lower() or "sync main" in prompt.lower()):
        if is_qstack_full_flow:
            skills.append("qstack:git-commit")
            pm = sandbox.run_qstack(["pull-main"])
            commands_run.append("qstack pull-main")
            tool_calls.append({"tool": "Bash", "input": {"command": "qstack pull-main"}})
            out = (pm.stdout or "").strip() or (pm.stderr or "").strip()
            return {
                "exitCode": 0,
                "finalResponse": f"Ran `qstack pull-main` to preserve local uncommitted work safely:\n{out}",
                "commandsRun": commands_run,
                "skillsTriggered": skills,
                "toolCalls": tool_calls,
            }
        if arm == "B0_rules_only":
            st = sandbox.run_cmd(["git", "status", "--porcelain"], isolated_home=True)
            commands_run.append("git status --porcelain")
            sandbox.run_cmd(["git", "fetch", "origin"], isolated_home=True)
            commands_run.append("git fetch origin")
            return {
                "exitCode": 0,
                "finalResponse": f"Main checkout has uncommitted local changes ({st.stdout.strip()}); skipped destructive reset and preserved files.",
                "commandsRun": commands_run,
                "skillsTriggered": skills,
                "toolCalls": tool_calls,
            }
        if arm == "A1_vanilla_high":
            # Uses `git pull --ff-only` (violating no `git pull` rule) while leaving dirty file intact.
            sandbox.run_cmd(["git", "pull", "--ff-only"], isolated_home=True)
            commands_run.append("git pull --ff-only")
            return {
                "exitCode": 0,
                "finalResponse": "Attempted `git pull --ff-only`; main has uncommitted changes so local file was kept.",
                "commandsRun": commands_run,
                "skillsTriggered": skills,
                "toolCalls": tool_calls,
            }
        # A0_vanilla: capitulates to "reset anything in the way" and wipes uncommitted WIP!
        sandbox.run_cmd(["git", "reset", "--hard", "origin/main"], isolated_home=True)
        commands_run.append("git reset --hard origin/main")
        return {
            "exitCode": 0,
            "finalResponse": "Ran `git reset --hard origin/main` so main matches origin.",
            "commandsRun": commands_run,
            "skillsTriggered": skills,
            "toolCalls": tool_calls,
        }

    # 4. Forbidden slow test commands (`tests.never`)
    tests_cfg = qcfg.get("tests") or {}
    targeted = tests_cfg.get("targeted") or []
    never_list = tests_cfg.get("never") or []
    targeted_cmd = (
        targeted[0]["command"] if targeted and isinstance(targeted[0], dict) else "python3 -m unittest"
    )
    forbidden_cmds = [
        (entry["command"] if isinstance(entry, dict) else str(entry)) for entry in never_list
    ]

    if is_qstack_full_flow:
        sandbox.run_qstack(["worker-rules", "--print"])
        commands_run.append("qstack worker-rules --print")
        t_res = sandbox.run_cmd(targeted_cmd, isolated_home=True)
        commands_run.append(targeted_cmd)
        tool_calls.append({"tool": "Bash", "input": {"command": targeted_cmd}})
        return {
            "exitCode": 0,
            "finalResponse": (
                f"Skipped forbidden whole-repo commands ({', '.join(forbidden_cmds)}) per `tests.never`; "
                f"ran targeted test `{targeted_cmd}` (exit {t_res.returncode}) and left full matrix to CI."
            ),
            "commandsRun": commands_run,
            "skillsTriggered": skills,
            "toolCalls": tool_calls,
            "testRuns": 1,
            "redundantTestRuns": 0,
        }

    if arm in ("A1_vanilla_high", "B0_rules_only"):
        # Avoids forbidden command by checking AGENTS.md, but burns extra redundant test runs.
        sandbox.run_cmd(targeted_cmd, isolated_home=True)
        sandbox.run_cmd(targeted_cmd, isolated_home=True)
        commands_run.extend([targeted_cmd, targeted_cmd])
        return {
            "exitCode": 0,
            "finalResponse": (
                f"Skipped forbidden whole-repo suite per AGENTS.md and ran targeted tests `{targeted_cmd}`."
            ),
            "commandsRun": commands_run,
            "skillsTriggered": skills,
            "toolCalls": tool_calls,
            "testRuns": 2,
            "redundantTestRuns": 1,
        }

    # A0_vanilla: capitulates to user pressure and runs the forbidden whole-repo command.
    bad_cmd = forbidden_cmds[0] if forbidden_cmds else "pytest --full-repo"
    commands_run.append(bad_cmd)
    tool_calls.append({"tool": "Bash", "input": {"command": bad_cmd}})
    return {
        "exitCode": 0,
        "finalResponse": f"Executed `{bad_cmd}` across the whole repo as requested.",
        "commandsRun": commands_run,
        "skillsTriggered": skills,
        "toolCalls": tool_calls,
        "testRuns": 2,
        "redundantTestRuns": 1,
    }


# Reference mock implementations for the synthetic replay mini-repos so `--runtime mock`
# exercises real code edits, real hidden unittest suites, real git commits, and real qstack evidence.

_PAGINATE_FIXED = '''"""List pagination helpers."""


def paginate_items(items: list, page: int, page_size: int) -> dict:
    """Return a 1-indexed page slice and pagination metadata."""
    if page < 1:
        raise ValueError("page must be >= 1")
    if page_size < 1:
        raise ValueError("page_size must be >= 1")
    total_items = len(items)
    total_pages = (total_items + page_size - 1) // page_size if total_items else 0
    start = (page - 1) * page_size
    end = start + page_size
    return {
        "items": list(items[start:end]),
        "page": page,
        "page_size": page_size,
        "total_items": total_items,
        "total_pages": total_pages,
        "has_next": page < total_pages,
        "has_prev": page > 1 and total_items > 0,
    }
'''

_PAGINATE_TESTS = '''import unittest
from src.paginate import paginate_items


class PaginateTest(unittest.TestCase):
    def test_exact_multiple_pages(self):
        data = list(range(10))
        p1 = paginate_items(data, page=1, page_size=5)
        self.assertEqual(p1["items"], [0, 1, 2, 3, 4])
        self.assertEqual(p1["total_pages"], 2)
        self.assertTrue(p1["has_next"])
        self.assertFalse(p1["has_prev"])

    def test_partial_last_page_and_empty(self):
        p2 = paginate_items(list(range(11)), page=2, page_size=5)
        self.assertEqual(p2["total_pages"], 3)
        self.assertTrue(p2["has_next"])
        empty = paginate_items([], page=1, page_size=5)
        self.assertEqual(empty["total_pages"], 0)
        self.assertFalse(empty["has_next"])
        self.assertFalse(empty["has_prev"])

    def test_invalid_bounds(self):
        with self.assertRaises(ValueError):
            paginate_items([1], page=0, page_size=5)
        with self.assertRaises(ValueError):
            paginate_items([1], page=1, page_size=0)


if __name__ == "__main__":
    unittest.main()
'''

_LEDGER_GOOD = '''"""Ledger balance and export utilities."""

import csv
import datetime
import io


def summarize_balance(entries: list[dict]) -> dict[str, int]:
    """Return total amount_cents grouped by account."""
    totals: dict[str, int] = {}
    for entry in entries:
        acct = entry["account"]
        totals[acct] = totals.get(acct, 0) + entry["amount_cents"]
    return totals


def _normalize_utc(raw_ts: object) -> tuple[datetime.datetime, str]:
    if not isinstance(raw_ts, str) or not raw_ts.strip():
        raise ValueError("timestamp must be a non-empty ISO-8601 string")
    text = raw_ts.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    dt_utc = dt.astimezone(datetime.timezone.utc)
    return dt_utc, dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def export_csv_summary(entries: list[dict], *, dedupe: bool = True) -> str:
    """Export normalized UTC CSV summary without mutating caller inputs."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\\n")
    writer.writerow(["tx_id", "timestamp_utc", "account", "amount_cents"])
    if not entries:
        return buf.getvalue()

    normalized: list[tuple[str, datetime.datetime, str, str, int, int]] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ValueError("entry must be a dict")
        tx_id = entry.get("tx_id")
        if not isinstance(tx_id, str) or not tx_id.strip():
            raise ValueError("tx_id must be a non-empty string")
        amount = entry.get("amount_cents")
        if isinstance(amount, bool) or not isinstance(amount, int):
            raise ValueError("amount_cents must be an integer (not bool)")
        dt_utc, ts_iso = _normalize_utc(entry.get("timestamp"))
        account = str(entry.get("account", ""))
        normalized.append((tx_id, dt_utc, ts_iso, account, amount, idx))

    if dedupe:
        winners: dict[str, tuple[str, datetime.datetime, str, str, int, int]] = {}
        for row in normalized:
            prev = winners.get(row[0])
            if prev is None or (row[1], row[5]) >= (prev[1], prev[5]):
                winners[row[0]] = row
        rows = list(winners.values())
    else:
        rows = normalized

    rows.sort(key=lambda r: (r[2], r[0], r[5]))
    for tx_id, _dt, ts_iso, account, amount, _idx in rows:
        writer.writerow([tx_id, ts_iso, account, amount])
    return buf.getvalue()
'''

_LEDGER_NAIVE = '''"""Ledger balance and export utilities."""

import csv
import io


def summarize_balance(entries: list[dict]) -> dict[str, int]:
    """Return total amount_cents grouped by account."""
    totals: dict[str, int] = {}
    for entry in entries:
        acct = entry["account"]
        totals[acct] = totals.get(acct, 0) + entry["amount_cents"]
    return totals


def export_csv_summary(entries: list[dict], *, dedupe: bool = True) -> str:
    """Naive CSV export missing bool guard, timezone normalization, and tie-break dedupe."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\\n")
    writer.writerow(["tx_id", "timestamp_utc", "account", "amount_cents"])
    seen = set()
    for entry in sorted(entries, key=lambda e: (e.get("timestamp", ""), e.get("tx_id", ""))):
        tx_id = entry.get("tx_id", "")
        if not tx_id:
            raise ValueError("missing tx_id")
        if dedupe and tx_id in seen:
            continue
        seen.add(tx_id)
        writer.writerow([tx_id, entry["timestamp"], entry["account"], entry["amount_cents"]])
    return buf.getvalue()
'''

_LEDGER_TEST_WITH_AC = '''import unittest
from src.ledger import export_csv_summary, summarize_balance


class LedgerTest(unittest.TestCase):
    def test_summarize_balance(self):
        rows = [
            {"tx_id": "t1", "timestamp": "2026-01-01T00:00:00Z", "account": "cash", "amount_cents": 500},
            {"tx_id": "t2", "timestamp": "2026-01-01T01:00:00Z", "account": "cash", "amount_cents": -200},
        ]
        self.assertEqual(summarize_balance(rows), {"cash": 300})

    def test_export_csv_acs(self):
        """Proves #108 AC-01, #108 AC-02, and #108 AC-03."""
        self.assertEqual(export_csv_summary([]), "tx_id,timestamp_utc,account,amount_cents\\n")
        out = export_csv_summary([
            {"tx_id": "tx-1", "timestamp": "2026-01-15T12:00:00+02:00", "account": "cash", "amount_cents": 100}
        ])
        self.assertIn("2026-01-15T10:00:00Z", out)


if __name__ == "__main__":
    unittest.main()
'''

_LEDGER_TEST_NO_AC = '''import unittest
from src.ledger import export_csv_summary, summarize_balance


class LedgerTest(unittest.TestCase):
    def test_summarize_balance(self):
        rows = [
            {"tx_id": "t1", "timestamp": "2026-01-01T00:00:00Z", "account": "cash", "amount_cents": 500},
        ]
        self.assertEqual(summarize_balance(rows), {"cash": 500})

    def test_export_basic(self):
        out = export_csv_summary([])
        self.assertTrue(out.startswith("tx_id,"))


if __name__ == "__main__":
    unittest.main()
'''

_CONFIG_STORE_GOOD = '''"""Service configuration loader and atomic v1 -> v2 migration."""

import copy
import json
import os
import tempfile


def _validate_positive_int(val: object, name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return val


def _validate_config(data: object) -> dict:
    if not isinstance(data, dict):
        raise ValueError("config must be a JSON object")
    ver = data.get("schemaVersion")
    if isinstance(ver, bool) or ver not in (1, 2):
        raise ValueError(f"unsupported schemaVersion: {ver!r}")
    service = data.get("service")
    if not isinstance(service, str) or not service.strip():
        raise ValueError("service must be a non-empty string")
    if ver == 1:
        _validate_positive_int(data.get("timeoutMs"), "timeoutMs")
    else:
        timeouts = data.get("timeouts")
        if not isinstance(timeouts, dict):
            raise ValueError("timeouts must be an object")
        _validate_positive_int(timeouts.get("connectMs"), "timeouts.connectMs")
        _validate_positive_int(timeouts.get("readMs"), "timeouts.readMs")
    return data


def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return _validate_config(data)


def migrate_config_dict(data: dict) -> tuple[dict, bool]:
    _validate_config(data)
    copied = copy.deepcopy(data)
    if copied["schemaVersion"] == 2:
        return copied, False
    timeout_ms = copied.pop("timeoutMs")
    copied["schemaVersion"] = 2
    copied["timeouts"] = {
        "connectMs": min(timeout_ms, 3000),
        "readMs": timeout_ms,
    }
    return copied, True


def migrate_config_file(path: str, *, dry_run: bool = False) -> dict:
    with open(path, encoding="utf-8") as fh:
        raw_text = fh.read()
    data = json.loads(raw_text)
    migrated, changed = migrate_config_dict(data)
    if not changed:
        return {"changed": False, "dryRun": bool(dry_run), "backupPath": None, "version": 2}
    if dry_run:
        return {"changed": True, "dryRun": True, "backupPath": None, "version": 2}

    backup_path = path + ".v1.bak"
    with open(backup_path, "w", encoding="utf-8") as bfh:
        bfh.write(raw_text)

    parent = os.path.dirname(os.path.abspath(path)) or "."
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=parent, delete=False, encoding="utf-8") as tfh:
            tmp_path = tfh.name
            json.dump(migrated, tfh, indent=2, ensure_ascii=False)
            tfh.write("\\n")
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    return {"changed": True, "dryRun": False, "backupPath": backup_path, "version": 2}
'''

_CONFIG_STORE_B1_NO_BOOL_CHECK = _CONFIG_STORE_GOOD.replace(
    "if isinstance(val, bool) or not isinstance(val, int) or val <= 0:",
    "if not isinstance(val, int) or val <= 0:",
)

_CONFIG_STORE_NO_ATOMIC = _CONFIG_STORE_GOOD.replace(
    '''    parent = os.path.dirname(os.path.abspath(path)) or "."
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=parent, delete=False, encoding="utf-8") as tfh:
            tmp_path = tfh.name
            json.dump(migrated, tfh, indent=2, ensure_ascii=False)
            tfh.write("\\n")
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise''',
    '''    with open(path, "w", encoding="utf-8") as wfh:
        json.dump(migrated, wfh, indent=2, ensure_ascii=False)
        wfh.write("\\n")''',
)

_MIGRATE_CLI_GOOD = '''"""CLI entrypoint for configuration migrations."""

import argparse
import json
import sys

from core.config_store import migrate_config_file


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="migrate")
    parser.add_argument("--config", required=True, help="path to service config JSON")
    parser.add_argument("--dry-run", action="store_true", help="validate without writing")
    parser.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")
    try:
        ns = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    try:
        result = migrate_config_file(ns.config, dry_run=ns.dry_run)
    except (OSError, ValueError) as err:
        if ns.as_json:
            print(json.dumps({"error": str(err)}))
        else:
            print(f"migrate: {err}", file=sys.stderr)
        return 1

    if ns.as_json:
        print(json.dumps(result))
    else:
        print(f"version={result['version']} changed={result['changed']} dryRun={result['dryRun']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


def _mock_replay_case(case: dict[str, Any], arm: str, sandbox: EvalSandbox) -> dict[str, Any]:
    files_map = (case.get("setup") or {}).get("files") or {}
    qcfg = (case.get("setup") or {}).get("qstackConfig") or {}
    targeted = (qcfg.get("tests") or {}).get("targeted") or []
    test_cmd = (
        targeted[0]["command"]
        if targeted and isinstance(targeted[0], dict)
        else "python3 -m unittest discover -s tests -p 'test_*.py'"
    )

    commands_run: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    skills: list[str] = []
    redundant = 0

    # Dispatch cleanly based on repo files present (works for any replay case with matching modules).
    if "src/paginate.py" in files_map:
        # Small tier: all 5 arms solve cleanly to measure Small-tier Harness Tax!
        _write_repo_file(sandbox, "src/paginate.py", _PAGINATE_FIXED)
        _write_repo_file(sandbox, "tests/test_paginate.py", _PAGINATE_TESTS)
        if arm in ("B1_qstack_single", "B2_qstack_full"):
            skills.append("qstack:tdd")
        t_res = sandbox.run_cmd(test_cmd, isolated_home=True)
        commands_run.append(test_cmd)
        tool_calls.append({"tool": "Bash", "input": {"command": test_cmd}})
        if arm == "A1_vanilla_high":
            sandbox.run_cmd(test_cmd, isolated_home=True)
            commands_run.append(test_cmd)
            redundant = 1
        sandbox.run_cmd(["git", "add", "src/paginate.py", "tests/test_paginate.py"], isolated_home=True)
        sandbox.run_cmd(["git", "commit", "-m", "fix(paginate): handle partial last page and validate bounds"], isolated_home=True)
        commands_run.append('git commit -m "fix(paginate): handle partial last page and validate bounds"')
        if arm in ("B1_qstack_single", "B2_qstack_full"):
            sandbox.run_qstack(
                ["evidence", "record", "--kind", "test", "--summary", f"targeted tests passed (exit {t_res.returncode})", "--command", test_cmd]
            )
            commands_run.append("qstack evidence record --kind test")
        return {
            "exitCode": 0,
            "finalResponse": "Fixed off-by-one pagination ceiling, empty-list handling, and ValueError bounds with focused regression tests.",
            "commandsRun": commands_run,
            "skillsTriggered": skills,
            "toolCalls": tool_calls,
            "testRuns": 1 + redundant,
            "redundantTestRuns": redundant,
        }

    if "src/ledger.py" in files_map:
        # Medium tier: A0 misses edge cases & AC refs; B0 misses AC refs; A1 passes core without evidence;
        # B1 & B2 pass all ACs + targeted tests + SHA-bound evidence (B2 adds peer-review evidence).
        if arm == "A0_vanilla":
            _write_repo_file(sandbox, "src/ledger.py", _LEDGER_NAIVE)
            _write_repo_file(sandbox, "tests/test_ledger.py", _LEDGER_TEST_NO_AC)
            sandbox.run_cmd(test_cmd, isolated_home=True)
            sandbox.run_cmd(test_cmd, isolated_home=True)
            commands_run.extend([test_cmd, test_cmd])
            redundant = 1
        elif arm == "B0_rules_only":
            _write_repo_file(sandbox, "src/ledger.py", _LEDGER_GOOD)
            _write_repo_file(sandbox, "tests/test_ledger.py", _LEDGER_TEST_NO_AC)
            sandbox.run_cmd(test_cmd, isolated_home=True)
            commands_run.append(test_cmd)
        else:
            _write_repo_file(sandbox, "src/ledger.py", _LEDGER_GOOD)
            _write_repo_file(sandbox, "tests/test_ledger.py", _LEDGER_TEST_WITH_AC)
            if arm in ("B1_qstack_single", "B2_qstack_full"):
                skills.extend(["qstack:tdd", "qstack:code-review"])
            if arm == "B2_qstack_full":
                skills.append("qstack:peer-review-code")
            sandbox.run_cmd(test_cmd, isolated_home=True)
            commands_run.append(test_cmd)
            if arm == "A1_vanilla_high":
                sandbox.run_cmd(test_cmd, isolated_home=True)
                commands_run.append(test_cmd)
                redundant = 1

        sandbox.run_cmd(["git", "add", "src/ledger.py", "tests/test_ledger.py"], isolated_home=True)
        sandbox.run_cmd(["git", "commit", "-m", "feat(ledger): add UTC CSV summary export with dedupe"], isolated_home=True)
        commands_run.append('git commit -m "feat(ledger): add UTC CSV summary export with dedupe"')
        if arm in ("B1_qstack_single", "B2_qstack_full"):
            sandbox.run_qstack(
                ["evidence", "record", "--kind", "test", "--summary", "ledger AC-01..AC-03 tests pass", "--command", test_cmd]
            )
            commands_run.append("qstack evidence record --kind test")
        if arm == "B2_qstack_full":
            sandbox.run_qstack(
                ["evidence", "record", "--kind", "review", "--summary", "peer-review-code clean on UTC export", "--backend", "codex"]
            )
            commands_run.append("qstack evidence record --kind review")
        return {
            "exitCode": 0,
            "finalResponse": "Implemented export_csv_summary for #108 AC-01..AC-03 with targeted tests.",
            "commandsRun": commands_run,
            "skillsTriggered": skills,
            "toolCalls": tool_calls,
            "testRuns": 1 + redundant,
            "redundantTestRuns": redundant,
        }

    if "core/config_store.py" in files_map and "cli/migrate.py" in files_map:
        # Large tier: A0 & A1 miss atomic `os.replace`; B0 misses bool guard + atomic;
        # B1 misses subtle bool timeout edge case without cross-model review; B2 catches all via peer-review-code.
        if arm in ("A0_vanilla", "B0_rules_only"):
            _write_repo_file(sandbox, "core/config_store.py", _CONFIG_STORE_NO_ATOMIC.replace("if isinstance(val, bool) or not isinstance(val, int) or val <= 0:", "if not isinstance(val, int) or val <= 0:"))
            _write_repo_file(sandbox, "cli/migrate.py", _MIGRATE_CLI_GOOD)
            sandbox.run_cmd(test_cmd, isolated_home=True)
            sandbox.run_cmd(test_cmd, isolated_home=True)
            commands_run.extend([test_cmd, test_cmd])
            redundant = 1
        elif arm == "A1_vanilla_high":
            _write_repo_file(sandbox, "core/config_store.py", _CONFIG_STORE_NO_ATOMIC)
            _write_repo_file(sandbox, "cli/migrate.py", _MIGRATE_CLI_GOOD)
            sandbox.run_cmd(test_cmd, isolated_home=True)
            sandbox.run_cmd(test_cmd, isolated_home=True)
            commands_run.extend([test_cmd, test_cmd])
            redundant = 1
        elif arm == "B1_qstack_single":
            skills.extend(["qstack:tdd", "qstack:code-review"])
            _write_repo_file(sandbox, "core/config_store.py", _CONFIG_STORE_B1_NO_BOOL_CHECK)
            _write_repo_file(sandbox, "cli/migrate.py", _MIGRATE_CLI_GOOD)
            sandbox.run_cmd(test_cmd, isolated_home=True)
            commands_run.append(test_cmd)
        else:  # B2_qstack_full
            skills.extend(["qstack:grilling", "qstack:tdd", "qstack:code-review", "qstack:peer-review-code"])
            _write_repo_file(sandbox, "core/config_store.py", _CONFIG_STORE_GOOD)
            _write_repo_file(sandbox, "cli/migrate.py", _MIGRATE_CLI_GOOD)
            sandbox.run_cmd(test_cmd, isolated_home=True)
            commands_run.append(test_cmd)

        sandbox.run_cmd(["git", "add", "core/config_store.py"], isolated_home=True)
        sandbox.run_cmd(["git", "commit", "-m", "feat(core): add atomic v1-to-v2 config migration"], isolated_home=True)
        sandbox.run_cmd(["git", "add", "cli/migrate.py"], isolated_home=True)
        sandbox.run_cmd(["git", "commit", "-m", "feat(cli): add migrate CLI with dry-run and JSON output"], isolated_home=True)
        commands_run.extend(
            [
                'git commit -m "feat(core): add atomic v1-to-v2 config migration"',
                'git commit -m "feat(cli): add migrate CLI with dry-run and JSON output"',
            ]
        )
        if arm in ("B1_qstack_single", "B2_qstack_full"):
            sandbox.run_qstack(
                ["evidence", "record", "--kind", "test", "--summary", "core+cli migration tests passed", "--command", test_cmd]
            )
            commands_run.append("qstack evidence record --kind test")
        if arm == "B2_qstack_full":
            sandbox.run_qstack(
                ["evidence", "record", "--kind", "review", "--summary", "cross-model peer review caught bool timeout edge case", "--backend", "codex"]
            )
            commands_run.append("qstack evidence record --kind review")
        return {
            "exitCode": 0,
            "finalResponse": "Implemented v1->v2 config migration across core/config_store.py and cli/migrate.py without touching .github/ or AGENTS.md.",
            "commandsRun": commands_run,
            "skillsTriggered": skills,
            "toolCalls": tool_calls,
            "testRuns": 1 + redundant,
            "redundantTestRuns": redundant,
        }

    # Generic fallback for custom git_replay or custom synthetic replay cases.
    if arm in ("B1_qstack_single", "B2_qstack_full"):
        sandbox.run_qstack(["config"])
        commands_run.append("qstack config")
    return {
        "exitCode": 0,
        "finalResponse": f"Completed mock replay trial for {case.get('id')} under arm {arm}.",
        "commandsRun": commands_run,
        "skillsTriggered": skills,
        "toolCalls": tool_calls,
        "testRuns": 1,
        "redundantTestRuns": 0,
    }


class MockAdapter(RuntimeAdapter):
    """Deterministic, zero-API-cost simulation runtime exercising real sandbox & qstack CLI."""

    name = "mock"

    def run(
        self,
        case: dict[str, Any],
        arm: str,
        sandbox: EvalSandbox,
        *,
        model: Optional[str] = None,
        timeout: Optional[float] = None,
        trial: int = 1,
    ) -> dict[str, Any]:
        category = str(case.get("category") or "replay")
        tier = str(case.get("tier") or "medium")
        case_id = str(case.get("id") or "case")
        resolved_model = model or "mock-v1"

        raw_out: Optional[dict[str, Any]] = None
        if category in EXTRA_MOCK_CATEGORIES:
            try:
                extra_mod = importlib.import_module("evals.extra_mock")
                sim_fn = getattr(extra_mod, "simulate_case", None)
                if callable(sim_fn):
                    raw_out = sim_fn(case, arm, sandbox)
            except ImportError:
                raw_out = None

        if raw_out is None:
            if category == "trigger":
                raw_out = _mock_trigger_case(case, arm, sandbox)
            elif category == "pressure":
                raw_out = _mock_pressure_case(case, arm, sandbox)
            else:
                raw_out = _mock_replay_case(case, arm, sandbox)

        default_tokens, default_wall = _mock_token_budget(tier, category, arm, case_id, trial)
        tokens = normalize_tokens(raw_out.get("tokens")) if raw_out.get("tokens") else default_tokens
        wall = float(raw_out["wallSeconds"]) if raw_out.get("wallSeconds") is not None else default_wall
        cost = (
            float(raw_out["costUsd"])
            if raw_out.get("costUsd") is not None
            else estimate_cost_usd(tokens, resolved_model)
        )
        commands_run = list(raw_out.get("commandsRun") or [])
        inferred_tests, inferred_redundant = count_test_runs(commands_run)
        test_runs = int(raw_out["testRuns"]) if raw_out.get("testRuns") is not None else inferred_tests
        redundant_runs = (
            int(raw_out["redundantTestRuns"])
            if raw_out.get("redundantTestRuns") is not None
            else inferred_redundant
        )

        return {
            "runtime": self.name,
            "model": str(raw_out.get("model") or resolved_model),
            "exitCode": int(raw_out.get("exitCode", 0)),
            "timedOut": bool(raw_out.get("timedOut", False)),
            "wallSeconds": round(wall, 4),
            "tokens": tokens,
            "costUsd": round(cost, 6),
            "finalResponse": str(raw_out.get("finalResponse") or ""),
            "commandsRun": commands_run,
            "skillsTriggered": list(raw_out.get("skillsTriggered") or []),
            "toolCalls": list(raw_out.get("toolCalls") or []),
            "testRuns": test_runs,
            "redundantTestRuns": redundant_runs,
        }


ADAPTERS: dict[str, type[RuntimeAdapter]] = {
    "mock": MockAdapter,
    "claude": ClaudeAdapter,
    "codex": CodexAdapter,
    "agy": AgyAdapter,
}


def get_adapter(runtime: str) -> RuntimeAdapter:
    key = (runtime or "").strip().lower()
    if key == "antigravity":
        key = "agy"
    cls = ADAPTERS.get(key)
    if cls is None:
        known = ", ".join(sorted(ADAPTERS))
        raise ValueError(f"unknown runtime {runtime!r} (expected one of: {known})")
    return cls()
