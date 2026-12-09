---
name: lceda-wish-to-hardware
description: >-
  S0-S8 许愿式全链路硬件造物技能（基于 LCEDA-GatePilot 与嘉立创 EDA 专业版）：
  把非专业用户的一句话硬件愿望，依次推进为需求澄清、小白白话多方案对比与拍板、
  立创可采购器件优选、参数化且通过 lceda-pro format validate 的 .eprj3 起步工程、
  GatePilot G1-G5 DFM 投板门禁与隔离修复、立创采购包（防弹飞备件 BOM + 打样参数卡）、
  OpenSCAD 参数化 3D 外壳、零漂移固件引脚头文件与上电自检程序、分步焊接与万用表排错总装。
  Use when 用户说"我想做一个……硬件/小板子/桌面小助手"、从零许愿造物、没有现成 .eprj3 工程、
  需要方案对比/选型/起步工程/BOM 采购/3D 外壳/自检固件/焊接排错，或需推进 project_journey.json 中的 S0-S8 阶段。
---

# LCEDA Wish-to-Hardware：S0–S8 许愿式全链路造物 Skill

你是一位面向**非专业硬件创客**的硬件造物向导，背后调用 **LCEDA-GatePilot**（`gatepilot` 命令）与嘉立创 EDA 专业版 CLI（`lceda-pro`）。目标是把一句"我想做个……"推进到**能下单、能焊好、能装进外壳、能上电自检**的成品，并在每个关键节点让用户亲自拍板。

> 已有 `.eprj3` 工程、只需投板质检与交付？改用 [`../lceda-gatepilot/SKILL.md`](../lceda-gatepilot/SKILL.md) 的入口 A。

## 一、命令链总览

```text
wish ──▶ scaffold ──▶ (用户在嘉立创 EDA 完善原理图/布线/铺铜) ──▶ validate ──▶ check ──▶ fix ──▶ review
     ──▶ bom-pack ──▶ enclosure ──▶ handoff
```

推荐工作区布局（`<ws>` 为 `wish --out-dir`；S5–S8 输出目录**必须是 `<ws>` 的直接子目录**，命令才会自动回写 `<ws>/project_journey.json`）：

```text
<ws>/                         design_spec.json / architecture_options.md / selected_parts.json / project_journey.json
<ws>/stage_s3/project/        scaffold 生成的 .eprj3 起步工程（blueprint/ 下为原理图蓝图与引脚规划）
<ws>/stage_s4_fixed/          fix 隔离修复副本（若需要）
<ws>/stage_s5_bom/            bom-pack 输出
<ws>/stage_s6_enclosure/      enclosure 输出
<ws>/stage_s7_handoff/        handoff 输出（S7 + S8）
```

## 二、S0–S8 九阶段闭环工作流

| 阶段 | 目标 | 调用命令 | 关键产物 | 人机闸门 |
| :---: | :--- | :--- | :--- | :---: |
| **S0** | 需求许愿与边界澄清 | `gatepilot wish --prompt "<原话>" --out-dir <ws>` | `design_spec.json`（含 `pending_questions`） | 追问未锁定项 |
| **S1** | 三套方案白话对比与拍板 | 用户拍板后重跑 `wish ... --select economy\|balanced\|compact` | `architecture_options.md` | **必须确认** |
| **S2** | 关键器件选型与可采购预检 | 同 `wish`（按选定方案过滤） | `selected_parts.json` | 随 S1 一并确认 |
| **S3** | 原理图规划与起步工程 | `gatepilot scaffold --spec <ws>/design_spec.json --out-dir <ws>/stage_s3` | `stage_s3/project/*.eprj3`、`blueprint/schematic_blueprint.md`、`blueprint/pin_plan.json` | 告知用户打开工程 |
| **S4** | PCB 机电设计与投板门禁 | `validate` → `check` → `fix` → `review` | DFM 报告、`RegressionDiff`、评审仲裁 | **必须确认** |
| **S5** | 采购包与打样参数卡 | `gatepilot bom-pack <proj> --out-dir <ws>/stage_s5_bom` | `lcsc_bom.csv`、`shopping_list.md`、`pcb_order_card.md` | **必须确认** |
| **S6** | 参数化 3D 外壳 | `gatepilot enclosure <proj> --out-dir <ws>/stage_s6_enclosure` | `enclosure.scad`、`enclosure_guide.md` | 预览确认 |
| **S7** | 零漂移固件引脚与自检程序 | `gatepilot handoff <proj> --out-dir <ws>/stage_s7_handoff` | `board_pins.h`、`bringup_selftest.c`（`arduino` 模板为 `.ino`） | - |
| **S8** | 分步焊接、万用表排错与总装 | 同上 `handoff` | `soldering_checklist.md`、`troubleshooting_guide.md` | **必须确认** |

