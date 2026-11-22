"""move_arm in real Blender (schema 1.10), on fixture A (faces -Y: its right is -X, out for the right arm), measured
on the evaluated pose: the wrist where asked, the elbow where asked, the palm facing as asked, the refusals."""

import math

import bpy
from mathutils import Vector

import mbtest
from mbtest import BlenderTestCase, execute


def frame_of(seconds: float) -> float:
    scene = bpy.context.scene
    return scene.frame_start + seconds * scene.render.fps / scene.render.fps_base


FWD, OUT, UP = Vector((0, -1, 0)), Vector((-1, 0, 0)), Vector((0, 0, 1))


class ArmInBlenderTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        self.arm = bpy.data.objects["RigA"]
        self.calibrate("RigA", save_to_user_dir=False)
        mw = self.arm.matrix_world
        bones = self.arm.data.bones
        s = mw.to_scale()[0]
        self.reach = ((bones["forearm.R"].head_local - bones["upper_arm.R"].head_local).length +
                      (bones["hand.R"].head_local - bones["forearm.R"].head_local).length) * s

    def at(self, frame, bone, part="head"):
        bpy.context.scene.frame_set(int(round(frame)))
        return self.arm.matrix_world @ getattr(self.arm.pose.bones[bone], part)

    def move(self, op="arm", **payload):
        payload = dict({"side": "right", "output": "commit"}, **payload)
        return execute("move_arm", payload, character_id="RigA", operation_id=op)

    def palm_normal(self, frame):
        """The palm side of the right hand now, from the finger bases."""
        bpy.context.scene.frame_set(int(round(frame)))
        mw = self.arm.matrix_world
        pbs = self.arm.pose.bones
        hand = mw @ pbs["hand.R"].head
        index, pinky = mw @ pbs["index_01.R"].head, mw @ pbs["pinky_01.R"].head
        across = (pinky - index).normalized()
        along = ((index + pinky) / 2 - hand).normalized()
        return along.cross(across).normalized()  # for a right hand: the palm side

    def test_wrist_elbow_and_palm_where_asked(self):
        keys = [{"seconds": 1.0, "hand": {"out": 0.95}, "elbow": "back", "palm": "down"},
                {"seconds": 2.0, "hand": {"forward": 0.6, "up": -0.3}, "elbow": "out", "palm": "neutral"}]
        before = self.at(5, "hand.R")
        data = self.assertOk(self.move(keys=keys))
        rep = data["move_arm"]["report"]
        self.assertLess(rep["max_wrist_error"], 1e-3 * self.reach, rep)
        self.assertLess(rep["max_elbow_error_deg"], 1.0, rep)
        for k, frame in ((keys[0], frame_of(1.0)), (keys[1], frame_of(2.0))):
            sh = self.at(frame, "upper_arm.R")
            h = k["hand"]
            goal = sh + (FWD * h.get("forward", 0) + OUT * h.get("out", 0) + UP * h.get("up", 0)) * self.reach
            self.assertLess((self.at(frame, "hand.R") - goal).length, 2e-3 * self.reach, k)
        # key 2: the elbow points out
        sh, el, wr = (self.at(frame_of(2.0), b) for b in ("upper_arm.R", "forearm.R", "hand.R"))
        axis = (wr - sh).normalized()
        e = (el - sh) - axis * (el - sh).dot(axis)
        self.assertGreater(e.normalized().dot(OUT), 0.9, e)
        # key 1: palm down
        n = self.palm_normal(frame_of(1.0))
        self.assertGreater(abs(n.dot(UP)), 0.9, n)
        # before the window nothing changed; after it the arm is back
        self.assertLess((self.at(5, "hand.R") - before).length, 1e-5)
        end = frame_of(data["move_arm"]["window_seconds"][1]) + 2
        self.assertLess((self.at(end, "hand.R") - self.at(5, "hand.R")).length, 1e-3 * self.reach)

    def test_hold_keeps_the_pose(self):
        # raising the arm 90 degrees and turning the elbow out needs more than 7 frames (0.3 s at 24 fps): 0.6 s
        data = self.assertOk(self.move(keys=[{"seconds": 1.0, "hand": {"up": 0.95}, "elbow": "out"}], after="hold",
                                       in_seconds=0.6))
        sh = self.at(frame_of(3.0), "upper_arm.R")
        self.assertLess((self.at(frame_of(3.0), "hand.R") - (sh + UP * 0.95 * self.reach)).length, 5e-3 * self.reach)
        self.assertEqual(data["move_arm"]["after"], "hold")

    def refused(self, keys, reason, **extra):
        resp = self.move(op="bad", keys=keys, **extra)
        self.assertCode(resp, "INVALID_PARAMETER")
        self.assertEqual(resp["error"]["details"]["reason"], reason, resp["error"])
        self.assertIsNone(self.arm.pose.bones["hand.R"].constraints.get("MB_reach"))  # nothing written
        return resp["error"]["details"]

    def test_impossible_arms_are_refused(self):
        d = self.refused([{"seconds": 1.0, "hand": {"forward": 0.8, "out": 0.8}}], "hand_out_of_reach")
        self.assertEqual((d["key"], d["field"]), (0, "payload.keys[0]"))
        self.refused([{"seconds": 1.0, "hand": {"forward": 0.1}}], "elbow_overfolded")
        self.refused([{"seconds": 1.0, "hand": {"forward": 0.6, "up": -0.3}, "elbow": "down", "palm": "out"}],
                     "forearm_twisted")
        self.refused([{"seconds": 1.0, "hand": {"forward": 0.99}, "palm": "forward"}], "palm_along_forearm")
        self.refused([{"seconds": 1.0, "hand": {"forward": -0.97}, "elbow": "down"}], "shoulder_beyond_range")
        self.refused([{"seconds": 1.0, "hand": {"out": 0.95}, "elbow": "out"}], "elbow_along_arm")
        d = self.refused([{"seconds": 1.0, "hand": {"up": -0.95}}, {"seconds": 1.04, "hand": {"up": 0.95}}], "too_fast",
                         in_seconds=0.5)
        self.assertGreater(d["step_deg"], 30)


if __name__ == "__main__":
    mbtest.main()
