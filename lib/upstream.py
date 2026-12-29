"""Manual-first upstream skill tracker/3-way-merge (`qstack upstream`) and multi-runtime updater (`qstack upgrade`)."""

import argparse
import base64
import copy
import difflib
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse

from lib.common import PLUGIN_ROOT, file_lock, on_path, read_json, run_cmd, utc_now_iso, write_atomic
from lib.dashboard_proxy import discover_dashboard_caches, resolve_dashboard_root
from lib.events import emit_event

MANIFEST_FILE = "upstream-skills.json"
QSTACK_REPO_SLUG = "qinscode/qstack"
AUTO_UPGRADE_MODES = ("auto", "notify", "off")
AUTO_UPGRADE_FAILURE_BACKOFF_SECONDS = 3600
AUTO_UPGRADE_SPAWN_DEBOUNCE_SECONDS = 60
AUTO_UPGRADE_MAX_LOG_BYTES = 1_000_000


def parse_version_tuple(raw):
    """Convert version tags like 'v0.9.2' or '0.9.2' into a comparable int tuple."""
    nums = [int(part) for part in re.findall(r"\d+", str(raw or ""))]
    return tuple(nums) if nums else (0,)


def _gh_api(endpoint, allow_404=False):
    proc = run_cmd(["gh", "api", endpoint])
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        if allow_404 and ("404" in err or "Not Found" in err):
            return None
        raise RuntimeError(f"gh api {endpoint} failed: {err}")
    try:
        return json.loads(proc.stdout)
    except ValueError as err:
        raise RuntimeError(f"gh api {endpoint} returned invalid JSON: {err}")


def find_manifest_path(cfg, require_writable=False):
    """Locate upstream-skills.json in the active checkout or fall back read-only to PLUGIN_ROOT."""
    override = os.environ.get("QSTACK_UPSTREAM_FILE")
    if override and override.strip():
        cand = os.path.abspath(os.path.expanduser(override.strip()))
        if os.path.isfile(cand):
            return cand, os.path.dirname(os.path.realpath(cand))
        raise RuntimeError(f"QSTACK_UPSTREAM_FILE not found: {cand}")

    checkout_cand = os.path.join(cfg.checkout, MANIFEST_FILE) if cfg.checkout else None
    if checkout_cand and os.path.isfile(checkout_cand):
        return checkout_cand, os.path.dirname(os.path.realpath(checkout_cand))

    plugin_cand = os.path.join(PLUGIN_ROOT, MANIFEST_FILE)
    if require_writable:
        where = cfg.checkout or cfg.cwd
        raise RuntimeError(
            f"{MANIFEST_FILE} not found in checkout '{where}'; "
            "run mutating `qstack upstream sync --apply` inside a qstack clone/worktree (never modifies plugin cache)"
        )
    if os.path.isfile(plugin_cand):
        return plugin_cand, PLUGIN_ROOT
    raise RuntimeError(f"cannot locate {MANIFEST_FILE}")


def load_manifest(path):
    """Read and validate upstream-skills.json."""
    try:
        data = read_json(path)
    except (OSError, ValueError) as err:
        raise RuntimeError(f"{path}: invalid JSON ({err})")
    if not isinstance(data, dict) or not isinstance(data.get("sources"), dict) or not data["sources"]:
        raise RuntimeError(f"{path}: expected non-empty 'sources' object")
    for name, src in data["sources"].items():
        if not isinstance(src, dict) or not src.get("repo") or not src.get("pinnedSha") or not isinstance(src.get("skills"), dict):
            raise RuntimeError(f"{path}: invalid source definition '{name}'")
    return data


def _select_sources(manifest, source_name=None):
    sources = manifest["sources"]
    if source_name is not None:
        if source_name not in sources:
            known = ", ".join(sorted(sources))
            raise ValueError(f"unknown upstream source '{source_name}' (known: {known})")
        return [(source_name, sources[source_name])]
    return list(sources.items())


def resolve_upstream_target(repo, track, branch, explicit_ref=None):
    """Resolve `(target_ref, target_sha)` for an upstream repo."""
    if explicit_ref:
        ref = str(explicit_ref).strip()
        quoted = urllib.parse.quote(ref, safe="")
        commit = _gh_api(f"repos/{repo}/commits/{quoted}")
        sha = (commit or {}).get("sha")
        if not sha:
            raise RuntimeError(f"could not resolve commit SHA for {repo}@{ref}")
        return ref, sha

    if track == "releases":
        rel = _gh_api(f"repos/{repo}/releases/latest", allow_404=True)
        if isinstance(rel, dict) and rel.get("tag_name"):
            tag = str(rel["tag_name"])
            commit = _gh_api(f"repos/{repo}/commits/{urllib.parse.quote(tag, safe='')}")
            sha = (commit or {}).get("sha")
            if sha:
                return tag, sha
        tags = _gh_api(f"repos/{repo}/tags?per_page=1", allow_404=True)
        if isinstance(tags, list) and tags and tags[0].get("name") and (tags[0].get("commit") or {}).get("sha"):
            return str(tags[0]["name"]), str(tags[0]["commit"]["sha"])

    br = str(branch or "main")
    commit = _gh_api(f"repos/{repo}/commits/{urllib.parse.quote(br, safe='')}")
    sha = (commit or {}).get("sha")
    if not sha:
        raise RuntimeError(f"could not resolve commit SHA for {repo}@{br}")
    return br, sha


def compare_upstream(repo, base_sha, target_sha):
    """Compare `<base_sha>...<target_sha>` cleanly, short-circuiting exact SHA matches."""
    if str(base_sha).lower() == str(target_sha).lower():
        return {"status": "identical", "ahead_by": 0, "commits": [], "files": []}
    comp = _gh_api(f"repos/{repo}/compare/{base_sha}...{target_sha}")
    if not isinstance(comp, dict):
        raise RuntimeError(f"unexpected compare payload from {repo}")
    return comp


def fetch_upstream_blob(repo, rel_path, ref):
    """Fetch UTF-8 file text from GitHub Contents API (`None` if absent at `ref`)."""
    quoted_path = urllib.parse.quote(str(rel_path).lstrip("/"), safe="/")
    quoted_ref = urllib.parse.quote(str(ref), safe="")
    payload = _gh_api(f"repos/{repo}/contents/{quoted_path}?ref={quoted_ref}", allow_404=True)
    if payload is None:
        return None
    if not isinstance(payload, dict) or "content" not in payload:
        raise RuntimeError(f"unexpected blob response for {repo}:{rel_path}@{ref}")
    raw_b64 = str(payload["content"]).replace("\n", "")
    try:
        return base64.b64decode(raw_b64).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as err:
        raise RuntimeError(f"could not decode {repo}:{rel_path}@{ref}: {err}")


def _is_excluded(rel_inside_skill, excludes):
    norm = rel_inside_skill.strip("/")
    for pattern in excludes or []:
        pat = str(pattern).strip("/")
        if norm == pat or norm.endswith("/" + pat):
            return True
    return False


