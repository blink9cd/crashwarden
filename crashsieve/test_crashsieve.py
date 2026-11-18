"""The one entry point that runs crashsieve's whole suite: every test file in tests/.

Running this file (`python test_crashsieve.py`, or `python -m unittest test_crashsieve`)
runs `load_tests` below, which discovers every suite in tests/ and folds it into this
module's run. A runner that looks only at top-level test files, as an aggregate runner
or a coverage tool pointed at this folder does, therefore still reaches every test, and
the modules in src/ are measured against all of them rather than none.

Before any suite loads, the shared libraries go on `sys.path` through
`cs_libs.install`, the same bounded search the tool itself runs, so a suite imports them
exactly as the tool does.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
# The suites import src/ modules and tests/ helpers by plain name, so a suite imported
# alone needs all three folders, in this order.
# import-alone: ., src, tests
sys.path[:0] = [str(_ROOT), str(_ROOT / "src"), str(_ROOT / "tests")]

import cs_libs  # noqa: E402 - import follows the sys.path bootstrap above

cs_libs.install(_ROOT / "src" / "cs_libs.py")


def _grouped_suite() -> unittest.TestSuite:
    """Every test in tests/, discovered by walking the directory."""
    suite_dir = _ROOT / "tests"
    return unittest.TestLoader().discover(
        str(suite_dir), pattern="test_*.py", top_level_dir=str(suite_dir)
    )


def load_tests(
    _loader: unittest.TestLoader, tests: unittest.TestSuite, _pattern: str | None
) -> unittest.TestSuite:
    """unittest's hook: fold every suite in tests/ in beside this file's own tests."""
    return unittest.TestSuite([tests, _grouped_suite()])


if __name__ == "__main__":
    unittest.main()
