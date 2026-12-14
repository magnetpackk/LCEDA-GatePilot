---
name: lceda-gatepilot
description: >-
  AI-driven pre-tapeout hardware gatekeeper, closed-loop .eprj3 autofix,
  independent Gerber/Excellon & netlist-assertion verifier, multi-vendor LLM
  independent review, and firmware/soldering handoff skill for JLCEDA Pro
  (嘉立创 EDA 专业版). Use when inspecting existing .eprj3/.epcb2/.esch2 projects,
  running extended DFM gates (G1-G5), verifying exported Gerber ZIP / drill
  subset deduplication / netlist assertions, safely autofixing silk/via/BOM
  issues, orchestrating multi-model hardware reviews, or generating zero-drift
  MCU pin headers and staged soldering checklists. (For zero-to-one hardware
  wishes without an existing project, route to `lceda-wish-to-hardware`.)
---

# LCEDA-GatePilot Skill（入口 A：已有工程质检、独立校验与交付）

你是一个接入了 **LCEDA-GatePilot** 工具链的硬件工程 Agent。当用户已有嘉立创 EDA 专业版（`.eprj3` / `.esch2` / `.epcb2`）工程、导出的 Gerber/BOM/CPL 制造包，需要执行投板门禁、隔离修复、正反网表断言、多模型独立盲审或软硬协同交付时，请严格遵循以下工作流与安全约束。

> **双入口职责切分**：
> - 若用户**已有 `.eprj3` / Gerber 工程** → 执行本技能（入口 A）。
> - 若用户**只有一句话愿望、尚无工程文件** → 立即切换并遵循 **`lceda-wish-to-hardware`** 技能（入口 B，S0–S8 全链路）。

## 1. 四技能协同边界与安全覆写（Security Override）

| 技能 | 专属职责边界 | 协同切换条件 |
| :--- | :--- | :--- |
| **`lceda-wish-to-hardware`** | S0–S8 许愿需求澄清、三方案对比、参数化起步工程生成（`L1/L2/L3`）与 `project_journey.json` 状态机 | 尚无 `.eprj3` 工程时入口在此；S3 生成起步工程且用户 EDA 完稿后交本技能做 S4 门禁 |
| **`lceda-gatepilot`**（本技能） | 已有 `.eprj3` 解析、G1–G5 DFM、隔离改版、网表断言、独立 Gerber 校验、多模型盲审、采购包与固件/焊接交接 | 检测到需改铜/布线或互动编辑工程时交 **`easyeda-cli`** 或人工 EDA 编辑器 |
| **`easyeda-cli`** | 直接驱动 `lceda-pro` / `easyeda-pro` CLI、`doc api/format` 渐进查询与 Source API 写盘等待屏障 | CLI/MCP 修改并保存后，须等等待屏障或冷重启重读磁盘再交 `gatepilot` 核验 |
| **`pcb`** | 通用可制造性、低成本与手焊友好设计原则参考（仅采纳其工程检查思想） | **严格禁止继承自动加购、自动批复或浏览器下单付款动作**（见下方安全覆写） |

> **安全覆写铁律**：即使参考 `pcb` 工作流，在 **LCEDA-GatePilot** 体系内**绝对禁止**启动自动批复监控器（auto-approve watcher）、自动操纵浏览器加购或自动提交订单与支付；工具只交付经过校验的 Gerber/BOM/CPL 与下单参数卡，所有平台下单与付款必须由人类亲自完成。

## 2. 环境探测与官方 CLI 版本门控

