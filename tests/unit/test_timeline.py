import math
import unittest

import _paths  # noqa: F401
import helpers
from motionbridge_core import mathutil as mu
from motionbridge_core.curves import TimeMap
from motionbridge_core.errors import MBError
from motionbridge_core.gestures import gesture_target
from motionbridge_core.hands import channels_to_quaternion
from motionbridge_core.profiles import runtime
from motionbridge_core.rig import build_profile
from motionbridge_core.timeline import (
    HandClip,
    build_channels,
    expected_joint_values,
    find_conflicts,
    plan_keys,
    validate_clip_timing,
)


def gesture_clip(op, gesture, start, duration, side="right", easing="ease_in_out_cubic", stagger=0.0, bezier=None):
    return HandClip(op, "gesture", side, start, duration, gesture_target(gesture), easing=easing, stagger=stagger,
                    gesture=gesture, bezier=bezier)


def max_fidelity_error(clips, rt, tm, keying):
    fcurves, _rng, _bones = plan_keys(clips, rt, tm, keying)
    frames = [tm.frame(0) + i * 0.25 for i in range(int(tm.rate * 6) * 4)]
    if keying == "bake":
        frames = list(range(int(tm.frame(0)), int(tm.frame(5)) + 1))
    expected = expected_joint_values(clips, rt, tm, frames)
    by_bone = {}
    for fc in fcurves:
        by_bone.setdefault(fc.group, []).append(fc)
    modes = {j.bone: j.rotation_mode for fr in rt.fingers.values() for j in fr.joints}
    worst = 0.0
    for bone, quats in expected.items():
        curves = sorted(by_bone[bone], key=lambda f: f.index)
        for k, frame in enumerate(frames):
            values = [helpers.evaluate_keys(fc.keys, frame) for fc in curves]
            actual = channels_to_quaternion(values, modes[bone])
            worst = max(worst, math.degrees(mu.q_angle(quats[k], actual)))
    return worst, fcurves


class TimelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rt_a = runtime(build_profile(helpers.fixture_rig("a"), confirmed=True)[0])
        cls.rt_b = runtime(build_profile(helpers.fixture_rig("b"), confirmed=True)[0])
        cls.tm = TimeMap(24.0, 1.0, 1.0)

    def test_hash_is_semantic(self):
        a = gesture_clip("x", "fist", 1.0, 0.5)
        b = gesture_clip("y", "fist", 1.0, 0.5)
        c = gesture_clip("x", "fist", 1.0, 0.6)
        self.assertEqual(a.clip_hash, b.clip_hash)
        self.assertNotEqual(a.clip_hash, c.clip_hash)
        self.assertEqual(HandClip.from_dict(a.to_dict()).clip_hash, a.clip_hash)

    def test_conflicts_overlap_but_not_touching(self):
        a = gesture_clip("a", "fist", 1.0, 1.0)
        touching = gesture_clip("b", "point", 2.0, 1.0)
        overlap = gesture_clip("c", "point", 1.5, 1.0)
        other_side = gesture_clip("d", "point", 1.5, 1.0, side="left")
        self.assertEqual(find_conflicts([a, touching]), [])
        self.assertEqual(find_conflicts([a, other_side]), [])
        conflicts = find_conflicts([a, overlap])
        self.assertEqual(conflicts[0]["operation_ids"], ["a", "c"])
        self.assertEqual(len(conflicts[0]["channels"]), 5)

    def test_sequence_from_values(self):
        clips = [gesture_clip("a", "fist", 1.0, 1.0), gesture_clip("b", "point", 2.0, 1.0)]
        ch = build_channels(clips)[("right", "curl.index")]
        self.assertEqual(ch.value_at(0.0), 0.0)
        self.assertEqual(ch.value_at(2.0), 1.0)
        self.assertEqual(ch.value_at(3.5), 0.0)
        middle = build_channels(clips)[("right", "curl.middle")]
        self.assertEqual(middle.value_at(2.5), 1.0)  # stays closed while index extends

    def test_sparse_keys_and_back_to_back_merge(self):
        clips = [gesture_clip("a", "fist", 1.0, 1.0), gesture_clip("b", "point", 2.0, 1.0)]
        fcurves, frame_range, bones = plan_keys(clips, self.rt_a, self.tm, "sparse")
        index_w = [fc for fc in fcurves if fc.group == "index_01.R" and fc.index == 0][0]
        self.assertEqual([k.frame for k in index_w.keys], [25.0, 49.0, 73.0])
        self.assertEqual([k.interpolation for k in index_w.keys], ["CUBIC", "CUBIC", "LINEAR"])
        self.assertEqual(index_w.keys[0].easing, "EASE_IN_OUT")
        self.assertEqual(frame_range, (25.0, 73.0))
        self.assertEqual(len(fcurves), 15 * 4)
        self.assertIn("thumb_03.R", bones)

    def test_nearly_touching_clips_share_one_key(self):
        # a clip stored with 4 decimals ends 0.001 frame before the next one starts: Blender would merge the two
        # keys and keep the wrong interpolation, so the planner writes one key there
        clips = [gesture_clip("a", "fist", 1.0, 0.2333), gesture_clip("b", "point", 1.2333333, 1.0)]
        fcurves, _rng, _bones = plan_keys(clips, self.rt_a, self.tm, "sparse")
        frames = [k.frame for fc in fcurves for k in fc.keys]
        ordered = sorted(set(round(f, 6) for f in frames))
        self.assertTrue(all(b - a >= 0.01 for a, b in zip(ordered, ordered[1:])), ordered)
        self.assertLess(max_fidelity_error(clips, self.rt_a, self.tm, "sparse")[0], 2.5)

    def test_fidelity_quaternion_sparse_and_bake(self):
        clips = [gesture_clip("a", "fist", 1.0, 0.6), gesture_clip("b", "thumbs_up", 2.0, 0.5)]
        worst, _ = max_fidelity_error(clips, self.rt_a, self.tm, "sparse")
        self.assertLess(worst, 1.5)  # nlerp of component-wise eased keys vs exact angle progression
        worst_bake, _ = max_fidelity_error(clips, self.rt_a, self.tm, "bake")
        self.assertLess(worst_bake, 1e-6)

    def test_euler_non_principal_axis_segments_are_refined(self):
        # Fixture B finger frames are twisted 40 deg from the hinge: component-wise Euler
        # interpolation would drift ~9 deg, so those segments must get per-frame keys.
        clips = [gesture_clip("a", "fist", 1.0, 0.6, side="left")]
        worst, fcurves = max_fidelity_error(clips, self.rt_b, self.tm, "sparse")
        long_finger_curves = [fc for fc in fcurves if "Thumb" not in fc.group]
        self.assertTrue(all("rotation_euler" in fc.data_path for fc in long_finger_curves))
        self.assertGreater(len(long_finger_curves[0].keys), 2)
        self.assertLess(worst, 2.0)
        fixture_a_curves = plan_keys(clips, self.rt_a, self.tm, "sparse")[0]
        self.assertEqual(len([fc for fc in fixture_a_curves if fc.group == "index_02.L"][0].keys), 2)

    def test_smoothstep_and_bezier_handles_are_exact(self):
        for easing, bezier in (("smoothstep", None), ("bezier", (0.2, 0.0, 0.1, 1.0)), ("linear", None)):
            clips = [gesture_clip("a", "fist", 1.0, 1.0, easing=easing, bezier=bezier)]
            fcurves, _r, _b = plan_keys(clips, self.rt_a, self.tm, "sparse")
            curve = [fc for fc in fcurves if fc.group == "index_02.R"]
            self.assertEqual(len(curve[0].keys), 2, easing)
            nonzero = [fc for fc in curve if abs(fc.keys[-1].value - fc.keys[0].value) > 1e-6][0]
            ch = build_channels(clips)[("right", "curl.index")]
            for i in range(25):
                t = 1.0 + i / 24.0
                frame = self.tm.frame(t)
                got = helpers.evaluate_keys(nonzero.keys, frame)
                u = ch.value_at(t)
                want = nonzero.keys[0].value + (nonzero.keys[-1].value - nonzero.keys[0].value) * u
                self.assertAlmostEqual(got, want, places=6, msg=f"{easing} t={t}")

    def test_stagger_windows_and_validation(self):
        clip = gesture_clip("a", "fist", 1.0, 1.0, stagger=0.05)
        self.assertEqual(clip.finger_window("thumb"), (1.0, 2.0))
        self.assertAlmostEqual(clip.finger_window("pinky")[0], 1.2)
        validate_clip_timing(clip)
        with self.assertRaises(MBError):
            validate_clip_timing(gesture_clip("b", "fist", 1.0, 0.1, stagger=0.05))

    def test_determinism(self):
        clips = [gesture_clip("a", "fist", 1.2, 0.65), gesture_clip("b", "point", 2.0, 0.5)]
        a, _, _ = plan_keys(clips, self.rt_a, self.tm, "sparse")
        b, _, _ = plan_keys(clips, self.rt_a, self.tm, "sparse")
        self.assertEqual([[(k.frame, k.value, k.interpolation) for k in fc.keys] for fc in a],
                         [[(k.frame, k.value, k.interpolation) for k in fc.keys] for fc in b])


if __name__ == "__main__":
    unittest.main()
