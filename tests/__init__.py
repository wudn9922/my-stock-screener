"""Load the same test-only paths for dotted and filename unittest targets.

Unittest resolves both forms as package imports from the repository root;
unlike discovery or direct script execution it does not first add tests/.
"""
from . import _test_paths as _test_paths
