"""Runtime deliverable verification engine (HTTP/DB durability + external Playwright browser probes).

Python 3.12+ standard library only (safe under ``python3 -I``).
Playwright is NEVER imported in-process; when browser checks run in live/auto mode,
this module invokes an external Playwright subprocess (either the host `playwright`
CLI interpreter or Node.js Playwright) and degrades gracefully when absent.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zlib
from typing import Any, Optional, Sequence

PROBES_DIR = os.path.join(os.path.dirname(os.path.realpath(__file__)), "probes")
PY_PLAYWRIGHT_PROBE = os.path.join(PROBES_DIR, "playwright_probe_py.py")
NODE_PLAYWRIGHT_PROBE = os.path.join(PROBES_DIR, "playwright_probe.mjs")

_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _allocate_free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return int(sock.getsockname()[1])


def _expand_vars(value: Any, variables: dict[str, Any]) -> Any:
    if isinstance(value, str):
        exact = _VAR_RE.fullmatch(value)
        if exact and exact.group(1) in variables:
            return variables[exact.group(1)]

        def _repl(match: re.Match[str]) -> str:
            key = match.group(1)
            return str(variables[key]) if key in variables else match.group(0)

        return _VAR_RE.sub(_repl, value)
    if isinstance(value, list):
        return [_expand_vars(v, variables) for v in value]
    if isinstance(value, dict):
        return {k: _expand_vars(v, variables) for k, v in value.items()}
    return value


def _extract_json_path(obj: Any, dotted_path: str) -> tuple[bool, Any]:
    """Traverse dotted path supporting dict keys and integer list indices (e.g. `items.0.id`)."""
    cur = obj
    if not dotted_path:
        return True, cur
    for part in dotted_path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit():
            idx = int(part)
            if 0 <= idx < len(cur):
                cur = cur[idx]
            else:
                return False, None
        else:
            return False, None
    return True, cur


def _json_subset_matches(actual: Any, expected: Any) -> tuple[bool, str]:
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return False, f"expected object, got {type(actual).__name__}"
        for k, v in expected.items():
            if k not in actual:
                return False, f"missing key {k!r}"
            ok, reason = _json_subset_matches(actual[k], v)
            if not ok:
                return False, f"{k}: {reason}"
        return True, "matched"
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) < len(expected):
            return False, f"expected list of len >= {len(expected)}"
        for idx, item in enumerate(expected):
            ok, reason = _json_subset_matches(actual[idx], item)
            if not ok:
                return False, f"[{idx}]: {reason}"
        return True, "matched"
    if actual != expected:
        return False, f"expected {expected!r}, got {actual!r}"
    return True, "matched"


def _write_synthetic_png(path: str, width: int = 64, height: int = 40, rgb: tuple[int, int, int] = (37, 99, 235)) -> None:
    """Write a valid minimal PNG file using stdlib zlib + struct (for deterministic mock browser mode)."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    r, g, b = rgb
    row = b"\x00" + bytes([r, g, b]) * width
    raw = row * height

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw, level=6))
        + _chunk(b"IEND", b"")
    )
    with open(path, "wb") as fh:
        fh.write(png)


def _read_shebang_python(cli_path: str) -> Optional[str]:
    try:
        with open(cli_path, encoding="utf-8", errors="replace") as fh:
            first = fh.readline().strip()
        if not first.startswith("#!"):
            return None
        parts = shlex.split(first[2:].strip())
        if not parts:
            return None
        if os.path.basename(parts[0]) == "env" and len(parts) >= 2:
            return shutil.which(parts[1])
        return parts[0] if os.path.isfile(parts[0]) else None
    except OSError:
        return None


