"""The body on scene objects (schema 1.22): a seat the hips rest on, and the skin kept out of the scene's meshes.

* ``Seat``: how far the skin of the hips and thighs is above a seat object (the ray straight down from each vertex
  onto a face that looks up), or how deep it is in it (the ray straight up out of it). The solver moves the hips by
  that much, so they rest on the seat: no gap, never inside.
* ``SceneObjects``: the deformed skin of the character against every other visible mesh of the scene (objects this
  character holds, while it holds them, do not count), measured with the 3-ray inside vote.

Everything is in world space, on the evaluated scene.
"""

from __future__ import annotations

from typing import Any

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from .meshgeom import is_inside

UP = Vector((0.0, 0.0, 1.0))
LOWEST = 400  # skin points tried against a seat


def _argmax_groups(mesh: bpy.types.Object) -> list[str | None]:
    """The bone each vertex follows most (no 0.5 floor: a blended buttock still belongs to the hips or a thigh)."""
    groups = {g.index: g.name for g in mesh.vertex_groups}
    out = []
    for v in mesh.data.vertices:
        best = max(((groups.get(g.group), g.weight) for g in v.groups), key=lambda x: x[1], default=(None, 0.0))
        out.append(best[0] if best[1] > 0.0 else None)
    return out


class Skin:
    """The character's deformed skin at the current frame: world positions (numpy) and the bone each vertex follows."""

    def __init__(self, meshes: list[bpy.types.Object]) -> None:
        self.meshes = meshes
        self.names: list[str | None] = [None]
        idx: dict[str | None, int] = {None: 0}
        self.groups = {}
        for m in meshes:
            ids = []
            for g in _argmax_groups(m):
                if g not in idx:
                    idx[g] = len(self.names)
                    self.names.append(g)
                ids.append(idx[g])
            self.groups[m.name] = np.array(ids, dtype=np.int32)
        self.index = idx

    def points(self, bones: set[str] | None = None):
        """(N x 3 world positions, N bone ids): every vertex, or those following ``bones``."""
        dg = bpy.context.evaluated_depsgraph_get()
        cos, gids = [], []
        want = None if bones is None else np.array(sorted(self.index[b] for b in bones if b in self.index), dtype=np.int32)
        for mo in self.meshes:
            ev = mo.evaluated_get(dg)
            me = ev.to_mesh()
            try:
                grp = self.groups[mo.name]
                n = len(me.vertices)
                if len(grp) != n or n == 0:
                    continue
                co = np.empty(n * 3, dtype=np.float64)
                me.vertices.foreach_get("co", co)
                co = co.reshape(n, 3)
                keep = np.ones(n, dtype=bool) if want is None else np.isin(grp, want)
                mw = np.array(ev.matrix_world, dtype=np.float64)
                cos.append(co[keep] @ mw[:3, :3].T + mw[:3, 3])
                gids.append(grp[keep])
            finally:
                ev.to_mesh_clear()
        if not cos:
            return np.zeros((0, 3)), np.zeros(0, dtype=np.int32)
        return np.concatenate(cos), np.concatenate(gids)


def _bvh_of(ob: bpy.types.Object) -> tuple[Any, Vector, Vector] | None:
    dg = bpy.context.evaluated_depsgraph_get()
    ev = ob.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        vs = [ev.matrix_world @ v.co for v in me.vertices]
        if not vs or not me.polygons:
            return None
        return (BVHTree.FromPolygons(vs, [p.vertices[:] for p in me.polygons]),
                Vector(tuple(min(c) for c in zip(*vs))), Vector(tuple(max(c) for c in zip(*vs))))
    finally:
        ev.to_mesh_clear()


