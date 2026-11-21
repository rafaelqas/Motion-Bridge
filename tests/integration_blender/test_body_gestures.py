"""move_torso and body_gesture in real Blender (schema 1.6), on fixture A, measured on the evaluated pose."""

import math

import bpy
from mathutils import Quaternion, Vector

import mbtest
from mbtest import BlenderTestCase, execute


def frame_of(seconds: float) -> float:
    scene = bpy.context.scene
    return scene.frame_start + seconds * scene.render.fps / scene.render.fps_base


class BodyGestureTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        self.arm = bpy.data.objects["RigA"]

    def rot(self, frame, bone):
        bpy.context.scene.frame_set(int(frame))
        return (self.arm.matrix_world.to_3x3().normalized() @ self.arm.pose.bones[bone].matrix.to_3x3().normalized()).to_quaternion()

    def gesture(self, gesture, output="commit", **extra):
        payload = {"gesture": gesture, "start_seconds": 0.5, "duration_seconds": 2.0, "output": output}
        payload.update(extra)
        return execute("body_gesture", payload, character_id="RigA", operation_id=f"g_{gesture}")

    def test_torso_bend_and_twist(self):
        mid = frame_of(1.5)
        before = self.rot(mid, "chest")
        outside = {f: self.rot(f, "chest") for f in (1, 80)}
        data = self.assertOk(execute("move_torso", {"bend_deg": 30, "twist_deg": 20, "start_seconds": 0.5,
                                                    "duration_seconds": 2.0, "output": "commit"},
                                     character_id="RigA", operation_id="torso"))
        self.assertEqual(data["torso"]["report"]["spine"], ["spine", "chest"])
        self.assertLess(data["torso"]["report"]["max_error_deg"], 0.5)
        turned = math.degrees(self.rot(mid, "chest").rotation_difference(before).angle)
        self.assertGreater(turned, 30.0)  # bend 30 + twist 20 composed
        bpy.context.scene.frame_set(int(mid))
        chest = self.arm.pose.bones["chest"]
        up = self.arm.matrix_world.to_3x3() @ (chest.tail - chest.head)
        self.assertLess(up.normalized().y, -0.3, "the chest should lean toward the character's front (-Y)")
        for f, q in outside.items():
            self.assertLess(self.rot(f, "chest").rotation_difference(q).angle, 1e-4)
        val = self.assertOk(execute("validate_animation", {"committed": True}, character_id="RigA"))
        self.assertTrue(val["passed"], val)

    def test_nod_goes_down_and_shake_turns(self):
        before = self.rot(frame_of(0.5), "head")
        data = self.assertOk(self.gesture("nod", cycles=1))
        self.assertLess(data["gesture"]["report"]["max_error_deg"], 0.5)
        bpy.context.scene.frame_set(int(frame_of(1.5)))  # the peak of one nod
        head = self.arm.pose.bones["head"]
        rest_dir = before @ Vector((0, 1, 0))
        now_dir = self.arm.matrix_world.to_3x3() @ (head.tail - head.head)
        self.assertGreater(math.degrees(now_dir.angle(rest_dir)), 10.0)
        self.assertOk(execute("remove_animation", {"confirm": True}, character_id="RigA", operation_id="g_nod"))
        self.assertOk(self.gesture("shake"))
        self.assertGreater(math.degrees(self.rot(frame_of(0.5 + 2.0 / 8), "head").rotation_difference(before).angle), 5.0)

    def test_head_gesture_conflicts_with_a_look(self):
        self.assertOk(self.gesture("nod"))
        target = bpy.data.objects.new("LookT", None)
        bpy.context.scene.collection.objects.link(target)
        target.location = (0, -5, 1)
        resp = execute("look_at", {"target": {"object": "LookT"}, "start_seconds": 1.0, "duration_seconds": 1.0,
                                   "output": "commit"}, character_id="RigA", operation_id="look")
        self.assertCode(resp, "CHANNEL_CONFLICT")

    def test_shrug_raises_both_shoulders(self):
        before = {s: self.rot(frame_of(1.5), f"shoulder.{s}") for s in "LR"}
        data = self.assertOk(self.gesture("shrug"))
        self.assertEqual(sorted(data["gesture"]["report"]["clavicles"]), ["shoulder.L", "shoulder.R"])
        for s in "LR":
            pb = self.arm.pose.bones[f"shoulder.{s}"]
            bpy.context.scene.frame_set(int(frame_of(1.5)))
            tail_now = self.arm.matrix_world @ pb.tail
            self.assertGreater(math.degrees(self.rot(frame_of(1.5), f"shoulder.{s}").rotation_difference(before[s]).angle), 8.0)
            bpy.context.scene.frame_set(1)
            tail_rest = self.arm.matrix_world @ pb.tail
            self.assertGreater(tail_now.z, tail_rest.z, f"{s} shoulder did not go up")

    def test_wave_raises_the_hand_and_opens_it(self):
        self.calibrate("RigA", save_to_user_dir=False)
        shoulder_z = (self.arm.matrix_world @ self.arm.pose.bones["upper_arm.R"].head).z
        data = self.assertOk(self.gesture("wave", side="right"))
        self.assertLess(data["gesture"]["report"]["max_hand_error_deg"], 2.0)
        self.assertEqual([c["params"]["phase"] for c in data["plan"]["clips"]], ["open", "release"])
        bpy.context.scene.frame_set(int(frame_of(1.5)))
        hand = self.arm.matrix_world @ self.arm.pose.bones["hand.R"].head
        self.assertGreater(hand.z, shoulder_z, "the hand should be above the shoulder while waving")
        bpy.context.scene.frame_set(int(frame_of(2.8)))
        self.assertLess((self.arm.matrix_world @ self.arm.pose.bones["hand.R"].head).z, shoulder_z + 1e-3)
        val = self.assertOk(execute("validate_animation", {"committed": True}, character_id="RigA"))
        self.assertTrue(val["passed"], val["violations"][:3])