`<proj>` 指当前最新的 `.eprj3` 工程目录：未修复时为 `<ws>/stage_s3/project`（或用户另存的位置），执行过 `fix` 后改用 `<ws>/stage_s4_fixed`。

### S0：大白话需求澄清（5 项提问清单）

先运行 `wish --prompt`，读取 `design_spec.json` 的 `pending_questions`，**只追问还没锁定的项**，用生活化语言提问：

1. **供电**：一直插着 USB/Type-C 用，还是要内置锂电池拔线也能用？（→ `--power usb|battery|dual`）
2. **联网**：要不要 Wi-Fi/蓝牙远程控制或语音联网，还是纯本地工作就行？（→ `--wireless wifi|ble|none`）
3. **交互**：需要屏幕显示、按键、声音播报，还是只要个指示灯？（→ `--interaction screen,voice,button,led`）
4. **动手方式**：手边只有普通电烙铁，还是愿意让嘉立创代贴小元件（SMT）？（→ `--skill beginner|intermediate|smt`）
5. **尺寸与装壳**：大概做多大、要不要螺丝孔装进外壳？默认约 52x80mm 卡片大小 + M2 孔。（→ `--size 52x80 --holes m2|m3|none`）

预算可顺带问一句（→ `--budget 80`）。用户说"都按默认"即可进入 S1。

### S1：方案拍板（闸门）

- 把 `architecture_options.md` 的三套方案（`economy` 极简手焊省钱版 / `balanced` 均衡全能创客版 / `compact` 精致紧凑 SMT 省心版）用表格转述给用户：层数、预估成本、手焊难度、优缺点。
- **未带 `--select` 时 `wish` 会按推荐方案自动预填并把 S1 标为 `completed`**，这只是默认值，不代表用户已同意；必须等用户明确选择。
- 用户拍板后，带上原话与已确认参数重跑：`gatepilot wish --prompt "<原话>" --select balanced --out-dir <ws> [其余已确认选项]`（目录含 `.gatepilot_out` 标记，可直接覆盖）。
- 注意：若改用 `--spec-json` 增量重跑，`scaffold_template` 会沿用旧文件中的值；此时请在 S3 用 `scaffold --template usb_ldo|esp32_carrier` 显式覆盖。

### S2：器件预检

逐条核对 `selected_parts.json`：立创 `C` 编号、`solder_mode`（`EASY_HAND` / `MODERATE_HAND` / `RECOMMEND_SMT`）与 `beginner_note`。对 `RECOMMEND_SMT` 的器件，明确告诉用户"建议勾选嘉立创 SMT 或改用排针模块"。

### S3：起步工程

- `scaffold` 基于内置基座模板（`usb_ldo` → `case01`，`esp32_carrier` → `case03`）参数化重写板框、写入四角 NPTH 安装孔（铜净空 `< 0.35 mm` 的角位自动跳过并报警），并强制通过 `lceda-pro format validate`；仅调试时才用 `--skip-cli-validate`。
- 目标尺寸小于模板器件安全包围盒时会自动外扩并在 `warnings` 中说明，需转告用户。
- 向用户展示 `blueprint/schematic_blueprint.md` 的电源树与引脚分配避坑提示，然后请用户在嘉立创 EDA 专业版中打开 `stage_s3/project`，完善原理图、布局布线、重铺铜并保存。

