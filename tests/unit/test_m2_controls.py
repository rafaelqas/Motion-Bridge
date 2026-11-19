"""M2 controls: spread, thumb opposition, relax, contact fit, profile 1.0 -> 1.1 (RF-013, RF-014)."""

import copy
import json
import math
import unittest

import _paths  # noqa: F401
import helpers
from motionbridge_core import mathutil as mu
from motionbridge_core.anatomy import DEFAULT_RELAX
from motionbridge_core.hands import FingerControl, apply_relax, finger_rotations, pose_quaternions
from motionbridge_core.kinematics import ChainFK
from motionbridge_core.models import LONG_FINGERS
from motionbridge_core.profiles import has_hand_controls, runtime, validate_profile
from motionbridge_core.rig import build_profile, extend_profile, palm_frame, rig_fingerprint, profile_bones

LEGACY = helpers.ROOT / "tests" / "fixtures" / "profile_v1_0_rig_a.json"


def _frame(rig, profile, side):
    fingers = {f: d["joints"] for f, d in profile["sides"][side]["fingers"].items()}
    return palm_frame(rig, side, fingers)


class SpreadTests(unittest.TestCase):
    def test_spread_moves_fingertips_sideways_on_both_rigs_and_sides(self):
        for which in ("a", "b"):
            rig = helpers.fixture_rig(which)
            profile, _ = build_profile(rig, confirmed=True)
            rt = runtime(profile)
            rest = helpers.posed_tails(rig, {})
            for side in ("left", "right"):
                forward, across, normal = _frame(rig, profile, side)
                for finger, data in profile["sides"][side]["fingers"].items():
                    tip = data["joints"][-1]
                    away = across if finger in ("ring", "pinky") else mu.scale(across, -1.0)
                    for value, expected in ((1.0, 1.0), (-1.0, -1.0)):
                        posed = helpers.posed_tails(rig, pose_quaternions(rt, side, {finger: FingerControl(0.0, value)}))
                        move = mu.sub(posed[tip], rest[tip])
                        with self.subTest(rig=which, side=side, finger=finger, spread=value):
                            self.assertGreater(expected * mu.dot(move, away), 0.004)  # > 4 mm the right way
                            self.assertLess(abs(mu.dot(move, normal)), 0.002)  # stays in the palm plane

    def test_spread_zero_is_the_1_0_rotation(self):
        profile, _ = build_profile(helpers.fixture_rig("b"), confirmed=True)
        rt = runtime(profile)
        finger = rt.finger("right", "index")
        stripped = finger.__class__(**{**finger.__dict__, "spread": None, "opposition": None})
        for curl in (0.0, 0.3, 1.0):
            for a, b in zip(finger_rotations(finger, FingerControl(curl)), finger_rotations(stripped, curl)):
                self.assertLess(mu.q_angle(a, b), 1e-12)

    def test_spread_axis_is_the_other_principal_axis(self):
        profile, _ = build_profile(helpers.fixture_rig("a"), confirmed=True)
        index = profile["sides"]["right"]["fingers"]["index"]
        self.assertEqual(index["flex_axes_local"][0], [1.0, 0.0, 0.0])
        self.assertEqual(index["spread"]["axis_local"], [0.0, 0.0, 1.0])
        self.assertEqual(index["spread"]["joint_index"], 0)
        self.assertEqual(index["spread"]["confidence"], "high")

    def test_spread_limits_and_overrides(self):
        rig = helpers.fixture_rig("a")
        profile, _ = build_profile(rig, confirmed=True, joint_overrides={
            "right.index.0": {"spread_sign": -1, "spread_limits_rad": [-0.1, 0.2]}})
        spread = profile["sides"]["right"]["fingers"]["index"]["spread"]
        self.assertEqual(spread["limits_rad"], [-0.1, 0.2])
        self.assertIn("spread sign set by override", spread["reasons"])
        with self.assertRaises(ValueError):
            build_profile(rig, confirmed=True, joint_overrides={"right.index.1": {"spread_sign": 1}})
        with self.assertRaises(ValueError):
            build_profile(rig, confirmed=True, joint_overrides={"right.index.0": {"spread_limits_rad": [0.1, 0.2]}})
        rt = runtime(profile)
        self.assertAlmostEqual(rt.finger("right", "index").spread.angle(1.0), 0.2)
        self.assertAlmostEqual(rt.finger("right", "index").spread.angle(-0.5), -0.05)


