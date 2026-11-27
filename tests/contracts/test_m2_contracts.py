"""M2 contract tests: 1.1 controls, new gestures, sequences, blend/schedule_after, migration (RF-013..016)."""

import copy
import json
import unittest

import _paths  # noqa: F401
import helpers
from motionbridge_core import Engine, new_command
from test_engine_contracts import ContractCase

LEGACY = helpers.ROOT / "tests" / "fixtures" / "profile_v1_0_rig_a.json"


class M2Case(ContractCase):
    def setUp(self):
        self.engine, self.backend, self.rig = helpers.calibrated_engine("a")

    def gesture(self, gesture, start, duration=0.5, op="g1", **extra):
        payload = {"gesture": gesture, "side": "right", "start_seconds": start, "duration_seconds": duration, "output": "commit"}
        payload.update(extra)
        return self.run_cmd(self.engine, "animate_gesture", payload, character_id="RigA", operation_id=op)

    def validate(self):
        data = self.assertOk(self.run_cmd(self.engine, "validate_animation", {"committed": True}, character_id="RigA"))
        self.assertTrue(data["passed"], json.dumps(data["violations"][:3], indent=1))
        return data


class ControlsContractTests(M2Case):
    def test_capabilities_announce_1_1(self):
        data = self.assertOk(self.run_cmd(self.engine, "get_capabilities"))
        self.assertEqual(data["schema_version"], "1.22")  # ... 1.13 running jump, 1.14 curved run-up, landing foot, 1.15 take-off feet
        self.assertEqual(data["profile_schema_version"], "1.1")
        for cap in ("hand_spread", "thumb_opposition", "hand_relax", "sequence_gestures", "timeline_blend"):
            self.assertIn(cap, data["capabilities"])
        self.assertEqual(data["policies"]["on_conflict"], ["error", "replace_owned", "blend", "schedule_after"])
        names = {g["name"]: g for g in data["gestures"]}
        self.assertEqual(names["count"]["kind"], "sequence")
        self.assertEqual(names["pinch"]["since_schema"], "1.1")
        listing = self.assertOk(self.run_cmd(self.engine, "list_characters"))
        self.assertTrue(listing["characters"][0]["hand_controls"])

    def test_semantic_pose_preview_with_spread_opposition_relax(self):
        payload = {"side": "right", "fingers": {"index": {"curl": 0.2, "spread": 1.0}, "pinky": {"spread": -0.5}},
                   "thumb_opposition": 0.8, "relax": 0.5}
        dry = self.assertOk(self.run_cmd(self.engine, "set_semantic_pose", payload, character_id="RigA", dry_run=True))
        self.assertFalse(dry["applied"])
        self.assertEqual(len(dry["pose"]), 15)  # relax touches every mapped finger of the hand
        live = self.assertOk(self.run_cmd(self.engine, "set_semantic_pose", payload, character_id="RigA"))
        self.assertTrue(live["applied"])
        self.assertEqual(live["pose"], dry["pose"])
        self.assertOk(self.run_cmd(self.engine, "cancel_preview", {"all": True}))
        rest = helpers.FakeBackend._rest_channels("QUATERNION")["rotation_quaternion"]
        self.assertEqual(self.backend.pose["RigA"]["index_01.R"]["rotation_quaternion"], rest)

    def test_schema_rules_for_new_fields(self):
        bad = [
            ("set_semantic_pose", {"side": "right", "output": "preview"}),  # nothing to set
            ("set_semantic_pose", {"side": "right", "fingers": {"index": {}}}),  # empty finger control
            ("set_semantic_pose", {"side": "right", "fingers": {"index": {"spread": 1.5}}}),
            ("animate_gesture", {"gesture": "count", "side": "right", "start_seconds": 0, "duration_seconds": 1}),
            ("animate_gesture", {"gesture": "fist", "side": "right", "start_seconds": 0, "duration_seconds": 1, "cycles": 2}),
            ("animate_gesture", {"gesture": "wave_fingers", "side": "right", "start_seconds": 0, "duration_seconds": 1,
                                 "blend_weight": 0}),
        ]
        for operation, payload in bad:
            resp = self.run_cmd(self.engine, operation, payload, character_id="RigA")
            with self.subTest(operation=operation, payload=payload):
                self.assertIn(resp["error"]["code"], ("INVALID_SCHEMA", "INVALID_PARAMETER"))

    def test_pinch_and_ok_use_the_contact_fit(self):
        data = self.assertOk(self.gesture("pinch", 0.0, output="plan"))
        clip = data["plan"]["clips"][0]
        fit = self.backend.embedded["RigA"]["sides"]["right"]["contacts"]["thumb_index"]
        self.assertEqual(clip["params"]["contact"], "thumb_index")
        self.assertAlmostEqual(clip["target"]["thumb"], fit["thumb_curl"])
        self.assertAlmostEqual(clip["target"]["index"], fit["index_curl"])
        self.assertAlmostEqual(clip["opposition"], fit["opposition"])
        half = self.assertOk(self.gesture("ok", 0.0, strength=0.5, output="plan", op="g2"))["plan"]["clips"][0]
        self.assertAlmostEqual(half["opposition"], 0.5 * fit["opposition"])

    def test_all_new_pose_gestures_commit_and_validate(self):
        for k, name in enumerate(("relaxed", "spread", "pinch", "ok", "peace", "grip")):
            self.assertOk(self.gesture(name, float(k), 0.6, op=f"g{k}"))
        self.validate()
        state = self.backend.owned["RigA"]["state"]
        self.assertEqual(len(state["clips"]), 6)
        self.assertIn("hand.right.thumb.opposition", state["clips"][2]["channels"])


