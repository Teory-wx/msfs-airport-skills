"""Validate a modular airport plan and trace reuse, change impact and actual project bindings."""
import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import sys
import uuid

from audit_common import Report, load_json, run
from project_sources import scoped


def required(row, key):
    value = row[key]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Expected non-empty string for {key}")
    return value.strip()


def strings(seq, name):
    if not isinstance(seq, list) or not all(isinstance(k, str) and k.strip() for k in seq) or len(seq) != len(set(seq)):
        raise ValueError(f"Expected unique strings for {name}")
    return set(seq)


def numeric(v):
    return type(v) is int or type(v) is float and math.isfinite(v)


def canonical_values(v):
    if type(v) is float and v.is_integer():
        return int(v)
    if isinstance(v, dict):
        return {k: canonical_values(x) for k, x in v.items()}
    if isinstance(v, list):
        return [canonical_values(x) for x in v]
    return v


def dependencies(modules, root, rep, focus=None):
    if not isinstance(modules, dict) or not modules:
        raise ValueError("No modules")
    tree = {}
    for key, mod in modules.items():
        if not key.strip():
            raise ValueError("Missing module ID")
        for field in ("revision", "source", "scope"):
            required(mod, field)
        params = strings(mod.get("parameters", []), f"{key}.parameters")
        if not isinstance(mod.get("bounds", {}), dict):
            raise ValueError(f"{key}.bounds must be an object")
        for param, spec in mod.get("bounds", {}).items():
            if (param not in params or not isinstance(spec, dict) or not spec or set(spec) - {"min", "max", "integer"}
                    or type(spec.get("integer", False)) is not bool
                    or any(not numeric(spec[k]) for k in ("min", "max") if k in spec)
                    or spec.get("min", -math.inf) > spec.get("max", math.inf)):
                raise ValueError(f"Invalid parameter bounds for {key}.{param}")
        tree[key] = strings(mod.get("requires", []), f"{key}.requires")
    closure = {}

    def visit(k, chain):
        if k not in tree or k in chain:
            raise ValueError("Missing module or dependency cycle: " + " -> ".join(chain + [k]))
        if k not in closure:
            closure[k] = {k}
            for child in sorted(tree[k]):
                if modules[child]["scope"] not in ("shared", modules[k]["scope"]):
                    rep.add("invalid_scope_dependency", f"{k} -> {child}")
                closure[k].update(visit(child, chain + [k]))
        return closure[k]

    for k in tree:
        visit(k, [])
    selected = set(tree) if focus is None else {
        name for group in focus["groups"].values() for asset in group["assets"]
        for name in closure[asset["module"]]}
    for key in sorted(selected):
        mod = modules[key]
        if not str(mod.get("rights") or "").strip() or str(mod["rights"]).strip().casefold() == "pending":
            rep.add("review_rights", key, review=True)
        if root:
            path = scoped(root, mod["source"])
            if not path or not path.exists():
                rep.add("missing_source", f"{key}: {mod['source']}")
    return closure


def gate_key(fields):
    if not isinstance(fields, (list, tuple)) or len(fields) != 3:
        raise ValueError("Use [name, number, suffix] for each gate")
    a, n, s = fields
    if not str(n).isdecimal() or not isinstance(a, str) or not a.strip() or not isinstance(s, str):
        raise ValueError(f"Bad gate: {fields}")
    return a.strip().upper(), str(int(n)), (s or "NONE").strip().upper()


