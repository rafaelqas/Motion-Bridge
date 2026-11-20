"""MCP sidecar: tool schemas and the compact responses added after the MB-005 agent test."""

import importlib.util
import json
import unittest
from pathlib import Path

import _paths  # noqa: F401
from motionbridge_core.engine import Engine
from motionbridge_core import new_command

import helpers  # tests/helpers.py: FakeBackend + fixture rigs

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("motionbridge_mcp", ROOT / "mcp_server" / "motionbridge_mcp.py")
mcp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mcp)


def _plan_response():
    engine = Engine(helpers.FakeBackend([helpers.fixture_rig("a")]))
    assert engine.execute(new_command("calibrate_rig", {}, character_id="RigA"))["status"] == "ok"
    clips = [{"type": "gesture", "gesture": "count", "sequence": [1, 2, 3], "side": "right", "start_seconds": 0.5,
              "duration_seconds": 2.4, "operation_id": "c"},
             {"type": "gesture", "gesture": "ok", "side": "right", "start_seconds": 3.1, "duration_seconds": 0.5,
              "operation_id": "o"}]
    return engine.execute(new_command("plan_animation", {"clips": clips}, character_id="RigA"))


class CompactResponseTest(unittest.TestCase):
    def test_plan_summary_keeps_what_agents_use_and_is_much_smaller(self):
        full = _plan_response()
        self.assertEqual(full["status"], "ok")
        small = mcp.compact_response(full)
        self.assertLess(len(json.dumps(small)) * 2, len(json.dumps(full)))
        self.assertEqual(small["data"]["plan_id"], full["data"]["plan_id"])
        self.assertEqual(small["data"]["conflicts"], full["data"]["conflicts"])
        self.assertEqual(len(small["data"]["clips"]), 4)  # three count beats + ok
        beat = small["data"]["clips"][1]
        self.assertEqual((beat["gesture"], beat["beat"], beat["operation_id"]), ("count", 1, "c"))
        self.assertIn("target", beat)
        self.assertEqual(len(beat["frames"]), 2)
        ok = small["data"]["clips"][3]
        self.assertIn("opposition", ok)
        self.assertNotIn("channels", ok)
        self.assertEqual(small["artifacts"][0]["operation_ids"], ["c", "o"])
        self.assertIn("verbose", small["data"]["detail"])

    def test_errors_and_responses_without_clips_are_untouched(self):
        err = {"status": "error", "error": {"code": "X"}, "data": None}
        self.assertIs(mcp.compact_response(err), err)
        other = {"status": "ok", "data": {"passed": True}, "artifacts": []}
        self.assertIs(mcp.compact_response(other), other)

    def test_tools_expose_verbose_and_plan_capture(self):
        tools = {t["name"]: t for t in mcp.build_tools()}
        for name in ("motionbridge_plan_animation", "motionbridge_commit_animation",
                     "motionbridge_animate_gesture", "motionbridge_set_semantic_pose"):
            self.assertIn("verbose", tools[name]["inputSchema"]["properties"])
        self.assertNotIn("verbose", tools["motionbridge_validate_animation"]["inputSchema"]["properties"])
        self.assertIn("plan_id", tools["motionbridge_capture_frame"]["inputSchema"]["properties"])


if __name__ == "__main__":
    unittest.main()
