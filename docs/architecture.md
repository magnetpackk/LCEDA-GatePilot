# LCEDA-GatePilot 详细架构设计（Rev 1.1 — 经多模型评审与 `lceda-pro v4.1.126` 实证修订）

> 本文档已依据 `docs/adr_001_multi_model_arch_review.md` 完成修订，作为 **阶段 2 编码实现与验收基线**。

---

## 1. 工程与 V3 格式契约（`eprj3_parser.py`）

### 1.1 多 `DOCHEAD` 作用域隔离与日志重放
- 嘉立创 `.esch2` / `.epcb2` / `.epan2` 文件内嵌入多个以 `type == "DOCHEAD"` 开始的物理文档片段（例如 1 个主 `PCB` 或 `SCH_PAGE` 片段 + 多个嵌入式 `FOOTPRINT` / `SYMBOL` / `DEVICE` 库片段）。
- **严格作用域规则**：每个 `DOCHEAD` 块构成一个独立作用域（保存其 `docType`、`uuid`、`title`、`client`）。每条非 `DOCHEAD` 记录按其物理所在段归属当前活跃作用域，记录键为 `(type, normalized_id)`（兼容 `PAD_NET`/`RULE` 等 JSON 数组字符串键）。
- **最终一致性重放**：
  - 按 `ticket` 整数递增胜出；若 `ticket` 相等，按 `(header.client 字符串字典序最大, 文件物理行号)` 决胜，并记录同票警告；若同一 `client` 同 `ticket` 出现不同有效载荷，标记冲突并禁止自动写回。
  - 删除语义同时识别 `||""|`、`|||`（空载荷）以及文档级 `DELETE_DOC` 的最终 `isDelete` 状态（支持后续重设为 `false` 恢复）。
  - 支持对未知记录类型保留原始元数据并计入 `unknown_record_counts`，供质量门禁决定是否降级为 `INCOMPLETE`。

### 1.2 单位约定与 2D 刚体坐标变换（`v4.1.126` 实测锁定）
- **文件数值单位**：
  - `PCB`、`FOOTPRINT` 中的 `COMPONENT`、`PAD`、`VIA`、`LINE`、`STRING`、`REGION`、`POUR` 等默认采用 **`mil`**（`1 mil = 0.0254 mm`），不受 `CANVAS.unit` 显示配置影响；
  - **`POURED.pourFill[].path` 实测例外（v4.1.126）**：单位实际为 **`10 mil`**（`0.254 mm`），且 `path[0]` 为铜区外环、`path[1:]` 为挖空内洞（按带洞多边形解析）；
  - `SCH_PAGE`、`SYMBOL` 采用 **`10 mil`**（`0.254 mm`）。
- **封装绑定与 `PAD_NET` 映射**：
  - 实例由 PCB 作用域内 `COMPONENT` 与对应 `ATTR(parentId == comp.id, key == "Footprint")` 指向封装 `FOOTPRINT` UUID，并读取 `ATTR(key == "Designator")` 得到显示位号及其坐标/层号（`layerId=3/4`）。
  - 网络由 `PAD_NET`（ID 格式 `["PAD_NET", "<compId>", "<padNum>", "<fpPadId>"]`）绑定至对应焊盘实体；同编号多个焊盘均完整保留。
- **PCB 2D 变换公式**（PCB 画布 Y 轴向上，`angle` 逆时针为正）：
  - 顶层器件（`comp.layerId == 1`）：
    $$\mathbf{p}_{\text{board}} = \mathbf{t} + R(+\theta)\cdot(x_{\text{local}},\, y_{\text{local}})$$
  - 底层器件（`comp.layerId == 2`）：先绕本地 X 轴翻背（$y_{\text{local}} \mapsto -y_{\text{local}}$），再绕原点逆时针旋转 $+\theta$ 并平移：
    $$\mathbf{p}_{\text{board}} = \mathbf{t} + R(+\theta)\cdot(x_{\text{local}},\, -y_{\text{local}})$$
  - 底层层号双向镜像：`1↔2`（Top↔Bottom 铜），`3↔4`（Silk），`5↔6`（Solder Mask），`7↔8`（Paste），`9↔10`（Assembly），`58↔59`（Stiffener）。

---

## 2. 嘉立创 EDA CLI 桥接层（`eda_bridge.py`）

