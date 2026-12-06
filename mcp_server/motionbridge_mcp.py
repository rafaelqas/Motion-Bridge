"""MotionBridge MCP server (stdio): typed tools for AI agents, forwarded to the Agent Bridge in Blender.

    python mcp_server/motionbridge_mcp.py            # an MCP client starts this; it talks JSON-RPC on stdio

The animation logic stays in Blender (plan section 14): every tool builds the same validated v1 JSON
command that the UI and the CLI use, checks it locally against the contract, and sends it through the
local bridge (127.0.0.1 + token from ~/.motionbridge/bridge.json, written when a person clicks
"Start Agent Bridge"). Standard library only; nothing here can run code inside Blender.
"""

from __future__ import annotations

import base64
import copy
import itertools
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "core") not in sys.path:
    sys.path.insert(0, str(ROOT / "core"))

from motionbridge_core.bridge import BridgeClient, default_connection_file, read_connection_file  # noqa: E402
from motionbridge_core.errors import ERROR_CODES, MBError  # noqa: E402
from motionbridge_core.schema import load_schema, validate_command  # noqa: E402
from motionbridge_core.version import PLUGIN_VERSION, SCHEMA_VERSION  # noqa: E402

SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_TEXT = 400_000
MAX_IMAGE_BYTES = 4 * 1024 * 1024
ENVELOPE = ("character_id", "operation_id", "dry_run")
# Tools whose responses carry every planned clip in full; MCP returns a compact summary unless verbose=true.
COMPACT = {"plan_animation", "commit_animation", "animate_gesture", "set_semantic_pose", "grasp_object", "look_at", "point_at", "touch", "move_hips", "move_torso", "body_gesture", "walk", "move_arm", "run", "jump", "pose_joints", "repair_animation"}
VERBOSE_PROP = {"type": "boolean", "default": False,
                "description": "Return every clip in full (targets, channels, hashes). Default: a compact summary."}
NEEDS_CHARACTER = {"inspect_rig", "propose_rig_profile", "calibrate_rig", "set_semantic_pose", "animate_gesture",
                   "plan_animation", "inspect_animation", "remove_animation", "grasp_object", "look_at", "point_at", "touch", "move_hips", "move_torso", "body_gesture", "walk", "move_arm", "run", "jump",
                   "pose_joints", "read_joints", "repair_animation"}

INSTRUCTIONS = (
    "MotionBridge animates character hands in the Blender the user has open, by intent (gestures, curl/spread per "
    "finger, thumb opposition) instead of raw bone rotations. Recommended flow: get_capabilities -> list_characters "
    "-> calibrate_rig (once per rig; propose_rig_profile first if unsure) -> animate_gesture or plan_animation with "
    "output 'plan' -> validate -> preview/capture_frame to look -> commit. To take an object (hat, cup, plate), use "
    "grasp_object (a thin edge in a pinch), or control it yourself: move_arm with a key palm_on (the palm against "
    "the object), close_fingers (each finger closes until it touches it), hold_object (it follows the hand until "
    "release_seconds). To make a character look at something "
    "(another character, an object, the camera), use look_at: eyes, head and neck share the turn. To point at something use point_at; to put a fingertip on "
    "something (a button, the character's own shoulder) use touch. To crouch, lean in or shift the weight with the feet planted use move_hips; to bend or twist the torso move_torso; for nod, shake, tilt, shrug or wave use "
    "body_gesture; to walk somewhere (a distance, a direction, a target; side-steps, turning) use walk (also on stairs and ramps with ground 'surface'), or place each foot yourself with walk footfalls; to pose an arm (reach out, raise it, a gesture, a held pose) use move_arm; to run, run (walk's options plus a flight between footfalls). For any pose or motion the presets do not cover (a cautious walk, a pose of the whole body, arms down over a walk) use pose_joints: per joint sliders in degrees from a neutral body (arms and legs hanging), checked and refused with fixes; read_joints first shows the current values (a T-pose arm reads upper_arm out 90). The procedural operations and the sliders combine: e.g. pose_joints the arms down (after 'hold'), then walk from that time, and the arms swing from the pose. Times are seconds, sides are from the "
    "character's point of view. Never overwrite: on CHANNEL_CONFLICT choose another time or an explicit on_conflict "
    "policy. If the bridge is not running, ask the user to click 'Start Agent Bridge' in Blender's MotionBridge sidebar."
)

