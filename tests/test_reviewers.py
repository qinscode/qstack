"""Tests for lib/reviewers.py: the permissions and live probe of the Antigravity (`agy`) reviewer."""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from lib.reviewers import agy_review_settings, probe_reviewer  # noqa: E402

AGY = {"backend": "antigravity", "model": None}


class AgyReviewerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def probe_with_stub(self, script):
        """Run the live probe against a stub `agy` that first records its arguments, one per line."""
        path = os.path.join(self.tmp, "agy")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{self.tmp}/args'\n{script}\n")
        os.chmod(path, 0o755)
        with mock.patch.dict(os.environ, {"PATH": self.tmp + os.pathsep + "/usr/bin:/bin"}):
            result = probe_reviewer(AGY, timeout_seconds=10)
        with open(os.path.join(self.tmp, "args"), encoding="utf-8") as fh:
            return result, fh.read().splitlines()

    def test_probe_denies_mcp_tools_and_needs_the_file_tool(self):
        result, args = self.probe_with_stub("cat probe.txt")
        self.assertTrue(result["ok"], result)
        permissions = json.loads(args[args.index("--settings") + 1])["permissions"]
        self.assertEqual(permissions["deny"], ["mcp(*)"])
        # The prompt must not contain the expected reply, or agy could answer without using a tool.
        self.assertNotRegex(args[args.index("--print") + 1], r"\bOK\b")

    def test_probe_names_the_tool_whose_confirmation_cancelled_the_run(self):
        result, _ = self.probe_with_stub(
            'while [ "$#" -gt 0 ] && [ "$1" != "--log-file" ]; do shift; done\n'
            "echo 'Print mode: soft-denying tool confirmation \"ReadFile\" at step 3' > \"$2\"\n"
            "echo OK"  # text written before the cancelled call must not count as a pass
        )
        self.assertFalse(result["ok"])
        self.assertIn("tool ReadFile needs a confirmation", result["error"])

    def test_probe_reports_empty_output_without_a_refused_tool(self):
        result, _ = self.probe_with_stub("exit 0")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "empty output")

    def test_documented_review_command_uses_the_probed_settings(self):
        with open(os.path.join(ROOT, "skills", "peer-review-code", "backends.md"), encoding="utf-8") as fh:
            text = fh.read()
        line = re.search(r"^AGY_SETTINGS=.*$", text, re.MULTILINE).group(0)
        self.assertIn('agy --sandbox \\\n  --settings "$AGY_SETTINGS"', text)
        repo_dir, git_common_dir = "/work/my repo/.worktree/fix", "/work/my repo/.git"
        out = subprocess.run(
            ["sh", "-c", f"{line}\nprintf '%s' \"$AGY_SETTINGS\""],
            env={"DIR": repo_dir, "GIT_COMMON": git_common_dir, "PATH": "/usr/bin:/bin"}, capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(out.stdout), json.loads(agy_review_settings(repo_dir, git_common_dir)))


if __name__ == "__main__":
    unittest.main()