def compare_export(a, kind, item, where, icao, group, package, rep):
    guid, title = item.get("guid"), item.get("title")
    model = item.get("model_xml")
    expected = item.get("instances")
    if (kind == "modellib" and not guid) or (kind == "simobject" and not title):
        rep.add("no_export_identifier", where, review=True)
    if item.get("airport_xml"):
        candidates = [r for r in a["airport_records"] if r["icao"] == icao and
                      r["package"] == package and r["group"] == group and r["xml"] == item["airport_xml"]]
        if len(candidates) != 1:
            rep.add("airport_group_mismatch", f"{where} {item['airport_xml']}")
    if guid:
        key = str(uuid.UUID(guid))
        count = a["library_placements"].get(key, 0)
        rows = [m for m in a["model_details"] if m["guid"] == key and "instances" in m]
        if len(rows) != 1 or rows[0]["group"] != group or rows[0].get("package") != package:
            rep.add("model_group_mismatch", f"{where} {guid}")
        elif model and model != rows[0]["xml"]:
            rep.add("model_path_mismatch", f"{where} {model} != {rows[0]['xml']}")
    elif title:
        key = title.casefold()
        count = a["simobject_placements"].get(key, 0)
        variants = [x for x in a["simobject_variants"] if x["title"] == key]
        if len(variants) != 1 or variants[0]["group"] != group or variants[0]["package"] != package:
            rep.add("container_group_mismatch", f"{where} {title}")
        elif model and model != variants[0]["model_xml"]:
            rep.add("bridge_variant_mismatch" if "gates" in item else "variant_mismatch",
                    f"{where} {model} != {variants[0]['model_xml']}")
        if "gates" in item:
            actual = Counter(gate_key(b["stand"]) for field in a["airports"] if field["icao"].upper() == icao
                             for b in field["bindings"] if b["container"].casefold() == key)
            wanted = Counter(gate_key(k) for k in item["gates"])
            if actual != wanted:
                rep.add("gate_assignment", f"{where} expected {wanted}, found {actual}")
    else:
        return
    if expected is not None and count != expected:
        rep.add("placement_count", f"{where} planned {expected}, found {count}")


