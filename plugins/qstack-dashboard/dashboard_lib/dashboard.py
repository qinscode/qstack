"""Project-scoped management progress dashboard CLI & local server (`qstack dashboard`).

Subcommands:
  qstack dashboard [serve]  start a local 127.0.0.1 live progress dashboard for this project
  qstack dashboard build    export a self-contained single-file HTML snapshot for this project
  qstack dashboard data     emit the collected project progress snapshot as JSON
"""

import argparse
import errno
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import secrets
import sys
import tempfile
import threading
import urllib.parse
import webbrowser

from lib.board import resolve_repo_slug, update_board_item_fields
from lib.common import parse_positive_int, run_cmd, write_atomic
from lib.config import load_trusted_team_config
from dashboard_lib.dashboard_data import (
    collect_project_snapshot,
    extract_issue_body_sections,
    fetch_single_issue_raw,
    mutate_local_todo,
    patch_cached_gh_issue,
    read_local_doc_preview,
    toggle_local_markdown_checkbox,
    toggle_markdown_checkbox_in_text,
)
from dashboard_lib.dashboard_ui import build_csp_header, render_dashboard_html
from lib.events import emit_event
from lib.task import post_task_note
from lib.worktree import apply_worktree_sweep, scan_worktrees

MAX_POST_BYTES = 65536
SAFE_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.:/\-]{0,63}$")


def _github_writes_allowed(cfg):
    """Return True only when `dashboard.allowGitHubWrites` is explicitly true in trusted team config."""
    if not bool((cfg.data.get("dashboard") or {}).get("allowGitHubWrites", False)):
        return False
    if cfg.checkout and cfg.main_checkout and os.path.realpath(cfg.checkout) != os.path.realpath(cfg.main_checkout):
        try:
            trusted, _ = load_trusted_team_config(cfg, fetch=False)
            return bool((trusted.get("dashboard") or {}).get("allowGitHubWrites", False))
        except RuntimeError:
            return False
    return True


def _validate_labels(raw_labels):
    if not isinstance(raw_labels, list):
        raise ValueError("labels must be a list of strings")
    cleaned = []
    for lb in raw_labels:
        s = str(lb or "").strip()
        if not s:
            continue
        if not SAFE_LABEL_RE.match(s):
            raise ValueError(f"invalid label name: {s!r}")
        if s not in cleaned:
            cleaned.append(s)
    return cleaned


def _toggle_github_issue_checkbox(cfg, repo_slug, issue_num, line_no, expected_text, checked, expected_updated_at=None):
    """Safely toggle a checkbox in a GitHub Issue body with mandatory remote updatedAt CAS & line-drift check."""
    if not expected_updated_at or not str(expected_updated_at).strip():
        raise ValueError("expectedUpdatedAt is required for safe concurrent GitHub checkbox updates")
    view_res = run_cmd([
        "gh", "issue", "view", "--repo", repo_slug, str(issue_num), "--json", "body,updatedAt",
    ], cwd=cfg.cwd)
    if view_res.returncode != 0:
        raise RuntimeError((view_res.stderr or view_res.stdout or f"exit {view_res.returncode}").strip())
    view = json.loads(view_res.stdout or "{}")
    live_updated = str(view.get("updatedAt") or "").strip()
    if not live_updated or str(expected_updated_at).strip() != live_updated:
        raise LookupError("issue was updated remotely (or missing updatedAt) since last sync; refresh before toggling")
    live_body = str(view.get("body") or "")
    new_body, matched_line, matched_text = toggle_markdown_checkbox_in_text(
        live_body, line_no=line_no, expected_text=expected_text, checked=checked,
    )
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".md", delete=False) as tf:
            tf.write(new_body)
            tmp_path = tf.name
        edit_res = run_cmd([
            "gh", "issue", "edit", "--repo", repo_slug, str(issue_num), "--body-file", tmp_path,
        ], cwd=cfg.cwd)
        if edit_res.returncode != 0:
            raise RuntimeError((edit_res.stderr or edit_res.stdout or f"exit {edit_res.returncode}").strip())
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    return {
        "issue": issue_num,
        "line": matched_line,
        "checked": bool(checked),
        "text": matched_text,
    }


