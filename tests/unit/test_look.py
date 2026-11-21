import unittest

import _paths  # noqa: F401
import helpers
from motionbridge_core.errors import MBError
from motionbridge_core.look import build_look_record, detect_head_chain, key_times, look_weight
from motionbridge_core.models import BoneInfo, RigData


def rig_from_names(spec):
    """spec: [(name, parent, head_xyz)] -> RigData with simple rest bones."""
    children = {}
    for name, parent, _h in spec:
        children.setdefault(parent, []).append(name)
    bones = []
    for name, parent, head in spec:
        tail = (head[0], head[1], head[2] + 0.1)
        bones.append(BoneInfo(name, parent, tuple(children.get(name, [])), head, tail, 0.1,
                              ((1, 0, 0, head[0]), (0, 1, 0, head[1]), (0, 0, 1, head[2]), (0, 0, 0, 1))))
    return RigData("R", tuple(bones))


class HeadChainTests(unittest.TestCase):
    def test_fixture_a_and_mixamo(self):
        a = detect_head_chain(helpers.fixture_rig("a"))
        self.assertEqual((a["head"], a["neck"], a["eyes"]), ("head", ["neck"], []))
        self.assertEqual(a["forward"], (0.0, -1.0, 0.0))
        self.assertEqual(a["forward_source"], "default_-Y")
        b = detect_head_chain(helpers.fixture_rig("b"))
        self.assertEqual((b["head"], b["neck"]), ("mixamorig:Head", ["mixamorig:Neck"]))

    def test_mimic_style_names_with_sockets_and_lids(self):
        rig = rig_from_names([
            ("spine_04", None, (0, 0, 1.0)), ("neck_01", "spine_04", (0, 0, 1.2)), ("neck_02", "neck_01", (0, 0, 1.25)),
            ("neck_03", "neck_02", (0, 0, 1.3)), ("head", "neck_03", (0, 0, 1.35)),
            ("eye_socketbase_r", "head", (-0.05, -0.1, 1.45)), ("eye_r", "eye_socketbase_r", (-0.05, -0.12, 1.45)),
            ("eyelid_r", "eye_r", (-0.05, -0.12, 1.46)),
            ("eye_socketbase_l", "head", (0.05, -0.1, 1.45)), ("eye_l", "eye_socketbase_l", (0.05, -0.12, 1.45)),
            ("headtop_end", "head", (0, 0, 1.6)),
        ])
        chain = detect_head_chain(rig)
        self.assertEqual(chain["head"], "head")
        self.assertEqual(chain["neck"], ["neck_01", "neck_02", "neck_03"])
        self.assertEqual(chain["eyes"], ["eye_l", "eye_r"])
        self.assertEqual(chain["forward_source"], "eyes")
        self.assertAlmostEqual(chain["forward"][1], -1.0)
        self.assertEqual(chain["confidence"], "high")

    def test_vrm_names_and_character_facing_plus_y(self):
        rig = rig_from_names([
            ("J_Bip_C_Neck", None, (0, 0, 1.3)), ("J_Bip_C_Head", "J_Bip_C_Neck", (0, 0, 1.4)),
            ("J_Adj_L_FaceEye", "J_Bip_C_Head", (0.03, 0.08, 1.5)), ("J_Adj_R_FaceEye", "J_Bip_C_Head", (-0.03, 0.08, 1.5)),
        ])
        chain = detect_head_chain(rig)
        self.assertEqual(chain["eyes"], ["J_Adj_L_FaceEye", "J_Adj_R_FaceEye"])
        self.assertAlmostEqual(chain["forward"][1], 1.0)

    def test_overrides_and_missing_head(self):
        rig = rig_from_names([("root", None, (0, 0, 0)), ("skull", "root", (0, 0, 1))])
        with self.assertRaises(MBError) as err:
            detect_head_chain(rig)
        self.assertEqual(err.exception.code, "UNSUPPORTED_RIG")
        chain = detect_head_chain(rig, {"head": "skull"})
        self.assertEqual((chain["head"], chain["neck"]), ("skull", []))
        with self.assertRaises(MBError):
            detect_head_chain(rig, {"head": "nope"})


class LookCurveTests(unittest.TestCase):
    def test_weights_ease_in_hold_and_out(self):
        self.assertEqual(look_weight(1.0, 1.0, 3.0, 0.3, 0.3), 0.0)
        self.assertEqual(look_weight(2.0, 1.0, 3.0, 0.3, 0.3), 1.0)
        self.assertEqual(look_weight(3.0, 1.0, 3.0, 0.3, 0.3), 0.0)
        self.assertAlmostEqual(look_weight(1.15, 1.0, 3.0, 0.3, 0.3), 0.5)

    def test_weights_wait_until_the_target_leaves_the_head(self):
        from motionbridge_core.look import look_weights
        times = [i * 0.1 for i in range(21)]  # 0..2 s
        w = look_weights(times, 0.0, 2.0, 0.3, 0.3, blocked=[0.4, 0.5, 0.6])
        self.assertEqual(w[4:7], [0.0, 0.0, 0.0])
        self.assertEqual(w[7], 0.0)  # first free key after the target left: still neutral, no snap in between
        self.assertGreater(w[8], 0.0)
        self.assertEqual(w[10], 1.0)  # eased in over 0.3 s from 0.7
        self.assertEqual(w[3], 0.0)  # last free key before it reached the head

    def test_key_times_cover_the_window(self):
        times = key_times(1.0, 2.0, 24.0, 2)
        self.assertEqual(times[0], 1.0)
        self.assertEqual(times[-1], 2.0)
        self.assertEqual(len(times), 13)

    def test_record_is_identity_at_both_ends(self):
        quarter = [0.9238795, 0.0, 0.0, 0.3826834]  # 45 degrees about Z
        rec = build_look_record("l1", "Hat", ["head"], {"head": "QUATERNION"}, [0.0, 0.5, 1.0],
                                [{"head": quarter}] * 3, [0.0, 1.0, 0.0], {})
        self.assertEqual(rec["keys"][0]["bones"]["head"], [1.0, 0.0, 0.0, 0.0])
        self.assertEqual(rec["keys"][-1]["bones"]["head"], [1.0, 0.0, 0.0, 0.0])
        self.assertAlmostEqual(rec["keys"][1]["bones"]["head"][3], 0.3826834, places=6)
        self.assertEqual((rec["kind"], rec["side"], rec["arm_mode"]), ("look", "head", "layer"))


if __name__ == "__main__":
    unittest.main()
