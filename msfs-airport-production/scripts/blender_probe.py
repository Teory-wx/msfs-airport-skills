"""Run inside Blender with -b file.blend --python-exit-code 2 -P blender_probe.py -- [options].
Read evaluated polygon meshes and explicitly selected pairs. No export, save or material edits.
"""
import argparse
from itertools import combinations
from collections import Counter
import hashlib
import math
from pathlib import Path
import re
import sys
import bpy
import numpy as np
from mathutils.bvhtree import BVHTree
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit_common import Report, run


def source_digest():
    if not bpy.data.filepath:
        return None
    result = hashlib.sha256()
    with Path(bpy.data.filepath).open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            result.update(block)
    return result.hexdigest()


def pattern(expr):
    try:
        return re.compile(expr, re.I)
    except re.error as exc:
        raise ValueError(f"Bad object pattern {expr}: {exc}") from exc


def values(items, field, width, dtype):
    data = np.empty(len(items)*width, dtype=dtype)
    items.foreach_get(field, data)
    return data.reshape(-1, width)


def vertices(mesh, matrix, scale):
    xyz = values(mesh.vertices, "co", 3, np.float32)
    mat = np.asarray(matrix, dtype=float)
    return (xyz @ mat[:3, :3].T + mat[:3, 3]) * scale


def triangles(mesh):
    mesh.calc_loop_triangles()
    return values(mesh.loop_triangles, "vertices", 3, np.int32)


def collapsed_faces(points, faces):
    total, first = 0, None
    for i in range(0, len(faces), 50000):
        a, b, c = points[faces[i:i+50000]].transpose(1, 0, 2)
        indices = np.flatnonzero(np.linalg.norm(np.cross(b-a, c-a), axis=1) < 2e-12)
        if len(indices) and first is None:
            first = i + int(indices[0])
        total += len(indices)
    return total, first


def evaluate(obj, graph, scale, audit=False, diagnostics=None):
    ob = obj.evaluated_get(graph)
    mesh = ob.to_mesh()
    try:
        p = vertices(mesh, ob.matrix_world, scale)
        t = triangles(mesh)
        if not len(p) or not len(t) or not np.isfinite(p).all():
            raise ValueError(f"{obj.name} has no evaluated surface or has a non-finite position")
        if not audit:
            return p, t
        idx = values(mesh.loops, "edge_index", 1, np.int32).ravel()
        edge_faces = np.bincount(idx, minlength=len(mesh.edges))
        count = dict(vertices=len(p), triangles=len(t), loose_edges=int((edge_faces == 0).sum()),
                     boundary_edges=int((edge_faces == 1).sum()), multi_face_edges=int((edge_faces > 2).sum()),
                     uv_layers=len(mesh.uv_layers), material_slots=len(mesh.materials))
        # Each edge shared by two faces should be traversed once in each direction.
        starts = values(mesh.loops, "vertex_index", 1, np.int32).ravel()
        edge_v = values(mesh.edges, "vertices", 2, np.int32)
        forwards = np.bincount(idx[starts == edge_v[idx, 0]], minlength=len(mesh.edges))
        count["inconsistent_winding_edges"] = int(((edge_faces == 2) & (forwards != 1)).sum())
        count["near_zero_area"] = collapsed_faces(p, t)[0]
        # Detect coincident triangles even when shading splits their vertices.
        # Quantization to 1 micrometre can merge deliberate micro-details.
        welded = np.unique(np.rint(p*1e6).astype(np.int64), axis=0, return_inverse=True)[1].reshape(-1)
        tv = welded[t]
        unique, index, inv = np.unique(np.sort(tv, axis=1), axis=0,
                                      return_index=True, return_inverse=True)
        count["coincident_triangles"] = len(t)-len(unique)
        # Opposite winding is common at a two-piece rail end cap. Flag both
        # orientations but retain the evidence to distinguish painted duplicates.
        if count["coincident_triangles"]:
            inv = inv.reshape(-1)
            flip = ((tv[:, 0]>tv[:, 1]) ^ (tv[:, 0]>tv[:, 2]) ^ (tv[:, 1]>tv[:, 2]))
            extra = index[inv] != np.arange(len(t))
            count["opposite_winding_matches"] = int((extra & (flip != flip[index[inv]])).sum())
            count["same_winding_matches"] = int(extra.sum())-count["opposite_winding_matches"]
            if diagnostics is not None:
                def material(i):
                    slot = mesh.loop_triangles[int(i)].material_index
                    if slot < len(mesh.materials) and mesh.materials[slot]:
                        return mesh.materials[slot].name
                    return None
                for i in np.flatnonzero(extra)[:24]:
                    j = index[inv[i]]
                    tri = p[t[i]]
                    diagnostics.append(dict(object=obj.name, indices=[int(j), int(i)],
                        materials=[material(j), material(i)], opposite=bool(flip[i] != flip[j]),
                        bounds_m=np.array([tri.min(0), tri.max(0)]).round(7).tolist()))
        count["active_uv_collapsed"] = 0
        if mesh.uv_layers.active:
            uv = values(mesh.uv_layers.active.data, "uv", 2, np.float32).astype(float)
            if not np.isfinite(uv).all():
                raise ValueError(f"Non-finite UV coordinates in {obj.name}")
            corners = values(mesh.loop_triangles, "loops", 3, np.int32)
            for i in range(0, len(t), 50000):
                a, b, c = uv[corners[i:i+50000]].transpose(1, 0, 2)
                v, w = b-a, c-a
                count["active_uv_collapsed"] += int((abs(v[:, 0]*w[:, 1]-v[:, 1]*w[:, 0]) < 1e-12).sum())
        count["negative_determinant"] = ob.matrix_world.to_3x3().determinant() < 0
        return count
    finally:
        ob.to_mesh_clear()


