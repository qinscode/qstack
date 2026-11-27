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
import secrets
import sys
import threading
import urllib.parse
import webbrowser

from lib.common import write_atomic
from dashboard_lib.dashboard_data import (
    collect_project_snapshot,
    mutate_local_todo,
    toggle_local_markdown_checkbox,
)
from dashboard_lib.dashboard_ui import build_csp_header, render_dashboard_html
from lib.events import emit_event
from lib.worktree import apply_worktree_sweep, scan_worktrees

MAX_POST_BYTES = 65536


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
        self.snapshot = initial_snapshot
        self.cached_gh_data = cached_gh_data
        super().__init__(server_address, DashboardRequestHandler)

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
