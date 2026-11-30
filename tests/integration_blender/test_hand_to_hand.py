"""move_arm palm_on {hand} and hand_into_hand in real Blender (schema 1.23).

Fixture A (skinned boxes): the right hand is held in front of the chest; the left palm claps against it. Measured on
the evaluated skin: the left hand touches the right one and never goes into it."""

import bpy
from mathutils.bvhtree import BVHTree

import mbtest
from mbtest import BlenderTestCase, execute


def frame_of(seconds: float) -> float:
    scene = bpy.context.scene
    return scene.frame_start + seconds * scene.render.fps / scene.render.fps_base


HAND_PARTS = ("hand", "thumb", "index", "middle", "ring", "pinky")


class HandToHandInBlenderTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        self.arm = bpy.data.objects["RigA"]
        self.calibrate("RigA", save_to_user_dir=False)
        pbs = self.arm.pose.bones
        mw = self.arm.matrix_world
        self.arm_len = (mw @ pbs["hand.R"].head - mw @ pbs["upper_arm.R"].head).length
        # the right hand in front of the chest, palm facing in (toward the left hand), held
        self.assertOk(execute("move_arm", {"side": "right", "keys": [
            {"seconds": 1.0, "hand": {"forward": 0.85, "out": -0.15, "up": -0.1}, "palm": "in", "elbow": "down"}],
            "in_seconds": 0.8, "after": "hold", "on_impossible": "adjust", "output": "commit"}, character_id="RigA", operation_id="right_still"))

    def hand(self, suffix):
        """The skin of one hand at the current frame: (points, faces) in world space."""
        dg = bpy.context.evaluated_depsgraph_get()
        pts, faces = [], []
        for ob in bpy.context.scene.objects:
            if ob.type != "MESH" or not any(m.type == "ARMATURE" for m in ob.modifiers):
                continue
            names = {g.index: g.name for g in ob.vertex_groups}
            ev = ob.evaluated_get(dg)
            me = ev.to_mesh()
            keep = {}
            for v, v0 in zip(me.vertices, ob.data.vertices):
                ws = sorted(((names[g.group], g.weight) for g in v0.groups), key=lambda x: -x[1])
                if ws and ws[0][0].endswith(suffix) and ws[0][0].split("_")[0].split(".")[0] in HAND_PARTS:
                    keep[v.index] = len(pts)
                    pts.append(ev.matrix_world @ v.co)
            faces.extend([keep[i] for i in p.vertices] for p in me.polygons if all(i in keep for i in p.vertices))
            ev.to_mesh_clear()
        return pts, faces

    def gap_and_depth(self, seconds):
        """(nearest gap, deepest point of the left hand under the right hand's skin), world units."""
        f = frame_of(seconds)
        bpy.context.scene.frame_set(int(f // 1), subframe=f - f // 1)
        rp, rf = self.hand(".R")
        lp, _lf = self.hand(".L")
        bvh = BVHTree.FromPolygons(rp, rf)
        gap, deepest = 1e9, 0.0
        for p in lp:
            loc, n, _i, d = bvh.find_nearest(p)
            if loc is None:
                continue
            if (p - loc).dot(n) < 0.0 and d < 0.08 * self.arm_len:
                deepest = max(deepest, d)
            else:
                gap = min(gap, d)
        return gap, deepest

    def test_the_left_palm_claps_against_the_right_one_never_into_it(self):
        keys = [{"seconds": 1.6, "hand": {"forward": 0.8, "out": 0.2, "up": -0.1}, "palm": "in", "elbow": "out"},
                {"seconds": 1.9, "palm_on": {"hand": "right"}, "palm": "in", "elbow": "out"},
                {"seconds": 2.2, "hand": {"forward": 0.8, "out": 0.2, "up": -0.1}, "palm": "in", "elbow": "out"},
                {"seconds": 2.5, "palm_on": {"hand": "right"}, "palm": "in", "elbow": "out"}]
        data = self.assertOk(execute("move_arm", {"side": "left", "keys": keys, "in_seconds": 1.0, "after": "hold",
                                                  "output": "commit"}, character_id="RigA", operation_id="clap"))
        rep = data["move_arm"]["report"]
        self.assertEqual([(p["key"], p["hand"]) for p in rep["palm_on"]], [(1, "right"), (3, "right")], rep)
        self.assertIn("palms_angle_deg", rep["palm_on"][0])
        for t in (1.9, 2.5):
            gap, deepest = self.gap_and_depth(t)
            self.assertLess(deepest, 0.012 * self.arm_len, (t, deepest / self.arm_len))
            self.assertLess(gap, 0.02 * self.arm_len, (t, gap / self.arm_len))
        gap, _d = self.gap_and_depth(2.2)  # apart between the claps
        self.assertGreater(gap, 0.1 * self.arm_len)
        # read_joints says it as raw data: the gap between the hands, about zero at the clap, absent when apart
        data = self.assertOk(execute("read_joints", {"times": [1.9, 2.2], "contacts": True}, character_id="RigA"))
        at_clap, apart = (k["contacts"] for k in data["read_joints"]["keys"])
        hands = [c for c in at_clap if c.get("body_part")]
        self.assertEqual([(c["part"], c["body_part"]) for c in hands], [("hand_left", "hand_right")], at_clap)
        self.assertGreaterEqual(hands[0]["gap"], -0.005, hands)
        self.assertLess(hands[0]["gap"], 0.01, hands)
        self.assertFalse([c for c in apart if c.get("body_part") and c["gap"] < 0.02], apart)

    def test_a_hand_through_the_other_is_refused(self):
        # the left wrist on the right wrist: the hands cross
        pbs = self.arm.pose.bones
        bpy.context.scene.frame_set(int(frame_of(1.5)))
        mw = self.arm.matrix_world
        point = list(mw @ pbs["hand.R"].head)
        resp = execute("move_arm", {"side": "left", "keys": [{"seconds": 1.6, "point": point, "palm": "in", "elbow": "out"}],
                                    "in_seconds": 0.5, "after": "hold", "output": "commit"},
                       character_id="RigA", operation_id="cross")
        err = self.assertCode(resp, "INVALID_PARAMETER")
        reasons = [p["reason"] for p in err["details"]["problems"]]
        self.assertIn("hand_into_hand", reasons, err)
        p = next(p for p in err["details"]["problems"] if p["reason"] == "hand_into_hand")
        self.assertIn("palm_on", p["action"])
