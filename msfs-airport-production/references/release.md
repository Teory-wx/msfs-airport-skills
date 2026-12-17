# 从导出到模拟器复测

承接[整场制作流程](workflow.md)的样件试验、导出验收和构建交付。按交付范围选择检查，留存输入、实际结果、对照条件和证据路径。自动检查与记录方法见[执行与记录](runbook.md)。

## 工程边界和版本

- **先认准输入。** 从构建脚本、Project、包定义、ModelInfo 追到实际源目录。核对输入摘要、工具、插件和依赖版本。查明现有包、同址机场、排除与删除规则，保留不在修改范围内的设施。新建及覆盖见机场向导 [2020](https://docs.flightsimulator.com/html/Samples_And_Tutorials/Tutorials/Creating_Or_Replacing_An_Airport.htm) 和 [2024](https://docs.flightsimulator.com/msfs2024/retail/samples-tutorials/tutorials/creating-or-replacing-an-airport/)。
- **分清构建与运行。** 按[版本与迁移](sdk-versions.md)将目标拆成构建版、运行版和安装来源。双版原生包各用对应导出设置、工程和隔离目录，分别核对贴图、LOD、灯光、机坪服务与挂载。旧包在新版运行的结果只覆盖该兼容组合。
- **保护引用。** 接口相容时保持原有资产 ID、枢轴与尺度。新增资源检查 GUID、材质库名、SimObject 标题和 VFS 路径是否冲突。测试机体、诊断体和临时输出留在生产组外。并行构建各用独立目录。

## 共享资产的变更范围

1. 锁定[资产清单](modules.md)与输入版本。用[清单检查](checks.md#资产清单)找到直接、间接使用者，补查外部贴图、生成脚本和运行依赖。先列预期变化的组与文件，再从干净输出比对。未触及分区出现差异时追查原因。
2. 只改摆放时核姿态、实例数、地坪及场景文件，复核模型和 GUID 未漂移。改图集查所有用到该槽的变体。改动画复测层级、蒙皮、收纳位、最远姿态与相邻设备。
3. 共用母件的自足包要能分别独立加载，再测多场共存。使用外部共享库时，核对正确版本、缺库和旧库条件下的预期表现。在隔离环境验证依赖、同名资源和意外回退，记录每个消费机场的结果。

## 导出核对

| 层级 | 操作与证据 | 发现异常 |
| --- | --- | --- |
| 可编辑源 | 用新进程重开，核对链接库、图像、色彩空间、单位、选择集、视图层、修改器、关键帧和脚本依赖。记命令、插件与随机种子 | 重开后缺件先查相对路径、未保存数据、驱动和生成次序 |
| 交换与导出 | 回读几何、变换、法线、切线、UV、材质、动画通道、骨骼和贴图。用适配的 glTF 校验器记录未覆盖的扩展 | GLB 预览和标准校验只覆盖对应文件。MSFS 优化布局与扩展另用同版 SDK 和运行画面检查 |
| SDK 引用 | 从 `Packages/Package` 逐组展开 `AssetDir` 和 `OutputDir`。沿摆放 GUID 查 ModelInfo、各级 glTF、BIN、BitmapSlot 和图像。SimObject 查标题、模型配置及行为 | 复核静态与动态资产重复摆放。新增模型未出现时，构建模型库并重开场景编辑器 |
| LOD 与组合 | 逐级记录三角形、图元、材质、蒙皮和包围盒，交叉检查内外层组合。连续移动观察轮廓、玻璃、贴花、灯光与切档 | 单级缺面查导出选择和法线。远处闪烁或突然变暗查透明叠层、内饰残留与切档时机 |
| 多视角与穿模 | 按[多视角与穿模验收](model-qa.md)对齐源件与导出回读的相机、姿态和 LOD。在完整装配中检查接缝两侧、上下净距和运动包络 | 仅导出后异常时回查变换、三角化、量化、材质剔除和动画采样。源件也异常时修母件或实例，再复验邻件 |

对应配置见 [2024 地景模型 XML 与 CFG](https://docs.flightsimulator.com/msfs2024/retail/content-configuration/models/scenery-model-xml-and-cfg-setup/) 和 [场景编辑器](https://docs.flightsimulator.com/msfs2024/retail/devmode/editors/scenery-editor/using-the-scenery-editor/)。

## 正式构建

优先复用项目验证过的命令。独立复编时选用对应的 [2020 Package Tool](https://docs.flightsimulator.com/html/Additional_Information/Tools/Package_Tool/Package_Tool.htm) 或 [2024 Package Tool](https://docs.flightsimulator.com/msfs2024/retail/sdk-tools/package-tool/package-tool/)。两代工具都会调用相应模拟器。保留用户正在使用的会话，开发模式构建另记来源。

PowerShell 示例中的 `$Sdk`、`$Project`、`$BuildRoot` 分别为 SDK 根目录、项目 XML 和本次专用构建目录的绝对路径。先检查项目输出设置与可用空间。构建目录位于源树之外，子目录已存在时停下并选择新路径。

```powershell
$tool = Join-Path $Sdk 'Tools\bin\fspackagetool.exe'
$Project = (Resolve-Path -LiteralPath $Project -ErrorAction Stop).Path
if (-not (Test-Path -LiteralPath $tool -PathType Leaf)) { throw "Missing $tool" }
$out = (New-Item -ItemType Directory -Path (Join-Path $BuildRoot 'output') -ErrorAction Stop).FullName
$temp = (New-Item -ItemType Directory -Path (Join-Path $BuildRoot 'intermediate') -ErrorAction Stop).FullName
$buildStart = Get-Date
& $tool $Project -outputdir $out -tempdir $temp -nopause -rebuild
$exitCode = $LASTEXITCODE
```

- `-outputdir` 与 `-tempdir` 指定父目录。按项目设置定位实际包与报告，常见子目录为 `Packages` 和 `_PackageInt`。`-rebuild` 重做转换，旧文件仍可能保留。`-mirroring` 会删除不匹配目标的输出，勿用于共享目录。
- 同代 Steam 和 Store 并装时默认走 Store，明确使用 Steam 才加 `-forcesteam`。2024 命令行默认构建 Community 包，Marketplace 导出另用 `-marketplace` 加导出目录。

## 构建结果

1. **进程。** 对齐本次起止时间、日志、资产成功与失败数、`_RPTErrors.xml`、文件时间及退出码。分开记录启动器与编译进程。挂起、异常退出或报告过旧时保留原始证据并隔离复编。单个 manifest 或空报告不足以判定成功。
2. **内容。** 按包定义核包标识、根目录名及 manifest 的版本、内容类型、依赖和游戏要求。逐项对照 layout、路径、大小、重名、缺件、残留文件，再查 BGL、编译贴图与 mip、独立容器和动画。普通未加密包可用[包检查脚本](checks.md#编译包和压缩文件)。
3. **复编。** 保留两次输入与输出摘要，比较文件集合、大小和 SHA-256。哈希不符时定位到字段或字节，单列语义复核。仅日期变化仍须记录字节差异。未知差异保留为未解释，不能略去整类文件，也不能由两次相同推断永久可复现。
4. **介质。** 单包 ZIP 以实际安装包目录为唯一根，逐文件回读与构建输出比较，另给 ZIP 的 SHA-256。多包交付逐包核验，说明依赖与安装顺序。排除工程源图、诊断文件、缓存与历史包。

**判定差异。** 启动器异常而资产编译器返回成功时，分别保留两项状态、日志和对应产物。核对包版本和实际输入后再独立复编。若仅 `layout.json` 日期不同，记录字段差异并确认其他文件逐字节一致。试编与正式输出分开，交付记录指向最终选择的那一份。

## 安装与挂载排查

只读核对目标模拟器 `UserCfg.opt` 的 `InstalledPackagesPath`、管理器链接和实际 VFS。2020 使用 `Community`。2024 支持 `Community` 和 `Community2024`，专用包优先后者。保留 Official、流送目录和用户配置，按授权切换后从真实安装目标回读版本和哈希。

若画面仍旧，先看开发模式是否正在挂载工程，再查同名包的激活版本与来源。2024 默认同名包在 `Community2024` 的优先级高于 `Community`。不同包写入同一路径时查依赖、Package Order Hint 和实际覆盖顺序。最后排查不同路径重复摆放的同一设施。见 [2024 虚拟文件系统](https://docs.flightsimulator.com/msfs2024/retail/devmode/menus/tools_info/virtual-file-system/virtual-file-system-information/)。

## 实测矩阵

固定模拟器、包版本、机型与地服、在线数据、天气、时刻、画质、分辨率及起始状态。复拍时记录相机位置、高度、朝向、视场角和裁切。把实景参照、改前、改后并排，区分驾驶舱、开发相机与离线渲染。无法匹配的条件标出偏差。切换至游戏实测时，优先复现离线检查中最易遮挡、净距最小和发生过异常的姿态，保留从正常到异常的连续画面。

| 检查面 | 复测条件 | 判读与留证 |
| --- | --- | --- |
| 场址和运行 | 地图选位、冷加载、出生、推出、滑行、返回 | 查标识、朝向、重复机场、路线和绑定。记录断点、机位和机型 |
| 地面与导引 | 驾驶舱沿路口、等待点、机坪和坡脚移动，辅以航拍 | 查牌面读向、灯列、线端、草石、漂浮、接缝和遮挡。记录位置与行进方向 |
| 实景与艺术 | 远眺轮廓、中距立面、近看入口和文字，补拍斜侧 | 对照屋脊、开间、字形和材质尺度。保留标记偏差的同视点图，单列推测区域 |
| 材质与昼夜 | 日间、低太阳、阴天、雨后、夜间，沿窗和铺面移动 | 观察反光、曝光、法线、透明排序、贴花抖动、内外 LOD。动态问题留短片或连续帧 |
| 动作与服务 | 典型和边界舱门、偏停、邻位占用、实际请求、收回、重载再试 | 查轮组、接触、密封、门扇、梳齿及回位。记录首次失败的姿态与服务状态 |
| 性能 | 固定航线往返、密集机坪转头、相同机位停留 | 对比主线程与 GPU 帧时间、尖峰、显存、流送及可见资产变化 |

### 性能预算与回归

1. 用已验收版本作基准。新项目可从同场底包或代表样件开始，注明内容差异。按目标设备、关键视角与使用情境确定允许增量，分开记录运行指标与面数、图元、贴图、灯具等制作预算。
2. 同设备、同设置、同路线采样。分开冷加载与缓存稳定后的结果，记录时长、次数及波动。对同一统计量列基准值、新值、差值和单位，可用帧时间中位数与高分位数同时观察持续负载和卡顿。基准接近零时用绝对差。
3. 超预算先按资产组隔离复测，逐项调整可见范围、LOD、合批、透明层、纹理或灯光。恢复完整场景，复走路线并复看重点视角。无可比基准或测量波动过大时保留原始数据，说明无法判定的范围。

## 交付结论

分列源文件与离线检查、SDK 构建、包与安装、模拟器运行。每项给出对象与版本、预期、实测或限制、证据位置。影响交付目标的失败应先返工并复测。未测项写明原因、影响和最小复测条件。无关项说明不适用的理由。历史记录和开发预览单列，不据此宣称实机通过。

交付可打开的成品、可编辑入口、依赖版本与安装方法。验证新版及引用完整后清理同项目已替代且无引用的副本与临时输出。原始素材、可编辑工程、用户配置、存档及必要备份保留。勿把旧包副本留在会被扫描的安装目录。
