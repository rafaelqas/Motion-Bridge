"""Pure-Python vector, matrix and quaternion helpers (no ``bpy``/``mathutils``).

Conventions (identical to Blender):

* Quaternions are ``(w, x, y, z)`` tuples.
* 3x3 matrices are row-major tuples of rows and act on column vectors: ``v' = M @ v``.
  The columns of a bone's rest matrix are its local X, Y, Z axes in armature space.
* Euler orders name the order in which rotations are applied (``'XYZ'``: X first),
  i.e. ``R = Rz @ Ry @ Rx`` for ``'XYZ'``.
"""

from __future__ import annotations

import math
from typing import Sequence

Vec3 = tuple[float, float, float]
Quat = tuple[float, float, float, float]
Mat3 = tuple[Vec3, Vec3, Vec3]

EPS = 1e-12
IDENTITY_QUAT: Quat = (1.0, 0.0, 0.0, 0.0)
EULER_ORDERS = ("XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX")

# Blender's rotOrders table: axis indices (i, j, k) and parity.
_ROT_ORDERS: dict[str, tuple[tuple[int, int, int], int]] = {
    "XYZ": ((0, 1, 2), 0),
    "XZY": ((0, 2, 1), 1),
    "YXZ": ((1, 0, 2), 1),
    "YZX": ((1, 2, 0), 0),
    "ZXY": ((2, 0, 1), 0),
    "ZYX": ((2, 1, 0), 1),
}


# -- vectors -----------------------------------------------------------------

def v3(values: Sequence[float]) -> Vec3:
    return (float(values[0]), float(values[1]), float(values[2]))


def add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def scale(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def length(a: Vec3) -> float:
    return math.sqrt(dot(a, a))


def normalize(a: Vec3, eps: float = EPS) -> Vec3:
    n = length(a)
    if n <= eps:
        raise ValueError("cannot normalize a zero-length vector")
    return (a[0] / n, a[1] / n, a[2] / n)


def normalize_or(a: Vec3, fallback: Vec3, eps: float = 1e-9) -> Vec3:
    n = length(a)
    return fallback if n <= eps else (a[0] / n, a[1] / n, a[2] / n)


def reject(a: Vec3, axis_unit: Vec3) -> Vec3:
    """Component of ``a`` perpendicular to the unit vector ``axis_unit``."""
    return sub(a, scale(axis_unit, dot(a, axis_unit)))


def angle_between(a: Vec3, b: Vec3) -> float:
    na, nb = length(a), length(b)
    if na <= EPS or nb <= EPS:
        return 0.0
    c = max(-1.0, min(1.0, dot(a, b) / (na * nb)))
    return math.acos(c)


def mean(vectors: Sequence[Vec3]) -> Vec3:
    n = len(vectors)
    if n == 0:
        raise ValueError("mean of no vectors")
    return (sum(v[0] for v in vectors) / n, sum(v[1] for v in vectors) / n, sum(v[2] for v in vectors) / n)


# -- matrices ----------------------------------------------------------------

def mat3_from_mat4(m4: Sequence[Sequence[float]]) -> Mat3:
    return (
        (float(m4[0][0]), float(m4[0][1]), float(m4[0][2])),
        (float(m4[1][0]), float(m4[1][1]), float(m4[1][2])),
        (float(m4[2][0]), float(m4[2][1]), float(m4[2][2])),
    )


def mat3_col(m: Mat3, c: int) -> Vec3:
    return (m[0][c], m[1][c], m[2][c])


def mat3_transpose(m: Mat3) -> Mat3:
    return ((m[0][0], m[1][0], m[2][0]), (m[0][1], m[1][1], m[2][1]), (m[0][2], m[1][2], m[2][2]))


def mat3_mul_vec(m: Mat3, v: Vec3) -> Vec3:
    return (dot(m[0], v), dot(m[1], v), dot(m[2], v))


def mat3_mul(a: Mat3, b: Mat3) -> Mat3:
    bt = mat3_transpose(b)
    return tuple(tuple(dot(a[r], bt[c]) for c in range(3)) for r in range(3))  # type: ignore[return-value]


def mat3_orthonormalize(m: Mat3) -> Mat3:
    """Remove scale/shear from a rest matrix (Gram-Schmidt on Y, then Z, X = Y x Z)."""
    y = normalize(mat3_col(m, 1))
    z = normalize(reject(mat3_col(m, 2), y))
    x = cross(y, z)
    return ((x[0], y[0], z[0]), (x[1], y[1], z[1]), (x[2], y[2], z[2]))


# -- quaternions -------------------------------------------------------------

def q_normalize(q: Sequence[float]) -> Quat:
    n = math.sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3])
    if n <= EPS:
        raise ValueError("cannot normalize a zero quaternion")
    return (q[0] / n, q[1] / n, q[2] / n, q[3] / n)


