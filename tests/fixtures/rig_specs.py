"""Geometric specs of the test rigs, shared by unit tests and scripts/make_fixtures.py.

Pure Python (no bpy, no core imports) so Blender can import it while generating the
``assets/rig_fixture_*.blend`` files and unit tests can build identical ``RigData``.

Blender conventions: Z up, the character faces -Y, its left side is +X.

* Fixture A: T-pose, palms down, ``index_01.L`` style names, roll 0, quaternion bones.
* Fixture B: A-pose (arms 40 deg down), Mixamo-style names (``mixamorig:LeftHandIndex1``),
  finger roll 90 deg, Euler XYZ finger bones, non-deforming tip bones (``...4``).
"""

from __future__ import annotations

import math
from typing import Any

FINGER_LAYOUT = {
    # finger: (lateral offset y at the knuckles, phalanx lengths)
    "index": (-0.027, (0.040, 0.025, 0.020)),
    "middle": (-0.009, (0.045, 0.028, 0.022)),
    "ring": (0.009, (0.042, 0.026, 0.021)),
    "pinky": (0.026, (0.033, 0.021, 0.018)),
}
THUMB_POINTS = [(0.715, -0.022, 1.402), (0.745, -0.045, 1.395), (0.768, -0.060, 1.391), (0.786, -0.071, 1.388)]
SHOULDER_PIVOT_Z = 1.41


def _rot_y(p: tuple[float, float, float], pivot: tuple[float, float, float], angle: float) -> tuple[float, float, float]:
    x, y, z = p[0] - pivot[0], p[1] - pivot[1], p[2] - pivot[2]
    c, s = math.cos(angle), math.sin(angle)
    return (pivot[0] + x * c + z * s, pivot[1] + y, pivot[2] - x * s + z * c)


def _bone(name, parent, head, tail, roll=0.0, connect=False, deform=True, mode="QUATERNION") -> dict[str, Any]:
    return {
        "name": name, "parent": parent, "head": tuple(head), "tail": tuple(tail), "roll": roll,
        "connect": connect, "deform": deform, "rotation_mode": mode,
    }


def _humanoid(naming: str, arm_drop_deg: float, finger_roll: float, thumb_roll: float,
              finger_mode: str, tips: bool) -> list[dict[str, Any]]:
    bones: list[dict[str, Any]] = []
    if naming == "A":
        names = {"spine": "spine", "chest": "chest", "neck": "neck", "head": "head"}
    else:
        names = {"spine": "mixamorig:Spine", "chest": "mixamorig:Spine1", "neck": "mixamorig:Neck", "head": "mixamorig:Head"}
    bones.append(_bone(names["spine"], None, (0, 0, 1.0), (0, 0, 1.25)))
    bones.append(_bone(names["chest"], names["spine"], (0, 0, 1.25), (0, 0, 1.42), connect=True))
    bones.append(_bone(names["neck"], names["chest"], (0, 0, 1.42), (0, 0, 1.52), connect=True))
    bones.append(_bone(names["head"], names["neck"], (0, 0, 1.52), (0, 0, 1.75), connect=True))

    for side, s in (("L", 1.0), ("R", -1.0)):
        full = "Left" if side == "L" else "Right"

        def n(kind: str, finger: str = "", seg: int = 0) -> str:
            if naming == "A":
                if kind == "finger":
                    return f"{finger}_{seg:02d}.{side}"
                return f"{kind}.{side}"
            mix = {"shoulder": "Shoulder", "upper_arm": "Arm", "forearm": "ForeArm", "hand": "Hand"}
            if kind == "finger":
                return f"mixamorig:{full}Hand{finger.capitalize()}{seg}"
            return f"mixamorig:{full}{mix[kind]}"

        pivot = (s * 0.16, 0.0, SHOULDER_PIVOT_Z)
        drop = math.radians(arm_drop_deg) * (1.0 if s > 0 else -1.0)

        def P(x: float, y: float, z: float) -> tuple[float, float, float]:
            return _rot_y((s * x, y, z), pivot, drop)

        bones.append(_bone(n("shoulder"), names["chest"], (s * 0.03, 0, 1.40), (s * 0.16, 0, SHOULDER_PIVOT_Z)))
        bones.append(_bone(n("upper_arm"), n("shoulder"), P(0.16, 0, 1.41), P(0.44, 0, 1.41), connect=True))
        bones.append(_bone(n("forearm"), n("upper_arm"), P(0.44, 0, 1.41), P(0.70, 0, 1.41), connect=True))
        bones.append(_bone(n("hand"), n("forearm"), P(0.70, 0, 1.41), P(0.79, 0, 1.41), connect=True))

        thumb = [P(*pt) for pt in THUMB_POINTS]
        segs = [("thumb", i + 1, thumb[i], thumb[i + 1]) for i in range(3)]
        parent = n("hand")
        for finger, seg, head, tail in segs:
            name = n("finger", finger, seg)
            bones.append(_bone(name, parent, head, tail, roll=thumb_roll * s, connect=seg > 1))
            parent = name
        if tips:
            direction = [tail[i] - head[i] for i in range(3)]
            length = math.sqrt(sum(v * v for v in direction))
            unit = [v / length for v in direction]
            tip_tail = tuple(thumb[-1][i] + unit[i] * 0.012 for i in range(3))
            bones.append(_bone(n("finger", "thumb", 4), parent, thumb[-1], tip_tail, roll=thumb_roll * s,
                               connect=True, deform=False))

        for finger, (y, lengths) in FINGER_LAYOUT.items():
            x = 0.79
            parent = n("hand")
            for seg, length in enumerate(lengths, start=1):
                head, tail = P(x, y, 1.41), P(x + length, y, 1.41)
                name = n("finger", finger, seg)
                bones.append(_bone(name, parent, head, tail, roll=finger_roll * s, connect=seg > 1, mode=finger_mode))
                parent = name
                x += length
            if tips:
                bones.append(_bone(n("finger", finger, 4), parent, P(x, y, 1.41), P(x + 0.012, y, 1.41),
                                   roll=finger_roll * s, connect=True, deform=False, mode=finger_mode))
    return bones


