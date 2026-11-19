"""Automated UI walkthrough of the manual checklist (ticket MB-003) in a real Blender window.

    python scripts/dev_blender.py --no-build -- assets/rig_fixture_a.blend --python scripts/ui_walkthrough.py

Drives the MotionBridge sidebar the way the checklist does: the panel operators, and slider
properties set inside a window context (so the same update callbacks run as when a person
drags a slider). The scene is checked after every step, window screenshots and a JSON summary
go to dist/demo/ui_walkthrough/, and Blender quits at the end. The opened .blend is never
overwritten: the walkthrough saves to a new file before reopening it.

This makes the checklist repeatable; it does not replace a person judging the UI.
"""

from __future__ import annotations

import importlib
import json
import math
import time
import traceback
from pathlib import Path

import bpy
from mathutils import Euler, Vector

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist" / "demo" / "ui_walkthrough"
SAVED = OUT / "rig_a_walkthrough.blend"
RIG = "RigA"
PROBE = "index_02.R"
STATE: dict = {"steps": [], "shots": [], "index": 0, "started": time.time(), "module": None}


# -- helpers -----------------------------------------------------------------------------------

def _module() -> str:
    if STATE["module"] is None:
        STATE["module"] = next(k for k in bpy.context.preferences.addons.keys() if k.endswith(".motionbridge"))
    return STATE["module"]


def _mb(sub: str):
    return importlib.import_module(_module() + "." + sub)


def _view3d():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                return window, area
    raise RuntimeError("no 3D viewport in the open window")


def _ctx():
    window, area = _view3d()
    return bpy.context.temp_override(window=window, area=area)


def _obj():
    return bpy.data.objects[RIG]


def _wm():
    return bpy.context.window_manager.motionbridge


def _rotvec(bone: str) -> Vector:
    q = _obj().pose.bones[bone].matrix_basis.to_quaternion()
    if q.w < 0.0:
        q.negate()
    return q.axis * q.angle if q.angle > 1e-9 else Vector((0.0, 0.0, 0.0))


def _angle(bone: str) -> float:
    return _rotvec(bone).length


def _snapshot() -> dict:
    return {pb.name: (tuple(pb.rotation_quaternion), tuple(pb.rotation_euler), tuple(pb.location), tuple(pb.scale))
            for pb in _obj().pose.bones}


def _same_pose(a: dict, b: dict, tol: float = 1e-5) -> bool:
    return all(abs(x - y) <= tol for name in a for va, vb in zip(a[name], b[name]) for x, y in zip(va, vb))


def _previews() -> int:
    return len(_mb("api").engine().active_previews())


def _frame(seconds: float) -> int:
    scene = bpy.context.scene
    return int(round(scene.frame_start + seconds * scene.render.fps / scene.render.fps_base))


def check(name: str, ok: bool, detail: str = "") -> None:
    STATE["steps"].append({"step": name, "ok": bool(ok), "detail": detail})
    print(f"MB-UI-WALK step={name} ok={bool(ok)} {detail}")


def shot(label: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{len(STATE['shots']) + 1:02d}_{label}.png"
    with _ctx():
        # Timers run between redraws: force one so the capture shows the state just produced.
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)
        bpy.ops.screen.screenshot(filepath=str(path))
    STATE["shots"].append(path.relative_to(ROOT).as_posix())


def _show_sidebar() -> None:
    """The active sidebar tab is read-only from Python, so the panels are shown in the 'Item' tab."""
    if not STATE.get("panels_moved"):
        panels = _mb("ui.panels")
        for cls in panels.CLASSES:
            if issubclass(cls, bpy.types.Panel):
                bpy.utils.unregister_class(cls)
                cls.bl_options = set()
                cls.bl_category = "Item"
                bpy.utils.register_class(cls)
        # Room for the MotionBridge panels in the screenshots (this test session only).
        transform = getattr(bpy.types, "VIEW3D_PT_transform", None)
        if transform is not None:
            bpy.utils.unregister_class(transform)
        STATE["panels_moved"] = True
    _window, area = _view3d()
    space = area.spaces.active
    space.show_region_ui = True
    obj = _obj()
    for other in list(bpy.context.view_layer.objects):
        other.select_set(False)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.context.view_layer.update()
    r3d = space.region_3d
    r3d.view_location = obj.matrix_world @ obj.pose.bones["middle_01.R"].head
    r3d.view_distance = 0.35
    r3d.view_perspective = "PERSP"
    r3d.view_rotation = Euler((math.radians(60.0), 0.0, math.radians(-25.0))).to_quaternion()
    area.tag_redraw()


def _mapping_item(side: str, finger: str):
    return next(m for m in _wm().mapping if m.side == side and m.finger == finger)


