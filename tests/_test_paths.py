"""Compatibility for existing unittest discovery and standalone fixture generators.

Pytest reads the same paths from pyproject.toml before collection. This shim is
test-side only: production CLIs must still import without the test runner.
"""
from pathlib import Path
import sys
import tomllib


_ROOT = Path(__file__).resolve().parents[1]
with (_ROOT / "pyproject.toml").open("rb") as source:
    _CONFIG = tomllib.load(source)["tool"]["pytest"]["ini_options"]
_PATHS = [str(_ROOT / path) for path in _CONFIG["pythonpath"]]
# Do nothing under pytest. In unittest, add only the paths not already provided
# by Python (normally the repository root) or discovery (normally tests/).
_MISSING = [path for path in _PATHS if path not in sys.path]
if _MISSING:
    sys.path[:0] = _MISSING
