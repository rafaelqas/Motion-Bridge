"""M2 in real Blender: spread/opposition/relax, contact, Rigify control rig, migration, composition, sequences.

RF-013 (spread, opposition, relax), RF-014 (alternative rigs incl. a control rig), RF-015 (operations with
several clips), RF-016 (blend / schedule_after).
"""

import json

import bpy
from mathutils import Vector

import mbtest
from mbtest import BlenderTestCase, execute

LEGACY = mbtest.ROOT / "tests" / "fixtures" / "profile_v1_0_rig_a.json"


def gesture(name, start, duration=0.6, side="right", character="RigA", op=None, **extra):
    payload = {"gesture": name, "side": side, "start_seconds": start, "duration_seconds": duration, "output": "commit"}
    payload.update(extra)
    kw = {"character_id": character}
    if op:
        kw["operation_id"] = op
    return execute("animate_gesture", payload, **kw)


def frame_of(seconds: float) -> int:
    scene = bpy.context.scene
    return int(round(scene.frame_start + seconds * scene.render.fps / scene.render.fps_base))


def tail(obj, bone: str) -> Vector:
    return obj.matrix_world @ obj.pose.bones[bone].tail


class ControlsInBlenderTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        self.obj = bpy.data.objects["RigA"]
        self.profile = self.calibrate("RigA", save_to_user_dir=False)["profile"]

    def validate(self, character="RigA"):
        data = self.assertOk(execute("validate_animation", {"committed": True}, character_id=character))
        self.assertTrue(data["passed"], json.dumps(data["violations"][:3], indent=1))
        return data

    def test_pinch_tips_touch_in_the_scene(self):
        self.assertOk(gesture("pinch", 0.0, op="pinch"))
        bpy.context.scene.frame_set(frame_of(0.6) + 1)
        fingers = self.profile["sides"]["right"]["fingers"]
        gap = (tail(self.obj, fingers["thumb"]["joints"][-1]) - tail(self.obj, fingers["index"]["joints"][-1])).length
        length = sum(self.obj.data.bones[b].length for b in fingers["index"]["joints"])
        self.assertLess(gap / length, 0.05)
        report = self.validate()
        mbtest.metric("pinch_contact_rig_a", gap_m=round(gap, 5), relative=round(gap / length, 4),
                      fidelity_deg=report.get("fidelity", {}).get("max_error_deg"))

    def test_all_1_1_gestures_commit_validate_and_survive_reopen(self):
        names = ("spread", "relaxed", "pinch", "ok", "peace", "grip")
        for k, name in enumerate(names):
            self.assertOk(gesture(name, float(k), op=f"g_{name}"))
        report = self.validate()
        path = mbtest.save_as("m2_gestures_a.blend")
        bpy.context.scene.frame_set(frame_of(1.6))
        before = {b: tuple(pb.rotation_quaternion) for b, pb in self.obj.pose.bones.items()}
        mbtest.reopen(path)
        obj = bpy.data.objects["RigA"]
        bpy.context.scene.frame_set(frame_of(1.6))
        for bone, q in before.items():
            self.assertLess(mbtest.quat_angle_deg(q, tuple(obj.pose.bones[bone].rotation_quaternion)), 1e-3)
        mbtest.metric("m2_gestures_rig_a", fidelity_deg=report["fidelity"]["max_error_deg"],
                      max_step_deg=report["metrics"]["max_step_deg_per_frame"])

    def test_spread_moves_fingertips_apart_in_the_scene(self):
        fingers = self.profile["sides"]["right"]["fingers"]
        tips = [fingers[f]["joints"][-1] for f in ("index", "pinky")]
        before = (tail(self.obj, tips[0]) - tail(self.obj, tips[1])).length
        self.assertOk(execute("set_semantic_pose", {"side": "right", "fingers": {"index": {"spread": 1.0},
                                                                               "pinky": {"spread": 1.0}}},
                              character_id="RigA"))
        bpy.context.view_layer.update()
        after = (tail(self.obj, tips[0]) - tail(self.obj, tips[1])).length
        self.assertGreater(after, before + 0.01)
        self.assertOk(execute("cancel_preview", {"all": True}))

    def test_blend_and_schedule_after(self):
        self.assertOk(gesture("fist", 0.0, 1.0, op="base"))
        self.assertCode(gesture("spread", 0.5, 1.0, op="layer"), "CHANNEL_CONFLICT")
        self.assertOk(gesture("spread", 0.5, 1.0, op="layer", on_conflict="blend", blend_weight=0.5))
        moved = self.assertOk(gesture("point", 0.2, 0.5, op="later", on_conflict="schedule_after"))
        self.assertEqual(moved["commit"]["rescheduled"][0]["to_seconds"], 1.5)
        self.validate()

    def test_count_and_wave_are_single_operations(self):
        data = self.assertOk(gesture("count", 0.0, 4.0, op="count", sequence=[1, 2, 3, 4]))
        self.assertEqual(len(data["plan"]["clips"]), 4)
        self.assertOk(gesture("wave_fingers", 4.5, 2.0, op="wave", cycles=2))
        self.validate()
        removed = self.assertOk(execute("remove_animation", {"confirm": True}, character_id="RigA", operation_id="count"))
        self.assertEqual(removed["removed"], ["count"])
        clips = json.loads(self.obj.animation_data.action["motionbridge_state"])["clips"]
        self.assertEqual({c["operation_id"] for c in clips}, {"wave"})


class RigifyTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_c")
        self.obj = bpy.data.objects["RigC"]

    def test_rigify_controls_drive_the_deform_bones(self):
        with mbtest.Timer() as t:
            data = self.calibrate("RigC", save_to_user_dir=False)
        fingers = data["profile"]["sides"]["left"]["fingers"]
        self.assertEqual(fingers["index"]["joints"], ["f_index.01.L", "f_index.02.L", "f_index.03.L"])
        rest_tip = tail(self.obj, "DEF-f_index.03.L").copy()
        rest_spread = (tail(self.obj, "DEF-f_index.03.L") - tail(self.obj, "DEF-f_pinky.03.L")).length
        self.assertOk(gesture("fist", 0.0, 0.5, side="left", character="RigC", op="fist"))
        bpy.context.scene.frame_set(frame_of(0.5) + 1)
        moved = (tail(self.obj, "DEF-f_index.03.L") - rest_tip).length
        self.assertGreater(moved, 0.03)  # the deforming fingertip really closes
        report = self.assertOk(execute("validate_animation", {"committed": True}, character_id="RigC"))
        self.assertTrue(report["passed"], report["violations"][:3])
        self.assertOk(gesture("spread", 1.0, 0.5, side="left", character="RigC", op="spread"))
        bpy.context.scene.frame_set(frame_of(1.5) + 1)
        spread = (tail(self.obj, "DEF-f_index.03.L") - tail(self.obj, "DEF-f_pinky.03.L")).length
        self.assertGreater(spread, rest_spread + 0.01)
        mbtest.metric("rigify_rig_c", calibrate_seconds=round(t.seconds, 3), deform_tip_motion_m=round(moved, 4),
                      fidelity_deg=report["fidelity"]["max_error_deg"])


class MigrationInBlenderTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        text = bpy.data.texts.new("MB_profile_RigA.json")
        text.write(LEGACY.read_text(encoding="utf-8"))

    def test_1_0_profile_is_extended_with_a_backup_that_persists(self):
        listing = self.assertOk(execute("list_characters"))
        self.assertFalse(listing["characters"][0]["hand_controls"])
        self.assertOk(gesture("fist", 0.0, op="m1"))
        err = self.assertCode(gesture("spread", 1.0, op="m2"), "RIG_NOT_CALIBRATED")
        self.assertEqual(err["details"]["control"], "spread")
        resp = execute("calibrate_rig", {"mode": "extend_saved", "save_to_user_dir": False}, character_id="RigA")
        data = self.assertOk(resp)
        self.assertIn("backup", [a["type"] for a in resp["artifacts"]])
        self.assertEqual(data["profile"]["sides"]["right"]["fingers"]["middle"]["flex_signs"], [-1, 1, -1])
        backup = bpy.data.texts.get("MB_backup_profile_RigA.v1.0.json")
        self.assertIsNotNone(backup)
        self.assertEqual(json.loads(backup.as_string())["schema_version"], "1.0")
        self.assertOk(gesture("spread", 1.0, op="m2"))
        path = mbtest.save_as("m2_migrated.blend")
        mbtest.reopen(path)
        saved = json.loads(bpy.data.texts["MB_profile_RigA.json"].as_string())
        self.assertEqual(saved["schema_version"], "1.1")
        self.assertIn("MB_backup_profile_RigA.v1.0.json", bpy.data.texts)
        listing = self.assertOk(execute("list_characters"))
        self.assertTrue(listing["characters"][0]["hand_controls"])
