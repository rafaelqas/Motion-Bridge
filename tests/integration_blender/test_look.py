"""look_at in real Blender (schema 1.3): aim measured on the evaluated pose, layer over animation, clean removal.

Fixture A has a neck and a head (no eyes): the face is assumed to point to -Y. No hand calibration is needed.
"""

import math

import bpy
from mathutils import Quaternion, Vector

import mbtest
from mbtest import BlenderTestCase, execute


def frame_of(seconds: float) -> float:
    scene = bpy.context.scene
    return scene.frame_start + seconds * scene.render.fps / scene.render.fps_base


class LookInBlenderTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        self.arm = bpy.data.objects["RigA"]
        pbs = self.arm.pose.bones
        mw = self.arm.matrix_world
        self.head_pos = mw @ pbs["head"].head
        size = (mw @ pbs["head"].tail - self.head_pos).length
        # a target in front, 35 degrees to the character's left and a little up
        d = Vector((math.sin(math.radians(35)), -math.cos(math.radians(35)), 0.25)).normalized()
        self.target = bpy.data.objects.new("LookTarget", None)
        bpy.context.scene.collection.objects.link(self.target)
        self.target.location = self.head_pos + d * size * 12
        bpy.context.view_layer.update()

    def facing_error(self, frame):
        scene = bpy.context.scene
        scene.frame_set(int(frame))
        pb = self.arm.pose.bones["head"]
        rest = self.arm.data.bones["head"].matrix_local.to_3x3().normalized()
        f_local = rest.inverted() @ Vector((0.0, -1.0, 0.0))
        facing = (self.arm.matrix_world.to_3x3().normalized() @ pb.matrix.to_3x3().normalized()) @ f_local
        center = self.arm.matrix_world @ ((pb.head + pb.tail) / 2)
        return math.degrees(facing.angle(self.target.matrix_world.translation - center))

    def look(self, output="commit", **extra):
        payload = {"target": {"object": "LookTarget"}, "start_seconds": 0.5, "duration_seconds": 2.0, "output": output}
        payload.update(extra)
        return execute("look_at", payload, character_id="RigA", operation_id="look_target")

    def test_looks_at_the_target_without_hand_calibration(self):
        before = self.facing_error(frame_of(1.5))
        data = self.assertOk(self.look())
        self.assertEqual(data["look"]["chain"], ["neck", "head"])
        self.assertLess(data["look"]["report"]["max_aim_error_deg"], 1.0)
        self.assertTrue(data["commit"]["written"])
        self.assertGreater(before, 20.0)
        self.assertLess(self.facing_error(frame_of(1.5)), 1.5)  # measured on the evaluated pose
        self.assertLess(abs(self.facing_error(frame_of(0.2)) - before), 0.01)  # untouched before the window
        self.assertLess(abs(self.facing_error(frame_of(2.8)) - before), 0.01)  # and after it
        val = self.assertOk(execute("validate_animation", {"committed": True}, character_id="RigA"))
        self.assertTrue(val["passed"], val)
        self.assertOk(execute("remove_animation", {"confirm": True}, character_id="RigA", operation_id="look_target"))
        self.assertIsNone(self.arm.pose.bones["head"].constraints.get("MB_reach"))
        self.assertLess(abs(self.facing_error(frame_of(1.5)) - before), 0.01)

    def test_follows_a_moving_target_over_an_animated_neck(self):
        scene = bpy.context.scene
        pbs = self.arm.pose.bones
        for frame, angle in ((1, 0.0), (40, 0.2), (90, -0.1)):
            for name in ("neck", "head"):
                pbs[name].rotation_mode = "QUATERNION"
                pbs[name].rotation_quaternion = Quaternion((1.0, 0.0, 0.0), angle)
                pbs[name].keyframe_insert("rotation_quaternion", frame=frame)
        body = self.arm.animation_data.action
        keys = [(fc.data_path, fc.array_index, tuple(tuple(k.co) for k in fc.keyframe_points))
                for fc in body.layers[0].strips[0].channelbags[0].fcurves]
        start = self.target.location.copy()
        self.target.keyframe_insert("location", frame=int(frame_of(0.5)))
        self.target.location = start + Vector((-2.0 * (start - self.head_pos).length * 0.5, 0.0, 0.0))
        self.target.keyframe_insert("location", frame=int(frame_of(2.5)))
        data = self.assertOk(self.look())
        self.assertLess(data["look"]["report"]["max_aim_error_deg"], 1.0)
        for t in (1.0, 1.5, 2.0):
            self.assertLess(self.facing_error(frame_of(t)), 2.0, f"not looking at the moving target at {t}s")
        self.assertEqual(keys, [(fc.data_path, fc.array_index, tuple(tuple(k.co) for k in fc.keyframe_points))
                                for fc in body.layers[0].strips[0].channelbags[0].fcurves])

    def test_target_beyond_the_limits_is_reported(self):
        self.target.location = self.head_pos + Vector((0.0, 30.0, 0.0))  # straight behind
        bpy.context.view_layer.update()
        resp = self.look("plan")
        data = self.assertOk(resp)
        self.assertGreater(data["look"]["report"]["clamped_keys"], 0)
        self.assertIn("LOOK_LIMITED", [w["code"] for w in resp["warnings"]])
