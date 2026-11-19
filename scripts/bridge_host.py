"""Run inside Blender: open the Agent Bridge and serve requests until told to stop (headless agent sessions).

    python scripts/dev_blender.py --no-build -- --background scene.blend --python scripts/bridge_host.py -- \
        [--save-as out.blend] [--stop-file stop.flag] [--max-seconds 600]

The main thread pumps the bridge (a background Blender has no event loop for timers). Stops when the
stop file appears, the time limit passes or the bridge closes; then optionally saves, disables the
extension (which must close the bridge) and prints a JSON status line ``MB-BRIDGE-HOST {...}``.
"""

from __future__ import annotations

import argparse
import importlib
import json
import socket
import sys
import time
from pathlib import Path

import addon_utils
import bpy


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--save-as")
    parser.add_argument("--stop-file")
    parser.add_argument("--max-seconds", type=float, default=600.0)
    args = parser.parse_args(argv)
    module = next(k for k in bpy.context.preferences.addons.keys() if k.endswith(".motionbridge"))
    api = importlib.import_module(module + ".api")
    host = importlib.import_module(module + ".adapter.bridge_host")
    info = api.start_bridge()
    print("MB-BRIDGE-HOST " + json.dumps({"event": "started", "port": info["port"]}), flush=True)
    deadline = time.time() + args.max_seconds
    stop_file = Path(args.stop_file) if args.stop_file else None
    while time.time() < deadline and host.running():
        host.pump_now()
        if stop_file is not None and stop_file.exists():
            break
        time.sleep(0.01)
    host.pump_now()
    port = info["port"]
    saved = None
    if args.save_as:
        bpy.ops.wm.save_as_mainfile(filepath=args.save_as, compress=True)
        saved = args.save_as
    connection_file = Path(api.bridge_info()["connection_file"])
    addon_utils.disable(module, default_set=False)  # must close the bridge
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        port_closed = False
    except OSError:
        port_closed = True
    print("MB-BRIDGE-HOST " + json.dumps({"event": "stopped", "saved": saved, "port_closed_after_disable": port_closed,
                                          "connection_file_removed": not connection_file.exists()}), flush=True)


main()
