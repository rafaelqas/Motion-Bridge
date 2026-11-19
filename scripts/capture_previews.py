"""Render key poses of the demo files into PNGs and a contact sheet (visual QA evidence).

    blender --background --python scripts/capture_previews.py -- [--demo dist/demo/motionbridge_demo_rig_fixture_a.blend ...]

For each demo file and each gesture end time (open 1 s, fist 2 s, point 3 s, thumbs up 4 s),
renders the right hand from the palm side and from the thumb side with Workbench, then
builds ``dist/demo/previews/contact_sheet_<name>.png``. Cameras/lights are added in memory
only; demo files are never re-saved. Screenshots are evidence, not proof of editability:
the integration tests verify Actions and keyframes.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist" / "demo" / "previews"
GESTURES = (("open", 1.0), ("fist", 2.0), ("point", 3.0), ("thumbs_up", 4.0))
SIZE = (420, 360)


def _profile(character: str) -> dict:
    for text in bpy.data.texts:
        if text.name.startswith("MB_profile_"):
            data = json.loads(text.as_string())
            if data.get("character_id") == character:
                return data
    raise RuntimeError(f"no embedded profile for {character}")


def _look_at(cam: bpy.types.Object, position: Vector, target: Vector, up_hint: Vector) -> None:
    forward = (target - position).normalized()
    z_axis = -forward
    y_axis = (up_hint - forward * up_hint.dot(forward)).normalized()
    x_axis = y_axis.cross(z_axis)
    rot = Matrix((x_axis, y_axis, z_axis)).transposed()
    cam.matrix_world = Matrix.Translation(position) @ rot.to_4x4()


def _hand_frame(obj: bpy.types.Object, side: dict) -> tuple[Vector, Vector, Vector, Vector]:
    mw = obj.matrix_world
    fingers = side["fingers"]
    bases = [mw @ obj.pose.bones[f["joints"][0]].head for f in fingers.values()]
    tips = [mw @ obj.pose.bones[f["joints"][-1]].tail for f in fingers.values()]
    center = sum(bases + tips, Vector()) / (len(bases) + len(tips))
    rest_normal = Vector(side["palm_normal_armature"])
    normal = (mw.to_3x3() @ rest_normal).normalized()
    idx, pnk = fingers.get("index"), fingers.get("pinky")
    across = (obj.data.bones[pnk["joints"][0]].head_local - obj.data.bones[idx["joints"][0]].head_local)
    across = (mw.to_3x3() @ across).normalized()
    forward = (obj.data.bones[fingers["middle"]["joints"][0]].vector).normalized()
    forward = (mw.to_3x3() @ forward).normalized()
    return center, normal, across, forward


def render_demo(path: Path, override: list | None = None, side_name: str = "right") -> Path:
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)
    scene = bpy.context.scene
    armature = next(o for o in scene.objects if o.type == "ARMATURE" and any(
        t.name.startswith("MB_profile_") for t in bpy.data.texts))
    profile = _profile(armature.name)
    side = profile["sides"][side_name]
    if override:
        gestures = override
    elif "mb_demo_gestures" in scene:
        gestures = [tuple(g) for g in json.loads(scene["mb_demo_gestures"])]
    else:
        gestures = list(GESTURES)

    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "MATERIAL"
    scene.display.shading.show_shadows = False
    scene.display.shading.show_cavity = True
    scene.render.resolution_x, scene.render.resolution_y = SIZE
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.film_transparent = False
    if hasattr(scene.display, "render_aa"):
        scene.display.render_aa = "8"
    world = bpy.data.worlds.new("MB_preview_world")
    world.color = (0.08, 0.09, 0.11)
    scene.world = world
    cam_data = bpy.data.cameras.new("MB_preview_cam")
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = 0.24
    cam = bpy.data.objects.new("MB_preview_cam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam

    scene.frame_set(1)
    center, normal, across, forward = _hand_frame(armature, side)
    mw = armature.matrix_world
    points = [mw @ armature.pose.bones[f["joints"][-1]].tail for f in side["fingers"].values()]
    points += [mw @ armature.pose.bones[side["hand_bone"]].head] if side.get("hand_bone") else []
    cam_data.ortho_scale = max(0.05, 2.4 * max((p - center).length for p in points))  # fits any hand size
    views = {
        "palm": (center + normal * 0.6, forward),
        "thumb_side": (center - across * 0.6, -normal),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    stem = path.stem.replace("motionbridge_", "").replace("demo_", "")
    tiles: dict[tuple[str, str], Path] = {}
    for gesture, seconds in gestures:
        frame = int(round(scene.frame_start + seconds * scene.render.fps / scene.render.fps_base))
        scene.frame_set(frame)
        for view, (position, up) in views.items():
            _look_at(cam, position, center, up)
            target = OUT / f"{stem}_{gesture}_{view}.png"
            scene.render.filepath = str(target)
            bpy.ops.render.render(write_still=True)
            tiles[(gesture, view)] = target
    sheet = OUT / f"contact_sheet_{stem}.png"
    _contact_sheet(tiles, sheet, gestures)
    print(f"previews for {path.name}: {sheet}")
    return sheet


def _contact_sheet(tiles: dict[tuple[str, str], Path], target: Path, gestures) -> None:
    w, h = SIZE
    views = ("palm", "thumb_side")
    canvas = np.zeros((h * len(views), w * len(gestures), 4), dtype=np.float32)
    for col, (gesture, _seconds) in enumerate(gestures):
        for row, view in enumerate(views):
            img = bpy.data.images.load(str(tiles[(gesture, view)]))
            pixels = np.array(img.pixels[:], dtype=np.float32).reshape(img.size[1], img.size[0], 4)
            y0 = (len(views) - 1 - row) * h  # Blender images are bottom-up
            canvas[y0:y0 + h, col * w:(col + 1) * w] = pixels[:h, :w]
            bpy.data.images.remove(img)
    out = bpy.data.images.new("MB_contact_sheet", width=canvas.shape[1], height=canvas.shape[0], alpha=True)
    out.pixels = canvas.ravel()
    out.filepath_raw = str(target)
    out.file_format = "PNG"
    out.save()


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo", action="append")
    parser.add_argument("--gestures", help="name:seconds,... frames to render (default: the demo schedule)")
    parser.add_argument("--side", default="right")
    args = parser.parse_args(argv)
    override = None
    if args.gestures:
        override = [(item.split(":")[0], float(item.split(":")[1])) for item in args.gestures.split(",")]
    if args.demo:
        for demo in args.demo:
            render_demo(Path(demo), override, args.side)
        return
    demos = ([Path(p) for p in args.demo] if args.demo else
             sorted((ROOT / "dist" / "demo").glob("motionbridge_demo_*.blend"))
             + sorted((ROOT / "dist" / "demo").glob("motionbridge_m2_demo_*.blend")))
    if not demos:
        raise SystemExit("no demo files found; run scripts/test_in_blender.py first")
    for demo in demos:
        render_demo(demo)


main()
