"""Finger detection, geometric flex-axis calibration and rig fingerprints.

Nothing here touches ``bpy``: the input is a :class:`~motionbridge_core.models.RigData`
snapshot read by the adapter. Detection proposes a map with a confidence level and the
reasons behind it; calibration infers each joint's flex axis/sign from rest geometry.

Geometric convention used for calibration (derived from hand chirality, valid for any
arm pose): with ``forward`` = mean finger direction and ``across`` = index base -> pinky
base, the palm normal is ``s * cross(forward, across)`` with ``s = +1`` for the right hand
and ``-1`` for the left hand. A joint flexes about ``cross(bone_dir, palm_normal_perp)``,
which moves the fingertip toward the palm.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from . import mathutil as mu
from .anatomy import (
    DEFAULT_SPREAD_LIMITS,
    OPPOSITION_MAX_SWING_RAD,
    OPPOSITION_MAX_TWIST_RAD,
    OPPOSITION_TARGET_WEIGHTS,
    base_joint_index,
    default_relax,
)
from .models import FINGERS, LONG_FINGERS, SIDES, BoneInfo, RigData
from .version import ENGINE_VERSION, FINGERPRINT_SCHEMA, PROFILE_SCHEMA_VERSION

CALIBRATION_METHOD = "geometric_palm_chirality_v2"

CONFIDENCE_ORDER = {"low": 0, "medium": 1, "high": 2}

# Conservative default flexion ranges (radians) per joint, editable per rig profile.
# They are parameters, not anatomical truths (plan section 8.1).
DEFAULT_LIMITS: dict[str, list[tuple[float, float]]] = {
    "thumb": [(0.0, 0.55), (0.0, 0.85), (0.0, 1.10)],
    "index": [(0.0, 1.45), (0.0, 1.70), (0.0, 1.20)],
    "middle": [(0.0, 1.45), (0.0, 1.70), (0.0, 1.20)],
    "ring": [(0.0, 1.45), (0.0, 1.70), (0.0, 1.20)],
    "pinky": [(0.0, 1.45), (0.0, 1.70), (0.0, 1.20)],
}
METACARPAL_LIMIT = (0.0, 0.20)
AXIS_SNAP_DEGREES = 20.0

_FINGER_TOKENS: dict[str, frozenset[str]] = {
    "thumb": frozenset({"thumb", "pollex", "thumbfinger"}),
    "index": frozenset({"index", "pointer", "forefinger", "indexfinger"}),
    "middle": frozenset({"middle", "middlefinger"}),
    "ring": frozenset({"ring", "ringfinger", "annular"}),
    "pinky": frozenset({"pinky", "pinkie", "little", "littlefinger"}),
}
_LEFT_TOKENS = frozenset({"l", "left", "lft"})
_RIGHT_TOKENS = frozenset({"r", "right", "rgt"})
_ROLE_TOKENS = {"def": "deform", "org": "original", "mch": "mechanism", "ctrl": "control", "ctl": "control"}
_ROLE_RANK = {None: 3, "control": 3, "deform": 2, "original": 1, "mechanism": 0}
_HAND_TOKENS = frozenset({"hand", "wrist", "palm"})


def tokenize(name: str) -> list[str]:
    """Split a bone name into lowercase tokens (camelCase, digits and separators aware)."""
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    text = re.sub(r"(?<=[A-Za-z])(?=[0-9])", "_", text)
    text = re.sub(r"(?<=[0-9])(?=[A-Za-z])", "_", text)
    return [tok for tok in re.split(r"[^A-Za-z0-9]+", text.lower()) if tok]


_SEGMENT_WORDS = {"metacarpal": 0, "proximal": 1, "intermediate": 2, "distal": 3}
"""Anatomical segment names (VRM / Unity Humanoid: index_proximal, thumbMetacarpal...)."""


@dataclass(frozen=True)
class ParsedName:
    side: str | None
    finger: str | None
    segment: int | None
    role: str | None
    tokens: tuple[str, ...]
    segment_from_word: bool = False


def parse_bone_name(name: str) -> ParsedName:
    tokens = tokenize(name)
    has_left = any(t in _LEFT_TOKENS for t in tokens)
    has_right = any(t in _RIGHT_TOKENS for t in tokens)
    side = "left" if has_left and not has_right else "right" if has_right and not has_left else None
    finger = None
    finger_pos = -1
    for pos, tok in enumerate(tokens):
        for key, words in _FINGER_TOKENS.items():
            if tok in words:
                finger, finger_pos = key, pos
                break
        if finger:
            break
    segment = None
    from_word = False
    if finger_pos >= 0:
        for tok in tokens[finger_pos + 1:]:
            if tok.isdigit():
                segment = int(tok)
                break
            if tok in _SEGMENT_WORDS:
                segment, from_word = _SEGMENT_WORDS[tok], True
                break
    role = _ROLE_TOKENS.get(tokens[0]) if tokens else None
    return ParsedName(side, finger, segment, role, tuple(tokens), from_word)


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------

@dataclass
class ChainCandidate:
    side: str | None
    finger: str
    role: str | None
    bones: list[str]
    side_source: str
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)
    confidence: str = "high"


def _min_conf(a: str, b: str) -> str:
    return a if CONFIDENCE_ORDER[a] <= CONFIDENCE_ORDER[b] else b


_ROTATION_OVERRIDING = frozenset({
    "COPY_ROTATION", "COPY_TRANSFORMS", "CHILD_OF", "DAMPED_TRACK", "TRACK_TO", "LOCKED_TRACK", "STRETCH_TO",
    "IK", "SPLINE_IK", "ARMATURE", "TRANSFORM", "ACTION", "FOLLOW_PATH", "PIVOT", "SHRINKWRAP", "CLAMP_TO",
})
"""Constraint types that replace or rewrite a bone's rotation, so direct keys would be overridden.
Limit constraints, COPY_LOCATION/COPY_SCALE and similar leave rotation keys effective."""


def _overridden(bone: BoneInfo) -> list[str]:
    reasons = [c for c in bone.constraints if c in _ROTATION_OVERRIDING]
    reasons += [f"driver on {p}" for p in bone.driven if p.startswith("rotation")]
    return reasons


def _chains_from_group(rig: RigData, names: Sequence[str]) -> list[list[str]]:
    """Chains inside one name group, linking each bone to its nearest ancestor of the same group.

    Control rigs put helper bones between the controls (Rigify: f_index.01.L ->
    MCH-f_index.02_drv.L -> f_index.02.L), so direct parenting is not required."""
    members = set(names)

    def group_parent(name: str) -> str | None:
        for ancestor in rig.ancestors(name):
            if ancestor in members:
                return ancestor
        return None

    parent_of = {n: group_parent(n) for n in names}
    children: dict[str, list[str]] = {}
    for name, parent in parent_of.items():
        if parent is not None:
            children.setdefault(parent, []).append(name)
    chains: list[list[str]] = []

    def walk(current: str, path: list[str]) -> None:
        kids = sorted(children.get(current, []))
        if not kids:
            chains.append(path)
            return
        for kid in kids:
            walk(kid, path + [kid])

    for root in sorted((n for n, p in parent_of.items() if p is None), key=lambda n: (rig.depth(n), n)):
        walk(root, [root])
    return chains


def _score_chain(rig: RigData, cand: ChainCandidate, parsed: dict[str, ParsedName]) -> None:
    reasons = cand.reasons
    conf = "high"
    bones = list(cand.bones)

    # Drop trailing non-deforming leaf "tip" bones beyond 3 joints (e.g. Mixamo *4 bones).
    while len(bones) > 3:
        last = rig.bone(bones[-1])
        if last is not None and not last.children and not last.use_deform:
            bones.pop()
            reasons.append(f"tip bone '{last.name}' excluded (non-deforming leaf)")
        else:
            break
    cand.bones = bones
    n = len(bones)
    score = 10.0 * _ROLE_RANK.get(cand.role, 1)
    if cand.finger == "thumb":
        if n in (2, 3):
            score += 6
        elif n == 4:
            score += 3
            conf = _min_conf(conf, "medium")
            reasons.append("thumb chain has 4 joints; first one treated as metacarpal")
        else:
            conf = "low"
            reasons.append(f"thumb chain has {n} joint(s); 2-3 expected")
    else:
        if n == 3:
            score += 6
        elif n == 4:
            score += 3
            conf = _min_conf(conf, "medium")
            reasons.append("chain has 4 joints; first one treated as metacarpal")
        elif n == 2:
            score += 2
            conf = _min_conf(conf, "medium")
            reasons.append("chain without third phalanx")
        else:
            conf = "low"
            reasons.append(f"chain has {n} joint(s); 2-4 expected")

    segs = [parsed[b].segment for b in bones]
    words = all(parsed[b].segment_from_word for b in bones)
    if all(s is not None for s in segs):
        # Numbers must be consecutive (a gap means a missing bone); anatomical words only increasing
        # (VRM 1.0 thumbs go metacarpal -> proximal -> distal).
        step_ok = (lambda a, b: b > a) if words else (lambda a, b: b == a + 1)
        if all(step_ok(segs[i], segs[i + 1]) for i in range(len(segs) - 1)):  # type: ignore[arg-type]
            score += 2
        else:
            conf = _min_conf(conf, "medium")
            reasons.append(f"segment numbers not consecutive: {segs}")
    else:
        conf = _min_conf(conf, "medium")
        reasons.append("segment numbers missing in bone names; order taken from hierarchy")

    overridden = {b: _overridden(rig.bone(b)) for b in bones}  # type: ignore[arg-type]
    overridden = {b: why for b, why in overridden.items() if why}
    if overridden:
        score -= 8
        conf = "low"
        detail = "; ".join(f"{b}: {', '.join(why)}" for b, why in overridden.items())
        reasons.append(f"bones driven by constraints or drivers ({detail}); direct keys would be overridden")
    infos = [rig.bone(b) for b in bones]
    if all(info.custom_shape for info in infos):  # type: ignore[union-attr]
        score += 3
        reasons.append("animator controls (custom shapes)")
    if not all(info.visible for info in infos):  # type: ignore[union-attr]
        score -= 1
        reasons.append("some bones are hidden")
    if cand.side_source == "position":
        conf = _min_conf(conf, "medium")
        reasons.append("side inferred from position (no side token in names)")
    elif cand.side_source == "ambiguous":
        conf = "low"
        reasons.append("side ambiguous")
    if cand.role in ("original", "mechanism"):
        conf = _min_conf(conf, "medium")
        reasons.append(f"chain uses {cand.role} bones (prefix); prefer control bones when available")

    cand.score = score
    cand.confidence = conf


def _side_from_position(rig: RigData, bones: Sequence[str]) -> tuple[str | None, str]:
    head = rig.bone(bones[0]).head  # type: ignore[union-attr]
    if head[0] > 1e-4:
        return "left", "position"
    if head[0] < -1e-4:
        return "right", "position"
    return None, "ambiguous"


def lowest_common_ancestor(rig: RigData, names: Sequence[str]) -> str | None:
    if not names:
        return None
    paths = [rig.ancestors(n) for n in names]
    common = set(paths[0])
    for p in paths[1:]:
        common &= set(p)
    if not common:
        return None
    for anc in paths[0]:
        if anc in common:
            return anc
    return None


def detect_fingers(rig: RigData, sides: Iterable[str] = SIDES) -> dict[str, Any]:
    """Propose a finger map with confidence and reasons. Pure read; no side effects."""
    wanted = tuple(sides)
    parsed = {b.name: parse_bone_name(b.name) for b in rig.bones}
    groups: dict[tuple[str | None, str, str | None], list[str]] = {}
    for bone in rig.bones:
        p = parsed[bone.name]
        if p.finger is None:
            continue
        groups.setdefault((p.side, p.finger, p.role), []).append(bone.name)

    candidates: list[ChainCandidate] = []
    for (side, finger, role), names in sorted(groups.items(), key=lambda kv: (str(kv[0][0]), kv[0][1], str(kv[0][2]))):
        for chain in _chains_from_group(rig, names):
            if side is None:
                resolved, source = _side_from_position(rig, chain)
            else:
                resolved, source = side, "name"
            cand = ChainCandidate(resolved, finger, role, chain, source)
            _score_chain(rig, cand, parsed)
            candidates.append(cand)

    result: dict[str, Any] = {"sides": {}, "warnings": []}
    used: set[str] = set()
    for side in wanted:
        side_out: dict[str, Any] = {"fingers": {}, "missing": []}
        for finger in FINGERS:
            pool = [c for c in candidates if c.side == side and c.finger == finger and len(c.bones) >= 1]
            if not pool:
                side_out["missing"].append(finger)
                continue
            pool.sort(key=lambda c: (-c.score, c.bones[0]))
            best = pool[0]
            reasons = list(best.reasons)
            confidence = best.confidence
            rivals = [c for c in pool[1:] if abs(c.score - best.score) < 1e-9]
            if rivals:
                confidence = "low"
                reasons.append(f"ambiguous: {len(rivals) + 1} equally scored candidate chains")
            if len(best.bones) < 2:
                side_out["missing"].append(finger)
                continue
            used.update(best.bones)
            side_out["fingers"][finger] = {
                "joints": list(best.bones),
                "confidence": confidence,
                "reasons": reasons,
                "side_source": best.side_source,
                "role": best.role,
                "candidates": len(pool),
            }
        firsts = [f["joints"][0] for f in side_out["fingers"].values()]
        hand = lowest_common_ancestor(rig, firsts) if firsts else None
        hand_reasons: list[str] = []
        hand_conf = "high"
        if hand is None:
            hand_conf = "low"
            if firsts:
                hand_reasons.append("no common ancestor for the finger chains")
        elif not (set(tokenize(hand)) & _HAND_TOKENS):
            hand_conf = "medium"
            hand_reasons.append(f"common ancestor '{hand}' is not named like a hand/wrist")
        side_out["hand_bone"] = hand
        side_out["hand_confidence"] = hand_conf
        side_out["hand_reasons"] = hand_reasons
        result["sides"][side] = side_out
    leftovers = sorted(b for b in parsed if parsed[b].finger and b not in used)
    result["unassigned_finger_bones"] = leftovers
    return result


# ---------------------------------------------------------------------------
# Calibration
# ---------------------------------------------------------------------------

@dataclass
class JointCalibration:
    axis_local: mu.Vec3
    sign: int
    deviation_deg: float
    confidence: str
    reasons: list[str]


def _base(rig: RigData, joints: Sequence[str]) -> mu.Vec3:
    return rig.bone(joints[0]).head  # type: ignore[union-attr]


def palm_frame(rig: RigData, side: str, fingers: dict[str, Sequence[str]]) -> tuple[mu.Vec3, mu.Vec3, mu.Vec3] | None:
    """Return (forward, across_unit index->pinky, palm_normal) in armature space, or None."""
    longs = [f for f in LONG_FINGERS if f in fingers]
    if len(longs) < 2:
        return None
    first, last = longs[0], longs[-1]
    across = mu.sub(_base(rig, fingers[last]), _base(rig, fingers[first]))
    dirs = [rig.bone(fingers[f][0]).direction for f in longs]  # type: ignore[union-attr]
    forward = mu.normalize_or(mu.mean(dirs), (0.0, 0.0, 0.0))
    if mu.length(forward) < 0.5:
        return None
    across_perp = mu.reject(across, forward)
    if mu.length(across_perp) < 1e-6:
        return None
    across_unit = mu.normalize(across_perp)
    s = 1.0 if side == "right" else -1.0
    normal = mu.scale(mu.normalize(mu.cross(forward, across_unit)), s)
    return forward, across_unit, normal


def calibrate_joint(bone: BoneInfo, target_dir: mu.Vec3) -> JointCalibration:
    """Infer the local flex axis/sign that moves the bone tip toward ``target_dir``."""
    reasons: list[str] = []
    conf = "high"
    d = bone.direction
    n_perp = mu.reject(target_dir, d)
    if mu.length(n_perp) < 0.2:
        conf = "low"
        reasons.append(f"'{bone.name}' is nearly parallel to the flex direction; axis is unreliable")
    n_perp = mu.normalize_or(n_perp, mu.normalize_or(mu.reject((0.0, 0.0, -1.0), d), (1.0, 0.0, 0.0)))
    axis_arm = mu.normalize(mu.cross(d, n_perp))
    rest = mu.mat3_orthonormalize(bone.rest_rotation)
    local = mu.mat3_mul_vec(mu.mat3_transpose(rest), axis_arm)
    candidates = [(abs(local[0]), 0), (abs(local[2]), 2)]
    candidates.sort(reverse=True)
    comp = candidates[0][1]
    snapped = [0.0, 0.0, 0.0]
    snapped[comp] = 1.0
    sign = 1 if local[comp] >= 0.0 else -1
    deviation = math.degrees(mu.angle_between(local, mu.scale(tuple(snapped), sign)))  # type: ignore[arg-type]
    if deviation <= AXIS_SNAP_DEGREES:
        axis = (snapped[0], snapped[1], snapped[2])
    else:
        axis = mu.normalize((local[0], 0.0, local[2]))
        sign = 1
        conf = _min_conf(conf, "medium")
        reasons.append(f"'{bone.name}' flex axis is {deviation:.1f} deg away from local X/Z; using exact axis")
    return JointCalibration(axis, sign, deviation, conf, reasons)


def default_limits(finger: str, n_joints: int) -> list[tuple[float, float]]:
    base = DEFAULT_LIMITS[finger]
    if n_joints == 4:
        return [METACARPAL_LIMIT] + list(base)
    return list(base[:n_joints])


def calibrate_side(
    rig: RigData,
    side: str,
    fingers: dict[str, Sequence[str]],
) -> tuple[dict[str, list[JointCalibration]], mu.Vec3 | None, list[str]]:
    """Calibrate all mapped fingers of one side. Returns (per-finger joints, palm normal, notes)."""
    notes: list[str] = []
    frame = palm_frame(rig, side, fingers)
    out: dict[str, list[JointCalibration]] = {}
    if frame is None:
        notes.append(f"{side}: palm orientation unknown (needs at least two long fingers); axes need manual review")
        for finger, joints in fingers.items():
            out[finger] = [
                JointCalibration((1.0, 0.0, 0.0), 1, 0.0, "low", ["palm orientation unknown; default axis X"])
                for _ in joints
            ]
        return out, None, notes
    _forward, across, normal = frame
    for finger, joints in fingers.items():
        if finger == "thumb":
            target = mu.normalize(mu.add(normal, across))
        else:
            target = normal
        cals = []
        for name in joints:
            cal = calibrate_joint(rig.bone(name), target)  # type: ignore[arg-type]
            if finger == "thumb":
                cal.confidence = _min_conf(cal.confidence, "medium")
                cal.reasons.append("thumb flex direction estimated heuristically (toward palm and pinky side)")
            cals.append(cal)
        out[finger] = cals
    return out, normal, notes


# ---------------------------------------------------------------------------
# Spread (sideways at the knuckle) and thumb opposition -- profile 1.1
# ---------------------------------------------------------------------------

@dataclass
class SpreadCalibration:
    joint_index: int
    axis_local: mu.Vec3
    sign: int
    limits: tuple[float, float]
    deviation_deg: float
    confidence: str
    reasons: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "joint_index": self.joint_index,
            "axis_local": mu.round_seq(self.axis_local, 6),
            "sign": self.sign,
            "limits_rad": [round(self.limits[0], 6), round(self.limits[1], 6)],
            "axis_deviation_deg": round(self.deviation_deg, 3),
            "confidence": self.confidence,
            "reasons": list(self.reasons),
        }


@dataclass
class OppositionCalibration:
    joint_index: int
    rotation_local: mu.Quat
    swing_rad: float
    twist_rad: float
    confidence: str
    reasons: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "joint_index": self.joint_index,
            "rotation_local": mu.round_seq(self.rotation_local, 7),
            "swing_rad": round(self.swing_rad, 6),
            "twist_rad": round(self.twist_rad, 6),
            "confidence": self.confidence,
            "reasons": list(self.reasons),
        }


def _away_direction(finger: str, across: mu.Vec3) -> mu.Vec3:
    """Positive spread in the palm plane: away from the middle finger (the middle finger itself:
    toward the index; the thumb: away from the index)."""
    return across if finger in ("ring", "pinky") else mu.scale(across, -1.0)


def _local_axis(bone: BoneInfo, axis_arm: mu.Vec3) -> tuple[mu.Vec3, int, float, bool]:
    """Armature-space axis -> (unit local axis snapped to X/Z when close, sign, deviation_deg, snapped)."""
    rest = mu.mat3_orthonormalize(bone.rest_rotation)
    local = mu.mat3_mul_vec(mu.mat3_transpose(rest), axis_arm)
    comp = 0 if abs(local[0]) >= abs(local[2]) else 2
    snapped = [0.0, 0.0, 0.0]
    snapped[comp] = 1.0
    sign = 1 if local[comp] >= 0.0 else -1
    deviation = math.degrees(mu.angle_between(local, mu.scale((snapped[0], snapped[1], snapped[2]), sign)))
    if deviation <= AXIS_SNAP_DEGREES:
        return (snapped[0], snapped[1], snapped[2]), sign, deviation, True
    return mu.normalize((local[0], 0.0, local[2])), 1, deviation, False


def calibrate_spread(rig: RigData, finger: str, joints: Sequence[str],
                     frame: tuple[mu.Vec3, mu.Vec3, mu.Vec3]) -> SpreadCalibration:
    """Sideways axis of the finger's base joint: the palm normal, seen from the bone.

    The sign is chosen geometrically so that a positive angle moves the fingertip away from the
    middle finger, whatever the bone roll or the arm pose."""
    _forward, across, normal = frame
    index = base_joint_index(finger, len(joints))
    bone = rig.bone(joints[index])
    assert bone is not None
    reasons: list[str] = []
    conf = "high"
    d = bone.direction
    n_perp = mu.reject(normal, d)
    if mu.length(n_perp) < 0.2:
        conf = "low"
        reasons.append(f"'{bone.name}' is nearly parallel to the palm normal; spread axis is unreliable")
    n_perp = mu.normalize_or(n_perp, mu.normalize_or(mu.cross(d, across), (0.0, 0.0, 1.0)))
    axis, sign, deviation, snapped = _local_axis(bone, n_perp)
    if not snapped:
        conf = _min_conf(conf, "medium")
        reasons.append(f"'{bone.name}' spread axis is {deviation:.1f} deg away from local X/Z; using exact axis")
    rest = mu.mat3_orthonormalize(bone.rest_rotation)
    axis_arm = mu.mat3_mul_vec(rest, mu.scale(axis, sign))
    motion = mu.normalize_or(mu.cross(axis_arm, d), (0.0, 0.0, 0.0))
    lateral = mu.dot(motion, _away_direction(finger, across))
    if abs(lateral) < 0.3:
        conf = "low"
        reasons.append(f"'{bone.name}' spread axis barely moves the finger sideways (|cos| = {abs(lateral):.2f})")
    if lateral < 0.0:
        sign = -sign
    if finger == "thumb":
        conf = _min_conf(conf, "medium")
        reasons.append("thumb spread (radial abduction) estimated from the palm plane")
    return SpreadCalibration(index, axis, sign, DEFAULT_SPREAD_LIMITS[finger], deviation, conf, reasons)


def _signed_angle(a: mu.Vec3, b: mu.Vec3, axis: mu.Vec3) -> float:
    return math.atan2(mu.dot(axis, mu.cross(a, b)), mu.dot(a, b))


def _chain_length(rig: RigData, joints: Sequence[str]) -> float:
    return sum(rig.bone(name).length for name in joints)  # type: ignore[union-attr]


def calibrate_opposition(
    rig: RigData,
    fingers: dict[str, Sequence[str]],
    frame: tuple[mu.Vec3, mu.Vec3, mu.Vec3],
    thumb_flex: Sequence[tuple[mu.Vec3, int]],
) -> OppositionCalibration | None:
    """Full-opposition rotation of the thumb base bone, from rest geometry.

    1. swing the bone toward ``normalize(normal + 0.6 across + 0.25 forward)`` (in front of the
       palm, toward the little finger), at most ``OPPOSITION_MAX_SWING_RAD``;
    2. twist it about its new direction so that the thumb pad (the side the next thumb joint
       flexes toward) faces the spot a half-curled index fingertip reaches.
    ``thumb_flex`` holds the (axis_local, sign) of each thumb joint, used to locate the pad."""
    joints = fingers.get("thumb")
    if not joints:
        return None
    forward, across, normal = frame
    reasons = ["thumb opposition estimated geometrically: swing toward the palm, twist the pad toward the index"]
    conf = "medium"
    meta = rig.bone(joints[0])
    assert meta is not None
    d = meta.direction
    w = OPPOSITION_TARGET_WEIGHTS
    target = mu.normalize(mu.add(mu.add(mu.scale(normal, w[0]), mu.scale(across, w[1])), mu.scale(forward, w[2])))
    axis = mu.cross(d, target)
    if mu.length(axis) < 1e-6:
        swing, axis = 0.0, mu.normalize_or(mu.reject(normal, d), (0.0, 0.0, 1.0))
    else:
        axis = mu.normalize(axis)
        swing = min(mu.angle_between(d, target), OPPOSITION_MAX_SWING_RAD)
    s_rot = mu.q_from_axis_angle(axis, swing)
    d2 = mu.q_rotate(s_rot, d)

    pad_index = 1 if len(joints) > 1 else 0
    pad_bone = rig.bone(joints[pad_index])
    assert pad_bone is not None
    flex_axis, flex_sign = thumb_flex[pad_index]
    flex_arm = mu.mat3_mul_vec(mu.mat3_orthonormalize(pad_bone.rest_rotation), mu.scale(flex_axis, flex_sign))
    pad = mu.normalize_or(mu.cross(flex_arm, pad_bone.direction), normal)
    pad2 = mu.q_rotate(s_rot, pad)

    if "index" in fingers:
        idx = list(fingers["index"])
        b = base_joint_index("index", len(idx))
        base = rig.bone(idx[b]).head  # type: ignore[union-attr]
        length = _chain_length(rig, idx[b:])
    else:
        longs = [f for f in LONG_FINGERS if f in fingers]
        base = mu.mean([rig.bone(fingers[f][0]).head for f in longs]) if longs else meta.tail  # type: ignore[union-attr]
        length = _chain_length(rig, joints)
    meet = mu.add(mu.add(base, mu.scale(forward, 0.6 * length)), mu.scale(normal, 0.4 * length))
    tip2 = mu.add(meta.head, mu.scale(d2, _chain_length(rig, joints)))
    desired = mu.reject(mu.sub(meet, tip2), d2)
    pad_perp = mu.reject(pad2, d2)
    if mu.length(desired) < 1e-6 or mu.length(pad_perp) < 1e-6:
        twist = 0.0
        conf = "low"
        reasons.append("thumb pad direction is undefined; opposition without twist")
    else:
        twist = _signed_angle(mu.normalize(pad_perp), mu.normalize(desired), d2)
        if abs(twist) > OPPOSITION_MAX_TWIST_RAD:
            reasons.append(f"opposition twist clamped from {math.degrees(twist):.0f} deg")
            twist = math.copysign(OPPOSITION_MAX_TWIST_RAD, twist)
    q_arm = mu.q_mul(mu.q_from_axis_angle(d2, twist), s_rot)
    q_rest = mu.mat3_to_q(mu.mat3_orthonormalize(meta.rest_rotation))
    q_local = mu.q_normalize(mu.q_mul(mu.q_mul(mu.q_conj(q_rest), q_arm), q_rest))
    if q_local[0] < 0.0:
        q_local = (-q_local[0], -q_local[1], -q_local[2], -q_local[3])
    return OppositionCalibration(0, q_local, swing, twist, conf, reasons)


def search_opposition_calibration(rig: RigData, side: str, frame: tuple[mu.Vec3, mu.Vec3, mu.Vec3],
                                  finger_data: dict[str, dict[str, Any]]) -> OppositionCalibration:
    """Opposition chosen by forward kinematics: the thumb must reach the little-finger tip at full
    opposition and the index tip at partial opposition (see ``kinematics.search_opposition``)."""
    from .kinematics import search_opposition  # local import: kinematics depends on hands/profiles
    from .profiles import finger_runtime

    rts = {f: finger_runtime(side, f, finger_data[f]) for f in ("thumb", "index", "pinky") if f in finger_data}
    found = search_opposition(rig, frame, rts["thumb"], rts["index"], rts.get("pinky"))
    reasons = [f"thumb opposition fitted by forward kinematics (target weights normal/across/forward = "
               f"{found['target_weights']}); reach: index {found['index_reach']:.0%}"
               + (f", little finger {found['pinky_reach']:.0%}" if found["pinky_reach"] is not None else "")
               + " of the index length"]
    conf = "medium"
    if found["index_reach"] > 0.15 or (found["pinky_reach"] or 0.0) > 0.3:
        conf = "low"
        reasons.append("the thumb cannot reach the other fingertips well on this rig; check the thumb mapping and flex axes")
    return OppositionCalibration(0, found["rotation_local"], found["swing_rad"], found["twist_rad"], conf, reasons)


def calibrate_controls(
    rig: RigData,
    side: str,
    fingers: dict[str, Sequence[str]],
    finger_data: dict[str, dict[str, Any]],
) -> tuple[dict[str, SpreadCalibration], OppositionCalibration | None, list[str]]:
    """Spread for every mapped finger and opposition for the thumb (needs the palm frame).
    ``finger_data`` holds the profile entries (flex axes, signs, limits) of the mapped fingers."""
    frame = palm_frame(rig, side, fingers)
    if frame is None:
        return {}, None, [f"{side}: palm orientation unknown; spread and opposition were not calibrated"]
    spreads = {f: calibrate_spread(rig, f, joints, frame) for f, joints in fingers.items()}
    opposition = None
    if "thumb" in fingers:
        if "index" in finger_data:
            opposition = search_opposition_calibration(rig, side, frame, finger_data)
        else:
            opposition = calibrate_opposition(rig, fingers, frame, _flex_pairs(finger_data["thumb"]))
    return spreads, opposition, []


def control_review_items(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Spread/opposition calibrations with low confidence (they never block calibration)."""
    items = []
    for side_name, side in profile.get("sides", {}).items():
        for finger_name, finger in side.get("fingers", {}).items():
            for control in ("spread", "opposition"):
                data = finger.get(control)
                if data and data.get("confidence") == "low":
                    items.append({"finger": f"{side_name}.{finger_name}", "control": control,
                                  "reasons": data.get("reasons", [])})
    return items