# -- steps (each returns the delay before the next one) -------------------------------------------

def s_setup():
    for old in OUT.glob("*.png"):  # screenshots of a previous run (numbering changes between versions)
        old.unlink()
    _show_sidebar()
    STATE["rest"] = _snapshot()
    check("setup", True, f"blender={bpy.app.version_string} extension={_module()}")
    return 1.0


def s_upgrade_legacy_profile():
    """A 0.1.0 (schema 1.0) profile in the file: the Character panel offers the upgrade."""
    legacy = ROOT / "tests" / "fixtures" / "profile_v1_0_rig_a.json"
    text = bpy.data.texts.new(_mb("adapter.storage").text_name(RIG))
    text.write(legacy.read_text(encoding="utf-8"))
    shot("upgrade_offer")
    with _ctx():
        result = bpy.ops.motionbridge.upgrade_profile()
    saved = json.loads(text.as_string())
    backups = [t.name for t in bpy.data.texts if t.name.startswith("MB_backup_profile_")]
    check("upgrade_profile_button", result == {"FINISHED"} and saved["schema_version"] == "1.1"
          and "spread" in saved["sides"]["right"]["fingers"]["index"] and len(backups) == 1,
          f"schema={saved['schema_version']} backups={backups}")


def _tip_gap(a: str, b: str) -> float:
    obj = _obj()
    bpy.context.view_layer.update()
    return (obj.pose.bones[a].tail - obj.pose.bones[b].tail).length


def s_m2_sliders():
    wm = _wm()
    rest_gap = _tip_gap("index_03.R", "pinky_03.R")
    with _ctx():
        wm.spread_index = 1.0
        wm.spread_pinky = 1.0
    fanned = _tip_gap("index_03.R", "pinky_03.R")
    shot("spread_sliders")
    with _ctx():
        wm.spread_index = 0.0
        wm.spread_pinky = 0.0
        wm.relax = 1.0
    relaxed = (_angle("pinky_02.R"), _angle("index_02.R"))
    with _ctx():
        wm.relax = 0.0
        wm.thumb_opposition = 1.0
    opposed = _angle("thumb_01.R")
    shot("opposition_slider")
    check("spread_opposition_relax_sliders", wm.last_status == "ok" and fanned > rest_gap + 0.01
          and relaxed[0] > relaxed[1] > 0.0 and opposed > 0.3,
          f"index-pinky gap {rest_gap:.3f}->{fanned:.3f} m; relax pinky/index {relaxed[0]:.2f}/{relaxed[1]:.2f}; "
          f"opposed thumb {opposed:.2f} rad")


def s_pinch_preset():
    with _ctx():
        result = bpy.ops.motionbridge.apply_preset(gesture="pinch")
    gap = _tip_gap("thumb_03.R", "index_03.R")
    length = sum(_obj().data.bones[b].length for b in ("index_01.R", "index_02.R", "index_03.R"))
    shot("preset_pinch")
    check("pinch_preset_touches", result == {"FINISHED"} and gap / length < 0.05,
          f"thumb-index tip gap {gap * 1000:.1f} mm ({gap / length:.1%} of the index)")


def s_bridge_start():
    """Agent Bridge with the UI running: the persistent timer must pump jobs between redraws."""
    import threading

    with _ctx():
        result = bpy.ops.motionbridge.bridge_start()
    bridge = importlib.import_module(_module() + ".vendor_core.motionbridge_core.bridge")
    info = bridge.read_connection_file()
    STATE["bridge_info"] = info
    STATE["bridge_ok"] = result == {"FINISHED"} and info is not None

    def client():
        try:
            with bridge.BridgeClient(info, timeout=20) as conn:
                STATE["bridge_reply"] = conn.call("execute", {"command": {
                    "schema_version": "1.1", "command_id": "ui-bridge", "operation": "list_characters", "payload": {}}})
        except Exception as exc:  # noqa: BLE001 - reported by the check below
            STATE["bridge_reply"] = {"ok": False, "error": repr(exc)}

    threading.Thread(target=client, daemon=True).start()
    return 1.5  # the client waits while the UI timers run


def s_bridge_check():
    reply = STATE.get("bridge_reply") or {}
    shot("agent_bridge_running")
    characters = [c["character_id"] for c in reply.get("result", {}).get("data", {}).get("characters", [])]
    with _ctx():
        bpy.ops.motionbridge.bridge_stop()
    bridge = importlib.import_module(_module() + ".vendor_core.motionbridge_core.bridge")
    check("agent_bridge_ui_timer", STATE["bridge_ok"] and reply.get("ok") is True and RIG in characters
          and bridge.read_connection_file() is None,
          f"port={STATE['bridge_info'] and STATE['bridge_info']['port']} characters={characters}")


