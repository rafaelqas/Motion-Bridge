"""Helpers for scripts that drive a Blender executable from a normal Python interpreter."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANDIDATES = [
    r"E:\SteamLibrary\steamapps\common\Blender\blender.exe",
    r"C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe",
    r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe",
    r"C:\Program Files\Blender Foundation\Blender 4.5\blender.exe",
    "/usr/bin/blender",
    "/Applications/Blender.app/Contents/MacOS/Blender",
]


def find_blender(explicit: str | None = None) -> str:
    for value in (explicit, os.environ.get("BLENDER_EXE")):
        if value:
            if Path(value).exists():
                return value
            raise SystemExit(f"Blender executable not found: {value}")
    for candidate in CANDIDATES:
        if Path(candidate).exists():
            return candidate
    found = shutil.which("blender")
    if found:
        return found
    raise SystemExit("Blender not found. Pass --blender PATH or set BLENDER_EXE.")


def run(cmd: list[str], *, env: dict[str, str] | None = None, check: bool = True, timeout: int = 900) -> subprocess.CompletedProcess:
    print("$", " ".join(f'"{c}"' if " " in c else c for c in cmd), flush=True)
    result = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if result.stdout:
        sys.stdout.write(result.stdout)
    if result.stderr:
        sys.stderr.write(result.stderr)
    if check and result.returncode != 0:
        raise SystemExit(f"command failed with exit code {result.returncode}")
    return result


def blender_version(blender: str) -> str:
    out = subprocess.run([blender, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    return out.splitlines()[0].strip() if out else "unknown"


def isolated_env(user_dir: Path) -> dict[str, str]:
    """Environment that points Blender's user config/extensions to a throwaway folder."""
    env = dict(os.environ)
    env["BLENDER_USER_RESOURCES"] = str(user_dir)
    return env
