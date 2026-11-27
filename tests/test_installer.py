"""Tests for the Signal Craft TUI engine, `qstack install`, interactive `init`/`reviewers setup`, and `install.sh`."""

from __future__ import annotations

import io
import json
import os
import pty
import select
import stat
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
QSTACK = os.path.join(ROOT, "bin", "qstack")
INSTALL_SH = os.path.join(ROOT, "install.sh")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from lib.tui import (  # noqa: E402
    TUI,
    Choice,
    Theme,
    pad_visible,
    strip_ansi,
    truncate_visible,
    visible_len,
)

RUNTIME_ENV_KEYS = (
    "QSTACK_RUNTIME",
    "ANTIGRAVITY_AGENT",
    "ANTIGRAVITY_CONVERSATION_ID",
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
    "CODEX_THREAD_ID",
    "CODEX_SANDBOX",
    "CODEX_CI",
    "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
    "NO_COLOR",
    "FORCE_COLOR",
    "QSTACK_COLOR",
    "QSTACK_PLAIN_UI",
)


def run_qstack(args, cwd, home, extra_env=None, stdin=None):
    env = dict(os.environ, HOME=home)
    for key in RUNTIME_ENV_KEYS:
        env.pop(key, None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-I", QSTACK, *args],
        cwd=cwd,
        env=env,
        input=stdin,
        capture_output=True,
        text=True,
    )


