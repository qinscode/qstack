"""GitHub Projects board sync and Sprint name computation."""

import argparse
import datetime
import json
import re
import sys

from lib.common import must_run, parse_positive_int
from lib.events import emit_event


def sprint_name(sprint, day):
    """Sprints are `weeks` ISO weeks long; the first starts on week 1 ('odd') or week 2 ('even')."""
    year, week, _ = day.isocalendar()
    weeks = int(sprint.get("weeks", 2))
    offset = 0 if sprint.get("startParity", "odd") == "odd" else 1
    start = week - ((week - 1 - offset) % weeks)
    if start < 1:  # before the first sprint of this ISO year: it belongs to the last one of the previous year
        last = datetime.date(year - 1, 12, 28).isocalendar()[1]
        year, start = year - 1, last - ((last - 1 - offset) % weeks)
    end = min(start + weeks - 1, datetime.date(year, 12, 28).isocalendar()[1])
    return sprint["format"].format(year=year, start=start, end=end)


def cmd_sprint_name(cfg, args):
    sprint = cfg.data["board"].get("sprint")
    if not sprint:
        print("qstack: board.sprint is not configured for this project", file=sys.stderr)
        return 1
    day = datetime.date.today()
    if len(args) == 2 and args[0] == "--date":
        day = datetime.date.fromisoformat(args[1])
    elif args:
        print("usage: qstack sprint-name [--date YYYY-MM-DD]", file=sys.stderr)
        return 2
    print(sprint_name(sprint, day))
    return 0


def resolve_repo_slug(cfg):
    slug = cfg.data["repo"].get("slug")
    if slug:
        return slug
    return must_run(["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"], cwd=cfg.cwd).strip()


def resolve_board(cfg, owner, project_override=None):
    target = project_override if project_override is not None else cfg.data["board"].get("number")
    if target is not None:
        num = parse_positive_int(target, "project")
        raw = must_run(["gh", "project", "view", str(num), "--owner", owner, "--format", "json"], cwd=cfg.cwd)
        board = json.loads(raw)
        if board.get("closed"):
            raise RuntimeError(f"project #{num} for {owner} is closed")
        return {"number": board["number"], "title": board["title"], "id": board["id"]}
    raw = must_run(["gh", "project", "list", "--owner", owner, "--limit", "100", "--format", "json"], cwd=cfg.cwd)
    payload = json.loads(raw)
    projects = payload.get("projects") or []
    if len(projects) >= 100:
        raise RuntimeError(
            f"gh project list reached the 100-project cap for {owner}; set board.number or pass --project <N>"
        )
    matches = [p for p in projects if not p.get("closed")]
    if len(matches) != 1:
        raise RuntimeError(
            f"expected one open project for {owner}, found {len(matches)}; set board.number or pass --project <N>"
        )
    board = matches[0]
    return {"number": board["number"], "title": board["title"], "id": board["id"]}


# `gh project field-list` returns the same data but takes about six times as long on a large board.
BOARD_FIELDS_QUERY = (
    "query($board: ID!) { node(id: $board) { ... on ProjectV2 { fields(first: 100) { totalCount nodes { "
    "... on ProjectV2FieldCommon { id name } "
    "... on ProjectV2SingleSelectField { options { id name } } "
    "... on ProjectV2IterationField { configuration { "
    "iterations { id title startDate duration } completedIterations { id title startDate duration } } } "
    "} } } } }"
)


def fetch_board_fields(cfg, board):
    raw = must_run(
        ["gh", "api", "graphql", "-f", f"query={BOARD_FIELDS_QUERY}", "-f", f"board={board['id']}"], cwd=cfg.cwd
    )
    res = json.loads(raw)
    if res.get("errors"):
        raise RuntimeError(f"GraphQL board fields lookup failed: {json.dumps(res['errors'])}")
    page = (((res.get("data") or {}).get("node") or {}).get("fields")) or {}
    fields = [f for f in (page.get("nodes") or []) if f]
    if (page.get("totalCount") or 0) > len(fields):
        raise RuntimeError(
            f"Board #{board['number']}: read {len(fields)} of {page.get('totalCount')} fields; cannot tell which to set"
        )
    return fields


