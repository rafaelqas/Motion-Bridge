"""pose_joints contacts {seat} and body_into_object (schema 1.22) contract with a canned host solver."""

import unittest

import _paths  # noqa: F401
from test_engine_contracts import ContractCase
from test_joint_contracts import JointBackend
from test_walk_contracts import rig


class SeatContractTests(ContractCase):
    def setUp(self):
        self.backend = JointBackend([rig()])
        from motionbridge_core import Engine
        self.engine = Engine(self.backend)
        self.cid = self.backend.list_characters()[0]["character_id"]

    def sit(self, keys=None, contacts=None, **extra):
        keys = keys or [{"seconds": 0.5, "joints": {"pelvis": {"shift_forward": 0.0, "shift_up": 0.0}}},
                        {"seconds": 1.5, "joints": {"pelvis": {"shift_forward": -0.3, "shift_up": -0.4}}}]
        contacts = contacts or [{"seat": "Chair", "from_seconds": 1.5, "to_seconds": 3.0}]
        payload = {"keys": keys, "contacts": contacts}
        payload.update(extra)
        return self.run_cmd(self.engine, "pose_joints", payload, character_id=self.cid, operation_id="sit")

    def test_a_seat_moves_the_hips_and_names_the_skin_that_rests(self):
        self.assertOk(self.sit())
        req = self.backend.requests[-1]
        self.assertEqual(req["contacts"][0]["seat"], "Chair")
        self.assertIn("pelvis", [j["name"] for j in req["joints"]])
        self.assertTrue(req["seat_bones"])
        thighs = {j["bones"][0] for j in req["table"] if j["name"].startswith("thigh_")}
        self.assertTrue(thighs <= set(req["seat_bones"]))
        # sampled to the end of the seat (a held pose keeps it after), and at the landing
        self.assertAlmostEqual(max(req["times"]), 3.0)
        self.assertIn(1.5, req["times"])

    def test_the_seat_must_ease_on_inside_the_pose(self):
        err = self.assertCode(self.sit(contacts=[{"seat": "Chair", "from_seconds": 0.3, "to_seconds": 2.0,
                                                  "settle_seconds": 0.5}], in_seconds=0.0), "INVALID_PARAMETER")
        self.assertEqual(err["details"]["reason"], "seat_before_pose")

    def test_not_over_the_seat_comes_back_with_a_verified_shift(self):
        self.backend.problems = [{"reason": "not_over_seat", "seconds": 1.5, "seat": "Chair",
                                  "shift": {"forward": -0.2, "left": 0.0},
                                  "now": {"pelvis.shift_forward": -0.3, "pelvis.shift_left": 0.0},
                                  "_while": lambda r: r["values"][-1]["pelvis"]["shift_forward"] > -0.45}]
        err = self.assertCode(self.sit(), "INVALID_PARAMETER")
        self.assertEqual(err["details"]["reason"], "not_over_seat")
        self.assertIn("Chair", err["message"])
        self.assertTrue(err["details"]["verified"])
        self.assertAlmostEqual(err["details"]["suggested_changes"][0]["set"]["keys[1].joints.pelvis.shift_forward"], -0.5)
        self.assertOk(self.sit(on_impossible="adjust"))

    def test_skin_into_an_object_is_refused_with_what_to_do(self):
        self.backend.problems = [{"reason": "body_into_object", "seconds": 1.2, "object": "Chair", "bone": "hand.L",
                                  "depth_leg": 0.04}]
        err = self.assertCode(self.sit(), "INVALID_PARAMETER")
        self.assertEqual((err["details"]["reason"], err["details"]["object"]), ("body_into_object", "Chair"))
        self.assertIn("hand.L", err["message"])
        self.assertIn("action", err["details"])

    def test_the_schema_takes_a_seat_or_a_foot_and_nothing_else(self):
        self.assertCode(self.sit(contacts=[{"seat": "Chair", "foot": "left", "from_seconds": 1.5, "to_seconds": 2.0}]),
                        "INVALID_SCHEMA")
        self.assertCode(self.sit(contacts=[{"from_seconds": 1.5, "to_seconds": 2.0}]), "INVALID_SCHEMA")
        self.assertOk(self.sit(contacts=[{"seat": "Chair", "from_seconds": 1.5, "to_seconds": 2.0},
                                         {"foot": "left", "from_seconds": 0.0, "to_seconds": 3.0}]))

    def test_read_joints_asks_the_host_for_raw_geometry_only_when_wanted(self):
        data = self.assertOk(self.run_cmd(self.engine, "read_joints", {"times": [1.0]}, character_id=self.cid))
        self.assertNotIn("frame", data["read_joints"])
        self.assertNotIn("points", self.backend.reads[-1])
        data = self.assertOk(self.run_cmd(self.engine, "read_joints", {"times": [1.0], "points": True, "contacts": True},
                                          character_id=self.cid))
        self.assertIn("leg lengths", data["read_joints"]["frame"])
        req = self.backend.reads[-1]
        self.assertTrue(req["points"] and req["contacts"])
        self.assertNotIn("objects", req)


if __name__ == "__main__":
    unittest.main()
