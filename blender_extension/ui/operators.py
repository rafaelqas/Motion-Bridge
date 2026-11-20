"""UI operators. Each one builds a v1 JSON command and runs it through ``api.execute``."""

from __future__ import annotations

import itertools
import json

import bpy
from bpy.props import StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper

from .. import api
from ..vendor_core.motionbridge_core import new_command
from ..vendor_core.motionbridge_core.models import FINGERS

_counter = itertools.count(1)
MAX_COMMAND_FILE_BYTES = 1024 * 1024


def active_armature(context) -> bpy.types.Object | None:
    obj = context.active_object
    return obj if obj is not None and obj.type == "ARMATURE" else None


def record(context, resp: dict) -> None:
    state = context.window_manager.motionbridge
    state.last_status = resp.get("status", "")
    state.last_operation = resp.get("operation") or ""
    err = resp.get("error") or {}
    state.last_code = err.get("code", "")
    state.last_message = err.get("message", "") if err else "; ".join(w["message"] for w in resp.get("warnings", [])[:3])
    state.warning_count = len(resp.get("warnings", []))
    state.last_response = json.dumps(resp, indent=2, ensure_ascii=False)[:500000]


def run(context, operation: str, payload: dict | None = None, **kw) -> dict:
    resp = api.execute(new_command(operation, payload, command_id=f"ui-{next(_counter):05d}", **kw))
    record(context, resp)
    return resp


def finish(op, resp: dict, ok_message: str) -> set[str]:
    if resp["status"] != "ok":
        err = resp["error"]
        hint = err.get("details", {}).get("action")
        op.report({"ERROR"}, f"{err['code']}: {err['message']}" + (f" Next: {hint}." if hint else ""))
        return {"CANCELLED"}
    op.report({"INFO"}, ok_message)
    return {"FINISHED"}


def _timing(state) -> dict:
    payload = {
        "start_seconds": float(state.start_seconds),
        "duration_seconds": float(state.duration_seconds),
        "easing": state.easing,
        "keying": state.keying,
    }
    if state.stagger_seconds > 0:
        payload["stagger_seconds"] = float(state.stagger_seconds)
    return payload


def _op_id(state) -> dict:
    return {"operation_id": state.operation_id.strip()} if state.operation_id.strip() else {}


def _curls(state) -> dict:
    return {f: {"curl": float(getattr(state, f"curl_{f}"))} for f in FINGERS}


def _hand_controls(state) -> dict:
    """Every slider of the Hands panel as a set_semantic_pose payload fragment (schema 1.1)."""
    fingers = {f: {"curl": float(getattr(state, f"curl_{f}")), "spread": float(getattr(state, f"spread_{f}"))}
               for f in FINGERS}
    return {"fingers": fingers, "thumb_opposition": float(state.thumb_opposition), "relax": float(state.relax)}


def _policy(state) -> dict:
    payload = {"on_conflict": state.on_conflict}
    if state.on_conflict == "blend":
        payload["blend_weight"] = float(state.blend_weight)
    return payload


# -- live slider previews (update callbacks cannot report; results go to Diagnostics) --------

def preview_sliders(context) -> None:
    obj = active_armature(context)
    if obj is None:
        return
    state = context.window_manager.motionbridge
    run(context, "set_semantic_pose", dict(_hand_controls(state), side=state.side, output="preview"),
        character_id=obj.name)


def set_sliders(state, pose: dict) -> None:
    """Load a plan clip's targets (target/spread/opposition/relax) into the Hands sliders."""
    state.suppress_updates = True
    try:
        for f in FINGERS:
            setattr(state, f"curl_{f}", float(pose.get("target", {}).get(f, 0.0)))
            setattr(state, f"spread_{f}", float(pose.get("spread", {}).get(f, 0.0)))
        state.thumb_opposition = float(pose.get("opposition") or 0.0)
        state.relax = float(pose.get("relax") or 0.0)
    finally:
        state.suppress_updates = False


def reset_sliders(state) -> None:
    set_sliders(state, {})


