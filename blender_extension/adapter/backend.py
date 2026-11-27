"""``SceneBackend`` implementation over ``bpy`` (main thread only)."""

from __future__ import annotations

from typing import Any, Sequence

import bpy

from ..vendor_core.motionbridge_core.backend import SceneBackend
from ..vendor_core.motionbridge_core.curves import TimeMap
from ..vendor_core.motionbridge_core.models import BoneChannelValues, FCurveSpec, RigData
from . import animation_writer, compat, pose_writer, preview_state, rig_inspector, storage


class BlenderBackend(SceneBackend):
    def __init__(self, package: str) -> None:
        self.package = package

    # host
    def host_info(self) -> dict[str, Any]:
        return compat.host_info()

    def time_map(self) -> TimeMap:
        scene = bpy.context.scene
        return TimeMap(float(scene.render.fps), float(scene.render.fps_base), float(scene.frame_start))

    # characters
    def list_characters(self) -> list[dict[str, Any]]:
        return rig_inspector.list_characters()

    def read_rig(self, character_id: str) -> RigData:
        return rig_inspector.read_rig(character_id)

    def read_pose(self, character_id: str, bones: Sequence[str]) -> dict[str, dict[str, Any]]:
        return pose_writer.read_pose(character_id, bones)

    def posed_tail_positions(self, character_id: str, bones: Sequence[str]) -> dict[str, tuple[float, float, float]]:
        return pose_writer.posed_tail_positions(character_id, bones)

    # profiles
    def find_profiles(self, character_id: str) -> list[tuple[dict[str, Any], str]]:
        return storage.find_profiles(character_id, self.package)

    def save_profile(self, character_id: str, profile: dict[str, Any], *, embed: bool, user_dir: bool) -> list[dict[str, Any]]:
        return storage.save_profile(character_id, profile, embed=embed, user_dir=user_dir, package=self.package)

    # preview
    def apply_pose(self, character_id: str, values: Sequence[BoneChannelValues]) -> None:
        pose_writer.apply_pose(character_id, values)

    def restore_pose(self, character_id: str, snapshot: dict[str, dict[str, Any]]) -> None:
        pose_writer.restore_pose(character_id, snapshot)

    def set_live_evaluator(self, character_id: str, evaluator) -> None:
        preview_state.set_live(character_id, evaluator)

    # owned animation
    def read_owned_state(self, character_id: str) -> dict[str, Any] | None:
        return animation_writer.read_state(character_id)

    def read_owned_fcurves(self, character_id: str) -> list[FCurveSpec]:
        return animation_writer.read_owned_fcurves(character_id)

    def find_foreign_channels(self, character_id: str, data_paths: set[str]) -> list[dict[str, Any]]:
        return animation_writer.find_foreign_channels(character_id, data_paths)

    def write_owned_animation(self, character_id, fcurves, state, placement) -> list[dict[str, Any]]:
        return animation_writer.write_owned_animation(character_id, fcurves, state, placement)

    def store_owned_state(self, character_id: str, state: dict[str, Any]) -> None:
        animation_writer.store_state(character_id, state)

    def clear_owned_animation(self, character_id: str) -> list[dict[str, Any]]:
        return animation_writer.clear_owned_animation(character_id)

    def sample_owned(self, character_id: str, bones: Sequence[str], frames: Sequence[float]) -> dict[str, list[tuple[float, ...]]]:
        return animation_writer.sample_owned(character_id, bones, frames)

    # grasp (schema 1.2)
    def solve_grasp(self, request: dict[str, Any]) -> dict[str, Any]:
        from . import grasp_solver

        return grasp_solver.solve(request)

    # finger contact (schema 1.20)
    def solve_close_fingers(self, request: dict[str, Any]) -> dict[str, Any]:
        from . import finger_contact

        return finger_contact.close(request)

    def check_hold(self, request: dict[str, Any]) -> dict[str, Any]:
        from . import finger_contact

        return finger_contact.check_hold(request)

    def read_pose_at(self, character_id: str, bones: Sequence[str], seconds: float) -> dict[str, dict[str, Any]]:
        scene = bpy.context.scene
        saved = scene.frame_current
        frame = scene.frame_start + seconds * scene.render.fps / scene.render.fps_base
        try:
            scene.frame_set(int(frame // 1), subframe=frame - frame // 1)
            return pose_writer.read_pose(character_id, bones)
        finally:
            scene.frame_set(saved)

    def apply_attachments(self, character_id: str, attachments: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        from . import attach

        return attach.apply_attachments(character_id, attachments)

    def apply_reach_layers(self, character_id: str, records, fcurves) -> list[dict[str, Any]]:
        from . import reach_layer

        return reach_layer.apply_reach_layers(character_id, records, fcurves)

    def solve_look(self, request: dict[str, Any]) -> dict[str, Any]:
        from . import look_solver

        return look_solver.solve(request)

    def solve_arm_aim(self, request: dict[str, Any]) -> dict[str, Any]:
        from . import aim_solver

        return aim_solver.solve(request)

    def solve_arm_pose(self, request: dict[str, Any]) -> dict[str, Any]:
        from . import arm_solver

        return arm_solver.solve(request)

    def solve_hips(self, request: dict[str, Any]) -> dict[str, Any]:
        from . import hips_solver

        return hips_solver.solve(request)

    def solve_walk(self, request: dict[str, Any]) -> dict[str, Any]:
        from . import walk_solver

        return walk_solver.solve(request)

    def solve_rotations(self, request: dict[str, Any]) -> dict[str, Any]:
        from . import body_solver

        return body_solver.solve_rotations(request)

    def solve_joints(self, request: dict[str, Any]) -> dict[str, Any]:
        from . import joint_solver

        return joint_solver.solve(request)

    def read_joints(self, request: dict[str, Any]) -> dict[str, Any]:
        from . import joint_solver

        return joint_solver.read(request)

    def detect_contacts(self, request: dict[str, Any]) -> dict[str, Any]:
        from . import repair_solver

        return repair_solver.detect_contacts(request)

    def smooth_pops(self, request: dict[str, Any]) -> dict[str, Any]:
        from . import repair_solver

        return repair_solver.smooth_pops(request)

    def solve_wave(self, request: dict[str, Any]) -> dict[str, Any]:
        from . import body_solver

        return body_solver.solve_wave(request)

    def sample_layered(self, character_id: str, bones: Sequence[str], frames: Sequence[float]):
        from . import reach_layer

        return reach_layer.sample_layered(character_id, bones, frames)
