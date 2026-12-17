"""Build a new Blender study from a module plan and local row placements. Run in background mode."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sys

import bpy

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from audit_common import load_json, number
from module_geometry import mast, bay
from asset_plan import canonical_values

BUILDERS = {"apron.mast": mast, "terminal.bay": bay}
# Linear RGBA. These are Blender preview materials. SDK slots and lights are separate.
SURFACES = {
    "metal": ((.39, .45, .51, 1.), .76, .36),
    "dark": ((.051, .084, .113, 1.), .57, .32),
    "rubber": ((.014, .019, .022, 1.), 0., .62),
    "glass": ((.085, .23, .31, .40), .19, .14),
    "light": ((.92, .90, .81, 1.), .15, .22),
    "concrete": ((.37, .36, .33, 1.), 0., .86),
}


def material(role):
    colour, metallic, roughness = SURFACES[role]
    mat = bpy.data.materials.new("Study_" + role)
    mat.use_nodes = True
    mat.diffuse_color = colour
    mat.metallic, mat.roughness = metallic, roughness
    node = next(n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
    for key, value in (("Base Color", colour), ("Metallic", metallic), ("Roughness", roughness),
                       ("Alpha", colour[3])):
        node.inputs[key].default_value = value
    if role == "light" and "Emission Color" in node.inputs:
        node.inputs["Emission Color"].default_value = colour
        node.inputs["Emission Strength"].default_value = .8
    mat["role"] = role
    return mat


def vector3(values):
    if not isinstance(values, (tuple, list)) or len(values) != 3:
        raise ValueError("Expected [x,y,z] in local metres")
    return tuple(number(v) for v in values)


def prepare(plan, layout, *, lod=0):
    site = plan["sites"][layout["site"]]
    if plan["format"] != 1 or not layout["rows"]:
        raise ValueError("Use a version 1 asset plan with at least one layout row")
    catalogue = {}
    for group, spec in site["groups"].items():
        if spec["type"].casefold() != "modellib":
            continue
        for item in spec["assets"]:
            k = item["module"], item["variant"]
            if k in catalogue:
                raise ValueError(f"Repeated variant {k}")
            catalogue[k] = group, item
    geometry, rows, occupied = {}, [], set()
    for row in layout["rows"]:
        k = row["module"], row["variant"]
        if k not in catalogue or k[0] not in BUILDERS:
            raise ValueError(f"Missing or unsupported ModelLib variant {k}")
        group, item = catalogue[k]
        mod = plan["modules"][k[0]]
        if mod["scope"] not in ("shared", site["icao"]):
            raise ValueError(f"Invalid module scope {k}")
        params = canonical_values(item["params"])
        signature = (k[0], json.dumps(params, sort_keys=True, allow_nan=False))
        if signature not in geometry:
            geometry[signature] = BUILDERS[k[0]](**params, lod=lod)
            missing = set(mod.get("anchors", [])) - geometry[signature][1].keys()
            if missing:
                raise ValueError(f"Unresolved anchors for {k}: {sorted(missing)}")
        origin, step = vector3(row["origin_m"]), vector3(row.get("step_m", [0, 0, 0]))
        yaw = math.radians(number(row.get("yaw_deg", 0)))
        count = row.get("count", 1)
        if type(count) is not int or count < 1:
            raise ValueError(f"Invalid row count for {k}")
        for index in range(count):
            pos = tuple(x + index * dx for x, dx in zip(origin, step))
            if (signature, pos) in occupied:
                raise ValueError(f"Duplicate module at {pos}")
            occupied.add((signature, pos))
            rows.append((k, group, item, signature, pos, yaw))
    return site, geometry, rows


def build(plan, layout, *, lod=0):
    """Append instances to the current scene. Meshes are shared within this invocation."""
    site, geometry, rows = prepare(plan, layout, lod=lod)
    scene = bpy.context.scene
    if scene.unit_settings.scale_length != 1:
        raise ValueError("One Blender unit must equal one metre")
    scene.unit_settings.system = "METRIC"
    assemblies = bpy.data.collections.new(layout["site"] + " | Modules")
    scene.collection.children.link(assemblies)
    materials, assets, groups = {}, {}, {}
    for signature, (parts, anchors) in geometry.items():
        meshes = []
        for name, role, vertices, faces in parts:
            if role not in materials:
                materials[role] = material(role)
            mesh = bpy.data.meshes.new(signature[0] + "." + name)
            mesh.from_pydata(vertices, [], faces)
            if mesh.validate(verbose=False) or not len(mesh.polygons):
                raise ValueError(f"Invalid geometry {name}")
            mesh.materials.append(materials[role])
            mesh.update()
            # Independent planar faces at a metre scale for tiling studies, no baked lightmap atlas.
            uv = mesh.uv_layers.new(name="Study_Metre")
            for poly in mesh.polygons:
                axis = max(range(3), key=lambda i: abs(poly.normal[i]))
                u, v = ((1, 2), (0, 2), (0, 1))[axis]
                sign = (1 if poly.normal[axis] >= 0 else -1) * (-1 if axis == 1 else 1)
                # Each polygon is one tiling island. Remove whole periods only:
                # distant details gain UV precision without changing the pattern.
                du, dv = round(poly.center[u]), round(poly.center[v])
                for loop_idx in poly.loop_indices:
                    co = mesh.vertices[mesh.loops[loop_idx].vertex_index].co
                    uv.data[loop_idx].uv = sign * (co[u]-du), co[v]-dv
            meshes.append((name, mesh))
        assets[signature] = meshes, anchors

    roots = []
    for k, group, item, signature, pos, yaw in rows:
        if group not in groups:
            groups[group] = bpy.data.collections.new(group)
            assemblies.children.link(groups[group])
        collection = groups[group]
        key = f"{k[0]}.{k[1]}.{len(roots)+1:03}"
        root = bpy.data.objects.new(key, None)
        root.empty_display_type, root.empty_display_size = "PLAIN_AXES", .3
        collection.objects.link(root)
        roots.append(root)
        root.location = pos
        root.rotation_euler.z = yaw
        root["module"], root["variant"] = k
        root["lod"] = lod
        root["site"], root["group"] = site["icao"], group
        root["revision"] = plan["modules"][k[0]]["revision"]
        root["params_json"] = signature[1]
        if "guid" in item:
            root["planned_guid"] = item["guid"]
        meshes, anchors = assets[signature]
        for name, xyz in anchors.items():
            root["anchor_" + name] = vector3(xyz)
        for name, mesh in meshes:
            part = bpy.data.objects.new(key + "." + name, mesh)
            collection.objects.link(part)
            part.parent = root
    bpy.context.view_layer.update()
    return roots


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--plan", type=Path, default=HERE.parent / "assets/airport-plan.json")
    cli.add_argument("--layout", type=Path, default=HERE.parent / "assets/module-layout.json")
    cli.add_argument("--lod", choices=(0, 1, 2), type=int, default=0,
                     help="Build one level only: 0 detailed, 1 intermediate, 2 silhouette")
    cli.add_argument("--out", type=Path, required=True, help="New .blend file, outside the SDK asset directories")
    args = cli.parse_args(sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else [])
    if not bpy.app.background or bpy.data.filepath or "--factory-startup" not in sys.argv:
        raise ValueError("Use --background --factory-startup without an input file")
    dest = args.out.absolute()
    if dest.exists() or dest.is_symlink() or dest.suffix.casefold() != ".blend" or not dest.parent.is_dir():
        raise ValueError("Choose an unused .blend path under an existing directory")
    plan, layout = load_json(args.plan), load_json(args.layout)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    roots = build(plan, layout, lod=args.lod)
    counts = Counter((r["module"], r["variant"]) for r in roots)
    for g in plan["sites"][layout["site"]]["groups"].values():
        for a in g["assets"]:
            k = a["module"], a["variant"]
            if k in counts and "instances" in a and counts[k] != a["instances"]:
                print("Partial layout", k, "built", counts[k], "plan", a["instances"])
    # Frame the study in solid mode with material colours, without adding a camera to the asset group.
    from mathutils import Vector
    bounds = [obj.matrix_world @ Vector(pt) for obj in bpy.context.scene.objects
              if obj.type == "MESH" for pt in obj.bound_box]
    lo, hi = (Vector([fn(p[i] for p in bounds) for i in range(3)]) for fn in (min, max))
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                view = area.spaces.active
                view.overlay.show_extras = False
                view.shading.color_type = "MATERIAL"
                view.shading.show_cavity = True
                view.region_3d.view_location = (lo + hi) * .5
                view.region_3d.view_distance = (hi - lo).length * 1.28
                view.region_3d.view_rotation = Vector((-.40, 1., -.33)).to_track_quat("-Z", "Y")
    nroots, meshes = len(roots), len(bpy.data.meshes)
    triangles = sum(len(c.data.loop_triangles) for r in roots for c in r.children)
    print("Instances", nroots, "shared mesh datablocks", meshes, "LOD", args.lod, "triangles", triangles)
    if "FINISHED" not in bpy.ops.wm.save_as_mainfile(filepath=str(dest), compress=True):
        raise RuntimeError("Failed to save")
    bpy.ops.wm.open_mainfile(filepath=str(dest), load_ui=False, use_scripts=False)
    saved = [o for o in bpy.context.scene.objects if o.type == "EMPTY" and "module" in o]
    if (len(saved) != nroots or len(bpy.data.meshes) != meshes
            or not all(o.children and o.get("lod") == args.lod for o in saved)):
        raise RuntimeError("Readback failed")
    print("Readback OK", nroots, "instances,", meshes, "mesh datablocks")


if __name__ == "__main__":
    main()
