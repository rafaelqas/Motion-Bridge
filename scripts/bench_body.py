"""Body motion benchmark (move_torso / body_gesture) on a real character.

    python scripts/dev_blender.py --no-build -- --background <file.blend> --python scripts/bench_body.py -- \
        --character Mimic --op body_gesture --payload '{"gesture": "nod", "start_seconds": 3.0, "duration_seconds": 1.5}' \
        --out dist/bench/body_nod

Checks: the plan and the committed animation validate; the solver's own error on the evaluated pose is small;
outside the window the moved bones are where they were; every key the animator made is unchanged.
Writes report.json and a front three-quarter image before/after at the peak (never overwrites the input).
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
ap.add_argument("--op", required=True, choices=("move_torso", "body_gesture"))
ap.add_argument("--payload", required=True)
ap.add_argument("--peak", type=float, default=None, help="seconds of the image (default: middle of the window)")
ap.add_argument("--out", default="dist/bench/body")
args = ap.parse_args(argv)

ROOT = Path(__file__).resolve().parents[1]
OUT = (ROOT / args.out) if not Path(args.out).is_absolute() else Path(args.out)
OUT.mkdir(parents=True, exist_ok=True)
MOD = next(k for k in bpy.context.preferences.addons.keys() if k.endswith(".motionbridge"))
api = importlib.import_module(MOD + ".api")
core = importlib.import_module(MOD + ".vendor_core.motionbridge_core")
scene = bpy.context.scene
arm = bpy.data.objects[args.character]
payload = json.loads(args.payload)
report: dict = {"input": bpy.data.filepath, "op": args.op, "payload": payload, "checks": {}}


def run(op, p=None, **kw):
    r = api.execute(core.new_command(op, p or {}, character_id=args.character, **kw))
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


t0 = time.time()
plan = run(args.op, dict(payload, output="plan"), operation_id="bench_body")
check("plan", plan["status"] == "ok", plan.get("error"))
if plan["status"] != "ok":
    (OUT / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    raise SystemExit(0)
key = "torso" if args.op == "move_torso" else "gesture"
info = plan["data"][key]
report["result"] = info
report["solve_seconds"] = round(time.time() - t0, 2)
print("MB-BENCH result", json.dumps(info)[:900])
val = run("validate_animation", {"plan_id": plan["data"]["plan"]["plan_id"]})
check("plan_validates", val["status"] == "ok" and val["data"]["passed"], val["data"].get("violations") if val["status"] == "ok" else None)
err = info["report"].get("max_error_deg", info["report"].get("max_hand_error_deg", 0.0))
check("solver_error_small", err <= 2.0, {"max_error_deg": err})

chain = info["chain"]
w0, w1 = info["window_seconds"]
outside = [f for f in (frame_of(w0) - 5, frame_of(w0) - 1, frame_of(w1) + 1, frame_of(w1) + 10)
           if scene.frame_start <= f <= scene.frame_end]


def chain_world(f):
    set_frame(f)
    return [(arm.matrix_world @ arm.pose.bones[b].matrix).copy() for b in chain]


before_print = fingerprint()
before_out = [chain_world(f) for f in outside]
commit = run("commit_animation", dict({"plan_id": plan["data"]["plan"]["plan_id"]},
                                     **({"on_conflict": payload["on_conflict"]} if payload.get("on_conflict") else {})))
check("commit", commit["status"] == "ok" and commit["data"]["written"], commit.get("error"))
val2 = run("validate_animation", {"committed": True})
check("committed_validates", val2["status"] == "ok" and val2["data"]["passed"],
      {k: val2["data"].get(k) for k in ("arm",)} if val2["status"] == "ok" else val2.get("error"))
size = max(arm.data.bones[b].length for b in chain) * arm.matrix_world.to_scale()[0]
moved = max(((a.translation - b.translation).length for fa, fb in zip(before_out, [chain_world(f) for f in outside])
             for a, b in zip(fa, fb)), default=0.0)
check("unchanged_outside_window", moved <= 1e-3 * size, {"frames": outside, "max_moved": moved})
check("original_animation_untouched", fingerprint() == before_print, {"rows": len(before_print)})

# image at the peak, before (layer muted) and after
for m in scene.timeline_markers:
    m.camera = None
hidden = []
for o in scene.objects:
    if o.type in {"MESH", "CURVE", "FONT"} and not any(md.type == "ARMATURE" and md.object == arm for md in o.modifiers) \
            and not o.hide_render:
        o.hide_render = True
        hidden.append(o)
scene.render.engine = "BLENDER_WORKBENCH"
scene.render.resolution_x = scene.render.resolution_y = 480
cd = bpy.data.cameras.new("bench_body_cam")
cam = bpy.data.objects.new("bench_body_cam", cd)
scene.collection.objects.link(cam)
scene.camera = cam
peak = args.peak if args.peak is not None else (w0 + w1) / 2
images = []
for label, mute in (("before", True), ("after", False)):
    for pb in arm.pose.bones:
        con = pb.constraints.get("MB_reach")
        if con is not None:
            con.mute = mute
    set_frame(frame_of(peak))
    pts = [arm.matrix_world @ pb.head for pb in arm.pose.bones]
    zs = [p.z for p in pts]
    center = Vector((sum(p.x for p in pts) / len(pts), sum(p.y for p in pts) / len(pts), (min(zs) + max(zs)) / 2))
    span = (max(zs) - min(zs)) * 0.62
    d = (arm.matrix_world.to_3x3() @ Vector((0.55, -1.0, 0.15))).normalized()
    pos = center + d * span * 8
    z = (pos - center).normalized()
    x = Vector((0, 0, 1)).cross(z).normalized()
    cam.matrix_world = Matrix.Translation(pos) @ Matrix((x, z.cross(x), z)).transposed().to_4x4()
    cd.type, cd.ortho_scale, cd.clip_start, cd.clip_end = "ORTHO", span * 2.3, span * 4, span * 12
    name = f"body_{label}.png"
    scene.render.filepath = str(OUT / name)
    bpy.ops.render.render(write_still=True)
    images.append(name)
for pb in arm.pose.bones:
    con = pb.constraints.get("MB_reach")
    if con is not None:
        con.mute = False
bpy.data.objects.remove(cam)
for o in hidden:
    o.hide_render = False
report["images"] = images
report["passed"] = all(c["ok"] for c in report["checks"].values())
(OUT / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
print("MB-BENCH passed=" + str(report["passed"]), "report", OUT / "report.json")
