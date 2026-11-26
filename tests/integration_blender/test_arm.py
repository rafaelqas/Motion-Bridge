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


    def skin_box(self, name, bone, center, size):
        """A box skinned to one bone (the fixture has no mesh): torso and arm surfaces for the body check."""
        import bmesh
        me = bpy.data.meshes.new(name)
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        for v in bm.verts:
            v.co = Vector((center[0] + v.co.x * size[0], center[1] + v.co.y * size[1], center[2] + v.co.z * size[2]))
        bm.to_mesh(me)
        bm.free()
        ob = bpy.data.objects.new(name, me)
        bpy.context.scene.collection.objects.link(ob)
        g = ob.vertex_groups.new(name=bone)
        g.add(list(range(len(me.vertices))), 1.0, "REPLACE")
        mod = ob.modifiers.new("Armature", "ARMATURE")
        mod.object = self.arm
        return ob

    def build_body(self):
        """A torso box in front of the spine and boxes along the right upper arm and forearm (world space)."""
        bpy.context.scene.frame_set(1)
        mw = self.arm.matrix_world
        pbs = self.arm.pose.bones
        chest = next(n for n in ("chest", "spine.003", "spine_03", "spine") if n in pbs)
        top, low = mw @ pbs[chest].tail, mw @ pbs[chest].head
        width = abs((mw @ pbs["upper_arm.R"].head).x - (mw @ pbs["upper_arm.L"].head).x) if "upper_arm.L" in pbs else 0.3
        mid = (top + low) / 2
        self.skin_box("Torso", chest, mid, (width * 0.35, width * 0.25, max(0.05, (top - low).length * 0.6)))
        for bone in ("upper_arm.R", "forearm.R"):
            h, t = mw @ pbs[bone].head, mw @ pbs[bone].tail
            c = (h + t) / 2
            d = t - h
            self.skin_box(f"Skin_{bone}", bone, c, (max(abs(d.x) / 2, 0.02), max(abs(d.y) / 2, 0.02), max(abs(d.z) / 2, 0.02)))
        bpy.context.view_layer.update()

    def test_the_arm_never_goes_into_the_body(self):
        self.build_body()
        across = [{"seconds": 1.5, "hand": {"forward": 0.05, "out": -0.75, "up": -0.1}, "elbow": "down"}]
        self.refused(across, "arm_into_body", in_seconds=1.0, out_seconds=1.0)
        # an arm that already has a layer (an earlier operation posed it) is checked too: MotionBridge's own layer
        # made it look like a robot's piston, and the check saw no arm at all (fixed in schema 1.18)
        self.assertOk(self.move(op="first", keys=[{"seconds": 0.6, "hand": {"out": 0.95, "up": 0.1}, "elbow": "down"}]))
        resp = self.move(op="later", keys=[dict(across[0], seconds=2.5)], in_seconds=1.0, out_seconds=1.0)
        self.assertCode(resp, "INVALID_PARAMETER")
        self.assertEqual(resp["error"]["details"]["reason"], "arm_into_body", resp["error"])

    # schema 1.18: every problem at once, each with fixes; the suggested changes are verified; adjust applies them
    def test_every_problem_comes_with_a_verified_fix(self):
        keys = [{"seconds": 1.0, "hand": {"forward": 0.6, "up": -0.3}, "elbow": "down", "palm": "out"},
                {"seconds": 1.6, "hand": {"forward": 0.9, "out": 0.9}}]
        d = self.refused(keys, "forearm_twisted")
        self.assertEqual(sorted(p["reason"] for p in d["problems"]), ["forearm_twisted", "hand_out_of_reach"])
        self.assertTrue(all(p["fixes"] for p in d["problems"]))
        self.assertTrue(d["verified"], d.get("suggested_changes"))
        paths = sorted(path for c in d["suggested_changes"] for path in c["set"])
        self.assertEqual(paths, ["keys[0].palm", "keys[1].hand"])
        data = self.assertOk(self.move(op="adjusted", keys=keys, on_impossible="adjust"))
        self.assertEqual(len(data["move_arm"]["report"]["adjusted"]), 2)

    def test_adjust_slows_a_move_that_would_pop(self):
        keys = [{"seconds": 1.0, "hand": {"up": -0.95}}, {"seconds": 1.04, "hand": {"up": 0.95}}]
        data = self.assertOk(self.move(op="slow", keys=keys, in_seconds=0.5, on_impossible="adjust"))
        report = data["move_arm"]["report"]
        self.assertTrue(report["adjusted"])
        self.assertLessEqual(report["max_step_deg_per_frame"], 30.0 + 1e-6)


if __name__ == "__main__":
    mbtest.main()