def fixture_a() -> list[dict[str, Any]]:
    return _humanoid("A", arm_drop_deg=0.0, finger_roll=0.0, thumb_roll=0.0, finger_mode="QUATERNION", tips=False)


def fixture_b() -> list[dict[str, Any]]:
    return _humanoid("B", arm_drop_deg=40.0, finger_roll=math.pi / 2, thumb_roll=0.6, finger_mode="XYZ", tips=True)


FIXTURES = {"rig_fixture_a": ("RigA", fixture_a), "rig_fixture_b": ("RigB", fixture_b)}


# -- Port of Blender's vec_roll_to_mat3_normalized (for building RigData without Blender) --

def bone_rest_matrix(head, tail, roll: float) -> list[list[float]]:
    d = [tail[i] - head[i] for i in range(3)]
    ln = math.sqrt(sum(v * v for v in d))
    x, y, z = d[0] / ln, d[1] / ln, d[2] / ln
    theta = 1.0 + y
    theta_alt = x * x + z * z
    if theta > 6.1e-3 or theta_alt > (2.5e-4) ** 2:
        if theta <= 6.1e-3:
            theta = theta_alt * 0.5 + theta_alt * theta_alt * 0.125
        col0 = (1 - x * x / theta, -x, -x * z / theta)
        col1 = (x, y, z)
        col2 = (-x * z / theta, -z, 1 - z * z / theta)
    else:
        col0, col1, col2 = (-1.0, 0.0, 0.0), (0.0, -1.0, 0.0), (0.0, 0.0, 1.0)
    # rotation by `roll` about the bone axis (Rodrigues), applied to the basis columns
    c, s = math.cos(roll), math.sin(roll)
    k = (x, y, z)

    def rot(v):
        kv = k[0] * v[0] + k[1] * v[1] + k[2] * v[2]
        cr = (k[1] * v[2] - k[2] * v[1], k[2] * v[0] - k[0] * v[2], k[0] * v[1] - k[1] * v[0])
        return tuple(v[i] * c + cr[i] * s + k[i] * kv * (1 - c) for i in range(3))

    c0, c1, c2 = rot(col0), rot(col1), rot(col2)
    return [
        [c0[0], c1[0], c2[0], head[0]],
        [c0[1], c1[1], c2[1], head[1]],
        [c0[2], c1[2], c2[2], head[2]],
        [0.0, 0.0, 0.0, 1.0],
    ]