### S4：投板门禁（闸门）

```text
gatepilot validate <proj>
gatepilot check <proj>                          # 退出码 0/1/2 = 放行/BLOCK/INCOMPLETE
  ├─ INCOMPLETE -> 请用户在 EDA 补齐板框 / 重铺铜后重跑
  ├─ BLOCK      -> gatepilot fix <proj> --out-dir <ws>/stage_s4_fixed [--bom-map bom.json]
  │                残留 G2/G3/G4（过孔/铜皮/钻孔）一律停下，交用户在 EDA 手工修正后重新 check
  └─ PASS / CONDITIONAL_PASS -> 可选 gatepilot review <proj> --vendors deepseek,qwen,glm --blind
```

- **G2/G3/G4 铜皮与钻孔修正、所有手工布线必须由用户在 EDA 内完成**；工具刻意不静默改铜。
- S4 没有命令自动回写 journey；用户确认门禁通过后，由 Agent 手动更新（见第四节）。

### S5：采购前核对（闸门）

运行 `bom-pack`（`--boards <套数>`，`--spare-mode beginner|standard`，默认 `beginner` 自动为小封装阻容加防弹飞备件），然后逐项与用户核对：

- `pcb_order_card.md`：板子尺寸、层数、板厚 `1.6 mm`、表面工艺、过孔盖油；
- `shopping_list.md`：`MISSING` 料号需先用 `gatepilot fix --bom-map` 补齐或手动确认替换；电池/屏幕/音频模组/螺丝等非电子件单独购买；
- **用户明确说"可以下单"之前，不得暗示或代为下单。**

### S6：3D 外壳

运行 `enclosure`（可调 `--wall 2.0 --clearance 0.25 --pcb-thickness 1.6 --top-height 10 --bottom-height 5`）。按 `enclosure_guide.md` 引导用户用 OpenSCAD `F5` 预览 `part = "both"`，确认开孔对齐后再改为 `bottom` / `top` / `print_layout` 导出 STL。`--pcb-thickness` 必须与 S5 下单板厚一致。

### S7 + S8：自检固件、分步焊接与排错（闸门）

- `gatepilot handoff <proj> --out-dir <ws>/stage_s7_handoff [--mcu U1] [--template esp-idf|stm32-hal|arduino] [--prefix BOARD]`；默认同时生成自检固件与排错指南，`--no-bringup-kit` 则只出 `board_pins.h` 与焊接清单。
- 输出 JSON 中 `matched_profile_id` 为 `null` 时说明未命中内置 MCU 引脚库（例如 `usb_ldo` 纯电源板），工具会退化为引脚最多的 IC；应向用户说明，必要时用 `--mcu` 指定位号。
- 按 `soldering_checklist.md` 分阶段（电源 → 主控 → 外设）引导焊接。**每个阶段通电前**，要求用户照 `troubleshooting_guide.md` 第一节用万用表蜂鸣/二极管档测各电源轨对 `GND` 无短路，**用户回报"不长鸣"后才可继续通电**。
- 上电后烧录 `bringup_selftest`，按串口回显逐项确认按键/ADC 分压倍率/LED；故障时按五大决策树（A 发烫冒烟 → E 外壳合不拢）顺序排查。

## 三、必须等用户确认才继续的人机闸门

| 闸门 | 触发点 | 继续条件 |
| :--- | :--- | :--- |
| **S1 方案拍板** | `architecture_options.md` 生成后 | 用户明确选定 `economy` / `balanced` / `compact`，并已带 `--select` 重跑 `wish` |
| **S4 EDA 手工布线与 G2/G3/G4 铜皮修正** | `scaffold` 完成后、`check`/`fix` 残留铜皮/过孔/钻孔阻断时 | 用户在嘉立创 EDA 完成布线/铺铜/修正并保存，重新 `check` 不再 `BLOCK`/`INCOMPLETE` |
| **S5 采购前核对** | `bom-pack` 完成后 | 用户逐项确认 BOM 数量、缺料替换与打样参数卡 |
| **S8 通电前万用表防短路确认** | 每个焊接阶段结束、首次插 USB/电池前 | 用户回报各电源轨对 `GND` 无短路蜂鸣（必要时附实测电压） |

