"""Small mesh-geometry helpers shared by the contact solvers (schema 1.21)."""

from __future__ import annotations

from mathutils import Vector

# three rays, far from any axis: a point is inside when most of them leave the mesh through an odd number of faces
# (one ray grazing an edge or a vertex counts a face twice or not at all; a vote of three does not care)
RAYS = (Vector((0.31, 0.57, 0.76)).normalized(), Vector((-0.67, 0.23, 0.71)).normalized(),
        Vector((0.52, -0.81, -0.27)).normalized())


def _crossings(bvh, p: Vector, ray: Vector) -> int:
    hits, origin = 0, p.copy()
    for _k in range(64):
        h = bvh.ray_cast(origin, ray)
        if h[0] is None:
            break
        hits += 1
        origin = h[0] + ray * 1e-5
    return hits


def is_inside(bvh, p: Vector) -> bool:
    """``p`` is inside the closed mesh of ``bvh`` (same space)."""
    return sum(_crossings(bvh, p, r) % 2 for r in RAYS) >= 2


def inside_depth(bvh, points, tol: float) -> float:
    """How deep the deepest of ``points`` is inside the mesh, counting only more than ``tol`` (0: none)."""
    deepest = 0.0
    for p in points:
        loc, _n, _i, d = bvh.find_nearest(p)
        if loc is None or d <= max(tol, deepest):
            continue
        if is_inside(bvh, p):
            deepest = d
    return deepest
