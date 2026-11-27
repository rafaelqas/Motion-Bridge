"""repair_animation in real Blender (schema 1.20): an animation made by hand (keys on the bones, no MotionBridge) with
feet that slide and an arm that pops is fixed in one call; measured on the evaluated scene."""

import math

import bpy
from mathutils import Quaternion, Vector

import mbtest
import test_hips
from mbtest import BlenderTestCase, execute


class RepairInBlenderTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        self.arm = bpy.data.objects["RigA"]
        test_hips.HipsInBlenderTests.add_legs(self)
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 60
        pbs = self.arm.pose.bones
        # the hips slide forward with the legs still: the feet slide along (an agent's own keys, badly)
        hips = pbs["hips"]
        k = self.leg_len / self.arm.matrix_world.to_scale()[0]
        for f, y, z in ((1, 0.0, 0.0), (10, 0.0, 0.0), (34, -0.2, -0.1), (60, -0.2, -0.1)):
            # armature-space offset (forward is -Y, up +Z) in the hips bone's own axes
            hips.location = hips.bone.matrix_local.to_3x3().inverted() @ Vector((0.0, y * k, z * k))
            hips.keyframe_insert("location", frame=f)
        # an arm that turns 70 degrees from one frame to the next
        up = pbs["upper_arm.L"]
        up.rotation_mode = "QUATERNION"
        for f, a in ((1, 0.0), (40, 0.0), (41, 70.0), (60, 70.0)):
            up.rotation_quaternion = Quaternion((1.0, 0.0, 0.0), math.radians(a))
            up.keyframe_insert("rotation_quaternion", frame=f)

    def at(self, frame, bone, part="head"):
        bpy.context.scene.frame_set(frame)
        return self.arm.matrix_world @ getattr(self.arm.pose.bones[bone], part)

    def arm_step(self, f):
        pbs = self.arm.pose.bones
        bpy.context.scene.frame_set(f - 1)
        a = (pbs["chest"].matrix.inverted() @ pbs["upper_arm.L"].matrix).to_quaternion()
        bpy.context.scene.frame_set(f)
        b = (pbs["chest"].matrix.inverted() @ pbs["upper_arm.L"].matrix).to_quaternion()
        d = math.degrees(a.rotation_difference(b).angle)
        return min(d, 360 - d)

    def test_sliding_feet_and_a_pop_are_fixed_in_one_call(self):
        arm58 = self.at(58, "upper_arm.L", "tail") - self.at(58, "upper_arm.L")
        slide0 = (self.at(34, "foot.L") - self.at(10, "foot.L")).length
        self.assertGreater(slide0, 0.15 * self.leg_len)  # the made-up animation is broken
        self.assertGreater(max(self.arm_step(f) for f in range(2, 60)), 60)
        data = self.assertOk(execute("repair_animation", {"from_seconds": 0.0, "to_seconds": 59 / 24, "output": "commit"},
                                     character_id="RigA", operation_id="fix"))
        rep = data["repair"]
        self.assertTrue(rep["changed"])
        self.assertGreater(rep["feet_drift_before_leg"], 0.15)
        self.assertTrue({c["foot"] for c in rep["contacts"]} == {"left", "right"})
        self.assertLess(rep["feet"]["slip_after_leg"], 0.01)
        for side in "LR":
            ref = self.at(10, f"foot.{side}")
            for f in (16, 22, 28, 34, 50):
                self.assertLess((self.at(f, f"foot.{side}") - ref).length, 0.01 * self.leg_len, f"{side} at {f}")
        hips_moved = (self.at(50, "hips") - self.at(5, "hips")).length
        self.assertGreater(hips_moved, 0.15 * self.leg_len)  # the body still moves as animated
        self.assertEqual([p["bone"] for p in rep["pops"]["pops_found"]], ["upper_arm.L"])
        self.assertLessEqual(max(self.arm_step(f) for f in range(2, 60)), 30.5)
        end = self.at(58, "upper_arm.L", "tail") - self.at(58, "upper_arm.L")
        self.assertLess(math.degrees(end.angle(arm58)), 1.0)  # away from the pop, the arm is as it was animated
        # nothing was overwritten: removing the repair gives the animation back as it was
        self.assertOk(execute("remove_animation", {"confirm": True}, character_id="RigA", operation_id="fix:feet"))
        self.assertGreater((self.at(34, "foot.L") - self.at(10, "foot.L")).length, 0.15 * self.leg_len)
