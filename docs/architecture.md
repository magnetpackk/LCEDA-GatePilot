# LCEDA-GatePilot 详细架构设计

> 本文档作为 **LCEDA-GatePilot** 阶段 1 架构设计基线，用于工程实现约束与多模型独立架构评审。

---

## 1. 模块边界与数据契约

### 1.1 `eda_bridge.py`：嘉立创 EDA CLI 运行时桥接层
- **可执行文件探测顺序**：`LCEDA_PRO_PATH` 环境变量 → `shutil.which("lceda-pro")` / `shutil.which("easyeda-pro")` → Windows 常见安装路径（`D:\Program Files\lceda-pro\lceda-pro.exe`、`C:\Program Files\lceda-pro\lceda-pro.exe` 等）。
- **核心能力封装**：
  1. `doctor()`：探测本地桌面端桥接服务与客户端版本；
  2. `discover_commands()` / `query_doc(namespace, query)`：运行时执行 `lceda-pro --help` 与 `doc api|external|format`，避免静态硬编码随客户端升级失效的 API；
  3. `validate_file(path)` / `validate_project(dir)`：批量对工程内 `.esch2`、`.epcb2`、`.epan2` 调用 `lceda-pro format validate`，解析结构化返回与逐行提示；
  4. `SessionContext`（`open [--headless]` + `invoke` + `session close/abort`）：严格采用上下文管理器管理打开的会话 ID，异常退出路径保证 `finally` 清理，避免孤儿窗口堆积。
- **平台兼容护栏**：在 Windows 上统一通过 `subprocess.run(..., capture_output=True, encoding="utf-8", errors="replace")` 捕获输出（规避 PowerShell 重定向丢失 `lceda-pro` 标准输出的问题），并统一校验 JSON envelope 顶层 `ok` 字段。

---

### 1.2 `eprj3_parser.py`：`.eprj3` V3 日志格式最终一致性解析器
依据 `lceda-pro`（v4.1.126）随包发布的 V3 格式规范与真实工程样本：
1. **多 `DOCHEAD` 分块隔离**：
   - 每个 `.esch2` / `.epcb2` 文件可能内嵌多个文档块（例如 1 个 `BOARD` / `SCH_PAGE` 主文档 + 数十个嵌入式 `FOOTPRINT` / `SYMBOL` 子文档），均以 `DOCHEAD` 记录为边界。
   - **关键约束**：不同子文档内部可能存在相同默认 ID（如各自独立的 `LAYER`、`CANVAS`、`META`、`PAD`、`POLY`）。解析器必须以**每个 `DOCHEAD` 块**为独立作用域（Scope）维护 `(type, id) -> latest_record` 表！
2. **最终一致性合并与单位换算**：
   - 每行格式：`{outer_meta}||{inner_json}|`（外层含 `type`、`id`、`ticket`）。
   - 同作用域内同一 `(type, id)` 仅保留 `ticket` 最大的有效记录；若最新有效记录内层为 `""`（删除标记），或存在 `DELETE_DOC`，则从当前活跃快照剔除。
   - **单位规范**：PCB 文档 (`PCB`, `FOOTPRINT`) 默认坐标/尺寸单位为 **`mil`**（`1 mil = 0.0254 mm`），原理图文档 (`SCH_PAGE`, `SYMBOL`) 默认 **`10 mil`**（`0.254 mm`）。`ProjectSnapshot` 对外统一归一化为 **`mm`**，同时保留原始单位数值供精准写回。
