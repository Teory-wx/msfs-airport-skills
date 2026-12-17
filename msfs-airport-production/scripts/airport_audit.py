"""Audit an SDK Project XML, local PackageSources tree, placement XML, ModelInfo XML, GLB or glTF.
Checks explicit references, not resolved VFS imports, flight behavior or physics.
"""
import argparse
from collections import Counter, defaultdict
import math
from pathlib import Path
import re
import sys
import uuid
from project_sources import bridge_models, project_sources, variation_model, variations
import xml.etree.ElementTree as ET
from audit_common import Report, run
from model_checks import inspect_gltf, inspect_model


def position(vertex):
    lat, lon = float(vertex.attrib["lat"]), float(vertex.attrib["lon"])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"Invalid latitude/longitude {lat}, {lon}")
    return lat, lon


def project(origin, point):
    # WGS84 ellipsoid at height 0, orthogonal projection on a local EN plane.
    def ecef(ll):
        p, q = map(math.radians, ll)
        s, c = math.sin(p), math.cos(p)
        e2 = 6.6943799901413165e-3
        n = 6378137.0/math.sqrt(1-e2*s*s)
        return n*c*math.cos(q), n*c*math.sin(q), n*(1-e2)*s
    x, y, z = (u-v for u, v in zip(ecef(point), ecef(origin)))
    p, q = map(math.radians, origin)
    return complex(-x*math.sin(q)+y*math.cos(q),
                   -math.sin(p)*(x*math.cos(q)+y*math.sin(q))+math.cos(p)*z)


def named(lines, name):
    matches = lines.get(name, [])
    if len(matches) != 1:
        raise ValueError(f"Expected one line named {name!r}, found {len(matches)}. Pick one airport or use unique displayName values.")
    return matches[0]


def alignment(lines, args, rep):
    checks = []
    for first, second, spacing in args.parallel:
        a, b = named(lines, first), named(lines, second)
        gap = float(spacing)
        if not math.isfinite(gap) or gap <= 0:
            raise ValueError(f"Provide a positive spacing in m for {first}/{second}")
        if len(a) != len(b) or len(a) < 2:
            rep.add("mismatched_offset_vertex_counts", f"{first} / {second}")
            continue
        pa, pb = ([project(a[0], t) for t in row] for row in (a, b))
        if abs(pb[0]-pa[0])+abs(pb[-1]-pa[-1]) > abs(pb[-1]-pa[0])+abs(pb[0]-pa[-1]):
            pb.reverse()
        offsets = []
        for i in range(len(pa)-1):
            x, y = pa[i+1]-pa[i], pb[i+1]-pb[i]
            if min(abs(x), abs(y)) < 1.e-6 or (x.conjugate()*y).real <= 0:
                rep.add("offset_direction", f"{first} / {second} {i}")
                continue
            for j in (i, i+1):
                offsets.append((x.conjugate()*(pb[j]-pa[j])).imag/abs(x))
        if not offsets:
            continue
        expected = math.copysign(gap, sum(offsets))
        delta = max(abs(v-expected) for v in offsets)
        checks.append(dict(lines=[first, second], expected_spacing_m=gap, maximum_error_m=round(delta, 7)))
        if delta > args.tolerance:
            rep.add("parallel_spacing", f"{first} / {second} max error {delta:.6g} m")
    for axis, ends in args.bars:
        a = named(lines, axis)
        bars = lines.get(ends, [])
        if len(bars) != 2 or any(len(b) != 2 for b in bars) or len(a) < 2:
            rep.add("expected_two_straight_end_bars", ends)
            continue
        taken = set()
        for idx, near in ((0, 1), (-1, -2)):
            unit = project(a[idx], a[near])
            if not abs(unit):
                rep.add("collapsed_axis", axis)
                continue
            ev = [[project(a[idx], x) for x in b] for b in bars]
            k = min(range(2), key=lambda k: abs(sum(ev[k])))
            a1, a2 = ev[k]
            d = abs((a1+a2)*.5)
            shift = abs(((a2-a1)*unit.conjugate()).real)/abs(unit)
            checks.append(dict(axis=axis, end=idx, midpoint_error_m=round(d, 7), skew_m=round(shift, 7)))
            if d > args.tolerance or shift > args.tolerance or k in taken or abs(a2-a1) < 1e-6:
                rep.add("bar_alignment", f"{axis} end {idx} error {d:g} m, skew {shift:g} m")
            taken.add(k)
    return checks


