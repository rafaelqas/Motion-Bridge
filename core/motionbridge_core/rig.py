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

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from . import mathutil as mu
from .models import FINGERS, LONG_FINGERS, SIDES, BoneInfo, RigData
from .version import ENGINE_VERSION, PROFILE_SCHEMA_VERSION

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


@dataclass(frozen=True)
class ParsedName:
    side: str | None
    finger: str | None
    segment: int | None
    role: str | None
    tokens: tuple[str, ...]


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
    if finger_pos >= 0:
        for tok in tokens[finger_pos + 1:]:
            if tok.isdigit():
                segment = int(tok)
                break
    role = _ROLE_TOKENS.get(tokens[0]) if tokens else None
    return ParsedName(side, finger, segment, role, tuple(tokens))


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


def _chains_from_group(rig: RigData, names: Sequence[str]) -> list[list[str]]:
    members = set(names)
    roots = [n for n in names if (rig.bone(n).parent not in members)]  # type: ignore[union-attr]
    chains: list[list[str]] = []

    def walk(current: str, path: list[str]) -> None:
        kids = sorted(c for c in rig.bone(current).children if c in members)  # type: ignore[union-attr]
        if not kids:
            chains.append(path)
            return
        for kid in kids:
            walk(kid, path + [kid])

    for root in sorted(roots, key=lambda n: (rig.depth(n), n)):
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
    if all(s is not None for s in segs):
        if all(segs[i + 1] == segs[i] + 1 for i in range(len(segs) - 1)):  # type: ignore[operator]
            score += 2
        else:
            conf = _min_conf(conf, "medium")
            reasons.append(f"segment numbers not consecutive: {segs}")
    else:
        conf = _min_conf(conf, "medium")
        reasons.append("segment numbers missing in bone names; order taken from hierarchy")

    constrained = [b for b in bones if rig.bone(b).constraints]  # type: ignore[union-attr]
    if constrained:
        score -= 8
        conf = "low"
        reasons.append(f"bones driven by constraints ({', '.join(constrained)}); direct keys may be overridden")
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
        "profile_schema": PROFILE_SCHEMA_VERSION,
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
        hand_bone = hand_bone_overrides.get(side, det_side.get("hand_bone"))
        side_out: dict[str, Any] = {"hand_bone": hand_bone, "fingers": fingers_out}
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
        "calibration_method": "geometric_palm_chirality_v1",
        "notes": list(diagnostics["notes"]),
        "sides": profile_sides,
    }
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