def _create_github_issue(cfg, repo_slug, title, body="", labels=None):
    """Create a GitHub issue in `repo_slug` via `gh issue create --body-file`."""
    clean_title = str(title or "").strip()
    if not clean_title:
        raise ValueError("issue title cannot be empty")
    if len(clean_title) > 240:
        clean_title = clean_title[:240]
    clean_labels = _validate_labels(labels or [])
    clean_body = str(body or "")
    if len(clean_body) > 32768:
        clean_body = clean_body[:32768]

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".md", delete=False) as tf:
            tf.write(clean_body)
            tmp_path = tf.name
        argv = [
            "gh", "issue", "create", "--repo", repo_slug,
            "--title", clean_title,
            "--body-file", tmp_path,
        ]
        for lb in clean_labels:
            argv.extend(["--label", lb])
        res = run_cmd(argv, cwd=cfg.cwd)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or f"exit {res.returncode}").strip())
        out_url = (res.stdout or "").strip().splitlines()[-1].strip() if (res.stdout or "").strip() else ""
        m = re.search(r"/issues/(\d+)\b", out_url)
        new_num = int(m.group(1)) if m else None
        return {"number": new_num, "url": out_url, "title": clean_title}
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def resolve_dashboard_output_path(cfg, explicit_out=None, confine_to_repo=False):
    """Resolve the destination path for a static dashboard HTML export."""
    base_root = cfg.main_checkout or cfg.checkout or cfg.cwd
    if explicit_out and str(explicit_out).strip():
        raw = os.path.expanduser(str(explicit_out).strip())
        dest = raw if os.path.isabs(raw) else os.path.abspath(os.path.join(cfg.cwd, raw))
    else:
        rel = (cfg.data.get("dashboard") or {}).get("outputPath") or ".work/dashboard.html"
        if not isinstance(rel, str) or not rel.strip():
            raise ValueError("dashboard.outputPath must be a non-empty relative path")
        rel_clean = rel.strip()
        if os.path.isabs(rel_clean):
            raise ValueError(f"dashboard.outputPath must stay inside the repository (got {rel_clean!r})")
        dest = os.path.normpath(os.path.join(base_root, rel_clean))
        confine_to_repo = True

    if os.path.islink(dest):
        raise ValueError(f"refusing to overwrite symlink output path: {dest}")

    if confine_to_repo and base_root:
        real_root = os.path.realpath(base_root)
        real_parent = os.path.realpath(os.path.dirname(dest))
        if not (real_parent == real_root or real_parent.startswith(real_root + os.sep)):
            raise ValueError(f"dashboard output path escapes repository root: {dest}")
    return dest


def build_static_dashboard(cfg, out_path=None, offline=False, fetch=False, days=None, project_override=None, snapshot=None, confine_to_repo=False):
    """Collect project progress (unless snapshot supplied) and atomically write a single-file HTML."""
    snap = snapshot if snapshot is not None else collect_project_snapshot(
        cfg,
        offline=offline,
        fetch=fetch,
        days=days,
        project_override=project_override,
    )
    dest = resolve_dashboard_output_path(cfg, explicit_out=out_path, confine_to_repo=confine_to_repo)
    html_text = render_dashboard_html(snap, live=False)
    write_atomic(dest, html_text)

    base_root = cfg.main_checkout or cfg.checkout or cfg.cwd
    try:
        rel_path = os.path.relpath(dest, base_root).replace(os.sep, "/") if base_root else dest
    except ValueError:
        rel_path = dest

    emit_event(cfg, "dashboard.build", {
        "output": rel_path,
        "offline": bool(offline),
        "tasks": ((snap.get("summary") or {}).get("tasks") or {}).get("total", 0),
        "specs": ((snap.get("summary") or {}).get("specs") or {}).get("total", 0),
    })
    return {
        "path": dest,
        "relativePath": rel_path,
        "bytes": len(html_text.encode("utf-8")),
        "generatedAt": snap.get("generatedAt"),
        "snapshot": snap,
    }


class DashboardHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address, cfg, initial_snapshot, offline=False, fetch=False, days=None, project_override=None, cached_gh_data=None):
        self.cfg = cfg
        self.offline = bool(offline)
        self.fetch = bool(fetch)
        self.days = days
        self.project_override = project_override
        self.csrf_token = secrets.token_urlsafe(32)
        self.state_lock = threading.Lock()
        self.issue_locks_guard = threading.Lock()
        self.issue_locks = {}
        self.snapshot = initial_snapshot
        self.cached_gh_data = cached_gh_data
        super().__init__(server_address, DashboardRequestHandler)

    def get_issue_lock(self, issue_num):
        with self.issue_locks_guard:
            lk = self.issue_locks.get(issue_num)
            if lk is None:
                lk = threading.Lock()
                self.issue_locks[issue_num] = lk
            return lk

    def allowed_hosts(self):
        port = self.server_address[1]
        return {f"127.0.0.1:{port}", f"localhost:{port}"}

    def allowed_origins(self):
        port = self.server_address[1]
        return {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    def refresh_snapshot(self, offline=None, fetch=None):
        use_offline = self.offline if offline is None else bool(offline)
        use_fetch = self.fetch if fetch is None else bool(fetch)
        gh_box = {}
        fresh = collect_project_snapshot(
            self.cfg,
            offline=use_offline,
            fetch=use_fetch,
            days=self.days,
            project_override=self.project_override,
            gh_out=gh_box,
        )
        with self.state_lock:
            self.snapshot = fresh
            self.cached_gh_data = gh_box.get("data")
        return fresh

    def refresh_local_snapshot(self):
        """Fast refresh of local specs, roadmap, and todos while reusing cached GitHub data."""
        with self.state_lock:
            cached = self.cached_gh_data
        fresh = collect_project_snapshot(
            self.cfg,
            offline=self.offline,
            fetch=False,
            days=self.days,
            project_override=self.project_override,
            cached_gh_data=cached,
        )
        with self.state_lock:
            self.snapshot = fresh
        return fresh

    def refresh_single_issue(self, issue_num):
        """Incrementally refresh one GitHub issue and re-assemble the snapshot without full re-fetch."""
        if self.offline:
            raise ValueError("cannot refresh GitHub issue in offline mode")
        repo_slug = resolve_repo_slug(self.cfg)
        with self.state_lock:
            cached = self.cached_gh_data or {"available": True, "board": None, "issues": [], "prs": [], "wayfinder": {"maps": [], "tickets": []}, "limits": {}}
            board_info = cached.get("board")
        fresh_raw = fetch_single_issue_raw(self.cfg, repo_slug, issue_num, board_info=board_info)
        with self.state_lock:
            base_gh = self.cached_gh_data or cached
            self.cached_gh_data = patch_cached_gh_issue(base_gh, fresh_raw)
        return self.refresh_local_snapshot(), fresh_raw


class DashboardRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if os.environ.get("QSTACK_DASHBOARD_DEBUG") == "1":
            super().log_message(fmt, *args)

    def _send_security_headers(self, csp_value):
        self.send_header("Content-Security-Policy", csp_value)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin-allow-popups")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), geolocation=(), microphone=()")
        self.send_header("Vary", "Sec-Fetch-Dest, Sec-Fetch-Mode, Sec-Fetch-Site")
        self.send_header("Cache-Control", "no-store")

    def _send_json(self, status_code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_security_headers("default-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, status_code, html_text, nonce):
        body = html_text.encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_security_headers(build_csp_header(nonce))
        self.end_headers()
        self.wfile.write(body)

    def _validate_host(self):
        host = (self.headers.get("Host") or "").strip().lower()
        if host and host not in self.server.allowed_hosts():
            self._send_json(403, {"error": "forbidden host"})
            return False
        return True

    def _validate_fetch_metadata(self, allow_navigate=False):
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if not site:
            return True
        if site in ("same-origin", "none"):
            return True
        if allow_navigate and site == "cross-site":
            mode = (self.headers.get("Sec-Fetch-Mode") or "").strip().lower()
            dest = (self.headers.get("Sec-Fetch-Dest") or "").strip().lower()
            if self.command == "GET" and mode == "navigate" and dest not in ("object", "embed"):
                return True
        self._send_json(403, {"error": "forbidden cross-site request"})
        return False

    def _validate_post_auth(self):
        if not self._validate_host():
            return False
        if not self._validate_fetch_metadata(allow_navigate=False):
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if origin and origin not in self.server.allowed_origins():
            self._send_json(403, {"error": "forbidden origin"})
            return False
        provided = (self.headers.get("X-Qstack-Token") or "").strip()
        if not provided or not hmac.compare_digest(provided, self.server.csrf_token):
            self._send_json(403, {"error": "invalid or missing session token"})
            return False
        return True

    def _read_json_body(self):
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            return {}
        try:
            length = int(raw_len)
        except ValueError:
            raise ValueError("invalid Content-Length")
        if length < 0 or length > MAX_POST_BYTES:
            raise ValueError("request body too large")
        if length == 0:
            return {}
        data = self.rfile.read(length).decode("utf-8", errors="replace")
        parsed = json.loads(data)
        if not isinstance(parsed, dict):
            raise ValueError("JSON body must be an object")
        return parsed

    def do_GET(self):
        if not self._validate_host():
            return
        parsed = urllib.parse.urlsplit(self.path)
        route = parsed.path

        if route in ("/", "/index.html"):
            if not self._validate_fetch_metadata(allow_navigate=True):
                return
            nonce = secrets.token_urlsafe(16)
            with self.server.state_lock:
                snap = self.server.snapshot
            html_text = render_dashboard_html(
                snap,
                live=True,
                csrf_token=self.server.csrf_token,
                csp_nonce=nonce,
            )
            self._send_html(200, html_text, nonce)
            return

        if route == "/api/snapshot":
            if not self._validate_fetch_metadata(allow_navigate=False):
                return
            with self.server.state_lock:
                snap = self.server.snapshot
            self._send_json(200, snap)
            return

        if route == "/api/health":
            if not self._validate_fetch_metadata(allow_navigate=False):
                return
            self._send_json(200, {"ok": True})
            return

        if route == "/api/doc":
            if not self._validate_fetch_metadata(allow_navigate=False):
                return
            qs = urllib.parse.parse_qs(parsed.query)
            rel_path = (qs.get("path") or [""])[0]
            try:
                doc = read_local_doc_preview(self.server.cfg, rel_path)
                self._send_json(200, {"ok": True, "doc": doc})
            except PermissionError as err:
                self._send_json(403, {"error": str(err)})
            except FileNotFoundError as err:
                self._send_json(404, {"error": str(err)})
            except (ValueError, OSError) as err:
                self._send_json(400, {"error": str(err)})
            return

        if route == "/api/issue":
            if not self._validate_fetch_metadata(allow_navigate=False):
                return
            qs = urllib.parse.parse_qs(parsed.query)
            raw_num = (qs.get("number") or [""])[0]
            try:
                num = parse_positive_int(raw_num, "number")
                with self.server.state_lock:
                    cached_issues = ((self.server.cached_gh_data or {}).get("issues")) or []
                found = next((x for x in cached_issues if x.get("number") == num), None)
                if found is None:
                    self._send_json(404, {"error": f"issue #{num} not in current snapshot"})
                    return
                body_text = str(found.get("body") or "")
                self._send_json(200, {
                    "ok": True,
                    "issue": {
                        "number": found["number"],
                        "title": found.get("title") or "",
                        "state": found.get("state") or "OPEN",
                        "updatedAt": found.get("updatedAt") or "",
                        "body": body_text[:32768],
                        "truncated": len(body_text) > 32768,
                        "summary": extract_issue_body_sections(body_text),
                    },
                })
            except ValueError as err:
                self._send_json(400, {"error": str(err)})
            return

        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        if not self._validate_post_auth():
            return
        parsed = urllib.parse.urlsplit(self.path)
        route = parsed.path

        try:
            body = self._read_json_body()
        except ValueError as err:
            self._send_json(400, {"error": str(err)})
            return

        if route == "/api/refresh":
            try:
                snap = self.server.refresh_snapshot(
                    offline=body.get("offline") if "offline" in body else None,
                    fetch=body.get("fetch") if "fetch" in body else None,
                )
                self._send_json(200, {"ok": True, "snapshot": snap})
            except Exception as err:
                self._send_json(500, {"error": str(err)})
            return

        if route == "/api/export":
            try:
                with self.server.state_lock:
                    snap = self.server.snapshot
                res = build_static_dashboard(
                    self.server.cfg,
                    out_path=None,
                    offline=self.server.offline,
                    snapshot=snap,
                    confine_to_repo=True,
                )
                self._send_json(200, {
                    "ok": True,
                    "path": res["path"],
                    "relativePath": res["relativePath"],
                    "bytes": res["bytes"],
                    "generatedAt": res["generatedAt"],
                })
            except (ValueError, RuntimeError, OSError) as err:
                self._send_json(400, {"error": str(err)})
            return

        if route == "/api/worktree/sweep":
            try:
                with self.server.state_lock:
                    entries = scan_worktrees(self.server.cfg, fetch=False)
                    applied = apply_worktree_sweep(self.server.cfg, entries)
                snap = self.server.refresh_snapshot()
                self._send_json(200, {"ok": True, "applied": applied, "snapshot": snap})
            except (ValueError, RuntimeError, OSError) as err:
                self._send_json(400, {"error": str(err)})
            return

        if route == "/api/todos":
            try:
                action = str(body.get("action") or "").strip().lower()
                with self.server.state_lock:
                    item, todos_data = mutate_local_todo(self.server.cfg, action, body)
                snap = self.server.refresh_local_snapshot()
                emit_event(self.server.cfg, "dashboard.todo", {
                    "action": action,
                    "open": todos_data.get("open", 0),
                    "total": todos_data.get("total", 0),
                })
                self._send_json(200, {"ok": True, "item": item, "todos": todos_data, "snapshot": snap})
            except KeyError as err:
                self._send_json(404, {"error": str(err)})
            except (ValueError, RuntimeError, OSError) as err:
                self._send_json(400, {"error": str(err)})
            return

        if route == "/api/checkbox/toggle":
            try:
                rel_path = body.get("path")
                line_no = body.get("line")
                expected_text = body.get("expectedText")
                checked = bool(body.get("checked"))
                with self.server.state_lock:
                    result = toggle_local_markdown_checkbox(
                        self.server.cfg,
                        rel_path=rel_path,
                        line_no=line_no,
                        expected_text=expected_text,
                        checked=checked,
                    )
                snap = self.server.refresh_local_snapshot()
                emit_event(self.server.cfg, "dashboard.checkbox", {
                    "path": result["path"],
                    "line": result["line"],
                    "checked": result["checked"],
                })
                self._send_json(200, {"ok": True, "result": result, "snapshot": snap})
            except PermissionError as err:
                self._send_json(403, {"error": str(err)})
            except LookupError as err:
                self._send_json(409, {"error": str(err)})
            except (ValueError, RuntimeError, OSError) as err:
                self._send_json(400, {"error": str(err)})
            return

        if route == "/api/refresh/issue":
            try:
                num = parse_positive_int(body.get("number"), "number")
                snap, _raw = self.server.refresh_single_issue(num)
                self._send_json(200, {"ok": True, "number": num, "snapshot": snap})
            except (ValueError, RuntimeError) as err:
                self._send_json(400, {"error": str(err)})
            return

        if route.startswith("/api/github/"):
            if not _github_writes_allowed(self.server.cfg):
                self._send_json(403, {
                    "error": "GitHub writes are disabled (set dashboard.allowGitHubWrites: true in .claude/qstack.json to enable)"
                })
                return
            if self.server.offline:
                self._send_json(400, {"error": "GitHub actions are unavailable in offline mode"})
                return

        if route == "/api/github/checkbox/toggle":
            try:
                num = parse_positive_int(body.get("number"), "number")
                repo_slug = resolve_repo_slug(self.server.cfg)
                with self.server.get_issue_lock(num):
                    result = _toggle_github_issue_checkbox(
                        self.server.cfg,
                        repo_slug=repo_slug,
                        issue_num=num,
                        line_no=body.get("line"),
                        expected_text=body.get("expectedText"),
                        checked=bool(body.get("checked")),
                        expected_updated_at=body.get("expectedUpdatedAt"),
                    )
                snap, _raw = self.server.refresh_single_issue(num)
                emit_event(self.server.cfg, "dashboard.github_checkbox", {
                    "issue": num,
                    "line": result["line"],
                    "checked": result["checked"],
                })
                self._send_json(200, {"ok": True, "result": result, "snapshot": snap})
            except LookupError as err:
                self._send_json(409, {"error": str(err)})
            except (ValueError, RuntimeError, OSError) as err:
                self._send_json(400, {"error": str(err)})
            return

        if route == "/api/github/board/update":
            try:
                num = parse_positive_int(body.get("number"), "number")
                if not (self.server.cfg.data.get("board") or {}).get("enabled"):
                    raise ValueError("board.enabled is false for this project")
                repo_slug = resolve_repo_slug(self.server.cfg)
                owner = repo_slug.split("/", 1)[0]
                status_val = body.get("status") if "status" in body else None
                sprint_val = body.get("sprint") if "sprint" in body else None
                result = update_board_item_fields(
                    self.server.cfg,
                    repo_slug=repo_slug,
                    owner=owner,
                    issue_num=num,
                    status=status_val,
                    sprint=sprint_val,
                    project_override=self.server.project_override,
                )
                snap, _raw = self.server.refresh_single_issue(num)
                emit_event(self.server.cfg, "dashboard.board_update", {
                    "issue": num,
                    "status": result.get("status"),
                    "sprint": result.get("sprint"),
                })
                self._send_json(200, {"ok": True, "result": result, "snapshot": snap})
            except (ValueError, RuntimeError, OSError) as err:
                self._send_json(400, {"error": str(err)})
            return

        if route == "/api/github/task/note":
            try:
                num = parse_positive_int(body.get("number"), "number")
                msg = str(body.get("message") or "").strip()
                if not msg:
                    raise ValueError("message cannot be empty")
                if len(msg) > 8000:
                    raise ValueError("message exceeds 8000 character limit")
                milestone = bool(body.get("milestone", False))
                repo_slug = resolve_repo_slug(self.server.cfg)
                result = post_task_note(
                    self.server.cfg,
                    {"number": num, "repo": repo_slug},
                    msg,
                    milestone=milestone,
                )
                snap, _raw = self.server.refresh_single_issue(num)
                emit_event(self.server.cfg, "dashboard.task_note", {
                    "issue": num,
                    "kind": result.get("kind"),
                    "updated": bool(result.get("updated")),
                })
                self._send_json(200, {"ok": True, "result": result, "snapshot": snap})
            except (ValueError, RuntimeError, OSError) as err:
                self._send_json(400, {"error": str(err)})
            return

        if route == "/api/github/issue/labels":
            try:
                num = parse_positive_int(body.get("number"), "number")
                add_labels = _validate_labels(body.get("add") or [])
                remove_labels = _validate_labels(body.get("remove") or [])
                if not add_labels and not remove_labels:
                    raise ValueError("at least one label to add or remove is required")
                repo_slug = resolve_repo_slug(self.server.cfg)
                argv = ["gh", "issue", "edit", "--repo", repo_slug, str(num)]
                for lb in add_labels:
                    argv.extend(["--add-label", lb])
                for lb in remove_labels:
                    argv.extend(["--remove-label", lb])
                res = run_cmd(argv, cwd=self.server.cfg.cwd)
                if res.returncode != 0:
                    raise RuntimeError((res.stderr or res.stdout or f"exit {res.returncode}").strip())
                snap, _raw = self.server.refresh_single_issue(num)
                emit_event(self.server.cfg, "dashboard.issue_labels", {
                    "issue": num,
                    "add": add_labels,
                    "remove": remove_labels,
                })
                self._send_json(200, {"ok": True, "snapshot": snap})
            except (ValueError, RuntimeError, OSError) as err:
                self._send_json(400, {"error": str(err)})
            return

        if route == "/api/github/issue/create":
            try:
                repo_slug = resolve_repo_slug(self.server.cfg)
                created = _create_github_issue(
                    self.server.cfg,
                    repo_slug=repo_slug,
                    title=body.get("title"),
                    body=body.get("body") or "",
                    labels=body.get("labels") or [],
                )
                todo_id = str(body.get("todoId") or "").strip()
                if todo_id and created.get("number"):
                    with self.server.state_lock:
                        try:
                            mutate_local_todo(self.server.cfg, "edit", {
                                "id": todo_id,
                                "done": True,
                                "ref": f"#{created['number']}",
                            })
                        except KeyError:
                            pass
                if created.get("number"):
                    snap, _raw = self.server.refresh_single_issue(created["number"])
                else:
                    snap = self.server.refresh_snapshot()
                emit_event(self.server.cfg, "dashboard.issue_create", {
                    "issue": created.get("number"),
                    "fromTodo": bool(todo_id),
                })
                self._send_json(200, {"ok": True, "created": created, "snapshot": snap})
            except (ValueError, RuntimeError, OSError) as err:
                self._send_json(400, {"error": str(err)})
            return

        self._send_json(404, {"error": "not found"})


def start_dashboard_server(cfg, port=None, strict_port=False, offline=False, fetch=False, days=None, project_override=None):
    """Create and bind a DashboardHTTPServer on 127.0.0.1. Returns `(server, url)`."""
    dash_cfg = cfg.data.get("dashboard") or {}
    want_port = int(dash_cfg.get("defaultPort", 4173)) if port is None else int(port)
    if want_port != 0 and not (1024 <= want_port <= 65535):
        raise ValueError(f"invalid --port {want_port}: must be 0 or between 1024 and 65535")

    gh_box = {}
    initial = collect_project_snapshot(
        cfg,
        offline=offline,
        fetch=fetch,
        days=days,
        project_override=project_override,
        gh_out=gh_box,
    )
    cached_gh = gh_box.get("data")
    try:
        server = DashboardHTTPServer(
            ("127.0.0.1", want_port),
            cfg,
            initial,
            offline=offline,
            fetch=fetch,
            days=days,
            project_override=project_override,
            cached_gh_data=cached_gh,
        )
    except OSError as err:
        if err.errno == errno.EADDRINUSE and not strict_port and want_port != 0:
            server = DashboardHTTPServer(
                ("127.0.0.1", 0),
                cfg,
                initial,
                offline=offline,
                fetch=fetch,
                days=days,
                project_override=project_override,
                cached_gh_data=cached_gh,
            )
        else:
            raise

    actual_port = server.server_address[1]
    return server, f"http://127.0.0.1:{actual_port}/"


def _add_common_data_args(parser):
    parser.add_argument("--offline", action="store_true", help="skip GitHub CLI calls and render local data only")
    parser.add_argument("--fetch", action="store_true", help="run git fetch before scanning worktrees")
    parser.add_argument("--days", type=int, help="override dashboard.statsDays telemetry window")
    parser.add_argument("--project", help="override board.number for GitHub Projects v2 lookup")


def cmd_dashboard(cfg, args):
    # Allow `qstack dashboard` or `qstack dashboard --port ...` to default to `serve`.
    known_subs = {"serve", "build", "data", "snapshot"}
    effective_args = list(args)
    if not effective_args or (effective_args[0].startswith("-") and effective_args[0] not in ("-h", "--help")):
        effective_args = ["serve", *effective_args]
    elif effective_args[0] not in known_subs and effective_args[0] not in ("-h", "--help"):
        # Let argparse produce standard error message.
        pass

    parser = argparse.ArgumentParser(prog="qstack dashboard", allow_abbrev=False)
    sub = parser.add_subparsers(dest="subcmd")

    p_serve = sub.add_parser("serve", help="start a local live progress dashboard server (default)", allow_abbrev=False)
    p_serve.add_argument("--port", type=int, help="local port on 127.0.0.1 (default: dashboard.defaultPort)")
    p_serve.add_argument("--strict-port", action="store_true", help="fail instead of choosing a free port when busy")
    p_serve.add_argument("--no-open", action="store_true", help="do not automatically open the browser")
    _add_common_data_args(p_serve)

    p_build = sub.add_parser("build", help="export a self-contained single-file HTML snapshot for this project", allow_abbrev=False)
    p_build.add_argument("--out", help="destination HTML path (default: dashboard.outputPath in .claude/qstack.json)")
    p_build.add_argument("--open", dest="open_browser", action="store_true", help="open the generated HTML file in browser")
    p_build.add_argument("--json", dest="as_json", action="store_true", help="print build metadata as JSON")
    _add_common_data_args(p_build)

    for alias in ("data", "snapshot"):
        p_data = sub.add_parser(alias, help="print the collected project progress snapshot as JSON", allow_abbrev=False)
        _add_common_data_args(p_data)

    try:
        ns = parser.parse_args(effective_args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if not ns.subcmd:
        parser.print_help(sys.stderr)
        return 2

    if ns.days is not None and ns.days < 1:
        print("qstack: --days must be at least 1", file=sys.stderr)
        return 2

    cfg.emit_warnings()
    if not (cfg.data.get("dashboard") or {}).get("enabled", True):
        print("qstack: dashboard.enabled is false for this project", file=sys.stderr)
        return 1

    try:
        if ns.subcmd in ("data", "snapshot"):
            snap = collect_project_snapshot(
                cfg,
                offline=ns.offline,
                fetch=ns.fetch,
                days=ns.days,
                project_override=ns.project,
            )
            json.dump(snap, sys.stdout, indent=2, ensure_ascii=False)
            print()
            return 0

        if ns.subcmd == "build":
            res = build_static_dashboard(
                cfg,
                out_path=ns.out,
                offline=ns.offline,
                fetch=ns.fetch,
                days=ns.days,
                project_override=ns.project,
            )
            if ns.as_json:
                json.dump({
                    "path": res["path"],
                    "relativePath": res["relativePath"],
                    "bytes": res["bytes"],
                    "generatedAt": res["generatedAt"],
                }, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                print(f"Built project dashboard: {res['path']} ({res['bytes']} bytes)")
            if ns.open_browser:
                webbrowser.open(f"file://{res['path']}")
            return 0

        if ns.subcmd == "serve":
            server, url = start_dashboard_server(
                cfg,
                port=ns.port,
                strict_port=ns.strict_port,
                offline=ns.offline,
                fetch=ns.fetch,
                days=ns.days,
                project_override=ns.project,
            )
            project = (server.snapshot.get("project") or {})
            print(f"qstack dashboard [{project.get('title') or 'project'}]: {url}", flush=True)
            print(f"  Export path: {project.get('outputPath')}   Mode: {'offline' if ns.offline else 'live'}", flush=True)
            print("  Press Ctrl+C to stop.", flush=True)
            emit_event(cfg, "dashboard.serve", {
                "port": server.server_address[1],
                "offline": bool(ns.offline),
            })
            if not ns.no_open and not os.environ.get("CI"):
                try:
                    webbrowser.open(url)
                except Exception:
                    pass
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print("\nStopping qstack dashboard.", flush=True)
            finally:
                server.server_close()
            return 0
    except (ValueError, RuntimeError, OSError) as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 1
    return 2