def build_item_update_mutation(board_id, item_ids, values):
    """One mutation that sets every (field id, option id) of `values` on every item."""
    updates = [
        f"u{n}: updateProjectV2ItemFieldValue(input: {{ projectId: {json.dumps(board_id)}, itemId: {json.dumps(item)}, "
        f"fieldId: {json.dumps(field)}, value: {{ singleSelectOptionId: {json.dumps(option)} }} }}) {{ projectV2Item {{ id }} }}"
        for n, (item, field, option) in enumerate((i, f, o) for i in item_ids for f, o in values)
    ]
    return "mutation { " + " ".join(updates) + " }"


def update_board_item_fields(cfg, repo_slug, owner, issue_num, status=None, sprint=None, project_override=None):
    """Add an issue to the configured Projects v2 board (idempotent) and update Status and/or Sprint.

    Validates board, field IDs, and option/iteration IDs read-only BEFORE performing any mutation.
    Returns a dict describing the updated board, status, and sprint.
    """
    if status is None and sprint is None:
        raise ValueError("at least one of status or sprint must be provided")
    board = resolve_board(cfg, owner, project_override)
    fields = fetch_board_fields(cfg, board)

    updates = []
    resolved_status = None
    resolved_sprint = None

    if status is not None:
        want_status = str(status).strip()
        if not want_status:
            raise ValueError("status cannot be empty")
        field_name = cfg.data["board"]["statusField"]
        status_field = next((f for f in fields if f.get("name") == field_name), None)
        option = next(
            (o for o in ((status_field or {}).get("options") or []) if str(o.get("name", "")).lower() == want_status.lower()),
            None,
        )
        if not status_field or not status_field.get("id") or not option or not option.get("id"):
            raise RuntimeError(
                f"Board #{board['number']} {field_name} field has no '{want_status}' option. Ask the board owner to add it."
            )
        updates.append(("single-select", status_field["id"], option["id"]))
        resolved_status = option["name"]

    if sprint is not None:
        sprint_cfg = cfg.data["board"].get("sprint")
        if not isinstance(sprint_cfg, dict) or not sprint_cfg.get("field"):
            raise RuntimeError("board.sprint.field is not configured for this project")
        sprint_field_name = sprint_cfg["field"]
        sprint_field = next((f for f in fields if f.get("name") == sprint_field_name), None)
        if not sprint_field or not sprint_field.get("id"):
            raise RuntimeError(f"Board #{board['number']} has no '{sprint_field_name}' field")
        want_sprint = str(sprint).strip()
        if not want_sprint:
            updates.append(("clear", sprint_field["id"], None))
            resolved_sprint = None
        else:
            # Support both SingleSelect sprint fields and native Projects v2 Iteration fields.
            s_opt = next(
                (o for o in (sprint_field.get("options") or []) if str(o.get("name", "")).lower() == want_sprint.lower()),
                None,
            )
            if s_opt and s_opt.get("id"):
                updates.append(("single-select", sprint_field["id"], s_opt["id"]))
                resolved_sprint = s_opt["name"]
            else:
                cfg_obj = sprint_field.get("configuration") or {}
                iterations = [*(cfg_obj.get("iterations") or []), *(cfg_obj.get("completedIterations") or [])]
                it_opt = next(
                    (it for it in iterations if str(it.get("title", "")).lower() == want_sprint.lower()),
                    None,
                )
                if it_opt and it_opt.get("id"):
                    updates.append(("iteration", sprint_field["id"], it_opt["id"]))
                    resolved_sprint = it_opt["title"]
                else:
                    raise RuntimeError(
                        f"Board #{board['number']} {sprint_field_name} field has no '{want_sprint}' option or iteration."
                    )

    item_raw = must_run([
        "gh", "project", "item-add", str(board["number"]),
        "--owner", owner,
        "--url", f"https://github.com/{repo_slug}/issues/{issue_num}",
        "--format", "json",
    ], cwd=cfg.cwd)
    item_id = (json.loads(item_raw) or {}).get("id")
    if not item_id:
        raise RuntimeError(f"gh project item-add returned no item id for #{issue_num}")

    for kind, field_id, opt_id in updates:
        if kind == "single-select":
            must_run([
                "gh", "project", "item-edit",
                "--id", item_id,
                "--project-id", board["id"],
                "--field-id", field_id,
                "--single-select-option-id", opt_id,
            ], cwd=cfg.cwd)
        elif kind == "iteration":
            must_run([
                "gh", "project", "item-edit",
                "--id", item_id,
                "--project-id", board["id"],
                "--field-id", field_id,
                "--iteration-id", opt_id,
            ], cwd=cfg.cwd)
        elif kind == "clear":
            must_run([
                "gh", "project", "item-edit",
                "--id", item_id,
                "--project-id", board["id"],
                "--field-id", field_id,
                "--clear",
            ], cwd=cfg.cwd)

    return {
        "board": board,
        "itemId": item_id,
        "status": resolved_status,
        "sprint": resolved_sprint,
    }


