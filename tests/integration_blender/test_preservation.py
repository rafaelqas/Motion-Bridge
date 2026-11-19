"""RF-011: existing (foreign) animation is never overwritten; conflicts are reported."""

import bpy

import mbtest
from mbtest import BlenderTestCase, execute

FIST = {"gesture": "fist", "side": "right", "start_seconds": 1.0, "duration_seconds": 0.5, "output": "commit"}


def make_foreign_action(obj, bone: str) -> bpy.types.Action:
    pb = obj.pose.bones[bone]
    pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
    pb.keyframe_insert("rotation_quaternion", frame=1)
    pb.rotation_quaternion = (0.9238795, 0.0, 0.0, 0.3826834)
    pb.keyframe_insert("rotation_quaternion", frame=30)
    pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
    action = obj.animation_data.action
    action.name = "AnimatorWork"
    return action


class PreservationTests(BlenderTestCase):
    def setUp(self):
        mbtest.open_fixture("rig_fixture_a")
        self.obj = bpy.data.objects["RigA"]
        self.calibrate("RigA", save_to_user_dir=False)

    def test_commit_coexists_with_existing_action(self):
        foreign = make_foreign_action(self.obj, "upper_arm.R")
        digest = mbtest.fcurve_digest(foreign)
        resp = execute("animate_gesture", FIST, character_id="RigA", operation_id="fist")
        self.assertOk(resp)
        placements = {a.get("placement") for a in resp["artifacts"] if a["type"] == "action"}
        self.assertEqual(placements, {"nla"})
        self.assertEqual(self.obj.animation_data.action, foreign)  # still the animator's active action
        self.assertEqual(mbtest.fcurve_digest(foreign), digest)    # untouched
        tracks = [t for t in self.obj.animation_data.nla_tracks if t.name.startswith("MB_")]
        self.assertEqual(len(tracks), 1)
        self.assertTrue(tracks[0].strips[0].action.get("motionbridge_owned"))
        scene = bpy.context.scene
        scene.frame_set(40)  # fist ends at frame 37; the animator's last key (frame 30) is held
        arm_q = tuple(self.obj.pose.bones["upper_arm.R"].rotation_quaternion)
        finger_q = tuple(self.obj.pose.bones["middle_02.R"].rotation_quaternion)
        self.assertGreater(mbtest.quat_angle_deg((1, 0, 0, 0), arm_q), 40.0)    # animator keys still play
        self.assertGreater(mbtest.quat_angle_deg((1, 0, 0, 0), finger_q), 60.0)  # MotionBridge fist plays
        report = self.assertOk(execute("validate_animation", {"committed": True}, character_id="RigA"))
        self.assertTrue(report["passed"], report["violations"])

    def test_conflicting_foreign_keys_block_commit(self):
        foreign = make_foreign_action(self.obj, "index_01.R")
        digest = mbtest.fcurve_digest(foreign)
        counts = mbtest.datablock_counts()
        err = self.assertCode(execute("animate_gesture", FIST, character_id="RigA", operation_id="fist"), "CHANNEL_CONFLICT")
        self.assertEqual(err["details"]["foreign"][0]["action"], "AnimatorWork")
        self.assertEqual(mbtest.fcurve_digest(foreign), digest)
        self.assertEqual(mbtest.datablock_counts(), counts)
        self.assertEqual(len(self.obj.animation_data.nla_tracks), 0)
        # The other hand is free: committing there works and leaves the animator's keys alone.
        self.assertOk(execute("animate_gesture", dict(FIST, side="left"), character_id="RigA", operation_id="left"))
        self.assertEqual(mbtest.fcurve_digest(foreign), digest)
