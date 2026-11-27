"""Lazy discovery and CLI proxy for the optional `qstack-dashboard` companion plugin."""

import glob
import importlib
import os
import re
import sys

from lib.common import PLUGIN_ROOT

DASHBOARD_PLUGIN_NAME = "qstack-dashboard"


def _parse_version_tuple(raw):
    nums = [int(part) for part in re.findall(r"\d+", str(raw or ""))]
    return tuple(nums) if nums else (0,)


def is_valid_dashboard_root(root):
    return (
        bool(root)
        and os.path.isfile(os.path.join(root, "dashboard_lib", "dashboard.py"))
        and os.path.isfile(os.path.join(root, "dashboard_lib", "dashboard_data.py"))
        and os.path.isfile(os.path.join(root, "dashboard_lib", "dashboard_ui.py"))
    )


def _is_inside_plugin_cache(path):
    norm = os.path.realpath(path).replace(os.sep, "/")
    return "/plugins/cache/" in norm


def discover_dashboard_caches():
    """Return installed cache directories per runtime (`{'claude': [...], 'codex': [...]}`)."""
    home = os.path.expanduser("~")
    found = {"claude": [], "codex": []}
    for runtime in ("claude", "codex"):
        pat = os.path.join(home, f".{runtime}", "plugins", "cache", "qstack", DASHBOARD_PLUGIN_NAME, "*")
        for path in glob.glob(pat):
            if is_valid_dashboard_root(path):
                ver = os.path.basename(path)
                found[runtime].append((_parse_version_tuple(ver), ver, path))
        found[runtime].sort(key=lambda item: item[0], reverse=True)
    return found


def resolve_dashboard_root(allow_dev_checkout=True):
    """Locate an installed `qstack-dashboard` companion plugin root.

    Returns `(root_path, source)` where `source` is one of:
      - `"env"` (`QSTACK_DASHBOARD_DIR`)
      - `"plugin-cache"` (`~/.claude/plugins/cache/qstack/qstack-dashboard/*` or `~/.codex/...`)
      - `"addon"` (`~/.claude/qstack/addons/dashboard`)
      - `"dev-checkout"` (`<PLUGIN_ROOT>/plugins/qstack-dashboard` only when running from a git clone)
      - `None` (not installed)

    Setting `QSTACK_DASHBOARD_DIR=""` explicitly disables discovery.
    """
    if "QSTACK_DASHBOARD_DIR" in os.environ:
        raw = os.environ["QSTACK_DASHBOARD_DIR"].strip()
        if not raw:
            return None, None
        cand = os.path.abspath(os.path.expanduser(raw))
        return (cand, "env") if is_valid_dashboard_root(cand) else (None, None)

    caches = discover_dashboard_caches()
    all_cached = [*caches["claude"], *caches["codex"]]
    if all_cached:
        all_cached.sort(key=lambda item: item[0], reverse=True)
        return all_cached[0][2], "plugin-cache"

    addon_dir = os.path.join(os.path.expanduser("~"), ".claude", "qstack", "addons", "dashboard")
    if is_valid_dashboard_root(addon_dir):
        return addon_dir, "addon"

    if allow_dev_checkout and not _is_inside_plugin_cache(PLUGIN_ROOT):
        if os.path.exists(os.path.join(PLUGIN_ROOT, ".git")):
            dev_dir = os.path.join(PLUGIN_ROOT, "plugins", DASHBOARD_PLUGIN_NAME)
            if is_valid_dashboard_root(dev_dir):
                return dev_dir, "dev-checkout"

    return None, None


def is_dashboard_installed(allow_dev_checkout=False):
    root, _source = resolve_dashboard_root(allow_dev_checkout=allow_dev_checkout)
    return root is not None


def format_install_instructions():
    return (
        "Optional plugin 'qstack-dashboard' is not installed.\n"
        "Install it from the qstack marketplace:\n"
        "  Claude Code: claude plugin install qstack-dashboard@qstack\n"
        "  Codex:       codex plugin add qstack-dashboard@qstack\n"
        "  Antigravity: qstack sync-antigravity --with-dashboard\n"
        "Or set QSTACK_DASHBOARD_DIR to a local plugins/qstack-dashboard checkout."
    )


def load_dashboard_module(dashboard_root):
    real_root = os.path.realpath(dashboard_root)
    if real_root not in sys.path:
        sys.path.insert(0, real_root)
    return importlib.import_module("dashboard_lib.dashboard")


def cmd_dashboard(cfg, args):
    """Lazily proxy `qstack dashboard` to the optional `qstack-dashboard` companion plugin."""
    dashboard_root, _source = resolve_dashboard_root(allow_dev_checkout=True)
    if not dashboard_root:
        if args and args[0] in ("-h", "--help", "help"):
            print(
                "usage: qstack dashboard [serve|build|data] [options]\n\n"
                + format_install_instructions()
            )
            return 0
        print(f"qstack: {format_install_instructions()}", file=sys.stderr)
        return 1

    mod = load_dashboard_module(dashboard_root)
    return mod.cmd_dashboard(cfg, args)
