"""Detailed workflow log (`pace.detailLog`): what each qstack command did, and problems agents write down.

Everything goes to the same event log as `lib/events.py`; `qstack stats` reads it back.
"""

import argparse
import contextlib
import json
import os
import re
import sys
import time
import uuid

from lib import PLUGIN_ROOT, common, events
from lib.reviewers import detect_host_runtime

OUTPUT_TAIL_CHARS = 1500
NOTE_MAX_CHARS = 1000
# Reading the log is not part of the workflow it describes.
UNLOGGED = ("log", "stats")
# `verify` prints the output of the project's own command, `config` the whole configuration.
OUTPUT_NOT_KEPT = ("verify", "config")
# Killed with its session, a command leaves no result; the start event is what shows it.
LONG_RUNNING = ("merge-watch",)
SIMILAR_SHOWN = 3
REPEAT_ADVICE = """If it is the same problem, one more note will not stop it. Use the first of these that works: remove the cause,
make the mistake impossible to write (a type, a schema), a check whose message names the fix, a test. A rule in
prose comes last. When the fix is outside this task, give it to the developer as a proposal, with this count."""


def is_on(cfg):
    return cfg.has_team and (cfg.data.get("pace") or {}).get("detailLog") is True


class _Tee:
    """A stream that also keeps the end of what was written, shared between stdout and stderr."""

    def __init__(self, stream, tail):
        self._stream = stream
        self._tail = tail

    def write(self, text):
        self._tail[0] = (self._tail[0] + text)[-OUTPUT_TAIL_CHARS:]
        return self._stream.write(text)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def __getattr__(self, name):
        return getattr(self._stream, name)


def loggable_args(args):
    """Subcommand, flag names and numbers. Flag values and anything after `--` may hold private text."""
    out = []
    flags_started = False
    for arg in args:
        if arg == "--":
            break
        if arg.startswith("-"):
            flags_started = True
            out.append(arg.split("=", 1)[0])
        elif arg.isdigit() or (not flags_started and re.fullmatch(r"[a-z][a-z-]*", arg)):
            out.append(arg)
    return out


def _version():
    try:
        with open(os.path.join(PLUGIN_ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
            return json.load(fh).get("version")
    except (OSError, ValueError):
        return None


def _session_id():
    for name in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "ANTIGRAVITY_CONVERSATION_ID"):
        if os.environ.get(name):
            return os.environ[name]
    return None


def run_command(cfg, name, func, args):
    """Run one qstack command; with the detailed log on, record how it went."""
    if not is_on(cfg) or name in UNLOGGED:
        return func(cfg, args)

    try:
        runtime = detect_host_runtime()
    except ValueError:
        runtime = None
    events.RUN_CONTEXT = {
        "id": uuid.uuid4().hex[:12],
        "session": _session_id(),
        "runtime": runtime,
        "version": _version(),
    }
    common.gh_retry_listener = lambda call, error, wait: events.emit_event(
        cfg, "gh.retry", {"command": name, "call": call, "error": error, "waitSeconds": wait})
    data = {"command": name, "args": loggable_args(args), "cwd": os.path.basename(cfg.cwd)}
    if name in LONG_RUNNING:
        events.emit_event(cfg, "command.start", data)

    started = time.monotonic()
    tail = [""]
    code = error = None
    try:
        with contextlib.redirect_stdout(_Tee(sys.stdout, tail)), contextlib.redirect_stderr(_Tee(sys.stderr, tail)):
            code = func(cfg, args)
        return code
    except BaseException as err:
        code = err.code if isinstance(err, SystemExit) else None
        error = f"{type(err).__name__}: {err}"[:NOTE_MAX_CHARS]
        raise
    finally:
        failed = error is not None or bool(code)
        events.emit_event(cfg, "command.run", {
            **data,
            "exitCode": code or 0 if error is None else code,
            "durationMs": int((time.monotonic() - started) * 1000),
            "error": error,
            "output": tail[0] if failed and name not in OUTPUT_NOT_KEPT else None,
        })


def cmd_log(cfg, args):
    parser = argparse.ArgumentParser(prog="qstack log", allow_abbrev=False,
                                     description="Write down a workflow problem and how it was solved.")
    parser.add_argument("--where", required=True, help="the skill, qstack command, rule or CI job")
    parser.add_argument("--problem", required=True, help="what went wrong or cost time")
    parser.add_argument("--cause", default=None, help="why, when known")
    parser.add_argument("--fix", required=True, help="what solved it, or 'open'")
    parser.add_argument("--minutes", type=int, default=None, help="time it cost")
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    note = {key: (getattr(ns, key) or "").strip()[:NOTE_MAX_CHARS] or None for key in ("where", "problem", "cause", "fix")}
    if not (note["where"] and note["problem"] and note["fix"]):
        print("qstack: --where, --problem and --fix must not be empty", file=sys.stderr)
        return 2
    note.update(minutes=ns.minutes, session=_session_id(), version=_version(), cwd=os.path.basename(cfg.cwd))
    similar = events.earlier_similar_problems(cfg, note)
    if not events.emit_event(cfg, "problem.logged", note):
        print("qstack: not logged: the event log (pace.eventLog) is off or cannot be written", file=sys.stderr)
        return 1
    print("logged")
    if similar:
        print(f"This looks like a repeat. Similar entries in the last 30 days: {len(similar)}. Newest:")
        for old in similar[-SIMILAR_SHOWN:]:
            print(f"  - {str(old['ts'])[:10]} {old.get('repo') or '-'} [{old.get('where')}] {old.get('problem')} -> {old.get('fix')}")
        print(REPEAT_ADVICE)
    return 0
