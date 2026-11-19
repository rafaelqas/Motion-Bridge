"""Headless JSON command runner (the M1 agent contract without MCP). Runs inside Blender:

    blender --background scene.blend --python scripts/mb_cli.py -- \
        --commands examples/agent_session.jsonl --out responses.json [--save | --save-as out.blend]

* ``--commands``: a .json file (one command or an array) or .jsonl (one command per line).
  The literal string "${plan_id}" is replaced by the latest plan_id returned.
* Responses are written as a JSON array; exit code 0 when every command succeeded, 3 otherwise.
* Commands are data validated against schemas/command_v1.schema.json; nothing is evaluated.

Use scripts/dev_blender.py to run this against the freshly built extension in an isolated profile.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path

import addon_utils
import bpy

MAX_FILE_BYTES = 1024 * 1024


def motionbridge_api():
    for name in bpy.context.preferences.addons.keys():
        if name.endswith(".motionbridge"):
            return importlib.import_module(name + ".api")
    for mod in addon_utils.modules(refresh=True):
        if mod.__name__.endswith(".motionbridge"):
            addon_utils.enable(mod.__name__, default_set=False)
            return importlib.import_module(mod.__name__ + ".api")
    raise SystemExit("MotionBridge extension is not installed in this Blender profile (see scripts/dev_blender.py)")


def main() -> int:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(prog="mb_cli")
    parser.add_argument("--commands", required=True, type=Path)
    parser.add_argument("--out", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--save", action="store_true", help="save the opened .blend in place")
    group.add_argument("--save-as", type=Path, help="save the result to another .blend")
    args = parser.parse_args(argv)

    raw = args.commands.read_bytes()
    if len(raw) > MAX_FILE_BYTES:
        raise SystemExit(f"command file larger than {MAX_FILE_BYTES} bytes")
    api = motionbridge_api()
    responses = api.execute_batch_text(raw.decode("utf-8"))
    for resp in responses:
        err = resp.get("error")
        status = resp["status"] if not err else f"error {err['code']}: {err['message']}"
        print(f"[{resp.get('command_id')}] {resp.get('operation')}: {status}")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(responses, indent=2, ensure_ascii=False), encoding="utf-8")
        print("responses written to", args.out)
    if args.save:
        bpy.ops.wm.save_mainfile()
    elif args.save_as:
        args.save_as.parent.mkdir(parents=True, exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=str(args.save_as), compress=True)
    failed = sum(1 for r in responses if r["status"] != "ok")
    print(f"{len(responses) - failed}/{len(responses)} command(s) succeeded")
    return 0 if failed == 0 else 3


code = main()
if code:
    raise SystemExit(code)
