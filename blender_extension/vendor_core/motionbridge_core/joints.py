"""The body as sliders (schema 1.19): joint names, axes, limits, key interpolation and the fixes for what the host
refuses. Pure Python; the host turns slider values into bone rotations (``joint_solver`` in the adapter).

Every slider is measured from a neutral body (standing straight, arms and legs hanging down, feet forward), so the
same values mean the same pose on any rig. Joints and their axes (degrees, shifts in leg lengths):

* ``pelvis``: forward, side, twist, shift_forward, shift_left, shift_up (the shifts from where it stands at rest;
  shift_forward / shift_left are also how the body travels);
* ``spine``, ``neck``, ``head``: forward, side (+ left), twist (+ left), shared along the chain;
* ``clavicle_<side>``: up, forward;
* ``upper_arm_<side>``, ``thigh_<side>``, ``hand_<side>``: forward, out (+ away from the body), twist (+ outward);
* ``forearm_<side>``: bend (0 straight, folds forward), twist; ``shin_<side>``: bend (folds back);
* ``foot_<side>``: up (+ toes up), out (+ toes outward).
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from .errors import MBError

AXES = {"pelvis": ("forward", "side", "twist", "shift_forward", "shift_left", "shift_up"),
        "chain": ("forward", "side", "twist"), "limb": ("forward", "out", "twist"), "hand": ("forward", "out", "twist"),
        "hinge": ("bend", "twist"), "shin": ("bend",), "foot": ("up", "out"), "clavicle": ("up", "forward")}
INF = 1e9
# a human's range (the rig may say otherwise: payload.limits)
LIMITS = {
    "pelvis": {"forward": (-30, 45), "side": (-20, 20), "twist": (-45, 45), "shift_forward": (-INF, INF),
               "shift_left": (-INF, INF), "shift_up": (-0.6, 0.3)},
    "spine": {"forward": (-30, 80), "side": (-40, 40), "twist": (-45, 45)},
    "neck": {"forward": (-40, 50), "side": (-35, 35), "twist": (-60, 60)},
    "head": {"forward": (-30, 30), "side": (-25, 25), "twist": (-30, 30)},
    "clavicle": {"up": (-15, 40), "forward": (-25, 25)},
    "upper_arm": {"forward": (-60, 180), "out": (-35, 180), "twist": (-90, 90)},
    "forearm": {"bend": (0, 150), "twist": (-90, 90)},
    "hand": {"forward": (-80, 80), "out": (-30, 40), "twist": (-20, 20)},
    "thigh": {"forward": (-30, 125), "out": (-25, 60), "twist": (-45, 45)},
    "shin": {"bend": (0, 150)},
    "foot": {"up": (-50, 30), "out": (-30, 30)},
}
MAX_STEP_DEG = 30.0
TIME_MARGIN = 1.35


def family(name: str) -> str:
    """``upper_arm_left`` -> ``upper_arm``."""
    for suffix in ("_left", "_right"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def joint_axes(entry: dict[str, Any]) -> tuple[str, ...]:
    return AXES["shin" if family(entry["name"]) == "shin" else entry["type"]]


def joint_table(pelvis: str | None, legs: dict[str, list[str]], spine: Sequence[str], neck: Sequence[str],
                head: str | None, arms: dict[str, dict[str, str | None]]) -> list[dict[str, Any]]:
    """The joints a rig has, parents first: {name, type, side, bones, hinge}."""
    out: list[dict[str, Any]] = []
    if pelvis:
        out.append({"name": "pelvis", "type": "pelvis", "side": "center", "bones": [pelvis]})
    if spine:
        out.append({"name": "spine", "type": "chain", "side": "center", "bones": list(spine)})
    if neck:
        out.append({"name": "neck", "type": "chain", "side": "center", "bones": list(neck)})
    if head:
        out.append({"name": "head", "type": "chain", "side": "center", "bones": [head]})
    for side in ("left", "right"):
        a = arms.get(side) or {}
        if a.get("clavicle"):
            out.append({"name": f"clavicle_{side}", "type": "clavicle", "side": side, "bones": [a["clavicle"]]})
    for side in ("left", "right"):
        a = arms.get(side) or {}
        if a.get("upper"):
            out.append({"name": f"upper_arm_{side}", "type": "limb", "side": side, "bones": [a["upper"]]})
        if a.get("upper") and a.get("fore"):
            out.append({"name": f"forearm_{side}", "type": "hinge", "side": side, "bones": [a["fore"]], "hinge": "forward"})
        if a.get("fore") and a.get("hand"):
            out.append({"name": f"hand_{side}", "type": "hand", "side": side, "bones": [a["hand"]]})
    for side in ("left", "right"):
        if side in legs:
            thigh, shin, foot = legs[side]
            out += [{"name": f"thigh_{side}", "type": "limb", "side": side, "bones": [thigh]},
                    {"name": f"shin_{side}", "type": "hinge", "side": side, "bones": [shin], "hinge": "back"},
                    {"name": f"foot_{side}", "type": "foot", "side": side, "bones": [foot]}]
    return out


def limits_for(table: list[dict[str, Any]], overrides: dict[str, Any] | None) -> dict[str, dict[str, tuple[float, float]]]:
    """Per joint and axis, [min, max]: the human range, or what payload.limits says for the joint (or its family)."""
    overrides = overrides or {}
    out = {}
    for j in table:
        fam = family(j["name"])
        lim = {a: tuple(LIMITS.get(fam, {}).get(a, (-180, 180))) for a in joint_axes(j)}
        for key in (fam, j["name"]):
            for a, v in (overrides.get(key) or {}).items():
                if a in lim:
                    lim[a] = (float(v[0]), float(v[1]))
        out[j["name"]] = lim
    return out


def check_names(keys: list[dict[str, Any]], table: list[dict[str, Any]], contacts: list[dict[str, Any]]) -> None:
    by = {j["name"]: j for j in table}
    for i, k in enumerate(keys):
        for name, vals in (k.get("joints") or {}).items():
            if name not in by:
                raise MBError("INVALID_PARAMETER", f"This rig has no joint {name!r}.",
                              {"field": f"payload.keys[{i}].joints.{name}", "joints": sorted(by)})
            axes = joint_axes(by[name])
            for a in vals:
                if a not in axes:
                    raise MBError("INVALID_PARAMETER", f"{name} has no slider {a!r} (it has {', '.join(axes)}).",
                                  {"field": f"payload.keys[{i}].joints.{name}.{a}", "axes": list(axes)})
    for i in range(1, len(keys)):
        if keys[i]["seconds"] <= keys[i - 1]["seconds"] + 1e-9:
            raise MBError("INVALID_PARAMETER", "keys must be in time order, each after the one before.",
                          {"field": f"payload.keys[{i}].seconds"})
    legs = {j["side"] for j in table if family(j["name"]) == "thigh"}
    for i, c in enumerate(contacts):
        if "seat" in c:
            if c["to_seconds"] < c["from_seconds"]:
                raise MBError("INVALID_PARAMETER", "A contact ends before it starts.", {"field": f"payload.contacts[{i}]"})
            if not any(j["name"] == "pelvis" for j in table):
                raise MBError("INVALID_PARAMETER", "This rig has no pelvis joint to rest on a seat.",
                              {"field": f"payload.contacts[{i}].seat"})
            continue
        if c["foot"] not in legs:
            raise MBError("INVALID_PARAMETER", f"No {c['foot']} leg to plant.", {"field": f"payload.contacts[{i}].foot"})
        if c["to_seconds"] < c["from_seconds"]:
            raise MBError("INVALID_PARAMETER", "A contact ends before it starts.", {"field": f"payload.contacts[{i}]"})


def limit_problems(keys: list[dict[str, Any]], limits: dict[str, dict[str, tuple[float, float]]]) -> list[dict[str, Any]]:
    out = []
    for i, k in enumerate(keys):
        for name, vals in (k.get("joints") or {}).items():
            for a, v in vals.items():
                lo, hi = limits[name][a]
                if v < lo - 1e-9 or v > hi + 1e-9:
                    to = lo if v < lo else hi
                    out.append({"reason": "joint_limit", "joint": name, "axis": a, "key": i, "value": v,
                                "limits": [lo, hi],
                                "message": f"{name}.{a} {v:g} at key {i} is past what the joint does ({lo:g} to {hi:g}).",
                                "fixes": [{"set": {f"keys[{i}].joints.{name}.{a}": to},
                                           "why": f"the joint's limit is {to:g}"}]})
    return out


def _slopes(ts: list[float], vs: list[float], how: str) -> list[float]:
    n = len(ts)
    if how != "smooth" or n < 3:
        return [0.0] * n
    m = [0.0] * n
    for i in range(1, n - 1):
        d0 = (vs[i] - vs[i - 1]) / (ts[i] - ts[i - 1])
        d1 = (vs[i + 1] - vs[i]) / (ts[i + 1] - ts[i])
        if d0 * d1 <= 0:
            continue  # a turning point: flat there, so the curve never goes past a key
        c = (vs[i + 1] - vs[i - 1]) / (ts[i + 1] - ts[i - 1])
        m[i] = math.copysign(min(abs(c), 3 * abs(d0), 3 * abs(d1)), c)
    return m


def tracks(keys: list[dict[str, Any]]) -> dict[tuple[str, str], tuple[list[float], list[float]]]:
    out: dict[tuple[str, str], tuple[list[float], list[float]]] = {}
    for k in keys:
        for name, vals in (k.get("joints") or {}).items():
            for a, v in vals.items():
                ts, vs = out.setdefault((name, a), ([], []))
                ts.append(float(k["seconds"]))
                vs.append(float(v))
    return out


def value_at(ts: list[float], vs: list[float], t: float, how: str = "smooth",
             slopes: list[float] | None = None) -> float:
    """A slider at a time: through every key (monotone cubic: no overshoot), held before the first and after the
    last; ``ease`` stops at every key, ``linear`` goes straight."""
    if t <= ts[0]:
        return vs[0]
    if t >= ts[-1]:
        return vs[-1]
    i = next(i for i in range(1, len(ts)) if ts[i] >= t) - 1
    dt = ts[i + 1] - ts[i]
    u = (t - ts[i]) / dt
    if how == "linear":
        return vs[i] + (vs[i + 1] - vs[i]) * u
    m = slopes or _slopes(ts, vs, how)
    h00, h10, h01, h11 = 2 * u ** 3 - 3 * u ** 2 + 1, u ** 3 - 2 * u ** 2 + u, -2 * u ** 3 + 3 * u ** 2, u ** 3 - u ** 2
    return h00 * vs[i] + h10 * dt * m[i] + h01 * vs[i + 1] + h11 * dt * m[i + 1]


def _smooth(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * (3.0 - 2.0 * u)


def window(keys: list[dict[str, Any]], in_s: float, out_s: float, hold: bool) -> tuple[float, float, float, float]:
    """(start, first key, last key, end) of the layer."""
    first, last = float(keys[0]["seconds"]), float(keys[-1]["seconds"])
    return max(0.0, first - in_s), first, last, last if hold else last + out_s


def weight(t: float, start: float, first: float, last: float, end: float, hold: bool) -> float:
    w = _smooth((t - start) / (first - start)) if t < first and first - start > 1e-9 else 1.0
    if not hold and t > last and end - last > 1e-9:
        w *= 1.0 - _smooth((t - last) / (end - last))
    return w


def nearest_key(keys: list[dict[str, Any]], t: float) -> int:
    return min(range(len(keys)), key=lambda i: abs(float(keys[i]["seconds"]) - t))


def fixes_for(problems: list[dict[str, Any]], payload: dict[str, Any],
              limits: dict[str, dict[str, tuple[float, float]]]) -> list[dict[str, Any]]:
    """The host's problems with a message and the changes that would solve each (the engine verifies them)."""
    keys = payload["keys"]
    out = []
    for p in problems:
        p = dict(p)
        t = float(p.get("seconds", 0.0))
        i = nearest_key(keys, t)
        fixes: list[dict[str, Any]] = []
        r = p["reason"]

        def clamp(name: str, axis: str, v: float, now: float) -> float | None:
            """``v`` within the joint's limits; None when the limit leaves no change to make."""
            lo, hi = limits.get(name, {}).get(axis, (-INF, INF))
            v2 = min(hi, max(lo, v))
            return round(v2, 4) if abs(v2 - now) > 1e-6 else None

        if r == "too_fast":
            p["message"] = (f"{p['joint']} would turn {p['deg_per_frame']:g} degrees in one frame at {t:.2f} s "
                            f"(at most {MAX_STEP_DEG:g}).")
            ratio = p["deg_per_frame"] / MAX_STEP_DEG * TIME_MARGIN
            first, last = float(keys[0]["seconds"]), float(keys[-1]["seconds"])
            if t <= first + 1e-9:
                cur = float(payload.get("in_seconds", 0.3))
                fixes.append({"set": {"in_seconds": round(max(cur * ratio, cur + 0.1), 3)},
                              "why": "more time to go from the animation underneath into the first key"})
            elif t >= last - 1e-9 and payload.get("after", "hold") == "hold":
                # nothing returns after a held pose: what moves there is a contact letting a leg go (or a seat)
                ends = [c for c in payload.get("contacts") or [] if abs(float(c["to_seconds"]) - t) <= 0.35]
                if ends:
                    p["message"] += (f" A contact ends at {float(ends[0]['to_seconds']):g} s and lets the leg go from a "
                                     "held pose: keep the contact to the end, or key the leg back first.")
            elif t >= last - 1e-9:
                cur = float(payload.get("out_seconds", 0.3))
                fixes.append({"set": {"out_seconds": round(max(cur * ratio, cur + 0.1), 3)},
                              "why": "more time to go back to the animation underneath"})
            else:
                seg = next(j for j in range(1, len(keys)) if float(keys[j]["seconds"]) >= t - 1e-9)
                dur = float(keys[seg]["seconds"]) - float(keys[seg - 1]["seconds"])
                extra = max(dur * (ratio - 1.0), 1.0 / 24.0)
                change = {f"keys[{j}].seconds": round(float(keys[j]["seconds"]) + extra, 4) for j in range(seg, len(keys))}
                for c_i, c in enumerate(payload.get("contacts") or []):
                    if float(c["to_seconds"]) >= float(keys[seg]["seconds"]) - 1e-6:
                        change[f"contacts[{c_i}].to_seconds"] = round(float(c["to_seconds"]) + extra, 4)
                    if float(c["from_seconds"]) >= float(keys[seg]["seconds"]) - 1e-6:
                        change[f"contacts[{c_i}].from_seconds"] = round(float(c["from_seconds"]) + extra, 4)
                fixes.append({"set": change, "why": f"{extra:.2f} s more between key {seg - 1} and key {seg} "
                                                   "(the keys after move with it)"})
        elif r in ("leg_out_of_reach", "foot_below_ground"):
            if r == "leg_out_of_reach":
                p["message"] = (f"The {p['foot']} leg cannot reach its planted foot at {t:.2f} s "
                                f"(short by {p['short_by_leg']:g} leg).")
                move = -p["short_by_leg"] * 1.15 - 0.005
            else:
                p["message"] = f"The {p['foot']} foot goes {p['depth_leg']:g} leg under the ground at {t:.2f} s."
                move = p["depth_leg"] * 1.15 + 0.005
            now = float(p.get("now", {}).get("pelvis.shift_up", 0.0))
            v = clamp("pelvis", "shift_up", now + move, now)
            if v is not None:
                fixes.append({"set": {f"keys[{i}].joints.pelvis.shift_up": v},
                              "why": "the hips lower so the leg reaches" if move < 0 else "the hips higher"})
        elif r == "body_off_support":
            p["message"] = (f"At {t:.2f} s the body's centre of mass is {p['off_by_leg']:g} leg away from the feet that carry the "
                            "body (at most 0.3): it would fall.")
            now = p.get("now", {})
            ch = {}
            for ax, key in (("forward", "shift_forward"), ("left", "shift_left")):
                if abs(p["shift"][ax]) > 1e-6:
                    ch[f"keys[{i}].joints.pelvis.{key}"] = round(float(now.get(f"pelvis.{key}", 0.0)) + p["shift"][ax] * 1.1, 4)
            if ch:
                fixes.append({"set": ch, "why": "the body over the feet"})
        elif r == "limb_into_body":
            p["message"] = f"{p['bone']} goes into {p['body_bone']} at {t:.2f} s."
            j = p["joint"]
            now = float(p.get("now", {}).get(f"{j}.out", 0.0))
            v = clamp(j, "out", now + p["out_needed_deg"], now)
            if v is not None:
                fixes.append({"set": {f"keys[{i}].joints.{j}.out": v}, "why": "the limb farther out from the body"})
        elif r == "not_over_seat":
            p["message"] = (f"At {t:.2f} s the hips are not above {p['seat']!r}: nothing to sit on there (the seat is "
                            f"{p.get('shift', {}).get('forward', 0):g} leg forward, {p.get('shift', {}).get('left', 0):g} "
                            "leg left of the hips).")
            now = p.get("now", {})
            ch = {}
            for ax, key in (("forward", "shift_forward"), ("left", "shift_left")):
                d = float(p.get("shift", {}).get(ax, 0.0))
                if abs(d) > 1e-6:
                    v = clamp("pelvis", key, float(now.get(f"pelvis.{key}", 0.0)) + d, float(now.get(f"pelvis.{key}", 0.0)))
                    if v is not None:
                        ch[f"keys[{i}].joints.pelvis.{key}"] = v
            if ch:
                fixes.append({"set": ch, "why": "the hips above the seat"})
        elif r == "seat_not_reached":
            p["message"] = (f"At {t:.2f} s the hips cannot rest on {p['seat']!r} (still {p['gap_leg']:g} leg off it): the "
                            "legs or the seat's shape hold them.")
        elif r == "body_into_object":
            p["message"] = (f"At {t:.2f} s the skin of {p.get('bone') or 'the body'} goes {p['depth_leg']:g} leg into "
                            f"{p['object']!r}.")
            p["action"] = "move that part away from the object at that time (another key), or rest on it with a contact"
        elif r == "knee_reversed":
            p["message"] = f"The {p['foot']} knee would bend backwards at {t:.2f} s."
        else:
            p.setdefault("message", r)
        p["fixes"] = fixes
        p["key"] = i
        out.append(p)
    # the hips off the feet usually is why a leg cannot reach: that fix first, the hips' height only after
    off_keys = {p["key"] for p in out if p["reason"] == "body_off_support" and p["fixes"]}
    for p in out:
        if p["reason"] == "leg_out_of_reach" and p["key"] in off_keys:
            p["fixes"] = []
    order = {"joint_limit": 0, "knee_reversed": 1, "not_over_seat": 2, "body_off_support": 2, "leg_out_of_reach": 3,
             "foot_below_ground": 4, "seat_not_reached": 4, "limb_into_body": 5, "body_into_object": 5, "too_fast": 6}
    out.sort(key=lambda p: (order.get(p["reason"], 9), p.get("seconds", 0.0)))
    return out


def refusal(problems: list[dict[str, Any]]) -> MBError:
    p0 = problems[0]
    msg = p0["message"] + (f" ({len(problems)} problems in all: see details.problems)" if len(problems) > 1 else "")
    details = {k: v for k, v in p0.items() if k != "message"}
    details["problems"] = problems
    return MBError("INVALID_PARAMETER", msg, details)


__all__ = ["AXES", "LIMITS", "family", "joint_axes", "joint_table", "limits_for", "check_names", "limit_problems",
           "tracks", "value_at", "window", "weight", "fixes_for", "refusal"]