- **版本基线**：CLI 最低兼容 `v4.1.70`，`LCEDA-GatePilot` 已验证核心写回与校验路径基于 `v4.1.126`；检测到低于已验证版本或未知格式版本时拒绝自动写回。
- **核心封装**：
  1. `doctor()`：获取客户端运行状态与版本号；
  2. `discover_help()` / `query_doc()`：运行时调用 `--help` 与 `doc api|external|format`，避免假设失效字段；
  3. `validate_file()` / `validate_project()`：调用 `lceda-pro format validate --file <path>` 并解析进程退出码、JSON `ok` 及逐条诊断；
  4. `SessionContext`：安全管理 `open [--headless]`、`invoke`、`session close/abort`（含进程树清理与超时中止），防止 Electron 残留窗口；
  5. **严格 UTF-8 编码检测**：使用 `subprocess.run(..., capture_output=True)` 并显式以 UTF-8 解析（拒绝在 JSON 阶段静默 `errors="replace"` 破坏结构）。

---

## 3. 5 项确定性扩展 DFM 门禁（`dfm_engine.py`）

- **门禁分级结论**：`PASS` / `CONDITIONAL_PASS` / `BLOCK` / **`INCOMPLETE`**。只要任意关键检查因封装绑定失败、负片内电层无法从静态图形还原、或 `POURED` 疑似过期而输出 `INCOMPLETE`，总状态严禁判为 `PASS`。
- **可配置工艺规则集 (`RuleProfile`)**：默认对齐嘉立创标准 4 层工艺下限（外层信号走线/孔边安全距参考公开工艺文档），并在报告注明阈值来源：
  - **`G1_SILK_OVER_PAD`（丝印压焊盘）**：区分精确丝印线段（按线宽膨胀）与估算文字框（纳入可见 `ATTR(Designator)` 和板级/封装级同面 `STRING`），分别与同面有效阻焊开窗（继承焊盘配置/规则默认值、通孔双面开窗）求交，设 `0.005 mm` 几何相切容差；标注“库自带丝印压盘”vs“板级独立丝印/位号压盘”。
  - **`G2_VIA_TO_MASK`（过孔与阻焊开窗间距）**：解析 `topSolderExpansion` / `bottomSolderExpansion` 与规则继承；区分“开窗过孔↔焊盘阻焊桥宽度”与“盖油过孔铜环↔焊盘开窗间距”，同网过孔紧邻贴片焊盘独立给出吸锡风险提示（高密度 via-in-pad 盘中孔支持显式标注识别）。默认工艺下限阈值 `BLOCK < 0.08 mm`，`CONDITIONAL_PASS < 0.12 mm`。
  - **`G3_RF_KEEPOUT`（净空/禁止区铜皮侵入）**：读取 `REGION(regionType="PROHIBIT")` 的目标 `layerId` 与 `prohibitType`，允许配置文件显式标注 RF 净空与白名单器件/馈线；**实铜仅采用对应 `POUR` 下最新 `POURED`（`mm`）+ `LINE`/`PAD`/`VIA`/`FILL`（绝不把 `POUR` 空框本身当作有铜）**；若检测到内层存在无法静态重建的负片内电层 (`layerType == "PLANE"`) 且无客户端重建导出，输出 `INCOMPLETE`；丝印误入净空仅提示 `INFO/WARN`，真实铜皮侵入标 `BLOCK`。
  - **`G4_NPTH_CLEARANCE`（非金属化孔铜皮净空）**：收集 `PAD(hole!=null 且 plated==false)`（含圆形/旋转长槽）与独立无铜开孔，精确计算孔外轮廓到真实铜实体的最短距离（孔完全落入铜面内部直接判 `0.000 mm` `BLOCK`）；对连接器封装自带固定柱贴近同器件焊盘单独归类提示，不直接卡死整板。默认工艺下限参考嘉立创 NPTH 到铜最小间距 `0.20 mm`（`< 0.20 mm` `BLOCK`，`0.20~0.25 mm` 预警）。
  - **`G5_BOM_LCSC`（BOM 与立创商城料号齐套性）**：综合核验原理图/PCB/装配变体（过滤明确 `DNP` 或白名单结构件/测试点），查重时合并同位号多子部件（如 `U1A/U1B`），校对非豁免贴片器件封装完整与立创料号格式 `^C\d+$`。

---

## 4. 安全闭环增量改版（`autofix.py`）

