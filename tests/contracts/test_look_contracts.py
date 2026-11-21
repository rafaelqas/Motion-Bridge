"""look_at (schema 1.3) contract: engine bookkeeping with a canned host solver.

No hand calibration is needed; the look is a layer record (kind "look") with identity at both ends, committed
through apply_reach_layers, validated, previewed and removed like a grasp's arm layer.
"""

import unittest

import _paths  # noqa: F401
import helpers
from test_engine_contracts import ContractCase

TURN = [0.9848078, 0.0, 0.0, 0.1736482]  # 20 degrees about Z


class LookBackend(helpers.FakeBackend):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.requests = []
        self.layer_calls = []

    def solve_look(self, request):
        self.requests.append(request)
        chain = request["neck"] + [request["head"]] + request["eyes"]
        return {"rotation_modes": {b: "QUATERNION" for b in chain},
                "deltas": [{b: TURN for b in chain} for _t in request["times"]],
                "target_label": "Hat", "report": {"max_aim_error_deg": 0.2, "clamped_keys": 0}}

    def apply_reach_layers(self, character_id, records, fcurves):
        self.layer_calls.append((list(records), list(fcurves)))
        return [{"type": "constraint", "name": f"{b}:MB_reach", "owned": True} for r in records for b in r["chain"]]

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


class LookContractTests(ContractCase):
    def setUp(self):
        self.backend = LookBackend([helpers.fixture_rig("a")])
        from motionbridge_core import Engine
        self.engine = Engine(self.backend)

    def look(self, output="plan", op="l1", **extra):
        payload = {"target": {"object": "Hat"}, "start_seconds": 1.0, "duration_seconds": 2.0, "output": output}
        payload.update(extra)
        return self.run_cmd(self.engine, "look_at", payload, character_id="RigA", operation_id=op)

    def test_plan_without_hand_calibration(self):
        data = self.assertOk(self.look())
        look = data["look"]
        self.assertEqual(look["chain"], ["neck", "head"])
        self.assertEqual(look["window_seconds"], [1.0, 3.0])
        reach = data["plan"]["reaches"][0]
        self.assertEqual((reach["arm_mode"], reach["side"]), ("layer", "head"))
        req = self.backend.requests[0]
        self.assertEqual(req["times"][0], 1.0)
        self.assertEqual(req["times"][-1], 3.0)
        self.assertEqual(req["limits_deg"], {"neck": 30.0, "head": 45.0, "eyes": 30.0})

    def test_commit_validate_and_remove(self):
        data = self.assertOk(self.look("commit"))
        self.assertTrue(data["commit"]["written"])
        records, curves = self.backend.layer_calls[-1]
        self.assertEqual(records[0]["kind"], "look")
        self.assertTrue(any(c.data_path.startswith('pose.bones["head"]') for c in curves))
        report = self.assertOk(self.run_cmd(self.engine, "validate_animation", {"committed": True}, character_id="RigA"))
        self.assertTrue(report["passed"], report)
        self.assertTrue(report["arm"]["passed"], report["arm"])
        info = self.assertOk(self.run_cmd(self.engine, "inspect_animation", {}, character_id="RigA"))
        self.assertEqual(info["reaches"][0]["operation_id"], "l1")
        self.assertOk(self.run_cmd(self.engine, "remove_animation", {"confirm": True}, character_id="RigA", operation_id="l1"))
        self.assertEqual(self.backend.layer_calls[-1], ([], []))

    def test_two_overlapping_looks_conflict(self):
        self.assertOk(self.look("commit"))
        self.assertCode(self.look("commit", op="l2", start_seconds=2.0), "CHANNEL_CONFLICT")
        self.assertOk(self.look("commit", op="l3", start_seconds=3.5))

    def test_preview_composes_over_the_pose(self):
        from motionbridge_core import mathutil as mu
        self.assertOk(self.look("preview"))
        got = self.backend.pose["RigA"]["head"]["rotation_quaternion"]
        self.assertLess(mu.q_angle(got, TURN), 1e-5)  # rest pose @ full delta at the first full-strength moment
        self.assertOk(self.run_cmd(self.engine, "cancel_preview", {"all": True}))

    def test_limits_and_options_reach_the_solver(self):
        self.assertOk(self.look(limits_deg={"head": 60}, use_eyes=False, sample_step_frames=4, head_share=0.8))
        req = self.backend.requests[-1]
        self.assertEqual(req["limits_deg"]["head"], 60.0)
        self.assertEqual(req["head_share"], 0.8)
        self.assertEqual(req["eyes"], [])

    def test_target_shapes_are_validated(self):
        for target in ({}, {"camera": False}, {"object": "Hat", "colour": "red"}):
            resp = self.look(target=target)
            self.assertEqual(resp["status"], "error")
            self.assertIn(resp["error"]["code"], ("INVALID_SCHEMA", "INVALID_PARAMETER"))


if __name__ == "__main__":
    unittest.main()
