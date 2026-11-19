import unittest

import _paths  # noqa: F401
import helpers
from motionbridge_core.curves import TimeMap
from motionbridge_core.gestures import gesture_target
from motionbridge_core.profiles import runtime
from motionbridge_core.rig import build_profile
from motionbridge_core.timeline import HandClip, plan_keys
from motionbridge_core.validation import validate_timeline


class ValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = build_profile(helpers.fixture_rig("a"), confirmed=True)[0]
        cls.tm = TimeMap(24.0, 1.0, 1.0)

    def _clip(self, duration):
        return HandClip("a", "gesture", "right", 1.0, duration, gesture_target("fist"), gesture="fist")

    def test_normal_gesture_passes(self):
        rt = runtime(self.profile)
        clips = [self._clip(0.6)]
        fcurves, _, _ = plan_keys(clips, rt, self.tm, "sparse")
        report = validate_timeline(clips, rt, self.tm, fcurves=fcurves)
        self.assertTrue(report["passed"], report["violations"])
        self.assertEqual(report["metrics"]["timing"][0]["max_error_frames"], 0.0)

    def test_too_fast_gesture_breaks_continuity(self):
        rt = runtime(self.profile)
        report = validate_timeline([self._clip(0.05)], rt, self.tm, max_step_deg=30.0)
        self.assertFalse(report["passed"])
        self.assertTrue(any(v["check"] == "continuity" for v in report["violations"]))

    def test_limit_violation_is_detected(self):
        import copy
        broken = copy.deepcopy(self.profile)
        # weight > 1 is rejected by the profile schema; runtime() is used directly to simulate
        # a faulty solver output and prove the safety net catches it.
        broken["sides"]["right"]["fingers"]["index"]["weights"] = [1.5, 1.0, 1.0]
        report = validate_timeline([self._clip(0.6)], runtime(broken), self.tm)
        self.assertFalse(report["passed"])
        self.assertTrue(any(v["check"] == "limits" and v["bone"] == "index_01.R" for v in report["violations"]))


if __name__ == "__main__":
    unittest.main()
