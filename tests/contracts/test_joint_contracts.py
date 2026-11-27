"""pose_joints / read_joints (schema 1.19) contract with a canned host solver."""

import unittest

import _paths  # noqa: F401
import helpers
from motionbridge_core import joints as jnt
from test_engine_contracts import ContractCase
from test_walk_contracts import rig


CID = None  # set from the fixture


class JointBackend(helpers.FakeBackend):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.requests, self.reads, self.layer_calls = [], [], []
        self.problems = []  # what the host refuses next (cleared once a fix moves the key)

    def solve_joints(self, request):
        self.requests.append(request)
        chain = [b for j in request["joints"] for b in j["bones"]]
        problems = [p for p in self.problems if p.get("_while", lambda r: True)(request)]
        return {"chain": chain, "rotation_modes": {b: "QUATERNION" for b in chain},
                "deltas": [{b: [1.0, 0.0, 0.0, 0.0] for b in chain} for _t in request["times"]],
                "locations": [{} for _t in request["times"]], "located": [], "report": {"max_error_deg": 0.0},
                "problems": [{k: v for k, v in p.items() if k != "_while"} for p in problems]}

    def read_joints(self, request):
        self.reads.append(request)
        return {"keys": [{"seconds": t, "joints": {j["name"]: {a: 0.0 for a in jnt.joint_axes(j)} for j in request["joints"]}}
                         for t in request["times"]], "leg_length": 1.0, "legs_mode": {}}

    def apply_reach_layers(self, character_id, records, fcurves):
        self.layer_calls.append(list(records))
        return []


