"""Object attachment for grasp_object: from the grasp frame on, the object follows the hand bone.

Reversible by design. The object's original parenting is stored on the object (custom property) and
replaced by two Child Of constraints owned by MotionBridge:

* ``MB_attach_from``: the original parent (bone or object), so before the grasp nothing changes;
* ``MB_attach_hand``: the hand bone, with its inverse taken at the grasp frame, so there is no jump.

Their influences switch at the grasp frame (constant keys) in a small Action owned by MotionBridge.
Removing the grasp (or attaching again) restores the parent, the matrices and the Action.

Objects that already have their own animation or constraints (a prop the animator hands from the head to
the hand, say) are never edited. They get an *overlay* instead:

* a helper empty ``MB_hold_<object>``, child of the hand bone, placed where the object is just before the
  grasp (before the object's own animation changes at that frame);
* ``MB_attach_hold``: a Copy Transforms constraint at the end of the object's stack, targeting the helper.
  A driver with a simple expression turns it on at the grasp frame and off at the *release* frame: the first
  key after the grasp where the object's own animation changes (it flies off, goes back to the head...).
  Everything the animator set up still runs; MotionBridge only replaces the result while the hand holds it.
"""

from __future__ import annotations

import json
from typing import Any, Sequence

import bpy
from mathutils import Matrix

from ..vendor_core.motionbridge_core.errors import MBError
from .rig_inspector import armature_object

PROP = "motionbridge_attach"
FROM, HAND, HOLD = "MB_attach_from", "MB_attach_hand", "MB_attach_hold"
OWNED = "motionbridge_owned"
OWN_NAMES = (FROM, HAND, HOLD)


def _m(matrix: Matrix) -> list[list[float]]:
    return [list(row) for row in matrix]


def _snap(frame: float) -> float:
    """A frame within 1/100 of a whole frame is that frame (times in seconds are rounded: 1.0333 s is frame 32, not
    31.999, and a key on frame 32 is then at the grasp, not after it)."""
    whole = round(frame)
    return float(whole) if abs(frame - whole) < 0.01 else frame


def _frame(seconds: float) -> float:
    scene = bpy.context.scene
    return _snap(scene.frame_start + seconds * scene.render.fps / scene.render.fps_base)