def match_changed_skills(source, compare_files):
    """Map changed upstream files to tracked skills plus discover newly added untracked skills."""
    skills = source.get("skills") or {}
    excludes = source.get("exclude") or []
    ordered_skills = sorted(
        skills.items(),
        key=lambda item: len(str(item[1].get("upstreamDir") or "")),
        reverse=True,
    )

    per_skill = {}
    new_upstream_skills = []
    seen_new_dirs = set()

    def match_path(fpath):
        if not fpath:
            return None
        for skill_name, cfg in ordered_skills:
            up_dir = str(cfg.get("upstreamDir") or "").strip("/")
            loc_dir = str(cfg.get("localDir") or "").strip("/")
            prefix = up_dir + "/"
            if fpath.startswith(prefix):
                rel = fpath[len(prefix):]
                if _is_excluded(rel, excludes):
                    return None
                return skill_name, f"{loc_dir}/{rel}", fpath
        return None

    for fobj in compare_files or []:
        if not isinstance(fobj, dict):
            continue
        fname = fobj.get("filename") or ""
        prev = fobj.get("previous_filename") or ""
        status = fobj.get("status") or "modified"

        hit = match_path(fname)
        prev_hit = match_path(prev) if prev else None

        if hit:
            skill_name, loc_path, up_path = hit
            prev_up = prev_hit[2] if (prev_hit and prev_hit[0] == skill_name) else up_path
            items = per_skill.setdefault(skill_name, [])
            if not any(it["localPath"] == loc_path for it in items):
                items.append({
                    "localPath": loc_path,
                    "upstreamPath": up_path,
                    "upstreamBasePath": prev_up,
                    "status": status,
                })
        elif prev_hit:
            skill_name, loc_path, prev_up = prev_hit
            items = per_skill.setdefault(skill_name, [])
            if not any(it["localPath"] == loc_path for it in items):
                items.append({
                    "localPath": loc_path,
                    "upstreamPath": prev_up,
                    "upstreamBasePath": prev_up,
                    "status": "removed",
                })
        elif status == "added" and fname.startswith("skills/") and fname.endswith("/SKILL.md"):
            skill_dir = os.path.dirname(fname)
            if skill_dir not in seen_new_dirs:
                seen_new_dirs.add(skill_dir)
                new_upstream_skills.append(skill_dir)

    for items in per_skill.values():
        items.sort(key=lambda item: item["localPath"])
    return per_skill, sorted(new_upstream_skills)


def _merge_three_way(local_text, base_text, theirs_text):
    """Run `git merge-file -p` cleanly without mutating the working copy on disk."""
    with tempfile.TemporaryDirectory() as tmpdir:
        p_local = os.path.join(tmpdir, "local")
        p_base = os.path.join(tmpdir, "base")
        p_theirs = os.path.join(tmpdir, "theirs")
        for path, text in ((p_local, local_text), (p_base, base_text), (p_theirs, theirs_text)):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        proc = subprocess.run(
            ["git", "merge-file", "-L", "local", "-L", "upstream-base", "-L", "upstream-new", "-p", p_local, p_base, p_theirs],
            capture_output=True,
            text=True,
        )
        if proc.returncode < 0 or proc.returncode >= 128:
            err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
            raise RuntimeError(f"git merge-file failed: {err}")
        return proc.stdout, proc.returncode


def _check_one_source(src_name, src, explicit_ref=None):
    target_ref, target_sha = resolve_upstream_target(
        src["repo"],
        src.get("track", "releases"),
        src.get("branch", "main"),
        explicit_ref=explicit_ref,
    )
    comp = compare_upstream(src["repo"], src["pinnedSha"], target_sha)
    per_skill, new_skills = match_changed_skills(src, comp.get("files") or [])
    commits = [
        {
            "sha": (c.get("sha") or "")[:7],
            "message": (((c.get("commit") or {}).get("message") or "").splitlines() or [""])[0],
        }
        for c in (comp.get("commits") or [])
    ]
    ahead_by = int(comp.get("ahead_by") or 0)
    compare_status = str(comp.get("status") or "")
    up_to_date = (
        str(src["pinnedSha"]).lower() == str(target_sha).lower()
        or (compare_status == "behind" and ahead_by == 0)
    )
    return {
        "name": src_name,
        "repo": src["repo"],
        "track": src.get("track", "releases"),
        "pinnedRef": src.get("pinnedRef"),
        "pinnedSha": src["pinnedSha"],
        "targetRef": target_ref,
        "targetSha": target_sha,
        "compareStatus": compare_status or ("identical" if up_to_date else "ahead"),
        "upToDate": up_to_date,
        "aheadBy": ahead_by,
        "changedSkills": per_skill,
        "newUpstreamSkills": new_skills,
        "commits": commits,
    }


def _cmd_upstream_check(cfg, args):
    parser = argparse.ArgumentParser(prog="qstack upstream check", allow_abbrev=False)
    parser.add_argument("--source", default=None, help="source key in upstream-skills.json")
    parser.add_argument("--to", dest="target_ref", default=None, help="override target tag/branch/SHA")
    parser.add_argument("--json", dest="as_json", action="store_true", help="emit JSON")
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if not on_path("gh"):
        print("qstack: gh CLI not found on PATH; cannot check upstream repositories", file=sys.stderr)
        return 1

    try:
        manifest_path, _ = find_manifest_path(cfg, require_writable=False)
        manifest = load_manifest(manifest_path)
        selected = _select_sources(manifest, ns.source)
        reports = [_check_one_source(name, src, explicit_ref=ns.target_ref) for name, src in selected]
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2
    except RuntimeError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 1

    if ns.as_json:
        json.dump({"manifest": manifest_path, "sources": reports}, sys.stdout, indent=2, ensure_ascii=False)
        print()
        return 0

    for rep in reports:
        print(f"Source: {rep['name']} ({rep['repo']}, track={rep['track']})")
        print(f"  Pinned: {rep['pinnedRef'] or rep['pinnedSha'][:12]} ({rep['pinnedSha'][:12]})")
        print(f"  Target: {rep['targetRef']} ({rep['targetSha'][:12]})  ahead={rep['aheadBy']}")
        if rep["upToDate"]:
            note = " (pinned ahead of target ref)" if rep.get("compareStatus") == "behind" else ""
            print(f"  Status: up to date{note}")
            continue
        if rep["changedSkills"]:
            print(f"  Tracked skills with upstream changes ({len(rep['changedSkills'])}):")
            for sname in sorted(rep["changedSkills"]):
                files = ", ".join(os.path.basename(it["localPath"]) for it in rep["changedSkills"][sname])
                print(f"    - {sname:18} ({files})")
        else:
            print("  Tracked skills with upstream changes: none (upstream commits touched other paths)")
        if rep["newUpstreamSkills"]:
            print(f"  New untracked upstream skills ({len(rep['newUpstreamSkills'])}): {', '.join(rep['newUpstreamSkills'])}")
        print("  Next steps:")
        print(f"    qstack upstream diff --source {rep['name']}" + (f" --to {ns.target_ref}" if ns.target_ref else ""))
        print(f"    qstack upstream sync --source {rep['name']}" + (f" --to {ns.target_ref}" if ns.target_ref else "") + " [--apply]")
    return 0


def _resolve_single_source_and_skills(cfg, args, prog, allow_apply_flags=False):
    parser = argparse.ArgumentParser(prog=prog, allow_abbrev=False)
    parser.add_argument("skills", nargs="*", help="optional skill names to filter")
    parser.add_argument("--source", default=None, help="source key in upstream-skills.json")
    parser.add_argument("--to", dest="target_ref", default=None, help="override target tag/branch/SHA")
    if allow_apply_flags:
        parser.add_argument("--apply", action="store_true", help="write merged files (and conflict markers) to checkout")
        parser.add_argument("--mark-synced", action="store_true", help="update pinnedRef/pinnedSha in upstream-skills.json without editing skills")
        parser.add_argument("--json", dest="as_json", action="store_true", help="emit JSON")
    ns = parser.parse_args(args)
    return ns