class Seat:
    """A seat object and the skin that rests on it."""

    def __init__(self, ob: bpy.types.Object, skin: Skin, bones: set[str], reach: float) -> None:
        self.ob, self.skin, self.bones, self.reach = ob, skin, bones, reach
        self._key = None
        self._bvh = None

    def bvh(self):
        key = tuple(round(x, 6) for row in self.ob.matrix_world for x in row)
        if key != self._key:
            self._key, self._bvh = key, _bvh_of(self.ob)
        return self._bvh

    def gap(self) -> dict[str, Any]:
        """``gap``: how far the lowest resting point is above the seat (negative: how deep the deepest is in it; None:
        no skin over the seat). ``over``: how many skin points are over it. ``bone``: the bone that skin point follows
        (the part that rests on the seat)."""
        got = self.bvh()
        if got is None:
            return {"gap": None, "over": 0}
        bvh, lo, hi = got
        co, gid = self.skin.points(self.bones)
        margin = 0.05 * self.reach
        m = ((co[:, 0] >= lo.x - margin) & (co[:, 0] <= hi.x + margin) & (co[:, 1] >= lo.y - margin)
             & (co[:, 1] <= hi.y + margin) & (co[:, 2] <= hi.z + self.reach) & (co[:, 2] >= lo.z - 0.3 * self.reach))
        co, gid = co[m], gid[m]
        if len(co) > LOWEST:  # the lowest points decide where the skin rests (and every one under the top)
            keep = np.argsort(co[:, 2])[:LOWEST]
            co, gid = co[keep], gid[keep]
        lift, low, over = 0.0, None, 0
        lift_g = low_g = None
        for c, g in zip(co, gid):
            p = Vector(c)
            # under the seat's top (inside it, or through it): the ray up ends on a face that looks up
            under, o, travelled = None, p.copy(), 0.0
            for _k in range(16):
                h = bvh.ray_cast(o, UP)
                if h[0] is None:
                    break
                travelled += h[3]
                if h[1].dot(UP) > 0.3:
                    under = travelled
                o = h[0] + UP * 1e-5
                travelled += 1e-5
            if under is not None:
                if under > lift:
                    lift, lift_g = under, int(g)
                over += 1
                continue
            h = bvh.ray_cast(p, -UP)
            if h[0] is not None and h[1].dot(UP) > 0.3:
                over += 1
                if low is None or h[3] < low:
                    low, low_g = h[3], int(g)
        g_ = lift_g if lift > 0.0 else low_g
        bone = self.skin.names[g_] if g_ is not None else None
        if lift > 0.0:
            return {"gap": -lift, "over": over, "bone": bone}
        return {"gap": low, "over": over, "bone": bone}

    def top_center(self) -> Vector | None:
        got = self.bvh()
        if got is None:
            return None
        bvh, lo, hi = got
        c = (lo + hi) * 0.5
        h = bvh.ray_cast(Vector((c.x, c.y, hi.z + 1.0)), -UP)
        return h[0] if h[0] is not None else Vector((c.x, c.y, hi.z))


def _carried_by(ob, arm, meshes) -> bool:
    """The object moves with the character (parented to it or to its skin, or constrained to it: a hat on the head)."""
    seen = 0
    o = ob
    while o is not None and seen < 64:
        if o is arm or o in meshes:
            return True
        if any(getattr(c, "target", None) is arm and not c.mute and c.influence > 0.5 and not c.name.startswith("MB_attach")
               for c in o.constraints):
            return True
        o, seen = o.parent, seen + 1
    return False


