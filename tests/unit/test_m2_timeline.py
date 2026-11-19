"""M2 timeline: multi-channel clips, layered blend, schedule shifts, sequence gestures, keys (RF-016)."""

import math
import unittest

import _paths  # noqa: F401
import helpers
from motionbridge_core import mathutil as mu
from motionbridge_core.curves import TimeMap
from motionbridge_core.errors import MBError
from motionbridge_core.gestures import HandPose, count_beats, count_pose, gesture_pose, wave_beats
from motionbridge_core.hands import channels_to_quaternion
from motionbridge_core.profiles import runtime
from motionbridge_core.rig import build_profile
from motionbridge_core.timeline import (
    HandClip,
    build_channels,
    expected_joint_values,
    find_conflicts,
    group_by_operation,
    operation_hash,
    plan_keys,
    validate_clip_timing,
)
from motionbridge_core.validation import validate_timeline


def pose_clip(op, pose: HandPose, start, duration, side="right", easing="ease_in_out_cubic", weight=1.0, seq=0,
              stagger=0.0, gesture=None):
    return HandClip(op, "gesture" if gesture else "pose", side, start, duration, dict(pose.curl), easing=easing,
                    spread=dict(pose.spread), opposition=pose.opposition, relax=pose.relax, blend_weight=weight,
                    sequence=seq, stagger=stagger, gesture=gesture)


class LayeredChannelTests(unittest.TestCase):
    def test_blend_layers_continuously_and_settles_at_the_weighted_mix(self):
        a = pose_clip("a", HandPose({"index": 1.0}), 0.0, 1.0, easing="linear")
        b = pose_clip("b", HandPose({"index": 0.0}), 0.5, 1.0, easing="linear", weight=0.5, seq=1)
        ch = build_channels([a, b])[("right", "curl.index")]
        self.assertAlmostEqual(ch.value_at(0.5), 0.5)
        self.assertAlmostEqual(ch.value_at(1.5), 0.5)  # 1.0 pulled halfway toward 0.0
        self.assertAlmostEqual(ch.value_at(9.0), 0.5)
        prev = ch.value_at(0.0)
        for i in range(1, 201):
            v = ch.value_at(i * 0.01)
            self.assertLess(abs(v - prev), 0.02)
            prev = v
        self.assertEqual(len(find_conflicts([a, b])), 1)

    def test_sequential_layers_equal_the_1_0_transitions(self):
        a = pose_clip("a", HandPose({"index": 0.8}), 0.0, 1.0)
        b = pose_clip("b", HandPose({"index": 0.2}), 2.0, 1.0)
        ch = build_channels([b, a])[("right", "curl.index")]
        self.assertEqual(ch.value_at(1.5), 0.8)
        self.assertAlmostEqual(ch.value_at(2.5), 0.5)
        self.assertEqual(ch.value_at(5.0), 0.2)

    def test_shifted_clip_keeps_the_request_hash(self):
        clip = pose_clip("a", HandPose({"index": 1.0}), 1.0, 0.5)
        moved = clip.shifted(2.0)
        self.assertEqual(moved.start, 3.0)
        self.assertEqual(moved.clip_hash, clip.clip_hash)
        self.assertEqual(moved.scheduled_from, 1.0)
        again = HandClip.from_dict(moved.to_dict())
        self.assertEqual(again.clip_hash, clip.clip_hash)
        self.assertEqual(again.scheduled_from, 1.0)

    def test_1_0_clips_keep_their_hash(self):
        # A 0.1.0 curl-only clip serializes exactly as before (no 1.1 keys).
        clip = HandClip("a", "pose", "right", 1.0, 0.5, {"index": 1.0})
        self.assertNotIn("spread", clip.semantic_dict())
        self.assertNotIn("relax", clip.semantic_dict())
        self.assertEqual(clip.channels(), ["hand.right.index.curl"])

    def test_target_ranges_are_checked(self):
        with self.assertRaises(MBError):
            validate_clip_timing(pose_clip("a", HandPose({}, {"index": 1.5}), 0.0, 1.0))
        with self.assertRaises(MBError):
            validate_clip_timing(pose_clip("a", HandPose({"index": 1.0}), 0.0, 1.0, weight=0.0))


