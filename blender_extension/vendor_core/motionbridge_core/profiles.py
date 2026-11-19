"""Rig profile validation, migration and runtime view."""

from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass
from typing import Any

from . import mathutil as mu
from .errors import MBError
from .models import FINGERS, SIDES
from .schema import validate_document
from .version import PROFILE_SCHEMA_VERSION


@dataclass(frozen=True)
class JointRuntime:
    bone: str
    axis: mu.Vec3
    sign: int
    lo: float
    hi: float
    weight: float
    reference: mu.Quat
    rotation_mode: str


@dataclass(frozen=True)
class FingerRuntime:
    side: str
    finger: str
    joints: tuple[JointRuntime, ...]
    curl_response: str
    confidence: str
    calibrated: bool

    @property
    def channel(self) -> str:
        return f"hand.{self.side}.{self.finger}.curl"


@dataclass(frozen=True)
class ProfileRuntime:
    profile_id: str
    character_id: str
    fingerprint: str
    fingers: dict[tuple[str, str], FingerRuntime]

    def finger(self, side: str, finger: str) -> FingerRuntime | None:
        return self.fingers.get((side, finger))

    def side_fingers(self, side: str) -> dict[str, FingerRuntime]:
        return {f: rt for (s, f), rt in self.fingers.items() if s == side}

    def sides(self) -> list[str]:
        return sorted({s for (s, _f) in self.fingers})

    def bones(self) -> list[str]:
        return [j.bone for rt in self.fingers.values() for j in rt.joints]


def migrate_profile(profile: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Return a profile in the current schema plus a list of migration notes."""
    version = str(profile.get("schema_version", ""))
    major = version.split(".", 1)[0]
    if major != PROFILE_SCHEMA_VERSION.split(".", 1)[0]:
        raise MBError("UNSUPPORTED_VERSION", f"Profile schema {version!r} is not supported.",
                      {"received": version, "supported": PROFILE_SCHEMA_VERSION})
    migrated = copy.deepcopy(profile)
    notes: list[str] = []
    if version != PROFILE_SCHEMA_VERSION:
        notes.append(f"profile schema {version} read by engine schema {PROFILE_SCHEMA_VERSION}")
    return migrated, notes


def validate_profile(profile: Any) -> dict[str, Any]:
    """Schema + semantic validation. Returns the (migrated) profile or raises MBError."""
    if not isinstance(profile, dict):
        raise MBError("INVALID_PARAMETER", "Rig profile must be a JSON object.", {"reason": "not_an_object"})
    profile, _notes = migrate_profile(profile)
    issues = validate_document("rig_profile", profile)
    if issues:
        raise MBError("INVALID_PARAMETER", f"Rig profile invalid: {issues[0].path} {issues[0].message}.",
                      {"issues": [i.to_dict() for i in issues[:25]], "issue_count": len(issues)})
    problems: list[str] = []
    for side_name, side in profile["sides"].items():
        for finger_name, finger in side["fingers"].items():
            n = len(finger["joints"])
            for key in ("flex_axes_local", "flex_signs", "flexion_limits_rad"):
                if len(finger[key]) != n:
                    problems.append(f"{side_name}.{finger_name}.{key} has {len(finger[key])} entries for {n} joints")
            for key in ("weights", "reference_quaternions", "rotation_modes", "axis_deviation_deg"):
                if key in finger and len(finger[key]) != n:
                    problems.append(f"{side_name}.{finger_name}.{key} has {len(finger[key])} entries for {n} joints")
            for i, axis in enumerate(finger["flex_axes_local"]):
                if mu.length(mu.v3(axis)) < 1e-6:
                    problems.append(f"{side_name}.{finger_name} joint {i}: zero flex axis")
            for i, (lo, hi) in enumerate(finger["flexion_limits_rad"]):
                if not (math.isfinite(lo) and math.isfinite(hi)) or hi < lo:
                    problems.append(f"{side_name}.{finger_name} joint {i}: invalid limits [{lo}, {hi}]")
            if len(set(finger["joints"])) != n:
                problems.append(f"{side_name}.{finger_name}: duplicated joint bones")
    if problems:
        raise MBError("INVALID_PARAMETER", f"Rig profile inconsistent: {problems[0]}.", {"problems": problems})
    return profile


def runtime(profile: dict[str, Any]) -> ProfileRuntime:
    fingers: dict[tuple[str, str], FingerRuntime] = {}
    for side_name in SIDES:
        side = profile["sides"].get(side_name)
        if not side:
            continue
        for finger_name in FINGERS:
            data = side["fingers"].get(finger_name)
            if not data:
                continue
            n = len(data["joints"])
            weights = data.get("weights", [1.0] * n)
            refs = data.get("reference_quaternions", [[1.0, 0.0, 0.0, 0.0]] * n)
            modes = data.get("rotation_modes", ["QUATERNION"] * n)
            joints = tuple(
                JointRuntime(
                    bone=data["joints"][i],
                    axis=mu.normalize(mu.v3(data["flex_axes_local"][i])),
                    sign=1 if int(data["flex_signs"][i]) >= 0 else -1,
                    lo=float(data["flexion_limits_rad"][i][0]),
                    hi=float(data["flexion_limits_rad"][i][1]),
                    weight=float(weights[i]),
                    reference=mu.q_normalize(refs[i]),
                    rotation_mode=str(modes[i]),
                )
                for i in range(n)
            )
            fingers[(side_name, finger_name)] = FingerRuntime(
                side=side_name,
                finger=finger_name,
                joints=joints,
                curl_response=str(data.get("curl_response", "linear")),
                confidence=str(data.get("confidence", "low")),
                calibrated=bool(data.get("calibrated", False)),
            )
    return ProfileRuntime(
        profile_id=str(profile["profile_id"]),
        character_id=str(profile["character_id"]),
        fingerprint=str(profile["rig_fingerprint"]),
        fingers=fingers,
    )


def dumps_profile(profile: dict[str, Any]) -> str:
    return json.dumps(profile, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def profile_summary(profile: dict[str, Any]) -> dict[str, Any]:
    sides: dict[str, Any] = {}
    for side_name, side in profile.get("sides", {}).items():
        sides[side_name] = {
            "hand_bone": side.get("hand_bone"),
            "fingers": {
                f: {"joints": d["joints"], "confidence": d["confidence"], "calibrated": d["calibrated"]}
                for f, d in side.get("fingers", {}).items()
            },
        }
    return {
        "profile_id": profile.get("profile_id"),
        "rig_fingerprint": profile.get("rig_fingerprint"),
        "sides": sides,
    }