- **严禁破坏原工程**：所有修改输出至用户指定或临时隔离工作副本，**绝不写入铜层、禁止跨实例改动共享 `FOOTPRINT` 内部图元**。
- **白名单原子修复操作**：
  1. 移动板级作用域内可调整的压盘 `STRING` 或可见 `ATTR(Designator)`（在同一丝印层或查找 `LAYER` 表动态确认存在的 `DOCUMENT(13)` 层迁移，绝不使用硬编码内层号），并在移动前校验新位置在板框内、不越入 `PROHIBIT`、不压其他焊盘与丝印；
  2. 为 `G5` 缺失立创料号的元器件，依据 `--bom-map` 同步向匹配的 `COMPONENT`/`ATTR` 追加合规更新行。
- **精准片段插入与双校验闭环**：
  - 将增量 V3 日志行精确写入**目标逻辑文档所属 `DOCHEAD` 片段的结束边界前**（使用全文件最大 `ticket + 1`，保留原有编码 UTF-8、无 BOM 与 LF 换行）；
  - 双道验证：① 必过 `lceda-pro format validate --file ...` 严格零错；② 条件允许时通过 `eda_bridge` 会话重开工作副本读回验证坐标/属性确已生效；③ 二次运行 `dfm_engine` 并校验除预期丝印/属性外电气、铜与钻孔语义完全等价，输出可审计的 `Regression Diff`。

---

## 5. 多模型并发评审与多厂商基准引擎（`llm_providers.py` / `reviewer.py`）

- **统一标准化结构输出 (`ReviewFindingSchema v1`)**：固定 `category` 枚举、`severity`（`P0/P1/P2/INFO`）、`target`（强制校验目标位号或网络名在 `ProjectSnapshot` 中真实存在，自动标记幻觉项并独立计数）、`evidence`、`recommendation`。
- **多协议适配器与原生结构化优先**：
  - `OpenAICompatAdapter`（支持 `response_format=json_schema/json_object` 及各厂商 DeepSeek / Qwen / GLM / Kimi / Doubao / Hunyuan / Wenxin / MiniMax / 01.AI / OpenAI / OpenRouter / SiliconFlow / Ollama）；
  - `AnthropicAdapter`（Messages API）& `GeminiAdapter`（`generateContent` + `responseSchema`）；
  - `LocalCliAdapter`（调用本机 `codex` / `devin`，强制在**只包含当前 `dossier` 的隔离临时目录**中只读执行，防止读写仓库标准答案造成数据污染）。
- **异常处理与仲裁**：区分 `TIMEOUT`、`RATE_LIMIT`、`AUTH_ERROR`、`PARSE_ERROR`、`SCHEMA_ERROR`、`ASSERTION_FAIL`；单厂商失败时自动保留有效模型继续按 `(category, normalized_target)` 聚类仲裁，分别统计**配置厂商数、有效返回数与共识支持度**，将严重度差异作为分歧保留。
- **官方可复现基准规范 (`gatepilot bench`)**：
  - 同批次锁死代码 Git SHA、CLI 版本、`RuleProfile`、`.eprj3` 树哈希、确定性字数/结构截断的唯一 `dossier` 字节哈希；
  - 输出分层归档：`benchmarks/runs/<run_id>/<vendor_id>/<case_id>/attempt_01/`，严格记录请求模型名、API 实际返回模型 ID、耗时、原始响应、解析模式 `parse_mode` 及预期断言匹配结果；**超时与错误计入分母，不跳过失败粉饰通过率**。

---

## 6. 软硬协同交接生成器（`handoff.py`）

- **物理连接仲裁源**：以定版 PCB 的 `PAD_NET` 为最终物理连接真值，结合原理图符号端 `PIN`/`WIRE`/`NETLABEL` 做交叉核对；两者出现冲突时停止为冲突引脚生成错误宏并高亮差异清单。
- **MCU 物理引脚映射与阻容链路识别**：
  - 通过器件 MPN / 立创 `C` 编号或内置常见芯片/模组映射库建立 `padNum -> gpioName / strapping / adcChannel / specialRoles`（避免将 ESP32/STM32 模组焊盘序号误当成 GPIO 编号）；未入库芯片保守输出网络映射而不猜 Strapping 结论。
  - 将无源二端电阻建模为连接两网络的器件边（忽略 `DNP` 器件；识别 `0R`/磁珠/跳线等直连语义），根据完整连接条件分别识别**上下拉、串联限流、分压网络（需明确上臂电源+下臂地及两电阻阻值）**。
