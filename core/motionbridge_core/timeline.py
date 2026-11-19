"""Semantic timeline: hand clips, channel conflicts, evaluation and key planning.

A clip is a transition of some finger-curl channels from whatever value they hold at
``start`` (the previous clip's target, or the open pose) to the clip target at ``end``.
Channels are ``hand.<side>.<finger>.curl``. Two clips touching the same channel with
overlapping windows are a ``CHANNEL_CONFLICT`` (plan section 10.2).
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from . import mathutil as mu
from .curves import SMOOTHSTEP_BEZIER, PiecewiseChannel, TimeMap, Transition, cubic_bezier, ease_in_out_cubic
from .errors import MBError
from .hands import channels_to_quaternion, curl_to_angles, joint_quaternion, quaternion_to_channels
from .models import FINGERS, FCurveSpec, KeySpec, bone_rotation_data_path, rotation_channel_count
from .profiles import FingerRuntime, ProfileRuntime
from .version import ENGINE_VERSION

TIME_EPS = 1e-9


def channel_name(side: str, finger: str) -> str:
    return f"hand.{side}.{finger}.curl"


def _r(value: float, digits: int = 9) -> float:
    out = round(float(value), digits)
    return 0.0 if out == 0.0 else out


@dataclass
class HandClip:
    operation_id: str
    kind: str
    side: str
    start: float
    duration: float
    target: dict[str, float]
    easing: str = "ease_in_out_cubic"
    bezier: tuple[float, float, float, float] | None = None
    stagger: float = 0.0
    track: str = "hands"
    gesture: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    engine_version: str = ENGINE_VERSION
    clip_hash: str = ""

    def __post_init__(self) -> None:
        self.target = {f: float(self.target[f]) for f in FINGERS if f in self.target}
        if self.bezier is not None:
            self.bezier = tuple(float(x) for x in self.bezier)  # type: ignore[assignment]
        if not self.clip_hash:
            self.clip_hash = self.compute_hash()

    @property
    def end(self) -> float:
        return self.start + self.duration

    @property
    def fingers(self) -> list[str]:
        return [f for f in FINGERS if f in self.target]

    def channels(self) -> list[str]:
        return [channel_name(self.side, f) for f in self.fingers]

    def finger_window(self, finger: str) -> tuple[float, float]:
        k = self.fingers.index(finger)
        return self.start + k * self.stagger, self.end

    def semantic_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "gesture": self.gesture,
            "side": self.side,
            "start_seconds": _r(self.start),
            "duration_seconds": _r(self.duration),
            "target": {f: _r(v) for f, v in self.target.items()},
            "easing": self.easing,
            "bezier": [_r(x) for x in self.bezier] if self.bezier else None,
            "stagger_seconds": _r(self.stagger),
            "track": self.track,
            "params": {k: (_r(v) if isinstance(v, float) else v) for k, v in sorted(self.params.items())},
        }

    def compute_hash(self) -> str:
        blob = json.dumps(self.semantic_dict(), sort_keys=True, separators=(",", ":"))
        return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        data = self.semantic_dict()
        data.update({
            "operation_id": self.operation_id,
            "end_seconds": _r(self.end),
            "engine_version": self.engine_version,
            "clip_hash": self.clip_hash,
            "channels": self.channels(),
        })
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "HandClip":
        clip = cls(
            operation_id=str(data["operation_id"]),
            kind=str(data["kind"]),
            side=str(data["side"]),
            start=float(data["start_seconds"]),
            duration=float(data["duration_seconds"]),
            target=dict(data["target"]),
            easing=str(data.get("easing", "ease_in_out_cubic")),
            bezier=tuple(data["bezier"]) if data.get("bezier") else None,  # type: ignore[arg-type]
            stagger=float(data.get("stagger_seconds", 0.0)),
            track=str(data.get("track", "hands")),
            gesture=data.get("gesture"),
            params=dict(data.get("params", {})),
            engine_version=str(data.get("engine_version", ENGINE_VERSION)),
            clip_hash="",
        )
        return clip


def validate_clip_timing(clip: HandClip) -> None:
    n = len(clip.fingers)
    if n == 0:
        raise MBError("INVALID_PARAMETER", "Clip does not affect any finger.", {"operation_id": clip.operation_id})
    if clip.stagger > 0.0 and clip.stagger * (n - 1) >= clip.duration - TIME_EPS:
        raise MBError(
            "INVALID_PARAMETER",
            f"stagger_seconds * (fingers - 1) = {clip.stagger * (n - 1):.4f}s must be shorter than duration_seconds = {clip.duration:.4f}s.",
            {"field": "payload.stagger_seconds", "max_exclusive": clip.duration / max(1, n - 1)},
        )


def windows_overlap(a0: float, a1: float, b0: float, b1: float) -> bool:
    return a0 < b1 - TIME_EPS and b0 < a1 - TIME_EPS


def find_conflicts(clips: Sequence[HandClip], against: Sequence[HandClip] | None = None) -> list[dict[str, Any]]:
    """Overlapping windows on shared channels, within ``clips`` or between ``clips`` and ``against``."""
    conflicts: list[dict[str, Any]] = []
    pairs: list[tuple[HandClip, HandClip]] = []
    if against is None:
        for i, a in enumerate(clips):
            for b in clips[i + 1:]:
                pairs.append((a, b))
    else:
        for a in clips:
            for b in against:
                if a.operation_id != b.operation_id:
                    pairs.append((a, b))
    for a, b in pairs:
        shared = sorted(set(a.channels()) & set(b.channels()))
        if shared and windows_overlap(a.start, a.end, b.start, b.end):
            conflicts.append({
                "channels": shared,
                "operation_ids": [a.operation_id, b.operation_id],
                "windows_seconds": [[_r(a.start), _r(a.end)], [_r(b.start), _r(b.end)]],
            })
    return conflicts


def build_channels(clips: Iterable[HandClip]) -> dict[tuple[str, str], PiecewiseChannel]:
    """Piecewise curl channel per (side, finger); ``initial`` is the open pose (0)."""
    per_channel: dict[tuple[str, str], list[HandClip]] = {}
    for clip in clips:
        for finger in clip.fingers:
            per_channel.setdefault((clip.side, finger), []).append(clip)
    channels: dict[tuple[str, str], PiecewiseChannel] = {}
    for key, items in per_channel.items():
        items.sort(key=lambda c: (c.start, c.end, c.operation_id))
        _side, finger = key
        channel = PiecewiseChannel(initial=0.0)
        value = 0.0
        for clip in items:
            t0, t1 = clip.finger_window(finger)
            target = clip.target[finger]
            channel.transitions.append(Transition(t0, t1, value, target, clip.easing, clip.bezier, clip.operation_id))
            value = target
        channels[key] = channel
    return channels


def evaluate(clips: Iterable[HandClip], t: float) -> dict[tuple[str, str], float]:
    return {key: ch.value_at(t) for key, ch in build_channels(clips).items()}


@dataclass
class _Event:
    t: float
    value: float
    outgoing: Transition | None


def _events(channel: PiecewiseChannel) -> list[_Event]:
    events: list[_Event] = []
    for tr in channel.sorted():
        if events and abs(events[-1].t - tr.t0) <= TIME_EPS:
            events[-1].outgoing = tr
        else:
            events.append(_Event(tr.t0, tr.v0, tr))
        events.append(_Event(tr.t1, tr.v1, None))
    return events


def _segment_interp(tr: Transition | None) -> tuple[str, str, tuple[float, float, float, float] | None]:
    if tr is None or tr.easing == "linear":
        return "LINEAR", "AUTO", None
    if tr.easing == "ease_in_out_cubic":
        return "CUBIC", "EASE_IN_OUT", None
    if tr.easing == "smoothstep":
        return "BEZIER", "AUTO", SMOOTHSTEP_BEZIER
    if tr.easing == "bezier":
        if tr.bezier is None:
            raise MBError("INVALID_PARAMETER", "bezier easing requires 'bezier' control points.", {"field": "payload.bezier"})
        return "BEZIER", "AUTO", tr.bezier
    raise MBError("INVALID_PARAMETER", f"Unknown easing {tr.easing!r}.", {"field": "payload.easing"})


SPARSE_TOLERANCE_DEG = 2.0
"""Max allowed deviation of host interpolation from the exact rotation before a segment is refined."""


def _host_ease(interp: str, easing: str, bez: tuple[float, float, float, float] | None, u: float) -> float:
    """Shape of the host (Blender) interpolation between two keys, as a function of u in [0,1]."""
    if interp == "CUBIC" and easing == "EASE_IN_OUT":
        return ease_in_out_cubic(u)
    if interp == "BEZIER" and bez is not None:
        return cubic_bezier(u, *bez)
    return u


@dataclass
class _JointKey:
    frame: float
    values: tuple[float, ...]
    interpolation: str
    easing: str
    bezier: tuple[float, float, float, float] | None


def _joint_keys(
    finger: FingerRuntime,
    j_index: int,
    events: Sequence[_Event],
    timemap: TimeMap,
    tolerance_deg: float,
) -> tuple[list[_JointKey], int]:
    """Keys for one joint. Segments whose host interpolation would drift from the exact
    rotation by more than ``tolerance_deg`` are refined with per-frame keys (returns count)."""
    joint = finger.joints[j_index]

    def values_at(curl: float, previous: tuple[float, ...] | None) -> tuple[float, ...]:
        angle = curl_to_angles(finger, curl)[j_index]
        return quaternion_to_channels(joint_quaternion(joint, angle), joint.rotation_mode, previous)

    keys: list[_JointKey] = []
    refined = 0
    previous: tuple[float, ...] | None = None
    for k, event in enumerate(events):
        current = values_at(event.value, previous)
        interp, easing, bez = _segment_interp(event.outgoing)
        keys.append(_JointKey(timemap.frame(event.t), current, interp, easing, bez))
        previous = current
        tr = event.outgoing
        if tr is None or k + 1 >= len(events):
            continue
        nxt = values_at(events[k + 1].value, current)
        worst = 0.0
        for i in range(1, 8):
            u = i / 8.0
            e = _host_ease(interp, easing, bez, u)
            mixed = [a + (b - a) * e for a, b in zip(current, nxt)]
            q_host = channels_to_quaternion(mixed, joint.rotation_mode)
            t = tr.t0 + u * (tr.t1 - tr.t0)
            q_exact = joint_quaternion(joint, curl_to_angles(finger, tr.value_at(t))[j_index])
            worst = max(worst, math.degrees(mu.q_angle(q_exact, q_host)))
        if worst <= tolerance_deg:
            continue
        f0, f1 = timemap.frame(tr.t0), timemap.frame(tr.t1)
        keys[-1].interpolation, keys[-1].easing, keys[-1].bezier = "LINEAR", "AUTO", None
        for f in range(math.floor(f0) + 1, math.ceil(f1)):
            if f0 + 1e-6 < f < f1 - 1e-6:
                v = values_at(tr.value_at(timemap.seconds(f)), previous)
                keys.append(_JointKey(float(f), v, "LINEAR", "AUTO", None))
                previous = v
        refined += 1
    return keys, refined


def plan_keys(
    clips: Sequence[HandClip],
    profile: ProfileRuntime,
    timemap: TimeMap,
    keying: str = "sparse",
    tolerance_deg: float = SPARSE_TOLERANCE_DEG,
) -> tuple[list[FCurveSpec], tuple[float, float], list[str]]:
    """Convert the semantic timeline into F-curve key specs for every owned joint channel.

    ``sparse``: keys only at transition boundaries, host interpolation matched to the easing
    (CUBIC/EASE_IN_OUT, exact cubic-bezier handles, LINEAR); segments that would deviate more
    than ``tolerance_deg`` (e.g. Euler bones flexing about a non-principal axis) get per-frame keys.
    ``bake``: one exact key per integer frame (LINEAR).
    """
    channels = build_channels(clips)
    fcurves: list[FCurveSpec] = []
    bones: list[str] = []
    frames_all: list[float] = []
    for (side, finger_name), channel in sorted(channels.items(), key=lambda kv: (kv[0][0], FINGERS.index(kv[0][1]))):
        finger = profile.finger(side, finger_name)
        if finger is None:
            raise MBError("RIG_NOT_CALIBRATED", f"{side}.{finger_name} is not mapped in the rig profile.",
                          {"finger": f"{side}.{finger_name}", "action": "run_calibration"})
        if keying == "sparse":
            events = _events(channel)
            tol = tolerance_deg
        elif keying == "bake":
            rng = channel.time_range()
            assert rng is not None
            times = [timemap.seconds(f) for f in timemap.integer_frames(rng[0], rng[1])]
            events = [_Event(t, channel.value_at(t), None) for t in times]
            tol = math.inf
        else:
            raise MBError("INVALID_PARAMETER", f"Unknown keying {keying!r}.", {"field": "payload.keying"})
        for j_index, joint in enumerate(finger.joints):
            bones.append(joint.bone)
            jkeys, _refined = _joint_keys(finger, j_index, events, timemap, tol)
            frames_all.extend(k.frame for k in jkeys)
            n_comp = rotation_channel_count(joint.rotation_mode)
            data_path = bone_rotation_data_path(joint.bone, joint.rotation_mode)
            for c in range(n_comp):
                keys = [KeySpec(frame=k.frame, value=float(k.values[c]), interpolation=k.interpolation, easing=k.easing)
                        for k in jkeys]
                # Exact cubic-bezier easing: FREE handles at fractions of the segment span.
                for k in range(len(keys) - 1):
                    bez = jkeys[k].bezier
                    if bez is None or jkeys[k].interpolation != "BEZIER":
                        continue
                    x1, y1, x2, y2 = bez
                    f0, f1 = keys[k].frame, keys[k + 1].frame
                    v0, v1 = keys[k].value, keys[k + 1].value
                    keys[k].handle_right = (f0 + x1 * (f1 - f0), v0 + y1 * (v1 - v0))
                    keys[k + 1].handle_left = (f0 + x2 * (f1 - f0), v0 + y2 * (v1 - v0))
                fcurves.append(FCurveSpec(data_path=data_path, index=c, group=joint.bone, keys=keys))
    frame_range = (min(frames_all), max(frames_all)) if frames_all else (timemap.frame_origin, timemap.frame_origin)
    return fcurves, frame_range, bones


def expected_joint_values(
    clips: Sequence[HandClip],
    profile: ProfileRuntime,
    timemap: TimeMap,
    frames: Sequence[float],
) -> dict[str, list[mu.Quat]]:
    """Exact engine rotations (quaternions) per bone at the given frames."""
    channels = build_channels(clips)
    out: dict[str, list[mu.Quat]] = {}
    for (side, finger_name), channel in channels.items():
        finger = profile.finger(side, finger_name)
        if finger is None:
            continue
        curls = [channel.value_at(timemap.seconds(f)) for f in frames]
        for j_index, joint in enumerate(finger.joints):
            out[joint.bone] = [joint_quaternion(joint, curl_to_angles(finger, c)[j_index]) for c in curls]
    return out


def clip_frame_summary(clip: HandClip, timemap: TimeMap) -> dict[str, Any]:
    return {
        "operation_id": clip.operation_id,
        "start_frame": round(timemap.frame(clip.start), 6),
        "end_frame": round(timemap.frame(clip.end), 6),
        "finger_windows_frames": {
            f: [round(timemap.frame(w[0]), 6), round(timemap.frame(w[1]), 6)]
            for f in clip.fingers
            for w in [clip.finger_window(f)]
        },
    }
