import unittest

import _paths  # noqa: F401
from motionbridge_core.curves import (
    SMOOTHSTEP_BEZIER,
    PiecewiseChannel,
    TimeMap,
    Transition,
    cubic_bezier,
    ease,
    ease_in_out_cubic,
    smoothstep,
)


class CurveTests(unittest.TestCase):
    def test_easing_endpoints_midpoints_monotonic(self):
        for name in ("linear", "smoothstep", "ease_in_out_cubic"):
            self.assertEqual(ease(name, 0.0), 0.0)
            self.assertEqual(ease(name, 1.0), 1.0)
            self.assertAlmostEqual(ease(name, 0.5), 0.5, places=12)
            values = [ease(name, i / 100) for i in range(101)]
            self.assertTrue(all(b >= a - 1e-15 for a, b in zip(values, values[1:])), name)

    def test_smoothstep_equals_its_bezier_form(self):
        for i in range(101):
            u = i / 100
            self.assertAlmostEqual(cubic_bezier(u, *SMOOTHSTEP_BEZIER), smoothstep(u), places=9)

    def test_ease_in_out_cubic_formula(self):
        self.assertAlmostEqual(ease_in_out_cubic(0.25), 4 * 0.25 ** 3, places=15)
        self.assertAlmostEqual(ease_in_out_cubic(0.75), 1 - (2 - 1.5) ** 3 / 2, places=15)

    def test_bezier_requires_points(self):
        with self.assertRaises(ValueError):
            ease("bezier", 0.5)
        self.assertAlmostEqual(ease("bezier", 0.5, (0.25, 0.1, 0.25, 1.0)), cubic_bezier(0.5, 0.25, 0.1, 0.25, 1.0))

    def test_time_map_non_integer_fps(self):
        tm = TimeMap(30000.0, 1001.0, 1.0)
        for seconds in (0.0, 1.2, 3.75):
            self.assertAlmostEqual(tm.seconds(tm.frame(seconds)), seconds, places=12)
        self.assertAlmostEqual(tm.frame(1.001), 31.0, places=9)
        self.assertEqual(TimeMap(24, 1, 1).integer_frames(1.0, 1.5), list(range(25, 38)))

    def test_duration_preserved_across_fps(self):
        for fps in (24.0, 25.0, 60.0):
            tm = TimeMap(fps, 1.0, 1.0)
            self.assertAlmostEqual((tm.frame(2.65) - tm.frame(2.0)) / fps, 0.65, places=12)

    def test_piecewise_channel_holds_between_transitions(self):
        ch = PiecewiseChannel(0.0, [Transition(1.0, 2.0, 0.0, 1.0, "linear"), Transition(3.0, 4.0, 1.0, 0.2, "linear")])
        self.assertEqual(ch.value_at(0.5), 0.0)
        self.assertAlmostEqual(ch.value_at(1.5), 0.5)
        self.assertEqual(ch.value_at(2.5), 1.0)
        self.assertAlmostEqual(ch.value_at(3.5), 0.6)
        self.assertAlmostEqual(ch.value_at(9.0), 0.2)
        self.assertEqual(ch.time_range(), (1.0, 4.0))


if __name__ == "__main__":
    unittest.main()
