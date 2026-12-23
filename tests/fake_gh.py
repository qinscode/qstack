#!/usr/bin/env python3
"""A stand-in for `gh` in tests. Reads its scenario from $FAKE_GH (a JSON file), appends every
call to <scenario>.log, and remembers a merge in <scenario>.merged."""

import json
import os
import re
import sys

scenario_path = os.environ["FAKE_GH"]
with open(scenario_path, encoding="utf-8") as fh:
    scenario = json.load(fh)
args = sys.argv[1:]
with open(scenario_path + ".log", "a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\n")
merged_marker = scenario_path + ".merged"


def call_count(call):
    """How many times gh was called with these leading words, this call included."""
    words = call.split()
    with open(scenario_path + ".log", encoding="utf-8") as fh:
        return sum(1 for line in fh if json.loads(line)[:len(words)] == words)


# {"call": "pr view", "stderr": "...", "times": 2}: the first `times` calls fail (every call without it).
for error in scenario.get("errors", []):
    words = error["call"].split()
    if args[:len(words)] == words and call_count(error["call"]) <= error.get("times", 10 ** 6):
        print(error["stderr"], file=sys.stderr)
        sys.exit(1)


def flag_value(flag, default=""):
    return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else default


def gql_vars():
    out = {}
    for idx, tok in enumerate(args):
        if tok in ("-f", "-F") and idx + 1 < len(args) and "=" in args[idx + 1]:
            k, v = args[idx + 1].split("=", 1)
            out[k] = v
    return out


def fields():
    return flag_value("--json")


def enforce_repo():
    expected = scenario.get("repo", "acme/widgets")
    passed = flag_value("--repo")
    if passed and passed != expected:
        print(f"wrong --repo: got {passed}, expected {expected}", file=sys.stderr)
        sys.exit(1)
    if scenario.get("strictRepo") and not passed:
        print(f"missing --repo on repo-scoped command: {args}", file=sys.stderr)
        sys.exit(1)


if args[:2] == ["repo", "view"]:
    print(scenario.get("repo", "acme/widgets"))
