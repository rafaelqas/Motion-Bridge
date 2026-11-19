"""MotionBridge core: semantic hand animation engine in pure Python (no ``bpy``).

The same package runs standalone (unit/contract tests) and vendored inside the Blender
extension (``blender_extension/vendor_core``). Internal imports are relative only.
"""

from .engine import AVAILABLE_OPERATIONS, Engine, new_command
from .errors import ERROR_CODES, MBError
from .version import ENGINE_VERSION, PLUGIN_VERSION, PROFILE_SCHEMA_VERSION, SCHEMA_VERSION

__all__ = [
    "AVAILABLE_OPERATIONS",
    "ENGINE_VERSION",
    "ERROR_CODES",
    "Engine",
    "MBError",
    "PLUGIN_VERSION",
    "PROFILE_SCHEMA_VERSION",
    "SCHEMA_VERSION",
    "new_command",
]
