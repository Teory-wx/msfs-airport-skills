"""Read glTF and ModelInfo metadata without loading large vertex streams."""
from collections import Counter
import json
import math
from pathlib import Path
import re
import struct
from urllib.parse import unquote, unquote_to_bytes
import uuid
from audit_common import load_json

CHAINS = {"IK_MainHandle", "IK_SecondaryHandle", "IK_WheelsGroundLock"}
HOOD = {"Left_Bend", "Right_Bend", "Left_Deployment", "Right_Deployment",
        "Top_Horizontal", "Top_Vertical"}
SIZE = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
FIELDS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
BASE64_BODY = re.compile(r"[A-Za-z0-9+/]*={0,2}")


def local_file(root, src, name, report, *, image=False, library=None, owner=None):
    source = src.relative_to(root).as_posix()

    def resolved(target):
        # Keep the original ModelInfo's group through glTF -> buffer/image.
        # A shared file may be intentional, but existence alone cannot prove
        # the SDK will put it in the requested package.
        group = getattr(report, "xml_groups", {}).get(owner or src)
        if group and not target.is_relative_to(group[0]):
            info = group[1]
            providers = [f"{g['package']}/{g['group']}" for folder, g in report.asset_roots
                         if target.is_relative_to(folder)]
            report.add("dependency_outside_asset_group",
                       f"{info['package']}/{info['group']}: {source} -> {target.relative_to(root).as_posix()} "
                       f"({', '.join(providers) or 'no declared AssetDir'})", review=True)
        return target

    if not isinstance(name, str) or not name:
        report.add("empty_dependency", source)
        return
    ref = unquote(name).replace("\\", "/")
    if ref.startswith("/") or ":" in ref:
        report.add("non_local_reference", f"{source} -> {name}", review=True)
        return
    p = (src.parent / ref).resolve()
    if not p.is_relative_to(root):
        report.add("reference_outside_input", f"{source} -> {name}", review=True)
        return
    if not p.is_file():
        # SDK SimObject exports can store only the image basename. Never
        # satisfy a dependency by searching arbitrary sibling containers.
        if image and "/" not in ref and src.parent.name.lower().split(".")[0] == "model":
            container = src.parent.parent
            candidate = (container / "texture" / ref).resolve()
            if (candidate.is_relative_to(root) and candidate.is_file()
                    and (container / "sim.cfg").is_file()):
                report.add("review_simobject_texture", f"{source} -> {candidate.relative_to(root).as_posix()}", review=True)
                return resolved(candidate)
        if image and "/" not in ref and library and src.is_relative_to(library):
            candidate = (library / "texture" / ref).resolve()
            if candidate.is_relative_to(library) and candidate.is_file():
                report.add("review_modellib_texture", f"{source} -> {candidate.relative_to(root).as_posix()}", review=True)
                return resolved(candidate)
        report.add("missing_dependency", f"{source} -> {name}")
        return
    return resolved(p)


def buffer_size(item):
    n = item.get("byteLength")
    # glTF integer values may use JSON decimal or exponent notation.
    if type(n) is float and n.is_integer():
        n = int(n)
    return n if type(n) is int and n > 0 else 0


def check_glb_chunks(stream, size, doc, source, report):
    """glTF 2.0 sections 3.6.1.2, 4.4.3. Inspect headers and up to three padding bytes."""
    buffers = doc.get("buffers", [])
    internal = bool(buffers) and "uri" not in buffers[0]
    first = stream.tell()
    if first % 4:
        report.add("glb_chunk_alignment", f"{source} JSON")
    found = False
    while stream.tell() < size:
        offset = stream.tell()
        header = stream.read(8)
        if len(header) != 8:
            report.add("glb_truncated_chunk", f"{source} header at {offset}")
            return
        length, kind = struct.unpack("<I4s", header)
        end = stream.tell() + length
        if end > size:
            report.add("glb_truncated_chunk", f"{source} {kind!r} ends at {end}, file size {size}")
            return
        if length % 4:
            report.add("glb_chunk_alignment", f"{source} {kind!r} length {length}")
        if kind == b"JSON" or (kind == b"BIN\0" and offset != first):
            report.add("glb_chunk_order", f"{source} {kind!r} at {offset}")
        elif kind == b"BIN\0" and internal:
            found = True
            expected = buffer_size(buffers[0])
            padding = length - expected
            if not 0 <= padding <= 3:
                report.add("buffer_length", f"{source} BIN {length}, declared {expected}")
            elif padding:
                stream.seek(end - padding)
                if stream.read(padding) != bytes(padding):
                    report.add("glb_bin_padding", f"{source} expected {padding} zero bytes")
        # Unknown chunk types are reserved for extensions.
        stream.seek(end)
    if internal and not found:
        report.add("glb_missing_bin", source)


