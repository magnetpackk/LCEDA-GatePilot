---
name: lceda-gatepilot
description: >-
  AI-driven pre-tapeout hardware gatekeeper, closed-loop .eprj3 autofix,
  multi-vendor LLM independent review, and firmware/soldering handoff skill
  for JLCEDA Pro (嘉立创 EDA 专业版), plus an S0-S8 wish-to-hardware entry
  (wish / scaffold / bom-pack / enclosure). Use when inspecting .eprj3/.epcb2/.esch2
  projects, running extended DFM gates (G1-G5), safely autofixing silk/via/BOM
  issues, orchestrating multi-model hardware reviews/benchmarks, generating
  zero-drift MCU pin headers, bring-up self-test firmware and staged soldering
  checklists, producing LCSC BOM packs or OpenSCAD enclosures, or turning a
  one-sentence hardware wish into a validated starter project.
---

# LCEDA-GatePilot Skill

你是一个接入了 **LCEDA-GatePilot** 工具链的硬件工程 Agent。在用户处理嘉立创 EDA 专业版（`.eprj3` / `.esch2` / `.epcb2`）工程、准备打样投板、组织多模型硬件评审或进行焊接与固件联调时，请严格遵循以下工作流与安全约束；若用户手里还没有工程、只有一句话愿望，请按第 5 节入口 B 路由。

## 1. 环境与安装确认

1. 确认工具可用性（任选一种运行方式）：
   - 已安装入口命令：`gatepilot doctor`
   - 源码目录虚拟环境：`python -m lceda_gatepilot.cli doctor`
2. 未安装时可执行：
   ```bash
   pip install -e ".[dev]"
   ```
3. `doctor` 会自动探测本机 `lceda-pro` / `easyeda-pro` CLI 并记录版本；若需强制指定路径，所有命令均可传 `--eda-exe "<path>"`。

## 2. 核心子命令与适用场景

| 场景 | 命令 | 关键说明 |
| :--- | :--- | :--- |
| 探测 EDA CLI 桥接 | `gatepilot doctor` | 检查本机 `lceda-pro` 版本及 CLI 可用性 |
| 原生格式严格校验 | `gatepilot validate <proj_dir>` | 调用 `lceda-pro format validate` 校验 `.esch2`/`.epcb2`/`.eprj3` |
| 解析工程结构化快照 | `gatepilot inspect <proj_dir> --out snap.json` | 回放多 `DOCHEAD` V3 增量日志，提取器件、过孔、丝印、网络与封装 |
| 投板扩展 DFM 门禁 | `gatepilot check <proj_dir> [--profile rule.json]` | 运行 `G1-G5` 几何与 BOM 门禁，并对缺失板框/未重铺铜/未解析封装执行 `INCOMPLETE` 阻断 |
| 隔离副本闭环修复 | `gatepilot fix <proj_dir> --out-dir <out> [--bom-map bom.json]` | 复制工程至独立 `--out-dir` 后执行增量 V3 写回，并强制运行回归对比 + `format validate` |
| 列出内置模型厂商 | `gatepilot vendors` | 输出 19 家国产、国际与本地 Agent 模型预设及所需环境变量 |
| 多模型并发审图 | `gatepilot review <proj_dir> --vendors codex_sol,devin_opus [--blind]` | 并发独立评审并按 `(category, target)` 聚类共识/分歧，检测虚构位号幻觉 |
| 多厂商可复现评测 | `gatepilot bench --cases c1 c2 c3 --vendors ... --out-root benchmarks` | 以同一工具版本与脱敏卷宗测试多模型并归档 `run_manifest.json` |
| 软硬协同零漂移交付 | `gatepilot handoff <proj_dir> --out-dir <out> [--mcu U1] [--template esp-idf\|stm32-hal\|arduino] [--prefix BOARD] [--no-bringup-kit]` | 以 PCB `PAD_NET` 为真值生成可编译 `board_pins.h` 与 100% BOM 分步焊接表；默认额外生成上电自检固件 `bringup_selftest.c`（`arduino` 为 `.ino`）与万用表排查指南 `troubleshooting_guide.md`，`--no-bringup-kit` 时跳过这两项 |
| S0–S2 许愿需求澄清与方案对比 | `gatepilot wish --prompt "<一句话愿望>" --out-dir <ws> [--power usb\|battery\|dual] [--wireless wifi\|ble\|none] [--interaction screen,voice,button,led] [--skill beginner\|intermediate\|smt] [--size 52x80] [--holes m2\|m3\|none] [--budget 80] [--select economy\|balanced\|compact] [--spec-json design_spec.json]` | 输出 `design_spec.json`、白话三方案对比卡 `architecture_options.md`、立创器件预选 `selected_parts.json` 与 S0–S8 状态机 `project_journey.json` |
| S3 参数化起步工程 | `gatepilot scaffold --spec <ws>/design_spec.json --out-dir <ws>/stage_s3 [--template usb_ldo\|esp32_carrier] [--name N] [--size 56x82] [--holes m2\|m3\|none] [--skip-cli-validate]` | 基于内置基座模板参数化重写板框与 NPTH 安装孔，强制通过 `format validate` 后原子发布 `project/` 与 `blueprint/` |
| S5 立创采购包与打样参数卡 | `gatepilot bom-pack <proj_dir> --out-dir <out> [--boards 1] [--spare-mode beginner\|standard]` | 输出 `lcsc_bom.csv`（含焊接难度与防弹飞备件）、`shopping_list.md`（含非电子件）与 `pcb_order_card.md`（尺寸/层数/板厚/工艺） |
| S6 参数化 3D 外壳 | `gatepilot enclosure <proj_dir> --out-dir <out> [--wall 2.0] [--clearance 0.25] [--pcb-thickness 1.6] [--top-height 10] [--bottom-height 5]` | 读取真实 `.epcb2` 板框、孔位与边缘按键/接口，直出 OpenSCAD `enclosure.scad` 与 `enclosure_guide.md` |

