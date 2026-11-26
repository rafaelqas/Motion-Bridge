"""walk (schema 1.7, footfalls 1.8, ground 1.9) contract with a canned host solver: travel that stays, arms swinging, conflicts."""

import unittest

import _paths  # noqa: F401
import helpers
from test_engine_contracts import ContractCase

LEGS = {"left": ["thigh.L", "shin.L", "foot.L"], "right": ["thigh.R", "shin.R", "foot.R"]}


def rig(root=True):
    top = [("root", None, (0, 0, 0))] if root else []
    parent = "root" if root else None
    return helpers.rig_from_names(top + [
        ("hips", parent, (0, 0, 1)), ("spine", "hips", (0, 0, 1.1)), ("chest", "spine", (0, 0, 1.3)),
        ("neck", "chest", (0, 0, 1.5)), ("head", "neck", (0, 0, 1.6)),
        ("upper_arm.L", "chest", (0.2, 0, 1.4)), ("forearm.L", "upper_arm.L", (0.45, 0, 1.4)),
        ("upper_arm.R", "chest", (-0.2, 0, 1.4)), ("forearm.R", "upper_arm.R", (-0.45, 0, 1.4)),
        ("thigh.L", "hips", (0.1, 0, 0.9)), ("shin.L", "thigh.L", (0.1, 0, 0.5)), ("foot.L", "shin.L", (0.1, 0, 0.1)),
        ("thigh.R", "hips", (-0.1, 0, 0.9)), ("shin.R", "thigh.R", (-0.1, 0, 0.5)), ("foot.R", "shin.R", (-0.1, 0, 0.1))])


class WalkBackend(helpers.FakeBackend):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.requests, self.swings, self.layer_calls = [], [], []

    def solve_walk(self, request):
        self.requests.append(request)
        start = request["start_seconds"]
        times = [start, start + 0.5, start + 1.0]
        travel = request["root"] or request["pelvis"]
        movers = [travel] + ([request["pelvis"]] if request["root"] else [])
        chain = movers + [b for leg in request["legs"].values() for b in leg]
        return {"times": times, "chain": chain, "rotation_modes": {b: "QUATERNION" for b in chain},
                "deltas": [{b: [1.0, 0.0, 0.0, 0.0] for b in chain} for _t in times],
                "locations": [{b: ([0.0, -0.5 * i, 0.0] if b == travel else [0.0, 0.0, 0.0]) for b in movers}
                              for i in range(3)],
                "arms": {"left": [0.0, 0.8, 0.0], "right": [0.0, -0.8, 0.0]}, "end_seconds": times[-1],
                "plan": {"pattern": "walk", "steps": 3, "target": None},
                "report": {"max_foot_error": 0.0, "unreachable_keys": 0}}

    def solve_rotations(self, request):
        self.swings.append(request)
        chain = [b for p in request["parts"] for b in p["bones"]]
        return {"chain": chain, "rotation_modes": {b: "QUATERNION" for b in chain},
                "deltas": [{b: [1.0, 0.0, 0.0, 0.0] for b in chain} for _t in request["times"]],
                "report": {"max_error_deg": 0.0}}

    def solve_hips(self, request):
        chain = [request["pelvis"]]
        return {"chain": chain, "rotation_modes": {"hips": "QUATERNION"},
                "deltas": [{"hips": [1.0, 0.0, 0.0, 0.0]} for _t in request["times"]],
                "locations": [{"hips": [0.0, 0.0, -0.1]} for _t in request["times"]], "report": {}}

    def apply_reach_layers(self, character_id, records, fcurves):
        self.layer_calls.append(list(records))
        return []

    def sample_layered(self, character_id, bones, frames):
        return {b: [{"base": [1.0, 0.0, 0.0, 0.0], "effective": [1.0, 0.0, 0.0, 0.0]} for _f in frames] for b in bones}


