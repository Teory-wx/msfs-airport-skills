"""Read-only Blender audit for one UV mapping, texture size and visible LOD at a time."""
import argparse
from collections import Counter
import math
from pathlib import Path
import sys

import bpy
import numpy as np

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit_common import Report, run
from blender_probe import pattern, source_digest, triangles, values, vertices


def determinant(uv):
    u, v = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
    return u[:, 0]*v[:, 1] - u[:, 1]*v[:, 0]


def densities(a, b, area, uv, size):
    """Singular values of the map from an orthonormal surface basis to texture pixels."""
    length = np.linalg.norm(a, axis=1)
    x = (a*b).sum(axis=1) / length
    y = 2*area / length
    first = (uv[:, 1]-uv[:, 0]) * size / length[:, None]
    second = ((uv[:, 2]-uv[:, 0]) * size - first*x[:, None]) / y[:, None]
    p, r = first.T
    q, s = second.T
    high = (np.hypot(p+s, q-r) + np.hypot(p-s, q+r)) / 2
    low = abs(determinant(uv)) * math.prod(size) / (2*area*high)
    return low, high


def inspect_slot(opt, report, row, ids, points, uvs):
    start, end, tip = points.transpose(1, 0, 2)
    a, b = end-start, tip-start
    area = np.linalg.norm(np.cross(a, b), axis=1)*.5
    row.update(triangles=len(area), area_m2=float(area.sum()), issues={})

    def flag(name, mask, hard=False):
        if mask.any():
            first = int(ids[np.argmax(mask)])
            row["issues"][name] = dict(triangles=int(mask.sum()), area_m2=float(area[mask].sum()),
                                       first_triangle=first)
            report.add(name, f'{row["object"]} / {row["material"]}, triangle {first}', review=not hard)

    surface = area > 1e-12
    flag("degenerate_surface", ~surface, True)
    if uvs is None:
        flag("missing_uv", np.ones_like(surface), True)
        return
    if not np.isfinite(uvs).all():
        raise ValueError(f'Non-finite UV in {row["object"]}')
    signed = determinant(uvs)
    valid = surface & (abs(signed) > 1e-12)
    flag("collapsed_uv", surface & ~valid, True)
    if opt.mode == "atlas":
        flag("outside_atlas", ((uvs < -1e-6) | (uvs > 1+1e-6)).any(axis=(1, 2)))
    if opt.fp16:
        with np.errstate(over="ignore"):
            quantized = uvs.astype(np.float16).astype(float)
        finite = np.isfinite(quantized).all(axis=(1, 2))
        flag("fp16_overflow", ~finite)
        quantized[~finite] = 0
        det = determinant(quantized)
        flag("fp16_collapse", valid & finite & (det == 0))
        flag("fp16_flip", valid & finite & (det*signed < 0))
    if not valid.any():
        return
    low, high = densities(a[valid], b[valid], area[valid], uvs[valid], opt.size)
    ratio = high/low
    row.update(min_px_per_m=float(low.min()), max_px_per_m=float(high.max()),
               max_stretch=float(ratio.max()), worst_stretch_triangle=int(ids[valid][ratio.argmax()]))
    for key, threshold, values_, compare in (
        ("undersampled", opt.min_density, low, np.less),
        ("oversampled", opt.max_density, high, np.greater),
        ("stretched", opt.max_stretch, ratio, np.greater),
    ):
        if threshold is not None:
            mask = np.zeros_like(valid)
            # Avoid false flags at the exact project limit after float32 mesh transforms.
            mask[valid] = compare(values_, threshold) & ~np.isclose(values_, threshold, rtol=1e-6, atol=0)
            flag(key, mask)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, nargs=2, required=True, metavar=("WIDTH", "HEIGHT"))
    parser.add_argument("--mode", choices=("tile", "atlas"), required=True)
    parser.add_argument("--uv", help="UV layer name, defaults to active")
    parser.add_argument("--include", default=".", help="Object name regex")
    parser.add_argument("--material", default=".", help="Material name regex, use <none> for empty slots")
    parser.add_argument("--collection")
    parser.add_argument("--min-density", type=float, help="Minimum pixels/m along the sparsest axis")
    parser.add_argument("--max-density", type=float, help="Maximum pixels/m along the densest axis")
    parser.add_argument("--max-stretch", type=float, help="Maximum ratio of principal densities")
    parser.add_argument("--max-triangles", type=int, help="Expanded matching triangle budget")
    parser.add_argument("--fp16", action="store_true", help="Simulate binary16 UV rounding")
    parser.add_argument("--out", help="New JSON report")
    opt = parser.parse_args(sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else [])
    limits = (*opt.size, opt.min_density, opt.max_density, opt.max_stretch, opt.max_triangles)
    if any(x is not None and (not math.isfinite(x) or x <= 0) for x in limits):
        raise ValueError("Sizes and limits must be positive and finite")
    if (opt.min_density and opt.max_density and opt.min_density > opt.max_density) or (
            opt.max_stretch and opt.max_stretch < 1):
        raise ValueError("Check density range and stretch ratio >= 1")
    rep = Report("Evaluated mesh triangles per matching object and slot at the current frame. "
                 "Uses raw UVs and the stated size, without shader transforms, texture lookup or generated instances. "
                 "Area percentages count whole affected triangles and may overlap. No UV overlap or draw call test.")
    scene = bpy.context.scene
    scale = scene.unit_settings.scale_length
    graph = bpy.context.evaluated_depsgraph_get()
    names, mats = pattern(opt.include), pattern(opt.material)
    members = set(bpy.data.collections[opt.collection].all_objects) if opt.collection else None
    rows, sources, materials = [], set(), set()
    before = source_digest()
    for obj in bpy.context.view_layer.objects:
        if obj.type != "MESH" or not names.search(obj.name) or (members is not None and obj not in members):
            continue
        ob = obj.evaluated_get(graph)
        mesh = ob.to_mesh(preserve_all_data_layers=True, depsgraph=graph)
        try:
            faces = triangles(mesh)
            if not len(faces):
                continue
            xyz = vertices(mesh, ob.matrix_world, scale)
            if not np.isfinite(xyz).all():
                raise ValueError(f"Non-finite position in {obj.name}")
            loops = values(mesh.loop_triangles, "loops", 3, np.int32)
            slots = values(mesh.loop_triangles, "material_index", 1, np.int32).ravel()
            layer = mesh.uv_layers.get(opt.uv) if opt.uv else mesh.uv_layers.active
            uv = values(layer.data, "uv", 2, np.float32).astype(float) if layer else None
            for s in np.unique(slots):
                mat = ob.material_slots[int(s)].material if s < len(ob.material_slots) else None
                name = mat.name if mat else "<none>"
                if not mats.search(name):
                    continue
                ids = np.flatnonzero(slots == s)
                row = dict(object=obj.name, mesh=obj.data.name, slot=int(s), material=name,
                           uv=layer.name if layer else None)
                inspect_slot(opt, rep, row, ids, xyz[faces[ids]], uv[loops[ids]] if layer else None)
                rows.append(row)
                sources.add(obj.data.as_pointer())
                if mat:
                    materials.add(mat.as_pointer())
        finally:
            ob.to_mesh_clear()
    if not rows:
        raise ValueError("No matching triangles in this view layer")
    if before != source_digest():
        raise ValueError("Source changed during inspection")
    area = sum(r["area_m2"] for r in rows)
    count = sum(r["triangles"] for r in rows)
    if opt.max_triangles and count > opt.max_triangles:
        rep.add("triangle_budget", f"{count} > {opt.max_triangles}", review=True)
    affected = Counter()
    for row in rows:
        for key, item in row["issues"].items():
            affected[key] += item["area_m2"]
    rep.data.update(source_sha256=before, scene=scene.name, frame=scene.frame_current+scene.frame_subframe,
                    options={k:v for k,v in vars(opt).items() if k != "out"}, metres_per_unit=scale,
                    mesh_objects=len({r["object"] for r in rows}), source_mesh_datablocks=len(sources),
                    distinct_materials=len(materials), used_object_slots=len(rows), triangles=count,
                    area_m2=area, affected_area_pct={k:100*v/area if area else None for k,v in affected.items()},
                    objects=rows)
    return rep.finish(opt.out)


if __name__ == "__main__":
    if run(main):
        raise RuntimeError("UV audit failed. See JSON or Blender log.")
