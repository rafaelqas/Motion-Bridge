"""Contract tests: the real engine against the in-memory backend (no Blender)."""

import copy
import json
import unittest

import _paths  # noqa: F401
import helpers
from motionbridge_core import Engine, new_command
from motionbridge_core.schema import validate_document

C1 = [
    {"type": "gesture", "operation_id": "c1_open", "gesture": "open_hand", "side": "right", "start_seconds": 0.0, "duration_seconds": 1.0},
    {"type": "gesture", "operation_id": "c1_fist", "gesture": "fist", "side": "right", "start_seconds": 1.0, "duration_seconds": 1.0},
    {"type": "gesture", "operation_id": "c1_point", "gesture": "point", "side": "right", "start_seconds": 2.0, "duration_seconds": 1.0},
    {"type": "gesture", "operation_id": "c1_thumbs", "gesture": "thumbs_up", "side": "right", "start_seconds": 3.0, "duration_seconds": 1.0},
]


class ContractCase(unittest.TestCase):
    def run_cmd(self, engine, operation, payload=None, **kw):
        resp = engine.execute(new_command(operation, payload, **kw))
        issues = validate_document("response", resp)
        self.assertEqual(issues, [], f"response violates schema: {issues[:3]}")
        json.dumps(resp)  # always serializable
        return resp

    def assertOk(self, resp):
        self.assertEqual(resp["status"], "ok", json.dumps(resp.get("error"), indent=1))
        return resp["data"]

    def assertCode(self, resp, code):
        self.assertEqual(resp["status"], "error", json.dumps(resp, indent=1)[:800])
        self.assertEqual(resp["error"]["code"], code, json.dumps(resp["error"], indent=1))
        return resp["error"]


class EnvelopeTests(ContractCase):
    def setUp(self):
        self.backend = helpers.FakeBackend([helpers.fixture_rig("a")])
        self.engine = Engine(self.backend)

    def test_capabilities_and_listing(self):
        data = self.assertOk(self.run_cmd(self.engine, "get_capabilities"))
        self.assertIn("hand_gestures", data["capabilities"])
        self.assertEqual(data["operations"]["planned"], {"import_visemes": "M3", "animate_target": "M5"})
        listing = self.assertOk(self.run_cmd(self.engine, "list_characters"))
        self.assertEqual(listing["characters"][0]["character_id"], "RigA")
        self.assertEqual(listing["characters"][0]["profile_status"], "none")

    def test_malformed_inputs_have_stable_codes(self):
        cases = [
            ("{not json", "INVALID_SCHEMA"),
            ('{"schema_version": "1.0", "command_id": "a", "operation": "get_capabilities", "payload": {}, "x": NaN}', "INVALID_SCHEMA"),
            ('{"schema_version": "1.0", "schema_version": "1.0", "command_id": "a", "operation": "get_capabilities", "payload": {}}', "INVALID_SCHEMA"),
            ('[]', "INVALID_SCHEMA"),
        ]
        for text, code in cases:
            resp = self.engine.execute(text)
            self.assertEqual(validate_document("response", resp), [])
            self.assertCode(resp, code)
        big = json.dumps(new_command("get_capabilities", {}, command_id="big")) + " " * 300000
        self.assertCode(self.engine.execute(big), "INVALID_SCHEMA")

    def test_schema_and_parameter_errors_report_paths(self):
        cmd = new_command("animate_gesture", {"gesture": "fist", "side": "right", "start_seconds": 0, "duration_seconds": 0.5,
                                              "strength": 1.5}, character_id="RigA")
        err = self.assertCode(self.engine.execute(cmd), "INVALID_PARAMETER")
        self.assertEqual(err["details"]["issues"][0]["path"], "$.payload.strength")
        cmd["payload"]["strength"] = 1.0
        cmd["payload"]["unknown"] = 1
        err = self.assertCode(self.engine.execute(cmd), "INVALID_SCHEMA")
        self.assertEqual(err["details"]["issues"][0]["path"], "$.payload.unknown")
        bad_op = new_command("make_coffee")
        self.assertCode(self.engine.execute(bad_op), "INVALID_SCHEMA")
        v2 = new_command("get_capabilities")
        v2["schema_version"] = "2.0"
        self.assertCode(self.engine.execute(v2), "UNSUPPORTED_VERSION")
        newer = new_command("get_capabilities")
        newer["schema_version"] = "1.99"  # always newer than this engine
        resp = self.engine.execute(newer)
        self.assertOk(resp)
        self.assertEqual(resp["warnings"][0]["code"], "SCHEMA_MINOR_NEWER")
        older = new_command("get_capabilities")
        older["schema_version"] = "1.0"
        resp = self.engine.execute(older)
        self.assertOk(resp)
        self.assertEqual(resp["warnings"], [])
        missing_char = new_command("inspect_rig", {})
        self.assertCode(self.engine.execute(missing_char), "INVALID_SCHEMA")

    def test_character_and_calibration_errors(self):
        self.assertCode(self.run_cmd(self.engine, "inspect_rig", {}, character_id="Nobody"), "CHARACTER_NOT_FOUND")
        err = self.assertCode(self.run_cmd(self.engine, "animate_gesture",
                                           {"gesture": "fist", "side": "right", "start_seconds": 0, "duration_seconds": 0.5},
                                           character_id="RigA"), "RIG_NOT_CALIBRATED")
        self.assertIn("action", err["details"])
        self.assertCode(self.run_cmd(self.engine, "import_visemes", {}), "INVALID_PARAMETER")

    def test_inspect_is_deterministic_and_read_only(self):
        before = copy.deepcopy(self.backend.pose)
        a = self.assertOk(self.run_cmd(self.engine, "inspect_rig", {}, character_id="RigA"))
        b = self.assertOk(self.run_cmd(self.engine, "inspect_rig", {}, character_id="RigA"))
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        self.assertEqual(self.backend.pose, before)
        self.assertEqual(self.backend.writes, 0)
        self.assertEqual(a["bone_count"], 42)
        self.assertEqual(a["finger_detection"]["sides"]["right"]["missing"], [])