- **可编译头文件与分步焊接表**：
  - 自动清洗非法 C 标识符并去重，头文件顶部写入源工程哈希与最新 `ticket` 防漂移；支持 `esp-idf`、`stm32-hal`、`arduino` 三套模板（含 `-fsyntax-only` 桩编译验证测试）。
  - 焊接指南按贴装物理面与上电链分 5 阶段排序，全部阻值、电压阈值区分“由网表/分压确定的计算值”与“工程参考预期区间（带测点与前置条件）”。

---

## 7. 许愿式全链路扩展架构（S0–S8 / M6）

M6 在第 1–6 节的门禁内核（S4）前后各扩展一段：S0–S3 把一句话需求变成可打开的 `.eprj3` 起步工程，S5–S8 把定版工程变成采购包、外壳、固件与装配指南。所有新模块沿用相同的工程护栏：输出目录不得与源工程/模板重叠，非空目录须带 `.gatepilot_out` 标记（`GATEPILOT_MARKER`）或显式 `--force-overwrite`。

```text
wish.py ──(design_spec.json)──▶ scaffold.py ──(.eprj3)──▶ [用户 EDA 完善] ──▶ S4 内核 (第 1–5 节)
   │                                                                           │
   └── project_journey.json ◀── update_journey_stage() ── bom_pack.py / enclosure.py / handoff.py
```

### 7.1 `wish.py` + `wish_catalog.json`：需求规格与 S0–S8 状态机契约

- **器件与方案库**：`src/lceda_gatepilot/data/wish_catalog.json` 经 `importlib.resources` 读取（失败时回退到源码相对路径），包含：
  - `architecture_templates`：`economy` / `balanced` / `compact` 三套方案，字段 `title`、`tagline`、`target_audience`、`scaffold_template`（`usb_ldo` 或 `esp32_carrier`）、`board_layers`、`estimated_bom_cny`、`hand_solder_difficulty`、`power_architecture`、`pros`、`cons`、`default_parts`；
  - `parts`：以 `part_key` 索引的精选器件（`category`、`name`、`supplier_part`、`footprint`、`solder_mode`、`unit_price_cny`、`verified_in_repo`、`beginner_note`）。
- **参数合并优先级**：`_infer_spec_from_prompt()` 关键词/正则推断（供电、无线、交互、焊接能力、`WxH` 尺寸、`M2/M3` 孔、预算） < `--spec-json` 文件 < CLI 显式参数；合并结果按 `ALLOWED_POWER_MODES` / `ALLOWED_WIRELESS_MODES` / `ALLOWED_SKILL_LEVELS` / `ALLOWED_HOLE_TYPES` / `ALLOWED_OPTIONS` 白名单校验。
- **推荐方案启发式**：`skill_level == smt` 或（尺寸 ≤ `45 x 65 mm` 且预算 ≥ `75`）→ `compact`；无无线、无屏幕/语音且预算 ≤ `60` → `economy`；其余 → `balanced`。未指定 `--select` 时以推荐方案预填 `selected_option`。
- **器件预选**：取选定方案 `default_parts`，再按交互/供电追加 `AUDIO_MIC_AMP_PACK`（`voice`）、`DISPLAY_LCD_HDR`（`screen`）、`CONN_BAT_2P`（`battery` / `dual`）；`solder_mode` 映射为 `EASY_HAND` / `MODERATE_HAND` / `RECOMMEND_SMT` 三档白话建议。
- **待澄清问题**：供电、无线、交互、焊接能力、尺寸 5 个维度中，既未从原话推断、也未显式给出的项写入 `pending_questions`，并渲染到 `architecture_options.md`。
- **状态机契约**（`schema_version = "1.0"`）：
  - `STAGES_DEFINITION` 固定 9 个阶段 `S0`–`S8`；`JourneyStage` 字段为 `stage_id`、`title`、`description`、`status`（`pending` | `awaiting_confirmation` | `completed` | `skipped`）、`updated_at`、`artifacts`、`summary`；
  - `run_wish()` 创建 `project_journey.json`，S0–S2 置 `completed`，S3–S8 置 `pending`；
  - `update_journey_stage(journey_path, stage_id, status, artifacts, summary)` 只更新指定阶段，`artifacts` 去重追加，文件不存在时返回 `None` 且不报错，使下游命令在非许愿工作区中也能独立运行。