def q_mul(a: Quat, b: Quat) -> Quat:
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


def q_conj(q: Quat) -> Quat:
    return (q[0], -q[1], -q[2], -q[3])


def q_dot(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]


def q_from_axis_angle(axis: Vec3, angle: float) -> Quat:
    ax = normalize(axis)
    s = math.sin(angle * 0.5)
    return (math.cos(angle * 0.5), ax[0] * s, ax[1] * s, ax[2] * s)


def q_rotate(q: Quat, v: Vec3) -> Vec3:
    p = (0.0, v[0], v[1], v[2])
    r = q_mul(q_mul(q, p), q_conj(q))
    return (r[1], r[2], r[3])


def q_angle(a: Sequence[float], b: Sequence[float]) -> float:
    """Rotation angle (radians, 0..pi) between two orientations; sign-invariant.

    Uses ``atan2`` on the relative rotation, which stays precise for tiny angles
    (``acos`` near 1 loses about half of the significant digits).
    """
    qa = q_normalize(a)
    qb = q_normalize(b)
    rel = q_mul(q_conj(qa), qb)  # type: ignore[arg-type]
    vec = math.sqrt(rel[1] * rel[1] + rel[2] * rel[2] + rel[3] * rel[3])
    return 2.0 * math.atan2(vec, abs(rel[0]))


def q_align_hemisphere(q: Quat, reference: Sequence[float]) -> Quat:
    """Return ``q`` or ``-q`` so that it lies in the same hemisphere as ``reference``."""
    return q if q_dot(q, reference) >= 0.0 else (-q[0], -q[1], -q[2], -q[3])


def q_slerp(a: Quat, b: Quat, t: float) -> Quat:
    b = q_align_hemisphere(b, a)
    d = max(-1.0, min(1.0, q_dot(a, b)))
    if d > 0.9995:
        return q_normalize(tuple(a[i] + (b[i] - a[i]) * t for i in range(4)))
    theta = math.acos(d)
    s = math.sin(theta)
    wa = math.sin((1.0 - t) * theta) / s
    wb = math.sin(t * theta) / s
    return (wa * a[0] + wb * b[0], wa * a[1] + wb * b[1], wa * a[2] + wb * b[2], wa * a[3] + wb * b[3])


def q_nlerp(a: Quat, b: Quat, t: float) -> Quat:
    b = q_align_hemisphere(b, a)
    return q_normalize(tuple(a[i] + (b[i] - a[i]) * t for i in range(4)))


def q_to_mat3(q: Sequence[float]) -> Mat3:
    w, x, y, z = q_normalize(q)
    return (
        (1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - w * z), 2.0 * (x * z + w * y)),
        (2.0 * (x * y + w * z), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - w * x)),
        (2.0 * (x * z - w * y), 2.0 * (y * z + w * x), 1.0 - 2.0 * (x * x + y * y)),
    )


def mat3_to_q(m: Mat3) -> Quat:
    tr = m[0][0] + m[1][1] + m[2][2]
    if tr > 0.0:
        s = math.sqrt(tr + 1.0) * 2.0
        q = (0.25 * s, (m[2][1] - m[1][2]) / s, (m[0][2] - m[2][0]) / s, (m[1][0] - m[0][1]) / s)
    elif m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = math.sqrt(1.0 + m[0][0] - m[1][1] - m[2][2]) * 2.0
        q = ((m[2][1] - m[1][2]) / s, 0.25 * s, (m[0][1] + m[1][0]) / s, (m[0][2] + m[2][0]) / s)
    elif m[1][1] > m[2][2]:
        s = math.sqrt(1.0 + m[1][1] - m[0][0] - m[2][2]) * 2.0
        q = ((m[0][2] - m[2][0]) / s, (m[0][1] + m[1][0]) / s, 0.25 * s, (m[1][2] + m[2][1]) / s)
    else:
        s = math.sqrt(1.0 + m[2][2] - m[0][0] - m[1][1]) * 2.0
        q = ((m[1][0] - m[0][1]) / s, (m[0][2] + m[2][0]) / s, (m[1][2] + m[2][1]) / s, 0.25 * s)
    q = q_normalize(q)
    return q if q[0] >= 0.0 else (-q[0], -q[1], -q[2], -q[3])


# -- Euler (port of Blender's eulO_to_quat / mat3_normalized_to_eulo2) ------