class CalibrationContractTests(ContractCase):
    def test_propose_then_calibrate_and_low_confidence_gate(self):
        rig = helpers.fixture_rig("a")
        bones = tuple(
            helpers.BoneInfo(**{**b.__dict__, "constraints": ("COPY_ROTATION",)}) if b.name == "ring_02.R" else b
            for b in rig.bones
        )
        constrained = helpers.RigData(character_id="RigA", bones=bones)
        backend = helpers.FakeBackend([constrained])
        engine = Engine(backend)
        proposal = self.assertOk(self.run_cmd(engine, "propose_rig_profile", {}, character_id="RigA"))
        self.assertTrue(proposal["needs_review"])
        self.assertFalse(proposal["saved"])
        self.assertIn("calibrate_rig", proposal["next_step"])
        self.assertIn("low_confidence", proposal["next_step"])
        self.assertEqual(backend.embedded, {})
        err = self.assertCode(self.run_cmd(engine, "calibrate_rig", {}, character_id="RigA"), "AMBIGUOUS_BONE_MAP")
        self.assertEqual(err["details"]["items"][0]["finger"], "right.ring")
        data = self.assertOk(self.run_cmd(engine, "calibrate_rig", {"confirm_low_confidence": True}, character_id="RigA"))
        self.assertTrue(data["saved"])
        self.assertIn("RigA", backend.embedded)
        listing = self.assertOk(self.run_cmd(engine, "list_characters"))
        self.assertEqual(listing["characters"][0]["profile_status"], "calibrated")

    def test_dry_run_calibration_writes_nothing_and_stale_profile_detected(self):
        backend = helpers.FakeBackend([helpers.fixture_rig("a")])
        engine = Engine(backend)
        data = self.assertOk(self.run_cmd(engine, "calibrate_rig", {}, character_id="RigA", dry_run=True))
        self.assertFalse(data["saved"])
        self.assertEqual(backend.embedded, {})
        self.assertOk(self.run_cmd(engine, "calibrate_rig", {}, character_id="RigA"))
        spec = helpers.rig_specs.fixture_a()
        for b in spec:
            if b["name"] == "index_02.R":
                b["tail"] = (b["tail"][0] - 0.01, b["tail"][1], b["tail"][2])
        backend.rigs["RigA"] = helpers.rig_from_spec("RigA", spec)
        err = self.assertCode(self.run_cmd(engine, "animate_gesture",
                                           {"gesture": "fist", "side": "right", "start_seconds": 0, "duration_seconds": 0.5},
                                           character_id="RigA"), "RIG_NOT_CALIBRATED")
        self.assertEqual(err["details"]["reason"], "fingerprint_mismatch")

    def test_manual_mapping_correction(self):
        engine, backend, _rig = helpers.calibrated_engine("a")
        data = self.assertOk(self.run_cmd(engine, "calibrate_rig", {
            "mapping_overrides": {"right.index": ["index_01.R", "index_02.R"]},
            "joint_overrides": {"right.middle.0": {"flex_sign": 1}},
        }, character_id="RigA"))
        right = data["profile"]["sides"]["right"]["fingers"]
        self.assertEqual(right["index"]["joints"], ["index_01.R", "index_02.R"])
        self.assertEqual(right["middle"]["flex_signs"][0], 1)
        self.assertCode(self.run_cmd(engine, "calibrate_rig", {"mapping_overrides": {"right.index": ["ghost", "index_02.R"]}},
                                     character_id="RigA"), "INVALID_PARAMETER")