elif args[:2] == ["pr", "view"]:
    if scenario.get("strictRepo"):
        enforce_repo()
    if fields().startswith("mergeable"):
        default_view = {"mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "state": "OPEN", "headRefOid": "deadbeef1111"}
        view = dict(default_view)
        view.update(scenario.get("view") or {})
        print(json.dumps(view))
    elif fields() == "headRefOid":
        base_head = (scenario.get("view") or {}).get("headRefOid", "deadbeef1111")
        head = scenario.get("headAfterChecks", base_head)
        print(json.dumps({"headRefOid": head} if head is not None else {}))
    elif fields() == "body":
        print(json.dumps({"body": scenario.get("body", "")}))
    elif fields().startswith("state"):
        merged = os.path.exists(merged_marker)
        print(json.dumps({"state": "MERGED" if merged else "OPEN", "mergeCommit": {"oid": "abc1234"} if merged else None}))
    else:
        num = next((a for a in args[2:] if a.isdigit()), "")
        pr_view = scenario.get("prViews", {}).get(num)
        if pr_view is None:
            print(f"PR #{num} not found", file=sys.stderr)
            sys.exit(1)
        print(json.dumps(pr_view))
elif args[:2] == ["pr", "checks"]:
    if scenario.get("strictRepo"):
        enforce_repo()
    if "--watch" in args:
        sys.exit(0)
    checks = scenario.get("checks", [])
    if not checks:
        print("no checks reported", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(checks))
    sys.exit(8 if any(c["bucket"] == "pending" for c in checks) else 0)
elif args[:2] == ["pr", "edit"]:
    if scenario.get("strictRepo"):
        enforce_repo()
    with open(args[args.index("--body-file") + 1], encoding="utf-8") as fh:
        body = fh.read()
    with open(scenario_path + ".body", "w", encoding="utf-8") as fh:
        fh.write(body)
elif args[:2] == ["pr", "merge"]:
    if scenario.get("strictRepo"):
        enforce_repo()
    base_head = (scenario.get("view") or {}).get("headRefOid", "deadbeef1111")
    current_head = scenario.get("headAtMerge", scenario.get("headAfterChecks", base_head))
    matched_head = flag_value("--match-head-commit")
    if matched_head and current_head and matched_head != current_head:
        print(f"Head branch was modified ({matched_head} != {current_head}). Review and try the merge again.", file=sys.stderr)
        sys.exit(1)
    if not scenario.get("mergeFails"):
        open(merged_marker, "w").close()
    if scenario.get("mergeFails") or scenario.get("branchCleanupFails"):
        if scenario.get("branchCleanupFails"):
            open(merged_marker, "w").close()
        print("failed to delete local branch: used by worktree" if scenario.get("branchCleanupFails") else "merge refused", file=sys.stderr)
        sys.exit(1)
elif args[:2] == ["pr", "list"]:
    enforce_repo()
    if scenario.get("prListFails"):
        print("error connecting to api.github.com", file=sys.stderr)
        sys.exit(1)
    state = flag_value("--state", "open").upper()
    head = flag_value("--head")
    search = flag_value("--search")
    limit = int(flag_value("--limit", "30"))
    prs = scenario.get("prList", [])
    matched = []
    for p in prs:
        if p.get("state", "OPEN").upper() != state:
            continue
        if head and p.get("headRefName") != head:
            continue
        if search:
            haystack = " ".join([
                str(p.get("title", "")),
                str(p.get("body", "")),
                str(p.get("headRefName", "")),
                " ".join(f"#{r.get('number')}" for r in (p.get("closingIssuesReferences") or [])),
            ])
            if search not in haystack:
                continue
        matched.append(p)
    print(json.dumps(matched[:limit]))
elif args[:2] == ["project", "view"]:
    num = int(args[2])
    projects = scenario.get("projects", [])
    match = next((p for p in projects if int(p["number"]) == num), None)
    if match is None:
        print(f"project #{num} not found", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(match))
elif args[:2] == ["project", "list"]:
    limit = int(flag_value("--limit", "30"))
    projects = scenario.get("projects", [])
    print(json.dumps({"projects": projects[:limit], "totalCount": scenario.get("projectsTotalCount", len(projects))}))
elif args[:2] == ["project", "item-add"]:
    url = flag_value("--url")
    added = scenario.get("addedItems", {})
    item_id = added.get(url, "ITEM_DEFAULT")
    print(json.dumps({"id": item_id}))
elif args[:2] == ["project", "item-edit"]:
    pass
elif args[:2] == ["issue", "list"]:
    enforce_repo()
    limit = int(flag_value("--limit", "30"))
    print(json.dumps(scenario.get("issueList", [])[:limit]))
elif args[:2] == ["issue", "view"]:
    enforce_repo()
    num = next((a for a in args[2:] if a.isdigit()), "")
    view = scenario.get("issueViews", {}).get(num)
    if view is None:
        print(f"issue #{num} not found", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(view))
elif args[:2] == ["issue", "edit"]:
    enforce_repo()
elif args[:2] == ["issue", "comment"]:
    enforce_repo()
    print(scenario.get("commentUrl", "https://github.com/acme/widgets/issues/42#issuecomment-new"))
elif args[:2] == ["api", "rate_limit"]:
    print(json.dumps({"resources": scenario.get("rateLimit", {})}))
elif args[0] == "api":
    if "graphql" in args:
        v = gql_vars()
        q = v.get("query", "")
        if "statusCheckRollup" in q:
            # merge-watch's poll. `polls` overrides one poll each ({"checks", "head", "state", "mergeable"}); the last repeats.
            polls = scenario.get("polls") or [{}]
            poll = polls[min(call_count("api graphql"), len(polls)) - 1]
            done = {"pass": "SUCCESS", "fail": "FAILURE", "cancel": "CANCELLED", "skipping": "SKIPPED"}
            nodes = [
                {"name": c["name"], "status": "IN_PROGRESS" if c["bucket"] == "pending" else "COMPLETED",
                 "conclusion": done.get(c["bucket"])}
                for c in poll.get("checks", scenario.get("checks", []))
            ]
            view = scenario.get("view") or {}
            print(json.dumps({"data": {"repository": {"pullRequest": {
                "state": poll.get("state", "OPEN"),
                "mergeable": poll.get("mergeable", "MERGEABLE"),
                "headRefOid": poll.get("head", view.get("headRefOid", "deadbeef1111")),
                "commits": {"nodes": [{"commit": {"statusCheckRollup": {"contexts": {"nodes": nodes}} if nodes else None}}]},
            }}}}))
        elif "ProjectV2FieldCommon" in q:
            flist = scenario.get("fields", [])
            total = scenario.get("fieldsTotalCount", len(flist))
            print(json.dumps({"data": {"node": {"fields": {"totalCount": total, "nodes": flist}}}}))
        elif "updateProjectV2ItemFieldValue" in q:
            print(json.dumps(scenario.get("itemUpdate", {"data": {}})))
        elif q.lstrip().startswith("mutation"):
            print(json.dumps(scenario.get("graphqlMutation", {})))
        elif "search(query:" in q:
            field_name = v.get("field", "Status")
            first = int(v.get("first", "100"))
            after = int(v.get("after", "0"))
            raw_issues = scenario.get("graphqlSearchIssues", [])
            page = raw_issues[after:after + first]
            nodes = []
            for it in page:
                pnodes = []
                for pi in it.get("projectItems", []):
                    fmap = pi.get("fields") or {}
                    val = fmap.get(field_name)
                    pnodes.append({
                        "project": {"id": pi["projectId"]},
                        "fieldValueByName": {"name": val} if val is not None else None,
                    })
                nodes.append({
                    "number": it["number"],
                    "title": it["title"],
                    "subIssuesSummary": it.get("subIssuesSummary", {"total": 0, "completed": 0}),
                    "projectItems": {"nodes": pnodes},
                })
            has_next = (after + first) < len(raw_issues)
            print(json.dumps({
                "data": {
                    "search": {
                        "issueCount": len(raw_issues),
                        "pageInfo": {"hasNextPage": has_next, "endCursor": str(after + first) if has_next else None},
                        "nodes": nodes,
                    }
                }
            }))
        elif "repository(owner:" in q and "issue(number:" in q:
            field_name = v.get("field", "Status")
            num = str(v.get("number", ""))
            pis = scenario.get("issueProjectItems", {}).get(num, [])
            pnodes = []
            for pi in pis:
                fmap = pi.get("fields") or {}
                val = fmap.get(field_name)
                pnodes.append({
                    "project": {"id": pi["projectId"]},
                    "fieldValueByName": {"name": val} if val is not None else None,
                })
            print(json.dumps({"data": {"repository": {"issue": {"projectItems": {"nodes": pnodes}}}}}))
        else:
            print(json.dumps(scenario.get("graphqlNode", {})))
    else:
        endpoint = next((a for a in args[1:] if a.startswith("repos/")), "")
        if "/pulls/" in endpoint and "/files" in endpoint:
            print("\n".join(scenario.get("files", ["src/app.ts"])))
        elif "/issues/comments/" in endpoint and "PATCH" in args:
            cid = endpoint.rsplit("/", 1)[-1]
            if cid in [str(x) for x in scenario.get("uneditableCommentIds", [])]:
                print(f"gh: Resource not accessible by integration (HTTP 403) for comment {cid}", file=sys.stderr)
                sys.exit(1)
            print(scenario.get("patchUrl", f"https://github.com/acme/widgets/issues/42#issuecomment-{cid}"))
        elif endpoint.endswith("/comments"):
            if "commentsRaw" in scenario:
                sys.stdout.write(scenario["commentsRaw"])
            else:
                print(json.dumps(scenario.get("comments", [])))
        else:
            m = re.search(r"/issues/(\d+)$", endpoint)
            if m:
                issue = scenario.get("issues", {}).get(m.group(1))
                if issue is None:
                    print(f"issue #{m.group(1)} not found", file=sys.stderr)
                    sys.exit(1)
                print(json.dumps(issue))
            else:
                print(f"unhandled fake_gh api call: {args}", file=sys.stderr)
                sys.exit(1)
else:
    print(f"unhandled fake_gh call: {args}", file=sys.stderr)
    sys.exit(1)
