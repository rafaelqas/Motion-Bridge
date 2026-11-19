"""Finger kinematics: semantic controls -> per-joint angles -> local rotations.

Curl: ``f_j(c) = min_j + response(c) * w_j * (max_j - min_j)`` (plan section 9.2).
Per joint: ``q = q_reference * opposition(o) * axis_angle(spread_axis, sign * spread_angle(s))
* axis_angle(flex_axis, sign * f_j(c))`` where opposition only exists on the thumb base joint and
spread only on each finger's base joint. With spread = opposition = relax = 0 this is exactly the
1.0 formula, so 1.0 commands keep producing the same rotations.

Relax (per hand) moves every control toward the profile's relaxed hand, scaled by what is left of
each range: ``c' = c + r * relax_curl * (1 - c)``, ``s' = clamp(s + r * relax_spread)``,
``o' = o + r * relax_opposition * (1 - o)``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence, Union

from . import mathutil as mu
from .curves import smoothstep
from .models import BoneChannelValues, rotation_channel_count
from .profiles import FingerRuntime, JointRuntime, ProfileRuntime, RelaxRuntime


@dataclass(frozen=True)
class FingerControl:
    curl: float = 0.0
    spread: float = 0.0
    opposition: float = 0.0


ControlLike = Union[float, FingerControl]


def as_control(value: ControlLike) -> FingerControl:
    return value if isinstance(value, FingerControl) else FingerControl(curl=float(value))


def curl_response(name: str, curl: float) -> float:
    c = min(1.0, max(0.0, curl))
    if name == "smoothstep":
        return smoothstep(c)
    return c


def curl_to_angles(finger: FingerRuntime, curl: float) -> list[float]:
    r = curl_response(finger.curl_response, curl)
    return [j.lo + r * j.weight * (j.hi - j.lo) for j in finger.joints]


def joint_quaternion(joint: JointRuntime, angle: float) -> mu.Quat:
    delta = mu.q_from_axis_angle(joint.axis, joint.sign * angle)
    return mu.q_normalize(mu.q_mul(joint.reference, delta))


def apply_relax(finger: str, control: FingerControl, relax: float, profile: RelaxRuntime | None) -> FingerControl:
    r = min(1.0, max(0.0, relax))
    if r <= 0.0 or profile is None:
        return control
    curl = control.curl + r * profile.curl.get(finger, 0.0) * (1.0 - control.curl)
    spread = min(1.0, max(-1.0, control.spread + r * profile.spread.get(finger, 0.0)))
    opposition = control.opposition
    if finger == "thumb":
        opposition = control.opposition + r * profile.opposition * (1.0 - control.opposition)
    return FingerControl(curl, spread, opposition)


def finger_rotations(finger: FingerRuntime, control: ControlLike) -> list[mu.Quat]:
    """Local rotation of every joint of ``finger`` for one set of controls."""
    ctl = as_control(control)
    angles = curl_to_angles(finger, ctl.curl)
    out: list[mu.Quat] = []
    for i, (joint, angle) in enumerate(zip(finger.joints, angles)):
        q = joint.reference
        if finger.opposition is not None and i == finger.opposition.joint_index and ctl.opposition > 0.0:
            q = mu.q_mul(q, finger.opposition.at(ctl.opposition))
        if finger.spread is not None and i == finger.spread.joint_index and ctl.spread != 0.0:
            spread = finger.spread
            q = mu.q_mul(q, mu.q_from_axis_angle(spread.axis, spread.sign * spread.angle(ctl.spread)))
        q = mu.q_mul(q, mu.q_from_axis_angle(joint.axis, joint.sign * angle))
        out.append(mu.q_normalize(q))
    return out


def finger_quaternions(finger: FingerRuntime, control: ControlLike) -> list[tuple[str, mu.Quat]]:
    return [(j.bone, q) for j, q in zip(finger.joints, finger_rotations(finger, control))]


def hand_controls(profile: ProfileRuntime, side: str, controls: Mapping[str, ControlLike],
                  relax: float = 0.0) -> dict[str, FingerControl]:
    """Effective controls per mapped finger. With relax > 0 every mapped finger is affected."""
    names = list(controls)
    if relax > 0.0:
        names += [f for f in profile.side_fingers(side) if f not in controls]
    relax_rt = profile.relax_for(side)
    out: dict[str, FingerControl] = {}
    for name in names:
        if profile.finger(side, name) is None:
            continue
        ctl = as_control(controls[name]) if name in controls else FingerControl()
        out[name] = apply_relax(name, ctl, relax, relax_rt)
    return out


def pose_quaternions(profile: ProfileRuntime, side: str, controls: Mapping[str, ControlLike],
                     relax: float = 0.0) -> dict[str, mu.Quat]:
    out: dict[str, mu.Quat] = {}
    for finger_name, ctl in hand_controls(profile, side, controls, relax).items():
        finger = profile.finger(side, finger_name)
        assert finger is not None
        out.update(dict(finger_quaternions(finger, ctl)))
    return out


def joint_angle_from_quaternion(joint: JointRuntime, q: Sequence[float]) -> float:
    """Signed flexion angle (radians) of a pose rotation about the joint's flex axis."""
    rel = mu.q_mul(mu.q_conj(joint.reference), mu.q_normalize(q))
    angle, axis = mu.q_to_axis_angle(rel)
    if abs(angle) < 1e-12:
        return 0.0
    projected = angle * mu.dot(axis, joint.axis)
    return projected * joint.sign


def quaternion_to_channels(
    q: mu.Quat,
    rotation_mode: str,
    previous: Sequence[float] | None = None,
) -> tuple[float, ...]:
    """Convert a local rotation to the values of the bone's own rotation property."""
    if rotation_mode == "QUATERNION":
        if previous is not None and len(previous) == 4:
            q = mu.q_align_hemisphere(q, previous)
        elif q[0] < 0.0:
            q = (-q[0], -q[1], -q[2], -q[3])
        return tuple(q)
    if rotation_mode == "AXIS_ANGLE":
        prev_axis = None
        if previous is not None and len(previous) == 4:
            prev_axis = (previous[1], previous[2], previous[3])
        angle, axis = mu.q_to_axis_angle(q, prev_axis)
        return (angle, axis[0], axis[1], axis[2])
    compat = tuple(previous) if previous is not None and len(previous) == 3 else None
    return tuple(mu.q_to_euler(q, rotation_mode, compat))


def channels_to_quaternion(values: Sequence[float], rotation_mode: str) -> mu.Quat:
    if rotation_mode == "QUATERNION":
        return mu.q_normalize(values)
    if rotation_mode == "AXIS_ANGLE":
        return mu.axis_angle_to_q(values[0], (values[1], values[2], values[3]))
    return mu.euler_to_q(values, rotation_mode)


def pose_channel_values(
    profile: ProfileRuntime,
    side: str,
    controls: Mapping[str, ControlLike],
    previous: Mapping[str, Sequence[float]] | None = None,
    relax: float = 0.0,
) -> list[BoneChannelValues]:
    previous = previous or {}
    out: list[BoneChannelValues] = []
    for finger_name, ctl in hand_controls(profile, side, controls, relax).items():
        finger = profile.finger(side, finger_name)
        assert finger is not None
        for joint, (bone, q) in zip(finger.joints, finger_quaternions(finger, ctl)):
            values = quaternion_to_channels(q, joint.rotation_mode, previous.get(bone))
            assert len(values) == rotation_channel_count(joint.rotation_mode)
            out.append(BoneChannelValues(bone, joint.rotation_mode, values))
    return out