def run_in_pty(cmd, cwd, env, key_steps, timeout=15.0):
    """Spawn a process attached to a real POSIX PTY and feed timed keystroke steps."""
    master_fd, slave_fd = pty.openpty()
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        close_fds=True,
    )
    os.close(slave_fd)
    captured = bytearray()
    step_idx = 0
    deadline = time.monotonic() + timeout
    last_read = time.monotonic()

    try:
        while time.monotonic() < deadline:
            rlist, _, _ = select.select([master_fd], [], [], 0.05)
            if rlist:
                try:
                    chunk = os.read(master_fd, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                captured.extend(chunk)
                last_read = time.monotonic()
            elif proc.poll() is not None:
                break
            elif step_idx < len(key_steps) and (time.monotonic() - last_read) >= 0.12:
                wait_token, payload = key_steps[step_idx]
                decoded = strip_ansi(captured.decode("utf-8", errors="ignore"))
                if not wait_token or wait_token in decoded:
                    os.write(master_fd, payload)
                    step_idx += 1
                    last_read = time.monotonic()
        proc.wait(timeout=5)
    finally:
        try:
            os.close(master_fd)
        except OSError:
            pass
    return proc.returncode, captured.decode("utf-8", errors="ignore")


class TuiEngineTest(unittest.TestCase):
    def test_visible_width_cjk_ansi_and_card_border_alignment(self):
        colored = Theme("truecolor").cyan("hello 中文", bold=True)
        self.assertEqual(strip_ansi(colored), "hello 中文")
        self.assertEqual(visible_len(colored), 10)  # 6 ASCII + 2*2 CJK
        self.assertEqual(visible_len(pad_visible(colored, 14)), 14)
        self.assertEqual(visible_len(truncate_visible("abcdefghij", 6)), 6)

        # NO_COLOR / plain theme produces zero ANSI escape sequences.
        plain_theme = Theme("none")
        self.assertNotIn("\x1b", plain_theme.gradient_line("QSTACK"))
        self.assertNotIn("\x1b", plain_theme.pill("READY", tone="ok"))

        # Every line inside note_card (even with ANSI + CJK) has exact aligned borders.
        out = io.StringIO()
        ui = TUI(stdin=io.StringIO(""), stdout=out, force_color=True)
        ui.hero("0.10.1", "ISSUE -> MERGED PR · ZERO-DEP HARNESS", mode_badge="DRY-RUN")
        ui.note_card(
            "Environment Radar",
            [
                ("Tools", ui.theme.green("✔") + " git   " + ui.theme.green("✔") + " python 3.12"),
                ("中文项", ui.theme.amber("▲") + " 测试路径 /tmp/测试"),
            ],
            tone="accent",
        )
        rendered = out.getvalue()
        hero_lines = [
            strip_ansi(ln)
            for ln in rendered.splitlines()
            if strip_ansi(ln).startswith("  ╭") or strip_ansi(ln).startswith("  │") or strip_ansi(ln).startswith("  ╰")
        ]
        self.assertGreaterEqual(len(hero_lines), 8)
        self.assertEqual(len({visible_len(ln) for ln in hero_lines}), 1, f"Hero box misaligned: {hero_lines}")

        card_lines = [
            strip_ansi(ln)
            for ln in rendered.splitlines()
            if strip_ansi(ln).startswith("│  ╭─ Environment Radar")
            or strip_ansi(ln).startswith("│  │")
            or strip_ansi(ln).startswith("│  ╰─")
        ]
        self.assertEqual(len(card_lines), 4)
        widths = {visible_len(ln) for ln in card_lines}
        self.assertEqual(len(widths), 1, f"Card border misaligned: {card_lines}")

    def test_line_mode_fallback_widgets(self):
        inp = io.StringIO("2\n1,3\nclaude,codex,antigravity\nn\ncustom-val\n")
        out = io.StringIO()
        ui = TUI(stdin=inp, stdout=out, force_plain=True)
        self.assertFalse(ui.interactive)

        one = ui.select_one("Pick one", [Choice("a", "Alpha"), Choice("b", "Beta")])
        self.assertEqual(one, "b")

        many = ui.select_many(
            "Pick many",
            [Choice("x", "X", selected=True), Choice("y", "Y"), Choice("z", "Z")],
        )
        self.assertEqual(many, ["x", "z"])

        order = ui.reorder_list(
            "Order",
            [Choice("codex", "codex"), Choice("claude", "claude"), Choice("antigravity", "antigravity")],
        )
        self.assertEqual(order, ["claude", "codex", "antigravity"])

        ok = ui.confirm("Continue?", default=True)
        self.assertFalse(ok)

        txt = ui.prompt_text("Enter value", default="def")
        self.assertEqual(txt, "custom-val")
        self.assertNotIn("\x1b", out.getvalue())


class InstallerCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home")
        self.repo = os.path.join(self.tmp.name, "repo")
        self.bin_dir = os.path.join(self.home, ".local", "bin")
        self.stubs = os.path.join(self.tmp.name, "stubs")
        self.cli_log = os.path.join(self.tmp.name, "cli.log")
        os.makedirs(self.home, exist_ok=True)
        os.makedirs(self.repo, exist_ok=True)
        os.makedirs(self.stubs, exist_ok=True)

        git = lambda *a: subprocess.run(["git", *a], cwd=self.repo, check=True, capture_output=True)
        git("init", "-q", "-b", "main")
        git("remote", "add", "origin", "git@github.com:acme/widgets.git")
        os.makedirs(os.path.join(self.repo, "docs", "adr"), exist_ok=True)
        with open(os.path.join(self.repo, "pyproject.toml"), "w", encoding="utf-8") as fh:
            fh.write("[project]\nname = 'widgets'\n")

    def _make_stub(self, name, body=None):
        p = os.path.join(self.stubs, name)
        script = body or (
            "#!/bin/sh\n"
            f'echo "$(basename "$0") $*" >> {json.dumps(self.cli_log)}\n'
            "exit 0\n"
        )
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(script)
        os.chmod(p, stat.S_IRWXU)
        return p

    def _stub_env(self, *names, extra=None):
        for name in names:
            self._make_stub(name)
        env = {
            "PATH": self.stubs + os.pathsep + "/usr/bin:/bin",
            "QSTACK_USER_FILE": os.path.join(self.home, ".claude", "qstack.json"),
        }
        if extra:
            env.update(extra)
        return env

    def test_install_help_and_argument_validation(self):
        h = run_qstack(["install", "--help"], self.repo, self.home)
        self.assertEqual(h.returncode, 0, h.stderr)
        self.assertIn("--with-dashboard", h.stdout)

        bad_dash = run_qstack(["install", "--with-dashboard", "--without-dashboard"], self.repo, self.home)
        self.assertEqual(bad_dash.returncode, 2)

        bad_rt = run_qstack(["install", "--yes", "--runtimes", "bogus"], self.repo, self.home)
        self.assertEqual(bad_rt.returncode, 2)

        bad_repo = run_qstack(["install", "--yes", "--repo", "/nonexistent/qstack-dir"], self.repo, self.home)
        self.assertEqual(bad_repo.returncode, 2)

    def test_install_dry_run_makes_zero_writes(self):
        env = self._stub_env("claude", "codex", "agy", "gh")
        res = run_qstack(
            [
                "install",
                "--yes",
                "--dry-run",
                "--json",
                "--bin-dir", self.bin_dir,
                "--with-dashboard",
                "--autonomy", "balanced",
                "--reviewers", "auto",
                "--scope", "user",
                "--init",
                "--doctor",
            ],
            self.repo,
            self.home,
            extra_env=env,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        payload = json.loads(res.stdout)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["dryRun"])
        self.assertFalse(os.path.exists(os.path.join(self.bin_dir, "qstack")))
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".claude", "qstack.json")))
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".agents", "hooks.json")))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude", "qstack.json")))
        self.assertFalse(os.path.exists(self.cli_log))

    def test_install_full_multi_runtime_with_dashboard_preferences_init_and_fallback(self):
        # Claude stub simulates "already exists" on marketplace add to verify fallback to `update`!
        self._make_stub(
            "claude",
            "#!/bin/sh\n"
            f'echo "claude $*" >> {json.dumps(self.cli_log)}\n'
            'if [ "$2" = "marketplace" ] && [ "$3" = "add" ]; then echo "marketplace already exists" >&2; exit 1; fi\n'
            "exit 0\n",
        )
        env = self._stub_env("codex", "agy", "gh")

        # Seed existing personal pace key to confirm merge preserves unrelated sections.
        user_file = os.path.join(self.home, ".claude", "qstack.json")
        os.makedirs(os.path.dirname(user_file), exist_ok=True)
        with open(user_file, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "pace": {"prBudgetMinutes": 45}}, fh)

        res = run_qstack(
            [
                "install",
                "--yes",
                "--json",
                "--bin-dir", self.bin_dir,
                "--runtimes", "claude,codex,antigravity",
                "--with-dashboard",
                "--autonomy", "balanced",
                "--reviewers", "auto",
                "--scope", "user",
                "--init",
                "--doctor",
            ],
            self.repo,
            self.home,
            extra_env=env,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue(data["ok"])

        with open(self.cli_log, encoding="utf-8") as fh:
            cli_calls = fh.read().splitlines()
        self.assertIn("claude plugin marketplace add qinscode/qstack", cli_calls)
        self.assertIn("claude plugin marketplace update qstack", cli_calls)
        self.assertIn("claude plugin install qstack@qstack", cli_calls)
        self.assertIn("claude plugin install qstack-dashboard@qstack", cli_calls)
        self.assertIn("codex plugin marketplace add qinscode/qstack --ref main", cli_calls)
        self.assertIn("codex plugin add qstack@qstack", cli_calls)
        self.assertIn("codex plugin add qstack-dashboard@qstack", cli_calls)

        # Verify shim, Codex hooks, Antigravity wrappers (+ dashboard), personal prefs, and team init.
        self.assertTrue(os.access(os.path.join(self.bin_dir, "qstack"), os.X_OK))
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".codex", "hooks.json")))
        self.assertTrue(os.path.isfile(os.path.join(self.repo, ".agents", "hooks.json")))
        self.assertTrue(os.path.isfile(os.path.join(self.repo, ".agents", "skills", "dashboard", "SKILL.md")))

        with open(user_file, encoding="utf-8") as fh:
            saved_user = json.load(fh)
        self.assertEqual(saved_user["pace"]["prBudgetMinutes"], 45)
        self.assertTrue(saved_user["autonomy"]["actOnReviewFindings"])
        self.assertTrue(saved_user["autonomy"]["commitWhenVerified"])
        self.assertFalse(saved_user["autonomy"]["mergeOnGreen"])
        self.assertEqual(saved_user["reviewers"]["default"], ["auto"])
        self.assertNotIn("merge", saved_user)

        team_file = os.path.join(self.repo, ".claude", "qstack.json")
        with open(team_file, encoding="utf-8") as fh:
            saved_team = json.load(fh)
        self.assertEqual(saved_team["repo"]["slug"], "acme/widgets")
        self.assertEqual(saved_team["docs"]["adrDir"], "docs/adr")
        self.assertNotIn("autonomy", saved_team)
        self.assertNotIn("dashboard", saved_team)
        self.assertEqual(data["doctor"]["fail"], 0)

        # Re-running install with --init never overwrites an existing .claude/qstack.json.
        saved_team["shared"]["rules"] = ["preserve-me"]
        with open(team_file, "w", encoding="utf-8") as fh:
            json.dump(saved_team, fh)
        res2 = run_qstack(
            ["install", "--yes", "--json", "--bin-dir", self.bin_dir, "--runtimes", "none", "--init", "--no-doctor"],
            self.repo,
            self.home,
            extra_env=env,
        )
        self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
        with open(team_file, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["shared"]["rules"], ["preserve-me"])

    def test_install_interactive_pty_real_keyboard_and_cancel(self):
        env = dict(os.environ, HOME=self.home, TERM="xterm-256color")
        for key in RUNTIME_ENV_KEYS:
            env.pop(key, None)
        env.update(self._stub_env("codex", "gh"))

        # Test Esc cancellation cleanly exits 1 and writes nothing.
        rc_cancel, out_cancel = run_in_pty(
            [sys.executable, "-I", QSTACK, "install", "--bin-dir", self.bin_dir],
            cwd=self.repo,
            env=env,
            key_steps=[("Select targets", b"\x1b")],
        )
        self.assertEqual(rc_cancel, 1, out_cancel)
        self.assertIn("Environment Radar", strip_ansi(out_cancel))
        self.assertIn("Installation cancelled", strip_ansi(out_cancel))
        self.assertFalse(os.path.exists(os.path.join(self.bin_dir, "qstack")))

        # Test full interactive dry-run walkthrough using Enter / arrow keys over real PTY.
        rc_ok, out_ok = run_in_pty(
            [sys.executable, "-I", QSTACK, "install", "--dry-run", "--bin-dir", self.bin_dir],
            cwd=self.repo,
            env=env,
            key_steps=[
                ("Select targets", b"\r"),                 # Step 1: accept detected defaults
                ("qstack-dashboard", b"\r"),               # Step 2: keep core lean
                ("peer reviewer mode", b"\r"),             # Step 3a: auto cross-vendor
                ("priority order", b"\r"),                 # Step 3b: confirm priority order
                ("Personal autonomy", b"\x1b[B\r"),        # Step 3c: down arrow + Enter
                ("personal preferences be saved", b"\r"),  # Step 3d: Global scope
                ("Initialize .claude/qstack.json", b"\r"), # Step 4a: smart init
                ("health check", b"\r"),                   # Step 4b: run doctor
                ("Run dry-run preview", b"\r"),            # Step 5: confirm launch
            ],
        )
        clean_out = strip_ansi(out_ok)
        self.assertEqual(rc_ok, 0, clean_out)
        self.assertIn("QSTACK INSTALLER", clean_out)
        self.assertIn("Launch Plan [DRY-RUN]", clean_out)
        self.assertIn("Dry-run complete", clean_out)

    def test_init_smart_and_interactive_wizard(self):
        # Interactive piped mode creates config with chosen merge policy & detected pytest command.
        wiz_in = "\n".join([
            "1",      # smart starter
            "2",      # squash merge
            "1",      # detected pytest command
            "n",      # skip board
            "y",      # confirm write
        ]) + "\n"
        res = run_qstack(["init", "--interactive", "--no-color"], self.repo, self.home, stdin=wiz_in)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Repository initialized.", res.stdout)
        with open(os.path.join(self.repo, ".claude", "qstack.json"), encoding="utf-8") as fh:
            cfg_data = json.load(fh)
        self.assertEqual(cfg_data["repo"]["slug"], "acme/widgets")
        self.assertEqual(cfg_data["docs"]["adrDir"], "docs/adr")
        self.assertEqual(cfg_data["merge"]["method"], "squash")
        self.assertEqual(cfg_data["tests"]["targeted"][0]["command"], "pytest <file>")
        self.assertNotIn("dashboard", cfg_data)
        self.assertNotIn("autonomy", cfg_data)

        # Re-running init still refuses to overwrite.
        again = run_qstack(["init", "--smart"], self.repo, self.home)
        self.assertEqual(again.returncode, 1)
        self.assertIn("already exists", again.stderr)

    def test_reviewers_setup_real_pty_tui(self):
        env = dict(os.environ, HOME=self.home, TERM="xterm-256color")
        for key in RUNTIME_ENV_KEYS:
            env.pop(key, None)
        env.update(self._stub_env("codex", "claude", "agy", "gh"))

        # Create minimal team file so project scope is offered.
        os.makedirs(os.path.join(self.repo, ".claude"), exist_ok=True)
        with open(os.path.join(self.repo, ".claude", "qstack.json"), "w", encoding="utf-8") as fh:
            json.dump({"version": 1}, fh)

        rc, out = run_in_pty(
            [sys.executable, "-I", QSTACK, "reviewers", "setup"],
            cwd=self.repo,
            env=env,
            key_steps=[
                ("Where should reviewer preferences", b"\r"),  # project scope
                ("Enabled reviewer backends", b"\r"),          # accept all installed
                ("Reviewer resolution mode", b"\r"),           # auto
                ("Global priority order", b"\x1b[Bu\r"),       # move claude up to #1, confirm!
                ("per-runtime priority overrides", b"\r"),     # inherit global
                ("Save settings", b"\r"),                      # save!
            ],
        )
        clean = strip_ansi(out)
        self.assertEqual(rc, 0, clean)
        self.assertIn("REVIEWERS SETUP", clean)
        self.assertIn("Effective Cross-Vendor Resolution", clean)
        with open(os.path.join(self.repo, ".claude", "qstack.local.json"), encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertEqual(saved["reviewers"]["default"], ["auto"])
        self.assertEqual(saved["reviewers"]["priority"][0], "claude")

    def test_install_sh_syntax_executable_and_dry_run_from_repo(self):
        self.assertTrue(os.path.isfile(INSTALL_SH))
        self.assertTrue(os.access(INSTALL_SH, os.X_OK))

        chk = subprocess.run(["sh", "-n", INSTALL_SH], capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0, chk.stderr)

        env = dict(os.environ, HOME=self.home)
        for key in RUNTIME_ENV_KEYS:
            env.pop(key, None)
        res = subprocess.run(
            [
                INSTALL_SH,
                "--yes",
                "--dry-run",
                "--json",
                "--runtimes", "none",
                "--no-shim",
                "--no-init",
                "--no-doctor",
            ],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue(data["ok"])
        self.assertTrue(data["dryRun"])


if __name__ == "__main__":
    unittest.main()
