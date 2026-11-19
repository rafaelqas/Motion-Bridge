"""Probe the Blender Python API actually installed (plan 24.2: test ambiguous APIs in the target Blender).

    BLENDER_USER_RESOURCES=<temp dir> blender --background --factory-startup --python scripts/probe_blender_api.py

Prints function signatures (Action slots/layers/channelbags, NLA, keyframes), enum items and
behavioural probes (bone axes for roll 0, quaternion normalization, slot assignment, ID
properties on NLA strips). The 5.3.0 output is recorded in docs/environment.md.
"""
import sys
import bpy

out = []


def p(*a):
    out.append(" ".join(str(x) for x in a))


def func_sig(struct_name, func_name):
    st = getattr(bpy.types, struct_name, None)
    if st is None:
        return f"{struct_name}: <missing>"
    f = st.bl_rna.functions.get(func_name)
    if f is None:
        return f"{struct_name}.{func_name}: <missing>"
    params = []
    for prm in f.parameters:
        extra = ""
        if prm.type == "ENUM":
            extra = "{" + ",".join(i.identifier for i in prm.enum_items) + "}"
        flag = "out" if prm.is_output else ("req" if prm.is_required else "opt")
        params.append(f"{prm.identifier}:{prm.type}{extra}[{flag}]")
    return f"{struct_name}.{func_name}(" + ", ".join(params) + ")"


def props(struct_name, filt=None):
    st = getattr(bpy.types, struct_name, None)
    if st is None:
        return f"{struct_name}: <missing>"
    names = [pr.identifier for pr in st.bl_rna.properties if pr.identifier != "rna_type"]
    if filt:
        names = [n for n in names if filt(n)]
    return f"{struct_name} props: " + ", ".join(names)


def funcs(struct_name):
    st = getattr(bpy.types, struct_name, None)
    if st is None:
        return f"{struct_name}: <missing>"
    return f"{struct_name} funcs: " + ", ".join(f.identifier for f in st.bl_rna.functions)


p("version", bpy.app.version_string, bpy.app.version, "python", sys.version)
p("online_access", getattr(bpy.app, "online_access", "<missing>"))
p("extension_path_user", hasattr(bpy.utils, "extension_path_user"))
for s in ["Action", "ActionSlot", "ActionSlots", "ActionLayers", "ActionLayer", "ActionStrips",
          "ActionKeyframeStrip", "ActionChannelbag", "ActionChannelbagFCurves", "ActionChannelbagGroups",
          "AnimData", "NlaTracks", "NlaTrack", "NlaStrips", "NlaStrip", "FCurve", "FCurveKeyframePoints",
          "Keyframe", "PoseBone", "Bone", "Text"]:
    p(props(s))
    p(funcs(s))
for s, f in [("ActionSlots", "new"), ("ActionLayers", "new"), ("ActionStrips", "new"),
             ("ActionKeyframeStrip", "channelbag"), ("ActionKeyframeStrip", "channelbags"),
             ("ActionChannelbagFCurves", "new"), ("ActionChannelbagFCurves", "ensure"),
             ("ActionChannelbagFCurves", "remove"), ("ActionChannelbagGroups", "new"),
             ("Action", "fcurve_ensure_for_datablock"), ("NlaStrips", "new"), ("NlaTracks", "new"),
             ("FCurveKeyframePoints", "insert"), ("FCurveKeyframePoints", "add"),
             ("FCurve", "evaluate"), ("FCurve", "update"), ("BlendDataActions", "new"),
             ("BlendDataActions", "remove"), ("ID", "animation_data_create")]:
    p(func_sig(s, f))

kp = bpy.types.Keyframe.bl_rna.properties
for name in ["interpolation", "easing", "handle_left_type", "handle_right_type"]:
    p("Keyframe." + name, [i.identifier for i in kp[name].enum_items])
p("PoseBone.rotation_mode", [i.identifier for i in bpy.types.PoseBone.bl_rna.properties["rotation_mode"].enum_items])
p("NlaStrip.extrapolation", [i.identifier for i in bpy.types.NlaStrip.bl_rna.properties["extrapolation"].enum_items])
p("NlaStrip.blend_type", [i.identifier for i in bpy.types.NlaStrip.bl_rna.properties["blend_type"].enum_items])