def _mapping_payload(state, sides: list[str]) -> dict:
    overrides: dict = {}
    for item in state.mapping:
        if item.side not in sides:
            continue
        key = f"{item.side}.{item.finger}"
        bones = [b for b in (item.bone_1, item.bone_2, item.bone_3, item.bone_4) if b]
        if not item.enabled:
            overrides[key] = None
        elif len(bones) >= 2:
            overrides[key] = bones
    return {"sides": sides, "mapping_overrides": overrides} if overrides else {"sides": sides}


def _flip_overrides(state, profile: dict) -> dict:
    joint_overrides = {}
    for item in state.mapping:
        finger = profile.get("sides", {}).get(item.side, {}).get("fingers", {}).get(item.finger)
        if not finger:
            continue
        for i, flip in enumerate((item.flip_1, item.flip_2, item.flip_3, item.flip_4)):
            if flip and i < len(finger["flex_signs"]):
                joint_overrides[f"{item.side}.{item.finger}.{i}"] = {"flex_sign": -int(finger["flex_signs"][i])}
    return joint_overrides


def calibration_payload(context, obj, dry_run: bool) -> tuple[dict | None, dict]:
    """Two passes: compute the profile for the edited bones, then apply sign flips on top."""
    state = context.window_manager.motionbridge
    sides = sorted({item.side for item in state.mapping}) or ["left", "right"]
    payload = _mapping_payload(state, sides)
    first = run(context, "calibrate_rig", payload, character_id=obj.name, dry_run=True)
    if first["status"] != "ok":
        return None, first
    flips = _flip_overrides(state, first["data"]["profile"])
    if flips:
        payload["joint_overrides"] = flips
    if not dry_run:
        payload["confirm_low_confidence"] = bool(state.accept_low_confidence)
    return payload, first


def preview_test_curl(context) -> None:
    obj = active_armature(context)
    if obj is None or not context.window_manager.motionbridge.mapping:
        return
    state = context.window_manager.motionbridge
    payload, resp = calibration_payload(context, obj, dry_run=True)
    if payload is None:
        return
    if "joint_overrides" in payload:
        resp = run(context, "calibrate_rig", payload, character_id=obj.name, dry_run=True)
        if resp["status"] != "ok":
            return
    control = {"curl": float(state.test_curl), "spread": float(state.test_spread)}
    run(context, "set_semantic_pose", {"side": state.mapping_side, "output": "preview", "profile_source": "draft",
                                       "fingers": {state.mapping_finger: control}},
        character_id=obj.name)


class _ArmatureOperator(bpy.types.Operator):
    @classmethod
    def poll(cls, context):
        return active_armature(context) is not None


class MOTIONBRIDGE_OT_inspect_rig(_ArmatureOperator):
    bl_idname = "motionbridge.inspect_rig"
    bl_label = "Inspect Rig"
    bl_description = "Read bones, hierarchy, rest matrices and finger detection (read-only)"

    def execute(self, context):
        obj = active_armature(context)
        resp = run(context, "inspect_rig", {}, character_id=obj.name)
        if resp["status"] == "ok":
            data = resp["data"]
            det = data.get("finger_detection", {}).get("sides", {})
            found = sum(len(s.get("fingers", {})) for s in det.values())
            context.window_manager.motionbridge.inspect_summary = (
                f"{data['bone_count']} bones, {found}/10 fingers detected, profile: {data['profile']['status']}"
            )
        return finish(self, resp, "Rig inspected (nothing was modified)")


