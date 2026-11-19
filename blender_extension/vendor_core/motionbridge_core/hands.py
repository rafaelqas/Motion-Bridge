"""Finger kinematics: semantic curl -> per-joint angles -> local rotations.

``f_j(c) = min_j + response(c) * w_j * (max_j - min_j)`` (plan section 9.2), then
``q_joint = q_reference * axis_angle(axis_local, sign * f_j(c))``. With the default
``linear`` response, curl 0.5 means half of each joint's calibrated range.
"""

from __future__ import annotations

from typing import Mapping, Sequence

from . import mathutil as mu
from .curves import smoothstep
from .models import BoneChannelValues, rotation_channel_count
from .profiles import FingerRuntime, JointRuntime, ProfileRuntime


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


def finger_quaternions(finger: FingerRuntime, curl: float) -> list[tuple[str, mu.Quat]]:
    angles = curl_to_angles(finger, curl)
    return [(j.bone, joint_quaternion(j, a)) for j, a in zip(finger.joints, angles)]


def pose_quaternions(profile: ProfileRuntime, side: str, curls: Mapping[str, float]) -> dict[str, mu.Quat]:
    out: dict[str, mu.Quat] = {}
    for finger_name, curl in curls.items():
        finger = profile.finger(side, finger_name)
        if finger is None:
            continue
        out.update(dict(finger_quaternions(finger, curl)))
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
    curls: Mapping[str, float],
    previous: Mapping[str, Sequence[float]] | None = None,
) -> list[BoneChannelValues]:
    previous = previous or {}
    out: list[BoneChannelValues] = []
    for finger_name, curl in curls.items():
        finger = profile.finger(side, finger_name)
        if finger is None:
            continue
        for joint, (bone, q) in zip(finger.joints, finger_quaternions(finger, curl)):
            values = quaternion_to_channels(q, joint.rotation_mode, previous.get(bone))
            assert len(values) == rotation_channel_count(joint.rotation_mode)
            out.append(BoneChannelValues(bone, joint.rotation_mode, values))
    return out
