"""Read explicit MSFS Project asset groups and sim.cfg variations, without running SDK code."""
from collections import defaultdict
import re
import xml.etree.ElementTree as ET


def scoped(root, raw):
    # Portable relative paths. Don't follow absolute paths, UNC or outside links.
    raw = raw.strip().replace("\\", "/")
    if not raw or ":" in raw or raw.startswith("/"):
        return None
    p = (root / raw).resolve()
    return p if p.is_relative_to(root) else None


def check_output(info, rep):
    """OutputDir is a package-relative virtual path, never a local directory to open."""
    path = info["output"].replace("\\", "/")
    if not path:
        rep.add("missing_output_directory", info, review=True)
        return
    if path.startswith("/") or ":" in path:
        rep.add("invalid_output_directory", info)
        return
    depth = 0
    for part in path.split("/"):
        if part in ("", "."):
            continue
        depth += -1 if part == ".." else 1
        if depth < 0:
            rep.add("invalid_output_directory", info)
            return


def project_sources(src, project, rep):
    """Index known source groups. SDK filters, dependencies and VFS still need separate proof."""
    base = src.parent
    groups, xmls, configs = [], {}, set()
    rep.data["project"] = dict(file=src.name, groups=groups)
    # Keep source ownership separate from the JSON report. Two models can
    # point at the same glTF while belonging to different packages or groups.
    rep.asset_roots = []
    rep.xml_groups = {}
    rep.cfg_groups = {}
    seen = set()
    for pkg in project.findall("./Packages/Package"):
        raw = (pkg.text or "").strip()
        definition = scoped(base, raw)
        if not definition or not definition.is_file():
            rep.add("package_definition_missing_or_outside_project", raw)
            continue
        if definition in seen:
            rep.add("repeated_package_definition", raw)
            continue
        seen.add(definition)
        try:
            root = ET.parse(definition).getroot()
        except ET.ParseError as exc:
            rep.add("invalid_xml", f"{raw}: {exc}")
            continue
        items = root.findall("./AssetGroups/AssetGroup")
        if root.tag != "AssetPackage" or not items:
            rep.add("unsupported_package_definition", raw)
            continue
        labels = set()
        for item in items:
            kind = item.findtext("Type", "").strip()
            folder = item.findtext("AssetDir", "").strip()
            label = item.get("Name", "")
            if label.strip().casefold() in labels:
                rep.add("ambiguous_asset_group", f"{definition.name}: {label}")
            labels.add(label.strip().casefold())
            info = dict(package=definition.stem, version=root.get("Version"), group=label, type=kind,
                        source=folder, output=item.findtext("OutputDir", "").strip())
            groups.append(info)
            check_output(info, rep)
            path = scoped(base, folder)
            if not kind or not label:
                rep.add("check_asset_group", info, review=True)
            if not path:
                rep.add("unscanned_asset_directory", info, review=True)
                continue
            if not path.is_dir():
                rep.add("missing_asset_directory", info)
                continue
            if path != base:
                rep.asset_roots.append((path, info))
            role = kind.casefold()
            if role not in {"bgl", "airport", "modellib", "simobject", "artproj"}:
                info["scan"] = "directory only"
                continue
            if path == base:
                rep.add("unscanned_asset_directory", info, review=True)
                continue
            count = 0
            for p in sorted(path.rglob("*")):
                if not p.is_file() or (p.suffix.lower() != ".xml" and p.name.lower() != "sim.cfg"):
                    continue
                if not p.resolve().is_relative_to(path):
                    rep.add("external_asset", p.relative_to(base), review=True)
                    continue
                if p.name.lower() == "sim.cfg":
                    if role == "simobject":
                        configs.add(p)
                        rep.cfg_groups[p.parent] = info
                    continue
                if p in xmls:
                    rep.add("overlapping_asset_groups", f"{p.relative_to(base)}: {xmls[p][0]} / {label}", review=True)
                else:
                    xmls[p] = (label, role, path)
                    rep.xml_groups[p] = (path, info)
                count += 1
            info["xml_count"] = count
            if not count:
                rep.add("group_without_xml", info, review=True)
    if not groups:
        rep.add("no_declared_groups", src.name)
    if len(seen) > 1:
        rep.add("check_cross_package_dependencies", "References pooled across declared packages", review=True)
    return xmls, configs


def cfg_sections(p, base=None, rep=None):
    """Only the simple, explicit name=value form used for standard model variants."""
    section, values = None, {}
    for line_no, raw in enumerate(p.read_text(encoding="utf-8-sig", errors="replace").splitlines(), 1):
        line = raw.split(";", 1)[0].strip()
        if line.startswith("[") and line.endswith("]"):
            if section is not None:
                yield section, values
            section, values = line[1:-1].strip().casefold(), {}
        elif "=" in line:
            key, value = line.split("=", 1)
            key = key.strip().casefold()
            value = value.strip().strip('"').strip()
            if rep is not None and key in values and (
                    (section == "models" and key == "normal") or
                    (key in ("model", "title") and re.fullmatch(r"fltsim\.\d+", section or ""))):
                rep.add("duplicate_cfg_field", f"{p.relative_to(base).as_posix()}:{line_no} "
                        f"[{section}] {key}: {values[key]!r} / {value!r}", review=values[key] == value)
            values[key] = value
    if section is not None:
        yield section, values


def variations(paths, base, rep):
    titles = defaultdict(list)
    for p in sorted(paths):
        if p.name.lower() != "sim.cfg" or not p.resolve().is_relative_to(base):
            continue
        indices = []
        for section, fields in cfg_sections(p, base, rep):
            match = re.fullmatch(r"fltsim\.(\d+)", section)
            if not match:
                continue
            indices.append(int(match[1]))
            title = fields.get("title", "").casefold()
            if not title:
                rep.add("missing_variation_title", f"{p.relative_to(base)} [{section}]", review=True)
                continue
            titles[title].append((p.parent, fields.get("model", "")))
        if sorted(indices) != list(range(len(indices))):
            rep.add("check_variation_indices", f"{p.relative_to(base)} {indices}", review=True)
    for title, refs in titles.items():
        if len(refs) != 1:
            rep.add("duplicate_title", title)
    return titles


def variation_model(folder, variant, files, *, base=None, rep=None):
    """Follow the explicit model.cfg normal entry to an indexed ModelInfo XML."""
    sub = "model" + ("." + variant if variant else "")
    if re.search(r"[\\/:]", sub):
        return None
    conf = scoped(folder.resolve(), sub + "/model.cfg")
    if not conf or not conf.is_file():
        return None
    names = [v["normal"] for k, v in cfg_sections(conf, base, rep) if k == "models" and v.get("normal")]
    if len(names) != 1:
        return None
    target = scoped(conf.parent, names[0])
    return files.get(target) if target and target.parent == conf.parent else None


def bridge_models(titles, cfg, models, base, strict, rep):
    """Resolve each title independently, including several model.* folders in one container."""
    files = {p.resolve(): p for p, _ in models}
    result = {}
    for title in sorted(titles):
        if title not in cfg:
            rep.add("external_or_missing_container", title, review=not strict)
            continue
        if len(cfg[title]) != 1:
            continue
        folder, variant = cfg[title][0]
        model = variation_model(folder, variant, files, base=base, rep=rep)
        if model:
            result[title] = model
        else:
            sub = "model" + ("." + variant if variant else "")
            rep.add("bridge_model_cfg_unresolved", f"{title} -> {folder.relative_to(base)}/{sub}/model.cfg",
                    review=not strict)
    rep.data["bridge_models"] = {t: p.relative_to(base).as_posix() for t, p in result.items()}
    return set(result.values())
