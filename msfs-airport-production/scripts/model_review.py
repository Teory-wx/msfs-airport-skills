"""Collect and verify eight-way visual reviews, sampled geometry and human observations."""
import argparse
import json
import math
from pathlib import Path
import struct
import sys
import zlib

from asset_plan import required, strings
from audit_common import load_json, number, run
from workflow_inputs import relative, sha_file


DIRECTIONS = {"front": (0, -1, 0), "back": (0, 1, 0), "left": (-1, 0, 0), "right": (1, 0, 0),
              "top": (0, 0, 1), "bottom": (0, 0, -1),
              "oblique_front": (1, -1, 0.75), "oblique_back": (-1, 1, 0.75)}
MODES = ("single", "assembly", "motion")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def pointer(path, parent):
    return {"file": relative(path, parent), "sha256": sha_file(path)}


def create(args):
    parent = args.out.absolute().parent
    probe = load_json(args.probe)
    subject = dict(name=args.name, mode=args.mode, source=pointer(args.source, parent),
                   covers=args.covers, probe=pointer(args.probe, parent), views=[], findings="",
                   resolutions={k: "" for k in probe["review"]})
    for path in args.views:
        manifest = load_json(path)
        subject["views"].append(dict(**pointer(path, parent), frame=manifest["frame"],
                                     decisions={k: "pending" for k in DIRECTIONS}))
    doc = {"format": "model-review/1", "subjects": [subject]}
    with args.out.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(doc, fp, ensure_ascii=False, indent=2, allow_nan=False)
        fp.write("\n")
    print("已创建待判读记录", args.out)
    return 0


def verify_png(path, row):
    """Check the PNG structure and hashes. Content and framing still require visual review."""
    with path.open("rb") as fp:
        require(fp.read(8) == b"\x89PNG\r\n\x1a\n", f"Invalid PNG: {path}")
        first, pixels = True, False
        while True:
            header = fp.read(8)
            require(len(header) == 8, f"Truncated PNG: {path}")
            n, kind = struct.unpack(">I4s", header)
            require(n <= path.stat().st_size - fp.tell() - 4, f"Bad PNG chunk: {path}")
            block = fp.read(n)
            require(fp.read(4) == struct.pack(">I", zlib.crc32(kind+block)), f"PNG CRC: {path}")
            if first:
                require(kind == b"IHDR" and n == 13, f"Missing PNG header: {path}")
                w, h = struct.unpack(">II", block[:8])
                require(w == row["width"] and h == row["height"] and min(w, h) > 0, f"PNG dimensions: {path}")
                first = False
            if kind == b"IDAT" and n:
                pixels = True
            if kind == b"IEND":
                require(not n and pixels and not fp.read(1), f"Incomplete PNG: {path}")
                return


def validate_directions(row):
    code = row["id"]
    vector = [number(i) for i in row["direction"]]
    target = DIRECTIONS[code]
    require(len(vector) == 3 and math.isclose(math.hypot(*vector), 1, abs_tol=0.001),
            f"Expected a camera unit vector: {code}")
    alignment = sum(a*b for a, b in zip(vector, target)) / math.hypot(*target)
    require(alignment > 0.95, f"Wrong camera direction: {code}")


