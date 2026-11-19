import math
import random
import unittest

import _paths  # noqa: F401
from motionbridge_core import mathutil as mu


class MathUtilTests(unittest.TestCase):
    def test_axis_angle_rotates_vectors_right_handed(self):
        q = mu.q_from_axis_angle((0.0, 0.0, 1.0), math.pi / 2)
        v = mu.q_rotate(q, (1.0, 0.0, 0.0))
        for got, want in zip(v, (0.0, 1.0, 0.0)):
            self.assertAlmostEqual(got, want, places=12)

    def test_quaternion_matrix_round_trip(self):
        rng = random.Random(7)
        for _ in range(50):
            q = mu.q_normalize([rng.uniform(-1, 1) for _ in range(4)])
            back = mu.mat3_to_q(mu.q_to_mat3(q))
            self.assertLess(mu.q_angle(q, back), 1e-9)

    def test_euler_round_trip_all_orders(self):
        rng = random.Random(11)
        for order in mu.EULER_ORDERS:
            for _ in range(40):
                e = (rng.uniform(-1.4, 1.4), rng.uniform(-1.4, 1.4), rng.uniform(-1.4, 1.4))
                q = mu.euler_to_q(e, order)
                e2 = mu.q_to_euler(q, order)
                q2 = mu.euler_to_q(e2, order)
                self.assertLess(mu.q_angle(q, q2), 1e-9, order)

    def test_euler_order_semantics_match_blender(self):
        # 'XYZ' applies X first: R = Rz @ Ry @ Rx
        ex, ey, ez = 0.3, -0.2, 0.5
        q = mu.euler_to_q((ex, ey, ez), "XYZ")
        rx = mu.q_from_axis_angle((1, 0, 0), ex)
        ry = mu.q_from_axis_angle((0, 1, 0), ey)
        rz = mu.q_from_axis_angle((0, 0, 1), ez)
        manual = mu.q_mul(rz, mu.q_mul(ry, rx))
        self.assertLess(mu.q_angle(q, manual), 1e-12)

    def test_compatible_euler_avoids_jumps(self):
        prev = (0.0, 0.0, 3.0)
        q = mu.euler_to_q((0.0, 0.0, 3.3), "XYZ")
        e = mu.q_to_euler(q, "XYZ", prev)
        self.assertAlmostEqual(e[2], 3.3, places=9)

    def test_axis_angle_round_trip_and_continuity(self):
        q = mu.q_from_axis_angle((0.0, 0.0, 1.0), 0.8)
        angle, axis = mu.q_to_axis_angle(q)
        self.assertAlmostEqual(angle, 0.8, places=12)
        angle2, axis2 = mu.q_to_axis_angle(q, previous_axis=(0.0, 0.0, -1.0))
        self.assertAlmostEqual(angle2, -0.8, places=12)
        self.assertAlmostEqual(axis2[2], -1.0, places=12)

    def test_slerp_and_nlerp(self):
        a = mu.IDENTITY_QUAT
        b = mu.q_from_axis_angle((1, 0, 0), math.radians(100))
        mid = mu.q_slerp(a, b, 0.5)
        self.assertAlmostEqual(math.degrees(mu.q_angle(a, mid)), 50.0, places=9)
        self.assertAlmostEqual(math.degrees(mu.q_angle(a, mu.q_nlerp(a, b, 0.5))), 50.0, places=9)

    def test_round_seq_has_no_negative_zero(self):
        self.assertEqual(mu.round_seq([-0.0000001, 1.23456789]), [0.0, 1.234568])
        self.assertEqual(str(mu.round_seq([-0.0])[0]), "0.0")


if __name__ == "__main__":
    unittest.main()