class SceneObjects:
    """The other meshes of the scene, for the skin-inside check."""

    def __init__(self, character_id: str, meshes: list[bpy.types.Object], skin_names: list[str | None] | None = None) -> None:
        from . import attach as attach_mod

        self.skin_names = skin_names
        self.held = {o.name: attach_mod.held_window(o) for o in attach_mod.attached_objects(character_id)}
        arm = next((m.object for me in meshes for m in me.modifiers if m.type == "ARMATURE" and m.object), None)
        self.objs = [ob for ob in bpy.context.scene.objects if ob.type == "MESH" and ob not in meshes
                     and not ob.hide_get() and not ob.get("motionbridge_owned") and ob.visible_get()
                     and not _carried_by(ob, arm, meshes)]
        self._cache: dict[str, Any] = {}

    def _get(self, ob):
        key = f"{ob.name}:{tuple(round(x, 6) for row in ob.matrix_world for x in row)}"
        if key not in self._cache:
            self._cache[key] = _bvh_of(ob)
        return self._cache[key]

    def into(self, t: float, pts, tol: float) -> dict[str, tuple[float, str | None]]:
        """{object: (deepest, bone of that skin point)} for skin points more than ``tol`` inside an object
        (``pts``: Skin.points' result)."""
        out: dict[str, tuple[float, str | None]] = {}
        co, gid = pts
        if not self.objs or not len(co):
            return out
        lo_s, hi_s = co.min(axis=0), co.max(axis=0)
        for ob in self.objs:
            w = self.held.get(ob.name)
            if w is not None and w[0] - 1e-6 <= t < w[1]:
                continue  # in this character's hand then: it moves with it
            got = self._get(ob)
            if got is None:
                continue
            bvh, lo, hi = got
            if any(lo_s[i] > hi[i] + tol or hi_s[i] < lo[i] - tol for i in range(3)):
                continue
            m = np.all((co >= np.array(lo) - tol) & (co <= np.array(hi) + tol), axis=1)
            deepest, bone = 0.0, None
            for c, g in zip(co[m], gid[m]):
                p = Vector(c)
                loc, _n, _i, d = bvh.find_nearest(p)
                if loc is None or d <= max(tol, deepest):
                    continue
                if is_inside(bvh, p):
                    deepest, bone = d, self.skin_names[int(g)] if self.skin_names else None
            if deepest > 0.0:
                out[ob.name] = (deepest, bone)
        return out


def near_parts(objects: "SceneObjects", t: float, pts, part_of: list[str | None], near: float, tol: float
               ) -> list[dict[str, Any]]:
    """Raw contact facts (schema 1.22): for each body part (``part_of``: skin bone id -> part name) within ``near`` of a
    scene object, the nearest skin point and its gap (negative: that deep inside). World units; the caller converts."""
    out: list[dict[str, Any]] = []
    co, gid = pts
    if not objects.objs or not len(co):
        return out
    lo_s, hi_s = co.min(axis=0), co.max(axis=0)
    parts = np.array([part_of[int(g)] or "" for g in range(len(part_of))], dtype=object)
    for ob in objects.objs:
        w = objects.held.get(ob.name)
        if w is not None and w[0] - 1e-6 <= t < w[1]:
            continue
        got = objects._get(ob)
        if got is None:
            continue
        bvh, lo, hi = got
        if any(lo_s[i] > hi[i] + near or hi_s[i] < lo[i] - near for i in range(3)):
            continue
        m = np.all((co >= np.array(lo) - near) & (co <= np.array(hi) + near), axis=1)
        best: dict[str, tuple[float, Vector]] = {}
        inside_box = np.all((co >= np.array(lo)) & (co <= np.array(hi)), axis=1)
        for c, g, ib in zip(co[m], gid[m], inside_box[m]):
            part = parts[int(g)]
            if not part:
                continue
            p = Vector(c)
            loc, _n, _i, d = bvh.find_nearest(p)
            if loc is None or d > near:
                continue
            gap = -d if (ib and d > tol and is_inside(bvh, p)) else d
            cur = best.get(part)
            if cur is None or gap < cur[0]:
                best[part] = (gap, p)
        for part, (gap, p) in sorted(best.items(), key=lambda kv: kv[1][0]):
            out.append({"part": part, "object": ob.name, "gap": gap, "at": p})
    return out


def object_boxes(objects: "SceneObjects", t: float, pts, reach: float) -> list[tuple[str, list[Vector]]]:
    """The scene objects within ``reach`` of the skin: their 8 bounding-box corners (world)."""
    co, _g = pts
    out = []
    if not len(co):
        return out
    lo_s, hi_s = co.min(axis=0), co.max(axis=0)
    for ob in objects.objs:
        w = objects.held.get(ob.name)
        if w is not None and w[0] - 1e-6 <= t < w[1]:
            continue
        got = objects._get(ob)
        if got is None:
            continue
        _bvh, lo, hi = got
        if any(lo_s[i] > hi[i] + reach or hi_s[i] < lo[i] - reach for i in range(3)):
            continue
        out.append((ob.name, [Vector((x, y, z)) for x in (lo.x, hi.x) for y in (lo.y, hi.y) for z in (lo.z, hi.z)]))
    return out
