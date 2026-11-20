"""grasp_object (schema 1.2) contract: engine bookkeeping with a canned host solver.

The real solver needs meshes (Blender); here the fake backend returns a fixed solution so the engine side
is checked: finger clip + arm reach record, plan/preview/commit, conflicts, attachment calls, removal and
validation of the arm keys.
"""

import unittest

import _paths  # noqa: F401
import helpers
from test_engine_contracts import ContractCase

CHAIN = ["upper_arm.R", "forearm.R", "hand.R"]


class GraspBackend(helpers.FakeBackend):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.requests = []
        self.attach_calls = []
        self.fail = None

    def solve_grasp(self, request):
        self.requests.append({k: v for k, v in request.items() if k != "finger_pose"})
        if self.fail:
            raise self.fail
        pose = request["finger_pose"]({"index": 0.5, "thumb": 0.4}, 0.6)
        assert pose, "finger_pose must return rotations"
        return {"chain": CHAIN,
                "arm": {"upper_arm.R": {"rotation_mode": "QUATERNION", "values": [0.9238795, 0.3826834, 0.0, 0.0]},
                        "forearm.R": {"rotation_mode": "QUATERNION", "values": [0.7071068, 0.0, 0.7071068, 0.0]},
                        "hand.R": {"rotation_mode": "QUATERNION", "values": [1.0, 0.0, 0.0, 0.0]}},
                "fingers": {"curls": {"thumb": 0.42, "index": 0.51, "middle": 0.55, "ring": 0.6, "pinky": 0.6},
                            "opposition": 0.6},
                "report": {"all_touching": True, "contacts": {"index": {"distance": 0.001, "touching": True}}}}

    def apply_attachments(self, character_id, attachments):
        self.attach_calls.append(list(attachments))
        return [{"type": "constraint", "name": f"MB_attach_{a['object']}", "owned": True} for a in attachments]


class GraspContractTests(ContractCase):
    def setUp(self):
        rig = helpers.fixture_rig("a")
        self.backend = GraspBackend([rig])
        from motionbridge_core import Engine
        self.engine = Engine(self.backend)
        self.assertOk(self.run_cmd(self.engine, "calibrate_rig", {}, character_id="RigA"))

    def grasp(self, output="plan", op="g1", **extra):
        payload = {"object": "Hat", "side": "right", "grasp_seconds": 1.0, "output": output}
        payload.update(extra)
        return self.run_cmd(self.engine, "grasp_object", payload, character_id="RigA", operation_id=op)

    def test_plan_has_finger_clip_and_arm_reach(self):
        data = self.assertOk(self.grasp())
        plan = data["plan"]
        self.assertEqual([c["params"]["phase"] for c in plan["clips"]], ["preshape", "contact"])
        pre, clip = plan["clips"]
        self.assertEqual((clip["gesture"], clip["operation_id"]), ("grasp", "g1"))
        self.assertAlmostEqual(pre["start_seconds"], 0.2)  # pre-shaping starts with the reach
        self.assertAlmostEqual(clip["start_seconds"] + clip["duration_seconds"], 1.0)
        self.assertAlmostEqual(pre["target"]["index"], 0.255)  # half of the contact curl
        reach = plan["reaches"][0]
        self.assertEqual(reach["chain"], CHAIN)
        self.assertEqual(reach["window_seconds"], [0.2, 2.3])  # 0.8 s reach, 0.5 s hold, 0.8 s return
        self.assertEqual(reach["attach"], {"object": "Hat", "bone": "hand.R", "seconds": 1.0})
        self.assertEqual(data["grasp"]["fingers"]["opposition"], 0.6)
        req = self.backend.requests[0]
        self.assertEqual((req["object"], req["side"], req["seconds"], req["hand_bone"]), ("Hat", "right", 1.0, "hand.R"))
        self.assertIn("thumb", req["fingers"])

    def test_commit_writes_arm_curves_attaches_and_validates(self):
        data = self.assertOk(self.grasp("commit"))
        self.assertTrue(data["commit"]["written"])
        owned = self.backend.owned["RigA"]
        arm_paths = {k for k in owned["fcurves"] if k.startswith('pose.bones["upper_arm.R"]')}
        self.assertEqual(len(arm_paths), 4)
        self.assertEqual(self.backend.attach_calls[-1][0]["object"], "Hat")
        report = self.assertOk(self.run_cmd(self.engine, "validate_animation", {"committed": True}, character_id="RigA"))
        self.assertTrue(report["arm"]["passed"], report["arm"])
        info = self.assertOk(self.run_cmd(self.engine, "inspect_animation", {}, character_id="RigA"))
        self.assertEqual(info["reaches"][0]["operation_id"], "g1")

    def test_same_grasp_again_is_idempotent_and_changes_need_replace(self):
        self.assertOk(self.grasp("commit"))
        again = self.assertOk(self.grasp("commit"))
        self.assertFalse(again["commit"]["written"])
        self.assertCode(self.grasp("commit", hold_seconds=2.0), "OPERATION_EXISTS_WITH_DIFFERENT_HASH")
        self.assertTrue(self.assertOk(self.grasp("commit", hold_seconds=2.0, on_conflict="replace_owned"))["commit"]["written"])

    def test_overlapping_grasp_of_the_same_arm_is_a_conflict(self):
        self.assertOk(self.grasp("commit"))
        self.assertCode(self.grasp("commit", op="g2", grasp_seconds=1.5), "CHANNEL_CONFLICT")

    def test_remove_drops_arm_curves_and_attachment(self):
        self.assertOk(self.grasp("commit"))
        self.assertOk(self.run_cmd(self.engine, "remove_animation", {"confirm": True}, character_id="RigA", operation_id="g1"))
        self.assertNotIn("RigA", self.backend.owned)
        self.assertEqual(self.backend.attach_calls[-1], [])

    def test_foreign_arm_animation_is_never_overwritten(self):
        self.backend.foreign["RigA"] = [{"data_path": 'pose.bones["forearm.R"].rotation_quaternion', "source": "Body"}]
        err = self.assertCode(self.grasp("commit"), "CHANNEL_CONFLICT")
        self.assertIn("foreign", err["details"])

    def test_preview_applies_arm_and_fingers_then_restores(self):
        data = self.assertOk(self.grasp("preview"))
        self.assertIn("forearm.R", data["preview"]["bones"])
        self.assertIn("index_02.R", data["preview"]["bones"])
        self.assertOk(self.run_cmd(self.engine, "cancel_preview", {"all": True}))
        self.assertEqual(self.backend.pose["RigA"]["forearm.R"]["rotation_quaternion"], [1.0, 0.0, 0.0, 0.0])

    def test_solver_failure_is_reported(self):
        from motionbridge_core.errors import MBError
        self.backend.fail = MBError("UNREACHABLE_TARGET", "too far", {"distance": 9.0})
        self.assertCode(self.grasp(), "UNREACHABLE_TARGET")

    def test_unknown_grip_is_rejected_by_the_schema(self):
        err = self.assertCode(self.grasp(grip="power"), "INVALID_PARAMETER")  # enum violations are parameter errors
        self.assertEqual(err["details"]["issues"][0]["path"], "$.payload.grip")


if __name__ == "__main__":
    unittest.main()
