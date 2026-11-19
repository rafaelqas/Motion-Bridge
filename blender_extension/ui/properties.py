"""Transient UI state stored on the WindowManager (never saved into the .blend)."""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty

SIDE_ITEMS = [
    ("right", "Right", "The character's right hand (character point of view, not the camera's)"),
    ("left", "Left", "The character's left hand (character point of view, not the camera's)"),
]
FINGER_ITEMS = [
    ("thumb", "Thumb", ""),
    ("index", "Index", ""),
    ("middle", "Middle", ""),
    ("ring", "Ring", ""),
    ("pinky", "Pinky", ""),
]
GESTURE_ITEMS = [
    ("open_hand", "Open", "All fingers extended to the calibrated neutral pose"),
    ("fist", "Fist", "Coordinated closing of all fingers"),
    ("point", "Point", "One long finger extended, the others flexed"),
    ("thumbs_up", "Thumbs Up", "Thumb extended, long fingers flexed"),
    ("relaxed", "Relaxed", "Natural relaxed hand from the rig profile"),
    ("spread", "Spread", "Fingers extended and fanned out"),
    ("pinch", "Pinch", "Thumb and index tips meet (fitted to this rig)"),
    ("ok", "OK", "Thumb and index form a ring, the other fingers extended"),
    ("peace", "Peace", "Index and middle extended in a V"),
    ("grip", "Grip", "Hand closed around an imaginary handle"),
    ("count", "Count", "Shows numbers one after another (sequence below)"),
    ("wave_fingers", "Wave Fingers", "The long fingers flap one after another"),
]
POSE_PRESETS = ("open_hand", "fist", "point", "thumbs_up", "relaxed", "spread", "pinch", "ok", "peace", "grip")
CONFLICT_ITEMS = [
    ("error", "Stop on Overlap", "Refuse to key when MotionBridge clips already use these channels at that time"),
    ("replace_owned", "Replace", "Remove the overlapping MotionBridge clips (never touches other animation)"),
    ("blend", "Blend", "Layer the new clip on top of the overlapping ones, with the weight below"),
    ("schedule_after", "Start After", "Move the new clip to start when the overlapping clips end"),
]
COUNT_STYLE_ITEMS = [
    ("index_first", "Index First", "1 = index, 2 = index + middle, ... 5 = open hand"),
    ("thumb_first", "Thumb First", "1 = thumb, 2 = thumb + index, ... 5 = open hand"),
]
WAVE_DIRECTION_ITEMS = [
    ("pinky_to_index", "Little Finger First", "The wave starts at the little finger"),
    ("index_to_pinky", "Index First", "The wave starts at the index"),
]
EASING_ITEMS = [
    ("ease_in_out_cubic", "Ease In-Out (Cubic)", "Slow start and end"),
    ("smoothstep", "Smoothstep", "Gentle S-curve"),
    ("linear", "Linear", "Constant speed"),
]
KEYING_ITEMS = [
    ("sparse", "Sparse", "Keys only at transition boundaries (refined automatically where interpolation would drift)"),
    ("bake", "Bake", "One exact key per frame"),
]


def _curl_changed(self, context):
    if self.suppress_updates:
        return
    from . import operators

    operators.preview_sliders(context)


def _test_curl_changed(self, context):
    if self.suppress_updates:
        return
    from . import operators

    operators.preview_test_curl(context)


class MB_FingerMap(bpy.types.PropertyGroup):
    side: StringProperty(name="Side")
    finger: StringProperty(name="Finger")
    enabled: BoolProperty(name="Use Finger", default=True, description="Include this finger in the profile")
    bone_1: StringProperty(name="Joint 1", description="Proximal bone")
    bone_2: StringProperty(name="Joint 2")
    bone_3: StringProperty(name="Joint 3")
    bone_4: StringProperty(name="Joint 4", description="Optional fourth bone (metacarpal or extra joint)")
    flip_1: BoolProperty(name="Flip 1", description="Invert the detected flex direction of joint 1")
    flip_2: BoolProperty(name="Flip 2", description="Invert the detected flex direction of joint 2")
    flip_3: BoolProperty(name="Flip 3", description="Invert the detected flex direction of joint 3")
    flip_4: BoolProperty(name="Flip 4", description="Invert the detected flex direction of joint 4")
    confidence: StringProperty(name="Confidence")
    reasons: StringProperty(name="Reasons")


