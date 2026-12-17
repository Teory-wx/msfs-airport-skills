# 检查工具

在本技能目录执行，或把脚本路径换成绝对路径。PowerShell 示例中的 `$Py` 是 Python 3.10+ 解释器路径，`$Blender` 是 Blender 可执行文件。`$Project`、`$Project20` 和 `$Project24` 指实际项目 XML 的绝对路径，`$ICAO` 是本场代码。路径变量替换成当前输入，`--out` 指向已存在目录中的新文件。使用 `-B` 避免在技能中生成 Python 缓存。

独立脚本使用 Python 标准库，贴图工具另需 Pillow，法线数据检查和逐像素比对另需 NumPy。Blender 脚本使用它自带的 bpy、mathutils 和 NumPy。审计默认打印 JSON，`--seed` 生成可编辑计划。指定 `--out` 则独占新建，避免覆盖既有报告。命令行工具返回 0 时仍应读 `result`，`checked` 表示所选检查没有发现问题，`review` 表示有待人工分类的证据。`fail` 对应错误及非零退出。输入或运行环境错误也会非零退出。Blender 用 `--python-exit-code` 传播失败，关注控制台和报告。空结果不能作通过依据。

整份工作单请用[七阶段执行与记录](runbook.md)。工作流用退出码 3 表示待复核，本页的单项审计仍用 0 表示已执行且无硬错误。

## 资产清单

先读[资产组的分层和命名](modules.md)。新工程复制[双场清单样例](../assets/airport-plan.json)到源工程，用本场的路径、参数、标识、机位和许可替换示意值。已有工程使用 Project XML 生成报告，按需用 [asset_plan.py](../scripts/asset_plan.py) 的 `--seed` 建立可编辑初稿。已有清单时优先维护原件，对照差异。示例中的路径都相对于当前工作目录，报告写到 SDK 组外。

```powershell
& $Py -B -X utf8 scripts/asset_plan.py assets/airport-plan.json --changed finish.metal
& $Py -B -X utf8 scripts/airport_audit.py $Project --sim 2024 --icao $ICAO --out ./project.json
& $Py -B -X utf8 scripts/asset_plan.py --seed $ICAO ./project.json --out ./site-plan.json
& $Py -B -X utf8 scripts/asset_plan.py ./site-plan.json --source-root (Split-Path -Parent $Project) --audit "$ICAO-2024" ./project.json
```

- **从已有工程起步**　用带 `--sim` 的 Project XML 报告，每个输入限一个包，选定机场记录需唯一。可重复 `--seed 代码 报告` 合并不同机场或版本。生成的键为 `ICAO-版本`。初稿列出选中机场、包内有 GUID 的静态 ModelLib 模型和本地 SimObject 变体，保留对应组、引用路径、实例数及活动桥机位。没有逐件导入记录的其余声明组（如影像、材质库、服务、包信息）按 `AssetDir` 登记为 `inventory_only=true`。这只表示已发现目录，复核并拆分到可维护的资产、补齐源路径与依赖后再移除该标记。外部库、独立材质、未读的摆放和程序化实例须补录。多机场共用一包时整体实例数不能分摊到某一机场。初稿按本场专用、许可待核处理，保留包版本作起点。
- **整理母件**　`format=1`。用稳定 ID 索引 `modules`，填 `revision`、可编辑 `source`、`rights` 和 `scope`（`shared` 或大写 ICAO）。导入路径最初指向 SDK 输入，找到生成源后改为相对统一工程根的真实路径。多场计划先统一根目录，再用 `--source-root` 检查路径是否存在。省略时只做清单检查。样例仅自带金属、幕墙与灯杆的示范源，场址及廊桥等其余路径为虚构，许可字段为 `pending`，故预期 `review`。
- **登记接口**　`requires` 只向上游依赖。共享母件不可依赖本场专用模块。`parameters` 列出本变体必须填的全部键，`bounds` 可为数值参数指定含端点的 `min`、`max` 和 `integer`。单位写进字段名。`anchors` 记录接口名，坐标、轴向和组合限制由源件和几何测试验证。工具不验证许可内容、接口变换、参数物理可行性或源版本与成品是否相同。
- **登记交付**　`sites` 以工程键区分机场和版本，`package` 取包定义文件主名。按 `groups` 中实际组名和 `type` 关联 `assets`。每个机场版本内一对 `module + variant` 只登记一次，用 `params` 给值，多次摆放用 `instances`。静态导出填 `guid`，容器变体填 `title`，廊桥 `gates` 写成多个 `[name, number, suffix]`。可用 `model_xml`、`airport_xml` 固定相对 Project 文件夹的正斜线路径。对照表应来自设计要求或已经确认的基准，同一报告导入再比对只能证明往返一致。
- **读结果**　`--audit 工程键 报告` 可重复，核对登记的组、标识、机位分配、模型路径和实例数。未对照的场列为 `compared=false`。`--focus 工程键` 仅将源路径与许可检查限定在该场及上游模块，仍检查全表的依赖、参数和导出 ID 冲突。同版导出 ID 冲突需查归属。跨代兼容包同时装入 2024 还要实查 VFS。`--changed 模块ID` 可重复，`impact` 给出直接与传递依赖涉及的组。改某个变体时再按使用者缩小范围。
- **统计口径**　`planned_instances` 只加总已填数量的导出，`repeat_placements` 为各变体首件之外的摆放数之和。`shared_usage` 按工程键统计，`cross_airport_modules` 按不同 ICAO 去重并包含间接依赖。`matching_parameter_sets` 只提示同模块、同参数的候选。场内源网格复用、图集合批和运行绘制次数需另测。`unused_in_plan` 不构成删除依据。