TOOLS: dict[str, tuple[str, str]] = {
    # tool name: (operation, description)
    "motionbridge_get_capabilities": ("get_capabilities", "Versions, available operations, controls, gestures, policies and limits."),
    "motionbridge_list_characters": ("list_characters", "Armatures in the open file, with profile status and owned clips."),
    "motionbridge_inspect_rig": ("inspect_rig", "Read-only rig report: bones, finger detection, profile status. Set include_matrices false to keep it short."),
    "motionbridge_propose_rig_profile": ("propose_rig_profile", "Detect fingers and propose a calibration without saving; read low_confidence before calibrating."),
    "motionbridge_calibrate_rig": ("calibrate_rig", "Confirm and save the rig profile (mode 'extend_saved' upgrades 0.1 profiles keeping manual fixes)."),
    "motionbridge_set_semantic_pose": ("set_semantic_pose", "Set curl/spread per finger, thumb_opposition and relax: preview now, or plan/commit a timed pose."),
    "motionbridge_animate_gesture": ("animate_gesture", "One gesture (fist, point, pinch, ok, peace, count, wave_fingers...) with timing; output plan, preview or commit."),
    "motionbridge_plan_animation": ("plan_animation", "Plan several clips at once (dry run friendly); returns plan_id, conflicts and cost."),
    "motionbridge_preview_animation": ("preview_animation", "Show a plan (static or live on the timeline) without saving anything."),
    "motionbridge_cancel_preview": ("cancel_preview", "Restore the exact pose that existed before previews (all=true for every preview)."),
    "motionbridge_commit_animation": ("commit_animation", "Write a plan as keyframes in the MotionBridge-owned Action (never touches other animation)."),
    "motionbridge_validate_animation": ("validate_animation", "Check limits, continuity, timing and key fidelity of a plan or of the committed animation."),
    "motionbridge_grasp_object": ("grasp_object", "Reach a scene object with one hand and hold it: the arm is placed so a thin edge sits between the thumb and the fingers, each finger closes to mesh contact, and the object then follows the hand. Read report.contacts and report.opposite_sides; look with capture_frame (plan_id + seconds). Over an animated body or prop nothing is overwritten: the arm gets a layer on top of its keys (arm_mode 'layer') and the object is held until its own animation takes it back (attach.mode 'overlay', attach.release_seconds). Finger clips already committed in the way need on_conflict (e.g. replace_owned) on the commit."),
    "motionbridge_look_at": ("look_at", "Make the character look at a target for a while (an object, a bone such as another character's head or its own hand, a world point, or the camera): eyes, head and neck share the turn within limits, eased in and out, following a moving target frame by frame. Layered over the body's own animation, nothing overwritten. Read look.report.max_aim_error_deg (above ~1 means a limit was reached); no hand calibration needed."),
    "motionbridge_point_at": ("point_at", "Point a finger at a target for a while (an object, a bone such as another character's head, a world point, or the camera): the arm aims so the finger's line passes through the target, following it if it moves, layered over the arm's own animation; the fingers make the pointing gesture and go back to what they were. Read point.report.max_aim_error_deg."),
    "motionbridge_touch": ("touch", "Put a fingertip on a target's surface at touch_seconds and hold it there: an object (nearest surface), a point, or a part of a character's body given as {object, bone} (e.g. the character's own shoulder). Contact is measured on the meshes (touch.report.contact_distance, penetration); out-of-reach targets are reported, never forced."),
    "motionbridge_move_hips": ("move_hips", "Shift the hips for a while with the feet planted: crouch (offset.down), lean in (forward) or shift the weight (side), in fractions of the leg length, eased in and out. Layered over the body's animation; FK legs are solved so the feet stay put, IK legs are left to the rig. Read hips.report.max_foot_drift and pelvis_error. No hand calibration needed."),
    "motionbridge_move_torso": ("move_torso", "Bend (bend_deg, forward +), side-bend (side_deg, left +) and/or twist (twist_deg, left +) the torso for a while, shared along the spine within limits, eased in and out, layered over the body's animation. No hand calibration needed. Read torso.report.max_error_deg and clamped."),
    "motionbridge_body_gesture": ("body_gesture", "A body gesture by intent: nod (yes), shake (no), tilt, shrug, wave (side = which arm; needs the hand calibrated; the hand opens and goes back to what it was). Options: amplitude_deg, cycles. Layered over the body's animation; conflicts with other head/arm operations in the same window are reported."),
    "motionbridge_move_arm": ("move_arm", "Pose an arm with keys over time (needs the hand calibrated): per key, seconds, hand {forward, out, up} = where the wrist goes from the shoulder in arm lengths in the chest's frame (out = away from the body on that side; |hand| <= 1; hanging {out: 0.2, up: -0.9}, out to the side {out: 1}, straight up {up: 1}) or point [x,y,z] world, or palm_on {object, gap, offset {forward,out,up}} (the palm's face against the object on the side the palm faces; the hand backs off until no part of it is inside; report.palm_on), or palm_on {hand: the other side} (the palm against the other hand's palm as animated then: pose that arm first; a clap; report.palm_on palms_angle_deg); one hand never goes through the other (hand_into_hand); elbow 'down'|'out'|'back'|'up'|'forward'|'in' or {forward,out,up} (default down, a little out and back); palm 'neutral'|'down'|'up'|'forward'|'back'|'in'|'out'; wrist_bend_deg, wrist_side_deg; pass_through to flow through a key; held_upright true: the object this hand carries (picked up at an earlier palm_on {object} key, or held by hold_object) stands as it stood (a cup stays upright), also between two such keys; report.held gives its tilt per key. in_seconds/out_seconds: leaving and coming back to the animation; after 'hold' keeps the last pose. The wrist moves on arcs. Refused, never written: hand_out_of_reach, elbow_overfolded, elbow_along_arm, shoulder_beyond_range, forearm_twisted (palm too far for that elbow: change elbow or palm), palm_along_forearm, arm_into_body, hand_into_object (the hand would go through a scene object on its way: add a key around it), too_fast (over 30 degrees in a frame: give the move more time), held_not_upright (the wrist cannot stand the held object up there: fixes give a hand, palm or elbow that can)."),
    "motionbridge_run": ("run", "Run: the same options and guarantees as walk (distance/direction/target, or footfalls; ground; crossing), with a flight between footfalls. contact_fraction = how much of each step a foot is on the ground (default 0.4); steps_per_second (2.8), step_length (1.4 legs), lean_deg (8), elbow_bend_deg (80), compress (0.06 legs: the hips sink on landing). The body flies a ballistic arc (gravity scaled by the leg). Refused: flight_too_long (higher than a quarter leg: more steps per second or more contact), stance_too_short, plus everything walk refuses. ramp_steps (2: the first and last strides are shorter, it speeds up and slows down; 0: full stride from the first step). Read run.report.max_flight_seconds."),
    "motionbridge_jump": ("jump", "Jump from standing: both feet leave and land together. distance (world units, 0 = straight up) + direction_deg (0 forward, 90 left), turn_deg (turn in the air), height (leg lengths the body rises, default 0.2, at most 0.6), crouch_depth (0.15 legs: the hips sink to load and to land), load_seconds (0.4), settle_seconds (0.45), tuck (0.1 legs), arm_swing_deg (40). run_up_steps (e.g. 4) = a running jump: the run-up speeds up and the distance counts from the push-off foot (steps_per_second 2.8, contact_fraction, ramp_steps). run_up_direction_deg = the run-up starts heading that way and curves to direction_deg (refused run_up_too_short if it cannot turn in time). land_on 'left'|'right' = land on one foot. take_off 'auto'|'both'|'left'|'right' = which feet push off (standing from one foot; after a run-up, the push-off foot, or both after a gather step). With take_off 'both' after a run-up: gather_seconds (when the trailing foot comes down), gather_stance_seconds (both feet on the ground), gather_keep (0.2-1 of the run's speed kept); refused gather_too_fast, stance_too_short. ground 'surface' + ground_objects = land on a step/box or down a drop (height counts above the higher end). Refused: jump_too_high (top > 0.6 legs above the take-off, a step included), jump_too_long (> 3 legs standing; run-up faster than 7.2 legs/s), takeoff_too_flat (standing, too far for the height: raise height), drop_too_deep (> 1 leg down), no_ground_under_foot, legs_collide. Read jump.report.max_flight_seconds."),
    "motionbridge_walk": ("walk", "Walk with planted feet from start_seconds: distance (world units) + direction_deg (0 forward, 90 left, 180 back), or target {object|point} + stop_distance; face 'keep' for side-steps or steps back; turn_deg alone turns on the spot. Steps, hips bob and sway, arm swing are planned for you; the character stays where it walked to. Or control the steps directly with footfalls: [{foot, at: {forward, left} (world units from where the character stood), turn_deg, land_seconds, swing_seconds}] in landing order; impossible steps (too long, feet colliding, both feet in the air, reversed knee) are refused with the footfall index and reason. walk.plan.footfalls returns any walk in that same form, so you can plan one, edit it and send it back. A foot may cross in front of the other (catwalk): the swing goes around the standing foot; refused only when the hip would close too far (hip_too_closed) or the legs would go through each other (legs_collide). Uneven ground: ground 'surface' + ground_objects (the meshes walked on, floor included: stairs, ramps) or ground 'given' with at.up per footfall; contact 'heel'|'ball'|'toe' puts that point of the sole on the place (default ankle). Refused: no_ground_under_foot, foot_off_edge, slope_too_steep, step_too_high, swing_hits_ground. Read walk.report.max_foot_error."),
    "motionbridge_pose_joints": ("pose_joints", "The body as sliders: keys [{seconds, joints: {joint: {axis: value}}}] with angles in degrees measured from a neutral body (standing straight, arms and legs hanging down, feet forward), the same on any rig. Joints: pelvis (forward, side, twist, shift_forward/shift_left/shift_up in leg lengths: the shifts also make the body travel), spine/neck/head (forward, side + left, twist + left), clavicle_<side> (up, forward), upper_arm_<side>/thigh_<side>/hand_<side> (forward, out = away from the body, twist + outward), forearm_<side> (bend, twist), shin_<side> (bend), foot_<side> (up = toes up, out). Axes a key leaves out follow the animation underneath. mode 'add' adds to the animation (lean a walk). contacts [{foot, from_seconds, to_seconds}] pin a foot where it is when the contact starts (the leg is solved to keep it); {seat: object, from_seconds, to_seconds, settle_seconds} rests the hips on a scene object (to sit: key the hips back and down over it, the plugin finds the exact height on the skin). Refused with fixes: joint_limit, too_fast (30 degrees a frame), leg_out_of_reach, foot_below_ground, knee_reversed, body_off_support (the centre of mass over 0.3 leg from the feet on the ground), limb_into_body, body_into_object (skin into a scene object), not_over_seat. on_impossible 'adjust' applies the fixes."),
    "motionbridge_repair_animation": ("repair_animation", "Fix the animation as it is in one call, whoever made it (your own keys too): feet sliding while on the ground are planted where each contact begins and lifted out of the ground (contacts found automatically or given), bones turning over 30 degrees in a frame are eased over the frames around keeping the timing. A layer: nothing overwritten, remove_animation undoes it. Read repair.contacts, feet_drift_before_leg, feet.slip_after_leg, pops and remaining."),
    "motionbridge_close_fingers": ("close_fingers", "Close fingers until they touch an object, with the hand where the animation has it at seconds (place it first: move_arm key {seconds, palm_on: {object}, palm}). Each finger closes from open until it meets the mesh, the body, another object near the hand (a table under the cup: stopped_by names it) or its max_curl; fingers {finger: {max_curl, spread}} (default all), thumb_opposition (default: the one that opposes the other contacts best). Read close_fingers.report: per finger curl, gap, stopped_by, surface_faces (which way the touched surface faces: a thumb on a cup's top reads up), the palm's gap, holds and why_not, thumb_opposes_fingers (the thumb across from the fingers, as a hand holds a cup; warning THUMB_NOT_OPPOSED when it touches but lands elsewhere, e.g. on the rim). Refused: nothing_to_touch (the palm's gap is reported), palm_inside_object, finger_inside_object."),
    "motionbridge_hold_object": ("hold_object", "The object follows the hand from seconds (no jump) until release_seconds, where it stays as the hand leaves it. Refused not_held (each part's gap and surface_faces) unless two contacts on the object push from opposite sides at seconds, as close_fingers makes them; released_inside when the hand would set it down inside another object. report.tilt: how far the object tilts as the arm carries it (warning HELD_TILTS over 10 degrees: move_arm held_upright). Undo with remove_animation."),
    "motionbridge_read_joints": ("read_joints", "The joints' slider values as the scene shows them: times [..] or from_seconds/to_seconds every step_frames. Returns keys in pose_joints form (edit them and send them back, e.g. to revise a walk), plus each joint's bones, axes and limits. points/contacts/objects (true) add raw geometry per key, in the character's frame (forward, left, up; leg lengths): the joints as points (a stick figure), the parts near scene objects with their gap (negative: inside), the gap between the two hands (body_part), the objects' boxes: check a pose against the scene without a render."),
}


