"""walk step plan (core gait): footfalls, timing, body travel, sway and arm swing."""

import math
import unittest

import _paths  # noqa: F401
from motionbridge_core import gait
from motionbridge_core.errors import MBError


def plan(distance=2.0, direction=0.0, **kw):
    kw.setdefault("step_length", 0.6)
    return gait.plan_steps(distance, direction, **kw)


class GaitTests(unittest.TestCase):
    def test_forward_walk_alternates_and_closes(self):
        p = plan(2.0)
        feet = [f["foot"] for f in p["footfalls"]]
        self.assertEqual(p["pattern"], "walk")
        self.assertEqual(feet[0], "left")
        self.assertTrue(all(a != b for a, b in zip(feet, feet[1:])))  # alternate
        self.assertLessEqual(p["advance"], 0.6 + 1e-9)
        last = p["footfalls"][-2:]
        self.assertEqual([f["s"] for f in last], [2.0, 2.0])  # both feet end at the distance, side by side
        self.assertEqual(p["steps"], len(p["footfalls"]))

    def test_strides_never_exceed_two_steps(self):
        p = plan(3.1)
        pos = {"left": 0.0, "right": 0.0}
        for f in p["footfalls"]:
            self.assertLessEqual(f["s"] - pos[f["foot"]], 2 * p["advance"] + 1e-9)
            self.assertGreaterEqual(f["s"], pos[f["foot"]] - 1e-9)
            pos[f["foot"]] = f["s"]

    def test_side_step_keeps_facing_and_never_crosses(self):
        p = plan(1.0, 90.0, face="keep")
        self.assertEqual(p["pattern"], "side")
        self.assertEqual(p["lead"], "left")  # stepping left, the left foot leads
        self.assertTrue(all(f["yaw"] == 0.0 for f in p["footfalls"]))
        s = {"left": 0.0, "right": 0.0}
        for f in p["footfalls"]:
            s[f["foot"]] = f["s"]
            self.assertGreaterEqual(s["left"], s["right"] - 1e-9)  # the right foot only closes up to the left one

    def test_face_travel_turns_toward_the_direction(self):
        p = plan(2.0, -90.0)
        self.assertEqual(p["pattern"], "walk")
        self.assertAlmostEqual(p["yaw_end_deg"], -90.0)
        self.assertAlmostEqual(p["footfalls"][-1]["yaw"], -90.0)
        self.assertLessEqual(abs(p["footfalls"][0]["yaw"]), 45.0 + 1e-9)  # at most 45 per footfall

    def test_turn_on_the_spot(self):
        p = plan(0.0, turn_deg=120.0)
        self.assertEqual(p["lead"], "left")
        self.assertTrue(all(f["s"] == 0.0 for f in p["footfalls"]))
        self.assertGreaterEqual(p["steps"], 4)  # 3 turning footfalls of <= 45 + closing
        self.assertAlmostEqual(p["footfalls"][-1]["yaw"], 120.0)

    def test_nothing_to_do_is_an_error(self):
        with self.assertRaises(MBError):
            plan(0.0)

    def test_backward_steps_are_shorter(self):
        self.assertLess(plan(2.0, 180.0, face="keep")["advance"], plan(2.0)["advance"])

    def test_schedule_and_body(self):
        sch = gait.schedule(plan(2.0), 1.0, 0.5)
        self.assertAlmostEqual(sch["footfalls"][0]["lift_seconds"], 1.25)  # half a step of weight shift first
        self.assertAlmostEqual(sch["end_seconds"], sch["footfalls"][-1]["land_seconds"] + 0.25)
        start = gait.body_at(sch, 1.0)
        self.assertEqual((start["s"], start["yaw"], start["sway"]), (0.0, 0.0, 0.0))  # still at the start
        end = gait.body_at(sch, sch["end_seconds"])
        self.assertAlmostEqual(end["s"], 2.0)
        prev = -1.0
        for i in range(101):  # the body never goes backwards
            t = 1.0 + (sch["end_seconds"] - 1.0) * i / 100
            s = gait.body_at(sch, t)["s"]
            self.assertGreaterEqual(s, prev - 1e-9)
            prev = s

    def test_feet_lift_only_while_swinging(self):
        sch = gait.schedule(plan(2.0), 0.0, 0.5)
        f0 = sch["footfalls"][0]
        mid = (f0["lift_seconds"] + f0["land_seconds"]) / 2
        foot = gait.foot_at(sch, f0["foot"], mid)
        self.assertFalse(foot["planted"])
        self.assertAlmostEqual(foot["lift"], 1.0)
        self.assertTrue(gait.foot_at(sch, gait.other(f0["foot"]), mid)["planted"])
        # sway goes toward the foot carrying the weight
        sway = gait.body_at(sch, mid)["sway"]
        self.assertGreater(sway if gait.other(f0["foot"]) == "left" else -sway, 0.5)

    def test_arms_swing_opposite_to_the_legs(self):
        sch = gait.schedule(plan(3.0), 0.0, 0.5)
        f = sch["footfalls"][1]  # mid walk: this foot lands ahead
        arms = gait.arms_at(sch, f["land_seconds"])
        self.assertGreater(arms[gait.other(f["foot"])], 0.3)  # the other side's arm goes forward
        self.assertLess(arms[f["foot"]], -0.3)
        back = gait.schedule(plan(3.0, 180.0, face="keep"), 0.0, 0.5)
        fb = back["footfalls"][1]
        self.assertLess(gait.arms_at(back, fb["land_seconds"])[gait.other(fb["foot"])], -0.3)  # reversed walking back
        side = gait.schedule(plan(1.0, 90.0, face="keep"), 0.0, 0.5)
        self.assertEqual(gait.arms_at(side, 0.6), {"left": 0.0, "right": 0.0})

    # explicit footfalls (schema 1.8)
    def falls(self, *items):
        return [dict({"x": 0.0, "y": 0.0, "yaw": 0.0}, foot=f, **kw) for f, kw in items]

    def test_footfalls_are_kept_as_given(self):
        p = gait.plan_footfalls(self.falls(("left", {"x": 0.5}), ("right", {"x": 1.0}), ("left", {"x": 1.0})))
        self.assertEqual(p["pattern"], "custom")
        self.assertEqual([f["x"] for f in p["footfalls"]], [0.5, 1.0, 1.0])
        self.assertAlmostEqual(p["distance"], 1.0)  # the body ends between the feet
        sch = gait.schedule(p, 0.0, 0.5)
        self.assertAlmostEqual(gait.body_at(sch, sch["end_seconds"])["x"], 1.0)
        arms = gait.arms_at(sch, sch["footfalls"][1]["land_seconds"])
        self.assertGreater(arms["left"], 0.3)  # right foot ahead: left arm forward

    def test_stepping_in_place_has_no_arm_swing(self):
        p = gait.plan_footfalls(self.falls(("left", {}), ("right", {})), min_advance=0.01)
        self.assertEqual(p["advance"], 0.0)
        self.assertEqual(gait.arms_at(gait.schedule(p, 0.0, 0.5), 0.5), {"left": 0.0, "right": 0.0})

    def test_footfall_times_default_rhythm_and_explicit(self):
        t = gait.footfall_times([{"foot": "left"}, {"foot": "right"}, {"foot": "left", "land_seconds": 3.0,
                                                                          "swing_seconds": 0.5}], 1.0, 0.5, 0.8)
        self.assertEqual([round(v, 6) for v in t[0]], [1.25, 1.65])
        self.assertEqual([round(v, 6) for v in t[1]], [1.75, 2.15])
        self.assertEqual(t[2], (2.5, 3.0))

    def refused(self, falls, reason, start=0.0):
        with self.assertRaises(MBError) as cm:
            gait.footfall_times(falls, start, 0.5, 0.8)
        self.assertEqual(cm.exception.details["reason"], reason)
        return cm.exception.details

    def test_impossible_timing_is_refused(self):
        d = self.refused([{"foot": "left", "land_seconds": 1.0}, {"foot": "right", "land_seconds": 1.2,
                                                                   "swing_seconds": 0.4}], "both_feet_in_air")
        self.assertEqual((d["footfall"], d["field"]), (1, "payload.footfalls[1]"))
        self.refused([{"foot": "left", "land_seconds": 1.0}, {"foot": "right", "land_seconds": 0.9}], "not_in_order")
        self.refused([{"foot": "left", "land_seconds": 1.0, "swing_seconds": 0.05}], "swing_too_fast")
        self.refused([{"foot": "left", "land_seconds": 0.3, "swing_seconds": 0.4}], "lift_before_start")
        self.refused([{"foot": "left", "land_seconds": 1.0, "swing_seconds": 0.4},
                      {"foot": "left", "land_seconds": 1.2, "swing_seconds": 0.4}], "lift_before_landing")


    # ground heights (schema 1.9)
    def test_the_body_rises_with_the_feet(self):
        plan = gait.plan_footfalls([{"foot": "left", "x": 0.4, "y": 0.1, "yaw": 0.0, "z": 0.2},
                                    {"foot": "right", "x": 0.5, "y": -0.1, "yaw": 0.0, "z": 0.2}])
        sched = gait.schedule(plan, 1.0, 0.5)
        self.assertEqual([p["z"] for p in sched["plants"]["left"]], [0.0, 0.2])
        self.assertAlmostEqual(gait.body_at(sched, 1.0)["z"], 0.0)
        self.assertAlmostEqual(gait.body_at(sched, sched["end_seconds"])["z"], 0.2, places=6)
        zs = [gait.body_at(sched, 1.0 + 0.05 * i)["z"] for i in range(int((sched["end_seconds"] - 1.0) / 0.05) + 1)]
        self.assertTrue(all(b >= a - 1e-9 for a, b in zip(zs, zs[1:])))  # it only goes up

    def test_a_swing_steps_up_early_and_down_late(self):
        self.assertGreater(gait.swing_rise(0.3, 1.0), gait.swing_rise(0.3, 0.0))
        self.assertLess(gait.swing_rise(0.3, -1.0), 1e-9)  # stepping down: still over the old ground
        self.assertAlmostEqual(gait.swing_rise(0.6, 1.0), 1.0)  # stepping up: at the new height by 60%
        for r in (-1.0, 0.0, 1.0):
            self.assertEqual((gait.swing_rise(0.0, r), gait.swing_rise(1.0, r)), (0.0, 1.0))
        self.assertIn("u", gait.foot_at(gait.schedule(gait.plan_steps(1.0, 0.0, step_length=0.4), 0.0, 0.5),
                                        "left", 0.6))

    # run (schema 1.11)
    def test_a_run_has_flights_a_walk_refuses_them(self):
        falls = [{"foot": "left"}, {"foot": "right"}, {"foot": "left"}]
        T, contact = 0.36, 0.4
        times = gait.footfall_times(falls, 1.0, T, 2.0 - contact, run=True)
        (l0, d0), (l1, d1), (l2, d2) = times
        self.assertAlmostEqual(d1 - d0, T)
        self.assertGreater(d0, l1)  # the right foot leaves before the left lands: a flight
        self.assertAlmostEqual(d0 - l1, (1 - contact) * T)
        with self.assertRaises(MBError) as cm:
            gait.footfall_times(falls, 1.0, T, 2.0 - contact)
        self.assertEqual(cm.exception.details["reason"], "both_feet_in_air")

    def test_impossible_runs_are_refused(self):
        falls = [{"foot": "left"}, {"foot": "right"}, {"foot": "left"}]
        with self.assertRaises(MBError) as cm:  # 0.9 s steps with 10% contact: 0.81 s in the air
            gait.footfall_times(falls, 1.0, 0.9, 1.9, run=True)
        self.assertEqual(cm.exception.details["reason"], "flight_too_long")
        with self.assertRaises(MBError) as cm:  # contact of 0.03 s
            gait.footfall_times(falls, 1.0, 0.3, 1.9, run=True)
        self.assertEqual(cm.exception.details["reason"], "stance_too_short")
        self.assertAlmostEqual(gait.max_flight_seconds(), math.sqrt(8 * gait.MAX_APEX * gait.LEG_METERS / gait.GRAVITY))

    def test_the_body_flies_a_ballistic_arc(self):
        plan = gait.plan_footfalls([{"foot": "left", "x": 1.0, "y": 0.1, "yaw": 0.0},
                                    {"foot": "right", "x": 2.0, "y": -0.1, "yaw": 0.0},
                                    {"foot": "left", "x": 3.0, "y": 0.1, "yaw": 0.0}])
        g = 10.0
        sched = gait.schedule(plan, 1.0, 0.36, 1.6, {"gravity": g, "compress": 0.05})
        f = sched["footfalls"]
        a, b = f[1]["lift_seconds"], f[0]["land_seconds"]  # the right foot leaves, the left lands: in the air
        mid = (a + b) / 2
        self.assertAlmostEqual(gait.bounce_at(sched, mid), g * (b - a) ** 2 / 8, places=6)
        self.assertAlmostEqual(gait.bounce_at(sched, a + 1e-6), 0.0, places=4)
        # on one foot after a landing, the hips sink
        stance = (f[0]["land_seconds"] + f[2]["lift_seconds"]) / 2
        self.assertLess(gait.bounce_at(sched, stance), 0.0)
        walk = gait.schedule(gait.plan_steps(1.0, 0.0, step_length=0.4), 0.0, 0.5)
        self.assertEqual(gait.bounce_at(walk, 0.7), 0.0)

    # ramped run and jump (schema 1.12)
    def test_a_ramped_run_speeds_up_and_slows_down(self):
        self.assertEqual(gait.ramp_weights(6, 2), [0.5, 0.75, 1.0, 1.0, 0.75, 0.5])
        self.assertEqual(gait.ramp_weights(3, 0), [1.0, 1.0, 1.0])
        plan = gait.plan_steps(3.0, 0.0, step_length=1.0, ramp=2, contact=0.4)
        falls = plan["footfalls"]
        strides = [b["s"] - a["s"] for a, b in zip([{"s": 0.0}] + falls, falls)][:-1]
        self.assertAlmostEqual(falls[-1]["s"], 3.0)
        self.assertLess(strides[0], strides[2])  # the first stride is shorter than the full one
        self.assertLess(strides[-1], strides[2])
        self.assertLessEqual(max(strides), 1.0 + 1e-9)
        self.assertEqual(falls[-1]["swing_fraction"], 1.0)  # the closing step: no flight
        T = 0.36
        sched = gait.schedule(plan, 0.0, T, 1.6, {"gravity": 10.0, "compress": 0.05})
        f = sched["footfalls"]
        flight = [f[i - 1]["land_seconds"] - f[i]["lift_seconds"] for i in range(1, len(f))]
        self.assertLess(flight[0], flight[1])  # the flights grow as it speeds up ...
        self.assertAlmostEqual(flight[1], 0.6 * T)  # ... to the run's own (contact 0.4)
        self.assertLess(flight[-2], flight[1])  # ... and shrink as it slows down
        self.assertAlmostEqual(flight[-1], 0.0)

    def test_a_jump_leaves_together_flies_and_lands_together(self):
        g, leg = 10.0, 1.0
        plan = gait.plan_jump(1.0, 0.0, 90.0, 0.25, leg)
        sched = gait.jump_schedule(plan, 1.0, 0.4, 0.45, g, 0.15)
        f = sched["footfalls"]
        self.assertEqual({x["foot"] for x in f}, {"left", "right"})
        self.assertEqual(f[0]["lift_seconds"], f[1]["lift_seconds"])
        self.assertEqual(f[0]["land_seconds"], f[1]["land_seconds"])
        a, b = f[0]["lift_seconds"], f[0]["land_seconds"]
        self.assertAlmostEqual(b - a, math.sqrt(8 * 0.25 / g), places=5)  # the flight time follows from the height
        self.assertAlmostEqual(gait.bounce_at(sched, (a + b) / 2), 0.25, places=6)  # the top is the height
        self.assertLess(gait.bounce_at(sched, 1.2), -0.1)  # the hips load
        self.assertLess(gait.bounce_at(sched, b + 0.2), -0.1)  # and take the landing
        self.assertEqual(gait.bounce_at(sched, sched["end_seconds"]), 0.0)
        body = [gait.body_at(sched, t)["x"] for t in (a, (a + b) / 2, b)]
        self.assertAlmostEqual(body[1] - body[0], body[2] - body[1], places=6)  # constant speed in the air
        self.assertAlmostEqual(gait.body_at(sched, sched["end_seconds"])["x"], 1.0)
        self.assertAlmostEqual(gait.body_at(sched, sched["end_seconds"])["yaw"], 90.0)
        self.assertLess(gait.arms_at(sched, 1.2)["left"], -0.5)  # the arms go back while loading
        self.assertGreater(gait.arms_at(sched, a + 0.05)["left"], 0.5)  # and forward through the take-off

    def test_impossible_jumps_are_refused(self):
        for args, reason in (((0.5, 0.0, 0.0, 0.7, 1.0), "jump_too_high"),
                             ((3.5, 0.0, 0.0, 0.5, 1.0), "jump_too_long"),
                             ((2.0, 0.0, 0.0, 0.1, 1.0), "takeoff_too_flat")):
            with self.assertRaises(MBError) as cm:
                gait.plan_jump(*args)
            self.assertEqual(cm.exception.details["reason"], reason)
        gait.plan_jump(2.0, 0.0, 0.0, 0.2, 1.0)  # 2 legs with 0.2 of height: a 22-degree take-off, allowed

    # running jump and landing height (schema 1.13)
    def test_a_jump_onto_a_step_flies_over_the_higher_end(self):
        g = 10.0
        fl = gait.jump_flight(0.2, 0.3, g)
        self.assertAlmostEqual(fl["apex"], 0.5)
        sched = gait.jump_schedule(gait.plan_jump(0.5, 0.0, 0.0, 0.2, 1.0), 0.0, 0.4, 0.45, g, 0.15, land_z=0.3)
        j = sched["jump"]
        self.assertAlmostEqual(gait.body_at(sched, j["land"] - 1e-9)["z"], 0.3, places=5)  # lands on the step
        top = max(gait.body_at(sched, j["lift"] + j["flight"] * q / 100)["z"] for q in range(101))
        self.assertAlmostEqual(top, 0.5, places=3)
        self.assertAlmostEqual(gait.body_at(sched, sched["end_seconds"])["z"], 0.3)
        for land_z, reason in ((0.5, "jump_too_high"), (-1.2, "drop_too_deep")):
            with self.assertRaises(MBError) as cm:
                gait.jump_flight(0.2, land_z, g, 1.0)
            self.assertEqual(cm.exception.details["reason"], reason)

    def test_a_running_jump_speeds_up_and_flies_at_constant_speed(self):
        g, T, leg = 10.0, 1 / 2.8, 1.0
        plan = gait.plan_run_jump(2.0, 0.0, 0.0, 0.25, leg, 4, T, g)
        self.assertAlmostEqual(plan["jump_distance"], 2.0)  # from the push-off foot to the landing
        sched = gait.run_jump_schedule(plan, 1.0, T, 0.4, g, 0.04, 0.15, 0.45)
        f = sched["footfalls"]
        self.assertEqual((f[-1]["land_seconds"], f[-1]["foot"] != f[-2]["foot"]), (f[-2]["land_seconds"], True))
        strides = [b["s"] - a["s"] for a, b in zip(f[:3], f[1:4])]
        self.assertLess(strides[0], strides[-1])  # it speeds up
        j = sched["jump"]
        xs = [gait.body_at(sched, j["lift"] + j["flight"] * q / 4)["x"] for q in range(5)]
        steps = [b - a for a, b in zip(xs, xs[1:])]
        for st in steps:
            self.assertAlmostEqual(st, steps[0], places=6)  # constant speed in the air
        self.assertAlmostEqual(gait.body_at(sched, sched["end_seconds"])["x"], f[-1]["x"], places=6)  # stops over the feet
        with self.assertRaises(MBError) as cm:
            gait.plan_run_jump(12.0, 0.0, 0.0, 0.2, leg, 4, T, g)
        self.assertEqual(cm.exception.details["reason"], "jump_too_long")

    # curved run-up and one-foot landing (schema 1.14)
    def test_a_curved_run_up_turns_into_the_jump(self):
        g, T = 10.0, 1 / 2.8
        plan = gait.plan_run_jump(2.0, 0.0, 0.0, 0.25, 1.0, 5, T, g, run_up_direction_deg=-60)
        f = plan["footfalls"]
        self.assertLess(f[0]["y"], -0.1)  # it starts heading right
        self.assertAlmostEqual(f[4]["yaw"], 0.0, delta=1.0)  # and faces the jump at the push-off
        for a_, b_ in zip(f[:4], f[1:5]):
            self.assertLessEqual(abs(b_["yaw"] - a_["yaw"]), 30.0 + 1e-6)
        self.assertAlmostEqual(f[-1]["y"], f[4]["y"], delta=0.05)  # the jump itself goes straight ahead
        self.assertAlmostEqual(plan["jump_distance_straight"], 2.0, delta=0.02)
        with self.assertRaises(MBError) as cm:
            gait.plan_run_jump(2.0, 0.0, 0.0, 0.25, 1.0, 2, T, g, run_up_direction_deg=-120)
        self.assertEqual(cm.exception.details["reason"], "run_up_too_short")

    def test_landing_on_one_foot(self):
        g = 10.0
        sched = gait.jump_schedule(gait.plan_jump(0.5, 0.0, 0.0, 0.2, 1.0, land_on="left"), 0.0, 0.4, 0.45, g, 0.15)
        f = sched["footfalls"]
        self.assertEqual([x["foot"] for x in f], ["left", "right"])
        self.assertAlmostEqual(f[1]["land_seconds"] - f[0]["land_seconds"], gait.LATE_FOOT * 0.45, places=5)
        plan = gait.plan_run_jump(1.5, 0.0, 0.0, 0.2, 1.0, 4, 1 / 2.8, g, land_on="right")
        rs = gait.run_jump_schedule(plan, 0.0, 1 / 2.8, 0.4, g, 0.04, 0.15, 0.45)
        self.assertEqual(rs["footfalls"][-2]["foot"], "right")
        self.assertLess(rs["footfalls"][-2]["land_seconds"], rs["footfalls"][-1]["land_seconds"])
        with self.assertRaises(MBError):
            gait.plan_jump(0.5, 0.0, 0.0, 0.2, 1.0, land_on="hands")

    # which feet push off (schema 1.15)
    def test_a_standing_jump_from_one_foot(self):
        sched = gait.jump_schedule(gait.plan_jump(0.5, 0.0, 0.0, 0.2, 1.0, take_off="right"), 1.0, 0.4, 0.45, 10.0, 0.15)
        f = {x["foot"]: x for x in sched["footfalls"]}
        self.assertAlmostEqual(f["left"]["lift_seconds"], 1.0 + gait.FREE_FOOT_LIFT * 0.4, places=5)  # leaves early
        self.assertAlmostEqual(f["right"]["lift_seconds"], 1.4, places=5)  # pushes off
        self.assertEqual(f["left"]["land_seconds"], f["right"]["land_seconds"])

    def test_a_running_jump_chooses_the_push_off_foot_or_both(self):
        g, T = 10.0, 1 / 2.8
        for n in (3, 4):
            for side in ("left", "right"):
                p = gait.plan_run_jump(1.5, 0.0, 0.0, 0.25, 1.0, n, T, g, take_off=side)
                self.assertEqual((p["footfalls"][n - 1]["foot"], p["take_off"]), (side, side))
        p = gait.plan_run_jump(1.5, 0.0, 0.0, 0.25, 1.0, 4, T, g, take_off="both")
        self.assertEqual((p["take_off"], p["together_from"]), ("both", 5))
        sched = gait.run_jump_schedule(p, 0.0, T, 0.4, g, 0.04, 0.15, 0.45)
        f = sched["footfalls"]
        gather, push = f[4], f[3]
        self.assertNotEqual(gather["foot"], push["foot"])
        self.assertEqual((gather["at"] if "at" in gather else (gather["x"], gather["y"])), (push["x"], push["y"]))
        self.assertEqual(f[5]["lift_seconds"], f[6]["lift_seconds"])  # both push together ...
        self.assertGreater(f[5]["lift_seconds"], gather["land_seconds"])  # ... after the gather
        self.assertAlmostEqual(p["jump_distance"], 1.5)
        j = sched["jump"]
        xs = [gait.body_at(sched, j["lift"] + j["flight"] * q / 4)["x"] for q in range(5)]
        self.assertAlmostEqual(xs[2] - xs[1], xs[1] - xs[0], places=6)  # still constant in the air
        with self.assertRaises(MBError):
            gait.plan_run_jump(1.5, 0.0, 0.0, 0.25, 1.0, 4, T, g, take_off="hands")

    def test_the_gather_is_controlled(self):  # schema 1.16
        g, T = 10.0, 1 / 2.8
        p = gait.plan_run_jump(1.0, 0.0, 0.0, 0.25, 1.0, 4, T, g, take_off="both", gather_seconds=0.25,
                               gather_stance_seconds=0.3, gather_keep=0.8)
        f = gait.run_jump_schedule(p, 0.0, T, 0.4, g, 0.04, 0.15, 0.45)["footfalls"]
        self.assertAlmostEqual(f[4]["land_seconds"] - f[3]["land_seconds"], 0.25, places=5)
        self.assertAlmostEqual(f[5]["lift_seconds"] - f[4]["land_seconds"], 0.3, places=5)
        slow = gait.plan_run_jump(1.0, 0.0, 0.0, 0.25, 1.0, 4, T, g, take_off="both", gather_keep=0.5)
        self.assertGreater(slow["run_up_speed"], p["run_up_speed"])  # keeping less speed needs a faster run-up
        with self.assertRaises(MBError) as cm:
            gait.plan_run_jump(1.0, 0.0, 0.0, 0.25, 1.0, 4, T, g, contact=0.9, take_off="both", gather_seconds=0.0)
        self.assertEqual(cm.exception.details["reason"], "gather_too_fast")
        with self.assertRaises(MBError) as cm:
            gait.plan_run_jump(1.0, 0.0, 0.0, 0.25, 1.0, 4, T, g, take_off="both", gather_stance_seconds=0.03)
        self.assertEqual(cm.exception.details["reason"], "stance_too_short")

if __name__ == "__main__":
    unittest.main()
