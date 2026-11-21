"""point_at / touch benchmark on a real character (e.g. the Mimic's claw hand pointing at a star, touching its chest).

    python scripts/dev_blender.py --no-build -- --background <file.blend> --python scripts/bench_aim.py -- \
        --character Mimic --mode point --side left --object Estrela_0 --start 5.0 --duration 2.0 --out dist/bench/aim

Checks, on the evaluated pose and meshes after the commit:
  * point: at full strength the finger's line passes within 2 degrees of the target, every whole frame;
  * touch: at full strength the fingertip's skin is on the surface (within the contact margin, not sunk in);
  * outside the window the hand is exactly where it was; every key the animator made is unchanged;
  * the plan and the committed animation validate.
Writes report.json, close-ups and the resulting .blend (never overwrites the input).
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import sys
import time
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
ap = argparse.ArgumentParser()
ap.add_argument("--character", required=True)
ap.add_argument("--mode", choices=("point", "touch"), required=True)
ap.add_argument("--side", default="right")
ap.add_argument("--finger", default="index")
ap.add_argument("--object", default=None)
ap.add_argument("--bone", default=None)
ap.add_argument("--start", type=float, default=1.0, help="point: window start; touch: touch time")
ap.add_argument("--duration", type=float, default=2.0, help="point: window length; touch: hold")
ap.add_argument("--on-conflict", default=None)
ap.add_argument("--ease", type=float, default=0.4, help="point: ease in/out seconds")
ap.add_argument("--approach", type=float, default=0.6, help="touch: approach seconds")
ap.add_argument("--back", type=float, default=0.6, help="touch: return seconds")
ap.add_argument("--out", default="dist/bench/aim")
args = ap.parse_args(argv)

ROOT = Path(__file__).resolve().parents[1]
OUT = (ROOT / args.out) if not Path(args.out).is_absolute() else Path(args.out)
OUT.mkdir(parents=True, exist_ok=True)
MOD = next(k for k in bpy.context.preferences.addons.keys() if k.endswith(".motionbridge"))
api = importlib.import_module(MOD + ".api")
core = importlib.import_module(MOD + ".vendor_core.motionbridge_core")
am = importlib.import_module(MOD + ".adapter.aim_solver")
scene = bpy.context.scene
arm = bpy.data.objects[args.character]
report: dict = {"input": bpy.data.filepath, "args": vars(args), "checks": {}}


def run(op, payload=None, **kw):
    r = api.execute(core.new_command(op, payload or {}, character_id=args.character, **kw))
    if r["status"] != "ok":
        print("MB-BENCH error", op, json.dumps(r["error"])[:800])
    return r


def frame_of(seconds):
    return scene.frame_start + seconds * scene.render.fps / scene.render.fps_base


def set_frame(f):
    scene.frame_set(int(f // 1), subframe=f - f // 1)


def check(name, ok, detail=None):
    report["checks"][name] = {"ok": bool(ok), "detail": detail}
    print(f"MB-BENCH check={name} ok={bool(ok)} {json.dumps(detail, default=str)[:300] if detail is not None else ''}")


def fingerprint():
    set_frame(scene.frame_start)
    rows = []
    ad = arm.animation_data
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
                        rows.append((act.name, fc.data_path, fc.array_index,
                                     tuple((round(k.co[0], 6), round(k.co[1], 6)) for k in fc.keyframe_points)))
    return rows


target = {}
if args.object:
    target["object"] = args.object
if args.bone:
    target["bone"] = args.bone
if args.mode == "point":
    payload = {"side": args.side, "finger": args.finger, "target": target, "start_seconds": args.start,
               "duration_seconds": args.duration, "ease_in_seconds": args.ease, "ease_out_seconds": args.ease,
               "output": "plan"}
    op = "point_at"
else:
    payload = {"side": args.side, "finger": args.finger, "target": target, "touch_seconds": args.start,
               "hold_seconds": args.duration, "approach_seconds": args.approach, "return_seconds": args.back,
               "output": "plan"}
    op = "touch"
if args.on_conflict:
    payload["on_conflict"] = args.on_conflict
t0 = time.time()
plan = run(op, payload, operation_id="bench_" + args.mode)
check("plan", plan["status"] == "ok", plan.get("error"))
if plan["status"] != "ok":
    (OUT / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    raise SystemExit(0)
info = plan["data"][args.mode]
report["result"] = info
report["solve_seconds"] = round(time.time() - t0, 2)
print("MB-BENCH result", json.dumps(info)[:1000])
plan_id = plan["data"]["plan"]["plan_id"]
val = run("validate_animation", {"plan_id": plan_id})
check("plan_validates", val["status"] == "ok" and val["data"]["passed"], val["data"].get("violations") if val["status"] == "ok" else None)

profile = json.loads(bpy.data.texts[f"MB_profile_{args.character}.json"].as_string())["sides"][args.side]
finger_bones = profile["fingers"][args.finger]["joints"]
hand = profile["hand_bone"]
w0, w1 = info["window_seconds"]
f0, f1 = info["full_seconds"]
full = [float(f) for f in range(math.ceil(frame_of(f0)), math.floor(frame_of(f1)) + 1)]
outside = [f for f in (frame_of(w0) - 5, frame_of(w0) - 1, frame_of(w1) + 1, frame_of(w1) + 10)
           if scene.frame_start <= f <= scene.frame_end]


def hand_world(f):
    set_frame(f)
    return (arm.matrix_world @ arm.pose.bones[hand].matrix).copy()


def target_world():
    obj = bpy.data.objects[args.object]
    if args.bone:
        pb = obj.pose.bones[args.bone]
        return obj.matrix_world @ ((pb.head + pb.tail) / 2)
    return sum((obj.matrix_world @ Vector(c) for c in obj.bound_box), Vector()) / 8


def point_error(f):
    set_frame(f)
    pbs = arm.pose.bones
    base, tip = arm.matrix_world @ pbs[finger_bones[0]].head, arm.matrix_world @ pbs[finger_bones[-1]].tail
    return math.degrees((tip - base).angle(target_world() - base))


subtree = {arm.data.bones[hand].parent.parent.name} | {b.name for b in arm.data.bones[hand].parent.parent.children_recursive}
dominant = {m.name: am._dominant_groups(m) for m in am._deforming_meshes(arm)}


def touch_contact(f):
    """(clearance, depth) of the fingertip's skin against the target surface, world units."""
    set_frame(f)
    obj = bpy.data.objects[args.object]
    if args.bone:
        meshes = am._deforming_meshes(obj)
        surf = am.Surface(meshes, subtree if obj == arm else None, {m.name: am._dominant_groups(m) for m in meshes})
    else:
        surf = am.Surface([obj])
    dg = bpy.context.evaluated_depsgraph_get()
    clearance, depth = 1e9, 0.0
    last = finger_bones[-1]
    tip = arm.matrix_world @ arm.pose.bones[last].tail
    radius = info["report"]["finger_radius"]
    for mesh in am._deforming_meshes(arm):
        ev = mesh.evaluated_get(dg)
        me = ev.to_mesh()
        try:
            for i, g in enumerate(dominant[mesh.name]):
                if g != last or i >= len(me.vertices):
                    continue
                v = ev.matrix_world @ me.vertices[i].co
                if (v - tip).length > 4 * radius:
                    continue
                loc, normal, dist = surf.nearest(v)
                if (v - loc).dot(normal) < 0:
                    depth = max(depth, dist)
                else:
                    clearance = min(clearance, dist)
        finally:
            ev.to_mesh_clear()
    return (0.0 if depth > 0 else clearance), depth