def set_board_status(cfg, repo_slug, owner, issue_num, project_override=None):
    res = update_board_item_fields(
        cfg,
        repo_slug,
        owner,
        issue_num,
        status=cfg.data["board"]["inProgress"],
        project_override=project_override,
    )
    return res["board"], res["status"]


def extract_board_status_from_nodes(nodes, board_id, missing_label="Not on the board", unset_label="No status"):
    """Read status for a specific project node ID, distinguishing off-board from unset status."""
    node = next((n for n in (nodes or []) if ((n or {}).get("project") or {}).get("id") == board_id), None)
    if node is None:
        return missing_label
    field_val = node.get("fieldValueByName") or {}
    return field_val.get("name") or unset_label


def fetch_issue_board_status(cfg, repo_slug, issue_num, board):
    owner, repo_name = repo_slug.split("/", 1)
    field_name = cfg.data["board"]["statusField"]
    query = (
        "query($owner: String!, $repo: String!, $number: Int!, $field: String!) { "
        "repository(owner: $owner, name: $repo) { "
        "issue(number: $number) { "
        "projectItems(first: 20) { nodes { "
        "project { ... on ProjectV2 { id } } "
        "fieldValueByName(name: $field) { ... on ProjectV2ItemFieldSingleSelectValue { name } } "
        "} } } } }"
    )
    raw = must_run([
        "gh", "api", "graphql",
        "-f", f"query={query}",
        "-f", f"owner={owner}",
        "-f", f"repo={repo_name}",
        "-F", f"number={issue_num}",
        "-f", f"field={field_name}",
    ], cwd=cfg.cwd)
    res = json.loads(raw)
    if res.get("errors"):
        raise RuntimeError(f"GraphQL issue project status lookup failed: {json.dumps(res['errors'])}")
    nodes = ((((res.get("data") or {}).get("repository") or {}).get("issue") or {}).get("projectItems") or {}).get("nodes")
    return extract_board_status_from_nodes(nodes, board["id"], missing_label="not on the board", unset_label="no status")


