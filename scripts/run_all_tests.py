"""Run every automated suite and write tests/reports/summary-<stamp>.json.

    python scripts/run_all_tests.py [--blender PATH] [--ui]

1. packaged-copy check (schemas -> core -> vendored core)
2. core unit + contract tests on this interpreter (no Blender)
3. the same tests on Blender's embedded Python
4. build ZIP, install into an isolated profile, integration tests in Blender, uninstall check
5. (--ui) UI walkthrough of the manual checklist: opens a real Blender window for ~20 s
"""

from __future__ import annotations

import argparse
import glob
import json
import platform
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_tools  # noqa: E402
import sync_core  # noqa: E402

ROOT = blender_tools.ROOT


def _unittest(folder: str) -> dict:
    result = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", f"tests/{folder}", "-t", f"tests/{folder}"],
                            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    ran = re.search(r"Ran (\d+) tests?", result.stderr)
    ok = result.returncode == 0
    if not ok:
        sys.stderr.write(result.stderr[-4000:])
    return {"ok": ok, "tests": int(ran.group(1)) if ran else 0, "python": platform.python_version()}


def ui_walkthrough(blender: str) -> dict:
    """Run scripts/ui_walkthrough.py in a real window; any traceback (panel draw included) fails it."""
    import os
    import tempfile

    env = dict(os.environ, MOTIONBRIDGE_BRIDGE_FILE=str(Path(tempfile.mkdtemp(prefix="mb_ui_")) / "bridge.json"))
    ui = subprocess.run([sys.executable, str(ROOT / "scripts" / "dev_blender.py"), "--no-build", "--blender", blender, "--",
                         str(ROOT / "assets" / "rig_fixture_a.blend"), "--python", str(ROOT / "scripts" / "ui_walkthrough.py")],
                        cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    done = re.search(r"MB-UI-WALK done failures=(\d+)", ui.stdout)
    tracebacks = ui.stdout.count("Traceback") + ui.stderr.count("Traceback")
    report = ROOT / "dist" / "demo" / "ui_walkthrough" / "summary.json"
    steps = json.loads(report.read_text(encoding="utf-8"))["steps"] if done and report.exists() else []
    if not done or done.group(1) != "0" or tracebacks:
        sys.stderr.write(ui.stdout[-6000:] + ui.stderr[-3000:])
    return {"ok": bool(done) and done.group(1) == "0" and tracebacks == 0, "tests": len(steps),
            "failed_steps": [s["step"] for s in steps if not s["ok"]], "tracebacks": tracebacks,
            "report": "dist/demo/ui_walkthrough/summary.json"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--blender")
    parser.add_argument("--ui", action="store_true", help="also run the UI walkthrough (opens a window)")
    args = parser.parse_args()
    blender = blender_tools.find_blender(args.blender)
    started = time.time()
    summary: dict = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "host": {"os": platform.platform(), "processor": platform.processor(), "machine": platform.machine()},
        "blender": blender_tools.blender_version(blender),
        "suites": {},
    }

    problems = sync_core.check()
    summary["suites"]["sync_check"] = {"ok": not problems, "problems": problems}
    summary["suites"]["unit"] = _unittest("unit")
    summary["suites"]["contracts"] = _unittest("contracts")

    core = blender_tools.run([blender, "--background", "--factory-startup", "--python-exit-code", "1", "--python",
                              str(ROOT / "scripts" / "run_core_tests_in_blender.py")], check=False)
    match = re.search(r"MB-CORE-IN-BLENDER run=(\d+) failures=(\d+) errors=(\d+)", core.stdout)
    py = re.search(r"core tests on Python ([\d.]+)", core.stdout)
    summary["suites"]["core_in_blender_python"] = {
        "ok": core.returncode == 0 and bool(match) and match.group(2) == "0" and match.group(3) == "0",
        "tests": int(match.group(1)) if match else 0,
        "python": py.group(1) if py else None,
    }

    before = set(glob.glob(str(ROOT / "tests" / "reports" / "integration-*.json")))
    integ = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_in_blender.py"), "--blender", blender],
                           cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    new_reports = sorted(set(glob.glob(str(ROOT / "tests" / "reports" / "integration-*.json"))) - before)
    if new_reports:
        report = json.loads(Path(new_reports[-1]).read_text(encoding="utf-8"))
        summary["suites"]["integration_blender"] = {
            "ok": integ.returncode == 0,
            "tests": report["tests_run"],
            "failures": [f["test"] for f in report["failures"] + report["errors"]],
            "uninstall": report.get("uninstall"),
            "report": str(Path(new_reports[-1]).relative_to(ROOT)),
        }
        summary["metrics"] = report.get("metrics", [])
    else:
        sys.stderr.write(integ.stdout[-4000:] + integ.stderr[-4000:])
        summary["suites"]["integration_blender"] = {"ok": False, "tests": 0, "failures": ["no report produced"]}

    e2e = subprocess.run([sys.executable, str(ROOT / "scripts" / "e2e_mcp.py"), "--blender", blender], cwd=ROOT,
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    checks = re.search(r"(\d+)/(\d+) checks", e2e.stdout)
    if e2e.returncode != 0:
        sys.stderr.write(e2e.stdout[-4000:] + e2e.stderr[-2000:])
    summary["suites"]["agent_bridge_e2e"] = {"ok": e2e.returncode == 0, "tests": int(checks.group(2)) if checks else 0}

    if args.ui:
        summary["suites"]["ui_walkthrough"] = ui_walkthrough(blender)

    summary["successful"] = all(s.get("ok") for s in summary["suites"].values())
    summary["duration_seconds"] = round(time.time() - started, 1)
    out = ROOT / "tests" / "reports" / f"summary-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    for name, suite in summary["suites"].items():
        print(f"{'PASS' if suite.get('ok') else 'FAIL'}  {name}: {suite.get('tests', '')}")
    print("summary:", out)
    return 0 if summary["successful"] else 1


if __name__ == "__main__":
    sys.exit(main())
