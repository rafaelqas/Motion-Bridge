"""V1 demo (plan 23.1) and C1/C2/C7: open -> fist -> point -> thumbs up, on rig A and rig B.

Saves the demo files to dist/demo/ for manual review and capture_previews.py.
"""

import json

import bpy

import mbtest
from mbtest import BlenderTestCase, execute

DEMO_DIR = mbtest.ROOT / "dist" / "demo"


def _sequence(character: str) -> dict:
    command = json.loads((mbtest.EXAMPLES / "hand_sequence.json").read_text(encoding="utf-8"))
    command["character_id"] = character
    return command


class DemoSequenceTests(BlenderTestCase):
    def _run_demo(self, fixture: str, character: str) -> dict:
        mbtest.open_fixture(fixture)
        api = mbtest.mb()
        steps = {}
        steps["capabilities"] = self.assertOk(execute("get_capabilities"))
        steps["inspect"] = self.assertOk(execute("inspect_rig", {"include_bones": False}, character_id=character))
        self.assertOk(execute("propose_rig_profile", {}, character_id=character))
        self.calibrate(character, save_to_user_dir=False)
        with mbtest.Timer() as plan_timer:
            plan = self.assertOk(api.execute(_sequence(character)))
        self.assertEqual(plan["conflicts"], {"committed": [], "foreign": [], "existing_operation_ids": []})
        preview = self.assertOk(execute("preview_animation", {"plan_id": plan["plan_id"], "time_seconds": 2.5}))
        report = self.assertOk(execute("validate_animation", {"plan_id": plan["plan_id"]}))
        self.assertTrue(report["passed"], report["violations"])
        self.assertOk(execute("cancel_preview", {"preview_id": preview["preview_id"]}))
        with mbtest.Timer() as commit_timer:
            commit = self.assertOk(execute("commit_animation", {"plan_id": plan["plan_id"]}))
        self.assertEqual(commit["committed"], ["demo_open", "demo_fist", "demo_point", "demo_thumbs_up"])
        validated = self.assertOk(execute("validate_animation", {"committed": True}, character_id=character))
        self.assertTrue(validated["passed"], validated["violations"])
        DEMO_DIR.mkdir(parents=True, exist_ok=True)
        scene = bpy.context.scene
        scene.frame_end = 1 + int(4.5 * scene.render.fps)
        path = DEMO_DIR / f"motionbridge_demo_{fixture}.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=True, copy=True)
        mbtest.metric(f"demo_{fixture}", plan_seconds=round(plan_timer.seconds, 4), commit_seconds=round(commit_timer.seconds, 4),
                      fcurves=commit["fcurve_count"], keys=commit["key_count"],
                      fidelity_deg=validated["fidelity"]["max_error_deg"],
                      max_step_deg_per_frame=validated["metrics"]["max_step_deg_per_frame"], file=str(path))
        return {"plan": plan, "commit": commit, "validated": validated}

    def test_demo_on_rig_a(self):
        result = self._run_demo("rig_fixture_a", "RigA")
        obj = bpy.data.objects["RigA"]
        scene = bpy.context.scene
        poses = {}
        for name, seconds in (("open", 1.0), ("fist", 2.0), ("point", 3.0), ("thumbs_up", 4.0)):
            scene.frame_set(int(round(1 + seconds * scene.render.fps)))
            poses[name] = {b: tuple(obj.pose.bones[b].rotation_quaternion) for b in ("index_02.R", "middle_02.R", "thumb_02.R")}
        ident = (1, 0, 0, 0)
        self.assertLess(mbtest.quat_angle_deg(ident, poses["open"]["middle_02.R"]), 0.5)
        self.assertGreater(mbtest.quat_angle_deg(ident, poses["fist"]["middle_02.R"]), 90.0)
        self.assertLess(mbtest.quat_angle_deg(ident, poses["point"]["index_02.R"]), 0.5)
        self.assertGreater(mbtest.quat_angle_deg(ident, poses["point"]["middle_02.R"]), 90.0)
        self.assertLess(mbtest.quat_angle_deg(ident, poses["thumbs_up"]["thumb_02.R"]), 0.5)
        self.assertGreater(mbtest.quat_angle_deg(ident, poses["thumbs_up"]["index_02.R"]), 90.0)
        self.assertLess(result["validated"]["fidelity"]["max_error_deg"], 2.5)

    def test_same_json_on_rig_b(self):
        result = self._run_demo("rig_fixture_b", "RigB")
        self.assertTrue(any(a.name.startswith("MB_RigB") for a in bpy.data.actions))
        self.assertLess(result["validated"]["fidelity"]["max_error_deg"], 2.5)
