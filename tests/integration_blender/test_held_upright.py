"""move_arm with a held object in real Blender (schema 1.24): report.held gives its tilt, held_upright keeps it
standing, and close_fingers stops a finger at another object (a table) near the hand.

Fixture A (skinned boxes) and a bar created by the test, held by the right hand from 1 s (attached as hold_object
does). Measured on the evaluated scene: the bar's axis that stood up when it was picked up, at the key."""

import math

import bpy
from mathutils import Vector

import mbtest
from mbtest import BlenderTestCase, execute


def frame_of(seconds: float) -> float:
    scene = bpy.context.scene
    return scene.frame_start + seconds * scene.render.fps / scene.render.fps_base


class HeldUprightInBlenderTests(BlenderTestCase):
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
        bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=self.finger * 0.35, depth=self.finger * 2.5,
                                            location=shoulder + Vector((-0.1 * self.arm_len, -0.6 * self.arm_len,
                                                                        -0.3 * self.arm_len)),
                                            rotation=(0.0, 1.5707963, 0.0))
        self.bar = bpy.context.active_object
        self.bar.name = "Bar"
        bpy.context.view_layer.update()
        self.up_local = (self.bar.matrix_world.to_3x3().normalized().inverted() @ Vector((0, 0, 1))).normalized()
        self.assertOk(execute("move_arm", {"side": "right", "keys": [
            {"seconds": 1.0, "palm_on": {"object": "Bar"}, "palm": "down"}],
            "in_seconds": 0.8, "after": "hold", "output": "commit"}, character_id="RigA", operation_id="reach"))
        mbtest.mb("adapter.attach").attach("RigA", {"object": "Bar", "bone": "hand.R", "seconds": 1.0})

    def tilt_at(self, seconds):
        f = frame_of(seconds)
        bpy.context.scene.frame_set(int(f // 1), subframe=f - f // 1)
        up = self.bar.matrix_world.to_3x3().normalized() @ self.up_local
        return math.degrees(up.angle(Vector((0, 0, 1))))

    def lift(self, upright):
        key = {"seconds": 2.0, "hand": {"forward": 0.55, "out": 0.15, "up": 0.25}, "palm": "in", "elbow": "down"}
        if upright:
            key["held_upright"] = True
        resp = execute("move_arm", {"side": "right", "keys": [key], "in_seconds": 0.8, "after": "hold",
                                    "output": "commit"}, character_id="RigA", operation_id="lift_up" if upright else "lift")
        # the commit re-applies the attachments the engine recorded (this test attached by hand): attach again
        mbtest.mb("adapter.attach").attach("RigA", {"object": "Bar", "bone": "hand.R", "seconds": 1.0})
        return resp

    def test_the_tilt_is_reported_and_held_upright_stands_it_up(self):
        data = self.assertOk(self.lift(False))
        held = data["move_arm"]["report"]["held"]
        self.assertEqual(held[0]["object"], "Bar", held)
        tilted = held[0]["keys"][0]["tilt_deg"]
        self.assertGreater(tilted, 5.0, held)
        self.assertAlmostEqual(self.tilt_at(2.0), tilted, delta=2.0)
        self.assertOk(execute("remove_animation", {"confirm": True}, character_id="RigA", operation_id="lift"))
        mbtest.mb("adapter.attach").attach("RigA", {"object": "Bar", "bone": "hand.R", "seconds": 1.0})
        resp = self.lift(True)
        if resp.get("status") != "ok":  # the guarantee: a wrist that cannot do it is refused, with the tilt
            err = self.assertCode(resp, "INVALID_PARAMETER")
            p = next(p for p in err["details"]["problems"] if p["reason"] == "held_not_upright")
            self.assertAlmostEqual(p["tilt_deg"], tilted, delta=1.0)
            self.skipTest(f"fixture A's wrist cannot stand the bar up here: {p['message']}")
        data = resp["data"]
        key = data["move_arm"]["report"]["held"][0]["keys"][0]
        self.assertTrue(key["upright"], key)
        self.assertLess(key["tilt_deg"], 1.0, key)
        self.assertLess(self.tilt_at(2.0), 1.5)

    def test_a_closing_finger_stops_at_a_table_under_the_object(self):
        # a slab right under the bar: a finger that closes under the bar meets the slab first
        bb = [self.bar.matrix_world @ Vector(c) for c in self.bar.bound_box]
        bottom = min(c.z for c in bb)
        centre = sum(bb, Vector()) / 8
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(centre.x, centre.y, bottom - 0.05 * self.finger))
        slab = bpy.context.active_object
        slab.name = "Slab"
        slab.scale = (self.arm_len, self.arm_len, 0.1 * self.finger)
        bpy.context.view_layer.update()
        resp = execute("close_fingers", {"side": "right", "object": "Bar", "seconds": 1.0, "close_seconds": 0.3,
                                         "output": "commit"}, character_id="RigA", operation_id="close_r")
        if resp.get("status") != "ok":
            err = self.assertCode(resp, "INVALID_PARAMETER")
            self.assertIn(err["details"]["reason"], ("finger_inside_object", "nothing_to_touch"), err)
            return
        rep = resp["data"]["close_fingers"]["report"]
        self.assertIn("Slab", rep["other_objects_checked"], rep)
        # whatever stopped each finger, none ends inside the slab
        bpy.context.scene.frame_set(int(frame_of(1.0)))
        dg = bpy.context.evaluated_depsgraph_get()
        top = (slab.matrix_world @ Vector((0, 0, 0.5))).z
        lo = (slab.matrix_world @ Vector((0, 0, -0.5))).z
        half = 0.5 * self.arm_len
        deepest = 0.0
        for ob in bpy.context.scene.objects:
            if ob.type != "MESH" or not any(m.type == "ARMATURE" for m in ob.modifiers):
                continue
            ev = ob.evaluated_get(dg)
            me = ev.to_mesh()
            for v in me.vertices:
                p = ev.matrix_world @ v.co
                if lo < p.z < top and abs(p.x - centre.x) < half and abs(p.y - centre.y) < half:
                    deepest = max(deepest, top - p.z)
            ev.to_mesh_clear()
        self.assertLess(deepest, 0.03 * self.finger, rep["fingers"])