def _resolve(schema: Any, root: dict[str, Any], depth: int = 0) -> Any:
    """Inline $ref (the contract is acyclic) so MCP clients see self-contained input schemas."""
    if depth > 32:
        return {}
    if isinstance(schema, dict):
        if "$ref" in schema:
            target = root["$defs"][schema["$ref"].split("/")[-1]]
            merged = {**copy.deepcopy(target), **{k: v for k, v in schema.items() if k != "$ref"}}
            return _resolve(merged, root, depth + 1)
        return {k: _resolve(v, root, depth + 1) for k, v in schema.items()}
    if isinstance(schema, list):
        return [_resolve(v, root, depth + 1) for v in schema]
    return schema


LEAN_INSTRUCTIONS = (
    "MotionBridge animates characters in the Blender the user has open, with guarantees: feet planted, fingers really "
    "touching what they hold, nothing through the body, no pops, joints within their limits. What cannot be done is "
    "refused with ready fixes (details.problems[].fixes; on_impossible 'adjust' applies them). Tools: scene "
    "(characters, versions; call first), guide (the payload of one operation: read it once before using it), do (run "
    "one operation), batch (several in order, one call), read_joints (the pose as sliders; points/contacts/objects: the pose as raw geometry against the scene, cheaper than an image), capture_frame (an image). "
    "Operations: body: walk, run, jump (the legs procedurally), pose_joints (any joint as sliders from a neutral body "
    "with arms and legs hanging; contacts pin feet, or {seat: object} rests the hips on a chair), move_hips, move_torso, body_gesture, look_at; arms and hands: "
    "move_arm (palm_on puts the palm against an object or the other hand: a clap), close_fingers (each finger closes until it touches it), "
    "hold_object (it then follows the hand, until release), point_at, touch, grasp_object, animate_gesture, "
    "set_semantic_pose, plan_animation (hands need "
    "calibrate_rig once); manage: commit_animation, validate_animation, inspect_animation, remove_animation, "
    "cancel_preview, inspect_rig; repair_animation fixes an animation as it is (sliding feet, pops) in one call, "
    "keys you wrote yourself too. Recipe: scene -> read_joints (a T-pose arm reads upper_arm out 90) -> guide for the "
    "operations you need -> do or batch with output 'commit' -> validate_animation. To walk with the arms down, "
    "pose_joints them first (after 'hold') and start the walk then. Times are seconds, sides from the character's "
    "point of view. If the bridge is not running, ask the user to click 'Start Agent Bridge' in Blender's MotionBridge "
    "sidebar."
)
LEAN_SKIP_OPS = {"import_visemes", "animate_target"}  # planned, not available