# --- Behavioural probes on a scratch armature ---
arm_data = bpy.data.armatures.new("ProbeArm")
obj = bpy.data.objects.new("ProbeRig", arm_data)
bpy.context.scene.collection.objects.link(obj)
bpy.context.view_layer.objects.active = obj
bpy.ops.object.mode_set(mode="EDIT")
eb = arm_data.edit_bones.new("b_x")
eb.head = (0, 0, 0); eb.tail = (1, 0, 0); eb.roll = 0
eb2 = arm_data.edit_bones.new("b_negx")
eb2.head = (0, 0, 0); eb2.tail = (-1, 0, 0); eb2.roll = 0
eb3 = arm_data.edit_bones.new("b_z")
eb3.head = (0, 0, 0); eb3.tail = (0, 0, 1); eb3.roll = 0
bpy.ops.object.mode_set(mode="OBJECT")
for b in arm_data.bones:
    m = b.matrix_local
    p("bone", b.name, "X=", tuple(round(v, 3) for v in m.col[0][:3]), "Y=", tuple(round(v, 3) for v in m.col[1][:3]), "Z=", tuple(round(v, 3) for v in m.col[2][:3]))

pb = obj.pose.bones["b_x"]
p("default rotation_mode", pb.rotation_mode)
pb.rotation_quaternion = (2.0, 0.0, 0.0, 0.0)
bpy.context.view_layer.update()
p("unnormalized quat stored", tuple(pb.rotation_quaternion), "matrix_basis diag", [round(pb.matrix_basis[i][i], 4) for i in range(3)])
pb.rotation_quaternion = (1, 0, 0, 0)

# Slotted action probe
act = bpy.data.actions.new("ProbeAction")
p("action attrs legacy fcurves?", hasattr(act, "fcurves"), "is_action_layered", getattr(act, "is_action_layered", None), "is_action_legacy", getattr(act, "is_action_legacy", None))
try:
    slot = act.slots.new(id_type="OBJECT", name="ProbeRig")
    p("slot", slot.identifier, slot.name_display if hasattr(slot, "name_display") else "", slot.target_id_type)
    layer = act.layers.new("Layer")
    strip = layer.strips.new(type="KEYFRAME")
    cb = strip.channelbag(slot, ensure=True)
    fc = cb.fcurves.new('pose.bones["b_x"].rotation_quaternion', index=1)
    p("fcurve created", fc.data_path, fc.array_index, "group", fc.group)
    k = fc.keyframe_points.insert(10.5, 0.25)
    p("key", tuple(k.co), k.interpolation, k.easing, k.handle_left_type)
    obj.animation_data_create()
    obj.animation_data.action = act
    p("after assign slot:", obj.animation_data.action_slot)
    obj.animation_data.action_slot = slot
    p("assigned slot", obj.animation_data.action_slot.identifier, "suitable", [s.identifier for s in obj.animation_data.action_suitable_slots])
    p("fc.evaluate(10.5)", fc.evaluate(10.5))
    p("action frame_range", tuple(act.frame_range), "use_frame_range", act.use_frame_range)
    act["mb_probe"] = "x" * 100000
    p("idprop long string ok", len(act["mb_probe"]))
except Exception as e:  # noqa: BLE001
    import traceback
    p("SLOT PROBE ERROR", repr(e))
    p(traceback.format_exc())

try:
    act2 = bpy.data.actions.new("ProbeAction2")
    fc2 = act2.fcurve_ensure_for_datablock(obj, 'pose.bones["b_z"].rotation_quaternion', index=0, group_name="b_z")
    p("fcurve_ensure_for_datablock ok", fc2.data_path, fc2.group.name if fc2.group else None, [s.identifier for s in act2.slots], len(act2.layers))
except Exception as e:  # noqa: BLE001
    p("ensure_for_datablock ERROR", repr(e))

try:
    track = obj.animation_data.nla_tracks.new()
    track.name = "MB_probe"
    st = track.strips.new("probe_strip", 1, act)
    p("nla strip", st.name, st.frame_start, st.frame_end, "slot", getattr(st, "action_slot", None))
    try:
        st["x"] = 1
        p("NlaStrip idprops ok")
    except Exception as e:  # noqa: BLE001
        p("NlaStrip idprops not supported", repr(e))
except Exception as e:  # noqa: BLE001
    p("NLA ERROR", repr(e))

p("handlers", [h for h in dir(bpy.app.handlers) if not h.startswith("_")])
p("user ext dir", bpy.utils.user_resource("EXTENSIONS"))
p("repos", [(r.module, r.directory, r.enabled, getattr(r, "use_remote_url", None)) for r in bpy.context.preferences.extensions.repos])

sys.stdout.write("\n".join(out) + "\n")
sys.stdout.flush()