def s_key_count():
    wm = _wm()
    wm.gesture, wm.count_sequence, wm.start_seconds, wm.duration_seconds = "count", "1,2,3", 2.0, 3.0
    with _ctx():
        result = bpy.ops.motionbridge.commit_gesture()
    clips = _mb("ui.panels")._owned_clips(_obj())
    ops = {c["operation_id"] for c in clips}
    count_clips = [c for c in clips if c.get("gesture") == "count"]
    check("key_count_sequence", result == {"FINISHED"} and len(count_clips) == 3 and len(ops) == 2,
          f"operations={len(ops)} count beats={len(count_clips)}")
    shot("timeline_with_count")


def s_analyze():
    with _ctx():
        result = bpy.ops.motionbridge.analyze_rig()
    wm = _wm()
    conf = {f"{m.side}.{m.finger}": m.confidence for m in wm.mapping}
    check("analyze_rig", result == {"FINISHED"} and len(wm.mapping) == 10 and wm.mapping_character == RIG
          and _same_pose(STATE["rest"], _snapshot()), json.dumps(conf, sort_keys=True))
    shot("analyze")


def s_test_curl():
    wm = _wm()
    wm.mapping_side, wm.mapping_finger = "right", "index"
    item = _mapping_item("right", "index")
    STATE["probe"] = item.bone_2
    with _ctx():
        result = bpy.ops.motionbridge.test_curl()
    STATE["test_rv"] = _rotvec(item.bone_2)
    check("test_curl", result == {"FINISHED"} and _angle(item.bone_2) > 0.5 and _previews() >= 1,
          f"bone={item.bone_2} angle={_angle(item.bone_2):.3f} rad previews={_previews()}")
    shot("test_curl")


def s_flip():
    item = _mapping_item("right", "index")
    item.flip_2 = True
    with _ctx():
        flipped = bpy.ops.motionbridge.test_curl()
    rv_flip = _rotvec(item.bone_2)
    shot("flip_joint_2")
    item.flip_2 = False
    with _ctx():
        back = bpy.ops.motionbridge.test_curl()
    rv_back = _rotvec(item.bone_2)
    base = STATE["test_rv"]
    check("flip_and_unflip", flipped == {"FINISHED"} and back == {"FINISHED"} and rv_flip.dot(base) < 0.0
          and (rv_back - base).length < 1e-4,
          f"dot(flip,base)={rv_flip.dot(base):.3f} restored_err={(rv_back - base).length:.2e}")


def s_confirm():
    with _ctx():
        result = bpy.ops.motionbridge.confirm_mapping()
    storage = _mb("adapter.storage")
    check("confirm_mapping", result == {"FINISHED"} and storage.text_name(RIG) in bpy.data.texts,
          f"text={storage.text_name(RIG)}")
    shot("confirmed")


def _restore(name: str):
    with _ctx():
        result = bpy.ops.motionbridge.restore_pose()
    check(name, result == {"FINISHED"} and _same_pose(STATE["rest"], _snapshot()) and _previews() == 0,
          f"previews={_previews()}")


def s_restore_after_mapping():
    _restore("restore_after_mapping")


def s_sliders():
    wm = _wm()
    wm.side = "right"
    with _ctx():
        wm.curl_index = 0.5
        half = _angle(PROBE)
        wm.curl_middle = 1.0
    full = _angle("middle_02.R")
    check("finger_sliders", wm.last_status == "ok" and 0.2 < half < full and _previews() == 1,
          f"index_02 at 0.5={half:.3f} rad, middle_02 at 1.0={full:.3f} rad")
    shot("sliders")


def s_presets():
    with _ctx():
        fist = bpy.ops.motionbridge.apply_preset(gesture="fist")
    fist_angles = {f: _angle(f"{f}_02.R") for f in ("index", "middle", "ring", "pinky")}
    shot("preset_fist")
    _wm().point_finger = "index"
    with _ctx():
        point = bpy.ops.motionbridge.apply_preset(gesture="point")
    pointing, curled = _angle(PROBE), _angle("middle_02.R")
    shot("preset_point")
    check("presets", fist == {"FINISHED"} and point == {"FINISHED"} and min(fist_angles.values()) > 1.0
          and pointing < 1e-3 and curled > 1.0,
          f"fist min={min(fist_angles.values()):.3f} point index={pointing:.4f} middle={curled:.3f}")


def s_restore_after_presets():
    _restore("restore_after_presets")
    check("sliders_reset", all(getattr(_wm(), f"curl_{f}") == 0.0 for f in ("thumb", "index", "middle", "ring", "pinky")))