## 参数化母件

在技能目录运行 [Blender 组装脚本](../scripts/blender_modules.py)。它从[几何源](../scripts/module_geometry.py)、[资产清单](../assets/airport-plan.json)和[局部布局](../assets/module-layout.json)生成新的可编辑样板。示范清单的两类静态件已提供生成器，SDK 工程、地形和活动桥另做。

```powershell
& $Blender -b --factory-startup --disable-autoexec --python-exit-code 2 -P scripts/blender_modules.py -- --out ./study.blend
& $Blender -b --factory-startup --disable-autoexec --python-exit-code 2 -P scripts/blender_modules.py -- --plan $Plan --layout $Layout --out $Blend
```

1. 初次可直接执行第一行。默认生成 4 根高杆灯、8 个幕墙开间。更换项目时复制清单及布局文件，以 `site` 选择清单的工程键。核对 ModelLib 下的 `module` 和 `variant`。改清单的 `params` 控制几何，改布局的 `rows` 控制摆放。使用第二行输出到新的 .blend 路径。已有手工调整时先比较再合入。
2. `origin_m` 为起点，`step_m` 为场地坐标下相邻原点的增量，`count` 为正整数。`yaw_deg` 为局部 Z 轴逆时针角，仅旋转母件。幕墙沿 +X 排列，向 −Y，连续开间的增量应为宽度乘 `(cos θ, sin θ, 0)`。先核两侧窗台锚点，再看转角、端部和分缝。母件要求分格节距至少 0.42 m，单项范围由样例 bounds 指定，均为示范生成器的构造限制。灯杆按柱脚落地，重新确定朝向与灯位。
3. 相同参数共享网格，实例根记录模块、变体、参数与 `anchor_` 局部坐标。可编辑母件后批量更新。单个实例确需分化时另建变体。为新类型扩展 `BUILDERS`，提供部件、材质角色和锚点，另测尺寸上限、最小分格及旋转方向。
4. 可用 `--lod 0`（默认细节档）、`--lod 1`（简化截面与附件）、`--lod 2`（轮廓档）输出三个不同文件，分开检查和导出。同组各档共用基准、透镜、窗洞与锚点，不能叠放为同显几何。档数、切换阈值和是否需保留小件按目标视距另定。
5. 视图用预览材质与逐面米制平铺 UV。`Study_Metre` 将每面平移整数周期以减小量化误差。此 UV 可用于平铺试验，独占烘焙须另展。贴图接缝、夜间灯光、真实配光、SDK 材质、切档、导出轴和成品性能应按机场另做。样板中灯头亮面不具备真实投光功能。导出重复件时只选每种变体的代表实例，重置整体摆放后导出，场址姿态留给实例层。

