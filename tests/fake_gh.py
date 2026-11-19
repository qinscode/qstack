#!/usr/bin/env python3
"""A stand-in for `gh` in tests. Reads its scenario from $FAKE_GH (a JSON file), appends every
call to <scenario>.log, and remembers a merge in <scenario>.merged."""

import json
import os
import sys

scenario_path = os.environ["FAKE_GH"]
with open(scenario_path, encoding="utf-8") as fh:
    scenario = json.load(fh)
args = sys.argv[1:]
with open(scenario_path + ".log", "a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\n")
merged_marker = scenario_path + ".merged"


def fields():
    return args[args.index("--json") + 1] if "--json" in args else ""


if args[:2] == ["pr", "view"]:
    if fields().startswith("mergeable"):
        print(json.dumps(scenario.get("view", {"mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "state": "OPEN"})))
    elif fields() == "body":
        print(json.dumps({"body": scenario.get("body", "")}))
    elif fields().startswith("state"):
        merged = os.path.exists(merged_marker)
        print(json.dumps({"state": "MERGED" if merged else "OPEN", "mergeCommit": {"oid": "abc1234"} if merged else None}))
elif args[:2] == ["pr", "checks"]:
    if "--watch" in args:
        sys.exit(0)
    checks = scenario.get("checks", [])
    if not checks:
        print("no checks reported", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(checks))
    sys.exit(8 if any(c["bucket"] == "pending" for c in checks) else 0)
elif args[0] == "api":
    print("\n".join(scenario.get("files", ["src/app.ts"])))
elif args[:2] == ["pr", "edit"]:
    with open(args[args.index("--body-file") + 1], encoding="utf-8") as fh:
        body = fh.read()
    with open(scenario_path + ".body", "w", encoding="utf-8") as fh:
        fh.write(body)
elif args[:2] == ["pr", "merge"]:
    if not scenario.get("mergeFails"):
        open(merged_marker, "w").close()
    if scenario.get("mergeFails") or scenario.get("branchCleanupFails"):
        if scenario.get("branchCleanupFails"):
            open(merged_marker, "w").close()
        print("failed to delete local branch: used by worktree" if scenario.get("branchCleanupFails") else "merge refused", file=sys.stderr)
        sys.exit(1)
