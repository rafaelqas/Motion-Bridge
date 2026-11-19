"""UI smoke test: draws every MotionBridge panel in a real window and screenshots the sidebar.

    python scripts/dev_blender.py --no-build -- assets/rig_fixture_a.blend --python scripts/ui_smoke.py

Opens the sidebar on the MotionBridge tab, expands the panels that start closed, runs
Inspect/Analyze/Preset through the operators, saves dist/demo/ui_smoke.png and quits.
Panel draw errors are printed by Blender as tracebacks; the wrapper greps for them.
This complements (does not replace) the manual UI checklist in docs/reports.
"""

from __future__ import annotations

import importlib
import math
import traceback
from pathlib import Path

import bpy
from mathutils import Euler

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist" / "demo" / "ui_smoke.png"
STATE: dict = {"errors": []}


def _view3d():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                return window, area
    return None, None


def setup():
    try:
        obj = bpy.data.objects["RigA"]
        bpy.context.view_layer.objects.active = obj
        obj.select_set(True)
        window, area = _view3d()
        STATE["window"], STATE["area"] = window, area
        area.spaces.active.show_region_ui = True
        name = next(k for k in bpy.context.preferences.addons.keys() if k.endswith(".motionbridge"))
        panels = importlib.import_module(name + ".ui.panels")
        # The active sidebar tab is read-only from Python (Region.active_panel_category), so for
        # this smoke test only, panels are re-registered expanded in the tab that is visible.
        active_tab = "Item"
        for cls in panels.CLASSES:
            if issubclass(cls, bpy.types.Panel):
                bpy.utils.unregister_class(cls)
                cls.bl_options = set()
                cls.bl_category = active_tab
                bpy.utils.register_class(cls)
        r3d = area.spaces.active.region_3d
        bpy.context.view_layer.update()
        hand = obj.matrix_world @ obj.pose.bones["middle_01.R"].head
        r3d.view_location = hand
        r3d.view_distance = 0.35
        r3d.view_perspective = "PERSP"
        r3d.view_rotation = Euler((math.radians(60.0), 0.0, math.radians(-25.0))).to_quaternion()
        with bpy.context.temp_override(window=window, area=area):
            print("MB-UI-SMOKE inspect:", bpy.ops.motionbridge.inspect_rig())
            print("MB-UI-SMOKE analyze:", bpy.ops.motionbridge.analyze_rig())
            print("MB-UI-SMOKE confirm:", bpy.ops.motionbridge.confirm_mapping())
            print("MB-UI-SMOKE preset:", bpy.ops.motionbridge.apply_preset(gesture="point"))
        area.tag_redraw()
    except Exception:  # noqa: BLE001
        STATE["errors"].append(traceback.format_exc())
    return None


def capture():
    try:
        window, area = STATE["window"], STATE["area"]
        OUT.parent.mkdir(parents=True, exist_ok=True)
        with bpy.context.temp_override(window=window, area=area):
            bpy.ops.screen.screenshot_area(filepath=str(OUT))
        print("MB-UI-SMOKE screenshot:", OUT)
        region = next(r for r in area.regions if r.type == "UI")
        with bpy.context.temp_override(window=window, area=area, region=region):
            for _ in range(40):
                bpy.ops.view2d.scroll_down(deltax=0, deltay=60)
        area.tag_redraw()
    except Exception:  # noqa: BLE001
        STATE["errors"].append(traceback.format_exc())
    return None


def capture_lower():
    try:
        window, area = STATE["window"], STATE["area"]
        lower = OUT.with_name("ui_smoke_lower_panels.png")
        with bpy.context.temp_override(window=window, area=area):
            bpy.ops.screen.screenshot_area(filepath=str(lower))
        print("MB-UI-SMOKE screenshot:", lower)
        with bpy.context.temp_override(window=window, area=area):
            print("MB-UI-SMOKE restore:", bpy.ops.motionbridge.restore_pose())
    except Exception:  # noqa: BLE001
        STATE["errors"].append(traceback.format_exc())
    for err in STATE["errors"]:
        print("MB-UI-SMOKE ERROR:\n" + err)
    print(f"MB-UI-SMOKE done errors={len(STATE['errors'])}")
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(setup, first_interval=1.5)
bpy.app.timers.register(capture, first_interval=4.0)
bpy.app.timers.register(capture_lower, first_interval=6.0)