def _set_frame(frame: float) -> None:
    whole = int(frame // 1)
    bpy.context.scene.frame_set(whole, subframe=frame - whole)


def _seconds(frame: float) -> float:
    scene = bpy.context.scene
    return (frame - scene.frame_start) * scene.render.fps_base / scene.render.fps


def _foreign_fcurves(obj: bpy.types.Object) -> list[bpy.types.FCurve]:
    """F-curves of the object's own animation (active Action and unmuted NLA strips not owned by MotionBridge)."""
    ad = obj.animation_data
    if ad is None:
        return []
    out: list[bpy.types.FCurve] = []
    if ad.action is not None and not ad.action.get(OWNED):
        out.extend(fc for fc in _fcurves(ad.action) if not fc.mute)
    for track in ad.nla_tracks:
        if track.mute:
            continue
        for strip in track.strips:
            if strip.action is not None and not strip.action.get(OWNED) and not strip.mute:
                out.extend(fc for fc in _fcurves(strip.action) if not fc.mute)
    return out


def plan(obj: bpy.types.Object, grasp_frame: float, since_frame: float | None = None) -> dict[str, Any]:
    """How the object will be attached at ``grasp_frame``.

    ``parent``: no animation or constraints of its own; the parenting is swapped (reversible).
    ``overlay``: it has its own animation/constraints; MotionBridge holds it from the grasp to the release
    frame without editing them. ``reference_frame`` is where the object's pose is read for the grasp: the
    frame before when its own animation changes at the grasp frame (an animator's hand-off), so the hand
    meets the object where it was, not where the hand-off would teleport it."""
    grasp_frame = _snap(grasp_frame)
    own_constraints = [c.name for c in obj.constraints if c.name not in OWN_NAMES]
    curves = _foreign_fcurves(obj)
    if not own_constraints and not curves:
        return {"mode": "parent"}
    keys = sorted({float(kp.co[0]) for fc in curves for kp in fc.keyframe_points})
    reference = grasp_frame - 1.0 if any(grasp_frame - 1.0 < k <= grasp_frame + 1e-6 for k in keys) else grasp_frame
    release = None
    for fc in curves:
        held = fc.evaluate(grasp_frame)
        previous = grasp_frame
        for k in sorted(float(kp.co[0]) for kp in fc.keyframe_points):
            if k <= grasp_frame + 1e-6:
                continue
            if abs(fc.evaluate(k) - held) > 1e-6:
                # a quick switch (one frame): hold through it; a slow change: let go where it starts
                at = k if k - previous <= 1.0 + 1e-6 else previous
                release = at if release is None else min(release, at)
                break
            previous = k
    # schema 1.18: the object's own animation changes before the grasp, while the hand is still on its way (a
    # hand-off keyed earlier than the fingers arrive): from there to the grasp the object would follow its new owner
    # with a stale offset (it teleports)
    handoff = None
    if since_frame is not None:
        for fc in curves:
            before = fc.evaluate(since_frame)
            for k in sorted(float(kp.co[0]) for kp in fc.keyframe_points):
                if since_frame < k <= grasp_frame - 1.0 + 1e-6 and abs(fc.evaluate(k) - before) > 1e-6:
                    handoff = k if handoff is None else min(handoff, k)
                    break
    out = {"mode": "overlay", "reference_frame": reference, "release_frame": release,
           "own_constraints": own_constraints[:10], "own_animation": bool(curves), "handoff_frame": handoff}
    return out


def plan_seconds(obj: bpy.types.Object, grasp_frame: float) -> dict[str, Any]:
    """``plan`` with times in seconds, as stored in the reach record's ``attach``."""
    info = plan(obj, grasp_frame)
    if info["mode"] != "overlay":
        return info
    return {"mode": "overlay", "reference_seconds": round(_seconds(info["reference_frame"]), 6),
            "release_seconds": None if info["release_frame"] is None else round(_seconds(info["release_frame"]), 6),
            "own_constraints": info["own_constraints"], "own_animation": info["own_animation"]}


def set_muted(character_id: str, muted: bool) -> None:
    """Mute/unmute MotionBridge holds of this character's objects (the solver reads objects without them)."""
    for obj in attached_objects(character_id):
        for name in OWN_NAMES:
            con = obj.constraints.get(name)
            if con is not None:
                con.mute = muted


def held_window(obj: bpy.types.Object) -> tuple[float, float]:
    """When the hand holds the object, in seconds (release None: to the end)."""
    info = json.loads(obj[PROP])
    t0 = float(info.get("seconds", 0.0))
    rel = info.get("release_seconds")
    if rel is None and info.get("release_frame") is not None:
        rel = _seconds(float(info["release_frame"]))
    return t0, float("inf") if rel is None else float(rel)


def attached_objects(character_id: str) -> list[bpy.types.Object]:
    out = []
    for obj in bpy.data.objects:
        raw = obj.get(PROP)
        if raw:
            try:
                if json.loads(raw).get("character_id") == character_id:
                    out.append(obj)
            except ValueError:
                continue
    return out


def _restore_overlay(obj: bpy.types.Object, info: dict[str, Any]) -> dict[str, Any]:
    try:
        obj.driver_remove(f'constraints["{HOLD}"].influence')
    except TypeError:
        pass
    con = obj.constraints.get(HOLD)
    if con is not None:
        obj.constraints.remove(con)
    helper = bpy.data.objects.get(info.get("helper", ""))
    if helper is not None and helper.get(OWNED):
        bpy.data.objects.remove(helper)
    del obj[PROP]
    return {"type": "constraint", "name": f"{obj.name}:{HOLD}", "owned": True, "removed": True}


def restore(obj: bpy.types.Object) -> dict[str, Any]:
    info = json.loads(obj[PROP])
    if info.get("mode") == "overlay":
        return _restore_overlay(obj, info)
    for name in (HAND, FROM):
        con = obj.constraints.get(name)
        if con is not None:
            obj.constraints.remove(con)
    ad = obj.animation_data
    if ad is not None and ad.action is not None and ad.action.get(OWNED):
        action = ad.action
        ad.action = None
        if action.users == 0:
            bpy.data.actions.remove(action)
    original = info["original"]
    parent = bpy.data.objects.get(original["parent"]) if original["parent"] else None
    obj.parent = parent
    if parent is not None:
        obj.parent_type = original["parent_type"]
        if original["parent_type"] == "BONE":
            obj.parent_bone = original["parent_bone"]
    obj.matrix_parent_inverse = Matrix(original["matrix_parent_inverse"])
    obj.matrix_basis = Matrix(original["matrix_basis"])
    del obj[PROP]
    return {"type": "constraint", "name": f"{obj.name}:{HAND}", "owned": True, "removed": True}


def _key(obj: bpy.types.Object, constraint: str, frame: float, value: float) -> None:
    obj.constraints[constraint].influence = value
    obj.keyframe_insert(data_path=f'constraints["{constraint}"].influence', frame=frame)


def _attach_overlay(arm: bpy.types.Object, obj: bpy.types.Object, character_id: str, spec: dict[str, Any],
                    info: dict[str, Any]) -> list[dict[str, Any]]:
    scene = bpy.context.scene
    saved_frame = scene.frame_current
    grasp_frame = _frame(float(spec["seconds"]))
    reference = (_frame(float(spec["reference_seconds"])) if spec.get("reference_seconds") is not None
                 else info["reference_frame"])
    if "release_seconds" in spec:
        release = None if spec["release_seconds"] is None else _frame(float(spec["release_seconds"]))
    else:
        release = info["release_frame"]
    helper = None
    try:
        _set_frame(reference)
        world_ref = obj.matrix_world.copy()
        _set_frame(grasp_frame)
        helper = bpy.data.objects.new(f"MB_hold_{obj.name}"[:63], None)
        helper[OWNED] = True
        helper.empty_display_type = "PLAIN_AXES"
        helper.empty_display_size = max(obj.dimensions) * 0.1 / max(arm.matrix_world.to_scale()[0], 1e-6) or 0.1
        (obj.users_collection[0] if obj.users_collection else scene.collection).objects.link(helper)
        helper.parent = arm
        helper.parent_type = "BONE"
        helper.parent_bone = spec["bone"]
        bpy.context.view_layer.update()
        helper.matrix_world = world_ref
        helper.hide_render = True
        helper.hide_select = True
        con = obj.constraints.new("COPY_TRANSFORMS")
        con.name = HOLD
        con.target = helper
        con.mix_mode = "REPLACE"
        driver = obj.driver_add(f'constraints["{HOLD}"].influence').driver
        driver.type = "SCRIPTED"
        driver.expression = (f"1.0 if {grasp_frame!r} <= frame < {release!r} else 0.0" if release is not None
                             else f"1.0 if frame >= {grasp_frame!r} else 0.0")
        obj[PROP] = json.dumps({"character_id": character_id, "bone": spec["bone"], "seconds": spec["seconds"],
                                "mode": "overlay", "helper": helper.name, "reference_frame": reference,
                                "release_frame": release})
    except Exception:
        if obj.get(PROP):
            restore(obj)
        elif helper is not None:
            bpy.data.objects.remove(helper)
        raise
    finally:
        scene.frame_set(saved_frame)
    return [{"type": "constraint", "name": f"{obj.name}:{HOLD}", "owned": True, "mode": "overlay",
             "frame": round(grasp_frame, 4), "release_frame": None if release is None else round(release, 4),
             "bone": spec["bone"], "helper": helper.name}]


def attach(character_id: str, spec: dict[str, Any]) -> list[dict[str, Any]]:
    arm = armature_object(character_id)
    obj = bpy.data.objects.get(spec["object"])
    if obj is None:
        raise MBError("INVALID_PARAMETER", f"No object named {spec['object']!r} to attach.",
                      {"field": "payload.object", "reason": "object_not_found"})
    info = plan(obj, _frame(float(spec["seconds"])))
    if info["mode"] == "overlay":
        return _attach_overlay(arm, obj, character_id, spec, info)
    scene = bpy.context.scene
    saved_frame = scene.frame_current
    grasp_frame = _frame(float(spec["seconds"]))
    original = {"parent": obj.parent.name if obj.parent else None, "parent_type": obj.parent_type,
                "parent_bone": obj.parent_bone, "matrix_parent_inverse": _m(obj.matrix_parent_inverse),
                "matrix_basis": _m(obj.matrix_basis)}
    try:
        # world placement under the original parenting, at a reference frame and at the grasp frame
        _set_frame(scene.frame_start)
        world_ref = obj.matrix_world.copy()
        parent = obj.parent
        parent_ref = None
        if parent is not None:
            parent_ref = (parent.matrix_world @ parent.pose.bones[obj.parent_bone].matrix
                          if obj.parent_type == "BONE" and obj.parent_bone else parent.matrix_world.copy())
        _set_frame(grasp_frame)
        world_grasp = obj.matrix_world.copy()
        hand_grasp = arm.matrix_world @ arm.pose.bones[spec["bone"]].matrix
        obj[PROP] = json.dumps({"character_id": character_id, "bone": spec["bone"], "seconds": spec["seconds"],
                                "release_seconds": spec.get("release_seconds"), "original": original})
        obj.parent = None
        obj.matrix_parent_inverse = Matrix.Identity(4)
        obj.matrix_basis = Matrix.Identity(4) if parent is not None else world_ref
        if parent is not None:
            con = obj.constraints.new("CHILD_OF")
            con.name = FROM
            con.target = parent
            if original["parent_type"] == "BONE":
                con.subtarget = original["parent_bone"]
            con.inverse_matrix = parent_ref.inverted() @ world_ref
        hand = obj.constraints.new("CHILD_OF")
        hand.name = HAND
        hand.target = arm
        hand.subtarget = spec["bone"]
        # Under HAND the owner matrix is the basis (identity when FROM is off), so inverse = hand^-1 @ world.
        hand.inverse_matrix = hand_grasp.inverted() @ (world_grasp if parent is not None else
                                                        world_grasp @ obj.matrix_basis.inverted())
        before = grasp_frame - 1.0
        if parent is not None:
            _key(obj, FROM, before, 1.0)
            _key(obj, FROM, grasp_frame, 0.0)
        _key(obj, HAND, before, 0.0)
        _key(obj, HAND, grasp_frame, 1.0)
        if spec.get("release_seconds") is not None:
            # schema 1.20 (hold_object): let go where the hand leaves it. The hand stops driving it at the release
            # frame and from there the object's own transform is where it was let go (constant keys).
            release = _frame(float(spec["release_seconds"]))
            bpy.context.view_layer.update()
            _set_frame(release)
            world_release = obj.matrix_world.copy()
            basis_before = obj.matrix_basis.copy()
            _key(obj, HAND, release, 0.0)
            for frame, m in ((before, basis_before), (release, world_release)):
                obj.matrix_basis = m
                obj.keyframe_insert(data_path="location", frame=frame)
                obj.keyframe_insert(data_path="rotation_quaternion" if obj.rotation_mode == "QUATERNION" else
                                    "rotation_axis_angle" if obj.rotation_mode == "AXIS_ANGLE" else "rotation_euler",
                                    frame=frame)
                obj.keyframe_insert(data_path="scale", frame=frame)
            obj.matrix_basis = basis_before
        action = obj.animation_data.action
        action.name = f"MB_attach_{obj.name}"[:63]
        action[OWNED] = True
        for fc in _fcurves(action):
            for kp in fc.keyframe_points:
                kp.interpolation = "CONSTANT"
    except Exception:
        if obj.get(PROP):
            restore(obj)
        raise
    finally:
        scene.frame_set(saved_frame)
    return [{"type": "constraint", "name": f"{obj.name}:{HAND}", "owned": True, "frame": round(grasp_frame, 4),
             "bone": spec["bone"]}]


def _fcurves(action: bpy.types.Action):
    if hasattr(action, "layers") and action.layers:
        for layer in action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    yield from bag.fcurves
    else:  # legacy actions
        yield from getattr(action, "fcurves", [])


def apply_attachments(character_id: str, attachments: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Restore every object this character holds, then attach the listed ones (idempotent)."""
    artifacts = [restore(obj) for obj in attached_objects(character_id)]
    for spec in attachments:
        artifacts.extend(attach(character_id, spec))
    return artifacts
