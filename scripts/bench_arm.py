"""move_arm benchmark on a real character.

    python scripts/dev_blender.py --no-build -- --background <file.blend> --python scripts/bench_arm.py -- \
        --character Mimic --commands '[{"side": "right", "keys": [...]}, ...]' --out dist/bench/arm_x

Each command is a move_arm payload (planned, validated, committed in order). Checks, on the committed animation
(evaluated scene, every frame of each window), measured here and not taken from the solver:
* the plans and the committed animation validate (nothing new beyond what the scene already had);
* at each key the wrist is where it was asked: its distance from the shoulder is |hand| x arm length;
* no arm bone turns more than 30 degrees in one frame relative to its parent, and the elbow never snaps (its direction about the
  shoulder-wrist line changes at most 30 degrees per frame) or folds past its limit;
* the upper arm and forearm never cross a part of the body their own animation does not cross at that frame
  (surface intersection on the character's own deformed mesh; parts that follow the arm by constraint are not body);
* before the windows nothing changed, and every key the animator made is unchanged.
Writes report.json and front / side views at each key (never overwrites the input).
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
from mathutils.bvhtree import BVHTree

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
ap = argparse.ArgumentParser()
ap.add_argument("--character", required=True)
ap.add_argument("--commands", required=True)
ap.add_argument("--out", default="dist/bench/arm")
args = ap.parse_args(argv)

ROOT = Path(__file__).resolve().parents[1]
OUT = (ROOT / args.out) if not Path(args.out).is_absolute() else Path(args.out)
OUT.mkdir(parents=True, exist_ok=True)
MOD = next(k for k in bpy.context.preferences.addons.keys() if k.endswith(".motionbridge"))
api = importlib.import_module(MOD + ".api")
core = importlib.import_module(MOD + ".vendor_core.motionbridge_core")
scene = bpy.context.scene
arm = bpy.data.objects[args.character]
mw = arm.matrix_world
pbs = arm.pose.bones
commands = json.loads(args.commands)
report: dict = {"input": bpy.data.filepath, "commands": commands, "checks": {}, "results": []}
RATE = scene.render.fps / scene.render.fps_base


def run(op, p=None, **kw):
    r = api.execute(core.new_command(op, p or {}, character_id=args.character, **kw))
    if r["status"] != "ok":
        print("MB-BENCH error", op, json.dumps(r["error"])[:800])
    return r


def frame_of(seconds):
    return scene.frame_start + seconds * RATE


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


baseline = set(violations(run("validate_animation", {"committed": True})))
report["baseline_violations"] = len(baseline)
print_before = fingerprint()
infos = []
t0 = time.time()
for i, cmd in enumerate(commands):
    plan = run("move_arm", dict(cmd, output="plan"), operation_id=f"bench_arm_{i}")
    if plan["status"] != "ok" and plan["error"]["code"] == "RIG_NOT_CALIBRATED":
        # a hand never calibrated in this file (the Mimic's left): calibrate both hands (a full calibration replaces
        # the profile, so the other side is calibrated again too)
        cal = run("calibrate_rig", {"sides": ["left", "right"], "confirm_low_confidence": True})
        report.setdefault("calibrated", []).append({"side": cmd["side"], "status": cal["status"],
                                                    "error": cal.get("error")})
        plan = run("move_arm", dict(cmd, output="plan"), operation_id=f"bench_arm_{i}")
    check(f"plan_{i}", plan["status"] == "ok", plan.get("error"))
    if plan["status"] != "ok":
        (OUT / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
        raise SystemExit(0)
    info = plan["data"]["move_arm"]
    val = run("validate_animation", {"plan_id": plan["data"]["plan"]["plan_id"]})
    new_v = [v for v in violations(val) if v not in baseline]
    check(f"plan_{i}_validates", val["status"] == "ok" and not new_v, {"new_violations": new_v[:5]})
    w0 = info["window_seconds"][0]
    before = []
    for f in (frame_of(w0) - 6, frame_of(w0) - 1):
        if f >= scene.frame_start:
            scene.frame_set(int(f))
            before.append((int(f), {b: (mw @ pbs[b].head).copy() for b in info["chain"]}))
    commit = run("commit_animation", {"plan_id": plan["data"]["plan"]["plan_id"]})
    check(f"commit_{i}", commit["status"] == "ok" and commit["data"]["written"], commit.get("error"))
    info["before"] = before
    infos.append((cmd, info))
    report["results"].append({k: v for k, v in info.items() if k != "before"})
report["solve_seconds"] = round(time.time() - t0, 2)
val2 = run("validate_animation", {"committed": True})
new_v2 = [v for v in violations(val2) if v not in baseline]
check("committed_validates", val2["status"] == "ok" and not new_v2, {"new_violations": new_v2[:5]})

# body surface without the arm (per frame), and the arm's own vertices
meshes = [o for o in scene.objects if o.type == "MESH" and any(m.type == "ARMATURE" and m.object == arm for m in o.modifiers)]


def dominant(mesh):
    groups = {g.index: g.name for g in mesh.vertex_groups}
    out = []
    for v in mesh.data.vertices:
        best = max(((groups.get(g.group), g.weight) for g in v.groups), key=lambda x: x[1], default=(None, 0.0))
        out.append(best[0] if best[1] > 0.5 else None)
    return out


DOM = {m.name: dominant(m) for m in meshes}


def arm_sets(chain):
    """(the arm's flesh segments, what is not body). Segments: upper arm and forearm without the hand and without
    constraint-driven helpers (pistons). Not body: the clavicle and everything under it, and every part that follows
    those by constraint, with its children."""
    bones_ = arm.data.bones
    up = bones_[chain[0]]
    sub = {up.name} | {b.name for b in up.children_recursive}
    hand = {chain[2]} | {b.name for b in bones_[chain[2]].children_recursive}
    helpers = set()
    for pb in pbs:  # MotionBridge's own layer does not make a bone a piston
        if any(not c.mute and c.influence > 0 and not c.name.startswith("MB_") for c in pb.constraints):
            helpers.add(pb.name)
            helpers.update(b.name for b in bones_[pb.name].children_recursive)
    segs = sub - hand - helpers
    clav = up.parent
    nb = set(sub) | (({clav.name} | {b.name for b in clav.children_recursive}) if clav is not None else set())
    grown = True
    while grown:
        grown = False
        for pb in pbs:
            if pb.name not in nb and any(getattr(c, "target", None) == arm and getattr(c, "subtarget", "") in nb
                                         for c in pb.constraints):
                nb.add(pb.name)
                nb.update(b.name for b in bones_[pb.name].children_recursive)
                grown = True
    return segs, nb


SHOULDER = {}  # chain -> (the shoulder piece: what hangs from the clavicle, the joint's bone)


def crossings_now(segs, nb, chain=None):
    """Pairs (arm bone, body bone) whose surfaces intersect at the current frame. What hangs from the clavicle (a
    robot's shoulder bar) is body too, away from the shoulder joint."""
    piece, joint, jr = set(), None, 0.0
    if chain is not None:
        up = arm.data.bones[chain[0]]
        clav = up.parent
        if clav is not None:
            sub = {up.name} | {b.name for b in up.children_recursive}
            piece = ({clav.name} | {b.name for b in clav.children_recursive}) - sub
        joint = mw @ pbs[chain[0]].head
        reach_ = (arm.data.bones[chain[1]].head_local - up.head_local).length +             (arm.data.bones[chain[2]].head_local - arm.data.bones[chain[1]].head_local).length
        jr = 0.3 * reach_ * mw.to_scale()[0]
    dg = bpy.context.evaluated_depsgraph_get()
    av, ap, ao, bv, bp, bo = [], [], [], [], [], []
    for mo in meshes:
        ev = mo.evaluated_get(dg)
        me = ev.to_mesh()
        dom = DOM[mo.name]
        if len(dom) == len(me.vertices):
            co = [ev.matrix_world @ v.co for v in me.vertices]
            for poly in me.polygons:
                g = [dom[i] for i in poly.vertices]
                if all(x in segs for x in g):
                    ap.append(list(range(len(av), len(av) + len(g))))
                    av.extend(co[i] for i in poly.vertices)
                    ao.append(g[0])
                elif all(x is not None and x not in nb for x in g) or (
                        piece and all(x in piece for x in g) and all((co[i] - joint).length > jr for i in poly.vertices)):
                    bp.append(list(range(len(bv), len(bv) + len(g))))
                    bv.extend(co[i] for i in poly.vertices)
                    bo.append(g[0])
        ev.to_mesh_clear()
    if not ap or not bp:
        return set()
    return {(ao[i], bo[j]) for i, j in BVHTree.FromPolygons(av, ap).overlap(BVHTree.FromPolygons(bv, bp))}


def layer_muted(chain, mute):
    for b in chain:
        c = pbs[b].constraints.get("MB_reach")
        if c is not None:
            c.mute = mute
    bpy.context.view_layer.update()


worst = {"wrist": 0.0, "step": 0.0, "elbow_snap": 0.0, "fold": 180.0, "through": []}
where = {}
for cmd, info in infos:
    chain = info["chain"]
    reach = info["report"]["arm_length"]
    segs, nb = arm_sets(chain)
    for k in cmd["keys"]:
        if "hand" not in k:
            continue
        scene.frame_set(int(round(frame_of(k["seconds"]))), subframe=0)
        f = frame_of(k["seconds"])
        scene.frame_set(int(math.floor(f)), subframe=f - math.floor(f))
        sh, wr = mw @ pbs[chain[0]].head, mw @ pbs[chain[2]].head
        h = k["hand"]
        want = math.sqrt(sum(h.get(c, 0.0) ** 2 for c in ("forward", "out", "up"))) * reach
        e = abs((wr - sh).length - want)
        if e > worst["wrist"]:
            worst["wrist"], where["wrist"] = e, {"side": cmd["side"], "seconds": k["seconds"]}
    w0, w1 = info["window_seconds"]
    prev = None
    for fr in range(math.ceil(frame_of(w0)), math.floor(frame_of(w1)) + 2):
        scene.frame_set(fr)
        sh, el, wr = (mw @ pbs[b].head for b in chain)
        qs = [((pbs[b].parent.matrix.inverted() @ pbs[b].matrix) if pbs[b].parent else pbs[b].matrix).to_quaternion()
              for b in chain]  # relative to the parent: a torso jump in the animation is not the arm's
        axis = (wr - sh).normalized()
        edir = (el - sh) - axis * (el - sh).dot(axis)
        inner = math.degrees((sh - el).angle(wr - el))
        worst["fold"] = min(worst["fold"], inner)
        if prev is not None:
            for q, pq, b in zip(qs, prev[0], chain):
                a = math.degrees(q.rotation_difference(pq).angle)
                a = min(a, 360 - a)
                if a > worst["step"]:
                    worst["step"], where["step"] = a, {"frame": fr, "bone": b}
            if inner < 160 and prev[2] < 160:  # the elbow's direction shows only when the arm is bent
                snap = math.degrees(edir.angle(prev[1]))
                if snap > worst["elbow_snap"]:
                    worst["elbow_snap"], where["elbow_snap"] = snap, {"frame": fr, "side": cmd["side"]}
        prev = (qs, edir, inner)
        if (fr - math.ceil(frame_of(w0))) % 2 == 0:
            now = crossings_now(segs, nb, chain)
            layer_muted(chain, True)
            own = crossings_now(segs, nb, chain)
            layer_muted(chain, False)
            extra = sorted(now - own)
            if extra:
                worst["through"].append({"frame": fr, "side": cmd["side"], "pairs": extra[:4]})
    reach_ref = reach
check("wrist_where_asked", worst["wrist"] <= 0.005 * reach_ref, {"max_error": round(worst["wrist"], 6), "at": where.get("wrist"),
                                                               "arm_length": reach_ref})
check("no_pop", worst["step"] <= 30.0, {"max_step_deg_per_frame": round(worst["step"], 2), "at": where.get("step")})
check("elbow_never_snaps", worst["elbow_snap"] <= 30.0 and worst["fold"] >= 180 - 150 - 1,
      {"max_elbow_turn_deg_per_frame": round(worst["elbow_snap"], 2), "at": where.get("elbow_snap"),
       "tightest_elbow_deg": round(worst["fold"], 1)})
check("arm_outside_the_body", not worst["through"], {"frames_through_body": len(worst["through"]),
                                                     "first": worst["through"][:3], "body_meshes": len(meshes)})
changed = 0.0
for cmd, info in infos:
    for f, pos in info["before"]:
        scene.frame_set(f)
        changed = max([changed] + [((mw @ pbs[b].head) - p).length for b, p in pos.items()])
check("unchanged_before", changed <= 1e-4 * reach_ref + 1e-6, {"max_moved": changed})
check("original_animation_untouched", fingerprint() == print_before, {"rows": len(print_before)})

# images: front and side at every key (camera on the character's own axes at the start)
for m in scene.timeline_markers:
    m.camera = None
hidden = []
for o in scene.objects:
    if o.type in {"MESH", "CURVE", "FONT"} and not any(md.type == "ARMATURE" and md.object == arm for md in o.modifiers) \
            and not o.hide_render and "hapeu" not in o.name:
        o.hide_render = True
        hidden.append(o)
scene.render.engine = "BLENDER_WORKBENCH"
cd = bpy.data.cameras.new("bench_arm_cam")
cam = bpy.data.objects.new("bench_arm_cam", cd)
scene.collection.objects.link(cam)
face = Vector(infos[0][1]["report"]["forward_world"])
face.z = 0.0
times = sorted({k["seconds"] for cmd, _i in infos for k in cmd["keys"]})
images = []
size = max(i["report"]["arm_length"] for _c, i in infos) * 3.4
for t in times:
    f = frame_of(t)
    scene.frame_set(int(math.floor(f)), subframe=f - math.floor(f))
    shoulders = [mw @ pbs[i["chain"][0]].head for _c, i in infos]
    center = sum(shoulders, Vector()) / len(shoulders)
    center.z -= 0.25 * size / 3.4
    for view, d in (("front", face), ("side", Vector((-face.y, face.x, 0)))):
        pos = center + d.normalized() * size * 8
        z = (pos - center).normalized()
        x = Vector((0, 0, 1)).cross(z).normalized()
        cam.matrix_world = Matrix.Translation(pos) @ Matrix((x, z.cross(x), z)).transposed().to_4x4()
        cd.type, cd.ortho_scale, cd.clip_start, cd.clip_end = "ORTHO", size, 0.01 * size, 40 * size
        scene.camera = cam
        scene.render.resolution_x, scene.render.resolution_y = 400, 400
        name = f"{view}_{t:05.2f}.png"
        scene.render.filepath = str(OUT / name)
        bpy.ops.render.render(write_still=True)
        images.append(name)
bpy.data.objects.remove(cam)
for o in hidden:
    o.hide_render = False
report["images"] = images
report["passed"] = all(c["ok"] for c in report["checks"].values())
(OUT / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
print("MB-BENCH passed=" + str(report["passed"]), "report", OUT / "report.json")