def _pick_source(manifest, source_name):
    selected = _select_sources(manifest, source_name)
    if len(selected) > 1:
        names = ", ".join(n for n, _ in selected)
        raise ValueError(f"multiple sources in manifest ({names}); pass --source <name>")
    return selected[0]


def _filter_changed_skills(changed_map, source, requested):
    if not requested:
        return dict(changed_map)
    known = source["skills"]
    for name in requested:
        if name not in known:
            raise ValueError(f"unknown tracked skill '{name}' (known: {', '.join(sorted(known))})")
    return {name: changed_map[name] for name in requested if name in changed_map}


def _cmd_upstream_diff(cfg, args):
    try:
        ns = _resolve_single_source_and_skills(cfg, args, "qstack upstream diff", allow_apply_flags=False)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if not on_path("gh"):
        print("qstack: gh CLI not found on PATH; cannot fetch upstream diff", file=sys.stderr)
        return 1

    try:
        manifest_path, _ = find_manifest_path(cfg, require_writable=False)
        manifest = load_manifest(manifest_path)
        src_name, src = _pick_source(manifest, ns.source)
        rep = _check_one_source(src_name, src, explicit_ref=ns.target_ref)
        selected_map = _filter_changed_skills(rep["changedSkills"], src, ns.skills)
        if not selected_map:
            print(f"No upstream skill diffs for {src_name} ({rep['pinnedSha'][:12]}..{rep['targetSha'][:12]}).")
            return 0
        for skill_name in sorted(selected_map):
            for item in selected_map[skill_name]:
                base_text = fetch_upstream_blob(src["repo"], item["upstreamBasePath"], rep["pinnedSha"]) if item["status"] != "added" else ""
                theirs_text = fetch_upstream_blob(src["repo"], item["upstreamPath"], rep["targetSha"]) if item["status"] != "removed" else ""
                diff_lines = difflib.unified_diff(
                    (base_text or "").splitlines(keepends=True),
                    (theirs_text or "").splitlines(keepends=True),
                    fromfile=f"upstream-base/{item['upstreamBasePath']} ({rep['pinnedSha'][:7]})",
                    tofile=f"upstream-new/{item['upstreamPath']} ({rep['targetRef']})",
                )
                sys.stdout.writelines(diff_lines)
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2
    except RuntimeError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 1
    return 0


