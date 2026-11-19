"""M2 demo: the same JSON drives the 1.1 gestures on rig A, rig B (Mixamo/Euler) and rig C (Rigify).

Saves dist/demo/motionbridge_m2_demo_<fixture>.blend with the gesture schedule in the scene
property ``mb_demo_gestures`` (read by scripts/capture_previews.py for the contact sheets).
"""

import json

import bpy

import mbtest
from mbtest import BlenderTestCase, execute

SCHEDULE = [("spread", 0.0), ("relaxed", 1.0), ("pinch", 2.0), ("ok", 3.0), ("peace", 4.0), ("grip", 5.0)]
FIXTURES = (("rig_fixture_a", "RigA"), ("rig_fixture_b", "RigB"), ("rig_fixture_c", "RigC"))


class M2DemoTests(BlenderTestCase):
    def test_same_commands_on_three_rigs(self):
        out = mbtest.ROOT / "dist" / "demo"
        out.mkdir(parents=True, exist_ok=True)
        for fixture, character in FIXTURES:
            with self.subTest(rig=fixture):
                mbtest.clear_user_profiles()
                mbtest.open_fixture(fixture)
                scene = bpy.context.scene
                scene.frame_end = 1 + int(6.5 * scene.render.fps)
                self.calibrate(character, save_to_user_dir=False)
                with mbtest.Timer() as t:
                    for name, start in SCHEDULE:
                        self.assertOk(execute("animate_gesture", {
                            "gesture": name, "side": "right", "start_seconds": start, "duration_seconds": 0.7,
                            "stagger_seconds": 0.03, "output": "commit"}, character_id=character, operation_id=f"m2_{name}"))
                report = self.assertOk(execute("validate_animation", {"committed": True}, character_id=character))
                self.assertTrue(report["passed"], json.dumps(report["violations"][:3], indent=1))
                scene["mb_demo_gestures"] = json.dumps([[name, start + 0.7] for name, start in SCHEDULE])
                bpy.ops.wm.save_as_mainfile(filepath=str(out / f"motionbridge_m2_demo_{fixture}.blend"), compress=True)
                fcurves = report["metrics"]
                mbtest.metric(f"m2_demo_{fixture}", commit_seconds=round(t.seconds, 3),
                              fidelity_deg=report["fidelity"]["max_error_deg"],
                              max_step_deg_per_frame=fcurves["max_step_deg_per_frame"])
