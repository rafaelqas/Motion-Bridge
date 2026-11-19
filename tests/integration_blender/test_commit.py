"""RF-008, RF-010, RF-012, RF-015: commit to an owned Action, fidelity, idempotency, persistence."""

import addon_utils
import bpy

import mbtest
from mbtest import BlenderTestCase, execute

FIST = {"gesture": "fist", "side": "right", "start_seconds": 1.0, "duration_seconds": 0.5, "output": "commit"}


def expected_rotation(frame: float, profile_rt, clips):
    timeline = mbtest.core("timeline")
    tm = mbtest.mb().engine().backend.time_map()
    return timeline.expected_joint_values(clips, profile_rt, tm, [frame])


class CommitTests(BlenderTestCase):
    def setUp(self):
        mbtest.open_fixture("rig_fixture_a")
        self.obj = bpy.data.objects["RigA"]
        self.calibrate("RigA", save_to_user_dir=False)

    def _owned_action(self):
        ad = self.obj.animation_data
        self.assertIsNotNone(ad)
        return ad.action

    def test_commit_creates_owned_editable_action(self):
        with mbtest.Timer() as t:
            data = self.assertOk(execute("animate_gesture", FIST, character_id="RigA", operation_id="fist_1"))
        self.assertTrue(data["commit"]["written"])
        action = self._owned_action()
        self.assertTrue(action.name.startswith("MB_RigA"))
        self.assertTrue(action.get("motionbridge_owned"))
        self.assertTrue(action.use_fake_user)
        self.assertEqual(self.obj.animation_data.action_slot.identifier, action["motionbridge_slot"])
        fcurves = [fc for layer in action.layers for strip in layer.strips for bag in strip.channelbags for fc in bag.fcurves]
        self.assertEqual(len(fcurves), 15 * 4)
        index_w = next(fc for fc in fcurves if fc.data_path == 'pose.bones["index_02.R"].rotation_quaternion' and fc.array_index == 0)
        self.assertEqual([round(kp.co[0], 4) for kp in index_w.keyframe_points], [25.0, 37.0])
        self.assertEqual(index_w.keyframe_points[0].interpolation, "CUBIC")
        self.assertEqual(index_w.keyframe_points[0].easing, "EASE_IN_OUT")
        self.assertEqual(index_w.group.name, "index_02.R")
        report = self.assertOk(execute("validate_animation", {"committed": True}, character_id="RigA"))
        self.assertTrue(report["passed"], report["violations"])
        mbtest.metric("commit_fist", seconds=round(t.seconds, 4), fcurves=len(fcurves),
                      fidelity_deg=report["fidelity"]["max_error_deg"])

    def test_scene_evaluation_matches_engine(self):
        self.assertOk(execute("animate_gesture", FIST, character_id="RigA", operation_id="fist_1"))
        engine = mbtest.mb().engine()
        _profile, rt, _origin = engine._profile(mbtest.core("engine").Ctx({"payload": {}}), "RigA", "saved")
        _state, clips = engine._committed("RigA")
        worst = 0.0
        scene = bpy.context.scene
        for frame in range(20, 42):
            scene.frame_set(frame)
            expected = expected_rotation(frame, rt, clips)
            for bone, quats in expected.items():
                actual = tuple(self.obj.pose.bones[bone].rotation_quaternion)
                worst = max(worst, mbtest.quat_angle_deg(quats[0], actual))
        self.assertLess(worst, 2.5)
        mbtest.metric("scene_evaluation_vs_engine", max_error_deg=round(worst, 4), frames=22)

    def test_idempotent_rerun_and_hash_guard(self):
        self.assertOk(execute("animate_gesture", FIST, character_id="RigA", operation_id="fist_1"))
        action = self._owned_action()
        digest = mbtest.fcurve_digest(action)
        counts = mbtest.datablock_counts()
        again = self.assertOk(execute("animate_gesture", FIST, character_id="RigA", operation_id="fist_1"))
        self.assertFalse(again["commit"]["written"])
        self.assertEqual(mbtest.fcurve_digest(action), digest)
        self.assertEqual(mbtest.datablock_counts(), counts)
        changed = dict(FIST, strength=0.6)
        self.assertCode(execute("animate_gesture", changed, character_id="RigA", operation_id="fist_1"),
                        "OPERATION_EXISTS_WITH_DIFFERENT_HASH")
        self.assertOk(execute("animate_gesture", dict(changed, on_conflict="replace_owned"), character_id="RigA",
                              operation_id="fist_1"))
        self.assertNotEqual(mbtest.fcurve_digest(action), digest)
        self.assertEqual(len(bpy.data.actions), counts["actions"])

    def test_manual_edit_detected_and_preserved(self):
        self.assertOk(execute("animate_gesture", FIST, character_id="RigA", operation_id="fist_1"))
        action = self._owned_action()
        fc = next(fc for layer in action.layers for strip in layer.strips for bag in strip.channelbags for fc in bag.fcurves)
        fc.keyframe_points[-1].co[1] += 0.05
        fc.update()
        edited = mbtest.fcurve_digest(action)
        err = self.assertCode(execute("animate_gesture", dict(FIST, start_seconds=3.0), character_id="RigA",
                                      operation_id="fist_2"), "ARTIFACT_MODIFIED")
        self.assertEqual(err["details"]["channel_count"], 1)
        self.assertEqual(mbtest.fcurve_digest(action), edited)  # nothing was overwritten

    def test_persistence_and_playback_without_the_extension(self):
        self.assertOk(execute("animate_gesture", FIST, character_id="RigA", operation_id="fist_1"))
        bpy.context.scene.frame_set(40)
        closed = tuple(self.obj.pose.bones["ring_02.R"].rotation_quaternion)
        path = mbtest.save_as("committed_fist.blend")
        addon_utils.disable(mbtest.MODULE, default_set=True)
        try:
            mbtest.reopen(path)
            obj = bpy.data.objects["RigA"]
            self.assertTrue(obj.animation_data.action.name.startswith("MB_RigA"))
            bpy.context.scene.frame_set(1)
            self.assertLess(mbtest.quat_angle_deg((1, 0, 0, 0), tuple(obj.pose.bones["ring_02.R"].rotation_quaternion)), 1e-3)
            bpy.context.scene.frame_set(40)
            self.assertLess(mbtest.quat_angle_deg(closed, tuple(obj.pose.bones["ring_02.R"].rotation_quaternion)), 1e-3)
        finally:
            addon_utils.enable(mbtest.MODULE, default_set=True)
        mbtest.reopen(path)
        inspected = self.assertOk(execute("inspect_animation", {}, character_id="RigA", operation_id="fist_1"))
        self.assertEqual(inspected["clip"]["gesture"], "fist")
        self.assertFalse(inspected["modified"])

    def test_remove_owned_clip_and_bake_mode(self):
        self.assertOk(execute("animate_gesture", FIST, character_id="RigA", operation_id="a"))
        self.assertOk(execute("animate_gesture", dict(FIST, gesture="point", start_seconds=2.0), character_id="RigA",
                              operation_id="b"))
        self.assertOk(execute("remove_animation", {"confirm": True}, character_id="RigA", operation_id="a"))
        listed = self.assertOk(execute("inspect_animation", {}, character_id="RigA"))
        self.assertEqual([c["operation_id"] for c in listed["clips"]], ["b"])
        self.assertOk(execute("remove_animation", {"confirm": True}, character_id="RigA", operation_id="b"))
        self.assertFalse(any(a.name.startswith("MB_RigA") for a in bpy.data.actions))
        self.assertOk(execute("animate_gesture", dict(FIST, keying="bake"), character_id="RigA", operation_id="baked"))
        report = self.assertOk(execute("validate_animation", {"committed": True}, character_id="RigA"))
        self.assertLess(report["fidelity"]["max_error_deg"], 0.05)
