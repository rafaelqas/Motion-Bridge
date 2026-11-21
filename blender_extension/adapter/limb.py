"""Which way a knee bends, and a check that it never bends the other way.

The two-bone solver needs a bend direction (the pole). Taking it from where the knee happens to be relative to the
*new* hip-to-foot line is wrong: when the foot moves ahead, that line tilts forward and a straight leg's knee ends up
"behind" it, so the knee folds backwards. The bend direction is instead the plane the leg itself bends in (the
animation's knee relative to the animation's own hip-to-ankle line); for a straight leg, where that plane is
undefined, the front of the foot. ``knee_sign`` records, once per leg, whether this rig's knees bend toward the front
of the foot (people) or away from it (a digitigrade leg), so the check works for both.
"""

from __future__ import annotations

from mathutils import Vector

STRAIGHT = 0.05  # bend smaller than this fraction of the thigh: the leg is straight, its plane says nothing
REVERSED = 0.02  # bent the other way by more than this fraction of the thigh: reversed


def bend(hip: Vector, knee: Vector, ankle: Vector) -> Vector:
    """The knee's offset from the hip-to-ankle line (zero for a straight leg)."""
    axis = ankle - hip
    if axis.length < 1e-12:
        return Vector((0.0, 0.0, 0.0))
    axis = axis.normalized()
    v = knee - hip
    return v - axis * v.dot(axis)


def front(ankle: Vector, toe: Vector, up: Vector, fallback: Vector) -> Vector:
    """The horizontal direction the foot points to (fallback when the foot is vertical or has no length)."""
    f = toe - ankle
    f = f - up * f.dot(up)
    return f.normalized() if f.length > 1e-9 else fallback.normalized()


def knee_sign(hip: Vector, knee: Vector, ankle: Vector, foot_front: Vector, thigh: float) -> float:
    b = bend(hip, knee, ankle)
    if b.length < STRAIGHT * thigh:
        return 1.0  # a straight leg: assume knees bend toward the front of the foot
    return 1.0 if b.dot(foot_front) >= 0.0 else -1.0


def pole_hint(hip: Vector, knee: Vector, ankle: Vector, foot_front: Vector, sign: float, thigh: float) -> Vector:
    """A pole for ``_two_bone`` large enough to decide the bend alone."""
    b = bend(hip, knee, ankle)
    d = b.normalized() if b.length >= STRAIGHT * thigh and b.dot(foot_front) * sign >= 0.0 else foot_front * sign
    return d * (50.0 * thigh)


def reversed_knee(hip: Vector, knee: Vector, ankle: Vector, foot_front: Vector, sign: float, thigh: float) -> bool:
    return bend(hip, knee, ankle).dot(foot_front) * sign < -REVERSED * thigh


def toe_point(arm, foot: str) -> tuple[str, str]:
    """The point a foot rolls over (the ball): a toe/ball child's head, else the foot's tail. (bone, "head"|"tail")"""
    kids = [c for c in arm.data.bones[foot].children if any(k in c.name.lower() for k in ("ball", "toe"))]
    if kids:
        return sorted(kids, key=lambda c: len(c.name))[0].name, "head"
    return foot, "tail"


def toe_position(arm, toe: tuple[str, str]) -> Vector:
    bone, end = toe
    pb = arm.pose.bones[bone]
    return (pb.head if end == "head" else pb.tail).copy()