- **下游自动回写约定**：

| 模块 | 阶段 | journey 定位方式 |
| :--- | :---: | :--- |
| `scaffold.py` | S3 | `--spec` 所在目录 |
| `bom_pack.py` | S5 | `--out-dir` 的父目录（函数级可传 `journey_path`） |
| `enclosure.py` | S6 | `--out-dir` 的父目录（函数级可传 `journey_path`） |
| `handoff.py` | S7 + S8 | `--out-dir` 的父目录（函数级可传 `journey_path`） |

S4 由人工布线与门禁结论决定，不做自动回写；命令写入的 `completed` 仅代表产物已生成，人机闸门由上层 Agent 技能（`skills/lceda-wish-to-hardware/SKILL.md`）把关。

### 7.2 `scaffold.py`：参数化 `.eprj3` 起步工程

- **基座模板**：`TEMPLATE_CASE_MAP = {"usb_ldo": "case01_typec_ldo_power", "esp32_carrier": "case03_s31_voice_carrier_4layer"}`，依次在仓库 `cases/`、包内 `data/templates/`、当前目录 `cases/` 中查找；输出目录与模板目录互相包含时直接拒绝。
- **暂存区生成**：在 `tempfile.TemporaryDirectory` 中复制 `.eprj3` 元数据（改写 `name` / `content` / `updated_at`）及 `sch/`、`pcb/`、`panel/`。
- **安全尺寸**：以模板现有焊盘、走线端点、过孔坐标的最大值 `+ 1 mm` 作为最小安全板框；用户目标尺寸更小时自动外扩并写入 `warnings`，避免板框切到铜。
- **板框 `POLY` 参数化重写**：在最后一个未删除的 `PCB` 逻辑作用域中定位 `POLY(layerId == 11)`，用 `_build_rounded_rect_poly_path_mil()` 生成圆角矩形（默认 `r = 2 mm`，上限为宽/高的 25%，每角 8 段），按 `MM_TO_MIL = 1 / 0.0254` 转换为 **`mil`**，路径格式为 V3 闭合折线 `[x0, y0, "L", x1, y1, …, x0, y0]`；以**同一记录 ID、全文件最大 `ticket + 1`** 经 `_build_v3_line()` 生成增量行，交由 `_apply_insertions_per_scope()` 写入该 `DOCHEAD` 作用域末尾（与第 4 节 autofix 共用写回通道）。
- **防破铜 NPTH `PAD`**：`HOLE_SPECS_MM` 定义 `m2 = 2.2 mm`、`m3 = 3.2 mm` 钻孔；四角距板边 `3.5 mm` 布点，`_point_copper_clearance_mm()` 计算孔边到模板焊盘多边形、走线（含半线宽）、过孔、已有孔及 `POURED` 填充区（落入铜区外环且不在挖空内洞中直接判负）的最小距离，**`< 0.35 mm` 的角位跳过并告警**。写入的 `PAD` 为 `layerId = 12`、`plated = false`、`hole.holeType = "ROUND"`（宽高为 `mil`）、空 `netName`，记录 ID 由 `sha1("<工程名>:npth:<角位>")` 截取 16 位确定性生成。
- **双重闭环校验**：写回后重新 `parse_eprj3_project()`，出现 `parse_errors` 即中止；随后 `EdaBridge.validate_project()` 调用 **`lceda-pro format validate`**，任一文件失败即抛出异常、**不发布任何产物**（`--skip-cli-validate` 仅供调试）。
- **原子发布**：全部通过后才写入 `out_dir/project/`、`blueprint/pin_plan.json`（电源树 + 引脚分配，`esp32_carrier` 引用 `mcu_pinmaps.json` 中 `ESP32-S31-Zero` 档案）、`blueprint/schematic_blueprint.md` 与 `scaffold_manifest.json`（含实测尺寸、孔位放置报告、校验结果与工程树 SHA-256）。示例 `examples/wish_demo/stage_s3` 为 `54 x 82 mm`、4 角 M2 孔全部放置、`validation_errors = 0`。

### 7.3 `bom_pack.py`：立创采购包与打样参数卡

