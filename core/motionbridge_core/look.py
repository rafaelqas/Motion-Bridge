"""look_at (schema 1.3): eyes, head and neck turn toward a target, pure Python.

The host solves the aim at each key time (it owns the evaluated scene: the body may be animated and the
target may move). This module:

* finds the head chain in a rig by bone names (neck bones, head, eyes) and the character's forward
  direction, so an agent never has to name bones or guess axes;
* turns the host's full-strength deltas into a layer record (the same machinery as an arm layer of
  grasp_object): identity at both ends of the window, eased in and out.

The record is a ``layer`` reach record with ``kind: "look"``, so plan / preview / commit / validate / remove
and conflicts work exactly like a grasp's arm layer, and the body's own animation is never edited.
"""

from __future__ import annotations

import re
from typing import Any, Sequence

from . import mathutil as mu
from .errors import MBError
from .hands import quaternion_to_channels
from .models import RigData

LOOK_SIDE = "head"
"""Reach records of look_at use this ``side``, so two looks overlapping in time are a conflict."""

DEFAULT_LIMITS_DEG = {"neck": 30.0, "head": 45.0, "eyes": 30.0}
"""Largest turn of each part at full strength (each neck bone gets its share of the neck limit)."""

_PREFIX = re.compile(r"^(ORG|DEF|MCH|CTRL|CTL|MCH-INT)[-_.]", re.IGNORECASE)
_SKIP_EYE = ("lid", "socket", "brow", "lash", "eyebrow", "highlight", "iris_scale", "target", "end", "tip")


def _norm(name: str) -> str:
    """Lower-case name without namespaces ('mixamorig:Head'), VRM prefixes ('J_Bip_C_') or rig prefixes."""
    base = name.split(":")[-1].split("|")[-1]
    base = _PREFIX.sub("", base)
    return base.lower()


def _is_head(name: str) -> bool:
    n = _norm(name)
    if any(s in n for s in ("headtop", "head_top", "head_end", "headend", "headfront", "head.end", "forehead")):
        return False
    return bool(re.search(r"(^|[^a-z])head($|[^a-z])", n)) or n.endswith("head") or n.startswith("head")


def _is_neck(name: str) -> bool:
    return "neck" in _norm(name)


def _is_eye(name: str) -> bool:
    n = _norm(name)
    return "eye" in n and not any(s in n for s in _SKIP_EYE)


def _side_of(name: str) -> str | None:
    n = _norm(name)
    if (re.search(r"(^|[^a-z])(l|left)($|[^a-z])", n) or n.endswith(("_l", ".l", "-l", "left")) or "_l_" in n
            or n.startswith("left")):
        return "left"
    if (re.search(r"(^|[^a-z])(r|right)($|[^a-z])", n) or n.endswith(("_r", ".r", "-r", "right")) or "_r_" in n
            or n.startswith("right")):
        return "right"
    return None


