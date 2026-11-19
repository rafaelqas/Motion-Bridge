"""Helpers for integration tests that run inside Blender with the installed extension."""

from __future__ import annotations

import hashlib
import importlib
import json
import math
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

import addon_utils
import bpy

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "assets"
EXAMPLES = ROOT / "examples"
MODULE = "bl_ext.user_default.motionbridge"
TMP = Path(tempfile.mkdtemp(prefix="mb_integration_"))
METRICS: list[dict[str, Any]] = []

for extra in (ROOT / "tests" / "fixtures",):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))


def ensure_enabled() -> None:
    loaded_default, loaded_state = addon_utils.check(MODULE)
    if not loaded_state:
        addon_utils.enable(MODULE, default_set=True, handle_error=None)


def mb(sub: str = "api"):
    ensure_enabled()
    return importlib.import_module(f"{MODULE}.{sub}")


def core(sub: str):
    return importlib.import_module(f"{MODULE}.vendor_core.motionbridge_core.{sub}")


def command(operation: str, payload: dict | None = None, **kw) -> dict:
    return core("engine").new_command(operation, payload, command_id=f"it-{operation}"[:60], **kw)


def execute(operation: str, payload: dict | None = None, **kw) -> dict:
    resp = mb().execute(command(operation, payload, **kw))
    issues = core("schema").validate_document("response", resp)
    if issues:
        raise AssertionError(f"response violates schema: {[i.to_dict() for i in issues[:3]]}")
    json.dumps(resp)
    return resp


def clear_user_profiles() -> int:
    """Delete profiles saved by earlier tests in the isolated profile's user data folder."""
    folder = mb("adapter.storage").user_profile_dir(MODULE)
    removed = 0
    if folder is not None and folder.is_dir():
        for path in folder.glob("*.json"):
            path.unlink()
            removed += 1
    return removed


def open_fixture(name: str = "rig_fixture_a") -> None:
    bpy.ops.wm.open_mainfile(filepath=str(ASSETS / f"{name}.blend"), load_ui=False)


def save_as(name: str) -> Path:
    path = TMP / name
    bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=True)
    return path


def reopen(path: Path) -> None:
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)


def pose_snapshot(obj: bpy.types.Object) -> dict[str, tuple]:
    out = {}
    for pb in obj.pose.bones:
        out[pb.name] = (pb.rotation_mode, tuple(pb.rotation_quaternion), tuple(pb.rotation_euler),
                        tuple(pb.rotation_axis_angle), tuple(pb.location), tuple(pb.scale))
    return out


def datablock_counts() -> dict[str, int]:
    return {name: len(getattr(bpy.data, name)) for name in ("actions", "texts", "objects", "armatures", "meshes")}


def fcurve_digest(action: bpy.types.Action) -> str:
    rows = []
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for fc in bag.fcurves:
                    rows.append([fc.data_path, fc.array_index,
                                 [[round(v, 6) for v in kp.co] + [kp.interpolation] for kp in fc.keyframe_points]])
    return hashlib.sha256(json.dumps(sorted(rows, key=lambda r: (r[0], r[1]))).encode()).hexdigest()


def quat_angle_deg(a, b) -> float:
    return math.degrees(core("mathutil").q_angle(a, b))


class Timer:
    def __enter__(self):
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, *exc):
        self.seconds = time.perf_counter() - self.t0


def metric(name: str, **values: Any) -> None:
    METRICS.append({"name": name, **values})


class BlenderTestCase(unittest.TestCase):
    def assertOk(self, resp: dict) -> dict:
        self.assertEqual(resp["status"], "ok", json.dumps(resp.get("error"), indent=1))
        return resp["data"]

    def assertCode(self, resp: dict, code: str) -> dict:
        self.assertEqual(resp["status"], "error", json.dumps(resp, indent=1)[:1000])
        self.assertEqual(resp["error"]["code"], code, json.dumps(resp["error"], indent=1))
        return resp["error"]

    def calibrate(self, character: str = "RigA", **payload: Any) -> dict:
        payload.setdefault("save_to_user_dir", True)
        return self.assertOk(execute("calibrate_rig", payload, character_id=character))