def get_sequence(spec, current):
    if spec is None:
        return [float(current)]
    parts = list(map(float, spec.split(":")))
    if not all(map(math.isfinite, parts)):
        raise ValueError("Nonfinite frame")
    if len(parts) == 1:
        return parts
    if len(parts) != 3 or parts[2] <= 0 or parts[1] < parts[0]:
        raise ValueError("Use frame or start:end:positive_step with start <= end")
    start, end, step = parts
    steps = int(math.floor((end-start)/step))
    seq = [start + step*i for i in range(steps+1)]
    if end-seq[-1] > 1e-8:
        seq.append(end)
    return seq


def set_frame(sc, f):
    frame = math.floor(f)
    sc.frame_set(frame, subframe=f-frame)
    if abs(sc.frame_current + sc.frame_subframe - f) > 1e-6:
        raise ValueError(f"Cannot evaluate requested frame {f}")
    return bpy.context.evaluated_depsgraph_get()


def topology(meshes, graph, scale, report, detail):
    stats, rows, mats, source_meshes = Counter(), [], set(), set()
    # Linked unmodified meshes share topology. Local UVs and index topology
    # can be counted once if the instance transform has the same metric.
    cache, diagnostics = {}, []
    for ob in meshes:
        source_meshes.add(ob.data.as_pointer())
        mats.update(s.material for s in ob.material_slots if s.material is not None)
        m = np.asarray(ob.evaluated_get(graph).matrix_world)[:3, :3]
        signature = (ob.data.as_pointer(), tuple(np.round((m.T @ m).flatten(), 8)), np.linalg.det(m) < 0)
        reuse = not ob.modifiers and ob.data.shape_keys is None
        if reuse and signature in cache:
            row = cache[signature]
        else:
            row = evaluate(ob, graph, scale, audit=True, diagnostics=diagnostics if detail else None)
            if reuse:
                cache[signature] = row
            for field in ("near_zero_area", "coincident_triangles", "multi_face_edges", "loose_edges",
                          "boundary_edges", "inconsistent_winding_edges", "negative_determinant", "active_uv_collapsed"):
                if row[field]:
                    report.add(field, f"{ob.name} ({row[field]})", review=True)
        stats.update(row)
        if not row["uv_layers"]:
            stats["objects_without_uv"] += 1
        rows.append({"object": ob.name, **row})
    images = {}
    for mat in mats:
        if not mat.use_nodes or not mat.node_tree:
            continue
        for n in mat.node_tree.nodes:
            im = getattr(n, "image", None)
            if im is None or im.name in images:
                continue
            item = dict(pixels=list(im.size), source=im.source, color_space=im.colorspace_settings.name,
                        packed=bool(im.packed_file))
            if im.source == "FILE" and not im.packed_file:
                path = bpy.path.abspath(im.filepath, library=im.library)
                if not Path(path).is_file():
                    report.add("missing_image", im.name)
            images[im.name] = item
    rows.sort(key=lambda t: t["triangles"], reverse=True)
    if detail:
        report.data["coincident_examples"] = diagnostics
    report.data.update(mesh_objects=len(meshes), source_mesh_datablocks=len(source_meshes),
                       totals_including_linked_objects=dict(stats), distinct_materials=len(mats),
                       image_nodes_by_image=images, objects=rows if detail else rows[:12])


