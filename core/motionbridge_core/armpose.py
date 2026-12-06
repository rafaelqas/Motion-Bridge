"""move_arm (schema 1.10): arm poses as keys over time, pure Python (no Blender).

The agent gives, per key, values that mean something to an animator; the host turns them into exact rotations and
refuses what an arm cannot do:

* ``hand``: where the wrist goes, relative to the shoulder, in arm lengths (shoulder to wrist with the arm straight),
  in the frame of the chest: ``forward`` (the character's front), ``out`` (away from the body on this arm's side;
  negative crosses in front of the body) and ``up``. Or ``point``: a world position.
* ``elbow``: which way the elbow points, in the chest frame: ``down``, ``out``, ``back``, ``up``, ``forward``, ``in``
  or a direction {forward, out, up}; the host takes the part of it across the shoulder-wrist line (default: down,
  a little out and back, which reads natural with the arm anywhere).
* ``palm``: which way the palm faces in the chest frame (``down``, ``up``, ``forward``, ``back``, ``in``, ``out``) or
  ``neutral`` (thumb up, palm toward the body, the forearm untwisted); then ``wrist_bend_deg`` (+ toward the palm)
  and ``wrist_side_deg`` (+ toward the thumb).
* timing: each key is reached at ``seconds`` and the arm stops there, unless ``pass_through``: then it flows
  through it (Catmull-Rom). Before the first key the arm leaves its own animation over ``in_seconds``; after the
  last it goes back to it over ``out_seconds``, or holds the last pose (``after: "hold"``). The host makes both
  transitions keys read from the animation, so they follow the same arcs and checks.

Here: key validation, timing and the interpolation of the controls. The palm and wrist become a hand orientation in
the host; between keys that orientation is interpolated with ``orientation_u``.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from .errors import MBError

ELBOWS = {"down": (0.0, 0.0, -1.0), "up": (0.0, 0.0, 1.0), "out": (0.0, 1.0, 0.0), "in": (0.0, -1.0, 0.0),
          "forward": (1.0, 0.0, 0.0), "back": (-1.0, 0.0, 0.0)}
DEFAULT_ELBOW = (-0.3, 0.3, -1.0)  # down, a little back and out
ARM_DEFAULTS = {"elbow": DEFAULT_ELBOW, "palm": "neutral", "wrist_bend_deg": 0.0, "wrist_side_deg": 0.0,
                "in_seconds": 0.3, "out_seconds": 0.4}
PALMS = ("neutral", "down", "up", "forward", "back", "in", "out")
MIN_KEY_GAP = 1.0 / 60.0  # seconds between two keys


def _hermite(p0: float, p1: float, m0: float, m1: float, u: float) -> float:
    u2, u3 = u * u, u * u * u
    return ((2 * u3 - 3 * u2 + 1) * p0 + (u3 - 2 * u2 + u) * m0 + (-2 * u3 + 3 * u2) * p1 + (u3 - u2) * m1)


def check_keys(keys: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keys in time order with their defaults filled in; refuses (INVALID_PARAMETER with ``reason`` and ``key``)
    keys out of order or too close, and a key without a place for the hand."""
    if not keys:
        raise MBError("INVALID_PARAMETER", "keys is empty.", {"field": "payload.keys"})
    out = []
    prev = None
    for i, k in enumerate(keys):
        field = f"payload.keys[{i}]"
        if k.get("hand") is None and k.get("point") is None and k.get("palm_on") is None:
            raise MBError("INVALID_PARAMETER", "Each key needs hand {forward, out, up}, point or palm_on.",
                          {"field": field, "reason": "no_place", "key": i})
        t = float(k["seconds"])
        if prev is not None and t < prev + MIN_KEY_GAP - 1e-9:
            raise MBError("INVALID_PARAMETER", "Keys must be in time order, at least one 60th of a second apart.",
                          {"field": f"{field}.seconds", "reason": "not_in_order", "key": i, "previous_seconds": prev})
        prev = t
        elbow = k.get("elbow")
        if elbow is None:
            ev = DEFAULT_ELBOW
        elif isinstance(elbow, str):
            if elbow not in ELBOWS:
                raise MBError("INVALID_PARAMETER", f"elbow must be one of {', '.join(ELBOWS)} or {{forward, out, up}}.",
                              {"field": f"{field}.elbow", "key": i})
            ev = ELBOWS[elbow]
        else:
            ev = (float(elbow.get("forward", 0.0)), float(elbow.get("out", 0.0)), float(elbow.get("up", 0.0)))
        if math.sqrt(sum(c * c for c in ev)) < 1e-6:
            raise MBError("INVALID_PARAMETER", "elbow needs a direction.", {"field": f"{field}.elbow", "key": i})
        kk = {"seconds": t, "elbow": ev,
              "palm": k.get("palm") or ARM_DEFAULTS["palm"],
              "wrist_bend_deg": float(k.get("wrist_bend_deg", 0.0)), "wrist_side_deg": float(k.get("wrist_side_deg", 0.0)),
              "pass_through": bool(k.get("pass_through", False))}
        if k.get("held_upright"):  # schema 1.24: the object this hand holds stands as it stood when picked up
            kk["held_upright"] = True
        if kk["palm"] not in PALMS:
            raise MBError("INVALID_PARAMETER", f"palm must be one of {', '.join(PALMS)}.", {"field": f"{field}.palm", "key": i})
        if k.get("hand") is not None:
            h = k["hand"]
            kk["hand"] = (float(h.get("forward", 0.0)), float(h.get("out", 0.0)), float(h.get("up", 0.0)))
        elif k.get("palm_on") is not None:  # schema 1.20: the palm against an object (the host finds the wrist)
            po = k["palm_on"]
            at = po.get("offset") or {}
            kk["palm_on"] = {"gap": float(po.get("gap", 0.0)),
                             "offset": (float(at.get("forward", 0.0)), float(at.get("out", 0.0)), float(at.get("up", 0.0)))}
            if po.get("hand") is not None:  # schema 1.23: the other hand's palm
                kk["palm_on"]["hand"] = str(po["hand"])
            else:
                kk["palm_on"]["object"] = str(po["object"])
        else:
            kk["point"] = [float(c) for c in k["point"]]
        out.append(kk)
    return out


