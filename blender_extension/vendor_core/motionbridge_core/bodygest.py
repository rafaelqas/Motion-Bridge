"""move_torso and body_gesture (schema 1.6), pure Python: which bones, and the angle curves.

Every motion here is a rotation of a chain of bones about one of the character's own axes (forward, left, up),
shared along the chain and layered over the body's animation. The host turns "this chain, about this axis, by
these angles at these times" into local deltas (it owns the pose matrices); this module decides the chains and
the curves:

* move_torso: bend (forward +), side bend (left +), twist (left +), held over a window with ease in/out;
* nod: the head goes down and back up ``cycles`` times; shake: left/right; tilt: leans to one side and back;
* shrug: both clavicles rise, hold, and come down;
* wave: the arm is raised beside the head (host IK) and the hand swings side to side.
"""

from __future__ import annotations

import math
import re
from typing import Any, Sequence

from .errors import MBError
from .look import _norm, detect_head_chain
from .models import RigData

BODY_GESTURES = ("nod", "shake", "tilt", "shrug", "wave")
DEFAULT_AMPLITUDE_DEG = {"nod": 18.0, "shake": 25.0, "tilt": 15.0, "shrug": 14.0, "wave": 22.0}
DEFAULT_CYCLES = {"nod": 2, "shake": 2, "tilt": 1, "shrug": 1, "wave": 3}
SPINE_LIMIT_DEG = 25.0
"""Largest bend of one spine bone; a 3-bone spine bends up to 75 degrees."""


def _is_spine(name: str) -> bool:
    n = _norm(name)
    return any(s in n for s in ("spine", "chest", "torso", "abdomen", "waist", "back")) and "neck" not in n


def detect_spine(rig: RigData, overrides: Sequence[str] | None = None) -> list[str]:
    """Spine bones from the pelvis up to the neck (root first): the ancestors of the neck named like a spine."""
    if overrides:
        for b in overrides:
            if not rig.has_bone(b):
                raise MBError("INVALID_PARAMETER", f"No bone named {b!r}.", {"field": "payload.bones.spine"})
        return list(overrides)
    head = detect_head_chain(rig)
    top = (head["neck"] or [head["head"]])[0]
    chain: list[str] = []
    parent = rig.bone(top).parent
    while parent and _is_spine(parent):
        chain.insert(0, parent)
        parent = rig.bone(parent).parent
    if not chain:
        raise MBError("UNSUPPORTED_RIG", "No spine bones found between the pelvis and the neck.",
                      {"reason": "no_spine", "action": "pass payload.bones.spine explicitly"})
    return chain


def clavicle_of(rig: RigData, upper_arm: str) -> str | None:
    parent = rig.bone(upper_arm).parent if rig.has_bone(upper_arm) else None
    if parent and re.search(r"clavicle|shoulder|collar", _norm(parent)):
        return parent
    return None


def _smooth(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * (3.0 - 2.0 * u)


def envelope(t: float, start: float, end: float, ease: float) -> float:
    if t <= start or t >= end:
        return 0.0
    ease = min(ease, (end - start) / 2)
    if ease <= 0:
        return 1.0
    return min(_smooth((t - start) / ease), _smooth((end - t) / ease))


def gesture_angles(gesture: str, times: Sequence[float], start: float, end: float, amplitude: float, cycles: int,
                   ease: float) -> list[float]:
    """Angle (degrees, about the gesture's axis) at each time; 0 outside the window."""
    out = []
    span = max(end - start, 1e-9)
    for t in times:
        env = envelope(t, start, end, ease)
        u = min(1.0, max(0.0, (t - start) / span))
        if gesture == "nod":  # down and back up, ``cycles`` times
            a = amplitude * 0.5 * (1.0 - math.cos(2.0 * math.pi * cycles * u)) * env
        elif gesture in ("shake", "wave"):  # side to side
            a = amplitude * math.sin(2.0 * math.pi * cycles * u) * env
        else:  # tilt, shrug: go, hold, come back
            a = amplitude * env
        out.append(round(a, 6))
    return out


__all__ = ["BODY_GESTURES", "DEFAULT_AMPLITUDE_DEG", "DEFAULT_CYCLES", "SPINE_LIMIT_DEG", "detect_spine",
           "clavicle_of", "envelope", "gesture_angles"]
