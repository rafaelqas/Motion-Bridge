"""Rig profile validation, migration and runtime view."""

from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass
from typing import Any

from . import mathutil as mu
from .anatomy import DEFAULT_RELAX
from .errors import MBError
from .models import FINGERS, SIDES
from .schema import validate_document
from .version import PROFILE_SCHEMA_VERSION

IDENTITY: mu.Quat = (1.0, 0.0, 0.0, 0.0)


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
class SpreadRuntime:
    joint_index: int
    axis: mu.Vec3
    sign: int
    lo: float
    hi: float

    def angle(self, spread: float) -> float:
        s = min(1.0, max(-1.0, spread))
        return s * self.hi if s >= 0.0 else -s * self.lo


@dataclass(frozen=True)
class OppositionRuntime:
    joint_index: int
    rotation: mu.Quat

    def at(self, amount: float) -> mu.Quat:
        o = min(1.0, max(0.0, amount))
        return mu.q_slerp(IDENTITY, self.rotation, o) if o > 0.0 else IDENTITY


@dataclass(frozen=True)
class RelaxRuntime:
    curl: dict[str, float]
    spread: dict[str, float]
    opposition: float


@dataclass(frozen=True)
class FingerRuntime:
    side: str
    finger: str
    joints: tuple[JointRuntime, ...]
    curl_response: str
    confidence: str
    calibrated: bool
    spread: SpreadRuntime | None = None
    opposition: OppositionRuntime | None = None

    @property
    def channel(self) -> str:
        return f"hand.{self.side}.{self.finger}.curl"


@dataclass(frozen=True)
class ProfileRuntime:
    profile_id: str
    character_id: str
    fingerprint: str
    fingers: dict[tuple[str, str], FingerRuntime]
    relax: dict[str, RelaxRuntime] | None = None
    contacts: dict[str, dict[str, Any]] | None = None

    def contact(self, side: str, name: str) -> dict[str, Any] | None:
        return (self.contacts or {}).get(side, {}).get(name)

    def finger(self, side: str, finger: str) -> FingerRuntime | None:
        return self.fingers.get((side, finger))

    def side_fingers(self, side: str) -> dict[str, FingerRuntime]:
        return {f: rt for (s, f), rt in self.fingers.items() if s == side}

    def sides(self) -> list[str]:
        return sorted({s for (s, _f) in self.fingers})

    def bones(self) -> list[str]:
        return [j.bone for rt in self.fingers.values() for j in rt.joints]

    def relax_for(self, side: str) -> RelaxRuntime:
        if self.relax and side in self.relax:
            return self.relax[side]
        return _relax_runtime(DEFAULT_RELAX)