def _operations() -> list[str]:
    root = load_schema("command")
    return [op for op in root["properties"]["operation"]["enum"] if op not in LEAN_SKIP_OPS]


def _field_line(name: str, sch: dict[str, Any], required: bool, indent: str = "") -> list[str]:
    """One payload field as a line of text (denser than the JSON schema): name (type, default, range): description."""
    bits = []
    if "enum" in sch:
        bits.append("|".join(json.dumps(v) if not isinstance(v, str) else v for v in sch["enum"]))
    elif "type" in sch:
        bits.append(sch["type"] if isinstance(sch["type"], str) else "/".join(sch["type"]))
    elif "oneOf" in sch or "anyOf" in sch:
        bits.append(" or ".join(str(x.get("type", "object")) for x in sch.get("oneOf", sch.get("anyOf", []))))
    if "default" in sch:
        bits.append(f"default {json.dumps(sch['default'])}")
    lo, hi = sch.get("minimum", sch.get("exclusiveMinimum")), sch.get("maximum", sch.get("exclusiveMaximum"))
    if lo is not None or hi is not None:
        bits.append(f"{'' if lo is None else lo}..{'' if hi is None else hi}")
    if required:
        bits.append("required")
    line = f"{indent}- {name} ({', '.join(bits)})"
    if sch.get("description"):
        line += ": " + sch["description"]
    lines = [line]
    item = sch.get("items") if isinstance(sch.get("items"), dict) else None
    sub = (item or sch).get("properties") if (item or sch).get("type") == "object" or (item or sch).get("properties") else None
    if sub and len(indent) < 4:
        req = set((item or sch).get("required", []))
        for k, v in sub.items():
            lines += _field_line(k, v, k in req, indent + "  ")
    return lines


