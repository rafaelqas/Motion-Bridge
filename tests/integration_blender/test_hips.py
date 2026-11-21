"""move_hips in real Blender (schema 1.5): the pelvis shifts, the feet stay planted (FK legs solved, IK legs left
to the rig), measured on the evaluated pose. Fixture A gets a pelvis and legs added by the test."""

import bpy
from mathutils import Vector

import mbtest
from mbtest import BlenderTestCase, execute


def frame_of(seconds: float) -> float:
    scene = bpy.context.scene
    return scene.frame_start + seconds * scene.render.fps / scene.render.fps_base


class HipsInBlenderTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        self.arm = bpy.data.objects["RigA"]

    def add_legs(self, ik_right: bool = False):
        arm = self.arm
        bpy.context.view_layer.objects.active = arm
        bpy.ops.object.mode_set(mode="EDIT")
        eb = arm.data.edit_bones
        spine = eb["spine"]
        top = spine.head.copy()
        size = (spine.tail - spine.head).length
        hips = eb.new("hips")
        hips.head, hips.tail = top + Vector((0, 0, -0.3 * size)), top
        spine.parent = hips
        for side, x in (("L", 1.0), ("R", -1.0)):
            hip_pt = hips.head + Vector((0.35 * size * x, 0, 0))
            knee = hip_pt + Vector((0, -0.05 * size, -1.6 * size))
            ankle = knee + Vector((0, 0.05 * size, -1.6 * size))
            thigh = eb.new(f"thigh.{side}")
            thigh.head, thigh.tail, thigh.parent = hip_pt, knee, hips
            shin = eb.new(f"shin.{side}")
            shin.head, shin.tail, shin.parent, shin.use_connect = knee, ankle, thigh, True
            foot = eb.new(f"foot.{side}")
            foot.head, foot.tail = ankle, ankle + Vector((0, -0.5 * size, -0.1 * size))
            if ik_right and side == "R":
                ctrl = eb.new("foot_ctrl.R")
                ctrl.head, ctrl.tail = ankle, ankle + Vector((0, -0.5 * size, 0))
                foot.parent = ctrl
            else:
                foot.parent = shin
        bpy.ops.object.mode_set(mode="POSE")
        if ik_right:
            ik = arm.pose.bones["shin.R"].constraints.new("IK")
            ik.target, ik.subtarget, ik.chain_count = arm, "foot_ctrl.R", 2
        bpy.ops.object.mode_set(mode="OBJECT")
        self.leg_len = 3.2 * size * arm.matrix_world.to_scale()[0]

    def at(self, frame, bone, part="head"):
        bpy.context.scene.frame_set(int(frame))
        pb = self.arm.pose.bones[bone]
        return self.arm.matrix_world @ getattr(pb, part)

    def crouch(self, output="commit", **extra):
        payload = {"offset": {"down": 0.15, "side": 0.05}, "start_seconds": 0.5, "duration_seconds": 2.0, "output": output}
        payload.update(extra)
        return execute("move_hips", payload, character_id="RigA", operation_id="crouch")

    def test_fk_legs_keep_the_feet_planted(self):
        self.add_legs()
        mid = frame_of(1.5)
        feet = {s: self.at(mid, f"foot.{s}") for s in "LR"}
        hips0 = self.at(mid, "hips")
        outside = {f: self.at(f, "hips") for f in (1, 80)}
        data = self.assertOk(self.crouch())  # no hand calibration
        report = data["hips"]["report"]
        self.assertEqual(report["legs_mode"], {"left": "solved", "right": "solved"})
        self.assertLess(report["max_foot_drift"], 1e-4 * self.leg_len * 100, report)
        drop = hips0 - self.at(mid, "hips")
        self.assertAlmostEqual(drop.z, 0.15 * self.leg_len, delta=0.01 * self.leg_len)  # the hips went down
        for s in "LR":
            self.assertLess((self.at(mid, f"foot.{s}") - feet[s]).length, 1e-3 * self.leg_len, f"{s} foot slid")
        for f, p in outside.items():
            self.assertLess((self.at(f, "hips") - p).length, 1e-5, f"hips moved outside the window at {f}")
        val = self.assertOk(execute("validate_animation", {"committed": True}, character_id="RigA"))
        self.assertTrue(val["passed"], val)
        self.assertOk(execute("remove_animation", {"confirm": True}, character_id="RigA", operation_id="crouch"))
        self.assertLess((self.at(mid, "hips") - hips0).length, 1e-5)

    def test_ik_leg_is_left_to_the_rig(self):
        self.add_legs(ik_right=True)
        mid = frame_of(1.5)
        foot_r = self.at(mid, "foot.R")
        data = self.assertOk(self.crouch())
        report = data["hips"]["report"]
        self.assertEqual(report["legs_mode"], {"left": "solved", "right": "rig_ik"})
        self.assertNotIn("shin.R", data["hips"]["chain"])
        self.assertLess((self.at(mid, "foot.R") - foot_r).length, 1e-3 * self.leg_len)

    def test_preview_shows_the_hips_and_restores(self):
        self.add_legs()
        before = self.arm.pose.bones["hips"].location.copy()
        self.assertOk(self.crouch("preview"))
        self.assertGreater((self.arm.pose.bones["hips"].location - before).length, 1e-4)
        self.assertOk(execute("cancel_preview", {"all": True}))
        self.assertLess((self.arm.pose.bones["hips"].location - before).length, 1e-9)
