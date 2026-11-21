"""Semantic timeline: hand clips, channel conflicts, layered evaluation and key planning.

Channels, per hand side (``key`` / full name):

* ``curl.<finger>``   -> ``hand.<side>.<finger>.curl``   in [0, 1]
* ``spread.<finger>`` -> ``hand.<side>.<finger>.spread`` in [-1, 1]
* ``opposition``      -> ``hand.<side>.thumb.opposition`` in [0, 1]
* ``relax``           -> ``hand.<side>.relax``           in [0, 1]

A clip moves some channels from whatever value they hold when it starts to its targets. The clips
of one channel are evaluated as layers, in order (start time, then commit sequence)::

    v = v_below + weight * eased_progress(t) * (target - v_below)

For clips that do not overlap and have weight 1 this is a plain chain of transitions (the 1.0
behaviour). Two clips touching the same channel with overlapping windows are a CHANNEL_CONFLICT
(plan section 10.2) unless the overlap was requested with the ``blend`` policy.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

from . import mathutil as mu
from .curves import SMOOTHSTEP_BEZIER, TimeMap, cubic_bezier, ease, ease_in_out_cubic
from .errors import MBError
from .hands import FingerControl, apply_relax, channels_to_quaternion, finger_rotations, quaternion_to_channels
from .models import FINGERS, FCurveSpec, KeySpec, bone_rotation_data_path, rotation_channel_count
from .profiles import FingerRuntime, ProfileRuntime
from .version import ENGINE_VERSION

TIME_EPS = 1e-9
OPPOSITION = "opposition"
RELAX = "relax"
CONTROL_RANGES = {"curl": (0.0, 1.0), "spread": (-1.0, 1.0), OPPOSITION: (0.0, 1.0), RELAX: (0.0, 1.0)}


def curl_key(finger: str) -> str:
    return f"curl.{finger}"


def spread_key(finger: str) -> str:
    return f"spread.{finger}"


def channel_name(side: str, key: str) -> str:
    """Full channel name. ``key`` is a channel key or, for 1.0 callers, a finger name (= its curl)."""
    if key == RELAX:
        return f"hand.{side}.relax"
    if key == OPPOSITION:
        return f"hand.{side}.thumb.opposition"
    if "." not in key:
        return f"hand.{side}.{key}.curl"
    kind, finger = key.split(".", 1)
    return f"hand.{side}.{finger}.{kind}"


def finger_keys(finger: str) -> list[str]:
    """Channel keys that move the joints of ``finger`` (relax moves every finger)."""
    keys = [curl_key(finger), spread_key(finger)]
    if finger == "thumb":
        keys.append(OPPOSITION)
    return keys + [RELAX]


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
    spread: dict[str, float] = field(default_factory=dict)
    opposition: float | None = None
    relax: float | None = None
    blend_weight: float = 1.0
    sequence: int = 0
    scheduled_from: float | None = None

    def __post_init__(self) -> None:
        self.target = {f: float(self.target[f]) for f in FINGERS if f in self.target}
        self.spread = {f: float(self.spread[f]) for f in FINGERS if f in self.spread}
        self.opposition = None if self.opposition is None else float(self.opposition)
        self.relax = None if self.relax is None else float(self.relax)
        self.blend_weight = float(self.blend_weight)
        if self.bezier is not None:
            self.bezier = tuple(float(x) for x in self.bezier)  # type: ignore[assignment]
        if not self.clip_hash:
            self.clip_hash = self.compute_hash()

    @property
    def end(self) -> float:
        return self.start + self.duration

    @property
    def fingers(self) -> list[str]:
        """Fingers with their own channel in this clip (stagger order)."""
        names = set(self.target) | set(self.spread)
        if self.opposition is not None:
            names.add("thumb")
        return [f for f in FINGERS if f in names]

    def targets(self) -> dict[str, float]:
        out = {curl_key(f): v for f, v in self.target.items()}
        out.update({spread_key(f): v for f, v in self.spread.items()})
        if self.opposition is not None:
            out[OPPOSITION] = self.opposition
        if self.relax is not None:
            out[RELAX] = self.relax
        return out

    def channels(self) -> list[str]:
        return [channel_name(self.side, k) for k in self.targets()]

    def finger_window(self, finger: str) -> tuple[float, float]:
        names = self.fingers
        k = names.index(finger) if finger in names else 0
        return self.start + k * self.stagger, self.end

    def key_window(self, key: str) -> tuple[float, float]:
        if key == RELAX:
            return self.start, self.end
        if key == OPPOSITION:
            return self.finger_window("thumb")
        return self.finger_window(key.split(".", 1)[1])

    def semantic_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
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
        # 1.1 fields only appear when used, so 1.0 clips keep their hashes.
        if self.spread:
            data["spread"] = {f: _r(v) for f, v in self.spread.items()}
        if self.opposition is not None:
            data["opposition"] = _r(self.opposition)
        if self.relax is not None:
            data["relax"] = _r(self.relax)
        if abs(self.blend_weight - 1.0) > 1e-12:
            data["blend_weight"] = _r(self.blend_weight)
        return data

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
        if self.sequence:
            data["sequence"] = self.sequence
        if self.scheduled_from is not None:
            data["scheduled_from_seconds"] = _r(self.scheduled_from)
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "HandClip":
        return cls(
            operation_id=str(data["operation_id"]),
            kind=str(data["kind"]),
            side=str(data["side"]),
            start=float(data["start_seconds"]),
            duration=float(data["duration_seconds"]),
            target=dict(data.get("target", {})),
            easing=str(data.get("easing", "ease_in_out_cubic")),
            bezier=tuple(data["bezier"]) if data.get("bezier") else None,  # type: ignore[arg-type]
            stagger=float(data.get("stagger_seconds", 0.0)),
            track=str(data.get("track", "hands")),
            gesture=data.get("gesture"),
            params=dict(data.get("params", {})),
            engine_version=str(data.get("engine_version", ENGINE_VERSION)),
            # The stored hash identifies the request (it survives schedule_after shifts).
            clip_hash=str(data.get("clip_hash", "")),
            spread=dict(data.get("spread", {})),
            opposition=data.get("opposition"),
            relax=data.get("relax"),
            blend_weight=float(data.get("blend_weight", 1.0)),
            sequence=int(data.get("sequence", 0)),
            scheduled_from=data.get("scheduled_from_seconds"),
        )

    def shifted(self, delta: float) -> "HandClip":
        """Same request, moved in time (the hash is kept: it identifies the request)."""
        data = self.to_dict()
        clip = HandClip.from_dict(data)
        clip.start = self.start + delta
        clip.scheduled_from = self.scheduled_from if self.scheduled_from is not None else self.start
        return clip


def group_by_operation(clips: Iterable[HandClip]) -> "OrderedDict[str, list[HandClip]]":
    groups: OrderedDict[str, list[HandClip]] = OrderedDict()
    for clip in clips:
        groups.setdefault(clip.operation_id, []).append(clip)
    return groups


def operation_hash(clips: Sequence[HandClip]) -> str:
    """Hash of one operation: its clip hash, or a hash over its beats for sequence gestures."""
    if len(clips) == 1:
        return clips[0].clip_hash
    blob = "|".join(c.clip_hash for c in sorted(clips, key=lambda c: (c.start, c.clip_hash)))
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()


def validate_clip_timing(clip: HandClip) -> None:
    if not clip.targets():
        raise MBError("INVALID_PARAMETER", "Clip does not affect any channel.", {"operation_id": clip.operation_id})
    for key, value in clip.targets().items():
        kind = key.split(".", 1)[0]
        lo, hi = CONTROL_RANGES[kind]
        if not lo - 1e-9 <= value <= hi + 1e-9:
            raise MBError("INVALID_PARAMETER", f"{channel_name(clip.side, key)} target {value} is outside [{lo}, {hi}].",
                          {"channel": channel_name(clip.side, key), "range": [lo, hi]})
    if not 0.0 < clip.blend_weight <= 1.0:
        raise MBError("INVALID_PARAMETER", "blend_weight must be within (0, 1].", {"field": "payload.blend_weight"})
    n = len(clip.fingers)
    if clip.stagger > 0.0 and n > 1 and clip.stagger * (n - 1) >= clip.duration - TIME_EPS:
        raise MBError(
            "INVALID_PARAMETER",
            f"stagger_seconds * (fingers - 1) = {clip.stagger * (n - 1):.4f}s must be shorter than duration_seconds = {clip.duration:.4f}s.",
            {"field": "payload.stagger_seconds", "max_exclusive": clip.duration / max(1, n - 1)},
        )


def windows_overlap(a0: float, a1: float, b0: float, b1: float) -> bool:
    return a0 < b1 - TIME_EPS and b0 < a1 - TIME_EPS


def find_conflicts(clips: Sequence[HandClip], against: Sequence[HandClip] | None = None) -> list[dict[str, Any]]:
    """Overlapping windows on shared channels, within ``clips`` or between ``clips`` and ``against``.
    Beats of the same operation never conflict with each other."""
    conflicts: list[dict[str, Any]] = []
    pairs: list[tuple[HandClip, HandClip]] = []
    if against is None:
        for i, a in enumerate(clips):
            for b in clips[i + 1:]:
                pairs.append((a, b))
    else:
        for a in clips:
            for b in against:
                pairs.append((a, b))
    for a, b in pairs:
        if a.operation_id == b.operation_id:
            continue
        shared = sorted(set(a.channels()) & set(b.channels()))
        if shared and windows_overlap(a.start, a.end, b.start, b.end):
            conflicts.append({
                "channels": shared,
                "operation_ids": [a.operation_id, b.operation_id],
                "windows_seconds": [[_r(a.start), _r(a.end)], [_r(b.start), _r(b.end)]],
            })
    return conflicts


# -- layered channels ---------------------------------------------------------------------------

@dataclass
class Layer:
    t0: float
    t1: float
    target: float
    easing: str = "ease_in_out_cubic"
    bezier: tuple[float, float, float, float] | None = None
    weight: float = 1.0
    source: str = ""

    def progress(self, t: float) -> float:
        if t <= self.t0:
            return 0.0
        if t >= self.t1:
            return 1.0
        return ease(self.easing, (t - self.t0) / (self.t1 - self.t0), self.bezier)

    def shape(self) -> tuple[str, tuple[float, float, float, float] | None, float]:
        return self.easing, self.bezier, self.weight


@dataclass
class LayeredChannel:
    """Holds ``initial`` until the first layer starts; each layer pulls the value toward its target."""

    initial: float = 0.0
    layers: list[Layer] = field(default_factory=list)

    def value_at(self, t: float) -> float:
        value = self.initial
        for layer in self.layers:
            u = layer.progress(t)
            if u <= 0.0:
                continue
            pull = layer.weight * u
            value = layer.target if pull >= 1.0 else value + pull * (layer.target - value)
        return value

    def time_range(self) -> tuple[float, float] | None:
        if not self.layers:
            return None
        return min(layer.t0 for layer in self.layers), max(layer.t1 for layer in self.layers)

    def boundaries(self) -> list[float]:
        return sorted({t for layer in self.layers for t in (layer.t0, layer.t1)})


def layer_order(clip: HandClip) -> tuple[float, int, str]:
    return (clip.start, clip.sequence, clip.operation_id)


def build_channels(clips: Iterable[HandClip]) -> dict[tuple[str, str], LayeredChannel]:
    """One layered channel per (side, channel key); every channel starts at 0 (the open hand)."""
    channels: dict[tuple[str, str], LayeredChannel] = {}
    for clip in sorted(clips, key=layer_order):
        for key, target in clip.targets().items():
            t0, t1 = clip.key_window(key)
            channel = channels.setdefault((clip.side, key), LayeredChannel(initial=0.0))
            channel.layers.append(Layer(t0, t1, target, clip.easing, clip.bezier, clip.blend_weight, clip.operation_id))
    return channels


def evaluate(clips: Iterable[HandClip], t: float) -> dict[tuple[str, str], float]:
    return {key: ch.value_at(t) for key, ch in build_channels(clips).items()}


def affected_fingers(channels: Mapping[tuple[str, str], LayeredChannel], profile: ProfileRuntime) -> list[tuple[str, str]]:
    """(side, finger) pairs whose joints move: own channels, plus every mapped finger under relax.
    Fingers with an explicit channel are returned even when unmapped (the caller reports them)."""
    out: set[tuple[str, str]] = set()
    for side, key in channels:
        if key == RELAX:
            out.update((side, f) for f in profile.side_fingers(side))
        elif key == OPPOSITION:
            out.add((side, "thumb"))
        else:
            out.add((side, key.split(".", 1)[1]))
    return sorted(out, key=lambda sf: (sf[0], FINGERS.index(sf[1])))


def _finger_channels(channels: Mapping[tuple[str, str], LayeredChannel], side: str, finger: str) -> dict[str, LayeredChannel]:
    return {k: channels[(side, k)] for k in finger_keys(finger) if (side, k) in channels}


def require_controls(finger_rt: FingerRuntime | None, side: str, finger: str, chans: Mapping[str, LayeredChannel]) -> FingerRuntime:
    """The finger must be mapped, and calibrated for every control that is not identically zero."""
    if finger_rt is None:
        raise MBError("RIG_NOT_CALIBRATED", f"{side}.{finger} is not mapped in the rig profile.",
                      {"finger": f"{side}.{finger}", "action": "run_calibration"})
    for key, control, present in ((spread_key(finger), "spread", finger_rt.spread is not None),
                                  (OPPOSITION, "opposition", finger_rt.opposition is not None)):
        chan = chans.get(key)
        if chan is None or present:
            continue
        if any(abs(layer.target) > 1e-12 for layer in chan.layers):
            raise MBError("RIG_NOT_CALIBRATED", f"{side}.{finger} has no {control} calibration in the rig profile.",
                          {"finger": f"{side}.{finger}", "control": control,
                           "action": "calibrate_rig with mode 'extend_saved' (keeps the current mapping) or a full calibration"})
    return finger_rt


def finger_rotations_fn(finger_rt: FingerRuntime, chans: Mapping[str, LayeredChannel],
                        profile: ProfileRuntime) -> Callable[[float], list[mu.Quat]]:
    """t (seconds) -> local rotation of every joint of the finger."""
    name = finger_rt.finger
    relax_rt = profile.relax_for(finger_rt.side)
    c_ch, s_ch = chans.get(curl_key(name)), chans.get(spread_key(name))
    o_ch, r_ch = chans.get(OPPOSITION), chans.get(RELAX)

    def at(t: float) -> list[mu.Quat]:
        control = FingerControl(c_ch.value_at(t) if c_ch else 0.0, s_ch.value_at(t) if s_ch else 0.0,
                                o_ch.value_at(t) if o_ch else 0.0)
        relax = r_ch.value_at(t) if r_ch else 0.0
        return finger_rotations(finger_rt, apply_relax(name, control, relax, relax_rt))

    return at


def finger_controls_fn(finger_rt: FingerRuntime, chans: Mapping[str, LayeredChannel],
                       profile: ProfileRuntime) -> Callable[[float], FingerControl]:
    """t -> effective controls (relax applied), for limit checks."""
    name = finger_rt.finger
    relax_rt = profile.relax_for(finger_rt.side)
    c_ch, s_ch = chans.get(curl_key(name)), chans.get(spread_key(name))
    o_ch, r_ch = chans.get(OPPOSITION), chans.get(RELAX)

    def at(t: float) -> FingerControl:
        control = FingerControl(c_ch.value_at(t) if c_ch else 0.0, s_ch.value_at(t) if s_ch else 0.0,
                                o_ch.value_at(t) if o_ch else 0.0)
        return apply_relax(name, control, r_ch.value_at(t) if r_ch else 0.0, relax_rt)

    return at


# -- key planning --------------------------------------------------------------------------------

def _interp_of(shape: tuple[str, tuple[float, float, float, float] | None, float] | None) -> tuple[str, str, tuple[float, float, float, float] | None]:
    if shape is None or shape[0] == "linear":
        return "LINEAR", "AUTO", None
    easing, bezier, _weight = shape
    if easing == "ease_in_out_cubic":
        return "CUBIC", "EASE_IN_OUT", None
    if easing == "smoothstep":
        return "BEZIER", "AUTO", SMOOTHSTEP_BEZIER
    if easing == "bezier":
        if bezier is None:
            raise MBError("INVALID_PARAMETER", "bezier easing requires 'bezier' control points.", {"field": "payload.bezier"})
        return "BEZIER", "AUTO", bezier
    raise MBError("INVALID_PARAMETER", f"Unknown easing {easing!r}.", {"field": "payload.easing"})


def _moving(channel: LayeredChannel, t0: float, t1: float) -> bool:
    v0 = channel.value_at(t0)
    return any(abs(channel.value_at(t0 + u * (t1 - t0)) - v0) > 1e-12 for u in (0.25, 0.5, 0.75, 1.0))


KEY_MERGE_FRAMES = 0.01  # Blender treats keys closer than this as one (BEZT_BINARYSEARCH_THRESH)


def _segment_shape(chans: Mapping[str, LayeredChannel], t0: float, t1: float, span_eps: float = TIME_EPS):
    """Easing to give the host for [t0, t1]: the shared shape when every layer moving inside the
    segment spans it exactly; LINEAR otherwise (the fidelity check refines if needed). Channels
    that stay constant over the segment (e.g. a gesture resetting relax 0 -> 0) are ignored."""
    active = [layer for ch in chans.values() if _moving(ch, t0, t1) for layer in ch.layers
              if layer.t0 < t1 - TIME_EPS and layer.t1 > t0 + TIME_EPS]
    if not active:
        return None
    shapes = {layer.shape() for layer in active}
    # span_eps: boundaries merged into one key (less than KEY_MERGE_FRAMES apart) still count as exact
    exact = all(abs(layer.t0 - t0) <= span_eps and abs(layer.t1 - t1) <= span_eps for layer in active)
    if exact and len(shapes) == 1:
        return active[0].shape()
    return ("linear", None, 1.0)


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


def _finger_keys(
    finger_rt: FingerRuntime,
    chans: Mapping[str, LayeredChannel],
    rotations_at: Callable[[float], list[mu.Quat]],
    times: Sequence[float],
    timemap: TimeMap,
    tolerance_deg: float,
) -> tuple[list[list[_JointKey]], int]:
    """Keys for every joint of one finger at ``times``; segments whose host interpolation would
    drift from the exact rotation by more than ``tolerance_deg`` get per-frame keys."""
    cache: dict[float, list[mu.Quat]] = {}

    def rot(t: float) -> list[mu.Quat]:
        if t not in cache:
            cache[t] = rotations_at(t)
        return cache[t]

    joints = finger_rt.joints
    keys: list[list[_JointKey]] = [[] for _ in joints]
    previous: list[tuple[float, ...] | None] = [None] * len(joints)
    refined = 0
    for k, t in enumerate(times):
        nxt_t = times[k + 1] if k + 1 < len(times) else None
        merge_eps = max(TIME_EPS, KEY_MERGE_FRAMES / timemap.rate)
        interp, easing, bez = _interp_of(_segment_shape(chans, t, nxt_t, merge_eps) if nxt_t is not None else None)
        if math.isinf(tolerance_deg):
            interp, easing, bez = "LINEAR", "AUTO", None
        for j, joint in enumerate(joints):
            values = quaternion_to_channels(rot(t)[j], joint.rotation_mode, previous[j])
            keys[j].append(_JointKey(timemap.frame(t), values, interp, easing, bez))
            previous[j] = values
        if nxt_t is None or math.isinf(tolerance_deg):
            continue
        for j, joint in enumerate(joints):
            current = keys[j][-1].values
            nxt = quaternion_to_channels(rot(nxt_t)[j], joint.rotation_mode, current)
            worst = 0.0
            for i in range(1, 8):
                u = i / 8.0
                e = _host_ease(interp, easing, bez, u)
                mixed = [a + (b - a) * e for a, b in zip(current, nxt)]
                q_host = channels_to_quaternion(mixed, joint.rotation_mode)
                q_exact = rot(t + u * (nxt_t - t))[j]
                worst = max(worst, math.degrees(mu.q_angle(q_exact, q_host)))
            if worst <= tolerance_deg:
                continue
            f0, f1 = timemap.frame(t), timemap.frame(nxt_t)
            last = keys[j][-1]
            last.interpolation, last.easing, last.bezier = "LINEAR", "AUTO", None
            prev = current
            for f in range(math.floor(f0) + 1, math.ceil(f1)):
                if f0 + 1e-6 < f < f1 - 1e-6:
                    v = quaternion_to_channels(rot(timemap.seconds(f))[j], joint.rotation_mode, prev)
                    keys[j].append(_JointKey(float(f), v, "LINEAR", "AUTO", None))
                    prev = v
            previous[j] = prev
            refined += 1
    return keys, refined




def _collapse_times(times: Sequence[float], timemap: TimeMap) -> list[float]:
    """Merge boundaries less than ``KEY_MERGE_FRAMES`` apart, keeping the later one.

    Two clips that meet at almost the same time (one stored with 4 decimals, the next computed exactly) would
    give two keys 0.001 frame apart; Blender keeps only one of them, with the wrong interpolation."""
    out: list[float] = []
    for t in times:
        if out and timemap.frame(t) - timemap.frame(out[-1]) < KEY_MERGE_FRAMES:
            out[-1] = t
        else:
            out.append(t)
    return out


def plan_keys(
    clips: Sequence[HandClip],
    profile: ProfileRuntime,
    timemap: TimeMap,
    keying: str = "sparse",
    tolerance_deg: float = SPARSE_TOLERANCE_DEG,
) -> tuple[list[FCurveSpec], tuple[float, float], list[str]]:
    """Convert the semantic timeline into F-curve key specs for every owned joint channel.

    ``sparse``: keys at every boundary of the channels that move a finger, host interpolation
    matched to the easing (CUBIC/EASE_IN_OUT, exact cubic-bezier handles, LINEAR); segments that
    would deviate more than ``tolerance_deg`` (Euler bones on a non-principal axis, overlapping
    blended layers...) get per-frame keys. ``bake``: one exact key per integer frame (LINEAR).
    """
    if keying not in ("sparse", "bake"):
        raise MBError("INVALID_PARAMETER", f"Unknown keying {keying!r}.", {"field": "payload.keying"})
    channels = build_channels(clips)
    fcurves: list[FCurveSpec] = []
    bones: list[str] = []
    frames_all: list[float] = []
    for side, finger_name in affected_fingers(channels, profile):
        chans = _finger_channels(channels, side, finger_name)
        finger = require_controls(profile.finger(side, finger_name), side, finger_name, chans)
        rotations_at = finger_rotations_fn(finger, chans, profile)
        bounds = _collapse_times(sorted({t for ch in chans.values() for t in ch.boundaries()}), timemap)
        if keying == "sparse":
            times, tol = bounds, tolerance_deg
        else:
            times = [timemap.seconds(f) for f in timemap.integer_frames(bounds[0], bounds[-1])]
            tol = math.inf
        jkeys, _refined = _finger_keys(finger, chans, rotations_at, times, timemap, tol)
        for joint, keys_j in zip(finger.joints, jkeys):
            bones.append(joint.bone)
            frames_all.extend(k.frame for k in keys_j)
            n_comp = rotation_channel_count(joint.rotation_mode)
            data_path = bone_rotation_data_path(joint.bone, joint.rotation_mode)
            for c in range(n_comp):
                keys = [KeySpec(frame=k.frame, value=float(k.values[c]), interpolation=k.interpolation, easing=k.easing)
                        for k in keys_j]
                # Exact cubic-bezier easing: FREE handles at fractions of the segment span.
                for k in range(len(keys) - 1):
                    bez = keys_j[k].bezier
                    if bez is None or keys_j[k].interpolation != "BEZIER":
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
    for side, finger_name in affected_fingers(channels, profile):
        finger = profile.finger(side, finger_name)
        if finger is None:
            continue
        rotations_at = finger_rotations_fn(finger, _finger_channels(channels, side, finger_name), profile)
        samples = [rotations_at(timemap.seconds(f)) for f in frames]
        for j, joint in enumerate(finger.joints):
            out[joint.bone] = [s[j] for s in samples]
    return out


def pose_at(clips: Sequence[HandClip], profile: ProfileRuntime, seconds: float,
            scope: set[tuple[str, str]] | None = None) -> dict[str, tuple[mu.Quat, str]]:
    """bone -> (rotation, rotation_mode) at ``seconds`` for every affected (side, finger)."""
    channels = build_channels(clips)
    out: dict[str, tuple[mu.Quat, str]] = {}
    for side, finger_name in affected_fingers(channels, profile):
        if scope is not None and (side, finger_name) not in scope:
            continue
        finger = profile.finger(side, finger_name)
        if finger is None:
            continue
        rotations = finger_rotations_fn(finger, _finger_channels(channels, side, finger_name), profile)(seconds)
        for joint, q in zip(finger.joints, rotations):
            out[joint.bone] = (q, joint.rotation_mode)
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
