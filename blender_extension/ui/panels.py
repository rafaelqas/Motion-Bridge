"""Sidebar panels. ``draw`` stays cheap and side-effect free (no engine calls that touch data)."""

from __future__ import annotations

import json
import textwrap

import bpy

from .. import api
from ..adapter import animation_writer, storage
from ..vendor_core.motionbridge_core.engine import AVAILABLE_OPERATIONS, PLANNED_OPERATIONS
from ..vendor_core.motionbridge_core.gestures import gesture_target
from ..vendor_core.motionbridge_core.models import FINGERS
from ..vendor_core.motionbridge_core.version import ENGINE_VERSION, PLUGIN_VERSION, SCHEMA_VERSION
from .operators import active_armature

_STATE_CACHE: dict[str, tuple[int, list[dict]]] = {}
_CONF_ICON = {"high": "CHECKMARK", "medium": "INFO", "low": "ERROR", "missing": "CANCEL"}


def _owned_clips(obj) -> list[dict]:
    action, _where = animation_writer.find_owned(obj)
    if action is None:
        return []
    raw = str(action.get(animation_writer.STATE_PROP, ""))
    key = f"{action.name}:{obj.name}"
    cached = _STATE_CACHE.get(key)
    if cached and cached[0] == hash(raw):
        return cached[1]
    try:
        clips = json.loads(raw).get("clips", []) if raw else []
    except (ValueError, AttributeError):
        clips = []
    _STATE_CACHE[key] = (hash(raw), clips)
    return clips


def _wrapped(layout, text: str, width: int = 38, max_lines: int = 4, icon: str = "NONE") -> None:
    """Word-wrap long messages: the sidebar truncates long labels in the middle."""
    lines = textwrap.wrap(text, width) or [""]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: width - 3] + "..."
    col = layout.column(align=True)
    for i, line in enumerate(lines):
        col.label(text=line, icon=icon if i == 0 else "BLANK1" if icon != "NONE" else "NONE")


def _preview_banner(layout) -> None:
    previews = api.engine().active_previews()
    if previews:
        box = layout.box()
        box.alert = True
        box.label(text=f"Preview active ({len(previews)}): not saved", icon="ERROR")
        box.operator("motionbridge.restore_pose", icon="LOOP_BACK")


class _Base:
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "MotionBridge"


class MOTIONBRIDGE_PT_character(_Base, bpy.types.Panel):
    bl_idname = "MOTIONBRIDGE_PT_character"
    bl_label = "Character"
    bl_order = 0

    def draw(self, context):
        layout = self.layout
        state = context.window_manager.motionbridge
        _preview_banner(layout)
        obj = active_armature(context)
        if obj is None:
            layout.label(text="Select an armature object", icon="INFO")
            return
        layout.label(text=obj.name, icon="ARMATURE_DATA")
        if storage.text_name(obj.name) in bpy.data.texts:
            layout.label(text="Profile found (verified on use)", icon="CHECKMARK")
        else:
            box = layout.box()
            box.alert = True
            box.label(text="Needs Calibration", icon="ERROR")
            box.operator("motionbridge.analyze_rig", icon="VIEWZOOM")
        layout.operator("motionbridge.inspect_rig", icon="INFO")
        if state.inspect_summary:
            _wrapped(layout, state.inspect_summary, max_lines=3)


class MOTIONBRIDGE_PT_mapping(_Base, bpy.types.Panel):
    bl_idname = "MOTIONBRIDGE_PT_mapping"
    bl_label = "Rig Mapping"
    bl_order = 1
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        state = context.window_manager.motionbridge
        obj = active_armature(context)
        layout.operator("motionbridge.analyze_rig", icon="VIEWZOOM")
        if obj is None or not state.mapping or state.mapping_character != obj.name:
            layout.label(text="Run Analyze Rig on the active armature")
            layout.operator("motionbridge.restore_pose", icon="LOOP_BACK")
            return
        row = layout.row(align=True)
        row.prop(state, "mapping_side", expand=True)
        layout.prop(state, "mapping_finger")
        item = next((m for m in state.mapping if m.side == state.mapping_side and m.finger == state.mapping_finger), None)
        if item is not None:
            box = layout.box()
            box.label(text=f"Confidence: {item.confidence}", icon=_CONF_ICON.get(item.confidence, "QUESTION"))
            for reason in [r for r in item.reasons.split("; ") if r][:3]:
                _wrapped(box, reason, max_lines=3)
            box.prop(item, "enabled")
            col = box.column(align=True)
            col.enabled = item.enabled
            for i in range(1, 5):
                r = col.row(align=True)
                r.prop_search(item, f"bone_{i}", obj.data, "bones", text=f"Joint {i}")
                r.prop(item, f"flip_{i}", text="", icon="ARROW_LEFTRIGHT")
        row = layout.row(align=True)
        row.operator("motionbridge.test_curl", icon="HAND")
        row.prop(state, "test_curl", slider=True)
        layout.prop(state, "accept_low_confidence")
        layout.operator("motionbridge.confirm_mapping", icon="CHECKMARK")
        layout.operator("motionbridge.restore_pose", icon="LOOP_BACK")


