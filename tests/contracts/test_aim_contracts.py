"""point_at / touch (schema 1.4) contract with a canned host solver."""

import unittest

import _paths  # noqa: F401
import helpers
from test_engine_contracts import ContractCase

CHAIN = ["upper_arm.R", "forearm.R", "hand.R"]
TURN = [0.9659258, 0.0, 0.258819, 0.0]  # 30 degrees about Y


class AimBackend(helpers.FakeBackend):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.requests, self.layer_calls = [], []

    def solve_arm_aim(self, request):
        self.requests.append(request)
        report = {"unreachable_keys": 0, "max_gap": 0.0}
        report.update({"max_aim_error_deg": 0.4} if request["mode"] == "point" else
                      {"touching": True, "contact_distance": 0.001, "penetration": 0.0})
        return {"chain": CHAIN, "rotation_modes": {b: "QUATERNION" for b in CHAIN},
                "deltas": [{b: TURN for b in CHAIN} for _t in request["times"]], "target_label": "T", "report": report}

    def apply_reach_layers(self, character_id, records, fcurves):
        self.layer_calls.append((list(records), list(fcurves)))
        return []

    def sample_layered(self, character_id, bones, frames):
        records = self.layer_calls[-1][0] if self.layer_calls else []
        tm = self.time_map()
        out = {}
        for rec in records:
            by_frame = {round(tm.frame(k["seconds"]), 6): k for k in rec["keys"]}
            for bone in bones:
                if bone in rec["chain"]:
                    out[bone] = [{"base": [1.0, 0.0, 0.0, 0.0], "effective": by_frame[round(f, 6)]["bones"][bone]}
                                 for f in frames]
        return out


class AimContractTests(ContractCase):
    def setUp(self):
        self.backend = AimBackend([helpers.fixture_rig("a")])
        from motionbridge_core import Engine
        self.engine = Engine(self.backend)

    def calibrate(self):
        self.assertOk(self.run_cmd(self.engine, "calibrate_rig", {}, character_id="RigA"))

    def point(self, output="plan", op="p1", **extra):
        payload = {"side": "right", "target": {"object": "T"}, "start_seconds": 1.0, "duration_seconds": 2.0,
                   "output": output}
        payload.update(extra)
        return self.run_cmd(self.engine, "point_at", payload, character_id="RigA", operation_id=op)

    def test_needs_the_hand_calibrated(self):
        self.assertCode(self.point(), "RIG_NOT_CALIBRATED")

    def test_point_plan_has_gesture_in_and_release_back(self):
        self.calibrate()
        data = self.assertOk(self.point())
        clips = data["plan"]["clips"]
        self.assertEqual([c["params"]["phase"] for c in clips], ["aim", "release"])
        aim, release = clips
        self.assertEqual((aim["gesture"], aim["start_seconds"], aim["duration_seconds"]), ("point", 1.0, 0.4))
        self.assertAlmostEqual(release["start_seconds"], 2.6)
        self.assertEqual(release["target"]["index"], 0.0)  # back to the open hand that was there before
        reach = data["plan"]["reaches"][0]
        self.assertEqual((reach["side"], reach["arm_mode"]), ("right", "layer"))
        req = self.backend.requests[0]
        self.assertEqual(req["finger_bones"], ["index_01.R", "index_02.R", "index_03.R"])
        self.assertEqual(req["full_seconds"], [1.4, 2.6])

    def test_release_restores_a_previous_fist(self):
        self.calibrate()
        self.assertOk(self.run_cmd(self.engine, "animate_gesture", {"gesture": "fist", "side": "right", "start_seconds": 0.0,
                                                                    "duration_seconds": 0.5, "output": "commit"},
                                   character_id="RigA", operation_id="fist"))
        data = self.assertOk(self.point())
        release = data["plan"]["clips"][-1]
        self.assertGreater(release["target"]["middle"], 0.5)

    def test_keep_hand_pose_animates_no_fingers(self):
        self.calibrate()
        data = self.assertOk(self.point(hand_pose="keep"))
        self.assertEqual(data["plan"]["clips"], [])

    def test_commit_validate_remove_and_conflict_with_a_grasp_window(self):
        self.calibrate()
        self.assertTrue(self.assertOk(self.point("commit"))["commit"]["written"])
        report = self.assertOk(self.run_cmd(self.engine, "validate_animation", {"committed": True}, character_id="RigA"))
        self.assertTrue(report["arm"]["passed"], report["arm"])
        self.assertCode(self.point("commit", op="p2", start_seconds=2.0), "CHANNEL_CONFLICT")
        self.assertOk(self.run_cmd(self.engine, "remove_animation", {"confirm": True}, character_id="RigA", operation_id="p1"))
        self.assertEqual(self.backend.layer_calls[-1][0], [])

    def test_touch_window_from_touch_time(self):
        self.calibrate()
        data = self.assertOk(self.run_cmd(self.engine, "touch", {"side": "right", "target": {"object": "RigA", "bone": "chest"},
                                                                 "touch_seconds": 1.5, "output": "plan"},
                                          character_id="RigA", operation_id="t1"))
        touch = data["touch"]
        self.assertEqual(touch["window_seconds"], [0.9, 2.5])
        self.assertEqual(touch["full_seconds"], [1.5, 1.9])
        self.assertTrue(touch["report"]["touching"])
        req = self.backend.requests[-1]
        self.assertEqual((req["mode"], req["touch_seconds"]), ("touch", 1.5))

    def test_touch_rejects_the_camera(self):
        self.calibrate()
        resp = self.run_cmd(self.engine, "touch", {"side": "right", "target": {"camera": True}, "touch_seconds": 1.0},
                            character_id="RigA", operation_id="t2")
        self.assertIn(resp["error"]["code"], ("INVALID_SCHEMA", "INVALID_PARAMETER"))


if __name__ == "__main__":
    unittest.main()
