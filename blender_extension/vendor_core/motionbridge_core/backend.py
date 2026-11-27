"""Abstract scene backend: the only door between the engine and a host application.

The Blender adapter implements it with ``bpy`` (main thread only); contract tests use an
in-memory fake. The engine never imports ``bpy`` and never holds host objects.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Callable, Sequence

from .curves import TimeMap
from .errors import MBError
from .models import BoneChannelValues, FCurveSpec, RigData

PoseSnapshot = dict[str, dict[str, Any]]
"""bone name -> {"rotation_mode": str, "rotation_quaternion": [...], "rotation_euler": [...],
"rotation_axis_angle": [...], "location": [...], "scale": [...]}"""

LiveEvaluator = Callable[[float], Sequence[BoneChannelValues]]


class SceneBackend(ABC):
    # -- host ---------------------------------------------------------------
    @abstractmethod
    def host_info(self) -> dict[str, Any]:
        """``{"host": ..., "host_version": ..., "platform": ...}``."""

    @abstractmethod
    def time_map(self) -> TimeMap:
        """Current scene frame rate and the frame that corresponds to t = 0 s."""

    # -- characters -----------------------------------------------------------
    @abstractmethod
    def list_characters(self) -> list[dict[str, Any]]:
        """Armatures available in the current scene (read-only)."""

    @abstractmethod
    def read_rig(self, character_id: str) -> RigData:
        """Rest data of an armature. Raises ``MBError(CHARACTER_NOT_FOUND)``."""

    @abstractmethod
    def read_pose(self, character_id: str, bones: Sequence[str]) -> PoseSnapshot:
        """Current pose channels of the given bones."""

    @abstractmethod
    def posed_tail_positions(self, character_id: str, bones: Sequence[str]) -> dict[str, tuple[float, float, float]]:
        """Bone tail positions in armature space for the current (possibly previewed) pose."""

    # -- profiles -------------------------------------------------------------
    @abstractmethod
    def find_profiles(self, character_id: str) -> list[tuple[dict[str, Any], str]]:
        """Candidate profiles (embedded copies first, then the user data directory)."""

    @abstractmethod
    def save_profile(self, character_id: str, profile: dict[str, Any], *, embed: bool, user_dir: bool) -> list[dict[str, Any]]:
        """Persist a validated profile; returns artifact descriptors."""

    # -- preview ----------------------------------------------------------------
    @abstractmethod
    def apply_pose(self, character_id: str, values: Sequence[BoneChannelValues]) -> None:
        """Write rotation values to pose bones (temporary preview state)."""

    @abstractmethod
    def restore_pose(self, character_id: str, snapshot: PoseSnapshot) -> None:
        """Restore pose channels exactly as captured by :meth:`read_pose`."""

    @abstractmethod
    def set_live_evaluator(self, character_id: str, evaluator: LiveEvaluator | None) -> None:
        """Install (or remove) a per-frame preview evaluator for a character."""

    # -- owned animation --------------------------------------------------------
    @abstractmethod
    def read_owned_state(self, character_id: str) -> dict[str, Any] | None:
        """MotionBridge-owned timeline state stored with the owned Action, if any."""

    @abstractmethod
    def read_owned_fcurves(self, character_id: str) -> list[FCurveSpec]:
        """Read back the owned F-curves listed in the state (for digests/modification checks)."""

    @abstractmethod
    def find_foreign_channels(self, character_id: str, data_paths: set[str]) -> list[dict[str, Any]]:
        """Animation not owned by MotionBridge that drives any of ``data_paths``."""

    @abstractmethod
    def write_owned_animation(
        self, character_id: str, fcurves: Sequence[FCurveSpec], state: dict[str, Any], placement: str
    ) -> list[dict[str, Any]]:
        """Create/update the owned Action (only owned channels are touched); returns artifacts."""

    @abstractmethod
    def store_owned_state(self, character_id: str, state: dict[str, Any]) -> None:
        """Persist the state JSON on the owned Action."""

    @abstractmethod
    def clear_owned_animation(self, character_id: str) -> list[dict[str, Any]]:
        """Remove owned channels (and the owned Action if nothing else remains)."""

    @abstractmethod
    def sample_owned(self, character_id: str, bones: Sequence[str], frames: Sequence[float]) -> dict[str, list[tuple[float, ...]]]:
        """Evaluate the owned F-curves of ``bones`` at ``frames`` (rotation-mode values)."""

    # -- grasp (schema 1.2; optional: hosts without meshes raise SOLVER_FAILED) ----------------
    def solve_grasp(self, request: dict[str, Any]) -> dict[str, Any]:
        """Find an arm pose and finger controls so ``request['object']`` sits in the hand.

        ``request`` keys: character_id, side, object, seconds, grip, hand_bone, fingers ({finger: [bones]}),
        contacts (profile contact fits), finger_pose (callable ``(curls, opposition) -> {bone: values}`` in each
        bone's rotation mode). Returns ``{"arm": {bone: {"rotation_mode", "values"}}, "chain": [upper, lower, hand],
        "fingers": {"curls": {...}, "opposition": float}, "report": {...}}`` or raises ``MBError``.
        """
        raise MBError("SOLVER_FAILED", "This host cannot solve grasps (no mesh access).", {"reason": "host_unsupported"})

    # -- finger contact (schema 1.20; optional) ------------------------------------------------------------------
    def solve_close_fingers(self, request: dict[str, Any]) -> dict[str, Any]:
        """Close each finger of ``request['targets']`` from open until it touches ``request['object']`` at
        ``request['seconds']`` (the hand where the animation has it). Same request keys as solve_grasp plus targets
        ({finger: {max_curl}}), thumb_opposition (or None: the host picks), palm_normal. Returns ``{"curls": {...},
        "opposition": float, "report": {...}}``."""
        raise MBError("SOLVER_FAILED", "This host cannot measure finger contacts (no mesh access).",
                      {"reason": "host_unsupported"})

    def check_hold(self, request: dict[str, Any]) -> dict[str, Any]:
        """Which parts of the hand touch ``request['object']`` at ``request['seconds']`` as animated, and whether
        they hold it: ``{"parts": {...}, "touching": [...], "holds": bool, "opposed_pairs": [...], "why_not"}``."""
        raise MBError("SOLVER_FAILED", "This host cannot measure finger contacts (no mesh access).",
                      {"reason": "host_unsupported"})

    def read_pose_at(self, character_id: str, bones: Sequence[str], seconds: float) -> PoseSnapshot:
        """Pose channels of ``bones`` as evaluated at ``seconds`` (scene animation included)."""
        return self.read_pose(character_id, bones)

    def apply_attachments(self, character_id: str, attachments: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        """Make each object follow its hand bone from its frame on (and restore objects no longer listed)."""
        if attachments:
            raise MBError("SOLVER_FAILED", "This host cannot attach objects.", {"reason": "host_unsupported"})
        return []

    def apply_reach_layers(self, character_id: str, records: Sequence[dict[str, Any]],
                           fcurves: Sequence[FCurveSpec]) -> list[dict[str, Any]]:
        """Apply the delta curves of ``layer`` reach records after the arm's own animation (idempotent: removes
        the previous layer first). ``fcurves`` are the delta rotations, one curve per arm channel."""
        if records:
            raise MBError("SOLVER_FAILED", "This host cannot layer an arm over its own animation.",
                          {"reason": "host_unsupported"})
        return []

    def solve_look(self, request: dict[str, Any]) -> dict[str, Any]:
        """Aim the head chain at ``request['target']`` at each of ``request['times']`` (schema 1.3).

        Returns ``{"rotation_modes": {bone: mode}, "deltas": [{bone: [w, x, y, z]} per time] (full strength, local
        basis deltas applied after the bone's own animation), "target_label": str, "report": {...}}``."""
        raise MBError("SOLVER_FAILED", "This host cannot aim the head (no scene evaluation).", {"reason": "host_unsupported"})

    def solve_arm_aim(self, request: dict[str, Any]) -> dict[str, Any]:
        """point_at / touch (schema 1.4): solve the arm at each of ``request['times']``.

        Returns ``{"chain": [upper, lower, hand], "rotation_modes": {bone: mode}, "deltas": [{bone: [w, x, y, z]} per
        time] (full strength, local deltas after the arm's own animation), "target_label": str, "report": {...}}``."""
        raise MBError("SOLVER_FAILED", "This host cannot aim the arm (no scene evaluation).", {"reason": "host_unsupported"})

    def solve_arm_pose(self, request: dict[str, Any]) -> dict[str, Any]:
        """move_arm (schema 1.10): the arm at each of ``request['times']`` from the keys (``armpose``); the first and
        last times are the arm's own animation (unless ``request['after']`` is "hold"), reached along arcs.

        Returns ``{"chain": [upper, lower, hand], "rotation_modes", "deltas": [{bone: [w, x, y, z]} per time] (full
        strength), "report": {...}}``; refuses impossible poses with INVALID_PARAMETER and a ``reason``."""
        raise MBError("SOLVER_FAILED", "This host cannot pose the arm (no scene evaluation).", {"reason": "host_unsupported"})

    def solve_walk(self, request: dict[str, Any]) -> dict[str, Any]:
        """walk (schema 1.7): plan the steps (``gait``) and solve them on the evaluated scene.

        Returns ``{"times", "chain", "rotation_modes", "deltas": [{bone: [w, x, y, z]}], "locations": [{bone: [dx, dy,
        dz]}], "arms": {side: [-1..1 per key]}, "end_seconds", "plan": {...}, "report": {...}}``."""
        raise MBError("SOLVER_FAILED", "This host cannot walk a character (no scene evaluation).", {"reason": "host_unsupported"})

    def solve_hips(self, request: dict[str, Any]) -> dict[str, Any]:
        """move_hips (schema 1.5): pelvis translation and leg deltas at each of ``request['times']``.

        Returns ``{"chain": [pelvis, legs...], "rotation_modes", "deltas": [{bone: [w, x, y, z]}],
        "locations": [{pelvis: [dx, dy, dz]}] (pelvis frame), "report": {...}}``."""
        raise MBError("SOLVER_FAILED", "This host cannot move the hips (no scene evaluation).", {"reason": "host_unsupported"})

    def solve_rotations(self, request: dict[str, Any]) -> dict[str, Any]:
        """move_torso / body_gesture (schema 1.6): rotate chains about the character's axes at each key.

        ``request['parts']``: [{"bones": [root..tip], "shares": [...], "components": [{"axis": "forward"|"left"|"up",
        "angles": [deg per time]}]}]. Returns ``{"chain", "rotation_modes", "deltas": [{bone: [w, x, y, z]}],
        "report"}``."""
        raise MBError("SOLVER_FAILED", "This host cannot rotate chains (no scene evaluation).", {"reason": "host_unsupported"})

    def solve_joints(self, request: dict[str, Any]) -> dict[str, Any]:
        """pose_joints (schema 1.19): slider values per time -> layer deltas, verified; ``problems`` for what fails."""
        raise MBError("SOLVER_FAILED", "This host cannot pose joints (no scene evaluation).", {"reason": "host_unsupported"})

    def read_joints(self, request: dict[str, Any]) -> dict[str, Any]:
        """read_joints (schema 1.19): slider values of the joints at times."""
        raise MBError("SOLVER_FAILED", "This host cannot read joints (no scene evaluation).", {"reason": "host_unsupported"})

    def detect_contacts(self, request: dict[str, Any]) -> dict[str, Any]:
        """repair_animation (schema 1.20): when each foot is on the ground in the animation, and how far it drifts."""
        raise MBError("SOLVER_FAILED", "This host cannot read contacts (no scene evaluation).", {"reason": "host_unsupported"})

    def smooth_pops(self, request: dict[str, Any]) -> dict[str, Any]:
        """repair_animation (schema 1.20): bones turning faster than a frame shows, eased over the frames around."""
        raise MBError("SOLVER_FAILED", "This host cannot smooth pops (no scene evaluation).", {"reason": "host_unsupported"})

    def solve_wave(self, request: dict[str, Any]) -> dict[str, Any]:
        """body_gesture 'wave' (schema 1.6): the arm raised beside the head with the hand swinging, full strength."""
        raise MBError("SOLVER_FAILED", "This host cannot raise the arm (no scene evaluation).", {"reason": "host_unsupported"})

    def sample_layered(self, character_id: str, bones: Sequence[str], frames: Sequence[float]) -> dict[str, list[dict[str, Any]]]:
        """For each bone and frame: ``{"base": values in the bone's mode (its own animation), "effective":
        [w, x, y, z] local rotation after the MotionBridge layer}``."""
        return {}
