"""Generate the test rigs ``assets/rig_fixture_a.blend`` and ``assets/rig_fixture_b.blend``.

Run inside Blender (deterministic, no network):

    blender --background --factory-startup --python scripts/make_fixtures.py

Geometry comes from tests/fixtures/rig_specs.py, the same specs the unit tests use, so the
pure-Python RigData and the real Blender armatures describe identical rigs. Each fixture is
an armature plus a simple skinned box mesh (one box per deforming bone, rigid weights) with
per-finger colours so previews are easy to read.
"""

from __future__ import annotations

import sys
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))
import rig_specs  # noqa: E402

COLORS = {
    "thumb": (0.85, 0.25, 0.25, 1.0),
    "index": (0.95, 0.55, 0.15, 1.0),
    "middle": (0.90, 0.80, 0.20, 1.0),
    "ring": (0.30, 0.70, 0.35, 1.0),
    "pinky": (0.25, 0.45, 0.90, 1.0),
    "body": (0.62, 0.62, 0.66, 1.0),
}


def _finger_of(name: str) -> str:
    lowered = name.lower()
    for finger in ("thumb", "index", "middle", "ring", "pinky"):
        if finger in lowered:
            return finger
    return "body"


def _half_width(name: str, length: float) -> float:
    lowered = name.lower()
    if any(k in lowered for k in ("spine", "chest", "hips")):
        return 0.11
    if "head" in lowered:
        return 0.09
    if "neck" in lowered:
        return 0.04
    if "hand" in lowered and _finger_of(name) == "body":
        return 0.035
    if any(k in lowered for k in ("arm", "shoulder")):
        return 0.035
    return max(0.0055, min(0.009, length * 0.22))


def build_fixture(object_name: str, spec: list[dict], output: Path) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = 24
    scene.render.fps_base = 1.0
    scene.frame_start = 1
    scene.frame_end = 120

    arm = bpy.data.armatures.new(f"{object_name}_Data")
    obj = bpy.data.objects.new(object_name, arm)
    scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    edit_bones = {}
    for b in spec:
        eb = arm.edit_bones.new(b["name"])
        eb.head = b["head"]
        eb.tail = b["tail"]
        eb.roll = b["roll"]
        eb.use_deform = b["deform"]
        edit_bones[b["name"]] = eb
    for b in spec:
        if b["parent"]:
            edit_bones[b["name"]].parent = edit_bones[b["parent"]]
            edit_bones[b["name"]].use_connect = b["connect"]
    bpy.ops.object.mode_set(mode="OBJECT")
    for b in spec:
        obj.pose.bones[b["name"]].rotation_mode = b["rotation_mode"]

    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int, int]] = []
    face_mats: list[int] = []
    groups: list[tuple[str, range]] = []
    mat_index = {key: i for i, key in enumerate(COLORS)}
    for b in spec:
        if not b["deform"]:
            continue
        bone = arm.bones[b["name"]]
        m = bone.matrix_local
        x_axis = m.col[0].to_3d().normalized()
        z_axis = m.col[2].to_3d().normalized()
        head, tail = bone.head_local, bone.tail_local
        w = _half_width(b["name"], bone.length)
        base = len(verts)
        for end, scale in ((head, 1.0), (tail, 0.85)):
            for sx, sz in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                p = end + x_axis * (sx * w * scale) + z_axis * (sz * w * scale)
                verts.append((p.x, p.y, p.z))
        quads = [(0, 1, 2, 3), (7, 6, 5, 4), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)]
        faces.extend(tuple(base + i for i in q) for q in quads)
        face_mats.extend([mat_index[_finger_of(b["name"])]] * 6)
        groups.append((b["name"], range(base, base + 8)))

    mesh = bpy.data.meshes.new(f"{object_name}_BodyMesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    for key, color in COLORS.items():
        mat = bpy.data.materials.new(f"MBFix_{key}")
        mat.diffuse_color = color
        mesh.materials.append(mat)
    for poly, mat in zip(mesh.polygons, face_mats):
        poly.material_index = mat
    body = bpy.data.objects.new(f"{object_name}_Body", mesh)
    scene.collection.objects.link(body)
    for name, indices in groups:
        vg = body.vertex_groups.new(name=name)
        vg.add(list(indices), 1.0, "REPLACE")
    mod = body.modifiers.new("Armature", "ARMATURE")
    mod.object = obj
    body.parent = obj

    output.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(output), compress=True)
    print(f"fixture written: {output} ({len(spec)} bones)")


def main() -> None:
    for stem, (object_name, factory) in rig_specs.FIXTURES.items():
        build_fixture(object_name, factory(), ROOT / "assets" / f"{stem}.blend")


if __name__ == "__main__":
    main()
