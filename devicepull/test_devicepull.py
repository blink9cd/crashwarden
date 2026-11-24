"""The one entry point that runs devicepull's whole suite: every test file in tests/.

Running this file (`python test_devicepull.py`, or `python -m unittest test_devicepull`)
runs `load_tests` below, which discovers every suite in tests/ and folds it into this
module's run. A runner that looks only at top-level test files, as an aggregate runner
or a coverage tool pointed at this folder does, therefore still reaches every test, and
the modules in src/ are measured against all of them rather than none.

Before any suite loads, the shared libraries go on `sys.path` through
`dp_libs.install`, the same bounded search the tool itself runs, so a suite imports them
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

import dp_libs  # noqa: E402 - import follows the sys.path bootstrap above

dp_libs.install(_ROOT / "src" / "dp_libs.py")


class LoadTestsHonorsTheLoaderTest(unittest.TestCase):
    """`-k` reaches the grouped suites only if load_tests discovers with the given loader."""

    def test_a_name_pattern_on_the_loader_filters_the_grouped_suites(self) -> None:
        loader = unittest.TestLoader()
        loader.testNamePatterns = ["*test_a_device_id_starting_with_a_dash_is_refused*"]
        suite = loader.loadTestsFromModule(sys.modules[__name__])
        self.assertEqual(suite.countTestCases(), 1)


def _grouped_suite(loader: unittest.TestLoader) -> unittest.TestSuite:
    """Every test in tests/, discovered by walking the directory with `loader`.

    The caller's loader, not a fresh one, so its name filter (`-k`) reaches these suites.
    """
    suite_dir = _ROOT / "tests"
    return loader.discover(
        str(suite_dir), pattern="test_*.py", top_level_dir=str(suite_dir)
    )


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, _pattern: str | None
) -> unittest.TestSuite:
    """unittest's hook: fold every suite in tests/ in beside this file's own tests."""
    return unittest.TestSuite([tests, _grouped_suite(loader)])


if __name__ == "__main__":
    unittest.main()
