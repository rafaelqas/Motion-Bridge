"""Schema-level contracts: examples, negative fixtures and packaged copies."""

import importlib.util
import json
import unittest
from pathlib import Path

import _paths  # noqa: F401
from motionbridge_core.errors import MBError
from motionbridge_core.schema import load_schema, validate_command, validate_document

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples"

NEGATIVE = [
    ("missing payload", {"schema_version": "1.0", "command_id": "n1", "operation": "get_capabilities"}, "INVALID_SCHEMA"),
    ("bad command id", {"schema_version": "1.0", "command_id": "has space", "operation": "get_capabilities", "payload": {}}, "INVALID_PARAMETER"),
    ("unknown operation", {"schema_version": "1.0", "command_id": "n3", "operation": "rm_rf", "payload": {}}, "INVALID_SCHEMA"),
    ("major version", {"schema_version": "3.0", "command_id": "n4", "operation": "get_capabilities", "payload": {}}, "UNSUPPORTED_VERSION"),
    ("negative start", {"schema_version": "1.0", "command_id": "n5", "operation": "animate_gesture", "character_id": "A",
                        "payload": {"gesture": "fist", "side": "right", "start_seconds": -1, "duration_seconds": 1}}, "INVALID_PARAMETER"),
    ("zero duration", {"schema_version": "1.0", "command_id": "n6", "operation": "animate_gesture", "character_id": "A",
                       "payload": {"gesture": "fist", "side": "right", "start_seconds": 0, "duration_seconds": 0}}, "INVALID_PARAMETER"),
    ("camera side", {"schema_version": "1.0", "command_id": "n7", "operation": "animate_gesture", "character_id": "A",
                     "payload": {"gesture": "fist", "side": "camera_left", "start_seconds": 0, "duration_seconds": 1}}, "INVALID_PARAMETER"),
    ("bezier without points", {"schema_version": "1.0", "command_id": "n8", "operation": "animate_gesture", "character_id": "A",
                               "payload": {"gesture": "fist", "side": "right", "start_seconds": 0, "duration_seconds": 1,
                                           "easing": "bezier"}}, "INVALID_SCHEMA"),
    ("finger on fist", {"schema_version": "1.0", "command_id": "n9", "operation": "animate_gesture", "character_id": "A",
                        "payload": {"gesture": "fist", "finger": "index", "side": "right", "start_seconds": 0,
                                    "duration_seconds": 1}}, "INVALID_PARAMETER"),
    ("pose clip with gesture", {"schema_version": "1.0", "command_id": "n10", "operation": "plan_animation", "character_id": "A",
                                "payload": {"clips": [{"type": "pose", "gesture": "fist", "fingers": {"index": {"curl": 1}},
                                                       "side": "left", "start_seconds": 0, "duration_seconds": 1}]}}, "INVALID_SCHEMA"),
    ("curl out of range", {"schema_version": "1.0", "command_id": "n11", "operation": "set_semantic_pose", "character_id": "A",
                           "payload": {"side": "left", "fingers": {"index": {"curl": 1.2}}}}, "INVALID_PARAMETER"),
    ("commit pose without timing", {"schema_version": "1.0", "command_id": "n12", "operation": "set_semantic_pose",
                                    "character_id": "A", "payload": {"side": "left", "fingers": {"index": {"curl": 1}},
                                                                     "output": "commit"}}, "INVALID_SCHEMA"),
    ("remove without confirm", {"schema_version": "1.0", "command_id": "n13", "operation": "remove_animation",
                                "character_id": "A", "operation_id": "x", "payload": {"confirm": False}}, "INVALID_PARAMETER"),
    ("too many clips", {"schema_version": "1.0", "command_id": "n14", "operation": "plan_animation", "character_id": "A",
                        "payload": {"clips": [{"type": "gesture", "gesture": "fist", "side": "left", "start_seconds": i,
                                               "duration_seconds": 0.5} for i in range(65)]}}, "INVALID_PARAMETER"),
]


def _load_examples():
    for path in sorted(EXAMPLES.glob("*.json")):
        if path.name == "lip_sync_cues.json":
            continue
        data = json.loads(path.read_text(encoding="utf-8").replace("${plan_id}", "plan_0123456789abcdef"))
        if isinstance(data, list):  # a batch of commands
            for index, command in enumerate(data):
                yield f"{path.name}[{index}]", command
        else:
            yield path.name, data
    for session in sorted(EXAMPLES.glob("*.jsonl")):
        for line_no, line in enumerate(session.read_text(encoding="utf-8").splitlines(), 1):
            if line.strip():
                yield f"{session.name}:{line_no}", json.loads(line.replace("${plan_id}", "plan_0123456789abcdef"))


class SchemaContractTests(unittest.TestCase):
    def test_examples_are_valid_commands(self):
        count = 0
        for name, command in _load_examples():
            with self.subTest(example=name):
                validate_command(command)
                count += 1
        self.assertGreaterEqual(count, 20)

    def test_viseme_cue_example_matches_m3_contract(self):
        cues = json.loads((EXAMPLES / "lip_sync_cues.json").read_text(encoding="utf-8"))
        self.assertEqual(validate_document("viseme_cues", cues), [])
        cues["cues"][0]["viseme_id"] = "AA"
        self.assertNotEqual(validate_document("viseme_cues", cues), [])

    def test_negative_fixtures(self):
        for name, command, code in NEGATIVE:
            with self.subTest(case=name):
                with self.assertRaises(MBError) as ctx:
                    validate_command(command)
                self.assertEqual(ctx.exception.code, code, ctx.exception.details)
                self.assertTrue(ctx.exception.message)

    def test_defaults_are_filled(self):
        cmd, _ = validate_command({"schema_version": "1.0", "command_id": "d1", "operation": "animate_gesture",
                                   "character_id": "A", "payload": {"gesture": "point", "side": "left",
                                                                    "start_seconds": 0, "duration_seconds": 1}})
        payload = cmd["payload"]
        self.assertEqual(payload["strength"], 1.0)
        self.assertEqual(payload["easing"], "ease_in_out_cubic")
        self.assertEqual(payload["output"], "plan")
        self.assertEqual(payload["stagger_seconds"], 0)
        self.assertFalse(cmd["dry_run"])
        plan, _ = validate_command({"schema_version": "1.0", "command_id": "d2", "operation": "plan_animation",
                                    "character_id": "A", "payload": {"clips": [{"type": "gesture", "gesture": "fist",
                                                                                "side": "left", "start_seconds": 0,
                                                                                "duration_seconds": 1}]}})
        self.assertEqual(plan["payload"]["clips"][0]["track"], "hands")

    def test_every_schema_loads_with_strict_keywords(self):
        for name in ("command", "response", "rig_profile", "viseme_cues"):
            self.assertIn("$schema", load_schema(name))

    def test_packaged_copies_match_sources(self):
        # Imported (not run as a subprocess) so the test also works inside Blender's Python.
        spec = importlib.util.spec_from_file_location("mb_sync_core", ROOT / "scripts" / "sync_core.py")
        sync_core = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sync_core)
        self.assertEqual(sync_core.check(), [])


if __name__ == "__main__":
    unittest.main()