def check(doc, args, rep):
    if doc.get("format") != 1 or not isinstance(doc["sites"], dict) or not doc["sites"]:
        raise ValueError("Expected format=1 and a nonempty sites object")
    modules = doc["modules"]
    focus = doc["sites"][args.focus] if args.focus else None
    tree = dependencies(modules, args.source_root.resolve(strict=True) if args.source_root else None, rep, focus)
    if focus is not None:
        rep.data["source_and_rights_site"] = args.focus
    audits = {}
    for name, filename in args.audit:
        if name in audits or name not in doc["sites"]:
            raise ValueError(f"Unknown or repeated site {name}")
        data = load_json(filename)
        if not data.get("project") or "library_placements" not in data:
            raise ValueError("Use a current airport_audit.py report from Project XML")
        if data.get("result") != "checked":
            rep.add("check_input_report", f"{name}: {data.get('result')}", review=data.get("result") == "review")
        audits[name] = data
    impact = defaultdict(set)
    consumers = defaultdict(set)
    identifiers = {}
    signatures = defaultdict(list)
    sites = {}
    for key, site in doc["sites"].items():
        icao = required(site, "icao").upper()
        sim, package = required(site, "sim"), required(site, "package")
        if sim not in ("2020", "2024") or not site["groups"]:
            raise ValueError(f"{key}: check sim and groups")
        audit = audits.get(key)
        if audit:
            if sim != audit.get("target_sim") or icao not in {x["icao"].upper() for x in audit["airports"]}:
                rep.add("wrong_airport_or_sim", key)
            declared = {(g["group"], g["type"].casefold()) for g in audit["project"]["groups"]
                        if g["package"] == package}
        seen, used, counts = set(), set(), []
        for group, spec in site["groups"].items():
            kind = required(spec, "type").casefold()
            label = f"{key}/{group}"
            if kind == "airport" and sim == "2020":
                rep.add("airport_group_target", label)
            if audit and (group, kind) not in declared:
                rep.add("missing_or_wrong_group", label)
            if not group.strip() or not spec["assets"]:
                raise ValueError(f"{label}: no assets")
            for item in spec["assets"]:
                module, variant = required(item, "module"), required(item, "variant")
                where = f"{label}/{module}@{variant}"
                if item.get("inventory_only"):
                    if args.focus is None or args.focus == key:
                        rep.add("directory_inventory_only", where, review=True)
                if module not in tree:
                    raise ValueError("Unknown module " + module)
                values = item.get("params", {})
                if (not isinstance(values, dict) or set(values) != set(modules[module].get("parameters", []))
                        or any(v is None or isinstance(v, str) and not v.strip() for v in values.values())):
                    rep.add("parameter_mismatch", where)
                elif modules[module].get("bounds"):
                    for param, limits in modules[module]["bounds"].items():
                        v = values[param]
                        if (not numeric(v) or not limits.get("min", -math.inf) <= v <= limits.get("max", math.inf)
                                or limits.get("integer") and int(v) != v):
                            rep.add("parameter_bounds", f"{where} {param}={v} outside {limits}")
                if (module, variant) in seen:
                    rep.add("duplicate_site_variant", where)
                seen.add((module, variant))
                for k in tree[module]:
                    used.add(k)
                    if modules[k]["scope"] not in ("shared", icao):
                        rep.add("site_module_leak", f"{where} -> {k}")
                    consumers[k].add(key)
                    impact[k].add(label)
                sig = (module, json.dumps(canonical_values(values), sort_keys=True, ensure_ascii=False, allow_nan=False))
                signatures[sig].append(where)
                if "instances" in item:
                    n = item["instances"]
                    if type(n) is not int or n < 0:
                        raise ValueError(f"{where}: instances must be a nonnegative integer")
                    counts.append(n)
                if ("guid" in item and kind != "modellib") or (
                        ("title" in item or "gates" in item) and kind != "simobject"):
                    rep.add("wrong_asset_kind", where)
                if "gates" in item:
                    if not item.get("title") or not isinstance(item["gates"], list):
                        raise ValueError(f"{where}: gates need a title and a list of gate keys")
                    for gate in item["gates"]:
                        gate_key(gate)
                for field in ("guid", "title"):
                    if field not in item:
                        continue
                    raw = required(item, field)
                    value = str(uuid.UUID(raw)) if field == "guid" else raw.casefold()
                    identity = (sim, field, value)
                    if identity in identifiers:
                        rep.add("export_id_collision", f"{where} / {identifiers[identity]}: {value}")
                    identifiers[identity] = where
                if audit:
                    compare_export(audit, kind, item, where, icao, group, package, rep)
        sites[key] = dict(groups=len(site["groups"]), variants=len(seen), modules_including_dependencies=sorted(used),
                          counted_variants=len(counts), planned_instances=sum(counts),
                          repeat_placements=sum(max(0, n-1) for n in counts), compared=bool(audit))
    changes = args.changed or sorted(modules)
    unknown = set(changes) - modules.keys()
    if unknown:
        raise ValueError(f"Unknown changed modules: {sorted(unknown)}")
    airports = {k: {doc["sites"][x]["icao"].upper() for x in v} for k, v in consumers.items()}
    rep.data.update(sites=sites, cross_airport_modules={k: sorted(v) for k, v in sorted(airports.items()) if len(v) > 1},
                    shared_usage={k: sorted(v) for k, v in sorted(consumers.items()) if len(v) > 1},
                    impact={k: sorted(impact[k]) for k in changes},
                    matching_parameter_sets=[v for v in signatures.values() if len(v) > 1],
                    unused_in_plan=sorted(modules.keys() - consumers.keys()))