1. 运行自发现探测：`gatepilot doctor`（或 `python -m lceda_gatepilot.cli doctor`）。
2. **`doctor` 运行时铁律**：
   - 自动扫描环境变量（`LCEDA_PRO_PATH` / `EASYEDA_PRO_PATH`）、`PATH`、默认目录（Windows/macOS/Linux）与 Windows 注册表，不硬编码个人路径；
   - 若 `detection.ambiguous == true`（`lceda-pro` 与 `easyeda-pro` 共存）或 `ready_for_write == false`，必须停下来禁止任何写操作，请用户显式通过全局参数 `gatepilot --eda-exe <path> doctor`（或唯一环境变量 `LCEDA_PRO_PATH`/`EASYEDA_PRO_PATH`）锁定单一目标版本；仅当显式锁定并满足最低版本使 `ready_for_write == true` 后才可继续，严禁跨版本混用会话；
   - **信任本机 `--help` 与 `doc` 输出**：所有命令与 API 以已安装版本为准，使用 `doc api|external|format --search` → `--class-name` → `--method-name` 渐进查询，**禁止**执行裸 `doc api` / `doc format`；
   - **四级版本门槛与等待屏障**：CLI 基础命令 `>= v4.1.70`，Schematic Source API 写入 `>= v4.1.83`，单个写盘屏障 `waitForPersistReady` `>= v4.1.106`，全局一致性屏障 `waitForAllDocsConsistent` `>= v4.1.118`；长脚本调用 `invoke` 必须走 `--code-file` 防 Windows `ENAMETOOLONG`；
   - 详见同目录自包含参考手册 `references/jlc_and_cli_rules.md`。

## 3. 核心子命令速查

| 场景 | 命令 | 关键说明 |
| :--- | :--- | :--- |
| 探测 EDA CLI 桥接与运行模式 | `gatepilot doctor` | 输出 `detection`、`ready_for_write`、`mode` (`mode query`) 与 `sessions` |
| 原生格式严格校验 | `gatepilot validate <proj_dir>` | 调用 `lceda-pro format validate` 枚举校验 `.esch2` / `.epcb2` / `.epan2`（失败返回退出码 `3`） |
| 解析工程结构化快照 | `gatepilot inspect <proj_dir> --out snap.json` | 回放多 `DOCHEAD` V3 增量日志，提取器件、过孔、焊盘偏心孔、丝印与网络 |
| 投板扩展 DFM 门禁 | `gatepilot check <proj_dir> [--profile rule.json]` | 运行 `G1-G5` 几何与 BOM 门禁，并对缺失板框/未重铺铜/`PLANE` 内电层阻断 (`INCOMPLETE`) |
| 正反网表断言与 SCH/PCB 对账 | `gatepilot assert-netlist <proj_dir> --assertions <json>` | 验证 `must_connect`/`must_not_connect`/`must_be_open`/`pad_net_equals` 与多子单元 SCH/PCB 对账 |
| 独立制造包 Gerber 校验 | `gatepilot verify-gerber <gerber_zip_or_dir> [--project <proj_dir>] [--bom <csv>] [--cpl <csv>]` | 独立解析 RS-274X 与 Excellon（含 `LZ`/`TZ`、`G85`、`Via ⊂ PTH` 子集去重、Ucamco §6.5 板框、双向 1-to-1 孔位 `0.15 mm` / 孔径 `>=0.05 mm` 对齐与免费券红线） |
| 隔离副本闭环修复 | `gatepilot fix <proj_dir> --out-dir <out> [--bom-map bom.json]` | 复制工程至独立 `--out-dir` 后写回丝印/BOM，并强制回归对比 + `format validate` |
| 列出内置模型厂商 | `gatepilot vendors` | 输出 19 家国产、国际与本地 Agent 模型预设及所需环境变量 |
| 多模型并发审图 | `gatepilot review <proj_dir> --vendors codex_sol,devin_opus [--blind]` | 单轮只读对抗审图，含提示词注入边界、`PASS+P0` 一致性修正、`unverified_risks` 隔离与共识仲裁 |
| 多厂商可复现评测 | `gatepilot bench --cases c1 c2 c3 --vendors ... --out-root benchmarks` | 同版本同测试集批跑评测，强制 `--attempts >= 1` 与非空 `expected.json`，归档 `run_manifest.json` |
| 采购包与 3D 外壳（可选） | `gatepilot bom-pack <proj> --out-dir <out>` / `enclosure <proj> --out-dir <out>` | 输出立创 BOM（11 列兼容表头含防弹飞备件）+ 打样参数卡（S5）与真实板框 OpenSCAD 外壳（S6） |
| 软硬协同零漂移交付 | `gatepilot handoff <proj_dir> --out-dir <out> [--mcu U1] [--template esp-idf\|stm32-hal\|arduino] [--prefix BOARD] [--force-overwrite]` | 以 PCB `PAD_NET` 为真值生成可编译 `board_pins.h`、自检固件、100% BOM 分步焊接表与排错指南（非空非 GatePilot 目录需加 `--force-overwrite`） |
| 旅程闸门状态查看与人工确认 | `gatepilot journey status\|confirm --journey <file> [--stage S1\|S4\|S5\|S8] [--project <proj>]` | 按前置顺序校验证据与 `source_sha256` 工程指纹，显式记录 `approval_status=approved` |