def guide_text(operation: str, detail: bool = False) -> str:
    """What guide returns: the operation's summary and its payload, one field per line (``detail``: with each
    field's documentation; else names, types and defaults)."""
    root = load_schema("command")
    key = f"payload_{operation}"
    if key not in root["$defs"]:
        return f"{operation}: no payload (call it with payload {{}})."
    sch = _resolve(root["$defs"][key], root)
    about = next((d for _n, (op, d) in TOOLS.items() if op == operation), "")
    lines = [f"{operation}: {about or sch.get('description', '')}".strip()]
    lines.append("payload:" if detail else "payload (guide with detail=true documents every field):")
    req = set(sch.get("required", []))
    for k, v in sch.get("properties", {}).items():
        if detail:
            lines += _field_line(k, v, k in req)
        else:
            lines += [ln.split(": ", 1)[0] if ln.lstrip().startswith("- ") else ln
                      for ln in _field_line(k, v, k in req)[:1]]
    if operation in NEEDS_CHARACTER:
        lines.append("needs character_id (outside the payload).")
    return "\n".join(lines)


def build_lean_tools() -> list[dict[str, Any]]:
    """Six small tools (schema 1.19): the payload of an operation comes from guide, on demand, instead of every
    operation's full schema in every request."""
    ops = _operations()
    full = {t["name"]: t for t in build_tools()}
    step = {"type": "object", "additionalProperties": False, "required": ["operation"],
            "properties": {"operation": {"enum": ops}, "character_id": {"type": "string"},
                           "operation_id": {"type": "string"}, "payload": {"type": "object"}}}
    return [
        {"name": "motionbridge_scene", "description": "Characters in the open Blender (profile status, owned "
         "animation), versions and operations. Call first.",
         "inputSchema": {"type": "object", "additionalProperties": False, "properties": {}}},
        {"name": "motionbridge_guide", "description": "How to call one operation: what it does, every payload field "
         "with its default and range, what it refuses. Read it once before using an operation.",
         "inputSchema": {"type": "object", "additionalProperties": False, "required": ["operation"],
                         "properties": {"operation": {"enum": ops}, "detail": {"type": "boolean"}}}},
        {"name": "motionbridge_do", "description": "Run one operation (payload as guide says). Compact result; a "
         "refusal lists every problem with verified fixes. verbose=true for everything.",
         "inputSchema": {"type": "object", "additionalProperties": False, "required": ["operation"],
                         "properties": dict(step["properties"], verbose={"type": "boolean"})}},
        {"name": "motionbridge_batch", "description": "Run several operations in order in one call (e.g. pose the "
         "arms, walk, validate). Stops at the first error and says which step.",
         "inputSchema": {"type": "object", "additionalProperties": False, "required": ["steps"],
                         "properties": {"character_id": {"type": "string", "description": "Default for every step."},
                                        "steps": {"type": "array", "minItems": 1, "maxItems": 20, "items": step}}}},
        full["motionbridge_read_joints"],
        full["motionbridge_capture_frame"],
    ]


def lean_joints(response: dict[str, Any]) -> dict[str, Any]:
    """read_joints, short: values to 0.1 degree (0.001 leg for shifts), without the joint table (bones, axes, limits:
    guide pose_joints says them)."""
    data = (response.get("data") or {}).get("read_joints")
    if response.get("status") != "ok" or not isinstance(data, dict):
        return response
    keys = [{"seconds": k["seconds"], "joints": {j: {a: round(v, 3 if a.startswith("shift") else 1) for a, v in vals.items()}
                                                 for j, vals in k["joints"].items()},
             **{g: k[g] for g in ("points", "contacts", "objects") if g in k}}  # schema 1.22: raw geometry, as is
            for k in data.get("keys", [])]
    geo = {"frame": data["frame"]} if "frame" in data else {}
    return dict(response, data={"read_joints": {**geo, "keys": keys, "leg_length": data.get("leg_length"),
                                                 "legs_mode": data.get("legs_mode"),
                                                 "detail": "verbose=true adds each joint's bones, axes and limits"}})