class JointContractTests(ContractCase):
    def setUp(self):
        self.backend = JointBackend([rig()])
        from motionbridge_core import Engine
        self.engine = Engine(self.backend)
        global CID
        CID = self.backend.list_characters()[0]["character_id"]

    def run_op(self, op, payload, op_id="x"):
        return self.run_cmd(self.engine, op, payload, character_id=CID, operation_id=op_id)

    def test_the_rig_reads_as_sliders(self):
        data = self.assertOk(self.run_op("read_joints", {"times": [0.0, 1.0]}))
        joints = data["read_joints"]["joints"]
        for name in ("pelvis", "spine", "neck", "head", "upper_arm_left", "forearm_right", "thigh_left", "shin_right",
                     "foot_left"):
            self.assertIn(name, joints)
        self.assertEqual(joints["shin_left"]["axes"], ["bend"])
        self.assertEqual(joints["forearm_left"]["limits"]["bend"], [0.0, 150.0])
        self.assertEqual(len(data["read_joints"]["keys"]), 2)

    def test_keys_become_values_per_sample_eased_in_and_held(self):
        data = self.assertOk(self.run_op("pose_joints", {"keys": [
            {"seconds": 1.0, "joints": {"upper_arm_left": {"out": 10}}},
            {"seconds": 2.0, "joints": {"upper_arm_left": {"out": 30}, "forearm_left": {"bend": 40}}}],
            "in_seconds": 0.5}))
        req = self.backend.requests[-1]
        self.assertEqual([j["name"] for j in req["joints"]], ["upper_arm_left", "forearm_left"])
        times, values, weights = req["times"], req["values"], req["weights"]
        self.assertAlmostEqual(times[0], 0.5)
        self.assertEqual(weights[0], 0.0)
        self.assertEqual(weights[-1], 1.0)
        at = {round(t, 4): v for t, v in zip(times, values)}
        self.assertEqual(at[1.0]["upper_arm_left"]["out"], 10.0)
        self.assertEqual(at[2.0]["upper_arm_left"]["out"], 30.0)
        mids = [v["upper_arm_left"]["out"] for t, v in zip(times, values) if 1.0 < t < 2.0]
        self.assertTrue(all(10.0 <= m <= 30.0 for m in mids))  # no overshoot between keys
        self.assertEqual(data["pose_joints"]["after"], "hold")

    def test_an_unknown_joint_or_axis_is_refused(self):
        self.assertCode(self.run_op("pose_joints", {"keys": [{"seconds": 1.0, "joints": {"tail": {"out": 1}}}]}),
                        "INVALID_PARAMETER")
        resp = self.run_op("pose_joints", {"keys": [{"seconds": 1.0, "joints": {"shin_left": {"out": 1}}}]})
        self.assertCode(resp, "INVALID_PARAMETER")
        self.assertIn("bend", resp["error"]["message"])

    def test_past_a_limit_is_refused_with_the_limit_as_fix(self):
        resp = self.run_op("pose_joints", {"keys": [{"seconds": 1.0, "joints": {"shin_left": {"bend": -20}}}]})
        self.assertCode(resp, "INVALID_PARAMETER")
        d = resp["error"]["details"]
        self.assertEqual(d["reason"], "joint_limit")
        self.assertEqual(d["suggested_changes"][0]["set"], {"keys[0].joints.shin_left.bend": 0.0})
        self.assertTrue(d["verified"])
        # adjust applies it
        data = self.assertOk(self.run_op("pose_joints", {"keys": [{"seconds": 1.0, "joints": {"shin_left": {"bend": -20}}}],
                                                         "on_impossible": "adjust"}))
        self.assertEqual(data["pose_joints"]["report"]["adjusted"][0]["reason"], "joint_limit")

    def test_rig_limits_can_be_given(self):
        self.assertOk(self.run_op("pose_joints", {"keys": [{"seconds": 1.0, "joints": {"shin_left": {"bend": -20}}}],
                                                  "limits": {"shin": {"bend": [-30, 150]}}}))

    def test_host_problems_come_back_with_fixes_that_are_verified(self):
        # the hips too low for a planted leg: the host says so until the key's shift_up is raised
        self.backend.problems = [{"reason": "leg_out_of_reach", "seconds": 1.0, "foot": "left", "short_by_leg": 0.1,
                                  "now": {"pelvis.shift_up": 0.2},
                                  "_while": lambda r: r["values"][-1].get("pelvis", {}).get("shift_up", 0.0) > 0.1}]
        resp = self.run_op("pose_joints", {"keys": [{"seconds": 1.0, "joints": {"pelvis": {"shift_up": 0.2}}}],
                                           "contacts": [{"foot": "left", "from_seconds": 0.0, "to_seconds": 2.0}]})
        self.assertCode(resp, "INVALID_PARAMETER")
        d = resp["error"]["details"]
        self.assertEqual(d["reason"], "leg_out_of_reach")
        self.assertTrue(d["verified"])
        self.assertLess(d["suggested_changes"][0]["set"]["keys[0].joints.pelvis.shift_up"], 0.2)
        req = self.backend.requests[0]
        self.assertEqual(req["contacts"][0]["foot"], "left")
        self.assertIn("thigh_left", [j["name"] for j in req["joints"]])  # a planted leg is part of the pose

    def test_too_fast_moves_the_later_keys_and_contacts(self):
        self.backend.problems = [{"reason": "too_fast", "seconds": 1.5, "joint": "upper_arm_left", "deg_per_frame": 60.0,
                                  "_while": lambda r: max(r["times"]) < 2.5}]
        resp = self.run_op("pose_joints", {"keys": [{"seconds": 1.0, "joints": {"upper_arm_left": {"forward": 0}}},
                                                    {"seconds": 2.0, "joints": {"upper_arm_left": {"forward": 170}}}],
                                           "contacts": [{"foot": "left", "from_seconds": 2.0, "to_seconds": 2.2}]})
        d = resp["error"]["details"]
        change = d["suggested_changes"][0]["set"]
        self.assertGreater(change["keys[1].seconds"], 2.5)
        self.assertGreater(change["contacts[0].from_seconds"], 2.5)

    def test_the_layer_is_held_and_continued(self):
        data = self.assertOk(self.run_op("pose_joints", {"keys": [{"seconds": 0.0, "joints": {"upper_arm_left": {"out": 5}}}],
                                                         "in_seconds": 0.0, "output": "commit"}, op_id="arms"))
        self.assertEqual(self.backend.requests[-1]["times"], [0.0])  # a pose at an instant
        rec = self.backend.layer_calls[-1][0]
        self.assertEqual(rec["hold_bones"], data["pose_joints"]["chain"])
        self.assertEqual(rec["side"], "pose:arms")

    def test_walk_reports_its_contacts(self):
        from motionbridge_core.engine import Engine
        plan = {"footfalls": [{"foot": "left", "land_seconds": 0.8, "swing_seconds": 0.5},
                              {"foot": "right", "land_seconds": 1.3, "swing_seconds": 0.5}]}
        c = Engine._gait_contacts(plan, 0.0, 1.6)
        self.assertEqual(c, [{"foot": "left", "from_seconds": 0.0, "to_seconds": 0.3},
                             {"foot": "right", "from_seconds": 0.0, "to_seconds": 0.8},
                             {"foot": "left", "from_seconds": 0.8, "to_seconds": 1.6},
                             {"foot": "right", "from_seconds": 1.3, "to_seconds": 1.6}])