def s_preview_play():
    wm = _wm()
    wm.gesture, wm.start_seconds, wm.duration_seconds, wm.strength = "fist", 0.5, 0.5, 1.0
    with _ctx():
        result = bpy.ops.motionbridge.preview_gesture()
        bpy.context.scene.frame_set(bpy.context.scene.frame_start)
        bpy.ops.screen.animation_play()
    STATE["preview_ok"] = result == {"FINISHED"} and _previews() == 1
    return 1.2


def s_preview_check():
    scene = bpy.context.scene
    playing = bool(_view3d()[0].screen.is_animation_playing)
    playing_frame = scene.frame_current
    shot("preview_playing")
    with _ctx():
        bpy.ops.screen.animation_cancel(restore_frame=False)
    scene.frame_set(_frame(0.0))
    at_start = _angle(PROBE)
    scene.frame_set(_frame(1.0) + 2)
    at_end = _angle(PROBE)
    STATE["fist_angle"] = at_end
    check("live_preview_on_timeline", STATE["preview_ok"] and playing and at_start < 1e-4 and at_end > 1.0,
          f"playing={playing} at frame {playing_frame}; angle start={at_start:.4f} end={at_end:.3f} rad")


def s_restore_after_preview():
    bpy.context.scene.frame_set(bpy.context.scene.frame_start)
    _restore("restore_after_preview")


def s_key():
    with _ctx():
        result = bpy.ops.motionbridge.commit_gesture()
    obj = _obj()
    action, where = _mb("adapter.animation_writer").find_owned(obj)
    clips = _mb("ui.panels")._owned_clips(obj)
    scene = bpy.context.scene
    scene.frame_set(_frame(1.0) + 2)
    keyed = _angle(PROBE)
    STATE["keyed_angle"] = keyed
    check("key_gesture", result == {"FINISHED"} and action is not None and len(clips) == 1
          and abs(keyed - STATE["fist_angle"]) < 0.05,
          f"action={getattr(action, 'name', None)} placement={where} clips={len(clips)} angle={keyed:.3f}")
    shot("keyed")


def s_save_reopen():
    OUT.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(SAVED))
    check("save", SAVED.exists(), SAVED.relative_to(ROOT).as_posix())
    bpy.ops.wm.open_mainfile(filepath=str(SAVED))
    return 1.5


def s_after_reopen():
    _show_sidebar()
    scene = bpy.context.scene
    scene.frame_set(scene.frame_start)
    rest = _angle(PROBE)
    scene.frame_set(_frame(1.0) + 2)
    reopened = _angle(PROBE)
    check("reopen_and_play", rest < 1e-4 and abs(reopened - STATE["keyed_angle"]) < 1e-4,
          f"angle start={rest:.4f} end={reopened:.3f} (before save {STATE['keyed_angle']:.3f})")
    shot("reopened")


def s_disable():
    module = _module()
    bpy.ops.preferences.addon_disable(module=module)
    scene = bpy.context.scene
    scene.frame_set(scene.frame_start)
    scene.frame_set(_frame(1.0) + 2)
    angle = _angle(PROBE)
    check("plays_without_extension", module not in bpy.context.preferences.addons.keys()
          and abs(angle - STATE["keyed_angle"]) < 1e-4, f"angle={angle:.3f}")
    shot("extension_disabled")


def s_finish():
    failures = [s for s in STATE["steps"] if not s["ok"]]
    summary = {
        "blender": bpy.app.version_string,
        "steps": STATE["steps"],
        "screenshots": STATE["shots"],
        "failures": len(failures),
        "duration_seconds": round(time.time() - STATE["started"], 1),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"MB-UI-WALK done failures={len(failures)}")
    bpy.ops.wm.quit_blender()
    return None


STEPS = [s_setup, s_upgrade_legacy_profile, s_analyze, s_test_curl, s_flip, s_confirm, s_restore_after_mapping,
         s_sliders, s_presets, s_restore_after_presets, s_m2_sliders, s_pinch_preset, s_restore_after_presets,
         s_preview_play, s_preview_check, s_restore_after_preview, s_key, s_key_count, s_bridge_start,
         s_bridge_check, s_save_reopen,
         s_after_reopen, s_disable, s_finish]


def tick():
    index = STATE["index"]
    if index >= len(STEPS):
        return None
    step = STEPS[index]
    STATE["index"] += 1
    try:
        delay = step()
    except Exception:  # noqa: BLE001 - recorded as a failed step, then the walkthrough ends
        check(step.__name__, False, traceback.format_exc())
        if step is s_finish:
            bpy.ops.wm.quit_blender()
            return None
        STATE["index"] = len(STEPS) - 1
        return 0.5
    if step is s_finish:
        return None
    return 0.8 if delay is None else delay


bpy.app.timers.register(tick, first_interval=2.0, persistent=True)
