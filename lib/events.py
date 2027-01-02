"""Append-only local event log and workflow statistics (`qstack stats`)."""

import argparse
from collections import Counter
import datetime
import json
import os
import re
import statistics
import sys

from lib.common import utc_now_iso


def parse_iso_utc(raw_ts):
    """Parse ISO-8601 timestamps including trailing 'Z' as UTC."""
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


# Set by lib/detail_log.py while a command runs with the detailed log on: ties its events to one run.
RUN_CONTEXT = None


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
    """Best-effort append to the personal JSONL event log. Never raises; False when nothing was written."""
    try:
        path = resolve_event_log_path(cfg)
        if not path:
            return False
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        record = {
            "ts": utc_now_iso(),
            "event": str(event_name),
            "repo": (cfg.data.get("repo") or {}).get("slug"),
            "data": data if isinstance(data, dict) else {},
        }
        if RUN_CONTEXT:
            record["run"] = RUN_CONTEXT
        # Owner-only: the detailed log keeps the output of failed commands.
        fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
        with open(fd, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False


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


COMMON_WORDS = frozenset(
    "a an the in on of to and or for with without was were is are it its by as at from that this not no be had has "
    "have did do does after before because so but than then them they one two every each only own new qstack".split())


def _words(text):
    return {word for word in re.findall(r"[a-z][a-z_-]{2,}", str(text or "").lower()) if word not in COMMON_WORDS}


def looks_like_same_problem(a, b):
    """Whether two `qstack log` notes look like one problem met twice.

    Agents word `where` and `problem` differently each time, so this compares the words the notes share. It is a
    hint for the reader, never a reason to act by itself.
    """
    where_a, where_b = _words(a.get("where")), _words(b.get("where"))
    problem_a, problem_b = _words(a.get("problem")), _words(b.get("problem"))
    shared = len(problem_a & problem_b)
    same_place = 2 * len(where_a & where_b) >= max(1, min(len(where_a), len(where_b)))
    return (same_place and shared >= 2) or (shared >= 3 and shared >= 0.4 * min(len(problem_a), len(problem_b)))


def group_repeated(notes):
    """Groups of two or more notes that look like the same problem, largest first; notes stay oldest first."""
    groups = []
    for note in notes:
        for group in groups:
            if any(looks_like_same_problem(note, other) for other in group):
                group.append(note)
                break
        else:
            groups.append([note])
    return sorted((group for group in groups if len(group) > 1), key=len, reverse=True)


def earlier_similar_problems(cfg, note, days=30):
    """Notes of the last `days` days, from every repository, that look like the same problem as `note`."""
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    return [
        {"ts": item.get("ts"), "repo": item.get("repo"), **item["data"]}
        for item in _read_events(resolve_event_log_path(cfg), cutoff, None)
        if item.get("event") == "problem.logged" and isinstance(item.get("data"), dict)
        and looks_like_same_problem(note, item["data"])
    ]


def compute_stats(cfg, days=14, repo=None, all_repos=False):
    """Aggregate recent workflow metrics, timings, rework, and lead time."""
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
    mw_durations = []
    pr_outcomes = {}
    reason_counts = Counter()
    ev_by_kind = Counter()
    ev_by_status = Counter()
    ev_total = 0
    verify_runs = 0
    verify_passed = 0
    verify_failed = 0
    verify_durations = []
    sweep_runs = 0
    sweep_removed = 0
    sweep_failures = 0
    ap_started = 0
    ap_completed = 0
    ap_parked = 0
    ap_paused = 0
    ap_aborted = 0
    ap_ticks = 0
    ap_breakers = 0
    task_starts = {}
    issue_merges = {}
    commands = {}
    open_runs = {}
    gh_retries = {"rateLimit": 0, "other": 0, "waitSeconds": 0}
    problems = []
    for item in events:
        name = item.get("event")
        data = item.get("data") or {}
        item_repo = item.get("repo")
        item_dt = parse_iso_utc(item.get("ts"))

        if name == "task.start":
            tasks_started += 1
            iss = data.get("issue")
            if isinstance(iss, int) and item_dt is not None:
                key = (item_repo, iss)
                if key not in task_starts or item_dt < task_starts[key]:
                    task_starts[key] = item_dt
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
            dur = data.get("durationMs")
            if isinstance(dur, (int, float)) and not isinstance(dur, bool) and dur >= 0:
                mw_durations.append(float(dur))
            pr_num = data.get("pr")
            if isinstance(pr_num, int):
                pr_outcomes.setdefault((item_repo, pr_num), []).append(outcome)
            iss = data.get("issue")
            if outcome == "merged" and isinstance(iss, int) and item_dt is not None:
                key = (item_repo, iss)
                if key not in issue_merges or item_dt < issue_merges[key]:
                    issue_merges[key] = item_dt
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
            if data.get("source") == "verify":
                verify_runs += 1
                if data.get("status") == "pass":
                    verify_passed += 1
                else:
                    verify_failed += 1
                dur = data.get("durationMs")
                if isinstance(dur, (int, float)) and not isinstance(dur, bool) and dur >= 0:
                    verify_durations.append(float(dur))
        elif name == "worktree.sweep":
            sweep_runs += 1
            sweep_removed += int(data.get("removed") or 0)
            sweep_failures += int(data.get("failed") or 0)
        elif name == "command.start":
            open_runs[(item.get("run") or {}).get("id")] = str(data.get("command"))
        elif name == "command.run":
            open_runs.pop((item.get("run") or {}).get("id"), None)
            entry = commands.setdefault(str(data.get("command")), {"runs": 0, "failed": 0, "totalMs": 0})
            entry["runs"] += 1
            entry["failed"] += 1 if data.get("exitCode") != 0 else 0
            entry["totalMs"] += int(data.get("durationMs") or 0)
        elif name == "gh.retry":
            gh_retries["rateLimit" if "rate limit" in str(data.get("error")).lower() else "other"] += 1
            gh_retries["waitSeconds"] += int(data.get("waitSeconds") or 0)
        elif name == "problem.logged":
            problems.append({"ts": item.get("ts"), "repo": item_repo, **data})
        elif name == "autopilot.start":
            ap_started += 1
        elif name == "autopilot.tick":
            ap_ticks += 1
        elif name == "autopilot.breaker":
            ap_breakers += 1
        elif name == "autopilot.pause":
            ap_paused += 1
        elif name == "autopilot.finish":
            outcome = data.get("outcome")
            if outcome == "completed":
                ap_completed += 1
            elif outcome == "parked":
                ap_parked += 1
            elif outcome == "aborted":
                ap_aborted += 1

    rework_prs = sum(1 for outcomes in pr_outcomes.values() if "failed" in outcomes)
    merged_pr_sequences = [outcomes for outcomes in pr_outcomes.values() if "merged" in outcomes]
    first_pass_merged = sum(
        1 for outcomes in merged_pr_sequences
        if "failed" not in outcomes[: outcomes.index("merged")]
    )
    first_pass_rate = (
        round(first_pass_merged / len(merged_pr_sequences), 3) if merged_pr_sequences else None
    )

    lead_minutes = []
    for key, merged_dt in issue_merges.items():
        started_dt = task_starts.get(key)
        if started_dt is not None and merged_dt >= started_dt:
            lead_minutes.append((merged_dt - started_dt).total_seconds() / 60.0)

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
            "avgDurationMs": round(sum(mw_durations) / len(mw_durations)) if mw_durations else None,
            "reworkPrs": rework_prs,
            "firstPassMergeRate": first_pass_rate,
            "topReasons": [[r, c] for r, c in reason_counts.most_common(5)],
        },
        "verify": {
            "runs": verify_runs,
            "passed": verify_passed,
            "failed": verify_failed,
            "avgDurationMs": round(sum(verify_durations) / len(verify_durations)) if verify_durations else None,
        },
        "leadTime": {
            "completedIssues": len(lead_minutes),
            "medianMinutes": round(statistics.median(lead_minutes), 1) if lead_minutes else None,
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
        "autopilot": {
            "started": ap_started,
            "completed": ap_completed,
            "parked": ap_parked,
            "paused": ap_paused,
            "aborted": ap_aborted,
            "ticks": ap_ticks,
            "breakers": ap_breakers,
        },
        "trials": {
            "file": trial_path,
            "total": trial_total,
            "bySkill": trial_by_skill,
        },
        "commands": commands,
        "noResult": dict(Counter(open_runs.values())),
        "ghRetries": gh_retries,
        "problems": problems,
        "repeatedProblems": group_repeated(problems),
    }