def detect_head_chain(rig: RigData, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Neck bones (root to tip), head, eyes and the forward direction (armature space, rest pose).

    ``overrides`` may give ``head``, ``neck`` (list) and ``eyes`` (list) bone names explicitly."""
    overrides = overrides or {}
    reasons: list[str] = []
    for key in ("head",):
        if overrides.get(key) and not rig.has_bone(overrides[key]):
            raise MBError("INVALID_PARAMETER", f"No bone named {overrides[key]!r}.", {"field": f"payload.bones.{key}"})
    for key in ("neck", "eyes"):
        for bone in overrides.get(key) or []:
            if not rig.has_bone(bone):
                raise MBError("INVALID_PARAMETER", f"No bone named {bone!r}.", {"field": f"payload.bones.{key}"})
    head = overrides.get("head")
    if not head:
        candidates = [b for b in rig.bones if _is_head(b.name)]
        if not candidates:
            raise MBError("UNSUPPORTED_RIG", "No head bone found by name.",
                          {"reason": "no_head_bone", "action": "pass payload.bones.head (and neck/eyes) explicitly"})
        # prefer animator controls (no ORG-/DEF-/MCH- prefix), then the one with a neck parent, then the shortest name
        candidates.sort(key=lambda b: (bool(_PREFIX.match(b.name.split(":")[-1])),
                                       not (b.parent and _is_neck(b.parent)), len(b.name)))
        head = candidates[0].name
        if len(candidates) > 1:
            reasons.append(f"several head-like bones; chose {head!r}")
    neck = list(overrides.get("neck") or [])
    if not overrides.get("neck"):
        parent = rig.bone(head).parent
        while parent and _is_neck(parent):
            neck.insert(0, parent)
            parent = rig.bone(parent).parent
        if not neck:
            reasons.append("no neck bone: the head turns alone")
    eyes = list(overrides.get("eyes") or [])
    if not overrides.get("eyes"):
        below = _descendants(rig, head)
        found = [b for b in below if _is_eye(b)]
        by_side: dict[str, str] = {}
        for name in sorted(found, key=lambda n: (_depth(rig, n), len(n))):
            side = _side_of(name)
            if side and side not in by_side:
                by_side[side] = name
        eyes = [by_side[s] for s in ("left", "right") if s in by_side]
        if not eyes:
            reasons.append("no eye bones: only the head and neck turn")
    forward, source = _forward(rig, head, eyes)
    if source != "eyes":
        reasons.append("forward direction assumed -Y (Blender convention); pass payload.forward if the character faces elsewhere")
    return {"head": head, "neck": neck, "eyes": eyes, "forward": forward, "forward_source": source,
            "confidence": "high" if (neck and eyes and source == "eyes") else "medium", "reasons": reasons}


def _descendants(rig: RigData, name: str) -> list[str]:
    out, stack = [], list(rig.bone(name).children)
    while stack:
        n = stack.pop()
        out.append(n)
        stack.extend(rig.bone(n).children)
    return out


def _depth(rig: RigData, name: str) -> int:
    return len(rig.ancestors(name))


def _forward(rig: RigData, head: str, eyes: Sequence[str]) -> tuple[tuple[float, float, float], str]:
    """Horizontal direction the face points to, from the head pivot to the eyes; -Y without eyes."""
    if eyes:
        hb = rig.bone(head).head
        mid = mu.mean([rig.bone(e).head for e in eyes])
        d = mu.sub(mid, hb)
        d = (d[0], d[1], 0.0)
        if mu.length(d) > 1e-6 and abs(mu.normalize(d)[1]) > 0.5:
            return mu.normalize(d), "eyes"
    return (0.0, -1.0, 0.0), "default_-Y"


def parse_forward(value: str) -> tuple[float, float, float]:
    axes = {"-Y": (0.0, -1.0, 0.0), "Y": (0.0, 1.0, 0.0), "+Y": (0.0, 1.0, 0.0),
            "-X": (-1.0, 0.0, 0.0), "X": (1.0, 0.0, 0.0), "+X": (1.0, 0.0, 0.0)}
    return axes[value]


def _smooth(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * (3.0 - 2.0 * u)


def look_weight(t: float, start: float, end: float, ease_in: float, ease_out: float) -> float:
    """0 before ``start``, eased up to 1 over ``ease_in``, held, eased back to 0 by ``end``."""
    if t <= start or t >= end:
        return 0.0
    w = 1.0
    if ease_in > 0:
        w = min(w, _smooth((t - start) / ease_in))
    if ease_out > 0:
        w = min(w, _smooth((end - t) / ease_out))
    return w


def look_weights(times: Sequence[float], start: float, end: float, ease_in: float, ease_out: float,
                 blocked: Sequence[float] = ()) -> list[float]:
    """Weight of each key. ``blocked`` keys (the target moves with the head there) are 0, and so is the first
    free key next to them: the look eases in only after the target has left the head (and eases out before it
    comes back), so nothing attached to the head is moved by the look, not even between keys."""
    blocked_set = {round(t, 4) for t in blocked}
    free = [round(t, 4) not in blocked_set for t in times]
    out = []
    for i, t in enumerate(times):
        if not free[i]:
            out.append(0.0)
            continue
        w = look_weight(t, start, end, ease_in, ease_out)
        before = [j for j in range(i) if not free[j]]
        if before:
            a = times[before[-1] + 1]  # first free key after the target left the head
            w = min(w, 0.0 if t <= a else (_smooth((t - a) / ease_in) if ease_in > 0 else 1.0))
        after = [j for j in range(i + 1, len(times)) if not free[j]]
        if after:
            b = times[after[0] - 1]  # last free key before it is back on the head
            w = min(w, 0.0 if t >= b else (_smooth((b - t) / ease_out) if ease_out > 0 else 1.0))
        out.append(w)
    return out


def key_times(start: float, end: float, fps: float, step_frames: int) -> list[float]:
    """Key times every ``step_frames`` frames from start to end (both included)."""
    step = step_frames / fps
    times, t = [], start
    while t < end - 1e-9:
        times.append(round(t, 6))
        t += step
    times.append(round(end, 6))
    return times


def build_layer_record(op: str, kind: str, side: str, target_label: str, chain: Sequence[str], modes: dict[str, str],
                       times: Sequence[float], deltas: Sequence[dict[str, Sequence[float]]],
                       weights: Sequence[float], report: dict[str, Any],
                       locations: Sequence[dict[str, Sequence[float]]] | None = None) -> dict[str, Any]:
    """Layer reach record (look, point, touch, hips): delta(t) = slerp(identity, full_delta(t), weight(t)) per bone.

    ``locations`` (optional, per time): {bone: [dx, dy, dz]} translations in the bone's own frame, applied after its
    animation like the rotation deltas (scaled linearly by the weight)."""
    identity = (1.0, 0.0, 0.0, 0.0)
    keys = []
    previous: dict[str, Sequence[float]] = {}
    for t, full, w in zip(times, deltas, weights):
        bones = {}
        for bone in chain:
            q = mu.q_normalize(full.get(bone, identity))
            q = mu.q_align_hemisphere(q, identity)
            scaled = mu.q_slerp(identity, q, w) if w < 1.0 else q
            values = list(quaternion_to_channels(scaled, modes[bone], previous.get(bone)))
            bones[bone] = [round(v, 7) for v in values]
            previous[bone] = values
        key = {"seconds": round(t, 6), "bones": bones}
        if locations is not None:
            loc = locations[len(keys)]
            key["locations"] = {b: [round(float(c) * w, 7) for c in d] for b, d in loc.items()}
        keys.append(key)
    return {"operation_id": op, "kind": kind, "side": side, "object": target_label, "chain": list(chain),
            "rotation_modes": dict(modes), "arm_mode": "layer", "keys": keys,
            "grasp_seconds": keys[0]["seconds"] if keys else 0.0, "attach": None, "report": report}


def build_look_record(op: str, target_label: str, chain: Sequence[str], modes: dict[str, str],
                      times: Sequence[float], deltas: Sequence[dict[str, Sequence[float]]],
                      weights: Sequence[float], report: dict[str, Any]) -> dict[str, Any]:
    return build_layer_record(op, "look", LOOK_SIDE, target_label, chain, modes, times, deltas, weights, report)


__all__ = ["LOOK_SIDE", "DEFAULT_LIMITS_DEG", "detect_head_chain", "parse_forward", "look_weight", "look_weights",
           "key_times", "build_layer_record", "build_look_record"]
