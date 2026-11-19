"""MB-001: inspect an armature deterministically without modifying the scene (RF-002, RF-003)."""

import json

import bpy

import mbtest
import rig_specs
from mbtest import BlenderTestCase, execute

GOLDEN = mbtest.ROOT / "tests" / "fixtures" / "expected_inspect_rig_fixture_a.json"


class InspectTests(BlenderTestCase):
    def setUp(self):
        mbtest.open_fixture("rig_fixture_a")

    def test_inspection_is_deterministic_read_only_and_matches_golden(self):
        mbtest.clear_user_profiles()  # the golden describes an uncalibrated rig
        obj = bpy.data.objects["RigA"]
        pose_before = mbtest.pose_snapshot(obj)
        counts_before = mbtest.datablock_counts()
        with mbtest.Timer() as t:
            first = self.assertOk(execute("inspect_rig", {}, character_id="RigA"))
        second = self.assertOk(execute("inspect_rig", {}, character_id="RigA"))
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))
        self.assertEqual(mbtest.pose_snapshot(obj), pose_before)
        self.assertEqual(mbtest.datablock_counts(), counts_before)
        self.assertIsNone(obj.animation_data)
        self.assertEqual(first["bone_count"], 42)
        mbtest.metric("inspect_rig", bones=first["bone_count"], seconds=round(t.seconds, 4))
        if not GOLDEN.exists():
            GOLDEN.write_text(json.dumps(first, indent=1, sort_keys=True) + "\n", encoding="utf-8")
            self.skipTest(f"golden file created at {GOLDEN}; review it and re-run")
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(json.dumps(first, sort_keys=True)), golden)

    def test_rest_matrices_match_the_pure_python_model(self):
        # The unit tests build RigData with a port of Blender's roll math: prove it is faithful.
        arm = bpy.data.objects["RigA"].data
        worst = 0.0
        for spec in rig_specs.fixture_a():
            expected = rig_specs.bone_rest_matrix(spec["head"], spec["tail"], spec["roll"])
            actual = arm.bones[spec["name"]].matrix_local
            for r in range(4):
                for c in range(4):
                    worst = max(worst, abs(expected[r][c] - actual[r][c]))
        self.assertLess(worst, 1e-5)
        mbtest.open_fixture("rig_fixture_b")
        arm_b = bpy.data.objects["RigB"].data
        for spec in rig_specs.fixture_b():
            expected = rig_specs.bone_rest_matrix(spec["head"], spec["tail"], spec["roll"])
            actual = arm_b.bones[spec["name"]].matrix_local
            for r in range(3):
                for c in range(3):
                    worst = max(worst, abs(expected[r][c] - actual[r][c]))
        self.assertLess(worst, 1e-5)

    def test_listing_and_missing_armature(self):
        mbtest.clear_user_profiles()  # profiles saved by other tests would be found by fingerprint (RF-004)
        data = self.assertOk(execute("list_characters"))
        self.assertEqual([c["character_id"] for c in data["characters"]], ["RigA"])
        self.assertEqual(data["characters"][0]["profile_status"], "none")
        bpy.ops.wm.read_factory_settings(use_empty=True)
        mbtest.ensure_enabled()
        self.assertEqual(self.assertOk(execute("list_characters"))["count"], 0)
        self.assertCode(execute("inspect_rig", {}, character_id="RigA"), "CHARACTER_NOT_FOUND")
