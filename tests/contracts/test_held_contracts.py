"""move_arm held_upright (schema 1.24): the key asks the host to keep the held object standing."""

import unittest

import _paths  # noqa: F401
import helpers
from test_arm_contracts import ArmBackend
from test_engine_contracts import ContractCase


class HeldUprightContractTests(ContractCase):
    def setUp(self):
        self.backend = ArmBackend([helpers.fixture_rig("a")])
        from motionbridge_core import Engine
        self.engine = Engine(self.backend)
        self.assertOk(self.run_cmd(self.engine, "calibrate_rig", {}, character_id="RigA"))

    def arm(self, keys):
        return self.run_cmd(self.engine, "move_arm", {"side": "right", "keys": keys}, character_id="RigA",
                            operation_id="lift")

    def test_held_upright_reaches_the_host_only_where_asked(self):
        self.assertOk(self.arm([{"seconds": 1.0, "hand": {"forward": 0.6, "up": 0.2}, "held_upright": True},
                                {"seconds": 1.5, "hand": {"forward": 0.5, "out": 0.2}}]))
        keys = self.backend.arm_requests[-1]["keys"]
        self.assertTrue(keys[0]["held_upright"])
        self.assertNotIn("held_upright", keys[1])

    def test_held_upright_is_a_boolean(self):
        self.assertCode(self.arm([{"seconds": 1.0, "hand": {"forward": 0.6}, "held_upright": "yes"}]), "INVALID_SCHEMA")


if __name__ == "__main__":
    unittest.main()