def lean_response(response: dict[str, Any]) -> dict[str, Any]:
    """compact_response, and the layer records (a key per frame for every bone) reduced to what they are."""
    out = lean_joints(compact_response(response))
    data = out.get("data")
    if out.get("status") == "ok" and isinstance(data, dict) and isinstance(data.get("reaches"), list):
        slim = []
        for r in data["reaches"]:
            keys = r.get("keys") or []
            slim.append({k: r[k] for k in ("operation_id", "kind", "side", "object") if k in r} |
                        {"seconds": [keys[0]["seconds"], keys[-1]["seconds"]] if keys else None, "bones": len(r.get("chain", []))})
        out = dict(out, data=dict(data, reaches=slim))
    return out


def build_tools() -> list[dict[str, Any]]:
    root = load_schema("command")
    tools = []
    for name, (operation, description) in TOOLS.items():
        payload = _resolve(root["$defs"][f"payload_{operation}"], root)
        for key in ("allOf", "anyOf", "if", "then"):  # conditional rules are enforced server-side, with clear errors
            payload.pop(key, None)
        props = dict(payload.get("properties", {}))
        props["character_id"] = {"type": "string", "description": "Armature object name (see list_characters)."}
        props["operation_id"] = {"type": "string", "description": "Stable id of the result, for idempotent re-runs and edits."}
        props["dry_run"] = {"type": "boolean", "description": "Validate and report without changing the scene."}
        if operation in COMPACT:
            props["verbose"] = VERBOSE_PROP
        required = list(payload.get("required", [])) + (["character_id"] if operation in NEEDS_CHARACTER else [])
        tools.append({"name": name, "description": description,
                      "inputSchema": {"type": "object", "properties": props, "required": required,
                                      "additionalProperties": False}})
    tools.append({
        "name": "motionbridge_manage_operation",
        "description": "Inspect or remove one committed operation by operation_id (remove needs confirm=true).",
        "inputSchema": {"type": "object", "additionalProperties": False, "required": ["character_id", "action"],
                        "properties": {"character_id": {"type": "string"}, "operation_id": {"type": "string"},
                                       "action": {"enum": ["inspect", "remove"]}, "confirm": {"type": "boolean"},
                                       "dry_run": {"type": "boolean"}}},
    })
    tools.append({
        "name": "motionbridge_capture_frame",
        "description": ("Render a small image of one hand, to check a pose visually. Returns the image. With plan_id + "
                        "seconds it shows that uncommitted plan at that time in one call (preview, render, restore); "
                        "without plan_id it renders the scene at frame/seconds (committed animation)."),
        "inputSchema": {"type": "object", "additionalProperties": False, "required": ["character_id"],
                        "properties": {"character_id": {"type": "string"},
                                       "plan_id": {"type": "string", "description": "Uncommitted plan to show (needs seconds)."},
                                       "seconds": {"type": "number", "minimum": 0},
                                       "frame": {"type": "integer"}, "side": {"enum": ["left", "right"]},
                                       "view": {"enum": ["palm", "back", "thumb_side", "front"]},
                                       "size": {"type": "integer", "minimum": 64, "maximum": 1024}}},
    })
    tools.append({
        "name": "motionbridge_execute",
        "description": "Send raw MotionBridge v1 command(s) (see docs/api_v1.md). Use the typed tools when possible.",
        "inputSchema": {"type": "object", "additionalProperties": False,
                        "properties": {"command": {"type": "object"}, "commands": {"type": "array", "items": {"type": "object"}}}},
    })
    tools.append({
        "name": "motionbridge_status",
        "description": "Is Blender's Agent Bridge running? Shows port, request count and the last requests.",
        "inputSchema": {"type": "object", "additionalProperties": False, "properties": {}},
    })
    return tools


