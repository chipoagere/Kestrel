"""Runs inside Blender (see convert_fbx.sh): one .fbx in, one .dae out."""
import os
import sys

import bpy

src, dst = sys.argv[sys.argv.index("--") + 1:]
if not hasattr(bpy.ops.wm, "collada_export") or bpy.app.version >= (5, 0, 0):
    sys.exit(f"Blender {bpy.app.version_string} can't write .dae files; use 4.5 or older")

bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete()
bpy.ops.import_scene.fbx(filepath=src)

rigs = [o for o in bpy.data.objects if o.type == "ARMATURE"]
if len(rigs) != 1 or not any(o.type == "MESH" for o in bpy.data.objects):
    sys.exit(f"{src} needs one skeleton and a body (Mixamo: download 'With Skin')")
rig = rigs[0]

# Mixamo works in centimetres and leaves a 0.01 scale on the skeleton. Bake it
# in, or Gazebo gets a person 100 times too big or too small.
scale = rig.scale[0]
bpy.ops.object.select_all(action="SELECT")
bpy.context.view_layer.objects.active = rig
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
action = rig.animation_data and rig.animation_data.action
if not action:
    sys.exit(f"{src} has no animation")
curves = action.fcurves
for c in curves:
    if c.data_path.endswith("location"):       # bone movements are lengths too
        for k in c.keyframe_points:
            k.co[1] *= scale
            k.handle_left[1] *= scale
            k.handle_right[1] *= scale

# Mixamo's 4096-pixel clothes are far finer than a drone can see. Shrink them,
# and name them after the clip so two different characters can't mix.
clip = os.path.splitext(os.path.basename(dst))[0]
for img in bpy.data.images:
    if max(img.size) > 1024:
        img.scale(1024, 1024)
        img.pack()
    img.name = f"{clip}_{img.name}"

start, end = action.frame_range
bpy.context.scene.frame_start, bpy.context.scene.frame_end = int(start), int(end)
bpy.ops.wm.collada_export(
    filepath=dst, include_armatures=True, include_animations=True, include_all_actions=False,
    export_animation_type_selection="sample", sampling_rate=1, keep_keyframes=False,
    export_animation_transformation_type_selection="matrix",
    export_object_transformation_type_selection="matrix",
    triangulate=True, use_texture_copies=False)
