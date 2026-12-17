"""Validate an airport job and fingerprint declared inputs without executing project code."""
import hashlib
import json
import math
import os
from pathlib import Path
import stat
from urllib.parse import unquote
import xml.etree.ElementTree as ET

from asset_plan import required, strings
from audit_common import load_json
from model_checks import document
from project_sources import scoped


PROFILES = ("full", "patch", "migration", "asset")
TARGETS = ("offline", "package", "live")
COUNTS = ("runways", "stands", "jetways", "service_stands", "vdgs")
DELIVERABLES = ("package", "zip", "sdk_report", "compare")


def validate(job):
    base = {"format", "profile", "sim", "source", "target", "brief", "inputs", "evidence"}
    project = {"icao", "expect", "plan", "changed", "reach", *DELIVERABLES}
    if isinstance(job, dict) and job.get("profile") == "patch" and "non_model_reason" in job:
        required(job, "non_model_reason")
        project.add("non_model_reason")
    if not isinstance(job, dict) or job.get("format") != "airport-job/1":
        raise ValueError("Expected airport-job/1 from workflow.py init")
    asset = job["profile"] == "asset"
    if job["profile"] not in PROFILES or job["sim"] not in ("2020", "2024"):
        raise ValueError("Check profile and sim")
    if job["target"] not in TARGETS or asset and job["target"] != "offline":
        raise ValueError("Choose a supported target. Standalone assets use offline")
    unknown = set(job) - (base if asset else base | project)
    if unknown:
        raise ValueError(f"Unknown job keys: {sorted(unknown)}")
    suffix = Path(required(job, "source")).suffix.lower()
    if suffix not in ((".glb", ".gltf") if asset else (".xml",)):
        raise ValueError("Use a Project XML or, in asset mode, an exported GLB/glTF")
    if not isinstance(job["brief"], str) or not isinstance(job["evidence"], dict):
        raise ValueError("Expected a brief and evidence object")
    strings(job["inputs"], "inputs")
    if asset:
        return
    if not required(job, "icao").isalnum():
        raise ValueError("Use the airport identifier in the project")
    expect = job["expect"]
    if not isinstance(expect, dict) or set(expect) - {*COUNTS, "max_start_offset_m", "local_bridges", "version"}:
        raise ValueError("Check expect keys")
    for key in COUNTS:
        if key in expect and (type(expect[key]) is not int or expect[key] < 0):
            raise ValueError(f"{key} must be a nonnegative integer")
    limit = expect.get("max_start_offset_m", 0)
    if type(limit) not in (int, float) or not math.isfinite(limit) or limit < 0:
        raise ValueError("Check max_start_offset_m")
    if type(expect.get("local_bridges", False)) is not bool:
        raise ValueError("local_bridges must be boolean")
    if "version" in expect:
        required(expect, "version")
    plan = job.get("plan")
    if plan is not None:
        if not isinstance(plan, dict) or set(plan) != {"file", "root", "site"}:
            raise ValueError("Provide plan.file, plan.root and plan.site")
        for key in plan:
            required(plan, key)
    if strings(job.get("changed", []), "changed") and not plan:
        raise ValueError("Changed modules need a plan")
    for key in (*DELIVERABLES, "reach"):
        if job.get(key) is not None:
            required(job, key)
    if not job.get("package") and any(job.get(k) for k in DELIVERABLES[1:]):
        raise ValueError("Specify package for ZIP, comparison or SDK report")


