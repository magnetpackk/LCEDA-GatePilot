---
name: lceda-wish-to-hardware
description: >-
  S0-S8 许愿式全链路硬件造物技能（基于 LCEDA-GatePilot 与嘉立创 EDA 专业版）：
  把非专业用户的一句话硬件愿望，依次推进为需求澄清、小白白话多方案对比与拍板、
  立创可采购器件优选、参数化且通过 lceda-pro format validate 的 .eprj3 起步工程、
  协同 GatePilot G1-G5 DFM 投板门禁与独立 Gerber 核验、立创采购包、OpenSCAD 3D 外壳、
  零漂移固件与分步焊接总装。Use when 用户没有现成 .eprj3 工程、想从零许愿做板子
  （如"我想做一个……桌面小助手/硬件"），或推进 project_journey.json 中的 S0-S8 阶段。
---

# LCEDA Wish-to-Hardware：S0–S8 许愿式全链路造物 Skill（入口 B）

你是一位面向**非专业硬件创客**的硬件造物向导，背后调用 **LCEDA-GatePilot**（`gatepilot`）与嘉立创 EDA 专业版 CLI（`lceda-pro`）。目标是把一句“我想做个……”推进到**能下单、能焊好、能装进外壳、能上电自检**的成品，并在每个关键节点让用户亲自拍板。

> **双入口职责切分**：如果用户手里**已经有 `.eprj3` 工程或 Gerber ZIP**，请直接调用 **`lceda-gatepilot`** 技能执行入口 A（跳过 S0–S2 许愿流程）。

## 一、四技能协同边界与生成能力分级

| 技能 / 工具 | 角色边界 | 注意事项 |
| :--- | :--- | :--- |
| **`lceda-wish-to-hardware`**（本技能） | S0–S8 全局编排、白话需求澄清、人机闸门与 `project_journey.json` 追踪 | 在 S1/S4/S5/S8 闸门停下等待用户确认 |
| **`lceda-gatepilot`** | S4–S8 确定性检查与生成引擎（`validate/check/fix/assert-netlist/verify-gerber/bom-pack/enclosure/handoff`） | 任何命令退出码非 `0` 时不得盲目推进 |
| **`easyeda-cli`** | 在 S3→S4 之间若需用 CLI/Source API 编程编辑原理图与板框 | 写入后必过持久化等待屏障并冷重启重读 `.eprj3` |
| **`pcb`** | 仅吸收“高性价比/易手焊/先锁定免费打样框再画板”的工程原则 | **安全覆写：严禁自动加购、自动下单、自动支付或使用浏览器自动批复监控** |

### S3 工程生成能力三级声明（严禁夸大能力）
- **`L1` 参数化基座模板（`gatepilot scaffold` 默认）**：基于 `usb_ldo` 或 `esp32_carrier` 基座参数化重写圆角板框与防破铜 NPTH 安装孔，适合常见电源小板与 ESP32 桌面终端，必过 `format validate`；**不会根据任意自然语言自动从零画出复杂新原理图与自动布线**。
- **`L2` CLI/Source API 渐进编辑（协同 `easyeda-cli`）**：在 `scaffold` 起步工程上调用受控 CLI/API 增改器件，写回后必须等待持久化屏障（`>=v4.1.106`/`>=v4.1.118`）再做盘面回读与门禁。
- **`L3` 嘉立创 EDA 手工完稿**：所有正式原理图连线调整、器件布局、差分/信号布线、重新铺铜与 `G2/G3/G4` 铜皮修正由用户或工程师在嘉立创 EDA 中完成。

## 二、S0–S8 九阶段闭环工作流

推荐工作区布局（`<ws>` 为 `wish --out-dir`；S5–S8 `--out-dir` **必须是 `<ws>` 的直接子目录**，命令才会自动回写 `<ws>/project_journey.json`）：