class SequenceGestureTests(unittest.TestCase):
    def test_count_beats(self):
        beats = count_beats([1, 2, 3], 3.0, hold_fraction=0.4)
        self.assertEqual([b.offset for b in beats], [0.0, 1.0, 2.0])
        self.assertTrue(all(abs(b.duration - 0.6) < 1e-12 for b in beats))
        self.assertEqual(beats[1].pose.curl["middle"], 0.0)
        self.assertEqual(beats[1].pose.curl["ring"], 1.0)
        self.assertEqual(count_pose(5).curl, {f: 0.0 for f in ("thumb", "index", "middle", "ring", "pinky")})
        self.assertEqual(count_pose(1, "thumb_first").curl["thumb"], 0.0)
        self.assertEqual(count_pose(0).curl["thumb"], 0.75)

    def test_wave_beats_are_staggered_and_return_to_base(self):
        beats = wave_beats(2.0, cycles=2, amplitude=0.6, base_curl=0.1)
        fingers = [next(iter(b.pose.curl)) for b in beats]
        self.assertEqual(fingers[0], "pinky")
        self.assertEqual(len(beats), 4 * 2 * 2)
        last_end = max(b.offset + b.duration for b in beats)
        self.assertAlmostEqual(last_end, 2.0)
        peaks = {round(next(iter(b.pose.curl.values())), 6) for b in beats}
        self.assertEqual(peaks, {round(0.1 + 0.6 * 0.9, 6), 0.1})
        starts = {}
        for b in beats:
            f = next(iter(b.pose.curl))
            starts.setdefault(f, b.offset)
        self.assertLess(starts["pinky"], starts["ring"])
        with self.assertRaises(MBError):
            wave_beats(1.0, direction="sideways")

    def test_beats_of_one_operation_do_not_conflict(self):
        clips = [pose_clip("w", b.pose, b.offset, b.duration) for b in wave_beats(1.0, cycles=1)]
        self.assertEqual(find_conflicts(clips), [])
        self.assertEqual(list(group_by_operation(clips)), ["w"])
        self.assertTrue(operation_hash(clips).startswith("sha256:"))
        self.assertNotEqual(operation_hash(clips), clips[0].clip_hash)


class M2KeyPlanningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tm = TimeMap(24.0, 1.0, 1.0)
        cls.rts = {w: runtime(build_profile(helpers.fixture_rig(w), confirmed=True)[0]) for w in ("a", "b")}

    def _fidelity(self, clips, rt, keying="sparse"):
        fcurves, _rng, _b = plan_keys(clips, rt, self.tm, keying)
        groups = {}
        for fc in fcurves:
            groups.setdefault(fc.group, []).append(fc)
        frames = list(range(1, int(self.tm.frame(max(c.end for c in clips))) + 3))
        expected = expected_joint_values(clips, rt, self.tm, frames)
        modes = {j.bone: j.rotation_mode for fr in rt.fingers.values() for j in fr.joints}
        worst = 0.0
        for bone, quats in expected.items():
            curves = sorted(groups[bone], key=lambda f: f.index)
            for k, frame in enumerate(frames):
                values = [helpers.evaluate_keys(fc.keys, frame) for fc in curves]
                worst = max(worst, math.degrees(mu.q_angle(quats[k], channels_to_quaternion(values, modes[bone]))))
        return worst, sum(len(fc.keys) for fc in fcurves)

    def test_new_gestures_key_within_tolerance_on_both_rigs(self):
        for which, rt in self.rts.items():
            clips = []
            t = 0.0
            for k, name in enumerate(("spread", "pinch", "ok", "peace", "grip", "relaxed", "fist")):
                clips.append(pose_clip(f"g{k}", gesture_pose(name), t, 0.75, gesture=name))
                t += 1.0
            worst, keys = self._fidelity(clips, rt)
            with self.subTest(rig=which):
                self.assertLess(worst, 2.5)
                report = validate_timeline(clips, rt, self.tm, fcurves=plan_keys(clips, rt, self.tm)[0])
                self.assertTrue(report["passed"], report["violations"][:3])
            baked, _ = self._fidelity(clips, rt, "bake")
            self.assertLess(baked, 0.5)

    def test_blended_overlap_keys_stay_faithful(self):
        rt = self.rts["a"]
        a = pose_clip("a", gesture_pose("fist"), 0.0, 1.0)
        b = pose_clip("b", HandPose({}, {"index": 1.0, "pinky": 1.0}), 0.5, 1.0, weight=0.7, seq=1)
        worst, _keys = self._fidelity([a, b], rt)
        self.assertLess(worst, 2.5)

    def test_relax_only_clip_keys_every_finger(self):
        rt = self.rts["b"]
        clip = pose_clip("r", HandPose({}, {}, None, 1.0), 0.0, 1.0)
        fcurves, _r, bones = plan_keys([clip], rt, self.tm)
        self.assertEqual(len(set(bones)), 15)
        worst, _ = self._fidelity([clip], rt)
        self.assertLess(worst, 2.5)


if __name__ == "__main__":
    unittest.main()
