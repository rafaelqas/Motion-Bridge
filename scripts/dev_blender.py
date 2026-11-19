"""Run Blender with the current MotionBridge build installed in an isolated dev profile.

    python scripts/dev_blender.py [--no-build] -- [blender arguments...]

Examples:
    python scripts/dev_blender.py -- assets/rig_fixture_a.blend            # interactive UI testing
    python scripts/dev_blender.py -- --background assets/rig_fixture_a.blend \
        --python scripts/mb_cli.py -- --commands examples/agent_session.jsonl --out dist/demo/responses.json

The profile lives in build/dev_profile (BLENDER_USER_RESOURCES), so your real Blender
preferences and extensions are never touched. Delete the folder to reset it.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_tools  # noqa: E402
import build_extension  # noqa: E402

PROFILE = blender_tools.ROOT / "build" / "dev_profile"


def main() -> int:
    if "--" in sys.argv:
        split = sys.argv.index("--")
        own, blender_args = sys.argv[1:split], sys.argv[split + 1:]
    else:
        own, blender_args = sys.argv[1:], []
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--blender")
    parser.add_argument("--no-build", action="store_true")
    args = parser.parse_args(own)
    blender = blender_tools.find_blender(args.blender)
    zip_path = blender_tools.ROOT / "dist" / f"motionbridge-{build_extension.manifest_version()}.zip"
    if not args.no_build or not zip_path.exists():
        zip_path = build_extension.build(blender)
    PROFILE.mkdir(parents=True, exist_ok=True)
    env = blender_tools.isolated_env(PROFILE)
    blender_tools.run([blender, "--command", "extension", "install-file", "-r", "user_default", "-e", str(zip_path)], env=env)
    return subprocess.call([blender, *blender_args], env=env)


if __name__ == "__main__":
    sys.exit(main())