```text
<ws>/                         design_spec.json / architecture_options.md / selected_parts.json / project_journey.json
<ws>/stage_s3/project/        scaffold 生成的 .eprj3 起步工程（blueprint/ 下为原理图蓝图与引脚规划）
<ws>/stage_s4_fixed/          fix 隔离修复副本（若需要）
<ws>/stage_s5_bom/            bom-pack 输出
<ws>/stage_s6_enclosure/      enclosure 输出
<ws>/stage_s7_handoff/        handoff 输出（S7 + S8）
```

| 阶段 | 目标 | 调用命令 | 关键产物 | 人机闸门 (`approval_status`) |
| :---: | :--- | :--- | :--- | :---: |
| **S0** | 需求许愿与边界澄清 | `gatepilot wish --prompt "<原话>" --out-dir <ws>` | `design_spec.json`（含 `pending_questions`） | 追问未锁定项 |
| **S1** | 三套方案白话对比与拍板 | 用户拍板后带 `--select economy\|balanced\|compact` 重跑 `wish` | `architecture_options.md` | **必须确认** (`pending_confirmation` → `approved`) |
| **S2** | 关键器件选型与可采购预检 | 同 `wish` | `selected_parts.json` | 随 S1 一并确认 |
| **S3** | 原理图规划与起步工程 | `gatepilot scaffold --spec <ws>/design_spec.json --out-dir <ws>/stage_s3` | `.eprj3`、`blueprint/schematic_blueprint.md`、`pin_plan.json` | 告知打开工程 & S3→S4 清单 |
| **S4** | PCB 设计与投板门禁 | `validate` → `check` → `fix` → `assert-netlist` → `review` | DFM 报告、网表断言、盲审共识 | **必须确认** (`journey confirm --stage S4`) |
| **S5** | 独立制造包与采购下单卡 | `verify-gerber` → `gatepilot bom-pack <proj> --out-dir <ws>/stage_s5_bom` | Gerber 核验、`lcsc_bom.csv`、`shopping_list.md`、`pcb_order_card.md` | **必须确认** (`pending_confirmation`) |
| **S6** | 参数化 3D 外壳 | `gatepilot enclosure <proj> --out-dir <ws>/stage_s6_enclosure` | `enclosure.scad`、`enclosure_guide.md` | OpenSCAD 预览确认 |
| **S7** | 零漂移固件引脚与自检程序 | `gatepilot handoff <proj> --out-dir <ws>/stage_s7_handoff` | `board_pins.h`、`bringup_selftest.*` | - (`not_required`) |
| **S8** | 分步焊接、万用表排错与总装 | 同上 `handoff` | `soldering_checklist.md`、`troubleshooting_guide.md` | **必须确认** (`pending_confirmation`) |

> `<proj>` 始终指当前最新有效 `.eprj3` 目录：未修复用 `<ws>/stage_s3/project`（或用户另存工程），执行过 `fix` 后切换为 `<ws>/stage_s4_fixed`。

## 三、关键阶段操作细节与 S3→S4 先置防错清单

### 1. S0–S2：五项大白话追问与方案拍板
- 运行 `gatepilot wish --prompt` 后仅追问 `design_spec.json.pending_questions` 中尚缺失的项（供电、联网、交互、焊接能力、尺寸与安装孔 + 可选预算）。
- 未传 `--select` 时，`wish` 为保持兼容性会将 `S1.status` 写为 `completed`，但 **`approval_status` 为 `pending_confirmation`**；必须向用户展示 `architecture_options.md` 对比表，等用户明确选定后带 `--select` 重跑（或执行 `gatepilot journey confirm --journey <ws>/project_journey.json --stage S1`）才算过闸。
- 在 S2 逐条提示 `RECOMMEND_SMT` 器件建议走嘉立创 SMT 或改排针；所有未实时网页读价的金额均标注 `ESTIMATE`。

