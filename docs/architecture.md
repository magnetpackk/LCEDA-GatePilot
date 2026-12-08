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