def _update_pinned_in_manifest(manifest_path, src_name, target_ref, target_sha):
    manifest = copy.deepcopy(read_json(manifest_path))
    manifest["sources"][src_name]["pinnedRef"] = target_ref
    manifest["sources"][src_name]["pinnedSha"] = target_sha
    write_atomic(manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")


def _save_patch_bundle(patch_dir, rel_path, diff_text):
    out_path = os.path.join(patch_dir, rel_path + ".patch")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(diff_text)
    return out_path


def _cmd_upstream_sync(cfg, args):
    try:
        ns = _resolve_single_source_and_skills(cfg, args, "qstack upstream sync", allow_apply_flags=True)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if not on_path("gh"):
        print("qstack: gh CLI not found on PATH; cannot sync upstream skills", file=sys.stderr)
        return 1

    need_write = bool(ns.apply or ns.mark_synced)
    try:
        manifest_path, root_dir = find_manifest_path(cfg, require_writable=need_write)
        manifest = load_manifest(manifest_path)
        src_name, src = _pick_source(manifest, ns.source)
        rep = _check_one_source(src_name, src, explicit_ref=ns.target_ref)

        if ns.mark_synced:
            _update_pinned_in_manifest(manifest_path, src_name, rep["targetRef"], rep["targetSha"])
            payload = {
                "source": src_name,
                "markedSynced": True,
                "pinnedRef": rep["targetRef"],
                "pinnedSha": rep["targetSha"],
                "manifest": manifest_path,
            }
            if ns.as_json:
                json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
                print()
            else:
                print(f"Updated {manifest_path}: {src_name} pinned at {rep['targetRef']} ({rep['targetSha'][:12]}).")
            return 0

        selected_map = _filter_changed_skills(rep["changedSkills"], src, ns.skills)
        safe_ref = re.sub(r"[^A-Za-z0-9._-]+", "-", str(rep["targetRef"])).strip("-") or rep["targetSha"][:12]
        patch_dir = os.path.join(tempfile.gettempdir(), "qstack-upstream", f"{src_name}-{safe_ref}")

        results = []
        conflicts = 0
        delete_reviews = 0

        for skill_name in sorted(selected_map):
            for item in selected_map[skill_name]:
                local_rel = item["localPath"]
                local_abs = os.path.join(root_dir, local_rel)
                has_local = os.path.isfile(local_abs)
                local_text = ""
                if has_local:
                    with open(local_abs, encoding="utf-8", errors="replace") as fh:
                        local_text = fh.read()

                base_text = (
                    fetch_upstream_blob(src["repo"], item["upstreamBasePath"], rep["pinnedSha"])
                    if item["status"] != "added"
                    else None
                )
                theirs_text = (
                    fetch_upstream_blob(src["repo"], item["upstreamPath"], rep["targetSha"])
                    if item["status"] != "removed"
                    else None
                )
                upstream_patch = "".join(
                    difflib.unified_diff(
                        (base_text or "").splitlines(keepends=True),
                        (theirs_text or "").splitlines(keepends=True),
                        fromfile=f"upstream-base/{item['upstreamBasePath']}",
                        tofile=f"upstream-new/{item['upstreamPath']}",
                    )
                )

                entry = {
                    "skill": skill_name,
                    "localPath": local_rel,
                    "upstreamPath": item["upstreamPath"],
                    "status": None,
                    "conflictCount": 0,
                    "patchFile": None,
                }
                merged_text = None

                if base_text is not None and theirs_text is None:
                    entry["status"] = "REVIEW-DELETE" if has_local else "UNCHANGED"
                    if has_local:
                        delete_reviews += 1
                elif base_text is None and theirs_text is not None:
                    if not has_local:
                        entry["status"] = "ADD"
                        merged_text = theirs_text
                    elif local_text == theirs_text:
                        entry["status"] = "UNCHANGED"
                    else:
                        entry["status"] = "CONFLICT"
                        entry["conflictCount"] = 1
                        conflicts += 1
                        merged_text = (
                            f"<<<<<<< local\n{local_text}"
                            f"{'' if local_text.endswith(chr(10)) else chr(10)}"
                            f"=======\n{theirs_text}"
                            f"{'' if theirs_text.endswith(chr(10)) else chr(10)}"
                            f">>>>>>> upstream-new\n"
                        )
                elif base_text is not None and theirs_text is not None:
                    if not has_local:
                        entry["status"] = "ADD"
                        merged_text = theirs_text
                    elif base_text == theirs_text:
                        entry["status"] = "UNCHANGED"
                    else:
                        merged_text, n_conflicts = _merge_three_way(local_text, base_text, theirs_text)
                        if n_conflicts == 0:
                            entry["status"] = "UNCHANGED" if merged_text == local_text else "CLEAN"
                        else:
                            entry["status"] = "CONFLICT"
                            entry["conflictCount"] = n_conflicts
                            conflicts += 1
                else:
                    entry["status"] = "UNCHANGED"

                if ns.apply:
                    if upstream_patch:
                        entry["patchFile"] = _save_patch_bundle(patch_dir, local_rel, upstream_patch)
                    if entry["status"] in ("CLEAN", "ADD", "CONFLICT") and merged_text is not None:
                        write_atomic(local_abs, merged_text)

                results.append(entry)

        manifest_updated = False
        if ns.apply and not ns.skills and conflicts == 0 and delete_reviews == 0:
            _update_pinned_in_manifest(manifest_path, src_name, rep["targetRef"], rep["targetSha"])
            manifest_updated = True

        payload = {
            "source": src_name,
            "repo": src["repo"],
            "applied": bool(ns.apply),
            "dryRun": not ns.apply,
            "pinnedRef": rep["targetRef"] if manifest_updated else rep["pinnedRef"],
            "pinnedSha": rep["targetSha"] if manifest_updated else rep["pinnedSha"],
            "targetRef": rep["targetRef"],
            "targetSha": rep["targetSha"],
            "manifestUpdated": manifest_updated,
            "conflicts": conflicts,
            "deleteReviews": delete_reviews,
            "patchDir": patch_dir if (ns.apply and results) else None,
            "files": results,
        }
        if ns.as_json:
            json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
            print()
            return 0

        prefix = "" if ns.apply else "[dry-run] "
        print(f"{prefix}Sync {src_name}: {rep['pinnedRef'] or rep['pinnedSha'][:12]} ({rep['pinnedSha'][:12]}) -> {rep['targetRef']} ({rep['targetSha'][:12]})")
        if not results:
            print("  (no tracked skill files changed)")
        for item in results:
            extra = f" ({item['conflictCount']} conflict(s))" if item["conflictCount"] else ""
            print(f"  {item['status']:13} {item['localPath']}{extra}")
        if ns.apply:
            if results:
                print(f"Saved pure upstream patches under {patch_dir}")
            if manifest_updated:
                print(f"Updated {manifest_path} to {rep['targetRef']} ({rep['targetSha'][:12]}).")
            else:
                why = []
                if ns.skills:
                    why.append("partial skill filter applied")
                if conflicts:
                    why.append(f"{conflicts} conflict(s) to resolve")
                if delete_reviews:
                    why.append(f"{delete_reviews} upstream deletion(s) to review")
                reason_txt = ", ".join(why) if why else "manual check needed"
                print(f"Left pinnedSha unchanged ({reason_txt}). After resolving, mark synced with:")
                print(f"  qstack upstream sync --source {src_name} --to {rep['targetRef']} --mark-synced")
        else:
            print("Re-run with `--apply` inside your qstack worktree to write clean merges and conflict markers.")
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2
    except RuntimeError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 1
    return 0


def cmd_upstream(cfg, args):
    """Inspect upstream skill drift (`check`, `diff`) and 3-way merge updates (`sync`)."""
    parser = argparse.ArgumentParser(prog="qstack upstream", allow_abbrev=False)
    parser.add_argument("action", nargs="?", choices=("check", "diff", "sync"), help="check | diff | sync")
    parser.add_argument("rest", nargs=argparse.REMAINDER)
    if not args or args[0] in ("-h", "--help", "help"):
        print(
            "usage: qstack upstream <check|diff|sync> [options]\n\n"
            "Subcommands:\n"
            "  check [--source NAME] [--to REF] [--json]\n"
            "  diff [SKILL...] [--source NAME] [--to REF]\n"
            "  sync [SKILL...] [--source NAME] [--to REF] [--apply] [--mark-synced] [--json]"
        )
        return 0 if args and args[0] in ("-h", "--help", "help") else 2

    action = args[0]
    rest = args[1:]
    if action == "check":
        return _cmd_upstream_check(cfg, rest)
    if action == "diff":
        return _cmd_upstream_diff(cfg, rest)
    if action == "sync":
        return _cmd_upstream_sync(cfg, rest)
    print(f"qstack upstream: unknown subcommand '{action}' (expected check, diff, or sync)", file=sys.stderr)
    return 2


def _read_installed_plugin_version():
    plugin_json = os.path.join(PLUGIN_ROOT, ".claude-plugin", "plugin.json")
    try:
        return str((read_json(plugin_json) or {}).get("version") or "unknown")
    except (OSError, ValueError):
        return "unknown"


def _discover_newest_qstack_cli():
    home = os.path.expanduser("~")
    patterns = [
        os.path.join(home, ".claude", "plugins", "cache", "qstack", "qstack", "*", "bin", "qstack"),
        os.path.join(home, ".codex", "plugins", "cache", "qstack", "qstack", "*", "bin", "qstack"),
    ]
    candidates = []
    for pat in patterns:
        for cli_path in glob.glob(pat):
            if not os.path.isfile(cli_path):
                continue
            ver_dir = os.path.basename(os.path.dirname(os.path.dirname(cli_path)))
            candidates.append((parse_version_tuple(ver_dir), ver_dir, cli_path))
    if not candidates:
        return None, os.path.join(PLUGIN_ROOT, "bin", "qstack")
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1], candidates[0][2]


def _effective_installed_version():
    installed_ver = _read_installed_plugin_version()
    newest_ver, newest_cli = _discover_newest_qstack_cli()
    if newest_ver and parse_version_tuple(newest_ver) > parse_version_tuple(installed_ver):
        return newest_ver, newest_cli
    return installed_ver, newest_cli


def resolve_upgrade_state_dir():
    """Directory holding auto-upgrade state, lock, and log files."""
    override = os.environ.get("QSTACK_UPGRADE_STATE_DIR")
    if override and override.strip():
        return os.path.abspath(os.path.expanduser(override.strip()))
    return os.path.expanduser(os.path.join("~", ".claude", "qstack"))


def _upgrade_state_paths():
    base = resolve_upgrade_state_dir()
    return (
        os.path.join(base, "upgrade-state.json"),
        os.path.join(base, "upgrade.lock"),
        os.path.join(base, "upgrade.log"),
        os.path.join(base, "upgrade-spawn.stamp"),
    )


def read_upgrade_state(state_path=None):
    path = state_path or _upgrade_state_paths()[0]
    if not os.path.isfile(path):
        return {}
    try:
        data = read_json(path)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_upgrade_state(state, state_path=None):
    path = state_path or _upgrade_state_paths()[0]
    write_atomic(path, json.dumps(state, indent=2, ensure_ascii=False) + "\n", mode=0o600)


def is_dev_checkout(root=PLUGIN_ROOT):
    """True when running directly from a git checkout/worktree rather than an installed plugin cache."""
    return os.path.exists(os.path.join(root, ".git"))


def resolve_auto_upgrade_config(cfg):
    """Return `(mode, interval_hours)` from effective config (`None` signals an invalid value)."""
    autonomy = (cfg.data.get("autonomy") or {}) if hasattr(cfg, "data") else {}
    raw_mode = autonomy.get("autoUpgrade", "auto")
    if raw_mode is False:
        mode = "off"
    elif isinstance(raw_mode, str):
        norm = raw_mode.strip().lower()
        mode = norm if norm in AUTO_UPGRADE_MODES else None
    else:
        mode = None

    raw_interval = autonomy.get("autoUpgradeIntervalHours", 24)
    if isinstance(raw_interval, int) and not isinstance(raw_interval, bool) and raw_interval >= 1:
        interval_hours = raw_interval
    else:
        interval_hours = None
    return mode, interval_hours


