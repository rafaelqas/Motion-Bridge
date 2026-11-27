"""close_fingers and hold_object (schema 1.21) contract: engine bookkeeping with a canned host.

The real measuring needs meshes (Blender); here the fake backend answers so the engine side is checked: the finger
pose clip from the measured curls, the refusals, the hold record (no bones, only the attachment) and that a hold
runs alongside a move of the same arm."""

import unittest

import _paths  # noqa: F401
import helpers
from test_engine_contracts import ContractCase


class ContactBackend(helpers.FakeBackend):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.close_requests = []
        self.hold_requests = []
        self.attach_calls = []
        self.touching = ["index", "middle", "thumb"]
        self.holds = True
        self.release = {"into": [], "fall": 0.0, "position": [0, 0, 0]}

    def solve_close_fingers(self, request):
        self.close_requests.append({k: v for k, v in request.items() if k != "finger_pose"})
        pose = request["finger_pose"]({"index": 0.5, "thumb": 0.4}, 0.6)
        assert pose, "finger_pose must return rotations"
        curls = {f: 0.45 for f in request["targets"]}
        return {"curls": curls, "opposition": 0.6,
                "report": {"fingers": {f: {"curl": 0.45, "stopped_by": "object", "gap": 0.001, "touching": True}
                                       for f in curls},
                           "touching": [f for f in self.touching if f in curls], "holds": self.holds,
                           "why_not": None if self.holds else "contacts_same_side", "opposed_pairs": [],
                           "palm_to_object": {"gap": 0.2}}}

    def check_hold(self, request):
        self.hold_requests.append({k: v for k, v in request.items() if k != "finger_pose"})
        out = {"parts": {"thumb": {"gap": 0.001, "touching": True}}, "touching": self.touching, "holds": self.holds,
               "opposed_pairs": [["thumb", "index", -0.8]] if self.holds else [],
               "why_not": None if self.holds else "contacts_same_side", "eps_world": 0.01}
        if request.get("release_seconds") is not None:
            out["release"] = self.release
        return out

    def apply_attachments(self, character_id, attachments):
        self.attach_calls.append(list(attachments))
        return [{"type": "constraint", "name": f"MB_attach_{a['object']}", "owned": True} for a in attachments]

    def apply_reach_layers(self, character_id, records, fcurves):
        return []


class FingerContactContractTests(ContractCase):
    def setUp(self):
        rig = helpers.fixture_rig("a")
        self.backend = ContactBackend([rig])
        from motionbridge_core import Engine
        self.engine = Engine(self.backend)
        self.assertOk(self.run_cmd(self.engine, "calibrate_rig", {}, character_id="RigA"))

    def close(self, output="plan", op="c1", **extra):
        payload = {"side": "right", "object": "Cup", "seconds": 1.0, "output": output}
        payload.update(extra)
        return self.run_cmd(self.engine, "close_fingers", payload, character_id="RigA", operation_id=op)

    def hold(self, output="commit", op="h1", **extra):
        payload = {"side": "right", "object": "Cup", "seconds": 1.1, "output": output}
        payload.update(extra)
        return self.run_cmd(self.engine, "hold_object", payload, character_id="RigA", operation_id=op)

    def test_close_makes_a_pose_clip_from_the_measured_curls(self):
        data = self.assertOk(self.close(fingers={"index": {"max_curl": 0.8}, "thumb": {}}))
        clip = data["plan"]["clips"][0]
        self.assertEqual((clip["gesture"], clip["operation_id"]), ("close_fingers", "c1"))
        self.assertAlmostEqual(clip["start_seconds"] + clip["duration_seconds"], 1.0)
        req = self.backend.close_requests[-1]
        self.assertEqual(req["targets"], {"index": {"max_curl": 0.8}, "thumb": {"max_curl": 1.0}})
        self.assertEqual(data["close_fingers"]["curls"], {"index": 0.45, "thumb": 0.45})
        self.assertEqual(data["close_fingers"]["thumb_opposition"], 0.6)

    def test_close_defaults_to_every_mapped_finger(self):
        self.assertOk(self.close())
        self.assertEqual(set(self.backend.close_requests[-1]["targets"]), {"thumb", "index", "middle", "ring", "pinky"})

    def test_nothing_touching_is_refused_with_the_palm_gap(self):
        self.backend.touching = []
        err = self.assertCode(self.close(), "INVALID_PARAMETER")
        self.assertEqual(err["details"]["reason"], "nothing_to_touch")
        self.assertIn("palm_on", err["details"]["action"])

    def test_touching_without_a_hold_warns(self):
        self.backend.holds = False
        resp = self.close()
        self.assertOk(resp)
        self.assertIn("NOT_A_HOLD", [w["code"] for w in resp["warnings"]])

    def test_hold_writes_an_attachment_with_release_and_no_keys(self):
        data = self.assertOk(self.hold(release_seconds=2.0))
        att = self.backend.attach_calls[-1]
        self.assertEqual(att, [{"object": "Cup", "bone": att[0]["bone"], "seconds": 1.1, "release_seconds": 2.0}])
        self.assertEqual(data["hold_object"]["attach"]["release_seconds"], 2.0)
        self.assertEqual(self.backend.hold_requests[0]["release_seconds"], 2.0)

    def test_hold_refused_when_not_held(self):
        self.backend.holds = False
        err = self.assertCode(self.hold(), "INVALID_PARAMETER")
        self.assertEqual((err["details"]["reason"], err["details"]["why_not"]), ("not_held", "contacts_same_side"))
        self.assertEqual(self.backend.attach_calls, [])

    def test_release_inside_another_object_is_refused(self):
        self.backend.release = {"into": [{"object": "Table", "depth": 0.5}], "fall": None, "position": [0, 0, 0]}
        err = self.assertCode(self.hold(release_seconds=2.0), "INVALID_PARAMETER")
        self.assertEqual(err["details"]["reason"], "released_inside")
        self.assertEqual(err["details"]["into"][0]["object"], "Table")

    def test_release_before_hold_is_refused(self):
        err = self.assertCode(self.hold(release_seconds=1.0), "INVALID_PARAMETER")
        self.assertEqual(err["details"]["reason"], "release_before_hold")

    def test_a_hold_runs_alongside_a_move_of_the_same_arm(self):
        from motionbridge_core.grasp import reach_conflicts

        hold = {"operation_id": "h", "side": "right", "chain": [], "keys": [{"seconds": 1.0}, {"seconds": 3.0}]}
        arm = {"operation_id": "a", "side": "right", "chain": ["upper_arm.R"], "keys": [{"seconds": 0.5}, {"seconds": 4.0}]}
        arm2 = dict(arm, operation_id="a2")
        self.assertEqual(reach_conflicts([hold], [arm]), [])
        self.assertEqual(reach_conflicts([arm], [hold]), [])
        self.assertTrue(reach_conflicts([arm], [arm2]))  # two moves of one arm still conflict


if __name__ == "__main__":
    unittest.main()
