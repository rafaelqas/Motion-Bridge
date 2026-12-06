"""Version constants shared by the core, the Blender extension and the artifacts it writes."""

from __future__ import annotations

PLUGIN_VERSION = "0.28.0"
"""SemVer of the distributable extension."""

ENGINE_VERSION = "0.18.0"
"""Version of the pose/curve solver. Recorded in every operation and baked artifact."""

SCHEMA_VERSION = "1.25"
SCHEMA_MAJOR = 1
SCHEMA_MINOR = 25
"""JSON command/response contract version (independent from the plugin version).
1.1 adds spread, thumb opposition, relax, new gestures and the blend/schedule_after policies;
every 1.0 command is still valid and means the same thing.
1.2 adds grasp_object (reach an object, close the fingers to mesh contact, attach it).
1.3 adds look_at (eyes, head and neck turn toward a target, layered over the body's own animation).
1.4 adds point_at and touch (the arm aims a finger at a target / puts the fingertip on a surface).
1.5 adds move_hips (the hips shift down/forward/sideways with the feet planted).
1.6 adds move_torso (bend, side bend, twist) and body_gesture (nod, shake, tilt, shrug, wave).
1.7 adds walk (steps with planted feet toward a distance, a direction or a target; side-steps and turning).
1.8 adds walk.footfalls (the agent places each foot: where, facing, when; impossible footfalls are refused).
1.9 adds walk.ground (heights per footfall or the surface of scene objects: steps, ramps) and footfalls[].contact.
1.10 adds move_arm (arm poses as keys over time: wrist place, elbow direction, palm, wrist bend; impossible poses refused).
1.11: walk lets a foot cross in front of the other (feet_crossed is gone; hip_too_closed and legs_collide refuse what a
body cannot do instead) and adds run (a flight between footfalls).
1.12 adds jump (both feet together, from standing) and run.ramp_steps (the run speeds up and slows down); the legs
are checked against each other on the mesh.
1.13 adds jump.run_up_steps (a running jump) and jump.ground 'surface' (onto a step, a box, down a drop); a swing
detour may have several bumps.
1.14 adds jump.run_up_direction_deg (a run-up that curves in) and jump.land_on (landing on one foot).
1.15 adds jump.take_off (from one chosen foot, standing or running; from both feet after a run-up).
1.16 adds jump.gather_seconds, gather_stance_seconds and gather_keep (the two-foot take-off's gather,
controlled).
1.17: an operation that starts after a walk has finished continues from where the walk left the character
(walk, run, jump, move_hips), instead of a CHANNEL_CONFLICT; removing an operation others continue from is refused
(has_dependents).
1.18: refusals of move_arm and grasp_object list every problem (details.problems), each with fixes, and
details.suggested_changes verified to pass; on_impossible "adjust" applies them; grasp_object refuses an object
handed off by its own animation before the fingers arrive (object_handed_off_early).
1.19 adds pose_joints and read_joints: the body as sliders (joint angles from a neutral body: arms and legs hanging),
with declared contacts that pin a foot, verified per sample and refused with fixes; the walk reports its contacts,
its arms swing from a pose an earlier operation holds, and it leans forward a little (lean_deg, step_length 0.65).
1.20 adds repair_animation (fix an animation as it is in one call: sliding feet planted, pops eased) and the walk
refuses a knee turning too fast (knee_too_fast). The MCP server's default tool set is the lean one (scene, guide, do,
batch, read_joints, capture_frame).
1.21 adds close_fingers (each finger closes until it touches an object, measured on the skin), hold_object (the
object follows the hand while it is really held, then stays where it is let go) and move_arm keys palm_on (the
palm against an object): finger contact as controls, not only inside grasp_object.
1.22: pose_joints contacts {seat} rest the hips on a scene object (the height found on the skin: no gap, never inside;
the seat carries the body), and pose_joints refuses the skin going into a scene object (body_into_object).
1.23: move_arm keys palm_on {hand}: the palm against the other hand's palm as animated (a clap), and move_arm
refuses one hand going through the other (hand_into_hand).
1.24: move_arm report.held (the tilt of what the hand holds, per key and its maximum) and keys held_upright (the
hand turns about the wrist so the held object stands; held_not_upright when the wrist cannot); close_fingers stops
each finger at the other objects near the hand too (a table under the cup), report other_objects_checked.
1.25: close_fingers searches the thumb's opposition finely and reports thumb_opposes_fingers and
thumb_vs_fingers_dot (warning THUMB_NOT_OPPOSED when the thumb touches but not across from the fingers).
"""

PROFILE_SCHEMA_VERSION = "1.1"
"""Rig profile document version. 1.1 adds optional spread/opposition/relax calibration."""

FINGERPRINT_SCHEMA = "1.0"
"""Constant mixed into rig fingerprints. Kept independent from PROFILE_SCHEMA_VERSION so that a
profile-format upgrade does not make every saved profile look like it belongs to another rig."""

STATE_SCHEMA_VERSION = "1.2"
