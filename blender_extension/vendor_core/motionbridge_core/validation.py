"""Numerical checks on planned or committed animation (limits, continuity, timing, fidelity)."""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from . import mathutil as mu
from .curves import TimeMap
from .hands import channels_to_quaternion, curl_to_angles
from .models import FCurveSpec
from .profiles import ProfileRuntime
from .timeline import (
    HandClip,
    _finger_channels,
    affected_fingers,
    build_channels,
    expected_joint_values,
    finger_controls_fn,
)

LIMIT_TOLERANCE_RAD = 1e-6


def sample_frames(clips: Sequence[HandClip], timemap: TimeMap, margin_frames: int = 2) -> list[int]:
    if not clips:
        return []
    t0 = min(c.start for c in clips)
    t1 = max(c.end for c in clips)
    frames = timemap.integer_frames(t0, t1)
    lo, hi = frames[0] - margin_frames, frames[-1] + margin_frames
    return list(range(lo, hi + 1))


def validate_timeline(
    clips: Sequence[HandClip],
    profile: ProfileRuntime,
    timemap: TimeMap,
    *,
    max_step_deg: float = 30.0,
    fcurves: Sequence[FCurveSpec] | None = None,
) -> dict[str, Any]:
    violations: list[dict[str, Any]] = []
    frames = sample_frames(clips, timemap)
    expected = expected_joint_values(clips, profile, timemap, frames) if frames else {}
    channels = build_channels(clips)

    worst_limit = 0.0
    max_step = 0.0
    max_step_where: dict[str, Any] = {}
    for side, finger_name in affected_fingers(channels, profile):
        finger = profile.finger(side, finger_name)
        if finger is None:
            violations.append({"check": "mapping", "finger": f"{side}.{finger_name}", "message": "finger not mapped"})
            continue
        controls_at = finger_controls_fn(finger, _finger_channels(channels, side, finger_name), profile)
        reported: set[str] = set()
        for frame in frames:
            control = controls_at(timemap.seconds(frame))
            checks = [(joint.bone, "flexion", angle, joint.lo, joint.hi)
                      for joint, angle in zip(finger.joints, curl_to_angles(finger, control.curl))]
            if finger.spread is not None:
                spread = finger.spread
                checks.append((finger.joints[spread.joint_index].bone, "spread", spread.angle(control.spread),
                               spread.lo, spread.hi))
            for bone, kind, angle, lo, hi in checks:
                excess = max(lo - angle, angle - hi, 0.0)
                worst_limit = max(worst_limit, excess)
                if excess > LIMIT_TOLERANCE_RAD and f"{bone}:{kind}" not in reported:
                    reported.add(f"{bone}:{kind}")
                    violations.append({"check": "limits", "bone": bone, "control": kind, "frame": frame,
                                       "angle_rad": round(angle, 6), "limits_rad": [lo, hi]})
        for joint in finger.joints:
            quats = expected.get(joint.bone, [])
            joint_step, joint_frame = 0.0, None
            for k in range(len(quats) - 1):
                step = math.degrees(mu.q_angle(quats[k], quats[k + 1]))
                if step > joint_step:
                    joint_step, joint_frame = step, frames[k]
            if joint_step > max_step:
                max_step = joint_step
                max_step_where = {"bone": joint.bone, "frame": joint_frame}
            if joint_step > max_step_deg:
                violations.append({
                    "check": "continuity", "bone": joint.bone, "frame": joint_frame,
                    "step_deg": round(joint_step, 3), "max_step_deg": max_step_deg,
                })

    timing: list[dict[str, Any]] = []
    if fcurves is not None:
        key_frames_by_group: dict[str, set[float]] = {}
        for fc in fcurves:
            key_frames_by_group.setdefault(fc.group, set()).update(k.frame for k in fc.keys)
        for clip in clips:
            finger_errors = []
            names = clip.fingers or list(profile.side_fingers(clip.side))
            for finger_name in names:
                finger = profile.finger(clip.side, finger_name)
                if finger is None:
                    continue
                w0, w1 = clip.finger_window(finger_name) if finger_name in clip.fingers else (clip.start, clip.end)
                f0, f1 = timemap.frame(w0), timemap.frame(w1)
                keys = key_frames_by_group.get(finger.joints[0].bone, set())
                e0 = min((abs(k - f0) for k in keys), default=float("inf"))
                e1 = min((abs(k - f1) for k in keys), default=float("inf"))
                finger_errors.append(max(e0, e1))
                if e0 > 1.0 + 1e-6 or e1 > 1.0 + 1e-6:
                    violations.append({
                        "check": "timing", "operation_id": clip.operation_id, "finger": finger_name,
                        "requested_frames": [round(f0, 4), round(f1, 4)], "error_frames": round(max(e0, e1), 4),
                    })
            timing.append({"operation_id": clip.operation_id, "max_error_frames": round(max(finger_errors, default=0.0), 6)})

    return {
        "passed": not violations,
        "violations": violations,
        "metrics": {
            "sampled_frames": [frames[0], frames[-1]] if frames else [],
            "sample_count": len(frames),
            "max_limit_excess_rad": round(worst_limit, 9),
            "max_step_deg_per_frame": round(max_step, 4),
            "max_step_location": max_step_where,
            "timing": timing,
        },
    }


def compare_rotations(
    expected: Mapping[str, Sequence[mu.Quat]],
    actual_channels: Mapping[str, Sequence[Sequence[float]]],
    rotation_modes: Mapping[str, str],
    frames: Sequence[float],
    tolerance_deg: float,
) -> dict[str, Any]:
    """Compare engine rotations with rotations sampled from the host's F-curves."""
    worst = 0.0
    where: dict[str, Any] = {}
    missing = []
    for bone, quats in expected.items():
        values = actual_channels.get(bone)
        if values is None:
            missing.append(bone)
            continue
        mode = rotation_modes.get(bone, "QUATERNION")
        for k, q in enumerate(quats):
            actual = channels_to_quaternion(values[k], mode)
            err = math.degrees(mu.q_angle(q, actual))
            if err > worst:
                worst = err
                where = {"bone": bone, "frame": frames[k]}
    passed = not missing and worst <= tolerance_deg
    return {
        "passed": passed,
        "max_error_deg": round(worst, 5),
        "worst_location": where,
        "tolerance_deg": tolerance_deg,
        "missing_bones": missing,
    }
