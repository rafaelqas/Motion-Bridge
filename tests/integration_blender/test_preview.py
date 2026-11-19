"""RF-009: previews are temporary, exactly reversible and never saved into the .blend."""

import bpy

import mbtest
from mbtest import BlenderTestCase, execute

SEQUENCE = [
    {"type": "gesture", "operation_id": "p_fist", "gesture": "fist", "side": "right", "start_seconds": 1.0, "duration_seconds": 0.5},
    {"type": "gesture", "operation_id": "p_point", "gesture": "point", "side": "right", "start_seconds": 2.0, "duration_seconds": 0.5},
]


class PreviewTests(BlenderTestCase):
    def setUp(self):
        mbtest.open_fixture("rig_fixture_a")
        self.obj = bpy.data.objects["RigA"]
        self.calibrate("RigA", save_to_user_dir=False)

    def test_static_preview_cancel_restores_exactly(self):
        before = mbtest.pose_snapshot(self.obj)
        data = self.assertOk(execute("animate_gesture", {"gesture": "fist", "side": "right", "start_seconds": 0,
                                                         "duration_seconds": 0.5, "output": "preview"}, character_id="RigA"))
        self.assertNotEqual(mbtest.pose_snapshot(self.obj), before)
        self.assertIsNone(self.obj.animation_data)
        self.assertOk(execute("cancel_preview", {"preview_id": data["preview"]["preview_id"]}))
        self.assertEqual(mbtest.pose_snapshot(self.obj), before)
        self.assertCode(execute("cancel_preview", {"preview_id": data["preview"]["preview_id"]}), "PREVIEW_NOT_FOUND")

    def test_live_preview_follows_timeline_then_restores(self):
        before = mbtest.pose_snapshot(self.obj)
        plan = self.assertOk(execute("plan_animation", {"clips": SEQUENCE}, character_id="RigA"))
        self.assertOk(execute("preview_animation", {"plan_id": plan["plan_id"], "mode": "live"}))
        scene = bpy.context.scene
        scene.frame_set(1)
        open_q = tuple(self.obj.pose.bones["middle_02.R"].rotation_quaternion)
        scene.frame_set(40)  # after the fist (ends at frame 37)
        fist_q = tuple(self.obj.pose.bones["middle_02.R"].rotation_quaternion)
        self.assertGreater(mbtest.quat_angle_deg(open_q, fist_q), 60.0)
        scene.frame_set(64)  # after point: index extended, middle still closed
        index_q = tuple(self.obj.pose.bones["index_02.R"].rotation_quaternion)
        self.assertLess(mbtest.quat_angle_deg((1, 0, 0, 0), index_q), 0.5)
        self.assertOk(execute("cancel_preview", {"all": True}))
        self.assertEqual(mbtest.pose_snapshot(self.obj), before)
        scene.frame_set(40)
        self.assertEqual(mbtest.pose_snapshot(self.obj), before)  # handler no longer drives the pose
        self.assertEqual(mbtest.mb("adapter.preview_state").live_count(), 0)

    def test_saving_during_preview_never_persists_the_preview(self):
        before = mbtest.pose_snapshot(self.obj)
        self.assertOk(execute("set_semantic_pose", {"side": "left", "fingers": {"ring": {"curl": 1.0}, "pinky": {"curl": 1.0}}},
                              character_id="RigA"))
        previewed = mbtest.pose_snapshot(self.obj)
        self.assertNotEqual(previewed, before)
        path = mbtest.save_as("saved_during_preview.blend")
        self.assertEqual(mbtest.pose_snapshot(self.obj), previewed)  # preview re-applied after saving
        self.assertOk(execute("cancel_preview", {"all": True}))
        mbtest.reopen(path)
        self.assertEqual(mbtest.pose_snapshot(bpy.data.objects["RigA"]), before)

    def test_loading_another_file_drops_previews(self):
        self.assertOk(execute("set_semantic_pose", {"side": "left", "fingers": {"index": {"curl": 1.0}}}, character_id="RigA"))
        mbtest.open_fixture("rig_fixture_b")
        self.assertEqual(mbtest.mb().engine().active_previews(), [])
