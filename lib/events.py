"""Append-only local event log and workflow statistics (`qstack stats`)."""

import argparse
from collections import Counter
import datetime
import json
import os
import sys

from lib.common import utc_now_iso


def parse_iso_utc(raw_ts):
    """Parse ISO-8601 timestamps including trailing 'Z' under Python 3.9+."""
    if not isinstance(raw_ts, str):
        return None
    text = raw_ts.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def resolve_event_log_path(cfg):
    """Resolve the personal JSONL event log path, or None when disabled."""
    if "QSTACK_EVENT_LOG" in os.environ:
        raw = os.environ["QSTACK_EVENT_LOG"].strip()
        return os.path.expanduser(raw) if raw else None
    raw = (cfg.data.get("pace") or {}).get("eventLog")
    if isinstance(raw, str) and raw.strip():
        return os.path.expanduser(raw.strip())
    return None


def emit_event(cfg, event_name, data=None):
    """Best-effort append to the personal JSONL event log. Never raises into callers."""
    try:
        path = resolve_event_log_path(cfg)
        if not path:
            return
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        record = {
            "ts": utc_now_iso(),
            "event": str(event_name),
            "repo": (cfg.data.get("repo") or {}).get("slug"),
            "data": data if isinstance(data, dict) else {},
        }
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _read_events(path, cutoff_utc, repo_filter):
    if not path or not os.path.isfile(path):
        return []
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    item = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(item, dict):
                    continue
                if repo_filter and item.get("repo") != repo_filter:
                    continue
                dt = parse_iso_utc(item.get("ts"))
                if dt is None or dt < cutoff_utc:
                    continue
                out.append(item)
    except OSError:
        return []
    return out


def _read_trials(trial_path, cutoff_date):
    by_skill = Counter()
    total = 0
    if not trial_path or not os.path.isfile(trial_path):
        return 0, {}
    try:
        with open(trial_path, encoding="utf-8", errors="replace") as fh:
            for idx, line in enumerate(fh):
                stripped = line.rstrip("\r\n")
                if not stripped:
                    continue
                cols = stripped.split("\t")
                if idx == 0 and cols[0].lower() == "date":
                    continue
                try:
                    row_date = datetime.date.fromisoformat(cols[0].strip()[:10])
                except ValueError:
                    continue
                if row_date < cutoff_date:
                    continue
                total += 1
                skill = cols[1].strip() if len(cols) > 1 and cols[1].strip() else "unknown"
                by_skill[skill] += 1
    except OSError:
        return 0, {}
    return total, dict(sorted(by_skill.items()))