def sha_file(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def digest(data):
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def relative(path, folder):
    try:
        return Path(os.path.relpath(path.absolute(), folder)).as_posix()
    except ValueError:  # Windows drives
        return path.absolute().as_posix()


def walk(path):
    mode = path.lstat()
    if stat.S_ISLNK(mode.st_mode) or getattr(mode, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"Specify physical inputs, link found: {path}")
    if stat.S_ISREG(mode.st_mode):
        yield path
    elif stat.S_ISDIR(mode.st_mode) and path.parent != path:
        for child in sorted(path.iterdir()):
            yield from walk(child)
    else:
        raise ValueError(f"Not a regular file or project subdirectory: {path}")


def collect(job, folder):
    """Use SDK group roots, not the entire parent folder, installation or output tree."""
    src = (folder / job["source"]).resolve(strict=True)
    root = src.parent
    paths = {"source": src}
    if job["profile"] == "asset":
        doc = document(src)
        for key in ("buffers", "images"):
            for x in doc.get(key, []):
                uri = x.get("uri", "")
                if uri and not uri.startswith("data:"):
                    target = scoped(root, unquote(uri))
                    if target and target.is_file():
                        paths["dependency/" + target.relative_to(root).as_posix()] = target
    else:
        project = ET.parse(src).getroot()
        if project.tag != "Project":
            raise ValueError("Use Project XML for an airport job")
        for n, pkg in enumerate(project.findall("./Packages/Package")):
            definition = scoped(root, pkg.text or "")
            if not definition or not definition.is_file():
                continue  # airport_audit diagnoses inaccessible or missing declarations
            paths[f"definition/{n}"] = definition
            for i, group in enumerate(ET.parse(definition).findall("./AssetGroups/AssetGroup")):
                directory = scoped(root, group.findtext("AssetDir", ""))
                if directory and directory != root and directory.is_dir():
                    paths[f"group/{n}/{i}"] = directory
    plan = job.get("plan")
    current = None
    plan_digest = None
    if plan:
        data = load_json(folder / plan["file"])
        plan_digest = digest(data)
        site = data["sites"][plan["site"]]
        if site["icao"].upper() != job["icao"].upper() or site["sim"] != job["sim"]:
            raise ValueError("Plan site does not match job ICAO and sim")
        base = (folder / plan["root"]).resolve(strict=True)
        pending = [a["module"] for g in site["groups"].values() for a in g["assets"]]
        visited = set()
        while pending:
            key = pending.pop()
            if key in visited:
                continue
            visited.add(key)
            mod = data["modules"][key]
            pending.extend(mod.get("requires", []))
            path = scoped(base, mod["source"])
            if path and path != base and path.exists():
                paths["module/" + key] = path
            elif path == base:
                raise ValueError(f"Select a specific source for {key}, not the workspace root")
        current = digest([site, {key: data["modules"][key] for key in visited}])
    if job.get("reach"):
        paths["reach"] = folder / job["reach"]
    for i, extra in enumerate(job["inputs"]):
        paths[f"input/{i}"] = folder / extra
    release = {k: folder / job[k] for k in DELIVERABLES if job.get(k)}
    for k, path in release.items():
        if (k in ("package", "compare") and not path.is_dir()) or (k in ("sdk_report", "zip") and not path.is_file()):
            raise ValueError(f"Invalid {k} path: {path}")
        if path.is_dir() and not all((path / x).is_file() for x in ("layout.json", "manifest.json")):
            raise ValueError(f"Expected a single built package in {path}")
    return paths, release, current, plan_digest


def snapshot(job, file, output=None):
    paths, release, current, plan_digest = collect(job, file.parent)
    cache = {}
    def signature(items):
        stamps = []
        for label, p in items.items():
            if output and p.is_dir() and output.resolve().is_relative_to(p.resolve()):
                raise ValueError(f"Place the report outside inputs: {p}")
            for item in walk(p):
                path = item.resolve(strict=True)
                if path == file:
                    raise ValueError("Move the job outside all inputs and package folders")
                if path not in cache:
                    cache[path] = sha_file(path)
                stamps.append((label, item.relative_to(p).as_posix(), cache[path]))
        return digest(sorted(stamps))
    settings = {k: v for k, v in job.items() if k not in {"evidence", "target", *DELIVERABLES}}
    scope = digest([settings, signature({k: p for k, p in paths.items() if k.startswith("input/")})])
    source = digest([scope, current, signature(paths)])
    delivery = digest([source, job["target"], {k: job[k] for k in release}, signature(release)])
    result = dict(scope=scope, source=source, delivery=delivery, files=len(cache))
    if plan_digest:
        result["reuse"] = digest([delivery, plan_digest])
    return result
