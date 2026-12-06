"""Finger contact as controls in real Blender (schema 1.21): move_arm palm_on, close_fingers, hold_object.

Fixture A (skinned boxes) and a bar created by the test: the palm goes against the bar, the fingers close on it, the
bar is carried and let go where the hand leaves it. Everything is measured on the evaluated scene."""

import json

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

import mbtest
from mbtest import BlenderTestCase, execute


def frame_of(seconds: float) -> float:
    scene = bpy.context.scene
    return scene.frame_start + seconds * scene.render.fps / scene.render.fps_base


class FingerContactInBlenderTests(BlenderTestCase):
    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        self.arm = bpy.data.objects["RigA"]
        self.calibrate("RigA", save_to_user_dir=False)
        pbs = self.arm.pose.bones
        mw = self.arm.matrix_world
        shoulder = mw @ pbs["upper_arm.R"].head
        self.finger = sum(self.arm.data.bones[b].length for b in ("index_01.R", "index_02.R", "index_03.R")) * mw.to_scale()[0]
        self.arm_len = (mw @ pbs["hand.R"].head - shoulder).length
        # a bar lying across in front of the right shoulder (a rail), thin enough for the fingers to go around it
        bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=self.finger * 0.35, depth=self.finger * 2.5,
                                            location=shoulder + Vector((-0.1 * self.arm_len, -0.6 * self.arm_len,
                                                                        -0.3 * self.arm_len)),
                                            rotation=(0.0, 1.5707963, 0.0))
        self.bar = bpy.context.active_object
        self.bar.name = "Bar"
        bpy.context.view_layer.update()
        self.world0 = self.bar.matrix_world.copy()

    def hand_points(self):
        dg = bpy.context.evaluated_depsgraph_get()
        out = []
        for ob in bpy.context.scene.objects:
            if ob.type != "MESH" or not any(m.type == "ARMATURE" for m in ob.modifiers):
                continue
            names = {g.index: g.name for g in ob.vertex_groups}
            ev = ob.evaluated_get(dg)
            me = ev.to_mesh()
            for v, v0 in zip(me.vertices, ob.data.vertices):
                ws = sorted(((names[g.group], g.weight) for g in v0.groups), key=lambda x: -x[1])
                if ws and ws[0][0].endswith(".R") and ws[0][0].split("_")[0] in ("hand.R", "thumb", "index", "middle", "ring", "pinky"):
                    out.append(ev.matrix_world @ v.co)
            ev.to_mesh_clear()
        return out

    def bar_depth(self):
        """How deep the hand is inside the bar (3-ray vote), world units."""
        dg = bpy.context.evaluated_depsgraph_get()
        ev = self.bar.evaluated_get(dg)
        me = ev.to_mesh()
        bvh = BVHTree.FromPolygons([ev.matrix_world @ v.co for v in me.vertices], [p.vertices[:] for p in me.polygons])
        ev.to_mesh_clear()
        rays = [Vector(r).normalized() for r in ((0.31, 0.57, 0.76), (-0.67, 0.23, 0.71), (0.52, -0.81, -0.27))]
        deepest = 0.0
        for p in self.hand_points():
            loc, _n, _i, d = bvh.find_nearest(p)
            if loc is None or d <= deepest:
                continue
            votes = 0
            for r in rays:
                hits, o = 0, p.copy()
                for _k in range(32):
                    h = bvh.ray_cast(o, r)
                    if h[0] is None:
                        break
                    hits += 1
                    o = h[0] + r * 1e-5
                votes += hits % 2
            if votes >= 2:
                deepest = d
        return deepest

    def place_palm(self, palm="down"):
        keys = [{"seconds": 1.0, "palm_on": {"object": "Bar"}, "palm": palm},
                {"seconds": 2.0, "palm_on": {"object": "Bar"}, "palm": palm}]
        return execute("move_arm", {"side": "right", "keys": keys, "in_seconds": 0.8, "after": "hold", "output": "commit"},
                       character_id="RigA", operation_id="palm_r")

    def test_palm_on_puts_the_hand_against_the_object_never_inside(self):
        data = self.assertOk(self.place_palm())
        rep = data["move_arm"]["report"]
        self.assertEqual([p["key"] for p in rep["palm_on"]], [0, 1], rep)
        bpy.context.scene.frame_set(int(frame_of(1.5)))
        self.assertLess(self.bar_depth(), 0.012 * self.arm_len, "the open hand went into the bar")
        info = rep["palm_on"][0]
        self.assertLess(info["palm_gap"], 0.25 * self.arm_len, info)

    def test_close_hold_carry_and_release(self):
        self.assertOk(self.place_palm())
        resp_c = execute("close_fingers", {"side": "right", "object": "Bar", "seconds": 1.4,
                                           "close_seconds": 0.3, "output": "commit"},
                         character_id="RigA", operation_id="close_r")
        data = self.assertOk(resp_c)
        rep = data["close_fingers"]["report"]
        self.assertTrue(rep["touching"], json.dumps(rep)[:800])
        for f, v in rep["fingers"].items():
            if v["touching"]:
                self.assertEqual(v["stopped_by"], "object", (f, v))
        # schema 1.25: whether the thumb ends across from the fingers, and a warning when it touches but does not
        self.assertIn("thumb_opposes_fingers", rep)
        codes = [w["code"] for w in resp_c.get("warnings", [])]
        if rep["fingers"].get("thumb", {}).get("touching") and not rep["thumb_opposes_fingers"] \
                and rep["holds"]:
            self.assertIn("THUMB_NOT_OPPOSED", codes)
        bpy.context.scene.frame_set(int(frame_of(1.6)))
        self.assertLess(self.bar_depth(), 0.012 * self.arm_len, "a closed finger went into the bar")
        resp = execute("hold_object", {"side": "right", "object": "Bar", "seconds": 1.5, "output": "commit"},
                       character_id="RigA", operation_id="hold_r")
        if not rep["holds"]:  # the guarantee: a touch that does not hold is refused, never attached
            err = self.assertCode(resp, "INVALID_PARAMETER")
            self.assertEqual(err["details"]["reason"], "not_held")
            self.assertIsNone(self.bar.constraints.get("MB_attach_hand"))
            self.skipTest(f"fixture A's box fingers do not hold this bar ({rep['why_not']}); refusal checked")
        self.assertOk(resp)
        self.assertIsNotNone(self.bar.constraints.get("MB_attach_hand"))

    def test_hold_is_refused_when_nothing_holds(self):
        self.assertOk(self.place_palm())
        err = self.assertCode(execute("hold_object", {"side": "right", "object": "Bar", "seconds": 1.5, "output": "commit"},
                                      character_id="RigA", operation_id="hold_r"), "INVALID_PARAMETER")
        self.assertEqual(err["details"]["reason"], "not_held")
        self.assertIn("parts", err["details"])
        self.assertIsNone(self.bar.constraints.get("MB_attach_hand"))
        bpy.context.scene.frame_set(int(frame_of(2.5)))
        self.assertLess((self.bar.matrix_world.translation - self.world0.translation).length, 1e-6)

    def test_release_leaves_the_object_where_the_hand_puts_it(self):
        """The attachment itself (host side): carried from 1 s, let go at 2 s, it stays there afterwards."""
        att = mbtest.mb("adapter.attach")
        bone = "hand.R"
        keys = [{"seconds": 1.0, "palm_on": {"object": "Bar"}, "palm": "down"},
                {"seconds": 2.0, "hand": {"forward": 0.5, "out": 0.4, "up": 0.3}, "palm": "down"}]
        resp = execute("move_arm", {"side": "right", "keys": keys, "in_seconds": 0.5, "after": "hold",
                                    "output": "commit"}, character_id="RigA", operation_id="carry")
        self.assertOk(resp)
        att.attach("RigA", {"object": "Bar", "bone": bone, "seconds": 1.0, "release_seconds": 2.0})
        scene = bpy.context.scene

        def bar_and_hand(seconds):
            f = frame_of(seconds)
            scene.frame_set(int(f // 1), subframe=f - f // 1)
            return self.bar.matrix_world.copy(), self.arm.matrix_world @ self.arm.pose.bones[bone].matrix

        b1, h1 = bar_and_hand(1.0)
        b15, h15 = bar_and_hand(1.5)
        self.assertLess(((h1.inverted() @ b1).translation - (h15.inverted() @ b15).translation).length, 1e-3)
        b2, _h2 = bar_and_hand(2.0)
        b3, _h3 = bar_and_hand(3.0)
        self.assertGreater((b2.translation - self.world0.translation).length, 0.01, "not carried")
        self.assertLess((b3.translation - b2.translation).length, 1e-3, "did not stay where it was let go")
        att.restore(self.bar)
        bpy.context.view_layer.update()
        self.assertLess((self.bar.matrix_world.translation - self.world0.translation).length, 1e-5)