class MOTIONBRIDGE_OT_analyze_rig(_ArmatureOperator):
    bl_idname = "motionbridge.analyze_rig"
    bl_label = "Analyze Rig"
    bl_description = "Detect finger chains, confidence and flex axes (proposal only; nothing is saved)"

    def execute(self, context):
        obj = active_armature(context)
        state = context.window_manager.motionbridge
        resp = run(context, "propose_rig_profile", {}, character_id=obj.name)
        if resp["status"] == "ok":
            state.mapping.clear()
            state.mapping_character = obj.name
            profile = resp["data"]["profile"]
            detection = resp["data"]["diagnostics"]["detection"]["sides"]
            for side in ("right", "left"):
                for finger in FINGERS:
                    item = state.mapping.add()
                    item.side, item.finger = side, finger
                    data = profile["sides"].get(side, {}).get("fingers", {}).get(finger)
                    if data is None:
                        item.enabled = False
                        item.confidence = "missing"
                        item.reasons = "no chain detected; type the bone names"
                        continue
                    for i, bone in enumerate(data["joints"][:4], start=1):
                        setattr(item, f"bone_{i}", bone)
                    item.confidence = data["confidence"]
                    item.reasons = "; ".join(data.get("reasons", []))[:1000]
            missing = sum(len(s.get("missing", [])) for s in detection.values())
            low = len(resp["data"]["low_confidence"])
            return finish(self, resp, f"Analysis done: {missing} missing, {low} low-confidence finger(s). "
                                      "Next: Save Calibration")
        return finish(self, resp, "")


class MOTIONBRIDGE_OT_test_curl(_ArmatureOperator):
    bl_idname = "motionbridge.test_curl"
    bl_label = "Test Curl"
    bl_description = "Preview the selected finger fully curled with the edited (unconfirmed) mapping"

    def execute(self, context):
        state = context.window_manager.motionbridge
        if not state.mapping:
            self.report({"ERROR"}, "Run Analyze Rig first")
            return {"CANCELLED"}
        state.suppress_updates = True
        state.test_curl = 1.0
        state.suppress_updates = False
        preview_test_curl(context)
        if state.last_status != "ok":
            self.report({"ERROR"}, f"{state.last_code}: {state.last_message}")
            return {"CANCELLED"}
        self.report({"INFO"}, "Test pose previewed (not saved). Use Restore Pose to undo")
        return {"FINISHED"}


class MOTIONBRIDGE_OT_test_spread(_ArmatureOperator):
    bl_idname = "motionbridge.test_spread"
    bl_label = "Test Spread"
    bl_description = "Preview the selected finger fully spread (sideways) with the edited (unconfirmed) mapping"

    def execute(self, context):
        state = context.window_manager.motionbridge
        if not state.mapping:
            self.report({"ERROR"}, "Run Analyze Rig first")
            return {"CANCELLED"}
        state.suppress_updates = True
        state.test_curl, state.test_spread = 0.0, 1.0
        state.suppress_updates = False
        preview_test_curl(context)
        if state.last_status != "ok":
            self.report({"ERROR"}, f"{state.last_code}: {state.last_message}")
            return {"CANCELLED"}
        self.report({"INFO"}, "Spread previewed (not saved): the fingertip should move away from the middle finger")
        return {"FINISHED"}


_REVIEW_ORDER = {"missing": 0, "low": 1, "medium": 2}


class MOTIONBRIDGE_OT_next_review(bpy.types.Operator):
    bl_idname = "motionbridge.next_review"
    bl_label = "Next Finger to Review"
    bl_description = "Select the next finger whose detection is missing or not fully confident"

    def execute(self, context):
        state = context.window_manager.motionbridge
        pending = [m for m in state.mapping if m.confidence in _REVIEW_ORDER]
        if not pending:
            self.report({"INFO"}, "Every finger was detected with high confidence")
            return {"FINISHED"}
        pending.sort(key=lambda m: (_REVIEW_ORDER[m.confidence], m.side != state.mapping_side, FINGERS.index(m.finger)))
        keys = [(m.side, m.finger) for m in pending]
        current = (state.mapping_side, state.mapping_finger)
        nxt = keys[(keys.index(current) + 1) % len(keys)] if current in keys else keys[0]
        state.mapping_side, state.mapping_finger = nxt
        self.report({"INFO"}, f"Review {nxt[0]} {nxt[1]} ({len(pending)} to review)")
        return {"FINISHED"}