# ---------------------------------------------------------------------------
# Fingerprint
# ---------------------------------------------------------------------------

def _q(value: float, digits: int = 4) -> float:
    r = round(float(value), digits)
    return 0.0 if r == 0.0 else r


def rig_fingerprint(rig: RigData, bone_names: Iterable[str] | None = None) -> str:
    """SHA-256 over relevant bone names, hierarchy, quantized rest matrices, lengths and scale."""
    if bone_names is None:
        names = {b.name for b in rig.bones}
    else:
        names = set()
        for name in bone_names:
            if rig.has_bone(name):
                names.add(name)
                names.update(rig.ancestors(name))
    items = []
    for name in sorted(names):
        bone = rig.bone(name)
        assert bone is not None
        items.append([
            name,
            bone.parent,
            [[_q(x) for x in row] for row in bone.matrix_local],
            _q(bone.length),
        ])
    payload = {
        "bones": items,
        "object_scale": [_q(x) for x in rig.object_scale],
        "profile_schema": FINGERPRINT_SCHEMA,
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


# ---------------------------------------------------------------------------
# Profile construction
# ---------------------------------------------------------------------------

_SAFE_ID = re.compile(r"[^A-Za-z0-9_.:-]+")


def make_profile_id(character_id: str, fingerprint: str) -> str:
    base = _SAFE_ID.sub("_", character_id).strip("_.:-") or "rig"
    return f"{base[:40]}_{fingerprint.split(':', 1)[1][:12]}"


def build_profile(
    rig: RigData,
    *,
    sides: Sequence[str] = SIDES,
    mapping_overrides: dict[str, list[str] | None] | None = None,
    hand_bone_overrides: dict[str, str] | None = None,
    joint_overrides: dict[str, dict[str, Any]] | None = None,
    reference_quaternions: dict[str, Sequence[float]] | None = None,
    confirmed: bool = False,
    created_with: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Detect + calibrate + apply overrides. Returns ``(profile, diagnostics)``.

    ``confirmed`` marks fingers as calibrated (a human/agent reviewed them). Overrides are
    validated against the rig; unknown bones raise ``ValueError`` with a precise message.
    """
    mapping_overrides = mapping_overrides or {}
    hand_bone_overrides = hand_bone_overrides or {}
    joint_overrides = joint_overrides or {}
    reference_quaternions = reference_quaternions or {}
    detection = detect_fingers(rig, sides)
    diagnostics: dict[str, Any] = {"detection": detection, "notes": [], "overrides_applied": []}

    for key, bones in mapping_overrides.items():
        if bones is None:
            continue
        missing = [b for b in bones if not rig.has_bone(b)]
        if missing:
            raise ValueError(f"mapping override {key}: unknown bone(s) {missing}")
        for parent, child in zip(bones, bones[1:]):
            if rig.bone(child).parent != parent:  # type: ignore[union-attr]
                diagnostics["notes"].append(f"{key}: '{child}' is not a direct child of '{parent}'")
    for side_name, bone in hand_bone_overrides.items():
        if not rig.has_bone(bone):
            raise ValueError(f"hand bone override {side_name}: unknown bone '{bone}'")

    profile_sides: dict[str, Any] = {}
    all_bones: list[str] = []
    for side in sides:
        det_side = detection["sides"].get(side, {"fingers": {}, "missing": list(FINGERS)})
        mapping: dict[str, list[str]] = {}
        meta: dict[str, dict[str, Any]] = {}
        for finger in FINGERS:
            key = f"{side}.{finger}"
            if key in mapping_overrides:
                bones = mapping_overrides[key]
                if bones is None:
                    diagnostics["overrides_applied"].append(f"{key}: removed")
                    continue
                mapping[finger] = list(bones)
                meta[finger] = {"confidence": "high", "reasons": ["mapping set by override"]}
                diagnostics["overrides_applied"].append(f"{key}: {bones}")
            elif finger in det_side["fingers"]:
                info = det_side["fingers"][finger]
                mapping[finger] = list(info["joints"])
                meta[finger] = {"confidence": info["confidence"], "reasons": list(info["reasons"])}
        if not mapping:
            continue
        cals, normal, notes = calibrate_side(rig, side, mapping)
        diagnostics["notes"].extend(notes)
        fingers_out: dict[str, Any] = {}
        for finger in FINGERS:
            if finger not in mapping:
                continue
            joints = mapping[finger]
            limits = default_limits(finger, len(joints))
            axes = [list(c.axis_local) for c in cals[finger]]
            signs = [c.sign for c in cals[finger]]
            weights = [1.0] * len(joints)
            deviations = [round(c.deviation_deg, 3) for c in cals[finger]]
            conf = meta[finger]["confidence"]
            reasons = list(meta[finger]["reasons"])
            for c in cals[finger]:
                conf = _min_conf(conf, c.confidence)
                reasons.extend(r for r in c.reasons if r not in reasons)
            for idx in range(len(joints)):
                okey = f"{side}.{finger}.{idx}"
                ov = joint_overrides.get(okey)
                if not ov:
                    continue
                if "flex_axis_local" in ov:
                    axes[idx] = list(mu.normalize(mu.v3(ov["flex_axis_local"])))
                if "flex_sign" in ov:
                    signs[idx] = int(ov["flex_sign"])
                if "flexion_limits_rad" in ov:
                    lo, hi = float(ov["flexion_limits_rad"][0]), float(ov["flexion_limits_rad"][1])
                    if hi < lo:
                        raise ValueError(f"joint override {okey}: flexion_limits_rad max < min")
                    limits[idx] = (lo, hi)
                if "weight" in ov:
                    weights[idx] = float(ov["weight"])
                diagnostics["overrides_applied"].append(f"{okey}: {sorted(ov)}")
                if "flex_axis_local" in ov or "flex_sign" in ov:
                    reasons.append(f"joint {idx} axis/sign set by override")
            refs = []
            for name in joints:
                q = reference_quaternions.get(name)
                refs.append(list(mu.round_seq(mu.q_normalize(q), 7)) if q is not None else [1.0, 0.0, 0.0, 0.0])
            fingers_out[finger] = {
                "joints": list(joints),
                "flex_axes_local": [mu.round_seq(a, 6) for a in axes],
                "flex_signs": signs,
                "flexion_limits_rad": [[round(lo, 6), round(hi, 6)] for lo, hi in limits],
                "weights": weights,
                "reference_quaternions": refs,
                "rotation_modes": [rig.bone(n).rotation_mode for n in joints],  # type: ignore[union-attr]
                "axis_deviation_deg": deviations,
                "curl_response": "linear",
                "confidence": conf,
                "reasons": reasons,
                "calibrated": bool(confirmed),
            }
            all_bones.extend(joints)
        _add_controls(rig, side, mapping, fingers_out, joint_overrides, diagnostics)
        hand_bone = hand_bone_overrides.get(side, det_side.get("hand_bone"))
        side_out: dict[str, Any] = {"hand_bone": hand_bone, "fingers": fingers_out, "relax": default_relax()}
        if normal is not None:
            side_out["palm_normal_armature"] = mu.round_seq(normal, 6)
        profile_sides[side] = side_out
        if hand_bone:
            all_bones.append(hand_bone)

    fingerprint = rig_fingerprint(rig, all_bones)
    profile = {
        "schema_version": PROFILE_SCHEMA_VERSION,
        "profile_id": make_profile_id(rig.character_id, fingerprint),
        "character_id": rig.character_id,
        "rig_fingerprint": fingerprint,
        "unit_scale": rig.unit_scale,
        "engine_version": ENGINE_VERSION,
        "created_with": dict(created_with or {}),
        "calibration_method": CALIBRATION_METHOD,
        "notes": list(diagnostics["notes"]),
        "sides": profile_sides,
    }
    _add_contacts(rig, profile)
    return profile, diagnostics


def _add_contacts(rig: RigData, profile: dict[str, Any]) -> None:
    """Per side, the thumb/index controls that make the tips touch (used by pinch and ok)."""
    from .kinematics import fit_contacts  # local import: kinematics depends on hands/profiles

    for side, contacts in fit_contacts(rig, profile).items():
        profile["sides"][side]["contacts"] = contacts


def _flex_pairs(finger_data: dict[str, Any]) -> list[tuple[mu.Vec3, int]]:
    return [(mu.v3(a), 1 if int(s) >= 0 else -1) for a, s in zip(finger_data["flex_axes_local"], finger_data["flex_signs"])]


def _add_controls(
    rig: RigData,
    side: str,
    mapping: dict[str, list[str]],
    fingers_out: dict[str, Any],
    joint_overrides: dict[str, dict[str, Any]],
    diagnostics: dict[str, Any],
) -> None:
    """Profile 1.1: add spread (every finger) and opposition (thumb), then apply their overrides."""
    spreads, opposition, notes = calibrate_controls(rig, side, {f: mapping[f] for f in fingers_out}, fingers_out)
    diagnostics["notes"].extend(notes)
    for key, ov in joint_overrides.items():
        o_side, finger, idx_text = key.split(".")
        if o_side != side or not ov:
            continue
        idx = int(idx_text)
        if "opposition_rotation_local" in ov and (finger != "thumb" or idx != 0):
            raise ValueError(f"joint override {key}: opposition_rotation_local only applies to {side}.thumb.0")
        spread_keys = {"spread_axis_local", "spread_sign", "spread_limits_rad"} & set(ov)
        if spread_keys and finger in spreads and idx != spreads[finger].joint_index:
            raise ValueError(f"joint override {key}: spread applies to joint {spreads[finger].joint_index} of {side}.{finger}")
    for finger, data in fingers_out.items():
        sc = spreads.get(finger)
        if sc is not None:
            spread = sc.to_dict()
            ov = joint_overrides.get(f"{side}.{finger}.{sc.joint_index}") or {}
            if "spread_axis_local" in ov:
                spread["axis_local"] = mu.round_seq(mu.normalize(mu.v3(ov["spread_axis_local"])), 6)
                spread["reasons"].append("spread axis set by override")
            if "spread_sign" in ov:
                spread["sign"] = 1 if int(ov["spread_sign"]) >= 0 else -1
                spread["reasons"].append("spread sign set by override")
            if "spread_limits_rad" in ov:
                lo, hi = float(ov["spread_limits_rad"][0]), float(ov["spread_limits_rad"][1])
                if not lo <= 0.0 <= hi:
                    raise ValueError(f"joint override {side}.{finger}.{sc.joint_index}: spread_limits_rad must satisfy min <= 0 <= max")
                spread["limits_rad"] = [round(lo, 6), round(hi, 6)]
            data["spread"] = spread
        if finger == "thumb" and opposition is not None:
            opp = opposition.to_dict()
            ov = joint_overrides.get(f"{side}.thumb.0") or {}
            if "opposition_rotation_local" in ov:
                q = ov["opposition_rotation_local"]
                if math.sqrt(sum(float(x) * float(x) for x in q)) < 1e-6:
                    raise ValueError(f"joint override {side}.thumb.0: opposition_rotation_local is a zero quaternion")
                opp["rotation_local"] = mu.round_seq(mu.q_normalize(q), 7)
                opp["reasons"].append("opposition rotation set by override")
            data["opposition"] = opp


def extend_profile(rig: RigData, saved: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Add the 1.1 controls (spread, opposition, relax) to a saved profile without touching
    anything else: mapping, flex axes and signs (manual fixes included), limits and ids stay."""
    profile = copy.deepcopy(saved)
    diagnostics: dict[str, Any] = {"notes": [], "added": []}
    for side, side_data in profile.get("sides", {}).items():
        fingers = side_data.get("fingers", {})
        mapping = {f: list(d["joints"]) for f, d in fingers.items()}
        spreads, opposition, notes = calibrate_controls(rig, side, mapping, fingers)
        diagnostics["notes"].extend(notes)
        for finger, data in fingers.items():
            if "spread" not in data and finger in spreads:
                data["spread"] = spreads[finger].to_dict()
                diagnostics["added"].append(f"{side}.{finger}.spread")
            if finger == "thumb" and "opposition" not in data and opposition is not None:
                data["opposition"] = opposition.to_dict()
                diagnostics["added"].append(f"{side}.thumb.opposition")
        if "relax" not in side_data:
            side_data["relax"] = default_relax()
            diagnostics["added"].append(f"{side}.relax")
    previous = str(saved.get("schema_version"))
    profile["schema_version"] = PROFILE_SCHEMA_VERSION
    profile["engine_version"] = ENGINE_VERSION
    note = f"extended from schema {previous}: spread/opposition/relax added by {CALIBRATION_METHOD}"
    profile["notes"] = list(profile.get("notes", [])) + [note]
    diagnostics["notes"].append(note)
    missing_contacts = [s for s, d in profile.get("sides", {}).items() if "contacts" not in d]
    if missing_contacts:
        _add_contacts(rig, profile)
        diagnostics["added"].extend(f"{s}.contacts" for s in missing_contacts if "contacts" in profile["sides"][s])
    return profile, diagnostics


def profile_bones(profile: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for side in profile.get("sides", {}).values():
        if side.get("hand_bone"):
            out.append(side["hand_bone"])
        for finger in side.get("fingers", {}).values():
            out.extend(finger["joints"])
    return out


def low_confidence_items(profile: dict[str, Any]) -> list[dict[str, Any]]:
    items = []
    for side_name, side in profile.get("sides", {}).items():
        for finger_name, finger in side.get("fingers", {}).items():
            if finger["confidence"] == "low":
                items.append({"finger": f"{side_name}.{finger_name}", "reasons": finger.get("reasons", [])})
    return items