def euler_to_q(euler: Sequence[float], order: str) -> Quat:
    (i, j, k), parity = _ROT_ORDERS[order]
    ti = euler[i] * 0.5
    tj = euler[j] * (-0.5 if parity else 0.5)
    th = euler[k] * 0.5
    ci, cj, ch = math.cos(ti), math.cos(tj), math.cos(th)
    si, sj, sh = math.sin(ti), math.sin(tj), math.sin(th)
    cc, cs, sc, ss = ci * ch, ci * sh, si * ch, si * sh
    a = [0.0, 0.0, 0.0]
    a[i] = cj * sc - sj * cs
    a[j] = cj * ss + sj * cc
    a[k] = cj * cs - sj * sc
    q = [cj * cc + sj * ss, a[0], a[1], a[2]]
    if parity:
        q[j + 1] = -q[j + 1]
    return (q[0], q[1], q[2], q[3])


def _mat3_to_euler_pair(m: Mat3, order: str) -> tuple[list[float], list[float]]:
    (i, j, k), parity = _ROT_ORDERS[order]

    def bl(c: int, r: int) -> float:  # Blender stores mat[column][row]
        return m[r][c]

    cy = math.hypot(bl(i, i), bl(i, j))
    e1 = [0.0, 0.0, 0.0]
    e2 = [0.0, 0.0, 0.0]
    if cy > 16.0 * 1.1920929e-07:
        e1[i] = math.atan2(bl(j, k), bl(k, k))
        e1[j] = math.atan2(-bl(i, k), cy)
        e1[k] = math.atan2(bl(i, j), bl(i, i))
        e2[i] = math.atan2(-bl(j, k), -bl(k, k))
        e2[j] = math.atan2(-bl(i, k), -cy)
        e2[k] = math.atan2(-bl(i, j), -bl(i, i))
    else:
        e1[i] = math.atan2(-bl(k, j), bl(j, j))
        e1[j] = math.atan2(-bl(i, k), cy)
        e1[k] = 0.0
        e2 = list(e1)
    if parity:
        e1 = [-v for v in e1]
        e2 = [-v for v in e2]
    return e1, e2


def _compatible_euler(eul: list[float], old: Sequence[float]) -> list[float]:
    pi_thresh = 5.1
    pi_x2 = 2.0 * math.pi
    eul = list(eul)
    deul = [0.0, 0.0, 0.0]
    for i in range(3):
        deul[i] = eul[i] - old[i]
        if deul[i] > pi_thresh:
            eul[i] -= math.floor((deul[i] / pi_x2) + 0.5) * pi_x2
            deul[i] = eul[i] - old[i]
        elif deul[i] < -pi_thresh:
            eul[i] += math.floor((-deul[i] / pi_x2) + 0.5) * pi_x2
            deul[i] = eul[i] - old[i]
    for a, b, c in ((0, 1, 2), (1, 2, 0), (2, 0, 1)):
        if abs(deul[a]) > 3.2 and abs(deul[b]) < 1.6 and abs(deul[c]) < 1.6:
            eul[a] += -pi_x2 if deul[a] > 0.0 else pi_x2
    return eul


def q_to_euler(q: Sequence[float], order: str, compat: Sequence[float] | None = None) -> Vec3:
    m = q_to_mat3(q)
    e1, e2 = _mat3_to_euler_pair(m, order)
    if compat is None:
        best = e1 if (abs(e1[0]) + abs(e1[1]) + abs(e1[2])) <= (abs(e2[0]) + abs(e2[1]) + abs(e2[2])) else e2
        return (best[0], best[1], best[2])
    c1 = _compatible_euler(e1, compat)
    c2 = _compatible_euler(e2, compat)
    d1 = sum(abs(c1[i] - compat[i]) for i in range(3))
    d2 = sum(abs(c2[i] - compat[i]) for i in range(3))
    best = c1 if d1 <= d2 else c2
    return (best[0], best[1], best[2])


# -- axis-angle --------------------------------------------------------------

def q_to_axis_angle(q: Sequence[float], previous_axis: Vec3 | None = None) -> tuple[float, Vec3]:
    w, x, y, z = q_normalize(q)
    if w < 0.0:
        w, x, y, z = -w, -x, -y, -z
    angle = 2.0 * math.acos(max(-1.0, min(1.0, w)))
    s = math.sqrt(max(0.0, 1.0 - w * w))
    if s < 1e-9:
        axis = previous_axis if previous_axis is not None else (0.0, 1.0, 0.0)
        return 0.0, axis
    axis = (x / s, y / s, z / s)
    if previous_axis is not None and dot(axis, previous_axis) < 0.0:
        axis = (-axis[0], -axis[1], -axis[2])
        angle = -angle
    return angle, axis


def axis_angle_to_q(angle: float, axis: Vec3) -> Quat:
    if length(axis) <= EPS:
        return IDENTITY_QUAT
    return q_from_axis_angle(axis, angle)


def round_seq(values: Sequence[float], digits: int = 6) -> list[float]:
    out = []
    for v in values:
        r = round(float(v), digits)
        out.append(0.0 if r == 0.0 else r)  # avoid "-0.0" in deterministic output
    return out