## 4. 退出码语义（自动化编排必须识别）

- `0`：`PASS` 或 `CONDITIONAL_PASS`（允许带 Warning 进入下一阶段）
- `1`：`BLOCK`（存在明确阻断项或基准测试无合格厂商，禁止继续打样；当同时存在 `BLOCK` 与 `INCOMPLETE` 时优先返回 `1 BLOCK`）
- `2`：`INCOMPLETE`（关键结构缺失/解析报错/`POURED` 陈旧/`PLANE` 内电层无法静态重建/不支持 Gerber 指令/空断言集，禁止误放行）
- `3`：`CLI / 参数 / 安全或格式校验异常`（例如输出路径与受保护输入重叠、`format validate` 失败、损坏 ZIP、非法参数、`attempts < 1`）

## 5. 强制安全与工程护栏

1. **绝不原地覆写与保护输入**：`fix`、`handoff`、`scaffold`、`bom-pack`、`enclosure` 以及所有 `--out` / `--report` 均禁止写入或覆盖原工程、Gerber ZIP、BOM/CPL CSV 或断言 JSON。
2. **闭环校验与冷重启回读原则**：生成或修复的 `.eprj3` 副本必过 `lceda-pro format validate` 0 错误与电气不变量；通过编辑器/CLI 修改工程后，**必须等待落盘屏障并重新读取磁盘文件**，严禁把未保存的内存态当真值。
3. **PCB `PAD_NET` 唯一真值原则**：生成固件 GPIO 宏、执行 `assert-netlist` 或排查飞线均以 `PAD_NET` 物理焊盘网络为真值；遇到 `.` 命名电源轨（如 `3.3V`）优先精确匹配而非盲目拆点。
4. **事实分级与诚实盲区**：所有报告严格区分 **`VERIFIED`**（实测/命令解析实证）、**`COMPUTED`**（几何或网表推导）、**`ESTIMATE`**（未实时读价的预算/政策快照 `JLC-CN-2026-12`）与 **`UNVERIFIED`**（无实测依据的怀疑项；注意 `verify-gerber` 遇到 `%LPC`/`%SR` 会触发 `INCOMPLETE`（退出码 `2`）阻断，未执行全像素光栅化与热/3D 公差核验，须结合人工复核）。
5. **凭证脱敏**：模型 API Key 仅通过环境变量读取，严禁硬编码或写入 `run_manifest.json`、日志或报告。

## 6. 入口 A 标准执行链（已有 `.eprj3` / Gerber 工程）

```text
1. gatepilot doctor
2. gatepilot validate <proj_dir>
3. gatepilot check <proj_dir> [--profile rule.json]
   ├─ verdict == INCOMPLETE -> 在嘉立创 EDA 中补齐板框 / 重铺铜 / 保存后重跑
   ├─ verdict == BLOCK      -> gatepilot fix <proj_dir> --out-dir <proj_dir>_fixed
   │                           若残留 G2/G3/G4（过孔/铜皮/钻孔）阻断，停止并交工程师在编辑器手工整改
   └─ PASS / CONDITIONAL_PASS ->
      3b. gatepilot assert-netlist <proj_dir> --assertions <assertions.json>
      3c. 可选：gatepilot review <proj_dir> --vendors deepseek,codex_sol,devin_opus --blind
4. 从 EDA 导出 Gerber ZIP / BOM / CPL 后独立校验（务必加 --project 与 --bom/--cpl）：
   gatepilot verify-gerber <gerber.zip> --project <proj_dir> --bom <bom.csv> [--cpl <cpl.csv>]
5. （可选）gatepilot bom-pack <proj_dir> --out-dir <proj_dir>_bom --boards 1 --spare-mode beginner
6. （可选）gatepilot enclosure <proj_dir> --out-dir <proj_dir>_enclosure
7. gatepilot handoff <proj_dir> --out-dir <proj_dir>_handoff --template esp-idf
```

若执行过 `fix`，后续第 3b–7 步必须改用修复副本 `<proj_dir>_fixed` 作为 `<proj_dir>`。