def build_sprint_update_mutation(field_id, existing_options, new_name):
    """Build updateProjectV2Field mutation preserving every existing option's id, name, color and description."""
    parts = []
    for opt in existing_options:
        opt_id = opt.get("id")
        if not opt_id:
            raise RuntimeError(f"Refusing to update Sprint field: existing option {opt.get('name')!r} is missing its id")
        color = str(opt.get("color") or "")
        if not re.match(r"^[A-Z_]+$", color):
            raise RuntimeError(
                f"Refusing to update Sprint field: existing option {opt.get('name')!r} has invalid color {color!r}"
            )
        parts.append(
            f"{{id: {json.dumps(opt_id)}, name: {json.dumps(opt.get('name', ''))}, "
            f"color: {color}, description: {json.dumps(opt.get('description') or '')}}}"
        )
    parts.append(
        f"{{name: {json.dumps(new_name)}, color: GRAY, description: {json.dumps('Current sprint')}}}"
    )
    return (
        f"mutation {{ updateProjectV2Field(input: {{ fieldId: {json.dumps(field_id)} "
        f"singleSelectOptions: [{', '.join(parts)}] }}) "
        f"{{ projectV2Field {{ ... on ProjectV2SingleSelectField {{ options {{ id name }} }} }} }} }}"
    )


