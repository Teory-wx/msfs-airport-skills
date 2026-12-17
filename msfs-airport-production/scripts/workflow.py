"""Create, audit and record evidence for a modular MSFS production job. Never builds or installs."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

from asset_plan import required
from audit_common import load_json, run
from project_sources import scoped
from model_review import inspect as inspect_models
from workflow_inputs import COUNTS, PROFILES, TARGETS, collect, relative, sha_file, snapshot, validate

STAGES = ("范围盘点", "放样与依据", "代表样件", "分组生产", "接口装配", "导出验收", "构建交付")
LABELS = dict(checked="已核对", documented="有记录", review="待复核", missing="未测",
              stale="需复测", fail="失败", skip="范围外")
EXIT = {"checked": 0, "review": 3, "fail": 1}


def requirements(job):
    profile = job["profile"]
    if profile != "patch":
        yield 2, "basis", "scope", ("局部坐标、单位、安装面及依据" if profile == "asset"
                                   else "来源、年代、控制点与独立回算误差")
        yield 3, "sample", "source", ("迁移前后同视点、旧版依赖与替换验证" if profile == "migration"
                                      else "代表样件的尺度、轮廓、材料及试装对照")
    yield 5, "interfaces", "source", {
        "asset": "枢轴、锚点、安装方向和边界参数试装",
        "patch": "原问题同条件复测、邻近未改对象与共享使用者回归",
    }.get(profile, "路线、场区交界、设备行程及最不利工况")
    yield 6, "export", "source", "重开与导出对照、贴图和切档、可编辑源及未改项差异"
    if job["target"] != "offline":
        yield 7, "build", "delivery", "核对本次 SDK、日志、输入到成品的对应关系与告警处置"
    if job["target"] == "live":
        yield 7, "runtime", "delivery", "目标版实际挂载、冲突、昼夜视角及关键运行路线"
        yield 7, "performance", "delivery", "同机同设置同视点的帧时间、资源及预算对照"
    yield 7, "handoff", "delivery", "交付清单、使用方法、许可范围、复用边界和剩余限制"


def dump(data):
    return json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def invoke(name, *args):
    command = [sys.executable, "-B", "-X", "utf8", Path(__file__).with_name(name + ".py"), *map(str, args)]
    p = subprocess.run(command, capture_output=True, encoding="utf-8")
    if p.returncode not in (0, 1) or not p.stdout:
        raise ValueError(name + ": " + p.stderr.strip()[-700:])
    report = json.loads(p.stdout)
    if (report["result"] == "fail") != bool(p.returncode):
        raise ValueError("Unexpected exit from " + name)
    return report


def audit(job, folder, add, data):
    asset = job["profile"] == "asset"
    complete = job["profile"] in ("full", "migration")
    expect = job.get("expect", {})
    if not job["brief"].strip():
        add(1, "brief", "missing", "在 brief 写范围、验收条件与不可改变项")
    else:
        add(1, "brief", "documented", job["brief"].strip())
    src = folder / job["source"]
    args = [src, "--sim", job["sim"]]
    if not asset:
        args.extend(["--icao", job["icao"]])
        for k in COUNTS:
            if k in expect:
                args.extend(["--expect-" + k.replace("_", "-"), expect[k]])
        if expect.get("local_bridges"):
            args.append("--require-local-bridges")
        if "max_start_offset_m" in expect:
            args.extend(["--max-start-offset", expect["max_start_offset_m"]])
        if complete and not all(k in expect for k in ("runways", "stands", "jetways")):
            add(2, "expect", "review", "按独立依据填跑道、机位、活动桥数量。没有时明确填 0")
    a = invoke("airport_audit", *args)

    def machine(n, key, report, detail):
        data["diagnostics"][key] = {k: report[k] for k in ("errors", "review", "examples")}
        for level in ("errors", "review"):
            issues = report[level]
            if issues:
                detail += " · " + "、".join(f"{k} × {v}" for k, v in issues.items())
        add(n, key, report["result"], detail)

    if asset:
        g = a["gltf"]
        machine(6, "airport_audit", a, f'{g["meshes"]} 网格，{g["primitives"]} 图元')
        if not g["primitives"]:
            add(6, "empty", "review", "无可检查的几何图元，核实导出用途")
        add(4, "asset", "skip", "独立导出，组装项目时再核 SDK 组")
        return

    groups = a.get("project", {}).get("groups", [])
    packages = {g["package"]: g["version"] for g in groups}
    data["packages"] = packages
    if len(packages) != 1 or not all(packages.values()):
        add(1, "project", "review", "需单包且有明确版本。多包分开核验并检查跨包依赖")
    else:
        pkg, version = next(iter(packages.items()))
        add(1, "project", "checked", f"{pkg} · {version} · {len(groups)} 组")
        if "version" in expect and version != expect["version"]:
            add(1, "version", "fail", f'包定义 {version}，预期 {expect["version"]}')
    totals = {key: sum(x[key] for x in a["airports"]) for key in COUNTS}
    data["inventory"] = dict(**totals, models=a["models"], lods=a["lods"])
    data["model_xml"] = sorted(m["xml"] for m in a["model_details"])
    machine(6, "airport_audit", a, "{runways} 跑道，{stands} 机位，{jetways} 桥，{models} 模型，{lods} 档".format(
        **data["inventory"]))
    if not any(totals.values()) and not a["models"]:
        add(6, "empty", "review", "无上述设施或模型，核实机场内容")
    plan = job.get("plan")
    if plan:
        key = plan["site"]
        with tempfile.TemporaryDirectory(prefix="msfs-audit-") as wd:
            path = Path(wd) / "source.json"
            path.write_text(dump(a), "utf-8")
            args = [folder / plan["file"], "--source-root", folder / plan["root"], "--focus", key, "--audit", key, path]
            for module in job.get("changed", []):
                args.extend(["--changed", module])
            result = invoke("asset_plan", *args)
        site = result["sites"][key]
        data["plan"] = site
        machine(4, "asset_plan", result, f'{key} · {site["groups"]} 组，{site["variants"]} 变体（含场景条目）')
        if job.get("changed"):
            data["impact"] = result["impact"]
            for module, refs in result["impact"].items():
                local = any(x.startswith(key + "/") for x in refs)
                add(4, "impact", "checked" if local else "review", module + " → " + ("、".join(refs) or "未找到使用组"))
            if "reuse" in job["evidence"] or any(not x.startswith(key + "/") for refs in result["impact"].values() for x in refs):
                status, note = evidence_state(job["evidence"].get("reuse"), data["fingerprints"]["reuse"], folder)
                add(4, "reuse", status, "逐场回归，注明共同加载的验证范围" + (" · " + note if note else ""))
        site_doc = load_json(folder / plan["file"])["sites"][key]
        base = src.resolve().parent
        roots = {g["group"]: scoped(base, g["source"]) for g in groups if g["package"] == site_doc["package"]}
        for label, spec in site_doc["groups"].items():
            for item in spec["assets"]:
                if "source_file" not in item:
                    continue
                p = scoped(base, required(item, "source_file"))
                if not p or not p.is_file() or not roots.get(label) or not p.is_relative_to(roots[label]):
                    add(4, "source_file", "fail", f'{label} 输入缺失或越组 · {item["source_file"]}')
        if complete:
            coverage(site_doc, a, add)
    else:
        add(4, "asset_plan", "missing" if complete else "skip",
            "关联资产清单，按实物核对" if complete else "局部修复未关联清单，随接口复查使用者")
    if job.get("reach"):
        r = invoke("reach_envelope", folder / job["reach"])
        machine(5, "reach", r, f'{r["stands"]} 机位，{r["cases"]} 例，{r["outside"]} 例越界，仅简化行程')
    if job.get("package"):
        base = (folder / job["package"]).resolve(strict=True)
        if base.name not in packages:
            add(7, "package_id", "fail", f"成品目录名 {base.name} 未匹配包定义")
            return
        args = [base]
        version = expect.get("version") or packages[base.name]
        if version:
            args.extend(["--version", version])
        for option in ("sdk_report", "zip", "compare"):
            if job.get(option):
                args.extend(["--" + option.replace("_", "-"), folder / job[option]])
        pkg = invoke("package_audit", *args)
        machine(7, "package_audit", pkg, f'{base.name} · {pkg.get("version")} · {pkg.get("inventory", 0)} 文件')
    elif job["target"] != "offline":
        add(7, "package_audit", "missing", "填入包含 layout 和 manifest 的成品目录")


def coverage(site, a, add):
    seen = {"group": set(site["groups"]), "guid": set(), "title": set(), "airport_xml": set()}
    for group in site["groups"].values():
        for asset in group["assets"]:
            for k in ("guid", "title", "airport_xml"):
                if asset.get(k):
                    seen[k].add(asset[k].casefold().strip("{}"))
    actual = {
        "group": {g["group"] for g in a["project"]["groups"] if g["type"].casefold() != "contentinfo"},
        "guid": {m["guid"] for m in a["model_details"] if m["guid"] and "instances" in m},
        "title": {x["title"] for x in a["simobject_variants"]},
        "airport_xml": {x["xml"].casefold() for x in a["airport_records"] if x["icao"] == site["icao"].upper()},
    }
    for k, items in actual.items():
        missing = sorted(items - seen[k])
        if missing:
            add(4, "coverage_" + k, "review", f"清单未登记 {len(missing)} 项 {k} · " + "、".join(missing[:5]))


def evidence_state(row, expected, folder):
    if not row:
        return "missing", ""
    state = row["result"]
    if state not in ("pass", "fail"):
        raise ValueError("Use pass or fail for recorded observations")
    note = required(row, "note")
    path = folder / required(row, "file")
    if row["inputs"] != expected:
        return "stale", "核验输入已变化"
    if not path.is_file() or not path.stat().st_size or sha_file(path) != row["sha256"]:
        return "stale", "记录文件缺失、为空或内容变化"
    return ("documented" if state == "pass" else "fail"), note + " · " + row["file"]


def model_inputs(job, folder):
    paths = collect(job, folder)[0]
    return {p.resolve() for key, p in paths.items() if key.startswith(("module/", "input/")) or key == "source"}


def review_models(job, folder, data, add):
    proof = job["evidence"].get("model_qa")
    if not proof and job["profile"] != "asset":
        if job.get("non_model_reason"):
            add(6, "model_qa", "skip", "非模型小修 · " + job["non_model_reason"])
            return
        if not data["model_xml"]:
            return
    status, note = evidence_state(proof, data["fingerprints"]["source"], folder)
    if status == "documented":
        try:
            allowed = model_inputs(job, folder)
            expected = set(data["model_xml"]) if data.get("model_xml") else None
            report = inspect_models(folder / proof["file"], allowed, expected, job["profile"] == "patch")
            data["model_review"] = report
            if report["result"] != "checked":
                status = report["result"]
                note = "、".join((report["failures"] or report["pending"])[:4])
            else:
                note = f'{report["subjects"]} 组，{report["images"]} 张图 · ' + note
        except (ValueError, KeyError, TypeError, OSError, IndexError, AttributeError) as exc:
            status, note = "stale", "需重新核对模型证据 · " + str(exc)
    add(6, "model_qa", status, note or "缺多视角判读、几何检查及异常处置记录")


def check(job, file, sig):
    data = dict(profile=job["profile"], target=job["target"], sim=job["sim"], source=job["source"],
                subject=job.get("icao") or Path(job["source"]).stem, fingerprints=sig, diagnostics={})
    rows = []
    def add(stage, key, state, detail):
        rows.append(dict(stage=stage, check=key, state=state, detail=detail))
    audit(job, file.parent, add, data)
    review_models(job, file.parent, data, add)
    if job["profile"] == "patch":
        add(2, "basis", "skip", "本场依据与原故障一并核对")
        add(3, "sample", "skip", "沿用现有样件，检查受影响项")
    for n, key, level, task in requirements(job):
        status, note = evidence_state(job["evidence"].get(key), sig[level], file.parent)
        add(n, key, status, task + (" · " + note if note else ""))
    for key in ("build", "runtime", "performance"):
        if not any(x["check"] == key for x in rows):
            add(7, key, "skip", "本目标不判定此项")
    rows.sort(key=lambda x: x["stage"])
    issues = [row for row in rows if row["state"] in ("fail", "missing", "stale", "review")]
    failures = [row for row in issues if row["state"] == "fail"]
    result = "fail" if failures else ("review" if issues else "checked")
    data.update(result=result, checks=rows, next=(failures or issues or [None])[0])
    return data


def markdown(report):
    def clean(s):
        return str(s).replace("|", "｜").replace("\r", " ").replace("\n", " ")
    head = f'# {clean(report["subject"])} · MSFS {report["sim"]} · {report["profile"]} / {report["target"]}'
    lines = [head, "", "**" + LABELS[report["result"]] + "**"]
    if report["next"]:
        row = report["next"]
        lines += [f'优先处理第 {row["stage"]} 阶段的 {row["check"]}。{clean(row["detail"])}']
    lines += ["", "| 阶段 | 检查项 | 结论 | 依据或下一步 |", "| --- | --- | --- | --- |"]
    for row in report["checks"]:
        i = row["stage"]
        lines.append(f'| {i} {STAGES[i-1]} | {row["check"]} | {LABELS[row["state"]]} | {clean(row["detail"])} |')
    lines += ["", "“有记录”表示已有人工结论且记录文件与输入摘要相符。程序不判读画面，不执行构建或试飞。"]
    for k, sig in report["fingerprints"].items():
        lines.append(f"- {k} · {sig}")
    return "\n".join(lines) + "\n"


def init(args):
    dest = args.out.absolute()
    job = dict(format="airport-job/1", profile=args.profile, target=args.target, sim=args.sim,
               source=relative(args.source, dest.parent), brief=args.brief, inputs=[], evidence={})
    if args.profile != "asset":
        if not args.icao:
            raise ValueError("Set --icao for project jobs")
        job.update(icao=args.icao.upper(), expect={}, plan=None, changed=[], reach=None,
                   package=None, zip=None, sdk_report=None, compare=None)
    elif args.icao:
        raise ValueError("Standalone assets do not take --icao")
    validate(job)
    with dest.open("x", encoding="utf-8", newline="\n") as f:
        f.write(dump(job))
    print("已创建", dest)
    return 0


def record(args, file, original, job, sig, tasks):
    if args.step not in tasks:
        raise ValueError("Applicable steps: " + ", ".join(tasks))
    proof = args.file.resolve(strict=True)
    if not args.note.strip() or not proof.is_file() or proof == file or not proof.stat().st_size:
        raise ValueError("Supply a conclusion and a nonempty evidence file distinct from the job")
    if args.step in {"build", "runtime", "performance"} and not job.get("package"):
        raise ValueError("Set package before recording a build or runtime result")
    if args.step == "model_qa" and args.result == "pass":
        report = inspect_models(proof, model_inputs(job, file.parent))
        if report["result"] != "checked":
            raise ValueError(f'Unresolved model review: {(report["failures"] or report["pending"])[:4]}')
    job["evidence"][args.step] = dict(file=relative(proof, file.parent), result=args.result,
        note=args.note.strip(), sha256=sha_file(proof), inputs=sig[tasks[args.step]],
        recorded_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as f:
        temp = Path(f.name)
    try:
        temp.write_text(dump(job), encoding="utf-8", newline="\n")
        if file.read_bytes() != original:
            raise ValueError("Job was edited during recording. Recheck and retry")
        temp.replace(file)
    finally:
        temp.unlink(missing_ok=True)
    print("已登记", args.step, args.result, "· 请重新执行 check")
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__)
    actions = p.add_subparsers(required=True, dest="action")
    new = actions.add_parser("init", help="Write a new editable job. Paths relative to the current directory")
    new.add_argument("source", type=Path)
    new.add_argument("--sim", choices=("2020", "2024"), required=True)
    new.add_argument("--icao")
    new.add_argument("--profile", choices=PROFILES, default="full")
    new.add_argument("--target", choices=TARGETS, default="offline")
    new.add_argument("--brief", default="")
    new.add_argument("--out", type=Path, required=True)
    audit_cmd = actions.add_parser("check", help="Read-only audit. Exit 0 checked, 1 fail, 2 invalid, 3 review")
    audit_cmd.add_argument("job", type=Path)
    audit_cmd.add_argument("--format", choices=("json", "md"), default="json")
    audit_cmd.add_argument("--out", type=Path, help="Create a NEW report outside input folders")
    rec = actions.add_parser("record", help="Update one observation in the job after manual verification")
    rec.add_argument("job", type=Path)
    rec.add_argument("--step", required=True)
    rec.add_argument("--file", required=True, type=Path)
    rec.add_argument("--result", choices=("pass", "fail"), required=True)
    rec.add_argument("--note", required=True)
    args = p.parse_args()
    if args.action == "init":
        return init(args)
    file = args.job.resolve(strict=True)
    original = file.read_bytes()
    job = load_json(file)
    validate(job)
    tasks = {k: level for _, k, level, _ in requirements(job)}
    tasks["model_qa"] = "source"
    if job.get("changed"):
        tasks["reuse"] = "reuse"
    unused = set(job["evidence"]) - tasks.keys()
    if unused:
        raise ValueError(f"Evidence not applicable to this job: {sorted(unused)}")
    sig = snapshot(job, file, getattr(args, "out", None))
    if args.action == "record":
        return record(args, file, original, job, sig, tasks)
    report = check(job, file, sig)
    if file.read_bytes() != original or snapshot(job, file) != sig:
        raise ValueError("Inputs changed while auditing. Run check again with stable inputs")
    output = dump(report) if args.format == "json" else markdown(report)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as f:
            f.write(output)
        print(report["result"], args.out)
    else:
        print(output, end="")
    return EXIT[report["result"]]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        sys.exit(run(main))
    except (ET.ParseError, AttributeError, RecursionError, RuntimeError) as error:
        print("Cannot read job inputs:", error, file=sys.stderr)
        sys.exit(2)
