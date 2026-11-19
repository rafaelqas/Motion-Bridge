"""Sync the vendored core, validate the manifest and build the installable extension ZIP.

    python scripts/build_extension.py [--blender PATH]

Outputs ``dist/motionbridge-<version>.zip`` and ``<zip>.sha256``. Uses Blender's own
``--command extension validate/build`` so the manifest is checked by the real tooling.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_tools  # noqa: E402
import sync_core  # noqa: E402

ROOT = blender_tools.ROOT
EXT = ROOT / "blender_extension"
DIST = ROOT / "dist"


def manifest_version() -> str:
    text = (EXT / "blender_manifest.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise SystemExit("version not found in blender_manifest.toml")
    return match.group(1)


def build(blender: str) -> Path:
    sync_core.sync()
    problems = sync_core.check()
    if problems:
        raise SystemExit(f"vendored core diverged: {problems}")
    blender_tools.run([blender, "--factory-startup", "--command", "extension", "validate", str(EXT)])
    DIST.mkdir(exist_ok=True)
    zip_path = DIST / f"motionbridge-{manifest_version()}.zip"
    if zip_path.exists():
        zip_path.unlink()
    blender_tools.run([blender, "--factory-startup", "--command", "extension", "build",
                       "--source-dir", str(EXT), "--output-filepath", str(zip_path)])
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    (zip_path.parent / (zip_path.name + ".sha256")).write_text(f"{digest}  {zip_path.name}\n", encoding="utf-8")
    blender_tools.run([blender, "--factory-startup", "--command", "extension", "validate", str(zip_path)])
    print(f"built {zip_path} sha256={digest}")
    return zip_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--blender", help="path to the Blender executable (default: auto-detect or $BLENDER_EXE)")
    args = parser.parse_args()
    build(blender_tools.find_blender(args.blender))
    return 0


if __name__ == "__main__":
    sys.exit(main())
