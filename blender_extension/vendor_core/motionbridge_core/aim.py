"""point_at and touch (schema 1.4): the arm aims the hand at a target, pure Python helpers.

Both reuse the layer machinery of grasp_object and look_at: the host solves the arm at each key time on the
evaluated scene (animated body, moving target) and returns full-strength deltas; this module eases them in
and out and gives the fingers a pointing pose that afterwards goes back to what it was.

* point_at: the pointing finger's line passes through the target (the hand stays at a natural distance);
* touch: the fingertip lands on the target's surface (an object, a point, or a part of the character's own
  body) and stays there, following it if it moves.
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

from .models import FINGERS
from .timeline import OPPOSITION, RELAX, HandClip, build_channels, curl_key, spread_key


def finger_controls_at(clips: Iterable[HandClip], side: str, seconds: float, fingers: Sequence[str]) -> dict[str, Any]:
    """The hand's controls at a time (a pose spec for set_semantic_pose / a pose clip): what the fingers were
    doing, so a temporary gesture can hand them back exactly."""
    channels = build_channels(clips)

    def value(key: str, default: float = 0.0) -> float:
        ch = channels.get((side, key))
        return round(ch.value_at(seconds), 6) if ch is not None else default

    spec: dict[str, Any] = {"fingers": {}}
    for f in fingers:
        entry = {"curl": value(curl_key(f))}
        spread = value(spread_key(f))
        if spread:
            entry["spread"] = spread
        spec["fingers"][f] = entry
    if "thumb" in fingers:
        spec["thumb_opposition"] = value(OPPOSITION)
    spec["relax"] = value(RELAX)
    return spec


def window_weights(times: Sequence[float], start: float, full_from: float, full_until: float, end: float) -> list[float]:
    """0 at ``start``, eased up to 1 at ``full_from``, held, eased back to 0 at ``end``."""
    def smooth(u: float) -> float:
        u = min(1.0, max(0.0, u))
        return u * u * (3.0 - 2.0 * u)

    out = []
    for t in times:
        if t <= start or t >= end:
            out.append(0.0)
        elif t < full_from:
            out.append(smooth((t - start) / max(full_from - start, 1e-9)))
        elif t > full_until:
            out.append(smooth((end - t) / max(end - full_until, 1e-9)))
        else:
            out.append(1.0)
    return out


__all__ = ["finger_controls_at", "window_weights", "FINGERS"]
