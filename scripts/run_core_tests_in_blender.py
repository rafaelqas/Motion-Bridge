"""Run the core unit and contract tests with Blender's embedded Python (no bpy is imported by them).

    blender --background --factory-startup --python scripts/run_core_tests_in_blender.py

Proves the vendored core runs on the interpreter that ships with Blender (3.13 in 5.x,
3.11 in 4.5 LTS) and not only on the development interpreter.
"""

from __future__ import annotations

import platform
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    suite = unittest.TestSuite()
    for folder in ("unit", "contracts"):
        path = ROOT / "tests" / folder
        sys.path.insert(0, str(path))
        suite.addTests(unittest.TestLoader().discover(str(path), top_level_dir=str(path)))
    print(f"core tests on Python {platform.python_version()} ({sys.executable})")
    result = unittest.TextTestRunner(stream=sys.stdout, verbosity=1).run(suite)
    print(f"MB-CORE-IN-BLENDER run={result.testsRun} failures={len(result.failures)} errors={len(result.errors)}")
    return 0 if result.wasSuccessful() else 1


code = main()
if code:
    raise SystemExit(code)