class AllPairs:
    """Iterate afresh for each sample without keeping a quadratic list in memory."""
    def __init__(self, objects):
        self.objects = objects

    def __len__(self):
        return len(self.objects) * (len(self.objects)-1) // 2

    def __iter__(self):
        return combinations(self.objects, 2)


def matches(objects, pair_specs):
    wanted = {}
    for left, right in pair_specs:
        groups = []
        for term in (left, right):
            rx = pattern(term)
            group = [ob for ob in objects if rx.search(ob.name)]
            if not group:
                raise ValueError(f"No selected mesh matches {term!r}")
            groups.append(group)
        if set(groups[0]) & set(groups[1]):
            raise ValueError("Pair groups overlap. Use disjoint object-name expressions.")
        for a in groups[0]:
            for b in groups[1]:
                wanted[tuple(sorted((a.name, b.name)))] = a, b
    return list(wanted.values())


def strict_crossing(a, b, epsilon):
    """Return a point inside both triangles, excluding edge touches and parallel planes."""
    na, nb = (np.cross(t[1] - t[0], t[2] - t[0]) for t in (a, b))
    la, lb = np.linalg.norm(na), np.linalg.norm(nb)
    if min(la, lb) < 2e-12:
        return None
    na /= la
    nb /= lb
    da, db = (a - b[0]) @ nb, (b - a[0]) @ na
    if any(d.min() >= -epsilon or d.max() <= epsilon for d in (da, db)):
        return None
    axis = np.cross(na, nb)
    axis /= np.linalg.norm(axis)

    def section(triangle, distance):
        # The plane cuts through the interior. Endpoints are on its edges.
        ends = []
        for i, v in enumerate(distance):
            u = distance[i-1]
            if v == 0:
                ends.append(triangle[i])
            elif u * v < 0:
                ends.append(triangle[i] + (triangle[i-1] - triangle[i]) * (v / (v-u)))
        return sorted(ends, key=lambda p: float((p - a[0]) @ axis))

    x, y = section(a, da)
    z, w = section(b, db)
    lo = x if (x-z) @ axis > 0 else z
    hi = y if (y-w) @ axis < 0 else w
    if (hi-lo) @ axis > epsilon:
        return (lo+hi)*0.5
    return None


def self_crossing(tree, points, faces, epsilon):
    """Find one reproducible non-neighbour crossing per object and frame."""
    for i, j in tree.overlap(tree):
        if i >= j or not set(faces[i]).isdisjoint(faces[j]):
            continue
        hit = strict_crossing(points[faces[i]], points[faces[j]], epsilon)
        if hit is not None:
            return (i, j), hit
    return None