def _cooldown_seconds(state, interval_hours):
    interval_sec = max(1, int(interval_hours)) * 3600
    if state.get("lastOutcome") in ("check_failed", "failed"):
        return min(interval_sec, AUTO_UPGRADE_FAILURE_BACKOFF_SECONDS)
    return interval_sec


def _is_within_cooldown(state, interval_hours, now=None):
    now_ts = time.time() if now is None else float(now)
    last_epoch = state.get("lastCheckEpoch")
    if not isinstance(last_epoch, (int, float)) or isinstance(last_epoch, bool):
        return False
    elapsed = now_ts - float(last_epoch)
    return 0 <= elapsed < _cooldown_seconds(state, interval_hours)


def _check_remote_version():
    remote_ver = None
    remote_sha = None
    remote_error = None
    if on_path("gh"):
        try:
            pj = fetch_upstream_blob(QSTACK_REPO_SLUG, ".claude-plugin/plugin.json", "main")
            if pj:
                remote_ver = str((json.loads(pj) or {}).get("version") or "") or None
            _, remote_sha = resolve_upstream_target(QSTACK_REPO_SLUG, "branch", "main")
        except (RuntimeError, ValueError) as err:
            remote_error = str(err)
    else:
        remote_error = "gh CLI not on PATH"
    return remote_ver, remote_sha, remote_error


def _has_stale_antigravity_wrappers(repo_dir, expected_ver):
    """True when `<repo_dir>/.agents/skills/` contains any qstack wrapper whose version differs."""
    if not repo_dir:
        return False
    skills_dir = os.path.join(repo_dir, ".agents", "skills")
    if not os.path.isdir(skills_dir):
        return False
    from lib.adapters import QSTACK_VERSION_RE, get_plugin_version, is_qstack_antigravity_wrapper

    dash_root, _ = resolve_dashboard_root(allow_dev_checkout=True)
    dash_ver = get_plugin_version(dash_root) if dash_root else expected_ver
    try:
        entries = sorted(os.listdir(skills_dir))
    except OSError:
        return False
    for sname in entries:
        wfile = os.path.join(skills_dir, sname, "SKILL.md")
        if not os.path.isfile(wfile):
            continue
        try:
            with open(wfile, encoding="utf-8", errors="replace") as fh:
                wtext = fh.read()
        except OSError:
            continue
        if not is_qstack_antigravity_wrapper(wtext):
            continue
        want = dash_ver if sname == "dashboard" else expected_ver
        match = QSTACK_VERSION_RE.search(wtext)
        actual = match.group(1) if match else "unversioned"
        if actual != want:
            return True
    return False


def _run_upgrade_step(steps, name, cmd, dry_run=False):
    if dry_run:
        steps.append({"step": name, "status": "dry-run", "command": " ".join(cmd), "output": None})
        return True
    proc = run_cmd(cmd)
    out = (proc.stdout or proc.stderr or "").strip()
    steps.append({
        "step": name,
        "status": "ok" if proc.returncode == 0 else "failed",
        "command": " ".join(cmd),
        "output": out,
    })
    return proc.returncode == 0


def _resolve_upgrade_target_repo(cfg, repo_arg):
    if repo_arg:
        target_repo = os.path.abspath(os.path.expanduser(repo_arg))
        if not os.path.isdir(target_repo):
            raise ValueError(f"--repo {repo_arg!r} is not an existing directory")
        return target_repo
    if cfg.main_checkout and os.path.isdir(os.path.join(cfg.main_checkout, ".agents")):
        return cfg.main_checkout
    return None


def _execute_upgrade_steps(cfg, *, target_repo, skip_claude=False, skip_codex=False, skip_antigravity=False, dry_run=False):
    steps = []
    all_ok = True
    dash_caches = discover_dashboard_caches()

    if not skip_claude and on_path("claude"):
        ok1 = _run_upgrade_step(steps, "claude-marketplace", ["claude", "plugin", "marketplace", "update", "qstack"], dry_run=dry_run)
        ok2 = _run_upgrade_step(steps, "claude-plugin", ["claude", "plugin", "update", "qstack@qstack"], dry_run=dry_run)
        all_ok = all_ok and ok1 and ok2
        if dash_caches["claude"]:
            ok3 = _run_upgrade_step(steps, "claude-dashboard-plugin", ["claude", "plugin", "update", "qstack-dashboard@qstack"], dry_run=dry_run)
            all_ok = all_ok and ok3
    elif not skip_claude:
        steps.append({"step": "claude", "status": "skipped", "command": None, "output": "claude CLI not on PATH"})

    if not skip_codex and on_path("codex"):
        ok1 = _run_upgrade_step(steps, "codex-marketplace", ["codex", "plugin", "marketplace", "upgrade", "qstack"], dry_run=dry_run)
        ok2 = _run_upgrade_step(steps, "codex-plugin", ["codex", "plugin", "add", "qstack@qstack", "--json"], dry_run=dry_run)
        all_ok = all_ok and ok1 and ok2
        if dash_caches["codex"]:
            ok3 = _run_upgrade_step(steps, "codex-dashboard-plugin", ["codex", "plugin", "add", "qstack-dashboard@qstack", "--json"], dry_run=dry_run)
            all_ok = all_ok and ok3
    elif not skip_codex:
        steps.append({"step": "codex", "status": "skipped", "command": None, "output": "codex CLI not on PATH"})

    newest_ver, newest_cli = _discover_newest_qstack_cli()
    has_codex_state = on_path("codex") or os.path.isfile(os.path.expanduser(os.path.join("~", ".codex", "hooks.json")))
    if not skip_codex and has_codex_state:
        cmd = [sys.executable, "-I", newest_cli, "setup-codex"]
        if dry_run:
            cmd.append("--dry-run")
        ok = _run_upgrade_step(steps, "setup-codex", cmd, dry_run=False)
        all_ok = all_ok and ok
    elif not skip_codex:
        steps.append({"step": "setup-codex", "status": "skipped", "command": None, "output": "codex not installed/configured"})

    if not skip_antigravity and target_repo:
        cmd = [sys.executable, "-I", newest_cli, "sync-antigravity", "--repo", target_repo]
        if dry_run:
            cmd.append("--dry-run")
        ok = _run_upgrade_step(steps, "sync-antigravity", cmd, dry_run=False)
        all_ok = all_ok and ok
    elif not skip_antigravity:
        steps.append({"step": "sync-antigravity", "status": "skipped", "command": None, "output": "no .agents repo targeted"})

    return steps, all_ok, newest_ver, newest_cli


def _first_step_error(steps):
    for st in steps:
        if st.get("status") == "failed":
            detail = st.get("output") or "failed"
            return f"{st.get('step')}: {detail}"
    return None


def _record_synced_repo(state, target_repo, version_str):
    if not target_repo:
        return
    synced = state.get("syncedRepos")
    if not isinstance(synced, dict):
        synced = {}
    synced[os.path.realpath(target_repo)] = version_str
    state["syncedRepos"] = synced


