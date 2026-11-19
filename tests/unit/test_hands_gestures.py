import math
import unittest

import _paths  # noqa: F401
import helpers
from motionbridge_core import mathutil as mu
from motionbridge_core.errors import MBError
from motionbridge_core.gestures import GESTURES, gesture_target
from motionbridge_core.hands import (
    channels_to_quaternion,
    curl_to_angles,
    joint_angle_from_quaternion,
    joint_quaternion,
    quaternion_to_channels,
)
from motionbridge_core.profiles import runtime
from motionbridge_core.rig import build_profile


class HandKinematicsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        profile, _ = build_profile(helpers.fixture_rig("a"), confirmed=True)
        cls.rt = runtime(profile)

    def test_curl_maps_to_calibrated_range(self):
        finger = self.rt.finger("right", "index")
        lo = [j.lo for j in finger.joints]
        hi = [j.hi for j in finger.joints]
        self.assertEqual(curl_to_angles(finger, 0.0), lo)
        for got, want in zip(curl_to_angles(finger, 1.0), hi):
            self.assertAlmostEqual(got, want, places=12)
        for got, a, b in zip(curl_to_angles(finger, 0.5), lo, hi):
            self.assertAlmostEqual(got, (a + b) / 2, places=12)
        self.assertEqual(curl_to_angles(finger, 1.7), curl_to_angles(finger, 1.0))  # defensive clamp

    def test_joint_angle_inverse(self):
        joint = self.rt.finger("left", "middle").joints[1]
        for angle in (0.0, 0.3, 1.2):
            q = joint_quaternion(joint, angle)
            self.assertAlmostEqual(joint_angle_from_quaternion(joint, q), angle, places=9)

    def test_rotation_mode_conversions_round_trip(self):
        q = mu.q_from_axis_angle((0.3, 0.1, 0.9), 0.9)
        for mode in ("QUATERNION", "AXIS_ANGLE", "XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX"):
            values = quaternion_to_channels(q, mode)
            back = channels_to_quaternion(values, mode)
            self.assertLess(math.degrees(mu.q_angle(q, back)), 1e-7, mode)

    def test_quaternion_hemisphere_continuity(self):
        prev = (-1.0, 0.0, 0.0, 0.0)
        values = quaternion_to_channels(mu.IDENTITY_QUAT, "QUATERNION", prev)
        self.assertLess(values[0], 0.0)


class GestureTests(unittest.TestCase):
    def test_presets(self):
        self.assertEqual(set(GESTURES), {"open_hand", "fist", "point", "thumbs_up", "relaxed", "spread", "pinch", "ok",
                                         "peace", "grip", "count", "wave_fingers"})
        self.assertEqual({g for g, d in GESTURES.items() if d.since == "1.0"}, {"open_hand", "fist", "point", "thumbs_up"})
        self.assertEqual(gesture_target("open_hand"), {f: 0.0 for f in ("thumb", "index", "middle", "ring", "pinky")})
        fist = gesture_target("fist", 0.85)
        self.assertAlmostEqual(fist["index"], 0.85)
        self.assertAlmostEqual(fist["thumb"], 0.75 * 0.85)
        point = gesture_target("point", 1.0)
        self.assertEqual(point["index"], 0.0)
        self.assertEqual(point["middle"], 1.0)
        mid_point = gesture_target("point", 1.0, "middle")
        self.assertEqual(mid_point["middle"], 0.0)
        self.assertEqual(mid_point["index"], 1.0)
        thumbs = gesture_target("thumbs_up", 1.0)
        self.assertEqual(thumbs["thumb"], 0.0)
        self.assertEqual(thumbs["pinky"], 1.0)

    def test_invalid_inputs(self):
        with self.assertRaises(MBError) as ctx:
            gesture_target("point", 1.0, "thumb")
        self.assertEqual(ctx.exception.code, "INVALID_PARAMETER")
        with self.assertRaises(MBError):
            gesture_target("wave", 1.0)
        with self.assertRaises(MBError):
            gesture_target("fist", 1.5)


if __name__ == "__main__":
    unittest.main()
