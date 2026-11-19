"""M0: installed extension registers/unregisters cleanly (RF-001) and reports capabilities (RF-025)."""

import re
from pathlib import Path

import addon_utils
import bpy

import mbtest
from mbtest import BlenderTestCase, execute

PANELS = ("MOTIONBRIDGE_PT_character", "MOTIONBRIDGE_PT_mapping", "MOTIONBRIDGE_PT_hands", "MOTIONBRIDGE_PT_timing",
          "MOTIONBRIDGE_PT_timeline", "MOTIONBRIDGE_PT_diagnostics", "MOTIONBRIDGE_PT_bridge",
          "MOTIONBRIDGE_PT_about")
HANDLER_NAMES = ("mb_on_frame_change", "mb_on_save_pre", "mb_on_save_post", "mb_on_load_pre")
HANDLER_LISTS = ("frame_change_post", "save_pre", "save_post", "load_pre")


def _our_handlers() -> int:
    count = 0
    for list_name in HANDLER_LISTS:
        count += sum(1 for h in getattr(bpy.app.handlers, list_name) if getattr(h, "__name__", "") in HANDLER_NAMES)
    return count


def _registered() -> dict:
    return {
        "panels": sum(1 for p in PANELS if hasattr(bpy.types, p)),
        "operator": hasattr(bpy.ops.motionbridge, "inspect_rig") and "MOTIONBRIDGE_OT_inspect_rig" in dir(bpy.types),
        "wm_prop": hasattr(bpy.types.WindowManager, "motionbridge"),
        "handlers": _our_handlers(),
    }


class RegistrationTests(BlenderTestCase):
    def test_installed_from_zip_and_enabled(self):
        mbtest.ensure_enabled()
        self.assertIn(mbtest.MODULE, bpy.context.preferences.addons.keys())
        state = _registered()
        self.assertEqual(state, {"panels": len(PANELS), "operator": True, "wm_prop": True, "handlers": 4})

    def test_enable_disable_five_cycles_leave_nothing_behind(self):
        mbtest.ensure_enabled()
        for cycle in range(5):
            addon_utils.disable(mbtest.MODULE, default_set=True)
            off = _registered()
            self.assertEqual(off, {"panels": 0, "operator": False, "wm_prop": False, "handlers": 0}, f"cycle {cycle}")
            addon_utils.enable(mbtest.MODULE, default_set=True)
            on = _registered()
            self.assertEqual(on, {"panels": len(PANELS), "operator": True, "wm_prop": True, "handlers": 4}, f"cycle {cycle}")
        resp = execute("get_capabilities")
        self.assertOk(resp)

    def test_capabilities_report_versions(self):
        data = self.assertOk(execute("get_capabilities"))
        self.assertEqual(data["host"]["host_version"], bpy.app.version_string)
        manifest = Path(mbtest.mb().__file__).parent / "blender_manifest.toml"
        version = re.search(r'^version\s*=\s*"([^"]+)"', manifest.read_text(encoding="utf-8"), re.M).group(1)
        self.assertEqual(data["plugin_version"], version)  # core and manifest agree
        self.assertIn("animate_gesture", data["operations"]["available"])
        mbtest.metric("capabilities", blender=bpy.app.version_string, operations=len(data["operations"]["available"]))

    def test_disable_restores_active_preview(self):
        mbtest.open_fixture("rig_fixture_a")
        obj = bpy.data.objects["RigA"]
        before = mbtest.pose_snapshot(obj)
        self.calibrate(save_to_user_dir=False)
        self.assertOk(execute("set_semantic_pose", {"side": "left", "fingers": {"index": {"curl": 1.0}}}, character_id="RigA"))
        self.assertNotEqual(mbtest.pose_snapshot(obj), before)
        addon_utils.disable(mbtest.MODULE, default_set=True)
        self.assertEqual(mbtest.pose_snapshot(obj), before)
        addon_utils.enable(mbtest.MODULE, default_set=True)