class OppositionTests(unittest.TestCase):
    def test_opposition_brings_the_thumb_in_front_of_the_palm(self):
        for which in ("a", "b"):
            rig = helpers.fixture_rig(which)
            profile, _ = build_profile(rig, confirmed=True)
            rt = runtime(profile)
            for side in ("left", "right"):
                forward, across, normal = _frame(rig, profile, side)
                thumb = profile["sides"][side]["fingers"]["thumb"]
                tip = thumb["joints"][-1]
                rest_tip = helpers.posed_tails(rig, {})[tip]
                palmar, toward_pinky = [], []
                for amount in (0.0, 0.25, 0.5, 0.75, 1.0):
                    posed = helpers.posed_tails(rig, pose_quaternions(rt, side, {"thumb": FingerControl(0.0, 0.0, amount)}))
                    move = mu.sub(posed[tip], rest_tip)
                    palmar.append(mu.dot(move, normal))
                    toward_pinky.append(mu.dot(move, across))
                with self.subTest(rig=which, side=side):
                    # progressively in front of the palm and across it, toward the little finger
                    self.assertTrue(all(b > a for a, b in zip(palmar, palmar[1:])), palmar)
                    self.assertTrue(all(b > a for a, b in zip(toward_pinky, toward_pinky[1:])), toward_pinky)
                    self.assertGreater(palmar[-1], 0.02)
                    self.assertGreater(toward_pinky[-1], 0.02)
                    self.assertEqual(thumb["opposition"]["confidence"], "medium")

    def test_contact_fit_makes_thumb_and_index_tips_touch(self):
        for which in ("a", "b"):
            rig = helpers.fixture_rig(which)
            profile, _ = build_profile(rig, confirmed=True)
            rt = runtime(profile)
            for side in ("left", "right"):
                fit = profile["sides"][side]["contacts"]["thumb_index"]
                with self.subTest(rig=which, side=side):
                    self.assertLess(fit["relative_distance"], 0.03)
                    thumb = profile["sides"][side]["fingers"]["thumb"]["joints"][-1]
                    index = profile["sides"][side]["fingers"]["index"]["joints"][-1]
                    q = pose_quaternions(rt, side, {"thumb": FingerControl(fit["thumb_curl"], 0.0, fit["opposition"]),
                                                    "index": FingerControl(fit["index_curl"])})
                    tails = helpers.posed_tails(rig, q)
                    self.assertAlmostEqual(mu.length(mu.sub(tails[thumb], tails[index])), fit["distance"], delta=1e-4)

    def test_chain_fk_matches_full_forward_kinematics(self):
        rig = helpers.fixture_rig("b")
        profile, _ = build_profile(rig, confirmed=True)
        rt = runtime(profile)
        q = pose_quaternions(rt, "left", {"thumb": FingerControl(0.4, 0.3, 0.8), "index": FingerControl(0.7, -0.5)})
        fk = ChainFK(rig, q)
        full = helpers.posed_tails(rig, q)
        for bone, tail in fk.tails(q, q).items():
            self.assertLess(mu.length(mu.sub(tail, full[bone])), 1e-9)


class RelaxTests(unittest.TestCase):
    def test_relax_is_a_cascade_that_respects_ranges(self):
        relaxed = {f: apply_relax(f, FingerControl(), 1.0, runtime(build_profile(helpers.fixture_rig("a"), confirmed=True)[0])
                                  .relax_for("right")) for f in ("index", "middle", "ring", "pinky")}
        curls = [relaxed[f].curl for f in LONG_FINGERS]
        self.assertEqual(curls, sorted(curls))
        self.assertEqual(curls[0], DEFAULT_RELAX["curl"]["index"])
        rt = runtime(build_profile(helpers.fixture_rig("a"), confirmed=True)[0]).relax_for("right")
        self.assertEqual(apply_relax("index", FingerControl(1.0), 1.0, rt).curl, 1.0)
        self.assertEqual(apply_relax("index", FingerControl(0.3, 0.2), 0.0, rt), FingerControl(0.3, 0.2))
        self.assertLessEqual(apply_relax("pinky", FingerControl(0.0, 1.0), 1.0, rt).spread, 1.0)

    def test_relax_moves_every_mapped_finger(self):
        rt = runtime(build_profile(helpers.fixture_rig("a"), confirmed=True)[0])
        q = pose_quaternions(rt, "right", {}, relax=1.0)
        self.assertEqual(len(q), 15)
        self.assertGreater(mu.q_angle(q["pinky_02.R"], mu.IDENTITY_QUAT), mu.q_angle(q["index_02.R"], mu.IDENTITY_QUAT))


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.legacy = json.loads(LEGACY.read_text(encoding="utf-8"))
        self.rig = helpers.fixture_rig("a")

    def test_legacy_profile_is_read_as_1_1_without_controls(self):
        self.assertEqual(self.legacy["schema_version"], "1.0")
        profile = validate_profile(copy.deepcopy(self.legacy))
        self.assertEqual(profile["schema_version"], "1.1")
        self.assertFalse(has_hand_controls(profile))
        self.assertIsNone(runtime(profile).finger("right", "index").spread)
        # the fingerprint did not change with the profile format
        self.assertEqual(rig_fingerprint(self.rig, profile_bones(profile)), self.legacy["rig_fingerprint"])

    def test_extend_keeps_every_existing_value_and_adds_controls(self):
        extended, diag = extend_profile(self.rig, validate_profile(copy.deepcopy(self.legacy)))
        validate_profile(extended)
        self.assertTrue(has_hand_controls(extended))
        self.assertEqual(extended["profile_id"], self.legacy["profile_id"])
        self.assertEqual(extended["rig_fingerprint"], self.legacy["rig_fingerprint"])
        for side, side_data in self.legacy["sides"].items():
            for finger, data in side_data["fingers"].items():
                new = extended["sides"][side]["fingers"][finger]
                for key, value in data.items():
                    self.assertEqual(new[key], value, f"{side}.{finger}.{key}")
                self.assertIn("spread", new)
            self.assertIn("relax", extended["sides"][side])
            self.assertIn("thumb_index", extended["sides"][side]["contacts"])
        self.assertEqual(extended["sides"]["right"]["fingers"]["middle"]["flex_signs"], [-1, 1, -1])  # manual fix kept
        self.assertIn("right.thumb.opposition", diag["added"])
        again, diag2 = extend_profile(self.rig, extended)
        self.assertEqual(diag2["added"], [])
        self.assertEqual(again["sides"], extended["sides"])


if __name__ == "__main__":
    unittest.main()
