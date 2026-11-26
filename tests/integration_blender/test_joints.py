"""pose_joints / read_joints in real Blender (schema 1.19): sliders measured from a neutral body, read back as set,
contacts that pin a foot (FK and IK legs), refusals with verified fixes, a walk whose arms swing from a held pose.
Fixture A gets a pelvis and legs added by the test (the right one moved by IK in some tests)."""

import math

import bpy
from mathutils import Vector

import mbtest
import test_hips
from mbtest import BlenderTestCase, execute


def frame_of(seconds: float) -> float:
    scene = bpy.context.scene
    return scene.frame_start + seconds * scene.render.fps / scene.render.fps_base


class JointsInBlenderTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        self.arm = bpy.data.objects["RigA"]

    def add_legs(self, ik_right=False):
        test_hips.HipsInBlenderTests.add_legs(self, ik_right)

    def at(self, frame, bone, part="head"):
        bpy.context.scene.frame_set(int(round(frame)))
        pb = self.arm.pose.bones[bone]
        return self.arm.matrix_world @ getattr(pb, part)

    def pose(self, op="p", **payload):
        payload = dict({"output": "commit"}, **payload)
        return execute("pose_joints", payload, character_id="RigA", operation_id=op)

    def read(self, t, *joints):
        data = self.assertOk(execute("read_joints", {"times": [t], "joints": list(joints)}, character_id="RigA"))
        return data["read_joints"]["keys"][0]["joints"]

    def bone_dir(self, frame, bone):
        return (self.at(frame, bone, "tail") - self.at(frame, bone, "head")).normalized()

    def test_sliders_mean_the_same_on_any_rest_pose_and_read_back(self):
        self.add_legs()
        data = self.assertOk(self.pose(keys=[{"seconds": 0.0, "joints": {"upper_arm_left": {"forward": 0, "out": 0, "twist": 0}}}],
                                       in_seconds=0.0, op="hang"))
        self.assertLess(data["pose_joints"]["report"]["max_error_deg"], 0.5)
        down = self.bone_dir(frame_of(0.0), "upper_arm.L")
        self.assertGreater(down.dot(Vector((0, 0, -1))), math.cos(math.radians(2)), down)  # 0, 0 = hanging down
        self.assertOk(execute("remove_animation", {"confirm": True}, character_id="RigA", operation_id="hang"))
        want = {"upper_arm_left": {"forward": 35.0, "out": 20.0, "twist": 10.0}, "forearm_left": {"bend": 45.0},
                "spine": {"forward": 12.0, "side": -6.0}}
        self.assertOk(self.pose(keys=[{"seconds": 1.0, "joints": want}], in_seconds=0.5, op="set"))
        got = self.read(1.0, *want)
        for j, axes in want.items():
            for a, v in axes.items():
                self.assertAlmostEqual(got[j][a], v, delta=0.5, msg=f"{j}.{a}: {got[j]}")
        # forward 90 points the arm to the character's front (-Y for fixture A), out 90 to its side (+X for the left)
        self.assertOk(self.pose(keys=[{"seconds": 2.0, "joints": {"upper_arm_left": {"forward": 90, "out": 0, "twist": 0},
                                                                   "spine": {"forward": 0, "side": 0}}},
                                      {"seconds": 3.0, "joints": {"upper_arm_left": {"forward": 0, "out": 90, "twist": 0}}}],
                                in_seconds=0.5, op="dirs"))
        self.assertGreater(self.bone_dir(frame_of(2.0), "upper_arm.L").dot(Vector((0, -1, 0))), 0.98)
        self.assertGreater(self.bone_dir(frame_of(3.0), "upper_arm.L").dot(Vector((1, 0, 0))), 0.98)

    def test_contacts_pin_the_feet_fk_and_ik(self):
        self.add_legs(ik_right=True)
        data = self.assertOk(self.pose(keys=[{"seconds": 1.0, "joints": {"pelvis": {"shift_up": 0.0}}},
                                             {"seconds": 1.8, "joints": {"pelvis": {"shift_up": -0.2, "shift_forward": 0.05},
                                                                         "spine": {"forward": 20}}},
                                             {"seconds": 2.6, "joints": {"pelvis": {"shift_up": 0.0, "shift_forward": 0.0},
                                                                         "spine": {"forward": 0}}}],
                                       contacts=[{"foot": "left", "from_seconds": 0.5, "to_seconds": 3.0},
                                                 {"foot": "right", "from_seconds": 0.5, "to_seconds": 3.0}],
                                       in_seconds=0.3))
        report = data["pose_joints"]["report"]
        self.assertEqual(report["legs_mode"], {"left": "solved", "right": "ik_target"})
        self.assertLess(report["max_contact_slip_leg"], 1e-3, report)
        for side in "LR":
            ref = self.at(frame_of(0.6), f"foot.{side}")
            for t in (1.0, 1.4, 1.8, 2.2, 2.6):
                self.assertLess((self.at(frame_of(t), f"foot.{side}") - ref).length, 3e-3 * self.leg_len,
                                f"{side} foot moved at {t}")
        hips0, hips1 = self.at(frame_of(0.6), "hips"), self.at(frame_of(1.8), "hips")
        self.assertAlmostEqual(hips1.z - hips0.z, -0.2 * self.leg_len, delta=0.02 * self.leg_len)
        knee = self.at(frame_of(1.8), "shin.L")
        hip, ank = self.at(frame_of(1.8), "thigh.L"), self.at(frame_of(1.8), "foot.L")
        self.assertLess((knee - (hip + ank) / 2).y, 0)  # the knee bends to the front (-Y)

    def test_the_impossible_is_refused_with_verified_fixes(self):
        self.add_legs()
        resp = self.pose(keys=[{"seconds": 1.0, "joints": {"pelvis": {"shift_forward": 1.0}}}],
                         contacts=[{"foot": "left", "from_seconds": 0.2, "to_seconds": 1.5},
                                   {"foot": "right", "from_seconds": 0.2, "to_seconds": 1.5}], output="plan")
        err = self.assertCode(resp, "INVALID_PARAMETER")
        reasons = [p["reason"] for p in err["details"]["problems"]]
        self.assertIn("body_off_support", reasons)
        self.assertTrue(err["details"]["verified"], err["details"])
        data = self.assertOk(self.pose(keys=[{"seconds": 1.0, "joints": {"pelvis": {"shift_forward": 1.0}}}],
                                       contacts=[{"foot": "left", "from_seconds": 0.2, "to_seconds": 1.5},
                                                 {"foot": "right", "from_seconds": 0.2, "to_seconds": 1.5}],
                                       on_impossible="adjust", op="adj"))
        self.assertLessEqual(data["pose_joints"]["report"]["worst_support_offset_leg"], 0.3 + 1e-6)
        fast = self.pose(keys=[{"seconds": 2.0, "joints": {"upper_arm_left": {"forward": 0}}},
                               {"seconds": 2.05, "joints": {"upper_arm_left": {"forward": 150}}}], output="plan", op="fast")
        err = self.assertCode(fast, "INVALID_PARAMETER")
        self.assertEqual(err["details"]["reason"], "too_fast")
        self.assertTrue(err["details"]["verified"])

    def test_a_walk_swings_the_arms_from_the_pose_they_hold(self):
        self.add_legs()
        self.assertOk(self.pose(keys=[{"seconds": 0.5, "joints": {"upper_arm_left": {"forward": 0, "out": 6, "twist": 0},
                                                                   "upper_arm_right": {"forward": 0, "out": 6, "twist": 0}}}],
                                in_seconds=0.0, op="arms"))
        data = self.assertOk(execute("walk", {"start_seconds": 0.5, "distance": 1.5 * self.leg_len, "output": "commit"},
                                     character_id="RigA", operation_id="w"))
        arms = data["walk"]["arms"]
        self.assertEqual((arms["left"]["swing"], arms["left"]["from"]), (True, "held_pose"))
        self.assertTrue(data["walk"]["contacts"])
        mid = frame_of((data["walk"]["window_seconds"][0] + data["walk"]["end_seconds"]) / 2)
        for side in "LR":  # the arms hang (they swing about the pose, not about the rest pose)
            self.assertLess(self.bone_dir(mid, f"upper_arm.{side}").z, -0.9)
        dirs = [self.bone_dir(frame_of(t / 10), "upper_arm.L").y for t in range(6, int(data["walk"]["end_seconds"] * 10))]
        self.assertGreater(max(dirs) - min(dirs), 0.1)  # and they swing

    def test_walk_knees_never_snap(self):
        """1.19: the walk's knee never locks mid-walk; measured here frame by frame, relative to the thigh."""
        self.add_legs(ik_right=True)
        data = self.assertOk(execute("walk", {"start_seconds": 0.5, "distance": 2.0 * self.leg_len, "output": "commit"},
                                     character_id="RigA", operation_id="w"))
        self.assertLessEqual(data["walk"]["report"]["max_knee_step_deg"], 30.0)
        f0, f1 = int(frame_of(0.5)), int(frame_of(data["walk"]["end_seconds"])) + 1
        worst, prev = 0.0, {}
        for f in range(f0, f1 + 1):
            bpy.context.scene.frame_set(f)
            for side in "LR":
                pbs = self.arm.pose.bones
                q = pbs[f"thigh.{side}"].matrix.to_quaternion().inverted() @ pbs[f"shin.{side}"].matrix.to_quaternion()
                if side in prev:
                    a = math.degrees(prev[side].rotation_difference(q).angle)
                    worst = max(worst, min(a, 360 - a))
                prev[side] = q
        self.assertLessEqual(worst, 30.0)
