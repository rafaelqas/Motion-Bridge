"""move_hips (schema 1.5) contract with a canned host solver: pelvis translation layer + leg deltas."""

import unittest

import _paths  # noqa: F401
import helpers
from motionbridge_core.grasp import reach_fcurves, reach_values_at
from motionbridge_core.curves import TimeMap
from motionbridge_core.models import RigData
from test_engine_contracts import ContractCase

LEGS = {"left": ["thigh.L", "shin.L", "foot.L"], "right": ["thigh.R", "shin.R", "foot.R"]}


def rig_with_legs():
    return helpers.rig_from_names([("hips", None, (0, 0, 1)), ("spine", "hips", (0, 0, 1.1)),
                           ("thigh.L", "hips", (0.1, 0, 0.9)), ("shin.L", "thigh.L", (0.1, 0, 0.5)), ("foot.L", "shin.L", (0.1, 0, 0.1)),
                           ("thigh.R", "hips", (-0.1, 0, 0.9)), ("shin.R", "thigh.R", (-0.1, 0, 0.5)), ("foot.R", "shin.R", (-0.1, 0, 0.1))])


class HipsBackend(helpers.FakeBackend):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.requests, self.layer_calls = [], []

    def solve_hips(self, request):
        self.requests.append(request)
        chain = [request["pelvis"]] + [b for leg in request["legs"].values() for b in leg]
        return {"chain": chain, "rotation_modes": {b: "QUATERNION" for b in chain},
                "deltas": [{b: [1.0, 0.0, 0.0, 0.0] for b in chain} for _t in request["times"]],
                "locations": [{request["pelvis"]: [0.0, -0.2 * w, 0.0]} for w in request["weights"]],
                "report": {"legs_mode": {"left": "solved", "right": "solved"}, "max_foot_drift": 0.0, "stretched_keys": 0}}

    def apply_reach_layers(self, character_id, records, fcurves):
        self.layer_calls.append((list(records), list(fcurves)))
        return []

    def sample_layered(self, character_id, bones, frames):
        return {b: [{"base": [1.0, 0.0, 0.0, 0.0], "effective": [1.0, 0.0, 0.0, 0.0]} for _f in frames] for b in bones}


class HipsContractTests(ContractCase):
    def setUp(self):
        self.backend = HipsBackend([rig_with_legs()])
        from motionbridge_core import Engine
        self.engine = Engine(self.backend)

    def hips(self, output="plan", op="h1", **extra):
        payload = {"offset": {"down": 0.2}, "start_seconds": 1.0, "duration_seconds": 2.0, "output": output}
        payload.update(extra)
        return self.run_cmd(self.engine, "move_hips", payload, character_id="R", operation_id=op)

    def test_plan_without_calibration_finds_pelvis_and_legs(self):
        data = self.assertOk(self.hips())
        req = self.backend.requests[0]
        self.assertEqual((req["pelvis"], req["legs"]), ("hips", LEGS))
        self.assertEqual(req["offset"], {"down": 0.2, "forward": 0.0, "side": 0.0})
        reach = data["plan"]["reaches"][0]
        self.assertEqual((reach["side"], reach["arm_mode"]), ("body", "layer"))

    def test_commit_writes_pelvis_location_curves(self):
        self.assertTrue(self.assertOk(self.hips("commit"))["commit"]["written"])
        records, curves = self.backend.layer_calls[-1]
        paths = {c.data_path for c in curves}
        self.assertIn('pose.bones["hips"].location', paths)
        loc_y = next(c for c in curves if c.data_path == 'pose.bones["hips"].location' and c.index == 1)
        self.assertEqual(loc_y.keys[0].value, 0.0)  # eased in from zero...
        self.assertEqual(loc_y.keys[-1].value, 0.0)  # ...and back
        self.assertAlmostEqual(min(k.value for k in loc_y.keys), -0.2)
        self.assertOk(self.run_cmd(self.engine, "remove_animation", {"confirm": True}, character_id="R", operation_id="h1"))

    def test_overlapping_moves_conflict(self):
        self.assertOk(self.hips("commit"))
        self.assertCode(self.hips("commit", op="h2", start_seconds=2.0), "CHANNEL_CONFLICT")

    def test_preview_moves_the_pelvis_location(self):
        self.assertOk(self.hips("preview"))
        self.assertAlmostEqual(self.backend.pose["R"]["hips"]["location"][1], -0.2, places=5)
        self.assertOk(self.run_cmd(self.engine, "cancel_preview", {"all": True}))
        self.assertEqual(self.backend.pose["R"]["hips"]["location"], [0.0, 0.0, 0.0])


class LocationLayerTests(unittest.TestCase):
    def test_values_compose_location_with_the_base_rotation(self):
        rec = {"operation_id": "x", "side": "body", "chain": ["hips"], "rotation_modes": {"hips": "QUATERNION"},
               "arm_mode": "layer", "keys": [{"seconds": 0.0, "bones": {"hips": [1, 0, 0, 0]}, "locations": {"hips": [0, 0, 0]}},
                                             {"seconds": 1.0, "bones": {"hips": [1, 0, 0, 0]}, "locations": {"hips": [1, 0, 0]}}]}
        base_pose = {"hips": {"rotation_mode": "QUATERNION", "rotation_quaternion": [0.7071068, 0, 0, 0.7071068],
                              "location": [5.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0]}}
        values = reach_values_at([rec], 1.0, {"hips": [0.7071068, 0, 0, 0.7071068]}, base_pose)
        loc = next(v for v in values if v.rotation_mode == "LOCATION")
        self.assertAlmostEqual(loc.values[0], 5.0, places=5)  # the base turns the local +X delta into +Y
        self.assertAlmostEqual(loc.values[1], 1.0, places=5)
        curves = reach_fcurves([rec], TimeMap(24.0, 1.0, 1.0))
        self.assertEqual(sum(1 for c in curves if c.data_path.endswith(".location")), 3)


if __name__ == "__main__":
    unittest.main()
