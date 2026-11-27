"""pose_joints contacts {seat} and body_into_object in real Blender (schema 1.22).

Fixture A gets a pelvis and legs (test_hips) and a skinned box around the hips; a seat box stands behind it. The hips
are keyed back and down only roughly: the plugin puts the skin on the seat. Measured on the evaluated mesh."""

import bpy
from mathutils import Vector

import mbtest
import test_hips
from mbtest import BlenderTestCase, execute


def frame_of(seconds: float) -> float:
    scene = bpy.context.scene
    return scene.frame_start + seconds * scene.render.fps / scene.render.fps_base


class SeatInBlenderTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        self.arm = bpy.data.objects["RigA"]
        test_hips.HipsInBlenderTests.add_legs(self)
        mw = self.arm.matrix_world
        hips = self.arm.data.bones["hips"]
        self.hip_pt = mw @ hips.head_local
        size = (mw @ hips.tail_local - self.hip_pt).length / 0.3
        # a skinned box around the hips: what sits
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=self.hip_pt + Vector((0, 0.05 * size, 0)))
        box = bpy.context.active_object
        box.name = "HipsSkin"
        box.scale = (0.9 * size, 0.5 * size, 0.4 * size)
        bpy.ops.object.transform_apply(scale=True)
        vg = box.vertex_groups.new(name="hips")
        vg.add(list(range(len(box.data.vertices))), 1.0, "REPLACE")
        mod = box.modifiers.new("Armature", "ARMATURE")
        mod.object = self.arm
        self.box = box
        L = self.leg_len
        # the seat: 0.45 leg under the hips, 0.3 leg behind (+Y: fixture A faces -Y)
        top = self.hip_pt.z - 0.45 * L
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(self.hip_pt.x, self.hip_pt.y + 0.3 * L, top - 0.05 * L))
        seat = bpy.context.active_object
        seat.name = "Seat"
        seat.scale = (1.2 * size, 0.6 * L, 0.1 * L)
        bpy.ops.object.transform_apply(scale=True)
        self.seat_top = top
        bpy.context.view_layer.update()

    def skin_bottom(self, seconds):
        f = frame_of(seconds)
        bpy.context.scene.frame_set(int(f // 1), subframe=f - f // 1)
        dg = bpy.context.evaluated_depsgraph_get()
        ev = self.box.evaluated_get(dg)
        me = ev.to_mesh()
        z = min((ev.matrix_world @ v.co).z for v in me.vertices)
        ev.to_mesh_clear()
        return z

    def sit(self, shift_forward=-0.3, shift_up=-0.3, seat="Seat", op="sit", **extra):
        keys = [{"seconds": 0.5, "joints": {"pelvis": {"shift_forward": 0.0, "shift_up": 0.0}}},
                {"seconds": 1.5, "joints": {"pelvis": {"shift_forward": shift_forward, "shift_up": shift_up},
                                            "thigh_left": {"forward": 60}, "thigh_right": {"forward": 60}}}]
        contacts = [{"foot": "left", "from_seconds": 0.0, "to_seconds": 3.5},
                    {"foot": "right", "from_seconds": 0.0, "to_seconds": 3.5},
                    {"seat": seat, "from_seconds": 1.5, "to_seconds": 3.0, "settle_seconds": 0.3}]
        payload = {"keys": keys, "contacts": contacts, "in_seconds": 0.5, "output": "commit"}
        payload.update(extra)
        return execute("pose_joints", payload, character_id="RigA", operation_id=op)

    def test_the_hips_rest_on_the_seat_whatever_height_the_keys_guess(self):
        L = self.leg_len
        for guess, op in ((-0.3, "high"), (-0.55, "low")):  # floating above it, then sunk into it
            data = self.assertOk(self.sit(shift_up=guess, op=op))
            rep = data["pose_joints"]["report"]
            self.assertIn("Seat", rep["seats"], rep)
            self.assertLess(rep["seats"]["Seat"]["worst_gap_leg"], 0.004, rep)
            self.assertEqual(rep["seats"]["Seat"]["resting_on"][0], "pelvis", rep)  # the hips box is what sits
            for t in (1.5, 2.2, 3.0):
                gap = self.skin_bottom(t) - self.seat_top
                self.assertGreater(gap, -0.006 * L, (guess, t, gap / L))
                self.assertLess(gap, 0.006 * L, (guess, t, gap / L))
            self.assertOk(execute("remove_animation", {"confirm": True}, character_id="RigA", operation_id=op))

    def test_hips_not_above_the_seat_are_refused_with_a_shift(self):
        err = self.assertCode(self.sit(shift_forward=0.4), "INVALID_PARAMETER")
        reasons = [p["reason"] for p in err["details"]["problems"]]
        self.assertIn("not_over_seat", reasons, err)
        p = next(p for p in err["details"]["problems"] if p["reason"] == "not_over_seat")
        self.assertTrue(p["fixes"], p)
        self.assertLess(p["fixes"][0]["set"]["keys[1].joints.pelvis.shift_forward"], 0.4)

    def test_skin_into_a_scene_object_is_refused(self):
        mw = self.arm.matrix_world
        hand = mw @ self.arm.pose.bones["hand.L"].head
        reach = (hand - mw @ self.arm.pose.bones["upper_arm.L"].head).length
        shoulder = mw @ self.arm.pose.bones["upper_arm.L"].head
        # a block where the arm will point (forward: -Y)
        bpy.ops.mesh.primitive_cube_add(size=0.5 * reach, location=shoulder + Vector((0, -0.9 * reach, 0)))
        bpy.context.active_object.name = "Block"
        bpy.context.view_layer.update()
        resp = execute("pose_joints", {"keys": [{"seconds": 1.0, "joints": {"upper_arm_left": {"forward": 90, "out": 0}}}],
                                       "in_seconds": 0.5, "output": "commit"}, character_id="RigA", operation_id="poke")
        err = self.assertCode(resp, "INVALID_PARAMETER")
        p = next(p for p in err["details"]["problems"] if p["reason"] == "body_into_object")
        self.assertEqual(p["object"], "Block")
        self.assertIn("action", p)

    def test_read_joints_gives_the_pose_as_raw_geometry(self):
        self.assertOk(self.sit(shift_up=-0.3, op="sit"))
        data = self.assertOk(execute("read_joints", {"times": [2.0], "points": True, "contacts": True, "objects": True},
                                     character_id="RigA"))
        key = data["read_joints"]["keys"][0]
        L = self.leg_len
        mw = self.arm.matrix_world
        pts = key["points"]
        # the stick figure: the pelvis where the bone is, in leg lengths from the armature's origin (up is +Z here)
        bpy.context.scene.frame_set(int(frame_of(2.0)))
        hip_w = mw @ self.arm.pose.bones["hips"].head
        self.assertAlmostEqual(pts["pelvis"][2], (hip_w.z - mw.translation.z) / L, delta=0.01)
        self.assertIn("toes_left", pts)
        # backwards is +Y for fixture A: the seated hips are behind the origin
        self.assertLess(pts["pelvis"][0], 0.0)
        # the hips rest on the seat: a contact with a gap of about zero; the seat box is there, its top at the seat
        rest = [c for c in key["contacts"] if c["object"] == "Seat" and c["part"] == "pelvis"]
        self.assertTrue(rest, key["contacts"])
        self.assertLess(abs(rest[0]["gap"]), 0.01, rest)
        box = key["objects"]["Seat"]
        self.assertAlmostEqual(box["max"][2], (self.seat_top - mw.translation.z) / L, delta=0.01)