class MB_WindowState(bpy.types.PropertyGroup):
    suppress_updates: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    side: EnumProperty(name="Hand", items=SIDE_ITEMS, default="right")
    curl_thumb: FloatProperty(name="Thumb", min=0.0, max=1.0, default=0.0, update=_curl_changed,
                              description="Thumb curl: 0 = calibrated extended pose, 1 = maximum safe flexion")
    curl_index: FloatProperty(name="Index", min=0.0, max=1.0, default=0.0, update=_curl_changed,
                              description="Index curl: 0 = extended, 1 = maximum safe flexion")
    curl_middle: FloatProperty(name="Middle", min=0.0, max=1.0, default=0.0, update=_curl_changed,
                               description="Middle curl: 0 = extended, 1 = maximum safe flexion")
    curl_ring: FloatProperty(name="Ring", min=0.0, max=1.0, default=0.0, update=_curl_changed,
                             description="Ring curl: 0 = extended, 1 = maximum safe flexion")
    curl_pinky: FloatProperty(name="Pinky", min=0.0, max=1.0, default=0.0, update=_curl_changed,
                              description="Pinky curl: 0 = extended, 1 = maximum safe flexion")
    spread_thumb: FloatProperty(name="Thumb", min=-1.0, max=1.0, default=0.0, update=_curl_changed,
                                description="Thumb spread: + away from the index, - toward it")
    spread_index: FloatProperty(name="Index", min=-1.0, max=1.0, default=0.0, update=_curl_changed,
                                description="Index spread: + away from the middle finger, - toward it")
    spread_middle: FloatProperty(name="Middle", min=-1.0, max=1.0, default=0.0, update=_curl_changed,
                                 description="Middle spread: + toward the index, - toward the ring finger")
    spread_ring: FloatProperty(name="Ring", min=-1.0, max=1.0, default=0.0, update=_curl_changed,
                               description="Ring spread: + away from the middle finger, - toward it")
    spread_pinky: FloatProperty(name="Pinky", min=-1.0, max=1.0, default=0.0, update=_curl_changed,
                                description="Pinky spread: + away from the middle finger, - toward it")
    thumb_opposition: FloatProperty(name="Thumb Opposition", min=0.0, max=1.0, default=0.0, update=_curl_changed,
                                    description="Turn the thumb toward the fingers (0 = calibrated thumb)")
    relax: FloatProperty(name="Relax", min=0.0, max=1.0, default=0.0, update=_curl_changed,
                         description="Blend toward the rig profile's natural relaxed hand")

    gesture: EnumProperty(name="Gesture", items=GESTURE_ITEMS, default="fist")
    count_sequence: StringProperty(name="Numbers", default="1,2,3",
                                   description="Comma-separated numbers 0-5 shown one after another (count gesture)")
    count_style: EnumProperty(name="Count Style", items=COUNT_STYLE_ITEMS, default="index_first")
    hold_fraction: FloatProperty(name="Hold", min=0.0, max=0.9, default=0.4,
                                 description="Fraction of each number spent holding it (count gesture)")
    wave_cycles: IntProperty(name="Cycles", min=1, max=20, default=2, description="Flaps per finger (wave gesture)")
    wave_amplitude: FloatProperty(name="Amplitude", min=0.0, max=1.0, default=0.7,
                                  description="Peak curl of each flap (wave gesture)")
    wave_direction: EnumProperty(name="Direction", items=WAVE_DIRECTION_ITEMS, default="pinky_to_index")
    on_conflict: EnumProperty(name="On Overlap", items=CONFLICT_ITEMS, default="error")
    blend_weight: FloatProperty(name="Blend Weight", min=0.01, max=1.0, default=1.0,
                                description="With Blend: how far the new clip pulls the hand toward its pose")
    point_finger: EnumProperty(name="Pointing Finger", items=FINGER_ITEMS[1:], default="index")
    strength: FloatProperty(name="Strength", min=0.0, max=1.0, default=1.0,
                            description="Scales the flexion of the gesture relative to the open hand")
    start_seconds: FloatProperty(name="Start (s)", min=0.0, default=0.0, precision=3, step=10,
                                 description="Clip start in seconds (0 s = scene start frame)")
    duration_seconds: FloatProperty(name="Duration (s)", min=0.01, max=600.0, default=0.5, precision=3, step=5,
                                    description="Transition duration in seconds")
    easing: EnumProperty(name="Easing", items=EASING_ITEMS, default="ease_in_out_cubic")
    stagger_seconds: FloatProperty(name="Finger Stagger (s)", min=0.0, max=0.25, default=0.0, precision=3, step=1,
                                   description="Small explicit delay between fingers (deterministic, no random noise)")
    keying: EnumProperty(name="Keying", items=KEYING_ITEMS, default="sparse")
    operation_id: StringProperty(name="Operation ID", description="Optional id for idempotent re-runs (empty = derived from parameters)")

    mapping: CollectionProperty(type=MB_FingerMap)
    mapping_character: StringProperty(name="Analyzed Armature")
    mapping_side: EnumProperty(name="Side", items=SIDE_ITEMS, default="right")
    mapping_finger: EnumProperty(name="Finger", items=FINGER_ITEMS, default="index")
    test_curl: FloatProperty(name="Test Curl", min=0.0, max=1.0, default=0.0, update=_test_curl_changed,
                             description="Preview the selected finger with the current (unconfirmed) mapping")
    test_spread: FloatProperty(name="Test Spread", min=-1.0, max=1.0, default=0.0, update=_test_curl_changed,
                               description="Preview the selected finger's sideways motion with the current mapping")
    accept_low_confidence: BoolProperty(name="Accept Low Confidence", default=False,
                                        description="Confirm the mapping even when some fingers have low confidence")

    inspect_summary: StringProperty(name="Inspection")
    last_status: StringProperty(name="Status")
    last_code: StringProperty(name="Code")
    last_message: StringProperty(name="Message")
    last_operation: StringProperty(name="Operation")
    last_response: StringProperty(name="Last Response", options={"SKIP_SAVE"})
    warning_count: IntProperty(name="Warnings")


CLASSES = (MB_FingerMap, MB_WindowState)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.motionbridge = PointerProperty(type=MB_WindowState)


def unregister() -> None:
    if hasattr(bpy.types.WindowManager, "motionbridge"):
        del bpy.types.WindowManager.motionbridge
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