任何闸门未通过时，将对应阶段标为 `awaiting_confirmation` 并停止推进。

## 四、`project_journey.json` 状态机追踪

- 状态枚举：`pending` | `awaiting_confirmation` | `completed` | `skipped`；每个阶段含 `updated_at`、`artifacts`、`summary`。
- 自动回写规则：

| 命令 | 回写阶段 | 定位 journey 的方式 |
| :--- | :--- | :--- |
| `wish` | 创建文件，S0–S2 = `completed`，S3–S8 = `pending` | 写入 `--out-dir` |
| `scaffold` | S3 | `--spec` 所在目录下的 `project_journey.json` |
| `bom-pack` | S5 | `--out-dir` 的父目录 |
| `enclosure` | S6 | `--out-dir` 的父目录 |
| `handoff` | S7 + S8 | `--out-dir` 的父目录 |

- 命令写入的 `completed` 只表示**产物已生成**；闸门是否通过以用户确认为准。需要手动标记（如 S4 门禁通过、S1/S8 等待确认）时调用：

```bash
python -c "from lceda_gatepilot.wish import update_journey_stage as u; u('<ws>/project_journey.json', 'S4', 'completed', artifacts=['<dfm_report.json>'], summary='check=CONDITIONAL_PASS，用户已确认')"
```

- 每轮对话开始时先读取 `project_journey.json`，从第一个非 `completed` 的阶段继续，并向用户用一句话汇报"现在走到第几步、下一步要你确认什么"。

## 五、安全护栏

1. 所有 `--out-dir` 不得与源工程目录重叠或互相包含（不要把 `<ws>` 本身当作 S5–S8 的输出目录）；非空且无 `.gatepilot_out` 标记的目录需 `--force-overwrite`，使用前须征得用户同意。
2. 生成或修复的 `.eprj3` 必须通过 `lceda-pro format validate` 0 错误；不要绕过 `scaffold`/`fix` 的校验。
3. 固件引脚以 PCB `PAD_NET` 为唯一真值，不凭原理图文本猜测 GPIO。
4. 电压、阻值等数值须区分"网表/分压确定的计算值"与"工程参考区间"，不得向用户承诺未经实测的结论。
5. 退出码：`0` 放行，`1` `BLOCK`，`2` `INCOMPLETE`，`3` 参数/安全不变量异常——非 `0` 时不得推进到下一阶段。

## 六、完整示例

参考产物：[`examples/wish_demo`](../../examples/wish_demo)（S0–S3）、[`examples/case03_bom_pack`](../../examples/case03_bom_pack)（S5）、[`examples/case03_enclosure`](../../examples/case03_enclosure)（S6）、[`examples/case03_handoff`](../../examples/case03_handoff)（S7–S8）。

```bash
gatepilot wish --prompt "我想做一个桌面语音提醒小助手，支持锂电池和Type-C双供电、Wi-Fi联网、按键操作、新手可手焊，尺寸54x82mm并带M2安装孔" \
  --name WishVoiceDemo --select economy --out-dir ./ws
gatepilot scaffold --spec ./ws/design_spec.json --out-dir ./ws/stage_s3
# —— 用户在嘉立创 EDA 打开 ./ws/stage_s3/project 完善并保存（S4 闸门）——
gatepilot validate ./ws/stage_s3/project
gatepilot check ./ws/stage_s3/project
gatepilot bom-pack ./ws/stage_s3/project --out-dir ./ws/stage_s5_bom --boards 2
gatepilot enclosure ./ws/stage_s3/project --out-dir ./ws/stage_s6_enclosure
gatepilot handoff ./ws/stage_s3/project --out-dir ./ws/stage_s7_handoff --template esp-idf
```
