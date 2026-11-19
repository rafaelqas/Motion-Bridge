"""Operation dispatcher for the JSON contract v1 (host-agnostic).

``Engine.execute(command)`` always returns a response envelope (never raises): validation
errors, rig problems and unexpected failures are all reported with stable codes.
Non-destructive contract (plan section 7.3): ``inspect``/``propose``/``plan``/``validate``
and every ``dry_run`` perform no persistent writes; previews are reversible; commits only
touch MotionBridge-owned data.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from . import mathutil as mu
from .backend import PoseSnapshot, SceneBackend
from .curves import EASINGS
from .errors import MBError
from .gestures import describe_gestures, gesture_target
from .hands import channels_to_quaternion, pose_channel_values
from .models import FINGERS, BoneChannelValues, FCurveSpec, bone_rotation_data_path, rotation_property
from .profiles import ProfileRuntime, profile_summary, runtime, validate_profile
from .rig import build_profile, detect_fingers, low_confidence_items, profile_bones, rig_fingerprint
from .schema import MAX_COMMAND_BYTES, parse_json_strict, validate_command
from .timeline import (
    HandClip,
    build_channels,
    clip_frame_summary,
    expected_joint_values,
    find_conflicts,
    plan_keys,
    validate_clip_timing,
)
from .validation import compare_rotations, sample_frames, validate_timeline
from .version import ENGINE_VERSION, PLUGIN_VERSION, PROFILE_SCHEMA_VERSION, SCHEMA_VERSION, STATE_SCHEMA_VERSION

log = logging.getLogger("motionbridge")

AVAILABLE_OPERATIONS = (
    "get_capabilities", "list_characters", "inspect_rig", "propose_rig_profile", "calibrate_rig",
    "set_semantic_pose", "animate_gesture", "plan_animation", "preview_animation", "cancel_preview",
    "commit_animation", "inspect_animation", "remove_animation", "validate_animation",
)
PLANNED_OPERATIONS = {"import_visemes": "M3", "animate_target": "M5"}
MAX_PLANS = 64


@dataclass
class Plan:
    plan_id: str
    character_id: str
    clips: list[HandClip]
    profile_id: str
    profile_source: str


@dataclass
class PreviewRecord:
    preview_id: str
    character_id: str
    bones: list[str]
    snapshot: PoseSnapshot
    mode: str
    source: dict[str, Any]


@dataclass
class Ctx:
    cmd: dict[str, Any]
    warnings: list[dict[str, Any]] = field(default_factory=list)
    artifacts: list[dict[str, Any]] = field(default_factory=list)

    @property
    def payload(self) -> dict[str, Any]:
        return self.cmd["payload"]

    @property
    def character_id(self) -> str | None:
        return self.cmd.get("character_id")

    @property
    def operation_id(self) -> str | None:
        return self.cmd.get("operation_id")

    @property
    def dry_run(self) -> bool:
        return bool(self.cmd.get("dry_run"))

    def warn(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        entry: dict[str, Any] = {"code": code, "message": message}
        if details:
            entry["details"] = details
        self.warnings.append(entry)


def _r6(values: Sequence[float]) -> list[float]:
    return mu.round_seq(values, 6)


def digest_fcurves(fcurves: Sequence[FCurveSpec]) -> dict[str, str]:
    """Per-channel digest of keyframe data, rounded to absorb float32 storage."""
    out: dict[str, str] = {}
    for fc in fcurves:
        rows = []
        for k in sorted(fc.keys, key=lambda key: key.frame):
            rows.append([
                round(k.frame, 4), round(k.value, 5), k.interpolation, k.easing,
                [round(x, 4) for x in k.handle_left] if k.handle_left else None,
                [round(x, 4) for x in k.handle_right] if k.handle_right else None,
            ])
        blob = json.dumps(rows, separators=(",", ":"))
        out[fc.channel_key] = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]
    return out


class Engine:
    def __init__(self, backend: SceneBackend, *, max_command_bytes: int = MAX_COMMAND_BYTES) -> None:
        self.backend = backend
        self.max_command_bytes = max_command_bytes
        self._plans: OrderedDict[str, Plan] = OrderedDict()
        self._previews: dict[str, PreviewRecord] = {}
        self._preview_by_character: dict[str, str] = {}
        self._drafts: dict[str, dict[str, Any]] = {}
        self._preview_counter = 0
        self._suspended: list[tuple[str, PoseSnapshot]] = []

    # ------------------------------------------------------------------ API
    def execute(self, command: Any) -> dict[str, Any]:
        meta: dict[str, Any] = {"command_id": None, "operation": None, "operation_id": None, "dry_run": False}
        ctx: Ctx | None = None
        try:
            if isinstance(command, (str, bytes, bytearray)):
                command = parse_json_strict(command, self.max_command_bytes)
            elif isinstance(command, dict):
                try:
                    size = len(json.dumps(command, allow_nan=False).encode("utf-8"))
                except (TypeError, ValueError) as exc:
                    raise MBError("INVALID_SCHEMA", f"Command is not JSON-serializable: {exc}.", {"reason": "not_json"}) from exc
                if size > self.max_command_bytes:
                    raise MBError("INVALID_SCHEMA", f"Command is {size} bytes; the limit is {self.max_command_bytes}.",
                                  {"reason": "payload_too_large", "limit_bytes": self.max_command_bytes})
            if isinstance(command, dict):
                for key in ("command_id", "operation", "operation_id"):
                    value = command.get(key)
                    if isinstance(value, str) and len(value) <= 64:
                        meta[key] = value
                meta["dry_run"] = command.get("dry_run") is True
            cmd, warnings = validate_command(command)
            ctx = Ctx(cmd, warnings=list(warnings))
            handler: Callable[[Ctx], dict[str, Any]] = getattr(self, f"_op_{cmd['operation']}")
            data = handler(ctx)
            return self._response(meta, "ok", ctx, data=data)
        except MBError as err:
            return self._response(meta, "error", ctx, error=err)
        except Exception as exc:  # noqa: BLE001 - every failure must become a response
            log.exception("MotionBridge internal error while executing %s", meta.get("operation"))
            err = MBError("INTERNAL_ERROR", f"Unexpected {type(exc).__name__}: {exc}", {"exception": type(exc).__name__})
            return self._response(meta, "error", ctx, error=err)

    def execute_json(self, text: str | bytes) -> str:
        return json.dumps(self.execute(text), ensure_ascii=False, sort_keys=True)

    def active_previews(self) -> list[dict[str, Any]]:
        return [
            {"preview_id": r.preview_id, "character_id": r.character_id, "mode": r.mode, "bones": len(r.bones)}
            for r in self._previews.values()
        ]

    def shutdown(self) -> None:
        """Restore every active preview (called when the extension is disabled)."""
        for preview_id in list(self._previews):
            try:
                self._cancel(preview_id)
            except Exception:  # noqa: BLE001
                log.exception("Failed to restore preview %s during shutdown", preview_id)

    def suspend_previews(self) -> None:
        """Temporarily restore original poses (e.g. right before the host saves the file)."""
        self._suspended = []
        for record in self._previews.values():
            current = self.backend.read_pose(record.character_id, record.bones)
            self._suspended.append((record.character_id, current))
            self.backend.restore_pose(record.character_id, record.snapshot)

    def resume_previews(self) -> None:
        for character_id, pose in self._suspended:
            self.backend.restore_pose(character_id, pose)
        self._suspended = []

    def reset_for_new_file(self) -> None:
        """Restore previews and drop session plans/drafts (another file is being loaded)."""
        self.shutdown()
        self._previews.clear()
        self._preview_by_character.clear()
        self._plans.clear()
        self._drafts.clear()

    def forget_scene_state(self) -> None:
        """Drop previews/plans/drafts without touching the scene (a new file was loaded)."""
        for record in self._previews.values():
            try:
                self.backend.set_live_evaluator(record.character_id, None)
            except Exception:  # noqa: BLE001
                log.exception("Failed to stop live preview %s", record.preview_id)
        self._previews.clear()
        self._preview_by_character.clear()
        self._plans.clear()
        self._drafts.clear()

    # ------------------------------------------------------------- helpers
    def _response(self, meta: dict[str, Any], status: str, ctx: Ctx | None, *, data: dict[str, Any] | None = None,
                  error: MBError | None = None) -> dict[str, Any]:
        response: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "command_id": meta["command_id"],
            "operation": meta["operation"],
            "operation_id": meta["operation_id"],
            "status": status,
            "engine_version": ENGINE_VERSION,
            "dry_run": meta["dry_run"],
            "warnings": ctx.warnings if ctx else [],
            "artifacts": ctx.artifacts if ctx else [],
        }
        if status == "ok":
            response["data"] = data or {}
        else:
            assert error is not None
            response["error"] = error.to_dict()
        return response

    def _rig(self, character_id: str | None):
        if not character_id:
            raise MBError("INVALID_PARAMETER", "This operation needs character_id.", {"field": "character_id"})
        return self.backend.read_rig(character_id)

    def _profile(self, ctx: Ctx, character_id: str, source: str, sides: Sequence[str] = ()) -> tuple[dict[str, Any], ProfileRuntime, str]:
        if source == "draft":
            draft = self._drafts.get(character_id)
            if draft is None:
                raise MBError("RIG_NOT_CALIBRATED", f"No draft profile for '{character_id}' in this session.",
                              {"character_id": character_id, "action": "propose_rig_profile"})
            return draft, runtime(draft), "draft"
        rig = self.backend.read_rig(character_id)
        candidates = self.backend.find_profiles(character_id)
        stale: dict[str, Any] | None = None
        for raw, origin in candidates:
            try:
                profile = validate_profile(raw)
            except MBError as err:
                ctx.warn("PROFILE_INVALID", f"Ignored invalid profile from {origin}: {err.message}", {"origin": origin})
                continue
            current = rig_fingerprint(rig, profile_bones(profile))
            if current == profile["rig_fingerprint"]:
                rt = runtime(profile)
                for side in sides:
                    side_fingers = rt.side_fingers(side)
                    if not side_fingers:
                        raise MBError("RIG_NOT_CALIBRATED", f"The {side} hand is not mapped in profile {profile['profile_id']}.",
                                      {"side": side, "action": "run_calibration"})
                    for finger in side_fingers.values():
                        if not finger.calibrated:
                            raise MBError("RIG_NOT_CALIBRATED",
                                          f"The {side} {finger.finger} finger has no confirmed calibration.",
                                          {"joint": f"{side}.{finger.finger}", "action": "run_calibration"})
                return profile, rt, origin
            if origin == "embedded":
                # Same character name, different geometry: the rig changed after calibration.
                # Other origins (user directory, other embedded names) may describe other rigs.
                stale = {"profile_id": profile["profile_id"], "origin": origin}
        if stale is not None:
            raise MBError("RIG_NOT_CALIBRATED", f"The rig of '{character_id}' changed after calibration.",
                          {"reason": "fingerprint_mismatch", **stale, "action": "run_calibration"})
        raise MBError("RIG_NOT_CALIBRATED", f"'{character_id}' has no rig profile yet.",
                      {"reason": "no_profile", "action": "propose_rig_profile, then calibrate_rig"})

    def _clip(self, ctx: Ctx, rt: ProfileRuntime, spec: dict[str, Any], kind: str, operation_id: str | None) -> HandClip:
        side = spec["side"]
        if kind == "gesture":
            target = gesture_target(spec["gesture"], float(spec.get("strength", 1.0)), spec.get("finger"))
            params: dict[str, Any] = {"strength": float(spec.get("strength", 1.0))}
            if spec["gesture"] == "point":
                params["finger"] = spec.get("finger") or "index"
                if rt.finger(side, params["finger"]) is None:
                    raise MBError("RIG_NOT_CALIBRATED", f"The {side} {params['finger']} finger is not mapped.",
                                  {"joint": f"{side}.{params['finger']}", "action": "run_calibration"})
            dropped = [f for f in target if rt.finger(side, f) is None]
            for f in dropped:
                target.pop(f)
            if dropped:
                ctx.warn("FINGER_NOT_MAPPED", f"Gesture applied without unmapped finger(s): {', '.join(dropped)}.",
                         {"side": side, "fingers": dropped})
        else:
            target = {f: float(v["curl"]) for f, v in spec["fingers"].items()}
            params = {}
            missing = [f for f in target if rt.finger(side, f) is None]
            if missing:
                raise MBError("RIG_NOT_CALIBRATED", f"Finger(s) not mapped on the {side} hand: {', '.join(missing)}.",
                              {"side": side, "fingers": missing, "action": "run_calibration"})
        bezier = tuple(spec["bezier"]) if spec.get("bezier") else None
        clip = HandClip(
            operation_id=operation_id or "pending",
            kind=kind,
            side=side,
            start=float(spec["start_seconds"]),
            duration=float(spec["duration_seconds"]),
            target=target,
            easing=spec.get("easing", "ease_in_out_cubic"),
            bezier=bezier,  # type: ignore[arg-type]
            stagger=float(spec.get("stagger_seconds", 0.0)),
            track=spec.get("track", "hands"),
            gesture=spec.get("gesture") if kind == "gesture" else None,
            params=params,
        )
        if operation_id is None:
            clip.operation_id = "op_" + clip.clip_hash.split(":", 1)[1][:12]
        validate_clip_timing(clip)
        return clip

    def _committed(self, character_id: str) -> tuple[dict[str, Any] | None, list[HandClip]]:
        state = self.backend.read_owned_state(character_id)
        if not state:
            return None, []
        return state, [HandClip.from_dict(c) for c in state.get("clips", [])]

    def _store_plan(self, character_id: str, clips: list[HandClip], profile: dict[str, Any], source: str) -> Plan:
        blob = json.dumps({"character_id": character_id, "clips": [c.to_dict() for c in clips], "source": source},
                          sort_keys=True, separators=(",", ":"))
        plan_id = "plan_" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]
        plan = Plan(plan_id, character_id, clips, profile["profile_id"], source)
        self._plans[plan_id] = plan
        self._plans.move_to_end(plan_id)
        while len(self._plans) > MAX_PLANS:
            self._plans.popitem(last=False)
        return plan

    def _get_plan(self, ctx: Ctx, plan_id: str) -> Plan:
        plan = self._plans.get(plan_id)
        if plan is None:
            raise MBError("INVALID_PARAMETER", f"Unknown plan_id {plan_id!r} (plans live only in the current session).",
                          {"field": "payload.plan_id", "reason": "plan_not_found", "action": "plan_animation"})
        if ctx.character_id and ctx.character_id != plan.character_id:
            raise MBError("INVALID_PARAMETER", "character_id does not match the plan.",
                          {"field": "character_id", "plan_character_id": plan.character_id})
        return plan

    def _foreign(self, character_id: str, clips: Sequence[HandClip], rt: ProfileRuntime) -> list[dict[str, Any]]:
        paths = set()
        for clip in clips:
            for finger in clip.fingers:
                fr = rt.finger(clip.side, finger)
                if fr is None:
                    continue
                for joint in fr.joints:
                    paths.add(bone_rotation_data_path(joint.bone, joint.rotation_mode))
        return self.backend.find_foreign_channels(character_id, paths) if paths else []

    def _plan_summary(self, plan: Plan, rt: ProfileRuntime, committed: list[HandClip], ctx: Ctx) -> dict[str, Any]:
        tm = self.backend.time_map()
        plan_ids = {c.operation_id for c in plan.clips}
        context = [c for c in committed if c.operation_id not in plan_ids]
        combined = context + plan.clips
        fcurves, frame_range, bones = plan_keys(combined, rt, tm, "sparse")
        same_op = [c.operation_id for c in committed if c.operation_id in plan_ids]
        return {
            "plan_id": plan.plan_id,
            "character_id": plan.character_id,
            "profile_id": plan.profile_id,
            "profile_source": plan.profile_source,
            "clips": [dict(c.to_dict(), frames=clip_frame_summary(c, tm)) for c in plan.clips],
            "conflicts": {
                "committed": find_conflicts(plan.clips, context),
                "foreign": self._foreign(plan.character_id, plan.clips, rt),
                "existing_operation_ids": same_op,
            },
            "cost": {"fcurves": len(fcurves), "keys": sum(len(f.keys) for f in fcurves), "bones": len(set(bones))},
            "frame_range": _r6(frame_range),
            "time_map": tm.to_dict(),
        }

    def _start_preview(self, ctx: Ctx, character_id: str, values: Sequence[BoneChannelValues], mode: str,
                       source: dict[str, Any], evaluator: Callable[[float], Sequence[BoneChannelValues]] | None) -> dict[str, Any]:
        bones = sorted({v.bone for v in values})
        previous_id = self._preview_by_character.get(character_id)
        if previous_id is not None:
            prev = self._previews.pop(previous_id)
            self.backend.set_live_evaluator(character_id, None)
            extra = [b for b in bones if b not in prev.snapshot]
            snapshot = dict(prev.snapshot)
            if extra:
                snapshot.update(self.backend.read_pose(character_id, extra))
            ctx.warn("PREVIEW_REPLACED", f"Preview {previous_id} was replaced by a new preview on the same character.",
                     {"replaced_preview_id": previous_id})
            all_bones = sorted(set(bones) | set(prev.bones))
        else:
            snapshot = self.backend.read_pose(character_id, bones)
            all_bones = bones
        self._preview_counter += 1
        preview_id = f"pv_{self._preview_counter:04d}"
        record = PreviewRecord(preview_id, character_id, all_bones, snapshot, mode, source)
        self._previews[preview_id] = record
        self._preview_by_character[character_id] = preview_id
        try:
            self.backend.apply_pose(character_id, values)
            if evaluator is not None:
                self.backend.set_live_evaluator(character_id, evaluator)
        except Exception:
            self._cancel(preview_id)
            raise
        ctx.artifacts.append({"type": "preview", "name": preview_id, "owned": True})
        ctx.warn("PREVIEW_NOT_SAVED", "Preview is temporary: it is not saved with the file. Commit to keep it.",
                 {"preview_id": preview_id})
        return {"preview_id": preview_id, "mode": mode, "bones": all_bones}

    def _cancel(self, preview_id: str) -> PreviewRecord:
        record = self._previews.pop(preview_id, None)
        if record is None:
            raise MBError("PREVIEW_NOT_FOUND", f"No active preview {preview_id!r}.",
                          {"preview_id": preview_id, "active": sorted(self._previews)})
        if self._preview_by_character.get(record.character_id) == preview_id:
            del self._preview_by_character[record.character_id]
        try:
            self.backend.set_live_evaluator(record.character_id, None)
        finally:
            self.backend.restore_pose(record.character_id, record.snapshot)
        return record

    def _cancel_character_preview(self, ctx: Ctx, character_id: str) -> None:
        preview_id = self._preview_by_character.get(character_id)
        if preview_id is not None:
            self._cancel(preview_id)
            ctx.warn("PREVIEW_CANCELLED", f"Preview {preview_id} was cancelled before writing keyframes.",
                     {"preview_id": preview_id})

    def _values_at(self, clips: Sequence[HandClip], rt: ProfileRuntime, seconds: float) -> list[BoneChannelValues]:
        values: list[BoneChannelValues] = []
        for (side, finger_name), channel in build_channels(clips).items():
            curl = channel.value_at(seconds)
            values.extend(pose_channel_values(rt, side, {finger_name: curl}))
        return values

    # ---------------------------------------------------------- operations
    def _op_get_capabilities(self, ctx: Ctx) -> dict[str, Any]:
        return {
            "plugin_version": PLUGIN_VERSION,
            "engine_version": ENGINE_VERSION,
            "schema_version": SCHEMA_VERSION,
            "profile_schema_version": PROFILE_SCHEMA_VERSION,
            "host": self.backend.host_info(),
            "capabilities": [
                "inspect_rig", "rig_detection", "rig_calibration", "hand_curl", "hand_gestures",
                "preview_static", "preview_live", "commit_actions", "timeline_conflicts", "validation",
            ],
            "operations": {"available": list(AVAILABLE_OPERATIONS), "planned": dict(PLANNED_OPERATIONS)},
            "gestures": describe_gestures(),
            "easings": list(EASINGS),
            "keying": ["sparse", "bake"],
            "placements": ["auto", "active_action", "nla"],
            "policies": {"on_conflict": ["error", "replace_owned"], "reserved": {"on_conflict": ["blend"]}},
            "limits": {"max_command_bytes": self.max_command_bytes, "max_clips_per_plan": 64,
                       "max_duration_seconds": 600, "plans_cached": MAX_PLANS},
            "units": {"time": "seconds", "angles": "radians", "intensity": "[0,1]",
                      "sides": "character point of view", "frame": "seconds * fps / fps_base + scene.frame_start"},
        }

    def _op_list_characters(self, ctx: Ctx) -> dict[str, Any]:
        out = []
        for entry in self.backend.list_characters():
            if ctx.payload.get("selected_only") and not entry.get("selected"):
                continue
            cid = entry["character_id"]
            status = "none"
            try:
                self._profile(Ctx(ctx.cmd), cid, "saved")
                status = "calibrated"
            except MBError as err:
                if err.details.get("reason") == "fingerprint_mismatch":
                    status = "stale"
                elif cid in self._drafts:
                    status = "draft"
            state = self.backend.read_owned_state(cid)
            out.append(dict(entry, profile_status=status, owned_clips=len(state.get("clips", [])) if state else 0))
        return {"characters": out, "count": len(out)}

    def _op_inspect_rig(self, ctx: Ctx) -> dict[str, Any]:
        rig = self._rig(ctx.character_id)
        payload = ctx.payload
        bones = []
        if payload["include_bones"]:
            for bone in rig.bones:
                entry: dict[str, Any] = {
                    "name": bone.name,
                    "parent": bone.parent,
                    "children": list(bone.children),
                    "depth": rig.depth(bone.name),
                    "head": _r6(bone.head),
                    "tail": _r6(bone.tail),
                    "length": round(bone.length, 6),
                    "rotation_mode": bone.rotation_mode,
                    "use_deform": bone.use_deform,
                    "use_connect": bone.use_connect,
                    "constraints": list(bone.constraints),
                }
                if payload["include_matrices"]:
                    entry["matrix_local"] = [_r6(row) for row in bone.matrix_local]
                bones.append(entry)
        data: dict[str, Any] = {
            "character_id": rig.character_id,
            "bone_count": len(rig.bones),
            "fingerprint": rig_fingerprint(rig),
            "unit_scale": rig.unit_scale,
            "object_scale": _r6(rig.object_scale),
            "editable": rig.editable,
            "bones": bones,
        }
        if payload["include_proposal"]:
            detection = detect_fingers(rig)
            data["finger_detection"] = detection
        try:
            profile, _rt, origin = self._profile(Ctx(ctx.cmd), rig.character_id, "saved")
            data["profile"] = {"status": "calibrated", "origin": origin, **profile_summary(profile)}
        except MBError as err:
            data["profile"] = {"status": "stale" if err.details.get("reason") == "fingerprint_mismatch" else "none",
                               "details": err.details}
        return data

    def _op_propose_rig_profile(self, ctx: Ctx) -> dict[str, Any]:
        rig = self._rig(ctx.character_id)
        profile, diagnostics = build_profile(rig, sides=ctx.payload["sides"], confirmed=False,
                                             created_with=self.backend.host_info())
        self._drafts[rig.character_id] = profile
        low = low_confidence_items(profile)
        if low:
            ctx.warn("LOW_CONFIDENCE_MAPPING", f"{len(low)} finger(s) need review before calibration.", {"items": low})
        return {
            "profile": profile,
            "diagnostics": diagnostics,
            "low_confidence": low,
            "needs_review": bool(low),
            "saved": False,
        }

    def _op_calibrate_rig(self, ctx: Ctx) -> dict[str, Any]:
        rig = self._rig(ctx.character_id)
        payload = ctx.payload
        refs: dict[str, Sequence[float]] = {}
        if payload["use_current_pose_as_neutral"]:
            pose = self.backend.read_pose(rig.character_id, [b.name for b in rig.bones])
            for name, channels in pose.items():
                mode = channels["rotation_mode"]
                refs[name] = channels_to_quaternion(channels[rotation_property(mode)], mode)
        try:
            profile, diagnostics = build_profile(
                rig,
                sides=payload["sides"],
                mapping_overrides=payload.get("mapping_overrides"),
                hand_bone_overrides=payload.get("hand_bone_overrides"),
                joint_overrides=payload.get("joint_overrides"),
                reference_quaternions=refs,
                confirmed=not ctx.dry_run,
                created_with=self.backend.host_info(),
            )
        except ValueError as exc:
            raise MBError("INVALID_PARAMETER", str(exc), {"reason": "invalid_override"}) from exc
        profile = validate_profile(profile)
        for side in payload["sides"]:
            side_data = profile["sides"].get(side)
            missing = [f for f in FINGERS if not side_data or f not in side_data["fingers"]]
            if missing:
                ctx.warn("FINGER_NOT_MAPPED", f"{side}: no chain found for {', '.join(missing)}.",
                         {"side": side, "fingers": missing, "action": "mapping_overrides"})
        if not profile["sides"]:
            raise MBError("UNSUPPORTED_RIG", "No finger chains were found on this rig.",
                          {"character_id": rig.character_id, "action": "mapping_overrides"})
        low = low_confidence_items(profile)
        self._drafts[rig.character_id] = profile
        if ctx.dry_run:
            if low:
                ctx.warn("LOW_CONFIDENCE_MAPPING", f"{len(low)} finger(s) need review.", {"items": low})
            return {"profile_id": profile["profile_id"], "profile": profile, "diagnostics": diagnostics,
                    "low_confidence": low, "saved": False}
        if low and not payload["confirm_low_confidence"]:
            raise MBError("AMBIGUOUS_BONE_MAP", f"{len(low)} finger mapping(s) have low confidence.",
                          {"items": low, "action": "fix mapping_overrides/joint_overrides or set confirm_low_confidence"})
        artifacts = self.backend.save_profile(rig.character_id, profile, embed=payload["embed_in_blend"],
                                              user_dir=payload["save_to_user_dir"])
        ctx.artifacts.extend(artifacts)
        return {"profile_id": profile["profile_id"], "profile": profile, "diagnostics": diagnostics,
                "low_confidence": low, "saved": True}

    def _op_set_semantic_pose(self, ctx: Ctx) -> dict[str, Any]:
        payload = ctx.payload
        cid = self._rig(ctx.character_id).character_id
        profile, rt, _origin = self._profile(ctx, cid, payload["profile_source"],
                                             (payload["side"],) if payload["profile_source"] == "saved" else ())
        output = payload["output"]
        if output == "preview":
            curls = {f: float(v["curl"]) for f, v in payload["fingers"].items()}
            missing = [f for f in curls if rt.finger(payload["side"], f) is None]
            if missing:
                raise MBError("RIG_NOT_CALIBRATED", f"Finger(s) not mapped on the {payload['side']} hand: {', '.join(missing)}.",
                              {"side": payload["side"], "fingers": missing, "action": "run_calibration"})
            values = pose_channel_values(rt, payload["side"], curls)
            pose = {v.bone: _r6(v.values) for v in values}
            if ctx.dry_run:
                return {"output": "preview", "applied": False, "pose": pose}
            info = self._start_preview(ctx, cid, values, "static", {"type": "semantic_pose", "curls": curls}, None)
            return dict(info, output="preview", applied=True, pose=pose)
        clip = self._clip(ctx, rt, payload, "pose", ctx.operation_id)
        return self._plan_or_commit(ctx, cid, profile, rt, [clip], output, payload)

    def _op_animate_gesture(self, ctx: Ctx) -> dict[str, Any]:
        payload = ctx.payload
        cid = self._rig(ctx.character_id).character_id
        profile, rt, _origin = self._profile(ctx, cid, payload["profile_source"],
                                             (payload["side"],) if payload["profile_source"] == "saved" else ())
        clip = self._clip(ctx, rt, payload, "gesture", ctx.operation_id)
        return self._plan_or_commit(ctx, cid, profile, rt, [clip], payload["output"], payload)

    def _plan_or_commit(self, ctx: Ctx, cid: str, profile: dict[str, Any], rt: ProfileRuntime, clips: list[HandClip],
                        output: str, payload: dict[str, Any]) -> dict[str, Any]:
        source = payload.get("profile_source", "saved")
        plan = self._store_plan(cid, clips, profile, source)
        _state, committed = self._committed(cid)
        summary = self._plan_summary(plan, rt, committed, ctx)
        ctx.artifacts.append({"type": "plan", "name": plan.plan_id, "owned": True,
                              "operation_ids": [c.operation_id for c in clips]})
        if output == "plan" or ctx.dry_run:
            return {"output": "plan", "plan": summary}
        if output == "preview":
            end = max(c.end for c in clips)
            context = [c for c in committed if c.operation_id not in {x.operation_id for x in clips}]
            values = self._values_at(context + clips, rt, end)
            values = [v for v in values if v.bone in set(rt.bones())]
            info = self._start_preview(ctx, cid, values, "static", {"type": "plan", "plan_id": plan.plan_id}, None)
            return {"output": "preview", "plan": summary, "preview": dict(info, time_seconds=end)}
        result = self._commit(ctx, plan, payload)
        return {"output": "commit", "plan": summary, "commit": result}

    def _op_plan_animation(self, ctx: Ctx) -> dict[str, Any]:
        payload = ctx.payload
        cid = self._rig(ctx.character_id).character_id
        source = payload["profile_source"]
        sides = sorted({spec["side"] for spec in payload["clips"]})
        profile, rt, _origin = self._profile(ctx, cid, source, sides if source == "saved" else ())
        clips = []
        seen: set[str] = set()
        for index, spec in enumerate(payload["clips"]):
            clip = self._clip(ctx, rt, spec, spec["type"], spec.get("operation_id"))
            if clip.operation_id in seen:
                raise MBError("INVALID_PARAMETER", f"Duplicate operation_id {clip.operation_id!r} in plan.",
                              {"field": f"payload.clips[{index}].operation_id"})
            seen.add(clip.operation_id)
            clips.append(clip)
        internal = find_conflicts(clips)
        if internal:
            raise MBError("CHANNEL_CONFLICT", "Clips in this plan overlap on the same channels.",
                          {"conflicts": internal, "action": "schedule clips one after another or split channels"})
        plan = self._store_plan(cid, clips, profile, source)
        _state, committed = self._committed(cid)
        ctx.artifacts.append({"type": "plan", "name": plan.plan_id, "owned": True,
                              "operation_ids": [c.operation_id for c in clips]})
        return self._plan_summary(plan, rt, committed, ctx)

    def _op_preview_animation(self, ctx: Ctx) -> dict[str, Any]:
        payload = ctx.payload
        if payload.get("plan_id"):
            plan = self._get_plan(ctx, payload["plan_id"])
            cid = plan.character_id
            _profile_doc, rt, _origin = self._profile(ctx, cid, plan.profile_source)
            _state, committed = self._committed(cid)
            plan_ids = {c.operation_id for c in plan.clips}
            clips = [c for c in committed if c.operation_id not in plan_ids] + plan.clips
            focus = plan.clips
            source = {"type": "plan", "plan_id": plan.plan_id}
        elif ctx.operation_id:
            cid = self._rig(ctx.character_id).character_id
            _profile_doc, rt, _origin = self._profile(ctx, cid, "saved")
            _state, committed = self._committed(cid)
            focus = [c for c in committed if c.operation_id == ctx.operation_id]
            if not focus:
                raise MBError("INVALID_PARAMETER", f"No committed operation {ctx.operation_id!r}.",
                              {"field": "operation_id", "reason": "operation_not_found"})
            clips = committed
            source = {"type": "operation", "operation_id": ctx.operation_id}
        else:
            raise MBError("INVALID_PARAMETER", "preview_animation needs payload.plan_id or an envelope operation_id.",
                          {"field": "payload.plan_id"})
        tm = self.backend.time_map()
        bones_in_scope = set()
        for clip in focus:
            for finger in clip.fingers:
                fr = rt.finger(clip.side, finger)
                if fr:
                    bones_in_scope.update(j.bone for j in fr.joints)
        seconds = payload.get("time_seconds", max(c.end for c in focus))
        values = [v for v in self._values_at(clips, rt, seconds) if v.bone in bones_in_scope]
        key_frames = sorted({round(tm.frame(t), 6) for c in focus for t in (c.start, c.end)})
        if ctx.dry_run:
            return {"applied": False, "mode": payload["mode"], "time_seconds": seconds, "key_frames": key_frames,
                    "pose": {v.bone: _r6(v.values) for v in values}}
        evaluator = None
        if payload["mode"] == "live":
            frozen_clips, scope = list(clips), frozenset(bones_in_scope)

            def evaluator(frame: float) -> list[BoneChannelValues]:
                return [v for v in self._values_at(frozen_clips, rt, tm.seconds(frame)) if v.bone in scope]

        info = self._start_preview(ctx, cid, values, payload["mode"], source, evaluator)
        return dict(info, applied=True, time_seconds=seconds, time_frame=round(tm.frame(seconds), 6), key_frames=key_frames)

    def _op_cancel_preview(self, ctx: Ctx) -> dict[str, Any]:
        payload = ctx.payload
        if payload.get("all"):
            ids = sorted(self._previews)
        elif payload.get("preview_id"):
            ids = [payload["preview_id"]]
        else:
            raise MBError("INVALID_PARAMETER", "cancel_preview needs preview_id or all=true.", {"field": "payload"})
        if ctx.dry_run:
            missing = [i for i in ids if i not in self._previews]
            if missing:
                raise MBError("PREVIEW_NOT_FOUND", f"No active preview {missing[0]!r}.", {"preview_id": missing[0]})
            return {"cancelled": [], "would_cancel": ids, "restored": False}
        restored = []
        for preview_id in ids:
            record = self._cancel(preview_id)
            restored.append({"preview_id": preview_id, "character_id": record.character_id, "bones": len(record.bones)})
        return {"cancelled": ids, "restored": restored, "active_previews": len(self._previews)}

    def _op_commit_animation(self, ctx: Ctx) -> dict[str, Any]:
        plan = self._get_plan(ctx, ctx.payload["plan_id"])
        return self._commit(ctx, plan, ctx.payload)

    def _check_modified(self, ctx: Ctx, cid: str, state: dict[str, Any] | None, on_modified: str) -> list[str]:
        if not state or not state.get("fcurve_digests"):
            return []
        current = digest_fcurves(self.backend.read_owned_fcurves(cid))
        stored = state["fcurve_digests"]
        changed = sorted(k for k in set(stored) | set(current) if stored.get(k) != current.get(k))
        if changed and on_modified != "overwrite":
            raise MBError("ARTIFACT_MODIFIED", f"{len(changed)} MotionBridge channel(s) were edited after the last commit.",
                          {"channels": changed[:20], "channel_count": len(changed),
                           "action": "keep the edits (do nothing) or retry with on_modified='overwrite'"})
        if changed:
            ctx.warn("ARTIFACT_OVERWRITTEN", f"Overwrote {len(changed)} manually edited channel(s).", {"channels": changed[:20]})
        return changed

    def _write(self, ctx: Ctx, cid: str, clips: list[HandClip], rt: ProfileRuntime, profile: dict[str, Any],
               keying: str, placement: str) -> dict[str, Any]:
        tm = self.backend.time_map()
        self._cancel_character_preview(ctx, cid)
        if not clips:
            artifacts = self.backend.clear_owned_animation(cid)
            ctx.artifacts.extend(artifacts)
            return {"fcurve_count": 0, "key_count": 0, "frame_range": None}
        fcurves, frame_range, _bones = plan_keys(clips, rt, tm, keying)
        state = {
            "schema_version": STATE_SCHEMA_VERSION,
            "character_id": cid,
            "engine_version": ENGINE_VERSION,
            "profile_id": profile["profile_id"],
            "rig_fingerprint": profile["rig_fingerprint"],
            "keying": keying,
            "time_map": tm.to_dict(),
            "clips": [c.to_dict() for c in sorted(clips, key=lambda c: (c.start, c.operation_id))],
            "owned_channels": [[fc.data_path, fc.index] for fc in fcurves],
            "written_with": self.backend.host_info(),
        }
        artifacts = self.backend.write_owned_animation(cid, fcurves, state, placement)
        for art in artifacts:
            art.setdefault("operation_ids", [c.operation_id for c in clips])
        state["fcurve_digests"] = digest_fcurves(self.backend.read_owned_fcurves(cid))
        state["artifacts"] = [{k: v for k, v in art.items() if k != "operation_ids"} for art in artifacts]
        self.backend.store_owned_state(cid, state)
        ctx.artifacts.extend(artifacts)
        return {"fcurve_count": len(fcurves), "key_count": sum(len(f.keys) for f in fcurves),
                "frame_range": _r6(frame_range)}

    def _commit(self, ctx: Ctx, plan: Plan, payload: dict[str, Any]) -> dict[str, Any]:
        on_conflict = payload.get("on_conflict", "error")
        if on_conflict == "blend":
            raise MBError("INVALID_PARAMETER", "on_conflict='blend' is reserved for M2 (not available in 0.1.0).",
                          {"field": "payload.on_conflict", "available": ["error", "replace_owned"]})
        if plan.profile_source != "saved":
            raise MBError("RIG_NOT_CALIBRATED", "Commits require a confirmed (saved) rig profile, not a draft.",
                          {"action": "calibrate_rig"})
        cid = plan.character_id
        sides = sorted({c.side for c in plan.clips})
        profile, rt, _origin = self._profile(ctx, cid, "saved", sides)
        if profile["profile_id"] != plan.profile_id:
            ctx.warn("PROFILE_CHANGED_SINCE_PLAN", "The rig profile changed after planning; keys use the current profile.",
                     {"planned_profile_id": plan.profile_id, "current_profile_id": profile["profile_id"]})
        state, committed = self._committed(cid)
        by_id = {c.operation_id: c for c in committed}
        new, unchanged, replaced = [], [], []
        for clip in plan.clips:
            old = by_id.get(clip.operation_id)
            if old is None:
                new.append(clip)
            elif old.clip_hash == clip.clip_hash:
                unchanged.append(clip.operation_id)
            elif on_conflict == "replace_owned":
                replaced.append(clip.operation_id)
                new.append(clip)
            else:
                raise MBError("OPERATION_EXISTS_WITH_DIFFERENT_HASH",
                              f"Operation {clip.operation_id!r} already exists with different parameters.",
                              {"operation_id": clip.operation_id, "existing_hash": old.clip_hash, "new_hash": clip.clip_hash,
                               "action": "use a new operation_id or on_conflict='replace_owned'"})
        remaining = [c for c in committed if c.operation_id not in {n.operation_id for n in new}]
        conflicts = find_conflicts(new, remaining)
        removed_by_policy: list[str] = []
        if conflicts:
            if on_conflict != "replace_owned":
                raise MBError("CHANNEL_CONFLICT", "New clips overlap committed MotionBridge clips on the same channels.",
                              {"conflicts": conflicts, "action": "choose other times or on_conflict='replace_owned'"})
            removed_by_policy = sorted({oid for c in conflicts for oid in c["operation_ids"]} - {n.operation_id for n in new})
            remaining = [c for c in remaining if c.operation_id not in removed_by_policy]
            ctx.warn("CLIPS_REPLACED", f"Removed {len(removed_by_policy)} overlapping owned clip(s).",
                     {"operation_ids": removed_by_policy})
        combined = remaining + new
        tm = self.backend.time_map()
        needs_rebake = bool(new) or bool(removed_by_policy)
        if not needs_rebake and state:
            if (state.get("profile_id") != profile["profile_id"] or state.get("engine_version") != ENGINE_VERSION
                    or state.get("time_map") != tm.to_dict() or state.get("keying") != payload.get("keying", "sparse")):
                needs_rebake = True
                ctx.warn("REBAKED", "Profile, engine, keying or frame rate changed since the last bake; keys were regenerated.")
        foreign = self._foreign(cid, combined, rt)
        if foreign:
            raise MBError("CHANNEL_CONFLICT", "Animation not owned by MotionBridge already drives these bones.",
                          {"foreign": foreign[:20], "foreign_count": len(foreign),
                           "action": "remove those keys/strips or exclude these fingers; MotionBridge never overwrites them"})
        result: dict[str, Any] = {
            "committed": [c.operation_id for c in new],
            "unchanged": unchanged,
            "replaced": replaced,
            "removed_by_policy": removed_by_policy,
            "clips": [c.to_dict() for c in combined],
        }
        if not needs_rebake:
            result.update({"written": False, "reason": "identical operation already committed"})
            return result
        self._check_modified(ctx, cid, state, payload.get("on_modified", "error"))
        if ctx.dry_run:
            result.update({"written": False, "reason": "dry_run"})
            return result
        written = self._write(ctx, cid, combined, rt, profile, payload.get("keying", "sparse"), payload.get("placement", "auto"))
        result.update(written)
        result["written"] = True
        return result

    def _op_inspect_animation(self, ctx: Ctx) -> dict[str, Any]:
        cid = self._rig(ctx.character_id).character_id
        state, committed = self._committed(cid)
        tm = self.backend.time_map()
        changed: list[str] = []
        if state and state.get("fcurve_digests"):
            current = digest_fcurves(self.backend.read_owned_fcurves(cid))
            stored = state["fcurve_digests"]
            changed = sorted(k for k in set(stored) | set(current) if stored.get(k) != current.get(k))
        info = {
            "has_owned_animation": state is not None,
            "modified_channels": changed[:50],
            "modified": bool(changed),
            "keying": state.get("keying") if state else None,
            "profile_id": state.get("profile_id") if state else None,
            "time_map": state.get("time_map") if state else None,
            "artifacts": state.get("artifacts", []) if state else [],
        }
        if ctx.operation_id:
            match = [c for c in committed if c.operation_id == ctx.operation_id]
            if not match:
                raise MBError("INVALID_PARAMETER", f"No committed operation {ctx.operation_id!r}.",
                              {"field": "operation_id", "reason": "operation_not_found",
                               "known": [c.operation_id for c in committed][:50]})
            clip = match[0]
            return dict(info, clip=dict(clip.to_dict(), frames=clip_frame_summary(clip, tm)))
        return dict(info, clips=[dict(c.to_dict(), frames=clip_frame_summary(c, tm)) for c in committed])

    def _op_remove_animation(self, ctx: Ctx) -> dict[str, Any]:
        cid = self._rig(ctx.character_id).character_id
        state, committed = self._committed(cid)
        target = [c for c in committed if c.operation_id == ctx.operation_id]
        if not target:
            raise MBError("INVALID_PARAMETER", f"No committed operation {ctx.operation_id!r}.",
                          {"field": "operation_id", "reason": "operation_not_found"})
        self._check_modified(ctx, cid, state, ctx.payload["on_modified"])
        remaining = [c for c in committed if c.operation_id != ctx.operation_id]
        if ctx.dry_run:
            return {"removed": [], "would_remove": [ctx.operation_id], "remaining": len(remaining)}
        if remaining:
            sides = sorted({c.side for c in remaining})
            profile, rt, _origin = self._profile(ctx, cid, "saved", sides)
            written = self._write(ctx, cid, remaining, rt, profile, state.get("keying", "sparse") if state else "sparse", "auto")
        else:
            self._cancel_character_preview(ctx, cid)
            ctx.artifacts.extend(self.backend.clear_owned_animation(cid))
            written = {"fcurve_count": 0, "key_count": 0, "frame_range": None}
        return dict(written, removed=[ctx.operation_id], remaining=len(remaining))

    def _op_validate_animation(self, ctx: Ctx) -> dict[str, Any]:
        payload = ctx.payload
        tm = self.backend.time_map()
        if payload.get("plan_id"):
            plan = self._get_plan(ctx, payload["plan_id"])
            cid = plan.character_id
            _p, rt, _o = self._profile(ctx, cid, plan.profile_source)
            _state, committed = self._committed(cid)
            plan_ids = {c.operation_id for c in plan.clips}
            clips = [c for c in committed if c.operation_id not in plan_ids] + plan.clips
            fcurves, _rng, _bones = plan_keys(clips, rt, tm, "sparse")
            report = validate_timeline(clips, rt, tm, max_step_deg=payload["max_step_deg"], fcurves=fcurves)
            report["scope"] = {"type": "plan", "plan_id": plan.plan_id}
        elif payload["committed"] or ctx.operation_id:
            cid = self._rig(ctx.character_id).character_id
            state, clips = self._committed(cid)
            if not clips:
                raise MBError("INVALID_PARAMETER", f"'{cid}' has no committed MotionBridge animation.",
                              {"reason": "nothing_committed"})
            sides = sorted({c.side for c in clips})
            _p, rt, _o = self._profile(ctx, cid, "saved", sides)
            fcurves = self.backend.read_owned_fcurves(cid)
            report = validate_timeline(clips, rt, tm, max_step_deg=payload["max_step_deg"], fcurves=fcurves)
            frames = sample_frames(clips, tm)
            expected = expected_joint_values(clips, rt, tm, frames)
            bones = sorted(expected)
            sampled = self.backend.sample_owned(cid, bones, frames)
            modes = {j.bone: j.rotation_mode for fr in rt.fingers.values() for j in fr.joints}
            keying = state.get("keying", "sparse") if state else "sparse"
            tolerance = payload["tolerance_deg"] if keying == "sparse" else min(payload["tolerance_deg"], 0.1)
            fidelity = compare_rotations(expected, sampled, modes, frames, tolerance)
            report["fidelity"] = fidelity
            if not fidelity["passed"]:
                report["passed"] = False
                report["violations"].append({"check": "fidelity", **fidelity})
            report["scope"] = {"type": "committed", "keying": keying}
        else:
            raise MBError("INVALID_PARAMETER", "validate_animation needs plan_id, committed=true or an operation_id.",
                          {"field": "payload"})
        if not report["passed"]:
            ctx.warn("VALIDATION_FAILED", f"{len(report['violations'])} validation problem(s) found.")
        return report

    def _op_import_visemes(self, ctx: Ctx) -> dict[str, Any]:
        raise MBError("INVALID_PARAMETER", "import_visemes is planned for milestone M3 and not available in 0.1.0.",
                      {"reason": "operation_not_available", "available_from": "M3"})

    def _op_animate_target(self, ctx: Ctx) -> dict[str, Any]:
        raise MBError("INVALID_PARAMETER", "animate_target is planned for milestone M5 and not available in 0.1.0.",
                      {"reason": "operation_not_available", "available_from": "M5"})


def new_command(operation: str, payload: dict[str, Any] | None = None, *, command_id: str = "cmd",
                character_id: str | None = None, operation_id: str | None = None, dry_run: bool = False) -> dict[str, Any]:
    """Convenience builder for tests, the UI and scripts."""
    cmd: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "command_id": command_id,
        "operation": operation,
        "character_id": character_id,
        "dry_run": dry_run,
        "payload": copy.deepcopy(payload or {}),
    }
    if operation_id is not None:
        cmd["operation_id"] = operation_id
    return cmd


__all__ = ["Engine", "new_command", "digest_fcurves", "AVAILABLE_OPERATIONS", "PLANNED_OPERATIONS"]
