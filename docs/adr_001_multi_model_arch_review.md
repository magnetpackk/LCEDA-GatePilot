# ADR-001：阶段 1 多模型独立架构评审与基线修正决议

- **日期**：2026-12-08
- **参与模型**：Codex (`gpt-6.2-sol`, `xhigh`)、Devin (`claude-opus-5-5-high`)、Antigravity（`lceda-pro v4.1.126` 一手实证仲裁）
- **基线提交**：`349ba89` (`docs/architecture.md`, `README.md`)
- **评审结论**：两模型均给出 **BLOCK**，合计识别出核心 V3 格式假设未验证、误报/漏报状态缺失、写回作用域与层号风险等 P0/P1 问题。

---

## 1. 一手 CLI 与真实 `.epcb2` 核实结论（仲裁依据）

在修正架构前，我们在本机安装了嘉立创 EDA 专业版 `v4.1.126` (`lceda-pro.exe`)，并通过 `lceda-pro doc format` 与真实 4 层工程 `pcb1.epcb2`（57 个 `DOCHEAD` 块）完成了只读探针核实：

1. **V3 层编号权威表 (`lceda-pro doc format --class-name ELayerCode`)**：
   - `1 = Top`, `2 = Bottom`, `3 = TopSilk`, `4 = BottomSilk`, `5 = TopSolder`, `6 = BottomSolder`, `7 = TopPaste`, `8 = BottomPaste`, `9 = TopAssembly`, `10 = BottomAssembly`, `11 = Outline`, `12 = Multi`, **`13 = Document`**, `14 = Mechanical`, **`15..46 = Inner1..Inner32`**, `47 = Hole`。
   - **裁决**：原架构将图元移至 `Layer 15` 的写法属致命 P0 错误（`15` 是第一内电/内层铜），立即移除该方案，改用从 `LAYER` 表动态识别 `DOCUMENT (13)` 或安全移动同面丝印坐标。
2. **`COMPONENT` ↔ `FOOTPRINT` ↔ `PAD_NET` 绑定与坐标单位实证**：
   - 绑定路径：`PCB` 作用域内存在独立 `ATTR` 记录（`parentId == component.id`, `key == "Footprint"`）指向封装 `DOCHEAD.header.uuid`；位号显示对象为 `ATTR`（`key == "Designator"`, `layerId == 3/4`），而不只是独立 `STRING`。
   - `PAD_NET` 的 `id` 为序列化 JSON 数组字符串：`["PAD_NET", "<compId>", "<padNum>", "<fpPadId>"]`。
   - 单位陷阱实证：即便嵌入式 `FOOTPRINT` 的 `CANVAS.unit` 显示 `"mm"`（仅作界面网格显示单位），`PAD.centerX/centerY`、`LINE` 线坐标、`STRING.x/y` 数值仍以 **`mil`** 存储（`1 mil = 0.0254 mm`）；**唯一例外是 `POURED.pourFill[].path` 实际存储单位为 `mm`**（已通过对板框坐标比对核实）。
   - 顶/底层刚体变换实证（基于顶层 `U1@90°` 与底层 `U3@90°`、`J_LCD@180°` 实测走线端点对比，误差 `0.001 mm`）：
     - PCB 坐标系 Y 轴向上，`angle` 逆时针为正；
     - 顶层 (`layerId == 1`)：`p_board = t + R(+angle) * (lx, ly)`；
     - 底层 (`layerId == 2`)：`p_board = t + R(+angle) * (lx, -ly)`，且封装层号执行镜像映射（`1↔2, 3↔4, 5↔6, 7↔8, 9↔10, 58↔59`）。
3. **`POUR` / `POURED` / `NPTH` 实证**：
   - `POUR` 为铺铜外轮廓（`mil`），`POURED` 为通过 `["POURED", "<pourId>"]` 关联的实际填充区域（`mm`）。两者必须分离并检查 `ticket` 新鲜度。
   - 非金属化孔存在两种来源：PCB/封装内 `PAD` 满足 `hole != null` 且 `plated == false`（如 Ø3.0 mm 拾音孔 `hole.holeType="ROUND"`），以及长槽（`holeType="SLOT"`）或纯无焊盘机械开孔。

---

## 2. 采纳并落地的架构修正项

| 源问题等级 | 评审指出问题 | 架构修正方案（写入新版 `docs/architecture.md`） |
| :---: | :--- | :--- |
| **P0** | V3 重放作用域、空删除 `||""|` vs `|||`、`DELETE_DOC` 与同票 `client` | 按 `DOCHEAD` 物理片段划分作用域；同时识别 `""` 和空载荷删除以及 `DELETE_DOC.isDelete` 恢复；按 `(ticket, header.client 字典序最大, 行号)` 决胜（检测到同票同 `client` 载荷冲突时标 `UNKNOWN` 并禁止写回）。 |
| **P0** | 封装绑定与底层变换矩阵缺少精确数学定义 | 明确 `ATTR(key="Footprint")` 绑定、`PAD_NET` 四元组键解析、`POURED` 独立 `mm` 单位、以及实证后的 `p_board = t + R(+angle) * (lx, -ly)` 公式与顶底对称层映射表。 |
| **P0** | 门禁缺少 `UNKNOWN/INCOMPLETE` 状态及负片内电层处理 | 裁决状态扩充为 `PASS / CONDITIONAL_PASS / BLOCK / INCOMPLETE`；任一项出现 `INCOMPLETE`（负片内电层无法重建、封装缺失、`POURED` 过期、未知必查图元）严禁输出总结论 `PASS`。 |
| **P0** | 增量写回结尾追加会落错 `DOCHEAD` 块、误用 `Layer 15`、缺双向校验 | 移除 `Layer 15`；仅允许在目标 `DOCHEAD` 片段边界前插入安全改版记录；禁止改铜、禁止自动修改共享 `FOOTPRINT` 内部；写回后强制 `lceda-pro format validate` 严格模式 + CLI 打开二次读回比对验证。 |
| **P0** | `handoff.py` 单表猜测导致 GPIO 映射错脚风险 | 确立 PCB `PAD_NET` 为最终物理网络源，并与原理图连接交叉对账；引入按器件 `MPN / LCSC C` 编号查表的 MCU 引脚约束库，发现冲突或未知器件降级停止生成错误宏并明确告警。 |
| **P1** | `G1` 文字外框误报、`G2` 同网/盖油混淆、`G3` 丝印升级过度、`G4` 封装内部定位柱误报 | `G1` 区分文本估算与精确线段相交及相切容差；`G2` 区分开窗阻焊桥与盖油间距且包含同网提示；`G3` 解析 `REGION.layerId` 与 `prohibitType` 且允许配置天线白名单；`G4` 区分孔边到实体铜（含孔落入铜区内部=0净空）且同封装自带定位孔单独降级提示；阈值全部进版本化规则配置并标注嘉立创工艺出处。 |
| **P1** | `bench` 需要完整环境/提示词/输入哈希与失败计分规则 | `run_manifest` 记录代码 SHA、CLI 版本、工程树哈希、统一 `dossier` 字节哈希、请求/实际返回模型名；结果归档按 `<run_id>/<vendor_id>/<case_id>/<attempt>/` 分层；超时与解析错误计入失败分母；LocalCLI 适配器运行在仅含 dossier 的隔离临时沙盒目录。 |
| **P2** | README 目标编号与 DFM 门禁 `G1~G5` 重名 | 将研发里程碑/立项目标规范为 **`M1~M5`**，DFM 门禁规则保留 **`G1~G5`**。 |
