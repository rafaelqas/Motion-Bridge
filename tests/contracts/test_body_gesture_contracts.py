"""move_torso / body_gesture (schema 1.6) contract with a canned host solver."""

import unittest

import _paths  # noqa: F401
import helpers
from motionbridge_core.bodygest import gesture_angles
from test_engine_contracts import ContractCase


class BodyBackend(helpers.FakeBackend):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.requests, self.layer_calls = [], []

    def solve_rotations(self, request):
        self.requests.append(request)
        chain = [b for p in request["parts"] for b in p["bones"]]
        return {"chain": chain, "rotation_modes": {b: "QUATERNION" for b in chain},
                "deltas": [{b: [1.0, 0.0, 0.0, 0.0] for b in chain} for _t in request["times"]],
                "report": {"max_error_deg": 0.0}}

    def solve_wave(self, request):
        self.requests.append(request)
        chain = ["upper_arm.R", "forearm.R", "hand.R"]
        return {"chain": chain, "rotation_modes": {b: "QUATERNION" for b in chain},
                "deltas": [{b: [0.9659258, 0.258819, 0.0, 0.0] for b in chain} for _t in request["times"]],
                "report": {"max_hand_error_deg": 0.1}}

    def apply_reach_layers(self, character_id, records, fcurves):
        self.layer_calls.append(list(records))
        return []


class BodyGestureContractTests(ContractCase):
    def setUp(self):
        self.backend = BodyBackend([helpers.fixture_rig("a")])
        from motionbridge_core import Engine
        self.engine = Engine(self.backend)

    def run_op(self, op, payload, op_id="x"):
        return self.run_cmd(self.engine, op, dict({"start_seconds": 1.0, "duration_seconds": 2.0}, **payload),
                            character_id="RigA", operation_id=op_id)

    def test_torso_axes_and_signs(self):
        self.assertOk(self.run_op("move_torso", {"bend_deg": 30, "side_deg": 10, "twist_deg": -20}))
        part = self.backend.requests[0]["parts"][0]
        self.assertEqual(part["bones"], ["spine", "chest"])
        comps = {c["axis"]: max(c["angles"], key=abs) for c in part["components"]}
        self.assertEqual(comps, {"left": 30.0, "forward": -10.0, "up": -20.0})  # left side bend = negative about forward

    def test_torso_is_clamped_to_the_spine_limits(self):
        resp = self.run_op("move_torso", {"bend_deg": 120})
        data = self.assertOk(resp)
        self.assertEqual(data["torso"]["report"]["applied_deg"]["bend"], 50.0)  # 2 bones x 25
        self.assertIn("MOTION_LIMITED", [w["code"] for w in resp["warnings"]])

    def test_nod_shake_tilt_chains_and_axes(self):
        for gesture, axis in (("nod", "left"), ("shake", "up"), ("tilt", "forward")):
            self.assertOk(self.run_op("body_gesture", {"gesture": gesture}, op_id=gesture))
            part = self.backend.requests[-1]["parts"][0]
            self.assertEqual(part["bones"], ["neck", "head"])
            self.assertEqual(part["components"][0]["axis"], axis)
        nod = gesture_angles("nod", [i / 10 for i in range(21)], 0.0, 2.0, 18.0, 2, 0.25)
        self.assertTrue(all(a >= 0 for a in nod))  # a nod only goes down
        self.assertEqual((nod[0], nod[-1]), (0.0, 0.0))

    def test_shrug_turns_both_clavicles_opposite_ways(self):
        self.assertOk(self.run_op("body_gesture", {"gesture": "shrug"}))
        parts = self.backend.requests[-1]["parts"]
        self.assertEqual([p["bones"] for p in parts], [["shoulder.L"], ["shoulder.R"]])
        peak_l = max(parts[0]["components"][0]["angles"], key=abs)
        peak_r = max(parts[1]["components"][0]["angles"], key=abs)
        self.assertGreater(peak_l, 0)
        self.assertLess(peak_r, 0)

    def test_wave_needs_calibration_and_hands_fingers_back(self):
        self.assertCode(self.run_op("body_gesture", {"gesture": "wave"}), "RIG_NOT_CALIBRATED")
        self.assertOk(self.run_cmd(self.engine, "calibrate_rig", {}, character_id="RigA"))
        data = self.assertOk(self.run_op("body_gesture", {"gesture": "wave", "output": "commit"}, op_id="wave"))
        self.assertEqual([c["params"]["phase"] for c in data["plan"]["clips"]], ["open", "release"])
        rec = self.backend.layer_calls[-1][0]
        self.assertEqual((rec["side"], rec["kind"]), ("right", "gesture"))
        self.assertEqual(rec["keys"][0]["bones"]["hand.R"], [1.0, 0.0, 0.0, 0.0])  # eased in from the animation

    def test_head_gesture_and_look_conflict(self):
        self.assertOk(self.run_op("body_gesture", {"gesture": "nod", "output": "commit"}, op_id="nod"))
        self.backend.solve_look = lambda req: {"rotation_modes": {b: "QUATERNION" for b in req["neck"] + [req["head"]]},
                                               "deltas": [{} for _ in req["times"]], "report": {}}
        resp = self.run_cmd(self.engine, "look_at", {"target": {"point": [0, -5, 1]}, "start_seconds": 1.5,
                                                     "duration_seconds": 1.0, "output": "commit"},
                            character_id="RigA", operation_id="look")
        self.assertCode(resp, "CHANNEL_CONFLICT")


if __name__ == "__main__":
    unittest.main()
