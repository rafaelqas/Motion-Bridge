"""Rig profile persistence: embedded Text datablock + the extension's user data directory.

Profiles are JSON data parsed strictly and schema-validated by the engine; they are never
executed. Files are written only inside ``bpy.utils.extension_path_user(...)/profiles``
(never inside the installed extension directory), with sanitized names.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import bpy

from ..vendor_core.motionbridge_core.errors import MBError
from ..vendor_core.motionbridge_core.profiles import dumps_profile
from ..vendor_core.motionbridge_core.schema import parse_json_strict

TEXT_PREFIX = "MB_profile_"
MAX_PROFILE_BYTES = 512 * 1024
_SAFE = re.compile(r"[^A-Za-z0-9_.-]+")


def text_name(character_id: str) -> str:
    return f"{TEXT_PREFIX}{_SAFE.sub('_', character_id)[:40]}.json"


def user_profile_dir(package: str) -> Path | None:
    try:
        return Path(bpy.utils.extension_path_user(package, path="profiles", create=True))
    except Exception:  # noqa: BLE001 - not running as an installed extension (e.g. tests from source)
        return None


def _parse(text: str) -> dict[str, Any] | None:
    try:
        data = parse_json_strict(text, MAX_PROFILE_BYTES)
    except MBError:
        return None
    return data if isinstance(data, dict) else None


def find_profiles(character_id: str, package: str) -> list[tuple[dict[str, Any], str]]:
    same: list[tuple[dict[str, Any], str]] = []
    other: list[tuple[dict[str, Any], str]] = []
    for text in bpy.data.texts:
        if not text.name.startswith(TEXT_PREFIX):
            continue
        data = _parse(text.as_string())
        if data is None:
            continue
        if data.get("character_id") == character_id:
            same.append((data, "embedded"))
        else:
            other.append((data, "embedded_other"))  # may match after an object rename (fingerprint decides)
    folder = user_profile_dir(package)
    if folder is not None and folder.is_dir():
        for path in sorted(folder.glob("*.json")):
            try:
                if path.stat().st_size > MAX_PROFILE_BYTES:
                    continue
                data = _parse(path.read_text(encoding="utf-8"))
            except OSError:
                continue
            if data is not None and data.get("character_id") == character_id:
                same.append((data, "user_dir"))
    return same + other


def save_profile(character_id: str, profile: dict[str, Any], *, embed: bool, user_dir: bool, package: str) -> list[dict[str, Any]]:
    payload = dumps_profile(profile)
    artifacts: list[dict[str, Any]] = []
    if embed:
        name = text_name(character_id)
        text = bpy.data.texts.get(name) or bpy.data.texts.new(name)
        text.clear()
        text.write(payload)
        text.use_fake_user = True
        artifacts.append({"type": "text", "name": text.name, "owned": True})
    if user_dir:
        folder = user_profile_dir(package)
        if folder is None:
            raise MBError("FILE_ACCESS_DENIED", "The extension user data directory is unavailable; profile not saved to disk.",
                          {"action": "retry with save_to_user_dir=false (embedded copy only)"})
        target = folder / f"{profile['profile_id']}.json"
        if target.resolve().parent != folder.resolve():
            raise MBError("FILE_ACCESS_DENIED", "Refusing to write a profile outside the profile directory.",
                          {"profile_id": profile["profile_id"]})
        tmp = target.with_suffix(".json.tmp")
        try:
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, target)
        except OSError as exc:
            raise MBError("FILE_ACCESS_DENIED", f"Could not write profile file: {exc.strerror}.", {"path": str(target)}) from exc
        artifacts.append({"type": "profile_file", "name": str(target), "owned": True})
    return artifacts