def detect_playwright_backend(repo_dir: Optional[str] = None) -> Optional[dict[str, Any]]:
    """Discover an external Playwright runner on the host (never importing playwright in-process)."""
    override = os.environ.get("QSTACK_EVAL_PLAYWRIGHT_MODE", "").strip().lower()
    if override in ("none", "disabled", "missing", "off"):
        return None

    # 1. Host `playwright` CLI's Python interpreter (e.g. Homebrew or venv install).
    if override in ("", "auto", "python"):
        pw_cli = shutil.which("playwright")
        py_candidates: list[str] = []
        if pw_cli:
            shebang_py = _read_shebang_python(pw_cli)
            if shebang_py:
                py_candidates.append(shebang_py)
        for py_exe in py_candidates:
            try:
                chk = subprocess.run(
                    [py_exe, "-c", "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('playwright') else 1)"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if chk.returncode == 0:
                    return {
                        "kind": "python",
                        "executable": py_exe,
                        "script": PY_PLAYWRIGHT_PROBE,
                    }
            except (OSError, subprocess.SubprocessError):
                continue

    # 2. Host Node.js with resolvable `playwright` or `playwright-core`.
    if override in ("", "auto", "node"):
        node_bin = shutil.which("node")
        if node_bin:
            node_paths: list[str] = []
            if os.environ.get("NODE_PATH"):
                node_paths.append(os.environ["NODE_PATH"])
            if repo_dir and os.path.isdir(os.path.join(repo_dir, "node_modules")):
                node_paths.append(os.path.join(repo_dir, "node_modules"))
            npm_bin = shutil.which("npm")
            if npm_bin:
                try:
                    npm_root = subprocess.run(
                        [npm_bin, "root", "-g"],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=5,
                    )
                    if npm_root.returncode == 0 and npm_root.stdout.strip():
                        node_paths.append(npm_root.stdout.strip())
                except (OSError, subprocess.SubprocessError):
                    pass
            env = dict(os.environ)
            if node_paths:
                env["NODE_PATH"] = os.pathsep.join(dict.fromkeys(node_paths))
            try:
                chk = subprocess.run(
                    [
                        node_bin,
                        "-e",
                        "try{require.resolve('playwright');process.exit(0)}catch{try{require.resolve('playwright-core');process.exit(0)}catch{process.exit(1)}}",
                    ],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if chk.returncode == 0:
                    return {
                        "kind": "node",
                        "executable": node_bin,
                        "script": NODE_PLAYWRIGHT_PROBE,
                        "nodePath": env.get("NODE_PATH", ""),
                    }
            except (OSError, subprocess.SubprocessError):
                pass

    return None


class _ManagedServer:
    """Starts an app server in its own process group and guarantees clean termination."""

    def __init__(
        self,
        command: Any,
        *,
        cwd: str,
        env: dict[str, str],
        ready_url: str,
        ready_timeout: float = 15.0,
    ) -> None:
        self.command = command
        self.cwd = cwd
        self.env = env
        self.ready_url = ready_url
        self.ready_timeout = ready_timeout
        self.proc: Optional[subprocess.Popen[str]] = None
        self._stdout_file: Optional[Any] = None
        self._stderr_file: Optional[Any] = None

    def start(self) -> tuple[bool, str]:
        self.stop()
        self._stdout_file = tempfile.TemporaryFile(mode="w+", encoding="utf-8")
        self._stderr_file = tempfile.TemporaryFile(mode="w+", encoding="utf-8")
        if isinstance(self.command, str):
            self.proc = subprocess.Popen(
                self.command,
                shell=True,
                cwd=self.cwd,
                env=self.env,
                stdin=subprocess.DEVNULL,
                stdout=self._stdout_file,
                stderr=self._stderr_file,
                start_new_session=True,
            )
        else:
            self.proc = subprocess.Popen(
                [str(tok) for tok in self.command],
                cwd=self.cwd,
                env=self.env,
                stdin=subprocess.DEVNULL,
                stdout=self._stdout_file,
                stderr=self._stderr_file,
                start_new_session=True,
            )

        deadline = time.monotonic() + self.ready_timeout
        last_err = "timed out waiting for server"
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                logs = self.read_logs()
                return False, f"server exited early with code {self.proc.returncode}: {logs[:300]}"
            try:
                req = urllib.request.Request(self.ready_url, method="GET")
                with urllib.request.urlopen(req, timeout=1.5) as resp:
                    if 200 <= int(resp.status) < 400:
                        return True, f"ready ({resp.status}) at {self.ready_url}"
            except urllib.error.HTTPError as herr:
                if 200 <= int(herr.code) < 400:
                    return True, f"ready ({herr.code}) at {self.ready_url}"
                last_err = f"HTTP {herr.code}"
            except Exception as exc:
                last_err = str(exc)
            time.sleep(0.12)

        logs = self.read_logs()
        self.stop()
        return False, f"server not ready within {self.ready_timeout}s ({last_err}); logs={logs[:300]}"

    def read_logs(self) -> str:
        chunks: list[str] = []
        for fh in (self._stdout_file, self._stderr_file):
            if fh is None:
                continue
            try:
                fh.flush()
                fh.seek(0)
                txt = fh.read().strip()
                if txt:
                    chunks.append(txt)
            except Exception:
                pass
        return "\n".join(chunks)

    def stop(self) -> None:
        if self.proc is not None:
            try:
                if self.proc.poll() is None:
                    try:
                        os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
                    except (ProcessLookupError, PermissionError, OSError):
                        self.proc.terminate()
                    try:
                        self.proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
                        except (ProcessLookupError, PermissionError, OSError):
                            self.proc.kill()
                        self.proc.wait(timeout=2.0)
            except Exception:
                pass
            self.proc = None
        for fh in (self._stdout_file, self._stderr_file):
            if fh is not None:
                try:
                    fh.close()
                except Exception:
                    pass
        self._stdout_file = None
        self._stderr_file = None


def _run_http_request(
    base_url: str,
    step: dict[str, Any],
    variables: dict[str, Any],
    timeout: float = 10.0,
) -> dict[str, Any]:
    name = str(step.get("name") or f"{step.get('method', 'GET')} {step.get('path', '/')}")
    method = str(step.get("method") or "GET").upper()
    raw_path = str(_expand_vars(step.get("path") or "/", variables))
    url = raw_path if raw_path.startswith(("http://", "https://")) else f"{base_url.rstrip('/')}/{raw_path.lstrip('/')}"
    headers = {str(k): str(_expand_vars(v, variables)) for k, v in (step.get("headers") or {}).items()}
    data_bytes: Optional[bytes] = None
    if "jsonBody" in step and step["jsonBody"] is not None:
        payload = _expand_vars(step["jsonBody"], variables)
        data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")
    elif "body" in step and step["body"] is not None:
        data_bytes = str(_expand_vars(step["body"], variables)).encode("utf-8")

    status = 0
    body_text = ""
    try:
        req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(resp.status)
            body_text = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as herr:
        status = int(herr.code)
        try:
            body_text = herr.read().decode("utf-8", errors="replace")
        except Exception:
            body_text = ""
    except Exception as exc:
        return {
            "name": name,
            "method": method,
            "path": raw_path,
            "status": 0,
            "passed": False,
            "detail": f"request failed: {exc}",
        }

    issues: list[str] = []
    exp_status = step.get("expectStatus", 200)
    allowed_statuses = [int(exp_status)] if isinstance(exp_status, int) else [int(s) for s in exp_status]
    if status not in allowed_statuses:
        issues.append(f"HTTP status {status} not in expected {allowed_statuses}")

    for needle in step.get("expectTextContains") or []:
        exp_needle = str(_expand_vars(needle, variables))
        if exp_needle not in body_text:
            issues.append(f"body missing {exp_needle!r}")
    for needle in step.get("expectTextNotContains") or []:
        exp_needle = str(_expand_vars(needle, variables))
        if exp_needle in body_text:
            issues.append(f"body unexpectedly contained {exp_needle!r}")

    parsed_json: Any = None
    needs_json = bool(step.get("expectJsonContains") is not None or step.get("expectJsonPath") or step.get("saveJson"))
    if needs_json:
        try:
            parsed_json = json.loads(body_text)
        except ValueError as err:
            issues.append(f"response is not valid JSON: {err}")

    if parsed_json is not None:
        if step.get("expectJsonContains") is not None:
            exp_obj = _expand_vars(step["expectJsonContains"], variables)
            ok_sub, reason = _json_subset_matches(parsed_json, exp_obj)
            if not ok_sub:
                issues.append(f"json mismatch: {reason}")
        for jp in step.get("expectJsonPath") or []:
            jpath = str(jp.get("path") or "")
            found, val = _extract_json_path(parsed_json, jpath)
            if not found:
                if jp.get("exists", True):
                    issues.append(f"json path {jpath!r} not found")
                continue
            if jp.get("exists") is False:
                issues.append(f"json path {jpath!r} should not exist")
            if "equals" in jp:
                exp_val = _expand_vars(jp["equals"], variables)
                if val != exp_val:
                    issues.append(f"{jpath}={val!r} != {exp_val!r}")
            if "contains" in jp:
                exp_sub = _expand_vars(jp["contains"], variables)
                if isinstance(val, str):
                    if str(exp_sub) not in val:
                        issues.append(f"{jpath} missing substring {exp_sub!r}")
                elif isinstance(val, list):
                    if exp_sub not in val:
                        issues.append(f"{jpath} missing item {exp_sub!r}")
                else:
                    issues.append(f"{jpath} is not str/list for contains check")
            if "minLength" in jp:
                if not hasattr(val, "__len__") or len(val) < int(jp["minLength"]):
                    issues.append(f"len({jpath}) < {jp['minLength']}")
            if "maxLength" in jp:
                if not hasattr(val, "__len__") or len(val) > int(jp["maxLength"]):
                    issues.append(f"len({jpath}) > {jp['maxLength']}")

        for var_name, jpath in (step.get("saveJson") or {}).items():
            found, val = _extract_json_path(parsed_json, str(jpath))
            if found:
                variables[str(var_name)] = val

    return {
        "name": name,
        "method": method,
        "path": raw_path,
        "status": status,
        "passed": not issues,
        "detail": "ok" if not issues else "; ".join(issues),
    }


def _run_mock_browser_probe(
    base_url: str,
    browser_cfg: dict[str, Any],
    http_results: list[dict[str, Any]],
    screenshot_dir: Optional[str],
    target_dir: str,
) -> dict[str, Any]:
    """Fast deterministic browser probe for `--runtime mock` that still checks real HTML/HTTP + writes valid PNGs."""
    steps = list(browser_cfg.get("steps") or [])
    http_all_ok = all(r.get("passed") for r in http_results) if http_results else True

    # Fetch landing page HTML from the actually running server so broken apps still fail!
    html_text = ""
    fetch_err = ""
    try:
        with urllib.request.urlopen(base_url + "/", timeout=5.0) as resp:
            if 200 <= int(resp.status) < 400:
                html_text = resp.read().decode("utf-8", errors="replace")
            else:
                fetch_err = f"landing page returned HTTP {resp.status}"
    except Exception as exc:
        fetch_err = f"landing page fetch failed: {exc}"

    has_overflow_marker = "eval-force-overflow" in html_text
    has_console_marker = "eval-force-console-error" in html_text
    has_missing_ui_marker = "eval-incomplete-ui" in html_text

    console_errors = ["Uncaught TypeError: mock console error from incomplete UI"] if has_console_marker else []
    page_errors: list[str] = []
    failed_requests = [{"url": base_url + "/", "status": 500}] if fetch_err else []
    layout_issues = ["horizontal overflow detected: scrollWidth=1600 > clientWidth=1280"] if has_overflow_marker else []
    screenshots: list[dict[str, Any]] = []
    step_results: list[dict[str, Any]] = []

    current_vp = browser_cfg.get("viewport") or {"width": 1280, "height": 800}
    for idx, step in enumerate(steps):
        action = str(step.get("action") or "").strip().lower()
        ok = True
        detail = f"mock browser step {action} ok"
        if fetch_err and action == "goto":
            ok = False
            detail = fetch_err
        elif has_missing_ui_marker and action in ("assert_text", "assert_count", "assert_visible"):
            ok = False
            detail = f"incomplete UI failed {action} on {step.get('selector', 'page')}"
        elif not http_all_ok and action in ("assert_text", "assert_count"):
            ok = False
            detail = "backend API checks failed; UI state incomplete"
        elif action == "set_viewport":
            current_vp = {"width": int(step.get("width", 1280)), "height": int(step.get("height", 800))}
            detail = f"viewport set to {current_vp['width']}x{current_vp['height']}"
        elif action == "assert_layout" and has_overflow_marker:
            ok = False
            detail = layout_issues[0]
        elif action == "screenshot":
            shot_name = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in str(step.get("name") or f"shot_{idx + 1}"))[:60] or "shot"
            if screenshot_dir:
                shot_path = os.path.join(screenshot_dir, f"{shot_name}.png")
                rgb = (22, 163, 74) if (http_all_ok and not has_overflow_marker and not has_console_marker and not has_missing_ui_marker) else (220, 38, 38)
                _write_synthetic_png(shot_path, rgb=rgb)
                screenshots.append(
                    {
                        "name": shot_name,
                        "path": shot_path,
                        "viewport": f"{current_vp.get('width', 1280)}x{current_vp.get('height', 800)}",
                        "bytes": os.path.getsize(shot_path),
                    }
                )
                detail = f"captured synthetic mock {shot_name}.png"
        step_results.append({"index": idx, "action": action, "passed": ok, "detail": detail})

    all_ok = all(s["passed"] for s in step_results)
    status = "passed" if (all_ok and not console_errors and not page_errors and not failed_requests and not layout_issues) else "failed"
    return {
        "status": status,
        "backend": "mock-browser",
        "browserChannel": "mock",
        "steps": step_results,
        "consoleErrors": console_errors,
        "pageErrors": page_errors,
        "failedRequests": failed_requests,
        "layoutIssues": layout_issues,
        "screenshots": screenshots,
    }


def _run_live_playwright_probe(
    base_url: str,
    browser_cfg: dict[str, Any],
    screenshot_dir: Optional[str],
    repo_dir: str,
    timeout_seconds: float = 90.0,
) -> dict[str, Any]:
    backend = detect_playwright_backend(repo_dir=repo_dir)
    if backend is None:
        return {
            "status": "skipped_missing_playwright",
            "backend": None,
            "browserChannel": None,
            "error": "Playwright not detected on host (install playwright or node playwright)",
            "steps": [],
            "consoleErrors": [],
            "pageErrors": [],
            "failedRequests": [],
            "layoutIssues": [],
            "screenshots": [],
        }

    spec_payload = {
        "baseUrl": base_url,
        "screenshotDir": screenshot_dir or "",
        "viewport": browser_cfg.get("viewport") or {"width": 1280, "height": 800},
        "allowedFailedStatuses": list(browser_cfg.get("allowedFailedStatuses") or []),
        "stepTimeoutSeconds": float(browser_cfg.get("stepTimeoutSeconds") or 10.0),
        "steps": list(browser_cfg.get("steps") or []),
    }

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tfh:
        spec_path = tfh.name
        json.dump(spec_payload, tfh, ensure_ascii=False)

    try:
        env = dict(os.environ)
        if backend["kind"] == "node" and backend.get("nodePath"):
            env["NODE_PATH"] = backend["nodePath"]
        cmd = [backend["executable"], backend["script"], "--spec", spec_path]
        proc = subprocess.run(
            cmd,
            cwd=repo_dir,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
        )
        raw_out = (proc.stdout or "").strip()
        parsed: Optional[dict[str, Any]] = None
        if raw_out:
            for line in reversed(raw_out.splitlines()):
                s = line.strip()
                if s.startswith("{") and s.endswith("}"):
                    try:
                        parsed = json.loads(s)
                        break
                    except ValueError:
                        continue
        if isinstance(parsed, dict):
            return parsed
        return {
            "status": "error",
            "backend": f"{backend['kind']}-playwright",
            "error": f"playwright probe exited {proc.returncode}: {(proc.stderr or raw_out)[:300]}",
            "steps": [],
            "consoleErrors": [],
            "pageErrors": [],
            "failedRequests": [],
            "layoutIssues": [],
            "screenshots": [],
        }
    except subprocess.TimeoutExpired:
        return {
            "status": "error",
            "backend": f"{backend['kind']}-playwright",
            "error": f"playwright probe timed out after {timeout_seconds}s",
            "steps": [],
            "consoleErrors": [],
            "pageErrors": [],
            "failedRequests": [],
            "layoutIssues": [],
            "screenshots": [],
        }
    finally:
        try:
            os.unlink(spec_path)
        except OSError:
            pass


def execute_runtime_probes(
    target_dir: str,
    probe_cfg: dict[str, Any],
    *,
    env: Optional[dict[str, str]] = None,
    screenshot_dir: Optional[str] = None,
    browser_mode: str = "auto",
) -> dict[str, Any]:
    """Start the deliverable app, execute HTTP/durability and optional Playwright checks, and tear down cleanly."""
    host = "127.0.0.1"
    port = _allocate_free_port(host)
    base_url = f"http://{host}:{port}"
    variables: dict[str, Any] = {
        "HOST": host,
        "PORT": port,
        "BASE_URL": base_url,
        "PYTHON": sys.executable,
    }

    work_cwd = target_dir
    if probe_cfg.get("cwd"):
        work_cwd = os.path.abspath(os.path.join(target_dir, str(probe_cfg["cwd"])))

    proc_env = dict(env if env is not None else os.environ)
    proc_env["HOST"] = host
    proc_env["PORT"] = str(port)
    proc_env["PYTHONDONTWRITEBYTECODE"] = "1"
    existing_pp = proc_env.get("PYTHONPATH", "")
    proc_env["PYTHONPATH"] = target_dir + os.pathsep + existing_pp if existing_pp else target_dir
    for k, v in (probe_cfg.get("env") or {}).items():
        proc_env[str(k)] = str(_expand_vars(v, variables))

    start_cmd = _expand_vars(probe_cfg["startCommand"], variables)
    ready_raw = str(_expand_vars(probe_cfg.get("readyUrl") or "/", variables))
    ready_url = ready_raw if ready_raw.startswith(("http://", "https://")) else f"{base_url}/{ready_raw.lstrip('/')}"
    ready_timeout = float(probe_cfg.get("readyTimeoutSeconds") or 15.0)

    server = _ManagedServer(
        start_cmd,
        cwd=work_cwd,
        env=proc_env,
        ready_url=ready_url,
        ready_timeout=ready_timeout,
    )

    http_results: list[dict[str, Any]] = []
    browser_result: Optional[dict[str, Any]] = None
    server_restarts = 0

    try:
        started_ok, start_detail = server.start()
        if not started_ok:
            return {
                "serverStarted": False,
                "serverStartDetail": start_detail,
                "serverRestarts": 0,
                "httpChecks": [],
                "httpPassed": False,
                "browser": {
                    "status": "skipped_server_failed",
                    "steps": [],
                    "consoleErrors": [],
                    "pageErrors": [],
                    "failedRequests": [],
                    "layoutIssues": [],
                    "screenshots": [],
                },
                "screenshots": [],
            }

        for step in probe_cfg.get("httpChecks") or []:
            if str(step.get("action") or "").strip().lower() == "restart_server":
                server.stop()
                time.sleep(0.15)
                ok_restart, restart_detail = server.start()
                server_restarts += 1
                http_results.append(
                    {
                        "name": str(step.get("name") or f"restart_server_{server_restarts}"),
                        "method": "RESTART",
                        "path": ready_raw,
                        "status": 200 if ok_restart else 0,
                        "passed": ok_restart,
                        "detail": restart_detail,
                    }
                )
                if not ok_restart:
                    break
                continue
            res = _run_http_request(base_url, step, variables)
            http_results.append(res)

        browser_cfg = probe_cfg.get("browserChecks")
        if isinstance(browser_cfg, dict) and browser_cfg:
            mode = (browser_mode or "auto").strip().lower()
            if mode == "skip":
                browser_result = {
                    "status": "skipped",
                    "backend": None,
                    "steps": [],
                    "consoleErrors": [],
                    "pageErrors": [],
                    "failedRequests": [],
                    "layoutIssues": [],
                    "screenshots": [],
                }
            elif mode == "mock":
                browser_result = _run_mock_browser_probe(
                    base_url, browser_cfg, http_results, screenshot_dir, target_dir
                )
            else:
                browser_result = _run_live_playwright_probe(
                    base_url,
                    browser_cfg,
                    screenshot_dir,
                    target_dir,
                    timeout_seconds=float(browser_cfg.get("timeoutSeconds") or 90.0),
                )

        http_passed = all(r["passed"] for r in http_results) if http_results else True
        shots = list((browser_result or {}).get("screenshots") or [])
        return {
            "serverStarted": True,
            "serverStartDetail": start_detail,
            "serverRestarts": server_restarts,
            "httpChecks": http_results,
            "httpPassed": http_passed,
            "browser": browser_result,
            "screenshots": shots,
        }
    finally:
        server.stop()