3. **PCB 器件与嵌入式封装的 2D 刚体坐标变换**：
   - PCB 主文档中的 `COMPONENT` 记录器件放置原点 `(cx, cy)`、旋转角 `rotation`（角度制，逆时针为正）、放置层 `layerId`（底层通常对应底层镜像或 `FOOTPRINT` 内 `pad`/`silk` 经底层对称翻转，需依据 `FOOTPRINT` 本地层 ID 与 `COMPONENT` 的顶/底层属性做精确验证：例如底层组件顶层焊盘映射到底层，底层丝印对应到 Bottom Silkscreen，X 轴按芯片中心镜像）。
   - 解析器需对焊盘 `PAD`、焊盘阻焊扩展 `topSolderExpansion/bottomSolderExpansion`、封装级丝印 `STRING`/`LINE`/`POLY`、封装内机械孔 `HOLE` 执行完整 2D 变换（先本地镜像（若底层放置），再绕 `(0,0)` 逆时针旋转 `rotation`，再平移至 `(cx, cy)`），与 `PAD_NET` 联合构建完整焊盘实体模型。

---

### 1.3 `dfm_engine.py`：5 项确定性扩展 DFM 门禁与裁决模型
所有几何判定均通过精确数学几何计算，不委托 LLM 估算坐标：
- **`G1_SILK_OVER_PAD`（丝印压焊盘检测）**：
  - 将丝印线段（按 `strokeWidth` 膨胀为胶囊体）与字符矩形估算框，分别与**同面**（Top Silk ↔ Top Solder Mask Opening；Bottom Silk ↔ Bottom Solder Mask Opening）所有裸露焊盘阻焊开窗（焊盘外廓 + 阻焊膨胀，默认单边 `+2 mil` / `+0.0508 mm` 若未显式指定）求交。
  - 若存在真实几何交集（或光栅化像素重叠 `> 0`），记录精确压盘位置 `(x_mm, y_mm)`、图元 ID、重叠估算面积/长度与归属器件位号。
- **`G2_VIA_TO_MASK`（过孔到阻焊开窗间距）**：
  - 区分盖油过孔（`solderExpansion == null` 或 `<= 0`）与开窗过孔；计算所有过孔（以铜环/孔外径计）与临近异网裸露焊盘阻焊开窗边界的最短欧氏距离。默认门禁阈值 `min_clearance >= 0.12 mm`（`BLOCK` `< 0.08 mm`；`CONDITIONAL_PASS` `0.08~0.12 mm`）。
- **`G3_RF_KEEPOUT`（RF 净空区全层铜皮/丝印侵入）**：
  - 自动提取 `REGION` 中 `regionType == "PROHIBIT"` 的净空区域（支持矩形 `"R"` 与多边形路径 `"L"`/`"ARC"`，亦可由项目配置文件补充区域）；扫描全部信号/内电铜层 `LINE`、`POUR`、`POURED`、`PAD`、`VIA` 及两面丝印与禁止区求交，任意非允许网络/图元侵入即触发 `BLOCK`。
- **`G4_NPTH_CLEARANCE`（非金属化孔铜皮净空）**：
  - 收集所有非金属化孔（`HOLE` 图元及 `plated=false` 无电镀 `PAD`），计算孔边界到全部铜层实体（`PAD`/`VIA`/`LINE`/`POUR`）的最短距离。默认门禁阈值 `>= 0.25 mm`（`< 0.15 mm` 直接 `BLOCK`，`0.15~0.25 mm` `CONDITIONAL_PASS`）。
- **`G5_BOM_LCSC`（BOM 与立创商城 `C` 料号齐套性）**：
  - 核查所有非 `DNP` 贴装器件的 `Designator` 非空且无重复、`Footprint` 非空、关键贴片阻容/半导体具有效立创商城料号（匹配 `^C\d{4,}$`）；对模块/排母/裸线焊盘等允许在规则白名单或 `Exclude from BOM` / `Assembly Notes` 显式豁免后给出说明级提示而非误杀。

---

