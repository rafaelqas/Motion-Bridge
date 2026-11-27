"""Arm reach records for grasp_object (schema 1.2), pure Python.

A grasp has two parts:

* the fingers: an ordinary pose ``HandClip`` (curls + thumb opposition found by the host solver so each
  finger touches the object's mesh), so it shares the timeline, conflicts, preview and validation;
* the arm: a *reach record* with a few rotation keys on the arm chain (start pose, grasp pose, hold,
  return). The host computes the grasp pose (it owns the meshes); this module turns records into
  F-curves, preview values and conflict checks.
"""

from __future__ import annotations

import math

import hashlib
import json
from typing import Any, Iterable, Sequence

from . import mathutil as mu
from .curves import TimeMap
from .hands import channels_to_quaternion, quaternion_to_channels
from .models import BoneChannelValues, FCurveSpec, KeySpec, bone_rotation_data_path, escape_identifier, rotation_channel_count

GRIPS = ("pinch",)


def is_layer(record: dict[str, Any]) -> bool:
    return record.get("arm_mode") == "layer"


def reach_hash(record: dict[str, Any]) -> str:
    keep = {k: record[k] for k in ("side", "object", "chain", "keys", "rotation_modes", "attach", "arm_mode")
            if k in record}
    blob = json.dumps(keep, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()


def reach_window(record: dict[str, Any]) -> tuple[float, float]:
    times = [k["seconds"] for k in record["keys"]]
    return min(times), max(times)


def held_before(existing: Sequence[dict[str, Any]], start: float) -> tuple[set[str], list[str]]:
    """Bones that earlier operations hold (a walk's root, pelvis and feet keep their last value) and that have
    finished by ``start``: an operation starting then continues from them (schema 1.17). Returns (bones, operation
    ids)."""
    bones: set[str] = set()
    ops: list[str] = []
    for r in existing:
        if r.get("hold_bones") and reach_window(r)[1] <= start + 1e-9:
            bones |= set(r["hold_bones"])
            ops.append(r["operation_id"])
    return bones, ops


def _bone_windows(record: dict[str, Any]) -> dict[str, tuple[float, float]]:
    """Per bone, when the record drives it. ``hold_bones`` (a walk's root and legs) keep their last value after the
    record ends: they are taken until the end of time."""
    w0, w1 = reach_window(record)
    holds = set(record.get("hold_bones") or ())
    return {b: (w0, math.inf if b in holds else w1) for b in record["chain"]}


def reach_conflicts(new: Sequence[dict[str, Any]], existing: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reaches that would fight: same side with overlapping windows, or a bone both drive at the same time.

    A held bone (a walk's) is taken until the end of time, except by an operation that starts once the holding one
    has finished: that one continues from the hold (schema 1.17: it is solved over it and records
    ``continues_from``)."""
    out = []
    for a in new:
        a0, a1 = reach_window(a)
        wa = _bone_windows(a)
        a_end = math.inf if a.get("hold_bones") else a1
        for b in existing:
            if b["operation_id"] == a["operation_id"]:
                continue
            b0, b1 = reach_window(b)
            wb = _bone_windows(b)
            after = a0 >= b1 - 1e-9  # the new one starts once the old one has finished: it continues from the hold
            if after:
                wb = {n: (w0, b1) for n, (w0, _w1) in wb.items()}
            b_end = math.inf if (b.get("hold_bones") and not after) else b1
            shared = sorted(n for n in set(wa) & set(wb)
                            if wa[n][0] < wb[n][1] - 1e-9 and wb[n][0] < wa[n][1] - 1e-9)
            # a hold (schema 1.20: no bones, only the object following the hand) runs alongside the arm's moves
            same_arm = b["side"] == a["side"] and bool(a["chain"]) and bool(b["chain"])
            if (same_arm and a0 < b_end - 1e-9 and b0 < a_end - 1e-9) or shared:
                item = {"operation_ids": [a["operation_id"], b["operation_id"]], "side": a["side"],
                        "windows_seconds": [[a0, a1], [b0, b1]]}
                if shared:
                    item["bones"] = shared
                out.append(item)
    return out


def _smooth(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * (3.0 - 2.0 * u)


def _key_quaternion(rec: dict[str, Any], bone: str, seconds: float) -> tuple[float, ...] | None:
    """The record's rotation of ``bone`` at a time (smoothstep slerp between keys); None before the first key."""
    keys = sorted(rec["keys"], key=lambda k: k["seconds"])
    if not keys or seconds <= keys[0]["seconds"] - 1e-9:
        return None
    mode = rec["rotation_modes"][bone]
    if seconds >= keys[-1]["seconds"]:
        return channels_to_quaternion(keys[-1]["bones"][bone], mode)
    k1 = next(i for i, k in enumerate(keys) if k["seconds"] > seconds)
    a, b = keys[k1 - 1], keys[k1]
    u = _smooth((seconds - a["seconds"]) / max(b["seconds"] - a["seconds"], 1e-9))
    qa = channels_to_quaternion(a["bones"][bone], mode)
    qb = mu.q_align_hemisphere(channels_to_quaternion(b["bones"][bone], mode), qa)
    return mu.q_slerp(qa, qb, u)


def _key_location(rec: dict[str, Any], bone: str, seconds: float) -> tuple[float, float, float] | None:
    keys = sorted(rec["keys"], key=lambda k: k["seconds"])
    if not keys or "locations" not in keys[0] or bone not in keys[0]["locations"] or seconds <= keys[0]["seconds"] - 1e-9:
        return None
    if seconds >= keys[-1]["seconds"]:
        return tuple(keys[-1]["locations"][bone])
    k1 = next(i for i, k in enumerate(keys) if k["seconds"] > seconds)
    a, b = keys[k1 - 1], keys[k1]
    u = _smooth((seconds - a["seconds"]) / max(b["seconds"] - a["seconds"], 1e-9))
    return tuple(x + (y - x) * u for x, y in zip(a["locations"][bone], b["locations"][bone]))


def location_bones(rec: dict[str, Any]) -> list[str]:
    keys = rec.get("keys") or []
    return sorted(keys[0].get("locations", {})) if keys else []


def reach_values_at(records: Iterable[dict[str, Any]], seconds: float,
                    base: dict[str, Sequence[float]] | None = None,
                    base_pose: dict[str, dict[str, Any]] | None = None) -> list[BoneChannelValues]:
    """Arm rotations at a time (smoothstep between keys, like the auto-clamped Bezier keys written).

    ``layer`` records need ``base``: the arm's own (animated) rotation of each chain bone at that time, in the
    bone's rotation mode. The value is ``base @ delta``; layer records without a base are skipped."""
    out: list[BoneChannelValues] = []
    for rec in records:
        layer = is_layer(rec)
        if layer and base is None:
            continue
        if layer and seconds < reach_window(rec)[0] - 1e-9:
            continue  # before the reach the delta is identity: the arm's own animation shows as it is
        for bone in rec["chain"]:
            mode = rec["rotation_modes"][bone]
            q = _key_quaternion(rec, bone, seconds)
            if q is None:
                continue
            reference = rec["keys"][0]["bones"][bone]
            if layer:
                if base is None or bone not in base:
                    continue
                reference = base[bone]
                q = mu.q_normalize(mu.q_mul(channels_to_quaternion(base[bone], mode), q))
            out.append(BoneChannelValues(bone, mode, tuple(quaternion_to_channels(q, mode, reference))))
        # translations of a layer (e.g. the pelvis of move_hips): location = base + base_rotation @ (scale * delta)
        for bone in location_bones(rec):
            d = _key_location(rec, bone, seconds)
            snap = (base_pose or {}).get(bone)
            if d is None or snap is None:
                continue
            mode = snap["rotation_mode"]
            rot = channels_to_quaternion(snapshot_values(snap), mode)
            scaled = tuple(float(c) * float(s) for c, s in zip(d, snap.get("scale", (1.0, 1.0, 1.0))))
            moved = mu.q_rotate(rot, scaled)
            out.append(BoneChannelValues(bone, "LOCATION", tuple(float(l) + m for l, m in zip(snap["location"], moved))))
    return out


def layer_delta(base: Sequence[float], target: Sequence[float], mode: str) -> list[float]:
    """Delta rotation (bone's mode) with ``base @ delta == target``; both in the bone's rotation mode."""
    qb, qt = channels_to_quaternion(base, mode), channels_to_quaternion(target, mode)
    delta = mu.q_normalize(mu.q_mul(mu.q_conj(mu.q_normalize(qb)), qt))
    if delta[0] < 0:
        delta = tuple(-c for c in delta)
    return list(quaternion_to_channels(delta, mode, None))


def identity_values(mode: str) -> list[float]:
    return list(quaternion_to_channels((1.0, 0.0, 0.0, 0.0), mode, None))


def reach_fcurves(records: Iterable[dict[str, Any]], timemap: TimeMap) -> list[FCurveSpec]:
    """One F-curve per arm rotation channel; Bezier keys with auto-clamped handles (flat at holds)."""
    curves: dict[tuple[str, int], FCurveSpec] = {}
    for rec in sorted(records, key=lambda r: reach_window(r)[0]):
        keys = sorted(rec["keys"], key=lambda k: k["seconds"])
        for bone in rec["chain"]:
            mode = rec["rotation_modes"][bone]
            path = bone_rotation_data_path(bone, mode)
            previous: Sequence[float] | None = None
            rows = []
            for key in keys:
                q = channels_to_quaternion(key["bones"][bone], mode)
                values = quaternion_to_channels(q, mode, previous)
                rows.append((timemap.frame(key["seconds"]), values))
                previous = values
            for index in range(rotation_channel_count(mode)):
                fc = curves.setdefault((path, index), FCurveSpec(path, index, bone))
                for frame, values in rows:
                    fc.keys = [k for k in fc.keys if abs(k.frame - frame) > 1e-6]
                    fc.keys.append(KeySpec(frame, float(values[index]), "BEZIER", "AUTO"))
                fc.keys.sort(key=lambda k: k.frame)
        for bone in location_bones(rec):
            path = f'pose.bones["{escape_identifier(bone)}"].location'
            for index in range(3):
                fc = curves.setdefault((path, index), FCurveSpec(path, index, bone))
                for key in keys:
                    frame = timemap.frame(key["seconds"])
                    fc.keys = [k for k in fc.keys if abs(k.frame - frame) > 1e-6]
                    fc.keys.append(KeySpec(frame, float(key["locations"][bone][index]), "BEZIER", "AUTO"))
                fc.keys.sort(key=lambda k: k.frame)
    return list(curves.values())


def reach_data_paths(records: Iterable[dict[str, Any]]) -> set[str]:
    """Rotation paths the ``keys`` records write in the MotionBridge Action (layer records write none)."""
    return {bone_rotation_data_path(b, r["rotation_modes"][b]) for r in records if not is_layer(r) for b in r["chain"]}


def chain_data_paths(records: Iterable[dict[str, Any]]) -> set[str]:
    return {bone_rotation_data_path(b, r["rotation_modes"][b]) for r in records for b in r["chain"]}


def snapshot_values(snapshot: dict[str, Any]) -> list[float]:
    """Rotation values of a backend pose snapshot entry, in its own rotation mode."""
    mode = snapshot["rotation_mode"]
    if mode == "QUATERNION":
        return [float(v) for v in snapshot["rotation_quaternion"]]
    if mode == "AXIS_ANGLE":
        return [float(v) for v in snapshot["rotation_axis_angle"]]
    return [float(v) for v in snapshot["rotation_euler"]]


__all__ = ["GRIPS", "is_layer", "reach_hash", "reach_window", "reach_conflicts", "held_before", "reach_values_at", "reach_fcurves",
           "reach_data_paths", "chain_data_paths", "layer_delta", "identity_values", "snapshot_values"]
