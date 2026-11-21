"""look_at benchmark: a character looks at a target (e.g. the Mimic at its hat while taking it off).

    python scripts/dev_blender.py --no-build -- --background <file.blend> --python scripts/bench_look.py -- \
        --character Mimic --object Chapeu_Tyrolean --start 0.3 --duration 2.4 --out dist/bench/look

Checks, on the evaluated pose after the commit:
  * aim: at full strength, the eyes (or the face, without eyes) point at the target within 2 degrees, or the
    solver reported the limit it hit;
  * outside the window the head is exactly where it was;
  * every key the animator made is unchanged; the plan and the committed layer validate.
Writes report.json, close-ups of the face and the resulting .blend (never overwrites the input).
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
ap.add_argument("--object", required=True)
ap.add_argument("--bone", default=None)
ap.add_argument("--start", type=float, default=0.5)
ap.add_argument("--duration", type=float, default=2.0)
ap.add_argument("--ease", type=float, default=0.3)
ap.add_argument("--step", type=int, default=1, help="sample_step_frames")
ap.add_argument("--out", default="dist/bench/look")
ap.add_argument("--shots", default="", help="comma-separated seconds for close-ups (default: start, middle, end)")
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


def target_world():
    obj = bpy.data.objects[args.object]
    if args.bone:
        pb = obj.pose.bones[args.bone]
        return obj.matrix_world @ ((pb.head + pb.tail) / 2)
    return sum((obj.matrix_world @ Vector(c) for c in obj.bound_box), Vector()) / 8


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
    for pb in arm.pose.bones:
        rows += [(pb.name, c.name, c.type) for c in pb.constraints if not c.name.startswith("MB_")]
    return rows


target = {"object": args.object} if not args.bone else {"object": args.object, "bone": args.bone}
t0 = time.time()
plan = run("look_at", {"target": target, "start_seconds": args.start, "duration_seconds": args.duration,
                       "ease_in_seconds": args.ease, "ease_out_seconds": args.ease, "sample_step_frames": args.step,
                       "output": "plan"},
           operation_id="bench_look")
check("plan", plan["status"] == "ok", plan.get("error"))
if plan["status"] != "ok":
    (OUT / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    raise SystemExit(0)
look = plan["data"]["look"]
report["look"] = look
report["solve_seconds"] = round(time.time() - t0, 2)
print("MB-BENCH look", json.dumps(look)[:1200])
val = run("validate_animation", {"plan_id": plan["data"]["plan"]["plan_id"]})
check("plan_validates", val["status"] == "ok" and val["data"]["passed"], val["data"].get("violations") if val["status"] == "ok" else None)

rep = look["report"]
head, eyes = rep["head"], rep["eyes"]
forward = Vector(rep["forward"]).normalized()
aimers = eyes or [head]
f_local = {b: arm.data.bones[b].matrix_local.to_3x3().normalized().inverted() @ forward for b in aimers}


def aim_error(frame):
    set_frame(frame)
    tw = target_world()
    errs = []
    for b in aimers:
        pb = arm.pose.bones[b]
        facing = (arm.matrix_world.to_3x3().normalized() @ pb.matrix.to_3x3().normalized()) @ f_local[b]
        origin = arm.matrix_world @ (pb.head if eyes else (pb.head + pb.tail) / 2)
        errs.append(math.degrees(facing.angle(tw - origin)))
    return sum(errs) / len(errs)


def head_world(frame):
    set_frame(frame)
    return (arm.matrix_world @ arm.pose.bones[head].matrix).copy()


start, end = args.start, args.start + args.duration
ranges = rep.get("target_follows_head_ranges", [])
# every whole frame at full strength: not while the target is on the head, nor while easing in after it left
full = [float(f) for f in range(math.ceil(frame_of(start + args.ease)), math.floor(frame_of(end - args.ease)) + 1)
        if not any(frame_of(a) - args.step <= f <= frame_of(b) + args.step + args.ease * scene.render.fps for a, b in ranges)]
outside = [f for f in (frame_of(start) - 5, frame_of(start) - 1, frame_of(end) + 1, frame_of(end) + 10)
           if scene.frame_start <= f <= scene.frame_end]
before_print = fingerprint()
before_aim = [round(aim_error(f), 2) for f in full]
before_head = [head_world(f) for f in outside]
window_frames = [float(f) for f in range(math.ceil(frame_of(start)), math.floor(frame_of(end)) + 1)]


def target_at(f):
    set_frame(f)
    return target_world()


before_target = [target_at(f) for f in window_frames]

commit = run("commit_animation", {"plan_id": plan["data"]["plan"]["plan_id"]})
check("commit", commit["status"] == "ok" and commit["data"]["written"], commit.get("error"))
val2 = run("validate_animation", {"committed": True})
check("committed_validates", val2["status"] == "ok" and val2["data"]["passed"],
      {k: val2["data"].get(k) for k in ("fidelity", "arm")} if val2["status"] == "ok" else val2.get("error"))
after_aim = [round(aim_error(f), 2) for f in full]
within = [e for e in after_aim if e <= 2.0]
report["aim"] = {"frames": full, "before_deg": before_aim, "after_deg": after_aim,
                 "frames_within_2deg": len(within), "frames_measured": len(after_aim),
                 "median_after_deg": sorted(after_aim)[len(after_aim) // 2] if after_aim else None,
                 "median_before_deg": sorted(before_aim)[len(before_aim) // 2] if before_aim else None,
                 "target_on_head_keys": rep.get("target_follows_head_keys"), "clamped_keys": rep.get("clamped_keys")}
# every frame the solver did not report as limited must be within 2 degrees, measured on the evaluated pose
check("aims_at_target", len(within) >= len(after_aim) - rep.get("clamped_keys", 0) * args.step,
      {k: report["aim"][k] for k in ("frames_within_2deg", "frames_measured", "median_before_deg", "median_after_deg",
                                     "clamped_keys", "target_on_head_keys")})
worst = max(((a.translation - b.translation).length for a, b in zip(before_head, [head_world(f) for f in outside])), default=0.0)
head_len = arm.data.bones[head].length * arm.matrix_world.to_scale()[0]
check("unchanged_outside_window", worst < 1e-4 * head_len, {"frames": outside, "max_moved": worst})
check("original_animation_untouched", fingerprint() == before_print, {"rows": len(before_print)})
moved = max((a - target_at(f)).length for a, f in zip(before_target, window_frames))
check("target_not_moved_by_the_look", moved < 1e-4 * head_len, {"max_moved": moved})

# close-ups of the face and the target, front ortho camera clipped to them
for m in scene.timeline_markers:
    m.camera = None
for o in scene.objects:
    if o.type in {"MESH", "CURVE", "FONT"} and not any(md.type == "ARMATURE" and md.object == arm for md in getattr(o, "modifiers", [])) \
            and o.name != args.object and not o.hide_render:
        o.hide_render = True
        o["_mb_bench_hidden"] = True
scene.render.engine = "BLENDER_WORKBENCH"
scene.render.resolution_x = scene.render.resolution_y = 480
cd = bpy.data.cameras.new("bench_look_cam")
cam = bpy.data.objects.new("bench_look_cam", cd)
scene.collection.objects.link(cam)
scene.camera = cam
shots = [float(x) for x in args.shots.split(",") if x] or [start, (start + end) / 2, end - args.ease]
images = []
for s in shots:
    set_frame(frame_of(s))
    hp = arm.matrix_world @ arm.pose.bones[head].head
    tw = target_world()
    center = (hp + tw) / 2
    span = max((tw - hp).length * 0.75, max(bpy.data.objects[args.object].dimensions) if not args.bone else 1.0)
    fwd = (arm.matrix_world.to_3x3() @ forward).normalized()
    pos = center + fwd * span * 6
    z = (pos - center).normalized()
    x = Vector((0, 0, 1)).cross(z).normalized()
    cam.matrix_world = Matrix.Translation(pos) @ Matrix((x, z.cross(x), z)).transposed().to_4x4()
    cd.type, cd.ortho_scale, cd.clip_start, cd.clip_end = "ORTHO", span * 2.6, span * 3, span * 9
    name = f"look_{s:.2f}s.png"
    scene.render.filepath = str(OUT / name)
    bpy.ops.render.render(write_still=True)
    images.append(name)
bpy.data.objects.remove(cam)
report["images"] = images
for o in scene.objects:  # the saved result renders like the input
    if o.get("_mb_bench_hidden"):
        o.hide_render = False
        del o["_mb_bench_hidden"]
bpy.ops.wm.save_as_mainfile(filepath=str(OUT / "look_result.blend"), copy=True)
report["passed"] = all(c["ok"] for c in report["checks"].values())
(OUT / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
print("MB-BENCH passed=" + str(report["passed"]), "report", OUT / "report.json")
