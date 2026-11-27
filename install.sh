#!/bin/sh
# qstack bootstrap installer — locates or fetches qstack, verifies Python 3.12+,
# and launches the interactive `qstack install` TUI wizard (zero external deps).
#
# Usage:
#   ./install.sh [qstack install flags...]
#   curl -fsSL https://raw.githubusercontent.com/qinscode/qstack/main/install.sh | sh
#   gh api repos/qinscode/qstack/contents/install.sh -H "Accept: application/vnd.github.raw" | sh
set -eu

QSTACK_REPO="${QSTACK_REPO:-qinscode/qstack}"
QSTACK_REF="${QSTACK_REF:-main}"
XDG_DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
QSTACK_INSTALL_DIR="${QSTACK_INSTALL_DIR:-$XDG_DATA_HOME/qstack}"

# Color helpers (disabled on non-TTY, TERM=dumb, or NO_COLOR).
C_RESET=""
C_BOLD=""
C_CYAN=""
C_GREEN=""
C_AMBER=""
C_RED=""
C_DIM=""
if [ -t 1 ] && [ "${TERM:-}" != "dumb" ] && [ -z "${NO_COLOR:-}" ]; then
  C_RESET=$(printf '\033[0m')
  C_BOLD=$(printf '\033[1m')
  C_CYAN=$(printf '\033[36m')
  C_GREEN=$(printf '\033[32m')
  C_AMBER=$(printf '\033[33m')
  C_RED=$(printf '\033[31m')
  C_DIM=$(printf '\033[2m')
fi

info()  { printf '%s◆%s %s\n' "$C_CYAN" "$C_RESET" "$1"; }
ok()    { printf '%s✔%s %s\n' "$C_GREEN" "$C_RESET" "$1"; }
warn()  { printf '%s▲%s %s\n' "$C_AMBER" "$C_RESET" "$1" >&2; }
fail()  { printf '%s✖%s %s\n' "$C_RED" "$C_RESET" "$1" >&2; exit 1; }

has_cmd() { command -v "$1" >/dev/null 2>&1; }

# Detect flags that request quiet/machine or non-interactive execution.
NON_INTERACTIVE=0
IS_JSON=0
for arg in "$@"; do
  case "$arg" in
    --yes|-y|--help|-h) NON_INTERACTIVE=1 ;;
    --json) NON_INTERACTIVE=1; IS_JSON=1 ;;
  esac
done

# 1. Verify Python 3.12+
if ! has_cmd python3; then
  fail "python3 is required (3.12+ standard library only). Install via: brew install python@3.12"
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)'; then
  PY_VER=$(python3 -c 'import sys; print(".".join(map(str, sys.version_info[:3])))' 2>/dev/null || echo "unknown")
  fail "Python 3.12+ is required (found ${PY_VER}). Upgrade Python 3 and re-run."
fi

# 2. Locate an existing qstack checkout with lib/installer.py
is_valid_qstack() {
  [ -n "$1" ] && [ -f "$1/bin/qstack" ] && [ -f "$1/lib/installer.py" ]
}

QSTACK_ROOT=""

if [ -n "${QSTACK_CLI:-}" ] && [ -f "$QSTACK_CLI" ]; then
  CAND_ROOT=$(CDPATH= cd -- "$(dirname "$QSTACK_CLI")/.." 2>/dev/null && pwd || true)
  if is_valid_qstack "$CAND_ROOT"; then
    QSTACK_ROOT="$CAND_ROOT"
  fi
fi

# Check directory next to this script (when executed as ./install.sh)
if [ -z "$QSTACK_ROOT" ] && [ -f "$0" ]; then
  SCRIPT_DIR=$(CDPATH= cd -- "$(dirname "$0")" 2>/dev/null && pwd || true)
  if is_valid_qstack "$SCRIPT_DIR"; then
    QSTACK_ROOT="$SCRIPT_DIR"
  fi
fi

# Check Claude & Codex plugin caches for the newest version that includes installer.py
if [ -z "$QSTACK_ROOT" ]; then
  BEST_CAND=""
  for dir in "$HOME/.claude/plugins/cache/qstack/qstack"/* "$HOME/.codex/plugins/cache/qstack/qstack"/*; do
    if is_valid_qstack "$dir"; then
      ver=${dir##*/}
      BEST_CAND=$(printf '%s\n%s\t%s\n' "$BEST_CAND" "$ver" "$dir")
    fi
  done
  if [ -n "$BEST_CAND" ]; then
    TOP=$(printf '%s\n' "$BEST_CAND" | sed '/^$/d' | LC_ALL=C sort -V | tail -n 1)
    QSTACK_ROOT=${TOP#*	}
  fi
fi

# Check persistent local bootstrap dir ($QSTACK_INSTALL_DIR)
if [ -z "$QSTACK_ROOT" ] && is_valid_qstack "$QSTACK_INSTALL_DIR"; then
  QSTACK_ROOT="$QSTACK_INSTALL_DIR"
fi

# 3. Clone qstack into $QSTACK_INSTALL_DIR if not found locally
if [ -z "$QSTACK_ROOT" ]; then
  if [ "$IS_JSON" -eq 0 ]; then
    printf '\n%s%s[ QSTACK BOOTSTRAP ]%s  fetching %s (%s)\n' "$C_BOLD" "$C_CYAN" "$C_RESET" "$QSTACK_REPO" "$QSTACK_REF"
  fi
  mkdir -p "$(dirname "$QSTACK_INSTALL_DIR")"
  if has_cmd gh && gh auth status >/dev/null 2>&1; then
    [ "$IS_JSON" -eq 0 ] && info "Cloning ${QSTACK_REPO} via gh into ${QSTACK_INSTALL_DIR}..."
    gh repo clone "$QSTACK_REPO" "$QSTACK_INSTALL_DIR" -- --depth 1 --branch "$QSTACK_REF" >/dev/null 2>&1 \
      || fail "gh repo clone ${QSTACK_REPO} failed. Check your GitHub access and retry."
  elif has_cmd git; then
    [ "$IS_JSON" -eq 0 ] && info "Cloning https://github.com/${QSTACK_REPO}.git into ${QSTACK_INSTALL_DIR}..."
    git clone --depth 1 --branch "$QSTACK_REF" "https://github.com/${QSTACK_REPO}.git" "$QSTACK_INSTALL_DIR" >/dev/null 2>&1 \
      || fail "git clone failed. For private repos, run 'gh auth login' or configure SSH access first."
  else
    fail "Neither 'gh' nor 'git' is installed. Install git and re-run."
  fi
  is_valid_qstack "$QSTACK_INSTALL_DIR" || fail "Cloned repository at ${QSTACK_INSTALL_DIR} is missing bin/qstack."
  QSTACK_ROOT="$QSTACK_INSTALL_DIR"
  [ "$IS_JSON" -eq 0 ] && ok "Fetched qstack into ${QSTACK_ROOT}"
fi

QSTACK_BIN="${QSTACK_ROOT}/bin/qstack"

# 4. Launch `qstack install` in isolated Python mode (`python3 -I`).
# When piped via `curl ... | sh`, reattach /dev/tty so interactive keyboard widgets work seamlessly.
if [ "$NON_INTERACTIVE" -eq 0 ] && [ ! -t 0 ] && [ -t 1 ] && [ -r /dev/tty ]; then
  exec python3 -I "$QSTACK_BIN" install "$@" < /dev/tty
else
  exec python3 -I "$QSTACK_BIN" install "$@"
fi
