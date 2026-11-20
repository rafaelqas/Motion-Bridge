"""Sidebar panels. ``draw`` stays cheap and side-effect free (no engine calls that touch data)."""

from __future__ import annotations

import json
import textwrap

import bpy

from .. import api
from ..adapter import animation_writer, storage
from ..vendor_core.motionbridge_core.engine import AVAILABLE_OPERATIONS, PLANNED_OPERATIONS
from ..vendor_core.motionbridge_core.models import FINGERS
from ..vendor_core.motionbridge_core.profiles import has_hand_controls
from ..vendor_core.motionbridge_core.version import ENGINE_VERSION, PLUGIN_VERSION, SCHEMA_VERSION
from .operators import active_armature, run, set_sliders
from .properties import POSE_PRESETS

_STATE_CACHE: dict[str, tuple[int, list[dict]]] = {}
_PROFILE_CACHE: dict[str, tuple[int, dict]] = {}
_CONF_ICON = {"high": "CHECKMARK", "medium": "INFO", "low": "ERROR", "missing": "CANCEL"}
_PRESET_LABELS = {"open_hand": "Open", "fist": "Fist", "point": "Point", "thumbs_up": "Thumbs Up", "relaxed": "Relaxed",
                  "spread": "Spread", "pinch": "Pinch", "ok": "OK", "peace": "Peace", "grip": "Grip"}


def _profile_info(obj) -> dict:
    """Embedded profile summary for drawing (parsed once per text change)."""
    text = bpy.data.texts.get(storage.text_name(obj.name))
    if text is None:
        return {}
    raw = text.as_string()
    cached = _PROFILE_CACHE.get(obj.name)
    if cached and cached[0] == hash(raw):
        return cached[1]
    try:
        data = json.loads(raw)
        info = {"version": str(data.get("schema_version", "?")), "controls": has_hand_controls(data)}
    except (ValueError, AttributeError, TypeError):
        info = {"version": "?", "controls": False}
    _PROFILE_CACHE[obj.name] = (hash(raw), info)
    return info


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
        info = _profile_info(obj)
        if info:
            layout.label(text=f"Profile {info['version']} found (verified on use)", icon="CHECKMARK")
            if not info["controls"]:
                box = layout.box()
                _wrapped(box, "This profile predates spread and thumb opposition. Add them without losing your fixes:",
                         icon="INFO")
                box.operator("motionbridge.upgrade_profile", icon="FILE_REFRESH")
        elif state.mapping and state.mapping_character == obj.name:
            # Analysis done but nothing saved yet: say so and offer the save right here, so the
            # person is not left clicking Analyze Rig again (the Rig Mapping panel starts closed).
            box = layout.box()
            pending = [m for m in state.mapping if m.confidence in ("missing", "low", "medium")]
            box.label(text="Step 2 of 2: save the calibration", icon="TRIA_RIGHT")
            if pending:
                _wrapped(box, f"{len(pending)} finger(s) worth a look in Rig Mapping (optional).", icon="INFO")
            else:
                _wrapped(box, "Every finger was detected with high confidence.", icon="CHECKMARK")
            box.operator("motionbridge.confirm_mapping", text="Save Calibration", icon="CHECKMARK")
            _wrapped(box, "Analyze Rig only proposes; nothing is used until you save.", max_lines=2)
        else:
            box = layout.box()
            box.alert = True
            box.label(text="Needs Calibration", icon="ERROR")
            _wrapped(box, "Step 1 of 2: analyze the rig.", max_lines=1)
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
        pending = [m for m in state.mapping if m.confidence in ("missing", "low", "medium")]
        row = layout.row(align=True)
        if pending:
            row.label(text=f"{len(pending)} finger(s) to review", icon="ERROR" if any(
                m.confidence in ("missing", "low") for m in pending) else "INFO")
        else:
            row.label(text="All fingers detected with high confidence", icon="CHECKMARK")
        row.operator("motionbridge.next_review", text="", icon="TRIA_RIGHT")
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
                r.operator("motionbridge.assign_selected_bone", text="", icon="EYEDROPPER").joint = i
                r.prop(item, f"flip_{i}", text="", icon="ARROW_LEFTRIGHT")
            if context.mode == "POSE":
                _wrapped(box, "Tip: click a bone in the viewport, then the eyedropper of a joint.", icon="INFO")
        row = layout.row(align=True)
        row.operator("motionbridge.test_curl", icon="HAND")
        row.prop(state, "test_curl", slider=True)
        row = layout.row(align=True)
        row.operator("motionbridge.test_spread", icon="ARROW_LEFTRIGHT")
        row.prop(state, "test_spread", slider=True)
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
        obj = active_armature(context)
        if obj is None:
            layout.label(text="Select an armature object", icon="INFO")
            return
        if not _profile_info(obj):
            box = layout.box()
            box.alert = True
            _wrapped(box, "Calibrate the rig first (Character panel): the sliders do nothing until then.",
                     icon="ERROR")
        layout.row(align=True).prop(state, "side", expand=True)
        split = layout.split(factor=0.5, align=True)
        curls, spreads = split.column(align=True), split.column(align=True)
        curls.label(text="Curl")
        spreads.label(text="Spread")
        for f in FINGERS:
            curls.prop(state, f"curl_{f}", slider=True)
            spreads.prop(state, f"spread_{f}", slider=True)
        col = layout.column(align=True)
        col.prop(state, "thumb_opposition", slider=True)
        col.prop(state, "relax", slider=True)
        grid = layout.grid_flow(columns=2, align=True)
        for gesture in POSE_PRESETS:
            op = grid.operator("motionbridge.apply_preset", text=_PRESET_LABELS[gesture])
            op.gesture = gesture
        layout.prop(state, "gesture")
        if state.gesture == "point":
            layout.prop(state, "point_finger", text="Finger")
        elif state.gesture == "count":
            box = layout.box()
            box.prop(state, "count_sequence")
            box.prop(state, "count_style", text="")
            box.prop(state, "hold_fraction", slider=True)
        elif state.gesture == "wave_fingers":
            box = layout.box()
            box.prop(state, "wave_cycles")
            box.prop(state, "wave_amplitude", slider=True)
            box.prop(state, "wave_direction", text="")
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
        layout.prop(state, "on_conflict")
        if state.on_conflict == "blend":
            layout.prop(state, "blend_weight", slider=True)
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
        operations: dict[str, list[dict]] = {}
        for clip in clips:
            operations.setdefault(clip["operation_id"], []).append(clip)
        for op_id, group in sorted(operations.items(), key=lambda kv: min(c["start_seconds"] for c in kv[1])):
            first = group[0]
            row = layout.row(align=True)
            name = first.get("gesture") or first.get("kind", "?")
            start = min(c["start_seconds"] for c in group)
            end = max(c["end_seconds"] for c in group)
            beats = f" x{len(group)}" if len(group) > 1 else ""
            moved = " (moved)" if any("scheduled_from_seconds" in c for c in group) else ""
            row.label(text=f"{first['side'][0].upper()} {name}{beats} {start:.2f}-{end:.2f}s{moved}")
            op = row.operator("motionbridge.remove_clip", text="", icon="X")
            op.operation_id = op_id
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


