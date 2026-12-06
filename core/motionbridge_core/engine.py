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
import math
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from . import mathutil as mu
from .backend import PoseSnapshot, SceneBackend
from .curves import EASINGS
from .errors import MBError
from .grasp import (
    held_before,
    chain_data_paths,
    identity_values,
    is_layer,
    layer_delta,
    reach_conflicts,
    reach_data_paths,
    reach_fcurves,
    reach_hash,
    reach_values_at,
    reach_window,
    snapshot_values,
)
from .aim import finger_controls_at, window_weights
from . import armpose
from .body import detect_body, detect_root
from .gait import GRAVITY, JUMP_DEFAULTS, LEG_METERS, RUN_DEFAULTS, WALK_DEFAULTS
from .bodygest import (
    BODY_GESTURES,
    DEFAULT_AMPLITUDE_DEG,
    DEFAULT_CYCLES,
    SPINE_LIMIT_DEG,
    clavicle_of,
    detect_spine,
    envelope,
    gesture_angles,
)
from . import joints as jnt
from .look import DEFAULT_LIMITS_DEG, LOOK_SIDE, build_layer_record, build_look_record, detect_head_chain, key_times, look_weights, parse_forward
from .gestures import GESTURES, Beat, HandPose, count_beats, describe_gestures, gesture_pose, wave_beats
from .hands import FingerControl, channels_to_quaternion, pose_channel_values, quaternion_to_channels
from .models import FINGERS, BoneChannelValues, FCurveSpec, bone_rotation_data_path, rotation_property
from .profiles import ProfileRuntime, has_hand_controls, profile_summary, runtime, validate_profile
from .rig import (
    build_profile,
    control_review_items,
    detect_fingers,
    extend_profile,
    low_confidence_items,
    profile_bones,
    rig_fingerprint,
)
from .schema import MAX_COMMAND_BYTES, parse_json_strict, validate_command
from .timeline import (
    HandClip,
    affected_fingers,
    build_channels,
    clip_frame_summary,
    expected_joint_values,
    find_conflicts,
    group_by_operation,
    operation_hash,
    plan_keys,
    pose_at,
    validate_clip_timing,
)
from .validation import compare_rotations, sample_frames, validate_timeline
from .version import ENGINE_VERSION, PLUGIN_VERSION, PROFILE_SCHEMA_VERSION, SCHEMA_VERSION, STATE_SCHEMA_VERSION

log = logging.getLogger("motionbridge")

AVAILABLE_OPERATIONS = (
    "get_capabilities", "list_characters", "inspect_rig", "propose_rig_profile", "calibrate_rig",
    "set_semantic_pose", "animate_gesture", "plan_animation", "preview_animation", "cancel_preview",
    "commit_animation", "inspect_animation", "remove_animation", "validate_animation", "grasp_object", "look_at",
    "point_at", "touch", "move_hips", "move_torso", "body_gesture", "walk", "move_arm", "run", "jump",
    "pose_joints", "read_joints", "repair_animation", "close_fingers", "hold_object",
)
KNEE_STEP_LIMIT_DEG = {"walk": 30.0, "fast": 45.0}  # schema 1.19: per frame, relative to the thigh
PLANNED_OPERATIONS = {"import_visemes": "M3", "animate_target": "M5"}
MAX_PLANS = 64
MAX_CLIPS_PER_PLAN = 256
CONFLICT_POLICIES = ("error", "replace_owned", "blend", "schedule_after")