class MOTIONBRIDGE_PT_hands(_Base, bpy.types.Panel):
    bl_idname = "MOTIONBRIDGE_PT_hands"
    bl_label = "Hands"
    bl_order = 2

    def draw(self, context):
        layout = self.layout
        state = context.window_manager.motionbridge
        layout.row(align=True).prop(state, "side", expand=True)
        col = layout.column(align=True)
        for f in FINGERS:
            col.prop(state, f"curl_{f}", slider=True)
        grid = layout.grid_flow(columns=2, align=True)
        for gesture, label in (("open_hand", "Open"), ("fist", "Fist"), ("point", "Point"), ("thumbs_up", "Thumbs Up")):
            op = grid.operator("motionbridge.apply_preset", text=label)
            op.gesture = gesture
        layout.prop(state, "gesture")
        if state.gesture == "point":
            layout.prop(state, "point_finger", text="Finger")
        row = layout.row(align=True)
        row.operator("motionbridge.preview_gesture", icon="PLAY")
        row.operator("motionbridge.commit_gesture", icon="KEYFRAME_HLT")
        layout.operator("motionbridge.key_pose", icon="KEYFRAME")
        layout.operator("motionbridge.restore_pose", icon="LOOP_BACK")


class MOTIONBRIDGE_PT_timing(_Base, bpy.types.Panel):
    bl_idname = "MOTIONBRIDGE_PT_timing"
    bl_label = "Timing"
    bl_order = 3

    def draw(self, context):
        layout = self.layout
        state = context.window_manager.motionbridge
        scene = context.scene
        row = layout.row(align=True)
        row.prop(state, "start_seconds")
        row.operator("motionbridge.use_current_frame", text="", icon="TIME")
        layout.prop(state, "duration_seconds")
        layout.prop(state, "easing")
        layout.prop(state, "strength", slider=True)
        layout.prop(state, "stagger_seconds")
        layout.prop(state, "keying")
        layout.prop(state, "operation_id", text="Op ID")
        rate = scene.render.fps / scene.render.fps_base
        layout.label(text=f"{rate:.3f} fps; 0 s = frame {scene.frame_start}", icon="INFO")


class MOTIONBRIDGE_PT_timeline(_Base, bpy.types.Panel):
    bl_idname = "MOTIONBRIDGE_PT_timeline"
    bl_label = "Timeline"
    bl_order = 4
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        obj = active_armature(context)
        if obj is None:
            layout.label(text="Select an armature")
            return
        clips = _owned_clips(obj)
        if not clips:
            layout.label(text="No MotionBridge clips yet")
        for clip in clips:
            row = layout.row(align=True)
            name = clip.get("gesture") or clip.get("kind", "?")
            row.label(text=f"{clip['side'][0].upper()} {name} {clip['start_seconds']:.2f}-{clip['end_seconds']:.2f}s")
            op = row.operator("motionbridge.remove_clip", text="", icon="X")
            op.operation_id = clip["operation_id"]
        layout.operator("motionbridge.validate", icon="CHECKMARK")


class MOTIONBRIDGE_PT_diagnostics(_Base, bpy.types.Panel):
    bl_idname = "MOTIONBRIDGE_PT_diagnostics"
    bl_label = "Diagnostics"
    bl_order = 5
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        state = context.window_manager.motionbridge
        if state.last_status:
            icon = "CHECKMARK" if state.last_status == "ok" else "ERROR"
            layout.label(text=f"{state.last_operation}: {state.last_status} {state.last_code}", icon=icon)
            if state.last_message:
                _wrapped(layout, state.last_message, max_lines=6)
            if state.warning_count:
                layout.label(text=f"{state.warning_count} warning(s) in the last response", icon="INFO")
        layout.operator("motionbridge.run_command_file", icon="FILE_SCRIPT")
        layout.operator("motionbridge.export_response", icon="EXPORT")


class MOTIONBRIDGE_PT_about(_Base, bpy.types.Panel):
    bl_idname = "MOTIONBRIDGE_PT_about"
    bl_label = "About"
    bl_order = 6
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        layout.label(text=f"MotionBridge {PLUGIN_VERSION}")
        layout.label(text=f"Engine {ENGINE_VERSION}, JSON schema {SCHEMA_VERSION}")
        layout.label(text=f"Blender {bpy.app.version_string}")
        layout.label(text=f"{len(AVAILABLE_OPERATIONS)} operations available")
        for op, milestone in PLANNED_OPERATIONS.items():
            layout.label(text=f"Planned: {op} ({milestone})", icon="TIME")
        _wrapped(layout, "Agents: call api.execute() with v1 JSON commands; start with get_capabilities.")


class MOTIONBRIDGE_OT_apply_preset(bpy.types.Operator):
    bl_idname = "motionbridge.apply_preset"
    bl_label = "Apply Gesture Preset"
    bl_description = "Set the finger sliders to a gesture preset and preview it (not saved)"

    gesture: bpy.props.StringProperty(name="Gesture")

    @classmethod
    def poll(cls, context):
        return active_armature(context) is not None

    def execute(self, context):
        from .operators import preview_sliders

        state = context.window_manager.motionbridge
        finger = state.point_finger if self.gesture == "point" else None
        target = gesture_target(self.gesture, float(state.strength), finger)
        state.suppress_updates = True
        for f in FINGERS:
            setattr(state, f"curl_{f}", target[f])
        state.gesture = self.gesture
        state.suppress_updates = False
        preview_sliders(context)
        if state.last_status != "ok":
            self.report({"ERROR"}, f"{state.last_code}: {state.last_message}")
            return {"CANCELLED"}
        return {"FINISHED"}


CLASSES = (
    MOTIONBRIDGE_OT_apply_preset,
    MOTIONBRIDGE_PT_character,
    MOTIONBRIDGE_PT_mapping,
    MOTIONBRIDGE_PT_hands,
    MOTIONBRIDGE_PT_timing,
    MOTIONBRIDGE_PT_timeline,
    MOTIONBRIDGE_PT_diagnostics,
    MOTIONBRIDGE_PT_about,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    _STATE_CACHE.clear()
