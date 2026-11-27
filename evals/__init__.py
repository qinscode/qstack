"""qstack A/B evaluation framework (Python 3.12+ standard library only)."""

from __future__ import annotations

import os

EVALS_ROOT = os.path.dirname(os.path.realpath(__file__))
PLUGIN_ROOT = os.path.dirname(EVALS_ROOT)
VERSION = "0.1.0"

__all__ = ["EVALS_ROOT", "PLUGIN_ROOT", "VERSION"]
