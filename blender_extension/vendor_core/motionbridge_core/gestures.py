"""Hand gesture presets as functions that generate semantic poses.

Gestures never touch bones directly: they return targets for the semantic channels (curl and
spread per finger, thumb opposition, relax) that the hand kinematics convert per rig profile.
``strength`` scales the whole pose relative to the calibrated open hand: ``target = strength * full``.

Two kinds:
* pose gestures (one transition): open_hand, fist, point, thumbs_up (1.0) and relaxed, spread,
  pinch, ok, peace, grip (1.1). Each one sets every hand control, so a gesture never inherits a
  spread or an opposition left over by the previous clip.
* sequence gestures (several timed beats): count and wave_fingers (1.1).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .errors import MBError
from .models import FINGERS, LONG_FINGERS

ALL_CONTROLS = ("curl", "spread", "opposition", "relax")


@dataclass(frozen=True)
class HandPose:
    """Targets for one hand. Missing fingers/controls are left as they are."""

    curl: dict[str, float] = field(default_factory=dict)
    spread: dict[str, float] = field(default_factory=dict)
    opposition: float | None = None
    relax: float | None = None

    def scaled(self, strength: float) -> "HandPose":
        def r(v: float) -> float:
            return round(strength * v, 12)

        return HandPose(
            {f: r(v) for f, v in self.curl.items()},
            {f: r(v) for f, v in self.spread.items()},
            None if self.opposition is None else r(self.opposition),
            None if self.relax is None else r(self.relax),
        )

    def needs(self) -> set[str]:
        """Calibrated controls this pose needs (non-zero spread/opposition)."""
        out = set()
        if any(abs(v) > 1e-12 for v in self.spread.values()):
            out.add("spread")
        if self.opposition:
            out.add("opposition")
        return out


def _full(curl: dict[str, float], spread: dict[str, float] | None = None, opposition: float = 0.0,
          relax: float = 0.0) -> HandPose:
    """A complete hand: every finger's curl and spread, opposition and relax."""
    spread = spread or {}
    return HandPose({f: float(curl.get(f, 0.0)) for f in FINGERS}, {f: float(spread.get(f, 0.0)) for f in FINGERS},
                    float(opposition), float(relax))


@dataclass(frozen=True)
class GestureDef:
    name: str
    description: str
    params: tuple[str, ...]
    full_pose: Callable[[dict[str, Any]], HandPose]
    preconditions: tuple[str, ...]
    limitations: tuple[str, ...]
    kind: str = "pose"
    controls: tuple[str, ...] = ALL_CONTROLS
    since: str = "1.0"
    contact: str | None = None
    """Profile contact fit that replaces the thumb/index/opposition values (e.g. 'thumb_index')."""

    def to_dict(self) -> dict[str, object]:
        channels = []
        for control in self.controls:
            if control in ("curl", "spread"):
                channels.append(f"hand.<side>.<finger>.{control}")
            elif control == "opposition":
                channels.append("hand.<side>.thumb.opposition")
            else:
                channels.append("hand.<side>.relax")
        return {
            "name": self.name,
            "kind": self.kind,
            "description": self.description,
            "params": list(self.params),
            "channels": channels,
            "preconditions": list(self.preconditions),
            "limitations": list(self.limitations),
            "since_schema": self.since,
        }


def _open(_p: dict[str, Any]) -> HandPose:
    return _full({})


def _fist(_p: dict[str, Any]) -> HandPose:
    return _full({**{f: 1.0 for f in LONG_FINGERS}, "thumb": 0.75})


def _point(p: dict[str, Any]) -> HandPose:
    extended = p.get("finger") or "index"
    if extended not in LONG_FINGERS:
        raise MBError("INVALID_PARAMETER", f"'point' extends one long finger; got {extended!r}.",
                      {"field": "payload.finger", "allowed": list(LONG_FINGERS)})
    curl = {f: 1.0 for f in LONG_FINGERS}
    curl[extended] = 0.0
    curl["thumb"] = 0.6
    return _full(curl)


def _thumbs_up(_p: dict[str, Any]) -> HandPose:
    return _full({f: 1.0 for f in LONG_FINGERS})


def _relaxed(_p: dict[str, Any]) -> HandPose:
    return _full({}, relax=1.0)


def _spread(_p: dict[str, Any]) -> HandPose:
    return _full({}, {"thumb": 1.0, "index": 1.0, "middle": 0.0, "ring": 1.0, "pinky": 1.0})


def _pinch(_p: dict[str, Any]) -> HandPose:
    return _full({"thumb": 0.35, "index": 0.5, "middle": 0.35, "ring": 0.4, "pinky": 0.45}, opposition=1.0)


def _ok(_p: dict[str, Any]) -> HandPose:
    return _full({"thumb": 0.4, "index": 0.55, "middle": 0.05, "ring": 0.05, "pinky": 0.05},
                 {"middle": 0.0, "ring": 0.5, "pinky": 0.8}, opposition=1.0)