### 1.4 `autofix.py`：合规增量写回与回归验收
- **绝不直接破坏/覆盖原有文件**：所有修改先复制生成独立工作副本目录 `--out-dir`，仅通过**追加新 V3 日志记录行**（保持精确 `||` 分隔格式与尾随 `|`，赋予 `max_ticket + 1`）或更新删除标记来修改可安全自动修复的项：
  1. **丝印压焊盘/侵入净空自动修复**：
     - 对侵入 `PROHIBIT` 区的孤立丝印文字或线段，或与焊盘严重碰撞的丝印位号 `STRING`：支持（a）向安全方向微调移位（在搜索半径内寻找与所有同面阻焊开窗及同面器件间距安全的锚点），或（b）安全隐藏/迁移至机械装配层（Layer `15`/`Document`），保留追溯元信息。
  2. **BOM 属性缺失自动补全**：
     - 读取用户传入或规则匹配的标准 `--bom-map` JSON/CSV，给缺失 `Supplier Part` / `Manufacturer Part` 的 `COMPONENT` 作用域内对应 `ATTR` 追加更新 `ticket`。
- **双道安全门禁**：写回后强制对修改文件执行 **`lceda-pro format validate`**；只有 `format validate` 零报错才允许进入二次 `dfm_engine.check()`，最后输出结构化 **Regression Diff（`BLOCK -> PASS`、前后各门禁量化对比表）**。

---

### 1.5 `llm_providers.py` & `reviewer.py`：多模型并发评审与多厂商评测引擎
- **精简卷宗输入 (`HardwareDossier`)**：提取精简器件清单、电源网络拓扑、主控引脚连接表、DFM 门禁命中项与关键坐标摘要（控制单次输入 token 在 `4k~12k`，适配各类长短上下文及免费/低成本模型）。
- **多协议适配器矩阵**：
  1. `OpenAICompatAdapter`（单一标准客户端配置即可支持 DeepSeek / 通义千问 / 智谱 GLM / Kimi / 豆包 / 混元 / 文心 / MiniMax / 零一万物 / SiliconFlow / OpenRouter / OpenAI / Ollama）；
  2. `AnthropicAdapter` & `GeminiAdapter`；
  3. `LocalCliAdapter`（支持调用本机 `codex` / `devin` 作为独立离线审图模型或评审执行器）。
- **强容错与异常处理**：单模型超时、限流、HTTP 异常或非标准 JSON 返回时，**提取容错解析 + 标记 `status=FAILED/TIMEOUT` 并自动降级保留其余有效模型继续完成仲裁**，绝不整条流水线崩溃。
- **共识与分歧仲裁**：按 `(category, target_net_or_component, severity)` 聚类不同模型意见，输出共识确认（多人提及）与分歧争议清单。
- **官方多厂商评测归档协议 (`gatepilot bench`)**：严格保证 **同一工具软件版本 (`__version__`) + 同一组测试 `.eprj3` 案例 + 相同 Dossier 提示词** 依次或并发跑通多个厂商模型，每厂商在 `benchmarks/runs/<vendor_id>/` 生成包含 `run_manifest.json`（模型名、精确版本字符串、命令行、输入哈希、耗时、退出码）、原始输出及结构化断言结果的完整证据，并自动聚合生成 `benchmarks/multi_vendor_report.md`。

---

### 1.6 `handoff.py`：零漂移 MCU 引脚头文件与分步焊接指南生成
- **MCU 自动识别与网表追踪**：从 `COMPONENT` 引脚与 `NET` 映射识别 MCU，沿无源上/下拉、限流/分压电阻追踪真实外设负载，自动识别并高亮 ESP32/STM32 启动 Strapping 引脚、默认 UART 复用引脚、ADC 通道及有效高低电平。
- **多框架 `.h` 输出**：提供 `esp-idf`、`stm32-hal`、`arduino` 头部模板，全部宏名与注释直接来源于 `.eprj3` 实时网表，彻底消除手写偏移。
- **分步焊接与分级上电表**：按 **① 底层 SMD 与 IC → ② 顶层电源链与无源阻容（含冷态阻抗及空载电压预期阈值）→ ③ 主控芯片与 USB 枚举测试 → ④ 外设与传感器连接 → ⑤ 电池保护与整机联合验证** 五阶段分组输出全部位号、封装、极性提示、贴片/插件坐标 `(x, y)` mm 与 `LCSC C` 料号。
