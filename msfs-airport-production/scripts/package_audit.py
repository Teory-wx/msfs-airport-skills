"""Read-only MSFS loose package, optional build report, second tree and ZIP audit."""
import argparse
from collections import Counter
import hashlib
import os
from pathlib import Path
import stat
import struct
import sys
import xml.etree.ElementTree as ET
import zipfile
from audit_common import Report, load_json, run


def canonical(raw):
    if not isinstance(raw, str):
        raise ValueError(f"Path must be a string: {raw!r}")
    parts = raw.replace("\\", "/").split("/")
    if any(p in ("", ".", "..") or ":" in p or p[-1] in " ." or "\x00" in p for p in parts):
        raise ValueError(f"Unsafe or ambiguous member {raw!r}")
    return "/".join(parts).casefold()


def digest(stream):
    h = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        h.update(chunk)
    return h.hexdigest()


def sha(path):
    with path.open("rb") as stream:
        return digest(stream)


def inventory(base, report):
    if not base.is_dir():
        raise ValueError(f"Not a package directory: {base}")
    result = {}
    def fail(e):
        raise e
    for parent, dirs, files in os.walk(base, onerror=fail, followlinks=False):
        for name in list(dirs) + files:
            item = Path(parent) / name
            attrs = item.lstat()
            if item.is_symlink() or getattr(attrs, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                report.add("nested_link", item)
                if name in dirs:
                    dirs.remove(name)
                continue
            if name in dirs:
                continue
            if not stat.S_ISREG(attrs.st_mode):
                report.add("non_regular", item)
                continue
            key = canonical(item.relative_to(base).as_posix())
            if key in result:
                report.add("duplicate_disk_name", item)
            result[key] = item
    return result


def maps(report, path, totals):
    size = path.stat().st_size
    with path.open("rb") as stream:
        header = stream.read(80)
        if path.suffix.lower() == ".dds":
            if size < 128 or header[:8] != b"DDS |\x00\x00\x00":
                report.add("dds_header", path)
                return
            h, w = struct.unpack_from("<2I", header, 12)
            mips = max(1, struct.unpack_from("<I", header, 28)[0])
            if not min(w, h) or mips > max(w, h).bit_length():
                report.add("dds_dimensions", path)
            totals[f"DDS {w}x{h} {mips} levels"] += 1
            return
        if len(header) != 80 or header[:12] != b"\xabKTX 20\xbb\r\n\x1a\n":
            report.add("ktx2_header", path)
            return
        fmt, _, w, h, depth, layers, faces, mips, packing = struct.unpack_from("<9I", header, 12)
        count = max(1, mips)
        if not w or faces not in (1, 6) or count > max(w, h, depth).bit_length():
            report.add("ktx2_dimensions", path)
            return
        totals[f"KTX2 {fmt} {w}x{h} {mips} levels"] += 1
        ranges = []
        for level in range(count):
            entry = stream.read(24)
            if len(entry) != 24:
                report.add("ktx2_short_index", path)
                return
            start, length, raw = struct.unpack("<3Q", entry)
            if not length or start < 80 + 24 * count or start + length > size or (not packing and raw != length):
                report.add("ktx2_level", f"{path.name} L{level}")
            if 131 <= fmt <= 146 and not packing:
                block = 8 if fmt in (131, 132, 133, 134, 139, 140) else 16
                pixels = max(1, ((w >> level) + 3) // 4) * max(1, ((h >> level) + 3) // 4)
                expected = pixels * max(1, depth >> level) * max(1, layers) * faces * block
                if expected != length:
                    report.add("ktx2_bc_length", f"{path.name} L{level} {length} != {expected}")
            ranges.append((start, start + length))
        ranges.sort()
        if any(a[1] > b[0] for a, b in zip(ranges, ranges[1:])):
            report.add("ktx2_overlapping_mips", path)


def check_zip(path, root, files, hashes, report):
    seen = set()
    checked = 0
    try:
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                name = info.filename
                try:
                    key = canonical(name[:-1] if info.is_dir() else name)
                except ValueError:
                    report.add("unsafe_zip_path", name)
                    continue
                if stat.S_ISLNK(info.external_attr >> 16):
                    report.add("archive_link", name)
                    continue
                top, _, rel = key.partition("/")
                if top != root.casefold():
                    report.add("wrong_zip_root", name)
                    continue
                if info.is_dir():
                    continue
                if rel in seen:
                    report.add("duplicate_zip_entry", name)
                    continue
                seen.add(rel)
                if rel not in files or info.file_size != files[rel].stat().st_size:
                    report.add("unexpected_zip_file_or_size", name)
                    continue
                with z.open(info) as stream:
                    if digest(stream) != hashes[rel]:
                        report.add("zip_hash", name)
                        continue
                checked += 1
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError) as exc:
        report.add("zip_read", exc)
    for key in sorted(set(files) - seen):
        report.add("missing_zip_file", key)
    report.data["archive"] = dict(name=path.name, verified_files=checked, sha256=sha(path))


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("package", type=Path, help="Directory directly containing manifest.json and layout.json")
    a.add_argument("--version", help="Expected manifest package_version")
    a.add_argument("--sdk-report", type=Path, help="Path to the matching fresh _RPTErrors.xml")
    a.add_argument("--zip", type=Path, help="Single-package ZIP whose top directory matches the package name")
    a.add_argument("--compare", type=Path, help="Second independent package directory")
    a.add_argument("--out", help="New JSON output file outside the package")
    args = a.parse_args()
    rep = Report("Loose package inventory and sizes, optional report, file hashes and single-root ZIP. No simulator, MSFS decryption or BGL semantic validation.")
    base = args.package
    if args.compare:
        first, second = base.resolve(strict=True), args.compare.resolve(strict=True)
        if first.is_relative_to(second) or second.is_relative_to(first) or first.samefile(second):
            raise ValueError("Compare separate, non-overlapping package directories")
    if args.out and any(Path(args.out).resolve().is_relative_to(f.resolve()) for f in (base, args.compare) if f):
        raise ValueError("Write the report outside package trees")
    files = inventory(base, rep)
    meta = load_json(files["manifest.json"])
    version = meta.get("package_version")
    if not version or (args.version and version != args.version):
        rep.add("version", f"Found {version}, expected {args.version or 'a version'}")
    content = load_json(files["layout.json"])["content"]
    if not isinstance(content, list):
        raise ValueError("layout.content must be an array")
    if not content:
        rep.add("empty_layout", base)
    seen = set()
    total = 0
    for item in content:
        try:
            key = canonical(item["path"])
        except ValueError as exc:
            rep.add("unsafe_layout_path", exc)
            continue
        if key in seen:
            rep.add("duplicate_layout", key)
            continue
        seen.add(key)
        size = item["size"]
        if type(size) is not int or size < 0:
            rep.add("invalid_size", key)
            continue
        total += size
        if key not in files:
            rep.add("missing_file", key)
        elif size != files[key].stat().st_size:
            rep.add("file_size", key)
    for key in sorted(set(files) - seen - {"layout.json", "manifest.json"}):
        rep.add("extra_file", key)
    if "total_package_size" in meta and str(total) != str(meta["total_package_size"]).lstrip("0") and total:
        rep.add("manifest_total_size", f"layout {total} / manifest {meta['total_package_size']}", review=True)
    tex = Counter()
    for key, path in files.items():
        if key.endswith((".ktx2", ".dds")):
            maps(rep, path, tex)
        if key.endswith(".bgl") and path.stat().st_size < 8:
            rep.add("short_bgl", key)
    rep.data.update(package=base.name, version=version, builder=meta.get("builder"),
                    content_type=meta.get("content_type"), export_type=meta.get("export_type"),
                    dependencies=meta.get("dependencies", []), inventory=len(files),
                    layout_entries=len(content), layout_bytes=total, textures=tex,
                    bgl_files=sorted(k for k in files if k.endswith(".bgl")))
    if args.sdk_report:
        rp = args.sdk_report
        try:
            root = ET.parse(rp).getroot()
        except ET.ParseError as exc:
            raise ValueError(str(exc)) from exc
        if root.tag.split("}")[-1] != "RPTErrors" or len(root) or (root.text or "").strip():
            rep.add("sdk_report_not_empty_or_unknown", rp)
        rep.data["sdk_report_mtime"] = rp.stat().st_mtime
        if rp.stat().st_mtime + 5 < files["layout.json"].stat().st_mtime:
            rep.add("report_older_than_layout", rp, review=True)
    if args.zip or args.compare:
        hashes = {k: sha(p) for k, p in files.items()}
        if args.zip:
            check_zip(args.zip, base.name, files, hashes, rep)
        if args.compare:
            other = inventory(args.compare, rep)
            for key in sorted(set(files) ^ set(other)):
                rep.add("tree_difference", key)
            same = 0
            for key in sorted(set(files) & set(other)):
                if hashes[key] != sha(other[key]):
                    rep.add("hash_difference", key)
                else:
                    same += 1
            rep.data["identical_in_second_build"] = same
    return rep.finish(args.out)


if __name__ == "__main__":
    sys.exit(run(main))
