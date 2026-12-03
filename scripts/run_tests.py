"""Run every test in tests/ and fail if none ran, so a broken discovery can't pass as green.

python3 scripts/run_tests.py              build the zipapp from src/ and test it
ZULIP_AGENT_BUNDLE=FILE python3 ...       test an already-built zipapp, such as a release
"""

from __future__ import annotations

import pathlib
import sys
import unittest

TESTS = pathlib.Path(__file__).resolve().parent.parent / "tests"


def main() -> int:
    sys.path.insert(0, str(TESTS))
    suite = unittest.defaultTestLoader.discover(str(TESTS), top_level_dir=str(TESTS))
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    if result.testsRun == 0:
        print("run_tests: no tests ran", file=sys.stderr)
        return 1
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