## 机场和模型

首选 [airport_audit.py](../scripts/airport_audit.py) 的 Project XML 模式。没有工程入口时再扫 `PackageSources`。已有本场预期表时加入数量和容差。命令中的 `$Runways`、`$Stands`、`$Bridges`、`$LimitM` 分别是已确认的跑道数、机位数、活动桥数和允许的横向偏差米数。缺少独立依据时省略对应参数。

```powershell
& $Py -B -X utf8 scripts/airport_audit.py $Project20 --sim 2020 --icao $ICAO --expect-runways $Runways --expect-stands $Stands --expect-jetways $Bridges --max-start-offset $LimitM --out ./source20.json
& $Py -B -X utf8 scripts/airport_audit.py $Project24 --sim 2024 --icao $ICAO --expect-runways $Runways --expect-stands $Stands --expect-jetways $Bridges --max-start-offset $LimitM --out ./source24.json
& $Py -B -X utf8 scripts/airport_audit.py $Glb --out ./asset.json
```

- **输入边界**　[项目解析](../scripts/project_sources.py)从项目所在目录内的包定义和资产组读取 Airport、BGL、ModelLib、SimObject 与旧 ArtProj 的显式 XML 及相关配置。其他组只盘点目录。组目录重叠、越组引用、路径越界和输出位置需复核。对照 `project.groups`、`airport_records`、`model_details`、`library_placements` 与 `simobject_variants`。检查所有生效的删除标志和同址旧码。多包引用会合并统计，仍要查依赖与挂载。未实现 SDK 所有筛选和继承规则。
- **过滤**　`--icao` 只过滤机场详细检查和标线，不过滤工程清单、全组模型、总摆放和地形统计。`element_counts` 统计选中 Airport 子树，不包括同级摆放。直接扫目录会读到组外资源。单 XML 或单 glTF/GLB 可见范围更小。按需要显式指定 `--expect-runways`、`--expect-stands`、`--expect-jetways`、`--expect-service-stands`、`--expect-vdgs`，按选中记录合计。机位含车辆位，不含独立服务位。
- **起点**　`runway_details` 在跑道中心的局部东、北平面按 XML 航向测量两端，数字默认米，支持 M、F。沿本端朝向量距，右为正。保留内移量原文、开放开关、航向差。缺失或超出矩形等异常默认复核。显式 `--max-start-offset 米` 要求每条选中跑道各有一个可测的主、次起点，横偏超限报错。排除单独的关闭兼容记录后再测。不能由起点推断着陆入口、净空或轮迹。
- **机位和服务**　`--sim` 选择[索引规则](airport-ground.md#两版滑行网与机坪服务)。省略时超过 3999 且不超过 65534 的值提示复核。`local_routes` 沿 TAXI、PATH、RUNWAY 无向边，从运行路径回溯，经 PARKING 边查候选飞机位。排除 VEHICLE、HELICOPTER 和 NONE。未连通列表为 null 表示无 RUNWAY 路径可判，空列表仅表示候选接到某条跑道。另验目标端、等待点、转向、推出、ATC 与实际服务。
- **廊桥**　需要本包自带可交互廊桥时才加 `--require-local-bridges`。依 [sim.cfg](https://docs.flightsimulator.com/msfs2024/retail/content-configuration/cfg-files/sim.cfg/) 的每个标题解析 `[fltsim.N] → model[.变体]/model.cfg → [models] normal → 同目录模型 XML`。检查 `bindings`、`bridge_models` 和全部档位。标题存在不证明模型正确。检查节点链、自由度只写在链外或终点的可疑项和剪辑引用。同级 model 变体间借用 LOD 时也会提示复核。合并、模板、继承与服务运行另验。
- **涂装**　仅对有一一对应直线段的原生 PaintedLine 追加 `--parallel "线名甲" "线名乙" 0.30`，间距米，名称取唯一 displayName。双黄线的 0.30 m 仅在[相应线型和量距条件](mh5001.md)成立时使用。允许整体反向和斜接。`--bars "轴线名" "端杠名"` 要求两条同名直端杠。`--tolerance` 为米，默认 0.01。曲线先采样。采用投影网格时，按[地面方法](airport-ground.md)切实际三角形，核边界、可见宽度和净距。XML 线数为零不代表缺标线。
- **模型和贴图**　检查显式 LOD、缓冲区边界、UV、骨骼和 IK。依据 [glTF 2.0](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html#buffers-and-buffer-views) 检查 GLB 内置数据块、截断与填充，核对外部及 data URI 缓冲区是否足长。顶点实际内容和压缩扩展另验。推断文件名、模板、合并、附件和裸图名均需复核。裸图仅查同容器的 texture，Project 输入还查所属 ModelLib 的 texture。不要用全盘同名文件消除缺图。`unique_triangles` 不展开实例，遇专有优化流为 null。`terrain_attribute_counts` 只统计属性出现。脚本不执行 SDK 编译、完整 glTF 规范校验或真实地表判断。

## 贴图与法线

先按[低面数与贴图制作](low-poly-textures.md)做样件。命令中的阈值仅为试验参数，换成该项目按视距、清晰度和显存预算确定的值。`$Blend` 是当前档位，`$TextureDir` 仅放待测纹理，`$Mask` 是实际用作遮罩的基色图。省略阈值可先建立基线。

```powershell
& $Blender --disable-autoexec -b $Blend --python-exit-code 2 -P scripts/blender_uv.py -- --uv Study_Metre --size 256 256 --mode tile --min-density 128 --max-density 384 --max-stretch 2 --fp16 --out ./uv.json
& $Py -B -X utf8 scripts/texture_audit.py $TextureDir --sdk-input --block-bytes 16 --budget-mib 48 --quality --normal-tolerance 0.05 --out ./texture-cost.json
& $Py -B -X utf8 scripts/texture_audit.py $Mask --role ALBD --alpha-cutoff 0.5 --out ./mask.json
```

- [UV 检查](../scripts/blender_uv.py)用 `--include` 或 `--material` 正则、`--collection` 集合名限定当前视图层中同规格同映射的网格，每次只选一个 LOD。`--size 宽 高` 填贴图实际尺寸，`--mode atlas` 查 0–1 边界，`tile` 允许越界平铺。用 `--max-triangles` 检查展开面数预算。报告中 `min_px_per_m`、`max_px_per_m` 是表面最疏与最密方向，`max_stretch` 为最大比值。`affected_area_pct` 按命中三角形的整面面积计算，各项可能重叠。`--fp16` 仅模拟半精度存储，不判定实际导出精度。节点缩放、集合实例、图集重叠和扩边另验。
- `--block-bytes 8` 或 `16` 用同一种 4×4 压缩块估算完整 mip 开销。混合格式按组分算。`budget.files_bytes` 用全部文件检查预算，`by_role_bytes` 按槽位归类，`unique_bytes` 按文件内容去重，`duplicate_groups` 仅提示候选。先核对采样、色彩空间、许可和引用再复用，不能把去重值当成实际显存。
- `--quality` 检查三通道法线的长度与负 Z 像素，`--normal-tolerance` 检查长度偏离 1 的数量。统计包含留白，避免用于双通道编码。`roughness_mips` 给出 COMP 绿通道缩小后的均值与标准差，`alpha_mips` 给出按实际阈值测试的 ALBD 覆盖率。均为 8 位方框滤波近似，突变处另查压缩和实机缩小时的闪烁。

```powershell
& $Py -B -X utf8 scripts/texture_audit.py $TextureDir --sdk-input --out ./textures.json
& $Py -B -X utf8 scripts/texture_audit.py $ExportedNormal --normal-source $OriginalNormal --green flip --out ./normal.json
```

[texture_audit.py](../scripts/texture_audit.py) 读取常见源图，按 ALBD、NORM、COMP、EMIS 等后缀归类。单图可用 `--role` 指定。检查尺寸、各通道极值和均值、黑发光图、全透明基色、常规 BitmapSlot。`--sdk-input` 用于两版模型输入贴图，要求每边至少 8 像素且为 4 的倍数。省略则尺寸异常仅提示复核。矩形和非 2 次幂本身不报错。`--sidecars` 要求每张图都有 `文件名.扩展名.xml`，仅用于确实采用该约定的目录。特殊着色器要按真实语义判断。BC7 完整 mip 估算为容量对比，不能代表运行显存。`--green same` 和 `--green flip` 分别测试 8 位 RGB 同尺寸无损图的 G 相等或互补，R/B 保持不变，忽略 alpha。脚本无法从像素猜出正确的切线约定。

## Blender 网格与动作

按[多视角与穿模验收](model-qa.md)配合运行 [blender_probe.py](../scripts/blender_probe.py) 和 [blender_views.py](../scripts/blender_views.py)。探针在当前视图层按对象名正则（不分大小写）和可选集合过滤，`--detail` 列出全部对象与部分重复三角的面序、材质和世界包围盒。共享网格数量与按实例累计的面数分别统计。逐层核对贴图、灯光、法线和 UV，另查链接库、实例集合、节点组和运行时灯光。

## 廊桥行程

```powershell
& $Py -B -X utf8 scripts/reach_envelope.py references/reach-example.json --out ./reach.json
```

复制[局部几何示例](reach-example.json)到工程后替换为目标机位的铰点、限位、收纳角、门点及偏停量。示例只含一个虚构局部机构、两类门点、两个高度和 27 组偏停姿态，共 108 例。示意参数不作工程限值。使用 [reach_envelope.py](../scripts/reach_envelope.py) 的约定，全部距离为米，局部 XY 平面、Z 向上，角度从 +X 逆时针，转角归一到 `[-180,180)`。几何推导见 [机械动画](motion.md)。

| 字段 | 约定 |
| --- | --- |
| `hub_m`、`rest_deg` | 三维回转中心和通道收纳方位。Z 是铰点标高 |
| `hinge_m`、`lip_m` | 转轴到俯仰铰点的水平距离、头部中心到触门唇的水平距离 |
| `limits` | 斜长与俯仰必填，回转、接机头偏航可选。用实际约束或标明的设计限值 |
| `aircraft_ref_m`、`door_offset_m` | 停放参考点的 XY 和从该点到目标门的名义 XY 偏移，后者已转到当前机位的局部场地坐标 |
| `contact_deg`、`sill_z_m` | 名义接机头指向机身的朝向、同一标高系下的门槛 Z 列表 |
| `offsets` | 保留零值以含标准停位，枚举场地 X、Y 平移和绕飞机参考点的偏航 |
| `stands`、`targets` | 每个机位 id 和机型用例 name 唯一。机位可整组覆盖全局 rig 或 targets，多条停止线分别建立相应参考点或偏移 |

查看 `outside` 和 `margin_to_nearest_limit`。负裕度即超限，边界工况必须单独检查套接和轮组。脚本不含机体网格、轮架、雨篷变形、障碍物、地形、控制时序或真实服务。

## 编译包和压缩文件

```powershell
& $Py -B -X utf8 scripts/package_audit.py $Package --version $ExpectedVersion --sdk-report $RPT --zip $Zip --compare $RepeatPackage --out ./package.json
```

[package_audit.py](../scripts/package_audit.py) 的输入是直接包含 manifest.json 和 layout.json 的普通未加密包根。`--version`、`--sdk-report`、`--zip`、`--compare` 都可独立省略。ZIP 模式检查与输入同名的单个根目录，流式回读所有文件。复编模式要求逐文件哈希一致。脚本严格对待不在 layout 中的多余文件和目录内链接。贴图检查涵盖 KTX2 基本头、mip 区间、常用 BC 长度和 DDS 基础头，不解码游戏资源。空 SDK 报告要结合该次日志和生成时间判定。实际地景效果与包内容语义需另证。
