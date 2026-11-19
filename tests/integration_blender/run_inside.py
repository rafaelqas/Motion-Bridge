"""Integration test runner executed inside Blender (invoked by scripts/test_in_blender.py).

    blender --background --python tests/integration_blender/run_inside.py -- --report out.json [--pattern test_*.py]
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
import traceback
import unittest
from pathlib import Path

import bpy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mbtest  # noqa: E402


def main() -> int:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True)
    parser.add_argument("--pattern", default="test_*.py")
    args = parser.parse_args(argv)

    started = time.time()
    suite = unittest.TestLoader().discover(str(HERE), pattern=args.pattern, top_level_dir=str(HERE))
    result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)

    def entries(items):
        return [{"test": str(t), "trace": tb[-4000:]} for t, tb in items]

    report = {
        "blender_version": bpy.app.version_string,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "processor": platform.processor(),
        "extension_module": mbtest.MODULE,
        "pattern": args.pattern,
        "tests_run": result.testsRun,
        "failures": entries(result.failures),
        "errors": entries(result.errors),
        "skipped": [{"test": str(t), "reason": r} for t, r in result.skipped],
        "successful": result.wasSuccessful(),
        "duration_seconds": round(time.time() - started, 3),
        "metrics": mbtest.METRICS,
    }
    Path(args.report).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"MB-INTEGRATION run={result.testsRun} failures={len(result.failures)} errors={len(result.errors)}")
    return 0 if result.wasSuccessful() else 1


try:
    code = main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    code = 2
if code:
    raise SystemExit(code)
