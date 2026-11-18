#!/usr/bin/env python3
"""Aggregate ips_scrub's grouped suites -- bare-runnable (python test_ips_scrub.py).

The suites live in the ``tests/`` grouped-suite dir, one per module they exercise, and are
loaded from here so a test runner pairs this file with ``ips_scrub.py`` by name and measures
every suite under one coverage run. An empty discovery is a PASSING run, so each grouped file
carries its own floor below: a suite that stops loading, or a new one that arrives unfloored,
fails loudly instead of leaving a green no-op.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
# The grouped-suite dir, named as crashsieve's and crashkeep's aggregators name theirs.
_SUITE_DIR = _HERE / "tests"
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE / "src"))
sys.path.insert(0, str(_SUITE_DIR))

#: What each grouped file must yield, floored separately so one lost file cannot hide
#: inside another's growth. Restated, not derived: a floor computed from discovery would
#: compare discovery against itself and pass for an empty suite.
_MIN_TESTS_BY_FILE: dict[str, int] = {
    "test_account.py": 7,
    "test_check.py": 26,
    "test_ips_cli.py": 23,
    "test_docs_and_sample.py": 3,
    "test_excerpt.py": 10,
    "test_fuzz.py": 5,
    "test_libs.py": 7,
    "test_parse.py": 3,
    "test_redact.py": 26,
    "test_report.py": 20,
}
#: This module's own guards, exactly.
_OWN_GUARD_TESTS = 2


def _discovered() -> unittest.TestSuite:
    """Every test case under the grouped-suite dir, loaded as top-level modules."""
    return unittest.TestLoader().discover(
        str(_SUITE_DIR), top_level_dir=str(_SUITE_DIR)
    )


def _tests_by_module(suite: unittest.TestSuite) -> dict[str, int]:
    """Flatten a (possibly nested) suite into a per-file test count."""
    counts: dict[str, int] = {}
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            for module, count in _tests_by_module(item).items():
                counts[module] = counts.get(module, 0) + count
        else:
            filename = f"{type(item).__module__}.py"
            counts[filename] = counts.get(filename, 0) + 1
    return counts


class AggregatorReachesTheGroupedSuitesTest(unittest.TestCase):
    """Nothing but this file runs the suites below, so prove it actually found them."""

    def test_module_load_includes_the_grouped_suites(self) -> None:
        """Guards the ``load_tests`` wiring, through the loader a coverage run uses."""
        loaded = _tests_by_module(
            unittest.TestLoader().loadTestsFromModule(sys.modules[__name__])
        )
        self.assertEqual(loaded.pop(f"{__name__}.py", 0), _OWN_GUARD_TESTS)
        self.assertGreaterEqual(sum(loaded.values()), sum(_MIN_TESTS_BY_FILE.values()))

    def test_grouped_suite_meets_its_own_per_file_floor(self) -> None:
        """Fail when one grouped file has lost tests, or a new file arrives unfloored."""
        found = _tests_by_module(_discovered())
        self.assertEqual(found.keys(), _MIN_TESTS_BY_FILE.keys())
        for filename, floor in _MIN_TESTS_BY_FILE.items():
            self.assertGreaterEqual(
                found[filename], floor, f"tests/{filename} lost tests"
            )


def load_tests(
    loader: unittest.TestLoader,
    standard_tests: unittest.TestSuite,
    pattern: str | None,
) -> unittest.TestSuite:
    """unittest protocol hook: run the grouped suites alongside the guards above."""
    standard_tests.addTests(_discovered())
    return standard_tests


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    unittest.main()