- **BOM 聚合**：剔除 `dnp` / `exclude_from_bom` 器件后，按 `(supplier_part, manufacturer_part 或 device_name, value, footprint)` 聚合；料号为空或 `TBD` / `NONE` / `N/A` 时标记 `MISSING` 并计入 `missing_lcsc_count`。
- **焊接难度分级** `classify_solder_difficulty()`（按封装/位号关键字，自上而下首个命中生效）：
  - `RECOMMEND_SMT`：`0201`、`0402`、`QFN`、`DFN`、`BGA`、`WLCSP`、`LQFP`、`TSSOP`、`FPC`、`TYPE-C`、`USB-C`、`MSK-`；
  - `MODERATE_HAND`：`0603`、`SOT-23`、`SOD-123`、`SOD-323`、`SOIC`、`SOP-`；
  - `EASY_HAND`：`HDR-TH`、`CONN-TH`、`SW-TH`、`0805`、`1206`、`DIP`、`TO-220` 或位号以 `J` / `H` 开头；其余默认 `MODERATE_HAND`。
- **防弹飞备件算法** `_compute_spare_qty()`（`base_qty = 单板用量 × --boards`）：
  - `beginner`：阻容感（`R` / `C` / `L`）或 `0402`–`1206` 小封装 → `max(5, ⌈0.5 × base_qty⌉)`；`SOT-` / `SOD-` / `LED` / `MSK-` 或 `D` / `Q` / `SW` 位号 → `max(2, ⌈0.3 × base_qty⌉)`；其余 `0`；
  - `standard`：仅 `MODERATE_HAND` 的阻容行 `+1`。
- **非电子件识别**：按位号/描述关键字识别电池、显示模组、音频模组、主控核心板，并依据 `NPTH_PAD` 平均孔径（`≥ 2.8 mm` → M3，否则 M2）推荐外壳紧固螺丝，数量 `max(4, 孔数 × 套数 × 2)`。
- **层数/尺寸提取** `_analyze_pcb_order()`：尺寸取 `board_bbox_mm` 宽高并判断是否 `≤ 100 x 100 mm`；层数统计 `LAYER` 表中 `use == true` 且 ID 为 `1`、`2` 或 `15–46` 的铜层，`≥ 3` 判为 4 层，否则 2 层；同时扫描最小线宽、最小过孔内径/外径（内径 `< 0.30 mm` 时提示加价风险），并按层数给出表面处理与过孔盖油建议。
- **产物**：`lcsc_bom.csv`（UTF-8-SIG，便于 Excel 打开与立创 BOM 上传）、`shopping_list.md`、`pcb_order_card.md`、`bom_pack_manifest.json`。

### 7.4 `enclosure.py`：真实板框驱动的 OpenSCAD 外壳

- **板框多边形平移归一化** `_normalize_outline()`：读取 `ProjectSnapshot.board_outline_mm`（不足 3 点时退化为 `board_bbox_mm` 矩形），整体平移 `(-min_x, -min_y)` 使包围盒左下角落在原点，保留 3 位小数，剔除间距 `≤ 1e-3 mm` 的相邻重复点及首尾重复闭合点，少于 3 个顶点则拒绝生成；所有孔位与器件坐标使用同一平移量。
- **孔分类** `_classify_holes()`：遍历 `snap.holes`，若 `5.0 mm` 内存在非 DNP 的麦克风器件（位号/器件名含 `MIC` 或 `麦克风`）则判为 **`ACOUSTIC_PORT`**，在上盖生成直径 `+0.4 mm` 的拾音孔；否则判为 **`MOUNTING_HOLE`**，在底壳生成同心螺丝柱（外径 `max(孔径 + 3.0, 5.4) mm`，高度 = 底部净空）并扣除导孔（`max(1.6, 孔径 − 0.5) mm`）。
- **边缘开窗几何** `_detect_edge_and_top_features()`：对 USB/Type-C、侧按轻触开关（`SW` / `K` / `KEY` 且封装含 `MSK-` / `SIDE` / `TACT` / `SMD` 等）与其他 `J` 接插件，计算到 `LEFT` / `RIGHT` / `BOTTOM_EDGE` / `TOP_EDGE` 四边的距离，最近边 `≤ 4.5 mm` 才开窗；开窗尺寸分别为 `10.5 x 4.8`、`7.6 x 4.4`、`10.0 x 6.8 mm`，底面器件 Z 向下移 `4.0 mm`，切割深度 = `wall + clearance + 4 mm`。拨动开关（`SS-12D` / `拨动` / `SLIDE`）额外生成 `9.8 x 5.0 mm` 顶盖 `SWITCH_SLOT`。
- **壳体构造**：外轮廓 `offset(r = clearance + wall)`、内腔 `offset(r = clearance)` 均作用于真实板框多边形，并含 PCB 内撑台阶、上下盖止口与 `part` 切换（`both` / `print_layout` / `bottom` / `top` / `pcb_preview`）及三个开孔开关参数；外尺寸 = PCB 尺寸 `+ 2 × (clearance + wall)`，总高 = `1.8 + bottom + pcb_t + top + 1.8 mm`（示例 `case03`：`48 x 75 mm` 板 → `52.50 x 79.50 x 20.20 mm`）。