def document(path, report=None, source=None):
    """Read JSON for dependency discovery. During an audit also check the GLB container."""
    if path.suffix.lower() != ".glb":
        return load_json(path)
    with path.open("rb") as stream:
        raw = stream.read(20)
        if len(raw) == 20:
            magic, version, total, n, kind = struct.unpack("<4s3I4s", raw)
            size = path.stat().st_size
            if (magic, version, kind) == (b"glTF", 2, b"JSON") and n <= size - 20:
                doc = json.loads(stream.read(n).decode("utf-8"))
                if report is not None:
                    if total != size:
                        report.add("glb_file_length", f"{source} size {size}, declared {total}")
                    check_glb_chunks(stream, size, doc, source, report)
                return doc
    raise ValueError(f"Invalid glTF 2 binary header in {path}")


def data_buffer_size(uri):
    """Count base64 bytes without decoding the entire vertex stream."""
    comma = uri.find(",")
    if comma < 0:
        raise ValueError("missing data separator")
    mime, *params = uri[5:comma].lower().split(";")
    if mime not in ("application/octet-stream", "application/gltf-buffer"):
        raise ValueError("invalid buffer media type")
    encoded = bool(params) and params[-1] == "base64"
    if any("=" not in p for p in (params[:-1] if encoded else params)):
        raise ValueError("invalid data URI parameter")
    start = comma + 1
    if not encoded:
        if re.search(r"%(?![0-9a-fA-F]{2})", uri[start:]):
            raise ValueError("invalid percent escape")
        return len(unquote_to_bytes(uri[start:]))
    if "%" in uri:
        uri = unquote(uri[start:])
        start = 0
    n = len(uri) - start
    if n % 4 or not BASE64_BODY.fullmatch(uri, start):
        raise ValueError("invalid base64")
    return n // 4 * 3 - int(uri.endswith("=")) - int(uri.endswith("=="))


