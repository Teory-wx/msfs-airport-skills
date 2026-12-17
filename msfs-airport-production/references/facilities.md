# 场址、跑道和导航设施

适用于新建、历史复原、同址换码、跑道校正和明确涉及导航的机场地景。只改模型或涂装时，用本页确认不受影响的设施。只用于 MSFS 场景制作和验证，不能据此执行真实飞行。

## 场址和底包

按实际改动范围找数据。先读工程和场址资料，再查已挂载的默认机场、其他地景及导航包。记录模拟器版本、资料生效期、补丁、包优先级和无法检查的范围。按**标识与地理位置**双向检索，检查同名异地、机场搬迁、同址旧码、平行跑道改号、机场已关闭但仍可见等情况。地图搜索、地表模型、AI/ATC 设施、机载导航库分开核对。

| 任务 | 在目标工程怎么处理 | 需要验证 |
| --- | --- | --- |
| 建筑或地面局部覆盖 | 先找对应摆放、投影或排除。保留无关的机场定义、通信、程序、路网和服务 | 对比同址重复模型、投影优先级、航站楼入口、机位与导航项是否意外改变 |
| 新增独立机场 | 查 `Airport.ident`、基准点、场高、名称、开放状态及跑道端。不能依赖另一个包已有同码记录 | 无底包同码时仍能加载。星标 `starAirport` 只影响突出展示。另验搜索、选端、停机位、出生和滑行 |
| 补充或替代现有机场 | 按对象列出保留、移除、补回和外部依赖，复核 `DeleteAirport` 的每个真值。对仅在底包目标存在时才生效的补充记录核 `onlyAddIfReplace` | 分别查有、无被替代机场的结果。多个 XML 可分工，不能因记录数多就判重复或把各份索引直接拼接 |
| 同址新旧代码 | 查两组端点、旧机场状态和历史时期，确属同址且需要抑制时单独隔离兼容项。区分 `closed` 与删除场景物体 | 目标机场开放且无孤立旧跑道、机位或重复通信。邻场、异址同名机场和其他用户包保留 |