def window(keys: Sequence[dict[str, Any]], in_seconds: float, out_seconds: float, hold: bool) -> tuple[float, float, float, float]:
    """(start, full_from, full_until, end): the arm blends in before the first key and out after the last."""
    first, last = keys[0]["seconds"], keys[-1]["seconds"]
    start = max(0.0, first - in_seconds)
    end = last if hold else last + out_seconds
    return start, first, last, end


def _segment(keys: Sequence[dict[str, Any]], t: float) -> tuple[int, float]:
    """The key before ``t`` and how far (0..1, linear in time) toward the next one."""
    if t <= keys[0]["seconds"]:
        return 0, 0.0
    for i in range(len(keys) - 1):
        a, b = keys[i]["seconds"], keys[i + 1]["seconds"]
        if t < b:
            return i, (t - a) / (b - a)
    return len(keys) - 1, 0.0


def _tangent(keys: Sequence[dict[str, Any]], values: Sequence[float], i: int) -> float:
    """d(value)/d(seconds) at key i: zero where the arm stops, Catmull-Rom where it passes through."""
    if not keys[i]["pass_through"] or i == 0 or i == len(keys) - 1:
        return 0.0
    return (values[i + 1] - values[i - 1]) / (keys[i + 1]["seconds"] - keys[i - 1]["seconds"])


def interpolate(keys: Sequence[dict[str, Any]], channels: dict[str, Sequence[float]], t: float) -> dict[str, float]:
    """Each channel (one value per key) at time ``t``: cubic Hermite, flat at the keys the arm stops at."""
    i, u = _segment(keys, t)
    out = {}
    for name, values in channels.items():
        if i >= len(keys) - 1 or u <= 0.0:
            out[name] = float(values[i])
            continue
        dt = keys[i + 1]["seconds"] - keys[i]["seconds"]
        out[name] = _hermite(values[i], values[i + 1], _tangent(keys, values, i) * dt,
                             _tangent(keys, values, i + 1) * dt, u)
    return out


def orientation_u(keys: Sequence[dict[str, Any]], t: float) -> tuple[int, float]:
    """(segment, 0..1) to interpolate the hand's orientation from key i to i+1 with the same easing as the channels:
    flat where the arm stops, straight through where it passes."""
    i, u = _segment(keys, t)
    if i >= len(keys) - 1 or u <= 0.0:
        return i, 0.0
    m0 = 1.0 if keys[i]["pass_through"] and i > 0 else 0.0
    m1 = 1.0 if keys[i + 1]["pass_through"] and i + 1 < len(keys) - 1 else 0.0
    return i, _hermite(0.0, 1.0, m0, m1, u)


def min_elbow_distance(upper: float, lower: float, max_flex_deg: float) -> float:
    """The closest the wrist can come to the shoulder with the elbow flexed ``max_flex_deg``."""
    inner = math.radians(180.0 - max_flex_deg)
    return math.sqrt(upper * upper + lower * lower - 2 * upper * lower * math.cos(inner))


__all__ = ["ARM_DEFAULTS", "ELBOWS", "DEFAULT_ELBOW", "PALMS", "check_keys", "window", "interpolate", "orientation_u", "min_elbow_distance"]
