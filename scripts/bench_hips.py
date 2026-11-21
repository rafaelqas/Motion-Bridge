"""move_hips benchmark: the hips shift (crouch, lean, weight shift) and the feet stay planted.

    python scripts/dev_blender.py --no-build -- --background <file.blend> --python scripts/bench_hips.py -- \
        --character Mimic --down 0.15 --start 2.0 --duration 1.5 --out dist/bench/hips

Checks, on the evaluated pose after the commit:
  * feet_planted: at every whole frame of the window each foot is where the animation had it;
  * hips_moved: at full strength the pelvis is displaced by the requested offset;
  * outside the window nothing changed; every key the animator made is unchanged; plan and commit validate.
Writes report.json, a side view before/after and the resulting .blend (never overwrites the input).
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
ap.add_argument("--down", type=float, default=0.0)
ap.add_argument("--forward", type=float, default=0.0)
ap.add_argument("--side", type=float, default=0.0)
ap.add_argument("--start", type=float, default=1.0)
ap.add_argument("--duration", type=float, default=1.5)
ap.add_argument("--ease", type=float, default=0.4)
ap.add_argument("--out", default="dist/bench/hips")
args = ap.parse_args(argv)

ROOT = Path(__file__).resolve().parents[1]
OUT = (ROOT / args.out) if not Path(args.out).is_absolute() else Path(args.out)
OUT.mkdir(parents=True, exist_ok=True)
MOD = next(k for k in bpy.context.preferences.addons.keys() if k.endswith(".motionbridge"))
api = importlib.import_module(MOD + ".api")
core = importlib.import_module(MOD + ".vendor_core.motionbridge_core")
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


offset = {k: v for k, v in (("down", args.down), ("forward", args.forward), ("side", args.side)) if v}
t0 = time.time()
plan = run("move_hips", {"offset": offset, "start_seconds": args.start, "duration_seconds": args.duration,
                         "ease_in_seconds": args.ease, "ease_out_seconds": args.ease, "output": "plan"},
           operation_id="bench_hips")
check("plan", plan["status"] == "ok", plan.get("error"))
if plan["status"] != "ok":
    (OUT / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    raise SystemExit(0)
hips = plan["data"]["hips"]
report["result"] = hips
report["solve_seconds"] = round(time.time() - t0, 2)
print("MB-BENCH result", json.dumps(hips)[:900])
val = run("validate_animation", {"plan_id": plan["data"]["plan"]["plan_id"]})
check("plan_validates", val["status"] == "ok" and val["data"]["passed"], val["data"].get("violations") if val["status"] == "ok" else None)

rep = hips["report"]
pelvis, legs = rep["pelvis"], rep["legs"]
leg_len = rep["leg_length"]
start, end = args.start, args.start + args.duration
window = [float(f) for f in range(math.ceil(frame_of(start)), math.floor(frame_of(end)) + 1)]
full = [f for f in window if frame_of(start + args.ease) <= f <= frame_of(end - args.ease)]
outside = [f for f in (frame_of(start) - 5, frame_of(start) - 1, frame_of(end) + 1, frame_of(end) + 10)
           if scene.frame_start <= f <= scene.frame_end]


def sample(frames):
    out = []
    for f in frames:
        set_frame(f)
        out.append({"pelvis": (arm.matrix_world @ arm.pose.bones[pelvis].head).copy(),
                    **{side: (arm.matrix_world @ arm.pose.bones[leg[2]].head).copy() for side, leg in legs.items()}})
    return out


before_print = fingerprint()
before_win, before_out = sample(window), sample(outside)
commit = run("commit_animation", {"plan_id": plan["data"]["plan"]["plan_id"]})
check("commit", commit["status"] == "ok" and commit["data"]["written"], commit.get("error"))
val2 = run("validate_animation", {"committed": True})
check("committed_validates", val2["status"] == "ok" and val2["data"]["passed"],
      {k: val2["data"].get(k) for k in ("arm",)} if val2["status"] == "ok" else val2.get("error"))
after_win, after_out = sample(window), sample(outside)
slide = max((a[s] - b[s]).length for a, b in zip(after_win, before_win) for s in legs)
check("feet_planted", slide <= 0.005 * leg_len, {"max_foot_slide": round(slide, 6), "leg_length": leg_len,
                                                 "legs_mode": rep.get("legs_mode")})
want = Vector(rep["offset_world"])
errs = [((a["pelvis"] - b["pelvis"]) - want).length for a, b, f in zip(after_win, before_win, window) if f in full]
check("hips_moved", max(errs) <= 0.01 * leg_len, {"wanted": [round(c, 4) for c in want], "max_error": round(max(errs), 6)})
moved_out = max((a[k] - b[k]).length for a, b in zip(after_out, before_out) for k in a)
check("unchanged_outside_window", moved_out <= 1e-4 * leg_len, {"frames": outside, "max_moved": moved_out})
check("original_animation_untouched", fingerprint() == before_print, {"rows": len(before_print)})

# side view at the middle of the window, before (layer muted) and after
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
cd = bpy.data.cameras.new("bench_hips_cam")
cam = bpy.data.objects.new("bench_hips_cam", cd)
scene.collection.objects.link(cam)
scene.camera = cam
mid = window[len(window) // 2]
images = []
for label, mute in (("before", True), ("after", False)):
    for pb in arm.pose.bones:
        con = pb.constraints.get("MB_reach")
        if con is not None:
            con.mute = mute
    set_frame(mid)
    pts = [arm.matrix_world @ pb.head for pb in arm.pose.bones]
    zs = [p.z for p in pts]
    center = Vector((sum(p.x for p in pts) / len(pts), sum(p.y for p in pts) / len(pts), (min(zs) + max(zs)) / 2))
    span = (max(zs) - min(zs)) * 0.65
    side = (arm.matrix_world.to_3x3() @ Vector((1.0, -0.35, 0.0))).normalized()
    pos = center + side * span * 8
    z = (pos - center).normalized()
    x = Vector((0, 0, 1)).cross(z).normalized()
    cam.matrix_world = Matrix.Translation(pos) @ Matrix((x, z.cross(x), z)).transposed().to_4x4()
    cd.type, cd.ortho_scale, cd.clip_start, cd.clip_end = "ORTHO", span * 2.4, span * 4, span * 12
    name = f"hips_{label}.png"
    scene.render.filepath = str(OUT / name)
    bpy.ops.render.render(write_still=True)
    images.append(name)
bpy.data.objects.remove(cam)
for o in hidden:
    o.hide_render = False
report["images"] = images
report["passed"] = all(c["ok"] for c in report["checks"].values())
(OUT / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "hips_result.blend"), copy=True)
print("MB-BENCH passed=" + str(report["passed"]), "report", OUT / "report.json")