class PreviewContractTests(ContractCase):
    def setUp(self):
        self.engine, self.backend, self.rig = helpers.calibrated_engine("a")

    def test_static_preview_and_exact_restore(self):
        before = copy.deepcopy(self.backend.pose["RigA"])
        data = self.assertOk(self.run_cmd(self.engine, "set_semantic_pose",
                                          {"side": "right", "fingers": {"index": {"curl": 1.0}}}, character_id="RigA"))
        self.assertNotEqual(self.backend.pose["RigA"]["index_02.R"], before["index_02.R"])
        again = self.assertOk(self.run_cmd(self.engine, "set_semantic_pose",
                                           {"side": "right", "fingers": {"middle": {"curl": 0.5}}}, character_id="RigA"))
        self.assertNotEqual(again["preview_id"], data["preview_id"])
        self.assertCode(self.run_cmd(self.engine, "cancel_preview", {"preview_id": data["preview_id"]}), "PREVIEW_NOT_FOUND")
        self.assertOk(self.run_cmd(self.engine, "cancel_preview", {"preview_id": again["preview_id"]}))
        self.assertEqual(self.backend.pose["RigA"], before)
        self.assertEqual(self.backend.writes, 0)

    def test_live_preview_follows_frames(self):
        plan = self.assertOk(self.run_cmd(self.engine, "plan_animation", {"clips": C1[:2]}, character_id="RigA"))
        pv = self.assertOk(self.run_cmd(self.engine, "preview_animation", {"plan_id": plan["plan_id"], "mode": "live"}))
        self.backend.frame_set(1.0)
        open_pose = copy.deepcopy(self.backend.pose["RigA"]["index_02.R"])
        self.backend.frame_set(49.0)
        closed = self.backend.pose["RigA"]["index_02.R"]
        self.assertNotEqual(open_pose, closed)
        self.assertOk(self.run_cmd(self.engine, "cancel_preview", {"all": True}))
        self.assertEqual(self.backend.evaluators, {})
        self.assertEqual(self.backend.pose["RigA"]["index_02.R"]["rotation_quaternion"], [1.0, 0.0, 0.0, 0.0])
        self.assertTrue(pv["preview_id"].startswith("pv_"))

    def test_dry_run_preview_and_commit_have_no_effect(self):
        payload = {"gesture": "fist", "side": "right", "start_seconds": 0, "duration_seconds": 0.5, "output": "commit"}
        data = self.assertOk(self.run_cmd(self.engine, "animate_gesture", payload, character_id="RigA", dry_run=True))
        self.assertEqual(data["output"], "plan")
        payload["output"] = "preview"
        self.assertOk(self.run_cmd(self.engine, "animate_gesture", payload, character_id="RigA", dry_run=True))
        self.assertEqual(self.backend.writes, 0)
        self.assertEqual(self.engine.active_previews(), [])