def gate(node):
    keys = {"TaxiwayParking": ("name", "number", "suffix"),
            "TaxiwayServiceStand": ("planeStandName", "planeStandNumber", "planeStandSuffix")}
    fields = keys.get(node.tag, ("gateName", "parkingNumber", "suffix"))
    a, n, s = [node.get(k, "").strip().upper() for k in fields]
    return a, (str(int(n)) if n.isdecimal() else n), s or "NONE"


def taxi_position(node, label, rep):
    geo = any(k in node.attrib for k in ("lat", "lon"))
    bias = any(k in node.attrib for k in ("biasX", "biasZ"))
    try:
        if geo:
            position(node)
        if bias and not all(math.isfinite(float(node.attrib[k])) for k in ("biasX", "biasZ")):
            raise ValueError
        if not geo and not bias:
            raise ValueError
    except (KeyError, ValueError):
        rep.add("invalid_taxi_position", label)
    if geo and bias:
        rep.add("mixed_taxi_position", label, review=True)


def index_value(node, field, sim, ident, rep):
    raw = node.get(field, "").strip()
    limit = 3999 if sim == "2020" else 65534
    if not re.fullmatch(r"[0-9]+", raw) or int(raw) > limit:
        rep.add("bad_index", f"{ident} {node.tag} {field}={raw!r}, range 0..{limit}")
        return None
    if not sim and int(raw) > 3999:
        rep.add("confirm_2024_index", f"{ident} {node.tag} {field}={raw}", review=True)
    return int(raw)


def taxi_network(xml, args, rep, ident):
    # A TaxiName is a separate namespace. Indices are local to each airport.
    order = ["TaxiwayPoint", "TaxiwayParking", "TaxiwayServiceStand", "TaxiName", "TaxiwayPath"]
    ranks = [order.index(n.tag) for n in xml if n.tag in order]
    if ranks != sorted(ranks):
        rep.add("taxi_definition_order", ident, review=True)
    nodes = {}
    for tag in order[:3]:
        for node in xml.findall(tag):
            k = index_value(node, "index", args.sim, ident, rep)
            taxi_position(node, f"{ident} {tag} {k}", rep)
            if tag == "TaxiwayParking":
                index_value(node, "number", args.sim, ident, rep)
            if k is None:
                continue
            if k in nodes:
                rep.add("bad_index", f"{ident} index {k} shared by {nodes[k].tag} and {tag}")
            nodes[k] = node
    names = set()
    for item in xml.findall("TaxiName"):
        raw = item.get("index", "").strip()
        if raw.isdecimal():
            if int(raw) in names:
                rep.add("duplicate_taxi_name_index", f"{ident} {raw}")
            names.add(int(raw))
    # Treat paths as undirected for topological diagnostics only. A stand is
    # a leaf for this check, never a shortcut between two taxiways.
    edges, feeds, runway = defaultdict(set), defaultdict(set), set()
    for path in xml.findall("TaxiwayPath"):
        a, b = [index_value(path, k, args.sim, ident, rep) for k in ("start", "end")]
        kind = path.get("type", "").strip().upper()
        label = f"{ident} {kind} {a} -> {b}"
        if kind != "RUNWAY" and "name" in path.attrib:
            name = path.get("name").strip()
            if not name.isdecimal() or int(name) not in names:
                rep.add("unresolved_taxi_name", f"{label} name={name}", review=True)
        if a not in nodes or b not in nodes or a == b:
            rep.add("broken_taxiway_path", label)
            continue
        ends = [k for k in (a, b) if nodes[k].tag != "TaxiwayPoint"]
        if kind == "PARKING" and not ends:
            rep.add("broken_taxiway_path", label)
        elif len(ends) == 1:
            stand = ends[0]
            if kind == "PARKING":
                feeds[stand].add(b if a == stand else a)
                if stand == a:
                    rep.add("reversed_parking_path", label, review=True)
            elif nodes[stand].tag == "TaxiwayParking":
                rep.add("check_parking_path_type", label, review=True)
        elif ends:
            rep.add("stand_to_stand_path", label, review=True)
        elif kind in ("TAXI", "PATH", "RUNWAY"):
            edges[a].add(b)
            edges[b].add(a)
            if kind == "RUNWAY":
                runway.update((a, b))
    reachable = set(runway)
    stack = list(runway)
    while stack:
        for k in edges[stack.pop()]:
            if k not in reachable:
                reachable.add(k)
                stack.append(k)
    missed = []
    candidates = 0
    for k, n in nodes.items():
        if n.tag != "TaxiwayParking":
            continue
        if not feeds[k]:
            rep.add("stand_without_parking_path", f"{ident} {k}", review=True)
        if n.get("type", "").upper() in ("VEHICLE", "HELICOPTER", "NONE"):
            continue
        candidates += 1
        if runway and not feeds[k].intersection(reachable):
            missed.append(k)
            rep.add("no_local_runway_route", f"{ident} parking index {k}", review=True)
    if candidates and not runway:
        rep.add("no_local_runway_paths", ident, review=True)
    return dict(runway_nodes=len(runway), candidate_stands=candidates,
                disconnected_stand_indices=sorted(missed) if runway else None)


