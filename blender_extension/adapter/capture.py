"""Frame capture on demand (M4): a Workbench render framed on one hand, for agents to look at.

Everything the render needs (camera, engine, resolution, output path, shading, current frame) is
saved first and restored afterwards; the temporary camera is deleted. Images go to a private
folder (``~/.motionbridge/captures``), never next to the user's files.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import bpy
from mathutils import Matrix, Vector

from ..vendor_core.motionbridge_core.errors import MBError
from . import rig_inspector, storage

VIEWS = ("palm", "back", "thumb_side", "front")
MAX_SIZE = 1024


def capture_folder() -> Path:
    folder = Path.home() / ".motionbridge" / "captures"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _profile_side(character_id: str, side: str, package: str) -> dict | None:
    for data, _origin in storage.find_profiles(character_id, package):
        if data.get("character_id") == character_id and side in data.get("sides", {}):
            return data["sides"][side]
    return None


def _look_at(cam: bpy.types.Object, position: Vector, target: Vector, up_hint: Vector) -> None:
    forward = (target - position).normalized()
    z_axis = -forward
    y_axis = (up_hint - forward * up_hint.dot(forward)).normalized()
    x_axis = y_axis.cross(z_axis)
    cam.matrix_world = Matrix.Translation(position) @ Matrix((x_axis, y_axis, z_axis)).transposed().to_4x4()


def capture(params: dict[str, Any], package: str) -> dict[str, Any]:
    character_id = params.get("character_id")
    if not isinstance(character_id, str):
        raise MBError("INVALID_PARAMETER", "capture needs character_id.", {"field": "character_id"})
    obj = rig_inspector.armature_object(character_id)
    side = params.get("side", "right")
    view = params.get("view", "palm")
    if side not in ("left", "right") or view not in VIEWS:
        raise MBError("INVALID_PARAMETER", "side must be left/right and view one of " + ", ".join(VIEWS) + ".",
                      {"field": "view"})
    size = int(params.get("size", 512))
    if not 64 <= size <= MAX_SIZE:
        raise MBError("INVALID_PARAMETER", f"size must be within 64..{MAX_SIZE}.", {"field": "size"})
    scene = bpy.context.scene
    frame = params.get("frame")
    if frame is None and isinstance(params.get("seconds"), (int, float)):
        frame = round(scene.frame_start + float(params["seconds"]) * scene.render.fps / scene.render.fps_base)

    render, shading = scene.render, scene.display.shading
    saved = {
        "camera": scene.camera, "frame": scene.frame_current, "engine": render.engine,
        "res": (render.resolution_x, render.resolution_y, render.resolution_percentage),
        "filepath": render.filepath, "format": render.image_settings.file_format,
        "transparent": render.film_transparent, "light": shading.light, "color": shading.color_type,
        "compositing": render.use_compositing, "sequencer": render.use_sequencer,
        # Camera-bound timeline markers override scene.camera at render time (found on a staged show file).
        "marker_cameras": [(m, m.camera) for m in scene.timeline_markers if m.camera is not None],
    }
    for marker, _camera in saved["marker_cameras"]:
        marker.camera = None
    cam_data = bpy.data.cameras.new("MB_capture_cam")
    cam = bpy.data.objects.new("MB_capture_cam", cam_data)
    scene.collection.objects.link(cam)
    target = capture_folder() / f"{''.join(c if c.isalnum() else '_' for c in character_id)[:40]}_{side}_{view}_" \
                                 f"{frame if frame is not None else scene.frame_current}_{int(time.time() * 1000)}.png"
    try:
        if frame is not None:
            scene.frame_set(int(frame))
        bpy.context.view_layer.update()
        mw = obj.matrix_world
        data = _profile_side(character_id, side, package)
        if data:
            fingers = data["fingers"]
            points = [mw @ obj.pose.bones[f["joints"][0]].head for f in fingers.values()]
            points += [mw @ obj.pose.bones[f["joints"][-1]].tail for f in fingers.values()]
            normal = (mw.to_3x3() @ Vector(data.get("palm_normal_armature", (0.0, 0.0, -1.0)))).normalized()
            middle = fingers.get("middle") or next(iter(fingers.values()))
            forward = (mw.to_3x3() @ obj.data.bones[middle["joints"][0]].vector).normalized()
            if "index" in fingers and "pinky" in fingers:  # same frame as scripts/capture_previews.py
                across = mw.to_3x3() @ (obj.data.bones[fingers["pinky"]["joints"][0]].head_local
                                        - obj.data.bones[fingers["index"]["joints"][0]].head_local)
                across = (across - normal * across.dot(normal)).normalized()
            else:
                across = forward.cross(normal).normalized()
        else:
            points = [mw @ pb.head for pb in obj.pose.bones]
            normal, forward = Vector((0.0, -1.0, 0.0)), Vector((0.0, 0.0, 1.0))
            across = forward.cross(normal).normalized()
        center = sum(points, Vector()) / len(points)
        extent = max((p - center).length for p in points)
        cam_data.type = "ORTHO"
        cam_data.ortho_scale = max(0.05, 2.6 * extent)
        position, up = {
            "palm": (center + normal * 10 * extent, forward),
            "back": (center - normal * 10 * extent, forward),
            "thumb_side": (center - across * 10 * extent, -normal),
            "front": (center + forward * 10 * extent, -normal),
        }[view]
        _look_at(cam, position, center, up)
        # Only a slab around the hand is rendered: the head, body or props in front of it are clipped away.
        cam_data.clip_start = max(1e-3, 10 * extent - 1.6 * extent)
        cam_data.clip_end = 10 * extent + 1.6 * extent
        scene.camera = cam
        render.engine = "BLENDER_WORKBENCH"
        shading.light, shading.color_type = "STUDIO", "MATERIAL"
        render.resolution_x = render.resolution_y = size
        render.resolution_percentage = 100
        render.image_settings.file_format = "PNG"
        render.film_transparent = False
        render.use_compositing = False  # no bloom/glare from the show's compositor in a check image
        render.use_sequencer = False
        render.filepath = str(target)
        bpy.ops.render.render(write_still=True)
    finally:
        scene.camera = saved["camera"]
        render.engine = saved["engine"]
        render.resolution_x, render.resolution_y, render.resolution_percentage = saved["res"]
        render.filepath = saved["filepath"]
        render.image_settings.file_format = saved["format"]
        render.film_transparent = saved["transparent"]
        shading.light, shading.color_type = saved["light"], saved["color"]
        render.use_compositing, render.use_sequencer = saved["compositing"], saved["sequencer"]
        for marker, camera in saved["marker_cameras"]:
            marker.camera = camera
        bpy.data.objects.remove(cam)
        bpy.data.cameras.remove(cam_data)
        if scene.frame_current != saved["frame"]:
            scene.frame_set(saved["frame"])
    if not target.exists():
        raise MBError("INTERNAL_ERROR", "The capture render produced no image.", {"path": str(target)})
    return {"path": str(target), "frame": int(frame if frame is not None else saved["frame"]), "side": side,
            "view": view, "size": size, "framed_on": "hand" if data else "armature"}
