"""grasp_object in real Blender (schema 1.2): reach, mesh contact, attachment and clean removal.

Uses fixture A (skinned boxes) and a thin disc created by the test, so it runs anywhere. The Mimic/hat
benchmark (scripts/bench_grasp.py) uses the maintainer's own model and is not part of the suite.
"""

import json

import bpy
from mathutils import Vector

import mbtest
from mbtest import BlenderTestCase, execute


def frame_of(seconds: float) -> float:
    scene = bpy.context.scene
    return scene.frame_start + seconds * scene.render.fps / scene.render.fps_base


class GraspInBlenderTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        self.arm = bpy.data.objects["RigA"]
        self.calibrate("RigA", save_to_user_dir=False)
        pbs = self.arm.pose.bones
        mw = self.arm.matrix_world
        shoulder = mw @ pbs["upper_arm.R"].head
        finger = sum(self.arm.data.bones[b].length for b in ("index_01.R", "index_02.R", "index_03.R")) * mw.to_scale()[0]
        arm_len = (mw @ pbs["hand.R"].head - shoulder).length
        bpy.ops.mesh.primitive_cylinder_add(vertices=40, radius=finger * 1.4, depth=finger * 0.12,
                                            location=shoulder + Vector((0.0, -0.55 * arm_len, -0.35 * arm_len)))
        self.disc = bpy.context.active_object
        self.disc.name = "Disc"
        bpy.context.view_layer.update()
        self.world0 = self.disc.matrix_world.copy()

    def grasp(self, output="commit", **extra):
        payload = {"object": "Disc", "side": "right", "grasp_seconds": 1.0, "output": output}
        payload.update(extra)
        return execute("grasp_object", payload, character_id="RigA", operation_id="take_disc")

    def test_reach_contact_attach_and_carry(self):
        data = self.assertOk(self.grasp())
        report = data["grasp"]["report"]
        self.assertTrue(report["all_touching"], json.dumps(report["contacts"]))
        self.assertTrue(report["opposite_sides"], report.get("sides"))
        self.assertTrue(data["commit"]["written"])
        self.assertIsNotNone(self.disc.constraints.get("MB_attach_hand"))
        val = self.assertOk(execute("validate_animation", {"committed": True}, character_id="RigA"))
        self.assertTrue(val["passed"], json.dumps(val["violations"][:3]))
        self.assertTrue(val["arm"]["passed"], val["arm"])
        scene = bpy.context.scene

        def at(frame):
            scene.frame_set(int(frame // 1), subframe=frame - frame // 1)
            return self.disc.matrix_world.copy(), self.arm.matrix_world @ self.arm.pose.bones["hand.R"].matrix

        g = frame_of(1.0)
        before, _ = at(g - 1)
        grasp_world, hand_g = at(g)
        self.assertLess((before.translation - grasp_world.translation).length, 1e-4, "object jumped at the grasp")
        self.assertLess((before.translation - self.world0.translation).length, 1e-4, "object moved before the grasp")
        rel = hand_g.inverted() @ grasp_world
        end_world, hand_end = at(frame_of(2.5))
        self.assertLess(((hand_end.inverted() @ end_world).translation - rel.translation).length, 1e-3, "object slipped")
        self.assertGreater((end_world.translation - grasp_world.translation).length, 0.01, "object did not travel with the hand")

    def test_preview_restores_arm_fingers_and_object(self):
        rest = {n: tuple(self.arm.pose.bones[n].rotation_quaternion) for n in ("upper_arm.R", "forearm.R", "hand.R", "index_02.R")}
        data = self.assertOk(self.grasp("preview"))
        self.assertIn("forearm.R", data["preview"]["bones"])
        moved = any(tuple(self.arm.pose.bones[n].rotation_quaternion) != rest[n] for n in rest)
        self.assertTrue(moved)
        self.assertOk(execute("cancel_preview", {"all": True}))
        for name, q in rest.items():
            self.assertEqual(tuple(self.arm.pose.bones[name].rotation_quaternion), q)
        self.assertEqual(len(self.disc.constraints), 0)

    def test_remove_restores_the_object(self):
        self.assertOk(self.grasp())
        self.assertOk(execute("remove_animation", {"confirm": True}, character_id="RigA", operation_id="take_disc"))
        self.assertEqual(len(self.disc.constraints), 0)
        self.assertNotIn("motionbridge_attach", self.disc.keys())
        self.assertIsNone(self.disc.parent)
        bpy.context.scene.frame_set(int(frame_of(2.5)))
        self.assertLess((self.disc.matrix_world.translation - self.world0.translation).length, 1e-5)

    def test_out_of_reach_is_reported(self):
        self.disc.location += Vector((0.0, -50.0, 0.0))
        bpy.context.view_layer.update()
        self.assertCode(self.grasp("plan"), "UNREACHABLE_TARGET")

    def test_object_with_its_own_animation_is_not_touched(self):
        self.disc.keyframe_insert("location", frame=1)
        self.assertCode(self.grasp(), "CHANNEL_CONFLICT")