class CommitContractTests(ContractCase):
    def setUp(self):
        self.engine, self.backend, self.rig = helpers.calibrated_engine("a")

    def gesture(self, gesture, start, duration=0.5, op="g1", **extra):
        payload = {"gesture": gesture, "side": "right", "start_seconds": start, "duration_seconds": duration, "output": "commit"}
        payload.update(extra)
        return self.run_cmd(self.engine, "animate_gesture", payload, character_id="RigA", operation_id=op)

    def test_commit_idempotency_and_hash_guard(self):
        first = self.assertOk(self.gesture("fist", 1.0))
        self.assertTrue(first["commit"]["written"])
        self.assertEqual(self.backend.writes, 1)
        again = self.assertOk(self.gesture("fist", 1.0))
        self.assertFalse(again["commit"]["written"])
        self.assertEqual(again["commit"]["unchanged"], ["g1"])
        self.assertEqual(self.backend.writes, 1)
        err = self.assertCode(self.gesture("fist", 1.0, strength=0.5), "OPERATION_EXISTS_WITH_DIFFERENT_HASH")
        self.assertEqual(err["details"]["operation_id"], "g1")
        replaced = self.assertOk(self.gesture("fist", 1.0, strength=0.5, on_conflict="replace_owned"))
        self.assertEqual(replaced["commit"]["replaced"], ["g1"])
        self.assertEqual(len(self.backend.owned["RigA"]["state"]["clips"]), 1)

    def test_channel_conflicts_and_replace_policy(self):
        self.assertOk(self.gesture("fist", 1.0, duration=1.0, op="a"))
        err = self.assertCode(self.gesture("point", 1.5, op="b"), "CHANNEL_CONFLICT")
        self.assertEqual(err["details"]["conflicts"][0]["operation_ids"], ["b", "a"])
        self.assertOk(self.gesture("point", 2.0, op="c"))  # touching windows are fine
        data = self.assertOk(self.gesture("thumbs_up", 1.5, duration=1.0, op="d", on_conflict="replace_owned"))
        self.assertEqual(set(data["commit"]["removed_by_policy"]), {"a", "c"})
        blended = self.assertOk(self.gesture("fist", 5.0, op="e", on_conflict="blend"))
        self.assertEqual(blended["commit"]["blended"], [])  # nothing overlapped: plain commit

    def test_foreign_animation_is_never_overwritten(self):
        self.backend.foreign["RigA"] = [{"data_path": 'pose.bones["index_01.R"].rotation_quaternion', "index": 0,
                                         "action": "Animator", "source": "active_action"}]
        err = self.assertCode(self.gesture("fist", 1.0), "CHANNEL_CONFLICT")
        self.assertEqual(err["details"]["foreign"][0]["action"], "Animator")
        self.assertEqual(self.backend.writes, 0)
        left = self.run_cmd(self.engine, "animate_gesture", {"gesture": "fist", "side": "left", "start_seconds": 1.0,
                                                             "duration_seconds": 0.5, "output": "commit"},
                            character_id="RigA", operation_id="left")
        self.assertOk(left)

    def test_manual_edits_are_detected(self):
        self.assertOk(self.gesture("fist", 1.0))
        fc = next(iter(self.backend.owned["RigA"]["fcurves"].values()))
        fc.keys[-1].value += 0.1
        err = self.assertCode(self.gesture("point", 3.0, op="g2"), "ARTIFACT_MODIFIED")
        self.assertEqual(err["details"]["channel_count"], 1)
        inspected = self.assertOk(self.run_cmd(self.engine, "inspect_animation", {}, character_id="RigA"))
        self.assertTrue(inspected["modified"])
        self.assertOk(self.gesture("point", 3.0, op="g2", on_modified="overwrite"))

    def test_inspect_remove_and_clear(self):
        self.assertOk(self.gesture("fist", 1.0, op="a"))
        self.assertOk(self.gesture("point", 2.0, op="b"))
        clip = self.assertOk(self.run_cmd(self.engine, "inspect_animation", {}, character_id="RigA", operation_id="a"))
        self.assertEqual(clip["clip"]["gesture"], "fist")
        self.assertEqual(clip["clip"]["frames"]["start_frame"], 25.0)
        self.assertCode(self.run_cmd(self.engine, "inspect_animation", {}, character_id="RigA", operation_id="zzz"),
                        "INVALID_PARAMETER")
        self.assertCode(self.run_cmd(self.engine, "remove_animation", {}, character_id="RigA", operation_id="a"), "INVALID_SCHEMA")
        removed = self.assertOk(self.run_cmd(self.engine, "remove_animation", {"confirm": True}, character_id="RigA",
                                             operation_id="a"))
        self.assertEqual(removed["remaining"], 1)
        self.assertOk(self.run_cmd(self.engine, "remove_animation", {"confirm": True}, character_id="RigA", operation_id="b"))
        self.assertNotIn("RigA", self.backend.owned)

    def test_c1_sequence_plan_commit_validate(self):
        plan = self.assertOk(self.run_cmd(self.engine, "plan_animation", {"clips": C1}, character_id="RigA"))
        self.assertEqual(plan["conflicts"]["committed"], [])
        self.assertEqual(plan["cost"]["bones"], 15)
        report = self.assertOk(self.run_cmd(self.engine, "validate_animation", {"plan_id": plan["plan_id"]}))
        self.assertTrue(report["passed"], report["violations"])
        commit = self.assertOk(self.run_cmd(self.engine, "commit_animation", {"plan_id": plan["plan_id"]}))
        self.assertEqual(commit["committed"], ["c1_open", "c1_fist", "c1_point", "c1_thumbs"])
        validated = self.assertOk(self.run_cmd(self.engine, "validate_animation", {"committed": True}, character_id="RigA"))
        self.assertTrue(validated["passed"], validated["violations"])
        self.assertLess(validated["fidelity"]["max_error_deg"], 2.5)
        overlap = copy.deepcopy(C1[:2])
        overlap[1]["start_seconds"] = 0.5
        self.assertCode(self.run_cmd(self.engine, "plan_animation", {"clips": overlap}, character_id="RigA"),
                        "CHANNEL_CONFLICT")

    def test_bake_keying_is_exact(self):
        data = self.assertOk(self.gesture("fist", 1.0, keying="bake"))
        self.assertTrue(data["commit"]["written"])
        report = self.assertOk(self.run_cmd(self.engine, "validate_animation", {"committed": True}, character_id="RigA"))
        self.assertLess(report["fidelity"]["max_error_deg"], 1e-3)

    def test_determinism_across_engines(self):
        other_engine, other_backend, _ = helpers.calibrated_engine("a")
        for eng in (self.engine, other_engine):
            plan = self.assertOk(self.run_cmd(eng, "plan_animation", {"clips": C1}, character_id="RigA"))
            self.assertOk(self.run_cmd(eng, "commit_animation", {"plan_id": plan["plan_id"]}))

        def dump(backend):
            return {k: [(kk.frame, kk.value) for kk in fc.keys] for k, fc in backend.owned["RigA"]["fcurves"].items()}

        self.assertEqual(dump(self.backend), dump(other_backend))

    def test_same_plan_runs_on_rig_b(self):
        engine_b, backend_b, _ = helpers.calibrated_engine("b")
        plan = self.assertOk(self.run_cmd(engine_b, "plan_animation", {"clips": C1}, character_id="RigB"))
        self.assertOk(self.run_cmd(engine_b, "commit_animation", {"plan_id": plan["plan_id"]}))
        report = self.assertOk(self.run_cmd(engine_b, "validate_animation", {"committed": True}, character_id="RigB"))
        self.assertTrue(report["passed"], report["violations"])
        self.assertTrue(any("rotation_euler" in k for k in backend_b.owned["RigB"]["fcurves"]))


if __name__ == "__main__":
    unittest.main()