def _peace(_p: dict[str, Any]) -> HandPose:
    return _full({"thumb": 0.7, "index": 0.0, "middle": 0.0, "ring": 1.0, "pinky": 1.0},
                 {"index": 1.0, "middle": -1.0}, opposition=0.5)


def _grip(_p: dict[str, Any]) -> HandPose:
    return _full({"thumb": 0.45, **{f: 0.7 for f in LONG_FINGERS}}, opposition=0.8)


COUNT_STYLES = {
    "index_first": ("index", "middle", "ring", "pinky", "thumb"),
    "thumb_first": ("thumb", "index", "middle", "ring", "pinky"),
}


def count_pose(number: int, style: str = "index_first") -> HandPose:
    """Fingers extended for ``number`` (0..5); the others closed like a fist."""
    if style not in COUNT_STYLES:
        raise MBError("INVALID_PARAMETER", f"Unknown count_style {style!r}.",
                      {"field": "payload.count_style", "allowed": sorted(COUNT_STYLES)})
    if not 0 <= number <= 5:
        raise MBError("INVALID_PARAMETER", "count numbers must be within 0..5.", {"field": "payload.sequence"})
    extended = set(COUNT_STYLES[style][:number])
    curl = {f: (0.0 if f in extended else (0.75 if f == "thumb" else 1.0)) for f in FINGERS}
    return _full(curl)


def _count_full(p: dict[str, Any]) -> HandPose:
    sequence = p.get("sequence") or [1]
    return count_pose(int(sequence[-1]), p.get("count_style", "index_first"))


def _wave_full(p: dict[str, Any]) -> HandPose:
    return HandPose({f: float(p.get("base_curl", 0.0)) for f in LONG_FINGERS})


_COMMON_PRE = ("side calibrated (rig profile confirmed)",)
_CONTROLS_PRE = _COMMON_PRE + ("profile 1.1 with spread/opposition (calibrate_rig, mode 'extend_saved' for 1.0 profiles)",)

GESTURES: dict[str, GestureDef] = {
    "open_hand": GestureDef(
        "open_hand", "All fingers extended to the calibrated neutral pose; spread, opposition and relax at 0.",
        ("side", "strength", "duration"), _open, _COMMON_PRE,
        ("strength has no effect: the target is always the neutral open hand",),
    ),
    "fist": GestureDef(
        "fist", "Coordinated closing of all fingers; thumb folded at 0.75 curl.", ("side", "strength", "duration"),
        _fist, _COMMON_PRE, ("the thumb folds with its flex axis only (no opposition), like 0.1.0",),
    ),
    "point": GestureDef(
        "point", "One long finger (index by default) extended, the others flexed, thumb at 0.6.",
        ("side", "finger", "strength", "duration"), _point, _COMMON_PRE + ("extended finger mapped",),
        ("no spatial target: use animate_target (M5) to aim at a point",),
    ),
    "thumbs_up": GestureDef(
        "thumbs_up", "Thumb extended, long fingers flexed.", ("side", "strength", "duration"),
        _thumbs_up, _COMMON_PRE, ("wrist orientation is not changed; only fingers are animated",),
    ),
    "relaxed": GestureDef(
        "relaxed", "Natural relaxed hand from the profile (gentle cascade of curls, slight fan, thumb eased in).",
        ("side", "strength", "duration"), _relaxed, _CONTROLS_PRE, ("the relaxed shape is the profile's 'relax' table",),
        since="1.1",
    ),
    "spread": GestureDef(
        "spread", "Fingers extended and fanned out (thumb, index, ring and little finger spread; middle straight).",
        ("side", "strength", "duration"), _spread, _CONTROLS_PRE, ("spread range comes from the profile limits",),
        since="1.1",
    ),
    "pinch": GestureDef(
        "pinch", "Thumb opposed toward a half-curled index; the other fingers loosely curled.",
        ("side", "strength", "duration"), _pinch, _CONTROLS_PRE,
        ("thumb and index use the profile's contact fit (rest geometry, no mesh collision)",), since="1.1",
        contact="thumb_index",
    ),
    "ok": GestureDef(
        "ok", "Thumb and index form a ring; middle, ring and little finger extended and slightly fanned.",
        ("side", "strength", "duration"), _ok, _CONTROLS_PRE,
        ("thumb and index use the profile's contact fit (rest geometry, no mesh collision)",), since="1.1",
        contact="thumb_index",
    ),
    "peace": GestureDef(
        "peace", "Index and middle extended in a V; ring and little finger closed under the thumb.",
        ("side", "strength", "duration"), _peace, _CONTROLS_PRE, (), since="1.1",
    ),
    "grip": GestureDef(
        "grip", "Hand closed around an imaginary handle (fingers at 0.7, thumb opposed).",
        ("side", "strength", "duration"), _grip, _CONTROLS_PRE,
        ("no object contact: use grasp targets (M5) to hold real geometry",), since="1.1",
    ),
    "count": GestureDef(
        "count", "Shows numbers one after another (0 = closed hand, 5 = open hand).",
        ("side", "sequence", "count_style", "hold_fraction", "strength", "duration"), _count_full, _COMMON_PRE,
        ("duration_seconds is split evenly between the numbers",), kind="sequence", controls=("curl", "spread", "opposition", "relax"),
        since="1.1",
    ),
    "wave_fingers": GestureDef(
        "wave_fingers", "The long fingers flap one after another (a wave), returning to base_curl.",
        ("side", "cycles", "amplitude", "direction", "include_thumb", "base_curl", "strength", "duration"), _wave_full,
        _COMMON_PRE, ("only curl channels are animated: the rest of the hand keeps its current pose",),
        kind="sequence", controls=("curl",), since="1.1",
    ),
}


