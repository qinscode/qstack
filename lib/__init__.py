"""qstack Python CLI library modules (Python 3.12+ stdlib only)."""

import json
import os
import re

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def _installed_version(root):
    """The version of a plugin-cache install (`<cache>/<version>/`), or None for a checkout or a partial copy."""
    name = os.path.basename(root)
    if not re.fullmatch(r"\d+\.\d+\.\d+", name):
        return None
    try:
        with open(os.path.join(root, ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
            matches = json.load(fh).get("version") == name
    except (OSError, ValueError, AttributeError):
        return None
    if not matches or not os.path.isfile(os.path.join(root, "bin", "qstack")):
        return None
    return tuple(int(part) for part in name.split("."))


def newer_installed_cli(root=PLUGIN_ROOT):
    """Path of the newest `bin/qstack` installed beside this one, or None when this is the newest.

    A session keeps the versioned path it started with, so without this it never gets a later fix.
    `QSTACK_CLI` pins one CLI, as it does for the PATH shim."""
    own = _installed_version(root)
    if own is None or os.environ.get("QSTACK_CLI"):
        return None
    cache = os.path.dirname(root)
    try:
        roots = [os.path.join(cache, name) for name in os.listdir(cache)]
    except OSError:
        return None
    versions = [(version, path) for path in roots if (version := _installed_version(path)) and version > own]
    return os.path.join(max(versions)[1], "bin", "qstack") if versions else None
