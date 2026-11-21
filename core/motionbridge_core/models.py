"""Neutral data structures exchanged between the engine and a scene backend (no ``bpy``)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

from .mathutil import Mat3, Vec3, mat3_col, mat3_from_mat4, normalize, v3

FINGERS = ("thumb", "index", "middle", "ring", "pinky")
LONG_FINGERS = ("index", "middle", "ring", "pinky")
SIDES = ("left", "right")
ROTATION_MODES = ("QUATERNION", "XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX", "AXIS_ANGLE")


def escape_identifier(name: str) -> str:
    """Escape a name for use inside a Blender data path string (like ``bpy.utils.escape_identifier``)."""
    return name.replace("\\", "\\\\").replace('"', '\\"')


def rotation_property(rotation_mode: str) -> str:
    if rotation_mode == "LOCATION":  # a translation value of a layer (move_hips' pelvis), see grasp.reach_values_at
        return "location"
    if rotation_mode == "QUATERNION":
        return "rotation_quaternion"
    if rotation_mode == "AXIS_ANGLE":
        return "rotation_axis_angle"
    return "rotation_euler"


def rotation_channel_count(rotation_mode: str) -> int:
    return 3 if rotation_property(rotation_mode) == "rotation_euler" else 4


def bone_rotation_data_path(bone: str, rotation_mode: str) -> str:
    return f'pose.bones["{escape_identifier(bone)}"].{rotation_property(rotation_mode)}'


@dataclass(frozen=True)
class BoneInfo:
    """Rest-pose description of one bone, in armature space."""

    name: str
    parent: str | None
    children: tuple[str, ...]
    head: Vec3
    tail: Vec3
    length: float
    matrix_local: tuple[tuple[float, ...], ...]
    rotation_mode: str = "QUATERNION"
    use_deform: bool = True
    use_connect: bool = False
    constraints: tuple[str, ...] = ()
    lock_rotation: tuple[bool, bool, bool] = (False, False, False)
    lock_rotation_w: bool = False
    custom_shape: bool = False
    """The pose bone draws a custom shape: an animator control in most rigs (Rigify, Auto-Rig Pro...)."""
    driven: tuple[str, ...] = ()
    """Pose properties of this bone driven by drivers (e.g. 'rotation_euler'); keys there are overridden."""
    visible: bool = True
    """Not hidden and in at least one visible bone collection."""

    @property
    def rest_rotation(self) -> Mat3:
        return mat3_from_mat4(self.matrix_local)

    def axis(self, index: int) -> Vec3:
        return normalize(mat3_col(self.rest_rotation, index))

    @property
    def direction(self) -> Vec3:
        """Unit vector head -> tail (equal to the local Y axis in Blender)."""
        return self.axis(1)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "parent": self.parent,
            "children": list(self.children),
            "head": list(self.head),
            "tail": list(self.tail),
            "length": self.length,
            "matrix_local": [list(row) for row in self.matrix_local],
            "rotation_mode": self.rotation_mode,
            "use_deform": self.use_deform,
            "use_connect": self.use_connect,
            "constraints": list(self.constraints),
            "lock_rotation": list(self.lock_rotation),
            "lock_rotation_w": self.lock_rotation_w,
            "custom_shape": self.custom_shape,
            "driven": list(self.driven),
            "visible": self.visible,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BoneInfo":
        return cls(
            name=str(data["name"]),
            parent=data.get("parent"),
            children=tuple(data.get("children", ())),
            head=v3(data["head"]),
            tail=v3(data["tail"]),
            length=float(data["length"]),
            matrix_local=tuple(tuple(float(x) for x in row) for row in data["matrix_local"]),
            rotation_mode=str(data.get("rotation_mode", "QUATERNION")),
            use_deform=bool(data.get("use_deform", True)),
            use_connect=bool(data.get("use_connect", False)),
            constraints=tuple(data.get("constraints", ())),
            lock_rotation=tuple(bool(x) for x in data.get("lock_rotation", (False, False, False))),  # type: ignore[arg-type]
            lock_rotation_w=bool(data.get("lock_rotation_w", False)),
            custom_shape=bool(data.get("custom_shape", False)),
            driven=tuple(data.get("driven", ())),
            visible=bool(data.get("visible", True)),
        )


@dataclass(frozen=True)
class RigData:
    """Everything the engine needs to know about an armature, read without modifying the scene."""

    character_id: str
    bones: tuple[BoneInfo, ...]
    object_scale: Vec3 = (1.0, 1.0, 1.0)
    unit_scale: float = 1.0
    editable: bool = True
    _index: dict[str, BoneInfo] = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        self._index.update({bone.name: bone for bone in self.bones})

    def bone(self, name: str) -> BoneInfo | None:
        return self._index.get(name)

    def has_bone(self, name: str) -> bool:
        return name in self._index

    def ancestors(self, name: str) -> list[str]:
        chain: list[str] = []
        bone = self._index.get(name)
        guard = 0
        while bone is not None and bone.parent is not None and guard < 10000:
            chain.append(bone.parent)
            bone = self._index.get(bone.parent)
            guard += 1
        return chain

    def depth(self, name: str) -> int:
        return len(self.ancestors(name))

    def to_dict(self) -> dict[str, Any]:
        return {
            "character_id": self.character_id,
            "object_scale": list(self.object_scale),
            "unit_scale": self.unit_scale,
            "editable": self.editable,
            "bones": [bone.to_dict() for bone in self.bones],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RigData":
        return cls(
            character_id=str(data["character_id"]),
            bones=tuple(BoneInfo.from_dict(b) for b in data["bones"]),
            object_scale=v3(data.get("object_scale", (1.0, 1.0, 1.0))),
            unit_scale=float(data.get("unit_scale", 1.0)),
            editable=bool(data.get("editable", True)),
        )


@dataclass(frozen=True)
class BoneChannelValues:
    """Rotation values for one pose bone, expressed in that bone's own rotation mode."""

    bone: str
    rotation_mode: str
    values: tuple[float, ...]

    @property
    def property_name(self) -> str:
        return rotation_property(self.rotation_mode)


@dataclass
class KeySpec:
    """One keyframe. ``handle_left``/``handle_right`` are absolute (frame, value) FREE handles."""

    frame: float
    value: float
    interpolation: str = "LINEAR"
    easing: str = "AUTO"
    handle_left: tuple[float, float] | None = None
    handle_right: tuple[float, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "frame": self.frame,
            "value": self.value,
            "interpolation": self.interpolation,
            "easing": self.easing,
        }
        if self.handle_left is not None:
            out["handle_left"] = list(self.handle_left)
        if self.handle_right is not None:
            out["handle_right"] = list(self.handle_right)
        return out


@dataclass
class FCurveSpec:
    data_path: str
    index: int
    group: str
    keys: list[KeySpec] = field(default_factory=list)

    @property
    def channel_key(self) -> str:
        return f"{self.data_path}[{self.index}]"


@dataclass
class BakeData:
    character_id: str
    fcurves: list[FCurveSpec]
    frame_range: tuple[float, float]
    keying: str
    bones: tuple[str, ...]

    def data_paths(self) -> set[str]:
        return {fc.data_path for fc in self.fcurves}


def unique(seq: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in seq:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out
