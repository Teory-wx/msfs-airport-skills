# 用一份工作单推进制作与复测

[制作流程](workflow.md)给出每个阶段的制作方法。[工作单工具](../scripts/workflow.py)把目标、专业检查和人工记录汇成一份可复测的结果。工作单随项目保存，个人路径和场址信息留在技能外。已有等效工作单时保留原件，按需接入检查。只查单项可直接用[检查工具](checks.md)。

## 选择范围

| profile | 适用范围 | 需核对的人工记录 |
| --- | --- | --- |
| `full` | 新建、整场复原和总验收 | 依据 `basis`、样件 `sample`、装配 `interfaces`、导出 `export`、交接 `handoff`。另需数量基准与资产清单 |
| `migration` | 接手或迁移旧工程 | 同整场。样件增加旧版、目标版同视点对照和依赖迁移。不同构建版分单 |
| `patch` | 局部修复 | `interfaces` 写原故障、相邻对象与关联组回归，另核 `export` 和 `handoff`。沿用本场基准和清单 |
| `asset` | 独立 glTF 或 GLB | 局部基准、代表变体、安装面、导出和交接。只用 `offline`。仅交付 .blend 时用 Blender 专项检查和人工记录 |

- `target=offline` 覆盖离线成果。提供成品时可一并读取，不判定 SDK 构建。
- `package` 在离线基础上核验包目录并要求本次构建记录 `build`。`live` 再加目标版挂载和运行 `runtime`、性能对照 `performance`。工作单不会启动 SDK、加载工程脚本、改写模型或安装包。
- 共享模块改动涉及其他工程时，增加 `reuse`，逐场列出回归及共同加载的结果或限制。一个工程的通过不能代替其他工程的检查。

## 从零开始

在技能目录执行。`$Py` 为 Python 3.10+ 解释器，`$Project` 为本场 Project XML，`$ICAO` 为本场标识。`$QA` 指项目专用检查目录，位于所有输入目录和安装包之外。用原工程工作目录时把 `$Flow` 换成脚本绝对路径。

```powershell
$Flow = (Resolve-Path -LiteralPath 'scripts/workflow.py').Path
$Job = Join-Path $QA 'airport-job.json'
& $Py -B -X utf8 $Flow init $Project --icao $ICAO --sim 2024 --profile full --target offline --brief '核对本场跑滑、机位、航站楼和地服，保留现有导航数据' --out $Job
& $Py -B -X utf8 $Flow check $Job --format md
```

