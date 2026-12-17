"""Read authored textures and optional MSFS bitmap sidecars. No image writes.
Requires Pillow. RGB normal comparison and quality statistics also need NumPy.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import math
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET
from audit_common import Report, run

SUFFIX = re.compile(r"(?i)(?:^|[_\-.])(ALBD|NORM|COMP|EMIS|ORM|NORMAL|BASECOLOR|EMISSIVE)$")
ROLE = dict(ORM="COMP", NORMAL="NORM", BASECOLOR="ALBD", EMISSIVE="EMIS")
STANDARD = {"ALBD": "DECAL0", "EMIS": "EMISSIVE", "NORM": "NORMAL", "COMP": "METAL_ROUGH_AO"}
CH = {"ALBD": ["red", "green", "blue", "alpha"],
      "EMIS": ["emit_r", "emit_g", "emit_b", "alpha"],
      "NORM": ["tangent_x", "tangent_y", "tangent_z", "alpha"],
      "COMP": ["occlusion", "roughness", "metallic", "other_alpha"]}


def bc_chain(width, height, block):
    size = 0
    while True:
        size += ((width+3)//4) * ((height+3)//4) * block
        if width == height == 1:
            return size
        width, height = max(1, width//2), max(1, height//2)


def budget(rows, root, block, limit, rep):
    """Count files before any reuse. Byte identity alone does not establish compatible bindings."""
    groups, roles = defaultdict(list), Counter()
    for row in rows:
        digest = hashlib.sha256()
        with (root / row["file"]).open("rb") as stream:
            for chunk in iter(lambda: stream.read(1048576), b""):
                digest.update(chunk)
        n = bc_chain(*row["size"], block)
        row.update(sha256=digest.hexdigest(), full_mip_bytes=n)
        roles[row["role"]] += n
        groups[row["sha256"]].append(row)
    total = sum(roles.values())
    unique = sum(group[0]["full_mip_bytes"] for group in groups.values())
    duplicates = []
    for digest, group in groups.items():
        if len(group) < 2:
            continue
        files = [r["file"] for r in group]
        duplicates.append(dict(sha256=digest, files=files, roles=sorted({r["role"] for r in group}),
                               duplicate_bytes=(len(files)-1)*group[0]["full_mip_bytes"]))
        rep.add("identical_source_files", ", ".join(files), review=True)
    if limit is not None and total / 2**20 > limit:
        rep.add("texture_budget_exceeded", f"{total} bytes > {limit} MiB", review=True)
    return dict(scope="Uniform 4x4 blocks, full mip chain through 1x1. All files count against the limit. "
                      "Identical file hashes only bound potential reuse. Verify roles, colour space, bitmap "
                      "tags and bindings before sharing. Excludes headers, streaming and runtime overhead.",
                block_bytes=block, limit_mib=limit, files_bytes=total, unique_bytes=unique,
                duplicate_bytes=total-unique, unique_files=len(groups), by_role_bytes=roles,
                duplicate_groups=duplicates)


def normal_stats(im, tolerance):
    import numpy as np
    low, high, negative_z, outside = math.inf, 0., 0, 0
    for y in range(0, im.height, 128):
        tile = im.crop((0, y, im.width, min(y+128, im.height)))
        xyz = np.asarray(tile, dtype=np.float32)[..., :3] / 127.5 - 1
        length = np.linalg.norm(xyz, axis=2)
        low, high = min(low, float(length.min())), max(high, float(length.max()))
        negative_z += int(np.count_nonzero(xyz[..., 2] < 0))
        if tolerance is not None:
            outside += int(np.count_nonzero(abs(length-1) > tolerance))
    return dict(pixels=im.width*im.height, min_length=low, max_length=high, negative_z_pixels=negative_z,
                length_tolerance=tolerance, outside_tolerance=outside if tolerance is not None else None)


def mip_stats(plane, cutoff=None):
    """8-bit box-filtered diagnostic only. Actual engine mip filters and mask handling may differ."""
    from PIL import Image, ImageStat
    levels = []
    while True:
        w, h = plane.size
        row = dict(size=[w, h])
        if cutoff is None:
            stats = ImageStat.Stat(plane)
            row.update(mean_8bit=stats.mean[0], stddev_8bit=stats.stddev[0])
        else:
            row["coverage"] = sum(plane.histogram()[math.ceil(255*cutoff):]) / (w*h)
        levels.append(row)
        if w == h == 1:
            return levels
        plane = plane.resize((max(1, w//2), max(1, h//2)), Image.Resampling.BOX)


def quality(im, row, args, rep):
    role, label = row["role"], row["file"]
    if role == "NORM" and im.mode in ("RGB", "RGBA") and (args.quality or args.normal_tolerance is not None):
        result = normal_stats(im, args.normal_tolerance)
        row["normal_rgb"] = result
        if result["outside_tolerance"]:
            rep.add("check_rgb_normal_length", f"{label}: {result['outside_tolerance']} pixels", review=True)
    if role == "COMP" and im.mode in ("RGB", "RGBA") and args.quality:
        row["roughness_mips"] = mip_stats(im.getchannel("G"))
    if role == "ALBD" and args.alpha_cutoff is not None:
        if "A" in im.getbands():
            row["alpha_mips"] = mip_stats(im.getchannel("A"), args.alpha_cutoff)
        else:
            rep.add("no_explicit_alpha_channel", label, review=True)


def normal_pair(source, target, expected, rep):
    import numpy as np
    from PIL import Image
    with Image.open(source) as before, Image.open(target) as after:
        if before.size != after.size:
            rep.add("normal_image_dimensions_differ", f"{before.size} -> {after.size}")
            return
        if before.mode not in ("RGB", "RGBA") or after.mode not in ("RGB", "RGBA"):
            raise ValueError("Normal comparison expects uncompressed 8-bit RGB or RGBA input pixels")
        a, b = np.asarray(before), np.asarray(after)
        if a.dtype != np.uint8 or b.dtype != np.uint8:
            raise ValueError("Normal comparison requires 8-bit data")
        total = {"red_changes": 0, "blue_changes": 0, "green_same_errors": 0, "green_flip_errors": 0}
        for y in range(0, before.height, 256):
            u, v = a[y:y+256], b[y:y+256]
            total["red_changes"] += int(np.count_nonzero(u[..., 0] != v[..., 0]))
            total["blue_changes"] += int(np.count_nonzero(u[..., 2] != v[..., 2]))
            total["green_same_errors"] += int(np.count_nonzero(u[..., 1] != v[..., 1]))
            total["green_flip_errors"] += int(np.count_nonzero(u[..., 1] != 255-v[..., 1]))
        rep.data["normal_compare"] = dict(reference=source.name, candidate=target.name, expected=expected,
                                          pixels=before.width*before.height, **total)
        if total["red_changes"] or total["blue_changes"] or total[f"green_{expected}_errors"]:
            rep.add("normal_transform", f"{source.name} -> {target.name} ({expected})")


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("input", type=Path, help="Authored texture file or directory")
    a.add_argument("--role", choices=list(STANDARD), help="Specify role of a single texture")
    a.add_argument("--sidecars", action="store_true", help="Require adjacent basename.ext.xml with BitmapSlot")
    a.add_argument("--sdk-input", action="store_true", help="Require MSFS model texture dimensions (both sides >=8 and divisible by 4)")
    a.add_argument("--normal-source", type=Path, help="Source for exact same-size RGB normal check")
    a.add_argument("--green", choices=("same", "flip"), help="Expected green channel relationship")
    a.add_argument("--block-bytes", type=int, choices=(8, 16), help="Estimate full mip storage and group byte-identical files")
    a.add_argument("--budget-mib", type=float, help="Review all-file totals over this MiB target (defaults to 16 bytes per 4x4 block)")
    a.add_argument("--quality", action="store_true", help="Measure RGB normal lengths and packed roughness mip contrast")
    a.add_argument("--alpha-cutoff", type=float, help="Estimate ALBD alpha coverage by mip at this cutoff [0,1]")
    a.add_argument("--normal-tolerance", type=float, help="Review NORM pixels if abs(RGB vector length - 1) exceeds this tolerance")
    a.add_argument("--out", help="New JSON report path")
    args = a.parse_args()
    from PIL import Image, ImageStat
    if args.budget_mib is not None and not (0 < args.budget_mib < math.inf):
        a.error("--budget-mib must be positive and finite")
    if args.alpha_cutoff is not None and not (0 <= args.alpha_cutoff <= 1):
        a.error("--alpha-cutoff must be between 0 and 1")
    if args.normal_tolerance is not None and not (0 <= args.normal_tolerance < math.inf):
        a.error("--normal-tolerance must be nonnegative and finite")
    check_quality = args.quality or args.alpha_cutoff is not None or args.normal_tolerance is not None
    if bool(args.normal_source) != bool(args.green):
        a.error("Pass --normal-source and --green together")
    if args.input.is_dir() and (args.role or args.normal_source):
        a.error("Role override and normal comparison require a single candidate file")
    if args.normal_source and args.role not in (None, "NORM"):
        a.error("Normal comparison expects a NORM texture")
    rep = Report("Authored 8-bit image data, standard texture suffixes, illustrative BC memory and optional bitmap tags. Does not determine the correct normal convention, engine compression, color management or perceived lighting.")
    paths = sorted(p for p in args.input.rglob("*") if p.is_file() and
                   p.suffix.lower() in (".png", ".jpeg", ".jpg", ".tga", ".bmp", ".tif", ".tiff")
                   and p.resolve().is_relative_to(args.input.resolve())) if args.input.is_dir() else [args.input]
    if not paths:
        raise ValueError("No source textures found")
    rows, sizes, counts = [], defaultdict(set), Counter()
    root = args.input if args.input.is_dir() else args.input.parent
    for p in paths:
        m = SUFFIX.search(p.stem)
        key = m[1].upper() if m else "UNKNOWN"
        role = args.role or ("NORM" if args.normal_source else ROLE.get(key, key))
        counts[role] += 1
        label = p.relative_to(root).as_posix()
        with Image.open(p) as im:
            im.load()
            w, h = im.size
            if min(w, h) < 8 or w % 4 or h % 4:
                rep.add("sdk_texture_dimensions", f"{label} {w}x{h}", review=not args.sdk_input)
            row = dict(file=label, role=role, size=[w, h], mode=im.mode,
                       bc_16_bytes_per_block_full_mips=bc_chain(w, h, 16))
            if m:
                sizes[str(p.with_name(p.stem[:m.start()] or "_"))].add(im.size)
            if im.mode in ("RGB", "RGBA", "L", "LA"):
                stats = ImageStat.Stat(im)
                names = CH.get(role, im.getbands()) if im.mode.startswith("RGB") else im.getbands()
                row["channels"] = {k: dict(min=lo, max=hi, mean=round(avg, 3))
                                   for k, (lo, hi), avg in zip(names, stats.extrema, stats.mean)}
                if role in ("NORM", "COMP") and not im.mode.startswith("RGB"):
                    rep.add("check_map_channels", label, review=True)
                if role == "EMIS" and all(hi == 0 for lo, hi in stats.extrema[:3 if im.mode.startswith("RGB") else 1]):
                    rep.add("black_emission", label, review=True)
                if role == "ALBD" and im.mode in ("RGBA", "LA") and stats.extrema[-1][1] == 0:
                    rep.add("fully_transparent_if_alpha_used", label, review=True)
            else:
                rep.add("inspect_image_format", f"{label} {im.mode}", review=True)
            if check_quality:
                quality(im, row, args, rep)
        side = p.with_name(p.name+".xml")
        if side.is_file() and side.resolve().is_relative_to(root.resolve()):
            try:
                value = ET.parse(side).getroot().findtext("BitmapSlot")
            except ET.ParseError as exc:
                rep.add("bitmap_xml", f"{label} {exc}")
                value = None
            row["bitmap_slot"] = value
            if not value:
                rep.add("bitmap_slot_missing", label, review=not args.sidecars)
            elif role in STANDARD and value.strip().upper() != "MTL_BITMAP_"+STANDARD[role]:
                rep.add("check_slot_for_standard_material", f"{label} {value}", review=True)
        elif args.sidecars:
            rep.add("missing_bitmap_xml", label)
        rows.append(row)
    if args.normal_source:
        normal_pair(args.normal_source, args.input, args.green, rep)
    if args.block_bytes or args.budget_mib is not None:
        rep.data["budget"] = budget(rows, root, args.block_bytes or 16, args.budget_mib, rep)
    if check_quality:
        rep.data["quality"] = dict(alpha_cutoff=args.alpha_cutoff, normal_tolerance=args.normal_tolerance,
                                   scope="RGB normals decoded as 2*RGB-1, all pixels including padding. "
                                         "8-bit box mips of COMP green or ALBD alpha >= cutoff, without "
                                         "compression, coverage preservation, shader factors or engine filtering.")
        if args.normal_tolerance is not None and not any("normal_rgb" in r for r in rows):
            rep.add("no_rgb_normal_to_check", "Check role or RGB encoding", review=True)
        if args.alpha_cutoff is not None and not counts["ALBD"]:
            rep.add("no_albedo_to_check", "Check role or suffix", review=True)
    rep.data.update(files=len(rows), sdk_input=args.sdk_input, role_count=counts, textures=rows,
                    groups_with_mixed_sizes=sorted(Path(k).name for k, v in sizes.items() if len(v)>1),
                    estimated_mib_if_all_bc7=round(sum(r["bc_16_bytes_per_block_full_mips"] for r in rows)/2**20, 3))
    return rep.finish(args.out)


if __name__ == "__main__":
    try:
        sys.exit(run(main))
    except ImportError as exc:
        print(f"Dependency unavailable: {exc}. Use Pillow and NumPy for normal-map checks.", file=sys.stderr)
        sys.exit(2)