class Server:
    def __init__(self, profile: str | None = None) -> None:
        self.ids = itertools.count(1)
        # schema 1.19: "lean" (default) exposes six small tools; "full" one typed tool per operation (the old way)
        self.profile = (profile or os.environ.get("MOTIONBRIDGE_TOOLS") or "lean").lower()
        self.tools = build_lean_tools() if self.profile == "lean" else build_tools()
        self.names = {t["name"] for t in self.tools}
        self.instructions = LEAN_INSTRUCTIONS if self.profile == "lean" else INSTRUCTIONS

    # -- bridge ----------------------------------------------------------------------------------
    def _bridge(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        info = read_connection_file()
        if info is None:
            raise MBError("BLENDER_CONTEXT_UNAVAILABLE",
                          "Blender's Agent Bridge is not running. Ask the user to open the MotionBridge sidebar in "
                          "Blender and click 'Start Agent Bridge'.", {"connection_file": str(default_connection_file())},
                          retryable=True)
        try:
            with BridgeClient(info) as client:
                reply = client.call(method, params)
        except OSError as exc:
            raise MBError("BLENDER_CONTEXT_UNAVAILABLE", f"Could not reach the Agent Bridge ({exc}). Is Blender still open?",
                          {"port": info.get("port")}, retryable=True) from exc
        if not reply.get("ok"):
            err = reply.get("error", {})
            bridge_code = str(err.get("code"))
            if bridge_code in ERROR_CODES:  # e.g. INVALID_PARAMETER raised by a capture in Blender
                code = bridge_code
            elif bridge_code in ("UNAUTHORIZED", "BRIDGE_STOPPED", "BUSY"):
                code = "BLENDER_CONTEXT_UNAVAILABLE"
            else:
                code = "INTERNAL_ERROR"
            raise MBError(code, f"Bridge: {bridge_code}: {err.get('message')}", {"bridge_error": err},
                          retryable=bridge_code in ("BUSY", "TIMEOUT", "BRIDGE_STOPPED"))
        return reply["result"]

    def _command(self, operation: str, args: dict[str, Any]) -> dict[str, Any]:
        payload = {k: v for k, v in args.items() if k not in ENVELOPE and k != "verbose"}
        if operation == "inspect_rig":
            payload.setdefault("include_matrices", False)
        command: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "command_id": f"mcp-{next(self.ids):05d}",
                                   "operation": operation, "payload": payload}
        for key in ENVELOPE:
            if key in args:
                command[key] = args[key]
        validate_command(command)  # fail fast with the same errors the engine would give
        return self._bridge("execute", {"command": command})

    def _run_step(self, st: dict[str, Any], default_character: str | None) -> dict[str, Any]:
        """One operation for do / batch: payload plus the envelope (character_id, operation_id)."""
        operation = str(st.get("operation"))
        args = dict(st.get("payload") or {})
        cid = st.get("character_id") or default_character
        if cid:
            args["character_id"] = cid
        if st.get("operation_id"):
            args["operation_id"] = st["operation_id"]
        return self._command(operation, args)

    def _scene(self) -> dict[str, Any]:
        """Bridge status, characters and versions in one answer (lean: instead of three calls)."""
        caps = self._command("get_capabilities", {})
        chars = self._command("list_characters", {})
        keep = ("character_id", "bones", "profile_status", "profile_source", "owned_operations", "has_animation",
                "hands", "calibrated_sides")
        characters = [{k: c[k] for k in keep if k in c} or {"character_id": c.get("character_id")}
                      for c in (chars.get("data") or {}).get("characters", [])]
        cd = caps.get("data") or {}
        for c in characters:  # the pose as sliders at the start and the size of the body: no inspect_rig needed
            try:
                rj = lean_joints(self._command("read_joints", {"character_id": c["character_id"], "times": [0.0]}))
            except MBError:
                continue
            d = (rj.get("data") or {}).get("read_joints") or {}
            if rj.get("status") == "ok" and d.get("keys"):
                c["leg_length"] = d.get("leg_length")
                c["legs_mode"] = d.get("legs_mode")
                c["pose_at_0"] = {j: {a: v for a, v in vals.items() if abs(v) >= 1.0 or (a.startswith("shift") and abs(v) >= 0.01)}
                                  for j, vals in d["keys"][0]["joints"].items()}
                c["pose_at_0"] = {j: v for j, v in c["pose_at_0"].items() if v} or "neutral"
        return {"status": "ok", "plugin_version": cd.get("plugin_version"), "schema_version": cd.get("schema_version"),
                "operations": _operations(), "characters": characters,
                "units": "walk distance is in the same units as leg_length (the armature's); step_length, lift, crouch and "
                         "pose_joints shifts are in legs",
                "next": "guide(operation) before using an operation; do/batch with output 'commit'"}

    # -- tools -----------------------------------------------------------------------------------
    def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name not in self.names:
            return _text({"error": f"Unknown tool {name}"}, True)
        try:
            if name in TOOLS:
                operation = TOOLS[name][0]
                response = self._command(operation, args)
                if operation in COMPACT and not args.get("verbose"):
                    response = compact_response(response)
                if operation == "read_joints" and self.profile == "lean" and not args.get("verbose"):
                    response = lean_joints(response)
                return _text(response, response.get("status") != "ok")
            if name == "motionbridge_manage_operation":
                operation = "inspect_animation" if args.get("action") == "inspect" else "remove_animation"
                payload = {} if operation == "inspect_animation" else {"confirm": bool(args.get("confirm"))}
                if operation == "remove_animation" and not payload["confirm"]:
                    return _text({"error": "remove needs confirm=true"}, True)
                cmd_args = {k: args[k] for k in ENVELOPE if k in args}
                response = self._command(operation, {**cmd_args, **payload})
                return _text(response, response.get("status") != "ok")
            if name == "motionbridge_capture_frame":
                result = self._bridge("capture", args)
                return _image(result)
            if name == "motionbridge_execute":
                if "commands" in args:
                    result = self._bridge("execute_batch", {"commands": args["commands"]})
                    return _text(result, any(r.get("status") != "ok" for r in result))
                result = self._bridge("execute", {"command": args.get("command")})
                return _text(result, result.get("status") != "ok")
            if name == "motionbridge_status":
                return _text(self._bridge("status", {}), False)
            if name == "motionbridge_scene":
                return _text(self._scene(), False)
            if name == "motionbridge_guide":
                return {"content": [{"type": "text", "text": guide_text(str(args.get("operation")),
                                                                     bool(args.get("detail")))}], "isError": False}
            if name == "motionbridge_do":
                response = self._run_step(args, args.get("character_id"))
                if not args.get("verbose"):
                    response = lean_response(response)
                return _text(response, response.get("status") != "ok")
            if name == "motionbridge_batch":
                results = []
                for i, st in enumerate(args.get("steps") or []):
                    try:
                        response = lean_response(self._run_step(st, args.get("character_id")))
                    except MBError as err:
                        response = {"status": "error", "error": err.to_dict()}
                    results.append({"step": i, "operation": st.get("operation"), **response})
                    if response.get("status") != "ok":
                        return _text({"status": "error", "failed_step": i, "steps": results}, True)
                return _text({"status": "ok", "steps": results}, False)
        except MBError as err:
            return _text({"status": "error", "error": err.to_dict()}, True)
        return _text({"error": "unhandled"}, True)

    # -- JSON-RPC --------------------------------------------------------------------------------
    def handle(self, message: dict[str, Any]) -> dict[str, Any] | None:
        method, mid = message.get("method"), message.get("id")
        if mid is None:  # notification
            return None
        params = message.get("params") or {}
        if method == "initialize":
            requested = params.get("protocolVersion")
            version = requested if requested in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
            result = {"protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "motionbridge", "version": PLUGIN_VERSION}, "instructions": self.instructions}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": self.tools}
        elif method == "tools/call":
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                return _rpc_error(mid, -32602, "arguments must be an object")
            result = self.call_tool(str(params.get("name")), args)
        else:
            return _rpc_error(mid, -32601, f"Method not found: {method}")
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def serve(self, stdin=sys.stdin, stdout=sys.stdout) -> None:
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                reply = _rpc_error(None, -32700, "Parse error")
            else:
                reply = self.handle(message) if isinstance(message, dict) else _rpc_error(None, -32600, "Invalid request")
            if reply is not None:
                stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
                stdout.flush()


