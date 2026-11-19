"""Easing, time mapping and piecewise channel curves (seconds-based, no ``bpy``)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Sequence

EASINGS = ("linear", "smoothstep", "ease_in_out_cubic", "bezier")
SMOOTHSTEP_BEZIER = (1.0 / 3.0, 0.0, 2.0 / 3.0, 1.0)
"""Cubic-bezier control points that reproduce smoothstep exactly (x linear, y = 3s^2 - 2s^3)."""


def smoothstep(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * (3.0 - 2.0 * u)


def ease_in_out_cubic(u: float) -> float:
    """Penner cubic ease-in-out; identical to Blender's CUBIC + EASE_IN_OUT interpolation."""
    u = min(1.0, max(0.0, u))
    if u < 0.5:
        return 4.0 * u * u * u
    t = -2.0 * u + 2.0
    return 1.0 - t * t * t / 2.0


def cubic_bezier(u: float, x1: float, y1: float, x2: float, y2: float) -> float:
    """CSS-style cubic-bezier easing with endpoints (0,0) and (1,1)."""
    u = min(1.0, max(0.0, u))
    if u in (0.0, 1.0):
        return u

    def bx(s: float) -> float:
        return 3.0 * (1 - s) ** 2 * s * x1 + 3.0 * (1 - s) * s * s * x2 + s ** 3

    def by(s: float) -> float:
        return 3.0 * (1 - s) ** 2 * s * y1 + 3.0 * (1 - s) * s * s * y2 + s ** 3

    def dbx(s: float) -> float:
        return 3.0 * (1 - s) ** 2 * x1 + 6.0 * (1 - s) * s * (x2 - x1) + 3.0 * s * s * (1 - x2)

    s = u
    for _ in range(8):  # Newton, then bisection fallback for robustness
        err = bx(s) - u
        if abs(err) < 1e-12:
            return by(s)
        d = dbx(s)
        if abs(d) < 1e-9:
            break
        s = min(1.0, max(0.0, s - err / d))
    lo, hi = 0.0, 1.0
    s = u
    for _ in range(64):
        x = bx(s)
        if abs(x - u) < 1e-12:
            break
        if x < u:
            lo = s
        else:
            hi = s
        s = 0.5 * (lo + hi)
    return by(s)


def ease(name: str, u: float, bezier: Sequence[float] | None = None) -> float:
    if name == "linear":
        return min(1.0, max(0.0, u))
    if name == "smoothstep":
        return smoothstep(u)
    if name == "ease_in_out_cubic":
        return ease_in_out_cubic(u)
    if name == "bezier":
        if bezier is None or len(bezier) != 4:
            raise ValueError("bezier easing requires [x1, y1, x2, y2]")
        return cubic_bezier(u, *bezier)
    raise ValueError(f"unknown easing {name!r}")


# -- time mapping ------------------------------------------------------------

@dataclass(frozen=True)
class TimeMap:
    """Maps API seconds to Blender frames: ``frame = seconds * fps / fps_base + frame_origin``."""

    fps: float
    fps_base: float = 1.0
    frame_origin: float = 1.0

    @property
    def rate(self) -> float:
        return self.fps / self.fps_base

    def frame(self, seconds: float) -> float:
        return seconds * self.rate + self.frame_origin

    def seconds(self, frame: float) -> float:
        return (frame - self.frame_origin) / self.rate

    def integer_frames(self, start_seconds: float, end_seconds: float) -> list[int]:
        f0 = math.floor(self.frame(start_seconds) + 1e-9)
        f1 = math.ceil(self.frame(end_seconds) - 1e-9)
        return list(range(int(f0), int(f1) + 1))

    def to_dict(self) -> dict[str, float]:
        return {"fps": self.fps, "fps_base": self.fps_base, "frame_origin": self.frame_origin}


# -- piecewise channels --------------------------------------------------------

@dataclass(frozen=True)
class Transition:
    """A value change from ``v0`` at ``t0`` to ``v1`` at ``t1`` (seconds) with an easing."""

    t0: float
    t1: float
    v0: float
    v1: float
    easing: str = "ease_in_out_cubic"
    bezier: tuple[float, float, float, float] | None = None
    source: str = ""

    def value_at(self, t: float) -> float:
        if t <= self.t0:
            return self.v0
        if t >= self.t1:
            return self.v1
        u = (t - self.t0) / (self.t1 - self.t0)
        return self.v0 + (self.v1 - self.v0) * ease(self.easing, u, self.bezier)


@dataclass
class PiecewiseChannel:
    """Holds ``initial`` until the first transition, then holds each transition's end value."""

    initial: float = 0.0
    transitions: list[Transition] = field(default_factory=list)

    def sorted(self) -> list[Transition]:
        return sorted(self.transitions, key=lambda tr: (tr.t0, tr.t1))

    def value_at(self, t: float) -> float:
        value = self.initial
        for tr in self.sorted():
            if t < tr.t0:
                return value
            if t <= tr.t1:
                return tr.value_at(t)
            value = tr.v1
        return value

    def time_range(self) -> tuple[float, float] | None:
        if not self.transitions:
            return None
        trs = self.sorted()
        return trs[0].t0, max(tr.t1 for tr in trs)
