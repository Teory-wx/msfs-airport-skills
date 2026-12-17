"""Render eight orthographic geometry inspections in a disposable CPU scene.
Use Blender -b file.blend --python-exit-code 2 -P blender_views.py -- --out NEW_DIRECTORY.
World front is -Y, right is +X. Coral marks visible backfaces, including open sheets.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import tempfile

import bpy
from mathutils import Matrix, Vector
import numpy as np


VIEWS = {
    "front": (0, -1, 0), "back": (0, 1, 0), "left": (-1, 0, 0), "right": (1, 0, 0),
    "top": (0, 0, 1), "bottom": (0, 0, -1),
    "oblique_front": (1, -1, 0.75), "oblique_back": (-1, 1, 0.75),
}
PALETTE = [(0.28, 0.59, 0.84), (0.37, 0.76, 0.82), (0.62, 0.78, 0.98),
           (0.31, 0.68, 0.68), (0.45, 0.59, 0.92)]


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def select(opt):
    objects = [o for o in bpy.context.view_layer.objects if o.type == "MESH"]
    members = None
    if opt.collection:
        members = set(bpy.data.collections[opt.collection].all_objects)
    rx = re.compile(opt.include, re.I)
    targets = [o for o in objects if rx.search(o.name) and
               (members is None or o in members) and (not opt.selected or o.select_get())]
    if not targets:
        raise ValueError("No matching mesh in the current view layer")
    others = []
    if opt.context:
        ctx = re.compile(opt.context, re.I)
        used = set(targets)
        others = [o for o in objects if o not in used and ctx.search(o.name)]
        if not others:
            raise ValueError("Context must add at least one mesh beyond the target set")
    return targets, others


def material(mat):
    """An opaque, double-sided diagnostic shader. A view-relative key reveals face angles."""
    mat.use_nodes = True
    mat.node_tree.nodes.clear()
    node = mat.node_tree.nodes.new
    link = mat.node_tree.links.new
    geo = node("ShaderNodeNewGeometry")
    color = node("ShaderNodeMixRGB")
    link(geo.outputs["Backfacing"], color.inputs[0])
    link(node("ShaderNodeObjectInfo").outputs["Color"], color.inputs[1])
    color.inputs[2].default_value = (1, 0.20, 0.12, 1)
    dot = node("ShaderNodeVectorMath")
    dot.operation = 'DOT_PRODUCT'
    link(geo.outputs["Normal"], dot.inputs[0])
    key = node("ShaderNodeMath")
    key.operation = 'MULTIPLY_ADD'
    link(dot.outputs["Value"], key.inputs[0])
    key.inputs[1].default_value = 0.54
    key.inputs[2].default_value = 0.58
    ao = node("ShaderNodeAmbientOcclusion")
    ao.inputs["Distance"].default_value = 0.042
    ao.samples = 3
    fill = node("ShaderNodeMath")
    fill.operation = 'MULTIPLY_ADD'
    link(ao.outputs["AO"], fill.inputs[0])
    fill.inputs[1].default_value = 0.38
    fill.inputs[2].default_value = 0.62
    shade = node("ShaderNodeMath")
    shade.operation = 'MULTIPLY'
    link(key.outputs[0], shade.inputs[0])
    link(fill.outputs[0], shade.inputs[1])
    emit = node("ShaderNodeEmission")
    link(color.outputs[0], emit.inputs["Color"])
    link(shade.outputs[0], emit.inputs["Strength"])
    link(emit.outputs[0], node("ShaderNodeOutputMaterial").inputs["Surface"])
    return dot.inputs[1]


def configure(sc, size):
    r = sc.render
    r.engine = 'CYCLES'
    sc.cycles.device = 'CPU'
    sc.cycles.samples = 8
    sc.cycles.use_denoising = False
    sc.cycles.use_adaptive_sampling = False
    sc.cycles.max_bounces = 0
    r.resolution_x = r.resolution_y = size
    r.resolution_percentage = 100
    r.dither_intensity = 0
    r.image_settings.file_format = 'PNG'
    r.image_settings.color_mode = 'RGB'
    r.image_settings.color_depth = '8'
    sc.view_settings.view_transform = 'Standard'
    # Do not stamp machine, original scene or path information onto the images.
    for k in dir(r):
        if k.startswith("use_stamp_"):
            setattr(r, k, False)
    r.use_stamp = r.use_stamp_note = True
    r.stamp_font_size = max(10, round(size * .021))
    r.stamp_background = (0.01, 0.019, 0.034, 0)
    r.stamp_foreground = (0.76, 0.89, 0.98, 1)


def render_views(sc, key, span, frame, directory, metres):
    cam = sc.camera
    cam.data.type = 'ORTHO'
    cam.data.clip_start = 0.01
    cam.data.clip_end = 10
    shots = []
    for name, axis in VIEWS.items():
        z = Vector(axis).normalized()
        x = Vector((1, 0, 0)) if name in ("top", "bottom") else Vector((0, 0, 1)).cross(z).normalized()
        y = z.cross(x).normalized()
        cam.matrix_world = Matrix((x, y, z)).transposed().to_4x4()
        cam.location = 4 * z
        key.default_value = (-0.42 * x + 0.55 * y + 0.74 * z).normalized()
        # Width of the projection of the complete world AABB on both image axes.
        extent = max(np.abs(x) @ span, np.abs(y) @ span)
        cam.data.ortho_scale = max(1e-5, float(extent) * 1.22)
        path = directory / (name + ".png")
        sc.render.filepath = str(path)
        sc.render.stamp_note_text = f"  {name.replace('_', ' ').upper()}   /   F {frame:g}"
        if 'FINISHED' not in bpy.ops.render.render(scene=sc.name, write_still=True):
            raise RuntimeError(f"Render did not finish: {name}")
        shots.append(dict(id=name, file=path.name, sha256=sha(path), direction=list(z),
                          up=list(y), width=sc.render.resolution_x, height=sc.render.resolution_y,
                          width_m=cam.data.ortho_scale * metres))
    return shots


def capture(opt, frame, directory, resources):
    def keep(data):
        resources.append(data)
        return data

    source = bpy.context.scene
    targets, context = select(opt)
    scale = float(source.unit_settings.scale_length)
    graph = bpy.context.evaluated_depsgraph_get()
    models = []
    low, high = np.full(3, np.inf), np.full(3, -np.inf)
    for obj in targets + context:
        ev = obj.evaluated_get(graph)
        mesh = keep(bpy.data.meshes.new_from_object(ev, depsgraph=graph))
        if not mesh.polygons:
            raise ValueError(f"Mesh without evaluated polygons: {obj.name}")
        points = np.empty(3 * len(mesh.vertices), dtype=np.float32)
        mesh.vertices.foreach_get("co", points)
        mat = np.asarray(ev.matrix_world, dtype=float)
        world = points.reshape(-1, 3) @ mat[:3, :3].T + mat[:3, 3]
        low = np.minimum(low, world.min(0))
        high = np.maximum(high, world.max(0))
        models.append((mesh, mat))
    span = float(np.max(high - low))
    if not (math.isfinite(span) and span > 0):
        raise ValueError("Cannot frame a degenerate or nonfinite selection")
    center = (high + low) * 0.5

    # Render only isolated copies. Normalise location and scale before transfer to
    # Blender's single-precision coordinates, especially for remote world origins.
    sc = keep(bpy.data.scenes.new("Geometry inspection"))
    configure(sc, opt.size)
    sc.world = keep(bpy.data.worlds.new("Backdrop"))
    sc.world.color = (0.010, 0.019, 0.034)
    ink = keep(bpy.data.materials.new("Face and object diagnostics"))
    key = material(ink)
    for i, (mesh, transform) in enumerate(models):
        transform[:3, 3] -= center
        transform[:3] /= span
        mesh.transform(Matrix(transform))
        mesh.materials.clear()
        mesh.materials.append(ink)
        copy = keep(bpy.data.objects.new("Inspection part", mesh))
        tint = PALETTE[i % len(PALETTE)] if i < len(targets) else (0.48, 0.5, 0.52)
        copy.color = (*tint, 1.0)
        sc.collection.objects.link(copy)
    cam = keep(bpy.data.cameras.new("Inspection camera"))
    sc.camera = keep(bpy.data.objects.new("Inspection camera", cam))
    sc.collection.objects.link(sc.camera)
    shots = render_views(sc, key, (high - low) / span, frame, directory, scale * span)
    return dict(format="model-views/1", result="review", frame=frame,
                scope="Evaluated mesh geometry. Opaque blue/teal targets, grey neighbours, coral backfaces. "
                      "Review contacts, single-sided sheets, silhouettes and mirrored surfaces manually. "
                      "No instance expansion, original materials, runtime effects or collision verdict.",
                scene=source.name, blender=bpy.app.version_string, include=opt.include,
                collection=opt.collection, context=opt.context, selected=opt.selected,
                mesh_objects=len(targets), mesh_names=sorted(o.name for o in targets),
                context_names=sorted(o.name for o in context),
                bounds_m=(np.array([low, high]) * scale).tolist(), views=shots)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True, help="New output directory")
    p.add_argument("--include", default=".", help="Target object names, case-insensitive regex")
    p.add_argument("--collection", help="Target collection name including its descendants")
    p.add_argument("--selected", action="store_true", help="Intersect targets with saved selection")
    p.add_argument("--context", help="Additional neighbours to show in grey, case-insensitive regex")
    p.add_argument("--frame", type=float, help="One frame, optionally fractional")
    p.add_argument("--size", type=int, default=1024, help="Square image size, 256 to 4096 pixels")
    opt = p.parse_args(sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else [])
    if not bpy.app.background or not bpy.data.filepath:
        raise ValueError("Load a saved .blend in a background process")
    path = Path(bpy.data.filepath).resolve(strict=True)
    dest = opt.out.absolute()
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest)
    if not 256 <= opt.size <= 4096:
        raise ValueError("Use a size from 256 to 4096")
    scene = bpy.context.scene
    original = scene.frame_current, scene.frame_subframe
    frame = sum(original) if opt.frame is None else opt.frame
    if not math.isfinite(frame):
        raise ValueError("Provide a finite frame")
    before = sha(path)
    dirty = bpy.data.is_dirty
    with tempfile.TemporaryDirectory(prefix="views-", dir=dest.parent) as tmp:
        stage = Path(tmp)
        resources = []
        try:
            scene.frame_set(math.floor(frame), subframe=frame - math.floor(frame))
            actual = scene.frame_current + scene.frame_subframe
            if abs(actual - frame) > 1e-6:
                raise ValueError(f"Cannot evaluate frame {frame}, got {actual}")
            report = capture(opt, frame, stage, resources)
            report["evaluated_frame"] = actual
        finally:
            if resources:
                bpy.data.batch_remove(ids=resources)
            scene.frame_set(original[0], subframe=original[1])
        if sha(path) != before:
            raise ValueError("Source changed while rendering. Start a new process.")
        report.update(source=path.name, source_sha256=before, source_dirty=dirty)
        dest.mkdir()
        for shot in report["views"]:
            with (dest / shot["file"]).open("xb") as f:
                f.write((stage / shot["file"]).read_bytes())
        with (dest / "views.json").open("x", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
    print("Eight diagnostic views ready for manual inspection", dest)


if __name__ == "__main__":
    main()
