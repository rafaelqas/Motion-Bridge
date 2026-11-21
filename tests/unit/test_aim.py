import unittest

import _paths  # noqa: F401
from motionbridge_core.aim import finger_controls_at, window_weights
from motionbridge_core.gestures import gesture_target
from motionbridge_core.timeline import HandClip


class AimHelperTests(unittest.TestCase):
    def test_window_weights(self):
        w = window_weights([0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0], 0.0, 1.0, 2.0, 3.0)
        self.assertEqual((w[0], w[2], w[3], w[4], w[6]), (0.0, 1.0, 1.0, 1.0, 0.0))
        self.assertAlmostEqual(w[1], 0.5)
        self.assertAlmostEqual(w[5], 0.5)

    def test_finger_controls_at_reads_the_timeline(self):
        fist = HandClip("f", "gesture", "right", 0.0, 0.5, gesture_target("fist"), gesture="fist")
        spec = finger_controls_at([fist], "right", 1.0, ["thumb", "index", "middle"])
        self.assertGreater(spec["fingers"]["middle"]["curl"], 0.5)
        self.assertIn("thumb_opposition", spec)
        empty = finger_controls_at([], "right", 1.0, ["index"])
        self.assertEqual(empty["fingers"]["index"], {"curl": 0.0})


if __name__ == "__main__":
    unittest.main()
