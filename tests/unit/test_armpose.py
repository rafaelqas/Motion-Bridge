"""move_arm (schema 1.10): keys, timing and interpolation, pure Python."""

import math
import unittest

import _paths  # noqa: F401
from motionbridge_core import armpose
from motionbridge_core.errors import MBError


def key(t, f=0.0, o=0.0, u=-0.9, **kw):
    return dict({"seconds": t, "hand": {"forward": f, "out": o, "up": u}}, **kw)


class ArmPoseTests(unittest.TestCase):
    def test_defaults_and_order(self):
        keys = armpose.check_keys([key(1.0), key(1.5, palm="up", pass_through=True), {"seconds": 2.0, "point": [0, 1, 2]}])
        self.assertEqual(keys[0]["elbow"], armpose.DEFAULT_ELBOW)
        k2 = armpose.check_keys([key(1.0, elbow="out"), key(2.0, elbow={"up": 1, "out": 0.5})])
        self.assertEqual((k2[0]["elbow"], k2[1]["elbow"]), ((0.0, 1.0, 0.0), (0.0, 0.5, 1.0)))
        self.assertEqual((keys[0]["palm"], keys[1]["palm"]), ("neutral", "up"))
        self.assertEqual(keys[0]["hand"], (0.0, 0.0, -0.9))
        self.assertEqual(keys[2]["point"], [0.0, 1.0, 2.0])

    def test_bad_keys_are_refused(self):
        for keys, reason in (([key(1.0), key(0.5)], "not_in_order"), ([key(1.0), key(1.005)], "not_in_order"),
                             ([{"seconds": 1.0}], "no_place")):
            with self.assertRaises(MBError) as cm:
                armpose.check_keys(keys)
            self.assertEqual(cm.exception.details["reason"], reason)
        with self.assertRaises(MBError):
            armpose.check_keys([])

    def test_window(self):
        keys = armpose.check_keys([key(1.0), key(2.0)])
        start, a, b, end = armpose.window(keys, 0.3, 0.4, hold=False)
        self.assertEqual((round(start, 6), a, b, round(end, 6)), (0.7, 1.0, 2.0, 2.4))
        _s, _a, _b, end_h = armpose.window(keys, 0.3, 0.4, hold=True)
        self.assertEqual(end_h, 2.0)
        self.assertEqual(armpose.window(armpose.check_keys([key(0.1)]), 0.3, 0.4, False)[0], 0.0)  # never before 0 s

    def test_interpolation_stops_at_keys_and_flows_through(self):
        keys = armpose.check_keys([key(0.0), key(1.0, pass_through=True), key(2.0)])
        ch = {"x": [0.0, 1.0, 2.0]}
        self.assertEqual(armpose.interpolate(keys, ch, 0.0)["x"], 0.0)
        self.assertAlmostEqual(armpose.interpolate(keys, ch, 1.0)["x"], 1.0)
        self.assertEqual(armpose.interpolate(keys, ch, 5.0)["x"], 2.0)  # holds the last key
        # flat at the first key (it starts from rest), moving through the middle one
        eps = 1e-3
        v0 = (armpose.interpolate(keys, ch, eps)["x"] - 0.0) / eps
        v1 = (armpose.interpolate(keys, ch, 1.0 + eps)["x"] - armpose.interpolate(keys, ch, 1.0 - eps)["x"]) / (2 * eps)
        self.assertLess(abs(v0), 0.01)
        self.assertAlmostEqual(v1, 1.0, places=2)
        stop = armpose.check_keys([key(0.0), key(1.0), key(2.0)])
        v_stop = (armpose.interpolate(stop, ch, 1.0 + eps)["x"] - armpose.interpolate(stop, ch, 1.0 - eps)["x"]) / (2 * eps)
        self.assertLess(abs(v_stop), 0.01)
        # the orientation eases the same way
        self.assertEqual(armpose.orientation_u(stop, 0.5), (0, 0.5))
        i, u = armpose.orientation_u(keys, 1.5)
        self.assertEqual(i, 1)
        self.assertGreater(u, 0.5)  # leaves the middle key moving, so it is ahead of a stop

    def test_elbow_fold_limit(self):
        self.assertAlmostEqual(armpose.min_elbow_distance(1.0, 1.0, 0.0), 2.0)
        self.assertAlmostEqual(armpose.min_elbow_distance(1.0, 1.0, 150.0), 2 * math.sin(math.radians(15.0)))


if __name__ == "__main__":
    unittest.main()
