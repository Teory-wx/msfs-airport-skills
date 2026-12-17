# PBR 贴图、透明面、标识与灯光

先按[低面数与贴图制作](low-poly-textures.md)选平铺、条带、独占 UV 或贴花，制作高低模烘焙试片。按[工具说明](checks.md#贴图与法线)测纹素密度、半精度风险、法线向量、遮罩和完整 mip 开销。

## 建立可验证的材质路径

先选一块有方向的试样，如带字铝板、凸起螺钉、橡胶条和蓝玻璃。用同一个物体走完 DCC → 导出 → 编译 → 游戏，记录导出器版本和材质扩展。后续优先套用已经核对过的路径。

| 数据 | 制作与检查 |
| --- | --- |
| 基色 ALBD | 色彩纹理通常以 sRGB 读取，保留材质本色，避免把固定太阳投影、镜面光或强 AO 画进基色。透明度单独检查 alpha 和混合模式。 |
| 法线 NORM | 按数据纹理读取，核查切线空间、UV 手性和绿色通道。查看导出器是否已转换，核对 glTF 的 `ASOBO_normal_map_convention` 及目标 SDK schema。只在约定确实相反时转换一次。旋转光源验证凸凹方向。 |
| 复合图 COMP / ORM | 标准通道是 R 遮蔽、G 粗糙度、B 金属度，三通道按线性数据读取。检查同一张图是否同时挂到对应的 AO 和 metallic-roughness 槽，确认 UV 集、缩放和材质乘数。特殊材质或额外通道先查对应说明。 |
| 自发光 EMIS | 发光颜色与亮度控制分离。验证底图、发光色、昼夜系数、是否需要真实投光。夜间读字先查亮度和像素覆盖，避免依赖预览合成的辉光。 |
| 细节、贴花、遮罩 | 区分 cutout、半透明、涂装和材质混合。以轮廓和遮挡选 OPAQUE、MASK 或 BLEND。导出后复查纹理引用、UV 通道、alpha 边界和 mip 渗色。 |

### 两版 SDK 的模型贴图

两版的模型输入纹理每边至少 8 像素且为 4 的倍数。可用矩形，非 2 的幂本身不足以判错。以导出后的实际用途识别槽位，后缀只作线索。核对 [2020 材质](https://docs.flightsimulator.com/html/Asset_Creation/3DS_Max_Plugin/Materials.htm)、[2024 贴图通道](https://docs.flightsimulator.com/msfs2024/retail/models-and-textures/textures/materials/flightsim-material-textures/) 和 [2024 材质](https://docs.flightsimulator.com/msfs2024/retail/models-and-textures/textures/materials/flightsim-materials/)。

| 目标 | 输入、输出和排错依据 |
| --- | --- |
| [2020 Textures](https://docs.flightsimulator.com/html/Asset_Creation/Textures/Textures.htm) | 多数编译为 DDS。若 COMP 压缩明显，可对单张试用同目录的 `文件名.png.FLAGS` 和 `_DEFAULT=QUALITYHIGH`，比较画质和内存。无需套用 2024 的逐图 XML 检查 |
| [2024 Texturing](https://docs.flightsimulator.com/msfs2024/retail/models-and-textures/textures/texturing-technical-information/) | 核查 KTX2 产物。原生 Scenery Object 和 SimObj Object 的每张纹理配 [文件名.扩展名.xml](https://docs.flightsimulator.com/msfs2024/retail/content-configuration/textures/texture-xml-properties/)，用 3ds Max Texture Tool 或 Blender 导出选项生成或更新，复查 `BitmapSlot`。不要把此要求扩大到包内所有图片 |

迁移玻璃见 [SDK 选型与迁移](sdk-versions.md)，2024 的 `ASOBO_material_emissive` 另查昼夜乘数。两版 `ASOBO_normal_map_convention` 的 schema 均列出 DirectX 与 OpenGL，但 [2020 glTF](https://docs.flightsimulator.com/html/Asset_Creation/3D_Models/General_Principles.htm) 和 [2024 glTF](https://docs.flightsimulator.com/msfs2024/retail/models-and-textures/msfs-2024-gltf-format/) 对目标法线都要求 **DirectX**。引擎不支持自定义切线。检查工具提示 `normal_without_tangent` 时，先查 UV 退化与实际凹凸效果。

### UV、材质尺度与内存

- 以材质和槽位建贴图清单，记录源图摘要、通道约定、尺寸、色彩空间、UV 集、转换步骤、目标相对路径和摘要。清理文件名前缀或合并同名图前比对内容和用途。同图不同采样语义分别导出。缓存命中还应核对处理参数、算法版本和输出摘要。低清试编与正式输出隔离。
- 先确定目标视角中的投影像素。假设 2 米宽标牌在目标图上宽 400 像素，读字至少要有足够的有效字形像素，再为斜视与 mip 预留余量。大块幕墙和地坪宜用平铺表面叠局部特征，独特导视和徽标分配独立 UV。跨物体检查相同板材宽度、纹理方向和接缝连续性。
- UV 棋盘检查拉伸、反转和零面积。大范围平铺尽量让 UV 靠近原点，防半精度量化造成抖动。不能依赖普通 glTF 的 sampler.wrap 设置实现平铺，按目标材质实测。2020 glTF 文档还列出不支持第二套 UV，回迁重点验证细节图和 AO。
- 镜像时保证文字不反读。硬边附近留烘焙边距，图集岛外做颜色扩张，检查 PNG 导出是否把透明像素的 RGB 清黑。在第 `k` 级 mip 要保留 `p` 像素隔离时，原图单侧可先按 `p × 2^k` 估算，再看目标缩小图。
- 贴图只导出裸文件名时，检查 `[fltsim.N]` 选中的 `texture[.变体]` 和 `texture.cfg` 的 `fallback.N`。按 [2020](https://docs.flightsimulator.com/html/Content_Configuration/Textures/texture_cfg.htm) 或 [2024](https://docs.flightsimulator.com/msfs2024/retail/content-configuration/textures/texture.cfg/) 核对查找顺序和路径基准，2024 BGL 的回退用绝对路径。核验 VFS 实际命中，防止同名图串用。离线相对路径缺失或找到同名图，都要结合容器判断。
- 粗估一张块压缩纹理的各级存储为 `Σ ceil(w/4) × ceil(h/4) × blockBytes`，尺寸每级减半且不小于 1。例，4096²、每块 16 字节、完整 mip 约 21.33 MiB，三张约 64 MiB，尚未计流送和临时开销。按材质复用和画面贡献决定规格，不统一强制 4K。
- 涂漆金属外表优先表现漆层，裸露金属、拉丝铝、橡胶和玻璃独立控制反射。增加装配方向上的细微粗糙变化、螺栓周围磨损、接缝积灰和轮胎接地痕。固定重复污渍要打破平铺节奏，避免无依据的全局噪点。

### 法线发黑、平铺抖动或图集串色

1. 区分可重复平铺、独占图集和贴花。按最终米制三角形建立面内正交基，求从面内米到纹理像素的二维变换。两个奇异值表示最密与最疏方向的像素/米，比值表示拉伸。按实际表面积统计超出项目目标的区域，另列退化面、越界图集和最差物件。检查缩放不同的共享实例，避免只抽一个未缩放的源网格。
2. 若编译环节量化 UV，按实际精度模拟并对照原三角的有符号面积。非零变零或符号翻转时定位细长条、倒角和镜像接缝。对单位周期重复且无特殊变换的材质，可整座 UV 岛减去相同的整数周期，保持纹理相位。仍失真的部位重展 UV 或分段。图集和钳制采样禁止这种平移。最后重算切线并检查编译数据的切线长度、手性及与法线的正交性。
3. 缩小切线法线图时先解码为向量，滤波后重新单位化再编码，处理退化向量。仅对同尺寸且没有其他变换的无损源图用[逐像素检查](checks.md#贴图与法线)。经过重采样时，用相同滤波和归一化生成期望值，比对方向角误差与凸凹试样。材质减档后核对乘色、金属度和透明度，优先保留文字、遮罩与破坏轮廓的细节。

### 玻璃和中英导视

- 玻璃与实墙、窗框、磨砂膜和发光文字分层。先查洞口、法线、视线遮挡和同面重叠，再调底色、透明度、反射与粗糙度。两版 Glass 的 Draw Order 是距离排序偏移，Decal 才是较大值覆盖较小值。将相互交错的玻璃拆成可独立排序的物件，移动视角检查对面幕墙、行人、天空和机坪。
- 天窗俯视没颜色时，先量屋面到玻璃的高差及口沿遮挡。剖切看室内桁架有没有挡满玻璃，再比较白天斜照、阴天和室内仰视。保留真实边框、压条和透光，让不同视角可读性同时成立。
- 航显、登机牌、导向箭头按真实位置、字间距、航站楼编号、语言和参考排列。使用可用且许可匹配的字体，渲染后逐字核对缺字、方向、UV 镜像、遮挡和压缩。近景立体字保留轮廓厚度，远景合并到清晰图集，避免双面反字。
- 用同画幅渲染和原图逐字对照，先把渲染边界映射回原片像素。分开记录字框四边最大偏差、中心偏移、缺笔和支架遮挡。颜色分割易受高光、压缩和天空影响，补查轮廓孔洞、图标方向与小字号可读性。看不清的横幅标为估计，避免补写未经证实的原文。

**透明重影排查**　先记录每个窗格的预期可见层数。薄片可试单张双面网格。已有内外面时先核对剔除方向，避免每张玻璃再画背面。字膜与百叶独立控制。近侧窗格按不同高度、方位和斜视角采样，按深度去重同一平面共享边的命中，遇不透明框、墙或门套停止。将正常遮挡、无覆盖、多层叠加和远墙透视分列。按[分区 LOD 组合](modeling.md#导出和复测)复查。伸缩桥收纳时还需叠加各段窗面，比较折射与普通半透明方案。几何命中测试不能判定引擎排序或时间抗锯齿效果。

若透明缝隙、黑面或重影难以定位，固定相机分别检查不透明替代材质、实际材质与法线方向。用侧向和反向视点区分玻璃排序、重复表面和实体穿插。恢复正式材质后复拍，见[多视角与穿模验收](model-qa.md)。

## 灯光分层

1. **看得见的光源** 包括灯罩、标识、状态 LED、顶灯发光面。让亮部有边界和结构。检查发光通道在全天、黄昏、夜间和远档的变化。
2. **照到表面的光** 核对插件、导出字段、光锥、强度与遮挡。按 [2024 Light Tools](https://docs.flightsimulator.com/msfs2024/retail/models-and-textures/plugins/light-tools/) 区分可随昼夜切换的 Street Light 和成本较高的 Advanced Light。Sky Portal 专用于飞机。2024 编辑器的 [Light 对象](https://docs.flightsimulator.com/msfs2024/retail/devmode/editors/scenery-editor/objects/light-objects/) 只可加到 SimPropContainer，强度以坎德拉计。不可直接照抄 Blender 功率。
3. **机场运行灯光** 先盘点原生跑道、滑行道、进近和边灯，避免重复。自定义灯列按 [2020 LightRow](https://docs.flightsimulator.com/html/Developer_Mode/Scenery_Editor/Objects/LightRow_Objects.htm) 或 [2024 LightRow](https://docs.flightsimulator.com/msfs2024/retail/devmode/editors/scenery-editor/objects/lightrow-objects/) 加入机场组，检查机场预设和 Object Test Radius，超出范围将不显示。按测得点位逐灯布置时选 Snap To Vertices，均匀布灯时关闭并填米制间距。目视灯列不能代替跑滑功能设置。
4. **性能与实测** 先统计可见灯数和屏幕占比，成组试调。逐盏核对有无穿墙漏光、玻璃黑块、过曝、雾天异常光斑、反向照射和灯点抖动。用同一镜头、时间、天气和曝光做 A/B。测试太阳正午、低角度逆光、暮光切换、夜间、湿地反射及机坪滑行视角，记录质量设定和帧时间。未进入模拟器时列出已导出的字段和待证实画面。

### 把布灯和天气遮挡交给正确的模型

- 按灯具记录唯一名称、所属分区、光源点、目标点、锥角、颜色、强度与开关。导出后由节点世界旋转和该导出器的光轴求照射方向，与归一化的「目标减光源」做点积。接近 −1 时查轴向转换。分区重新居中要同步变换光源和目标。按档记录灯数与消失时机，区分同一盏灯在多个 LOD 的定义和同档重复摆放。
- 若目标管线支持室内环境遮挡体，依实际封闭空间构造，检查封闭流形、外法线、正体积、穿出屋面和越过敞开边界。光源、遮挡体与主体共用局部基准。分内外、门口和上空检查雨雪穿入、雾中透明空洞及切档。排除这些辅助体后再做通行检查。独立制作灯光时，核对重定位、分组和切档后与建筑共用的基准未偏移。
