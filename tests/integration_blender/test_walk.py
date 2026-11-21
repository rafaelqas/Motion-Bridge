"""walk in real Blender (schema 1.7): planted feet, travel that stays, turning, conflicts, measured on the evaluated
scene. Fixture A gets a pelvis and legs (and, in some tests, a root bone) added by the test."""

import math

import bpy
from mathutils import Vector

import mbtest
import test_hips
from mbtest import BlenderTestCase, execute


def frame_of(seconds: float) -> float:
    scene = bpy.context.scene
    return scene.frame_start + seconds * scene.render.fps / scene.render.fps_base


class WalkInBlenderTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        self.arm = bpy.data.objects["RigA"]

    def add_legs(self, ik_right=False, root=False):
        test_hips.HipsInBlenderTests.add_legs(self, ik_right)
        if root:
            bpy.context.view_layer.objects.active = self.arm
            bpy.ops.object.mode_set(mode="EDIT")
            eb = self.arm.data.edit_bones
            r = eb.new("root")
            r.head, r.tail = Vector((0, 0, 0)), Vector((0, 0.3, 0))
            eb["hips"].parent = r
            if ik_right:
                eb["foot_ctrl.R"].parent = r
            bpy.ops.object.mode_set(mode="OBJECT")

    def world(self, frame, bone, part="head"):
        bpy.context.scene.frame_set(int(frame))
        pb = self.arm.pose.bones[bone]
        return self.arm.matrix_world @ getattr(pb, part)

    def walk(self, op="w", **payload):
        payload = dict({"start_seconds": 0.5, "output": "commit"}, **payload)
        return execute("walk", payload, character_id="RigA", operation_id=op)

    def stance_frames(self, data, side):
        falls = [f for f in data["walk"]["plan"]["footfalls"] if f["foot"] == side]
        w0, w1 = data["walk"]["window_seconds"]
        ivs, t = [], w0
        for f in falls:
            ivs.append((t, f["lift_seconds"]))
            t = f["land_seconds"]
        ivs.append((t, w1))
        return [[fr for fr in range(math.ceil(frame_of(a)), math.floor(frame_of(b)) + 1)] for a, b in ivs]

    def test_fk_walk_plants_the_feet_and_arrives(self):
        self.add_legs()
        hips0 = self.world(frame_of(0.5), "hips")
        before = self.world(5, "hips")
        dist = 1.5 * self.leg_len
        data = self.assertOk(self.walk(distance=dist))
        report, plan = data["walk"]["report"], data["walk"]["plan"]
        self.assertEqual((report["travel_bone"], report["legs_mode"]["left"]), ("hips", "solved"))  # no root: pelvis
        self.assertGreaterEqual(plan["steps"], 3)
        self.assertLess(report["max_foot_error"], 1e-3 * self.leg_len, report)
        for side in "LR":
            name = {"L": "left", "R": "right"}[side]
            for frames in self.stance_frames(data, name):
                if len(frames) < 2:
                    continue
                ref = self.world(frames[0], f"foot.{side}", "tail")  # the ball of the foot stays put
                for fr in frames[1:]:
                    self.assertLess((self.world(fr, f"foot.{side}", "tail") - ref).length, 2e-3 * self.leg_len,
                                    f"{side} foot slid at frame {fr}")
        end = frame_of(data["walk"]["end_seconds"])
        moved = self.world(end, "hips") - hips0
        self.assertAlmostEqual(Vector((moved.x, moved.y)).length, dist, delta=0.03 * dist)
        self.assertLess(moved.y, 0)  # forward is -Y for fixture A
        later = self.world(end + 5, "hips") - hips0
        self.assertAlmostEqual(Vector((later.x, later.y)).length, dist, delta=0.03 * dist)  # it stays there
        self.assertLess((self.world(5, "hips") - before).length, 1e-5)  # unchanged before the walk
        self.assertEqual(report["knee_reversed_keys"], 0)
        w0, w1 = data["walk"]["window_seconds"]
        for fr in range(int(frame_of(w0)), int(frame_of(w1)) + 1):  # knees bend toward the front of the foot
            for side in "LR":
                hip, knee, ankle = (self.world(fr, f"{b}.{side}") for b in ("thigh", "shin", "foot"))
                toe = self.world(fr, f"foot.{side}", "tail")
                axis = (ankle - hip).normalized()
                bend = (knee - hip) - axis * (knee - hip).dot(axis)
                front = Vector((toe.x - ankle.x, toe.y - ankle.y, 0)).normalized()
                self.assertGreater(bend.dot(front), -0.02 * self.leg_len / 2, f"{side} knee reversed at frame {fr}")

    def test_root_carries_the_travel_and_ik_leg_is_moved(self):
        self.add_legs(ik_right=True, root=True)
        data = self.assertOk(self.walk(distance=self.leg_len))
        report = data["walk"]["report"]
        self.assertEqual(report["travel_bone"], "root")
        self.assertEqual(report["legs_mode"], {"left": "solved", "right": "rig_ik"})
        self.assertLess(report["max_foot_error"], 2e-3 * self.leg_len, report)

    def test_turn_on_the_spot(self):
        self.add_legs()
        start = self.arm.pose.bones["hips"]
        bpy.context.scene.frame_set(int(frame_of(0.5)))
        m0 = (self.arm.matrix_world @ start.matrix).to_3x3()
        data = self.assertOk(self.walk(turn_deg=90))
        self.assertEqual(data["walk"]["plan"]["distance"], 0.0)
        bpy.context.scene.frame_set(int(frame_of(data["walk"]["end_seconds"])) + 1)
        m1 = (self.arm.matrix_world @ start.matrix).to_3x3()
        x0, x1 = m0 @ Vector((1, 0, 0)), m1 @ Vector((1, 0, 0))
        turn = math.degrees(math.atan2(x0.cross(x1).z, x0.dot(x1)))
        self.assertAlmostEqual(turn, 90.0, delta=1.0)

    def test_later_hips_conflict_with_the_travel(self):
        self.add_legs()
        self.assertOk(self.walk(distance=self.leg_len))
        resp = execute("move_hips", {"offset": {"down": 0.1}, "start_seconds": 3.0, "duration_seconds": 0.5,
                                     "output": "commit"}, character_id="RigA", operation_id="h")
        self.assertCode(resp, "CHANNEL_CONFLICT")


if __name__ == "__main__":
    mbtest.main()