### 7.5 `handoff.py` 扩展：上电自检固件与万用表排错决策树

- **开关**：`generate_handoff(include_bringup_kit=True)`，CLI `--no-bringup-kit` 置为 `False` 时只输出 `board_pins.h`、`soldering_checklist.md` 与 manifest。
- **自检固件** `_render_bringup_selftest()`：复用 `board_pins.h` 宏（`#include "board_pins.h"`，文件头写入工程 SHA-256 与 MCU 位号），把引脚条目分为 ADC（存在分压信息或网络/默认功能含 `ADC`）、按键（网络含 `KEY` / `BTN` / `SW` 或连接 `SW` / `K` 器件）、LED（`LED` / `RGB` / `WS2812`）与其他（前 8 个以注释列出待联调）：
  - `esp-idf` → `bringup_selftest.c`：按键配置上拉输入并打印电平，ADC 打印实板分压还原倍率常量，LED 拉高点亮，入口 `gatepilot_bringup_selftest_run()`；
  - `arduino` → `bringup_selftest.ino`：`setup()` / `loop()` 以 `115200` 串口循环打印按键电平；
  - `stm32-hal` → `bringup_selftest.c`：打印引脚清单与分压倍率。
- **排错指南** `_render_troubleshooting_guide()` → `troubleshooting_guide.md`：
  1. 对 `_is_power_rail()` 识别出的电源轨生成“断电通断/二极管档防短路 + 实测电压记录”表，`_guess_expected_rail_voltage()` 将 `5V` / `VBUS` / `USB` 映射为 `4.75–5.25 V`，`VBAT` / `VSYS` / `BATT` 为 `3.50–4.25 V`，`3V3` / `3V0` 为 `2.95–3.38 V`，其余标注“按原理图设计值实测核对”（均为工程参考区间）；
  2. 对识别出的分压网络给出网表确定的理论倍率与上下臂位号；
  3. 五分支故障决策树：A 上电发烫/冒烟 → B 稳压轨无输出 → C 不认串口/烧录失败 → D 外设无响应 → E 外壳合不拢（核对 `enclosure.scad` 中 `pcb_t`）；
  4. 整机总装验收清单。
- **状态回写**：生成后将 S7（头文件/自检）与 S8（焊接表/排错指南）一并标记为 `completed`。

---

## 8. M7 扩展：官方 CLI 深度集成与导出后独立校验闭环

吸收 `easyeda/easyeda-cli-skill` 与 `daishuge/pcb-skill` 的实证工程规范，在不引入任何第三方运行时依赖的前提下补齐制造包独立校验与网表断言：

### 8.1 `eda_bridge.py` 增强（对齐 `v4.1.126` 实测 CLI）
- **多渠道探测** `EdaBridge.detect_installations()`：扫描环境变量（`LCEDA_PRO_PATH` / `EASYEDA_PRO_PATH`）、`PATH`、跨平台默认安装目录（Windows/macOS/Linux）与 Windows 注册表 Uninstall 项；明确区分四级版本门槛：`>=4.1.70` CLI、`>=4.1.83` Source API、`>=4.1.106` `waitForPersistReady`、`>=4.1.118` `waitForAllDocsConsistent`。检测到国内版（`lceda-pro`）与国际版（`easyeda-pro`）并存时置 `ambiguous=True`、`ready_for_write=False` 并严格警告禁止跨版本混用。
- **CLI 参数对齐、增量 JSON 解析与渐进查询**：`run_raw()` 跳过前置非 JSON 日志并取顶层最终 envelope；`query_doc()` 禁止裸跑完整命名空间（除非 `allow_full=True`），支持 `--method-name` 渐进下钻；`SessionContext.invoke()` 在脚本长度 `> 4000` 字符时自动落盘临时 `.js` 走 `--code-file`，当 CLI 返回 `ok=False` 时强制抛 `EdaBridgeError` 防静默吞错。
- **增强型 `gatepilot doctor`**：复用单次探测结果，同步输出 `detection`、`ready_for_write`、`mode`（`mode query`）及已连接时的 `sessions`（`session list`），客户端缺失或低于 `4.1.70` 返回退出码 `3`。

