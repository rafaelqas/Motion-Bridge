"""End-to-end M4 test: an external MCP client animates a character in a running Blender (scenario C7).

    python scripts/e2e_mcp.py [--blender PATH] [--fixture assets/rig_fixture_a.blend --character RigA]

1. Blender (isolated dev profile, current build) opens the fixture and starts the Agent Bridge
   (scripts/bridge_host.py); the connection file lives in a temporary folder.
2. mcp_server/motionbridge_mcp.py is started as a subprocess and driven over stdio JSON-RPC, exactly
   like an MCP client (Claude Code, Claude Desktop...) would: initialize, tools/list, then the C7 flow
   (capabilities, characters, calibrate, plan, validate, preview, capture, cancel, commit, validate,
   inspect) plus negative cases (bad arguments, wrong token).
3. Blender saves, disables the extension (the bridge must close) and quits; the saved file is
   reopened headless to check the committed clips persisted without the bridge.
Writes tests/reports/e2e-mcp-<stamp>.json; exit code 0 only when every check passed.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_tools  # noqa: E402

ROOT = blender_tools.ROOT
sys.path.insert(0, str(ROOT / "core"))
from motionbridge_core.bridge import BridgeClient, read_connection_file  # noqa: E402
from motionbridge_core.version import SCHEMA_VERSION  # noqa: E402


class McpClient:
    def __init__(self, env: dict[str, str]) -> None:
        self.proc = subprocess.Popen([sys.executable, str(ROOT / "mcp_server" / "motionbridge_mcp.py")], cwd=ROOT,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                                     text=True, encoding="utf-8")
        self.next_id = 0

    def request(self, method: str, params: dict | None = None) -> dict:
        self.next_id += 1
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}}) + "\n")
        self.proc.stdin.flush()
        reply = json.loads(self.proc.stdout.readline())
        assert reply.get("id") == self.next_id, reply
        return reply

    def notify(self, method: str) -> None:
        assert self.proc.stdin
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, **arguments) -> tuple[dict | None, dict]:
        result = self.request("tools/call", {"name": name, "arguments": arguments})["result"]
        texts = [c["text"] for c in result["content"] if c["type"] == "text"]
        try:
            data = json.loads(texts[-1]) if texts else None
        except ValueError:  # guide answers in plain text
            data = None
        return data, result

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait(10)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--blender")
    parser.add_argument("--fixture", default=str(ROOT / "assets" / "rig_fixture_a.blend"))
    parser.add_argument("--character", default="RigA")
    args = parser.parse_args()
    blender = blender_tools.find_blender(args.blender)
    work = Path(tempfile.mkdtemp(prefix="mb_e2e_"))
    env = dict(os.environ, MOTIONBRIDGE_BRIDGE_FILE=str(work / "bridge.json"), MOTIONBRIDGE_TOOLS="full")
    saved = work / "after_agent.blend"
    stop_flag = work / "stop.flag"
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: object = "") -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})
        print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail if not ok else ''}".rstrip(), flush=True)

    host = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "dev_blender.py"), "--no-build", "--blender", blender,
                             "--", "--background", args.fixture, "--python", str(ROOT / "scripts" / "bridge_host.py"),
                             "--", "--save-as", str(saved), "--stop-file", str(stop_flag), "--max-seconds", "300"],
                            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace")
    started = time.time()
    while read_connection_file(work / "bridge.json") is None and time.time() - started < 120 and host.poll() is None:
        time.sleep(0.2)
    info = read_connection_file(work / "bridge.json")
    check("bridge_started_loopback", info is not None and info["host"] == "127.0.0.1", info and info.get("port"))
    timings: dict[str, float] = {}
    if info is not None:
        mcp = McpClient(env)
        try:
            init = mcp.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                              "clientInfo": {"name": "e2e", "version": "1"}})["result"]
            mcp.notify("notifications/initialized")
            check("mcp_initialize", init["serverInfo"]["name"] == "motionbridge")
            tools = {t["name"] for t in mcp.request("tools/list")["result"]["tools"]}
            check("mcp_tools_listed", {"motionbridge_animate_gesture", "motionbridge_capture_frame"} <= tools, len(tools))
            c = args.character
            t0 = time.time()
            data, _ = mcp.tool("motionbridge_get_capabilities")
            timings["first_call_s"] = round(time.time() - t0, 3)
            check("capabilities", data["status"] == "ok" and data["data"]["schema_version"] == SCHEMA_VERSION)
            data, _ = mcp.tool("motionbridge_list_characters")
            check("list_characters", c in [x["character_id"] for x in data["data"]["characters"]]
                  and all("profile_review" in x for x in data["data"]["characters"]))
            data, _ = mcp.tool("motionbridge_calibrate_rig", character_id=c, save_to_user_dir=False,
                               confirm_low_confidence=True)
            check("calibrate", data["status"] == "ok" and data["data"]["saved"])
            clips = [{"type": "gesture", "operation_id": "e2e_pinch", "gesture": "pinch", "side": "right",
                      "start_seconds": 0.0, "duration_seconds": 0.6},
                     {"type": "gesture", "operation_id": "e2e_count", "gesture": "count", "side": "right",
                      "start_seconds": 1.0, "duration_seconds": 3.0, "sequence": [1, 2, 3]}]
            data, raw = mcp.tool("motionbridge_plan_animation", character_id=c, clips=clips)
            plan_id = data["data"]["plan_id"] if data["status"] == "ok" else None
            check("plan", plan_id is not None, data.get("error"))
            compact_len = len(raw["content"][0]["text"])
            _full, raw_full = mcp.tool("motionbridge_plan_animation", character_id=c, clips=clips, verbose=True)
            full_len = len(raw_full["content"][0]["text"])
            check("plan_compact_by_default", compact_len * 2 < full_len and '"channels":' not in raw["content"][0]["text"]
                  and '"channels":' in raw_full["content"][0]["text"], f"compact={compact_len} verbose={full_len}")
            data, _ = mcp.tool("motionbridge_validate_animation", plan_id=plan_id)
            check("validate_plan", data["status"] == "ok" and data["data"]["passed"])
            data, _ = mcp.tool("motionbridge_preview_animation", plan_id=plan_id, time_seconds=0.6)
            check("preview", data["status"] == "ok" and data["data"]["applied"])
            t0 = time.time()
            data, raw = mcp.tool("motionbridge_capture_frame", character_id=c, view="thumb_side", size=256)
            timings["capture_s"] = round(time.time() - t0, 3)
            image = next((x for x in raw["content"] if x["type"] == "image"), None)
            png = base64.b64decode(image["data"]) if image else b""
            (work / "capture.png").write_bytes(png)
            meta = json.loads(raw["content"][-1]["text"])
            check("capture_returns_png", png.startswith(b"\x89PNG") and not raw["isError"]
                  and meta.get("source", {}).get("type") == "preview" and meta.get("frame") is None, len(png))
            _data, raw = mcp.tool("motionbridge_capture_frame", character_id=c, seconds=0.6)
            check("capture_mixing_preview_and_frame_refused", raw["isError"])
            data, _ = mcp.tool("motionbridge_cancel_preview", all=True)
            check("cancel_preview", data["status"] == "ok")
            _data, raw = mcp.tool("motionbridge_capture_frame", character_id=c, plan_id=plan_id, seconds=2.0, size=128)
            meta = json.loads(raw["content"][-1]["text"]) if not raw["isError"] else {}
            status_after, _ = mcp.tool("motionbridge_cancel_preview", all=True, dry_run=True)
            check("capture_plan_in_one_call", not raw["isError"] and meta.get("source", {}).get("plan_id") == plan_id
                  and status_after["data"].get("would_cancel") == [], meta)
            data, _ = mcp.tool("motionbridge_commit_animation", plan_id=plan_id)
            check("commit", data["status"] == "ok" and data["data"]["written"])
            data, _ = mcp.tool("motionbridge_validate_animation", character_id=c, committed=True)
            check("validate_committed", data["status"] == "ok" and data["data"]["passed"],
                  data.get("data", {}).get("fidelity"))
            data, _ = mcp.tool("motionbridge_manage_operation", character_id=c, action="inspect", operation_id="e2e_count")
            check("inspect_operation", data["status"] == "ok" and len(data["data"]["clips"]) == 3)
            data, raw = mcp.tool("motionbridge_animate_gesture", character_id=c, gesture="fist", side="sideways",
                                 start_seconds=0, duration_seconds=1)
            check("bad_arguments_rejected_cleanly", raw["isError"] and data["error"]["code"] in ("INVALID_SCHEMA", "INVALID_PARAMETER"))
            data, raw = mcp.tool("motionbridge_execute", command={"operation": "make_coffee"})
            check("raw_invalid_command_rejected", raw["isError"])
            with BridgeClient(dict(info, token="not-the-token")) as intruder:
                check("wrong_token_rejected", intruder.call("ping")["error"]["code"] == "UNAUTHORIZED")
            data, _ = mcp.tool("motionbridge_status")
            check("status_audit", data["requests"] >= 10 and data["auth_failures"] == 1, data.get("requests"))
        finally:
            mcp.close()
        # schema 1.19: the lean tool set (the default): six small tools, payloads from guide
        lean = McpClient(dict(env, MOTIONBRIDGE_TOOLS="lean"))
        try:
            init = lean.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                               "clientInfo": {"name": "e2e", "version": "1"}})["result"]
            lean.notify("notifications/initialized")
            listed = lean.request("tools/list")["result"]["tools"]
            check("lean_tools_small", len(listed) == 6 and len(json.dumps(listed)) < 8000 and "guide" in init["instructions"],
                  len(json.dumps(listed)))
            data, _ = lean.tool("motionbridge_scene")
            check("lean_scene", data["status"] == "ok" and args.character in [x["character_id"] for x in data["characters"]])
            _d, raw = lean.tool("motionbridge_guide", operation="pose_joints")
            check("lean_guide", "keys" in raw["content"][0]["text"] and not raw["isError"])
            data, _ = lean.tool("motionbridge_batch", character_id=args.character, steps=[
                {"operation": "read_joints", "payload": {"times": [0.0]}},
                {"operation": "validate_animation", "payload": {"committed": True}}])
            check("lean_batch", data["status"] == "ok" and len(data["steps"]) == 2, data.get("failed_step"))
            data, raw = lean.tool("motionbridge_do", operation="pose_joints", character_id=args.character,
                                  payload={"keys": [{"seconds": 0.0, "joints": {"tail": {"out": 1}}}]})
            check("lean_do_refuses_cleanly", raw["isError"] and data["error"]["code"] == "INVALID_PARAMETER")
            # schema 1.22: the raw geometry reaches the agent through the lean read_joints tool
            data, _ = lean.tool("motionbridge_read_joints", character_id=args.character, times=[0.0], points=True,
                                contacts=True, objects=True)
            key = ((data.get("data") or {}).get("read_joints") or {}).get("keys", [{}])[0]
            check("lean_read_joints_geometry", data.get("status") == "ok" and key.get("points")
                  and "contacts" in key and "objects" in key, json.dumps(key)[:300])
        finally:
            lean.close()
    stop_flag.write_text("stop")
    try:
        out, _ = host.communicate(timeout=180)
    except subprocess.TimeoutExpired:
        host.kill()
        out, _ = host.communicate()
    status = [json.loads(line.split("MB-BRIDGE-HOST ", 1)[1]) for line in out.splitlines() if "MB-BRIDGE-HOST " in line]
    final = status[-1] if status else {}
    check("disable_closes_bridge", final.get("port_closed_after_disable") is True and final.get("connection_file_removed") is True, final)
    check("no_tracebacks_in_blender", "Traceback" not in out, out[-2000:] if "Traceback" in out else "")
    if saved.exists():
        verify = work / "verify.jsonl"
        verify.write_text(json.dumps({"schema_version": "1.1", "command_id": "v", "operation": "inspect_animation",
                                      "character_id": args.character, "payload": {}}) + "\n", encoding="utf-8")
        result = work / "verify.json"
        subprocess.run([sys.executable, str(ROOT / "scripts" / "dev_blender.py"), "--no-build", "--blender", blender, "--",
                        "--background", str(saved), "--python", str(ROOT / "scripts" / "mb_cli.py"), "--",
                        "--commands", str(verify), "--out", str(result)], cwd=ROOT, env=env, capture_output=True)
        responses = json.loads(result.read_text(encoding="utf-8")) if result.exists() else {}
        responses = responses.get("responses", responses) if isinstance(responses, dict) else responses
        ops = {c["operation_id"] for c in responses[0]["data"]["clips"]} if responses and responses[0]["status"] == "ok" else set()
        check("persisted_after_reopen", ops == {"e2e_pinch", "e2e_count"}, sorted(ops))
    else:
        check("persisted_after_reopen", False, "file not saved")
    report = {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"), "blender": blender_tools.blender_version(blender),
              "fixture": Path(args.fixture).name, "checks": checks, "timings": timings,
              "passed": all(c["ok"] for c in checks), "work_dir": str(work)}
    out_path = ROOT / "tests" / "reports" / f"e2e-mcp-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"{sum(c['ok'] for c in checks)}/{len(checks)} checks; report {out_path}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