def check_buffers(path, g, root, report, images, optimized, library=None, owner=None):
    source = path.relative_to(root).as_posix()
    for i, item in enumerate(g.get("buffers", [])):
        label = f"{source} buffer {i}"
        expected = buffer_size(item)
        if not expected:
            report.add("buffer_length", f"{label} requires a positive integer byteLength")
            continue
        uri = item.get("uri")
        if "uri" not in item:
            if i == 0 and path.suffix.lower() == ".glb":
                continue  # Already checked against the second GLB chunk.
            # Meshopt can use URI-less placeholders for uncompressed fallback data.
            meshopt = {"EXT_meshopt_compression", "KHR_meshopt_compression"}
            report.add("missing_buffer_uri", label, review=bool(meshopt.intersection(g.get("extensionsRequired", []))))
            continue
        if not isinstance(uri, str) or not uri:
            report.add("missing_buffer_uri", label)
            continue
        if uri[:5].lower() == "data:":
            try:
                size = data_buffer_size(uri)
            except ValueError as exc:
                report.add("buffer_data_uri", f"{label} {exc}")
                continue
        else:
            p = local_file(root, path, uri, report, owner=owner)
            if not p:
                continue
            size = p.stat().st_size
            label += f" / {uri}"
        if size < expected:
            report.add("buffer_length", f"{label} size {size}, declared {expected}")
    for x in g.get("images", []):
        uri = x.get("uri")
        if not uri:
            if "bufferView" not in x:
                report.add("unresolved_image", source, review=True)
        elif not uri.startswith("data:"):
            p = local_file(root, path, uri, report, image=True, library=library, owner=owner)
            if p:
                images.add(str(p.relative_to(root)))
    views = g.get("bufferViews", [])
    for i, view in enumerate(views):
        n = view["buffer"]
        start, length = view.get("byteOffset", 0), view["byteLength"]
        if (not 0 <= n < len(g["buffers"]) or length <= 0 or start < 0 or
                start+length > buffer_size(g["buffers"][n])):
            report.add("buffer_view", f"{source} view {i}")
    if optimized:
        return
    for i, acc in enumerate(g.get("accessors", [])):
        if "bufferView" not in acc:
            continue  # sparse or extension-owned
        if not 0 <= acc["bufferView"] < len(views):
            report.add("accessor_view", f"{source} accessor {i}")
            continue
        view = views[acc["bufferView"]]
        if acc["componentType"] not in SIZE or acc["type"] not in FIELDS:
            report.add("custom_accessor", f"{source} accessor {i}", review=True)
            continue
        width = SIZE[acc["componentType"]]
        n = FIELDS[acc["type"]]
        if acc["type"].startswith("MAT"):
            side = math.isqrt(n)
            width = side * ((side*width+3)//4*4)
        else:
            width *= n
        step, count, offset = view.get("byteStride", width), acc["count"], acc.get("byteOffset", 0)
        if (step < width or count < 1 or offset < 0 or
                offset + step*(count-1) + width > view["byteLength"]):
            report.add("accessor_bounds", f"{source} accessor {i}")


def inspect_gltf(path, root, report, images, chains=None, required=None, constrained=(), library=None, owner=None):
    source = path.relative_to(root).as_posix()
    g = document(path, report, source)
    if g.get("asset", {}).get("version") != "2.0":
        report.add("not_gltf2", source)
    extensions = g.get("asset", {}).get("extensions", {})
    optimized = "ASOBO_asset_optimized" in g.get("extensionsUsed", []) or "ASOBO_asset_optimized" in extensions
    check_buffers(path, g, root, report, images, optimized, library, owner)
    nodes, clips, mats = g.get("nodes", []), g.get("animations", []), g.get("materials", [])
    names = [n.get("name", "") for n in nodes]
    by_name = {n: i for i, n in enumerate(names) if n}
    links = {}
    for i, node in enumerate(nodes):
        for child in node.get("children", []):
            if not 0 <= child < len(nodes) or child == i or child in links:
                report.add("invalid_node_child", f"{source}: {i} -> {child}")
            else:
                links[child] = i
    movable = set()
    for label, (start, end) in (chains or {}).items():
        if names.count(start) != 1 or names.count(end) != 1 or not start or not end:
            report.add("ik_missing_or_ambiguous", f"{source} {label} {start} -> {end}")
            continue
        idx, visited = by_name[end], set()
        while idx in links and idx not in visited:
            visited.add(idx)
            idx = links[idx]
            movable.add(names[idx])
            if idx == by_name[start]:
                break
        if idx != by_name[start] or not visited or start == end:
            report.add("ik_not_descendant", f"{source} {label}")
    for name in constrained:
        if names.count(name) != 1:
            report.add("ik_constraint_node", f"{source} {name}")
        elif isinstance(constrained, dict) and constrained[name] and name not in movable:
            report.add("ik_dof_outside_moving_chain", f"{source} {name}", review=True)
    for skin in g.get("skins", []):
        joints = skin.get("joints", [])
        if not joints or len(set(joints)) != len(joints) or any(j < 0 or j >= len(nodes) for j in joints):
            report.add("bad_skin_joints", source)
        if "inverseBindMatrices" in skin:
            m = g["accessors"][skin["inverseBindMatrices"]]
            if m["type"] != "MAT4" or m["count"] < len(joints):
                report.add("inverse_bind_count", source)
    anim = [a.get("name") for a in clips]
    for name in required or ():
        if anim.count(name) != 1:
            report.add("missing_ik_clip", f"{source}: {name}")
    for clip in clips:
        if not clip.get("channels"):
            report.add("empty_animation", source)
        pairs = set()
        for channel in clip.get("channels", []):
            t = channel["target"]
            if "node" in t and not 0 <= t["node"] < len(nodes):
                report.add("animation_target", f"{source}: {t}")
            key = t.get("node"), t.get("path")
            if key in pairs and key[0] is not None:
                report.add("duplicate_animation_target", f"{source}: {key}")
            pairs.add(key)
            if not 0 <= channel["sampler"] < len(clip.get("samplers", [])):
                report.add("animation_sampler", source)
    triangles = primitives = 0
    for mesh in g.get("meshes", []):
        for pr in mesh["primitives"]:
            primitives += 1
            attrs = pr["attributes"]
            if pr.get("mode", 4) == 4 and not optimized:
                n = g["accessors"][pr["indices"] if "indices" in pr else attrs["POSITION"]]["count"]
                if n % 3:
                    report.add("incomplete_triangles", source)
                triangles += n // 3
            if "material" not in pr:
                continue
            if not 0 <= pr["material"] < len(mats):
                report.add("material_index", source)
                continue
            m = mats[pr["material"]]
            if "normalTexture" in m and "TANGENT" not in attrs and not optimized:
                report.add("normal_without_tangent", f"{source} / {m.get('name')}", review=True)
            if not optimized:
                pbr = m.get("pbrMetallicRoughness", {})
                for slot in ("baseColorTexture", "normalTexture", "metallicRoughnessTexture", "occlusionTexture", "emissiveTexture"):
                    tex = m.get(slot, pbr.get(slot))
                    if not tex:
                        continue
                    if not 0 <= tex["index"] < len(g.get("textures", [])):
                        report.add("texture_index", f"{source} {slot}")
                    uv = tex.get("extensions", {}).get("KHR_texture_transform", {}).get("texCoord", tex.get("texCoord", 0))
                    if "TEXCOORD_" + str(uv) not in attrs:
                        report.add("missing_uv_set", f"{source} {slot} UV{uv}")
    return dict(file=path.name, path=source, sdk_optimized=optimized, nodes=len(nodes), meshes=len(g.get("meshes", [])),
                unique_triangles=None if optimized else triangles, primitives=primitives,
                image_entries=len(g.get("images", [])),
                embedded_images=sum("bufferView" in image or image.get("uri", "").startswith("data:") for image in g.get("images", [])),
                alpha_modes=dict(Counter(m.get("alphaMode", "OPAQUE") for m in mats)),
                normal_convention=extensions.get("ASOBO_normal_map_convention", {}).get("tangent_space_convention"),
                emissive_materials=sum(bool(m.get("emissiveTexture")) or any(m.get("emissiveFactor", []))
                    or "ASOBO_material_emissive" in m.get("extensions", {}) for m in mats),
                light_extensions=[e for e in g.get("extensionsUsed", []) if "light" in e.lower()],
                skins=len(g.get("skins", [])), clips=anim, channels=sum(len(a.get("channels", [])) for a in clips))


def sdk_attribute(element, key, alternate, source, rep):
    """Read only the spellings used by the SDK field tables and samples."""
    keys = [k for k in element.attrib if k.casefold() == key.casefold()]
    if any(k not in (key, alternate) for k in keys):
        rep.add("unknown_model_attribute_case", f"{source} {element.tag} {keys}", review=True)
    if key in keys and alternate in keys:
        rep.add("duplicate_model_attribute", f"{source} {element.tag} {keys}",
                review=element.get(key) == element.get(alternate))
    return element.get(key, element.get(alternate))


def inspect_model(path, xml, root, rep, images, bridge=False, library=None):
    source = path.relative_to(root).as_posix()
    guid = sdk_attribute(xml, "guid", "GUID", source, rep) or ""
    if guid:
        try:
            guid = str(uuid.UUID(guid))
        except ValueError:
            rep.add("model_guid", f"{source} {guid}")
    lods = xml.findall("./LODS/LOD")
    rows = []
    chains = {}
    for chain in xml.findall("IKChain"):
        name = chain.get("Name")
        if not name or name in chains:
            rep.add("duplicate_or_unlabelled_chain", source)
        chains[name] = (chain.findtext("Start"), chain.findtext("End"))
    constraints = {}
    for item in xml.findall("IKConstraint"):
        node = item.findtext("Node")
        if node in constraints:
            rep.add("duplicate_ik_constraint", f"{source} {node}", review=True)
        constraints[node] = any(c.tag in {"X", "Y", "Z", "Pitch", "Bank", "Heading"} for c in item)
        for dof in item:
            low, high = dof.get("min", dof.get("Min")), dof.get("max", dof.get("Max"))
            if low is not None and high is not None:
                lo, hi = float(low), float(high)
                if not (math.isfinite(lo) and math.isfinite(hi) and lo <= hi):
                    rep.add("ik_limit", f"{source} {item.findtext('Node')} {dof.tag}")
    bridge = bridge or bool({"IK_SecondaryHandle", "IK_WheelsGroundLock"} & chains.keys())
    required = set()
    if bridge:
        for name in sorted(CHAINS - chains.keys()):
            rep.add("missing_bridge_chain", f"{source}: {name}")
        controls = set()
        for template in xml.iter("UseTemplate"):
            name = template.get("Name", "")
            match = re.search(r"Jetway_Hood_(.+)$", name, re.I)
            if match:
                controls.add(match.group(1).lower())
            if "jetway" in name.lower():
                label = (template.findtext("ANIM_NAME") or "").strip()
                if label and "#" not in label:
                    required.add(label)
                else:
                    rep.add("indirect_jetway_clip", name, review=True)
        missing = {i.lower() for i in HOOD} - controls
        if missing:
            rep.add("inspect_hood_templates", f"{source}: {sorted(missing)}", review=True)
        names = {n.get("name") for n in xml.findall("Animation")}
        for label in required - names:
            rep.add("animation_not_in_xml", f"{source} {label}", review=True)
    last = float("inf")
    group = xml.find("LODS")
    generated = group is not None and group.get("autoGenerate", "").lower() == "true"
    template = group is not None and "Template" in group.attrib
    if generated:
        rep.add("generated_lods", source, review=True)
    if template:
        rep.add("lod_template", source, review=True)
        local_file(root, path, group.get("Template"), rep)
    if not lods and not (generated or template):
        rep.add("model_without_direct_lods", source, review=True)
    attachments = {}
    for item in xml.findall("./ModelAttachments/ModelAttachment"):
        key = item.get("id")
        if not key or key in attachments:
            rep.add("invalid_attachment_id", f"{source} {key!r}")
            continue
        attachments[key] = (item.findtext("Model") or "").strip()
    # 2024 static scenery may rely on matching the XML stem and LOD suffix.
    # Do not infer paths on animated models or silently repair a bad attribute.
    implicit = (guid and not (generated or template or bridge or chains) and
                not (path.parent / "model.cfg").is_file() and
                all(child.tag == "LODS" for child in xml) and
                all(not len(item) and set(item.attrib) <= {"minSize", "MinSize"} for item in lods))
    for level, lod in enumerate(lods):
        threshold = sdk_attribute(lod, "minSize", "MinSize", source, rep)
        if threshold is not None:
            size = float(threshold)
            if not math.isfinite(size) or size < 0:
                rep.add("invalid_lod_threshold", source)
            if size >= last:
                rep.add("lod_threshold_order", f"{source} {last} -> {size}", review=True)
            last = size
        base = sdk_attribute(lod, "ModelFile", "modelFile", source, rep)
        if implicit:
            candidates = [name for name in (f"{path.stem}_LOD{level:02}.gltf", f"{path.stem}_LOD{level}.gltf")
                          if (path.parent / name).is_file()]
            candidates = sorted(set(candidates))
            if len(candidates) != 1:
                rep.add("unresolved_implicit_lod", f"{source} LOD {level}: {candidates}", review=True)
                continue
            base = candidates[0]
            rep.add("implicit_lod", f"{source} -> {base}", review=True)
        merges = [(m.text or "").strip() for m in lod.findall("MergeModel")]
        attached = [a.get("id") for a in lod.findall("AttachModel")]
        if merges:
            rep.add("merged_lod", f"{source} {merges}", review=True)
        for key in attached:
            if key not in attachments:
                rep.add("unknown_attachment_id", f"{source} {key!r}")
            else:
                rep.add("attached_model", f"{source} {key}", review=True)
                local_file(root, path, attachments[key], rep)
        # Only a complete LOD can be checked against all IK nodes and clips.
        # For a composite, check each file separately, including its buffers.
        row = {}
        for index, src in enumerate([base, *merges]):
            if index == 0 and src is None and (template or merges):
                continue
            p = local_file(root, path, src, rep)
            if not p:
                continue
            if (path.parent.name.lower().split(".")[0] == "model"
                    and p.parent != path.parent and p.parent.parent == path.parent.parent
                    and p.parent.name.lower().split(".")[0] == "model"):
                rep.add("check_sibling_model_lod", f"{source} -> {p.relative_to(root).as_posix()}", review=True)
            if p.suffix.lower() not in (".gltf", ".glb"):
                rep.add("unsupported_lod_type", p.relative_to(root).as_posix(), review=True)
                continue
            if merges or template:
                info = inspect_gltf(p, root, rep, images, library=library, owner=path)
            else:
                info = inspect_gltf(p, root, rep, images, chains, required, constraints, library, owner=path)
            if index == 0:
                row.update(info)
            else:
                row.setdefault("merge_models", []).append(info)
        if row:
            row["minSize"] = threshold
            if attached:
                row["attachment_ids"] = attached
            rows.append(row)
    result = dict(xml=source, guid=guid, bridge=bridge, lods=rows,
                  chains=chains, clip_references=sorted(required))
    group = getattr(rep, "xml_groups", {}).get(path)
    if group:
        result.update(package=group[1]["package"], group=group[1]["group"])
    return result