### 8.2 `gerber_verify.py` & `jlc_rules.py`：独立制造包校验（`gatepilot verify-gerber`）
- **ZIP/目录安全与图层齐全性**：跳过 `__MACOSX`/`._`/非制造辅助文本，防 ZIP 炸弹与路径穿越，重复关键层（`GTL`/`GBL`/`GTS`/`GBS`/`GKO`）或空铜层直接判 `BLOCK`。
- **Excellon 钻孔子集去重与坐标解析**：`parse_excellon_text()` 兼容 `METRIC`/`INCH`、`LZ`（右侧补零）/ `TZ`（左侧补零）、`M95`/`T..C` 与显式小数点坐标，`G85` 槽孔按 1 个特征计数（无向端点核对），遇 `G91`/未定义刀具/铣削模式/`%FS` 超出范围按 `INCOMPLETE` 阻断；`build_drill_census()` 基于空间网格执行严格 `1-to-1` 匹配并区分 `equal_file_pairs` 与 `subset_proofs`（如 `Via ⊂ PTH`）。
- **偏心孔位与跨工程对齐**：`PadInfo` 新增 `hole_x_mm` / `hole_y_mm`（按 V3 `padOffsetX`/`padOffsetY` 刚体变换），结合板框原点偏移量执行 `.eprj3` ↔ Gerber 镀孔坐标对齐核验（`RECONCILE_DRILL_COORDS`）。
- **Ucamco §6.5 板框与免费券政策集中化 (`jlc_rules.py`)**：`parse_gerber_outline()` 输出中心线公称尺寸（`nominal_width_mm`/`nominal_height_mm`）、外扩墨迹尺寸（`ink_outer_width_mm`/`ink_outer_height_mm`）、多子路径 `D02` 闭合检测与 `G02`/`G03` 圆弧极值；免费打样规则统一收口到 `jlc_rules.py`（政策快照 `JLC-CN-2026-12`，`fact_grade = ESTIMATE`）。
- **BOM/CPL 与诚实盲区**：严格解码 `utf-16`/`utf-8-sig`/`gb18030`（拒静默替换乱码），支持 `R1-R4` 范围展开，输出结构化 `fact_grades` 与 `blind_spots`。

### 8.3 `netlist_assert.py`、对抗审图与 `JourneyStage` 人类闸门增强
- `run_netlist_assertions()`：严格校验断言 JSON 模式；按精准/大小写不敏感网络名优先匹配后再做 `REF.PIN` 拆分（兼容 `3.3V` 等含点网络名，支持 `net:`/`pad:` 前缀）；`must_not_connect` 遇未解析/空/自比对网络直接失败不放行，检查多焊盘网络冲突与重复位号；`reconcile_sch_pcb()` 合并多子单元元件并同步核对 `supplier_part`/`manufacturer_part`/`value`/`dnp`；空断言或解析报错/冲突时按 `INCOMPLETE` 拦截。
- `reviewer.py`：用 `<<<UNTRUSTED_HARDWARE_DOSSIER_BEGIN>>>` 隔离卷宗防提示词注入；非法 `verdict`/`severity` 记 `SCHEMA_ERROR`；`PASS` + 实证 `P0` 自动降级 `BLOCK`；多模型并发时若退化为单有效模型则禁止给出无保留 `PASS`，全幻觉响应无法单边 `BLOCK`；`arbitrate_findings()` 保留每家在 `(category, target)` 上的最高严重度并保留完整 `.PIN`/含点网名；`run_vendor_benchmark()` 强制 `--attempts >= 1`、非空 `expected.json` 与仓库级 `git_commit`/`git_dirty`。
- `wish.py` & `cli.py`：`JourneyStage` 新增向后兼容字段 `approval_status`（`not_required | pending_confirmation | approved`）与 `source_sha256`，并通过 `gatepilot journey status|confirm` 显式追踪人类拍板。
