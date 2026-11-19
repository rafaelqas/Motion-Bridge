import unittest

import _paths  # noqa: F401
import helpers
import rig_specs
from motionbridge_core import mathutil as mu
from motionbridge_core.hands import pose_quaternions
from motionbridge_core.models import FINGERS, LONG_FINGERS, BoneInfo, RigData
from motionbridge_core.profiles import runtime, validate_profile
from motionbridge_core.rig import build_profile, detect_fingers, parse_bone_name, rig_fingerprint


class NameParsingTests(unittest.TestCase):
    def test_common_conventions(self):
        cases = {
            "index_01.L": ("left", "index", 1),
            "Index_02.R": ("right", "index", 2),
            "f_middle.03.L": ("left", "middle", 3),
            "mixamorig:RightHandPinky1": ("right", "pinky", 1),
            "J_Bip_L_Ring2": ("left", "ring", 2),
            "thumb.01.R": ("right", "thumb", 1),
            "LeftHandThumb3": ("left", "thumb", 3),
            "hand.L": ("left", None, None),
            "spine": (None, None, None),
            "Earring_L": ("left", None, None),
        }
        for name, (side, finger, seg) in cases.items():
            p = parse_bone_name(name)
            self.assertEqual((p.side, p.finger, p.segment), (side, finger, seg), name)
        self.assertEqual(parse_bone_name("DEF-f_index.01.L").role, "deform")


class DetectionTests(unittest.TestCase):
    def test_fixture_a_all_fingers_high_confidence(self):
        det = detect_fingers(helpers.fixture_rig("a"))
        for side, suffix in (("left", "L"), ("right", "R")):
            s = det["sides"][side]
            self.assertEqual(s["missing"], [])
            self.assertEqual(s["hand_bone"], f"hand.{suffix}")
            for finger in FINGERS:
                info = s["fingers"][finger]
                self.assertEqual(info["joints"], [f"{finger}_{i:02d}.{suffix}" for i in (1, 2, 3)])
                self.assertEqual(info["confidence"], "high", info["reasons"])

    def test_fixture_b_mixamo_names_exclude_tip_bones(self):
        det = detect_fingers(helpers.fixture_rig("b"))
        right = det["sides"]["right"]
        self.assertEqual(right["hand_bone"], "mixamorig:RightHand")
        self.assertEqual(right["fingers"]["index"]["joints"],
                         ["mixamorig:RightHandIndex1", "mixamorig:RightHandIndex2", "mixamorig:RightHandIndex3"])
        self.assertTrue(any("tip bone" in r for r in right["fingers"]["index"]["reasons"]))
        self.assertEqual(len(right["fingers"]["thumb"]["joints"]), 3)

    def test_side_from_position_and_constraints_lower_confidence(self):
        spec = [b for b in rig_specs.fixture_a() if not b["name"].endswith(".R")]
        renamed = []
        for b in spec:
            b = dict(b)
            b["name"] = b["name"].replace(".L", "")
            if b["parent"]:
                b["parent"] = b["parent"].replace(".L", "")
            renamed.append(b)
        rig = helpers.rig_from_spec("NoSides", renamed)
        det = detect_fingers(rig)
        info = det["sides"]["left"]["fingers"]["index"]
        self.assertEqual(info["side_source"], "position")
        self.assertEqual(info["confidence"], "medium")

        base = helpers.fixture_rig("a")
        bones = tuple(
            BoneInfo(**{**b.__dict__, "constraints": ("COPY_ROTATION",)}) if b.name == "index_02.L" else b
            for b in base.bones
        )
        constrained = RigData(character_id="C", bones=bones)
        det2 = detect_fingers(constrained)
        self.assertEqual(det2["sides"]["left"]["fingers"]["index"]["confidence"], "low")

    def test_fingerprint_stable_and_sensitive(self):
        a1 = helpers.fixture_rig("a")
        a2 = helpers.fixture_rig("a")
        self.assertEqual(rig_fingerprint(a1), rig_fingerprint(a2))
        spec = rig_specs.fixture_a()
        for b in spec:
            if b["name"] == "index_02.L":
                b["tail"] = (b["tail"][0] + 0.01, b["tail"][1], b["tail"][2])
        moved = helpers.rig_from_spec("RigA", spec)
        self.assertNotEqual(rig_fingerprint(a1), rig_fingerprint(moved))
        # Unrelated bones do not affect a profile-scoped fingerprint.
        self.assertEqual(rig_fingerprint(a1, ["index_01.R"]), rig_fingerprint(moved, ["index_01.R"]))