class MOTIONBRIDGE_OT_assign_selected_bone(_ArmatureOperator):
    bl_idname = "motionbridge.assign_selected_bone"
    bl_label = "Use Selected Bone"
    bl_description = "Fill this joint with the bone selected in the viewport (Pose Mode)"
    bl_options = {"REGISTER", "UNDO"}

    joint: bpy.props.IntProperty(name="Joint", min=1, max=4, default=1)

    def execute(self, context):
        obj = active_armature(context)
        state = context.window_manager.motionbridge
        bone = context.active_pose_bone or (obj.data.bones.active if obj else None)
        if bone is None:
            self.report({"ERROR"}, "Select a bone first (Pose Mode, click a bone)")
            return {"CANCELLED"}
        item = next((m for m in state.mapping if m.side == state.mapping_side and m.finger == state.mapping_finger), None)
        if item is None:
            self.report({"ERROR"}, "Run Analyze Rig first")
            return {"CANCELLED"}
        setattr(item, f"bone_{self.joint}", bone.name)
        item.enabled = True
        item.confidence = "high" if item.confidence == "missing" else item.confidence
        self.report({"INFO"}, f"{item.side} {item.finger} joint {self.joint} = {bone.name}")
        return {"FINISHED"}


class MOTIONBRIDGE_OT_upgrade_profile(_ArmatureOperator):
    bl_idname = "motionbridge.upgrade_profile"
    bl_label = "Add Spread & Opposition"
    bl_description = ("Keep the saved calibration (mapping, axes, manual fixes) and add the 0.2 controls: "
                      "spread, thumb opposition, relax and the pinch contact. The old profile is backed up")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = active_armature(context)
        resp = run(context, "calibrate_rig", {"mode": "extend_saved"}, character_id=obj.name)
        return finish(self, resp, "Profile upgraded (backup kept)")


class MOTIONBRIDGE_OT_confirm_mapping(_ArmatureOperator):
    bl_idname = "motionbridge.confirm_mapping"
    bl_label = "Confirm Mapping"
    bl_description = "Save the calibrated rig profile (embedded in the .blend and in the user data folder)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = active_armature(context)
        payload, resp = calibration_payload(context, obj, dry_run=False)
        if payload is not None:
            resp = run(context, "calibrate_rig", payload, character_id=obj.name)
        return finish(self, resp, "Rig profile saved")


class MOTIONBRIDGE_OT_restore_pose(bpy.types.Operator):
    bl_idname = "motionbridge.restore_pose"
    bl_label = "Restore Pose"
    bl_description = "Cancel every MotionBridge preview and restore the exact previous pose"

    def execute(self, context):
        resp = run(context, "cancel_preview", {"all": True})
        if resp["status"] == "ok":
            state = context.window_manager.motionbridge
            reset_sliders(state)
            state.suppress_updates = True
            state.test_curl = 0.0
            state.test_spread = 0.0
            state.suppress_updates = False
        return finish(self, resp, "Pose restored")


def parse_count_sequence(text: str) -> list[int]:
    numbers = [int(tok) for tok in text.replace(";", ",").replace(" ", ",").split(",") if tok.strip().isdigit()]
    return [n for n in numbers if 0 <= n <= 5][:20] or [1]


def _gesture_payload(state, output: str) -> dict:
    payload = {"gesture": state.gesture, "side": state.side, "strength": float(state.strength), "output": output}
    if state.gesture == "point":
        payload["finger"] = state.point_finger
    elif state.gesture == "count":
        payload.update(sequence=parse_count_sequence(state.count_sequence), count_style=state.count_style,
                       hold_fraction=float(state.hold_fraction))
    elif state.gesture == "wave_fingers":
        payload.update(cycles=int(state.wave_cycles), amplitude=float(state.wave_amplitude),
                       direction=state.wave_direction)
    payload.update(_timing(state))
    if state.gesture == "wave_fingers":
        payload.pop("stagger_seconds", None)  # each flap moves one finger: stagger does not apply
    if output == "commit":
        payload.update(_policy(state))
    else:
        payload.pop("keying", None)
    return payload


