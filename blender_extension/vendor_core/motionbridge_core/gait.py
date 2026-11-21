"""walk (schema 1.7): the step plan, pure Python (no Blender).

The host measures the character (leg length, where the feet are) and turns this plan into poses; everything here
is in "path space": ``s`` is the distance travelled along the walk direction (scene units) and ``yaw`` the turn of
the body about the world's up axis (degrees, + toward the character's left), both relative to the walk's start.

* **Footfalls.** Each foot starts planted at (s=0, yaw=0). In the ``walk`` pattern the feet alternate: the lead foot
  lands at ``a``, the other at ``2a`` ... the last advancing footfall lands at the full distance and a closing step
  brings the other foot beside it. In the ``side`` pattern (side-steps with the facing kept) the lead foot steps out
  and the other closes beside it, never crossing. A turn (toward the travel direction, or ``turn_deg``) is spread
  over the first footfalls, at most ``max_turn_per_step_deg`` each; turning on the spot is a walk of distance 0.
* **Timing.** Half a step to shift the weight, then one footfall every ``step_seconds``; the foot is in the air for ``swing_fraction`` of it (the rest is
  double support) and the walk ends half a step after the last landing, when the body has settled.
* **Body.** The pelvis travels with the average of the feet, smoothed over one step (it starts and stops gently);
  it sways toward the foot that carries the weight. Its height is not decided here: the host lowers it as much as
  the legs need to reach the planted feet (that is where the natural bob of a walk comes from).
* **Arms** swing opposite to the legs: an arm goes forward while the other side's foot is ahead of the body.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from .errors import MBError

SIDES = ("left", "right")
WALK_DEFAULTS = {
    "step_length": 0.8,  # leg lengths, distance between successive footfalls
    "steps_per_second": 1.8,
    "swing_fraction": 0.8,
    "lift": 0.12,  # leg lengths, foot clearance at the middle of the swing
    "sway": 0.025,  # leg lengths
    "crouch": 0.02,  # leg lengths, the hips stay at least this much lower (knees never locked)
    "arm_swing_deg": 14.0,
    "foot_roll_deg": 25.0,  # heel-off before the foot lifts
    "max_turn_per_step_deg": 45.0,
}
SIDE_STEP_SCALE = 0.45  # side-steps are shorter than the walking step
BACK_STEP_SCALE = 0.7


def _wrap(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


def _smooth(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * (3.0 - 2.0 * u)


def other(side: str) -> str:
    return "right" if side == "left" else "left"


def plan_steps(distance: float, direction_deg: float, *, face: str = "travel", turn_deg: float = 0.0,
               step_length: float, max_turn_per_step_deg: float = 45.0, lead: str = "auto") -> dict[str, Any]:
    """Footfalls of a straight walk of ``distance`` (scene units) toward ``direction_deg`` (relative to the facing at
    the start: 0 forward, 90 left, 180 back, -90 right). ``step_length`` is in scene units.

    ``face``: "travel" turns the body toward the travel direction, "keep" keeps the facing (side-steps, steps back).
    ``turn_deg`` is added to the final facing (turning on the spot when the distance is 0)."""
    if distance < 0:
        raise MBError("INVALID_PARAMETER", "distance must be >= 0.", {"field": "payload.distance"})
    if step_length <= 0:
        raise MBError("INVALID_PARAMETER", "step_length must be > 0.", {"field": "payload.step_length"})
    direction = _wrap(direction_deg)
    yaw_end = _wrap((direction if face == "travel" and distance > 0 else 0.0) + turn_deg)
    if distance <= 1e-9 and abs(yaw_end) < 1e-6:
        raise MBError("INVALID_PARAMETER", "Nothing to do: distance 0 and no turn.",
                      {"field": "payload.distance", "action": "give a distance, a target or turn_deg"})
    # relative to the body while it walks (after the turn when it faces the travel direction)
    rel = math.radians(_wrap(direction - (yaw_end if face == "travel" else 0.0)))
    lateral, ahead = math.sin(rel), math.cos(rel)
    pattern = "side" if distance > 0 and abs(lateral) > 0.7 else "walk"
    if lead == "auto":
        if pattern == "side" or (distance > 0 and abs(lateral) > 0.3):
            lead = "left" if lateral > 0 else "right"
        elif distance <= 1e-9:
            lead = "left" if yaw_end > 0 else "right"
        else:
            lead = "left"
    a_max = step_length * (SIDE_STEP_SCALE if pattern == "side" else (BACK_STEP_SCALE if ahead < -0.3 else 1.0))
    turn_steps = max(1, math.ceil(abs(yaw_end) / max_turn_per_step_deg - 1e-9)) if abs(yaw_end) > 1e-6 else 0
    m = max(1, math.ceil(distance / a_max - 1e-9) if distance > 0 else 0, turn_steps)
    advance = distance / m
    footfalls: list[dict[str, Any]] = []

    def yaw_at(k: int) -> float:  # the turn is front-loaded: done after turn_steps footfalls
        return yaw_end * min(1.0, k / turn_steps) if turn_steps else 0.0

    if pattern == "side":
        for k in range(1, m + 1):
            for foot in (lead, other(lead)):
                footfalls.append({"foot": foot, "s": advance * k, "yaw": yaw_at(k)})
    else:
        foot = lead
        for k in range(1, m + 1):
            footfalls.append({"foot": foot, "s": advance * k, "yaw": yaw_at(k)})
            foot = other(foot)
        footfalls.append({"foot": foot, "s": distance, "yaw": yaw_end})  # closing step, feet side by side
    return {"pattern": pattern, "lead": lead, "advance": advance, "distance": distance, "direction_deg": direction,
            "yaw_end_deg": yaw_end, "face": face, "ahead": ahead, "footfalls": footfalls, "steps": len(footfalls)}


def schedule(plan: dict[str, Any], start: float, step_seconds: float,
             swing_fraction: float = WALK_DEFAULTS["swing_fraction"]) -> dict[str, Any]:
    """Times of each footfall (lift and landing) and of the end of the walk; per foot, its plants in order."""
    if step_seconds <= 0:
        raise MBError("INVALID_PARAMETER", "The step time must be > 0.", {"field": "payload.steps_per_second"})
    plants: dict[str, list[dict[str, float]]] = {side: [{"t": start, "s": 0.0, "yaw": 0.0}] for side in SIDES}
    swings: dict[str, list[dict[str, float]]] = {side: [] for side in SIDES}
    falls = []
    for i, f in enumerate(plan["footfalls"]):
        # half a step to shift the weight first: the body is still when the walk starts (no jump at the start)
        lift, land = start + (i + 0.5) * step_seconds, start + (i + 0.5 + swing_fraction) * step_seconds
        falls.append(dict(f, lift_seconds=round(lift, 6), land_seconds=round(land, 6)))
        swings[f["foot"]].append({"lift": lift, "land": land, "from": len(plants[f["foot"]]) - 1,
                                  "to": len(plants[f["foot"]])})
        plants[f["foot"]].append({"t": land, "s": f["s"], "yaw": f["yaw"]})
    last_land = max(f["land_seconds"] for f in falls)
    return dict(plan, start_seconds=start, step_seconds=step_seconds, swing_fraction=swing_fraction,
                footfalls=falls, plants=plants, swings=swings, end_seconds=round(last_land + 0.5 * step_seconds, 6))


def foot_at(sched: dict[str, Any], side: str, t: float) -> dict[str, Any]:
    """Where a foot is at a time: between plant ``from`` and plant ``to`` (equal when planted) with ``blend``
    (smoothstep, 0..1) and ``lift`` (0..1 of the clearance)."""
    plants = sched["plants"][side]
    for sw in sched["swings"][side]:
        if t < sw["lift"]:
            return {"from": sw["from"], "to": sw["from"], "blend": 0.0, "lift": 0.0, "planted": True}
        if t < sw["land"]:
            u = (t - sw["lift"]) / (sw["land"] - sw["lift"])
            return {"from": sw["from"], "to": sw["to"], "blend": _smooth(u), "lift": math.sin(math.pi * u),
                    "planted": False}
    k = len(plants) - 1
    return {"from": k, "to": k, "blend": 0.0, "lift": 0.0, "planted": True}


def _foot_sy(sched: dict[str, Any], side: str, t: float) -> tuple[float, float]:
    f = foot_at(sched, side, t)
    a, b = sched["plants"][side][f["from"]], sched["plants"][side][f["to"]]
    u = f["blend"]
    return a["s"] + (b["s"] - a["s"]) * u, a["yaw"] + (b["yaw"] - a["yaw"]) * u


def body_at(sched: dict[str, Any], t: float) -> dict[str, float]:
    """Pelvis travel and turn (the feet's average, smoothed over one step) and sway (+ toward the left foot)."""
    T = sched["step_seconds"]
    n = 12
    s = yaw = 0.0
    for i in range(n + 1):
        ti = t - T / 2 + T * i / n
        w = 0.5 if i in (0, n) else 1.0  # trapezoid
        for side in SIDES:
            fs, fy = _foot_sy(sched, side, ti)
            s += w * fs
            yaw += w * fy
    s /= 2 * n
    yaw /= 2 * n
    sway = 0.0
    for side in SIDES:  # while a foot swings the weight is on the other one
        for sw in sched["swings"][side]:
            if sw["lift"] <= t < sw["land"]:
                u = (t - sw["lift"]) / (sw["land"] - sw["lift"])
                sway += (1.0 if other(side) == "left" else -1.0) * math.sin(math.pi * u)
    if sched["pattern"] == "side":
        sway *= 0.5
    return {"s": s, "yaw": yaw, "sway": sway}


def arms_at(sched: dict[str, Any], t: float, body: dict[str, float] | None = None) -> dict[str, float]:
    """Arm swing, -1..1 (+ forward along the travel direction): opposite to the other side's foot."""
    if sched["pattern"] != "walk" or sched["advance"] <= 1e-9:
        return {side: 0.0 for side in SIDES}
    body = body or body_at(sched, t)
    half = 0.5 * sched["advance"]
    out = {}
    for side in SIDES:
        fs, _fy = _foot_sy(sched, other(side), t)
        # + = toward the character's front: walking backwards the arms swing the other way
        out[side] = max(-1.0, min(1.0, (fs - body["s"]) / half)) * sched["ahead"]
    return out


def sample(sched: dict[str, Any], times: Sequence[float]) -> list[dict[str, Any]]:
    out = []
    for t in times:
        body = body_at(sched, t)
        out.append({"t": t, "body": body, "feet": {side: foot_at(sched, side, t) for side in SIDES},
                    "arms": arms_at(sched, t, body)})
    return out


__all__ = ["WALK_DEFAULTS", "SIDES", "plan_steps", "schedule", "foot_at", "body_at", "arms_at", "sample", "other"]
