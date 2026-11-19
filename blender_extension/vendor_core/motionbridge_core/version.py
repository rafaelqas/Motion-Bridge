"""Version constants shared by the core, the Blender extension and the artifacts it writes."""

from __future__ import annotations

PLUGIN_VERSION = "0.1.0"
"""SemVer of the distributable extension."""

ENGINE_VERSION = "0.1.0"
"""Version of the pose/curve solver. Recorded in every operation and baked artifact."""

SCHEMA_VERSION = "1.0"
SCHEMA_MAJOR = 1
SCHEMA_MINOR = 0
"""JSON command/response contract version (independent from the plugin version)."""

PROFILE_SCHEMA_VERSION = "1.0"
STATE_SCHEMA_VERSION = "1.0"
