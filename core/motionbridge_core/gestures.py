"""Hand gesture presets as functions that generate semantic poses (curl per finger).

Gestures never touch bones directly: they return target curls in [0,1] that the hand
kinematics convert per rig profile. ``strength`` scales the flexion of the full pose
relative to the calibrated open hand: ``target = strength * full_pose``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .errors import MBError
from .models import FINGERS, LONG_FINGERS


@dataclass(frozen=True)
class GestureDef:
    name: str
    description: str
    params: tuple[str, ...]
    full_pose: Callable[[str | None], dict[str, float]]
    preconditions: tuple[str, ...]
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "description": self.description,
            "params": list(self.params),
            "channels": [f"hand.<side>.{f}.curl" for f in FINGERS],
            "preconditions": list(self.preconditions),
            "limitations": list(self.limitations),
        }


def _open(_finger: str | None) -> dict[str, float]:
    return {f: 0.0 for f in FINGERS}


def _fist(_finger: str | None) -> dict[str, float]:
    pose = {f: 1.0 for f in LONG_FINGERS}
    pose["thumb"] = 0.75
    return pose


def _point(finger: str | None) -> dict[str, float]:
    extended = finger or "index"
    if extended not in LONG_FINGERS:
        raise MBError("INVALID_PARAMETER", f"'point' extends one long finger; got {extended!r}.",
                      {"field": "payload.finger", "allowed": list(LONG_FINGERS)})
    pose = {f: 1.0 for f in LONG_FINGERS}
    pose[extended] = 0.0
    pose["thumb"] = 0.6
    return pose


def _thumbs_up(_finger: str | None) -> dict[str, float]:
    pose = {f: 1.0 for f in LONG_FINGERS}
    pose["thumb"] = 0.0
    return pose


_COMMON_PRE = ("side calibrated (rig profile confirmed)",)

GESTURES: dict[str, GestureDef] = {
    "open_hand": GestureDef(
        "open_hand", "All fingers extended to the calibrated neutral pose.", ("side", "strength", "duration"),
        _open, _COMMON_PRE, ("strength has no effect in schema 1.0: the target is always the open pose",),
    ),
    "fist": GestureDef(
        "fist", "Coordinated closing of all fingers; thumb folded at 0.75 curl.", ("side", "strength", "duration"),
        _fist, _COMMON_PRE, ("thumb opposition is not modeled until M2; thumb uses its calibrated flex axis only",),
    ),
    "point": GestureDef(
        "point", "One long finger (index by default) extended, the others flexed, thumb at 0.6.",
        ("side", "finger", "strength", "duration"), _point, _COMMON_PRE + ("extended finger mapped",),
        ("no spatial target: use animate_target (M5) to aim at a point",),
    ),
    "thumbs_up": GestureDef(
        "thumbs_up", "Thumb extended, long fingers flexed.", ("side", "strength", "duration"),
        _thumbs_up, _COMMON_PRE, ("wrist orientation is not changed; only fingers are animated",),
    ),
}


def gesture_target(name: str, strength: float = 1.0, finger: str | None = None) -> dict[str, float]:
    try:
        definition = GESTURES[name]
    except KeyError as exc:
        raise MBError("INVALID_PARAMETER", f"Unknown gesture {name!r}.",
                      {"field": "payload.gesture", "allowed": sorted(GESTURES)}) from exc
    if not 0.0 <= strength <= 1.0:
        raise MBError("INVALID_PARAMETER", "strength must be within [0, 1].", {"field": "payload.strength", "value": strength})
    full = definition.full_pose(finger)
    return {f: round(strength * full[f], 12) for f in FINGERS}


def describe_gestures() -> list[dict[str, object]]:
    return [GESTURES[name].to_dict() for name in sorted(GESTURES)]