def maybe_start_background_upgrade(cfg):
    """Non-blocking SessionStart helper: returns an optional 1-line notice and spawns detached auto-upgrade when due.

    Never performs network I/O synchronously and never raises into `session-context`.
    """
    try:
        no_auto = os.environ.get("QSTACK_NO_AUTO_UPGRADE", "").strip().lower()
        if no_auto in ("1", "true", "yes"):
            return None
        mode, interval_hours = resolve_auto_upgrade_config(cfg)
        if mode not in ("auto", "notify") or interval_hours is None:
            return None
        if is_dev_checkout(PLUGIN_ROOT) and os.environ.get("QSTACK_AUTO_UPGRADE_ALLOW_DEV", "").strip() != "1":
            return None

        state_path, _, log_path, spawn_stamp = _upgrade_state_paths()
        state = read_upgrade_state(state_path)
        installed_ver, _ = _effective_installed_version()
        remote_ver = state.get("remoteVersion")
        has_newer = bool(
            remote_ver and parse_version_tuple(remote_ver) > parse_version_tuple(installed_ver)
        )

        notice = None
        if mode == "notify" and has_newer:
            notice = f"- **Update available:** `qstack` v{installed_ver} -> v{remote_ver}; run `qstack upgrade` to update."
        elif mode == "auto" and state.get("lastOutcome") == "failed" and has_newer:
            notice = (
                f"- **Auto-upgrade notice:** background update to `qstack` v{remote_ver} did not finish; "
                "run `qstack upgrade --status` or `qstack upgrade`."
            )

        target_repo = None
        if cfg.main_checkout and os.path.isdir(os.path.join(cfg.main_checkout, ".agents")):
            target_repo = cfg.main_checkout

        need_check = not _is_within_cooldown(state, interval_hours)
        need_wrapper_sync = bool(
            mode == "auto" and target_repo and _has_stale_antigravity_wrappers(target_repo, installed_ver)
        )
        if not (need_check or need_wrapper_sync):
            return notice

        now_ts = time.time()
        if os.path.isfile(spawn_stamp):
            try:
                if 0 <= now_ts - os.path.getmtime(spawn_stamp) < AUTO_UPGRADE_SPAWN_DEBOUNCE_SECONDS:
                    return notice
            except OSError:
                pass

        state_dir = os.path.dirname(log_path)
        os.makedirs(state_dir, exist_ok=True)
        write_atomic(spawn_stamp, f"{int(now_ts)}\n", mode=0o600)
        if os.path.isfile(log_path):
            try:
                if os.path.getsize(log_path) > AUTO_UPGRADE_MAX_LOG_BYTES:
                    os.unlink(log_path)
            except OSError:
                pass

        cmd = [sys.executable, "-I", os.path.join(PLUGIN_ROOT, "bin", "qstack"), "upgrade", "--auto"]
        if target_repo:
            cmd.extend(["--repo", target_repo])
        with open(log_path, "a", encoding="utf-8") as log_fh:
            subprocess.Popen(
                cmd,
                cwd=cfg.main_checkout or cfg.cwd,
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=log_fh,
                start_new_session=True,
            )
        return notice
    except Exception:
        return None


def _emit_auto_upgrade_output(payload, as_json, dry_run=False):
    if as_json:
        json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
        print()
        return
    prefix = "[dry-run] " if dry_run else ""
    outcome = payload["outcome"]
    mode = payload["mode"]
    before = payload.get("installedBefore") or "unknown"
    after = payload.get("installedAfter") or before
    remote = payload.get("remoteVersion")
    if outcome == "disabled":
        print(f"{prefix}qstack upgrade --auto: disabled (autonomy.autoUpgrade=off)")
    elif outcome == "locked":
        print(f"{prefix}qstack upgrade --auto: skipped (another upgrade is already running)")
    elif outcome == "cooldown":
        print(f"{prefix}qstack upgrade --auto: skipped (within {payload.get('intervalHours')}h cooldown; use --force to check now)")
    elif outcome == "up_to_date":
        print(f"{prefix}qstack upgrade --auto ({mode}): up to date (v{before})")
    elif outcome == "notified":
        print(f"{prefix}qstack upgrade --auto (notify): update available v{before} -> v{remote} (`qstack upgrade`)")
    elif outcome == "synced_wrappers":
        print(f"{prefix}qstack upgrade --auto ({mode}): refreshed Antigravity wrappers for v{after}")
    elif outcome == "upgraded":
        print(f"{prefix}qstack upgrade --auto: upgraded v{before} -> v{after}")
    elif outcome == "check_failed":
        print(f"{prefix}qstack upgrade --auto ({mode}): version check failed ({payload.get('error')})")
    else:
        print(f"{prefix}qstack upgrade --auto ({mode}): {outcome} ({payload.get('error') or 'see steps'})")
    for st in payload.get("steps") or []:
        print(f"  {st['status']:8} {st['step']}")
        if st["status"] == "failed" and st.get("output"):
            print(f"    {st['output']}")


def _cmd_upgrade_status(cfg, ns):
    state_path, _, log_path, _ = _upgrade_state_paths()
    mode, interval_hours = resolve_auto_upgrade_config(cfg)
    installed_ver, newest_cli = _effective_installed_version()
    state = read_upgrade_state(state_path)
    remote_ver = state.get("remoteVersion")
    update_available = bool(
        remote_ver and parse_version_tuple(remote_ver) > parse_version_tuple(installed_ver)
    )
    cooldown_active = bool(interval_hours and _is_within_cooldown(state, interval_hours))
    payload = {
        "mode": mode,
        "intervalHours": interval_hours,
        "installedVersion": installed_ver,
        "newestCli": newest_cli,
        "remoteVersion": remote_ver,
        "remoteSha": state.get("remoteSha"),
        "updateAvailable": update_available,
        "cooldownActive": cooldown_active,
        "lastCheckAt": state.get("lastCheckAt"),
        "lastAttemptAt": state.get("lastAttemptAt"),
        "lastUpgradeAt": state.get("lastUpgradeAt"),
        "lastOutcome": state.get("lastOutcome"),
        "upgradedFrom": state.get("upgradedFrom"),
        "upgradedTo": state.get("upgradedTo"),
        "lastError": state.get("lastError"),
        "statePath": state_path,
        "logPath": log_path,
    }
    if ns.as_json:
        json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
        print()
    else:
        print(f"Auto-upgrade mode: {mode or 'invalid'}")
        print(f"Check interval:    {interval_hours}h" if interval_hours is not None else "Check interval:    invalid")
        print(f"Installed version: v{installed_ver}")
        if remote_ver:
            status_note = " (update available)" if update_available else " (up to date)"
            print(f"Last known remote: v{remote_ver}{status_note}")
        else:
            print("Last known remote: (not checked yet)")
        print(f"Last check:        {state.get('lastCheckAt') or 'never'}")
        print(f"Last outcome:      {state.get('lastOutcome') or 'none'}")
        if state.get("lastUpgradeAt"):
            print(f"Last upgrade:      {state.get('lastUpgradeAt')} (v{state.get('upgradedFrom') or '?'} -> v{state.get('upgradedTo') or '?'})")
        if state.get("lastError"):
            print(f"Last error:        {state.get('lastError')}")
        print(f"State file:        {state_path}")
        print(f"Background log:    {log_path}")
    return 0


