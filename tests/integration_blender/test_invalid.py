"""RF-012 + robustness: invalid commands return stable errors and never corrupt the file."""

import json

import bpy

import mbtest
from mbtest import BlenderTestCase, execute

BAD_TEXTS = [
    ("not json", "{oops", "INVALID_SCHEMA"),
    ("nan", '{"schema_version":"1.0","command_id":"x","operation":"get_capabilities","payload":{"a":NaN}}', "INVALID_SCHEMA"),
    ("future major", '{"schema_version":"9.0","command_id":"x","operation":"get_capabilities","payload":{}}', "UNSUPPORTED_VERSION"),
    ("unknown op", '{"schema_version":"1.0","command_id":"x","operation":"exec_python","payload":{"code":"print(1)"}}', "INVALID_SCHEMA"),
]


class InvalidCommandTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        self.obj = bpy.data.objects["RigA"]

    def test_bad_commands_are_rejected_without_side_effects(self):
        pose = mbtest.pose_snapshot(self.obj)
        counts = mbtest.datablock_counts()
        api = mbtest.mb()
        for name, text, code in BAD_TEXTS:
            with self.subTest(case=name):
                self.assertCode(api.execute(text), code)
        cases = [
            ("animate_gesture", {"gesture": "fist", "side": "right", "start_seconds": 0, "duration_seconds": 0.5,
                                 "output": "commit"}, "RIG_NOT_CALIBRATED"),
            ("animate_gesture", {"gesture": "fist", "side": "right", "start_seconds": 0, "duration_seconds": -1},
             "INVALID_PARAMETER"),
            ("set_semantic_pose", {"side": "right", "fingers": {"index": {"curl": 2}}}, "INVALID_PARAMETER"),
            ("cancel_preview", {"preview_id": "pv_9999"}, "PREVIEW_NOT_FOUND"),
            ("animate_target", {}, "INVALID_PARAMETER"),
        ]
        for op, payload, code in cases:
            with self.subTest(op=op, code=code):
                self.assertCode(execute(op, payload, character_id="RigA"), code)
        self.assertCode(execute("inspect_rig", {}, character_id="RigA_body_typo"), "CHARACTER_NOT_FOUND")
        self.assertEqual(mbtest.pose_snapshot(self.obj), pose)
        self.assertEqual(mbtest.datablock_counts(), counts)
        self.assertIsNone(self.obj.animation_data)

    def test_ui_operator_and_batch_entry_points(self):
        self.calibrate("RigA", save_to_user_dir=False)
        command = json.dumps(mbtest.command("get_capabilities"))
        self.assertEqual(bpy.ops.motionbridge.run_command(command_json=command), {"FINISHED"})
        wm = bpy.context.window_manager.motionbridge
        self.assertEqual(wm.last_status, "ok")
        lines = (mbtest.EXAMPLES / "agent_session.jsonl").read_text(encoding="utf-8")
        responses = mbtest.mb().execute_batch_text(lines)
        failed = [(r["command_id"], r.get("error")) for r in responses if r["status"] != "ok"]
        self.assertEqual(failed, [])
        self.assertEqual(responses[-1]["data"]["clips"][0]["operation_id"], "demo_open")
        self.assertEqual(mbtest.mb().execute_batch_text('[{"a": 1}, {"a": NaN}]')[0]["error"]["code"], "INVALID_SCHEMA")
