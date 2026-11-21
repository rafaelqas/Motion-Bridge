"""move_hips (schema 1.5): pelvis and legs found by bone names, pure Python.

The host decides, per leg, whether the rig already plants the foot (an IK constraint on the shin whose target
does not follow the pelvis, as in the Mimic) or whether MotionBridge has to solve the leg (FK legs, as in a VRM).
"""

from __future__ import annotations

import re
from typing import Any

from .errors import MBError
from .look import _norm, _side_of
from .models import RigData

_SKIP = ("retract", "twist", "roll", "aim", "piston", "pole", "target", "end", "tip", "mch", "ik", "fk")


def _clean(name: str) -> bool:
    n = _norm(name)
    return not any(s in n for s in _SKIP) and not re.search(r"\.\d{3}$", name)


def _is_pelvis(name: str) -> bool:
    n = _norm(name)
    return bool(re.search(r"(^|[^a-z])(hips?|pelvis)$", n)) or n in ("hips", "hip", "pelvis")


def _is_thigh(name: str) -> bool:
    n = _norm(name)
    return any(s in n for s in ("thigh", "upperleg", "upper_leg", "upleg", "upper.leg"))


def _is_shin(name: str) -> bool:
    n = _norm(name)
    if _is_thigh(name):
        return False
    return (any(s in n for s in ("calf", "shin", "lowerleg", "lower_leg", "knee")) or bool(re.search(r"(^|[^a-z])leg", n))
            or n.endswith("leg"))


def _is_foot(name: str) -> bool:
    n = _norm(name)
    return "foot" in n and "ball" not in n and "toe" not in n


def detect_body(rig: RigData, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Pelvis and, per side, [thigh, shin, foot]. ``overrides``: {"pelvis": name, "legs": {side: [thigh, shin, foot]}}."""
    overrides = overrides or {}
    reasons: list[str] = []
    pelvis = overrides.get("pelvis")
    if pelvis and not rig.has_bone(pelvis):
        raise MBError("INVALID_PARAMETER", f"No bone named {pelvis!r}.", {"field": "payload.bones.pelvis"})
    if not pelvis:
        found = sorted((b for b in rig.bones if _is_pelvis(b.name) and _clean(b.name)), key=lambda b: (len(rig.ancestors(b.name)), len(b.name)))
        if not found:
            raise MBError("UNSUPPORTED_RIG", "No pelvis/hips bone found by name.",
                          {"reason": "no_pelvis_bone", "action": "pass payload.bones.pelvis (and legs) explicitly"})
        pelvis = found[0].name
    legs: dict[str, list[str]] = {}
    for side, chain in (overrides.get("legs") or {}).items():
        for b in chain:
            if not rig.has_bone(b):
                raise MBError("INVALID_PARAMETER", f"No bone named {b!r}.", {"field": f"payload.bones.legs.{side}"})
        legs[side] = list(chain)
    for side in ("left", "right"):
        if side in legs:
            continue
        thighs = [b for b in rig.bones if _is_thigh(b.name) and _clean(b.name) and _side_of(b.name) == side]
        thighs.sort(key=lambda b: (not b.use_deform, len(b.name)))
        if not thighs:
            reasons.append(f"no {side} thigh found")
            continue
        thigh = thighs[0].name
        shins = [c for c in rig.bone(thigh).children if _is_shin(c) and _clean(c)]
        if not shins:
            reasons.append(f"no {side} shin under {thigh!r}")
            continue
        shin = sorted(shins, key=len)[0]
        feet = [c for c in rig.bone(shin).children if _is_foot(c) and _clean(c)]
        if not feet:  # IK rigs often keep the foot under a control bone, not under the shin
            feet = [b.name for b in rig.bones if _is_foot(b.name) and _clean(b.name) and _side_of(b.name) == side]
            if feet:
                reasons.append(f"the {side} foot {sorted(feet, key=len)[0]!r} is not a child of the shin (an IK rig?)")
        if not feet:
            reasons.append(f"no {side} foot found")
            continue
        legs[side] = [thigh, shin, sorted(feet, key=len)[0]]
    if not legs:
        raise MBError("UNSUPPORTED_RIG", "No legs found by name.",
                      {"reason": "no_legs", "action": "pass payload.bones.legs explicitly"})
    return {"pelvis": pelvis, "legs": legs, "reasons": reasons}


_ROOT_NAMES = ("root", "master", "rig", "armature", "global", "world", "base", "main")


def detect_root(rig: RigData, pelvis: str, override: str | None = None) -> str | None:
    """The bone that carries the whole character above the pelvis (``root``, ``master``...), if there is one.

    A walk moves the character with it, so it stays where it walked to after the walk; without one the pelvis
    carries the travel."""
    if override:
        if not rig.has_bone(override):
            raise MBError("INVALID_PARAMETER", f"No bone named {override!r}.", {"field": "payload.bones.root"})
        if override not in rig.ancestors(pelvis):
            raise MBError("INVALID_PARAMETER", f"{override!r} is not above the pelvis {pelvis!r}.",
                          {"field": "payload.bones.root"})
        return override
    for name in reversed(rig.ancestors(pelvis)):  # the top-most first
        n = _norm(name)
        if any(n == r or n.startswith(r + "_") or n.endswith("_" + r) or n.startswith(r + ".") for r in _ROOT_NAMES):
            return name
    return None


__all__ = ["detect_body", "detect_root"]