def _cmd_upgrade_auto(cfg, ns):
    mode, interval_hours = resolve_auto_upgrade_config(cfg)
    installed_ver, newest_cli = _effective_installed_version()
    if mode == "off":
        payload = {
            "mode": "off",
            "intervalHours": interval_hours,
            "installedBefore": installed_ver,
            "installedAfter": installed_ver,
            "remoteVersion": None,
            "outcome": "disabled",
            "steps": [],
            "ok": True,
            "error": None,
        }
        _emit_auto_upgrade_output(payload, ns.as_json, dry_run=ns.dry_run)
        return 0
    if mode not in ("auto", "notify") or interval_hours is None:
        print(
            "qstack upgrade --auto: invalid autonomy.autoUpgrade or autonomy.autoUpgradeIntervalHours; "
            "run `qstack doctor` to inspect",
            file=sys.stderr,
        )
        return 1

    try:
        target_repo = _resolve_upgrade_target_repo(cfg, ns.repo)
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2

    state_path, lock_path, _, _ = _upgrade_state_paths()

    def _run_locked():
        now_ts = time.time()
        now_iso = utc_now_iso()
        state = read_upgrade_state(state_path)
        within_cooldown = (not ns.force) and _is_within_cooldown(state, interval_hours, now=now_ts)

        def _sync_stale_wrappers(current_ver, remote_ver=None, remote_sha=None, update_check_ts=False):
            steps = []
            cmd = [sys.executable, "-I", newest_cli, "sync-antigravity", "--repo", target_repo]
            if ns.dry_run:
                cmd.append("--dry-run")
            ok = _run_upgrade_step(steps, "sync-antigravity", cmd, dry_run=False)
            outcome = "synced_wrappers" if ok else "failed"
            err_msg = None if ok else _first_step_error(steps)
            if not ns.dry_run:
                if update_check_ts:
                    state["lastCheckAt"] = now_iso
                    state["lastCheckEpoch"] = now_ts
                if remote_ver is not None:
                    state["remoteVersion"] = remote_ver
                    state["remoteSha"] = remote_sha
                state["installedVersion"] = current_ver
                state["lastOutcome"] = outcome
                state["lastError"] = err_msg
                if ok:
                    _record_synced_repo(state, target_repo, current_ver)
                write_upgrade_state(state, state_path)
                emit_event(cfg, "upgrade.auto", {
                    "mode": mode,
                    "outcome": outcome,
                    "installedVersion": current_ver,
                    "remoteVersion": remote_ver or state.get("remoteVersion"),
                    "targetRepo": target_repo,
                    "error": err_msg,
                })
            payload = {
                "mode": mode,
                "intervalHours": interval_hours,
                "installedBefore": current_ver,
                "installedAfter": current_ver,
                "remoteVersion": remote_ver or state.get("remoteVersion"),
                "targetRepo": target_repo,
                "outcome": outcome,
                "steps": steps,
                "ok": ok,
                "error": err_msg,
            }
            _emit_auto_upgrade_output(payload, ns.as_json, dry_run=ns.dry_run)
            return 0 if ok else 1

        if within_cooldown:
            if (
                mode == "auto"
                and not ns.skip_antigravity
                and target_repo
                and _has_stale_antigravity_wrappers(target_repo, installed_ver)
            ):
                return _sync_stale_wrappers(installed_ver)
            payload = {
                "mode": mode,
                "intervalHours": interval_hours,
                "installedBefore": installed_ver,
                "installedAfter": installed_ver,
                "remoteVersion": state.get("remoteVersion"),
                "targetRepo": target_repo,
                "outcome": "cooldown",
                "steps": [],
                "ok": True,
                "error": None,
            }
            _emit_auto_upgrade_output(payload, ns.as_json, dry_run=ns.dry_run)
            return 0

        remote_ver, remote_sha, remote_error = _check_remote_version()
        if remote_ver is None:
            if not ns.dry_run:
                state["lastCheckAt"] = now_iso
                state["lastCheckEpoch"] = now_ts
                state["installedVersion"] = installed_ver
                state["lastOutcome"] = "check_failed"
                state["lastError"] = remote_error
                write_upgrade_state(state, state_path)
                emit_event(cfg, "upgrade.auto", {
                    "mode": mode,
                    "outcome": "check_failed",
                    "installedVersion": installed_ver,
                    "error": remote_error,
                })
            payload = {
                "mode": mode,
                "intervalHours": interval_hours,
                "installedBefore": installed_ver,
                "installedAfter": installed_ver,
                "remoteVersion": None,
                "targetRepo": target_repo,
                "outcome": "check_failed",
                "steps": [],
                "ok": False,
                "error": remote_error,
            }
            _emit_auto_upgrade_output(payload, ns.as_json, dry_run=ns.dry_run)
            return 1

        update_available = parse_version_tuple(remote_ver) > parse_version_tuple(installed_ver)
        if not update_available:
            if (
                mode == "auto"
                and not ns.skip_antigravity
                and target_repo
                and _has_stale_antigravity_wrappers(target_repo, installed_ver)
            ):
                return _sync_stale_wrappers(installed_ver, remote_ver=remote_ver, remote_sha=remote_sha, update_check_ts=True)
            if not ns.dry_run:
                state["lastCheckAt"] = now_iso
                state["lastCheckEpoch"] = now_ts
                state["installedVersion"] = installed_ver
                state["remoteVersion"] = remote_ver
                state["remoteSha"] = remote_sha
                state["lastOutcome"] = "up_to_date"
                state["lastError"] = None
                write_upgrade_state(state, state_path)
                emit_event(cfg, "upgrade.auto", {
                    "mode": mode,
                    "outcome": "up_to_date",
                    "installedVersion": installed_ver,
                    "remoteVersion": remote_ver,
                })
            payload = {
                "mode": mode,
                "intervalHours": interval_hours,
                "installedBefore": installed_ver,
                "installedAfter": installed_ver,
                "remoteVersion": remote_ver,
                "targetRepo": target_repo,
                "outcome": "up_to_date",
                "steps": [],
                "ok": True,
                "error": None,
            }
            _emit_auto_upgrade_output(payload, ns.as_json, dry_run=ns.dry_run)
            return 0

        if mode == "notify":
            if not ns.dry_run:
                state["lastCheckAt"] = now_iso
                state["lastCheckEpoch"] = now_ts
                state["installedVersion"] = installed_ver
                state["remoteVersion"] = remote_ver
                state["remoteSha"] = remote_sha
                state["lastOutcome"] = "notified"
                state["lastError"] = None
                write_upgrade_state(state, state_path)
                emit_event(cfg, "upgrade.auto", {
                    "mode": "notify",
                    "outcome": "notified",
                    "installedVersion": installed_ver,
                    "remoteVersion": remote_ver,
                })
            payload = {
                "mode": "notify",
                "intervalHours": interval_hours,
                "installedBefore": installed_ver,
                "installedAfter": installed_ver,
                "remoteVersion": remote_ver,
                "targetRepo": target_repo,
                "outcome": "notified",
                "steps": [],
                "ok": True,
                "error": None,
            }
            _emit_auto_upgrade_output(payload, ns.as_json, dry_run=ns.dry_run)
            return 0

        steps, all_ok, newest_ver, _ = _execute_upgrade_steps(
            cfg,
            target_repo=target_repo,
            skip_claude=ns.skip_claude,
            skip_codex=ns.skip_codex,
            skip_antigravity=ns.skip_antigravity,
            dry_run=ns.dry_run,
        )
        after_ver = newest_ver or installed_ver
        outcome = "upgraded" if all_ok else "failed"
        err_msg = None if all_ok else _first_step_error(steps)
        if not ns.dry_run:
            state["lastCheckAt"] = now_iso
            state["lastCheckEpoch"] = now_ts
            state["lastAttemptAt"] = now_iso
            state["installedVersion"] = after_ver
            state["remoteVersion"] = remote_ver
            state["remoteSha"] = remote_sha
            state["lastOutcome"] = outcome
            state["lastError"] = err_msg
            if all_ok:
                state["lastUpgradeAt"] = now_iso
                state["upgradedFrom"] = installed_ver
                state["upgradedTo"] = after_ver
                if not ns.skip_antigravity and target_repo:
                    _record_synced_repo(state, target_repo, after_ver)
            write_upgrade_state(state, state_path)
            emit_event(cfg, "upgrade.auto", {
                "mode": "auto",
                "outcome": outcome,
                "fromVersion": installed_ver,
                "toVersion": after_ver,
                "remoteVersion": remote_ver,
                "stepsOk": sum(1 for st in steps if st.get("status") == "ok"),
                "stepsFailed": sum(1 for st in steps if st.get("status") == "failed"),
                "error": err_msg,
            })
        payload = {
            "mode": "auto",
            "intervalHours": interval_hours,
            "installedBefore": installed_ver,
            "installedAfter": after_ver,
            "remoteVersion": remote_ver,
            "targetRepo": target_repo,
            "outcome": outcome,
            "steps": steps,
            "ok": all_ok,
            "error": err_msg,
        }
        _emit_auto_upgrade_output(payload, ns.as_json, dry_run=ns.dry_run)
        return 0 if all_ok else 1

    if ns.dry_run:
        return _run_locked()
    try:
        with file_lock(lock_path, timeout=0.0):
            return _run_locked()
    except TimeoutError:
        payload = {
            "mode": mode,
            "intervalHours": interval_hours,
            "installedBefore": installed_ver,
            "installedAfter": installed_ver,
            "remoteVersion": None,
            "targetRepo": target_repo,
            "outcome": "locked",
            "steps": [],
            "ok": True,
            "error": None,
        }
        _emit_auto_upgrade_output(payload, ns.as_json, dry_run=ns.dry_run)
        return 0


