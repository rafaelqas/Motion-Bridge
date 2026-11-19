"""MB-002 and RF-003..RF-006: detection, calibration, real-Blender flex direction, persistence."""

import bpy

import mbtest
from mbtest import BlenderTestCase, execute

FINGERS = ("thumb", "index", "middle", "ring", "pinky")


class CalibrationTests(BlenderTestCase):
    def _flex_check(self, character: str) -> dict:
        """Curl each finger in a preview and measure fingertips with Blender's own pose evaluation."""
        obj = bpy.data.objects[character]
        profile = self.calibrate(character)["profile"]
        mu = mbtest.core("mathutil")
        before = mbtest.pose_snapshot(obj)
        results = {}
        for side, side_data in profile["sides"].items():
            normal = tuple(side_data["palm_normal_armature"])
            for finger, data in side_data["fingers"].items():
                tip_bone = data["joints"][-1]
                base = tuple(obj.data.bones[data["joints"][0]].head_local)
                bpy.context.view_layer.update()
                rest_tip = tuple(obj.pose.bones[tip_bone].tail)
                disp, reach = [], []
                for curl in (0.0, 0.25, 0.5, 1.0):
                    self.assertOk(execute("set_semantic_pose", {"side": side, "fingers": {finger: {"curl": curl}}},
                                          character_id=character))
                    bpy.context.view_layer.update()
                    tip = tuple(obj.pose.bones[tip_bone].tail)
                    disp.append(mu.dot(mu.sub(tip, rest_tip), normal))
                    reach.append(mu.length(mu.sub(tip, base)))
                results[f"{side}.{finger}"] = (disp, reach)
                self.assertAlmostEqual(disp[0], 0.0, places=5)
                self.assertGreater(disp[1], 0.0, f"{character} {side}.{finger} bends away from the palm")
                self.assertGreater(disp[2], 0.0, f"{character} {side}.{finger} bends away from the palm")
                if finger != "thumb":
                    self.assertTrue(all(b < a for a, b in zip(reach, reach[1:])), f"{character} {side}.{finger}: {reach}")
        self.assertOk(execute("cancel_preview", {"all": True}))
        self.assertEqual(mbtest.pose_snapshot(obj), before)
        return results

    def test_fixture_a_detection_and_flex_direction(self):
        mbtest.open_fixture("rig_fixture_a")
        proposal = self.assertOk(execute("propose_rig_profile", {}, character_id="RigA"))
        self.assertFalse(proposal["needs_review"])
        right = proposal["profile"]["sides"]["right"]["fingers"]
        self.assertEqual(right["index"]["joints"], ["index_01.R", "index_02.R", "index_03.R"])
        self.assertEqual(right["index"]["flex_axes_local"], [[1.0, 0.0, 0.0]] * 3)
        self.assertEqual(right["index"]["flex_signs"], [-1, -1, -1])
        self.assertEqual(len(self._flex_check("RigA")), 10)

    def test_fixture_b_detection_and_flex_direction(self):
        mbtest.open_fixture("rig_fixture_b")
        proposal = self.assertOk(execute("propose_rig_profile", {}, character_id="RigB"))
        left = proposal["profile"]["sides"]["left"]["fingers"]
        self.assertEqual(left["pinky"]["joints"], ["mixamorig:LeftHandPinky1", "mixamorig:LeftHandPinky2",
                                                   "mixamorig:LeftHandPinky3"])
        self.assertEqual(left["pinky"]["rotation_modes"], ["XYZ"] * 3)
        self.assertEqual(len(self._flex_check("RigB")), 10)

    def test_profile_persists_in_blend_and_user_dir(self):
        mbtest.open_fixture("rig_fixture_a")
        resp = execute("calibrate_rig", {"save_to_user_dir": True}, character_id="RigA")
        self.assertOk(resp)
        arts = {a["type"]: a for a in resp["artifacts"]}
        self.assertIn("text", arts)
        self.assertIn("profile_file", arts)
        self.assertTrue(arts["profile_file"]["name"].endswith(".json"))
        path = mbtest.save_as("calibrated_a.blend")
        mbtest.reopen(path)
        listing = self.assertOk(execute("list_characters"))
        self.assertEqual(listing["characters"][0]["profile_status"], "calibrated")
        # Same rig without the embedded copy: the user-directory profile is found by fingerprint.
        mbtest.open_fixture("rig_fixture_a")
        listing = self.assertOk(execute("list_characters"))
        self.assertEqual(listing["characters"][0]["profile_status"], "calibrated")

    def test_manual_mapping_correction(self):
        mbtest.open_fixture("rig_fixture_a")
        wrong = self.calibrate("RigA", mapping_overrides={"right.index": ["middle_01.R", "middle_02.R", "middle_03.R"]},
                               save_to_user_dir=False)
        self.assertEqual(wrong["profile"]["sides"]["right"]["fingers"]["index"]["joints"][0], "middle_01.R")
        fixed = self.calibrate("RigA", mapping_overrides={"right.index": ["index_01.R", "index_02.R", "index_03.R"]},
                               save_to_user_dir=False)
        self.assertEqual(fixed["profile"]["sides"]["right"]["fingers"]["index"]["joints"][0], "index_01.R")
        self.assertTrue(any("override" in r for r in fixed["profile"]["sides"]["right"]["fingers"]["index"]["reasons"]))
