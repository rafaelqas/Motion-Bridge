"""Build the extension, install it into an isolated Blender profile and run integration tests.

    python scripts/test_in_blender.py [--blender PATH] [--pattern test_*.py] [--no-build] [--keep-profile]

Nothing touches your real Blender preferences: BLENDER_USER_RESOURCES points to a fresh
temporary folder, the ZIP is installed there with Blender's own ``extension install-file``.
Writes a JSON report to tests/reports/.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_tools  # noqa: E402
import build_extension  # noqa: E402

ROOT = blender_tools.ROOT


CHECK_REMOVED = (
    "import bpy, sys\n"
    "names = [k for k in bpy.context.preferences.addons.keys() if k.endswith('.motionbridge')]\n"
    "print('MB-UNINSTALL addons=' + ','.join(names))\n"
    "print('MB-UNINSTALL panel=' + str(hasattr(bpy.types, 'MOTIONBRIDGE_PT_character')))\n"
)


def uninstall_check(blender: str, env: dict, profile: Path) -> dict:
    """Remove the extension with Blender's own command and confirm nothing is left registered."""
    removed = blender_tools.run([blender, "--command", "extension", "remove", "motionbridge"], env=env, check=False)
    probe = blender_tools.run([blender, "--background", "--python-expr", CHECK_REMOVED], env=env, check=False)
    package_dirs = [p for p in profile.rglob("motionbridge") if p.is_dir() and (p / "blender_manifest.toml").exists()]
    clean = (removed.returncode == 0 and "MB-UNINSTALL addons=\n" in probe.stdout.replace("\r", "")
             and "MB-UNINSTALL panel=False" in probe.stdout and not package_dirs)
    return {"clean": clean, "remove_exit_code": removed.returncode,
            "leftover_package_dirs": [str(p) for p in package_dirs]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--blender")
    parser.add_argument("--pattern", default="test_*.py")
    parser.add_argument("--no-build", action="store_true")
    parser.add_argument("--keep-profile", action="store_true")
    args = parser.parse_args()

    blender = blender_tools.find_blender(args.blender)
    zip_path = ROOT / "dist" / f"motionbridge-{build_extension.manifest_version()}.zip"
    if not args.no_build or not zip_path.exists():
        zip_path = build_extension.build(blender)

    profile = Path(tempfile.mkdtemp(prefix="mb_blender_profile_"))
    env = blender_tools.isolated_env(profile)
    reports = ROOT / "tests" / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    report_path = reports / f"integration-{stamp}.json"
    try:
        blender_tools.run([blender, "--command", "extension", "install-file", "-r", "user_default", "-e", str(zip_path)], env=env)
        result = blender_tools.run(
            [blender, "--background", "--python-exit-code", "1", "--python",
             str(ROOT / "tests" / "integration_blender" / "run_inside.py"), "--",
             "--report", str(report_path), "--pattern", args.pattern],
            env=env, check=False, timeout=1800,
        )
        if not report_path.exists():
            print("integration report missing; Blender exit code", result.returncode)
            return 1
        report = json.loads(report_path.read_text(encoding="utf-8"))
        report["uninstall"] = uninstall_check(blender, env, profile)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps({k: report[k] for k in ("blender_version", "tests_run", "successful", "duration_seconds", "uninstall")}, indent=1))
        for item in report["failures"] + report["errors"]:
            print("FAILED:", item["test"])
        print("report:", report_path)
        return 0 if report["successful"] and report["uninstall"]["clean"] else 1
    finally:
        if args.keep_profile:
            print("isolated profile kept at", profile)
        else:
            shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