def _fmt_ms(val):
    if val is None:
        return "n/a"
    return f"{val}ms" if val < 1000 else f"{val / 1000:.1f}s"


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
    vf = summary["verify"]
    lt = summary["leadTime"]
    ev = summary["evidence"]
    sw = summary["worktreeSweep"]
    ap = summary["autopilot"]
    tr = summary["trials"]
    rate_txt = f"{mw['firstPassMergeRate'] * 100:.0f}%" if mw["firstPassMergeRate"] is not None else "n/a"
    lead_txt = f"{lt['medianMinutes']}m" if lt["medianMinutes"] is not None else "n/a"
    print(f"qstack stats (last {summary['days']}d, repo: {summary['repo']})")
    print(f"  Event log:      {summary['eventLog'] or '(disabled)'} ({summary['totalEvents']} events)")
    print(f"  Tasks:          started={summary['tasks']['started']} completed={summary['tasks']['completed']} (median start->merge: {lead_txt}, n={lt['completedIssues']})")
    print(f"  Board syncs:    {summary['boardSync']['synced']}")
    print(f"  Verify runs:    runs={vf['runs']} passed={vf['passed']} failed={vf['failed']} avg={_fmt_ms(vf['avgDurationMs'])}")
    print(f"  Merge watch:    total={mw['total']} merged={mw['merged']} held={mw['held']} failed={mw['failed']} avg={_fmt_ms(mw['avgDurationMs'])} first-pass={rate_txt} rework-prs={mw['reworkPrs']}")
    if mw["topReasons"]:
        for reason, count in mw["topReasons"]:
            print(f"    - {count}x {reason}")
    kind_txt = ", ".join(f"{k}={v}" for k, v in ev["byKind"].items()) or "none"
    print(f"  Evidence:       total={ev['total']} ({kind_txt})")
    print(f"  Worktree sweep: runs={sw['runs']} removed={sw['removed']} failures={sw['failures']}")
    print(
        f"  Autopilot:      started={ap['started']} completed={ap['completed']} parked={ap['parked']} "
        f"paused={ap['paused']} aborted={ap['aborted']} ticks={ap['ticks']} breakers={ap['breakers']}"
    )
    trial_txt = ", ".join(f"{k}={v}" for k, v in tr["bySkill"].items()) or "none"
    print(f"  Trials:         total={tr['total']} ({trial_txt})")
    if summary["commands"]:
        print("  Commands (exit code other than 0 = nonzero):")
        for name, entry in sorted(summary["commands"].items(), key=lambda kv: -kv[1]["totalMs"]):
            print(f"    - {name}: runs={entry['runs']} nonzero={entry['failed']} avg={_fmt_ms(round(entry['totalMs'] / entry['runs']))}")
    for name, count in summary["noResult"].items():
        print(f"  No result:      {count}x {name} (still running, or killed)")
    gh = summary["ghRetries"]
    if gh["rateLimit"] or gh["other"]:
        print(f"  gh retries:     rate-limit={gh['rateLimit']} other={gh['other']} waited={gh['waitSeconds'] // 60}m")
    if summary["problems"]:
        print(f"  Problems:       {len(summary['problems'])} (newest 10; all with --json)")
        for note in summary["problems"][-10:]:
            print(f"    - {str(note['ts'])[:10]} [{note.get('where')}] {note.get('problem')} -> {note.get('fix')}")
    if summary["repeatedProblems"]:
        print("  Repeated problems (similar wording; read them with --json before acting):")
        for group in summary["repeatedProblems"]:
            typical = max(group, key=lambda note: sum(looks_like_same_problem(note, other) for other in group))
            print(f"    - {len(group)}x, {str(group[0]['ts'])[:10]} to {str(group[-1]['ts'])[:10]} "
                  f"[{typical.get('where')}] {typical.get('problem')} -> {typical.get('fix')}")
    return 0
