"""Default anatomical parameters for the semantic hand controls (editable per rig profile).

They are starting values, not anatomical truths (plan section 8.1): every one of them is copied
into the rig profile, where a person or an agent can change it.
"""

from __future__ import annotations

import copy
from typing import Any

DEFAULT_SPREAD_LIMITS: dict[str, tuple[float, float]] = {
    "thumb": (-0.25, 0.35),
    "index": (-0.15, 0.35),
    "middle": (-0.15, 0.15),
    "ring": (-0.15, 0.30),
    "pinky": (-0.20, 0.45),
}
"""Sideways range (radians) at the finger's base joint for spread -1 and +1."""

DEFAULT_RELAX: dict[str, Any] = {
    "curl": {"thumb": 0.15, "index": 0.12, "middle": 0.20, "ring": 0.27, "pinky": 0.33},
    "spread": {"thumb": 0.0, "index": 0.10, "middle": 0.0, "ring": 0.05, "pinky": 0.15},
    "opposition": 0.20,
}
"""Hand at relax = 1: a gentle cascade of curls (more toward the pinky), a slight fan, thumb eased in."""

OPPOSITION_TARGET_WEIGHTS = (1.0, 0.6, 0.25)
"""Full-opposition direction of the thumb base bone = normalize(w0*palm_normal + w1*across + w2*forward)."""
OPPOSITION_MAX_SWING_RAD = 1.0
OPPOSITION_MAX_TWIST_RAD = 1.0


def default_relax() -> dict[str, Any]:
    return copy.deepcopy(DEFAULT_RELAX)


def base_joint_index(finger: str, n_joints: int) -> int:
    """Joint that carries spread/opposition: the knuckle of long fingers (after an optional
    metacarpal), the first bone (carpometacarpal) of the thumb."""
    return 1 if finger != "thumb" and n_joints == 4 else 0
