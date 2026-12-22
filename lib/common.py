"""Shared constants, subprocess helpers, and atomic I/O utilities for qstack."""

import contextlib
import copy
import datetime
import errno
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None

from lib import PLUGIN_ROOT

TEAM_FILE = os.path.join(".claude", "qstack.json")
LOCAL_FILE = os.path.join(".claude", "qstack.local.json")
USER_FILE = os.path.join("~", ".claude", "qstack.json")
PERSONAL_SECTIONS = ("autonomy", "reviewers", "pace")
META_KEYS = ("$schema", "version")
DATE_BRANCH_RE = re.compile(r"^(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])-")


def issue_number_from_branch_name(branch):
    """Extract leading `<N>-` issue number from a branch name, ignoring `MM-DD-` date branches."""
    tail = str(branch or "").rsplit("/", 1)[-1]
    if not tail or DATE_BRANCH_RE.match(tail):
        return None
    match = re.match(r"^(\d+)-", tail)
    return int(match.group(1)) if match else None


def utc_now_iso():
    """Return an ISO-8601 UTC timestamp with second precision."""
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def on_path(tool):
    return any(os.access(os.path.join(d, tool), os.X_OK) for d in os.environ.get("PATH", "").split(os.pathsep) if d)


def git(*args, cwd=None):
    try:
        out = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    except OSError:
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def deep_merge(base, over):
    """Objects merge key by key; anything else (lists included) is replaced."""
    out = copy.deepcopy(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def slug_from_remote(url):
    match = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?/?$", url or "")
    return match.group(1) if match else None


def write_atomic(path, content, mode=None):
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=parent, delete=False, encoding="utf-8") as fh:
            tmp_path = fh.name
            fh.write(content)
        if mode is not None:
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


@contextlib.contextmanager
def file_lock(lock_path, timeout=10.0, poll_interval=0.02):
    """Cross-process advisory exclusive file lock (stdlib-only: fcntl.flock on POSIX, O_EXCL fallback)."""
    parent = os.path.dirname(lock_path) or "."
    os.makedirs(parent, exist_ok=True)
    deadline = time.monotonic() + max(0.0, float(timeout))
    if fcntl is not None:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as err:
                    if err.errno not in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                        raise
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"timed out waiting for lock: {lock_path}") from err
                    time.sleep(poll_interval)
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)
    else:  # pragma: no cover - non-POSIX fallback
        fd = None
        while True:
            try:
                fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
                break
            except FileExistsError as err:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"timed out waiting for lock: {lock_path}") from err
                time.sleep(poll_interval)
        try:
            yield
        finally:
            if fd is not None:
                os.close(fd)
            try:
                os.unlink(lock_path)
            except OSError:
                pass


def run_cmd(argv, cwd=None, input_text=None):
    try:
        return subprocess.run(argv, cwd=cwd, input=input_text, capture_output=True, text=True)
    except OSError as err:
        return subprocess.CompletedProcess(argv, 1, "", str(err))


def must_run(argv, cwd=None, input_text=None):
    out = run_cmd(argv, cwd=cwd, input_text=input_text)
    if out.returncode != 0:
        msg = (out.stderr or out.stdout or f"exit {out.returncode}").strip()
        raise RuntimeError(f"{' '.join(argv)} failed: {msg}")
    return out.stdout


def snooze(seconds):
    time.sleep(seconds * float(os.environ.get("QSTACK_SLEEP_SCALE", "1")))


def gh_json(args):
    """JSON printed by gh, whatever its exit code (`gh pr checks` exits non-zero on pending or failed)."""
    out = subprocess.run(["gh", *args], capture_output=True, text=True)
    try:
        return json.loads(out.stdout)
    except ValueError:
        return None


GH_RETRIES = 3
GH_RETRY_SECONDS = 30
RATE_LIMIT_MAX_WAIT_SECONDS = 75 * 60  # GitHub's quota window is one hour
GH_PERMANENT_ERRORS = ("Could not resolve to", "gh auth login", "HTTP 401", "HTTP 404")