`init` 独占新建。已有工作单时从 `check` 开始。新建时可先填设计目标，首次核对需要实际入口文件。独立导出使用 `init $Glb --sim 2024 --profile asset --out $Job`。需要从实际工程起草清单时按[现有项目导入](checks.md#资产清单)生成，复核后再作为设计基线。

编辑工作单。以下节选示意占位数据，合并到初始化文件，不改 `format`。先将 `SITE_CODE` 换成工程实际标识，再按清单设置 `plan.site`。预期数量应来自设计或已确认版本，不能从被测文件现读现填。数值均为示意。

```json
{
  "icao": "SITE_CODE",
  "sim": "2024",
  "source": "../Site/Project.xml",
  "plan": {"file": "../机场资产清单.json", "site": "SITE_CODE-2024", "root": ".."},
  "expect": {"version": "1.0.0", "runways": 1, "stands": 8, "jetways": 0},
  "changed": ["apron.mast"],
  "inputs": ["../Survey/controls.csv"]
}
```

- 命令行路径相对调用目录。单内路径相对工作单，跨盘可使用绝对路径。`plan.root` 是清单中母件源路径的统一根。清单的 `airport_xml`、`model_xml`、`source_file` 相对 Project 目录。`source_file` 用于缩略图、控制器等明确输入，工具核实存在及所属组。
- `expect` 还支持 `service_stands`、`vdgs`、`max_start_offset_m` 和布尔值 `local_bridges`。数量含义、起点横偏和桥体核对见[机场和模型](checks.md#机场和模型)。无需本地活动桥时不要开启严格桥体检查。没有活动桥可明确填数量 0。
- `changed` 填本次变动的模块 ID 数组，日常盘点留空。报告中 `impact` 包括传递依赖。全场检查反向查漏组、静态 GUID、容器标题和主机场 XML。ContentInfo 不强制登记，非模型组的全部文件覆盖、外部库及复杂多包工程另核。
- `inputs` 填额外控制点、设计依据、母版或生成源。仅指定相关文件或独立资源子目录。`reach` 可指[本场行程矩阵](checks.md#廊桥行程)，另核机型、机位覆盖和轮架碰撞。涉及贴图、Blender、动画、地形、导航等时，执行相应专项工具，把测量及证据纳入记录。
- 构建前可留空成品字段。已有成品后填 `package` 为单包根目录，名称与包定义主名一致。可选 `zip`、`sdk_report`、`compare` 分别指发布介质、该次报告、另一次独立构建目录。输入包不可互相包含。参考[构建与游戏实测](release.md)。

## 核验模型

涉及模型的工作单还需要 `model_qa`。按[多视角与穿模验收](model-qa.md)生成同一版模型的多向图与几何检查记录，并逐项复核。模型文件加入 `inputs` 或登记为本场清单中的源件。无模型的机场数据任务无需此步骤。

## 留下可复查的结论

沿用项目记录，也可以从[验收单模板](../assets/acceptance.md)选取相关项目。记录里写具体对象、预期、实际与限制。先核验事实，再用下列命令登记。`$Proof` 指有内容的记录或日志，`$Finding` 写实际结论，`$Verdict` 取 `pass` 或 `fail`。仅有历史报告、证据不足或没做过时留空。

```powershell
& $Py -B -X utf8 $Flow record $Job --step interfaces --file $Proof --result $Verdict --note $Finding
& $Py -B -X utf8 $Flow check $Job --format md
$Status = $LASTEXITCODE
```

- `record` 只更新指定工作单中的一项，重测时替换该项。原始证据由项目保留。多项共用一个文档时先定稿，修改该文档会使所有引用它的记录失效。一个文件内链接的外部内容不自动追踪，重要依赖另列入 `inputs`。
- [输入摘要](../scripts/workflow_inputs.py)按内容计算 SHA-256。范围、预期或 `inputs` 内容变动，重新核依据和后续项。Project、包定义、实际组目录、本场清单条目、当前场母件依赖、行程输入、独立导出及本地缓冲或贴图变动，复核样件至交付。只有成品、介质或验收目标变化时，保留离线项，重核交付层。审计前后各读取一次，输入变化时停止。不要在生产组中写入工作单或报告。
- 摘要用于发现变化。本场只跟踪本场条目和依赖闭包。跨场回归 `reuse` 另含完整清单摘要，其他场条目变更时重核跨场记录。大型工程会有额外读取成本。未声明的生成器、链接库、线上内容、工具版本、用户配置、游戏环境和证据陈述的真实性需另外核实。不要将失败项删除或降级验收目标以获得通过。

## 读结果并决定下一步

默认 JSON 含 `checks`、`diagnostics`、`next` 和摘要，指定 `--format md` 可读中文表格。`--out` 只写新文件，平时直接读标准输出，交付时再保留最终报告。

| 退出码 | 含义 | 下一步 |
| --- | --- | --- |
| 0 | `checked`，所选检查无待处理项且要求的人工结论已登记 | 按目标说明实测范围和局限。`documented` 只证明记录与摘要匹配 |
| 1 | `fail`，检查异常或登记失败 | 先看 `next` 和 `diagnostics` 的具体样本，回到最早受影响的制作阶段 |
| 2 | 输入或运行环境错误 | 核实路径、格式、工具与依赖，不能沿用旧报告 |
| 3 | `review`，有待复核、缺记录 `missing` 或已失效 `stale` 的项目 | 补证或复测后重新核对。许可待核时明确限制，不自行填为已授权 |

`skip` 表示本次目标范围外。专用检查的退出约定与本表不同，脚本接入时还要读取各自的 `result`。对暂时无法完成的项目，说明影响及下一步可执行条件，继续完成其他独立工作。
