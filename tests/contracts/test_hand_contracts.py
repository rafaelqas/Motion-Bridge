"""move_arm palm_on {hand} (schema 1.23): the palm against the other hand's palm, with a canned host solver."""

import unittest

import _paths  # noqa: F401
import helpers
from test_arm_contracts import ArmBackend
from test_engine_contracts import ContractCase


class HandToHandContractTests(ContractCase):
    def setUp(self):
        self.backend = ArmBackend([helpers.fixture_rig("a")])
        from motionbridge_core import Engine
        self.engine = Engine(self.backend)
        self.assertOk(self.run_cmd(self.engine, "calibrate_rig", {}, character_id="RigA"))

    def arm(self, keys, side="right", **payload):
        payload = dict({"side": side, "keys": keys}, **payload)
        return self.run_cmd(self.engine, "move_arm", payload, character_id="RigA", operation_id="clap")

    def test_the_palm_against_the_other_hand_names_that_hand_to_the_host(self):
        self.assertOk(self.arm([{"seconds": 1.0, "palm_on": {"hand": "left"}, "palm": "in"},
                                {"seconds": 1.3, "hand": {"forward": 0.6, "out": 0.2}, "palm": "in"}]))
        req = self.backend.arm_requests[-1]
        self.assertEqual(req["keys"][0]["palm_on"]["hand"], "left")
        self.assertNotIn("object", req["keys"][0]["palm_on"])
        self.assertEqual((req["other_hand"]["side"], req["other_hand"]["hand_bone"]), ("left", "hand.L"))

    def test_the_other_hand_goes_to_the_host_for_every_arm_move(self):
        self.assertOk(self.arm([{"seconds": 1.0, "hand": {"forward": 0.6, "out": 0.2}}]))
        self.assertEqual(self.backend.arm_requests[-1]["other_hand"]["hand_bone"], "hand.L")

    def test_the_palm_cannot_go_on_its_own_hand(self):
        err = self.assertCode(self.arm([{"seconds": 1.0, "palm_on": {"hand": "right"}}]), "INVALID_PARAMETER")
        self.assertEqual(err["details"]["reason"], "palm_on_own_hand")
        self.assertIn("left", err["details"]["action"])

    def test_the_schema_takes_an_object_or_a_hand(self):
        self.assertCode(self.arm([{"seconds": 1.0, "palm_on": {"hand": "left", "object": "Cup"}}]), "INVALID_SCHEMA")
        self.assertCode(self.arm([{"seconds": 1.0, "palm_on": {"gap": 0.0}}]), "INVALID_SCHEMA")
        self.assertCode(self.arm([{"seconds": 1.0, "palm_on": {"hand": "middle"}}]), "INVALID_PARAMETER")


if __name__ == "__main__":
    unittest.main()
