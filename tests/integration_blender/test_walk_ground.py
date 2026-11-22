"""walk on uneven ground in real Blender (schema 1.9): heights given per footfall, stairs and ramps from scene
objects, the point of the foot that lands where told, and the refusals. Fixture A (faces -Y, so its left is +X) gets
a pelvis and legs added by the test; the ground is built by the test, measured from where the feet stand."""

import math

import bpy
from mathutils import Vector

import mbtest
import test_hips
import test_walk
from mbtest import BlenderTestCase


def frame_of(seconds: float) -> float:
    return test_walk.frame_of(seconds)


def box(name, x0, x1, y0, y1, z0, z1):
    v = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    f = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    me = bpy.data.meshes.new(name)
    me.from_pydata(v, [], f)
    me.update()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def quad(name, corners):
    me = bpy.data.meshes.new(name)
    me.from_pydata(corners, [], [(0, 1, 2, 3)])
    me.update()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


class WalkGroundInBlenderTests(BlenderTestCase):
    walk = test_walk.WalkInBlenderTests.walk
    world = test_walk.WalkInBlenderTests.world
    rel = test_walk.WalkInBlenderTests.rel
    refused = test_walk.WalkInBlenderTests.refused

    def setUp(self):
        mbtest.clear_user_profiles()
        mbtest.open_fixture("rig_fixture_a")
        self.arm = bpy.data.objects["RigA"]
        test_hips.HipsInBlenderTests.add_legs(self)
        L = self.leg_len
        f0 = frame_of(0.5)
        self.origin = self.world(f0, "hips")
        self.sole = self.world(f0, "foot.L", "tail").z  # the fixture's feet have no mesh: the sole is the ball
        self.side_l = self.rel(f0, "foot.L", self.origin)[1]
        self.side_r = self.rel(f0, "foot.R", self.origin)[1]
        o, z = self.origin, self.sole
        box("Floor", o.x - 4 * L, o.x + 4 * L, o.y - 4 * L, o.y + 4 * L, z - 0.1 * L, z)

    def y_at(self, forward):
        return self.origin.y - forward  # forward is -Y

    def step(self, name, f0, f1, height):
        L, o, z = self.leg_len, self.origin, self.sole
        return box(name, o.x - L, o.x + L, self.y_at(f1), self.y_at(f0), z - 0.1 * L, z + height)

    def ramp(self, name, f0, f1, deg):
        L, o, z = self.leg_len, self.origin, self.sole
        top = z + math.tan(math.radians(deg)) * (f1 - f0)
        return quad(name, [(o.x - L, self.y_at(f0), z), (o.x + L, self.y_at(f0), z),
                           (o.x + L, self.y_at(f1), top), (o.x - L, self.y_at(f1), top)])

    def check_knees(self, data):
        self.assertEqual(data["walk"]["report"]["knee_reversed_keys"], 0)
        w0, w1 = data["walk"]["window_seconds"]
        for fr in range(int(frame_of(w0)), int(frame_of(w1)) + 1):
            for side in "LR":
                hip, knee, ankle = (self.world(fr, f"{b}.{side}") for b in ("thigh", "shin", "foot"))
                toe = self.world(fr, f"foot.{side}", "tail")
                axis = (ankle - hip).normalized()
                bend = (knee - hip) - axis * (knee - hip).dot(axis)
                front = Vector((toe.x - ankle.x, toe.y - ankle.y, 0)).normalized()
                self.assertGreater(bend.dot(front), -0.01 * self.leg_len, f"{side} knee reversed at frame {fr}")

    def land_frame(self, f):
        return math.ceil(frame_of(f["land_seconds"]))

    def test_given_heights_raise_the_feet_and_the_body(self):
        L = self.leg_len
        falls = [{"foot": "left", "at": {"forward": 0.45 * L, "left": self.side_l, "up": 0.12 * L}},
                 {"foot": "right", "at": {"forward": 0.55 * L, "left": self.side_r, "up": 0.12 * L}}]
        data = self.assertOk(self.walk(footfalls=falls, ground="given"))
        plan, report = data["walk"]["plan"], data["walk"]["report"]
        self.assertEqual(report["ground"], "given")
        self.assertLess(report["max_foot_error"], 1e-3 * L, report)
        for given, got in zip(falls, plan["footfalls"]):
            self.assertAlmostEqual(got["at"]["up"], given["at"]["up"], delta=1e-4 * L)
            bone = "foot.L" if given["foot"] == "left" else "foot.R"
            self.assertAlmostEqual(self.world(self.land_frame(got), bone, "tail").z - self.sole, 0.12 * L,
                                   delta=2e-3 * L, msg=given)
        end = frame_of(data["walk"]["end_seconds"])
        self.assertAlmostEqual(self.world(end + 2, "hips").z - self.origin.z, 0.12 * L, delta=0.02 * L)
        self.check_knees(data)

    def test_stairs_from_the_scene(self):
        L = self.leg_len
        self.step("Step", 0.25 * L, 1.5 * L, 0.15 * L)
        falls = [{"foot": "left", "at": {"forward": 0.45 * L, "left": self.side_l}},
                 {"foot": "right", "at": {"forward": 0.55 * L, "left": self.side_r}}]
        data = self.assertOk(self.walk(footfalls=falls, ground="surface", ground_objects=["Floor", "Step"]))
        plan, report = data["walk"]["plan"], data["walk"]["report"]
        self.assertLess(report["max_foot_error"], 1e-3 * L, report)
        self.assertGreaterEqual(report["max_swing_lift"], 0.12 * L - 1e-6)
        for got in plan["footfalls"]:
            self.assertAlmostEqual(got["ground"]["height"], 0.15 * L, delta=1e-3 * L)
            bone = "foot.L" if got["foot"] == "left" else "foot.R"
            self.assertAlmostEqual(self.world(self.land_frame(got), bone, "tail").z - self.sole, 0.15 * L,
                                   delta=2e-3 * L)
            self.assertAlmostEqual(self.rel(self.land_frame(got), bone, self.origin)[0], got["at"]["forward"],
                                   delta=2e-3 * L)
        # no sole point goes into the step on the way: the ball and the ankle's foot stay above the ground
        w0, w1 = data["walk"]["window_seconds"]
        for fr in range(int(frame_of(w0)), int(frame_of(w1)) + 1):
            for side in "LR":
                for part in ("head", "tail"):
                    p = self.world(fr, f"foot.{side}", part)
                    forward = self.origin.y - p.y
                    ground = self.sole + (0.15 * L if forward >= 0.25 * L else 0.0)
                    self.assertGreater(p.z, ground - 2e-3 * L, f"{side} foot {part} in the ground at frame {fr}")
        end = frame_of(data["walk"]["end_seconds"])
        self.assertAlmostEqual(self.world(end + 2, "hips").z - self.origin.z, 0.15 * L, delta=0.02 * L)
        self.check_knees(data)

    def test_jump_onto_a_box(self):  # schema 1.13
        L = self.leg_len
        self.step("Box", 0.6 * L, 1.6 * L, 0.2 * L)
        resp = mbtest.execute("jump", {"start_seconds": 0.5, "distance": 1.0 * L, "height": 0.15,
                                       "ground": "surface", "ground_objects": ["Floor", "Box"], "output": "commit"},
                              character_id="RigA", operation_id="jbox")
        data = self.assertOk(resp)
        report = data["jump"]["report"]
        self.assertAlmostEqual(report["jump"]["landing_up"], 0.2 * L, delta=1e-3 * L)
        self.assertAlmostEqual(report["jump"]["apex"], 0.35 * L, delta=1e-3 * L)  # 0.15 above the box
        self.assertLess(report["max_foot_error"], 1e-3 * L, report)
        self.assertEqual(report["knee_reversed_keys"], 0)
        end = frame_of(data["jump"]["end_seconds"])
        for side in "LR":
            self.assertAlmostEqual(self.world(end, f"foot.{side}", "tail").z - self.sole, 0.2 * L, delta=2e-3 * L)
        self.assertAlmostEqual(self.world(end + 2, "hips").z - self.origin.z, 0.2 * L, delta=0.02 * L)
        resp = mbtest.execute("jump", {"start_seconds": 0.5, "distance": 1.0 * L, "height": 0.5, "ground": "surface",
                                       "ground_objects": ["Floor", "Box"], "output": "plan"},
                              character_id="RigA", operation_id="jbox2")
        self.assertCode(resp, "INVALID_PARAMETER")  # 0.5 above a box of 0.2: higher than a body jumps
        self.assertEqual(resp["error"]["details"]["reason"], "jump_too_high")

    def test_a_ramp_tilts_the_foot(self):
        L = self.leg_len
        self.ramp("Ramp", 0.25 * L, 3 * L, 15.0)
        falls = [{"foot": "left", "at": {"forward": 0.5 * L, "left": self.side_l}},
                 {"foot": "right", "at": {"forward": 0.65 * L, "left": self.side_r}}]
        data = self.assertOk(self.walk(footfalls=falls, ground="surface", ground_objects=["Floor", "Ramp"]))
        plan = data["walk"]["plan"]

        def pitch(fr, side):
            v = self.world(fr, f"foot.{side}", "tail") - self.world(fr, f"foot.{side}")
            return math.degrees(math.atan2(v.z, Vector((v.x, v.y)).length))

        for got in plan["footfalls"]:
            self.assertAlmostEqual(got["ground"]["slope_deg"], 15.0, delta=0.2)
            side = "L" if got["foot"] == "left" else "R"
            self.assertAlmostEqual(pitch(self.land_frame(got), side) - pitch(frame_of(0.5), side), 15.0, delta=0.5)
            # the ankle (the contact point) is exactly where it was told, tilt and all
            self.assertAlmostEqual(self.rel(self.land_frame(got), f"foot.{side}", self.origin)[0],
                                   got["at"]["forward"], delta=2e-3 * L)
        for got, given in zip(plan["footfalls"], falls):
            self.assertAlmostEqual(got["at"]["forward"], given["at"]["forward"], delta=1e-4 * L)
        self.check_knees(data)

    def test_contact_ball_lands_where_told(self):
        L = self.leg_len
        falls = [{"foot": "left", "at": {"forward": 0.5 * L, "left": self.side_l}, "contact": "ball"}]
        data = self.assertOk(self.walk(footfalls=falls))
        got = data["walk"]["plan"]["footfalls"][0]
        self.assertEqual(got["contact"], "ball")
        self.assertEqual(data["walk"]["report"]["foot_points"], {"left": "bones", "right": "bones"})
        fr = self.land_frame(got)
        p = self.world(fr, "foot.L", "tail")
        self.assertAlmostEqual(self.origin.y - p.y, 0.5 * L, delta=2e-3 * L)
        self.assertAlmostEqual(p.x - self.origin.x, self.side_l, delta=2e-3 * L)
        self.assertAlmostEqual(got["at"]["forward"], 0.5 * L, delta=1e-4 * L)

    def test_impossible_ground_is_refused(self):
        L = self.leg_len
        side = self.side_l
        self.refused_with([{"foot": "left", "at": {"forward": 0.4 * L, "left": side, "up": 0.6 * L}}],
                          "step_too_high", ground="given")
        self.step("Step", 0.25 * L, 1.5 * L, 0.15 * L)
        self.refused_with([{"foot": "left", "at": {"forward": 0.15 * L, "left": side}}], "foot_off_edge",
                          ground="surface", ground_objects=["Floor", "Step"])
        self.refused_with([{"foot": "left", "at": {"forward": 0.5 * L, "left": side}}], "no_ground_under_foot",
                          ground="surface", ground_objects=[], start_on=True)  # only a patch under the start
        self.ramp("Cliff", 0.25 * L, 2 * L, 45.0)
        self.refused_with([{"foot": "left", "at": {"forward": 0.45 * L, "left": side}}], "slope_too_steep",
                          ground="surface", ground_objects=["Floor", "Cliff"])
        self.step("Wall", 0.25 * L, 0.3 * L, 0.7 * L)
        self.refused_with([{"foot": "left", "at": {"forward": 0.5 * L, "left": side}}], "swing_hits_ground",
                          ground="surface", ground_objects=["Floor", "Wall"])

    def refused_with(self, falls, reason, start_on=None, **payload):
        if start_on:  # the feet must stand on something listed: a floor patch only under the start
            L, o, z = self.leg_len, self.origin, self.sole
            box("Patch", o.x - L, o.x + L, o.y - 0.2 * L, o.y + 0.2 * L, z - 0.1 * L, z)
            payload["ground_objects"] = payload["ground_objects"] + ["Patch"]
        resp = self.walk(op="bad", footfalls=falls, **payload)
        self.assertCode(resp, "INVALID_PARAMETER")
        self.assertEqual(resp["error"]["details"]["reason"], reason, resp["error"])
        self.assertIsNone(self.arm.pose.bones["hips"].constraints.get("MB_reach"))  # nothing written
        if start_on:
            bpy.data.objects.remove(bpy.data.objects["Patch"])


if __name__ == "__main__":
    mbtest.main()