def metres(raw):
    value = raw.strip().upper()
    scale = .3048 if value.endswith("F") else 1.0
    n = float(value[:-1] if value.endswith(("M", "F")) else value) * scale
    if n <= 0 or not math.isfinite(n):
        raise ValueError(raw)
    return n


def runway_details(xml, ident, rep, limit):
    """Local tangent plane. Distances are relative to the physical rectangle, not a threshold."""
    rows = []
    for r in xml.findall("Runway"):
        label = f"{ident} {r.get('number', '?')} {r.get('designator', '')}"
        starts = []
        rows.append(dict(number=r.get("number"), designator=r.get("designator"), starts=starts,
                         offsets=[x.attrib for x in r.findall("OffsetThreshold")],
                         flags={k: v for k, v in r.attrib.items() if k.endswith(("Landing", "Takeoff"))}))
        try:
            origin = position(r)
            length, width = metres(r.attrib["length"]), metres(r.attrib["width"])
            hdg = float(r.attrib["heading"])
            if not math.isfinite(hdg):
                raise ValueError
        except (ValueError, KeyError):
            rep.add("unmeasured_runway", label, review=limit is None)
            continue
        rows[-1].update(length_m=length, width_m=width, heading_deg=hdg)
        seen = Counter()
        for start in r.findall("RunwayStart"):
            end = start.get("end", "").strip().upper()
            if end not in ("PRIMARY", "SECONDARY"):
                rep.add("unknown_start_end", f"{label} {end}", review=limit is None)
                continue
            seen[end] += 1
            ahead = (hdg + (180 if end == "SECONDARY" else 0)) % 360
            try:
                delta = project(origin, position(start))
                heading = float(start.attrib["heading"])
                if not math.isfinite(heading):
                    raise ValueError
            except (ValueError, KeyError):
                rep.add("unmeasured_start", f"{label} {end}", review=limit is None)
                continue
            angle = math.radians(ahead)
            along = length / 2 + delta.real * math.sin(angle) + delta.imag * math.cos(angle)
            right = delta.real * math.cos(angle) - delta.imag * math.sin(angle)
            error = (heading - ahead + 180) % 360 - 180
            starts.append(dict(end=end, from_physical_end_m=round(along, 4), right_m=round(right, 4),
                               heading_error_deg=round(error, 5)))
            if abs(right) > width / 2 or along < 0 or along > length or abs(error) >= 90:
                rep.add("check_runway_start", f"{label} {starts[-1]}", review=True)
            if limit is not None and abs(right) > limit:
                rep.add("runway_start_offset", f"{label} {end} {right:.6g} m")
        if seen != {"PRIMARY": 1, "SECONDARY": 1}:
            rep.add("check_start_pair", f"{label} {dict(seen)}", review=limit is None)
    if limit is not None and not rows:
        rep.add("no_runway_to_measure", ident)
    return rows