class JointMathTests(unittest.TestCase):
    def test_monotone_interpolation_never_overshoots(self):
        ts, vs = [0.0, 1.0, 2.0, 3.0], [0.0, 10.0, 10.0, 0.0]
        vals = [jnt.value_at(ts, vs, i / 20) for i in range(61)]
        self.assertLessEqual(max(vals), 10.0 + 1e-9)
        self.assertGreaterEqual(min(vals), -1e-9)
        self.assertEqual(jnt.value_at(ts, vs, -1.0), 0.0)
        self.assertEqual(jnt.value_at(ts, vs, 9.0), 0.0)

    def test_weights(self):
        self.assertEqual(jnt.weight(0.5, 0.5, 1.0, 2.0, 2.0, True), 0.0)
        self.assertEqual(jnt.weight(3.0, 0.5, 1.0, 2.0, 2.0, True), 1.0)
        self.assertEqual(jnt.weight(2.5, 0.5, 1.0, 2.0, 2.5, False), 0.0)


if __name__ == "__main__":
    unittest.main()


class RepairBackend(JointBackend):
    def detect_contacts(self, request):
        self.reads.append(("contacts", request))
        return {"contacts": [{"foot": "left", "from_seconds": 0.0, "to_seconds": 1.0, "drift_leg": 0.2}],
                "max_drift_leg": 0.2}

    def smooth_pops(self, request):
        self.reads.append(("pops", request))
        times = request["times"]
        return {"chain": ["upper_arm.L"], "rotation_modes": {"upper_arm.L": "QUATERNION"},
                "deltas": [{"upper_arm.L": [1.0, 0.0, 0.0, 0.0]} for _t in times],
                "report": {"pops_found": [{"bone": "upper_arm.L", "worst_deg_per_frame": 70.0}], "smoothed": {}}}


class RepairContractTests(ContractCase):
    def setUp(self):
        self.backend = RepairBackend([rig()])
        from motionbridge_core import Engine
        self.engine = Engine(self.backend)
        self.cid = self.backend.list_characters()[0]["character_id"]

    def test_feet_and_pops_are_repaired_in_one_call(self):
        data = self.assertOk(self.run_cmd(self.engine, "repair_animation", {"to_seconds": 2.0, "output": "commit"},
                                          character_id=self.cid, operation_id="fix"))
        rep = data["repair"]
        self.assertEqual(rep["operation_ids"], ["fix:feet", "fix:pops"])
        self.assertEqual(rep["feet_drift_before_leg"], 0.2)
        req = self.backend.requests[-1]  # the feet: solve_joints with the contacts found, nothing posed
        self.assertTrue(req["clamp_ground"])
        self.assertEqual(req["contacts"], [{"foot": "left", "from_seconds": 0.0, "to_seconds": 1.0}])
        self.assertTrue(all(v == {} for v in req["values"]))
        pops_req = [r for k, r in self.backend.reads if k == "pops"][0]
        self.assertEqual(pops_req["skip_bones"], req["joints"] and [b for j in req["joints"] for b in j["bones"]])

    def test_given_contacts_and_only_pops(self):
        self.assertOk(self.run_cmd(self.engine, "repair_animation", {"to_seconds": 2.0, "fix": ["pops"]},
                                   character_id=self.cid, operation_id="p"))
        self.assertFalse(any(k == "contacts" for k, _r in self.backend.reads))
        self.assertCode(self.run_cmd(self.engine, "repair_animation", {"from_seconds": 2.0, "to_seconds": 1.0},
                                     character_id=self.cid), "INVALID_PARAMETER")
