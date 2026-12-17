# MSFS 2020 与 2024 机场工程选型和迁移

先分清**用哪版构建**和**在哪版运行**。给 2020 包做 2024 兼容性试飞，保留原包和校验值，记录实际加载来源。即使运行在 2024，2020 编译包仍走[旧版 LOD 规则](https://docs.flightsimulator.com/msfs2024/retail/models-and-textures/modeling/lods/lod-selection-system/)。要求 2024 原生功能时，在副本上迁移，按 2024 编译和实测。双版本交付可共享测绘数据、基础网格与原图，分别保留导出设置、包定义、中间目录和产物。

## 确认实际工具链

在 Windows 上可先做只读盘点。环境变量只提供候选路径，缺项时查构建脚本和实际安装位置。

```powershell
foreach ($entry in @{ MSFS2020 = $env:MSFS_SDK; MSFS2024 = $env:MSFS2024_SDK }.GetEnumerator()) {
    $root = $entry.Value
    if (-not $root) { continue }
    $versionFile = Join-Path $root 'version.txt'
    [pscustomobject]@{
        Target = $entry.Key
        Root = $root
        Version = if (Test-Path -LiteralPath $versionFile) { (Get-Content -LiteralPath $versionFile) -join ' ' }
        PackageTool = Test-Path -LiteralPath (Join-Path $root 'Tools\bin\fspackagetool.exe')
        ScenerySamples = Test-Path -LiteralPath (Join-Path $root 'Samples\DevmodeProjects\Sceneries')
    }
}
```

另记实际调用的模拟器版本、Blender 版本、已启用插件及其版本。两代工程都可能有 `Project Version="2"`、`ContentType=SCENERY`、`Type=BGL` 和 glTF 2.0。包版本号也不能标识模拟器代际。对照工程入口、构建日志、产物 manifest 的 `builder`、`export_type` 等已有字段交叉确认。若证据冲突，先做只读检查并标注待确认的目标。

缺少本地样例时按 [2020 SDK 最小工程说明](https://docs.flightsimulator.com/html/Samples_And_Tutorials/Samples/Sceneries/SimpleAirport.htm) 或 [2024 SDK 最小工程说明](https://docs.flightsimulator.com/msfs2024/retail/samples-tutorials/samples/sceneries/simpleairport/) 核对最小工程。这些例子适合验证打开、构建、挂载与地表材质。验证服务和自定义模型另做有对应资产的样本。文档和安装版不一致时，记下各自版本，用同版向导新建的最小工程和同版复编结果定位差异。

## 机场、模型库和地服

先对照[模块与资产组](modules.md)把母件、变体和实际发布范围映射到目标版包定义。分清编译产物 `.bgl` 与工程定义中的 `Type=BGL`。只有成品时先找回源工程或依据可用资料重建所需部分，不能靠改扩展名、复制编译文件或修改 manifest 恢复机场 XML。

| 决策 | [2020 资产组](https://docs.flightsimulator.com/html/Developer_Mode/Project_Editor/Asset_Types.htm) | [2024 Retail 资产组](https://docs.flightsimulator.com/msfs2024/retail/devmode/editors/project-editor/asset-types/) |
| --- | --- | --- |
| 新增或覆盖机场 | 用机场向导。机场和地景 XML 通常进入 `BGL` 组。 | 用机场向导，优先 `Airport` 组，可含场景 XML 和导航图 CFG。老工程仍可用 `BGL` 组定义机场。 |
| 地服需求 | 传统机场服务 XML 走 `SPB`，旧的 `Service` 组已废弃。 | 传统服务 XML 仍查 `SPB`。新版 Apron Control 要用 `Airport` 组。只有 `BGL` 的旧机场无法采用这套系统。 |
| 静态模型和材质 | 新模型用 `ModelLib`，沿用模型 GUID 关联摆放。新建工程避免旧 `ArtProj`。 | 沿用模型库和 GUID 关系。两代的 `MaterialLib` 都应取独立的组名，避免跨包冲突。 |
| 挂载与覆盖 | 按 [2020 Project Editor](https://docs.flightsimulator.com/html/Developer_Mode/Project_Editor/The_Project_Editor.htm) 检查 Build Package 和源、输出路径。 | 在 [Project Editor](https://docs.flightsimulator.com/msfs2024/retail/devmode/editors/project-editor/the-project-editor/) 复核导入旧项目时推荐的 Package Order Hint。单包可用 Build and Mount。 |

**2024 机坪服务排查**　先读包定义里资产组的 `Type`。组名含 airport、场景有 `<Airport>`、最终生成 BGL 文件或能接廊桥，都不足以证明采用了 `Airport` 组。仅修旧机场的标线时保留现有组。确需新版服务时，用同版向导建立参照组，迁移机场数据并排除旧组重复编译。预置车辆服务核对 `navigation_graph.cfg`、`TaxiwayServiceStand` 和机型支持，定制控制器另查 `ApronControlService.xml` 与服务定义。实际请求、派车和返回分别验证。注意基础回退服务和完整控制器的区别。该系统仍在演进，按安装版本核对 [Apron Services](https://docs.flightsimulator.com/msfs2024/retail/content-configuration/environment/airports-and-facilities/apron-services/apron-services-overview/) 与 [Navigation Graph Editor](https://docs.flightsimulator.com/msfs2024/retail/devmode/editors/navigation-graph-editor/using-the-navigation-graph-editor/)。

**2024 包分类**　新建或替代通用机场通常选 Custom airport（`CUSTOM_AIRPORT`）。另做独立补丁时，按被覆盖包选择对应的 patch 类别。独立地服、材质库和模型库另有分类。按 [Project Inspector](https://docs.flightsimulator.com/msfs2024/retail/devmode/editors/project-editor/the-project-inspector/) 分别核对排序提示与依赖声明。同名包只激活一份，异名包也可能写到同一虚拟路径，排障见[构建与验收](release.md)。

## 场景转换与导出

- [2020 插件](https://docs.flightsimulator.com/html/Asset_Creation/Blender_Plugin/The_Blender_Plugin.htm) 通常以 `Tools\Blender\io_scene_gltf2_msfs.zip` 提供。[2024 插件](https://docs.flightsimulator.com/msfs2024/retail/models-and-textures/plugins/blender-plugin/the-blender-plugins/) 核心目录为 `Tools\Blender\addons\io_scene_gltf2_msfs_2024`。按插件发行版核对受支持的 Blender LTS。两代可共存，一次启用目标代。2024 材质导出读取 MSFS2024 Material Panel，仅改着色节点会漏掉修改。
- 执行[微软场景转换](https://docs.flightsimulator.com/msfs2024/retail/models-and-textures/plugins/convert-a-msfs2020-scene-to-msfs2024/)前保留原档，转换不可逆。Blender 先仅启用 2020 插件另存副本，切到 2024 插件并重启，打开副本，执行 `Convert Scene To MSFS2024`，另名保存。3ds Max 用对应转换命令，同场避免混合两代材质和灯。迁移前后固定多组相机与相同动画姿态，对比玻璃、灯、投影贴花和碰撞辅助体，另查 XML、行为与摆放。见[多视角与穿模验收](model-qa.md)。
- 两版 glTF 源都应使用三角形和外部图片 URI。排查稀疏 accessor、层级非均匀缩放和依赖自定义切线的资产。按线性插值复查烘焙动画，特别是阶跃、缓动和停顿。法线目标采用 DirectX 约定，先查导出器是否已处理，再做[通道测试](checks.md#贴图与法线)。见 [2020 glTF](https://docs.flightsimulator.com/html/Asset_Creation/3D_Models/General_Principles.htm) 与 [2024 glTF](https://docs.flightsimulator.com/msfs2024/retail/models-and-textures/msfs-2024-gltf-format/)。
- 自定义导出器按目标 SDK 的 `Schemas` 比较扩展名和字段。例，2020 的 `ASOBO_material_glass` 有 `glassReflectionMaskFactor`、`glassDeformationFactor`，2024 的 `ASOBO_material_glass_v2` 有 `glassWidth`。两者语义不同，不能只改后缀。用官方插件导出同类小样，核对字段和游戏内结果。Schema 缺项单独复核，避免据此删除既有扩展。

## 产物判断

[2020 贴图管线](https://docs.flightsimulator.com/html/Introduction/Using_The_SDK.htm) 通常将 PNG 转成 DDS。[2024 贴图管线](https://docs.flightsimulator.com/msfs2024/retail/introduction/using-the-sdk/) 通常生成 KTX2，可能另有用于流送的 KTX2P。后者可缺省，单独替换已编译 KTX2 可能仍读到旧数据，应修源图再成套重编。编译会改变像素，逐像素通道比较放在编译前。Marketplace 处理的纹理可能使用特殊布局。

地景摆放 XML 和矢量形状经编译进入 BGL。按模型库或 SimObject 的实际布局核对产物，避免要求每个源 glTF 在安装目录都有独立同名 GLB。开发态临时挂载与交付包冷加载分别验收。迁移前后对照[建筑拆分与 LOD](modeling.md)复查远景剔除和近景跳变。
