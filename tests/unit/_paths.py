"""Make ``motionbridge_core`` and the test helpers importable when running from any cwd."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "core", ROOT / "tests", ROOT / "tests" / "fixtures"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