def _definition(name: str) -> GestureDef:
    try:
        return GESTURES[name]
    except KeyError as exc:
        raise MBError("INVALID_PARAMETER", f"Unknown gesture {name!r}.",
                      {"field": "payload.gesture", "allowed": sorted(GESTURES)}) from exc


def _check_strength(strength: float) -> None:
    if not 0.0 <= strength <= 1.0:
        raise MBError("INVALID_PARAMETER", "strength must be within [0, 1].", {"field": "payload.strength", "value": strength})


def gesture_pose(name: str, strength: float = 1.0, finger: str | None = None) -> HandPose:
    """Full target pose of a pose gesture (sequence gestures: their last beat)."""
    definition = _definition(name)
    _check_strength(strength)
    return definition.full_pose({"finger": finger}).scaled(strength)


def gesture_target(name: str, strength: float = 1.0, finger: str | None = None) -> dict[str, float]:
    """Curl targets only (the 1.0 helper used by the sliders' presets)."""
    pose = gesture_pose(name, strength, finger)
    return {f: pose.curl.get(f, 0.0) for f in FINGERS}


@dataclass(frozen=True)
class Beat:
    """One timed transition of a sequence gesture, relative to the clip start."""

    offset: float
    duration: float
    pose: HandPose
    label: str


def count_beats(sequence: list[int], duration: float, style: str = "index_first", hold_fraction: float = 0.4,
                strength: float = 1.0) -> list[Beat]:
    if not sequence:
        raise MBError("INVALID_PARAMETER", "count needs a non-empty sequence.", {"field": "payload.sequence"})
    if not 0.0 <= hold_fraction <= 0.9:
        raise MBError("INVALID_PARAMETER", "hold_fraction must be within [0, 0.9].", {"field": "payload.hold_fraction"})
    _check_strength(strength)
    step = duration / len(sequence)
    move = step * (1.0 - hold_fraction)
    return [Beat(k * step, move, count_pose(int(n), style).scaled(strength), f"count {n}") for k, n in enumerate(sequence)]


def wave_beats(duration: float, cycles: int = 2, amplitude: float = 0.7, direction: str = "pinky_to_index",
               include_thumb: bool = False, base_curl: float = 0.0, strength: float = 1.0) -> list[Beat]:
    """Each finger flaps ``cycles`` times; neighbours start a quarter period apart."""
    if direction not in ("pinky_to_index", "index_to_pinky"):
        raise MBError("INVALID_PARAMETER", f"Unknown direction {direction!r}.", {"field": "payload.direction"})
    if not 1 <= cycles <= 20:
        raise MBError("INVALID_PARAMETER", "cycles must be within 1..20.", {"field": "payload.cycles"})
    _check_strength(strength)
    fingers = list(LONG_FINGERS)
    if direction == "pinky_to_index":
        fingers.reverse()
    if include_thumb:
        fingers = (["thumb"] + fingers) if direction == "index_to_pinky" else (fingers + ["thumb"])
    lag = 0.25
    period = duration / (cycles + lag * (len(fingers) - 1))
    peak = round(strength * (base_curl + amplitude * (1.0 - base_curl)), 12)
    base = round(strength * base_curl, 12)
    beats: list[Beat] = []
    for i, finger in enumerate(fingers):
        t0 = i * lag * period
        for c in range(cycles):
            start = t0 + c * period
            beats.append(Beat(start, period / 2.0, HandPose({finger: peak}), f"{finger} up {c + 1}"))
            beats.append(Beat(start + period / 2.0, period / 2.0, HandPose({finger: base}), f"{finger} down {c + 1}"))
    return sorted(beats, key=lambda b: (b.offset, b.label))


def describe_gestures() -> list[dict[str, object]]:
    return [GESTURES[name].to_dict() for name in sorted(GESTURES)]
