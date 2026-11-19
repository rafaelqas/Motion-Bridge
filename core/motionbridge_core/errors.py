"""Stable error codes and the exception type used across the core and the adapters."""

from __future__ import annotations

from typing import Any

ERROR_CODES = frozenset(
    {
        "INVALID_SCHEMA",
        "UNSUPPORTED_VERSION",
        "INVALID_PARAMETER",
        "CHARACTER_NOT_FOUND",
        "RIG_NOT_CALIBRATED",
        "AMBIGUOUS_BONE_MAP",
        "UNSUPPORTED_RIG",
        "CHANNEL_CONFLICT",
        "PREVIEW_NOT_FOUND",
        "ARTIFACT_MODIFIED",
        "OPERATION_EXISTS_WITH_DIFFERENT_HASH",
        "FILE_ACCESS_DENIED",
        "AUDIO_BACKEND_UNAVAILABLE",
        "UNREACHABLE_TARGET",
        "SOLVER_FAILED",
        "BLENDER_CONTEXT_UNAVAILABLE",
        "TIMEOUT",
        "INTERNAL_ERROR",
    }
)


class MBError(Exception):
    """An error with a stable machine-readable code.

    ``details`` must be JSON-serializable and should tell the caller what to fix
    (for example ``{"joint": "right.index", "action": "run_calibration"}``).
    """

    def __init__(
        self,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
    ) -> None:
        if code not in ERROR_CODES:
            raise ValueError(f"Unknown MotionBridge error code: {code}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details or {})
        self.retryable = bool(retryable)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "details": self.details,
            "retryable": self.retryable,
        }

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"MBError({self.code!r}, {self.message!r}, {self.details!r})"