def airport(xml, args, rep, titles, lines):
    ident = xml.get("ident", "")
    parking = xml.findall("TaxiwayParking")
    jets = xml.findall("Jetway")
    points = xml.findall("TaxiwayPoint")
    paths = xml.findall("TaxiwayPath")
    services = xml.findall("TaxiwayServiceStand")
    vdgs = xml.findall("VDGS")
    routes = taxi_network(xml, args, rep, ident)
    gates = Counter(gate(n) for n in parking)
    for tag, items in (("TaxiwayServiceStand", services), ("VDGS", vdgs)):
        if items and args.sim != "2024":
            rep.add("check_2024_element", f"{ident} {tag} x{len(items)}", review=True)
    for node in services:
        role = node.get("standRole", "").strip().upper()
        key = gate(node)
        if role == "PLANE":
            if not key[0] or not key[1] or gates[key] != 1:
                rep.add("service_stand_binding", f"{ident} {key} matches {gates[key]}", review=True)
        elif role == "GATE":
            if not key[0] or not any(g[0] == key[0] for g in gates):
                rep.add("service_gate_name", f"{ident} {key[0]}", review=True)
        elif role != "PARKING":
            rep.add("service_stand_role", f"{ident} index {node.get('index')} {role}", review=True)
    for node in vdgs:
        key = gate(node)
        if not key[0] or not key[1] or gates[key] != 1:
            rep.add("vdgs_binding", f"{ident} {key} matches {gates[key]}", review=not parking)
        if node.find("SceneryObject") is None:
            rep.add("missing_vdgs_object", f"{ident} {key}")
    seen = Counter()
    bound = []
    for jet in jets:
        key = gate(jet)
        seen[key] += 1
        if not key[0] or not key[1] or gates[key] != 1:
            rep.add("ambiguous_or_missing_stand", f"{ident} {key} matches {gates[key]}",
                    review=not parking and bool(key[0] and key[1]))
        if seen[key] > 1:
            rep.add("multiple_jetways_at_stand", f"{ident} {key}", review=True)
        so = jet.findall("./SceneryObject/SimObject")
        if len(so) != 1 or not so[0].get("containerTitle"):
            rep.add("unresolved_jetway_object", f"{ident} {key}", review=not args.require_local_bridges)
            continue
        name = so[0].get("containerTitle")
        for obj in jet.findall("./SceneryObject"):
            if obj.find("SimObject") is not None:
                position(obj)
        titles.add(name.casefold())
        bound.append({"stand": key, "container": name})
    painted = list(xml.iter("PaintedLine"))
    duplicates = {}
    for p in painted:
        label = p.get("displayName") or p.get("type", "unnamed")
        coords = tuple(position(v) for v in p.findall("Vertex"))
        if len(coords) < 2:
            rep.add("short_painted_line", label)
            continue
        if any(x == y for x, y in zip(coords, coords[1:])):
            rep.add("zero_painted_segment", label, review=True)
        key = (p.get("type"), min(coords, coords[::-1]))
        if key in duplicates:
            rep.add("coincident_paint", f"{duplicates[key]} and {label}", review=True)
        duplicates[key] = label
        lines[label].append(coords)
    features = ("Com", "TaxiwaySign", "ProjectedMesh", "Waypoint", "HoldingPattern", "Approach",
                "Arrival", "Departure", "Leg", "Ils", "IlsReference", "Vasi", "ApproachLights")
    return dict(icao=ident, runways=len(xml.findall("Runway")), points=len(points), paths=len(paths),
                runway_details=runway_details(xml, ident, rep, args.max_start_offset),
                element_counts={k: sum(1 for _ in xml.iter(k)) for k in features},
                service_stands=len(services), vdgs=len(vdgs), local_routes=routes,
                stands=len(parking), jetways=len(jets), bindings=bound, painted_lines=len(painted),
                aprons=len(list(xml.iter("Apron"))))


