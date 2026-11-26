"""walk in real Blender (schema 1.7; footfalls 1.8; crossing feet 1.11): planted feet, footfalls placed by the agent, refusals, travel that stays, turning, conflicts, measured on the evaluated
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

    def test_later_operations_continue_from_the_travel(self):  # schema 1.17
        self.add_legs()
        L = self.leg_len
        data = self.assertOk(self.walk(distance=L))
        end = frame_of(data["walk"]["end_seconds"])
        hips_end = self.world(end + 2, "hips")
        feet_end = {s: self.world(end + 2, f"foot.{s}") for s in "LR"}
        t0 = data["walk"]["end_seconds"] + 0.3
        resp = execute("move_hips", {"offset": {"down": 0.1}, "start_seconds": t0, "duration_seconds": 0.6,
                                     "output": "commit"}, character_id="RigA", operation_id="h")
        self.assertOk(resp)
        mid = frame_of(t0 + 0.3)
        low = self.world(mid, "hips")
        # it crouches where the walk left it (not back at the start), the feet stay planted there
        self.assertAlmostEqual(Vector((low.x - hips_end.x, low.y - hips_end.y)).length, 0.0, delta=0.01 * L)
        self.assertLess(low.z, hips_end.z - 0.05 * L)
        for s in "LR":
            self.assertLess((self.world(mid, f"foot.{s}") - feet_end[s]).length, 0.01 * L)
        after = self.world(frame_of(t0 + 1.0), "hips")
        self.assertLess((after - hips_end).length, 0.01 * L)  # and stays there afterwards
        # a second walk continues from there too; removing the first one alone is refused
        data2 = self.assertOk(self.walk(op="w2", start_seconds=t0 + 1.2, distance=L))
        moved = self.world(frame_of(data2["walk"]["end_seconds"]) + 2, "hips") - hips_end
        self.assertAlmostEqual(Vector((moved.x, moved.y)).length, L, delta=0.05 * L)
        resp = execute("remove_animation", {"confirm": True}, character_id="RigA", operation_id="w")
        self.assertCode(resp, "INVALID_PARAMETER")
        self.assertEqual(resp["error"]["details"]["reason"], "has_dependents")
        resp = execute("move_hips", {"offset": {"down": 0.1}, "start_seconds": 1.0, "duration_seconds": 0.5,
                                     "output": "commit"}, character_id="RigA", operation_id="h_during")
        self.assertCode(resp, "CHANNEL_CONFLICT")  # during the walk it still conflicts

    # footfalls placed by the agent (schema 1.8); fixture A faces -Y, so its left is +X
    def rel(self, frame, bone, origin):
        p = self.world(frame, bone)
        return -(p.y - origin.y), p.x - origin.x  # (forward, left)

    def test_footfalls_land_where_told(self):
        self.add_legs()
        origin = self.world(frame_of(0.5), "hips")
        L = self.leg_len
        _f, side_l = self.rel(frame_of(0.5), "foot.L", origin)
        _f, side_r = self.rel(frame_of(0.5), "foot.R", origin)
        falls = [{"foot": "left", "at": {"forward": 0.35 * L, "left": side_l}},
                 {"foot": "right", "at": {"forward": 0.75 * L, "left": side_r}, "land_seconds": 1.75},
                 {"foot": "left", "at": {"forward": 0.75 * L, "left": side_l + 0.05 * L}, "turn_deg": 10,
                  "land_seconds": 2.3, "swing_seconds": 0.4}]
        data = self.assertOk(self.walk(footfalls=falls))
        plan, report = data["walk"]["plan"], data["walk"]["report"]
        self.assertEqual(plan["pattern"], "custom")
        self.assertEqual([f["land_seconds"] for f in plan["footfalls"]][1:], [1.75, 2.3])
        self.assertEqual(report["knee_reversed_keys"], 0)
        self.assertLess(report["max_foot_error"], 1e-3 * L, report)
        for given, got in zip(falls, plan["footfalls"]):
            fr = frame_of(got["land_seconds"])
            bone = "foot.L" if given["foot"] == "left" else "foot.R"
            fwd, lft = self.rel(math.ceil(fr), bone, origin)
            self.assertAlmostEqual(fwd, given["at"]["forward"], delta=2e-3 * L, msg=given)
            self.assertAlmostEqual(lft, given["at"]["left"], delta=2e-3 * L, msg=given)
            self.assertAlmostEqual(got["at"]["forward"], given["at"]["forward"], delta=1e-4 * L)

    def test_a_planned_walk_can_be_sent_back_as_footfalls(self):
        self.add_legs()
        planned = self.assertOk(self.walk(op="p", distance=1.2 * self.leg_len, output="plan"))["walk"]
        falls = [{"foot": f["foot"], "at": f["at"], "turn_deg": f["turn_deg"], "land_seconds": f["land_seconds"],
                  "swing_seconds": round(f["land_seconds"] - f["lift_seconds"], 6)} for f in planned["plan"]["footfalls"]]
        again = self.assertOk(self.walk(op="q", footfalls=falls, output="plan"))["walk"]
        for a, b in zip(planned["plan"]["footfalls"], again["plan"]["footfalls"]):
            for k in ("forward", "left"):
                self.assertAlmostEqual(a["at"][k], b["at"][k], delta=1e-4 * self.leg_len)
            self.assertEqual(a["land_seconds"], b["land_seconds"])
        self.assertEqual(planned["end_seconds"], again["end_seconds"])

    def test_catwalk_crosses_the_feet_and_goes_around(self):
        """Schema 1.11: each foot lands across the midline in front of the other; the last step comes back beside it,
        passing in front of the standing foot instead of through it."""
        self.add_legs()
        origin = self.world(frame_of(0.5), "hips")
        L = self.leg_len
        _f, side_r = self.rel(frame_of(0.5), "foot.R", origin)
        falls = [{"foot": "left", "at": {"forward": 0.35 * L, "left": -0.03 * L}},
                 {"foot": "right", "at": {"forward": 0.7 * L, "left": 0.03 * L}},
                 {"foot": "left", "at": {"forward": 1.05 * L, "left": -0.03 * L}},
                 {"foot": "right", "at": {"forward": 1.1 * L, "left": side_r - 0.05 * L}}]
        data = self.assertOk(self.walk(footfalls=falls))
        plan, report = data["walk"]["plan"], data["walk"]["report"]
        self.assertEqual(report["knee_reversed_keys"], 0)
        self.assertLess(report["max_foot_error"], 1e-3 * L, report)
        got = plan["footfalls"]
        self.assertLess(got[0]["at"]["left"], 0.0)  # the left foot really is on the right
        self.assertGreater(got[1]["at"]["left"], 0.0)
        # the last swing passes in front of the standing left foot, never through it
        self.assertGreater(report["swing_bulges"], 0)
        w0, w1 = data["walk"]["window_seconds"]
        closest = min((self.world(fr, "foot.L") - self.world(fr, "foot.R")).length
                      for fr in range(int(frame_of(w0)), int(frame_of(w1)) + 1))
        self.assertGreater(closest, 0.09 * L)

    # run (schema 1.11)
    def test_run_flies_between_footfalls(self):
        self.add_legs()
        L = self.leg_len
        hips0 = self.world(frame_of(0.5), "hips")
        resp = execute("run", {"start_seconds": 0.5, "distance": 3.0 * L, "output": "commit"},
                       character_id="RigA", operation_id="run1")
        data = self.assertOk(resp)
        report = data["run"]["report"]
        self.assertEqual(report["gait"], "run")
        self.assertGreater(report["max_flight_seconds"], 0.05)
        self.assertGreater(report["max_flight_height"], 0.0)
        self.assertEqual(report["knee_reversed_keys"], 0)
        self.assertLess(report["max_foot_error"], 1e-3 * L, report)
        w0, w1 = data["run"]["window_seconds"]
        frames = range(int(frame_of(w0)), int(frame_of(w1)) + 1)
        both_up = [fr for fr in frames
                   if min(self.world(fr, "foot.L").z, self.world(fr, "foot.R").z) > self.world(frame_of(0.5), "foot.L").z + 0.01 * L]
        self.assertTrue(both_up, "a run has frames with both feet off the ground")
        end = frame_of(data["run"]["end_seconds"])
        moved = self.world(end, "hips") - hips0
        self.assertAlmostEqual(Vector((moved.x, moved.y)).length, 3.0 * L, delta=0.05 * 3.0 * L)

    def test_impossible_runs_are_refused(self):
        self.add_legs()
        L = self.leg_len
        resp = execute("run", {"start_seconds": 0.5, "distance": 3.0 * L, "steps_per_second": 1.0,
                               "contact_fraction": 0.15, "output": "plan"}, character_id="RigA", operation_id="run2")
        self.assertCode(resp, "INVALID_PARAMETER")
        self.assertEqual(resp["error"]["details"]["reason"], "flight_too_long")
        self.assertIsNone(self.arm.pose.bones["hips"].constraints.get("MB_reach"))

    def test_jump_leaves_and_lands_together(self):
        self.add_legs()
        L = self.leg_len
        hips0 = self.world(frame_of(0.5), "hips")
        foot0 = self.world(frame_of(0.5), "foot.L").z
        resp = execute("jump", {"start_seconds": 0.5, "distance": 1.0 * L, "height": 0.25, "output": "commit"},
                       character_id="RigA", operation_id="jump1")
        data = self.assertOk(resp)
        report = data["jump"]["report"]
        self.assertEqual(report["gait"], "jump")
        self.assertEqual(report["knee_reversed_keys"], 0)
        self.assertLess(report["max_foot_error"], 1e-3 * L, report)
        w0, w1 = data["jump"]["window_seconds"]
        frames = range(int(frame_of(w0)), int(frame_of(w1)) + 1)
        both_up = [fr for fr in frames
                   if min(self.world(fr, "foot.L").z, self.world(fr, "foot.R").z) > foot0 + 0.05 * L]
        self.assertTrue(both_up, "a jump has frames with both feet well off the ground")
        top = max(self.world(fr, "hips").z for fr in frames) - hips0.z
        self.assertGreater(top, 0.15 * L)
        end = frame_of(data["jump"]["end_seconds"])
        moved = self.world(end, "hips") - hips0
        self.assertAlmostEqual(Vector((moved.x, moved.y)).length, 1.0 * L, delta=0.05 * L)

    def test_running_jump_runs_up_and_flies(self):  # schema 1.13
        self.add_legs()
        L = self.leg_len
        hips0 = self.world(frame_of(0.5), "hips")
        resp = execute("jump", {"start_seconds": 0.5, "distance": 1.5 * L, "height": 0.2, "run_up_steps": 4,
                                "output": "commit"}, character_id="RigA", operation_id="jrun")
        data = self.assertOk(resp)
        report, plan = data["jump"]["report"], data["jump"]["plan"]
        self.assertEqual(report["jump"]["run_up_steps"], 4)
        self.assertAlmostEqual(report["jump"]["jump_distance"], 1.5 * L, delta=1e-3 * L)
        self.assertEqual(report["knee_reversed_keys"], 0)
        self.assertLess(report["max_foot_error"], 1e-3 * L, report)
        falls = plan["footfalls"]
        self.assertEqual(len(falls), 6)
        self.assertEqual(falls[-1]["land_seconds"], falls[-2]["land_seconds"])  # both feet land together
        end = frame_of(data["jump"]["end_seconds"])
        moved = self.world(end, "hips") - hips0
        self.assertAlmostEqual(Vector((moved.x, moved.y)).length, falls[-1]["at"]["forward"] - 0.0, delta=0.05 * L)

    def test_curved_running_jump_lands_on_one_foot(self):  # schema 1.14
        self.add_legs()
        L = self.leg_len
        resp = execute("jump", {"start_seconds": 0.5, "distance": 1.2 * L, "height": 0.2, "run_up_steps": 5,
                                "run_up_direction_deg": -45, "land_on": "left", "output": "commit"},
                       character_id="RigA", operation_id="jcurve")
        data = self.assertOk(resp)
        report, falls = data["jump"]["report"], data["jump"]["plan"]["footfalls"]
        self.assertEqual(report["knee_reversed_keys"], 0)
        self.assertLess(report["max_foot_error"], 1e-3 * L, report)
        # the run-up goes off to the right (the same foot two strides later is well to the right) and turns into the
        # jump: the push-off foot faces it
        self.assertLess(falls[2]["at"]["left"], falls[0]["at"]["left"] - 0.1 * L)
        self.assertLess(falls[0]["turn_deg"], -10.0)
        self.assertAlmostEqual(falls[4]["turn_deg"], 0.0, delta=1.0)
        self.assertEqual(falls[-2]["foot"], "left")
        self.assertLess(falls[-2]["land_seconds"], falls[-1]["land_seconds"])  # one foot, then the other

    def test_running_jump_from_both_feet(self):  # schema 1.15
        self.add_legs()
        L = self.leg_len
        resp = execute("jump", {"start_seconds": 0.5, "distance": 1.0 * L, "height": 0.25, "run_up_steps": 4,
                                "take_off": "both", "gather_seconds": 0.2, "gather_stance_seconds": 0.3,
                                "gather_keep": 0.7, "output": "plan"}, character_id="RigA", operation_id="jboth2")
        falls = self.assertOk(resp)["jump"]["plan"]["footfalls"]
        self.assertAlmostEqual(falls[4]["land_seconds"] - falls[3]["land_seconds"], 0.2, delta=1e-4)  # schema 1.16
        self.assertAlmostEqual(falls[-1]["lift_seconds"] - falls[4]["land_seconds"], 0.3, delta=1e-4)
        resp = execute("jump", {"start_seconds": 0.5, "distance": 1.0 * L, "height": 0.25, "run_up_steps": 4,
                                "take_off": "both", "output": "commit"}, character_id="RigA", operation_id="jboth")
        data = self.assertOk(resp)
        report, falls = data["jump"]["report"], data["jump"]["plan"]["footfalls"]
        self.assertEqual(report["jump"]["take_off"], "both")
        self.assertEqual(report["knee_reversed_keys"], 0)
        self.assertLess(report["max_foot_error"], 1e-3 * L, report)
        self.assertEqual(len(falls), 7)  # four strides, the gather, the landing
        self.assertEqual(falls[-1]["lift_seconds"], falls[-2]["lift_seconds"])  # both push together
        self.assertLess(falls[4]["land_seconds"], falls[-1]["lift_seconds"])

    def test_impossible_jumps_are_refused(self):
        self.add_legs()
        L = self.leg_len
        for payload, reason in (({"height": 0.8}, "jump_too_high"),
                                ({"distance": 2.0 * L, "height": 0.1}, "takeoff_too_flat")):
            resp = execute("jump", dict(payload, start_seconds=0.5, output="plan"), character_id="RigA",
                           operation_id="jump2")
            self.assertCode(resp, "INVALID_PARAMETER")
            self.assertEqual(resp["error"]["details"]["reason"], reason)
            self.assertIsNone(self.arm.pose.bones["hips"].constraints.get("MB_reach"))

    def refused(self, falls, reason):
        resp = self.walk(op="bad", footfalls=falls)
        self.assertCode(resp, "INVALID_PARAMETER")
        self.assertEqual(resp["error"]["details"]["reason"], reason, resp["error"])
        self.assertIsNone(self.arm.pose.bones["hips"].constraints.get("MB_reach"))  # nothing written
        return resp["error"]["details"]

    def test_impossible_footfalls_are_refused(self):
        self.add_legs()
        L = self.leg_len
        d = self.refused([{"foot": "left", "at": {"forward": 2.0 * L, "left": 0.1 * L}}], "step_too_long")
        self.assertEqual((d["footfall"], d["field"]), (0, "payload.footfalls[0]"))
        d = self.refused([{"foot": "left", "at": {"forward": 0.3 * L, "left": -1.2 * L}}], "hip_too_closed")
        self.assertGreater(d["adduction_deg"], d["max_adduction_deg"])
        self.refused([{"foot": "right", "at": {"forward": 0.0, "left": 0.1 * L}}], "feet_too_close")
        self.refused([{"foot": "left", "at": {"forward": 0.3 * L, "left": 0.1 * L}, "turn_deg": 120}], "feet_twisted")
        self.refused([{"foot": "left", "at": {"forward": 0.3 * L, "left": 0.1 * L}, "land_seconds": 1.2},
                      {"foot": "right", "at": {"forward": 0.6 * L, "left": -0.1 * L}, "land_seconds": 1.3}],
                     "both_feet_in_air")


if __name__ == "__main__":
    mbtest.main()