class MOTIONBRIDGE_OT_preview_gesture(_ArmatureOperator):
    bl_idname = "motionbridge.preview_gesture"
    bl_label = "Preview Gesture"
    bl_description = "Preview the gesture live while scrubbing the timeline (not saved)"

    def execute(self, context):
        obj = active_armature(context)
        state = context.window_manager.motionbridge
        resp = run(context, "animate_gesture", _gesture_payload(state, "plan"), character_id=obj.name, **_op_id(state))
        if resp["status"] == "ok":
            plan_id = resp["data"]["plan"]["plan_id"]
            resp = run(context, "preview_animation", {"plan_id": plan_id, "mode": "live"}, character_id=obj.name)
            if resp["status"] == "ok":
                context.scene.frame_set(context.scene.frame_current)
        return finish(self, resp, "Live preview active (not saved): scrub the timeline")


class MOTIONBRIDGE_OT_commit_gesture(_ArmatureOperator):
    bl_idname = "motionbridge.commit_gesture"
    bl_label = "Key Gesture"
    bl_description = "Write the gesture as keyframes in the MotionBridge-owned Action (existing keys are never overwritten)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = active_armature(context)
        state = context.window_manager.motionbridge
        resp = run(context, "animate_gesture", _gesture_payload(state, "commit"), character_id=obj.name, **_op_id(state))
        return finish(self, resp, "Gesture keyed")


class MOTIONBRIDGE_OT_key_pose(_ArmatureOperator):
    bl_idname = "motionbridge.key_pose"
    bl_label = "Key Slider Pose"
    bl_description = "Write a transition to the slider pose using the Timing settings"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = active_armature(context)
        state = context.window_manager.motionbridge
        payload = dict(_hand_controls(state), side=state.side, output="commit")
        payload.update(_timing(state))
        payload.update(_policy(state))
        resp = run(context, "set_semantic_pose", payload, character_id=obj.name, **_op_id(state))
        return finish(self, resp, "Pose keyed")


class MOTIONBRIDGE_OT_use_current_frame(bpy.types.Operator):
    bl_idname = "motionbridge.use_current_frame"
    bl_label = "Use Current Frame"
    bl_description = "Set the clip start from the current frame (converted to seconds)"

    def execute(self, context):
        scene = context.scene
        rate = scene.render.fps / scene.render.fps_base
        context.window_manager.motionbridge.start_seconds = max(0.0, (scene.frame_current - scene.frame_start) / rate)
        return {"FINISHED"}


class MOTIONBRIDGE_OT_remove_clip(_ArmatureOperator):
    bl_idname = "motionbridge.remove_clip"
    bl_label = "Remove Clip"
    bl_description = "Remove one MotionBridge clip (refuses if its keys were edited by hand)"
    bl_options = {"REGISTER", "UNDO"}

    operation_id: StringProperty(name="Operation ID")

    def execute(self, context):
        obj = active_armature(context)
        resp = run(context, "remove_animation", {"confirm": True}, character_id=obj.name, operation_id=self.operation_id)
        return finish(self, resp, f"Removed {self.operation_id}")


class MOTIONBRIDGE_OT_validate(_ArmatureOperator):
    bl_idname = "motionbridge.validate"
    bl_label = "Validate Animation"
    bl_description = "Check limits, continuity, timing and key fidelity of the committed MotionBridge animation"

    def execute(self, context):
        obj = active_armature(context)
        resp = run(context, "validate_animation", {"committed": True}, character_id=obj.name)
        if resp["status"] == "ok" and not resp["data"]["passed"]:
            self.report({"WARNING"}, f"Validation found {len(resp['data']['violations'])} problem(s); see Diagnostics")
            return {"FINISHED"}
        return finish(self, resp, "Validation passed")


class MOTIONBRIDGE_OT_run_command(bpy.types.Operator):
    bl_idname = "motionbridge.run_command"
    bl_label = "Run JSON Command"
    bl_description = "Execute one v1 JSON command (data only, never code); the response is stored in Diagnostics"

    command_json: StringProperty(name="Command JSON", options={"SKIP_SAVE"})

    def execute(self, context):
        resp = api.execute(self.command_json)
        record(context, resp)
        return finish(self, resp, f"{resp.get('operation')}: ok")


