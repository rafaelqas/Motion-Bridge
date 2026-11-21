"""Grasp benchmark: one hand takes an object (e.g. the Mimic's hat) through grasp_object, measured on meshes.

    python scripts/dev_blender.py --no-build -- --background <file.blend> --python scripts/bench_grasp.py -- \
        --character Mimic --object Chapeu_Tyrolean --side right --grasp 1.0 --out dist/bench/grasp

Checks, all on the evaluated (deformed) meshes after the commit:
  * contact: the thumb and the pinch finger end within the contact margin of the object, on opposite faces;
  * no jump: the object's world matrix is the same one frame before and at the grasp frame;
  * held: from the grasp to the end (or to the release, for an object with its own animation), the object
    keeps its pose relative to the hand bone;
  * the plan validates and the committed arm/finger curves match the plan.
Over an animated scene (arm_mode "layer" and/or an overlay attachment) also:
  * original_animation_untouched: every key and constraint the animator made is byte-for-byte the same;
  * arm_unchanged_outside_reach: before the reach and after the return the hand is where it was;
  * object_back_to_its_animation: after the release the object follows its own animation exactly as before.
Writes report.json, images of the key moments and the resulting .blend (never overwrites the input).
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import shutil
import sys
import time
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
ap = argparse.ArgumentParser()
ap.add_argument("--character", required=True)
ap.add_argument("--object", required=True)
ap.add_argument("--side", default="right")
ap.add_argument("--grasp", type=float, default=1.0)
ap.add_argument("--reach", type=float, default=0.8)
ap.add_argument("--hold", type=float, default=0.5)
ap.add_argument("--back", type=float, default=0.8)
ap.add_argument("--out", default="dist/bench/grasp")
ap.add_argument("--on-conflict", default=None, help="policy for committed MotionBridge finger clips in the way")
ap.add_argument("--operation-id", default="bench_grasp")
args = ap.parse_args(argv)

ROOT = Path(__file__).resolve().parents[1]
OUT = (ROOT / args.out) if not Path(args.out).is_absolute() else Path(args.out)
OUT.mkdir(parents=True, exist_ok=True)
MOD = next(k for k in bpy.context.preferences.addons.keys() if k.endswith(".motionbridge"))
api = importlib.import_module(MOD + ".api")
core = importlib.import_module(MOD + ".vendor_core.motionbridge_core")
cap = importlib.import_module(MOD + ".adapter.capture")
report: dict = {"input": bpy.data.filepath, "args": vars(args), "checks": {}}
scene = bpy.context.scene
arm = bpy.data.objects[args.character]
obj = bpy.data.objects[args.object]


def run(op, payload=None, **kw):
    r = api.execute(core.new_command(op, payload or {}, character_id=args.character, **kw))
    if r["status"] != "ok":
        print("MB-BENCH error", op, json.dumps(r["error"])[:800])
    return r


def frame_of(seconds):
    return scene.frame_start + seconds * scene.render.fps / scene.render.fps_base


def check(name, ok, detail=None):
    report["checks"][name] = {"ok": bool(ok), "detail": detail}
    print(f"MB-BENCH check={name} ok={bool(ok)} {json.dumps(detail, default=str)[:300] if detail is not None else ''}")


def shot(label, seconds, view, size=512):
    scene.frame_set(int(round(frame_of(seconds))))
    r = cap.capture({"character_id": args.character, "side": args.side, "view": view, "size": size}, MOD)
    dst = OUT / f"{label}_{view}.png"
    shutil.copy(r["path"], dst)
    return dst.name


def wide(label, seconds):
    """Front camera on the character and the object, clipped to them (not the scene's own camera)."""
    scene.frame_set(int(round(frame_of(seconds))))
    pts = [arm.matrix_world @ pb.head for pb in arm.pose.bones] + [obj.matrix_world.translation]
    center = sum(pts, Vector()) / len(pts)
    span = max((p - center).length for p in pts)
    cd = bpy.data.cameras.new("bench_cam")
    cam = bpy.data.objects.new("bench_cam", cd)
    scene.collection.objects.link(cam)
    forward = (arm.matrix_world.to_3x3() @ Vector((0, -1, 0))).normalized()  # Blender characters face -Y
    pos = center + forward * span * 6
    z = (pos - center).normalized()
    x = Vector((0, 0, 1)).cross(z).normalized()
    cam.matrix_world = Matrix.Translation(pos) @ Matrix((x, z.cross(x), z)).transposed().to_4x4()
    cd.type, cd.ortho_scale, cd.clip_start, cd.clip_end = "ORTHO", span * 2.4, span * 4, span * 8
    saved = (scene.camera, scene.render.engine, scene.render.resolution_x, scene.render.resolution_y,
             scene.render.filepath, [(m, m.camera) for m in scene.timeline_markers if m.camera])
    for m, _c in saved[5]:
        m.camera = None
    scene.camera, scene.render.engine = cam, "BLENDER_WORKBENCH"
    scene.render.resolution_x = scene.render.resolution_y = 640
    scene.render.filepath = str(OUT / f"{label}_wide.png")
    bpy.ops.render.render(write_still=True)
    scene.camera, scene.render.engine, scene.render.resolution_x, scene.render.resolution_y, scene.render.filepath = saved[:5]
    for m, c in saved[5]:
        m.camera = c
    bpy.data.objects.remove(cam)
    bpy.data.cameras.remove(cd)
    return f"{label}_wide.png"


t0 = time.time()
payload = {"object": args.object, "side": args.side, "grasp_seconds": args.grasp, "reach_seconds": args.reach,
           "hold_seconds": args.hold, "return_seconds": args.back, "output": "plan"}
if args.on_conflict:
    payload["on_conflict"] = args.on_conflict
plan = run("grasp_object", payload, operation_id=args.operation_id)
check("plan", plan["status"] == "ok", plan.get("error"))
if plan["status"] != "ok":
    (OUT / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    raise SystemExit(0)
grasp = plan["data"]["grasp"]
report["grasp"] = grasp
report["solve_seconds"] = round(time.time() - t0, 2)
print("MB-BENCH grasp", json.dumps(grasp)[:1500])
plan_id = plan["data"]["plan"]["plan_id"]
val = run("validate_animation", {"plan_id": plan_id})
check("plan_validates", val["status"] == "ok" and val["data"]["passed"], val["data"].get("violations") if val["status"] == "ok" else None)
check("solver_contact_on_mesh", grasp["report"].get("all_touching"), grasp["report"].get("contacts"))
check("opposite_sides", grasp["report"].get("opposite_sides") is True, grasp["report"].get("sides"))

# --- the scene as the animator left it (sampled before the commit) -------------------------------
attach_info = grasp.get("attach") or {}
report["arm_mode"] = grasp.get("arm_mode")
report["attach"] = attach_info
hand_name = plan["data"]["plan"]["reaches"][0]["chain"][-1]


def fingerprint():
    """Every key, constraint and parent the animator made on the armature and the object (owned data excluded)."""
    scene.frame_set(scene.frame_start)  # animated influences are read at one fixed frame
    rows = []
    for ob in (arm, obj):
        ad = ob.animation_data
        acts = []
        if ad is not None:
            if ad.action is not None and not ad.action.get("motionbridge_owned"):
                acts.append(ad.action)
            acts += [st.action for t in ad.nla_tracks for st in t.strips if st.action is not None
                     and not st.action.get("motionbridge_owned")]
        for act in acts:
            for layer in act.layers:
                for strip in layer.strips:
                    for bag in strip.channelbags:
                        for fc in bag.fcurves:
                            rows.append((ob.name, act.name, fc.data_path, fc.array_index,
                                         tuple((round(k.co[0], 6), round(k.co[1], 6), k.interpolation) for k in fc.keyframe_points)))
        for con in ob.constraints:
            if not con.name.startswith("MB_"):
                rows.append((ob.name, "constraint", con.name, con.type, round(con.influence, 6),
                             tuple(round(x, 6) for row in getattr(con, "inverse_matrix", ()) for x in row)))
        if ob.type == "ARMATURE":
            for pb in ob.pose.bones:
                for con in pb.constraints:
                    if not con.name.startswith("MB_"):
                        rows.append((pb.name, con.name, con.type, round(con.influence, 6)))
        rows.append((ob.name, "parent", ob.parent.name if ob.parent else None, ob.parent_bone))
    return rows


g_frame = frame_of(args.grasp)
window = plan["data"]["plan"]["reaches"][0]["window_seconds"]
release_s = attach_info.get("release_seconds")
probe_frames = sorted({scene.frame_start, max(scene.frame_start, frame_of(window[0]) - 1)} |
                      {min(scene.frame_end, frame_of(window[1]) + k) for k in (1, 10, 40)})
after_release = ([frame_of(release_s) + k for k in (0, 1, 5, 15, 30)] if release_s is not None else [])
after_release = [f for f in after_release if f <= scene.frame_end]


def sample(frames, what):
    out = []
    for f in frames:
        scene.frame_set(int(f // 1), subframe=f - f // 1)
        out.append((arm.matrix_world @ arm.pose.bones[hand_name].matrix).copy() if what == "hand" else obj.matrix_world.copy())
    return out


before_print = fingerprint()
before_hand = sample(probe_frames, "hand")
before_obj_after_release = sample(after_release, "object")
win_frames = [f for f in range(int(frame_of(window[0])), int(frame_of(window[1])) + 2)]


def max_step(mats):
    def turn(a, b):
        angle = math.degrees(a.to_quaternion().rotation_difference(b.to_quaternion()).angle)
        return min(angle, 360.0 - angle)

    return max((turn(a, b) for a, b in zip(mats, mats[1:])), default=0.0)


body_step = max_step(sample(win_frames, "hand"))

commit = run("commit_animation", dict({"plan_id": plan_id}, **({"on_conflict": args.on_conflict} if args.on_conflict else {})))
check("commit", commit["status"] == "ok" and commit["data"]["written"], commit.get("error"))
val2 = run("validate_animation", {"committed": True})
check("committed_validates", val2["status"] == "ok" and val2["data"]["passed"],
      {k: val2["data"].get(k) for k in ("fidelity", "arm")} if val2["status"] == "ok" else val2.get("error"))

# --- measurements on the evaluated meshes after the commit -------------------------------------
g = frame_of(args.grasp)
hand_bone = grasp_bone = next(r for r in plan["data"]["plan"]["reaches"])["chain"][-1]


def world_at(frame):
    scene.frame_set(int(frame // 1), subframe=frame - frame // 1)
    return obj.matrix_world.copy(), arm.matrix_world @ arm.pose.bones[hand_bone].matrix


before, _hb = world_at(g - 1)
at, hand_g = world_at(g)
jump = (before.translation - at.translation).length
rot_jump = math.degrees(before.to_quaternion().rotation_difference(at.to_quaternion()).angle)
size = max(obj.dimensions)
check("no_jump_at_grasp", jump < 1e-3 * size and rot_jump < 0.1, {"moved": round(jump, 6), "rotated_deg": round(rot_jump, 4)})
rel_g = hand_g.inverted() @ at
end = frame_of(args.grasp + args.hold + args.back + 0.2)
if release_s is not None:
    end = min(end, frame_of(release_s) - 1)
drift = 0.0
for f in [g + k * (end - g) / 8 for k in range(1, 9)]:
    w, h = world_at(f)
    drift = max(drift, ((h.inverted() @ w).translation - rel_g.translation).length)
check("held_until_end", drift < 1e-3 * size, {"max_drift": round(drift, 6), "object_size": round(size, 4)})
w_end, _h = world_at(end)
moved_with_hand = (w_end.translation - at.translation).length
check("object_moved_with_hand", moved_with_hand > 0.05 * size or args.back == 0, {"distance": round(moved_with_hand, 4)})

if report["arm_mode"] == "layer" or attach_info.get("mode") == "overlay":
    after_print = fingerprint()
    check("original_animation_untouched", after_print == before_print,
          {"rows": len(before_print), "changed": [r for r in after_print if r not in before_print][:5]})
    after_hand = sample(probe_frames, "hand")
    worst = max((a.translation - b.translation).length for a, b in zip(before_hand, after_hand))
    check("arm_unchanged_outside_reach", worst < 1e-4 * size, {"frames": probe_frames, "max_moved": round(worst, 7)})
    if after_release:
        after_obj = sample(after_release, "object")
        worst = max((a.translation - b.translation).length for a, b in zip(before_obj_after_release, after_obj))
        check("object_back_to_its_animation", worst < 1e-4 * size,
              {"release_frame": round(frame_of(release_s), 3), "frames": after_release, "max_moved": round(worst, 7)})
    layered_step = max_step(sample(win_frames, "hand"))
    report["hand_rotation_step_deg"] = {"animation_alone": round(body_step, 2), "with_grasp": round(layered_step, 2)}

# contact on the evaluated meshes at the grasp frame (committed keys + attachment)
from mathutils.bvhtree import BVHTree  # noqa: E402

scene.frame_set(int(round(g)))
dg = bpy.context.evaluated_depsgraph_get()
oe = obj.evaluated_get(dg)
om = oe.to_mesh()
bvh = BVHTree.FromPolygons([oe.matrix_world @ v.co for v in om.vertices], [p.vertices[:] for p in om.polygons])
oe.to_mesh_clear()
profile = json.loads(bpy.data.texts[f"MB_profile_{args.character}.json"].as_string())["sides"][args.side]
dist = {}
for mesh in [o for o in scene.objects if o.type == "MESH" and any(m.type == "ARMATURE" and m.object == arm for m in o.modifiers)]:
    groups = {gr.index: gr.name for gr in mesh.vertex_groups}
    ev = mesh.evaluated_get(dg)
    me = ev.to_mesh()
    for finger, data in profile["fingers"].items():
        names = set(data["joints"])
        best = dist.get(finger, 1e9)
        for v, vv in zip(mesh.data.vertices, me.vertices):
            if any(groups.get(gw.group) in names and gw.weight > 0.5 for gw in v.groups):
                best = min(best, bvh.find_nearest(ev.matrix_world @ vv.co)[3])
        dist[finger] = round(best, 5)
    ev.to_mesh_clear()
eps = grasp["report"].get("eps_world", 0)
check("committed_contact", all(dist[f] <= eps * 1.5 for f in ("thumb", grasp["report"].get("pinch_finger", "index"))),
      {"distances": dist, "eps_world": eps})

report["images"] = {
    "start": wide("1_start", max(0.0, args.grasp - args.reach)),
    "grasp": wide("2_grasp", args.grasp),
    "carried": wide("3_carried", args.grasp + args.hold + args.back + 0.2),
    "grasp_views": [shot("2_grasp", args.grasp, v) for v in ("thumb_side", "front", "back", "palm")],
}
report["elapsed_seconds"] = round(time.time() - t0, 2)
report["passed"] = all(c["ok"] for c in report["checks"].values())
(OUT / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "grasp_result.blend"), copy=True)
print("MB-BENCH passed=" + str(report["passed"]), "report", OUT / "report.json")