class MOTIONBRIDGE_PT_bridge(_Base, bpy.types.Panel):
    bl_idname = "MOTIONBRIDGE_PT_bridge"
    bl_label = "Agent Bridge"
    bl_order = 6
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        info = api.bridge_info()
        if not info["running"]:
            _wrapped(layout, "Off. Start it to let a local AI agent (MCP) animate in this Blender.", icon="UNLINKED")
            layout.operator("motionbridge.bridge_start", icon="PLAY")
            return
        box = layout.box()
        box.label(text=f"Listening on 127.0.0.1:{info['port']}", icon="LINKED")
        box.label(text=f"Token {info['token_hint']} (in the connection file)")
        box.label(text=f"{info['requests']} request(s), {info['queued']} queued")
        if info["auth_failures"]:
            box.label(text=f"{info['auth_failures']} rejected token(s)", icon="ERROR")
        for entry in info["audit"][-5:]:
            layout.label(text=f"{entry['operation'] or entry['method']}: {entry['status']}", icon="DOT")
        layout.operator("motionbridge.bridge_stop", icon="CANCEL")


class MOTIONBRIDGE_PT_about(_Base, bpy.types.Panel):
    bl_idname = "MOTIONBRIDGE_PT_about"
    bl_label = "About"
    bl_order = 7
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
        obj = active_armature(context)
        payload = {"gesture": self.gesture, "side": state.side, "strength": float(state.strength),
                   "start_seconds": 0.0, "duration_seconds": 1.0, "output": "plan"}
        if self.gesture == "point":
            payload["finger"] = state.point_finger
        # The engine resolves the preset for this rig (e.g. the pinch contact fit); nothing is saved.
        resp = run(context, "animate_gesture", payload, character_id=obj.name, dry_run=True)
        if resp["status"] != "ok":
            self.report({"ERROR"}, f"{state.last_code}: {state.last_message}")
            return {"CANCELLED"}
        set_sliders(state, resp["data"]["plan"]["clips"][0])
        state.suppress_updates = True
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
    MOTIONBRIDGE_PT_bridge,
    MOTIONBRIDGE_PT_about,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    _STATE_CACHE.clear()
