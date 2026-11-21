"""walk step plan (core gait): footfalls, timing, body travel, sway and arm swing."""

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


if __name__ == "__main__":
    unittest.main()
