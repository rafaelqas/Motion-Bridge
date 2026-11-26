"""walk (schema 1.7, explicit footfalls 1.8, ground heights 1.9), run (1.11, ramped 1.12) and jump (1.12): the step
plan, pure Python (no Blender).

The host measures the character (leg length, where the feet are) and turns this plan into poses; everything here
is in "path space", relative to the walk's start: ``x`` forward and ``y`` toward the character's left (scene units)
are how far the character's transform has moved, ``yaw`` how far it has turned about the world's up axis (degrees,
+ toward the left). A footfall carries the transform of the foot it lands: the foot's own animated pose, moved by
(x, y, yaw). ``s`` is the same travel measured along the walk direction. ``z`` (1.9) is how far up the ground
under a footfall is from the ground under that foot at the start (0 on flat ground); the host measures it.

There are two ways to get footfalls, and everything after them is shared:

* ``plan_steps``: from an intent (a distance in a direction, a turn); the planner chooses the footfalls.
* ``plan_footfalls``: the footfalls the agent gave (the host converts "the left ankle lands here, facing this way"
  into x, y, yaw); nothing is chosen for the agent, everything is checked.

* **Footfalls.** Each foot starts planted at (s=0, yaw=0). In the ``walk`` pattern the feet alternate: the lead foot
  lands at ``a``, the other at ``2a`` ... the last advancing footfall lands at the full distance and a closing step
  brings the other foot beside it. In the ``side`` pattern (side-steps with the facing kept) the lead foot steps out
  and the other closes beside it, never crossing. A turn (toward the travel direction, or ``turn_deg``) is spread
  over the first footfalls, at most ``max_turn_per_step_deg`` each; turning on the spot is a walk of distance 0.
* **Timing.** Half a step to shift the weight, then one footfall every ``step_seconds``; the foot is in the air for ``swing_fraction`` of it (the rest is
  double support) and the walk ends half a step after the last landing, when the body has settled.
* **Body.** The pelvis travels with the average of the feet (height included), smoothed over one step (it starts
  and stops gently);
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
    "step_length": 0.65,  # leg lengths, distance between successive footfalls (schema 1.19: 0.8 overreached)
    "steps_per_second": 1.8,
    "swing_fraction": 0.8,
    "lift": 0.12,  # leg lengths, foot clearance at the middle of the swing
    "sway": 0.025,  # leg lengths
    "crouch": 0.02,  # leg lengths, the hips stay at least this much lower (knees never locked)
    "arm_swing_deg": 14.0,
    "foot_roll_deg": 25.0,  # heel-off before the foot lifts
    "max_turn_per_step_deg": 45.0,
    "lean_deg": 4.0,  # schema 1.19: the body leans forward from the hips at full walking speed
}
BODY_LEAD = 0.08  # of a step: how far ahead in time the body follows the feet (schema 1.19)
MIN_SWING_SECONDS = 0.12  # a foot cannot leave the ground and land again faster than this
# run (schema 1.11): the same footfalls, with a flight phase (both feet in the air) between them
RUN_DEFAULTS = {
    "step_length": 1.4,  # leg lengths
    "steps_per_second": 2.8,
    "contact_fraction": 0.4,  # of a step each foot is on the ground (the rest of the step is flight)
    "lift": 0.3,
    "sway": 0.015,
    "crouch": 0.04,
    "arm_swing_deg": 30.0,
    "foot_roll_deg": 30.0,
    "max_turn_per_step_deg": 30.0,
    "lean_deg": 8.0,
    "elbow_bend_deg": 80.0,
    "compress": 0.06,  # leg lengths the hips sink while a foot takes the landing
    "ramp_steps": 2,  # schema 1.12: the first and last strides are shorter (it speeds up and slows down)
}
LEG_METERS = 0.85  # gravity is scaled by the character's leg: a leg is taken as 0.85 m
GRAVITY = 9.81
MAX_APEX = 0.25  # leg lengths: the highest the body may fly between two footfalls
MIN_STANCE_SECONDS = 0.06  # a running foot must stay on the ground at least this long (two frames at 30 fps)


def max_flight_seconds() -> float:
    """The longest flight whose arc stays under MAX_APEX (the same for every size: gravity scales with the leg)."""
    return math.sqrt(8.0 * MAX_APEX * LEG_METERS / GRAVITY)


# jump (schema 1.12): both feet leave together and land together
JUMP_DEFAULTS = {
    "height": 0.2,  # leg lengths the body rises at the top of the flight
    "crouch_depth": 0.15,  # leg lengths the hips sink to load the jump and to take the landing
    "load_seconds": 0.4,
    "settle_seconds": 0.45,
    "tuck": 0.1,  # leg lengths the feet come up under the body in the air
    "arm_swing_deg": 40.0,
    "foot_roll_deg": 30.0,
}
MAX_JUMP_HEIGHT = 0.6  # leg lengths: the top of the flight above where the feet leave
MAX_JUMP_DISTANCE = 3.0  # leg lengths
MAX_JUMP_DROP = 1.0  # leg lengths: landing lower than where the feet leave (schema 1.13)
MAX_RUN_UP_SPEED = 2.4 * 3.0  # leg lengths per second: the fastest run-up (the longest run stride at 3 steps/s)
MIN_TAKEOFF_DEG = 20.0  # a jump flatter than this would need a run-up: refused
SIDE_STEP_SCALE = 0.45  # side-steps are shorter than the walking step
BACK_STEP_SCALE = 0.7


def _wrap(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


def _smooth(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * (3.0 - 2.0 * u)


def other(side: str) -> str:
    return "right" if side == "left" else "left"


def ramp_weights(m: int, ramp: int) -> list[float]:
    """Of the full stride, each of ``m`` advancing steps: the first and last ``ramp`` steps are shorter (a run
    speeds up and slows down), e.g. ramp 2: 0.5, 0.75, 1, ..., 1, 0.75, 0.5."""
    if ramp <= 0:
        return [1.0] * m
    return [min(1.0, (k + 1) / (ramp + 2), (m - k + 2) / (ramp + 2)) for k in range(1, m + 1)]


def plan_steps(distance: float, direction_deg: float, *, face: str = "travel", turn_deg: float = 0.0,
               step_length: float, max_turn_per_step_deg: float = 45.0, lead: str = "auto", ramp: int = 0,
               contact: float | None = None) -> dict[str, Any]:
    """Footfalls of a straight walk of ``distance`` (scene units) toward ``direction_deg`` (relative to the facing at
    the start: 0 forward, 90 left, 180 back, -90 right). ``step_length`` is in scene units.

    ``face``: "travel" turns the body toward the travel direction, "keep" keeps the facing (side-steps, steps back).
    ``turn_deg`` is added to the final facing (turning on the spot when the distance is 0).

    ``ramp`` (run, schema 1.12): the first and last ``ramp`` strides are shorter (``ramp_weights``) and, with
    ``contact`` (the run's contact fraction), their flights too: each footfall carries its own ``swing_fraction``
    (2 - its contact; the closing step has no flight), so the run speeds up from standing and slows down to a stop."""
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
    if pattern == "walk" and ramp > 0 and distance > 0:
        while sum(ramp_weights(m, ramp)) * a_max < distance - 1e-9:
            m += 1
    weights = ramp_weights(m, ramp) if pattern == "walk" else [1.0] * m
    advance = distance / sum(weights)  # the full stride (every stride when there is no ramp)
    footfalls: list[dict[str, Any]] = []

    def yaw_at(k: int) -> float:  # the turn is front-loaded: done after turn_steps footfalls
        return yaw_end * min(1.0, k / turn_steps) if turn_steps else 0.0

    dx, dy = math.cos(math.radians(direction)), math.sin(math.radians(direction))

    def fall(foot: str, s_: float, yaw: float) -> dict[str, Any]:
        return {"foot": foot, "s": s_, "x": s_ * dx, "y": s_ * dy, "yaw": yaw}

    if pattern == "side":
        for k in range(1, m + 1):
            for foot in (lead, other(lead)):
                footfalls.append(fall(foot, advance * k, yaw_at(k)))
    else:
        foot = lead
        s_ = 0.0
        for k in range(1, m + 1):
            s_ = distance if k == m else s_ + advance * weights[k - 1]
            footfalls.append(fall(foot, s_, yaw_at(k)))
            if contact is not None and ramp > 0:
                footfalls[-1]["swing_fraction"] = 2.0 - (1.0 - (1.0 - contact) * weights[k - 1])
            foot = other(foot)
        footfalls.append(fall(foot, distance, yaw_end))  # closing step, feet side by side
        if contact is not None and ramp > 0:
            footfalls[-1]["swing_fraction"] = 1.0  # no flight: the run has stopped
    return {"pattern": pattern, "lead": lead, "advance": advance, "ramp": ramp if pattern == "walk" else 0,
            "distance": distance, "direction_deg": direction,
            "yaw_end_deg": yaw_end, "face": face, "ahead": ahead, "footfalls": footfalls, "steps": len(footfalls)}


def plan_footfalls(footfalls: Sequence[dict[str, Any]], min_advance: float = 1e-6) -> dict[str, Any]:
    """A plan from explicit footfalls (``foot``, ``x``, ``y``, ``yaw``; optional ``land_seconds``/``swing_seconds``).

    Nothing is chosen here: the footfalls are kept as given, in order. ``advance`` (the typical distance between
    successive footfalls, which scales the arm swing) is 0 when the feet hardly travel (stepping in place)."""
    if not footfalls:
        raise MBError("INVALID_PARAMETER", "footfalls is empty.", {"field": "payload.footfalls"})
    falls, last = [], {side: (0.0, 0.0, 0.0) for side in SIDES}
    strides = []
    prev = (0.0, 0.0)
    for i, f in enumerate(footfalls):
        if f.get("foot") not in SIDES:
            raise MBError("INVALID_PARAMETER", "Each footfall needs foot 'left' or 'right'.",
                          {"field": f"payload.footfalls[{i}].foot"})
        x, y, yaw = float(f["x"]), float(f["y"]), float(f["yaw"])
        strides.append(math.hypot(x - prev[0], y - prev[1]))
        prev = (x, y)
        last[f["foot"]] = (x, y, yaw)
        falls.append(dict(f, x=x, y=y, yaw=yaw))
    ex = sum(v[0] for v in last.values()) / 2  # where the body ends: between the feet
    ey = sum(v[1] for v in last.values()) / 2
    yaw_end = sum(v[2] for v in last.values()) / 2
    distance = math.hypot(ex, ey)
    direction = math.degrees(math.atan2(ey, ex)) if distance > 1e-9 else 0.0
    dx, dy = math.cos(math.radians(direction)), math.sin(math.radians(direction))
    for f in falls:
        f["s"] = f["x"] * dx + f["y"] * dy
    advance = sum(strides) / len(strides)
    if advance < min_advance:
        advance = 0.0
    return {"pattern": "custom", "lead": falls[0]["foot"], "advance": advance, "distance": distance,
            "direction_deg": direction, "yaw_end_deg": yaw_end, "face": "custom",
            "ahead": math.cos(math.radians(direction - yaw_end)), "footfalls": falls, "steps": len(falls)}


def footfall_times(footfalls: Sequence[dict[str, Any]], start: float, step_seconds: float,
                   swing_fraction: float = WALK_DEFAULTS["swing_fraction"], run: bool = False) -> list[tuple[float, float]]:
    """(lift, land) of each footfall, checked: a walk always has a foot on the ground.

    A footfall without ``land_seconds`` lands one step after the previous one (the first after half a step of weight
    shift); without ``swing_seconds`` the foot is in the air ``swing_fraction`` of a step. Refused (INVALID_PARAMETER
    with ``reason``): footfalls out of order, a lift before the walk starts, a foot lifting before it has landed,
    both feet in the air at once, a swing faster than MIN_SWING_SECONDS. ``run``: both feet may be in the air (a
    flight), but not longer than ``max_flight_seconds()`` (``flight_too_long``), and a foot must stay on the ground at
    least MIN_STANCE_SECONDS (``stance_too_short``)."""
    if step_seconds <= 0:
        raise MBError("INVALID_PARAMETER", "The step time must be > 0.", {"field": "payload.steps_per_second"})
    out: list[tuple[float, float]] = []
    landed = {side: start for side in SIDES}  # when each foot last touched down
    prev_land = None
    for i, f in enumerate(footfalls):
        field = f"payload.footfalls[{i}]"
        own = float(f.get("swing_fraction", swing_fraction))  # a ramped run plans each footfall's own
        swing = float(f["swing_seconds"]) if f.get("swing_seconds") is not None else own * step_seconds
        if f.get("land_seconds") is not None:
            land = float(f["land_seconds"])
        elif prev_land is None:
            land = start + (0.5 + own) * step_seconds  # half a step to shift the weight first
        else:
            land = prev_land + step_seconds
        lift = land - swing

        def refuse(reason: str, message: str, **extra: Any) -> None:
            raise MBError("INVALID_PARAMETER", message, dict({"field": field, "reason": reason, "footfall": i,
                                                              "lift_seconds": round(lift, 4),
                                                              "land_seconds": round(land, 4)}, **extra))

        if swing < MIN_SWING_SECONDS - 1e-9:
            refuse("swing_too_fast", f"A foot needs at least {MIN_SWING_SECONDS} s in the air.",
                   action="give a longer swing_seconds or a later land_seconds")
        if prev_land is not None and land <= prev_land + 1e-9:
            refuse("not_in_order", "Footfalls must be listed in the order they land.", previous_land_seconds=prev_land)
        if lift < start - 1e-9:
            refuse("lift_before_start", "A foot would lift before start_seconds.", start_seconds=start)
        foot = f["foot"]
        if lift < landed[foot] - 1e-9:
            refuse("lift_before_landing", "This foot would lift before its previous step has landed.",
                   previous_land_seconds=round(landed[foot], 4))
        if run:
            if lift - landed[foot] < MIN_STANCE_SECONDS - 1e-9 and landed[foot] > start + 1e-9:
                refuse("stance_too_short", f"A running foot must stay on the ground at least {MIN_STANCE_SECONDS} s.",
                       stance_seconds=round(lift - landed[foot], 4),
                       action="land it earlier or lift it later (a larger contact_fraction)")
            flight = landed[other(foot)] - lift
            if flight > max_flight_seconds() + 1e-9:
                refuse("flight_too_long", "Both feet would stay in the air too long: the body would fly higher than "
                       "the legs can take.", flight_seconds=round(flight, 4),
                       max_flight_seconds=round(max_flight_seconds(), 4),
                       action="land the other foot sooner (more steps per second or a larger contact_fraction)")
        elif landed[other(foot)] > lift + 1e-9:
            refuse("both_feet_in_air", "Both feet would be in the air at once (that is a run or a jump, not a walk).",
                   other_foot_lands_seconds=round(landed[other(foot)], 4),
                   action="land the other foot first, or lift this one later; or use run")
        landed[foot] = land
        prev_land = land
        out.append((lift, land))
    return out


def schedule(plan: dict[str, Any], start: float, step_seconds: float,
             swing_fraction: float = WALK_DEFAULTS["swing_fraction"], run: dict[str, float] | None = None) -> dict[str, Any]:
    """Times of each footfall (lift and landing) and of the end of the walk; per foot, its plants in order.

    ``run`` ({"gravity": scene units/s^2, "compress": scene units}): the flights between footfalls follow a
    ballistic arc and the hips sink while a foot takes the landing (``bounce_at``)."""
    times = footfall_times(plan["footfalls"], start, step_seconds, swing_fraction, run is not None)
    plants: dict[str, list[dict[str, float]]] = {side: [{"t": start, "s": 0.0, "x": 0.0, "y": 0.0, "z": 0.0, "yaw": 0.0}]
                                                 for side in SIDES}
    swings: dict[str, list[dict[str, float]]] = {side: [] for side in SIDES}
    falls = []
    for f, (lift, land) in zip(plan["footfalls"], times):
        falls.append(dict(f, lift_seconds=round(lift, 6), land_seconds=round(land, 6)))
        swings[f["foot"]].append({"lift": lift, "land": land, "from": len(plants[f["foot"]]) - 1,
                                  "to": len(plants[f["foot"]])})
        plants[f["foot"]].append({"t": land, "s": f.get("s", 0.0), "x": f["x"], "y": f["y"], "z": f.get("z", 0.0),
                                  "yaw": f["yaw"]})
    last_land = max(f["land_seconds"] for f in falls)
    return dict(plan, start_seconds=start, step_seconds=step_seconds, swing_fraction=swing_fraction,
                footfalls=falls, plants=plants, swings=swings, end_seconds=round(last_land + 0.5 * step_seconds, 6),
                run=run)


LATE_FOOT = 0.35  # of settle_seconds: landing on one foot, the other comes down beside it this much later
FREE_FOOT_LIFT = 0.3  # of load_seconds: taking off from one foot, the other leaves the ground this early (schema 1.15)
GATHER = 0.4  # of a step: a two-foot take-off from a run brings the trailing foot down this long after the last stride
GATHER_STANCE = 0.5  # of a step: then both feet push together after this long on the ground
GATHER_KEEP = 0.5  # of the run's speed: a two-foot take-off brakes to this (the speed turns into height)


def _take_off(take_off: str, run_up: bool) -> str:
    """'both', 'left' or 'right' ('auto': from one foot after a run-up, from both standing)."""
    if take_off not in ("auto", "both", "left", "right"):
        raise MBError("INVALID_PARAMETER", "take_off is 'auto', 'both', 'left' or 'right'.",
                      {"field": "payload.take_off"})
    if take_off == "auto":
        return "one" if run_up else "both"
    return take_off


def _landing(land_on: str) -> list[str]:
    """The feet in the order they land: both together, or the one it lands on and then the other."""
    if land_on not in ("both", "left", "right"):
        raise MBError("INVALID_PARAMETER", "land_on is 'both', 'left' or 'right'.", {"field": "payload.land_on"})
    return list(SIDES) if land_on == "both" else [land_on, other(land_on)]


def plan_jump(distance: float, direction_deg: float, turn_deg: float, height: float, leg: float,
              land_on: str = "both", take_off: str = "auto") -> dict[str, Any]:
    """Both feet leave together and land together ``distance`` (scene units) toward ``direction_deg``, turned
    ``turn_deg``, the body rising ``height`` (scene units) at the top. ``leg``: the leg length (scene units).

    Refused (INVALID_PARAMETER with ``reason``): higher than MAX_JUMP_HEIGHT legs (``jump_too_high``), farther than
    MAX_JUMP_DISTANCE legs (``jump_too_long``), and farther than the height can carry (``takeoff_too_flat``: the
    take-off would be flatter than MIN_TAKEOFF_DEG; from standing a long jump needs height).

    ``take_off`` (schema 1.15) 'left' or 'right': that foot pushes off alone; the other leaves the ground early in the
    load (FREE_FOOT_LIFT of it) and the body carries it."""
    take = _take_off(take_off, False)
    if height <= 0:
        raise MBError("INVALID_PARAMETER", "height must be > 0.", {"field": "payload.height"})
    if distance < 0:
        raise MBError("INVALID_PARAMETER", "distance must be >= 0.", {"field": "payload.distance"})

    def refuse(reason: str, message: str, action: str, **extra: Any) -> None:
        raise MBError("INVALID_PARAMETER", message, dict({"field": "payload", "reason": reason, "action": action},
                                                         **extra))

    if height > MAX_JUMP_HEIGHT * leg + 1e-9:
        refuse("jump_too_high", "No body jumps that high from standing.", "a lower height",
               height_legs=round(height / leg, 3), max_height_legs=MAX_JUMP_HEIGHT)
    if distance > MAX_JUMP_DISTANCE * leg + 1e-9:
        refuse("jump_too_long", "No body jumps that far from standing.", "a shorter distance (or run)",
               distance_legs=round(distance / leg, 3), max_distance_legs=MAX_JUMP_DISTANCE)
    # a ballistic arc from the ground back to the ground: range / apex = 4 / tan(take-off angle)
    max_range = 4.0 * height / math.tan(math.radians(MIN_TAKEOFF_DEG))
    if distance > max_range + 1e-9:
        refuse("takeoff_too_flat", "That far needs a higher jump: the take-off would be too flat.",
               "a larger height or a shorter distance", distance_legs=round(distance / leg, 3),
               max_distance_legs=round(max_range / leg, 3),
               min_height_legs=round(distance * math.tan(math.radians(MIN_TAKEOFF_DEG)) / 4.0 / leg, 3))
    direction = _wrap(direction_deg)
    yaw = _wrap(turn_deg)
    dx, dy = math.cos(math.radians(direction)), math.sin(math.radians(direction))
    falls = [{"foot": side, "s": distance, "x": distance * dx, "y": distance * dy, "yaw": yaw}
             for side in _landing(land_on)]
    return {"pattern": "jump", "lead": "both", "advance": distance, "ramp": 0, "distance": distance, "land_on": land_on,
            "take_off": take, "together_from": 0,
            "direction_deg": direction, "yaw_end_deg": yaw, "face": "keep", "ahead": 1.0, "height": height,
            "footfalls": falls, "steps": 2}


def jump_flight(height: float, land_z: float, gravity: float, leg: float | None = None) -> dict[str, float]:
    """The flight of a jump that lands ``land_z`` higher (or lower) than it leaves: the body rises ``height`` above
    the higher of the two (scene units), so its top is ``height + max(0, land_z)`` above the take-off. Returns
    ``flight`` (seconds), ``v0`` (upward speed at the take-off) and ``apex``. With ``leg``, refused
    (INVALID_PARAMETER): a top higher than MAX_JUMP_HEIGHT legs (``jump_too_high``: a step that high plus the
    clearance), a landing more than MAX_JUMP_DROP legs lower (``drop_too_deep``)."""
    apex = height + max(0.0, land_z)
    if leg is not None:
        if apex > MAX_JUMP_HEIGHT * leg + 1e-9:
            raise MBError("INVALID_PARAMETER", "No body jumps that high from where it stands.",
                          {"field": "payload", "reason": "jump_too_high", "height_legs": round(apex / leg, 3),
                           "max_height_legs": MAX_JUMP_HEIGHT, "landing_up_legs": round(land_z / leg, 3),
                           "action": "a lower height, or a lower place to land (a step at a time)"})
        if -land_z > MAX_JUMP_DROP * leg + 1e-9:
            raise MBError("INVALID_PARAMETER", "The landing is too far down for the legs to take it.",
                          {"field": "payload", "reason": "drop_too_deep", "drop_legs": round(-land_z / leg, 3),
                           "max_drop_legs": MAX_JUMP_DROP, "action": "land on something higher"})
    up_t = math.sqrt(2.0 * apex / gravity)
    down_t = math.sqrt(2.0 * (apex - land_z) / gravity)
    return {"flight": up_t + down_t, "v0": gravity * up_t, "apex": apex}


def jump_schedule(plan: dict[str, Any], start: float, load: float, settle: float, gravity: float,
                  depth: float, land_z: float = 0.0, leg: float | None = None) -> dict[str, Any]:
    """Times of a jump: the hips sink ``depth`` and push for ``load`` seconds, both feet leave together, the body
    flies the arc whose top is the plan's height above the higher of take-off and landing (``jump_flight``; its time
    follows from the gravity), both feet land together ``land_z`` higher (schema 1.13: a step, a box, a drop) and the
    hips take the landing for ``settle`` seconds."""
    fl = jump_flight(plan["height"], land_z, gravity, leg)
    flight = fl["flight"]
    lift, land = start + load, start + load + flight
    plants = {side: [{"t": start, "s": 0.0, "x": 0.0, "y": 0.0, "z": 0.0, "yaw": 0.0}] for side in SIDES}
    swings: dict[str, list[dict[str, float]]] = {side: [] for side in SIDES}
    falls = []
    one = plan.get("land_on", "both") != "both"
    take = plan.get("take_off", "both")
    for i, f in enumerate(plan["footfalls"]):
        ld = land + (LATE_FOOT * settle if one and i == 1 else 0.0)  # on one foot: the other comes down after
        # from one foot (1.15): the other leaves the ground early in the load
        lf = start + FREE_FOOT_LIFT * load if take in SIDES and f["foot"] != take else lift
        falls.append(dict(f, lift_seconds=round(lf, 6), land_seconds=round(ld, 6)))
        swings[f["foot"]].append({"lift": lf, "land": ld, "from": 0, "to": 1})
        plants[f["foot"]].append({"t": ld, "s": f["s"], "x": f["x"], "y": f["y"], "z": land_z, "yaw": f["yaw"]})
    push = min(0.5 * load, 0.5 * settle, 0.2)  # the body starts moving before the feet leave and stops after landing
    return dict(plan, start_seconds=start, step_seconds=load, swing_fraction=1.0, footfalls=falls, plants=plants,
                swings=swings, end_seconds=round(land + settle, 6), run={"gravity": gravity, "compress": depth},
                jump={"lift": lift, "land": land, "load": load, "settle": settle, "depth": depth, "flight": flight,
                      "push": push, "land_z": land_z, "v0": fl["v0"], "apex": fl["apex"]})


RUN_UP_LEAD = 0.15  # of a stride: a running foot lands this far ahead of the body


def _travel(knots: Sequence[tuple[float, float]], t: float) -> float:
    """Distance covered by time t at a speed that goes linearly between the knots (t, v) (0 before the first)."""
    out = 0.0
    for (t0, v0), (t1, v1) in zip(knots, knots[1:]):
        if t <= t0:
            break
        te = min(t, t1)
        if t1 > t0:
            ve = v0 + (v1 - v0) * (te - t0) / (t1 - t0)
            out += (v0 + ve) / 2.0 * (te - t0)
    if t > knots[-1][0]:
        out += knots[-1][1] * (t - knots[-1][0])
    return out


def _path_at(path: Sequence[tuple[float, float, float, float]], s_: float) -> tuple[float, float, float]:
    """x, y, heading (degrees) of a path [(s, x, y, heading)] at travel s (straight on past its ends)."""
    if s_ <= path[0][0]:
        s0, x0, y0, h0 = path[0]
        return x0 + (s_ - s0) * math.cos(math.radians(h0)), y0 + (s_ - s0) * math.sin(math.radians(h0)), h0
    if s_ >= path[-1][0]:
        s0, x0, y0, h0 = path[-1]
        return x0 + (s_ - s0) * math.cos(math.radians(h0)), y0 + (s_ - s0) * math.sin(math.radians(h0)), h0
    lo, hi = 0, len(path) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if path[mid][0] <= s_ else (lo, mid)
    a, b = path[lo], path[hi]
    u = (s_ - a[0]) / (b[0] - a[0]) if b[0] > a[0] else 0.0
    return a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u, a[3] + (b[3] - a[3]) * u


def _curve(h0: float, h1: float, length: float, n: int = 400) -> list[tuple[float, float, float, float]]:
    """A path that starts heading h0 and turns smoothly to h1 over ``length`` of travel (degrees, + left)."""
    path = [(0.0, 0.0, 0.0, h0)]
    if length <= 1e-12:
        return path
    x = y = 0.0
    for i in range(1, n + 1):
        s0, s1 = length * (i - 1) / n, length * i / n
        hm = h0 + (h1 - h0) * _smooth((s0 + s1) / 2.0 / length)
        x += (s1 - s0) * math.cos(math.radians(hm))
        y += (s1 - s0) * math.sin(math.radians(hm))
        path.append((s1, x, y, h0 + (h1 - h0) * _smooth(s1 / length)))
    return path


def plan_run_jump(distance: float, direction_deg: float, turn_deg: float, height: float, leg: float,
                  run_up_steps: int, step_seconds: float, gravity: float, contact: float = RUN_DEFAULTS["contact_fraction"],
                  ramp: int = 2, max_turn_per_step_deg: float = 30.0, land_z: float = 0.0,
                  settle: float = JUMP_DEFAULTS["settle_seconds"], run_up_direction_deg: float | None = None,
                  land_on: str = "both", take_off: str = "auto", gather_seconds: float | None = None,
                  gather_stance_seconds: float | None = None, gather_keep: float = GATHER_KEEP) -> dict[str, Any]:
    """A running jump (schema 1.13): ``run_up_steps`` running strides toward ``direction_deg`` (the body turns to
    face it over the first ones), the last foot pushes off and both feet land together ``distance`` (scene units)
    past it, turned ``turn_deg`` more in the air.

    The body has one speed profile: it speeds up over the run-up (each stride ``ramp_weights`` of the full one, only
    at the start), keeps the speed in the air (ballistic) and slows down to a stop over most of ``settle`` after the
    landing. The feet follow the body: each running foot lands RUN_UP_LEAD of its stride ahead of it, and both feet
    land where the body stops. The full speed is the one that makes the push-off foot to the landing ``distance``.
    Times are relative to the start (``run_jump_schedule`` adds it).

    Schema 1.14: the run-up may start heading ``run_up_direction_deg`` (relative to the facing at the start) and curve
    to ``direction_deg`` by the push-off (the body turns with the path, at most ``max_turn_per_step_deg`` a stride);
    ``land_on`` 'left' or 'right' lands on that foot and brings the other down beside it LATE_FOOT of ``settle`` later.

    Refused (INVALID_PARAMETER with ``reason``): a run-up faster than MAX_RUN_UP_SPEED legs per second
    (``jump_too_long``: the distance needs more speed than legs give; a higher jump flies longer), a run-up too short to
    turn the body to the jump's direction (``run_up_too_short``), and what ``jump_flight`` refuses.

    ``take_off`` (schema 1.15): 'left' or 'right' makes that foot the last stride's (the push-off); 'both' brings the
    trailing foot down beside it GATHER of a step later and both push together after GATHER_STANCE of a step on the
    ground (the hips sink and the arms go back meanwhile); 'auto' pushes off the last stride's foot.

    Schema 1.16, the gather is controlled: ``gather_seconds`` (from the last stride's landing to the trailing foot's;
    default GATHER of a step), ``gather_stance_seconds`` (both feet on the ground; default GATHER_STANCE of a step) and
    ``gather_keep`` (of the run's speed the body keeps through the gather and the flight). Refused: a trailing foot
    that would swing faster than MIN_SWING_SECONDS (``gather_too_fast``), both feet on the ground less than
    MIN_STANCE_SECONDS (``stance_too_short``)."""
    take = _take_off(take_off, True)
    if run_up_steps < 1:
        raise MBError("INVALID_PARAMETER", "run_up_steps must be >= 1.", {"field": "payload.run_up_steps"})
    if height <= 0:
        raise MBError("INVALID_PARAMETER", "height must be > 0.", {"field": "payload.height"})
    if distance <= 0:
        raise MBError("INVALID_PARAMETER", "A running jump needs a distance > 0.", {"field": "payload.distance"})
    fl = jump_flight(height, land_z, gravity, leg)
    T = step_seconds
    weights = [min(1.0, (k + 1) / (ramp + 2)) if ramp > 0 else 1.0 for k in range(1, run_up_steps + 1)]
    dummy = [{"foot": "left" if k % 2 == 0 else "right",
              "swing_fraction": 2.0 - (1.0 - (1.0 - contact) * weights[k])} for k in range(run_up_steps)]
    times = footfall_times(dummy, 0.0, T, 2.0 - contact, run=True)
    gather = None
    if take == "both":
        g_s = GATHER * T if gather_seconds is None else float(gather_seconds)
        gs_s = GATHER_STANCE * T if gather_stance_seconds is None else float(gather_stance_seconds)
        gather = times[-1][1] + g_s
        trailing_from = times[-2][1] + contact * T if run_up_steps >= 2 else gather - T
        if gather - trailing_from < MIN_SWING_SECONDS - 1e-9:
            raise MBError("INVALID_PARAMETER", "The trailing foot cannot come down that soon after the last stride.",
                          {"field": "payload.gather_seconds", "reason": "gather_too_fast",
                           "swing_seconds": round(gather - trailing_from, 4), "min_swing_seconds": MIN_SWING_SECONDS,
                           "min_gather_seconds": round(MIN_SWING_SECONDS - (times[-1][1] - trailing_from), 4),
                           "action": "a longer gather_seconds"})
        if gs_s < MIN_STANCE_SECONDS - 1e-9:
            raise MBError("INVALID_PARAMETER", "Both feet must stay on the ground a moment to push together.",
                          {"field": "payload.gather_stance_seconds", "reason": "stance_too_short",
                           "stance_seconds": round(gs_s, 4), "min_stance_seconds": MIN_STANCE_SECONDS,
                           "action": "a longer gather_stance_seconds"})
    # the push-off foot leaves after its time on the ground; from both feet, after the gather's
    lift = gather + gs_s if gather is not None else times[-1][1] + contact * T
    land = lift + fl["flight"]
    stop = land + 0.8 * settle

    def knots(v: float) -> list[tuple[float, float]]:
        ks = [(0.0, 0.0), (times[0][0], 0.0)]
        ks += [(ld, v * w) for (_l, ld), w in zip(times, weights)]
        if gather is not None:  # both feet down: it brakes, and flies at the slower speed
            vk = v * weights[-1] * gather_keep
            ks += [(gather, vk), (lift, vk), (land, vk), (stop, 0.0)]
            return ks
        ks += [(lift, v * weights[-1]), (land, v * weights[-1]), (stop, 0.0)]
        return ks

    # the jump's distance is linear in the speed: from the push-off foot (lands RUN_UP_LEAD ahead of the body) to
    # where the body stops
    k1 = knots(1.0)
    unit = (_travel(k1, stop) - _travel(k1, times[-1][1])) - RUN_UP_LEAD * T * weights[-1]
    speed = distance / unit
    if speed > MAX_RUN_UP_SPEED * leg + 1e-9:
        raise MBError("INVALID_PARAMETER", "That far needs a faster run-up than legs give.",
                      {"field": "payload", "reason": "jump_too_long", "speed_legs_per_second": round(speed / leg, 3),
                       "max_speed_legs_per_second": MAX_RUN_UP_SPEED,
                       "max_distance": round(MAX_RUN_UP_SPEED * leg * unit, 6),
                       "action": "a shorter distance, a higher jump (it flies longer) or more run-up steps"})
    ks = knots(speed)
    direction = _wrap(direction_deg)
    start_dir = direction if run_up_direction_deg is None else _wrap(run_up_direction_deg)
    h1 = start_dir + _wrap(direction - start_dir)  # the shorter way round
    wish = _curve(start_dir, h1, _travel(ks, lift))  # the heading asked for: it curves to the jump's direction
    # the body faces where it runs: per stride it turns toward the wished heading, at most max_turn_per_step_deg, and
    # the path follows the facing (a runner does not go sideways)
    ss = [_travel(ks, times[k][1]) + RUN_UP_LEAD * speed * T * weights[k] for k in range(run_up_steps)]
    yaws, yaw = [], 0.0
    for s_ in ss:
        yaw += max(-max_turn_per_step_deg, min(max_turn_per_step_deg, _path_at(wish, s_)[2] - yaw))
        yaws.append(yaw)
    knots_h = [(0.0, 0.0)] + list(zip(ss, yaws))
    path = [(0.0, 0.0, 0.0, 0.0)]
    n_ = 400
    end_s = ss[-1]
    x_ = y_ = 0.0
    for i in range(1, n_ + 1):
        s0, s1 = end_s * (i - 1) / n_, end_s * i / n_
        sm = (s0 + s1) / 2.0
        j = max(q for q in range(len(knots_h)) if knots_h[q][0] <= sm) if sm > 0 else 0
        a_, b_ = knots_h[j], knots_h[min(j + 1, len(knots_h) - 1)]
        hm = a_[1] + (b_[1] - a_[1]) * ((sm - a_[0]) / (b_[0] - a_[0]) if b_[0] > a_[0] else 0.0)
        x_ += (s1 - s0) * math.cos(math.radians(hm))
        y_ += (s1 - s0) * math.sin(math.radians(hm))
        path.append((s1, x_, y_, hm))
    path.append((end_s + 1e-9, x_, y_, yaws[-1]))
    falls = []
    # the last stride is the push-off foot's
    foot = ("left" if take not in SIDES else (take if run_up_steps % 2 == 1 else other(take)))
    for k, (s_, yaw) in enumerate(zip(ss, yaws), start=1):
        x_, y_, _h = _path_at(path, s_)
        falls.append({"foot": foot, "s": s_, "x": x_, "y": y_, "yaw": yaw,
                      "swing_fraction": 2.0 - (1.0 - (1.0 - contact) * weights[k - 1])})
        foot = other(foot)
    if abs(yaw - h1) > 1.0:
        raise MBError("INVALID_PARAMETER", "The run-up is too short to turn the body to the jump's direction.",
                      {"field": "payload.run_up_steps", "reason": "run_up_too_short", "facing_deg": round(yaw, 2),
                       "jump_direction_deg": round(h1, 2), "max_turn_per_step_deg": max_turn_per_step_deg,
                       "action": "more run_up_steps, or a run-up that starts closer to the jump's direction"})
    take_off_s = falls[-1]["s"]
    if gather is not None:  # the trailing foot comes down beside the push-off foot
        falls.append(dict({k_: v_ for k_, v_ in falls[-1].items() if k_ != "swing_fraction"}, foot=foot))
    s_land = _travel(ks, stop)
    yaw_land = _wrap(h1 + turn_deg)
    lx, ly, _h = _path_at(path, s_land)
    order = [foot, other(foot)] if land_on == "both" else _landing(land_on)  # the trailing foot is already in the air
    for side in order:
        falls.append({"foot": side, "s": s_land, "x": lx, "y": ly, "yaw": yaw_land, "z": land_z})
    tx, ty = falls[run_up_steps - 1]["x"], falls[run_up_steps - 1]["y"]
    together = run_up_steps + (1 if gather is not None else 0)
    return {"pattern": "jump", "lead": falls[0]["foot"], "advance": speed * T, "ramp": ramp,
            "distance": math.hypot(lx, ly), "path_length": s_land, "land_on": land_on, "together_from": together,
            "take_off": "both" if gather is not None else falls[run_up_steps - 1]["foot"],
            "gather_rel": gather, "gather_keep": gather_keep if gather is not None else None,
            "path": path, "run_up_direction_deg": start_dir, "jump_distance_straight": math.hypot(lx - tx, ly - ty),
            "direction_deg": direction, "yaw_end_deg": yaw_land, "face": "travel", "ahead": 1.0, "height": height,
            "footfalls": falls, "steps": len(falls), "run_up_steps": run_up_steps, "take_off_s": take_off_s,
            "jump_distance": s_land - take_off_s, "run_up_speed": speed, "knots": ks, "lift_rel": lift,
            "land_rel": land, "settle": settle}


def run_jump_schedule(plan: dict[str, Any], start: float, step_seconds: float, contact: float, gravity: float,
                      compress: float, depth: float, settle: float, land_z: float = 0.0,
                      leg: float | None = None) -> dict[str, Any]:
    """Times of a running jump (``plan_run_jump``, whose times are relative): the run-up footfalls as a run, the
    push-off foot leaves after its time on the ground, both feet land together after the flight and the hips take
    the landing for ``settle`` seconds."""
    n = plan["run_up_steps"]
    times = footfall_times(plan["footfalls"][:n], start, step_seconds, 2.0 - contact, run=True)
    fl = jump_flight(plan["height"], land_z, gravity, leg)
    lift = start + plan["lift_rel"]
    land = lift + fl["flight"]
    pushoff = plan["footfalls"][n - 1]["foot"]
    trailing_lift = min(lift, times[-2][1] + contact * step_seconds) if n >= 2 else lift
    one = plan.get("land_on", "both") != "both"
    landing = []
    gather = plan.get("gather_rel")
    if gather is not None:  # the trailing foot comes down beside the push-off foot; then both push together
        g_land = start + gather
        g_lift = min(trailing_lift, g_land - MIN_SWING_SECONDS) if n >= 2 else max(start, g_land - step_seconds)
        landing.append((g_lift, g_land))
    for i, f in enumerate(plan["footfalls"][plan["together_from"]:]):
        lf = lift if (f["foot"] == pushoff or gather is not None) else trailing_lift
        landing.append((lf, land + (LATE_FOOT * settle if one and i == 1 else 0.0)))
    plants: dict[str, list[dict[str, float]]] = {side: [{"t": start, "s": 0.0, "x": 0.0, "y": 0.0, "z": 0.0, "yaw": 0.0}]
                                                 for side in SIDES}
    swings: dict[str, list[dict[str, float]]] = {side: [] for side in SIDES}
    falls = []
    for f, (lf, ld) in zip(plan["footfalls"], list(times) + landing):
        falls.append(dict(f, lift_seconds=round(lf, 6), land_seconds=round(ld, 6)))
        swings[f["foot"]].append({"lift": lf, "land": ld, "from": len(plants[f["foot"]]) - 1,
                                  "to": len(plants[f["foot"]])})
        plants[f["foot"]].append({"t": ld, "s": f.get("s", 0.0), "x": f["x"], "y": f["y"], "z": f.get("z", 0.0),
                                  "yaw": f["yaw"]})
    return dict(plan, start_seconds=start, step_seconds=step_seconds, swing_fraction=2.0 - contact, footfalls=falls,
                plants=plants, swings=swings, end_seconds=round(land + settle, 6),
                run={"gravity": gravity, "compress": compress},
                jump={"lift": lift, "land": land, "load": 0.0, "settle": settle, "depth": depth, "flight": fl["flight"],
                      "push": 0.0, "land_z": land_z, "v0": fl["v0"], "apex": fl["apex"], "run_up": True,
                      "gather": (start + gather) if gather is not None else None})


def jump_travel(sched: dict[str, Any], t: float) -> float:
    """0..1: how far the body has gone of a jump's travel. It speeds up over the end of the push, goes at a constant
    speed in the air (ballistic) and slows down as the landing is taken."""
    j = sched["jump"]
    p = j["push"]
    a, b = j["lift"] - p, j["land"] + p
    span = j["flight"] + p  # at speed v the body covers v p / 2 speeding up, v T flying and v p / 2 slowing down
    if t <= a:
        return 0.0
    if t >= b:
        return 1.0
    if t < j["lift"]:
        return (t - a) ** 2 / (2.0 * p) / span
    if t <= j["land"]:
        return (0.5 * p + (t - j["lift"])) / span
    return 1.0 - (b - t) ** 2 / (2.0 * p) / span


def _on_ground(sched: dict[str, Any], side: str, t: float) -> tuple[float, float] | None:
    """The interval this foot is planted in around ``t`` (None while it swings)."""
    lo = sched["start_seconds"]
    for sw in sched["swings"][side]:
        if t < sw["lift"]:
            return lo, sw["lift"]
        if t < sw["land"]:
            return None
        lo = sw["land"]
    return lo, math.inf


def bounce_at(sched: dict[str, Any], t: float) -> float:
    """The run's vertical motion of the body (scene units, + up): a ballistic arc while both feet are in the air
    (z = g (t - a)(b - t) / 2: it leaves and lands at 0 and peaks g T^2 / 8), and a dip of ``compress`` while a single
    foot takes the landing (a sine over its time on the ground). 0 for a walk."""
    run = sched.get("run")
    if not run:
        return 0.0
    j = sched.get("jump")
    if j and j.get("run_up"):  # the run-up is a run; the flight and the landing are the body's (body_at)
        if t >= j["lift"]:
            return 0.0
    elif j:  # load (sink and push up), fly, take the landing (sink and come back up); the landing height included
        lz = j.get("land_z", 0.0)
        if t <= sched["start_seconds"]:
            return 0.0
        if t >= sched["end_seconds"]:
            return lz
        if t < j["lift"]:
            return -j["depth"] * math.sin(math.pi * (t - sched["start_seconds"]) / j["load"])
        if t < j["land"]:
            a = t - j["lift"]
            return j.get("v0", run["gravity"] * j["flight"] / 2.0) * a - run["gravity"] * a * a / 2.0
        return lz - j["depth"] * math.sin(math.pi * (t - j["land"]) / j["settle"])
    ground = {side: _on_ground(sched, side, t) for side in SIDES}
    if all(g is None for g in ground.values()):
        a = max(sw["lift"] for side in SIDES for sw in sched["swings"][side] if sw["lift"] <= t)
        b = min(sw["land"] for side in SIDES for sw in sched["swings"][side] if sw["land"] > t)
        return run["gravity"] * (t - a) * (b - t) / 2.0
    down = [g for g in ground.values() if g is not None]
    if len(down) == 1 and math.isfinite(down[0][1]) and down[0][0] > sched["start_seconds"] + 1e-9:
        a, b = down[0]
        return -run["compress"] * math.sin(math.pi * (t - a) / (b - a))
    return 0.0


def foot_at(sched: dict[str, Any], side: str, t: float) -> dict[str, Any]:
    """Where a foot is at a time: between plant ``from`` and plant ``to`` (equal when planted) with ``blend``
    (smoothstep, 0..1), ``lift`` (0..1 of the clearance) and ``u`` (0..1 of the swing time)."""
    plants = sched["plants"][side]
    for sw in sched["swings"][side]:
        if t < sw["lift"]:
            return {"from": sw["from"], "to": sw["from"], "blend": 0.0, "lift": 0.0, "u": 0.0, "planted": True}
        if t < sw["land"]:
            u = (t - sw["lift"]) / (sw["land"] - sw["lift"])
            return {"from": sw["from"], "to": sw["to"], "blend": _smooth(u), "lift": math.sin(math.pi * u),
                    "u": u, "planted": False}
    k = len(plants) - 1
    return {"from": k, "to": k, "blend": 0.0, "lift": 0.0, "u": 0.0, "planted": True}


def swing_rise(u: float, rise: float) -> float:
    """0..1: how much of the height change a swing has made at ``u``. Stepping up the foot rises first and then
    moves over (it clears the step's edge); stepping down it moves over first and then goes down."""
    if rise > 0:
        return _smooth(u / 0.6)
    if rise < 0:
        return _smooth((u - 0.4) / 0.6)
    return _smooth(u)


def _foot_xy(sched: dict[str, Any], side: str, t: float) -> tuple[float, float, float, float]:
    """x, y, yaw, z of a foot at a time."""
    f = foot_at(sched, side, t)
    a, b = sched["plants"][side][f["from"]], sched["plants"][side][f["to"]]
    u = f["blend"]
    za, zb = a.get("z", 0.0), b.get("z", 0.0)
    return (a["x"] + (b["x"] - a["x"]) * u, a["y"] + (b["y"] - a["y"]) * u, a["yaw"] + (b["yaw"] - a["yaw"]) * u,
            za + (zb - za) * swing_rise(f["u"], zb - za))


def _run_jump_body(sched: dict[str, Any], t: float) -> dict[str, float]:
    """A running jump's body: its travel from the plan's speed profile (``plan_run_jump``: it speeds up, keeps the
    speed in the air, slows down after the landing), its facing and the run's bounce from the feet up to the
    push-off, a ballistic arc in the air and then it takes the landing, sinking and standing up at its height."""
    j = sched["jump"]
    gen = _body_feet(sched, t)
    s_ = _travel(sched["knots"], t - sched["start_seconds"])
    x_, y_, _h = _path_at(sched["path"], s_)
    out = dict(gen, x=x_, y=y_, s=s_)
    a, b = j["lift"], j["land"]
    g = j.get("gather")
    if g is not None and g < t <= a:  # both feet down before a two-foot take-off: the hips sink and push
        out["z"] = gen["z"] - 0.5 * j["depth"] * math.sin(math.pi * (t - g) / (a - g))
    if a < t < b:
        dt = t - a
        out["z"] = _body_feet(sched, a)["z"] + j["v0"] * dt - sched["run"]["gravity"] * dt * dt / 2.0
        out["sway"] = 0.0
    elif b <= t < sched["end_seconds"]:
        out["z"] = j["land_z"] - j["depth"] * math.sin(math.pi * (t - b) / j["settle"])
    elif t >= sched["end_seconds"]:
        out["z"] = j["land_z"]
    return out


def body_at(sched: dict[str, Any], t: float) -> dict[str, float]:
    """Pelvis travel (x, y, z; ``s`` along the walk direction) and turn (the feet's average, smoothed over one step)
    and sway (+ toward the left foot)."""
    j = sched.get("jump")
    if j and j.get("run_up"):
        return _run_jump_body(sched, t)
    if j:
        w = jump_travel(sched, t)
        d = math.radians(sched["direction_deg"])
        x, y = sched["distance"] * math.cos(d) * w, sched["distance"] * math.sin(d) * w
        return {"x": x, "y": y, "z": bounce_at(sched, t), "s": sched["distance"] * w,
                "yaw": sched["yaw_end_deg"] * w, "sway": 0.0}
    return _body_feet(sched, t)


def _body_feet(sched: dict[str, Any], t: float) -> dict[str, float]:
    """The body from the feet: their average over one step, the sway and the run's bounce."""
    T = sched["step_seconds"]
    n = 12
    x = y = yaw = z = 0.0
    # the body goes a little ahead of where the feet have been (schema 1.19): over the new foot as it lands
    lead = 0.0
    if not sched.get("jump"):  # none at the very start and end: the body leaves and settles exactly where it stands
        t0, t1 = sched.get("start_seconds", t), sched.get("end_seconds", t)
        lead = BODY_LEAD * T * _smooth((t - t0) / T) * _smooth((t1 - t) / T)
    for i in range(n + 1):
        ti = t + lead - T / 2 + T * i / n
        w = 0.5 if i in (0, n) else 1.0  # trapezoid
        for side in SIDES:
            fx, fy, fyaw, fz = _foot_xy(sched, side, ti)
            x += w * fx
            y += w * fy
            yaw += w * fyaw
            z += w * fz
    x /= 2 * n
    y /= 2 * n
    yaw /= 2 * n
    z /= 2 * n
    d = math.radians(sched["direction_deg"])
    sway = 0.0
    for side in SIDES:  # while a foot swings the weight is on the other one
        for sw in sched["swings"][side]:
            if sw["lift"] <= t < sw["land"]:
                u = (t - sw["lift"]) / (sw["land"] - sw["lift"])
                sway += (1.0 if other(side) == "left" else -1.0) * math.sin(math.pi * u)
    if sched["pattern"] == "side":
        sway *= 0.5
    z += bounce_at(sched, t)
    return {"x": x, "y": y, "z": z, "s": x * math.cos(d) + y * math.sin(d), "yaw": yaw, "sway": sway}


def arms_at(sched: dict[str, Any], t: float, body: dict[str, float] | None = None) -> dict[str, float]:
    """Arm swing, -1..1 (+ toward the character's front): an arm goes forward while the other side's foot is ahead
    of the body (walking backwards, the arms swing the other way). A jump: the arms go back while the hips load,
    swing forward through the take-off, stay up in the air and come down as the landing is taken."""
    j = sched.get("jump")
    if j and j.get("run_up"):  # the run's swing up to the push-off, then up through the flight and down to land
        g = j.get("gather")
        if g is not None and g <= t < j["lift"]:  # a two-foot take-off: back while the hips sink, forward to push
            u = (t - g) / (j["lift"] - g)
            prof = -_smooth(u / 0.6) if u < 0.6 else -1.0 + 2.0 * _smooth((u - 0.6) / 0.4)
            before = _arms_steps(sched, g)
            w = _smooth(u / 0.3)
            return {side: before[side] * (1.0 - w) + prof * w for side in SIDES}
        if t < j["lift"]:
            return _arms_steps(sched, t, body)
        start_v = {side: 1.0 for side in SIDES} if g is not None else _arms_steps(sched, j["lift"])
        if t < j["land"]:
            u = (t - j["lift"]) / j["flight"]
            target = 1.0 - 0.4 * _smooth(u)
            w = _smooth(u / 0.3)
            return {side: start_v[side] * (1.0 - w) + target * w for side in SIDES}
        v = 0.6 * (1.0 - _smooth((t - j["land"]) / j["settle"]))
        return {side: v for side in SIDES}
    if j:
        t0 = sched["start_seconds"]
        if t < j["lift"]:
            u = max(0.0, (t - t0) / j["load"])
            v = -_smooth(u / 0.6) if u < 0.6 else -1.0 + 2.0 * _smooth((u - 0.6) / 0.4)
        elif t < j["land"]:
            v = 1.0 - 0.4 * _smooth((t - j["lift"]) / j["flight"])
        else:
            v = 0.6 * (1.0 - _smooth((t - j["land"]) / j["settle"]))
        return {side: v for side in SIDES}
    return _arms_steps(sched, t, body)


def _arms_steps(sched: dict[str, Any], t: float, body: dict[str, float] | None = None) -> dict[str, float]:
    if sched["pattern"] == "side" or sched["advance"] <= 1e-9:
        return {side: 0.0 for side in SIDES}
    body = body or _body_feet(sched, t)
    half = 0.5 * sched["advance"]
    yaw = math.radians(body["yaw"])
    out = {}
    for side in SIDES:
        fx, fy, _fyaw, _fz = _foot_xy(sched, other(side), t)
        ahead = (fx - body["x"]) * math.cos(yaw) + (fy - body["y"]) * math.sin(yaw)
        out[side] = max(-1.0, min(1.0, ahead / half))
    return out


def sample(sched: dict[str, Any], times: Sequence[float]) -> list[dict[str, Any]]:
    out = []
    for t in times:
        body = body_at(sched, t)
        out.append({"t": t, "body": body, "feet": {side: foot_at(sched, side, t) for side in SIDES},
                    "arms": arms_at(sched, t, body)})
    return out


__all__ = ["WALK_DEFAULTS", "SIDES", "MIN_SWING_SECONDS", "RUN_DEFAULTS", "JUMP_DEFAULTS", "max_flight_seconds",
           "bounce_at", "ramp_weights", "plan_jump", "jump_schedule", "jump_travel", "jump_flight", "plan_run_jump",
           "run_jump_schedule", "plan_steps", "plan_footfalls", "footfall_times", "schedule", "foot_at", "swing_rise", "body_at", "arms_at", "sample", "other"]