def migrate_profile(profile: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Return a profile in the current schema plus a list of migration notes.

    1.0 -> 1.1 only bumps the version: spread/opposition/relax are optional and stay absent
    until ``calibrate_rig`` (mode ``extend_saved`` keeps the old calibration) adds them."""
    version = str(profile.get("schema_version", ""))
    major = version.split(".", 1)[0]
    if major != PROFILE_SCHEMA_VERSION.split(".", 1)[0]:
        raise MBError("UNSUPPORTED_VERSION", f"Profile schema {version!r} is not supported.",
                      {"received": version, "supported": PROFILE_SCHEMA_VERSION})
    migrated = copy.deepcopy(profile)
    notes: list[str] = []
    if version != PROFILE_SCHEMA_VERSION:
        migrated["schema_version"] = PROFILE_SCHEMA_VERSION
        notes.append(f"profile schema {version} read as {PROFILE_SCHEMA_VERSION}")
        if not has_hand_controls(migrated):
            notes.append("spread/thumb opposition are not calibrated yet: run calibrate_rig with mode 'extend_saved'")
    return migrated, notes


def has_hand_controls(profile: dict[str, Any]) -> bool:
    """True when every mapped finger has spread calibration (and the thumb has opposition)."""
    for side in profile.get("sides", {}).values():
        for name, finger in side.get("fingers", {}).items():
            if "spread" not in finger or (name == "thumb" and "opposition" not in finger):
                return False
    return bool(profile.get("sides"))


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
            where = f"{side_name}.{finger_name}"
            for key in ("flex_axes_local", "flex_signs", "flexion_limits_rad"):
                if len(finger[key]) != n:
                    problems.append(f"{where}.{key} has {len(finger[key])} entries for {n} joints")
            for key in ("weights", "reference_quaternions", "rotation_modes", "axis_deviation_deg"):
                if key in finger and len(finger[key]) != n:
                    problems.append(f"{where}.{key} has {len(finger[key])} entries for {n} joints")
            for i, axis in enumerate(finger["flex_axes_local"]):
                if mu.length(mu.v3(axis)) < 1e-6:
                    problems.append(f"{where} joint {i}: zero flex axis")
            for i, (lo, hi) in enumerate(finger["flexion_limits_rad"]):
                if not (math.isfinite(lo) and math.isfinite(hi)) or hi < lo:
                    problems.append(f"{where} joint {i}: invalid limits [{lo}, {hi}]")
            if len(set(finger["joints"])) != n:
                problems.append(f"{where}: duplicated joint bones")
            spread = finger.get("spread")
            if spread is not None:
                if spread["joint_index"] >= n:
                    problems.append(f"{where}.spread.joint_index {spread['joint_index']} is outside the {n} joints")
                if mu.length(mu.v3(spread["axis_local"])) < 1e-6:
                    problems.append(f"{where}: zero spread axis")
            opposition = finger.get("opposition")
            if opposition is not None:
                if finger_name != "thumb":
                    problems.append(f"{where}: opposition is only defined for the thumb")
                if opposition["joint_index"] >= n:
                    problems.append(f"{where}.opposition.joint_index is outside the {n} joints")
                if math.sqrt(sum(x * x for x in opposition["rotation_local"])) < 1e-6:
                    problems.append(f"{where}: zero opposition quaternion")
    if problems:
        raise MBError("INVALID_PARAMETER", f"Rig profile inconsistent: {problems[0]}.", {"problems": problems})
    return profile


def _relax_runtime(data: dict[str, Any]) -> RelaxRuntime:
    curl = dict(DEFAULT_RELAX["curl"])
    curl.update({k: float(v) for k, v in data.get("curl", {}).items()})
    spread = dict(DEFAULT_RELAX["spread"])
    spread.update({k: float(v) for k, v in data.get("spread", {}).items()})
    return RelaxRuntime(curl, spread, float(data.get("opposition", DEFAULT_RELAX["opposition"])))


def finger_runtime(side_name: str, finger_name: str, data: dict[str, Any]) -> FingerRuntime:
    """Runtime view of one finger entry of a profile (also used while a profile is being built)."""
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
    spread = None
    if data.get("spread"):
        s = data["spread"]
        spread = SpreadRuntime(int(s["joint_index"]), mu.normalize(mu.v3(s["axis_local"])),
                               1 if int(s["sign"]) >= 0 else -1,
                               float(s["limits_rad"][0]), float(s["limits_rad"][1]))
    opposition = None
    if data.get("opposition"):
        o = data["opposition"]
        opposition = OppositionRuntime(int(o["joint_index"]), mu.q_normalize(o["rotation_local"]))
    return FingerRuntime(
        side=side_name,
        finger=finger_name,
        joints=joints,
        curl_response=str(data.get("curl_response", "linear")),
        confidence=str(data.get("confidence", "low")),
        calibrated=bool(data.get("calibrated", False)),
        spread=spread,
        opposition=opposition,
    )


def runtime(profile: dict[str, Any]) -> ProfileRuntime:
    fingers: dict[tuple[str, str], FingerRuntime] = {}
    relax: dict[str, RelaxRuntime] = {}
    contacts: dict[str, dict[str, Any]] = {}
    for side_name in SIDES:
        side = profile["sides"].get(side_name)
        if not side:
            continue
        relax[side_name] = _relax_runtime(side.get("relax", {}))
        contacts[side_name] = copy.deepcopy(side.get("contacts", {}))
        for finger_name in FINGERS:
            data = side["fingers"].get(finger_name)
            if data:
                fingers[(side_name, finger_name)] = finger_runtime(side_name, finger_name, data)
    return ProfileRuntime(
        profile_id=str(profile["profile_id"]),
        character_id=str(profile["character_id"]),
        fingerprint=str(profile["rig_fingerprint"]),
        fingers=fingers,
        relax=relax,
        contacts=contacts,
    )


def dumps_profile(profile: dict[str, Any]) -> str:
    return json.dumps(profile, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def profile_summary(profile: dict[str, Any]) -> dict[str, Any]:
    sides: dict[str, Any] = {}
    for side_name, side in profile.get("sides", {}).items():
        sides[side_name] = {
            "hand_bone": side.get("hand_bone"),
            "fingers": {
                f: {"joints": d["joints"], "confidence": d["confidence"], "calibrated": d["calibrated"],
                    "controls": ["curl"] + [c for c in ("spread", "opposition") if c in d]}
                for f, d in side.get("fingers", {}).items()
            },
        }
    return {
        "profile_id": profile.get("profile_id"),
        "schema_version": profile.get("schema_version"),
        "rig_fingerprint": profile.get("rig_fingerprint"),
        "hand_controls": has_hand_controls(profile),
        "sides": sides,
    }
