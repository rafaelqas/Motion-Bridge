"""move_arm (schema 1.10) contract with a canned host solver."""

import unittest

import _paths  # noqa: F401
import helpers
from test_aim_contracts import AimBackend, CHAIN, TURN
from test_engine_contracts import ContractCase


class ArmBackend(AimBackend):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.arm_requests = []

    def solve_arm_pose(self, request):
        self.arm_requests.append(request)
        return {"chain": CHAIN, "rotation_modes": {b: "QUATERNION" for b in CHAIN},
                "deltas": [{b: TURN for b in CHAIN} for _t in request["times"]],
                "report": {"max_wrist_error": 0.0, "max_step_deg_per_frame": 5.0}}


class ArmContractTests(ContractCase):
    def setUp(self):
        self.backend = ArmBackend([helpers.fixture_rig("a")])
        from motionbridge_core import Engine
        self.engine = Engine(self.backend)

    def calibrate(self):
        self.assertOk(self.run_cmd(self.engine, "calibrate_rig", {}, character_id="RigA"))

    def arm(self, op="a1", **payload):
        payload = dict({"side": "right", "keys": [{"seconds": 1.0, "hand": {"out": 0.9, "up": 0.1}},
                                                   {"seconds": 1.6, "hand": {"forward": 0.5, "up": 0.6}, "palm": "up",
                                                    "elbow": "out"}]}, **payload)
        return self.run_cmd(self.engine, "move_arm", payload, character_id="RigA", operation_id=op)

    def test_needs_the_hand_calibrated(self):
        self.assertCode(self.arm(), "RIG_NOT_CALIBRATED")

    def test_request_window_and_layer(self):
        self.calibrate()
        data = self.assertOk(self.arm())
        req = self.backend.arm_requests[0]
        self.assertEqual((req["side"], req["hand_bone"]), ("right", "hand.R"))
        self.assertEqual(req["finger_bases"][0], "index_01.R")
        self.assertIsNotNone(req["palm_normal"])
        self.assertEqual([k["palm"] for k in req["keys"]], ["neutral", "up"])
        self.assertIn(1.0, req["times"])
        self.assertIn(1.6, req["times"])
        self.assertAlmostEqual(req["times"][0], 0.7)  # blends in 0.3 s before the first key
        self.assertAlmostEqual(req["times"][-1], 2.0)  # and back 0.4 s after the last
        self.assertEqual(req["after"], "return")
        info = data["move_arm"]
        self.assertEqual((info["keys"], info["after"], info["full_seconds"]), (2, "return", [1.0, 1.6]))
        reach = data["plan"]["reaches"][0]
        self.assertEqual((reach["side"], reach["object"], reach["arm_mode"]), ("right", "move_arm", "layer"))

    def test_hold_keeps_the_last_pose(self):
        self.calibrate()
        data = self.assertOk(self.arm(after="hold", output="commit"))
        req = self.backend.arm_requests[0]
        self.assertAlmostEqual(req["times"][-1], 1.6)
        self.assertEqual(req["after"], "hold")
        self.assertEqual(data["move_arm"]["after"], "hold")
        self.assertTrue(self.backend.layer_calls)

    def test_bad_keys_never_reach_the_host(self):
        self.calibrate()
        resp = self.arm(keys=[{"seconds": 2.0, "hand": {"up": -0.9}}, {"seconds": 1.0, "hand": {"up": 0.9}}])
        self.assertCode(resp, "INVALID_PARAMETER")
        self.assertEqual(resp["error"]["details"]["reason"], "not_in_order")
        resp = self.arm(keys=[{"seconds": 1.0}])
        self.assertIn(resp["error"]["code"], ("INVALID_SCHEMA", "INVALID_PARAMETER"))
        resp = self.arm(keys=[{"seconds": 1.0, "hand": {"up": 1.5}}])
        self.assertCode(resp, "INVALID_PARAMETER")  # a range error from the schema, with its path
        self.assertEqual(resp["error"]["details"]["issues"][0]["path"], "$.payload.keys[0].hand.up")
        self.assertEqual(self.backend.arm_requests, [])

    def test_a_later_arm_move_conflicts_with_a_point(self):
        self.calibrate()
        self.assertOk(self.run_cmd(self.engine, "point_at", {"side": "right", "target": {"object": "T"},
                                                             "start_seconds": 1.0, "duration_seconds": 2.0,
                                                             "output": "commit"}, character_id="RigA", operation_id="p"))
        self.assertCode(self.arm(op="a2", output="commit"), "CHANNEL_CONFLICT")
        self.assertOk(self.arm(op="a3", output="commit", keys=[{"seconds": 4.0, "hand": {"out": 0.9}}]))

    def test_listed_in_capabilities(self):
        caps = self.assertOk(self.run_cmd(self.engine, "get_capabilities", {}))
        self.assertIn("move_arm", caps["operations"]["available"] if isinstance(caps["operations"], dict) else caps["operations"])


if __name__ == "__main__":
    unittest.main()