class CalibrationTests(unittest.TestCase):
    def _check_curl_direction(self, which: str) -> None:
        rig = helpers.fixture_rig(which)
        profile, _diag = build_profile(rig, confirmed=True)
        profile = validate_profile(profile)
        rt = runtime(profile)
        rest_tails = helpers.posed_tails(rig, {})
        for side in ("left", "right"):
            normal = mu.v3(profile["sides"][side]["palm_normal_armature"])
            for finger in FINGERS:
                fr = rt.finger(side, finger)
                self.assertIsNotNone(fr, f"{side}.{finger}")
                tip_bone = fr.joints[-1].bone
                base = rig.bone(fr.joints[0].bone).head
                displacement, reach = [], []
                for curl in (0.0, 0.25, 0.5, 1.0):
                    tails = helpers.posed_tails(rig, pose_quaternions(rt, side, {finger: curl}))
                    delta = mu.sub(tails[tip_bone], rest_tails[tip_bone])
                    displacement.append(mu.dot(delta, normal))
                    reach.append(mu.length(mu.sub(tails[tip_bone], base)))
                self.assertAlmostEqual(displacement[0], 0.0, places=9)
                # Direction: the first part of the curl moves the fingertip toward the palm side.
                self.assertGreater(displacement[1], 0.0, f"{which} {side}.{finger} does not bend toward the palm")
                self.assertGreater(displacement[2], 0.0, f"{which} {side}.{finger} does not bend toward the palm")
                # Progression: the finger shortens monotonically as it curls (0 -> 0.25 -> 0.5 -> 1).
                if finger in LONG_FINGERS:
                    self.assertTrue(all(b < a for a, b in zip(reach, reach[1:])), f"{which} {side}.{finger} {reach}")

    def test_fixture_a_flexion_moves_tips_toward_palm(self):
        self._check_curl_direction("a")

    def test_fixture_b_flexion_moves_tips_toward_palm(self):
        self._check_curl_direction("b")

    def test_palm_normals_point_down_in_t_pose(self):
        profile, _ = build_profile(helpers.fixture_rig("a"))
        for side in ("left", "right"):
            n = profile["sides"][side]["palm_normal_armature"]
            self.assertAlmostEqual(n[2], -1.0, places=6)

    def test_fixture_a_axes_are_local_x(self):
        profile, _ = build_profile(helpers.fixture_rig("a"))
        index = profile["sides"]["right"]["fingers"]["index"]
        self.assertEqual(index["flex_axes_local"], [[1.0, 0.0, 0.0]] * 3)
        self.assertEqual(index["flex_signs"], [-1, -1, -1])

    def test_overrides(self):
        rig = helpers.fixture_rig("a")
        with self.assertRaises(ValueError):
            build_profile(rig, mapping_overrides={"left.index": ["nope_01", "nope_02"]})
        profile, diag = build_profile(rig, joint_overrides={"left.index.1": {"flex_sign": 1, "flexion_limits_rad": [0.0, 1.0]}})
        index = profile["sides"]["left"]["fingers"]["index"]
        self.assertEqual(index["flex_signs"], [-1, 1, -1])
        self.assertEqual(index["flexion_limits_rad"][1], [0.0, 1.0])
        self.assertTrue(diag["overrides_applied"])
        removed, _ = build_profile(rig, mapping_overrides={"left.pinky": None})
        self.assertNotIn("pinky", removed["sides"]["left"]["fingers"])


if __name__ == "__main__":
    unittest.main()
