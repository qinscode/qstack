"""Distinctive, zero-dependency terminal UI engine for qstack (Python 3.12+ stdlib only).

Provides a cohesive "Signal Craft" CLI aesthetic:
- Responsive gradient block-letter hero banner (TrueColor -> 256-color -> 16-color -> plain)
- Continuous left-margin rail stepper (`┌ │ ◆ ◇ └`) with progress dots
- Rounded Unicode info/summary cards with East-Asian-width-aware alignment
- Raw-TTY keyboard widgets (`select_one`, `select_many`, `reorder_list`, `confirm`, `prompt_text`)
- Threaded Braille spinner + step progress bar for long-running actions
- Automatic graceful fallback to clean line-based prompts when non-TTY, `TERM=dumb`, or `NO_COLOR`
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import threading
import time
import unicodedata
from dataclasses import dataclass

try:
    import select
    import termios
    import tty
except ImportError:  # pragma: no cover - non-POSIX fallback
    select = None
    termios = None
    tty = None

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

HERO_WORDMARK = (
    " ██████╗ ███████╗████████╗ █████╗  ██████╗██╗  ██╗",
    "██╔═══██╗██╔════╝╚══██╔══╝██╔══██╗██╔════╝██║ ██╔╝",
    "██║   ██║███████╗   ██║   ███████║██║     █████╔╝ ",
    "██║▄▄ ██║╚════██║   ██║   ██╔══██║██║     ██╔═██╗ ",
    "╚██████╔╝███████║   ██║   ██║  ██║╚██████╗██║  ██╗",
    " ╚══▀▀═╝ ╚══════╝   ╚═╝   ╚═╝  ╚═╝ ╚═════╝╚═╝  ╚═╝",
)

SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

# TrueColor RGB stops for the horizontal wordmark gradient: electric cyan -> sky -> indigo -> warm amber
_GRADIENT_RGB = (
    (34, 211, 238),   # #22d3ee cyan
    (56, 189, 248),   # #38bdf8 sky
    (129, 140, 248),  # #818cf8 indigo
    (245, 158, 11),   # #f59e0b amber
)
_GRADIENT_256 = (51, 45, 39, 75, 111, 147, 214)


def strip_ansi(text: str) -> str:
    """Remove ANSI CSI escape sequences from text."""
    return ANSI_RE.sub("", str(text or ""))


def char_width(ch: str) -> int:
    """Return terminal cell display width for a single Unicode character."""
    if not ch:
        return 0
    code = ord(ch)
    if code < 32 or code == 127:
        return 0
    cat = unicodedata.category(ch)
    if cat in ("Mn", "Me", "Cf"):
        return 0
    ea = unicodedata.east_asian_width(ch)
    return 2 if ea in ("W", "F") else 1


def visible_len(text: str) -> int:
    """Compute display width of text in terminal columns, ignoring ANSI codes."""
    plain = strip_ansi(text)
    return sum(char_width(ch) for ch in plain)


def truncate_visible(text: str, max_cols: int, ellipsis: str = "…") -> str:
    """Truncate text (stripping ANSI when truncating) to fit within max_cols."""
    if max_cols <= 0:
        return ""
    if visible_len(text) <= max_cols:
        return text
    plain = strip_ansi(text)
    ell_w = visible_len(ellipsis)
    target = max(0, max_cols - ell_w)
    out = []
    width = 0
    for ch in plain:
        w = char_width(ch)
        if width + w > target:
            break
        out.append(ch)
        width += w
    return "".join(out) + (ellipsis if max_cols >= ell_w else "")


def truncate_ansi_visible(text: str, max_cols: int, ellipsis: str = "…") -> str:
    """Truncate ANSI-styled text to <= max_cols display cells while preserving colors and resetting SGR."""
    if max_cols <= 0:
        return ""
    if visible_len(text) <= max_cols:
        return text
    ell_w = visible_len(ellipsis)
    target = max(0, max_cols - ell_w)
    out: list[str] = []
    width = 0
    has_ansi = False
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "\x1b":
            m = ANSI_RE.match(text, i)
            if m:
                out.append(m.group(0))
                has_ansi = True
                i = m.end()
                continue
        ch = text[i]
        w = char_width(ch)
        if width + w > target:
            break
        out.append(ch)
        width += w
        i += 1
    if has_ansi:
        out.append("\x1b[0m")
    if max_cols >= ell_w:
        out.append(ellipsis)
    return "".join(out)


def pad_visible(text: str, target_cols: int) -> str:
    """Right-pad text with spaces to reach target_cols display width."""
    w = visible_len(text)
    if w >= target_cols:
        return text
    return text + (" " * (target_cols - w))


def wrap_plain(text: str, max_cols: int) -> list[str]:
    """Wrap plain text by display columns without breaking short words unnecessarily."""
    if max_cols <= 8 or visible_len(text) <= max_cols:
        return [text]
    words = text.split(" ")
    lines: list[str] = []
    cur = ""
    for word in words:
        cand = f"{cur} {word}" if cur else word
        if visible_len(cand) <= max_cols:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            if visible_len(word) <= max_cols:
                cur = word
            else:
                # Hard-wrap long token (e.g. file paths)
                chunk = ""
                for ch in word:
                    if visible_len(chunk + ch) > max_cols and chunk:
                        lines.append(chunk)
                        chunk = ch
                    else:
                        chunk += ch
                cur = chunk
    if cur:
        lines.append(cur)
    return lines or [""]


def detect_color_mode(stream=None, force_color: bool | None = None) -> str:
    """Return one of `'truecolor'`, `'256'`, `'16'`, or `'none'`."""
    out = stream or sys.stdout
    if force_color is False:
        return "none"
    if os.environ.get("NO_COLOR") not in (None, ""):
        return "none"
    term = os.environ.get("TERM", "").lower()
    if term == "dumb":
        return "none"
    force_env = os.environ.get("FORCE_COLOR") or os.environ.get("QSTACK_COLOR")
    is_tty = bool(hasattr(out, "isatty") and out.isatty())
    if force_color is not True and not force_env and not is_tty:
        return "none"
    colorterm = os.environ.get("COLORTERM", "").lower()
    if colorterm in ("truecolor", "24bit"):
        return "truecolor"
    if "256color" in term or os.environ.get("TERM_PROGRAM") in (
        "iTerm.app",
        "Apple_Terminal",
        "vscode",
        "WezTerm",
        "WarpTerminal",
        "ghostty",
    ):
        return "256"
    return "16"


def can_use_raw_tty(stdin=None, stdout=None) -> bool:
    """True when interactive raw-keyboard TUI widgets are safe and supported."""
    if termios is None or tty is None or select is None:
        return False
    if os.environ.get("QSTACK_PLAIN_UI") in ("1", "true", "yes"):
        return False
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    inp = stdin or sys.stdin
    out = stdout or sys.stdout
    return bool(hasattr(inp, "isatty") and inp.isatty() and hasattr(out, "isatty") and out.isatty())


@dataclass
class Choice:
    """Selectable option for `select_one`, `select_many`, and `reorder_list`."""

    value: str
    label: str
    hint: str = ""
    badge: str = ""
    badge_tone: str = "dim"
    selected: bool = False
    disabled: bool = False


class Theme:
    """Signal Craft color & styling helper with automatic capability degradation."""

    def __init__(self, mode: str = "256"):
        self.mode = mode

    @property
    def enabled(self) -> bool:
        return self.mode != "none"

    def _sgr(self, code: str, text: str) -> str:
        if not self.enabled or not text:
            return text
        return f"\x1b[{code}m{text}\x1b[0m"

    def _fg(self, rgb: tuple[int, int, int], c256: int, c16: str, text: str, bold: bool = False) -> str:
        if not self.enabled or not text:
            return text
        prefix = "1;" if bold else ""
        if self.mode == "truecolor":
            r, g, b = rgb
            return f"\x1b[{prefix}38;2;{r};{g};{b}m{text}\x1b[0m"
        if self.mode == "256":
            return f"\x1b[{prefix}38;5;{c256}m{text}\x1b[0m"
        return f"\x1b[{prefix}{c16}m{text}\x1b[0m"

    def _pill_bg(self, fg_rgb, bg_rgb, fg256, bg256, c16, text: str) -> str:
        if not self.enabled:
            return f"[ {text} ]"
        if self.mode == "truecolor":
            fr, fg, fb = fg_rgb
            br, bg, bb = bg_rgb
            return f"\x1b[1;38;2;{fr};{fg};{fb};48;2;{br};{bg};{bb}m {text} \x1b[0m"
        if self.mode == "256":
            return f"\x1b[1;38;5;{fg256};48;5;{bg256}m {text} \x1b[0m"
        return f"\x1b[1;7;{c16}m {text} \x1b[0m"

    def bold(self, text: str) -> str:
        return self._sgr("1", text)

    def dim(self, text: str) -> str:
        return self._sgr("2", text)

    def cyan(self, text: str, bold: bool = False) -> str:
        return self._fg((34, 211, 238), 45, "36", text, bold=bold)

    def sky(self, text: str, bold: bool = False) -> str:
        return self._fg((56, 189, 248), 39, "36", text, bold=bold)

    def indigo(self, text: str, bold: bool = False) -> str:
        return self._fg((129, 140, 248), 105, "34", text, bold=bold)

    def green(self, text: str, bold: bool = False) -> str:
        return self._fg((52, 211, 153), 78, "32", text, bold=bold)

    def amber(self, text: str, bold: bool = False) -> str:
        return self._fg((251, 191, 36), 214, "33", text, bold=bold)

    def coral(self, text: str, bold: bool = False) -> str:
        return self._fg((251, 113, 133), 203, "31", text, bold=bold)

    def slate(self, text: str) -> str:
        return self._fg((120, 136, 154), 244, "90", text, bold=False)

    def rail(self, text: str) -> str:
        return self._fg((71, 85, 105), 240, "90", text, bold=False)

    def tone(self, name: str, text: str, bold: bool = False) -> str:
        if name == "ok":
            return self.green(text, bold=bold)
        if name == "warn":
            return self.amber(text, bold=bold)
        if name == "err":
            return self.coral(text, bold=bold)
        if name == "accent":
            return self.cyan(text, bold=bold)
        if name == "indigo":
            return self.indigo(text, bold=bold)
        if name == "sky":
            return self.sky(text, bold=bold)
        if name == "bold":
            return self.bold(text)
        return self.slate(text)

    def pill(self, text: str, tone: str = "accent") -> str:
        if tone == "ok":
            return self._pill_bg((15, 23, 42), (52, 211, 153), 16, 78, "32", text)
        if tone == "warn":
            return self._pill_bg((15, 23, 42), (251, 191, 36), 16, 214, "33", text)
        if tone == "err":
            return self._pill_bg((255, 255, 255), (225, 29, 72), 231, 197, "31", text)
        if tone == "muted":
            return self._pill_bg((226, 232, 240), (51, 65, 85), 253, 238, "37", text)
        return self._pill_bg((15, 23, 42), (34, 211, 238), 16, 45, "36", text)

    def badge(self, text: str, tone: str = "dim") -> str:
        if not text:
            return ""
        bracketed = f"[{text}]"
        return self.tone(tone, bracketed)

    def gradient_line(self, line: str) -> str:
        """Apply a smooth left-to-right brand gradient across a single line of text."""
        if not self.enabled or not line:
            return line
        n = max(1, len(line) - 1)
        out = []
        if self.mode == "truecolor":
            stops = _GRADIENT_RGB
            segs = len(stops) - 1
            for idx, ch in enumerate(line):
                if ch == " ":
                    out.append(ch)
                    continue
                t = idx / n
                pos = min(segs - 1e-9, t * segs)
                si = int(pos)
                frac = pos - si
                c0, c1 = stops[si], stops[si + 1]
                r = int(c0[0] + (c1[0] - c0[0]) * frac)
                g = int(c0[1] + (c1[1] - c0[1]) * frac)
                b = int(c0[2] + (c1[2] - c0[2]) * frac)
                out.append(f"\x1b[1;38;2;{r};{g};{b}m{ch}")
            out.append("\x1b[0m")
            return "".join(out)
        if self.mode == "256":
            palette = _GRADIENT_256
            for idx, ch in enumerate(line):
                if ch == " ":
                    out.append(ch)
                    continue
                ci = min(len(palette) - 1, int((idx / n) * len(palette)))
                out.append(f"\x1b[1;38;5;{palette[ci]}m{ch}")
            out.append("\x1b[0m")
            return "".join(out)
        return self.cyan(line, bold=True)


class TuiCancelled(Exception):
    """Raised when the user cancels an interactive prompt (Esc / Ctrl+C / q)."""


def _read_key(fd: int) -> str:
    """Read one logical keystroke from a raw POSIX file descriptor."""
    ch = os.read(fd, 1)
    if not ch:
        return "EOF"
    if ch == b"\x03":
        return "CTRL_C"
    if ch == b"\x04":
        return "EOF"
    if ch in (b"\r", b"\n"):
        return "ENTER"
    if ch == b" ":
        return "SPACE"
    if ch in (b"\x7f", b"\x08"):
        return "BACKSPACE"
    if ch == b"\t":
        return "TAB"
    if ch == b"\x1b":
        # Peek briefly to distinguish Escape key from CSI/SS3 arrow sequences.
        buf = b""
        while select is not None and select.select([fd], [], [], 0.04)[0]:
            nxt = os.read(fd, 1)
            if not nxt:
                break
            buf += nxt
            if len(buf) >= 2 and (64 <= buf[-1] <= 126):
                break
            if len(buf) >= 6:
                break
        if not buf:
            return "ESC"
        if buf in (b"[A", b"OA"):
            return "UP"
        if buf in (b"[B", b"OB"):
            return "DOWN"
        if buf in (b"[C", b"OC"):
            return "RIGHT"
        if buf in (b"[D", b"OD"):
            return "LEFT"
        if buf == b"[Z":
            return "SHIFT_TAB"
        if buf in (b"[H", b"OH", b"[1~"):
            return "HOME"
        if buf in (b"[F", b"OF", b"[4~"):
            return "END"
        return "ESC_SEQ"
    try:
        return ch.decode("utf-8", errors="ignore")
    except Exception:
        return ""


class LiveSpinner:
    """Threaded animated spinner on the vertical rail for interactive TTYs."""

    def __init__(self, ui: "TUI", label: str, detail: str = ""):
        self.ui = ui
        self.label = label
        self.detail = detail
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._start = 0.0
        self._active = False

    def start(self):
        self._start = time.monotonic()
        if not self.ui.interactive or not self.ui.theme.enabled:
            return self
        self._active = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def _loop(self):
        idx = 0
        while not self._stop.is_set():
            frame = SPINNER_FRAMES[idx % len(SPINNER_FRAMES)]
            elapsed = time.monotonic() - self._start
            suffix = f" {self.ui.theme.slate(self.detail)}" if self.detail else ""
            timer = self.ui.theme.slate(f"({elapsed:.1f}s)")
            raw_line = f"{self.ui.theme.rail('│')}  {self.ui.theme.cyan(frame)}  {self.label}{suffix} {timer}"
            line = truncate_ansi_visible(raw_line, max(16, self.ui.term_cols() - 1))
            self.ui._write(f"\r\x1b[2K{line}")
            self.ui._flush()
            idx += 1
            self._stop.wait(0.08)

    def finish(self, status: str, detail: str = ""):
        elapsed = time.monotonic() - self._start if self._start else 0.0
        if self._active:
            self._stop.set()
            if self._thread is not None:
                self._thread.join(timeout=0.5)
            self.ui._write("\r\x1b[2K")
            self._active = False
        self.ui.step_result(status, self.label, detail=detail or self.detail, elapsed=elapsed)


class TUI:
    """High-level Signal Craft terminal UI controller."""

    def __init__(
        self,
        stdin=None,
        stdout=None,
        force_color: bool | None = None,
        force_plain: bool = False,
        total_steps: int = 0,
    ):
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout
        self.color_mode = "none" if force_plain else detect_color_mode(self.stdout, force_color=force_color)
        self.theme = Theme(self.color_mode)
        self.interactive = (not force_plain) and can_use_raw_tty(self.stdin, self.stdout)
        self.total_steps = total_steps
        self.current_step = 0

    def term_cols(self) -> int:
        """Actual terminal width in columns (unclamped to card max, safe minimum 24)."""
        try:
            width = shutil.get_terminal_size((84, 24)).columns
        except OSError:
            width = 84
        return max(24, width)

    def cols(self) -> int:
        return min(96, self.term_cols())

    def _write(self, text: str):
        self.stdout.write(text)

    def _flush(self):
        self.stdout.flush()

    def println(self, text: str = ""):
        self._write(text + "\n")
        self._flush()

    def rail_line(self, text: str = ""):
        bar = self.theme.rail("│")
        self.println(f"{bar}  {text}" if text else bar)

    def hero(self, version: str, subtitle: str, mode_badge: str | None = None):
        """Render the distinctive geometric QSTACK hero banner."""
        w = self.cols()
        ver_str = f"v{version}" if not str(version).startswith("v") else str(version)
        self.println()
        if w >= 62:
            inner_w = max(56, min(w - 4, 68))
            top = self.theme.rail("╭" + "─" * inner_w + "╮")
            bot = self.theme.rail("╰" + "─" * inner_w + "╯")
            edge = self.theme.rail("│")
            self.println("  " + top)
            for row in HERO_WORDMARK:
                grad = self.theme.gradient_line(row)
                pad_left = 2
                pad_right = max(1, inner_w - pad_left - visible_len(row))
                self.println(f"  {edge}{' ' * pad_left}{grad}{' ' * pad_right}{edge}")
            self.println(f"  {edge}{' ' * inner_w}{edge}")
            left_tag = f"  {self.theme.amber('◆', bold=True)} {self.theme.bold(subtitle)}"
            pills = self.theme.pill(ver_str, tone="accent")
            if mode_badge:
                pills = f"{self.theme.pill(mode_badge, tone='warn')} {pills}"
            gap = max(2, inner_w - visible_len(left_tag) - visible_len(pills) - 2)
            self.println(f"  {edge}{left_tag}{' ' * gap}{pills}  {edge}")
            self.println("  " + bot)
        else:
            badge = f" {self.theme.pill(mode_badge, tone='warn')}" if mode_badge else ""
            self.println(f"  {self.theme.pill('QSTACK', tone='accent')} {self.theme.bold(ver_str)}{badge}")
            self.println(f"  {self.theme.slate(subtitle)}")
        self.println()

    def intro(self, title: str, tag: str = ""):
        """Start the vertical rail header."""
        head = f"{self.theme.rail('┌')}  {self.theme.pill(title, tone='accent')}"
        if tag:
            head += f"  {self.theme.slate(tag)}"
        self.println(head)
        self.rail_line()

    def outro(self, message: str, tone: str = "ok"):
        """Close the vertical rail cleanly."""
        sym = "✔" if tone == "ok" else ("▲" if tone == "warn" else "✖")
        self.println(f"{self.theme.rail('└')}  {self.theme.tone(tone, sym, bold=True)}  {self.theme.bold(message)}")
        self.println()

    def step_header(self, step_num: int, title: str, subtitle: str = ""):
        """Display a progress-dot stepper marker on the rail."""
        self.current_step = step_num
        dots = ""
        if self.total_steps > 0:
            parts = []
            for i in range(1, self.total_steps + 1):
                if i < step_num:
                    parts.append(self.theme.green("●"))
                elif i == step_num:
                    parts.append(self.theme.cyan("●", bold=True))
                else:
                    parts.append(self.theme.rail("○"))
            dots = f"  {''.join(parts)} {self.theme.slate(f'{step_num}/{self.total_steps}')}"
        self.println(f"{self.theme.cyan('◆', bold=True)}  {self.theme.bold(title)}{dots}")
        if subtitle:
            self.rail_line(self.theme.slate(subtitle))

    def step_done(self, title: str, summary: str):
        """Render a compact collapsed completed step on the rail."""
        self.println(f"{self.theme.green('◇')}  {self.theme.bold(title)}")
        self.rail_line(self.theme.slate(summary))
        self.rail_line()

    def note_card(self, title: str, rows: list[tuple[str, str]] | list[str], tone: str = "accent"):
        """Render a rounded Unicode card anchored onto the left rail."""
        w = max(50, min(self.cols() - 4, 76))
        inner = w - 2
        title_str = f" {title} "
        title_w = visible_len(title_str)
        dash_after = max(2, inner - 1 - title_w)
        border_fn = self.theme.rail if tone == "dim" else (
            self.theme.green if tone == "ok" else (
                self.theme.amber if tone == "warn" else (
                    self.theme.coral if tone == "err" else self.theme.rail
                )
            )
        )
        title_colored = self.theme.tone(tone if tone != "dim" else "bold", title_str, bold=True)
        top = f"{border_fn('╭─')}{title_colored}{border_fn('─' * dash_after + '╮')}"
        bot = border_fn("╰" + "─" * inner + "╯")
        side = border_fn("│")
        rail = self.theme.rail("│")

        self.println(f"{rail}  {top}")
        if rows and isinstance(rows[0], tuple):
            key_w = max(visible_len(k) for k, _ in rows)  # type: ignore[misc]
            key_w = min(key_w, 24)
            val_max = max(20, inner - key_w - 5)
            for key, val in rows:  # type: ignore[misc]
                k_cell = pad_visible(self.theme.slate(key), key_w)
                if visible_len(val) <= val_max:
                    content = f" {k_cell}  {val}"
                    pad = max(1, inner - visible_len(content))
                    self.println(f"{rail}  {side}{content}{' ' * pad}{side}")
                else:
                    wrapped = wrap_plain(strip_ansi(val), val_max)
                    for idx, seg in enumerate(wrapped):
                        left = k_cell if idx == 0 else (" " * key_w)
                        content = f" {left}  {seg}"
                        pad = max(1, inner - visible_len(content))
                        self.println(f"{rail}  {side}{content}{' ' * pad}{side}")
        else:
            line_max = max(20, inner - 2)
            for item in rows:
                text = str(item)
                if visible_len(text) <= line_max:
                    content = f" {text}"
                    pad = max(1, inner - visible_len(content))
                    self.println(f"{rail}  {side}{content}{' ' * pad}{side}")
                else:
                    for seg in wrap_plain(strip_ansi(text), line_max):
                        content = f" {seg}"
                        pad = max(1, inner - visible_len(content))
                        self.println(f"{rail}  {side}{content}{' ' * pad}{side}")
        self.println(f"{rail}  {bot}")
        self.rail_line()

    def progress_bar(self, done: int, total: int, width: int = 24) -> str:
        """Return a sleek thin bar like `━━━━━━━━━━░░░░░░ 3/5`."""
        total = max(1, total)
        done = max(0, min(done, total))
        filled = int(round((done / total) * width))
        empty = max(0, width - filled)
        bar = self.theme.cyan("━" * filled) + self.theme.rail("░" * empty)
        return f"{bar} {self.theme.slate(f'{done}/{total}')}"

    def spinner(self, label: str, detail: str = "") -> LiveSpinner:
        return LiveSpinner(self, label, detail=detail).start()

    def step_result(self, status: str, label: str, detail: str = "", elapsed: float | None = None):
        """Render a completed execution step line on the rail."""
        icon_map = {
            "ok": ("✔", "ok"),
            "dry-run": ("◇", "accent"),
            "skipped": ("↷", "dim"),
            "warn": ("▲", "warn"),
            "failed": ("✖", "err"),
        }
        sym, tone = icon_map.get(status, ("•", "dim"))
        badge = self.theme.tone(tone, sym, bold=True)
        lbl = self.theme.slate(label) if status == "skipped" else self.theme.bold(label) if status == "failed" else label
        parts = [f"{self.theme.rail('│')}  {badge}  {lbl}"]
        if detail:
            parts.append(self.theme.slate(f"— {detail}"))
        if elapsed is not None and elapsed >= 0.05 and status not in ("skipped", "dry-run"):
            parts.append(self.theme.slate(f"({elapsed:.1f}s)"))
        self.println(" ".join(parts))

    # ── Interactive keyboard widgets (with automatic line-mode fallback) ──

    def _clear_drawn_lines(self, count: int):
        if count <= 0:
            return
        self._write(f"\r\x1b[{count}A\r\x1b[J")
        self._flush()

    def _render_block(self, lines: list[str], prev_count: int) -> int:
        max_w = max(16, self.term_cols() - 1)
        fitted = [truncate_ansi_visible(ln, max_w) for ln in lines]
        if prev_count > 0:
            self._write(f"\r\x1b[{prev_count}A\r\x1b[J")
        self._write("\r\n".join(fitted) + "\r\n")
        self._flush()
        return len(fitted)

    def _run_raw(self, render_fn, on_key_fn):
        fd = self.stdin.fileno()
        old_attrs = termios.tcgetattr(fd)
        drawn = 0
        try:
            # Use cbreak (not raw) so terminal output post-processing (OPOST/ONLCR) and ISIG stay intact.
            tty.setcbreak(fd)
            self._write("\x1b[?25l")  # hide cursor
            self._flush()
            while True:
                lines = render_fn()
                drawn = self._render_block(lines, drawn)
                key = _read_key(fd)
                if key == "CTRL_C":
                    self._clear_drawn_lines(drawn)
                    drawn = 0
                    raise KeyboardInterrupt()
                if key == "EOF":
                    self._clear_drawn_lines(drawn)
                    drawn = 0
                    raise EOFError("end of input")
                done, result = on_key_fn(key)
                if done:
                    self._clear_drawn_lines(drawn)
                    drawn = 0
                    return result
        except (TuiCancelled, KeyboardInterrupt, EOFError):
            if drawn > 0:
                self._clear_drawn_lines(drawn)
            raise
        finally:
            self._write("\x1b[?25h")  # restore cursor
            self._flush()
            termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)

    def _prompt_line(self, prompt: str, default: str | None = None) -> str:
        suffix = f" [{default}]" if default is not None else ""
        self._write(f"{self.theme.rail('│')}  {prompt}{suffix}: ")
        self._flush()
        line = self.stdin.readline()
        if line == "":
            raise EOFError("end of input")
        val = line.strip()
        return val if val else (default or "")

    def select_one(self, title: str, choices: list[Choice], default: str | None = None, subtitle: str = "") -> str:
        """Single-choice selector with arrow keys on TTY and numbered/value input in line mode."""
        if not choices:
            raise ValueError("select_one requires at least one choice")
        enabled_indices = [i for i, c in enumerate(choices) if not c.disabled]
        if not enabled_indices:
            raise ValueError("select_one has no enabled choices")

        cursor = enabled_indices[0]
        if default is not None:
            for idx in enabled_indices:
                if choices[idx].value == default:
                    cursor = idx
                    break

        if not self.interactive:
            self.println(f"{self.theme.cyan('◆', bold=True)}  {self.theme.bold(title)}")
            if subtitle:
                self.rail_line(self.theme.slate(subtitle))
            for idx, c in enumerate(choices, 1):
                mark = "*" if idx - 1 == cursor else " "
                extra = f" — {c.hint}" if c.hint else ""
                badge = f" [{c.badge}]" if c.badge else ""
                self.rail_line(f"{mark} {idx}. {c.label}{badge}{extra}")
            default_val = choices[cursor].value
            raw = self._prompt_line("Choose number or value", default_val).strip()
            if raw.isdigit():
                pos = int(raw) - 1
                if 0 <= pos < len(choices) and not choices[pos].disabled:
                    picked = choices[pos]
                    self.step_done(title, picked.label)
                    return picked.value
            for c in choices:
                if not c.disabled and raw.lower() in (c.value.lower(), c.label.lower()):
                    self.step_done(title, c.label)
                    return c.value
            raise ValueError(f"invalid selection {raw!r}")

        rail = self.theme.rail("│")
        state = {"cursor": cursor}

        def render():
            lines = [f"{self.theme.cyan('◆', bold=True)}  {self.theme.bold(title)}"]
            if subtitle:
                lines.append(f"{rail}  {self.theme.slate(subtitle)}")
            for idx, c in enumerate(choices):
                active = idx == state["cursor"]
                pointer = self.theme.cyan("▸", bold=True) if active else " "
                dot = self.theme.cyan("◉") if active else self.theme.rail("○")
                if c.disabled:
                    lbl = self.theme.slate(c.label)
                elif active:
                    lbl = self.theme.bold(self.theme.cyan(c.label))
                else:
                    lbl = c.label
                badge = f" {self.theme.badge(c.badge, c.badge_tone)}" if c.badge else ""
                hint = f"  {self.theme.slate(c.hint)}" if c.hint else ""
                lines.append(f"{rail}  {pointer} {dot} {lbl}{badge}{hint}")
            lines.append(f"{rail}  {self.theme.slate('↑/↓ move · Enter confirm · Esc cancel')}")
            return lines

        def on_key(key: str):
            if key in ("UP", "k"):
                cur_pos = enabled_indices.index(state["cursor"])
                state["cursor"] = enabled_indices[(cur_pos - 1) % len(enabled_indices)]
            elif key in ("DOWN", "j"):
                cur_pos = enabled_indices.index(state["cursor"])
                state["cursor"] = enabled_indices[(cur_pos + 1) % len(enabled_indices)]
            elif key.isdigit() and key != "0":
                pos = int(key) - 1
                if pos in enabled_indices:
                    state["cursor"] = pos
            elif key in ("ENTER", "SPACE"):
                return True, choices[state["cursor"]]
            elif key in ("ESC", "q"):
                raise TuiCancelled()
            return False, None

        picked: Choice = self._run_raw(render, on_key)
        self.step_done(title, picked.label)
        return picked.value

    def select_many(
        self,
        title: str,
        choices: list[Choice],
        subtitle: str = "",
        min_selected: int = 0,
    ) -> list[str]:
        """Multi-choice checkbox selector with Space toggle and `a` select-all."""
        if not choices:
            return []
        enabled_indices = [i for i, c in enumerate(choices) if not c.disabled]
        checked = {i for i, c in enumerate(choices) if c.selected and not c.disabled}

        if not self.interactive:
            self.println(f"{self.theme.cyan('◆', bold=True)}  {self.theme.bold(title)}")
            if subtitle:
                self.rail_line(self.theme.slate(subtitle))
            for idx, c in enumerate(choices, 1):
                box = "[x]" if (idx - 1) in checked else "[ ]"
                badge = f" [{c.badge}]" if c.badge else ""
                extra = f" — {c.hint}" if c.hint else ""
                self.rail_line(f"{idx}. {box} {c.label}{badge}{extra}")
            default_csv = ",".join(choices[i].value for i in sorted(checked)) or "none"
            raw = self._prompt_line("Select comma-separated values/numbers (or 'none')", default_csv).strip()
            selected_vals: list[str] = []
            if raw.lower() not in ("", "none"):
                for token in [t.strip() for t in raw.split(",") if t.strip()]:
                    if token.isdigit():
                        pos = int(token) - 1
                        if 0 <= pos < len(choices) and not choices[pos].disabled:
                            if choices[pos].value not in selected_vals:
                                selected_vals.append(choices[pos].value)
                            continue
                    matched = next((c for c in choices if not c.disabled and token.lower() in (c.value.lower(), c.label.lower())), None)
                    if matched is None:
                        raise ValueError(f"invalid selection {token!r}")
                    if matched.value not in selected_vals:
                        selected_vals.append(matched.value)
            if len(selected_vals) < min_selected:
                raise ValueError(f"select at least {min_selected} item(s)")
            labels = [c.label for c in choices if c.value in selected_vals]
            self.step_done(title, ", ".join(labels) if labels else "(none)")
            return selected_vals

        rail = self.theme.rail("│")
        state = {"cursor": enabled_indices[0] if enabled_indices else 0, "err": ""}

        def render():
            lines = [f"{self.theme.cyan('◆', bold=True)}  {self.theme.bold(title)}"]
            if subtitle:
                lines.append(f"{rail}  {self.theme.slate(subtitle)}")
            for idx, c in enumerate(choices):
                active = idx == state["cursor"]
                pointer = self.theme.cyan("▸", bold=True) if active else " "
                if c.disabled:
                    box = self.theme.rail("×")
                    lbl = self.theme.slate(c.label)
                else:
                    is_on = idx in checked
                    box = self.theme.green("◉") if is_on else self.theme.rail("○")
                    lbl = self.theme.bold(self.theme.cyan(c.label)) if active else (self.theme.bold(c.label) if is_on else c.label)
                badge = f" {self.theme.badge(c.badge, c.badge_tone)}" if c.badge else ""
                hint = f"  {self.theme.slate(c.hint)}" if c.hint else ""
                lines.append(f"{rail}  {pointer} {box} {lbl}{badge}{hint}")
            if state["err"]:
                lines.append(f"{rail}  {self.theme.coral('▲ ' + state['err'])}")
            lines.append(f"{rail}  {self.theme.slate('↑/↓ move · Space toggle · a toggle all · Enter confirm · Esc cancel')}")
            return lines

        def on_key(key: str):
            state["err"] = ""
            if not enabled_indices:
                if key == "ENTER":
                    return True, []
                if key in ("ESC", "q"):
                    raise TuiCancelled()
                return False, None
            if key in ("UP", "k"):
                cur_pos = enabled_indices.index(state["cursor"])
                state["cursor"] = enabled_indices[(cur_pos - 1) % len(enabled_indices)]
            elif key in ("DOWN", "j"):
                cur_pos = enabled_indices.index(state["cursor"])
                state["cursor"] = enabled_indices[(cur_pos + 1) % len(enabled_indices)]
            elif key == "SPACE":
                cur = state["cursor"]
                if cur in checked:
                    checked.remove(cur)
                else:
                    checked.add(cur)
            elif key.lower() == "a":
                if len(checked) == len(enabled_indices):
                    checked.clear()
                else:
                    checked.update(enabled_indices)
            elif key == "ENTER":
                if len(checked) < min_selected:
                    state["err"] = f"Select at least {min_selected} option(s)."
                    return False, None
                ordered = [choices[i] for i in range(len(choices)) if i in checked]
                return True, ordered
            elif key in ("ESC", "q"):
                raise TuiCancelled()
            return False, None

        picked_choices: list[Choice] = self._run_raw(render, on_key)
        self.step_done(title, ", ".join(c.label for c in picked_choices) if picked_choices else "(none)")
        return [c.value for c in picked_choices]

    def reorder_list(self, title: str, items: list[Choice], subtitle: str = "") -> list[str]:
        """Interactive priority orderer: Space grabs/drops an item to move with ↑/↓, or [u]/[d] shifts."""
        order = list(items)
        if len(order) <= 1:
            vals = [c.value for c in order]
            self.step_done(title, " > ".join(vals) if vals else "(empty)")
            return vals

        if not self.interactive:
            default_csv = ",".join(c.value for c in order)
            self.println(f"{self.theme.cyan('◆', bold=True)}  {self.theme.bold(title)}")
            if subtitle:
                self.rail_line(self.theme.slate(subtitle))
            raw = self._prompt_line("Priority order (comma-separated)", default_csv).strip()
            vals = [x.strip() for x in raw.split(",") if x.strip()]
            self.step_done(title, " > ".join(vals))
            return vals

        rail = self.theme.rail("│")
        state = {"cursor": 0, "grabbed": False}

        def render():
            lines = [f"{self.theme.cyan('◆', bold=True)}  {self.theme.bold(title)}"]
            if subtitle:
                lines.append(f"{rail}  {self.theme.slate(subtitle)}")
            for idx, c in enumerate(order):
                active = idx == state["cursor"]
                rank = self.theme.amber(f"{idx + 1}.", bold=True) if idx == 0 else self.theme.slate(f"{idx + 1}.")
                if active and state["grabbed"]:
                    pointer = self.theme.amber("↕", bold=True)
                    lbl = self.theme.pill(c.label, tone="warn")
                elif active:
                    pointer = self.theme.cyan("▸", bold=True)
                    lbl = self.theme.bold(self.theme.cyan(c.label))
                else:
                    pointer = " "
                    lbl = c.label
                badge = f" {self.theme.badge(c.badge, c.badge_tone)}" if c.badge else ""
                hint = f"  {self.theme.slate(c.hint)}" if c.hint else ""
                lines.append(f"{rail}  {pointer} {rank} {lbl}{badge}{hint}")
            if state["grabbed"]:
                help_txt = "↑/↓ shift item · Space drop · Enter confirm · Esc cancel"
            else:
                help_txt = "↑/↓ move · Space grab/reorder · u/d shift · Enter confirm · Esc cancel"
            lines.append(f"{rail}  {self.theme.slate(help_txt)}")
            return lines

        def on_key(key: str):
            cur = state["cursor"]
            if key in ("UP", "k"):
                if state["grabbed"] and cur > 0:
                    order[cur - 1], order[cur] = order[cur], order[cur - 1]
                    state["cursor"] = cur - 1
                elif not state["grabbed"]:
                    state["cursor"] = (cur - 1) % len(order)
            elif key in ("DOWN", "j"):
                if state["grabbed"] and cur < len(order) - 1:
                    order[cur + 1], order[cur] = order[cur], order[cur + 1]
                    state["cursor"] = cur + 1
                elif not state["grabbed"]:
                    state["cursor"] = (cur + 1) % len(order)
            elif key == "u" and cur > 0:
                order[cur - 1], order[cur] = order[cur], order[cur - 1]
                state["cursor"] = cur - 1
            elif key == "d" and cur < len(order) - 1:
                order[cur + 1], order[cur] = order[cur], order[cur + 1]
                state["cursor"] = cur + 1
            elif key == "SPACE":
                state["grabbed"] = not state["grabbed"]
            elif key == "ENTER":
                return True, [c.value for c in order]
            elif key in ("ESC", "q"):
                raise TuiCancelled()
            return False, None

        result: list[str] = self._run_raw(render, on_key)
        self.step_done(title, " > ".join(result))
        return result

    def confirm(self, title: str, default: bool = True, subtitle: str = "", yes_label: str = "Yes", no_label: str = "No") -> bool:
        """Interactive pill toggle (`Yes` / `No`) on TTY, `[Y/n]` prompt in line mode."""
        if not self.interactive:
            self.println(f"{self.theme.cyan('◆', bold=True)}  {self.theme.bold(title)}")
            if subtitle:
                self.rail_line(self.theme.slate(subtitle))
            hint = "Y/n" if default else "y/N"
            ans = self._prompt_line(f"Confirm [{hint}]", "y" if default else "n").strip().lower()
            val = ans in ("y", "yes", "true", "1")
            self.step_done(title, yes_label if val else no_label)
            return val

        rail = self.theme.rail("│")
        state = {"val": bool(default)}

        def render():
            lines = [f"{self.theme.cyan('◆', bold=True)}  {self.theme.bold(title)}"]
            if subtitle:
                lines.append(f"{rail}  {self.theme.slate(subtitle)}")
            if state["val"]:
                y_pill = self.theme.pill(f"● {yes_label}", tone="ok")
                n_pill = self.theme.slate(f"  ○ {no_label}  ")
            else:
                y_pill = self.theme.slate(f"  ○ {yes_label}  ")
                n_pill = self.theme.pill(f"● {no_label}", tone="muted")
            lines.append(f"{rail}    {y_pill}   {n_pill}")
            lines.append(f"{rail}  {self.theme.slate('←/→ or y/n switch · Enter confirm · Esc cancel')}")
            return lines

        def on_key(key: str):
            if key in ("LEFT", "RIGHT", "TAB", "SPACE", "h", "l"):
                state["val"] = not state["val"]
            elif key.lower() == "y":
                state["val"] = True
                return True, True
            elif key.lower() == "n":
                state["val"] = False
                return True, False
            elif key == "ENTER":
                return True, state["val"]
            elif key in ("ESC", "q"):
                raise TuiCancelled()
            return False, None

        picked: bool = self._run_raw(render, on_key)
        self.step_done(title, yes_label if picked else no_label)
        return picked

    def prompt_text(self, title: str, default: str = "", subtitle: str = "", validator=None) -> str:
        """Styled text input anchored to the rail with optional validation."""
        while True:
            self.println(f"{self.theme.cyan('◆', bold=True)}  {self.theme.bold(title)}")
            if subtitle:
                self.rail_line(self.theme.slate(subtitle))
            default_hint = f" {self.theme.slate(f'[{default}]')}" if default else ""
            self._write(f"{self.theme.rail('│')}  {self.theme.cyan('▸')}{default_hint} ")
            self._flush()
            line = self.stdin.readline()
            if line == "":
                raise EOFError("end of input")
            val = line.strip() or default
            if validator is not None:
                err = validator(val)
                if err:
                    self.rail_line(self.theme.coral(f"▲ {err}"))
                    self.rail_line()
                    continue
            self.rail_line(self.theme.slate(f"→ {val or '(empty)'}"))
            self.rail_line()
            return val