def cmd_upgrade(cfg, args):
    """Check and upgrade qstack across Claude Code, Codex, shim, and Antigravity repo wrappers."""
    parser = argparse.ArgumentParser(prog="qstack upgrade", allow_abbrev=False)
    parser.add_argument("--check", action="store_true", help="only check installed vs GitHub version")
    parser.add_argument("--status", action="store_true", help="show local auto-upgrade configuration and last run state")
    parser.add_argument("--auto", action="store_true", help="run cooldown-guarded auto-upgrade according to autonomy.autoUpgrade")
    parser.add_argument("--force", action="store_true", help="with --auto, bypass the cooldown interval")
    parser.add_argument("--repo", default=None, help="project repository for Antigravity sync (default: current mainCheckout)")
    parser.add_argument("--skip-claude", action="store_true", help="skip updating Claude Code plugin")
    parser.add_argument("--skip-codex", action="store_true", help="skip updating Codex plugin + setup-codex")
    parser.add_argument("--skip-antigravity", action="store_true", help="skip running sync-antigravity")
    parser.add_argument("--dry-run", action="store_true", help="preview upgrade steps without writing")
    parser.add_argument("--json", dest="as_json", action="store_true", help="emit JSON")
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    mode_flags = sum(1 for flag in (ns.check, ns.status, ns.auto) if flag)
    if mode_flags > 1:
        print("qstack upgrade: pass at most one of --check, --status, or --auto", file=sys.stderr)
        return 2
    if ns.force and not ns.auto:
        print("qstack upgrade: --force is only valid with --auto", file=sys.stderr)
        return 2

    if ns.status:
        return _cmd_upgrade_status(cfg, ns)
    if ns.auto:
        return _cmd_upgrade_auto(cfg, ns)

    installed_ver = _read_installed_plugin_version()
    remote_ver, remote_sha, remote_error = _check_remote_version()
    update_available = bool(
        remote_ver and parse_version_tuple(remote_ver) > parse_version_tuple(installed_ver)
    )

    if ns.check:
        payload = {
            "repo": QSTACK_REPO_SLUG,
            "installedVersion": installed_ver,
            "remoteVersion": remote_ver,
            "remoteSha": remote_sha,
            "updateAvailable": update_available,
            "error": remote_error,
        }
        if ns.as_json:
            json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
            print()
        else:
            print(f"qstack installed: v{installed_ver}")
            if remote_ver:
                sha_note = f" ({remote_sha[:12]})" if remote_sha else ""
                print(f"qstack GitHub:    v{remote_ver}{sha_note}")
                print("Status:           update available (`qstack upgrade`)" if update_available else "Status:           up to date")
            else:
                print(f"qstack GitHub:    unavailable ({remote_error})")
        return 1 if (remote_error and remote_ver is None) else 0

    try:
        target_repo = _resolve_upgrade_target_repo(cfg, ns.repo)
    except ValueError as err:
        print(f"qstack: {err}", file=sys.stderr)
        return 2

    steps, all_ok, newest_ver, newest_cli = _execute_upgrade_steps(
        cfg,
        target_repo=target_repo,
        skip_claude=ns.skip_claude,
        skip_codex=ns.skip_codex,
        skip_antigravity=ns.skip_antigravity,
        dry_run=ns.dry_run,
    )

    after_ver = newest_ver or installed_ver
    if not ns.dry_run:
        try:
            state_path = _upgrade_state_paths()[0]
            state = read_upgrade_state(state_path)
            now_iso = utc_now_iso()
            state["lastCheckAt"] = now_iso
            state["lastCheckEpoch"] = time.time()
            state["lastAttemptAt"] = now_iso
            state["installedVersion"] = after_ver
            if remote_ver is not None:
                state["remoteVersion"] = remote_ver
                state["remoteSha"] = remote_sha
            state["lastOutcome"] = "upgraded" if all_ok else "failed"
            state["lastError"] = None if all_ok else _first_step_error(steps)
            if all_ok:
                state["lastUpgradeAt"] = now_iso
                state["upgradedFrom"] = installed_ver
                state["upgradedTo"] = after_ver
                if not ns.skip_antigravity and target_repo:
                    _record_synced_repo(state, target_repo, after_ver)
            write_upgrade_state(state, state_path)
        except OSError:
            pass

    payload = {
        "installedBefore": installed_ver,
        "installedAfter": after_ver,
        "remoteVersion": remote_ver,
        "targetRepo": target_repo,
        "steps": steps,
        "ok": all_ok,
    }
    if ns.as_json:
        json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
        print()
    else:
        prefix = "[dry-run] " if ns.dry_run else ""
        print(f"{prefix}qstack upgrade: v{installed_ver} -> v{after_ver} (cli: {newest_cli})")
        for st in steps:
            print(f"  {st['status']:8} {st['step']}")
            if st["status"] == "failed" and st["output"]:
                print(f"    {st['output']}")
    return 0 if all_ok else 1