before_print = fingerprint()
before_hand = [hand_world(f) for f in outside]
before = [round(point_error(f), 2) for f in full] if args.mode == "point" else None
commit = run("commit_animation", dict({"plan_id": plan_id}, **({"on_conflict": args.on_conflict} if args.on_conflict else {})))
check("commit", commit["status"] == "ok" and commit["data"]["written"], commit.get("error"))
val2 = run("validate_animation", {"committed": True})
check("committed_validates", val2["status"] == "ok" and val2["data"]["passed"],
      {k: val2["data"].get(k) for k in ("fidelity", "arm")} if val2["status"] == "ok" else val2.get("error"))
if args.mode == "point":
    after = [round(point_error(f), 2) for f in full]
    report["aim"] = {"frames": full, "before_deg": before, "after_deg": after}
    check("points_at_target", max(after) <= 2.0, {"max_after_deg": max(after), "median_before_deg": sorted(before)[len(before) // 2]})
else:
    eps = info["report"]["contact_eps"]
    contacts = [touch_contact(f) for f in full]
    report["contact"] = {"frames": full, "clearance_depth": contacts, "eps": eps}
    check("fingertip_on_surface", all(c <= eps and d <= eps for c, d in contacts),
          {"max_clearance": max(c for c, _d in contacts), "max_depth": max(d for _c, d in contacts), "eps": eps})
head_len = arm.data.bones[hand].length * arm.matrix_world.to_scale()[0]
worst = max(((a.translation - b.translation).length for a, b in zip(before_hand, [hand_world(f) for f in outside])), default=0.0)
check("unchanged_outside_window", worst < 1e-3 * head_len, {"frames": outside, "max_moved": worst})
check("original_animation_untouched", fingerprint() == before_print, {"rows": len(before_print)})

# close-ups: three-quarter view of the arm and the target
for m in scene.timeline_markers:
    m.camera = None
hidden = []
for o in scene.objects:
    if o.type in {"MESH", "CURVE", "FONT"} and not any(md.type == "ARMATURE" and md.object == arm for md in o.modifiers) \
            and o.name != args.object and not o.hide_render:
        o.hide_render = True
        hidden.append(o)
scene.render.engine = "BLENDER_WORKBENCH"
scene.render.resolution_x = scene.render.resolution_y = 480
cd = bpy.data.cameras.new("bench_aim_cam")
cam = bpy.data.objects.new("bench_aim_cam", cd)
scene.collection.objects.link(cam)
scene.camera = cam
images = []
for s in (w0 + 0.05, (f0 + f1) / 2, w1 - 0.05):
    set_frame(frame_of(s))
    hp = arm.matrix_world @ arm.pose.bones[hand].head
    tp = target_world() if args.object else hp
    center = (hp + tp) / 2 if args.mode == "touch" else hp
    span = max((tp - hp).length * 0.9, head_len * 6) if args.mode == "touch" else head_len * 9
    d = (arm.matrix_world.to_3x3() @ Vector((0.6 if args.side == "left" else -0.6, -1.0, 0.3))).normalized()
    pos = center + d * span * 6
    z = (pos - center).normalized()
    x = Vector((0, 0, 1)).cross(z).normalized()
    cam.matrix_world = Matrix.Translation(pos) @ Matrix((x, z.cross(x), z)).transposed().to_4x4()
    cd.type, cd.ortho_scale, cd.clip_start, cd.clip_end = "ORTHO", span * 2.2, span * 3, span * 9
    name = f"{args.mode}_{s:.2f}s.png"
    scene.render.filepath = str(OUT / name)
    bpy.ops.render.render(write_still=True)
    images.append(name)
bpy.data.objects.remove(cam)
for o in hidden:
    o.hide_render = False
report["images"] = images
report["passed"] = all(c["ok"] for c in report["checks"].values())
(OUT / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
bpy.ops.wm.save_as_mainfile(filepath=str(OUT / f"{args.mode}_result.blend"), copy=True)
print("MB-BENCH passed=" + str(report["passed"]), "report", OUT / "report.json")