def closed_components(faces, vertex_count):
    """Require two oppositely directed uses of every edge, without welding seams."""
    start = faces.ravel().astype(np.int64)
    end = faces[:, [1, 2, 0]].ravel().astype(np.int64)
    if len(start) % 2 or np.any(start == end):
        return None
    key = np.minimum(start, end)*vertex_count + np.maximum(start, end)
    perm = key.argsort()
    left, right = perm[::2], perm[1::2]
    if (np.any(start[left] != end[right]) or np.any(start[right] != end[left])
            or np.any(key[left[1:]] == key[left[:-1]])):
        return None
    # Keep a witness triangle for each edge-connected shell, including pieces
    # joined into one mesh but not connected to its first triangle.
    parent = list(range(len(faces)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in zip((left//3).tolist(), (right//3).tolist()):
        parent[root(a)] = root(b)
    return np.unique([root(i) for i in range(len(parent))], return_inverse=True)


def winding_number(points, faces, p):
    """Oriented solid angle around p. A reversed cavity cancels its outer shell."""
    angle = 0.
    for offset in range(0, len(faces), 16384):
        tri = points[faces[offset:offset+16384]] - p
        a, b, c = (tri / np.linalg.norm(tri, axis=2, keepdims=True)).transpose(1, 0, 2)
        det = np.einsum("ij,ij->i", a, np.cross(b, c))
        dot = 1 + np.sum(a*b + b*c + c*a, axis=1)
        angle += float(np.arctan2(det, dot).sum())
    return abs(angle / (2*math.pi))


def containment(a, b, sample, trees, cache, epsilon):
    """Only called for overlapping bounds with disjoint triangle surfaces."""
    witnesses = {}
    for obj in (a, b):
        points, faces, _ = sample[obj]
        if obj not in cache or not np.array_equal(cache[obj][0], faces) or cache[obj][1] != len(points):
            cache[obj] = (faces, len(points), closed_components(faces, len(points)))
        labels = cache[obj][2]
        if labels is None:
            return "volume_unverified", [a, b], None, None, f"{obj.name}: open, nonmanifold or inconsistent winding"
        ids, component = labels
        x, y, z = points[faces].transpose(1, 0, 2)
        normals = np.cross(y-x, z-x)
        area2 = np.linalg.norm(normals, axis=1)
        if np.any(area2 < 2e-12):
            return "volume_unverified", [a, b], None, None, f"{obj.name}: degenerate surface"
        # Double-sided sheets can pass the edge test but enclose zero volume.
        # Use an origin on each shell to avoid cancellation in distant scenes.
        volume6 = np.einsum("ij,ij->i", x-x[ids][component], normals)
        if np.any(abs(np.bincount(component, weights=volume6)) <=
                  epsilon*np.bincount(component, weights=area2)):
            return "volume_unverified", [a, b], None, None, f"{obj.name}: flat or unresolved shell volume"
        witnesses[obj] = ids

    uncertain = None
    for inner, outer in ((a, b), (b, a)):
        points, faces, _ = sample[inner]
        vertices, shell, (low, high) = sample[outer]
        for i in witnesses[inner]:
            p = points[faces[i]].mean(0)
            if np.any(p < low-epsilon) or np.any(p > high+epsilon):
                continue
            _, _, j, d = trees[outer].find_nearest(p.tolist())
            ids = [int(i), j]
            if d is None or d <= epsilon:
                uncertain = "volume_unverified", [inner, outer], ids, p, "near boundary"
                continue
            n = winding_number(vertices, shell, p)
            if abs(n-1) < 1e-5:
                return "volume_containment", [inner, outer], ids, p, "inner shell inside outer solid"
            if not n < 1e-5:
                uncertain = "volume_unverified", [inner, outer], ids, p, f"ambiguous winding {n:.6g}"
    return uncertain


def motion(sc, objects, pairs, frames, scale, loop, contact, report, check_volume=False, check_self=False):
    cache = {}
    trajectory = {}
    tested = candidates = hit_frames = touches = boundary_hits = 0
    contacts = {}
    max_delta = 0.
    components, examples = {}, []
    inside = unresolved = self_hits = volume_tests = degenerate = 0

    def example(kind, obs, ids, p=None, reason=None):
        if len(examples) < 60:
            examples.append(dict(kind=kind, frame=f, objects=[ob.name for ob in obs], triangles=ids,
                                 point_m=p.round(8).tolist() if p is not None else None, reason=reason))

    for index, f in enumerate(frames):
        graph = set_frame(sc, f)
        sample = {}
        for obj in objects:
            xyz, faces = evaluate(obj, graph, scale)
            box = (xyz.min(axis=0), xyz.max(axis=0))
            sample[obj] = (xyz, faces, box)
            if index == 0:
                if loop:
                    cache[obj] = xyz
                trajectory[obj.name] = [box[0].copy(), box[1].copy()]
            bounds = trajectory[obj.name]
            np.minimum(bounds[0], box[0], out=bounds[0])
            np.maximum(bounds[1], box[1], out=bounds[1])
            if loop and index == len(frames)-1:
                if xyz.shape != cache[obj].shape:
                    report.add("loop_vertex_count", obj.name)
                else:
                    gap = float(np.max(np.linalg.norm(xyz-cache[obj], axis=1)))
                    max_delta = max(max_delta, gap)
                    if gap > loop:
                        report.add("loop_endpoint", f"{obj.name}, {gap:.8f} m > {loop:g} m")
        trees = {}

        def tree(ob):
            if ob not in trees:
                v, t, _ = sample[ob]
                trees[ob] = BVHTree.FromPolygons(v.tolist(), t.tolist(), all_triangles=True)
            return trees[ob]

        # BVH coordinates use single precision. Keep near-boundary cases out
        # of strict volume conclusions when far from the local origin.
        epsilon = {o: max(1e-7, float(np.abs(sample[o][2]).max())*2*np.finfo(np.float32).eps)
                   for o in objects} if check_self or check_volume else {}
        if check_self:
            for ob in objects:
                xyz, faces, _ = sample[ob]
                collapsed, first = collapsed_faces(xyz, faces)
                if collapsed:
                    degenerate += 1
                    if index > 0:  # Initial degeneracies were already reported by topology().
                        report.add("sampled_degenerate_surface", f"frame {f:g} {ob.name}, {collapsed} faces", review=True)
                    example("sampled_degenerate_surface", [ob], [first], xyz[faces[first]].mean(0))
                hit = self_crossing(tree(ob), xyz, faces, epsilon[ob])
                if hit is not None:
                    self_hits += 1
                    ids, p = hit
                    report.add("self_intersection", f"frame {f:g} {ob.name}, triangles {ids}")
                    example("self_intersection", [ob], ids, p)

        for a, b in pairs:
            tested += 1
            low, high = sample[a][2]
            other_low, other_high = sample[b][2]
            if (high < other_low).any() or (other_high < low).any():
                continue
            candidates += 1
            overlap = tree(a).overlap(tree(b))
            if overlap:
                # BVH includes contacts on seams. Confirm actual interior crossings
                # when checking solids. Any uncertain hit still needs a disposition.
                if check_volume:
                    va, fa, _ = sample[a]
                    vb, fb, _ = sample[b]
                    for i, j in overlap:
                        point = strict_crossing(va[fa[i]], vb[fb[j]], max(epsilon[a], epsilon[b]))
                        if point is not None:
                            hit_frames += 1
                            example("surface_intersection", [a, b], [i, j], point)
                            report.add("surface_intersection", f"frame {f:g} {a.name} / {b.name}, triangles {i}, {j}")
                            break
                    else:
                        point = None
                    if point is not None:
                        continue
                # A narrow overlap of two solid outer bounds puts an upper
                # bound on their common extent along one world axis. It does
                # not measure penetration depth. Never waive thin sheets.
                common = np.minimum(high, other_high)-np.maximum(low, other_low)
                axis = int(np.argmin(common))
                extent = float(common[axis])
                solid_span = min((high-low)[axis], (other_high-other_low)[axis])
                if extent <= (contact or 0.) and solid_span > (contact or 0.):
                    reason = f"{a.name} / {b.name} axis {'XYZ'[axis]}"
                    row = contacts.setdefault(reason, dict(samples=0, first_frame=f, max_common_extent_m=0.0))
                    row["samples"] += 1
                    row["max_common_extent_m"] = max(extent, row["max_common_extent_m"])
                    touches += 1
                    example("inspect_contact_band", [a, b], overlap[0], reason=reason)
                    continue
                if check_volume:
                    boundary_hits += 1
                    example("check_surface_contact", [a, b], overlap[0])
                    report.add("check_surface_contact",
                               f"frame {f:g} {a.name} / {b.name}, first {overlap[0]}. Inspect by section",
                               review=True)
                    continue
                hit_frames += 1
                example("surface_intersection", [a, b], overlap[0])
                report.add("surface_intersection", f"frame {f:g} {a.name} / {b.name}, {len(overlap)} triangle pairs, first {overlap[0]}")
            elif check_volume:
                volume_tests += 1
                hit = containment(a, b, sample, trees, components, max(epsilon[a], epsilon[b]))
                if hit is None:
                    continue
                kind, obs, ids, p, reason = hit
                review = kind == "volume_unverified"
                unresolved += int(review)
                inside += int(not review)
                example(kind, obs, ids, p, reason)
                report.add(kind, f"frame {f:g} {obs[0].name} / {obs[1].name}: {reason}", review=review)
    for name, row in contacts.items():
        report.add("inspect_contact_band", f"{name} {row}", review=True)
    report.data["motion"] = dict(first=frames[0], last=frames[-1], samples=len(frames),
        sample_frames=frames, containment_enabled=check_volume, containment_pair_samples=volume_tests,
        contained_pair_samples=inside, containment_uncertain_samples=unresolved,
        self_intersections_enabled=check_self, self_intersecting_object_samples=self_hits,
        degenerate_object_samples=degenerate, collision_examples=examples,
        pairs=len(pairs), pair_samples=tested, broad_phase_candidates=candidates,
        intersecting_pair_samples=hit_frames+touches+boundary_hits, contact_band_m=contact,
        unresolved_surface_contacts=boundary_hits,
        contact_band_samples=touches, contact_details=contacts,
        outside_band_intersections=hit_frames, loop_max_distance_m=max_delta if loop else None,
        sampled_bounds_m={n: np.asarray(row).round(6).tolist() for n, row in trajectory.items()})


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("--include", default=".", help="Object-name regular expression, case insensitive")
    a.add_argument("--collection", help="Exact name, including nested objects")
    a.add_argument("--frames", help="One frame or inclusive start:end:step. Fractions supported.")
    comparison = a.add_mutually_exclusive_group()
    comparison.add_argument("--all-pairs", action="store_true", help="Every pair of selected meshes. Use on local assemblies")
    comparison.add_argument("--pair", nargs=2, action="append", default=[], metavar=("GROUP_A", "GROUP_B"),
                   help="Compare each mesh with a mesh in the other disjoint regex group")
    a.add_argument("--containment", action="store_true",
                   help="With --pair or --all-pairs, test closed consistently oriented solids for fully enclosed parts")
    a.add_argument("--self-intersections", action="store_true",
                   help="Check each mesh for non-neighbour triangle crossings and collapsed faces at every sample")
    a.add_argument("--loop", type=float, metavar="METRES", help="Compare positions of vertices by index at first and last sample")
    a.add_argument("--contact-band", type=float, metavar="METRES",
                   help="Report very thin common bounding extents separately for review, e.g. intentional door gaskets")
    a.add_argument("--detail", action="store_true", help="List all objects, default is twelve largest meshes")
    a.add_argument("--out", help="New JSON file. Prefer this to mixed Blender stdout.")
    opt = a.parse_args(sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else [])
    sc = bpy.context.scene
    inc = pattern(opt.include)
    source = bpy.context.view_layer.objects
    if opt.collection:
        members = set(bpy.data.collections[opt.collection].all_objects)
        source = [o for o in source if o in members]
    source = [o for o in source if inc.search(o.name)]
    objects = [o for o in source if o.type == "MESH"]
    lights = [o for o in source if o.type == "LIGHT"]
    if not objects and not lights:
        raise ValueError("No matching mesh or light in the current view layer")
    scale = float(sc.unit_settings.scale_length)
    original = sc.frame_current + sc.frame_subframe
    frames = get_sequence(opt.frames, original)
    if opt.loop is not None and (not math.isfinite(opt.loop) or opt.loop <= 0 or len(frames) < 2):
        raise ValueError("Loop requires positive tolerance and at least two frames")
    if opt.all_pairs and len(objects) < 2:
        raise ValueError("--all-pairs requires multiple meshes")
    if opt.contact_band is not None and (not (opt.all_pairs or opt.pair) or not math.isfinite(opt.contact_band) or opt.contact_band < 0):
        raise ValueError("Contact band needs --pair and a finite nonnegative tolerance")
    if opt.containment and not (opt.pair or opt.all_pairs):
        raise ValueError("Containment needs --pair between disjoint groups or --all-pairs")
    rep = Report("Evaluated meshes in current view layer. Topology at first frame, requested collisions at listed samples. "
                 "Optional containment assumes closed consistently oriented solids. Self checks cover strict crossings "
                 "of triangles without shared indices. Inspect coplanar or tangential contact, open surfaces, "
                 "between-sample motion, runtime IK, instances, shader groups and lighting separately.")
    rep.data.update(source_sha256=source_digest(), source_dirty=bpy.data.is_dirty,
                    include=opt.include, collection=opt.collection, pairs_requested=opt.pair, all_pairs=opt.all_pairs,
                    detail_enabled=opt.detail, self_intersections_enabled=opt.self_intersections,
                    containment_enabled=opt.containment)
    try:
        graph = set_frame(sc, frames[0])
        rep.data.update(blender=bpy.app.version_string, scene=sc.name, metres_per_unit=scale, frame=frames[0],
                        fps=sc.render.fps/sc.render.fps_base, light_objects=len(lights),
                        lamp_types=Counter(o.data.type for o in lights))
        topology(objects, graph, scale, rep, opt.detail)
        pairs = AllPairs(objects) if opt.all_pairs else matches(objects, opt.pair)
        if opt.loop or pairs or opt.self_intersections:
            selected = objects if opt.loop or opt.self_intersections else sorted({x for pair in pairs for x in pair}, key=lambda x:x.name)
            if not selected:
                raise ValueError("Motion audit requires selected mesh objects")
            motion(sc, selected, pairs, frames, scale, opt.loop, opt.contact_band, rep,
                   check_volume=opt.containment, check_self=opt.self_intersections)
        elif len(frames) > 1:
            raise ValueError("For a frame range, specify --pair, --loop or --self-intersections")
    finally:
        set_frame(sc, original)
    if source_digest() != rep.data["source_sha256"]:
        raise ValueError("Source changed during geometry inspection. Reopen and recheck.")
    return rep.finish(opt.out)


if __name__ == "__main__":
    result = run(main)
    if result:
        raise RuntimeError(f"Probe failed ({result}), see JSON or Blender log")