def collect(source, args, rep):
    src = source.resolve(strict=True)
    base = src if src.is_dir() else src.parent
    images = set()
    expected_counts = {"runways": args.expect_runways, "stands": args.expect_stands, "jetways": args.expect_jetways,
                       "service_stands": args.expect_service_stands, "vdgs": args.expect_vdgs}
    if src.is_file() and src.suffix.lower() in (".glb", ".gltf"):
        if (args.max_start_offset is not None or args.icao or args.parallel or args.bars or args.require_local_bridges or
                any(n is not None for n in expected_counts.values())):
            raise ValueError("Airport-specific options require a PackageSources tree or placement XML")
        rep.data["gltf"] = inspect_gltf(src, base, rep, images)
        rep.data["distinct_external_images"] = len(images)
        return
    groups = None
    if src.is_dir():
        inputs = sorted(base.rglob("*.xml"))
        configs = base.rglob("*.cfg")
    else:
        try:
            entry = ET.parse(src).getroot()
        except ET.ParseError as exc:
            rep.add("invalid_xml", f"{src.name}: {exc}")
            return
        if entry.tag == "Project":
            groups, configs = project_sources(src, entry, rep)
            inputs = sorted(groups)
        else:
            inputs, configs = [src], []
    catalogue, library, objects = [], Counter(), Counter()
    model_libs = {}
    models, airports = [], []
    titles = set()
    lines = defaultdict(list)
    attributes = Counter()
    cfg = variations(configs, base, rep)
    for p in inputs:
        if not p.resolve().is_relative_to(base):
            rep.add("external_xml", p.name, review=True)
            continue
        try:
            root = ET.parse(p).getroot()
        except ET.ParseError as exc:
            rep.add("invalid_xml", f"{p.name}: {exc}")
            continue
        role = groups[p][1] if groups is not None else None
        if root.tag == "ModelInfo":
            if role in ("airport", "bgl"):
                rep.add("check_model_group", p.relative_to(base), review=True)
                continue
            if role == "modellib":
                model_libs[p] = groups[p][2]
            models.append((p, root))
            continue
        if root.tag not in ("FSData", "Airport"):
            continue
        if role is not None and role not in ("bgl", "airport"):
            rep.add("check_placement_group", p.relative_to(base), review=True)
            continue
        if root.find("DeleteNavigation") is not None:
            rep.add("global_navigation_deletion", p.relative_to(base), review=True)
        for xml in root.iter("Airport"):
            ident = xml.get("ident", "").strip().upper()
            deletions = [key for n in xml.findall("DeleteAirport") for key, v in n.attrib.items()
                         if v.strip().upper() in ("TRUE", "YES", "1")]
            owner = rep.xml_groups[p][1] if groups is not None else {}
            catalogue.append(dict(icao=ident, xml=p.relative_to(base).as_posix(), group_type=role,
                                  group=owner.get("group"), package=owner.get("package"),
                                  closed=xml.get("closed"), onlyAddIfReplace=xml.get("onlyAddIfReplace"),
                                  delete_flags=deletions))
            if not ident:
                rep.add("missing_airport_ident", p.relative_to(base))
            if not args.icao or ident.casefold() == args.icao.casefold():
                airports.append(airport(xml, args, rep, titles, lines))
        if groups is not None:
            for node in root.iter("LibraryObject"):
                name = node.get("name", "")
                try:
                    library[str(uuid.UUID(name))] += 1
                except ValueError:
                    rep.add("check_library_guid", f"{p.name} {name}", review=True)
            for node in root.iter("SimObject"):
                objects[node.get("containerTitle", "").strip().casefold()] += 1
        for item in root.iter("Polygon"):
            for attr in item.findall("Attribute"):
                attributes[attr.get("name", "")] += 1
    if not airports and not models:
        rep.add("no_supported_assets", src)
    if args.max_start_offset is not None and not airports:
        rep.add("no_runway_to_measure", src)
    if args.icao and not airports:
        rep.add("airport_not_found", args.icao)
    for key, expected in expected_counts.items():
        if expected is not None:
            if expected < 0 or not airports:
                raise ValueError(f"Check {key} against a nonnegative count and a valid airport")
            actual = sum(item[key] for item in airports)
            if expected != actual:
                rep.add("unexpected_"+key, f"Expected {expected}, found {actual}")
    if args.require_local_bridges and not titles:
        rep.add("no_jetway_title_to_check", src)
    for ident, count in Counter(row["icao"] for row in catalogue).items():
        if count > 1:
            rep.add("multiple_airport_records", f"{ident} x{count}, check overlay order", review=True)
    if groups is not None:
        eligible = [(p, xml) for p, xml in models if groups[p][1] == "simobject"]
    else:
        eligible = models
    linked = bridge_models(titles, cfg, eligible, base, args.require_local_bridges, rep)
    guids = {}
    info = []
    for p, xml in models:
        model = inspect_model(p, xml, base, rep, images, bridge=p in linked, library=model_libs.get(p))
        guid = model["guid"]
        if groups is not None:
            if p in model_libs:
                model["instances"] = library[guid] if guid else None
        if guid and guid in guids:
            rep.add("duplicate_model_guid", f"{guids[guid]} and {p.name}")
        if guid:
            guids[guid] = p.name
        info.append(model)
    rep.data["airport_records"] = catalogue
    if groups is not None:
        local_guids = {m["guid"] for (p, _), m in zip(models, info) if p in model_libs and m["guid"]}
        for missing in sorted(library.keys() - local_guids):
            rep.add("external_or_missing_library", f"{missing} x{library[missing]}", review=True)
        for missing in sorted(objects.keys() - cfg.keys() - titles):
            rep.add("external_or_missing_container", f"{missing} x{objects[missing]}", review=True)
        rep.data["library_placements"] = dict(sorted(library.items()))
        rep.data["simobject_placements"] = dict(sorted(objects.items()))
        files = {p.resolve(): p for p, _ in eligible}
        rep.data["simobject_variants"] = inventory = []
        for title, variants in sorted(cfg.items()):
            for folder, variant in variants:
                owner = rep.cfg_groups[folder]
                path = variation_model(folder, variant, files, **({} if title in titles else {"base": base, "rep": rep}))
                if not path and title not in titles:
                    rep.add("check_variation_model", f"{title} -> {variant}", review=True)
                if path and rep.xml_groups[path][1] is not owner:
                    rep.add("variation_outside_group", f"{title} -> {path.relative_to(base)}", review=True)
                inventory.append(dict(title=title, source=folder.relative_to(base).as_posix(), model=variant,
                                      group=owner["group"], package=owner["package"], instances=objects[title],
                                      model_xml=path.relative_to(base).as_posix() if path else None))
        rep.data["placements"] = dict(library_instances=sum(library.values()), unique_library_guids=len(library),
                                      resolved_library_guids=len(library.keys() & local_guids),
                                      simobject_instances=sum(objects.values()), unique_titles=len(objects),
                                      resolved_titles=sum(len(cfg.get(k, [])) == 1 for k in objects))
    rep.data.update(airports=airports, terrain_attribute_counts=attributes, models=len(info),
                    lods=sum(len(m["lods"]) for m in info), distinct_external_images=len(images), model_details=info,
                    alignment=alignment(lines, args, rep))


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("source", type=Path, help="Project XML or PackageSources. Single placement/model XML and glTF checks are partial.")
    a.add_argument("--icao", help="Filter placement checks to one airport")
    a.add_argument("--sim", choices=("2020", "2024"), help="Target simulator for taxiway XML ranges and feature review")
    a.add_argument("--max-start-offset", type=float, metavar="METRES",
                   help="Require both starts on each selected runway, test lateral error against this limit")
    a.add_argument("--expect-runways", type=int, help="Expected Runway count across selected airports")
    a.add_argument("--expect-stands", type=int, help="Expected number of parking locations across selected airports")
    a.add_argument("--expect-jetways", type=int, help="Expected number of Jetway placements across selected airports")
    a.add_argument("--expect-service-stands", type=int, help="Expected TaxiwayServiceStand count, separate from parking spots")
    a.add_argument("--expect-vdgs", type=int, help="Expected native VDGS count across selected airports")
    a.add_argument("--require-local-bridges", action="store_true", help="Every referenced bridge must be a local container")
    a.add_argument("--parallel", nargs=3, action="append", default=[], metavar=("LINE_A", "LINE_B", "SPACING_M"))
    a.add_argument("--bars", nargs=2, action="append", default=[], metavar=("AXIS", "TWO_BARS_NAME"))
    a.add_argument("--tolerance", type=float, default=.01, help="Alignment tolerance in metres (default 0.01)")
    a.add_argument("--out", help="New JSON output path")
    args = a.parse_args()
    if args.max_start_offset is not None and (not math.isfinite(args.max_start_offset) or args.max_start_offset < 0):
        a.error("Start offset must be finite and nonnegative")
    if not math.isfinite(args.tolerance) or args.tolerance < 0:
        a.error("Tolerance must be finite and nonnegative")
    rep = Report("Local sources, glTF metadata, undirected taxi routes, runway starts and requested straight-segment geometry. Not a schema, full mesh, VFS, ATC or simulator test.")
    rep.data["target_sim"] = args.sim
    collect(args.source, args, rep)
    return rep.finish(args.out)


if __name__ == "__main__":
    sys.exit(run(main))