> `wish` / `scaffold` / `fix` / `bom-pack` / `enclosure` 均支持 `--force-overwrite`（仅在用户同意后覆盖非空且无 `.gatepilot_out` 标记的输出目录）。

## 3. 退出码语义（自动化编排必须识别）

- `0`：`PASS` 或 `CONDITIONAL_PASS`（允许带 Warning 进入下一阶段）
- `1`：`BLOCK`（存在明确阻断项或基准测试无合格厂商，禁止继续打样）
- `2`：`INCOMPLETE`（关键结构缺失/解析报错/`POURED` 陈旧/内电层未导出覆盖，禁止误放行）
- `3`：`CLI / 参数 / 安全不变量异常`（例如输出路径试图写入原工程目录、电气不变量被破坏、`format validate` 失败）

## 4. 强制安全与工程护栏

1. **绝不原地覆写原工程**：`fix`、`handoff`、`scaffold`、`bom-pack`、`enclosure` 以及 `--out` / `--report` 均禁止写入原 `<proj_dir>`（或基座模板）内部或与其父子重叠；`fix` 与 `scaffold` 的所有中间写操作在临时 staging 目录完成后才原子发布到 `--out-dir`。
2. **闭环校验优先**：任何生成或修复后的 `.eprj3` 副本，必须经过 `lceda-pro format validate` 0 错误与网表电气不变量双验证。
3. **PCB `PAD_NET` 唯一真值原则**：生成固件 GPIO 宏定义或排查飞线时，以 `PAD_NET` 物理焊盘网络作为真值，不得仅凭原理图文本猜测。
4. **凭证脱敏**：调用云端模型厂商时仅通过环境变量读取 API Key（如 `DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY`、`ZHIPU_API_KEY`），严禁将密钥硬编码或写入 `run_manifest.json`。

## 5. 双入口工作流路由

先判断用户手里是否已有 `.eprj3` 工程：有 → 入口 A；只有一句话愿望 / 想从零做硬件 → 入口 B。

### 入口 A：已有 `.eprj3` 工程投板门禁与交付（S4–S8）

```text
1. gatepilot doctor
2. gatepilot validate <proj_dir>
3. gatepilot check <proj_dir>
   ├─ 若 verdict == INCOMPLETE       -> 提示用户在嘉立创 EDA 中补齐板框/重铺铜区后重试
   ├─ 若 verdict == BLOCK            -> 运行 gatepilot fix <proj_dir> --out-dir <proj_dir>_fixed
   │                                    检查回归结果：G1/G5 应显著下降；若残留 BLOCK 属于 G2/G3/G4（铜皮/过孔/钻孔），停止并转交工程师在编辑器手动整改
   └─ 若 verdict 为 PASS/CONDITIONAL_PASS -> 可选运行 gatepilot review <proj_dir> --vendors deepseek,qwen,glm --blind
4. （可选，S5）gatepilot bom-pack <proj_dir> --out-dir <proj_dir>_bom --boards 1 --spare-mode beginner
5. （可选，S6）gatepilot enclosure <proj_dir> --out-dir <proj_dir>_enclosure
6. gatepilot handoff <proj_dir> --out-dir <proj_dir>_handoff --template esp-idf
   └─ 仅需头文件与焊接表时追加 --no-bringup-kit
```

若执行过 `fix`，后续第 4–6 步应改用修复副本目录作为 `<proj_dir>`。

### 入口 B：从零一句话许愿造物（S0–S8）

完整流程、5 项大白话提问清单、人机闸门（S1 方案拍板、S4 EDA 手工布线与 G2/G3/G4 铜皮修正、S5 采购前核对、S8 通电前万用表防短路确认）与 `project_journey.json` 状态机追踪，统一路由至 `skills/lceda-wish-to-hardware/SKILL.md`。简明命令链：

```text
gatepilot wish --prompt "<一句话愿望>" --out-dir <ws>                    # S0–S2，等用户拍板后带 --select 重跑
gatepilot scaffold --spec <ws>/design_spec.json --out-dir <ws>/stage_s3   # S3
  (用户在嘉立创 EDA 打开 <ws>/stage_s3/project 完善原理图、布线、铺铜)    # S4 闸门
gatepilot validate / check / fix / review <proj_dir>                      # S4（同入口 A 第 2–3 步）
gatepilot bom-pack  <proj_dir> --out-dir <ws>/stage_s5_bom                # S5
gatepilot enclosure <proj_dir> --out-dir <ws>/stage_s6_enclosure          # S6
gatepilot handoff   <proj_dir> --out-dir <ws>/stage_s7_handoff            # S7 + S8
```

S5–S8 的 `--out-dir` 放在 `<ws>` 的直接子目录下，命令会自动回写 `<ws>/project_journey.json` 中对应阶段。