def _compact_clip(clip: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {k: clip[k] for k in ("operation_id", "gesture", "kind", "side", "start_seconds",
                                                "end_seconds", "target") if clip.get(k) is not None}
    if out.get("gesture"):
        out.pop("kind", None)
    beat = (clip.get("params") or {}).get("beat")
    if beat is not None:
        out["beat"] = beat
    spread = {f: v for f, v in (clip.get("spread") or {}).items() if v}
    if spread:
        out["spread"] = spread
    for key in ("opposition", "relax"):
        if clip.get(key):
            out[key] = clip[key]
    frames = clip.get("frames") or {}
    if "start_frame" in frames:
        out["frames"] = [frames["start_frame"], frames["end_frame"]]
    return out


def compact_response(response: dict[str, Any]) -> dict[str, Any]:
    """Drop what an agent rarely needs (channel lists, hashes, per-finger windows) from clip-heavy responses.

    Ids, times, frames, curl targets, conflicts, cost and every warning/error are kept.
    """
    data = response.get("data")
    if response.get("status") != "ok" or not isinstance(data, dict) or not isinstance(data.get("clips"), list):
        return response
    out = dict(response, data=dict(data, clips=[_compact_clip(c) for c in data["clips"]]))
    out["data"]["detail"] = "compact; call again with verbose=true for channels, easing and hashes"
    out["artifacts"] = [dict(a, operation_ids=sorted(set(a["operation_ids"]))) if isinstance(a.get("operation_ids"), list)
                        else a for a in response.get("artifacts", [])]
    return out


def _text(data: Any, is_error: bool) -> dict[str, Any]:
    text = json.dumps(data, ensure_ascii=False)
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + f'... [truncated {len(text) - MAX_TEXT} chars; ask for less, e.g. include_bones false]'
    return {"content": [{"type": "text", "text": text}], "isError": bool(is_error)}


def _image(result: dict[str, Any]) -> dict[str, Any]:
    path = Path(result["path"])
    captures = (Path.home() / ".motionbridge" / "captures").resolve()
    if path.resolve().parent != captures or not path.is_file() or path.stat().st_size > MAX_IMAGE_BYTES:
        return _text({"error": "capture file not available", "result": result}, True)
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return {"content": [{"type": "image", "data": data, "mimeType": "image/png"},
                        {"type": "text", "text": json.dumps(result)}], "isError": False}


def _rpc_error(mid: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def main() -> None:
    sys.stdin.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    if os.environ.get("MOTIONBRIDGE_MCP_LOG"):
        sys.stderr.write(f"motionbridge MCP {PLUGIN_VERSION}, bridge file {default_connection_file()}\n")
    Server().serve()


if __name__ == "__main__":
    main()