def seed(pairs, path):
    """Import a conservative editable snapshot of local, explicitly declared project resources."""
    doc = {"format": 1, "note": "Draft only. Check the original reports and rights. Replace SDK paths with "
           "editable sources, group related variants and add dependencies before promoting shared modules.",
           "modules": {}, "sites": {}}
    for raw, filename in pairs:
        icao, audit = raw.upper(), load_json(filename)
        sim = audit.get("target_sim")
        if sim not in ("2020", "2024") or not audit.get("project") or audit.get("result") not in ("checked", "review"):
            raise ValueError("Use a non-failing Project XML report with --sim")
        key = f"{icao}-{sim}"
        records = [r for r in audit["airport_records"] if r["icao"] == icao]
        if len(records) != 1 or not any(x["icao"].upper() == icao for x in audit["airports"]):
            raise ValueError(f"Select a single unambiguous airport record: {icao}")
        field = records[0]
        package = field["package"]
        if key in doc["sites"] or len({g["package"] for g in audit["project"]["groups"]}) != 1:
            raise ValueError("Use one package per report and distinct airport/simulator keys")
        groups = {}
        types = {g["group"]: g for g in audit["project"]["groups"]}
        if len(types) != len(audit["project"]["groups"]):
            raise ValueError("Ambiguous asset group names")
        doc["sites"][key] = dict(icao=icao, sim=sim, package=package, groups=groups,
                                 imported_result=audit["result"])

        def add(group, suffix, source, **fields):
            name = f"{key}.{suffix}"
            if name in doc["modules"]:
                raise ValueError("Ambiguous source: " + name)
            doc["modules"][name] = dict(revision=types[group]["version"] or "unversioned",
                                        scope=icao, source=source, rights="pending")
            spec = groups.setdefault(group, dict(type=types[group]["type"], assets=[]))
            spec["assets"].append(dict(module=name, variant="imported", **fields))

        add(field["group"], "field", field["xml"], airport_xml=field["xml"])
        for m in audit["model_details"]:
            if "instances" in m and m["guid"]:
                add(m["group"], "lib." + m["guid"], m["xml"], guid=m["guid"],
                    model_xml=m["xml"], instances=m["instances"])
        gates = defaultdict(list)
        for airport in audit["airports"]:
            if airport["icao"].upper() == icao:
                for b in airport["bindings"]:
                    gates[b["container"].casefold()].append(b["stand"])
        for var in audit["simobject_variants"]:
            title = var["title"]
            optional = {}
            if title in gates:
                optional["gates"] = gates[title]
            if var["model_xml"]:
                optional["model_xml"] = var["model_xml"]
            add(var["group"], "sim." + title, var["source"] + "/sim.cfg",
                title=title, instances=var["instances"], **optional)
        for group, spec in types.items():
            if group in groups:
                continue
            # Capture other declared groups, without inventing an export, GUID or count.
            folder = spec["source"].replace("\\", "/").rstrip("/")
            if (not group.strip() or not folder or ":" in folder or folder.startswith("/") or
                    not Path(folder).parts or ".." in Path(folder).parts):
                raise ValueError(f"Check group name and AssetDir manually before import: {group!r}")
            add(group, "group." + group, folder, inventory_only=True)
    with Path(path).open("x", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print("Draft:", len(doc["sites"]), "sites,", len(doc["modules"]), "entries.", path)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path, nargs="?")
    parser.add_argument("--seed", nargs=2, action="append", metavar=("ICAO", "PROJECT_REPORT"),
                        help="Start an editable plan from one or more single-package audits. Requires --out")
    parser.add_argument("--audit", nargs=2, action="append", default=[], metavar=("SITE", "PROJECT_REPORT"))
    parser.add_argument("--source-root", type=Path, help="Check editable source paths under this root")
    parser.add_argument("--focus", help="Limit editable file and rights checks to this site and its dependencies")
    parser.add_argument("--changed", action="append", help="List groups affected by this module; repeatable")
    parser.add_argument("--out", help="Write a new report")
    args = parser.parse_args()
    if args.seed:
        if not args.out or args.plan or args.changed or args.audit or args.source_root or args.focus:
            parser.error("Use --seed ICAO REPORT [--seed ...] --out NEW_PLAN")
        return seed(args.seed, args.out)
    if not args.plan:
        parser.error("Supply a plan or --seed")
    rep = Report("Declared modules and dependencies. Optional project comparisons cover listed exports only. "
                 "No SDK build, runtime compatibility, geometric equivalence or licensing proof.")
    check(load_json(args.plan), args, rep)
    return rep.finish(args.out)


if __name__ == "__main__":
    sys.exit(run(main))
