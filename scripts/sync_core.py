"""Synchronize the canonical sources into their packaged copies (or check they match).

    schemas/*.json                -> core/motionbridge_core/schemas/
    core/motionbridge_core/       -> blender_extension/vendor_core/motionbridge_core/

Usage:
    python scripts/sync_core.py          # copy
    python scripts/sync_core.py --check  # exit 1 if any copy diverged
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "schemas"
CORE = ROOT / "core" / "motionbridge_core"
CORE_SCHEMAS = CORE / "schemas"
VENDOR = ROOT / "blender_extension" / "vendor_core"
VENDOR_CORE = VENDOR / "motionbridge_core"
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
VENDOR_INIT = '"""Vendored copy of motionbridge_core. Do not edit: run scripts/sync_core.py."""\n'


def _tree(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for file in sorted(path.rglob("*")):
        if file.is_file() and "__pycache__" not in file.parts and file.suffix not in (".pyc", ".pyo"):
            out[file.relative_to(path).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
    return out


def diff_trees(a: Path, b: Path) -> list[str]:
    ta, tb = _tree(a), _tree(b)
    problems = []
    for name in sorted(set(ta) | set(tb)):
        if name not in ta:
            problems.append(f"extra file {b / name}")
        elif name not in tb:
            problems.append(f"missing file {b / name}")
        elif ta[name] != tb[name]:
            problems.append(f"content differs: {b / name}")
    return problems


def check() -> list[str]:
    problems = []
    schema_files = {p.name for p in SCHEMAS.glob("*.json")}
    for name in sorted(schema_files):
        target = CORE_SCHEMAS / name
        if not target.exists():
            problems.append(f"missing schema copy {target}")
        elif target.read_bytes() != (SCHEMAS / name).read_bytes():
            problems.append(f"schema copy differs: {target}")
    for extra in sorted({p.name for p in CORE_SCHEMAS.glob("*.json")} - schema_files):
        problems.append(f"stale schema copy {CORE_SCHEMAS / extra}")
    problems.extend(diff_trees(CORE, VENDOR_CORE))
    init = VENDOR / "__init__.py"
    if not init.exists() or init.read_text(encoding="utf-8") != VENDOR_INIT:
        problems.append(f"vendor package marker missing or different: {init}")
    return problems


def sync() -> None:
    CORE_SCHEMAS.mkdir(parents=True, exist_ok=True)
    for stale in CORE_SCHEMAS.glob("*.json"):
        if not (SCHEMAS / stale.name).exists():
            stale.unlink()
    for schema in SCHEMAS.glob("*.json"):
        shutil.copyfile(schema, CORE_SCHEMAS / schema.name)
    VENDOR.mkdir(parents=True, exist_ok=True)
    if VENDOR_CORE.exists():
        shutil.rmtree(VENDOR_CORE)
    shutil.copytree(CORE, VENDOR_CORE, ignore=IGNORE)
    (VENDOR / "__init__.py").write_text(VENDOR_INIT, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="only verify; do not copy")
    args = parser.parse_args(argv)
    if args.check:
        problems = check()
        for line in problems:
            print("DIVERGED:", line)
        print("sync check:", "OK" if not problems else f"{len(problems)} problem(s)")
        return 1 if problems else 0
    sync()
    problems = check()
    print("synced core and schemas" if not problems else f"sync incomplete: {problems}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