class MOTIONBRIDGE_OT_run_command_file(ImportHelper, bpy.types.Operator):
    bl_idname = "motionbridge.run_command_file"
    bl_label = "Run Command File"
    bl_description = "Execute a .json command, a JSON array of commands or a .jsonl file (data only, never code)"

    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json;*.jsonl", options={"HIDDEN"})

    def execute(self, context):
        try:
            with open(self.filepath, "rb") as handle:
                raw = handle.read(MAX_COMMAND_FILE_BYTES + 1)
        except OSError as exc:
            self.report({"ERROR"}, f"FILE_ACCESS_DENIED: {exc.strerror}")
            return {"CANCELLED"}
        if len(raw) > MAX_COMMAND_FILE_BYTES:
            self.report({"ERROR"}, "INVALID_SCHEMA: command file larger than 1 MiB")
            return {"CANCELLED"}
        responses = api.execute_batch_text(raw.decode("utf-8", errors="replace"))
        if responses:
            record(context, responses[-1])
            context.window_manager.motionbridge.last_response = json.dumps(responses, indent=2, ensure_ascii=False)[:500000]
        failed = [r for r in responses if r["status"] != "ok"]
        if failed:
            first = failed[0]["error"]
            self.report({"ERROR"}, f"{len(failed)}/{len(responses)} command(s) failed; first: {first['code']}: {first['message']}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"{len(responses)} command(s) executed")
        return {"FINISHED"}


class MOTIONBRIDGE_OT_export_response(ExportHelper, bpy.types.Operator):
    bl_idname = "motionbridge.export_response"
    bl_label = "Export Last Response"
    bl_description = "Save the last JSON response/report to a file you choose"

    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={"HIDDEN"})

    def execute(self, context):
        text = context.window_manager.motionbridge.last_response or "{}"
        try:
            with open(self.filepath, "w", encoding="utf-8") as handle:
                handle.write(text)
        except OSError as exc:
            self.report({"ERROR"}, f"FILE_ACCESS_DENIED: {exc.strerror}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Saved {self.filepath}")
        return {"FINISHED"}


class MOTIONBRIDGE_OT_bridge_start(bpy.types.Operator):
    bl_idname = "motionbridge.bridge_start"
    bl_label = "Start Agent Bridge"
    bl_description = ("Let local AI agents (MCP) send MotionBridge commands to this Blender: 127.0.0.1 only, "
                      "with a new random token; stop it any time")

    def execute(self, context):
        try:
            info = api.start_bridge()
        except Exception as exc:  # noqa: BLE001 - surfaced to the person who clicked
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Agent bridge listening on 127.0.0.1:{info['port']}")
        return {"FINISHED"}


class MOTIONBRIDGE_OT_bridge_stop(bpy.types.Operator):
    bl_idname = "motionbridge.bridge_stop"
    bl_label = "Stop Agent Bridge"
    bl_description = "Close the local agent bridge and delete its connection file"

    def execute(self, context):
        api.stop_bridge()
        self.report({"INFO"}, "Agent bridge stopped")
        return {"FINISHED"}


CLASSES = (
    MOTIONBRIDGE_OT_bridge_start,
    MOTIONBRIDGE_OT_bridge_stop,
    MOTIONBRIDGE_OT_inspect_rig,
    MOTIONBRIDGE_OT_analyze_rig,
    MOTIONBRIDGE_OT_test_curl,
    MOTIONBRIDGE_OT_test_spread,
    MOTIONBRIDGE_OT_next_review,
    MOTIONBRIDGE_OT_assign_selected_bone,
    MOTIONBRIDGE_OT_upgrade_profile,
    MOTIONBRIDGE_OT_confirm_mapping,
    MOTIONBRIDGE_OT_restore_pose,
    MOTIONBRIDGE_OT_preview_gesture,
    MOTIONBRIDGE_OT_commit_gesture,
    MOTIONBRIDGE_OT_key_pose,
    MOTIONBRIDGE_OT_use_current_frame,
    MOTIONBRIDGE_OT_remove_clip,
    MOTIONBRIDGE_OT_validate,
    MOTIONBRIDGE_OT_run_command,
    MOTIONBRIDGE_OT_run_command_file,
    MOTIONBRIDGE_OT_export_response,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
