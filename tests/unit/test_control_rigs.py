"""Control rigs (Rigify): detection prefers animator controls; DEF/ORG/MCH chains are flagged (RF-014)."""

import json
import unittest

import _paths  # noqa: F401
import helpers
from motionbridge_core import mathutil as mu
from motionbridge_core.hands import FingerControl, pose_quaternions
from motionbridge_core.models import RigData
from motionbridge_core.profiles import runtime, validate_profile
from motionbridge_core.rig import build_profile, detect_fingers, palm_frame

RIGIFY = helpers.ROOT / "tests" / "fixtures" / "rig_fixture_c_hands.rigdata.json"


def rigify_rig() -> RigData:
    return RigData.from_dict(json.loads(RIGIFY.read_text(encoding="utf-8")))


class RigifyDetectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rig = rigify_rig()
        cls.profile, cls.diag = build_profile(cls.rig, confirmed=True)
        validate_profile(cls.profile)

    def test_fingers_map_to_the_fk_controls(self):
        for side, suffix in (("left", "L"), ("right", "R")):
            fingers = self.profile["sides"][side]["fingers"]
            self.assertEqual(fingers["index"]["joints"], [f"f_index.0{i}.{suffix}" for i in (1, 2, 3)])
            self.assertEqual(fingers["thumb"]["joints"], [f"thumb.0{i}.{suffix}" for i in (1, 2, 3)])
            self.assertEqual(self.profile["sides"][side]["hand_bone"], f"DEF-hand.{suffix}")
            for name, data in fingers.items():
                with self.subTest(side=side, finger=name):
                    self.assertFalse(any(j.startswith(("ORG-", "DEF-", "MCH-")) for j in data["joints"]))
                    self.assertIn("animator controls (custom shapes)", data["reasons"])
                    self.assertEqual(data["confidence"], "medium" if name == "thumb" else "high")

    def test_helper_bones_between_controls_do_not_break_chains(self):
        # f_index.02.L's parent is MCH-f_index.02_drv.L, not f_index.01.L
        self.assertEqual(self.rig.bone("f_index.02.L").parent, "MCH-f_index.02_drv.L")
        detection = detect_fingers(self.rig)
        self.assertEqual(detection["sides"]["left"]["missing"], [])

    def test_constrained_deform_chain_is_flagged(self):
        profile, _ = build_profile(self.rig, sides=["left"], confirmed=True,
                                   mapping_overrides={"left.index": ["DEF-f_index.01.L", "DEF-f_index.02.L", "DEF-f_index.03.L"]})
        index = profile["sides"]["left"]["fingers"]["index"]
        self.assertEqual(index["confidence"], "high")  # an explicit override is trusted...
        detection = detect_fingers(self.rig)
        # ...but detection never prefers the DEF chain, whose rotation is copied from ORG bones.
        self.assertNotIn("DEF-", detection["sides"]["left"]["fingers"]["index"]["joints"][0])

    def test_spread_and_opposition_work_on_the_controls(self):
        rt = runtime(self.profile)
        rest = helpers.posed_tails(self.rig, {})
        for side in ("left", "right"):
            fingers = {f: d["joints"] for f, d in self.profile["sides"][side]["fingers"].items()}
            forward, across, normal = palm_frame(self.rig, side, fingers)
            tip = fingers["pinky"][-1]
            posed = helpers.posed_tails(self.rig, pose_quaternions(rt, side, {"pinky": FingerControl(0.0, 1.0)}))
            self.assertGreater(mu.dot(mu.sub(posed[tip], rest[tip]), across), 0.004)
            fit = self.profile["sides"][side]["contacts"]["thumb_index"]
            self.assertLess(fit["relative_distance"], 0.08)
            self.assertEqual(self.profile["sides"][side]["fingers"]["thumb"]["opposition"]["confidence"], "medium")


if __name__ == "__main__":
    unittest.main()
