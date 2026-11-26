"""Remake the Mimic Broadway show with MotionBridge (a demo of the plugin on a real, AI-made scene).

    python scripts/dev_blender.py --no-build -- --background build/models/mimic/mimic_show.blend \
        --python scripts/demo_mimic_show.py -- --out build/models/mimic/mimic_show_redo.blend

Works on a copy (``--out``; the input is never saved). The Mimic's own keys are replaced by a clean base: the pose of
the first frame, held, with the original jaw kept (the face is M3). The show is then composed again, one MotionBridge
operation per beat of the music (the scene's markers), each refused or verified by the plugin:

* turn to the audience on the stairs top (walk, stepping in place), take the hat by its brim (grasp_object);
* the anticipation crouch and the "SHOW" stance (move_hips, walk footfalls), looking at the audience (look_at);
* the arms: the SHOW pose, the seven stabs, YEAH and the hat throw (move_arm);
* down three real steps of the stairs (walk footfalls on the Degrau meshes, ground 'surface');
* the final crouch, the stance and the foot stamps (move_hips, walk footfalls), the chest turning (move_torso);
* the hands (animate_gesture) and the eyes following the hat in the air (look_at).

The hat keeps the show's own set-up (a Child Of per owner: head, hand, flight, head); while the hand holds it the
plugin's overlay carries it. Its flight is rebuilt as a ballistic arc from where the new hand lets it go to where the
new head catches it (the flight empty, keyed per frame), so nothing jumps. Prints one ``MB-SHOW`` JSON line per step.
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
ap.add_argument("--out", required=True)
ap.add_argument("--only", default="", help="comma-separated step names to run (debug)")
ap.add_argument("--from-step", default="", help="resume: open a checkpoint (--checkpoint) and run from this step on")
ap.add_argument("--checkpoint", default="", help="save the scene here before the YEAH beat (to resume from it)")
ap.add_argument("--naive", action="store_true", help="the arm poses as first written (several refused), with "
                "on_impossible 'adjust': the plugin fixes them (schema 1.18)")
args = ap.parse_args(argv)

MOD = next(k for k in bpy.context.preferences.addons.keys() if k.endswith(".motionbridge"))
api = importlib.import_module(MOD + ".api")
core = importlib.import_module(MOD + ".vendor_core.motionbridge_core")
sc = bpy.context.scene
FPS = sc.render.fps / sc.render.fps_base
CID = "Mimic"
arm = bpy.data.objects[CID]
hat = bpy.data.objects["Chapeu_Tyrolean"]
voo = bpy.data.objects["Chapeu_Voo"]
STEPS = [f"Degrau_{i}" for i in range(8)]
log: list[dict] = []


def t(frame: float) -> float:
    """Seconds of a frame of the show (frame 1 is 0 s)."""
    return round((frame - sc.frame_start) / FPS, 4)


def emit(step: str, **kw) -> None:
    row = dict(step=step, **kw)
    log.append(row)
    print("MB-SHOW " + json.dumps(row, default=str), flush=True)


STARTED = [not args.from_step]


def run(step: str, op: str, payload: dict, required: bool = True) -> dict | None:
    if args.only and step not in args.only.split(","):
        return None
    if not STARTED[0]:
        if step != args.from_step:
            return None
        STARTED[0] = True
    if op in ("move_arm", "grasp_object"):  # schema 1.18: what cannot be done is fixed and reported
        payload = dict({"on_impossible": "adjust"}, **payload)
    t0 = time.time()
    r = api.execute(core.new_command(op, dict(payload, output="commit"), character_id=CID, operation_id=step))
    took = round(time.time() - t0, 1)
    if r["status"] != "ok":
        emit(step, ok=False, op=op, error=r.get("error"))
        if required:
            raise SystemExit(f"step {step} refused: {json.dumps(r.get('error'))[:600]}")
        return None
    data = r["data"]
    key = next((k for k in (op, "look", "hips", "torso", "gesture", "grasp", "arm") if isinstance(data.get(k), dict)), None)
    rep = (data.get(key) or {}).get("report", {}) if key else {}
    adjusted = (data.get(key) or {}).get("adjusted") or rep.get("adjusted") or []
    emit(step, ok=True, op=op, seconds=took, adjusted=[a_.get("why") for a_ in adjusted],
         report={k: rep[k] for k in list(rep)[:0] + [k for k in ("max_foot_error", "knee_reversed_keys", "max_hips_drop",
                                                                  "max_swing_bulge", "legs_checked_on", "max_wrist_error",
                                                                  "max_step_deg", "max_aim_error_deg", "contacts")
                                                       if k in rep]})
    return data


# ------------------------------------------------------------------ 1. a clean base on a copy
def clean_base() -> None:
    old = arm.animation_data.action
    sc.frame_set(sc.frame_start)
    pose = {pb.name: (pb.location.copy(), pb.rotation_quaternion.copy(), pb.rotation_euler.copy(), pb.scale.copy())
            for pb in arm.pose.bones}
    jaw = []
    for f in range(sc.frame_start, sc.frame_end + 1):  # the jaw (the face is M3): sampled from the show
        sc.frame_set(f)
        jaw.append((f, arm.pose.bones["jaw"].rotation_quaternion.copy(), arm.pose.bones["jaw"].rotation_euler.copy()))
    for track in arm.animation_data.nla_tracks:  # an older hands strip of the show
        track.mute = True
    base = bpy.data.actions.new("Mimic_Redo_Base")
    arm.animation_data.action = base
    for pb in arm.pose.bones:
        if pb.name.endswith("_jnt"):  # the fingers belong to MotionBridge's hands track (animate_gesture below)
            pb.location, pb.rotation_quaternion, pb.scale = Vector(), pb.rotation_quaternion.__class__(), Vector((1, 1, 1))
            continue
        loc, q, e, s = pose[pb.name]
        pb.location, pb.rotation_quaternion, pb.rotation_euler, pb.scale = loc, q, e, s
        pb.keyframe_insert("location", frame=sc.frame_start)
        pb.keyframe_insert("rotation_quaternion" if pb.rotation_mode == "QUATERNION" else "rotation_euler",
                           frame=sc.frame_start)
        pb.keyframe_insert("scale", frame=sc.frame_start)
    jb = arm.pose.bones["jaw"]
    for f, q, e in jaw:
        jb.rotation_quaternion, jb.rotation_euler = q, e
        jb.keyframe_insert("rotation_quaternion" if jb.rotation_mode == "QUATERNION" else "rotation_euler", frame=f)
    emit("clean_base", ok=True, old_action=old.name if old else None, jaw_keys=len(jaw))


if not args.from_step:
    clean_base()


def clear_owned() -> None:
    """The show was partly made with MotionBridge before (finger clips): remove those operations for a clean slate."""
    r = api.execute(core.new_command("inspect_animation", {}, character_id=CID))
    ops = sorted({c["operation_id"] for c in r["data"].get("clips", [])} |
                 {x["operation_id"] for x in r["data"].get("reaches", [])}) if r["status"] == "ok" else []
    removed = []
    for op in ops:
        rr = api.execute(core.new_command("remove_animation", {"confirm": True, "on_modified": "force"},
                                          character_id=CID, operation_id=op))
        if rr["status"] != "ok":
            rr = api.execute(core.new_command("remove_animation", {"confirm": True}, character_id=CID, operation_id=op))
        removed.append((op, rr["status"]))
    emit("clear_owned", ok=True, removed=removed)


if not args.from_step:
    clear_owned()
AUDIENCE = {"point": [0.0, -400.0, 95.0]}

# ------------------------------------------------------------------ 2. the show, beat by beat
# the hands relaxed (the fingers are MotionBridge's from the start)
for side, until in (("right", 14), ("left", 30)):  # the right hand is free before it reaches for the hat
    run(f"hands_relaxed_{side}", "animate_gesture", {"gesture": "relaxed", "side": side, "start_seconds": 0.0,
                                                    "duration_seconds": t(until)}, required=False)
# f1-31 "that I'm the one": turn to face the audience, stepping in place on the stairs' top
run("turn_front", "walk", {"start_seconds": t(2), "turn_deg": -15.0, "steps_per_second": 2.4})
# f20-36: the right hand takes the hat by its brim and carries it
run("take_hat", "grasp_object", {"object": hat.name, "side": "right", "grasp_seconds": t(36), "reach_seconds": 0.5,
                                 "close_seconds": 0.2, "hold_seconds": 0.0, "return_seconds": 0.25,
                                 "on_conflict": "replace_owned"})
# f46-62: anticipation ("run" at 54), then up for SHOW
run("anticipation", "move_hips", {"offset": {"down": 0.14}, "start_seconds": t(46), "duration_seconds": t(62) - t(46),
                                  "ease_in_seconds": 0.25, "ease_out_seconds": 0.2})
# looking at the audience through SHOW and the stabs
run("look_show", "look_at", {"target": AUDIENCE, "start_seconds": t(60), "duration_seconds": t(250) - t(60),
                             "ease_in_seconds": 0.3, "ease_out_seconds": 0.4})

# the arms: SHOW (f65) held to f190, the seven stabs (f195-235), down at "quieto" (f241)
R_KEYS = [
    (65, {"forward": 0.15, "out": 0.95, "up": 0.15}, "down", "forward"),
    (125, {"forward": 0.2, "out": 0.93, "up": 0.22}, "down", "forward"),
    (190, {"forward": 0.15, "out": 0.95, "up": 0.15}, "down", "forward"),
    (195, {"forward": 0.85, "out": 0.35, "up": 0.25}, "down", "down"),
    (206, {"forward": 0.1, "out": 0.97, "up": 0.2}, "down", "forward"),
    (211, {"forward": 0.7, "out": 0.45, "up": -0.45}, "down", "down"),
    (217, {"forward": 0.45, "out": 0.4, "up": 0.75}, "out", "forward"),
    (224, {"forward": 0.15, "out": 0.7, "up": 0.65}, "out", "forward"),
    (228, {"forward": 0.9, "out": 0.25, "up": 0.2}, "out", "down"),
    (235, {"forward": 0.3, "out": 0.8, "up": -0.3}, "out", "down"),
    (248, {"forward": 0.1, "out": 0.35, "up": -0.85}, "out", "in"),
]
L_KEYS = [
    (65, {"forward": 0.05, "out": 0.15, "up": 0.97}, "out", "forward"),
    (125, {"forward": 0.1, "out": 0.2, "up": 0.95}, "out", "forward"),
    (190, {"forward": 0.05, "out": 0.15, "up": 0.97}, "out", "forward"),
    (195, {"forward": 0.1, "out": 0.9, "up": 0.35}, "out", "forward"),
    (206, {"forward": 0.85, "out": 0.35, "up": 0.25}, "out", "down"),
    (211, {"forward": 0.4, "out": 0.4, "up": 0.78}, "out", "forward"),
    (217, {"forward": 0.75, "out": 0.4, "up": -0.35}, "out", "down"),
    (224, {"forward": 0.9, "out": 0.25, "up": 0.2}, "out", "down"),
    (228, {"forward": 0.15, "out": 0.7, "up": 0.65}, "out", "forward"),
    (235, {"forward": 0.4, "out": 0.4, "up": 0.78}, "out", "forward"),
    (248, {"forward": 0.1, "out": 0.35, "up": -0.85}, "out", "in"),
]


def arm_keys(rows):
    return [{"seconds": t(f), "hand": h, "elbow": e, "palm": p} for f, h, e, p in rows]


SHOW_IN = {"right": 0.6, "left": 1.0}
if args.naive:  # the first poses written for this show (the stabs swap elbows, the entries are quick)
    SHOW_IN = {"right": 0.2, "left": 0.2}
    R_KEYS = R_KEYS[:3] + [
        (195, {"forward": 0.85, "out": 0.35, "up": 0.25}, "down", "down"),
        (206, {"forward": 0.1, "out": 0.97, "up": 0.2}, "down", "forward"),
        (211, {"forward": 0.7, "out": 0.4, "up": -0.5}, "out", "down"),
        (217, {"forward": 0.3, "out": 0.35, "up": 0.85}, "out", "forward"),
        (224, {"forward": 0.1, "out": 0.7, "up": 0.68}, "down", "forward"),
        (228, {"forward": 0.95, "out": 0.15, "up": 0.1}, "down", "down"),
        (235, {"forward": 0.1, "out": 0.8, "up": -0.45}, "back", "down"),
        (243, {"forward": 0.05, "out": 0.3, "up": -0.9}, "out", "in")]
    L_KEYS = L_KEYS[:3] + [
        (195, {"forward": 0.1, "out": 0.95, "up": 0.2}, "down", "forward"),
        (206, {"forward": 0.85, "out": 0.35, "up": 0.25}, "down", "down"),
        (211, {"forward": 0.3, "out": 0.4, "up": 0.82}, "out", "forward"),
        (217, {"forward": 0.7, "out": 0.4, "up": -0.5}, "out", "down"),
        (224, {"forward": 0.95, "out": 0.15, "up": 0.1}, "down", "down"),
        (228, {"forward": 0.1, "out": 0.7, "up": 0.68}, "down", "forward"),
        (235, {"forward": 0.3, "out": 0.35, "up": 0.85}, "out", "forward"),
        (243, {"forward": 0.05, "out": 0.3, "up": -0.9}, "out", "in")]


run("arms_show_right", "move_arm", {"side": "right", "in_seconds": SHOW_IN["right"], "out_seconds": 0.4,
                                    "keys": arm_keys(R_KEYS)})
run("arms_show_left", "move_arm", {"side": "left", "in_seconds": SHOW_IN["left"], "out_seconds": 0.4,
                                   "keys": arm_keys(L_KEYS)})
# f63-76: the SHOW stance, feet apart (side steps)
run("show_stance", "walk", {"start_seconds": t(63), "steps_per_second": 3.0, "footfalls": [
    {"foot": "left", "at": {"forward": 0.0, "left": 8.0}, "land_seconds": t(69), "swing_seconds": 0.17},
    {"foot": "right", "at": {"forward": 0.0, "left": -8.0}, "land_seconds": t(75), "swing_seconds": 0.17}]})

# f253-296: down three real steps (the stairs are scene meshes)
run("stairs", "walk", {"start_seconds": t(253), "ground": "surface", "ground_objects": STEPS, "footfalls": [
    {"foot": "right", "point": [-4.5, 31.0, 0.0], "land_seconds": t(265), "swing_seconds": 0.33},
    {"foot": "left", "point": [4.5, 17.0, 0.0], "land_seconds": t(277), "swing_seconds": 0.33},
    {"foot": "right", "point": [-4.5, 3.0, 0.0], "land_seconds": t(289), "swing_seconds": 0.33},
    {"foot": "left", "point": [4.5, 3.0, 0.0], "land_seconds": t(297), "swing_seconds": 0.25}]})
run("look_down_stairs", "look_at", {"target": {"point": [0.0, -200.0, 30.0]}, "start_seconds": t(252),
                                    "duration_seconds": t(318) - t(252), "ease_in_seconds": 0.3, "ease_out_seconds": 0.3})
# f312-326: the final crouch ("FINAL" at 321)
run("final_dip", "move_hips", {"offset": {"down": 0.2}, "start_seconds": t(309), "duration_seconds": t(327) - t(309),
                               "ease_in_seconds": 0.3, "ease_out_seconds": 0.3})
# f328-340 the stance, then the stamps of the right foot in the rhythm (f349, f367, f391)
run("final_stance", "walk", {"start_seconds": t(328), "ground": "surface", "ground_objects": STEPS,
                             "arm_swing_deg": 0, "footfalls": [
    {"foot": "left", "point": [8.0, 3.0, 0.0], "land_seconds": t(334), "swing_seconds": 0.17},
    {"foot": "right", "point": [-8.0, 3.0, 0.0], "land_seconds": t(340), "swing_seconds": 0.17},
    {"foot": "right", "point": [-8.0, 3.0, 0.0], "land_seconds": t(352), "swing_seconds": 0.3},
    {"foot": "right", "point": [-8.0, 3.0, 0.0], "land_seconds": t(367), "swing_seconds": 0.3},
    {"foot": "right", "point": [-8.0, 3.0, 0.0], "land_seconds": t(382), "swing_seconds": 0.3}]})
run("stamp_twist", "move_torso", {"twist_deg": -16.0, "bend_deg": 6.0, "start_seconds": t(340),
                                  "duration_seconds": t(390) - t(340), "ease_in_seconds": 0.4, "ease_out_seconds": 0.4})
run("look_final", "look_at", {"target": AUDIENCE, "start_seconds": t(320), "duration_seconds": t(404) - t(320),
                              "ease_in_seconds": 0.3, "ease_out_seconds": 0.2})

if args.checkpoint and STARTED[0] and not args.from_step:
    bpy.ops.wm.save_as_mainfile(filepath=str(Path(args.checkpoint).resolve()), copy=True)
    emit("checkpoint", ok=True, file=args.checkpoint)
# f391-421 YEAH: both arms up, the right one throws the hat at f400
# the "ta-da" pose is held while the curtains close (coming down would cross the straight-up arm: refused)
if args.naive:  # as first written: palm up on the wind-up, quick entries, the arms coming back down
    run("yeah_right", "move_arm", {"side": "right", "in_seconds": 0.25, "out_seconds": 0.5, "keys": arm_keys([
        (395, {"forward": 0.35, "out": 0.6, "up": -0.35}, "back", "up"),
        (400, {"forward": 0.45, "out": 0.25, "up": 0.82}, "out", "forward"),
        (405, {"forward": 0.1, "out": 0.35, "up": 0.93}, "out", "forward"),
        (430, {"forward": 0.1, "out": 0.4, "up": 0.9}, "out", "forward")])})
    run("yeah_left", "move_arm", {"side": "left", "in_seconds": 0.3, "out_seconds": 0.5, "keys": arm_keys([
        (403, {"forward": 0.1, "out": 0.35, "up": 0.93}, "out", "forward"),
        (430, {"forward": 0.1, "out": 0.4, "up": 0.9}, "out", "forward")])})
else:
    run("yeah_right", "move_arm", {"side": "right", "in_seconds": 0.45, "after": "hold", "keys": arm_keys([
        (392, {"forward": 0.35, "out": 0.6, "up": -0.35}, "out", "neutral"),
        (401, {"forward": 0.45, "out": 0.3, "up": 0.8}, "out", "forward"),
        (408, {"forward": 0.1, "out": 0.35, "up": 0.93}, "out", "forward"),
        (430, {"forward": 0.1, "out": 0.4, "up": 0.9}, "out", "forward")])})
    run("yeah_left", "move_arm", {"side": "left", "in_seconds": 1.0, "after": "hold", "keys": arm_keys([
        (404, {"forward": 0.05, "out": 0.15, "up": 0.97}, "out", "forward"),
        (430, {"forward": 0.1, "out": 0.2, "up": 0.95}, "out", "forward")])})
run("yeah_hand_right", "animate_gesture", {"gesture": "spread", "side": "right", "start_seconds": t(400),
                                           "duration_seconds": t(430) - t(400), "on_conflict": "replace_owned"},
    required=False)
run("yeah_hand_left", "animate_gesture", {"gesture": "spread", "side": "left", "start_seconds": t(398),
                                          "duration_seconds": t(432) - t(398)}, required=False)
# ------------------------------------------------------------------ 3. the hat's flight, rebuilt
def rebuild_flight(release: int, catch: int) -> None:
    """From where the new hand lets the hat go (release) to where the new head catches it (catch): a ballistic arc
    and a spin, keyed on the flight empty so the hat (Child Of the empty) follows it exactly."""
    free = hat.constraints["dono_2_free"]
    sc.frame_set(release - 1, subframe=0.999)  # the last moment the hand holds it
    m0 = hat.matrix_world.copy()
    sc.frame_set(catch)
    head = hat.constraints["dono_3_head"]
    bone = arm.pose.bones[head.subtarget]
    m1 = (arm.matrix_world @ bone.matrix) @ head.inverse_matrix @ hat.matrix_basis
    k = free.inverse_matrix @ hat.matrix_basis  # hat = empty @ k while the flight owns it
    l0, r0, s0 = m0.decompose()
    l1, r1, s1 = m1.decompose()
    n = catch - release
    apex = 40.0  # scene units above the higher end
    for i in range(n + 1):
        u = i / n
        p = l0.lerp(l1, u)
        p.z += 4.0 * apex * u * (1.0 - u) + (0.0 if l1.z >= l0.z else 0.0)
        q = r0.slerp(r1, u)
        spin = Matrix.Rotation(2.0 * math.pi * u * (1.0 - 0.0), 4, "Z") if 0.0 < u < 1.0 else Matrix.Identity(4)
        mt = Matrix.LocRotScale(p, q, s0.lerp(s1, u)) @ spin
        voo.matrix_world = mt @ k.inverted()
        voo.keyframe_insert("location", frame=release + i)
        voo.keyframe_insert("rotation_euler", frame=release + i)
        voo.keyframe_insert("scale", frame=release + i)
    emit("hat_flight", ok=True, release=release, catch=catch, start=list(l0), end=list(l1))


if not args.only:
    rebuild_flight(400, 433)
# the eyes follow the hat in the air, then back to the audience
run("look_hat", "look_at", {"target": {"object": hat.name}, "start_seconds": t(404), "duration_seconds": t(434) - t(404),
                            "ease_in_seconds": 0.15, "ease_out_seconds": 0.25}, required=False)
run("look_end", "look_at", {"target": AUDIENCE, "start_seconds": t(435), "duration_seconds": t(484) - t(435),
                            "ease_in_seconds": 0.3, "ease_out_seconds": 0.3}, required=False)  # past the last frame


out = Path(args.out)
if not out.is_absolute():
    out = Path(__file__).resolve().parents[1] / out
bpy.ops.wm.save_as_mainfile(filepath=str(out), copy=True)
emit("saved", ok=True, file=str(out))