def inspect(path, allowed=None, expected=None, partial=False):
    path = path.resolve(strict=True)
    doc = load_json(path)
    require(doc["format"] == "model-review/1" and isinstance(doc["subjects"], list) and doc["subjects"],
            "Need a nonempty model-review/1 file")
    pending, failures, seen, covered, cache = [], [], set(), set(), {}
    images = 0

    def resolve(link, base):
        obj = (base / required(link, "file")).resolve(strict=True)
        if obj not in cache:
            cache[obj] = sha_file(obj)
        require(cache[obj] == required(link, "sha256"), f"Evidence changed: {obj}")
        return obj

    for item in doc["subjects"]:
        name, mode = required(item, "name"), item["mode"]
        require(name not in seen and mode in MODES, f"Check review name and mode: {name}")
        seen.add(name)
        covered.update(strings(item["covers"], "covers"))
        src = resolve(item["source"], path.parent)
        if allowed is not None:
            require(any(src == p or (p.is_dir() and src.is_relative_to(p)) for p in allowed),
                    f"Declare model source in inputs or the current site's module sources: {src}")
        probe = load_json(resolve(item["probe"], path.parent))
        require(probe["source_sha256"] == cache[src] and probe["detail_enabled"], f"{name}: source or --detail")
        require(probe["self_intersections_enabled"], f"{name}: missing --self-intersections")
        objects = {x["object"] for x in probe["objects"]}
        require(objects and len(objects) == probe["mesh_objects"], f"{name}: no complete mesh inventory")
        if probe["errors"] or probe["result"] == "fail":
            failures.append(f'{name}: {probe["errors"]}')
        require(probe["result"] in {"checked", "review", "fail"}, f"{name}: unknown probe status")
        if probe["result"] == "review" and not probe["review"]:
            pending.append(name + " / probe")
        for code in probe["review"]:
            resolution = item["resolutions"].get(code)
            if not isinstance(resolution, str) or not resolution.strip():
                pending.append(name + " / " + code)
        if not isinstance(item["findings"], str) or not item["findings"].strip():
            pending.append(name + " / findings")
        motion = probe["motion"]
        frames = [number(f) for f in motion["sample_frames"]]
        require(frames and frames == sorted(set(frames)) and len(frames) == motion["samples"]
                and frames[0] == probe["frame"],
                f"{name}: invalid probe sample frames")
        if mode == "single":
            require(len(objects) == 1, f"{name}: use assembly and test pairs for multiple meshes")
        else:
            require(len(objects) >= 2 and probe["containment_enabled"] and motion["pairs"] > 0 and
                    motion["pair_samples"] == motion["pairs"] * len(frames),
                    f"{name}: require complete --pair and --containment coverage")
            if probe.get("all_pairs"):
                require(motion["pairs"] == len(objects) * (len(objects)-1) // 2,
                        f"{name}: incomplete --all-pairs inventory")
            else:
                require(probe["pairs_requested"], f"{name}: no requested pairs")
        for key in ("outside_band_intersections", "contained_pair_samples", "self_intersecting_object_samples",
                    "degenerate_object_samples"):
            if motion[key]:
                failures.append(name + " / " + key)
        sampled, by_frame, seen_hashes = set(), set(), set()
        for group in item["views"]:
            manifest = resolve(group, path.parent)
            report = load_json(manifest)
            t = number(report["frame"])
            require(report["format"] == "model-views/1" and report["source_sha256"] == cache[src] and
                    report["scene"] == probe["scene"] and report.get("result") in ("checked", "review"),
                    f"{name}: view source or scene mismatch")
            require(t == group["frame"] and abs(number(report["evaluated_frame"])-t) <= 1e-6
                    and t not in by_frame and any(abs(t-f) < 1e-6 for f in frames),
                    f"{name}: duplicate or unsampled pose {t}")
            by_frame.add(t)
            require(set(report["mesh_names"]) == objects, f"{name}: visible subject and probe objects differ")
            require(len(report["views"]) == len(DIRECTIONS) and
                    {v["id"] for v in report["views"]} == set(DIRECTIONS) == set(group["decisions"]),
                    f"{name}: need all eight views and decisions for frame {t}")
            for row in report["views"]:
                code = row["id"]
                validate_directions(row)
                image = resolve(row, manifest.parent)
                require(image.is_relative_to(manifest.parent) and image not in sampled, f"Reused image or path: {image}")
                sampled.add(image)
                require(cache[image] not in seen_hashes, f"{name}: identical view image reused: {image}")
                seen_hashes.add(cache[image])
                verify_png(image, row)
                images += 1
                verdict = group["decisions"][code]
                require(verdict in ("pass", "fail", "pending"), f"Invalid view decision: {code}")
                if verdict != "pass":
                    (failures if verdict == "fail" else pending).append(f"{name} / {t:g} / {code}")
        require(by_frame and frames[0] in by_frame, f"{name}: missing first sampled pose")
        if mode == "motion" or len(frames) > 1:
            require(mode == "motion" and len(by_frame) >= 3 and frames[-1] in by_frame,
                    f"{name}: motion needs start, intermediate and end views")
    if expected is not None:
        require(covered <= expected and (covered if partial else covered == expected),
                f"Check covers against ModelInfo XML. Missing {sorted(expected-covered)[:4]}, "
                f"unknown {sorted(covered-expected)[:4]}")
    result = "fail" if failures else ("review" if pending else "checked")
    return dict(result=result, subjects=len(seen), images=images, covered=sorted(covered),
                failures=failures, pending=pending)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    new = actions.add_parser("init", help="Prepare a pending review for an inspected assembly")
    new.add_argument("--name", required=True)
    new.add_argument("--mode", choices=MODES, required=True)
    new.add_argument("--source", required=True, type=Path)
    new.add_argument("--views", required=True, type=Path, action="append", help="views.json, repeat per pose")
    new.add_argument("--probe", required=True, type=Path)
    new.add_argument("--covers", action="append", default=[], help="Project-relative ModelInfo XML, repeat per model")
    new.add_argument("--out", required=True, type=Path)
    actions.add_parser("check").add_argument("review", type=Path)
    args = cli.parse_args()
    if args.action == "init":
        return create(args)
    report = inspect(args.review)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return {"fail": 1, "checked": 0, "review": 3}[report["result"]]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(run(main))
