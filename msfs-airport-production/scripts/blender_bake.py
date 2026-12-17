"""Bake geometric relief from named high meshes to one UV-unwrapped low mesh.
Run in a separate Blender background process on a saved file. No source saves.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_uv(low, layer):
    mesh = low.data
    uv = mesh.uv_layers.get(layer) if layer else mesh.uv_layers.active
    if uv is None:
        raise ValueError("Choose the final unwrapped UV layer on the low mesh")
    mesh.uv_layers.active = uv
    uv.active_render = True
    name = uv.name
    mesh.calc_loop_triangles()
    for tri in mesh.loop_triangles:
        a, b, c = [uv.data[i].uv.copy() for i in tri.loops]
        if not all(0 <= x <= 1 for pt in (a,b,c) for x in pt):
            raise ValueError(f"UV outside 0..1, triangle {tri.index}")
        if tri.area <= 0 or abs((b-a).cross(c-a)) < 1e-12:
            raise ValueError(f"Degenerate surface or UV, triangle {tri.index}")
    # Blender's spatial overlap check treats adjacent UV edges as contacts.
    bpy.context.scene.tool_settings.use_uv_select_sync = False
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        bpy.ops.mesh.reveal()
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.select_all(action="DESELECT")
        if "FINISHED" not in bpy.ops.uv.select_overlap(extend=False):
            raise ValueError("Cannot verify UV overlap")
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')
    if any(p.select for p in mesh.uv_layers[name].data):
        raise ValueError("Overlapping low UVs. Isolate one master tile or unwrap the target.")
    return name


def make_copy(obj, graph, scene, mat):
    if obj.type != 'MESH':
        raise ValueError(f"Not a mesh: {obj.name}")
    ev = obj.evaluated_get(graph)
    mesh = bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=graph)
    if not len(mesh.polygons) or ev.matrix_world.to_3x3().determinant() <= 0:
        raise ValueError(f"Check surface or apply mirror and correct normals: {obj.name}")
    mesh.calc_loop_triangles()
    if not all(math.isfinite(t.area) and t.area > 0 for t in mesh.loop_triangles):
        raise ValueError(f"Invalid triangle on {obj.name}")
    mesh.materials.clear()
    mesh.materials.append(mat)
    for p in mesh.polygons:
        p.material_index = 0
    ob = bpy.data.objects.new("Bake_" + obj.name, mesh)
    scene.collection.objects.link(ob)
    ob.matrix_world = ev.matrix_world.copy()
    return ob


def emission():
    mat = bpy.data.materials.new("Coverage")
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    white = tree.nodes.new("ShaderNodeEmission")
    white.inputs["Color"].default_value = (1,1,1,1)
    tree.links.new(white.outputs[0], tree.nodes.new("ShaderNodeOutputMaterial").inputs["Surface"])
    return mat


def bake(args, output):
    source = bpy.context.scene
    graph = bpy.context.evaluated_depsgraph_get()
    scale = source.unit_settings.scale_length
    names = [args.low, *args.high]
    if len(set(names)) != len(names):
        raise ValueError("High and low object names must be distinct")
    original = [bpy.context.view_layer.objects[name] for name in names]
    scene = bpy.data.scenes.new("IsolatedBake")
    try:
        scene.render.engine = 'CYCLES'
        scene.cycles.device = "CPU"
        scene.cycles.samples = 1
        white, target = emission(), emission()
        low, *high = [make_copy(ob, graph, scene, white if n else target)
                      for n, ob in enumerate(original)]
        bpy.context.window.scene = scene
        bpy.context.view_layer.update()
        low.select_set(True)
        bpy.context.view_layer.objects.active = low
        uv = check_uv(low, args.uv)
        node = target.node_tree.nodes.new("ShaderNodeTexImage")
        target.node_tree.nodes.active = node
        w, h = args.size

        def transfer(kind, projected, margin):
            image = bpy.data.images.new("Bake", width=w, height=h, alpha=False, is_data=True)
            image.colorspace_settings.name = 'Non-Color'
            node.image = image
            for ob in high:
                ob.select_set(projected)
            result = bpy.ops.object.bake(type=kind, use_selected_to_active=projected, uv_layer=uv,
                margin=margin, margin_type='EXTEND', use_clear=True, normal_space='TANGENT',
                normal_g='POS_Y' if args.normal_y == 'positive' else 'NEG_Y',
                cage_extrusion=args.extrusion_m / scale, max_ray_distance=args.ray_m / scale)
            if "FINISHED" not in result:
                raise RuntimeError(f"Cannot bake {kind}")
            return image

        def mask(projected):
            image = transfer("EMIT", projected, 0)
            pixels = np.empty(w*h*4, dtype=np.float32)
            image.pixels.foreach_get(pixels)
            node.image = None
            bpy.data.images.remove(image)
            return pixels[::4] > .5

        active = mask(False)
        hits = mask(True)
        missed = int(np.count_nonzero(active & ~hits))
        count = int(active.sum())
        if not count or missed:
            raise ValueError(f"Projection missing {missed} of {count} UV texels. Check alignment, rays and UV.")
        image = transfer("NORMAL", True, args.margin)
        path = output / "detail_NORM.png"
        image.filepath_raw = str(path)
        image.file_format = 'PNG'
        image.save()
        return dict(result="review", frame=source.frame_current + source.frame_subframe, low=args.low,
                    high=args.high, low_triangles=len(low.data.loop_triangles),
                    high_triangles=sum(len(o.data.loop_triangles) for o in high),
                    uv=uv, size=args.size, margin=args.margin, normal_y=args.normal_y,
                    extrusion_m=args.extrusion_m, ray_m=args.ray_m, target_texels=count,
                    missed_texels=missed, file=path.name, sha256=digest(path),
                    scope="Geometry only. Coverage cannot detect a wrong hit. Review seams, grazing light, "
                          "mip bleed and tangent convention through the export chain.")
    finally:
        bpy.context.window.scene = source
        bpy.data.scenes.remove(scene)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--low", required=True, help="Exact target mesh name in the current view layer")
    p.add_argument("--high", required=True, action="append", help="Exact source mesh name, repeat as needed")
    p.add_argument("--uv")
    p.add_argument("--size", nargs=2, required=True, type=int, metavar=("WIDTH","HEIGHT"))
    p.add_argument("--margin", required=True, type=int, help="Island dilation in pixels")
    p.add_argument("--extrusion-m", required=True, type=float)
    p.add_argument("--ray-m", required=True, type=float)
    p.add_argument("--normal-y", required=True, choices=("positive", "negative"))
    p.add_argument("--out", type=Path, required=True, help="New directory under an existing parent")
    args = p.parse_args(sys.argv[sys.argv.index("--")+1:])
    if not bpy.app.background or not bpy.data.filepath:
        raise ValueError("Use a saved file in an isolated background process")
    if any(n < 8 or n % 4 for n in args.size) or not 0 <= args.margin < min(args.size)/2:
        p.error("Use positive dimensions divisible by 4, min 8, and a valid margin")
    if not (math.isfinite(args.ray_m) and 0 <= args.extrusion_m < args.ray_m):
        p.error("Set 0 <= extrusion < finite ray distance, in metres")
    dest = args.out.absolute()
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest)
    src = Path(bpy.data.filepath).resolve(strict=True)
    sha = digest(src)
    with tempfile.TemporaryDirectory(prefix="normal-", dir=dest.parent) as temp:
        stage = Path(temp)
        report = bake(args, stage)
        if digest(src) != sha:
            raise ValueError("Source changed. Reopen and bake again.")
        report.update(source_sha256=sha, blender=bpy.app.version_string)
        (stage / "bake.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf8")
        dest.mkdir()
        for name in (report["file"], "bake.json"):
            with (dest / name).open("xb") as f:
                f.write((stage / name).read_bytes())
    print("Normal bake ready for review", dest)


if __name__ == "__main__":
    main()
