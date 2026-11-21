"""point_at and touch in real Blender (schema 1.4), on fixture A: measured on the evaluated pose and meshes."""

import math

import bpy
from mathutils import Quaternion, Vector

import mbtest
from mbtest import BlenderTestCase, execute


def frame_of(seconds: float) -> float:
    scene = bpy.context.scene
    return scene.frame_start + seconds * scene.render.fps / scene.render.fps_base


class AimInBlenderTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        self.arm = bpy.data.objects["RigA"]
        self.calibrate("RigA", save_to_user_dir=False)
        pbs = self.arm.pose.bones
        mw = self.arm.matrix_world
        self.shoulder = mw @ pbs["upper_arm.R"].head
        self.arm_len = (mw @ pbs["hand.R"].head - self.shoulder).length
        self.finger = ["index_01.R", "index_02.R", "index_03.R"]

    def empty(self, name, location):
        obj = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(obj)
        obj.location = location
        bpy.context.view_layer.update()
        return obj

    def line_error(self, frame, target):
        bpy.context.scene.frame_set(int(frame))
        pbs = self.arm.pose.bones
        mw = self.arm.matrix_world
        base, tip = mw @ pbs[self.finger[0]].head, mw @ pbs[self.finger[-1]].tail
        return math.degrees((tip - base).angle(target.matrix_world.translation - base))

    def hand_at(self, frame):
        bpy.context.scene.frame_set(int(frame))
        return (self.arm.matrix_world @ self.arm.pose.bones["hand.R"].matrix).copy()

    def test_point_at_a_target_and_come_back(self):
        target = self.empty("PointTarget", self.shoulder + Vector((-0.3, -1.0, 0.4)) * self.arm_len * 3)
        before = {f: self.hand_at(f) for f in (1, 4, 80)}
        rest_index = tuple(self.arm.pose.bones["middle_02.R"].rotation_quaternion)
        data = self.assertOk(execute("point_at", {"side": "right", "target": {"object": "PointTarget"},
                                                  "start_seconds": 0.5, "duration_seconds": 2.0, "output": "commit"},
                                     character_id="RigA", operation_id="point_t"))
        self.assertLess(data["point"]["report"]["max_aim_error_deg"], 2.0, data["point"]["report"])
        self.assertLess(self.line_error(frame_of(1.5), target), 2.5)
        bpy.context.scene.frame_set(int(frame_of(1.5)))
        self.assertGreater(Quaternion(self.arm.pose.bones["middle_02.R"].rotation_quaternion).angle, 0.3)  # curled
        bpy.context.scene.frame_set(int(frame_of(2.9)))
        self.assertLess(Quaternion(self.arm.pose.bones["middle_02.R"].rotation_quaternion).rotation_difference(
            Quaternion(rest_index)).angle, 0.02)  # fingers back to what they were
        for f, m in before.items():
            self.assertLess((self.hand_at(f).translation - m.translation).length, 1e-4, f"arm moved outside at {f}")
        val = self.assertOk(execute("validate_animation", {"committed": True}, character_id="RigA"))
        self.assertTrue(val["passed"], val["violations"][:3])
        self.assertOk(execute("remove_animation", {"confirm": True}, character_id="RigA", operation_id="point_t"))
        self.assertIsNone(self.arm.pose.bones["hand.R"].constraints.get("MB_reach"))

    def test_point_over_an_animated_arm_keeps_its_keys(self):
        pbs = self.arm.pose.bones
        for frame, angle in ((1, 0.0), (40, 0.3), (90, -0.2)):
            pbs["upper_arm.R"].rotation_mode = "QUATERNION"
            pbs["upper_arm.R"].rotation_quaternion = Quaternion((0.0, 0.0, 1.0), angle)
            pbs["upper_arm.R"].keyframe_insert("rotation_quaternion", frame=frame)
        body = self.arm.animation_data.action
        keys = [tuple(tuple(k.co) for k in fc.keyframe_points) for fc in body.layers[0].strips[0].channelbags[0].fcurves]
        target = self.empty("PointTarget", self.shoulder + Vector((0.2, -1.0, -0.2)) * self.arm_len * 3)
        self.assertOk(execute("point_at", {"side": "right", "target": {"object": "PointTarget"}, "start_seconds": 0.5,
                                           "duration_seconds": 2.0, "output": "commit", "hand_pose": "keep"},
                              character_id="RigA", operation_id="point_t"))
        for t in (1.0, 1.5, 2.0):
            self.assertLess(self.line_error(frame_of(t), target), 2.5, f"not pointing at {t}s")
        self.assertEqual(keys, [tuple(tuple(k.co) for k in fc.keyframe_points)
                                for fc in body.layers[0].strips[0].channelbags[0].fcurves])

    def test_touch_a_box(self):
        size = self.arm_len * 0.4
        bpy.ops.mesh.primitive_cube_add(size=size, location=self.shoulder + Vector((-0.1, -0.75, -0.25)) * self.arm_len)
        cube = bpy.context.active_object
        cube.name = "Button"
        data = self.assertOk(execute("touch", {"side": "right", "target": {"object": "Button"}, "touch_seconds": 1.0,
                                               "output": "commit"}, character_id="RigA", operation_id="touch_b"))
        report = data["touch"]["report"]
        self.assertTrue(report["touching"], report)
        self.assertEqual(report["unreachable_keys"], 0)
        self.assertOk(execute("remove_animation", {"confirm": True}, character_id="RigA", operation_id="touch_b"))

    def test_touch_own_chest(self):
        data = self.assertOk(execute("touch", {"side": "right", "target": {"object": "RigA", "bone": "chest"},
                                               "touch_seconds": 1.0, "output": "plan"},
                                     character_id="RigA", operation_id="touch_c"))
        report = data["touch"]["report"]
        self.assertEqual(report["unreachable_keys"], 0, report)
        self.assertTrue(report["touching"], report)

    def test_out_of_reach_is_reported(self):
        self.empty("Far", self.shoulder + Vector((0.0, -1.0, 0.0)) * self.arm_len * 5)
        resp = execute("touch", {"side": "right", "target": {"point": list(self.shoulder + Vector((0, -5 * self.arm_len, 0)))},
                                 "touch_seconds": 1.0, "output": "plan"}, character_id="RigA", operation_id="touch_far")
        data = self.assertOk(resp)
        self.assertGreater(data["touch"]["report"]["unreachable_keys"], 0)
        self.assertIn("TARGET_OUT_OF_REACH", [w["code"] for w in resp["warnings"]])