def _rate_limit_wait_seconds():
    """Seconds until GitHub answers this user again. Reading `rate_limit` costs no quota."""
    out = run_cmd(["gh", "api", "rate_limit"])
    try:
        resources = json.loads(out.stdout)["resources"]
        resets = [resources[name]["reset"] for name in ("core", "graphql") if resources[name]["remaining"] == 0]
    except (ValueError, KeyError, TypeError):
        resets = []
    # GitHub keeps more than one GraphQL counter per user and `rate_limit` shows only one of them, so a
    # refused call with quota left here (or a secondary limit) is worth another try soon.
    wait = max(resets) - time.time() if resets else 60
    # Every watch on the machine hits the limit together; the random part keeps them from resuming together.
    return max(wait, 30) + random.uniform(0, 60)


# Called with (call, error, wait in seconds or None when giving up); lib/detail_log.py sets it.
gh_retry_listener = None


def _tell_listener(args, out, wait):
    if gh_retry_listener:
        gh_retry_listener(" ".join(args[:2]), gh_error(out), None if wait is None else round(wait))


def gh_retry(args, accept=None, retries=GH_RETRIES):
    """Run gh, waiting out GitHub's rate limit and retrying other failures `retries` times.
    Returns the last CompletedProcess. `accept(out)` marks a non-zero exit that still is an answer."""
    waited = failures = 0
    while True:
        out = run_cmd(["gh", *args])
        if out.returncode == 0 or (accept and accept(out)):
            return out
        if "rate limit" in out.stderr.lower():
            wait = _rate_limit_wait_seconds()
            if waited + wait > RATE_LIMIT_MAX_WAIT_SECONDS:
                _tell_listener(args, out, None)
                return out
            _tell_listener(args, out, wait)
            print(f"qstack: GitHub API rate limit reached; trying again in {wait / 60:.0f} min", file=sys.stderr, flush=True)
            waited += wait
            snooze(wait)
            continue
        failures += 1
        if failures > retries or any(text in out.stderr for text in GH_PERMANENT_ERRORS):
            _tell_listener(args, out, None)
            return out
        _tell_listener(args, out, GH_RETRY_SECONDS)
        snooze(GH_RETRY_SECONDS)


def gh_error(out):
    """One line that says why a gh call failed."""
    lines = [line.strip() for line in (out.stderr or out.stdout or "").splitlines() if line.strip()]
    return lines[0][:200] if lines else f"gh exited with code {out.returncode}"


def parse_positive_int(raw, label):
    text = str(raw or "").strip().lstrip("#")
    if not text.isdigit() or int(text) <= 0:
        raise ValueError(f"invalid {label}: {raw!r}")
    return int(text)


def parse_paginated_json_array(raw):
    """Parse JSON from `gh api --paginate` (single array, `--slurp` nested pages, or concatenated arrays).
    Rejects non-array top-level values such as `null` or error objects."""
    text = (raw or "").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except ValueError:
        decoder = json.JSONDecoder()
        items = []
        idx, length = 0, len(text)
        while idx < length:
            while idx < length and text[idx].isspace():
                idx += 1
            if idx >= length:
                break
            chunk, end = decoder.raw_decode(text, idx)
            if not isinstance(chunk, list):
                raise ValueError(f"expected JSON array page from paginated API response, got {type(chunk).__name__}")
            items.extend(chunk)
            idx = end
        return items
    if not isinstance(parsed, list):
        raise ValueError(f"expected JSON array from paginated API response, got {type(parsed).__name__}")
    if parsed and all(isinstance(item, list) for item in parsed):
        out = []
        for page in parsed:
            out.extend(page)
        return out
    return parsed


def parse_comment_list(raw):
    items = parse_paginated_json_array(raw)
    if not all(isinstance(c, dict) for c in items):
        raise ValueError("expected JSON objects in issue comments response")
    return items