class SequenceContractTests(M2Case):
    def test_count_is_one_operation_with_one_clip_per_number(self):
        data = self.assertOk(self.gesture("count", 0.0, 3.0, op="count", sequence=[1, 2, 3], hold_fraction=0.5))
        clips = data["plan"]["clips"]
        self.assertEqual([c["start_seconds"] for c in clips], [0.0, 1.0, 2.0])
        self.assertTrue(all(c["operation_id"] == "count" for c in clips))
        self.assertEqual(data["commit"]["committed"], ["count"])
        self.validate()
        again = self.assertOk(self.gesture("count", 0.0, 3.0, op="count", sequence=[1, 2, 3], hold_fraction=0.5))
        self.assertEqual(again["commit"]["unchanged"], ["count"])
        inspected = self.assertOk(self.run_cmd(self.engine, "inspect_animation", {}, character_id="RigA", operation_id="count"))
        self.assertEqual(len(inspected["clips"]), 3)
        removed = self.assertOk(self.run_cmd(self.engine, "remove_animation", {"confirm": True}, character_id="RigA",
                                             operation_id="count"))
        self.assertEqual(removed["remaining"], 0)
        self.assertNotIn("RigA", self.backend.owned)

    def test_wave_fingers_commits_and_validates(self):
        data = self.assertOk(self.gesture("wave_fingers", 0.0, 2.0, op="wave", cycles=2, amplitude=0.6, easing="smoothstep"))
        self.assertEqual(len(data["plan"]["clips"]), 16)
        self.validate()
        derived = self.assertOk(self.run_cmd(self.engine, "animate_gesture", {
            "gesture": "wave_fingers", "side": "left", "start_seconds": 0, "duration_seconds": 1, "output": "plan"},
            character_id="RigA"))
        ops = {c["operation_id"] for c in derived["plan"]["clips"]}
        self.assertEqual(len(ops), 1)
        self.assertTrue(next(iter(ops)).startswith("op_"))