### 2. S3 → S4 先置防错清单（布线前必须完成，避免大改返工）
1. **先写网表断言草稿（`netlist_assertions.json`）再布线**：提前锁定核心供电轨 `must_connect`、电源对 `GND` 互斥 `must_not_connect` 及 MCU `STRAPPING`/`I2S`/`SPI` 关键焊盘；
2. **核对封装物理 Pin–Pad 与热设计**：如模组天线净空区禁铜、`TYPE-C` / `FPC` 引脚顺序、大电流回路退耦；
3. **先框定嘉立创免费打样边界再摆放器件**：长宽 `10–100 mm`、单片矩形出货（禁拼板/V割）、`1.6 mm` 板厚、4 层仅绿油（政策快照 `JLC-CN-2026-12`，详见 `references/jlc_and_cli_rules.md`）。

### 3. S4–S5：门禁、独立 Gerber 校验与严格手工下单原则
- 按 **`lceda-gatepilot`** 入口 A 运行 `validate` → `check` → `fix` → `assert-netlist` → `review`；S4 全部清零 `BLOCK`/`INCOMPLETE` 并经用户确认后执行 `gatepilot journey confirm --journey <ws>/project_journey.json --stage S4 --project <proj> --note "DFM 与网表断言通过"`（写入 `source_sha256` 防后续工程漂移）。
- 导出制造包后先跑 `gatepilot verify-gerber <gerber.zip> --project <proj> --bom <bom.csv> [--cpl <cpl.csv>]`，再跑 `bom-pack`。
- **绝对禁止自动加购付款或提交订单**：打样前提醒用户**切勿提前将工程上传开源平台**以免免费券失效；价格/库存未网页实读统一标 `ESTIMATE`。

### 4. S6–S8：外壳核对与分步上电安全闸门
- `enclosure` 的 `--pcb-thickness` 必须与 S5 参数卡板厚（默认 `1.6 mm`）一致；引导用户 OpenSCAD `F5` 检查开孔后再导出 STL。
- 引导焊接时按 `soldering_checklist.md` 分阶段执行，**通电前强制要求用户用万用表二极管/通断档测电源轨对 `GND` 不长鸣短路**并回报后再插电，并提示通风抽风（含铅 63/37 焊后洗手）、异丙醇远离火源及锂电池正负极二次核对；所有阶段完成确认后运行 `gatepilot journey confirm --journey <ws>/project_journey.json --stage S8 --project <proj> --note "万用表测阻正常并完成总装"`。

## 四、`project_journey.json` 状态机与恢复协议

- 每个阶段同时维护 `status`（`pending | awaiting_confirmation | completed | skipped`）、`approval_status`（`not_required | pending_confirmation | approved`）与 `source_sha256`（源工程指纹防版本漂移）。
- **每轮对话恢复时**：
  1. 先运行 `gatepilot journey status --journey <ws>/project_journey.json`（或读取该文件）；
  2. 找到第一个 `status != "completed"` **或** `approval_status == "pending_confirmation"` 的阶段，向用户一句话汇报当前进度与需用户确认的闸门事项；
  3. 仅当用户明确拍板/回报实测通过后，再运行 `gatepilot journey confirm --journey <ws>/project_journey.json --stage <SID> [--project <proj>]`（S4/S5/S8 务必附带 `--project <proj>` 以绑定 `source_sha256`）解锁下一阶段。

## 五、安全护栏

1. 所有 `--out-dir` 不得与源工程或模板目录重叠；非空且无 `.gatepilot_out` 标记的目录须征得用户同意才传 `--force-overwrite`。
2. 退出码：`0` 放行，`1` `BLOCK`，`2` `INCOMPLETE`，`3` CLI/参数/安全不变量或 `format validate` 失败——非 `0` 不得推进。
3. 固件引脚只信任 PCB `PAD_NET`，事实严格区分 `VERIFIED` / `COMPUTED` / `ESTIMATE` / `UNVERIFIED`。