def compute_stats(cfg, days=14, repo=None, all_repos=False):
    """Aggregate recent workflow metrics from events.jsonl and trial-log.tsv."""
    if all_repos:
        repo_filter = None
    elif repo is not None:
        repo_filter = repo
    else:
        repo_filter = (cfg.data.get("repo") or {}).get("slug")

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    cutoff_utc = now_utc - datetime.timedelta(days=days)
    cutoff_date = cutoff_utc.date()

    event_log = resolve_event_log_path(cfg)
    events = _read_events(event_log, cutoff_utc, repo_filter)

    raw_trial = (cfg.data.get("pace") or {}).get("trialLog")
    trial_path = os.path.expanduser(raw_trial) if isinstance(raw_trial, str) and raw_trial.strip() else None
    trial_total, trial_by_skill = _read_trials(trial_path, cutoff_date)

    tasks_started = 0
    tasks_completed = 0
    board_synced = 0
    mw_merged = 0
    mw_held = 0
    mw_failed = 0
    reason_counts = Counter()
    ev_by_kind = Counter()
    ev_by_status = Counter()
    ev_total = 0
    sweep_runs = 0
    sweep_removed = 0
    sweep_failures = 0

    for item in events:
        name = item.get("event")
        data = item.get("data") or {}
        if name == "task.start":
            tasks_started += 1
        elif name == "task.done":
            tasks_completed += 1
        elif name == "board.sync":
            board_synced += 1
        elif name == "merge_watch.result":
            outcome = data.get("outcome")
            if outcome == "merged":
                mw_merged += 1
            elif outcome == "held":
                mw_held += 1
            elif outcome == "failed":
                mw_failed += 1
            for reason in (data.get("reasons") or []):
                if isinstance(reason, str) and reason.strip():
                    reason_counts[reason.strip()] += 1
            if isinstance(data.get("why"), str) and data["why"].strip():
                reason_counts[data["why"].strip()] += 1
        elif name == "evidence.recorded":
            ev_total += 1
            if isinstance(data.get("kind"), str) and data["kind"]:
                ev_by_kind[data["kind"]] += 1
            if isinstance(data.get("status"), str) and data["status"]:
                ev_by_status[data["status"]] += 1
        elif name == "worktree.sweep":
            sweep_runs += 1
            sweep_removed += int(data.get("removed") or 0)
            sweep_failures += int(data.get("failed") or 0)

    return {
        "days": days,
        "repo": repo_filter or "all",
        "eventLog": event_log,
        "totalEvents": len(events),
        "tasks": {"started": tasks_started, "completed": tasks_completed},
        "boardSync": {"synced": board_synced},
        "mergeWatch": {
            "total": mw_merged + mw_held + mw_failed,
            "merged": mw_merged,
            "held": mw_held,
            "failed": mw_failed,
            "topReasons": [[r, c] for r, c in reason_counts.most_common(5)],
        },
        "evidence": {
            "total": ev_total,
            "byKind": dict(sorted(ev_by_kind.items())),
            "byStatus": dict(sorted(ev_by_status.items())),
        },
        "worktreeSweep": {
            "runs": sweep_runs,
            "removed": sweep_removed,
            "failures": sweep_failures,
        },
        "trials": {
            "file": trial_path,
            "total": trial_total,
            "bySkill": trial_by_skill,
        },
    }


def cmd_stats(cfg, args):
    parser = argparse.ArgumentParser(prog="qstack stats", allow_abbrev=False)
    parser.add_argument("--days", type=int, default=14, help="window in days (default: 14)")
    parser.add_argument("--repo", help="filter events to a single owner/repo slug")
    parser.add_argument("--all-repos", action="store_true", help="include events across all repositories")
    parser.add_argument("--json", dest="as_json", action="store_true", help="emit JSON")
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    if ns.days < 1:
        print("qstack: --days must be at least 1", file=sys.stderr)
        return 2
    if ns.repo and ns.all_repos:
        print("qstack: pass either --repo or --all-repos, not both", file=sys.stderr)
        return 2

    cfg.emit_warnings()
    summary = compute_stats(cfg, days=ns.days, repo=ns.repo, all_repos=ns.all_repos)
    if ns.as_json:
        json.dump(summary, sys.stdout, indent=2, ensure_ascii=False)
        print()
        return 0

    mw = summary["mergeWatch"]
    ev = summary["evidence"]
    sw = summary["worktreeSweep"]
    tr = summary["trials"]
    print(f"qstack stats (last {summary['days']}d, repo: {summary['repo']})")
    print(f"  Event log:      {summary['eventLog'] or '(disabled)'} ({summary['totalEvents']} events)")
    print(f"  Tasks:          started={summary['tasks']['started']} completed={summary['tasks']['completed']}")
    print(f"  Board syncs:    {summary['boardSync']['synced']}")
    print(f"  Merge watch:    total={mw['total']} merged={mw['merged']} held={mw['held']} failed={mw['failed']}")
    if mw["topReasons"]:
        for reason, count in mw["topReasons"]:
            print(f"    - {count}x {reason}")
    kind_txt = ", ".join(f"{k}={v}" for k, v in ev["byKind"].items()) or "none"
    print(f"  Evidence:       total={ev['total']} ({kind_txt})")
    print(f"  Worktree sweep: runs={sw['runs']} removed={sw['removed']} failures={sw['failures']}")
    trial_txt = ", ".join(f"{k}={v}" for k, v in tr["bySkill"].items()) or "none"
    print(f"  Trials:         total={tr['total']} ({trial_txt})")
    return 0