@dataclass
class Plan:
    plan_id: str
    character_id: str
    clips: list[HandClip]
    profile_id: str
    profile_source: str
    reaches: list[dict[str, Any]] = field(default_factory=list)
    """Arm reach records of grasp_object (schema 1.2); empty for finger-only plans."""
    on_conflict: str = "error"
    """Policy given when planning; validate_animation of the plan assumes it (replace_owned drops what it replaces)."""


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

    def _profile_optional(self, ctx: Ctx, character_id: str, source: str, sides: Sequence[str],
                          needs_hands: bool) -> tuple[dict[str, Any], ProfileRuntime | None, str]:
        """Like ``_profile``, but body-only work (look_at) runs without a hand calibration: when no finger clip is
        involved and the rig has no usable profile, a stub profile tied to the rig fingerprint is used."""
        hand_sides = [s for s in sides if s in ("left", "right")]
        try:
            return self._profile(ctx, character_id, source, hand_sides)
        except MBError as err:
            if needs_hands or err.code != "RIG_NOT_CALIBRATED" or hand_sides:
                raise
            rig = self.backend.read_rig(character_id)
            return {"profile_id": "body_only", "rig_fingerprint": rig_fingerprint(rig)}, None, "none"

    @staticmethod
    def _require_controls(rt: ProfileRuntime, side: str, pose: HandPose) -> None:
        """Non-zero spread/opposition need their 1.1 calibration (zero targets work everywhere)."""
        for finger, value in pose.spread.items():
            fr = rt.finger(side, finger)
            if abs(value) > 1e-12 and fr is not None and fr.spread is None:
                raise MBError("RIG_NOT_CALIBRATED", f"The {side} {finger} finger has no spread calibration.",
                              {"finger": f"{side}.{finger}", "control": "spread",
                               "action": "calibrate_rig with mode 'extend_saved' (keeps the current mapping)"})
        thumb = rt.finger(side, "thumb")
        if pose.opposition and thumb is not None and thumb.opposition is None:
            raise MBError("RIG_NOT_CALIBRATED", f"The {side} thumb has no opposition calibration.",
                          {"finger": f"{side}.thumb", "control": "opposition",
                           "action": "calibrate_rig with mode 'extend_saved' (keeps the current mapping)"})

    @staticmethod
    def _without_unmapped(rt: ProfileRuntime, side: str, pose: HandPose) -> tuple[HandPose, list[str]]:
        dropped = sorted({f for f in list(pose.curl) + list(pose.spread) if rt.finger(side, f) is None},
                         key=FINGERS.index)
        opposition = pose.opposition if rt.finger(side, "thumb") is not None else None
        kept = HandPose({f: v for f, v in pose.curl.items() if f not in dropped},
                        {f: v for f, v in pose.spread.items() if f not in dropped}, opposition, pose.relax)
        return kept, dropped

    def _clips(self, ctx: Ctx, rt: ProfileRuntime, spec: dict[str, Any], kind: str,
               operation_id: str | None) -> list[HandClip]:
        """One clip per beat: 1 for poses and pose gestures, several for count/wave_fingers.
        Every beat of one request shares its operation_id."""
        side = spec["side"]
        start, duration = float(spec["start_seconds"]), float(spec["duration_seconds"])
        stagger = float(spec.get("stagger_seconds", 0.0))
        gesture: str | None = None
        params: dict[str, Any] = {}
        if kind == "pose":
            fingers = spec.get("fingers", {})
            pose = HandPose({f: float(v["curl"]) for f, v in fingers.items() if "curl" in v},
                            {f: float(v["spread"]) for f, v in fingers.items() if "spread" in v},
                            spec.get("thumb_opposition"), spec.get("relax"))
            missing = [f for f in FINGERS if f in fingers and rt.finger(side, f) is None]
            if pose.opposition is not None and rt.finger(side, "thumb") is None:
                missing.append("thumb")
            if missing:
                raise MBError("RIG_NOT_CALIBRATED", f"Finger(s) not mapped on the {side} hand: {', '.join(sorted(set(missing)))}.",
                              {"side": side, "fingers": sorted(set(missing)), "action": "run_calibration"})
            self._require_controls(rt, side, pose)
            beats = [Beat(0.0, duration, pose, "pose")]
        else:
            gesture = spec["gesture"]
            strength = float(spec.get("strength", 1.0))
            params = {"strength": strength}
            if gesture == "point":
                params["finger"] = spec.get("finger") or "index"
                if rt.finger(side, params["finger"]) is None:
                    raise MBError("RIG_NOT_CALIBRATED", f"The {side} {params['finger']} finger is not mapped.",
                                  {"joint": f"{side}.{params['finger']}", "action": "run_calibration"})
            if gesture == "count":
                params.update(sequence=[int(n) for n in spec["sequence"]], count_style=spec.get("count_style", "index_first"),
                              hold_fraction=float(spec.get("hold_fraction", 0.4)))
                beats = count_beats(params["sequence"], duration, params["count_style"], params["hold_fraction"], strength)
            elif gesture == "wave_fingers":
                params.update(cycles=int(spec.get("cycles", 2)), amplitude=float(spec.get("amplitude", 0.7)),
                              direction=spec.get("direction", "pinky_to_index"),
                              include_thumb=bool(spec.get("include_thumb", False)),
                              base_curl=float(spec.get("base_curl", 0.0)))
                beats = wave_beats(duration, params["cycles"], params["amplitude"], params["direction"],
                                   params["include_thumb"], params["base_curl"], strength)
                stagger = 0.0
            else:
                pose = self._contact_pose(ctx, rt, side, gesture, gesture_pose(gesture, strength, spec.get("finger")),
                                          strength, params)
                beats = [Beat(0.0, duration, pose, gesture)]
            all_dropped: set[str] = set()
            trimmed = []
            for beat in beats:
                pose, dropped = self._without_unmapped(rt, side, beat.pose)
                all_dropped.update(dropped)
                if pose.curl or pose.spread or pose.opposition is not None or pose.relax is not None:
                    trimmed.append(Beat(beat.offset, beat.duration, pose, beat.label))
            if all_dropped:
                ctx.warn("FINGER_NOT_MAPPED", f"Gesture applied without unmapped finger(s): {', '.join(sorted(all_dropped))}.",
                         {"side": side, "fingers": sorted(all_dropped, key=FINGERS.index)})
            if not trimmed:
                raise MBError("RIG_NOT_CALIBRATED", f"No finger used by '{gesture}' is mapped on the {side} hand.",
                              {"side": side, "action": "run_calibration"})
            beats = trimmed
            for beat in beats:
                self._require_controls(rt, side, beat.pose)
        bezier = tuple(spec["bezier"]) if spec.get("bezier") else None
        clips: list[HandClip] = []
        for k, beat in enumerate(beats):
            clip_params = dict(params)
            if len(beats) > 1:
                clip_params["beat"] = k
            clip = HandClip(
                operation_id=operation_id or "pending",
                kind=kind,
                side=side,
                start=start + beat.offset,
                duration=beat.duration,
                target=dict(beat.pose.curl),
                easing=spec.get("easing", "ease_in_out_cubic"),
                bezier=bezier,  # type: ignore[arg-type]
                stagger=stagger,
                track=spec.get("track", "hands"),
                gesture=gesture,
                params=clip_params,
                spread=dict(beat.pose.spread),
                opposition=beat.pose.opposition,
                relax=beat.pose.relax,
                blend_weight=float(spec.get("blend_weight", 1.0)),
            )
            validate_clip_timing(clip)
            clips.append(clip)
        if operation_id is None:
            derived = "op_" + operation_hash(clips).split(":", 1)[1][:12]
            for clip in clips:
                clip.operation_id = derived
        return clips

    @staticmethod
    def _contact_pose(ctx: Ctx, rt: ProfileRuntime, side: str, gesture: str, pose: HandPose, strength: float,
                      params: dict[str, Any]) -> HandPose:
        """pinch/ok: use the profile's fitted thumb/index/opposition values so the tips touch."""
        contact = GESTURES[gesture].contact
        if not contact:
            return pose
        fit = rt.contact(side, contact)
        if fit is None:
            ctx.warn("CONTACT_NOT_FITTED", f"No {contact} contact fit for the {side} hand: default values are used.",
                     {"side": side, "action": "calibrate_rig (mode 'extend_saved' keeps the current mapping)"})
            return pose
        curl = dict(pose.curl)
        curl["thumb"] = round(strength * float(fit["thumb_curl"]), 12)
        curl["index"] = round(strength * float(fit["index_curl"]), 12)
        params["contact"] = contact
        if float(fit.get("relative_distance", 0.0)) > 0.15:
            ctx.warn("CONTACT_APPROXIMATE", f"The best {contact} contact on this rig leaves a gap "
                     f"({fit['relative_distance']:.0%} of the index length).", {"side": side, "fit": fit})
        return HandPose(curl, dict(pose.spread), round(strength * float(fit["opposition"]), 12), pose.relax)

    def _schedule_after(self, new: list[HandClip], placed: list[HandClip]) -> tuple[list[HandClip], list[dict[str, Any]]]:
        """Move each new operation (all its beats together) to start after the clips it overlaps."""
        placed = list(placed)
        out: list[HandClip] = []
        report: list[dict[str, Any]] = []
        for op, clips in group_by_operation(new).items():
            current = list(clips)
            original = min(c.start for c in current)
            for _attempt in range(len(placed) + 2):
                conflicts = find_conflicts(current, placed)
                if not conflicts:
                    break
                op_start = min(c.start for c in current)
                latest = max(entry["windows_seconds"][1][1] for entry in conflicts)
                current = [c.shifted(max(latest - op_start, 1e-6)) for c in current]
            else:
                raise MBError("CHANNEL_CONFLICT", f"Could not schedule {op!r} after the existing clips.",
                              {"operation_id": op, "action": "choose a later start_seconds"})
            moved = min(c.start for c in current)
            if moved > original + 1e-9:
                report.append({"operation_id": op, "from_seconds": round(original, 6), "to_seconds": round(moved, 6)})
            placed.extend(current)
            out.extend(current)
        return out, report

    def _committed(self, character_id: str) -> tuple[dict[str, Any] | None, list[HandClip]]:
        state = self.backend.read_owned_state(character_id)
        if not state:
            return None, []
        return state, [HandClip.from_dict(c) for c in state.get("clips", [])]

    @staticmethod
    def _state_reaches(state: dict[str, Any] | None) -> list[dict[str, Any]]:
        return [dict(r) for r in (state or {}).get("reaches", [])]

    def _store_plan(self, character_id: str, clips: list[HandClip], profile: dict[str, Any], source: str,
                    reaches: list[dict[str, Any]] | None = None) -> Plan:
        doc: dict[str, Any] = {"character_id": character_id, "clips": [c.to_dict() for c in clips], "source": source}
        if reaches:
            doc["reaches"] = reaches
        blob = json.dumps(doc, sort_keys=True, separators=(",", ":"))
        plan_id = "plan_" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]
        plan = Plan(plan_id, character_id, clips, profile["profile_id"], source, list(reaches or []))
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

    @staticmethod
    def _scope(clips: Sequence[HandClip], rt: ProfileRuntime) -> set[tuple[str, str]]:
        """(side, finger) pairs moved by ``clips`` (relax moves every mapped finger of its side)."""
        return {sf for sf in affected_fingers(build_channels(clips), rt) if rt.finger(*sf) is not None}

    def _foreign(self, character_id: str, clips: Sequence[HandClip], rt: ProfileRuntime) -> list[dict[str, Any]]:
        paths = set()
        for side, finger in self._scope(clips, rt):
            fr = rt.finger(side, finger)
            assert fr is not None
            for joint in fr.joints:
                paths.add(bone_rotation_data_path(joint.bone, joint.rotation_mode))
        return self.backend.find_foreign_channels(character_id, paths) if paths else []

    def _plan_summary(self, plan: Plan, rt: ProfileRuntime, committed: list[HandClip], ctx: Ctx) -> dict[str, Any]:
        tm = self.backend.time_map()
        plan_ids = {c.operation_id for c in plan.clips}
        context = [c for c in committed if c.operation_id not in plan_ids]
        combined = context + plan.clips
        fcurves, frame_range, bones = plan_keys(combined, rt, tm, "sparse") if combined else ([], [0.0, 0.0], [])
        same_op = [c.operation_id for c in committed if c.operation_id in plan_ids]
        summary_reaches = []
        foreign_arm: list[dict[str, Any]] = []
        if plan.reaches:
            state = self.backend.read_owned_state(plan.character_id)
            others = [r for r in self._state_reaches(state) if r["operation_id"] not in {x["operation_id"] for x in plan.reaches}]
            foreign_arm = self.backend.find_foreign_channels(plan.character_id, reach_data_paths(plan.reaches))
            for rec in plan.reaches:
                w0, w1 = reach_window(rec)
                summary_reaches.append({"operation_id": rec["operation_id"], "side": rec["side"], "object": rec["object"],
                                        "chain": rec["chain"], "window_seconds": [round(w0, 6), round(w1, 6)],
                                        "frames": [round(tm.frame(w0), 6), round(tm.frame(w1), 6)],
                                        "grasp_seconds": rec["grasp_seconds"], "attach": rec.get("attach"),
                                        "arm_mode": rec.get("arm_mode", "keys"), "report": rec.get("report", {})})
            reach_overlaps = reach_conflicts(plan.reaches, others)
            frame_range = [min(frame_range[0], *(r["frames"][0] for r in summary_reaches)) if combined else
                           min(r["frames"][0] for r in summary_reaches),
                           max(frame_range[1], *(r["frames"][1] for r in summary_reaches))]
        out = {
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
        if plan.reaches:
            out["reaches"] = summary_reaches
            out["conflicts"]["foreign"] = out["conflicts"]["foreign"] + foreign_arm
            out["conflicts"]["reaches"] = reach_overlaps
        return out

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

    def _reach_values(self, cid: str, reaches: Sequence[dict[str, Any]], seconds: float, *,
                      live: bool = False) -> list[BoneChannelValues]:
        """Arm values of reach records at a time. Layer records compose their delta over the arm's own animation,
        read at that time (``live``: the pose the scene has just evaluated for the current frame)."""
        base: dict[str, Sequence[float]] | None = None
        snap: dict[str, Any] = {}
        layered = [r for r in reaches if is_layer(r)]
        if layered:
            bones = sorted({b for r in layered for b in r["chain"]})
            snap = self.backend.read_pose(cid, bones) if live else self.backend.read_pose_at(cid, bones, seconds)
            modes = {b: r["rotation_modes"][b] for r in layered for b in r["chain"]}
            base = {b: snapshot_values(dict(snap[b], rotation_mode=modes[b])) for b in bones if b in snap}
        return reach_values_at(reaches, seconds, base, snap)

    def _values_at(self, clips: Sequence[HandClip], rt: ProfileRuntime, seconds: float,
                   scope: set[tuple[str, str]] | None = None) -> list[BoneChannelValues]:
        return [BoneChannelValues(bone, mode, quaternion_to_channels(q, mode))
                for bone, (q, mode) in pose_at(clips, rt, seconds, scope).items()]

    # ---------------------------------------------------------- operations
    def _op_get_capabilities(self, ctx: Ctx) -> dict[str, Any]:
        return {
            "plugin_version": PLUGIN_VERSION,
            "engine_version": ENGINE_VERSION,
            "schema_version": SCHEMA_VERSION,
            "profile_schema_version": PROFILE_SCHEMA_VERSION,
            "host": self.backend.host_info(),
            "capabilities": [
                "inspect_rig", "rig_detection", "rig_calibration", "hand_curl", "hand_spread", "thumb_opposition",
                "hand_relax", "hand_gestures", "sequence_gestures", "preview_static", "preview_live", "commit_actions",
                "timeline_conflicts", "timeline_blend", "timeline_schedule_after", "profile_migration", "validation",
                "grasp_object", "arm_reach", "mesh_contact", "object_attachment", "look_at", "body_layer", "point_at", "touch", "move_hips", "planted_feet", "move_torso", "body_gestures", "walk", "walk_footfalls", "walk_ground", "foot_contact", "move_arm", "run", "crossing_feet", "jump", "run_ramp", "legs_mesh_check", "running_jump", "jump_ground", "curved_run_up", "one_foot_landing", "take_off_choice", "gather_control", "fix_suggestions", "on_impossible", "joint_sliders", "declared_contacts", "repair", "finger_contact", "hold_release", "palm_on", "seat_contact", "body_vs_objects", "body_readouts", "hand_to_hand",
            ],
            "operations": {"available": list(AVAILABLE_OPERATIONS), "planned": dict(PLANNED_OPERATIONS)},
            "controls": {
                "curl": {"per": "finger", "range": [0, 1], "meaning": "0 = calibrated extended, 1 = maximum safe flexion"},
                "spread": {"per": "finger", "range": [-1, 1], "meaning": "+ away from the middle finger (middle: toward the index)",
                           "needs": "profile spread calibration (schema 1.1)"},
                "thumb_opposition": {"per": "hand", "range": [0, 1], "meaning": "thumb turned toward the fingers",
                                     "needs": "profile opposition calibration (schema 1.1)"},
                "relax": {"per": "hand", "range": [0, 1], "meaning": "blend toward the profile's natural relaxed hand"},
            },
            "gestures": describe_gestures(),
            "easings": list(EASINGS),
            "keying": ["sparse", "bake"],
            "placements": ["auto", "active_action", "nla"],
            "policies": {"on_conflict": list(CONFLICT_POLICIES), "calibrate_rig_mode": ["full", "extend_saved"]},
            "limits": {"max_command_bytes": self.max_command_bytes, "max_clips_per_plan": MAX_CLIPS_PER_PLAN,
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
            controls = False
            review: list[dict[str, Any]] = []
            try:
                saved, _rt, _origin = self._profile(Ctx(ctx.cmd), cid, "saved")
                status = "calibrated"
                controls = has_hand_controls(saved)
                # Weak spots of the saved calibration, so an agent knows them without re-proposing.
                review = [{"finger": i["finger"], "control": i["control"], "confidence": "low"}
                          for i in control_review_items(saved)]
                review += [{"finger": i["finger"], "control": "mapping", "confidence": "low"}
                           for i in low_confidence_items(saved)]
            except MBError as err:
                if err.details.get("reason") == "fingerprint_mismatch":
                    status = "stale"
                elif cid in self._drafts:
                    status = "draft"
            state = self.backend.read_owned_state(cid)
            owned = len(set(group_by_operation(HandClip.from_dict(c) for c in state.get("clips", [])))
                        | {r["operation_id"] for r in state.get("reaches", [])}) if state else 0
            out.append(dict(entry, profile_status=status, hand_controls=controls, owned_clips=owned,
                            profile_review=review))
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
                    "custom_shape": bone.custom_shape,
                    "driven": list(bone.driven),
                    "visible": bone.visible,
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
        self._warn_controls(ctx, profile)
        return {
            "profile": profile,
            "diagnostics": diagnostics,
            "low_confidence": low,
            "needs_review": bool(low),
            "saved": False,
            "next_step": ("fix the low_confidence items with mapping_overrides/joint_overrides, then calibrate_rig"
                          if low else "calibrate_rig: this proposal is a draft and is not used until saved"),
        }

    @staticmethod
    def _warn_controls(ctx: Ctx, profile: dict[str, Any]) -> None:
        review = control_review_items(profile)
        if review:
            ctx.warn("LOW_CONFIDENCE_CONTROL", f"{len(review)} spread/opposition calibration(s) need a visual check.",
                     {"items": review})

    def _extend_saved(self, ctx: Ctx, rig: Any) -> dict[str, Any]:
        """calibrate_rig mode 'extend_saved': add spread/opposition/relax to the saved profile."""
        payload = ctx.payload
        saved, _rt, origin = self._profile(ctx, rig.character_id, "saved")
        profile, diagnostics = extend_profile(rig, saved)
        profile = validate_profile(profile)
        if not diagnostics["added"]:
            ctx.warn("NOTHING_TO_EXTEND", "The saved profile already has spread, opposition and relax.")
        self._warn_controls(ctx, profile)
        self._drafts[rig.character_id] = profile
        result = {"profile_id": profile["profile_id"], "profile": profile, "diagnostics": diagnostics,
                  "low_confidence": [], "mode": "extend_saved", "extended_from": origin}
        if ctx.dry_run:
            return dict(result, saved=False)
        artifacts = self.backend.save_profile(rig.character_id, profile, embed=payload["embed_in_blend"],
                                              user_dir=payload["save_to_user_dir"])
        ctx.artifacts.extend(artifacts)
        return dict(result, saved=True)

    def _op_calibrate_rig(self, ctx: Ctx) -> dict[str, Any]:
        rig = self._rig(ctx.character_id)
        payload = ctx.payload
        if payload.get("mode") == "extend_saved":
            return self._extend_saved(ctx, rig)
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
        self._warn_controls(ctx, profile)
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
            side = payload["side"]
            fingers = payload.get("fingers", {})
            pose = HandPose({f: float(v.get("curl", 0.0)) for f, v in fingers.items()},
                            {f: float(v["spread"]) for f, v in fingers.items() if "spread" in v},
                            payload.get("thumb_opposition"), payload.get("relax"))
            missing = [f for f in fingers if rt.finger(side, f) is None]
            if pose.opposition is not None and rt.finger(side, "thumb") is None:
                missing.append("thumb")
            if missing:
                raise MBError("RIG_NOT_CALIBRATED", f"Finger(s) not mapped on the {side} hand: {', '.join(missing)}.",
                              {"side": side, "fingers": missing, "action": "run_calibration"})
            self._require_controls(rt, side, pose)
            controls = {f: FingerControl(pose.curl.get(f, 0.0), pose.spread.get(f, 0.0)) for f in fingers}
            if pose.opposition is not None:
                thumb = controls.get("thumb", FingerControl())
                controls["thumb"] = FingerControl(thumb.curl, thumb.spread, float(pose.opposition))
            values = pose_channel_values(rt, side, controls, relax=float(pose.relax or 0.0))
            bone_pose = {v.bone: _r6(v.values) for v in values}
            if ctx.dry_run:
                return {"output": "preview", "applied": False, "pose": bone_pose}
            source = {"type": "semantic_pose", "curls": {f: c.curl for f, c in controls.items()},
                      "spread": {f: c.spread for f, c in controls.items() if c.spread},
                      "thumb_opposition": pose.opposition, "relax": pose.relax}
            info = self._start_preview(ctx, cid, values, "static", source, None)
            return dict(info, output="preview", applied=True, pose=bone_pose)
        clips = self._clips(ctx, rt, payload, "pose", ctx.operation_id)
        return self._plan_or_commit(ctx, cid, profile, rt, clips, output, payload)

    def _op_animate_gesture(self, ctx: Ctx) -> dict[str, Any]:
        payload = ctx.payload
        cid = self._rig(ctx.character_id).character_id
        profile, rt, _origin = self._profile(ctx, cid, payload["profile_source"],
                                             (payload["side"],) if payload["profile_source"] == "saved" else ())
        clips = self._clips(ctx, rt, payload, "gesture", ctx.operation_id)
        return self._plan_or_commit(ctx, cid, profile, rt, clips, payload["output"], payload)

    def _op_grasp_object(self, ctx: Ctx) -> dict[str, Any]:
        """Reach an object with one hand and hold it (schema 1.2).

        The host solver (it owns the meshes) picks where the object sits in the hand, the arm pose that puts
        the hand there and the finger controls that touch the mesh; this method turns that into a finger
        pose clip, an arm reach record and an optional attachment, then plans/previews/commits them.
        """
        payload = ctx.payload
        cid = self._rig(ctx.character_id).character_id
        side = payload["side"]
        profile, rt, _origin = self._profile(ctx, cid, "saved", (side,))
        self._cancel_character_preview(ctx, cid)  # the solver reads the real pose at grasp_seconds
        mapped = [f for f in FINGERS if rt.finger(side, f) is not None]
        if "thumb" not in mapped or not [f for f in mapped if f != "thumb"]:
            raise MBError("RIG_NOT_CALIBRATED", f"A pinch needs the {side} thumb and at least one other finger mapped.",
                          {"side": side, "mapped": mapped, "action": "run_calibration"})
        if rt.finger(side, "thumb").opposition is None:
            raise MBError("RIG_NOT_CALIBRATED", "The thumb has no opposition calibration (profile 1.0).",
                          {"side": side, "action": "calibrate_rig with mode 'extend_saved'"})
        side_doc = profile["sides"][side]
        fingers = {f: list(side_doc["fingers"][f]["joints"]) for f in mapped}

        def finger_pose(curls: dict[str, float], opposition: float) -> dict[str, list[float]]:
            controls = {f: FingerControl(float(c), 0.0) for f, c in curls.items() if f in fingers}
            thumb = controls.get("thumb", FingerControl(0.0, 0.0))
            controls["thumb"] = FingerControl(thumb.curl, 0.0, float(opposition))
            return {v.bone: list(v.values) for v in pose_channel_values(rt, side, controls)}

        def solve(p: dict[str, Any]) -> dict[str, Any]:
            t_g = float(p["grasp_seconds"])
            sol = self.backend.solve_grasp({
                "character_id": cid, "side": side, "object": p["object"], "seconds": t_g, "grip": p["grip"],
                "hand_bone": side_doc["hand_bone"], "fingers": fingers, "contacts": side_doc.get("contacts", {}),
                "palm_normal_armature": side_doc.get("palm_normal_armature"), "attach": bool(p["attach"]),
                "finger_pose": finger_pose, "reach_start_seconds": max(0.0, t_g - float(p["reach_seconds"])),
                "forward": self._forward_of(cid)})
            self._check_grasp_speed(cid, sol, p)
            return sol

        solution, payload, changes = self._solve_fixing(ctx, payload, solve)
        t_grasp = float(payload["grasp_seconds"])
        t_reach = max(0.0, t_grasp - float(payload["reach_seconds"]))
        close = min(float(payload["close_seconds"]), t_grasp) or min(0.05, float(payload["close_seconds"]))
        if changes:
            ctx.warn("ADJUSTED", f"{len(changes)} change(s) made so the grasp can be done.", {"adjusted": changes})
        op = ctx.operation_id or f"grasp_{side}_" + hashlib.sha256(payload["object"].encode("utf-8")).hexdigest()[:8]
        curls = {f: round(float(c), 4) for f, c in solution["fingers"]["curls"].items() if f in fingers}
        opposition = round(float(solution["fingers"]["opposition"]), 4)
        # Two beats, like a real reach: the hand pre-shapes on the way (thumb opposed, fingers half closed),
        # then the fingers close the rest of the way to contact. Spreading the thumb's turn over the whole
        # reach keeps the motion continuous (no 40-degree jumps per frame).
        pre_start = min(t_reach, t_grasp - close)
        clips = []
        if t_grasp - close - pre_start > 1e-6:
            pre = {"side": side, "start_seconds": pre_start, "duration_seconds": t_grasp - close - pre_start,
                   "fingers": {f: {"curl": round(c * 0.5, 4)} for f, c in curls.items()}, "thumb_opposition": opposition,
                   "easing": "ease_in_out_cubic"}
            clips += self._clips(ctx, rt, pre, "pose", op)
        final = {"side": side, "start_seconds": t_grasp - close, "duration_seconds": close,
                 "fingers": {f: {"curl": c} for f, c in curls.items()}, "thumb_opposition": opposition,
                 "easing": "ease_in_out_cubic"}
        clips += self._clips(ctx, rt, final, "pose", op)
        for beat, clip in enumerate(clips):
            clip.gesture = "grasp"
            clip.params = {"object": payload["object"], "grip": payload["grip"], "beat": beat,
                           "phase": "preshape" if beat < len(clips) - 1 else "contact"}
            clip.clip_hash = clip.compute_hash()
        chain = list(solution["chain"])
        modes = {b: solution["arm"][b]["rotation_mode"] for b in chain}
        target_values = {b: [round(float(v), 7) for v in solution["arm"][b]["values"]] for b in chain}
        # An arm animated by someone else (a body animation) is never overwritten: the reach becomes a layer of
        # delta rotations applied after that animation (identity at both ends, the correction at the grasp).
        foreign_arm = self.backend.find_foreign_channels(cid, chain_data_paths([{"chain": chain, "rotation_modes": modes}]))
        layer = bool(foreign_arm)
        if layer:
            base = self.backend.read_pose_at(cid, chain, t_grasp)
            start_values = {b: identity_values(modes[b]) for b in chain}
            target_values = {b: [round(float(v), 7) for v in layer_delta(
                snapshot_values(dict(base[b], rotation_mode=modes[b])), target_values[b], modes[b])] for b in chain}
        else:
            start = self.backend.read_pose_at(cid, chain, t_reach)
            start_values = {b: snapshot_values(dict(start[b], rotation_mode=modes[b])) for b in chain}
        keys = [{"seconds": round(t_reach, 6), "bones": start_values}, {"seconds": round(t_grasp, 6), "bones": target_values}]
        hold, back = float(payload["hold_seconds"]), float(payload["return_seconds"])
        way = solution.get("waypoint")  # schema 1.18: around the body, through a pose halfway
        way_values = None
        if way is not None:
            t_mid = t_reach + way["u"] * (t_grasp - t_reach)
            way_values = {b: [round(float(v), 7) for v in way["arm"][b]["values"]] for b in chain}
            if layer:
                base_mid = self.backend.read_pose_at(cid, chain, t_mid)
                way_values = {b: [round(float(v), 7) for v in layer_delta(
                    snapshot_values(dict(base_mid[b], rotation_mode=modes[b])), way_values[b], modes[b])] for b in chain}
            keys.insert(1, {"seconds": round(t_mid, 6), "bones": way_values})
        if back > 0:
            if hold > 0:
                keys.append({"seconds": round(t_grasp + hold, 6), "bones": target_values})
            if way_values is not None:
                keys.append({"seconds": round(t_grasp + hold + back * (1.0 - way["u"]), 6), "bones": way_values})
            keys.append({"seconds": round(t_grasp + hold + back, 6), "bones": start_values})
        attach = None
        if payload["attach"]:
            attach = {"object": payload["object"], "bone": side_doc["hand_bone"], "seconds": round(t_grasp, 6)}
            attach.update(solution.get("attach") or {})
        reach = {"operation_id": op, "side": side, "object": payload["object"], "chain": chain, "rotation_modes": modes,
                 "arm_mode": "layer" if layer else "keys", "keys": keys, "grasp_seconds": round(t_grasp, 6),
                 "attach": attach, "report": solution.get("report", {})}
        if layer:
            reach["layered_over"] = sorted({f.get("action") or f.get("source", "foreign") for f in foreign_arm})
        reach["hash"] = reach_hash(reach)
        if not solution.get("report", {}).get("all_touching", True):
            ctx.warn("GRASP_PARTIAL_CONTACT", "Not every finger touches the object; see report.contacts.",
                     {"contacts": solution["report"].get("contacts")})
        result = self._plan_or_commit(ctx, cid, profile, rt, clips, payload["output"],
                                      dict(payload, profile_source="saved"), [reach])
        result["grasp"] = {"operation_id": op, "object": payload["object"], "side": side, "arm_mode": reach["arm_mode"],
                           "fingers": {"curls": curls, "opposition": opposition}, "attach": attach,
                           "report": reach["report"]}
        if layer:
            result["grasp"]["layered_over"] = reach["layered_over"]
        if changes:
            result["grasp"]["adjusted"] = changes
        return result

    def _hand_request(self, ctx: Ctx, cid: str, side: str, spreads: dict[str, float] | None = None
                      ) -> tuple[dict[str, Any], ProfileRuntime, dict[str, Any], dict[str, Any]]:
        """What the host needs to measure one hand against a mesh (schema 1.20): the profile, the runtime, the side's
        document and a request with the finger bones and a finger_pose callable."""
        profile, rt, _origin = self._profile(ctx, cid, "saved", (side,))
        mapped = [f for f in FINGERS if rt.finger(side, f) is not None]
        if not mapped:
            raise MBError("RIG_NOT_CALIBRATED", f"No finger is mapped on the {side} hand.",
                          {"side": side, "action": "run_calibration"})
        side_doc = profile["sides"][side]
        fingers = {f: list(side_doc["fingers"][f]["joints"]) for f in mapped}
        spreads = spreads or {}
        has_opp = "thumb" in fingers and rt.finger(side, "thumb").opposition is not None

        def finger_pose(curls: dict[str, float], opposition: float | None) -> dict[str, list[float]]:
            controls = {f: FingerControl(float(c), float(spreads.get(f, 0.0))) for f, c in curls.items() if f in fingers}
            if "thumb" in controls and has_opp and opposition is not None:
                t = controls["thumb"]
                controls["thumb"] = FingerControl(t.curl, t.spread, float(opposition))
            return {v.bone: list(v.values) for v in pose_channel_values(rt, side, controls)}

        request = {"character_id": cid, "side": side, "hand_bone": side_doc["hand_bone"], "fingers": fingers,
                   "finger_pose": finger_pose, "palm_normal": side_doc.get("palm_normal_armature")}
        return profile, rt, side_doc, request

    def _op_close_fingers(self, ctx: Ctx) -> dict[str, Any]:
        """Close fingers until they touch an object (schema 1.20): the agent places the hand (move_arm, palm_on), the
        host closes each named finger from open until it meets the object's mesh, another object near the hand (schema
        1.24), the body or the curl the agent
        allows, and measures the result on the skin. A finger pose clip: the fingers close over close_seconds,
        ending at seconds, and stay so until another hand pose."""
        payload = ctx.payload
        cid = self._rig(ctx.character_id).character_id
        side = payload["side"]
        wanted = payload.get("fingers") or {}
        spreads = {f: float(v["spread"]) for f, v in wanted.items() if isinstance(v, dict) and "spread" in v}
        profile, rt, _side_doc, req = self._hand_request(ctx, cid, side, spreads)
        names = list(wanted) if wanted else list(req["fingers"])
        missing = [f for f in names if f not in req["fingers"]]
        if missing:
            raise MBError("RIG_NOT_CALIBRATED", f"Finger(s) not mapped on the {side} hand: {', '.join(missing)}.",
                          {"side": side, "fingers": missing, "action": "run_calibration"})
        targets = {f: {"max_curl": float((wanted.get(f) or {}).get("max_curl", 1.0))} for f in names}
        self._cancel_character_preview(ctx, cid)  # the host reads the hand as animated
        t = float(payload["seconds"])
        sol = self.backend.solve_close_fingers(dict(req, object=payload["object"], seconds=t, targets=targets,
                                                    thumb_opposition=payload.get("thumb_opposition")))
        report = sol["report"]
        if not report.get("touching"):
            pt = report.get("palm_to_object") or {}
            raise MBError("INVALID_PARAMETER", f"No finger reaches {payload['object']!r} from where the hand is at "
                          f"{t:g} s (the palm is {pt.get('gap', '?')} away).",
                          {"field": "payload.seconds", "reason": "nothing_to_touch", "report": report,
                           "action": "bring the hand to the object first: move_arm with a key {seconds, palm_on: "
                                     "{object}} at this time (or earlier, with after 'hold')"})
        close = min(float(payload["close_seconds"]), t) or min(0.05, float(payload["close_seconds"]))
        op = ctx.operation_id or f"close_{side}_" + hashlib.sha256(
            f"{payload['object']}:{t}".encode("utf-8")).hexdigest()[:8]
        curls = {f: round(float(c), 4) for f, c in sol["curls"].items()}
        spec: dict[str, Any] = {"side": side, "start_seconds": t - close, "duration_seconds": close,
                                "fingers": {f: dict({"curl": c}, **({"spread": spreads[f]} if f in spreads else {}))
                                            for f, c in curls.items()},
                                "easing": "ease_in_out_cubic"}
        if "thumb" in curls and rt.finger(side, "thumb").opposition is not None:
            spec["thumb_opposition"] = round(float(sol["opposition"]), 4)
        clips = self._clips(ctx, rt, spec, "pose", op)
        for clip in clips:
            clip.gesture = "close_fingers"
            clip.params = {"object": payload["object"]}
            clip.clip_hash = clip.compute_hash()
        if not report.get("holds"):
            ctx.warn("NOT_A_HOLD", "The fingers touch but do not hold the object (no two contacts push from opposite "
                     "sides); hold_object would be refused.", {"why_not": report.get("why_not"),
                                                                "touching": report.get("touching")})
        elif report.get("thumb_opposes_fingers") is False and (report.get("fingers", {}).get("thumb") or {}).get("touching"):
            th = report["fingers"]["thumb"]
            ctx.warn("THUMB_NOT_OPPOSED", "The thumb touches the object but not across from the fingers (it lands on "
                     "a face that faces " + str(th.get("surface_faces")) + "): the palm and the fingers hold it, not "
                     "the hand's grip.",
                     {"thumb": th, "thumb_vs_fingers_dot": report.get("thumb_vs_fingers_dot"),
                      "action": "from this hand placement no thumb opposition reaches the far side (often a hand big "
                                "for the object: the thumb passes over it); place the hand so the object sits between "
                                "thumb and fingers (lower on it, or turned), close again and read "
                                "thumb_opposes_fingers"})
        result = self._plan_or_commit(ctx, cid, profile, rt, clips, payload["output"], dict(payload, profile_source="saved"))
        result["close_fingers"] = {"operation_id": op, "object": payload["object"], "side": side, "curls": curls,
                                   "thumb_opposition": spec.get("thumb_opposition"), "report": report}
        return result

    def _op_hold_object(self, ctx: Ctx) -> dict[str, Any]:
        """The object follows the hand from seconds (until release_seconds, where it stays as the hand leaves it)
        (schema 1.20). Refused unless the hand, as animated at seconds, holds it: two contacts (fingers, thumb,
        palm) on the object's mesh pushing from opposite sides."""
        payload = ctx.payload
        cid = self._rig(ctx.character_id).character_id
        side = payload["side"]
        profile, rt, side_doc, req = self._hand_request(ctx, cid, side)
        t = float(payload["seconds"])
        rel = payload.get("release_seconds")
        if rel is not None and float(rel) <= t + 1e-6:
            raise MBError("INVALID_PARAMETER", "release_seconds must come after seconds.",
                          {"field": "payload.release_seconds", "reason": "release_before_hold"})
        self._cancel_character_preview(ctx, cid)
        m = self.backend.check_hold(dict(req, object=payload["object"], seconds=t,
                                         release_seconds=float(rel) if rel is not None else None))
        if not m.get("holds"):
            raise MBError("INVALID_PARAMETER", f"The {side} hand does not hold {payload['object']!r} at {t:g} s: "
                          f"{m.get('why_not')}.",
                          {"field": "payload.seconds", "reason": "not_held", "why_not": m.get("why_not"),
                           "parts": m.get("parts"), "palm_to_object": m.get("palm_to_object"),
                           "action": "place the palm (move_arm palm_on) and close the fingers on it (close_fingers, "
                                     "committed) so it is held at this time"})
        if rel is not None:
            m_rel = self.backend.check_hold(dict(req, object=payload["object"], seconds=float(rel) - 1e-3))
            if not m_rel.get("holds"):
                ctx.warn("LET_GO_EARLY", "Just before release_seconds the hand no longer holds the object: it would "
                         "float in the hand.", {"why_not": m_rel.get("why_not"), "parts": m_rel.get("parts")})
            # where the hand will have carried it when it lets go: never inside another object
            release = (m.get("release") or {})
            into = [x for x in release.get("into", []) if x["depth"] > float(m.get("eps_world", 0.0))]
            if into:
                raise MBError("INVALID_PARAMETER", f"At release_seconds the hand puts {payload['object']!r} "
                              f"{into[0]['depth']:g} into {into[0]['object']!r}.",
                              {"field": "payload.release_seconds", "reason": "released_inside", "into": into,
                               "release_position": release.get("position"),
                               "action": "release when the hand has set it down (a key where the arm stops on the "
                                         "surface, before it moves away), or lift the hand there"})
            if release.get("fall") is not None and release["fall"] > 4 * float(m.get("eps_world", 0.0)):
                ctx.warn("RELEASED_IN_AIR", "At release_seconds the object is above the surface under it: it stays "
                         "there in the air (nothing simulates the fall).", {"fall": release["fall"]})
        op = ctx.operation_id or f"hold_{side}_" + hashlib.sha256(
            f"{payload['object']}:{t}".encode("utf-8")).hexdigest()[:8]
        attach: dict[str, Any] = {"object": payload["object"], "bone": side_doc["hand_bone"], "seconds": round(t, 6)}
        if rel is not None:
            attach["release_seconds"] = round(float(rel), 6)
        end = float(rel) if rel is not None else t
        record = {"operation_id": op, "side": side, "object": payload["object"], "chain": [], "rotation_modes": {},
                  "arm_mode": "hold", "keys": [{"seconds": round(t, 6), "bones": {}}, {"seconds": round(end, 6), "bones": {}}],
                  "grasp_seconds": round(t, 6), "attach": attach,
                  "report": {"touching": m.get("touching"), "opposed_pairs": m.get("opposed_pairs"), "parts": m.get("parts"),
                             **({"tilt": m["tilt"]} if m.get("tilt") else {})}}
        if (m.get("tilt") or {}).get("max_deg", 0.0) > 10.0:
            ctx.warn("HELD_TILTS", f"Carried as the arm is animated, {payload['object']!r} tilts up to "
                     f"{m['tilt']['max_deg']:g} degrees (at {m['tilt']['at']:g} s).",
                     {"tilt": m["tilt"], "action": "to keep it standing: remove that move_arm (remove_animation) and "
                                                   "send it again with held_upright true on the keys that carry it; "
                                                   "this hold stays"})
        record["hash"] = reach_hash(record)
        result = self._plan_or_commit(ctx, cid, profile, rt, [], payload["output"], dict(payload, profile_source="saved"),
                                      [record])
        result["hold_object"] = {"operation_id": op, "object": payload["object"], "side": side, "attach": attach,
                                 "report": record["report"]}
        return result

    MAX_ARM_STEP_DEG = 30.0  # per frame, as move_arm and validate_animation

    def _check_grasp_speed(self, cid: str, sol: dict[str, Any], p: dict[str, Any]) -> None:
        """The reach and the return are eased moves between poses (the arm as animated, the way around the body, the
        hold): each bone peaks at 1.5 times its average turn. A move that would turn a bone more than MAX_ARM_STEP_DEG
        in one frame is refused, with the reach or return time that would do (schema 1.18)."""
        chain = list(sol["chain"])
        t_g = float(p["grasp_seconds"])
        t_r = max(0.0, t_g - float(p["reach_seconds"]))
        rate = self.backend.time_map().rate
        start = self.backend.read_pose_at(cid, chain, t_r)
        q0 = {b: channels_to_quaternion(snapshot_values(dict(start[b], rotation_mode=sol["arm"][b]["rotation_mode"])),
                                        sol["arm"][b]["rotation_mode"]) for b in chain}
        qt = {b: channels_to_quaternion(sol["arm"][b]["values"], sol["arm"][b]["rotation_mode"]) for b in chain}
        poses = [q0]
        way = sol.get("waypoint")
        u = float(way["u"]) if way else 1.0
        if way:
            poses.append({b: channels_to_quaternion(way["arm"][b]["values"], way["arm"][b]["rotation_mode"]) for b in chain})
        poses.append(qt)

        def peak(seconds: float) -> float:
            """The fastest bone turn per frame over a way through ``poses`` taking ``seconds``."""
            worst = 0.0
            for i, (a_, b_) in enumerate(zip(poses, poses[1:])):
                share = (u if i == 0 else 1.0 - u) if way else 1.0
                frames = max(seconds * share * rate, 1e-6)
                for bone in chain:
                    worst = max(worst, 1.5 * math.degrees(mu.q_angle(a_[bone], b_[bone])) / frames)
            return worst

        problems = []
        for field, seconds in (("reach_seconds", float(p["reach_seconds"])), ("return_seconds", float(p["return_seconds"]))):
            if seconds <= 0:
                continue
            w = peak(seconds)
            if w > self.MAX_ARM_STEP_DEG:
                need = math.ceil(seconds * w / self.MAX_ARM_STEP_DEG * 20.0) / 20.0
                problems.append({"field": f"payload.{field}", "reason": "too_fast",
                                 "message": f"The arm would turn {w:.0f} degrees in one frame (at most "
                                            f"{self.MAX_ARM_STEP_DEG:.0f}) on its way {'to' if field == 'reach_seconds' else 'back from'} "
                                            "the object: it would pop.",
                                 "step_deg": round(w, 1), "max_step_deg": self.MAX_ARM_STEP_DEG,
                                 "action": f"a longer {field}",
                                 "fixes": [{"set": {field: need}, "why": f"{field} {need:.2f} s"}]})
        if problems:
            p0 = problems[0]
            raise MBError("INVALID_PARAMETER", p0["message"], dict({k: v for k, v in p0.items() if k != "message"},
                                                                   problems=problems))

    def _op_look_at(self, ctx: Ctx) -> dict[str, Any]:
        """Eyes, head and neck turn toward a target over a time window (schema 1.3).

        The host aims the chain at each key time on the evaluated scene (animated body, moving target); the result
        is a delta layer over whatever animation the head already has, eased in and out, never editing it."""
        payload = ctx.payload
        rig = self._rig(ctx.character_id)
        cid = rig.character_id
        state, committed = self._committed(cid)
        profile, rt, _origin = self._profile_optional(ctx, cid, "saved", (), bool(committed))
        start = float(payload["start_seconds"])
        end = start + float(payload["duration_seconds"])
        ease_in = min(float(payload["ease_in_seconds"]), (end - start) / 2)
        ease_out = min(float(payload["ease_out_seconds"]), (end - start) / 2)
        head = detect_head_chain(rig, payload.get("bones"))
        if payload.get("forward"):
            head["forward"], head["forward_source"] = parse_forward(payload["forward"]), "payload"
        eyes = head["eyes"] if payload["use_eyes"] else []
        chain = head["neck"] + [head["head"]] + eyes
        tm = self.backend.time_map()
        times = key_times(start, end, tm.rate, int(payload["sample_step_frames"]))
        limits = dict(DEFAULT_LIMITS_DEG)
        limits.update({k: float(v) for k, v in (payload.get("limits_deg") or {}).items()})
        self._cancel_character_preview(ctx, cid)  # the host reads the real (animated) pose at each time
        solution = self.backend.solve_look({
            "character_id": cid, "target": payload["target"], "times": times, "neck": head["neck"],
            "head": head["head"], "eyes": eyes, "forward": head["forward"], "limits_deg": limits,
            "head_share": float(payload["head_share"]),
        })
        modes = {b: solution["rotation_modes"][b] for b in chain}
        blocked = solution.get("report", {}).get("target_follows_head_seconds", [])
        weights = look_weights(times, start, end, ease_in, ease_out, blocked)
        op = ctx.operation_id or "look_" + hashlib.sha256(json.dumps(payload["target"], sort_keys=True).encode("utf-8")).hexdigest()[:8]
        report = dict(solution.get("report", {}))
        # compact: ranges of key times where the target moved with the head (the full list can be long)
        ranges: list[list[float]] = []
        for t in times:
            if round(t, 4) in {round(b, 4) for b in blocked}:
                if ranges and abs(ranges[-1][1] - prev_t) < 1e-9:
                    ranges[-1][1] = t
                else:
                    ranges.append([t, t])
            prev_t = t
        report.pop("target_follows_head_seconds", None)
        report["target_follows_head_ranges"] = ranges[:20]
        report.update({"head": head["head"], "neck": head["neck"], "eyes": eyes, "forward": head["forward"],
                       "forward_source": head["forward_source"], "chain_confidence": head["confidence"],
                       "chain_notes": head["reasons"], "keys": len(times)})
        label = solution.get("target_label", json.dumps(payload["target"], sort_keys=True))
        record = build_look_record(op, label, chain, modes, times, solution["deltas"], weights, report)
        full = [t for t, w in zip(times, weights) if w >= 1.0 - 1e-9]
        record["grasp_seconds"] = full[0] if full else round(min(start + ease_in, end), 6)  # first key at full strength
        record["target"] = payload["target"]
        record["hash"] = reach_hash(record)
        if report.get("target_follows_head_keys"):
            ctx.warn("LOOK_TARGET_ON_HEAD", f"The target moves with the head at {report['target_follows_head_keys']} key(s) "
                     "(it is attached to it), so it cannot be looked at there; those keys are neutral.",
                     {"ranges_seconds": report.get("target_follows_head_ranges", [])[:10],
                      "action": "start the look when the target has left the head"})
        if report.get("clamped_keys"):
            ctx.warn("LOOK_LIMITED", f"The target is beyond the neck/head/eye limits at {report['clamped_keys']} key(s); "
                     "the gaze stops at the limit there.", {"max_aim_error_deg": report.get("max_aim_error_deg")})
        result = self._plan_or_commit(ctx, cid, profile, rt, [], payload["output"],
                                      dict(payload, profile_source="saved"), [record])
        result["look"] = {"operation_id": op, "target": payload["target"], "chain": chain, "report": report,
                          "window_seconds": [round(start, 6), round(end, 6)]}
        return result

    def _op_point_at(self, ctx: Ctx) -> dict[str, Any]:
        """Point a finger at a target over a time window (schema 1.4)."""
        payload = ctx.payload
        start = float(payload["start_seconds"])
        end = start + float(payload["duration_seconds"])
        ease_in = min(float(payload["ease_in_seconds"]), (end - start) / 2)
        ease_out = min(float(payload["ease_out_seconds"]), (end - start) / 2)
        return self._aim(ctx, "point", start, start + ease_in, end - ease_out, end, None)

    def _op_touch(self, ctx: Ctx) -> dict[str, Any]:
        """Bring a fingertip onto a target's surface and hold it there (schema 1.4)."""
        payload = ctx.payload
        t = float(payload["touch_seconds"])
        start = max(0.0, t - float(payload["approach_seconds"]))
        until = t + float(payload["hold_seconds"])
        return self._aim(ctx, "touch", start, t, until, until + float(payload["return_seconds"]), t)

    def _aim(self, ctx: Ctx, mode: str, start: float, full_from: float, full_until: float, end: float,
             touch_seconds: float | None) -> dict[str, Any]:
        """point_at / touch: the host aims the arm at each key; a layer over the arm's own animation, plus a pointing
        finger pose that goes back, at the end, to what the fingers were doing before."""
        payload = ctx.payload
        cid = self._rig(ctx.character_id).character_id
        side = payload["side"]
        finger = payload["finger"]
        profile, rt, _origin = self._profile(ctx, cid, "saved", (side,))
        if rt.finger(side, finger) is None:
            raise MBError("RIG_NOT_CALIBRATED", f"The {side} {finger} finger is not mapped.",
                          {"joint": f"{side}.{finger}", "action": "run_calibration"})
        side_doc = profile["sides"][side]
        mapped = [f for f in FINGERS if rt.finger(side, f) is not None]
        op = ctx.operation_id or f"{mode}_{side}_" + hashlib.sha256(
            json.dumps(payload["target"], sort_keys=True).encode("utf-8")).hexdigest()[:8]
        _state, committed = self._committed(cid)
        context = [c for c in committed if c.operation_id != op]
        if payload["hand_pose"] == "point":
            pose = gesture_pose("point", 1.0, finger)
            controls = {f: FingerControl(pose.curl.get(f, 0.0), pose.spread.get(f, 0.0)) for f in mapped}
            if "thumb" in controls and rt.finger(side, "thumb").opposition is not None:
                controls["thumb"] = FingerControl(controls["thumb"].curl, controls["thumb"].spread, pose.opposition or 0.0)
        else:
            held = finger_controls_at(context, side, full_from, mapped)
            controls = {f: FingerControl(v["curl"], v.get("spread", 0.0)) for f, v in held["fingers"].items()}
        values = {v.bone: list(v.values) for v in pose_channel_values(rt, side, controls)}
        finger_bones = [j.bone for j in rt.finger(side, finger).joints]
        tm = self.backend.time_map()
        times = key_times(start, end, tm.rate, int(payload["sample_step_frames"]))
        self._cancel_character_preview(ctx, cid)
        solution = self.backend.solve_arm_aim({
            "mode": mode, "character_id": cid, "side": side, "hand_bone": side_doc["hand_bone"], "finger": finger,
            "finger_bones": finger_bones, "finger_rotations": {b: values[b] for b in finger_bones if b in values},
            "hand_rotations": values, "target": payload["target"], "times": times, "touch_seconds": touch_seconds,
            "full_seconds": [full_from, full_until], "forward": self._forward_of(cid),
        })
        chain = list(solution["chain"])
        weights = window_weights(times, start, full_from, full_until, end)
        report = dict(solution.get("report", {}))
        label = solution.get("target_label", json.dumps(payload["target"], sort_keys=True))
        record = build_layer_record(op, mode, side, label, chain, solution["rotation_modes"], times,
                                    solution["deltas"], weights, report)
        record["grasp_seconds"] = round(full_from, 6)
        record["target"] = payload["target"]
        record["hash"] = reach_hash(record)
        clips: list[HandClip] = []
        if payload["hand_pose"] == "point":
            back = finger_controls_at(context, side, start, mapped)
            beats = []
            if full_from - start > 1e-6:
                beats += self._clips(ctx, rt, {"gesture": "point", "side": side, "start_seconds": start,
                                               "duration_seconds": full_from - start, "finger": finger}, "gesture", op)
            if end - full_until > 1e-6:
                beats += self._clips(ctx, rt, dict(back, side=side, start_seconds=full_until,
                                                   duration_seconds=end - full_until, easing="ease_in_out_cubic"), "pose", op)
            for beat, clip in enumerate(beats):
                clip.params = dict(clip.params, phase="aim" if beat == 0 and clip.gesture == "point" else "release",
                                   beat=beat, aim=mode)
                clip.clip_hash = clip.compute_hash()
            clips = beats
        if report.get("unreachable_keys"):
            ctx.warn("TARGET_OUT_OF_REACH", f"The fingertip cannot reach the target at {report['unreachable_keys']} key(s); "
                     "the arm stops at full extension there.", {"max_gap": report.get("max_gap")})
        if report.get("max_aim_error_deg", 0) > 2.0 and mode == "point":
            ctx.warn("POINT_IMPRECISE", f"The finger misses the target by up to {report['max_aim_error_deg']} degrees.",
                     {"max_aim_error_deg": report["max_aim_error_deg"]})
        result = self._plan_or_commit(ctx, cid, profile, rt, clips, payload["output"],
                                      dict(payload, profile_source="saved"), [record])
        result[mode] = {"operation_id": op, "side": side, "target": payload["target"], "finger": finger, "chain": chain,
                        "window_seconds": [round(start, 6), round(end, 6)],
                        "full_seconds": [round(full_from, 6), round(full_until, 6)], "report": report}
        return result

    MAX_FIX_ROUNDS = 8

    @staticmethod
    def _set_path(payload: dict[str, Any], path: str, value: Any) -> None:
        """Set ``keys[2].palm`` / ``in_seconds`` in a payload (the paths the solvers' fixes use)."""
        node: Any = payload
        parts = [x for x in path.replace("]", "").replace("[", ".").split(".") if x]
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            key: Any = int(part) if part.isdigit() else part
            if last:
                if key in ("hand",) and isinstance(node, dict):
                    node.pop("point", None)
                node[key] = value
            elif isinstance(node, dict) and key not in node:
                node = node.setdefault(key, {})
            else:
                node = node[key]

    def _solve_fixing(self, ctx: Ctx, payload: dict[str, Any], solve: Any,
                      fits: Any = None) -> tuple[Any, dict[str, Any], list]:
        """Solve; when it is refused with fixes, apply them and solve again (at most MAX_FIX_ROUNDS), so the answer
        to the agent is a change that is known to pass (schema 1.18).

        ``payload["on_impossible"]``: "refuse" (default) refuses with every problem and ``suggested_changes`` (the
        changes that made it pass, verified, or the first fixes when none passed: ``verified`` false); "adjust" applies
        them and reports them in ``adjusted``. Returns (solution, the payload used, the changes)."""
        mode = payload.get("on_impossible", "refuse")
        work = json.loads(json.dumps(payload))
        changes: list[dict[str, Any]] = []
        tried: set[str] = set()
        first: MBError | None = None
        for _round in range(self.MAX_FIX_ROUNDS + 1):
            try:
                solution = solve(work)
                break
            except MBError as err:
                if err.code != "INVALID_PARAMETER" or not isinstance(err.details, dict):
                    raise
                first = first or err
                picked: dict[str, Any] = {}
                whys = []
                # key times computed from the same old values must not touch the same keys in one round (they would
                # undo each other); changes on different keys go together
                used_keys: set[int] = set()
                whole = False

                def touched(fix_set: dict[str, Any]) -> set[int] | None:
                    """The keys whose time a fix changes (None: the whole list or the window)."""
                    out = set()
                    for k_ in fix_set:
                        if k_ in ("keys", "in_seconds", "out_seconds"):
                            return None
                        if k_.endswith(".seconds") and k_.startswith("keys["):
                            out.add(int(k_[5:k_.index("]")]))
                    return out

                for prob in err.details.get("problems", []):
                    for fix in prob.get("fixes", []):
                        sig = json.dumps(fix["set"], sort_keys=True)
                        if sig in tried:
                            continue
                        keys_ = touched(fix["set"])
                        if keys_ is None or keys_:
                            near = set() if keys_ is None else {j for i in keys_ for j in (i - 1, i, i + 1)}
                            if whole or (keys_ is None and used_keys) or (near & used_keys):
                                break  # this problem waits for the next round
                            if keys_ is None:
                                whole = True
                            else:
                                used_keys |= keys_
                        tried.add(sig)
                        picked.update(fix["set"])
                        whys.append({"reason": prob.get("reason"), "set": json.loads(json.dumps(fix["set"])),
                                     "why": fix.get("why")})
                        break
                if not picked or _round == self.MAX_FIX_ROUNDS:
                    if changes or whys:  # what was tried: it did not pass (yet)
                        first.details["suggested_changes"] = changes + whys
                        first.details["verified"] = False
                    raise first
                before = json.loads(json.dumps(work))
                for path, value in picked.items():  # a copy: the record of the change must not move with the payload
                    self._set_path(work, path, json.loads(json.dumps(value)))
                if fits is not None and not fits(work):
                    # the change would push the window onto another operation of the same bones: not that one
                    # (it stays tried), the next alternative instead
                    work = before
                    continue
                changes.extend(whys)
        if changes and mode != "adjust":
            assert first is not None
            first.details["suggested_changes"] = changes
            first.details["verified"] = True
            first.details["action"] = ("apply suggested_changes (verified: with them it passes), or send "
                                       "on_impossible 'adjust' to have them applied")
            raise first
        return solution, work, changes

    def _op_move_arm(self, ctx: Ctx) -> dict[str, Any]:
        """Pose an arm with keys over time (schema 1.10): where the wrist goes (relative to the shoulder, in the chest
        frame), where the elbow points, which way the palm faces and how the wrist bends.

        A layer over the arm's own animation: the arm leaves it over ``in_seconds`` before the first key and comes back
        over ``out_seconds`` after the last (or holds the last pose), along arcs the host solves like the keys; the host solves every sample on the evaluated scene and refuses what an arm cannot do (out of
        reach, an elbow folded past its limit, a forearm twisted past pronation/supination, the arm inside the body,
        a turn faster than a frame can show)."""
        cid = self._rig(ctx.character_id).character_id
        side = ctx.payload["side"]
        profile, rt, _origin = self._profile(ctx, cid, "saved", (side,))
        side_doc = profile["sides"][side]
        tm = self.backend.time_map()
        bases = [rt.finger(side, f).joints[0].bone for f in FINGERS if f != "thumb" and rt.finger(side, f) is not None]
        # schema 1.23: a palm against the other hand's palm (a clap): that hand must be the other side's, and mapped
        other = "left" if side == "right" else "right"
        o_doc = (profile.get("sides") or {}).get(other) or {}
        # the other hand, when mapped, goes to the host always: one hand never goes through the other
        other_hand = ({"side": other, "hand_bone": o_doc["hand_bone"], "palm_normal": o_doc.get("palm_normal_armature")}
                      if o_doc.get("hand_bone") else None)
        for i, k in enumerate(ctx.payload["keys"]):
            want = (k.get("palm_on") or {}).get("hand")
            if want is None:
                continue
            if want != other:
                raise MBError("INVALID_PARAMETER", f"palm_on hand must be the other hand ({other!r}): this is the "
                              f"{side} arm.", {"field": f"payload.keys[{i}].palm_on.hand", "reason": "palm_on_own_hand",
                                               "key": i, "action": f"palm_on {{hand: {other!r}}}"})
            if other_hand is None:
                raise MBError("RIG_NOT_CALIBRATED", f"The {other} hand is not mapped: its palm is not known.",
                              {"side": other, "reason": "other_hand_not_mapped", "action": "run_calibration"})
        op = ctx.operation_id or f"arm_{side}_" + hashlib.sha256(
            json.dumps(ctx.payload["keys"], sort_keys=True).encode("utf-8")).hexdigest()[:8]
        self._cancel_character_preview(ctx, cid)
        frame: dict[str, Any] = {}

        def solve(p: dict[str, Any]) -> dict[str, Any]:
            keys = armpose.check_keys(p["keys"])
            hold = p.get("after", "return") == "hold"
            start, full_from, full_until, end = armpose.window(keys, float(p["in_seconds"]), float(p["out_seconds"]),
                                                               hold)
            times = key_times(start, max(end, start + 1e-6), tm.rate, int(p["sample_step_frames"]))
            times = sorted({round(t, 6) for t in list(times) + [k["seconds"] for k in keys]})
            frame.update(keys=keys, hold=hold, start=start, full_from=full_from, full_until=full_until, end=end,
                         times=times)
            return self.backend.solve_arm_pose({
                "character_id": cid, "side": side, "hand_bone": side_doc["hand_bone"], "finger_bases": bases,
                "palm_normal": side_doc.get("palm_normal_armature"), "keys": keys, "times": times,
                "after": "hold" if hold else "return", "forward": self._forward_of(cid),
                **({"other_hand": other_hand} if other_hand else {})})

        state0, _c0 = self._committed(cid)
        # a hold (hold_object) poses no bone: the arm moves under it (schema 1.24: a fix was refused for running into it)
        others = [r for r in self._state_reaches(state0) if r["operation_id"] != op and r["side"] == side
                  and r.get("arm_mode") != "hold"]

        def fits(p: dict[str, Any]) -> bool:
            """The window of these keys does not run into another operation of this arm (a fix lengthening the way
            in or out must not)."""
            try:
                ks = armpose.check_keys(p["keys"])
            except MBError:
                return True
            s0, _f, _u, s1 = armpose.window(ks, float(p["in_seconds"]), float(p["out_seconds"]),
                                            p.get("after", "return") == "hold")
            return not any(s0 < reach_window(r)[1] - 1e-9 and reach_window(r)[0] < s1 - 1e-9 for r in others)

        solution, payload, changes = self._solve_fixing(ctx, ctx.payload, solve, fits)
        keys, hold, times = frame["keys"], frame["hold"], frame["times"]
        start, full_from, full_until, end = frame["start"], frame["full_from"], frame["full_until"], frame["end"]
        weights = [1.0] * len(times)  # the window's edges are the animation itself (the solver's way in / out)
        chain = list(solution["chain"])
        report = dict(solution.get("report", {}))
        if changes:  # on_impossible 'adjust': what was changed so it could be done
            report["adjusted"] = changes
            ctx.warn("ADJUSTED", f"{len(changes)} change(s) made so the arm can do it.", {"adjusted": changes})
        record = build_layer_record(op, "arm", side, "move_arm", chain, solution["rotation_modes"], times,
                                    solution["deltas"], weights, report)
        record["grasp_seconds"] = round(full_from, 6)
        if hold:
            record["hold_bones"] = chain
        record["hash"] = reach_hash(record)
        result = self._plan_or_commit(ctx, cid, profile, rt, [], payload["output"], dict(payload, profile_source="saved"),
                                      [record])
        result["move_arm"] = {"operation_id": op, "side": side, "chain": chain, "keys": len(keys),
                              "window_seconds": [round(start, 6), round(end, 6)],
                              "full_seconds": [round(full_from, 6), round(full_until, 6)],
                              "after": "hold" if hold else "return", "report": report}
        return result

    def _op_move_hips(self, ctx: Ctx) -> dict[str, Any]:
        """Shift the hips (down / forward / sideways) over a time window with the feet planted (schema 1.5).

        The pelvis moves as a translation layer over its own animation; legs the rig does not already plant (FK legs)
        are solved so each foot stays exactly where the animation had it. No hand calibration is needed."""
        payload = ctx.payload
        rig = self._rig(ctx.character_id)
        cid = rig.character_id
        _state, committed = self._committed(cid)
        profile, rt, _origin = self._profile_optional(ctx, cid, "saved", (), bool(committed))
        start = float(payload["start_seconds"])
        end = start + float(payload["duration_seconds"])
        ease_in = min(float(payload["ease_in_seconds"]), (end - start) / 2)
        ease_out = min(float(payload["ease_out_seconds"]), (end - start) / 2)
        body = detect_body(rig, payload.get("bones"))
        offset = {k: float(payload["offset"].get(k, 0.0)) for k in ("down", "forward", "side")}
        tm = self.backend.time_map()
        times = key_times(start, end, tm.rate, int(payload["sample_step_frames"]))
        self._cancel_character_preview(ctx, cid)
        # The legs are solved for the hips' actual offset at each key (offset x weight): a leg solution for half the
        # offset is not half the full solution, so easing the deltas afterwards would make the feet slide.
        weights = window_weights(times, start, start + ease_in, end - ease_out, end)
        held_bones, held_ops = held_before(self._state_reaches(_state), start)
        solution = self.backend.solve_hips({
            "character_id": cid, "pelvis": body["pelvis"], "legs": body["legs"], "offset": offset,
            "forward": self._forward_of(cid), "times": times, "weights": weights, "plant_feet": bool(payload["plant_feet"]),
            "keep_layer_bones": sorted(held_bones),  # schema 1.17: over what an earlier walk holds
        })
        self._refuse_reversed_knees(solution.get("report", {}))
        report = dict(solution.get("report", {}))
        report.update({"pelvis": body["pelvis"], "legs": body["legs"], "detection_notes": body["reasons"]})
        op = ctx.operation_id or "hips_" + hashlib.sha256(json.dumps(offset, sort_keys=True).encode("utf-8")).hexdigest()[:8]
        record = build_layer_record(op, "hips", "body", "hips", solution["chain"], solution["rotation_modes"], times,
                                    solution["deltas"], [1.0] * len(times), report, solution["locations"])  # weighted
        full = [t for t, w in zip(times, weights) if w >= 1.0 - 1e-9]
        record["grasp_seconds"] = full[0] if full else round(start + ease_in, 6)  # first key at full strength
        record["offset"] = offset
        record["continues_from"] = held_ops if held_bones & set(solution["chain"]) else []
        record["hash"] = reach_hash(record)
        if report.get("stretched_keys"):
            ctx.warn("LEG_OUT_OF_REACH", f"A leg cannot reach its planted foot at {report['stretched_keys']} key(s); "
                     "it stops straight there and the foot lifts a little.", {"max_foot_drift": report.get("max_foot_drift")})
        result = self._plan_or_commit(ctx, cid, profile, rt, [], payload["output"], dict(payload, profile_source="saved"),
                                      [record])
        result["hips"] = {"operation_id": op, "offset": offset, "window_seconds": [round(start, 6), round(end, 6)],
                          "chain": solution["chain"], "report": report}
        return result

    def _rotation_layer(self, ctx: Ctx, cid: str, kind: str, side: str, label: str, times: list[float],
                        parts: list[dict[str, Any]], extra: dict[str, Any], profile: dict[str, Any],
                        rt: ProfileRuntime | None, clips: list[HandClip], full_from: float) -> dict[str, Any]:
        """Chains rotated about the character's axes (already weighted per key) -> one layer record, planned or
        committed like the other body operations."""
        payload = ctx.payload
        self._cancel_character_preview(ctx, cid)
        solution = self.backend.solve_rotations({"character_id": cid, "times": times, "forward": self._forward_of(cid),
                                                 "parts": parts})
        report = dict(solution.get("report", {}))
        report.update(extra)
        op = ctx.operation_id or f"{kind}_{side}_" + hashlib.sha256(json.dumps(
            {k: payload.get(k) for k in sorted(payload) if k not in ("output", "on_conflict", "on_modified")},
            sort_keys=True, default=str).encode("utf-8")).hexdigest()[:8]
        record = build_layer_record(op, kind, side, label, solution["chain"], solution["rotation_modes"], times,
                                    solution["deltas"], [1.0] * len(times), report)
        record["grasp_seconds"] = round(full_from, 6)
        record["hash"] = reach_hash(record)
        if report.get("clamped"):
            ctx.warn("MOTION_LIMITED", "The requested angle is beyond the joint limits; it stops at the limit.",
                     {"clamped": report["clamped"]})
        result = self._plan_or_commit(ctx, cid, profile, rt, clips, payload["output"], dict(payload, profile_source="saved"),
                                      [record])
        result[kind] = {"operation_id": op, "chain": solution["chain"], "report": report,
                        "window_seconds": [round(times[0], 6), round(times[-1], 6)]}
        return result

    def _op_move_torso(self, ctx: Ctx) -> dict[str, Any]:
        """Bend, side-bend and twist the torso over a window, shared along the spine (schema 1.6)."""
        payload = ctx.payload
        rig = self._rig(ctx.character_id)
        cid = rig.character_id
        _state, committed = self._committed(cid)
        profile, rt, _origin = self._profile_optional(ctx, cid, "saved", (), bool(committed))
        spine = detect_spine(rig, (payload.get("bones") or {}).get("spine"))
        start = float(payload["start_seconds"])
        end = start + float(payload["duration_seconds"])
        ease_in = min(float(payload["ease_in_seconds"]), (end - start) / 2)
        ease_out = min(float(payload["ease_out_seconds"]), (end - start) / 2)
        times = key_times(start, end, self.backend.time_map().rate, int(payload["sample_step_frames"]))
        weights = window_weights(times, start, start + ease_in, end - ease_out, end)
        limit = float(payload.get("limit_per_bone_deg", SPINE_LIMIT_DEG)) * len(spine)
        clamped = {}
        wanted = {"bend": float(payload.get("bend_deg", 0.0)), "side": float(payload.get("side_deg", 0.0)),
                  "twist": float(payload.get("twist_deg", 0.0))}
        for k, v in wanted.items():
            if abs(v) > limit:
                clamped[k] = {"requested": v, "applied": math.copysign(limit, v)}
                wanted[k] = math.copysign(limit, v)
        components = [{"axis": "left", "angles": [wanted["bend"] * w for w in weights]},
                      {"axis": "forward", "angles": [-wanted["side"] * w for w in weights]},
                      {"axis": "up", "angles": [wanted["twist"] * w for w in weights]}]
        parts = [{"bones": spine, "shares": [1.0 / len(spine)] * len(spine), "components": components}]
        return self._rotation_layer(ctx, cid, "torso", "spine", "torso", times, parts,
                                    {"spine": spine, "applied_deg": wanted, "clamped": clamped},
                                    profile, rt, [], start + ease_in)

    def _joint_table(self, rig: Any) -> list[dict[str, Any]]:
        """The joints this rig has (schema 1.19), parents first."""
        try:
            body = detect_body(rig)
            pelvis, legs = body["pelvis"], {s: l for s, l in body["legs"].items() if len(l) == 3}
        except MBError:
            pelvis, legs = None, {}
        try:
            head = detect_head_chain(rig)
            neck, head_b = list(head["neck"]), head["head"]
        except MBError:
            neck, head_b = [], None
        try:
            spine = detect_spine(rig)
        except MBError:
            spine = []
        arms: dict[str, dict[str, str | None]] = {}
        for side in ("left", "right"):
            upper = self._upper_arm(rig, side)
            if not upper:
                continue
            fore = self._forearm(rig, side, upper)
            hand = None
            if fore:
                kids = [c for c in rig.bone(fore).children if "twist" not in c.lower() and "roll" not in c.lower()]
                named = [c for c in kids if "hand" in c.lower() or "wrist" in c.lower()]
                hand = sorted(named or kids, key=len)[0] if (named or kids) else None
            arms[side] = {"upper": upper, "fore": fore, "hand": hand, "clavicle": clavicle_of(rig, upper)}
        return jnt.joint_table(pelvis, legs, spine, neck, head_b, arms)

    def _op_pose_joints(self, ctx: Ctx) -> dict[str, Any]:
        """The body as sliders (schema 1.19): keys of joint angles measured from a neutral body (standing, arms and
        legs hanging), on any joint, eased in from the animation underneath and held (or returned). Contacts pin a
        foot; the host verifies every sample (contacts, ground, knees, the hips over the feet, limbs out of the body,
        30 degrees per frame) and what fails comes back with verified fixes."""
        payload = ctx.payload
        rig = self._rig(ctx.character_id)
        cid = rig.character_id
        state, committed = self._committed(cid)
        profile, rt, _origin = self._profile_optional(ctx, cid, "saved", (), bool(committed))
        table = self._joint_table(rig)
        by = {j["name"]: j for j in table}
        legs = {side: [by[f"{n}_{side}"]["bones"][0] for n in ("thigh", "shin", "foot")]
                for side in ("left", "right") if f"thigh_{side}" in by}
        arms = {side: [by[n]["bones"][0] for n in (f"upper_arm_{side}", f"forearm_{side}", f"hand_{side}") if n in by]
                for side in ("left", "right") if f"upper_arm_{side}" in by}
        torso = [b for n in ("pelvis", "spine", "neck", "head") if n in by for b in by[n]["bones"]]
        tm = self.backend.time_map()
        mode = payload.get("mode", "absolute")
        how = payload.get("interpolation", "smooth")
        op = ctx.operation_id or "pose_" + hashlib.sha256(json.dumps(
            {k: payload.get(k) for k in sorted(payload) if k not in ("output", "on_conflict", "on_modified")},
            sort_keys=True, default=str).encode("utf-8")).hexdigest()[:8]
        self._cancel_character_preview(ctx, cid)
        frame: dict[str, Any] = {}

        def solve(p: dict[str, Any]) -> dict[str, Any]:
            keys = p["keys"]
            contacts = p.get("contacts") or []
            jnt.check_names(keys, table, contacts)
            limits = jnt.limits_for(table, p.get("limits"))
            static = jnt.limit_problems(keys, limits)
            if static:
                raise jnt.refusal(static)
            hold = p.get("after", "hold") == "hold"
            start, first, last, end = jnt.window(keys, float(p["in_seconds"]), float(p["out_seconds"]), hold)
            # the contacts are checked to their end (a held pose then keeps the last sample: still on the seat)
            span = max([end] + [float(c["to_seconds"]) for c in contacts])
            # one key, nothing to ease in from: a pose at an instant (an operation starting then continues from it)
            times = key_times(start, span, tm.rate, int(p["sample_step_frames"])) if span > start + 1e-6 else [start]
            extra = [float(k["seconds"]) for k in keys] + [float(c[x]) for c in contacts
                                                          for x in ("from_seconds", "to_seconds") if start <= c[x] <= span]
            for c in contacts:  # a seat is eased on: start the layer early enough for it
                if "seat" in c:
                    s0 = float(c["from_seconds"]) - float(c.get("settle_seconds", 0.3))
                    if s0 < start - 1e-6:
                        raise MBError("INVALID_PARAMETER", "The hips would ease onto the seat before the pose starts: "
                                      "give a key (or in_seconds) that starts before from_seconds - settle_seconds.",
                                      {"field": "payload.contacts", "reason": "seat_before_pose",
                                       "pose_starts": round(start, 4), "settle_starts": round(s0, 4)})
            times = sorted({round(t, 6) for t in list(times) + extra})
            names = {n for k in keys for n in (k.get("joints") or {})}
            for c in contacts:
                if "seat" in c:  # the hips are moved onto the seat; legs no key gives keep their feet where they are
                    names |= {"pelvis"}
                    continue
                names |= {f"thigh_{c['foot']}", f"shin_{c['foot']}", f"foot_{c['foot']}"}
            involved = [j for j in table if j["name"] in names]
            tr = jnt.tracks(keys)
            values = []
            for t in times:
                row: dict[str, dict[str, float]] = {}
                for (name, axis), (ts, vs) in tr.items():
                    row.setdefault(name, {})[axis] = jnt.value_at(ts, vs, t, how)
                values.append(row)
            weights = [jnt.weight(t, start, first, last, end, hold) for t in times]
            held_bones, held_ops = held_before(self._state_reaches(state), start)
            request = {"character_id": cid, "forward": self._forward_of(cid), "table": table, "joints": involved,
                       "legs": legs, "pelvis": by["pelvis"]["bones"][0] if "pelvis" in by else None, "times": times,
                       "values": values, "weights": weights, "mode": mode, "contacts": contacts,
                       "keep_layer_bones": sorted(held_bones), "arms": arms, "torso_bones": torso,
                       "check_body": bool(p.get("check_body", True)),
                       "seat_bones": sorted(set(by["pelvis"]["bones"] if "pelvis" in by else [])
                                            | {by[f"thigh_{s_}"]["bones"][0] for s_ in legs})}
            solution = self.backend.solve_joints(request)
            if solution.get("problems"):
                raise jnt.refusal(jnt.fixes_for(solution["problems"], p, limits))
            frame.update(times=times, start=start, first=first, end=span, hold=hold, held=(held_bones, held_ops),
                         involved=involved)
            return solution

        solution, payload, changes = self._solve_fixing(ctx, payload, solve)
        times = frame["times"]
        report = dict(solution.get("report", {}))
        if changes:
            report["adjusted"] = changes
            ctx.warn("ADJUSTED", f"{len(changes)} change(s) made so the pose can be done.", {"adjusted": changes})
        chain = list(solution["chain"])
        record = build_layer_record(op, "pose", f"pose:{op}", "pose_joints", chain, solution["rotation_modes"], times,
                                    solution["deltas"], [1.0] * len(times), report,
                                    solution["locations"] if solution.get("located") else None)
        record["grasp_seconds"] = round(frame["first"], 6)
        if frame["hold"]:
            record["hold_bones"] = chain
        held_bones, held_ops = frame["held"]
        record["continues_from"] = held_ops if held_bones & set(chain) else []
        record["hash"] = reach_hash(record)
        result = self._plan_or_commit(ctx, cid, profile, rt, [], payload["output"], dict(payload, profile_source="saved"),
                                      [record])
        result["pose_joints"] = {"operation_id": op, "window_seconds": [round(frame["start"], 6), round(frame["end"], 6)],
                                 "joints": {j["name"]: j["bones"] for j in frame["involved"]},
                                 "after": "hold" if frame["hold"] else "return", "chain": chain, "report": report}
        return result

    def _op_repair_animation(self, ctx: Ctx) -> dict[str, Any]:
        """Fix an animation as it is, in one call (schema 1.20): feet that slide while on the ground are planted
        where each contact begins (and lifted out of the ground), bones that turn faster than a frame shows are eased
        over the frames around, keeping the timing. A layer over the animation: nothing it had is overwritten, and
        remove_animation takes the repair back. What it does not fix is reported (remaining)."""
        payload = ctx.payload
        rig = self._rig(ctx.character_id)
        cid = rig.character_id
        state, committed = self._committed(cid)
        profile, rt, _origin = self._profile_optional(ctx, cid, "saved", (), bool(committed))
        table = self._joint_table(rig)
        by = {j["name"]: j for j in table}
        legs = {side: [by[f"{n}_{side}"]["bones"][0] for n in ("thigh", "shin", "foot")]
                for side in ("left", "right") if f"thigh_{side}" in by}
        tm = self.backend.time_map()
        t0 = float(payload.get("from_seconds", 0.0))
        t1 = float(payload["to_seconds"])
        if t1 <= t0:
            raise MBError("INVALID_PARAMETER", "to_seconds must come after from_seconds.", {"field": "payload.to_seconds"})
        times = key_times(t0, t1, tm.rate, 1)
        fix = set(payload.get("fix") or ["feet", "pops"])
        op = ctx.operation_id or f"repair_{round(t0, 3)}_{round(t1, 3)}"
        self._cancel_character_preview(ctx, cid)
        held_bones, held_ops = held_before(self._state_reaches(state), t0)
        report: dict[str, Any] = {"window_seconds": [round(t0, 6), round(t1, 6)]}
        records = []
        feet_chain: list[str] = []
        if "feet" in fix and legs:
            if payload.get("contacts") is not None:
                contacts = [dict(c) for c in payload["contacts"]]
                found = {"contacts": contacts}
            else:
                found = self.backend.detect_contacts({"character_id": cid, "legs": legs, "times": times})
                contacts = [{k: c[k] for k in ("foot", "from_seconds", "to_seconds")} for c in found["contacts"]]
            report["contacts"] = found["contacts"]
            report["feet_drift_before_leg"] = found.get("max_drift_leg")
            if contacts:
                involved = [j for j in table if j["name"] in {f"{n}_{c['foot']}" for c in contacts
                                                             for n in ("thigh", "shin", "foot")}]
                sol = self.backend.solve_joints({
                    "character_id": cid, "forward": self._forward_of(cid), "table": table, "joints": involved,
                    "legs": legs, "pelvis": by["pelvis"]["bones"][0] if "pelvis" in by else None, "times": times,
                    "values": [{} for _t in times], "weights": [1.0] * len(times), "mode": "absolute",
                    "contacts": contacts, "keep_layer_bones": sorted(held_bones), "check_body": False,
                    "clamp_ground": True})
                feet_chain = list(sol["chain"])
                rep = sol.get("report", {})
                report["feet"] = {"planted": len(contacts), "slip_after_leg": rep.get("max_contact_slip_leg"),
                                  "legs_mode": rep.get("legs_mode")}
                if sol.get("problems"):
                    report.setdefault("remaining", []).extend(sol["problems"])
                rec = build_layer_record(op + ":feet", "repair", f"repair:{op}", "repair_feet", feet_chain,
                                         sol["rotation_modes"], times, sol["deltas"], [1.0] * len(times), rep,
                                         sol["locations"] if sol.get("located") else None)
                records.append(rec)
        if "pops" in fix:
            bones = [b for j in table for b in j["bones"]]
            sol = self.backend.smooth_pops({"character_id": cid, "bones": bones, "times": times,
                                            "skip_bones": feet_chain, "max_step_deg": 30.0})
            report["pops"] = sol.get("report", {})
            if sol["chain"]:
                records.append(build_layer_record(op + ":pops", "repair", f"repair:{op}:pops", "repair_pops",
                                                  sol["chain"], sol["rotation_modes"], times, sol["deltas"],
                                                  [1.0] * len(times), sol.get("report", {})))
        if not records:
            return {"repair": dict(report, operation_id=op, changed=False,
                                   message="nothing to repair in this window")}
        for rec in records:
            rec["grasp_seconds"] = round(t0, 6)
            rec["continues_from"] = held_ops if held_bones & set(rec["chain"]) else []
            rec["hash"] = reach_hash(rec)
        result = self._plan_or_commit(ctx, cid, profile, rt, [], payload["output"], dict(payload, profile_source="saved"),
                                      records)
        result["repair"] = dict(report, operation_ids=[r["operation_id"] for r in records], changed=True)
        return result

    def _op_read_joints(self, ctx: Ctx) -> dict[str, Any]:
        """The joints' slider values at times, as the scene shows them (schema 1.19): what the rig's rest pose, an
        animation or a walk is, in the sliders pose_joints takes (``as_keys``: ready to edit and send back)."""
        payload = ctx.payload
        rig = self._rig(ctx.character_id)
        cid = rig.character_id
        table = self._joint_table(rig)
        wanted = payload.get("joints")
        if wanted:
            unknown = [n for n in wanted if n not in {j["name"] for j in table}]
            if unknown:
                raise MBError("INVALID_PARAMETER", f"This rig has no joint {unknown[0]!r}.",
                              {"field": "payload.joints", "joints": [j["name"] for j in table]})
        rate = self.backend.time_map().rate
        if payload.get("times") is not None:
            times = [float(t) for t in payload["times"]]
        else:
            a, b = float(payload.get("from_seconds", 0.0)), float(payload.get("to_seconds", payload.get("from_seconds", 0.0)))
            times = key_times(a, max(b, a), rate, int(payload.get("step_frames", 4))) if b > a else [a]
        by = {j["name"]: j for j in table}
        legs = {side: [by[f"{n}_{side}"]["bones"][0] for n in ("thigh", "shin", "foot")]
                for side in ("left", "right") if f"thigh_{side}" in by}
        joints = [j for j in table if not wanted or j["name"] in wanted]
        out = self.backend.read_joints({"character_id": cid, "forward": self._forward_of(cid), "table": table,
                                        "joints": joints, "legs": legs,
                                        "pelvis": by["pelvis"]["bones"][0] if "pelvis" in by else None, "times": times,
                                        **{k: True for k in ("points", "contacts", "objects") if payload.get(k)}})
        limits = jnt.limits_for(table, None)
        geo = {}
        if any(payload.get(k) for k in ("points", "contacts", "objects")):  # schema 1.22: raw readouts
            geo = {"frame": "forward, left, up from the armature's origin, in leg lengths; "
                            "contacts: gap from the part's nearest skin point to the object (negative: inside); objects: "
                            "bounding boxes"}
        return {"read_joints": {**geo, "keys": out["keys"], "leg_length": out.get("leg_length"), "legs_mode": out.get("legs_mode"),
                                "joints": {j["name"]: {"bones": j["bones"], "axes": list(jnt.joint_axes(j)),
                                                       "limits": {a: list(v) for a, v in limits[j["name"]].items()}}
                                           for j in joints}}}

    def _op_body_gesture(self, ctx: Ctx) -> dict[str, Any]:
        """A whole-body gesture by intent (schema 1.6): nod, shake, tilt, shrug, wave."""
        payload = ctx.payload
        gesture = payload["gesture"]
        rig = self._rig(ctx.character_id)
        cid = rig.character_id
        start = float(payload["start_seconds"])
        end = start + float(payload["duration_seconds"])
        amplitude = float(payload.get("amplitude_deg") or DEFAULT_AMPLITUDE_DEG[gesture])
        cycles = int(payload.get("cycles") or DEFAULT_CYCLES[gesture])
        ease = min(float(payload["ease_seconds"]), (end - start) / 2)
        times = key_times(start, end, self.backend.time_map().rate, int(payload["sample_step_frames"]))
        _state, committed = self._committed(cid)
        if gesture in ("nod", "shake", "tilt"):
            profile, rt, _origin = self._profile_optional(ctx, cid, "saved", (), bool(committed))
            head = detect_head_chain(rig)
            chain = head["neck"] + [head["head"]]
            shares = [0.4 / len(head["neck"])] * len(head["neck"]) + [0.6] if head["neck"] else [1.0]
            angles = gesture_angles(gesture, times, start, end, amplitude, cycles, ease)
            axis = {"nod": "left", "shake": "up", "tilt": "forward"}[gesture]
            if gesture == "tilt":  # + leans toward the character's left: about forward that is a negative turn
                angles = [-a if payload.get("side", "left") == "left" else a for a in angles]
            parts = [{"bones": chain, "shares": shares, "components": [{"axis": axis, "angles": angles}]}]
            return self._rotation_layer(ctx, cid, "gesture", "head", gesture, times, parts,
                                        {"gesture": gesture, "amplitude_deg": amplitude, "cycles": cycles, "chain": chain},
                                        profile, rt, [], start + ease)
        if gesture == "shrug":
            profile, rt, _origin = self._profile_optional(ctx, cid, "saved", (), bool(committed))
            parts = []
            for side, sign in (("left", 1.0), ("right", -1.0)):
                upper = self._upper_arm(rig, side)
                clav = clavicle_of(rig, upper) if upper else None
                if clav:
                    angles = [sign * a for a in gesture_angles("shrug", times, start, end, amplitude, cycles, ease)]
                    parts.append({"bones": [clav], "shares": [1.0], "components": [{"axis": "forward", "angles": angles}]})
            if not parts:
                raise MBError("UNSUPPORTED_RIG", "No clavicle/shoulder bones above the arms to shrug.",
                              {"reason": "no_clavicles"})
            return self._rotation_layer(ctx, cid, "gesture", "shoulders", "shrug", times, parts,
                                        {"gesture": "shrug", "amplitude_deg": amplitude,
                                         "clavicles": [p["bones"][0] for p in parts]}, profile, rt, [], start + ease)
        # wave: the arm goes up beside the head and the open hand swings
        side = payload.get("side", "right")
        profile, rt, _origin = self._profile(ctx, cid, "saved", (side,))
        side_doc = profile["sides"][side]
        raise_w = [envelope(t, start, end, ease) for t in times]
        swing = gesture_angles("wave", times, start + ease, end - ease, amplitude, cycles, min(0.15, ease))
        self._cancel_character_preview(ctx, cid)
        solution = self.backend.solve_wave({
            "character_id": cid, "side": side, "hand_bone": side_doc["hand_bone"], "forward": self._forward_of(cid),
            "palm_normal": side_doc.get("palm_normal_armature"), "times": times, "swing_deg": swing,
        })
        op = ctx.operation_id or f"wave_{side}"
        report = dict(solution.get("report", {}))
        report.update({"gesture": "wave", "amplitude_deg": amplitude, "cycles": cycles})
        record = build_layer_record(op, "gesture", side, "wave", solution["chain"], solution["rotation_modes"], times,
                                    solution["deltas"], raise_w, report)
        record["grasp_seconds"] = round(start + ease, 6)
        record["hash"] = reach_hash(record)
        clips: list[HandClip] = []
        if payload.get("hand_pose", "open") == "open":
            mapped = [f for f in FINGERS if rt.finger(side, f) is not None]
            context = [c for c in committed if c.operation_id != op]
            back = finger_controls_at(context, side, start, mapped)
            clips = self._clips(ctx, rt, {"gesture": "open_hand", "side": side, "start_seconds": start,
                                          "duration_seconds": max(ease, 0.05)}, "gesture", op)
            clips += self._clips(ctx, rt, dict(back, side=side, start_seconds=end - max(ease, 0.05),
                                               duration_seconds=max(ease, 0.05), easing="ease_in_out_cubic"), "pose", op)
            for beat, clip in enumerate(clips):
                clip.params = dict(clip.params, phase="open" if beat == 0 else "release", beat=beat, body_gesture="wave")
                clip.clip_hash = clip.compute_hash()
        result = self._plan_or_commit(ctx, cid, profile, rt, clips, payload["output"], dict(payload, profile_source="saved"),
                                      [record])
        result["gesture"] = {"operation_id": op, "chain": solution["chain"], "report": report,
                             "window_seconds": [round(start, 6), round(end, 6)]}
        return result

    def _op_walk(self, ctx: Ctx) -> dict[str, Any]:
        """Walk with planted feet: a distance in a direction, or to a target; side-steps and turns (schema 1.7); or
        exactly the footfalls the agent gives (schema 1.8); on flat ground, given heights or scene surfaces (1.9); a
        foot may cross in front of the other (1.11).

        The host plans the steps (core ``gait``) or takes the given ones, refuses footfalls no body can do, solves the
        legs and verifies the feet and knees on the evaluated pose. The travel stays after the walk (the character
        ends where it walked to); the arms swing opposite to the legs unless another operation already uses them."""
        return self._locomote(ctx, "walk")

    def _op_run(self, ctx: Ctx) -> dict[str, Any]:
        """Run (schema 1.11): the walk's footfalls and guarantees, with a flight phase between them. Each foot is on
        the ground ``contact_fraction`` of a step; while both are in the air the body follows a ballistic arc (gravity
        scaled by the leg), it sinks as a foot takes the landing, the body leans forward and the arms swing wider with
        the elbows bent. A flight that would carry the body higher than the legs can take, or a foot that would barely
        touch the ground, is refused."""
        return self._locomote(ctx, "run")

    def _op_jump(self, ctx: Ctx) -> dict[str, Any]:
        """Jump from standing (schema 1.12): both feet leave together and land together, ``distance`` toward
        ``direction_deg`` (0: straight up), turned ``turn_deg``, the body rising ``height`` leg lengths. The hips sink
        and push, the body flies a ballistic arc (gravity scaled by the leg), the feet come up under it and the
        landing is taken; the walk's guarantees hold (feet planted, knees, legs never through each other). Higher or
        farther than a body jumps from standing, or farther than the height can carry, is refused."""
        return self._locomote(ctx, "jump")

    def _locomote(self, ctx: Ctx, gait_name: str) -> dict[str, Any]:
        """walk / run / jump: one solver; the run adds the flight (``gait.footfall_times(run=True)``,
        ``gait.bounce_at``), the jump plans both feet together (``gait.plan_jump``)."""
        payload = ctx.payload
        running = gait_name == "run"
        jumping = gait_name == "jump"
        defaults = (dict(WALK_DEFAULTS, **RUN_DEFAULTS) if running else
                    dict(WALK_DEFAULTS, **JUMP_DEFAULTS) if jumping else WALK_DEFAULTS)
        rig = self._rig(ctx.character_id)
        cid = rig.character_id
        state, committed = self._committed(cid)
        profile, rt, _origin = self._profile_optional(ctx, cid, "saved", (), bool(committed))
        bones = payload.get("bones") or {}
        body = detect_body(rig, bones)
        if set(body["legs"]) != {"left", "right"}:
            raise MBError("UNSUPPORTED_RIG", "Walking needs both legs.",
                          {"legs": sorted(body["legs"]), "notes": body["reasons"], "action": "pass payload.bones.legs"})
        root = detect_root(rig, body["pelvis"], bones.get("root"))
        if payload.get("footfalls"):
            # the schema fills defaults in, so only a value other than the default was actually given
            planned = {"distance": None, "target": None, "duration_seconds": None, "direction_deg": 0,
                       "stop_distance": 0, "face": "travel", "turn_deg": 0, "step_length": defaults["step_length"],
                       "lead": "auto", "max_turn_per_step_deg": defaults["max_turn_per_step_deg"]}
            mixed = sorted(k for k, default in planned.items() if k in payload and payload[k] != default)
            if mixed:
                raise MBError("INVALID_PARAMETER", "footfalls says exactly where each foot goes; do not combine it with "
                              "the planned forms.", {"field": f"payload.{mixed[0]}", "conflicts_with": mixed})
        elif not jumping and not payload.get("distance") and not payload.get("target") and not payload.get("turn_deg"):
            raise MBError("INVALID_PARAMETER", f"Say where to {gait_name}: footfalls, distance (with direction_deg), "
                          "target, or turn_deg.", {"field": "payload"})
        ground = payload.get("ground", "flat")
        if ground == "given" and not payload.get("footfalls"):
            raise MBError("INVALID_PARAMETER", "ground 'given' takes the height from each footfall; pass footfalls.",
                          {"field": "payload.ground", "action": "use ground 'surface' to walk on objects by intent"})
        if ground == "surface" and not payload.get("ground_objects"):
            raise MBError("INVALID_PARAMETER", "ground 'surface' needs ground_objects (the meshes the feet walk on).",
                          {"field": "payload.ground_objects"})
        if payload.get("ground_objects") and ground != "surface":
            raise MBError("INVALID_PARAMETER", "ground_objects is used only with ground 'surface'.",
                          {"field": "payload.ground"})
        if ground != "given":
            for i, f in enumerate(payload.get("footfalls") or []):
                if (f.get("at") or {}).get("up"):
                    raise MBError("INVALID_PARAMETER", "at.up is a ground height: it needs ground 'given'.",
                                  {"field": f"payload.footfalls[{i}].at.up", "ground": ground,
                                   "action": "set ground to 'given', or leave up out"})
        self._cancel_character_preview(ctx, cid)
        request = {k: payload[k] for k in ("start_seconds", "distance", "direction_deg", "target", "stop_distance", "face",
                                           "turn_deg", "duration_seconds", "lead", "footfalls", "ground_objects") if k in payload}
        request["ground"] = ground
        request.update({k: float(payload.get(k, defaults[k])) for k in
                        ("step_length", "steps_per_second", "swing_fraction", "lift", "sway", "crouch",
                         "max_turn_per_step_deg", "foot_roll_deg")})
        request["gait"] = gait_name
        if not running and not jumping:
            request["lean_deg"] = float(payload.get("lean_deg", WALK_DEFAULTS["lean_deg"]))
        if running:
            contact = float(payload.get("contact_fraction", RUN_DEFAULTS["contact_fraction"]))
            request["swing_fraction"] = 2.0 - contact  # each foot is in the air the rest of its two steps
            request["run"] = {"gravity_per_leg": GRAVITY / LEG_METERS, "contact_fraction": contact,
                              "compress": float(payload.get("compress", RUN_DEFAULTS["compress"])),
                              "lean_deg": float(payload.get("lean_deg", RUN_DEFAULTS["lean_deg"])),
                              "ramp_steps": int(payload.get("ramp_steps", RUN_DEFAULTS["ramp_steps"]))}
        if jumping:
            request["jump"] = {"gravity_per_leg": GRAVITY / LEG_METERS,
                               **{k: float(payload.get(k, JUMP_DEFAULTS[k])) for k in
                                  ("height", "crouch_depth", "load_seconds", "settle_seconds", "tuck")},
                               # schema 1.13: a run-up (the run's rhythm and contact), the run's own landing dip
                               "run_up_steps": int(payload.get("run_up_steps", 0)),
                               "contact_fraction": float(payload.get("contact_fraction", RUN_DEFAULTS["contact_fraction"])),
                               "ramp_steps": int(payload.get("ramp_steps", RUN_DEFAULTS["ramp_steps"])),
                               "compress": RUN_DEFAULTS["compress"],
                               # schema 1.14: a run-up that curves in, landing on one foot
                               "run_up_direction_deg": (float(payload["run_up_direction_deg"])
                                                        if payload.get("run_up_direction_deg") is not None else None),
                               "land_on": payload.get("land_on", "both"),
                               "take_off": payload.get("take_off", "auto"),  # schema 1.15
                               # schema 1.16: the gather of a two-foot take-off after a run-up
                               "gather_seconds": payload.get("gather_seconds"),
                               "gather_stance_seconds": payload.get("gather_stance_seconds"),
                               "gather_keep": float(payload.get("gather_keep", 0.5))}
            if request["jump"]["run_up_steps"]:
                request["steps_per_second"] = float(payload.get("steps_per_second", RUN_DEFAULTS["steps_per_second"]))
                if not payload.get("distance"):
                    raise MBError("INVALID_PARAMETER", "A running jump needs a distance (from the push-off foot).",
                                  {"field": "payload.distance"})
        request.update({"character_id": cid, "pelvis": body["pelvis"], "legs": body["legs"], "root": root,
                        "forward": self._forward_of(cid), "sample_step_frames": int(payload["sample_step_frames"])})
        held_bones, held_ops = held_before(self._state_reaches(state), float(payload["start_seconds"]))
        request["keep_layer_bones"] = sorted(held_bones)  # schema 1.17: it starts where an earlier walk left it
        solution = self.backend.solve_walk(request)
        self._refuse_reversed_knees(solution.get("report", {}))
        # schema 1.19: a knee turning faster than a frame can show is not written either (a walk's knees are slow;
        # running and jumping legs fold fast, smoothly)
        knee_limit = KNEE_STEP_LIMIT_DEG["walk" if gait_name == "walk" else "fast"]
        fast = [k for k in solution.get("report", {}).get("knee_fast_at") or [] if k["deg_per_frame"] > knee_limit]
        solution.setdefault("report", {})["knee_fast_at"] = fast
        if fast:
            raise MBError("SOLVER_FAILED", f"A knee would turn {fast[0]['deg_per_frame']:g} degrees in one frame "
                          f"(at most {knee_limit:g} for a {gait_name}); nothing was written.",
                          {"reason": "knee_too_fast", "at": fast, "max_knee_step_deg":
                           solution["report"].get("max_knee_step_deg"),
                           "action": "slower or shorter steps (steps_per_second, step_length), or more crouch"})
        if solution.get("report", {}).get("unreachable_keys"):
            raise MBError("SOLVER_FAILED", "A leg cannot reach its foot even with the hips lowered; nothing was written.",
                          {"reason": "leg_out_of_reach", "keys": solution["report"]["unreachable_keys"],
                           "action": "shorter steps (step_length, or footfalls closer together)"})
        times = solution["times"]
        chain, modes = list(solution["chain"]), dict(solution["rotation_modes"])
        deltas = [dict(d) for d in solution["deltas"]]
        report = dict(solution.get("report", {}))
        report.update({"pelvis": body["pelvis"], "legs": body["legs"], "root": root, "detection_notes": body["reasons"]})
        op = ctx.operation_id or f"{gait_name}_" + hashlib.sha256(json.dumps(
            {k: payload.get(k) for k in sorted(payload) if k not in ("output", "on_conflict", "on_modified")},
            sort_keys=True, default=str).encode("utf-8")).hexdigest()[:8]
        # arms: swing opposite to the legs, about the character's left axis (+ angle there = backwards)
        amp = float(payload.get("arm_swing_deg", defaults["arm_swing_deg"]))
        bend = float(payload.get("elbow_bend_deg", RUN_DEFAULTS["elbow_bend_deg"])) if running else 0.0
        arms: dict[str, Any] = {}
        parts = []
        if amp > 0:
            t0, t1 = times[0], times[-1]
            for side in ("left", "right"):
                upper = self._upper_arm(rig, side)
                if not upper:
                    arms[side] = {"swing": False, "reason": "no_upper_arm"}
                    continue
                busy = sorted({r["operation_id"] for r in self._state_reaches(state) if r["operation_id"] != op
                               and upper in r["chain"] and reach_window(r)[0] < t1 and t0 < reach_window(r)[1]})
                if busy:
                    arms[side] = {"swing": False, "reason": "arm_busy", "operation_ids": busy}
                    continue
                parts.append({"bones": [upper], "shares": [1.0],
                              "components": [{"axis": "left", "angles": [-amp * v for v in solution["arms"][side]]}]})
                arms[side] = {"swing": True, "bone": upper, "amplitude_deg": amp,
                              "from": "held_pose" if upper in held_bones else "animation"}
                fore = self._forearm(rig, side, upper)
                if bend > 0 and fore:  # running: the elbows bend (the forearm comes forward), in and out over a step
                    ease = float(solution["plan"].get("step_seconds", 0.3))

                    def w(t: float) -> float:
                        u0, u1 = min(1.0, max(0.0, (t - t0) / ease)), min(1.0, max(0.0, (t1 - t) / ease))
                        return (u0 * u0 * (3 - 2 * u0)) * (u1 * u1 * (3 - 2 * u1))

                    parts.append({"bones": [fore], "shares": [1.0],
                                  "components": [{"axis": "left", "angles": [-bend * w(t) for t in times]}]})
                    arms[side]["elbow_bend_deg"] = bend
        raised = self._raised_arms(rig, cid, [s for s, a in arms.items() if a.get("swing") and a.get("from") == "animation"],
                                   times[0])
        if raised:  # schema 1.19: a T-pose arm would swing out to the side; say so and how to put it down
            report["arms_raised"] = raised
            ctx.warn("ARMS_RAISED", "The arms are raised (" + ", ".join(f"{s} upper_arm out {v:g}" for s, v in raised.items())
                     + "): they swing from there. To walk with the arms down, pose them first with pose_joints "
                     "(e.g. upper_arm out 8, forearm bend 20, after 'hold') and start the walk then.", {"arms": raised})
        if parts:
            swing = self.backend.solve_rotations({"character_id": cid, "times": times, "forward": self._forward_of(cid),
                                                  "parts": parts, "keep_layer_bones": sorted(held_bones)})
            for b in swing["chain"]:
                if b not in chain:
                    chain.append(b)
                    modes[b] = swing["rotation_modes"][b]
            for d, extra in zip(deltas, swing["deltas"]):
                d.update(extra)
            report["arm_swing_max_error_deg"] = swing.get("report", {}).get("max_error_deg")
        record = build_layer_record(op, gait_name, "body", solution["plan"].get("target") or gait_name, chain, modes, times,
                                    deltas, [1.0] * len(times), report, solution["locations"])
        record["hold_bones"] = list(solution["chain"])  # the travel stays after the walk; the arms come back
        record["continues_from"] = held_ops if held_bones & set(solution["chain"]) else []
        record["grasp_seconds"] = round(solution["end_seconds"], 6)
        record["hash"] = reach_hash(record)
        result = self._plan_or_commit(ctx, cid, profile, rt, [], payload["output"], dict(payload, profile_source="saved"),
                                      [record])
        result[gait_name] = {"operation_id": op, "window_seconds": [round(times[0], 6), round(times[-1], 6)],
                          "end_seconds": round(solution["end_seconds"], 6), "plan": solution["plan"], "arms": arms,
                          "chain": chain, "report": report,
                          "contacts": self._gait_contacts(solution["plan"], times[0], solution["end_seconds"])}
        return result

    def _raised_arms(self, rig: Any, cid: str, sides: list[str], t: float) -> dict[str, float]:
        """The arms that start a walk raised more than 60 degrees out (a T-pose rig), {side: out}."""
        if not sides:
            return {}
        table = self._joint_table(rig)
        wanted = [j for j in table if j["name"] in {f"upper_arm_{s}" for s in sides}]
        if not wanted:
            return {}
        by = {j["name"]: j for j in table}
        legs = {side: [by[f"{n}_{side}"]["bones"][0] for n in ("thigh", "shin", "foot")]
                for side in ("left", "right") if f"thigh_{side}" in by}
        try:
            out = self.backend.read_joints({"character_id": cid, "forward": self._forward_of(cid), "table": table,
                                            "joints": wanted, "legs": legs,
                                            "pelvis": by["pelvis"]["bones"][0] if "pelvis" in by else None, "times": [t]})
        except MBError:
            return {}
        vals = out["keys"][0]["joints"]
        return {j["side"]: round(vals[j["name"]].get("out", 0.0), 1) for j in wanted
                if vals.get(j["name"], {}).get("out", 0.0) > 60.0}

    @staticmethod
    def _gait_contacts(plan: dict[str, Any], t0: float, t1: float) -> list[dict[str, Any]]:
        """When each foot is on the ground during a walk / run / jump, in pose_joints' ``contacts`` form (schema
        1.19): from the start (or a landing) to the next lift (or the end)."""
        out = []
        falls = plan.get("footfalls") or []
        for side in ("left", "right"):
            mine = sorted((f for f in falls if f.get("foot") == side), key=lambda f: f.get("land_seconds", 0.0))
            down = t0
            for f in mine:
                land = f.get("land_seconds")
                if land is None:
                    continue
                lift = f.get("lift_seconds", land - float(f.get("swing_seconds") or 0.0))
                if lift > down + 1e-6:
                    out.append({"foot": side, "from_seconds": round(down, 4), "to_seconds": round(lift, 4)})
                down = land
            if t1 > down + 1e-6:
                out.append({"foot": side, "from_seconds": round(down, 4), "to_seconds": round(t1, 4)})
        return sorted(out, key=lambda c: (c["from_seconds"], c["foot"]))

    @staticmethod
    def _refuse_reversed_knees(report: dict[str, Any]) -> None:
        """A knee bending the wrong way is never written: the solver measures it on the evaluated pose."""
        if report.get("knee_reversed_keys"):
            raise MBError("SOLVER_FAILED", "A knee would bend the wrong way; nothing was written.",
                          {"reason": "knee_reversed", "keys": report["knee_reversed_keys"],
                           "at": report.get("knee_reversed_at"),
                           "action": "use a shorter step_length or a smaller offset, or pass payload.bones.legs"})

    def _forearm(self, rig: Any, side: str, upper: str) -> str | None:
        """The forearm under an upper arm, on the way to the hand (from the saved hand profile when there is one)."""
        try:
            profile, _rt, _o = self._profile(Ctx({"payload": {}}), rig.character_id, "saved", ())
            hand = profile["sides"].get(side, {}).get("hand_bone")
            if hand and rig.has_bone(hand) and rig.bone(hand).parent and rig.bone(rig.bone(hand).parent).parent == upper:
                return rig.bone(hand).parent
        except MBError:
            pass
        kids = [c for c in rig.bone(upper).children if "twist" not in c.lower() and "roll" not in c.lower()]
        return sorted(kids, key=len)[0] if len(kids) >= 1 else None

    def _upper_arm(self, rig: Any, side: str) -> str | None:
        """The upper arm of a side, from the saved hand profile when there is one, else by name."""
        try:
            profile, _rt, _o = self._profile(Ctx({"payload": {}}), rig.character_id, "saved", ())
            hand = profile["sides"].get(side, {}).get("hand_bone")
            if hand and rig.has_bone(hand) and rig.bone(hand).parent:
                return rig.bone(rig.bone(hand).parent).parent
        except MBError:
            pass
        from .look import _norm, _side_of
        for b in rig.bones:
            n = _norm(b.name)
            if ("upperarm" in n or "upper_arm" in n or "uparm" in n or n.endswith("arm") and "fore" not in n and "lower" not in n) \
                    and _side_of(b.name) == side:
                return b.name
        return None

    def _forward_of(self, cid: str) -> tuple[float, float, float]:
        """The character's front (armature space), from its eyes when it has them; -Y otherwise."""
        try:
            return tuple(detect_head_chain(self.backend.read_rig(cid))["forward"])
        except MBError:
            return (0.0, -1.0, 0.0)

    def _plan_or_commit(self, ctx: Ctx, cid: str, profile: dict[str, Any], rt: ProfileRuntime, clips: list[HandClip],
                        output: str, payload: dict[str, Any], reaches: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        source = payload.get("profile_source", "saved")
        plan = self._store_plan(cid, clips, profile, source, reaches)
        plan.on_conflict = payload.get("on_conflict", "error")
        _state, committed = self._committed(cid)
        summary = self._plan_summary(plan, rt, committed, ctx)
        ctx.artifacts.append({"type": "plan", "name": plan.plan_id, "owned": True,
                              "operation_ids": [c.operation_id for c in clips]})
        if output == "plan" or ctx.dry_run:
            return {"output": "plan", "plan": summary}
        if output == "preview":
            end = max([c.end for c in clips] + [r["grasp_seconds"] for r in plan.reaches])
            context = [c for c in committed if c.operation_id not in {x.operation_id for x in clips}]
            values = self._values_at(context + clips, rt, end, self._scope(clips, rt)) + self._reach_values(cid, plan.reaches, end)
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
        clips: list[HandClip] = []
        seen: set[str] = set()
        for index, spec in enumerate(payload["clips"]):
            spec_clips = self._clips(ctx, rt, spec, spec["type"], spec.get("operation_id"))
            op = spec_clips[0].operation_id
            if op in seen:
                raise MBError("INVALID_PARAMETER", f"Duplicate operation_id {op!r} in plan.",
                              {"field": f"payload.clips[{index}].operation_id"})
            seen.add(op)
            for clip in spec_clips:
                clip.sequence = index + 1
            clips.extend(spec_clips)
        if len(clips) > MAX_CLIPS_PER_PLAN:
            raise MBError("INVALID_PARAMETER", f"The plan expands to {len(clips)} clips; the limit is {MAX_CLIPS_PER_PLAN}.",
                          {"field": "payload.clips", "limit": MAX_CLIPS_PER_PLAN})
        internal = find_conflicts(clips)
        if internal:
            policy = payload["on_conflict"]
            if policy == "blend":
                ctx.warn("CLIPS_BLENDED", f"{len(internal)} overlap(s) in the plan are layered (blend).", {"conflicts": internal})
            elif policy == "schedule_after":
                clips, moved = self._schedule_after(clips, [])
                ctx.warn("CLIP_RESCHEDULED", f"{len(moved)} operation(s) moved after the clips they overlapped.",
                         {"rescheduled": moved})
            else:
                raise MBError("CHANNEL_CONFLICT", "Clips in this plan overlap on the same channels.",
                              {"conflicts": internal,
                               "action": "schedule clips one after another, or set on_conflict to 'blend' or 'schedule_after'"})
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
            _state, committed = self._committed(cid)
            _profile_doc, rt, _origin = self._profile_optional(ctx, cid, plan.profile_source, (),
                                                               bool(plan.clips or committed))
            plan_ids = {c.operation_id for c in plan.clips}
            clips = [c for c in committed if c.operation_id not in plan_ids] + plan.clips
            focus = plan.clips
            reaches = plan.reaches
            source = {"type": "plan", "plan_id": plan.plan_id}
        elif ctx.operation_id:
            cid = self._rig(ctx.character_id).character_id
            _state, committed = self._committed(cid)
            _profile_doc, rt, _origin = self._profile_optional(ctx, cid, "saved", (), bool(committed))
            focus = [c for c in committed if c.operation_id == ctx.operation_id]
            if not focus and not any(r["operation_id"] == ctx.operation_id for r in self._state_reaches(_state)):
                raise MBError("INVALID_PARAMETER", f"No committed operation {ctx.operation_id!r}.",
                              {"field": "operation_id", "reason": "operation_not_found"})
            clips = committed
            reaches = [r for r in self._state_reaches(_state) if r["operation_id"] == ctx.operation_id]
            source = {"type": "operation", "operation_id": ctx.operation_id}
        else:
            raise MBError("INVALID_PARAMETER", "preview_animation needs payload.plan_id or an envelope operation_id.",
                          {"field": "payload.plan_id"})
        tm = self.backend.time_map()
        scope = self._scope(focus, rt)
        seconds = payload.get("time_seconds", max([c.end for c in focus] + [r["grasp_seconds"] for r in reaches]))
        values = self._values_at(clips, rt, seconds, scope) + self._reach_values(cid, reaches, seconds)
        key_frames = sorted({round(tm.frame(t), 6) for c in focus for t in (c.start, c.end)}
                            | {round(tm.frame(k["seconds"]), 6) for r in reaches for k in r["keys"]})
        if ctx.dry_run:
            return {"applied": False, "mode": payload["mode"], "time_seconds": seconds, "key_frames": key_frames,
                    "pose": {v.bone: _r6(v.values) for v in values}}
        evaluator = None
        if payload["mode"] == "live":
            frozen_clips, frozen_scope = list(clips), set(scope)

            frozen_reaches = list(reaches)

            def evaluator(frame: float) -> list[BoneChannelValues]:
                t = tm.seconds(frame)
                return self._values_at(frozen_clips, rt, t, frozen_scope) + self._reach_values(cid, frozen_reaches, t, live=True)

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
               keying: str, placement: str, reaches: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        tm = self.backend.time_map()
        reaches = list(reaches or [])
        self._cancel_character_preview(ctx, cid)
        if not clips and not reaches:
            artifacts = self.backend.clear_owned_animation(cid)
            ctx.artifacts.extend(artifacts)
            ctx.artifacts.extend(self.backend.apply_reach_layers(cid, [], []))
            ctx.artifacts.extend(self.backend.apply_attachments(cid, []))
            return {"fcurve_count": 0, "key_count": 0, "frame_range": None}
        key_reaches = [r for r in reaches if not is_layer(r) and r.get("chain")]  # holds (schema 1.20) write no keys
        layer_reaches = [r for r in reaches if is_layer(r)]
        if clips:
            fcurves, frame_range, _bones = plan_keys(clips, rt, tm, keying)
        else:
            fcurves, frame_range = [], [float("inf"), float("-inf")]
        if key_reaches:
            arm = reach_fcurves(key_reaches, tm)
            fcurves = list(fcurves) + arm
            frames = [k.frame for fc in arm for k in fc.keys]
            frame_range = [min(frame_range[0], min(frames)), max(frame_range[1], max(frames))]
        layer_curves = reach_fcurves(layer_reaches, tm) if layer_reaches else []
        if layer_curves:
            frames = [k.frame for fc in layer_curves for k in fc.keys]
            frame_range = [min(frame_range[0], min(frames)), max(frame_range[1], max(frames))]
        state = {
            "schema_version": STATE_SCHEMA_VERSION,
            "character_id": cid,
            "engine_version": ENGINE_VERSION,
            "profile_id": profile["profile_id"],
            "rig_fingerprint": profile["rig_fingerprint"],
            "keying": keying,
            "time_map": tm.to_dict(),
            "clips": [c.to_dict() for c in sorted(clips, key=lambda c: (c.start, c.operation_id))],
            "reaches": sorted(reaches, key=lambda r: (reach_window(r)[0], r["operation_id"])),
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
        # Then the arm layers, and attachments last: the hand pose at the grasp frame must come from the keys and
        # layers just written.
        ctx.artifacts.extend(self.backend.apply_reach_layers(cid, layer_reaches, layer_curves))
        ctx.artifacts.extend(self.backend.apply_attachments(cid, [r["attach"] for r in reaches if r.get("attach")]))
        return {"fcurve_count": len(fcurves), "key_count": sum(len(f.keys) for f in fcurves),
                "frame_range": _r6(frame_range)}

    def _commit(self, ctx: Ctx, plan: Plan, payload: dict[str, Any]) -> dict[str, Any]:
        on_conflict = payload.get("on_conflict", "error")
        if plan.profile_source != "saved":
            raise MBError("RIG_NOT_CALIBRATED", "Commits require a confirmed (saved) rig profile, not a draft.",
                          {"action": "calibrate_rig"})
        cid = plan.character_id
        sides = sorted({c.side for c in plan.clips} | {r["side"] for r in plan.reaches if r["side"] != LOOK_SIDE})
        _state0, committed0 = self._committed(cid)
        profile, rt, _origin = self._profile_optional(ctx, cid, "saved", sides, bool(plan.clips or committed0))
        if profile["profile_id"] != plan.profile_id:
            ctx.warn("PROFILE_CHANGED_SINCE_PLAN", "The rig profile changed after planning; keys use the current profile.",
                     {"planned_profile_id": plan.profile_id, "current_profile_id": profile["profile_id"]})
        state, committed = self._committed(cid)
        old_reaches = {r["operation_id"]: r for r in self._state_reaches(state)}
        plan_reach_ops = {r["operation_id"] for r in plan.reaches}
        changed_reaches = [r for r in plan.reaches if old_reaches.get(r["operation_id"], {}).get("hash") != r.get("hash")]
        if changed_reaches and on_conflict != "replace_owned":
            clash = [r["operation_id"] for r in changed_reaches if r["operation_id"] in old_reaches]
            if clash:
                raise MBError("OPERATION_EXISTS_WITH_DIFFERENT_HASH", f"Operation {clash[0]!r} already exists with different parameters.",
                              {"operation_id": clash[0], "action": "use a new operation_id or on_conflict='replace_owned'"})
        kept_reaches = [r for op_id, r in old_reaches.items() if op_id not in plan_reach_ops]
        overlaps = reach_conflicts(plan.reaches, kept_reaches)
        if overlaps:
            if on_conflict == "replace_owned":
                dropped = {oid for c in overlaps for oid in c["operation_ids"]} - plan_reach_ops
                kept_reaches = [r for r in kept_reaches if r["operation_id"] not in dropped]
                committed = [c for c in committed if c.operation_id not in dropped]
                ctx.warn("CLIPS_REPLACED", f"Removed {len(dropped)} overlapping operation(s).", {"operation_ids": sorted(dropped)})
            else:
                raise MBError("CHANNEL_CONFLICT", "This operation overlaps another one on the same bones (arm, legs, head "
                              "or spine) in the same time window.",
                              {"conflicts": overlaps, "action": "choose other times or on_conflict 'replace_owned'"})
        all_reaches = kept_reaches + [dict(r) for r in plan.reaches]
        old_groups = group_by_operation(committed)
        new: list[HandClip] = []
        unchanged: list[str] = []
        replaced: list[str] = []
        for op, clips in group_by_operation(plan.clips).items():
            old = old_groups.get(op)
            if old is None:
                new.extend(clips)
            elif operation_hash(old) == operation_hash(clips):
                unchanged.append(op)
            elif on_conflict == "replace_owned":
                replaced.append(op)
                new.extend(clips)
            else:
                raise MBError("OPERATION_EXISTS_WITH_DIFFERENT_HASH",
                              f"Operation {op!r} already exists with different parameters.",
                              {"operation_id": op, "existing_hash": operation_hash(old), "new_hash": operation_hash(clips),
                               "action": "use a new operation_id or on_conflict='replace_owned'"})
        new_ops = {c.operation_id for c in new}
        remaining = [c for c in committed if c.operation_id not in new_ops]
        conflicts = find_conflicts(new, remaining)
        removed_by_policy: list[str] = []
        rescheduled: list[dict[str, Any]] = []
        blended: list[dict[str, Any]] = []
        if conflicts:
            if on_conflict == "replace_owned":
                removed_by_policy = sorted({oid for c in conflicts for oid in c["operation_ids"]} - new_ops)
                remaining = [c for c in remaining if c.operation_id not in removed_by_policy]
                ctx.warn("CLIPS_REPLACED", f"Removed {len(removed_by_policy)} overlapping owned operation(s).",
                         {"operation_ids": removed_by_policy})
            elif on_conflict == "blend":
                blended = conflicts
                ctx.warn("CLIPS_BLENDED", f"{len(conflicts)} overlap(s) with committed clips are layered (blend).",
                         {"conflicts": conflicts[:20]})
            elif on_conflict == "schedule_after":
                new, rescheduled = self._schedule_after(new, remaining)
                ctx.warn("CLIP_RESCHEDULED", f"{len(rescheduled)} operation(s) moved after the clips they overlapped.",
                         {"rescheduled": rescheduled})
            else:
                raise MBError("CHANNEL_CONFLICT", "New clips overlap committed MotionBridge clips on the same channels.",
                              {"conflicts": conflicts,
                               "action": "choose other times or on_conflict 'replace_owned', 'blend' or 'schedule_after'"})
        # New clips are layered above the committed ones (matters only where clips overlap).
        top = max((c.sequence for c in remaining), default=0)
        for offset, clip in enumerate(sorted(new, key=lambda c: (c.sequence, c.start, c.operation_id)), start=1):
            clip.sequence = top + offset
        combined = remaining + new
        tm = self.backend.time_map()
        needs_rebake = bool(new) or bool(removed_by_policy) or bool(changed_reaches)
        if not needs_rebake and state:
            if (state.get("profile_id") != profile["profile_id"] or state.get("engine_version") != ENGINE_VERSION
                    or state.get("time_map") != tm.to_dict() or state.get("keying") != payload.get("keying", "sparse")):
                needs_rebake = True
                ctx.warn("REBAKED", "Profile, engine, keying or frame rate changed since the last bake; keys were regenerated.")
        foreign = self._foreign(cid, combined, rt)
        if all_reaches:
            foreign += self.backend.find_foreign_channels(cid, reach_data_paths(all_reaches))
        if foreign:
            raise MBError("CHANNEL_CONFLICT", "Animation not owned by MotionBridge already drives these bones.",
                          {"foreign": foreign[:20], "foreign_count": len(foreign),
                           "action": "remove those keys/strips or exclude these fingers; MotionBridge never overwrites them"})
        result: dict[str, Any] = {
            "committed": list(group_by_operation(new)),
            "unchanged": unchanged,
            "replaced": replaced,
            "removed_by_policy": removed_by_policy,
            "rescheduled": rescheduled,
            "blended": blended,
            "clips": [c.to_dict() for c in combined],
        }
        if all_reaches:
            result["reaches"] = [{"operation_id": r["operation_id"], "side": r["side"], "object": r["object"],
                                  "window_seconds": list(reach_window(r)), "arm_mode": r.get("arm_mode", "keys"),
                                  "attach": r.get("attach")} for r in all_reaches]
        if not needs_rebake:
            result.update({"written": False, "reason": "identical operation already committed"})
            return result
        self._check_modified(ctx, cid, state, payload.get("on_modified", "error"))
        if ctx.dry_run:
            result.update({"written": False, "reason": "dry_run"})
            return result
        written = self._write(ctx, cid, combined, rt, profile, payload.get("keying", "sparse"), payload.get("placement", "auto"),
                              all_reaches)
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
            "reaches": [{"operation_id": r["operation_id"], "side": r["side"], "object": r["object"],
                         "window_seconds": list(reach_window(r)), "arm_mode": r.get("arm_mode", "keys"),
                         "attach": r.get("attach"), "report": r.get("report", {})}
                        for r in self._state_reaches(state)],
        }
        if ctx.operation_id:
            match = [c for c in committed if c.operation_id == ctx.operation_id]
            if not match:
                raise MBError("INVALID_PARAMETER", f"No committed operation {ctx.operation_id!r}.",
                              {"field": "operation_id", "reason": "operation_not_found",
                               "known": [c.operation_id for c in committed][:50]})
            listed = [dict(c.to_dict(), frames=clip_frame_summary(c, tm)) for c in sorted(match, key=lambda c: c.start)]
            return dict(info, clip=listed[0], clips=listed, operation_hash=operation_hash(match))
        return dict(info, clips=[dict(c.to_dict(), frames=clip_frame_summary(c, tm)) for c in committed],
                    operations=len(group_by_operation(committed)))

    def _op_remove_animation(self, ctx: Ctx) -> dict[str, Any]:
        cid = self._rig(ctx.character_id).character_id
        state, committed = self._committed(cid)
        reaches = self._state_reaches(state)
        target = [c for c in committed if c.operation_id == ctx.operation_id]
        if not target and not any(r["operation_id"] == ctx.operation_id for r in reaches):
            raise MBError("INVALID_PARAMETER", f"No committed operation {ctx.operation_id!r}.",
                          {"field": "operation_id", "reason": "operation_not_found"})
        self._check_modified(ctx, cid, state, ctx.payload["on_modified"])
        dependents = sorted(r["operation_id"] for r in reaches if ctx.operation_id in (r.get("continues_from") or []))
        if dependents:
            raise MBError("INVALID_PARAMETER", f"Later operations start where {ctx.operation_id!r} leaves the "
                          "character; removing it alone would make them jump.",
                          {"field": "operation_id", "reason": "has_dependents", "dependents": dependents,
                           "action": "remove the dependents first (latest first), then this one"})
        remaining = [c for c in committed if c.operation_id != ctx.operation_id]
        remaining_reaches = [r for r in reaches if r["operation_id"] != ctx.operation_id]
        if ctx.dry_run:
            return {"removed": [], "would_remove": [ctx.operation_id], "remaining": len(remaining)}
        if remaining or remaining_reaches:
            sides = sorted({c.side for c in remaining} | {r["side"] for r in remaining_reaches if r["side"] != LOOK_SIDE})
            profile, rt, _origin = self._profile_optional(ctx, cid, "saved", sides, bool(remaining))
            written = self._write(ctx, cid, remaining, rt, profile, state.get("keying", "sparse") if state else "sparse", "auto",
                                  remaining_reaches)
        else:
            self._cancel_character_preview(ctx, cid)
            ctx.artifacts.extend(self.backend.clear_owned_animation(cid))
            ctx.artifacts.extend(self.backend.apply_reach_layers(cid, [], []))
            ctx.artifacts.extend(self.backend.apply_attachments(cid, []))
            written = {"fcurve_count": 0, "key_count": 0, "frame_range": None}
        return dict(written, removed=[ctx.operation_id], remaining=len(remaining))

    def _op_validate_animation(self, ctx: Ctx) -> dict[str, Any]:
        payload = ctx.payload
        tm = self.backend.time_map()
        if payload.get("plan_id"):
            plan = self._get_plan(ctx, payload["plan_id"])
            cid = plan.character_id
            _state, committed = self._committed(cid)
            _p, rt, _o = self._profile_optional(ctx, cid, plan.profile_source, (), bool(plan.clips or committed))
            plan_ids = {c.operation_id for c in plan.clips}
            context = [c for c in committed if c.operation_id not in plan_ids]
            replaced: list[str] = []
            if plan.on_conflict == "replace_owned":
                # the commit will remove the committed clips this plan overlaps: validate the result, not the overlap
                replaced = sorted({oid for c in find_conflicts(plan.clips, context) for oid in c["operation_ids"]} - plan_ids)
                context = [c for c in context if c.operation_id not in replaced]
            clips = context + plan.clips
            fcurves, _rng, _bones = plan_keys(clips, rt, tm, "sparse")
            report = validate_timeline(clips, rt, tm, max_step_deg=payload["max_step_deg"], fcurves=fcurves)
            report["scope"] = {"type": "plan", "plan_id": plan.plan_id, "on_conflict": plan.on_conflict}
            if replaced:
                report["scope"]["assumes_replaced"] = replaced
            looks = [r for r in plan.reaches if r.get("kind") == "look"]
            if looks:
                report["looks"] = [{"operation_id": r["operation_id"], **r.get("report", {})} for r in looks]
            if [r for r in plan.reaches if r.get("kind") != "look"]:
                report["grasps"] = [{"operation_id": r["operation_id"], **r.get("report", {})} for r in plan.reaches
                                    if r.get("kind") != "look"]
                for rec in plan.reaches:
                    if not rec.get("report", {}).get("all_touching", True):
                        report["passed"] = False
                        report["violations"].append({"check": "grasp_contact", "operation_id": rec["operation_id"],
                                                     "contacts": rec["report"].get("contacts")})
        elif payload["committed"] or ctx.operation_id:
            cid = self._rig(ctx.character_id).character_id
            state, clips = self._committed(cid)
            committed_reaches = self._state_reaches(state)
            if not clips and not committed_reaches:
                raise MBError("INVALID_PARAMETER", f"'{cid}' has no committed MotionBridge animation.",
                              {"reason": "nothing_committed"})
            keying = state.get("keying", "sparse") if state else "sparse"
            if clips:
                sides = sorted({c.side for c in clips})
                _p, rt, _o = self._profile(ctx, cid, "saved", sides)
                fcurves = self.backend.read_owned_fcurves(cid)
                report = validate_timeline(clips, rt, tm, max_step_deg=payload["max_step_deg"], fcurves=fcurves)
                frames = sample_frames(clips, tm)
                expected = expected_joint_values(clips, rt, tm, frames)
                bones = sorted(expected)
                sampled = self.backend.sample_owned(cid, bones, frames)
                modes = {j.bone: j.rotation_mode for fr in rt.fingers.values() for j in fr.joints}
                tolerance = payload["tolerance_deg"] if keying == "sparse" else min(payload["tolerance_deg"], 0.1)
                fidelity = compare_rotations(expected, sampled, modes, frames, tolerance)
                report["fidelity"] = fidelity
                if not fidelity["passed"]:
                    report["passed"] = False
                    report["violations"].append({"check": "fidelity", **fidelity})
            else:
                report = validate_timeline([], None, tm, max_step_deg=payload["max_step_deg"], fcurves=[])
            report["scope"] = {"type": "committed", "keying": keying}
            if committed_reaches:
                arm = self._check_reaches(cid, committed_reaches, tm)
                report["arm"] = arm
                if not arm["passed"]:
                    report["passed"] = False
                    report["violations"].append({"check": "arm_keys", **arm})
        else:
            raise MBError("INVALID_PARAMETER", "validate_animation needs plan_id, committed=true or an operation_id.",
                          {"field": "payload"})
        if not report["passed"]:
            ctx.warn("VALIDATION_FAILED", f"{len(report['violations'])} validation problem(s) found.")
        return report

    def _check_reaches(self, cid: str, reaches: list[dict[str, Any]], tm: Any) -> dict[str, Any]:
        """The written arm curves pass through every reach key (within 0.05 degrees)."""
        worst, where = 0.0, None
        for rec in reaches:
            frames = [tm.frame(k["seconds"]) for k in rec["keys"]]
            if is_layer(rec):
                # the effective rotation after the layer is the arm's own animation composed with the delta key
                layered = self.backend.sample_layered(cid, rec["chain"], frames)
                for bone in rec["chain"]:
                    mode = rec["rotation_modes"][bone]
                    rows = layered.get(bone, [])
                    if len(rows) != len(frames):
                        worst, where = 3.141592653589793, {"operation_id": rec["operation_id"], "bone": bone,
                                                           "reason": "layer_missing"}
                        continue
                    for key, row in zip(rec["keys"], rows):
                        expected = mu.q_mul(channels_to_quaternion(row["base"], mode),
                                            channels_to_quaternion(key["bones"][bone], mode))
                        err = mu.q_angle(expected, row["effective"])
                        if err > worst:
                            worst, where = err, {"operation_id": rec["operation_id"], "bone": bone, "seconds": key["seconds"]}
                continue
            sampled = self.backend.sample_owned(cid, rec["chain"], frames)
            for bone in rec["chain"]:
                mode = rec["rotation_modes"][bone]
                for key, got in zip(rec["keys"], sampled.get(bone, [])):
                    err = mu.q_angle(channels_to_quaternion(key["bones"][bone], mode), channels_to_quaternion(got, mode))
                    if err > worst:
                        worst, where = err, {"operation_id": rec["operation_id"], "bone": bone, "seconds": key["seconds"]}
        deg = round(worst * 57.29577951308232, 4)
        return {"passed": deg <= 0.05, "max_error_deg": deg, "worst_location": where}

    def _op_import_visemes(self, ctx: Ctx) -> dict[str, Any]:
        raise MBError("INVALID_PARAMETER", f"import_visemes is planned for milestone M3 and not available in {PLUGIN_VERSION}.",
                      {"reason": "operation_not_available", "available_from": "M3"})

    def _op_animate_target(self, ctx: Ctx) -> dict[str, Any]:
        raise MBError("INVALID_PARAMETER", f"animate_target is planned for milestone M5 and not available in {PLUGIN_VERSION}.",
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
