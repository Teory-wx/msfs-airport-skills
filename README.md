# MSFS Airport Skills · 模块化机场制作

一个面向 **Microsoft Flight Simulator 2020 和 2024** 的 Codex Skill。用同一套流程组织场址资料、搭建可复用资产组、制作低面数模型与 PBR 贴图，并在导出和交付前检查模型、机场数据与成品包。

[安装到 Codex](#安装到-codex) · [快速验证](#快速验证) · [生成三档模型](#生成三档模型) · [制作流程](msfs-airport-production/references/workflow.md) · [工具手册](msfs-airport-production/references/checks.md)

## 能完成哪些工作

| 任务 | 制作方法与交付物 |
| --- | --- |
| 整场新建与版本迁移 | 核对资料时期、放样依据、跑滑与机位、地形、标线、灯光和地服。按目标版本建立[工作单](msfs-airport-production/references/runbook.md) |
| 批量复用资产 | 把共用母件、参数变体、场址数据和实例摆放分开管理。用[资产清单](msfs-airport-production/assets/airport-plan.json)追踪依赖、许可和改动影响 |
| 低面数建模与贴图 | 保留轮廓、开口、遮挡和活动接口。浅压缝、紧固件与磨损优先用[烘焙法线、条带图和图集](msfs-airport-production/references/low-poly-textures.md)表现 |
| 活动廊桥与机械动画 | 核对[层级、轮组与接驳](msfs-airport-production/references/jetway-workflow.md)，采样偏停和门槛高度，排查运动中的干涉 |
| 模型验收 | 联合[八视图和几何检查](msfs-airport-production/references/model-qa.md)，排查自交、穿模、完全包入、翻面和退化。活动件至少保留起点、中间、终点三组视图 |
| 构建交付 | 回读导出物、纹理引用和包清单。按[交付要求](msfs-airport-production/references/release.md)分别记录离线检查、SDK 构建与模拟器实测 |

## 安装到 Codex

安装单元是 [`msfs-airport-production/`](msfs-airport-production/) 目录，入口为 [SKILL.md](msfs-airport-production/SKILL.md)。保留内部的 `agents`、`assets`、`references` 和 `scripts` 四个目录。

**方式一 · 让 Codex 安装**
在支持技能安装的 Codex 环境中发送以下请求。

> 请从 https://github.com/Teory-wx/msfs-airport-skills 仓库的 msfs-airport-production 子目录安装 Skill，保留原有目录结构。如果已有同名技能，先检查本地修改。

**方式二 · 手动安装**
在 Windows PowerShell 中运行。也可以使用 GitHub 的 **Code → Download ZIP**，解压后进入仓库根目录，从 `$SkillHome` 那一行开始。

```powershell
git clone https://github.com/Teory-wx/msfs-airport-skills.git
Set-Location -LiteralPath ./msfs-airport-skills

$SkillHome = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
$Target = Join-Path $SkillHome 'skills/msfs-airport-production'
if (Test-Path -LiteralPath $Target) { throw '已有同名技能，请先对比本地修改。' }
New-Item -ItemType Directory -Path (Split-Path -Parent $Target) -Force | Out-Null
Copy-Item -LiteralPath ./msfs-airport-production -Destination $Target -Recurse -ErrorAction Stop
Get-Item -LiteralPath (Join-Path $Target 'SKILL.md')
```

重新打开 Codex，在新会话中用 `$msfs-airport-production` 调用。手动复制后，仓库和安装目录是两个副本。更新时在仓库执行 `git pull --ff-only`，核对本地修改，再同步完整技能目录。机场源文件、报告和工作单请放在各自的工程目录，方便独立更新技能。

### 可直接使用的任务示例

> 请用 $msfs-airport-production 盘点当前工程的资产组，区分通用母件和本场专用数据。先选一组幕墙和高杆灯试装，按目标视距比较三档面数、材质和纹理成本，做八视图和穿模检查，再列出可批量复用的部分。

> 请用 $msfs-airport-production 排查活动廊桥收回时的穿模。核对枢轴、层级和门点，在可疑帧之间加密采样。修正后复测相邻机位，分别说明离线验证和游戏内仍需确认的内容。

## 快速验证

以下命令从**仓库根目录**执行。只使用脚本时也可以直接进入技能目录，无需先安装到 Codex。

| 功能 | 运行环境 |
| --- | --- |
| 资产清单、廊桥行程、模型与包检查、工作单 | Python 3.10+，使用标准库 |
| 贴图读取、法线与质量检查 | 在同一 Python 环境运行 `python -m pip install Pillow numpy` |
| 生成模型、法线烘焙、UV 检查与八视图 | Blender 自带 Python，样板在 Blender 4.5.9 LTS 验证。烘焙和诊断图使用 Cycles |
| 编译与实际运行 | 另备对应版本的 MSFS SDK、模拟器和项目资料 |

先运行不依赖机场工程的两项演示。下文用 `python` 表示你的 Python 3.10+ 解释器。

```powershell
Set-Location -LiteralPath ./msfs-airport-production
python -B -X utf8 scripts/reach_envelope.py references/reach-example.json |
    ConvertFrom-Json | Select-Object result, cases, outside

python -B -X utf8 scripts/asset_plan.py assets/airport-plan.json --changed finish.metal
```

- **行程计算**应显示 `checked`、108 组工况、0 组越界。示例使用合成参数，仅检查给定的几何行程范围。真实接驳还需测机体扫掠、邻位、地形和运行时动作。
- **变更分析**在 `impact` 中列出受共用金属材质影响的 3 个资产组。模板保留 7 条许可待核记录，预期为 `review`。实际使用前替换场址占位符、标识、源路径、尺寸和许可依据。

## 生成三档模型

接着在技能目录中执行。将 `$Blender` 设为本机可执行文件路径，已加入 PATH 时可直接使用 `blender`。脚本将三个档位写入不同的可编辑文件，最后对中档执行米制平铺 UV 和半精度模拟检查。

```powershell
$Blender = 'blender'
$Demo = Join-Path $HOME ('msfs-demo-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $Demo | Out-Null
foreach ($Lod in 0, 1, 2) {
    $Model = Join-Path $Demo "LOD$Lod.blend"
    & $Blender -b --factory-startup --disable-autoexec --python-exit-code 2 -P scripts/blender_modules.py -- --lod $Lod --out $Model
    if ($LASTEXITCODE -ne 0) { throw "生成 LOD$Lod 失败" }
}
$Mid = Join-Path $Demo 'LOD1.blend'
& $Blender --disable-autoexec -b $Mid --python-exit-code 2 -P scripts/blender_uv.py -- --uv Study_Metre --size 256 256 --mode tile --fp16 --out (Join-Path $Demo 'uv.json')
if ($LASTEXITCODE -ne 0) { throw 'UV 检查失败' }
Get-Content -LiteralPath (Join-Path $Demo 'uv.json') -Raw -Encoding UTF8 | ConvertFrom-Json |
    Select-Object result, triangles, mesh_objects, affected_area_pct
Get-ChildItem -LiteralPath $Demo
```

默认[样板布局](msfs-airport-production/assets/module-layout.json)含 8 个幕墙开间和 4 根高杆灯。三档使用相同定位锚点，按视距互斥显示。

| 档位 | 实例展开三角面数 | 共享网格数据块 | 细节取舍 |
| --- | ---: | ---: | --- |
| LOD0 近景 | 18,320 | 22 | 保留紧固件、散热片与多层框架 |
| LOD1 中景 | 5,920 | 17 | 合并截面，减少小附件 |
| LOD2 远景 | 2,160 | 13 | 保留主要轮廓、窗洞和灯头透镜 |

数值只适用于这套预览样板。实际项目按目标视距比较相邻档位的轮廓、文字、反光和切换跳变，再测纹理内存与帧时间。样板采用平铺 UV，制作独占法线烘焙前需另展无重叠 UV。

## 从样板进入生产

1. 按[七阶段制作流程](msfs-airport-production/references/workflow.md)确定范围与版本，准备场址依据，选择代表样件。
2. 按[模块复用规则](msfs-airport-production/references/modules.md)登记母件与依赖。复用材质和几何时，为本场单独维护坐标、标牌、机位和摆放。
3. 按[建模与 LOD](msfs-airport-production/references/modeling.md)、[材质与照明](msfs-airport-production/references/materials-lighting.md)试装，验样后批量生产。检查接缝、动作和最小净距。
4. 使用[验收单](msfs-airport-production/assets/acceptance.md)和[工作单](msfs-airport-production/references/runbook.md)登记证据，复查变更影响，回读导出结果并按目标版本交付。

`workflow.py check` 的退出码为 `0` 已核对、`1` 检查失败、`2` 输入或执行错误、`3` 待复核。部分单项工具在 `review` 时也返回 0，自动化接入应同时读 JSON 的 `result`。八视图仍需逐张判读。未构建、未进游戏的项目应保留相应未测项。

仓库仅提供通用流程、模板和工具。机场工程、照片、航图、标准原文、商业模型和模拟器安装包均不随仓库分发。使用外部资料和资产前，核对来源、适用版本与许可。