def cmd_board_sync(cfg, args):
    parser = argparse.ArgumentParser(prog="qstack board-sync", allow_abbrev=False)
    parser.add_argument("--issue")
    parser.add_argument("--pr")
    parser.add_argument("--project")
    parser.add_argument("--date")
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1

    if not ns.issue and not ns.pr:
        print("usage: qstack board-sync [--issue <N>] [--pr <M>] [--project <P>] [--date YYYY-MM-DD]", file=sys.stderr)
        return 2

    try:
        issue_num = parse_positive_int(ns.issue, "issue") if ns.issue else None
        pr_num = parse_positive_int(ns.pr, "pr") if ns.pr else None
        day = datetime.date.fromisoformat(ns.date) if ns.date else datetime.date.today()

        if not cfg.data["board"].get("enabled"):
            print("BOARD_SKIPPED: board.enabled is false")
            return 0

        # Phase 1: Read-only discovery and validation BEFORE mutating anything on the board.
        repo_slug = resolve_repo_slug(cfg)
        owner = repo_slug.split("/", 1)[0]
        board = resolve_board(cfg, owner, ns.project)
        fields = fetch_board_fields(cfg, board)

        status_name = cfg.data["board"]["statusField"]
        want_status = cfg.data["board"]["inProgress"]
        status_field = next((f for f in fields if f.get("name") == status_name), None)
        if not status_field or not status_field.get("id"):
            raise RuntimeError(f"Project #{board['number']} has no '{status_name}' field")
        status_opt = next(
            (o for o in (status_field.get("options") or []) if str(o.get("name", "")).lower() == want_status.lower()),
            None,
        )
        if not status_opt or not status_opt.get("id"):
            raise RuntimeError(f"Project #{board['number']} {status_name} field has no '{want_status}' option")

        sprint_cfg = cfg.data["board"].get("sprint")
        sprint_field = None
        target_sprint = None
        sprint_opt_id = None
        sprint_mutation = None
        sprint_created = False
        if sprint_cfg:
            sprint_field_name = sprint_cfg["field"]
            sprint_field = next((f for f in fields if f.get("name") == sprint_field_name), None)
            if not sprint_field or not sprint_field.get("id"):
                raise RuntimeError(f"Project #{board['number']} has no '{sprint_field_name}' field")
            target_sprint = sprint_name(sprint_cfg, day)
            listed_options = sprint_field.get("options") or []
            existing_opt = next((o for o in listed_options if o.get("name") == target_sprint), None)
            if existing_opt and existing_opt.get("id"):
                sprint_opt_id = existing_opt["id"]
            else:
                # updateProjectV2Field replaces the ENTIRE option list; triple-guard BEFORE any board write.
                query = (
                    f"{{ node(id: {json.dumps(sprint_field['id'])}) "
                    f"{{ ... on ProjectV2SingleSelectField {{ id name options {{ id name color description }} }} }} }}"
                )
                node_res = json.loads(must_run(["gh", "api", "graphql", "-f", f"query={query}"], cwd=cfg.cwd))
                if node_res.get("errors"):
                    raise RuntimeError(f"GraphQL sprint lookup failed: {json.dumps(node_res['errors'])}")
                existing_options = ((node_res.get("data") or {}).get("node") or {}).get("options")
                if not isinstance(existing_options, list):
                    raise RuntimeError(
                        f"Refusing to update Sprint field: GraphQL node lookup returned no options array "
                        f"(expected {len(listed_options)} existing options)"
                    )
                if len(existing_options) != len(listed_options):
                    raise RuntimeError(
                        f"Refusing to update Sprint field: GraphQL node lookup returned {len(existing_options)} "
                        f"option(s), expected {len(listed_options)} from the field list"
                    )
                fetched_ids = {o.get("id") for o in existing_options if o.get("id")}
                missing_ids = [
                    str(o.get("id")) for o in listed_options if not o.get("id") or o.get("id") not in fetched_ids
                ]
                if missing_ids:
                    raise RuntimeError(
                        f"Refusing to update Sprint field: GraphQL node lookup missed existing option id(s): "
                        f"{', '.join(missing_ids)}"
                    )
                sprint_mutation = build_sprint_update_mutation(sprint_field["id"], existing_options, target_sprint)

        # Phase 2: All read-only guards passed; perform board mutations.
        if sprint_mutation is not None:
            mut_res = json.loads(must_run(["gh", "api", "graphql", "-f", f"query={sprint_mutation}"], cwd=cfg.cwd))
            if mut_res.get("errors"):
                raise RuntimeError(f"GraphQL sprint creation failed: {json.dumps(mut_res['errors'])}")
            updated_options = (
                (((mut_res.get("data") or {}).get("updateProjectV2Field") or {}).get("projectV2Field") or {}).get("options")
                or []
            )
            created = next((o for o in updated_options if o.get("name") == target_sprint), None)
            if not created or not created.get("id"):
                raise RuntimeError(f"Sprint option '{target_sprint}' missing from updateProjectV2Field response")
            sprint_opt_id = created["id"]
            sprint_created = True

        item_ids = []
        if issue_num is not None:
            raw = must_run([
                "gh", "project", "item-add", str(board["number"]),
                "--owner", owner,
                "--url", f"https://github.com/{repo_slug}/issues/{issue_num}",
                "--format", "json",
            ], cwd=cfg.cwd)
            iid = (json.loads(raw) or {}).get("id")
            if not iid:
                raise RuntimeError(f"gh project item-add returned no item id for issue #{issue_num}")
            item_ids.append(iid)
        if pr_num is not None:
            raw = must_run([
                "gh", "project", "item-add", str(board["number"]),
                "--owner", owner,
                "--url", f"https://github.com/{repo_slug}/pull/{pr_num}",
                "--format", "json",
            ], cwd=cfg.cwd)
            pid = (json.loads(raw) or {}).get("id")
            if not pid:
                raise RuntimeError(f"gh project item-add returned no item id for PR #{pr_num}")
            item_ids.append(pid)

        values = [(status_field["id"], status_opt["id"])]
        if sprint_field and sprint_opt_id:
            values.append((sprint_field["id"], sprint_opt_id))
        mutation = build_item_update_mutation(board["id"], item_ids, values)
        res = json.loads(must_run(["gh", "api", "graphql", "-f", f"query={mutation}"], cwd=cfg.cwd))
        if res.get("errors"):
            raise RuntimeError(f"GraphQL board update failed: {json.dumps(res['errors'])}")

        suffix = " (created)" if sprint_created else ""
        print(
            f"Board: #{board['number']} {board['title']} | Status: {status_opt['name']} "
            f"| Sprint: {target_sprint or '(none)'}{suffix}"
        )
        emit_event(cfg, "board.sync", {
            "issue": issue_num,
            "pr": pr_num,
            "board": board["number"],
            "sprint": target_sprint,
            "sprintCreated": sprint_created,
        })
        return 0
    except (RuntimeError, ValueError, KeyError) as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 1