class WalkContractTests(ContractCase):
    def setUp(self, with_root=True):
        self.backend = WalkBackend([rig(with_root)])
        from motionbridge_core import Engine
        self.engine = Engine(self.backend)

    def walk(self, op="w1", **payload):
        payload = dict({"distance": 2.0, "start_seconds": 1.0}, **payload)
        return self.run_cmd(self.engine, "walk", payload, character_id="R", operation_id=op)

    def test_plan_without_calibration_travels_on_the_root(self):
        data = self.assertOk(self.walk())
        req = self.backend.requests[0]
        self.assertEqual((req["root"], req["pelvis"], req["legs"]), ("root", "hips", LEGS))
        self.assertEqual((req["step_length"], req["steps_per_second"]), (0.65, 1.8))  # defaults filled in (1.19)
        self.assertEqual(req["lean_deg"], 4.0)  # schema 1.19: the walk leans a little
        reach = data["plan"]["reaches"][0]
        self.assertEqual(reach["side"], "body")
        self.assertEqual(data["walk"]["end_seconds"], 2.0)
        self.assertEqual(data["walk"]["arms"]["left"]["bone"], "upper_arm.L")

    def test_arms_swing_opposite_and_come_back(self):
        self.assertOk(self.walk(output="commit"))
        parts = self.backend.swings[0]["parts"]
        left = next(p for p in parts if p["bones"] == ["upper_arm.L"])["components"][0]
        right = next(p for p in parts if p["bones"] == ["upper_arm.R"])["components"][0]
        self.assertEqual(left["axis"], "left")
        self.assertLess(left["angles"][1], 0)  # forward = negative about the left axis
        self.assertGreater(right["angles"][1], 0)
        self.assertEqual((left["angles"][-1], right["angles"][-1]), (0.0, 0.0))
        rec = self.backend.layer_calls[-1][0]
        self.assertIn("upper_arm.L", rec["chain"])
        self.assertNotIn("upper_arm.L", rec["hold_bones"])  # the arms come back, the travel stays
        self.assertIn("root", rec["hold_bones"])
        self.assertEqual(rec["keys"][-1]["locations"]["root"], [0.0, -1.0, 0.0])

    def test_no_arm_swing(self):
        self.assertOk(self.walk(arm_swing_deg=0))
        self.assertEqual(self.backend.swings, [])

    def test_later_hips_continue_from_the_travel(self):  # schema 1.17
        self.assertOk(self.walk(output="commit"))  # held after 2.0 s (the canned solver's window is 1-2 s)
        hips = {}

        def solve_hips(request):
            hips.update(request)
            chain = [request["pelvis"]]
            return {"chain": chain, "rotation_modes": {"hips": "QUATERNION"},
                    "deltas": [{"hips": [1.0, 0.0, 0.0, 0.0]} for _t in request["times"]],
                    "locations": [{"hips": [0.0, 0.0, -0.1]} for _t in request["times"]], "report": {}}
        self.backend.solve_hips = solve_hips
        self.assertOk(self.run_cmd(self.engine, "move_hips", {"offset": {"down": 0.1}, "start_seconds": 5.0,
                                                               "duration_seconds": 1.0, "output": "commit"},
                                   character_id="R", operation_id="h"))
        self.assertIn("hips", hips["keep_layer_bones"])  # solved over the walk's hold
        resp = self.run_cmd(self.engine, "remove_animation", {"confirm": True}, character_id="R", operation_id="w1")
        self.assertCode(resp, "INVALID_PARAMETER")
        self.assertEqual(resp["error"]["details"]["reason"], "has_dependents")
        self.assertEqual(resp["error"]["details"]["dependents"], ["h"])
        self.assertOk(self.run_cmd(self.engine, "remove_animation", {"confirm": True}, character_id="R",
                                   operation_id="h"))
        self.assertOk(self.run_cmd(self.engine, "remove_animation", {"confirm": True}, character_id="R",
                                   operation_id="w1"))

    def test_hips_during_the_walk_still_conflict(self):
        self.assertOk(self.walk(output="commit"))
        resp = self.run_cmd(self.engine, "move_hips", {"offset": {"down": 0.1}, "start_seconds": 1.5,
                                                        "duration_seconds": 1.0, "output": "commit"},
                            character_id="R", operation_id="h")
        self.assertCode(resp, "CHANNEL_CONFLICT")

    def test_hips_before_the_walk_are_fine(self):
        self.assertOk(self.walk(output="commit", start_seconds=3.0))
        self.assertOk(self.run_cmd(self.engine, "move_hips", {"offset": {"down": 0.1}, "start_seconds": 0.5,
                                                               "duration_seconds": 1.0, "output": "commit"},
                                   character_id="R", operation_id="h"))

    def test_without_root_the_pelvis_travels(self):
        self.setUp(with_root=False)
        self.assertOk(self.walk())
        self.assertIsNone(self.backend.requests[0]["root"])

    def test_a_reversed_knee_is_refused(self):
        solve = self.backend.solve_walk

        def bad(request):
            out = solve(request)
            out["report"] = dict(out["report"], knee_reversed_keys=3, knee_reversed_at=[{"seconds": 1.5, "leg": "left"}])
            return out
        self.backend.solve_walk = bad
        resp = self.walk(output="commit")
        self.assertCode(resp, "SOLVER_FAILED")
        self.assertEqual(resp["error"]["details"]["reason"], "knee_reversed")
        self.assertEqual(self.backend.layer_calls, [])  # nothing written

    def test_nothing_to_do(self):
        self.assertCode(self.run_cmd(self.engine, "walk", {"start_seconds": 1.0}, character_id="R"),
                        "INVALID_PARAMETER")

    def test_target_and_turn_are_passed_through(self):
        self.assertOk(self.walk(distance=0, target={"point": [1, -3, 0]}, stop_distance=0.5, face="keep", turn_deg=30))
        req = self.backend.requests[0]
        self.assertEqual((req["target"], req["stop_distance"], req["face"], req["turn_deg"]),
                         ({"point": [1, -3, 0]}, 0.5, "keep", 30))

    def test_footfalls_are_passed_through(self):
        falls = [{"foot": "left", "at": {"forward": 0.4, "left": 0.1}}, {"foot": "right", "point": [0, -0.4, 0],
                                                                         "turn_deg": 10, "land_seconds": 2.0}]
        self.assertOk(self.run_cmd(self.engine, "walk", {"start_seconds": 1.0, "footfalls": falls},
                                   character_id="R", operation_id="f"))
        sent = self.backend.requests[0]["footfalls"]
        self.assertEqual([f.pop("contact") for f in sent], ["ankle", "ankle"])  # the schema's default (1.9)
        for f in sent:
            if "at" in f and f["at"].get("up") == 0:
                del f["at"]["up"]
        self.assertEqual(sent, falls)

    def test_footfalls_do_not_mix_with_planned_forms(self):
        resp = self.run_cmd(self.engine, "walk", {"start_seconds": 1.0, "distance": 1.0,
                                                  "footfalls": [{"foot": "left", "at": {"forward": 0.4}}]},
                            character_id="R")
        self.assertCode(resp, "INVALID_PARAMETER")
        self.assertEqual(resp["error"]["details"]["field"], "payload.distance")

    def test_a_footfall_needs_a_place(self):
        resp = self.run_cmd(self.engine, "walk", {"start_seconds": 1.0, "footfalls": [{"foot": "left"}]},
                            character_id="R")
        self.assertIn(resp["error"]["code"], ("INVALID_SCHEMA", "INVALID_PARAMETER"))

    # ground and contact (schema 1.9)
    def test_ground_and_contact_are_passed_through(self):
        falls = [{"foot": "left", "at": {"forward": 0.4, "left": 0.1, "up": 0.2}, "contact": "ball"}]
        self.assertOk(self.run_cmd(self.engine, "walk", {"start_seconds": 1.0, "footfalls": falls, "ground": "given"},
                                   character_id="R", operation_id="g"))
        req = self.backend.requests[0]
        self.assertEqual((req["ground"], req["footfalls"][0]["contact"], req["footfalls"][0]["at"]["up"]),
                         ("given", "ball", 0.2))
        self.assertOk(self.walk(op="s", ground="surface", ground_objects=["Floor", "Stairs"]))
        req = self.backend.requests[1]
        self.assertEqual((req["ground"], req["ground_objects"]), ("surface", ["Floor", "Stairs"]))
        self.assertOk(self.walk(op="f"))
        self.assertEqual(self.backend.requests[2]["ground"], "flat")

    def test_ground_combinations_are_checked(self):
        cases = [({"distance": 1.0, "ground": "given"}, "payload.ground"),
                 ({"distance": 1.0, "ground": "surface"}, "payload.ground_objects"),
                 ({"distance": 1.0, "ground_objects": ["Floor"]}, "payload.ground"),
                 ({"footfalls": [{"foot": "left", "at": {"forward": 0.4, "up": 0.2}}]}, "payload.footfalls[0].at.up"),
                 ({"footfalls": [{"foot": "left", "at": {"forward": 0.4, "up": 0.2}}], "ground": "surface",
                   "ground_objects": ["Floor"]}, "payload.footfalls[0].at.up")]
        for payload, field in cases:
            resp = self.run_cmd(self.engine, "walk", dict({"start_seconds": 1.0}, **payload), character_id="R")
            self.assertCode(resp, "INVALID_PARAMETER")
            self.assertEqual(resp["error"]["details"]["field"], field, payload)
        self.assertEqual(self.backend.requests, [])

    def test_an_unreachable_foot_is_refused(self):
        solve = self.backend.solve_walk

        def far(request):
            out = solve(request)
            out["report"] = dict(out["report"], unreachable_keys=2)
            return out
        self.backend.solve_walk = far
        resp = self.walk(output="commit")
        self.assertCode(resp, "SOLVER_FAILED")
        self.assertEqual(resp["error"]["details"]["reason"], "leg_out_of_reach")
        self.assertEqual(self.backend.layer_calls, [])


    # run (schema 1.11)
    def test_run_sends_the_flight_and_bends_the_elbows(self):
        data = self.assertOk(self.run_cmd(self.engine, "run", {"start_seconds": 1.0, "distance": 3.0, "lean_deg": 10},
                                          character_id="R", operation_id="r1"))
        req = self.backend.requests[0]
        self.assertEqual(req["gait"], "run")
        self.assertAlmostEqual(req["swing_fraction"], 1.6)  # contact 0.4: each foot in the air 1.6 steps
        self.assertEqual((req["run"]["lean_deg"], req["run"]["contact_fraction"]), (10, 0.4))
        self.assertAlmostEqual(req["run"]["gravity_per_leg"], 9.81 / 0.85)
        self.assertEqual((req["steps_per_second"], req["step_length"]), (2.8, 1.4))
        self.assertIn("run", data)
        bent = [p for sw in self.backend.swings for p in sw["parts"] if p["bones"][0].startswith("forearm")]
        self.assertEqual(len(bent), 2)
        self.assertLess(min(bent[0]["components"][0]["angles"]), -10)

    def test_run_ramps_by_default(self):
        self.assertOk(self.run_cmd(self.engine, "run", {"start_seconds": 1.0, "distance": 3.0},
                                   character_id="R", operation_id="r2"))
        self.assertEqual(self.backend.requests[0]["run"]["ramp_steps"], 2)
        self.assertOk(self.run_cmd(self.engine, "run", {"start_seconds": 5.0, "distance": 3.0, "ramp_steps": 0},
                                   character_id="R", operation_id="r3"))
        self.assertEqual(self.backend.requests[1]["run"]["ramp_steps"], 0)

    # jump (schema 1.12)
    def test_jump_sends_the_jump_and_swings_the_arms(self):
        data = self.assertOk(self.run_cmd(self.engine, "jump", {"start_seconds": 1.0, "distance": 1.0, "height": 0.3},
                                          character_id="R", operation_id="j1"))
        req = self.backend.requests[0]
        self.assertEqual(req["gait"], "jump")
        self.assertEqual((req["jump"]["height"], req["jump"]["crouch_depth"], req["jump"]["load_seconds"]),
                         (0.3, 0.15, 0.4))
        self.assertAlmostEqual(req["jump"]["gravity_per_leg"], 9.81 / 0.85)
        self.assertIn("jump", data)
        self.assertEqual(len([p for sw in self.backend.swings for p in sw["parts"]]), 2)  # both arms, no elbow bend

    def test_running_jump_sends_the_run_up(self):
        self.assertOk(self.run_cmd(self.engine, "jump", {"start_seconds": 1.0, "distance": 1.5, "run_up_steps": 4},
                                   character_id="R", operation_id="j3"))
        req = self.backend.requests[0]
        self.assertEqual((req["jump"]["run_up_steps"], req["steps_per_second"]), (4, 2.8))
        resp = self.run_cmd(self.engine, "jump", {"start_seconds": 1.0, "run_up_steps": 4}, character_id="R",
                            operation_id="j4")
        self.assertCode(resp, "INVALID_PARAMETER")

    def test_jump_sends_the_curve_and_the_landing_foot(self):
        self.assertOk(self.run_cmd(self.engine, "jump", {"start_seconds": 1.0, "distance": 1.5, "run_up_steps": 5,
                                                          "run_up_direction_deg": -45, "land_on": "left"},
                                   character_id="R", operation_id="j5"))
        req = self.backend.requests[0]
        self.assertEqual((req["jump"]["run_up_direction_deg"], req["jump"]["land_on"]), (-45.0, "left"))
        self.assertEqual(req["jump"]["take_off"], "auto")
        self.assertOk(self.run_cmd(self.engine, "jump", {"start_seconds": 9.0, "take_off": "left"},
                                   character_id="R", operation_id="j6"))
        self.assertEqual(self.backend.requests[1]["jump"]["take_off"], "left")
        self.assertOk(self.run_cmd(self.engine, "jump", {"start_seconds": 15.0, "distance": 1.0, "run_up_steps": 4,
                                                          "take_off": "both", "gather_seconds": 0.2,
                                                          "gather_stance_seconds": 0.25, "gather_keep": 0.7},
                                   character_id="R", operation_id="j7"))
        jr = self.backend.requests[2]["jump"]
        self.assertEqual((jr["gather_seconds"], jr["gather_stance_seconds"], jr["gather_keep"]), (0.2, 0.25, 0.7))

    def test_jump_straight_up_needs_no_distance(self):
        self.assertOk(self.run_cmd(self.engine, "jump", {"start_seconds": 1.0}, character_id="R", operation_id="j2"))
        self.assertEqual(self.backend.requests[0].get("distance", 0), 0)

    def test_walk_is_still_a_walk(self):
        self.assertOk(self.walk(op="w9"))
        self.assertEqual(self.backend.requests[0]["gait"], "walk")
        self.assertNotIn("run", self.backend.requests[0])

if __name__ == "__main__":
    unittest.main()