依据 [2020 Airport](https://docs.flightsimulator.com/html/Content_Configuration/Environment/Airports_And_Facilities/Airport_Definition_Properties.htm) 与 [2024 Airport](https://docs.flightsimulator.com/msfs2024/retail/content-configuration/environment/airports-and-facilities/airport-xml-properties/) 核字段。先按[双版 SDK](sdk-versions.md)找到生效资产组，沿 Project XML → 包定义 → 资产目录 → FSData 根及 Airport 子树核实。改生成器前验证目标机场、对象键和旧输入摘要，生成后按目标键比较差异。复跑不能增加第二套跑道、设施或机位。

## 跑道基准和起点

1. **按端记录。** 每条跑道分别保存实铺两端、入口中点、基准点 ARP、真方位、道面宽度、纵断面、编号和左右后缀、内移量、公布距离、灯组、允许起降方向和信息来源。区分计划期与现状。仅有入口坐标时，先查内移数据，不能直接用入口间距作物理全长。参阅[公布距离](mh5001.md#从资料到放样)和[坐标契约](airport-ground.md#坐标契约)。
2. **建轴。** 用 WGS84 反算实铺端点距离，沿测地线走半长求中心，取中心指向另一物理端的真方位作主方向。核实 `Runway.number/designator` 对应 PRIMARY 进近端。不要由取整的磁航向、名称、ARP 或影像包围盒重建轴线。确认经纬度正负、度分秒、英尺换米和垂直基准。跨经度换日线、长距离及高纬避免直接平均经度。
3. **独立复算。** 在中心的局部东、北平面内设某端起跑方向为 θ（北起顺时针，传给三角函数前转弧度），副端用主方向加 180°。点的位移为 (E,N)，长度为 L。用 `s = L/2 + E sin θ + N cos θ` 从本端物理端向跑道内量，`r = E cos θ − N sin θ` 向右为正。变到反向后应满足 `s₂ ≈ L − s₁`、`r₂ ≈ −r₁`。距本端入口的轴向量需再减本端内移量。检查控制点和机体朝向，留意真方位与磁向不能混算。
4. **分别验起点、路径和可用性。** 核 `RunwayStart` 的端、位置、高度和航向。用最大目标机型在出生姿态检查尾部、主轮、翼尖与端外设备。另核 `RUNWAY` 路径、入口、起降开关及进近方向。起点偏移由本场确定，不能挪动入口或导航台来贴合出生点。斜坡还需量轮下地表和接缝。

按[机场和模型检查](checks.md#机场和模型)以 Project XML 和 `--sim`、`--icao` 指定范围。读 `airport_records` 中的其他代码与删除项，再看所选机场 `runway_details` 内的 `offsets`、`flags` 和 `starts`。起点的 `from_physical_end_m`、`right_m`、`heading_error_deg` 分别是物理端起算里程、横偏和航向差。只有项目要求每条所选跑道两端各一个可测起点时才传 `--max-start-offset`（米），它约束绝对横偏。纵向位置、航向容差、偏置入口、机身包络及禁用端仍需另判。单一覆层、兼容记录或其他起点类型不能硬套此检查。

## 通信和导航数据

**按需要开启。** 分清实景台站模型、设施数据库、程序编码及机型自带 FMS。成立一个可见机场无需向每一层写数据。微软的 [2020 导航数据说明](https://docs.flightsimulator.com/html/Content_Configuration/Environment/Airports_And_Facilities/Airports_And_Facilities.htm) 和 [2024 导航数据说明](https://docs.flightsimulator.com/msfs2024/retail/content-configuration/environment/airports-and-facilities/airports-and-facilities-information/) 提醒，改写、删除或冲突可能使该场失去后续自动导航更新。检查所有生效 FSData，不得把清除全球数据的调试项 `DeleteNavigation` 带入发布源。它与机场局部删除不同。

| 模块 | 按对象处理 | 独立复核 |
| --- | --- | --- |
| 航图和周期 | 用可核实的机场资料、机场图、机位图、台站表和程序图。逐张保存生效日、页码、版本与可选文件摘要。按机场、跑道端、程序名及后缀建立来源表 | 多周期混用要列出冲突、裁决和未查项。缺资料时保留底包或标为未做。历史复原不自动套今天的航图，未核对时不宣称与当前 AIRAC 同步 |
| 通信和外部台站 | 按用途区分塔台、地面、ATIS 等 `Com` 与导航设施。对基准库按类型、区域、标识、所属机场及位置核实。已有外部台站或航路点优先引用 | 复核 MHz、Hz、频率字符串与频道。不要将下滑台信号当作另一个通信频道。模拟占位须明确标注。旧设施快照保留原采集时间 |
| ILS、DME 和目视设备 | 按[2020 Runway](https://docs.flightsimulator.com/html/Content_Configuration/Environment/Airports_And_Facilities/Runway_Definition_Properties.htm)及[2024 Runway](https://docs.flightsimulator.com/msfs2024/retail/content-configuration/environment/airports-and-facilities/runway-xml-properties/)选内嵌 `Ils` 或对已有台的 `IlsReference`。2024 定义在 Airport 下的 ILS 需在跑道引用。逐端核实际信号类型、频率、方向基准、磁差约定、下滑角和入口高度 | 以跑道轴分别投影航向台、下滑台、测距台的实测坐标。独立坐标和偏置航向台须保留。勿强行共址、吸附中线或对另一端镜像复制。另看[目视灯组](airfield-lights.md)的实际位置和近似预设 |
| 进离场、进近与等待 | 按[2020 程序 XML](https://docs.flightsimulator.com/html/Content_Configuration/Environment/Airports_And_Facilities/Approach_Definition_Properties.htm)或[2024 程序 XML](https://docs.flightsimulator.com/msfs2024/retail/content-configuration/environment/airports-and-facilities/approach-arrival-and-departure-xml-properties/)核元素顺序、跑道号与后缀、过渡、航段类型与顺序、修正点和台站引用、转向、限高限速、导航性能、复飞与等待。保留缺省与数值零的区别 | 分别比对具名点、图示无名点和引用点。无名点的本地代号不当作已发布名称。测距圆与航迹可能有多个交点，按图示方向、距离基准和前后航段排除错误解。缺图不补造程序 |

**验证顺序。** 从资料到源表逐字段对照，再从目标版 SDK 保存的 XML 和编译结果独立回读。比较程序与航段的有序内容、数量、引用、单位和默认值。记录解析器覆盖范围及无法解释的二进制差异，不把某版固定字节偏移复制到另一版。最后在目标模拟器检查设施合并、程序加载、机载数据库、信号与显示。源文件审计的 `element_counts` 只统计对应 Airport 内的元素，不能证明程序有效、信号可用、更新正常或机型支持。

## 按改动范围选择复测

- **同址兼容**　把正式机场和旧码兼容项分别管理。先在副本中每次只改变一个排除或关闭选项，逐次比较地图、出生、路网和通信，再验证组合结果。按端点和位置复查邻场未受影响。
- **导航改动**　先按资料生效期核对场图，再沿跑道轴复算台站位置。分别统计进场、离场、进近、航段及本地定位点，按标识、顺序和引用逐项比对。数量相同也可能错绑。最后核对机载加载、有效方向和信号来源。
