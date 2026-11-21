"""walk benchmark on a real character.

    python scripts/dev_blender.py --no-build -- --background <file.blend> --python scripts/bench_walk.py -- \
        --character Armature --payload '{"distance": 1.5, "start_seconds": 1.0}' --out dist/bench/walk_miku

Checks, on the committed animation (evaluated scene, frame by frame):
* the plan and the committed animation validate; the solver's own foot error is small;
* every planted foot stays put while it carries weight (no sliding), and the shin reaches it;
* the character ends where it was asked to go and stays there after the walk;
* before the walk nothing changed, and every key the animator made is unchanged.
Writes report.json and side views along the walk (never overwrites the input).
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
ap.add_argument("--payload", required=True)
ap.add_argument("--frames", type=int, default=8, help="images in the strip")
ap.add_argument("--out", default="dist/bench/walk")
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
report: dict = {"input": bpy.data.filepath, "payload": payload, "checks": {}}
RATE = scene.render.fps / scene.render.fps_base


def run(op, p=None, **kw):
    r = api.execute(core.new_command(op, p or {}, character_id=args.character, **kw))
    if r["status"] != "ok":
        print("MB-BENCH error", op, json.dumps(r["error"])[:800])
    return r


def frame_of(seconds):
    return scene.frame_start + seconds * RATE


def set_frame(f):
    scene.frame_set(int(f // 1), subframe=f - f // 1)


def check(name, ok, detail=None):
    report["checks"][name] = {"ok": bool(ok), "detail": detail}
    print(f"MB-BENCH check={name} ok={bool(ok)} {json.dumps(detail, default=str)[:400] if detail is not None else ''}")


def fingerprint():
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


def violations(resp):
    if resp["status"] != "ok":
        return [json.dumps({"error": (resp.get("error") or {}).get("code")})]
    return [json.dumps(v, sort_keys=True) for v in resp["data"].get("violations", [])]


# what already fails in the scene before the walk (e.g. a show's own fast hand changes) is not the walk's
baseline = set(violations(run("validate_animation", {"committed": True})))
report["baseline_violations"] = len(baseline)
t0 = time.time()
plan = run("walk", dict(payload, output="plan"), operation_id="bench_walk")
check("plan", plan["status"] == "ok", plan.get("error"))
if plan["status"] != "ok":
    (OUT / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    raise SystemExit(0)
info = plan["data"]["walk"]
report["result"] = info
report["warnings"] = plan.get("warnings")
report["solve_seconds"] = round(time.time() - t0, 2)
print("MB-BENCH plan", json.dumps(info["plan"])[:1200])
print("MB-BENCH report", json.dumps(info["report"])[:1200])
legs = info["report"]["legs"]
pelvis = info["report"]["pelvis"]
leg_len = info["report"]["leg_length"]
val = run("validate_animation", {"plan_id": plan["data"]["plan"]["plan_id"]})
new_v = [v for v in violations(val) if v not in baseline]
check("plan_validates", val["status"] == "ok" and not new_v, {"new_violations": new_v[:5], "already_there": len(baseline)})
check("solver_foot_error_small", info["report"]["max_foot_error"] <= 0.01 * leg_len,
      {"max_foot_error": info["report"]["max_foot_error"], "leg_length": leg_len})

w0, w1 = info["window_seconds"]
mw = arm.matrix_world


def feet_world():
    return {s: (mw @ arm.pose.bones[leg[2]].head).copy() for s, leg in legs.items()}


TOES = info["report"]["toe_points"]


def toes_world():
    """The ball of each foot: the point that stays planted, also while the heel rolls up."""
    out = {}
    for s, (bone, end) in TOES.items():
        pb = arm.pose.bones[bone]
        out[s] = (mw @ (pb.head if end == "head" else pb.tail)).copy()
    return out


def pelvis_world():
    return (mw @ arm.pose.bones[pelvis].head).copy()


before_frames = [f for f in (frame_of(w0) - 10, frame_of(w0) - 1) if f >= scene.frame_start]
before = []
for f in before_frames:
    set_frame(f)
    before.append((feet_world(), pelvis_world()))
set_frame(frame_of(w0))
p_start = pelvis_world()
print_before = fingerprint()
commit = run("commit_animation", dict({"plan_id": plan["data"]["plan"]["plan_id"]},
                                     **({"on_conflict": payload["on_conflict"]} if payload.get("on_conflict") else {})))
check("commit", commit["status"] == "ok" and commit["data"]["written"], commit.get("error"))
val2 = run("validate_animation", {"committed": True})
new_v2 = [v for v in violations(val2) if v not in baseline]
check("committed_validates", val2["status"] == "ok" and not new_v2, {"new_violations": new_v2[:5]})

# planted feet do not slide (committed, evaluated frame by frame)
falls = info["plan"]["footfalls"]
stances = {s: [] for s in legs}
for s in legs:
    mine = [f for f in falls if f["foot"] == s]
    t = w0
    for f in mine:
        stances[s].append((t, f["lift_seconds"]))
        t = f["land_seconds"]
    stances[s].append((t, w1))
slide, reach_gap, worst_at = 0.0, 0.0, None
gap_cons = []  # the shin-to-foot gap of the rig's own animation (muted layer), per frame


def own_gap(s):
    cons = [pb.constraints.get("MB_reach") for pb in arm.pose.bones]
    cons = [c for c in cons if c is not None]
    for c in cons:
        c.mute = True
    bpy.context.view_layer.update()
    g = (mw @ arm.pose.bones[legs[s][1]].tail - mw @ arm.pose.bones[legs[s][2]].head).length
    for c in cons:
        c.mute = False
    bpy.context.view_layer.update()
    return g
for s, ivs in stances.items():
    for a, b in ivs:
        frames = []  # whole frames, the ones that are rendered (between keys the layer blends rotations)
        f = math.ceil(frame_of(a) - 1e-6)
        while f <= frame_of(b) + 1e-6:
            frames.append(f)
            f += 1
        ref = None
        for fr in frames:
            set_frame(fr)
            pos = toes_world()[s]
            ref = pos if ref is None else ref
            d = (pos - ref).length
            if d > slide:
                slide, worst_at = d, {"foot": s, "frame": round(fr, 2)}
            shin, foot = arm.pose.bones[legs[s][1]], arm.pose.bones[legs[s][2]]
            reach_gap = max(reach_gap, (mw @ shin.tail - mw @ foot.head).length - own_gap(s))
# footfalls the agent placed: each ankle lands where it was asked (measured, flat ground)
if payload.get("footfalls"):
    fw = Vector(info["report"]["forward_world"])
    fw.z = 0.0
    fw.normalize()
    lw = Vector((0.0, 0.0, 1.0)).cross(fw)
    worst_place, worst_fall = 0.0, None
    for i, (asked, got) in enumerate(zip(payload["footfalls"], falls)):
        set_frame(math.ceil(frame_of(got["land_seconds"]) - 1e-6))
        ankle = feet_world()[asked["foot"]]
        if asked.get("point"):
            goal = Vector(asked["point"])
        else:
            at = asked["at"]
            goal = p_start + fw * at.get("forward", 0.0) + lw * at.get("left", 0.0)
        err = Vector((ankle.x - goal.x, ankle.y - goal.y)).length
        if err > worst_place:
            worst_place, worst_fall = err, i
    check("footfalls_where_asked", worst_place <= 0.01 * leg_len,
          {"max_error": round(worst_place, 6), "footfall": worst_fall, "leg_length": leg_len})
check("planted_feet_do_not_slide", slide <= 0.01 * leg_len, {"max_slide": round(slide, 6), "at": worst_at,
                                                           "leg_length": leg_len})
check("legs_reach_the_feet", reach_gap <= 0.01 * leg_len, {"max_gap": round(reach_gap, 6)})

# knees never bend the other way: every whole frame of the walk, on the committed animation
UP = Vector((0, 0, 1))


def knee_bend(s):
    pbs = arm.pose.bones
    hip, knee, ankle = (mw @ pbs[b].head for b in legs[s])
    axis = (ankle - hip).normalized()
    v = knee - hip
    b = v - axis * v.dot(axis)
    toe = toes_world()[s]
    f = toe - ankle
    f -= UP * f.dot(UP)
    thigh = (knee - hip).length
    return b.dot(f.normalized()) if f.length > 1e-9 else 0.0, b.length, thigh


set_frame(frame_of(w0))
signs = {}
for s in legs:
    dot, length, thigh = knee_bend(s)
    signs[s] = -1.0 if length >= 0.05 * thigh and dot < 0 else 1.0
bad = []
for fr in range(math.ceil(frame_of(w0)), math.floor(frame_of(w1)) + 1):
    set_frame(fr)
    for s in legs:
        dot, _length, thigh = knee_bend(s)
        if dot * signs[s] < -0.02 * thigh:
            bad.append({"frame": fr, "leg": s, "by": round(-dot * signs[s] / thigh, 3)})
check("knees_never_reversed", not bad, {"frames": len(bad), "first": bad[:5], "knee_sign": signs})

# arrived and stays: the layer against the character's own animation at the same frame
def layer_effect():
    """(horizontal travel, turn in degrees) of the pelvis that the layer adds at the current frame."""
    cons = [c for c in (pb.constraints.get("MB_reach") for pb in arm.pose.bones) if c is not None]
    on_p = pelvis_world()
    on_m = (mw @ arm.pose.bones[pelvis].matrix).to_3x3()
    for c in cons:
        c.mute = True
    bpy.context.view_layer.update()
    off_p = pelvis_world()
    off_m = (mw @ arm.pose.bones[pelvis].matrix).to_3x3()
    for c in cons:
        c.mute = False
    bpy.context.view_layer.update()
    d = on_p - off_p
    d.z = 0.0
    v_on, v_off = on_m @ (off_m.inverted() @ Vector((1, 0, 0))), Vector((1, 0, 0))
    v_on.z = 0
    turn = math.degrees(math.atan2(v_off.cross(v_on).z, v_off.dot(v_on))) if v_on.length > 1e-9 else 0.0
    return d, turn


set_frame(frame_of(w1))
p_end = pelvis_world()
moved, turned = layer_effect()
want = info["plan"]["distance"]
check("arrived", abs(moved.length - want) <= max(0.03 * want, 0.02 * leg_len),
      {"moved": round(moved.length, 5), "asked": want})
check("turned", abs(((turned - info["plan"]["turn_deg"]) + 180) % 360 - 180) <= 2.0,
      {"turned_deg": round(turned, 3), "asked_deg": info["plan"]["turn_deg"]})
if payload.get("target", {}).get("point"):
    goal = Vector(payload["target"]["point"])
    flat = goal - p_end
    flat.z = 0
    check("stopped_before_the_target", abs(flat.length - payload.get("stop_distance", 0.0)) <= 0.03 * leg_len + 0.03 * want,
          {"distance_left": round(flat.length, 5), "stop_distance": payload.get("stop_distance", 0.0)})
later = frame_of(w1) + 10
if later <= scene.frame_end:
    set_frame(later)
    stay, turn_later = layer_effect()
    check("stays_after_the_walk", abs(stay.length - moved.length) <= 0.02 * leg_len + 0.05 * moved.length,
          {"after": round(stay.length, 5), "turn_after_deg": round(turn_later, 3)})
changed = 0.0
for f, (feet, pel) in zip(before_frames, before):
    set_frame(f)
    changed = max([changed, (pelvis_world() - pel).length] + [(feet_world()[s] - feet[s]).length for s in feet])
check("unchanged_before_the_walk", changed <= 1e-4 * leg_len + 1e-6, {"max_moved": changed})
check("original_animation_untouched", fingerprint() == print_before, {"rows": len(print_before)})

# images: side strip + top view of the footprints
for m in scene.timeline_markers:
    m.camera = None
hidden = []
for o in scene.objects:
    if o.type in {"MESH", "CURVE", "FONT"} and not any(md.type == "ARMATURE" and md.object == arm for md in o.modifiers) \
            and not o.hide_render:
        o.hide_render = True
        hidden.append(o)
scene.render.engine = "BLENDER_WORKBENCH"
scene.render.resolution_x, scene.render.resolution_y = 360, 480
cd = bpy.data.cameras.new("bench_walk_cam")
cam = bpy.data.objects.new("bench_walk_cam", cd)
scene.collection.objects.link(cam)
scene.camera = cam
set_frame(frame_of(w0))
pts0 = [mw @ pb.head for pb in arm.pose.bones]
height = max(p.z for p in pts0) - min(p.z for p in pts0)
center = (p_start + p_end) / 2
center.z = (max(p.z for p in pts0) + min(p.z for p in pts0)) / 2
travel = (p_end - p_start)
travel.z = 0
side_dir = (travel.normalized().cross(Vector((0, 0, 1))) if travel.length > 1e-6 else Vector((1, 0, 0)))
span = max(height, travel.length + height * 0.6)
images = []


def shoot(name, pos, look, ortho, w, h):
    z = (pos - look).normalized()
    x = Vector((0, 0, 1)).cross(z)
    x = x.normalized() if x.length > 1e-6 else Vector((1, 0, 0))
    cam.matrix_world = Matrix.Translation(pos) @ Matrix((x, z.cross(x), z)).transposed().to_4x4()
    cd.type, cd.ortho_scale, cd.clip_start, cd.clip_end = "ORTHO", ortho, 0.01 * span, 40 * span
    scene.render.resolution_x, scene.render.resolution_y = w, h
    scene.render.filepath = str(OUT / name)
    bpy.ops.render.render(write_still=True)
    images.append(name)


n = max(2, args.frames)
for i in range(n):
    t = w0 + (w1 - w0) * i / (n - 1)
    set_frame(frame_of(t))
    shoot(f"walk_{i:02d}.png", center + side_dir * span * 6, center, span * 1.15, 480, 360)
bpy.data.objects.remove(cam)
for o in hidden:
    o.hide_render = False
report["images"] = images
report["passed"] = all(c["ok"] for c in report["checks"].values())
(OUT / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
print("MB-BENCH passed=" + str(report["passed"]), "report", OUT / "report.json")