class CompositionContractTests(M2Case):
    def test_blend_layers_an_overlapping_gesture(self):
        self.assertOk(self.gesture("fist", 0.0, 1.0, op="base"))
        err = self.assertCode(self.gesture("spread", 0.5, 1.0, op="layer"), "CHANNEL_CONFLICT")
        self.assertIn("blend", err["details"]["action"])
        data = self.assertOk(self.gesture("spread", 0.5, 1.0, op="layer", on_conflict="blend", blend_weight=0.5))
        self.assertEqual(len(data["commit"]["blended"]), 1)
        self.assertEqual({c["operation_id"] for c in data["commit"]["clips"]}, {"base", "layer"})
        report = self.validate()
        self.assertLess(report["metrics"]["max_step_deg_per_frame"], 30.0)

    def test_schedule_after_moves_the_new_operation(self):
        self.assertOk(self.gesture("fist", 1.0, 1.0, op="first"))
        data = self.assertOk(self.gesture("point", 1.5, 0.5, op="second", on_conflict="schedule_after"))
        self.assertEqual(data["commit"]["rescheduled"], [{"operation_id": "second", "from_seconds": 1.5, "to_seconds": 2.0}])
        stored = [c for c in self.backend.owned["RigA"]["state"]["clips"] if c["operation_id"] == "second"][0]
        self.assertEqual(stored["start_seconds"], 2.0)
        self.assertEqual(stored["scheduled_from_seconds"], 1.5)
        again = self.assertOk(self.gesture("point", 1.5, 0.5, op="second", on_conflict="schedule_after"))
        self.assertEqual(again["commit"]["unchanged"], ["second"])
        self.validate()

    def test_plan_internal_conflict_policies(self):
        clips = [
            {"type": "gesture", "operation_id": "a", "gesture": "fist", "side": "right", "start_seconds": 0, "duration_seconds": 1},
            {"type": "gesture", "operation_id": "b", "gesture": "open_hand", "side": "right", "start_seconds": 0.5, "duration_seconds": 1},
        ]
        self.assertCode(self.run_cmd(self.engine, "plan_animation", {"clips": clips}, character_id="RigA"), "CHANNEL_CONFLICT")
        scheduled = self.assertOk(self.run_cmd(self.engine, "plan_animation", {"clips": clips, "on_conflict": "schedule_after"},
                                               character_id="RigA"))
        self.assertEqual([c["start_seconds"] for c in scheduled["clips"]], [0.0, 1.0])
        blended = self.assertOk(self.run_cmd(self.engine, "plan_animation", {"clips": clips, "on_conflict": "blend"},
                                             character_id="RigA"))
        commit = self.assertOk(self.run_cmd(self.engine, "commit_animation", {"plan_id": blended["plan_id"]}))
        self.assertTrue(commit["written"])
        self.validate()


class MigrationContractTests(ContractCase):
    def setUp(self):
        self.rig = helpers.fixture_rig("a")
        self.backend = helpers.FakeBackend([self.rig])
        self.legacy = json.loads(LEGACY.read_text(encoding="utf-8"))
        self.backend.embedded["RigA"] = copy.deepcopy(self.legacy)
        self.engine = Engine(self.backend)

    def gesture(self, name, op, start=0.0):
        return self.run_cmd(self.engine, "animate_gesture", {"gesture": name, "side": "right", "start_seconds": start,
                                                             "duration_seconds": 0.5, "output": "commit"},
                            character_id="RigA", operation_id=op)

    def test_1_0_profile_keeps_working_and_is_extended_with_backup(self):
        listing = self.assertOk(self.run_cmd(self.engine, "list_characters"))
        self.assertEqual(listing["characters"][0]["profile_status"], "calibrated")
        self.assertFalse(listing["characters"][0]["hand_controls"])
        self.assertOk(self.gesture("fist", "m1"))  # 1.0 gestures need no spread/opposition calibration
        err = self.assertCode(self.gesture("spread", "m2", 1.0), "RIG_NOT_CALIBRATED")
        self.assertEqual(err["details"]["control"], "spread")
        self.assertIn("extend_saved", err["details"]["action"])

        dry = self.assertOk(self.run_cmd(self.engine, "calibrate_rig", {"mode": "extend_saved"}, character_id="RigA",
                                         dry_run=True))
        self.assertFalse(dry["saved"])
        self.assertEqual(self.backend.embedded["RigA"]["schema_version"], "1.0")
        data = self.assertOk(self.run_cmd(self.engine, "calibrate_rig", {"mode": "extend_saved"}, character_id="RigA"))
        self.assertTrue(data["saved"])
        self.assertEqual(data["profile_id"], self.legacy["profile_id"])
        saved = self.backend.embedded["RigA"]
        self.assertEqual(saved["schema_version"], "1.1")
        self.assertEqual(saved["sides"]["right"]["fingers"]["middle"]["flex_signs"], [-1, 1, -1])  # manual fix kept
        self.assertEqual(self.backend.backups[0][1], self.legacy)  # the 1.0 file was backed up first
        resp = self.engine.execute(new_command("calibrate_rig", {"mode": "extend_saved"}, character_id="RigA"))
        self.assertEqual(resp["warnings"][0]["code"], "NOTHING_TO_EXTEND")
        self.assertOk(self.gesture("spread", "m2", 1.0))
        report = self.assertOk(self.run_cmd(self.engine, "validate_animation", {"committed": True}, character_id="RigA"))
        self.assertTrue(report["passed"])


if __name__ == "__main__":
    unittest.main()
