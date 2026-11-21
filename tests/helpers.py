"""Shared test helpers: import paths, synthetic rigs and an in-memory scene backend.

Runs outside Blender (no bpy). The fake backend mirrors the Blender adapter's contract so
contract tests exercise the real engine end to end.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT / "core", ROOT / "tests" / "fixtures"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from motionbridge_core import mathutil as mu  # noqa: E402
from motionbridge_core.backend import SceneBackend  # noqa: E402
from motionbridge_core.curves import TimeMap, cubic_bezier, ease_in_out_cubic  # noqa: E402
from motionbridge_core.errors import MBError  # noqa: E402
from motionbridge_core.hands import channels_to_quaternion  # noqa: E402
from motionbridge_core.models import BoneChannelValues, BoneInfo, FCurveSpec, KeySpec, RigData, rotation_property  # noqa: E402

import rig_specs  # noqa: E402


def rig_from_spec(character_id: str, spec: list[dict[str, Any]]) -> RigData:
    children: dict[str, list[str]] = {}
    for b in spec:
        if b["parent"]:
            children.setdefault(b["parent"], []).append(b["name"])
    by_name = {b["name"]: b for b in spec}
    order: list[str] = []

    def walk(name: str) -> None:
        order.append(name)
        for kid in sorted(children.get(name, [])):
            walk(kid)

    for root in sorted(b["name"] for b in spec if not b["parent"]):
        walk(root)
    bones = []
    for name in order:
        b = by_name[name]
        head, tail = b["head"], b["tail"]
        length = mu.length(mu.sub(tuple(tail), tuple(head)))
        bones.append(BoneInfo(
            name=name, parent=b["parent"], children=tuple(sorted(children.get(name, []))),
            head=tuple(float(v) for v in head), tail=tuple(float(v) for v in tail), length=length,
            matrix_local=tuple(tuple(row) for row in rig_specs.bone_rest_matrix(head, tail, b["roll"])),
            rotation_mode=b["rotation_mode"], use_deform=b["deform"], use_connect=b["connect"],
        ))
    return RigData(character_id=character_id, bones=tuple(bones))


def fixture_rig(which: str = "a") -> RigData:
    if which == "a":
        return rig_from_spec("RigA", rig_specs.fixture_a())
    return rig_from_spec("RigB", rig_specs.fixture_b())


# -- F-curve evaluation (subset of Blender semantics used by MotionBridge keys) -------------

def _bezier_segment(k0: KeySpec, k1: KeySpec, frame: float) -> float:
    hr = k0.handle_right or (k0.frame + (k1.frame - k0.frame) / 3.0, k0.value)
    hl = k1.handle_left or (k0.frame + 2.0 * (k1.frame - k0.frame) / 3.0, k1.value)
    span = k1.frame - k0.frame
    x1 = (hr[0] - k0.frame) / span
    x2 = (hl[0] - k0.frame) / span
    dv = k1.value - k0.value
    if abs(dv) < 1e-15:
        return k0.value
    y1 = (hr[1] - k0.value) / dv
    y2 = (hl[1] - k0.value) / dv
    return k0.value + dv * cubic_bezier((frame - k0.frame) / span, x1, y1, x2, y2)


def evaluate_keys(keys: Sequence[KeySpec], frame: float) -> float:
    ks = sorted(keys, key=lambda k: k.frame)
    if frame <= ks[0].frame:
        return ks[0].value
    if frame >= ks[-1].frame:
        return ks[-1].value
    for k0, k1 in zip(ks, ks[1:]):
        if k0.frame <= frame <= k1.frame:
            if k1.frame == k0.frame:
                return k1.value
            u = (frame - k0.frame) / (k1.frame - k0.frame)
            if k0.interpolation == "CONSTANT":
                return k0.value
            if k0.interpolation == "LINEAR":
                return k0.value + (k1.value - k0.value) * u
            if k0.interpolation == "CUBIC" and k0.easing == "EASE_IN_OUT":
                return k0.value + (k1.value - k0.value) * ease_in_out_cubic(u)
            if k0.interpolation == "BEZIER":
                return _bezier_segment(k0, k1, frame)
            raise NotImplementedError(f"interpolation {k0.interpolation}/{k0.easing}")
    return ks[-1].value


# -- forward kinematics for geometric assertions --------------------------------------------

def _mat4(rot: mu.Mat3, trans: mu.Vec3) -> list[list[float]]:
    return [[rot[0][0], rot[0][1], rot[0][2], trans[0]], [rot[1][0], rot[1][1], rot[1][2], trans[1]],
            [rot[2][0], rot[2][1], rot[2][2], trans[2]], [0.0, 0.0, 0.0, 1.0]]


def _mul4(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def _inv_rigid(m: list[list[float]]) -> list[list[float]]:
    rt = [[m[c][r] for c in range(3)] for r in range(3)]
    t = [m[0][3], m[1][3], m[2][3]]
    nt = [-(rt[r][0] * t[0] + rt[r][1] * t[1] + rt[r][2] * t[2]) for r in range(3)]
    return [[rt[0][0], rt[0][1], rt[0][2], nt[0]], [rt[1][0], rt[1][1], rt[1][2], nt[1]],
            [rt[2][0], rt[2][1], rt[2][2], nt[2]], [0.0, 0.0, 0.0, 1.0]]


def posed_tails(rig: RigData, rotations: dict[str, mu.Quat]) -> dict[str, mu.Vec3]:
    pose: dict[str, list[list[float]]] = {}
    out: dict[str, mu.Vec3] = {}
    for bone in rig.bones:
        rest = [list(row) for row in bone.matrix_local]
        basis = _mat4(mu.q_to_mat3(rotations.get(bone.name, mu.IDENTITY_QUAT)), (0.0, 0.0, 0.0))
        if bone.parent:
            parent_rest = [list(r) for r in rig.bone(bone.parent).matrix_local]  # type: ignore[union-attr]
            local = _mul4(_inv_rigid(parent_rest), rest)
            mat = _mul4(_mul4(pose[bone.parent], local), basis)
        else:
            mat = _mul4(rest, basis)
        pose[bone.name] = mat
        tip = (mat[0][1] * bone.length + mat[0][3], mat[1][1] * bone.length + mat[1][3], mat[2][1] * bone.length + mat[2][3])
        out[bone.name] = tip
    return out


class FakeBackend(SceneBackend):
    """In-memory stand-in for the Blender adapter."""

    def __init__(self, rigs: Sequence[RigData] = (), time_map: TimeMap | None = None) -> None:
        self.rigs = {r.character_id: r for r in rigs}
        self.pose: dict[str, dict[str, dict[str, Any]]] = {}
        for rig in rigs:
            self.pose[rig.character_id] = {b.name: self._rest_channels(b.rotation_mode) for b in rig.bones}
        self.embedded: dict[str, dict[str, Any]] = {}
        self.user_dir: dict[str, dict[str, Any]] = {}
        self.owned: dict[str, dict[str, Any]] = {}
        self.foreign: dict[str, list[dict[str, Any]]] = {}
        self.evaluators: dict[str, Any] = {}
        self._time_map = time_map or TimeMap(24.0, 1.0, 1.0)
        self.writes = 0
        self.backups: list[tuple[str, dict[str, Any]]] = []

    @staticmethod
    def _rest_channels(mode: str) -> dict[str, Any]:
        return {"rotation_mode": mode, "rotation_quaternion": [1.0, 0.0, 0.0, 0.0], "rotation_euler": [0.0, 0.0, 0.0],
                "rotation_axis_angle": [0.0, 0.0, 1.0, 0.0], "location": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0]}

    # host
    def host_info(self) -> dict[str, Any]:
        return {"host": "fake", "host_version": "0.0", "platform": "test"}

    def time_map(self) -> TimeMap:
        return self._time_map

    # characters
    def list_characters(self) -> list[dict[str, Any]]:
        return [{"character_id": cid, "selected": True, "bone_count": len(r.bones), "editable": True}
                for cid, r in sorted(self.rigs.items())]

    def read_rig(self, character_id: str) -> RigData:
        if character_id not in self.rigs:
            raise MBError("CHARACTER_NOT_FOUND", f"No armature named {character_id!r}.", {"character_id": character_id})
        return self.rigs[character_id]

    def read_pose(self, character_id: str, bones: Sequence[str]) -> dict[str, dict[str, Any]]:
        pose = self.pose[character_id]
        return {b: copy.deepcopy(pose[b]) for b in bones if b in pose}

    def current_rotations(self, character_id: str) -> dict[str, mu.Quat]:
        out = {}
        for bone, ch in self.pose[character_id].items():
            mode = ch["rotation_mode"]
            out[bone] = channels_to_quaternion(ch[rotation_property(mode)], mode)
        return out

    def posed_tail_positions(self, character_id: str, bones: Sequence[str]) -> dict[str, tuple[float, float, float]]:
        tails = posed_tails(self.rigs[character_id], self.current_rotations(character_id))
        return {b: tails[b] for b in bones}

    # profiles
    def find_profiles(self, character_id: str) -> list[tuple[dict[str, Any], str]]:
        out = []
        if character_id in self.embedded:
            out.append((copy.deepcopy(self.embedded[character_id]), "embedded"))
        for profile in self.user_dir.values():
            if profile.get("character_id") == character_id:
                out.append((copy.deepcopy(profile), "user_dir"))
        return out

    def save_profile(self, character_id: str, profile: dict[str, Any], *, embed: bool, user_dir: bool) -> list[dict[str, Any]]:
        arts = []
        if embed:
            old = self.embedded.get(character_id)
            if old is not None and old.get("schema_version") != profile.get("schema_version"):
                self.backups.append(("embedded", copy.deepcopy(old)))
                arts.append({"type": "backup", "name": f"MB_backup_profile_{character_id}.v{old['schema_version']}.json",
                             "owned": True})
            self.embedded[character_id] = copy.deepcopy(profile)
            arts.append({"type": "text", "name": f"MB_profile_{character_id}.json", "owned": True})
        if user_dir:
            old = self.user_dir.get(profile["rig_fingerprint"])
            if old is not None and old.get("schema_version") != profile.get("schema_version"):
                self.backups.append(("user_dir", copy.deepcopy(old)))
                arts.append({"type": "backup", "name": f"{old['profile_id']}.v{old['schema_version']}.json.bak", "owned": True})
            self.user_dir[profile["rig_fingerprint"]] = copy.deepcopy(profile)
            arts.append({"type": "profile_file", "name": f"{profile['profile_id']}.json", "owned": True})
        return arts

    # preview
    def apply_pose(self, character_id: str, values: Sequence[BoneChannelValues]) -> None:
        for v in values:
            ch = self.pose[character_id][v.bone]
            ch[v.property_name] = list(v.values)

    def restore_pose(self, character_id: str, snapshot: dict[str, dict[str, Any]]) -> None:
        for bone, ch in snapshot.items():
            self.pose[character_id][bone] = copy.deepcopy(ch)

    def set_live_evaluator(self, character_id: str, evaluator) -> None:
        if evaluator is None:
            self.evaluators.pop(character_id, None)
        else:
            self.evaluators[character_id] = evaluator

    def frame_set(self, frame: float) -> None:
        for cid, evaluator in list(self.evaluators.items()):
            self.apply_pose(cid, evaluator(frame))

    # owned animation
    def read_owned_state(self, character_id: str) -> dict[str, Any] | None:
        entry = self.owned.get(character_id)
        return copy.deepcopy(entry["state"]) if entry else None

    def read_owned_fcurves(self, character_id: str) -> list[FCurveSpec]:
        entry = self.owned.get(character_id)
        if not entry:
            return []
        return [copy.deepcopy(entry["fcurves"][f"{p}[{i}]"]) for p, i in entry["state"].get("owned_channels", [])
                if f"{p}[{i}]" in entry["fcurves"]]

    def find_foreign_channels(self, character_id: str, data_paths: set[str]) -> list[dict[str, Any]]:
        return [f for f in self.foreign.get(character_id, []) if f["data_path"] in data_paths]

    def write_owned_animation(self, character_id, fcurves, state, placement) -> list[dict[str, Any]]:
        self.writes += 1
        resolved = "active_action" if placement in ("auto", "active_action") else "nla"
        self.owned[character_id] = {"state": copy.deepcopy(state), "fcurves": {fc.channel_key: copy.deepcopy(fc) for fc in fcurves},
                                    "placement": resolved}
        return [{"type": "action", "name": f"MB_{character_id}", "owned": True, "placement": resolved}]

    def store_owned_state(self, character_id: str, state: dict[str, Any]) -> None:
        self.owned[character_id]["state"] = copy.deepcopy(state)

    def clear_owned_animation(self, character_id: str) -> list[dict[str, Any]]:
        if self.owned.pop(character_id, None) is None:
            return []
        self.writes += 1
        return [{"type": "action", "name": f"MB_{character_id}", "owned": True, "removed": True}]

    def sample_owned(self, character_id: str, bones: Sequence[str], frames: Sequence[float]) -> dict[str, list[tuple[float, ...]]]:
        entry = self.owned[character_id]
        by_group: dict[str, list[FCurveSpec]] = {}
        for fc in entry["fcurves"].values():
            by_group.setdefault(fc.group, []).append(fc)
        out = {}
        for bone in bones:
            curves = sorted(by_group.get(bone, []), key=lambda f: f.index)
            if not curves:
                continue
            out[bone] = [tuple(evaluate_keys(fc.keys, f) for fc in curves) for f in frames]
        return out


def calibrated_engine(which: str = "a"):
    """Engine + fake backend with a saved, confirmed profile for the fixture rig."""
    from motionbridge_core import Engine, new_command

    rig = fixture_rig(which)
    backend = FakeBackend([rig])
    engine = Engine(backend)
    resp = engine.execute(new_command("calibrate_rig", {}, character_id=rig.character_id))
    assert resp["status"] == "ok", json.dumps(resp, indent=1)[:2000]
    return engine, backend, rig


def rig_from_names(spec):
    from motionbridge_core.models import BoneInfo, RigData

    """spec: [(name, parent, head_xyz)] -> RigData with simple rest bones."""
    children = {}
    for name, parent, _h in spec:
        children.setdefault(parent, []).append(name)
    bones = []
    for name, parent, head in spec:
        tail = (head[0], head[1], head[2] + 0.1)
        bones.append(BoneInfo(name, parent, tuple(children.get(name, [])), head, tail, 0.1,
                              ((1, 0, 0, head[0]), (0, 1, 0, head[1]), (0, 0, 1, head[2]), (0, 0, 0, 1))))
    return RigData("R", tuple(bones))
