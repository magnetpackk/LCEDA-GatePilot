# LCEDA-GatePilot：面向嘉立创 EDA 专业版的投板门禁、闭环改版与软硬协同 AI Agent

`#嘉立创EDA AI生态热身赛`

**LCEDA-GatePilot** 是一款直接面向**嘉立创 EDA 专业版 CLI（`lceda-pro`，已实测 `JLCEDA Pro 4.1.126.e878aa07`，最低兼容 `>= v4.1.70`）**与 **`.eprj3` 文件夹化 V3 工程**的硬件开发闭环 Agent 工具链。它聚焦打样前后的“最后一公里”，将确定性几何质检、隔离副本闭环改版、多厂商大模型交叉审图与零漂移软硬协同交付串联成一条可复现、可审计、跨 AI 宿主的自动化工作流。

> **双模式 + 全流程独立校验**：工具现已同时支持 **「已有工程一键投板质检与独立制造包核验」**（`M1–M5 + M7`：`validate → check → fix → assert-netlist → review → verify-gerber → handoff`）与 **「小白一句话许愿，从零做到成品外壳交付」**（`M6 + M7`：`wish → scaffold → … → verify-gerber → bom-pack → enclosure → handoff`，覆盖 S0–S8 九阶段并在关键节点设置人机确认闸门）。
>
> **演示视频（v3 八幕版 · 1080p / 4m18s）**：前往 [GitHub Release (`v0.1.0-competition`)](https://github.com/magnetpackk/LCEDA-GatePilot/releases/tag/v0.1.0-competition) 或直接下载 [`LCEDA-GatePilot_Demo_v3_1080p.mp4`](https://github.com/magnetpackk/LCEDA-GatePilot/releases/download/v0.1.0-competition/LCEDA-GatePilot_Demo_v3_1080p.mp4)（`61.36 MB`，SHA-256 `c1853548507aac7bd5d63c8dbd02bc8e2788220080d8d1f147617b9f951511da`）。

---

## 一、解决的核心痛点

1. **传统 DRC 盲区拦截**：自动检测丝印压焊盘（`G1`）、过孔距阻焊开窗过近（`G2`）、RF 天线区多层净空与 `POURED` 填充侵入（`G3`）、非金属化孔（`NPTH`）孔边铜距不足（`G4`）及 BOM 立创商城 `C` 料号与原理图一致性（`G5`），并对缺板框/未重铺铜/`PLANE` 内电层实施 fail-closed `INCOMPLETE`（退出码 `2`）拦截。
2. **隔离副本闭环改版**：所有自动改版操作仅在临时 staging 目录完成后原子发布至独立 `--out-dir`（严禁覆写原工程），按 V3 `DOCHEAD` 作用域与递增 `ticket` 精准写回，并强制运行 `lceda-pro format validate` 0 错误校验、网表/非目标电气不变量检查及回归对比（`RegressionDiff`）。
3. **多模型独立评审与语义互补**：基于确定性工程卷宗（支持 `--blind` 盲评），并发调度多厂商模型独立审图，输出 `(category, target)` 共识/分歧仲裁、虚构位号幻觉检测与单厂商失败计入分母的客观评测。实测表明多模型交叉审图可有效捕获纯几何 DRC 无法识别的“BOM 描述 vs 物理封装不匹配”等高价值语义问题。
4. **零漂移软硬协同交付**：以 PCB `PAD_NET` 为唯一真值并交叉核对原理图，自动识别无源上下拉与电阻分压网络（例如 `200k/100k -> 3.0x`），输出带工程 SHA-256 指纹的可编译 `.h` 头文件（`esp-idf` / `stm32-hal` / `arduino`）与 **100% 器件位号覆盖**的分阶段焊接核对清单。
5. **非专业用户从零造物（M6）**：把“我想做一个桌面语音小助手”这样的一句话，依次落地为白话三方案对比卡、立创可采购器件预选、通过 `lceda-pro format validate` 的参数化 `.eprj3` 起步工程、带防弹飞备件的立创 BOM 与打样参数卡、贴合真实板框的 OpenSCAD 3D 外壳，以及上电自检固件与万用表排错指南，并用 `project_journey.json` 记录 S0–S8 每一步的状态与产物。

6. **独立制造包核验与官方 CLI 自发现闭环（M7）**：吸收 [`easyeda/easyeda-cli-skill`](https://github.com/easyeda/easyeda-cli-skill) 与 [`daishuge/pcb-skill`](https://github.com/daishuge/pcb-skill) 的最佳实践——新增多环境探测/运行模式检查/Source API 等待屏障、`gatepilot assert-netlist` 正反网表断言（空断言集按 `INCOMPLETE` 拦截）与 `gatepilot verify-gerber`（不依赖 EDA 自身报告，独立解析 RS-274X 与 Excellon，实测证明 `Via ⊂ PTH` 钻孔子集去重并交叉核对 `.eprj3` 尺寸、层数、BOM/CPL 及嘉立创免费打样券合规红线，附诚实 `blind_spots` 声明）。

---

## 二、总体架构

```text
.eprj3 / .esch2 / .epcb2 ──▶ [M1: eprj3_parser + eda_bridge (lceda-pro CLI / 自发现 / 等待屏障)]
                                        │
                                        ▼ (ProjectSnapshot JSON)
                             [M2: dfm_engine (G1~G5) + autofix 隔离写回 + RegressionDiff]
                                        │
                    ┌───────────────────┼───────────────────┐
                    ▼                   ▼                   ▼
      [M3: 单轮只读对抗审图]   [M7: assert-netlist]  [M4: MCU .h & 分步焊接表]
      (+ unverified_risks)    (& SCH/PCB 对账)              │
                    │                   │                   │
                    ▼                   ▼                   ▼
          benchmarks/runs/     [M7: verify-gerber]  examples/case03_handoff/
                               (独立 Gerber/钻孔子集去重/BOM-CPL)
```

M6 许愿式全链路在上述门禁内核前后各接一段（S0–S3 生成工程、S5–S8 交付成品）：

```text
一句话愿望 ──▶ [S0–S2 wish: design_spec / 三方案对比 / 器件预选 / project_journey.json]
                                        │
                                        ▼
               [S3 scaffold: 参数化板框 POLY + NPTH 安装孔 + format validate] ──▶ 用户在嘉立创 EDA 完善
                                        │
                                        ▼
               [S4 validate / check / fix / review  (即 M1–M3 门禁内核)]
                                        │
                    ┌───────────────────┼───────────────────┐
                    ▼                   ▼                   ▼
          [S5 bom-pack]         [S6 enclosure]       [S7–S8 handoff]
      立创 BOM + 打样参数卡    OpenSCAD 3D 外壳    .h + 自检固件 + 焊接/排错指南
```

详细数据流、双盲架构审查修订记录与 V3 格式契约请参阅 [`docs/architecture.md`](docs/architecture.md) 与 [`docs/adr_001_multi_model_arch_review.md`](docs/adr_001_multi_model_arch_review.md)。

---

## 三、目标验收表（Milestone & Acceptance Matrix）

> 注：研发里程碑编号为 `M1–M7`，扩展 DFM 门禁规则编号为 `G1–G5`。Python 运行时坚持**零第三方包依赖**（`pyproject.toml` `dependencies = []`），仅依赖本机已安装的嘉立创 EDA 桌面客户端执行原生校验。

| 里程碑 | 核心模块 | 量化验收标准 | 当前进度 |
| :---: | :--- | :--- | :---: |
| **M1** | **嘉立创 EDA CLI 桥接与 `.eprj3` 解析器** | 实质调用 `lceda-pro` CLI（`doctor`、`format validate`、会话与格式自发现），完整解析多 `DOCHEAD` + 增量 `ticket` V3 日志为 `ProjectSnapshot` JSON | **已完成**（`test_m1` 5/5 通过） |
| **M2** | **5 项确定性扩展 DFM 门禁（`G1–G5`）与闭环改版** | 量化检测 `G1–G5` 几何与 BOM 门禁，支持隔离工作副本 V3 增量写回、`lceda-pro format validate` 闭环校验与电气不变量验证 | **已完成**（`test_m2` 6/6 通过，经 Codex + Devin 双盲审查加固） |
| **M3** | **多模型独立交叉评审与多厂商基准测试** | 并发多模型审图、共识/分歧仲裁、幻觉检测与优雅降级；支持 19 家预设厂商并在 `benchmarks/runs/` 留存 `run_manifest.json` | **已完成**（`test_m3` 8/8 通过；5 大厂商/免费模型 3/3 全通） |
| **M4** | **软硬协同引脚头文件与分步焊接表生成** | 以 PCB `PAD_NET` 为真值交叉核对原理图，识别上下拉/分压比，输出可编译 `.h` 与 100% 器件位号分步焊接清单 | **已完成**（`test_m4` 3/3 通过，实板 15 GPIO + 46/46 器件 100% 覆盖） |
| **M5** | **通用 `SKILL.md` 与 ≥3 个可运行测试案例** | 提供跨宿主 Agent `SKILL.md`、完整端到端 `pytest` 单测与 3 个全部通过 `lceda-pro format validate` 的 `.eprj3` 案例 | **已完成**（3 案例 0 格式错误 + `SKILL.md` + `test_m5` 端到端验证） |
| **M6** | **许愿式 S0–S8 全链路引擎（`wish` + `scaffold` + `bom-pack` + `enclosure` + 自检排错套件）** | 一句话需求 → 白话三方案对比与器件预选 → 通过 `format validate` 的参数化 `.eprj3` 起步工程 → 带防弹飞备件的立创 BOM 与打样参数卡 → 贴合真实板框的 OpenSCAD 外壳 → 上电自检固件与万用表排错指南，全程以 `project_journey.json` 追踪并设人机确认闸门 | **已完成**（4 组示例产物已落盘：`wish_demo` S3 工程 `format validate` 0 errors 并 4 角 M2 孔全部放置；case03 采购包 46 器件聚合 25 行 BOM；36 点真实轮廓外壳；自检固件 + 排错指南） |
| **M7** | **独立制造包核验、正反网表断言与官方 CLI 深度集成（吸收 `easyeda-cli-skill` + `pcb-skill`）** | 1) `eda_bridge` 多安装探测/双版本告警/`mode query`/`--code-file`/四级版本与等待屏障（`4.1.70`/`4.1.83`/`4.1.106`/`4.1.118`）；2) `verify-gerber` 独立 RS-274X + Excellon（`LZ`/`TZ`、`G85` 槽孔全几何）解析、`Via ⊂ PTH` 严格子集去重、Ucamco §6.5 板框公称尺寸、免费券红线（`jlc_rules`）与双向 1-to-1 孔位/孔径/槽型匹配（默认位置容差 `0.15 mm`、孔径容差下限 `0.05 mm`）；3) `assert-netlist` 正反/悬空断言与多子单元 SCH/PCB 对账；4) 单轮只读对抗评审（`unverified_risks` 隔离、`PASS+P0` 修正与法定人数保护） | **已完成**（默认公开测试套 `72 passed, 1 skipped`，含 `tests/fixtures/m7` 自含夹具与 [`examples/m7_verification/`](examples/m7_verification/) 三组实跑输出；开启 `LCEDA_TEST_REAL_ZC_DIR` 对 2 层参考板实测全量 `73 passed`：`Via 173 ⊂ PTH 225`、去重 `232` 孔、PTH `225/225` 与 NPTH `7/7` 双向 1-to-1 匹配、`extra=0`；并经 8 轮三模型独立代码审查全票 `PASS`） |

> 注：`M6` 是在 `M1–M5` 基础上新增的许愿式全链路扩展里程碑，其内部九个阶段编号为 `S0–S8`；`M7` 吸收社区优秀实战经验补齐「设计—门禁—导出后独立核验—交付」闭环。

---

## 四、快速安装与实操演示

> 环境要求：Python `>= 3.10`（纯标准库 **零第三方运行时依赖**，`pip install -e ".[dev]"` 仅安装开发测试工具 `pytest`/`Pillow`）、外部桌面客户端嘉立创 EDA 专业版 `>= v4.1.70`（已验证 `JLCEDA Pro 4.1.126.e878aa07`）。

```bash
git clone https://github.com/magnetpackk/LCEDA-GatePilot.git
cd LCEDA-GatePilot
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# Linux / macOS: source .venv/bin/activate
pip install -e ".[dev]"

# 运行全量自动化单元测试（涵盖 M1–M7；默认公开套无需任何本机私有路径，实测 72 passed, 1 skipped，唯一跳过项为需要外部参考板环境变量 LCEDA_TEST_REAL_ZC_DIR 的可选用例）
pytest -v

# 探测本机嘉立创 EDA CLI 桥接与可用模型厂商
gatepilot doctor
gatepilot vendors
```

---

## 五、≥3 个可运行测试案例与预期输出

所有案例均位于 [`cases/`](cases/)，且**全部经过真实 `lceda-pro format validate` 严格校验（`0 errors`）**。

| 案例目录 | 工程定位 | `format validate` | `gatepilot check` 实测结果 | 闭环验证能力 |
| :--- | :--- | :---: | :--- | :--- |
| [`cases/case01_typec_ldo_power`](cases/case01_typec_ldo_power) | 2 层电源与 3.0V LDO 基准子板（13 器件、297 走线、7 网络，`R3.1->VSYS` 使能） | `OK` (`0 errors`) | `CONDITIONAL_PASS`（`BLOCK=0`, `G2–G5=PASS`, `G1` 11 项封装告警） | `0 BLOCK` 放行基线案例（[`expected.json`](cases/case01_typec_ldo_power/expected.json)） |
| [`cases/case02_buggy_mcu_benchmark`](cases/case02_buggy_mcu_benchmark) | 精准注入 G1–G5 五类缺陷的多层 MCU 评测板 | `OK` (`0 errors`) | `BLOCK`（`BLOCK=3, WARN=19`，G1–G5 全检出） | 配合 [`bom_map.json`](cases/case02_buggy_mcu_benchmark/bom_map.json) 运行 `gatepilot fix` 后 `G5` 由 `CONDITIONAL_PASS` 修复为 **`PASS`**，`G1` 警告由 `18 -> 13`，副本仍通过 `format validate` |
| [`cases/case03_s31_voice_carrier_4layer`](cases/case03_s31_voice_carrier_4layer) | 真实 ESP32-S31 语音终端扩展底板（目录名沿用 `_4layer`，当前工程内电层 `use=false`、实测活跃铜层为 2 层；46 器件、173 过孔、934 走线、33 网络） | `OK` (`0 errors`) | `CONDITIONAL_PASS`（`BLOCK=0`, `G2–G5=PASS`） | 完整复现 15 个 GPIO 头文件（[`examples/case03_handoff/board_pins.h`](examples/case03_handoff/board_pins.h)）与 46/46 器件分步焊接表（[`examples/case03_handoff/soldering_checklist.md`](examples/case03_handoff/soldering_checklist.md)） |

一键复现三组案例：

```bash
# 1. 原生格式严格校验（应全部 ok=true, errors=0）
gatepilot validate cases/case01_typec_ldo_power
gatepilot validate cases/case02_buggy_mcu_benchmark
gatepilot validate cases/case03_s31_voice_carrier_4layer

# 2. DFM 门禁检查（case02 返回退出码 1 BLOCK）
gatepilot check cases/case01_typec_ldo_power
gatepilot check cases/case02_buggy_mcu_benchmark
gatepilot check cases/case03_s31_voice_carrier_4layer

# 3. 对 case02 执行安全隔离副本闭环修复与回归对比
gatepilot fix cases/case02_buggy_mcu_benchmark --out-dir ./tmp_case02_fixed --bom-map cases/case02_buggy_mcu_benchmark/bom_map.json

# 4. 对扩展底板 case03 生成可编译 C 引脚头文件与 100% BOM 分步焊接清单
gatepilot handoff cases/case03_s31_voice_carrier_4layer --out-dir ./tmp_case03_handoff --mcu U1 --template esp-idf --prefix ZC

# 5. 正反网表断言 + SCH/PCB 对账（含防短路反例与防空断言门禁）
gatepilot assert-netlist cases/case01_typec_ldo_power --assertions cases/case01_typec_ldo_power/netlist_assertions.json
gatepilot assert-netlist cases/case03_s31_voice_carrier_4layer --assertions cases/case03_s31_voice_carrier_4layer/netlist_assertions.json

# 6. 独立于 EDA 校验导出的 Gerber ZIP、钻孔子集去重与 BOM/CPL（使用仓内公开夹具可直接复现，见 examples/m7_verification/）
gatepilot verify-gerber tests/fixtures/m7/clean_2l_case01.zip --project cases/case01_typec_ldo_power --bom tests/fixtures/m7/clean_2l_case01_bom.csv
# 或指定您从 EDA 导出的 Gerber ZIP：
# gatepilot verify-gerber path/to/Gerber.zip --project cases/case03_s31_voice_carrier_4layer --bom path/to/BOM.csv
```

---

## 六、多厂商独立交叉评审与基准评测（含可复现记录）

工具内置 **19 家模型厂商预设**（`deepseek`、`qwen`、`glm`、`kimi`、`doubao`、`hunyuan`、`wenxin`、`minimax`、`yi`、`siliconflow`、`openrouter`、`openai`、`anthropic`、`gemini`、`ollama` 及本地隔离 Agent `codex_sol`、`devin_opus`、`devin_gemini`、`devin_swe`）。

### 1. 同版本同测试集跨厂商纯盲评矩阵（`v0_1_1_blind` + `v0_1_2_free_and_deepseek` + `v0_1_3_opencode_go_low`）

使用同一工具版本（`LCEDA-GatePilot v0.1.0` + `JLCEDA Pro 4.1.126.e878aa07`）与同一份逐字节锁定的工程卷宗 `dossier.md`（全部开启 `--blind` 隐去确定性 DFM 结论，并对 `case02` 收紧为严格 `["BLOCK"]`），在隔离沙箱中实测 Anthropic、Google、OpenAI、DeepSeek 官方、OpenCode Go（仅 `deepseek-v4.1-flash` 与免费模型）及 Devin 免费 `SWE` 家族。**全部失败与超时均忠实计入分母，历史档完整留存**：

| Vendor ID | 底层模型 / 渠道 | 实测批次 | 完成与均值耗时 | 虚构目标检出数 | `expected.json` 命中 | 盲评表现 |
| :--- | :--- | :--- | :---: | :---: | :---: | :--- |
| `deepseek_v4_chat` | `deepseek-chat`（DeepSeek 官方） | [`v0_1_2`](benchmarks/runs/v0_1_2_free_and_deepseek/summary.json) | 3/3，**`8.7s`** | **0** | **3/3 (`PASS`)** | 极速准确放行 `case01`/`case03` 并盲评拦截 `case02` (`BLOCK`) |
| `codex_sol` | `gpt-6.2-sol`（OpenAI / Codex） | [`v0_1_2`](benchmarks/runs/v0_1_2_free_and_deepseek/summary.json) | 3/3，`61.0s` | **0** | **3/3 (`PASS`)** | 精确输出 `PASS` / `BLOCK` / `BLOCK`，独立抓出 `case03` `J_LCD` 封装冲突 |
| `ocgo_iceman_free` | `iceman-contributor-free`（OpenCode Go Free） | [`v0_1_3`](benchmarks/runs/v0_1_3_opencode_go_low/summary.json) | 3/3，`90.1s` | **0** | **3/3 (`PASS`)** | 免费模型低思考档达成 3/3 全通过（`CONDITIONAL_PASS` / `BLOCK` / `BLOCK`） |
| `devin_opus` | `claude-opus-5-5-high`（Anthropic） | [`v0_1_1`](benchmarks/runs/v0_1_1_blind/summary.json) | 3/3，`137.9s` | **0** | **3/3 (`PASS`)** | 准确识别电源/热插拔/封装语义缺陷并盲评拦截 `case02` |
| `devin_gemini` | `gemini-4-neon-high`（Google） | [`v0_1_1`](benchmarks/runs/v0_1_1_blind/summary.json) | 3/3，`242.5s` | **0** | **3/3 (`PASS`)** | 三案全部盲评通过并零幻觉引用真实位号 |
| `ocgo_deepseek_v41_flash` | `deepseek-v4.1-flash`（OpenCode Go, `low`） | [`v0_1_3`](benchmarks/runs/v0_1_3_opencode_go_low/summary.json) | 2/3，`126.6s` | **0**（已完成 2 案） | `2/3` | `case01`/`case03` 通过；`case02` 大卷宗仍因 `CoT` 输出截断记 `PARSE_ERROR`（默认档 `v0_1_2` 为 `0/3`） |
| `ocgo_subq_savant_free` | `subq-savant-1.4-free`（OpenCode Go Free, `low`） | [`v0_1_3`](benchmarks/runs/v0_1_3_opencode_go_low/summary.json) | 2/3，`94.9s` | **0** | `2/3` | `case01`/`case03` 通过；`case02` 宽松给出 `CONDITIONAL_PASS` 未触发 `BLOCK`（默认档 `v0_1_2` 为 `0/3`） |
| `devin_swe_flash` | `swe-2-flash-high`（Cognition Free） | [`v0_1_2`](benchmarks/runs/v0_1_2_free_and_deepseek/summary.json) | 2/3，`182.9s` | **0**（已完成 2 案） | `2/3` | 通过 `case02` (`BLOCK`) 与 `case03` (`CONDITIONAL_PASS`)；`case01` 超时 `240s` |
| `devin_swe` | `swe-2-1-high`（Cognition Free） | [`v0_1_2`](benchmarks/runs/v0_1_2_free_and_deepseek/summary.json) | 0/3，`360s` 超时 | - | `0/3` | 重型思考在 `360s` 限额下超时，优雅降级并忠实计入分母 |

- **历史初测与勘误归档**：未修订前的非盲全量初测（[`v0_1_0_multi_vendor`](benchmarks/runs/v0_1_0_multi_vendor/summary.json)）记录为 `0/4`，完整勘误原因与闭环修补记录（包含 `case01` `R3.1->VSYS`、`case03` `J_LCD` 语义标注与 `board_pins.h` `200kΩ/100kΩ` 阻值解析修复）详见 [`benchmarks/ERRATA_v0_1_0.md`](benchmarks/ERRATA_v0_1_0.md)。

> **工程闭环价值实证**：除多模型交叉审图帮我们逆向检出 `case01` 子板 `R3.1` 悬空网络与 `case03` `J_LCD` 封装描述冲突外，基准运行过程中发现思考类模型（如 `deepseek-v4.1-flash`）在高思考档下容易在 `reasoning_content` 内耗尽输出预算，我们随即将默认值调优为 `max_tokens=8192` 并支持 OpenAI 兼容端点传 `reasoning_effort`（自动兼容降级），使多款免费/高性价比模型成功率显著提升。

### 2. 一键扩跑国产主流云端大模型 API

```bash
# 按需导出各家官方 API Key（程序内部对异常日志做密钥脱敏，绝不写入 manifest）
export DEEPSEEK_API_KEY="sk-..."
export DASHSCOPE_API_KEY="sk-..."
export ZHIPU_API_KEY="..."
export MOONSHOT_API_KEY="sk-..."

gatepilot bench \
  --cases cases/case01_typec_ldo_power cases/case02_buggy_mcu_benchmark cases/case03_s31_voice_carrier_4layer \
  --vendors deepseek,qwen,glm,kimi \
  --out-root benchmarks \
  --run-id domestic_cloud_bench \
  --blind \
  --max-workers 4
```

---

## 七、M6 许愿式 S0–S8 全链路造物：新增案例与 CLI 演示

### 1. 九阶段与对应命令

| 阶段 | 内容 | 命令 | 需用户确认 |
| :---: | :--- | :--- | :---: |
| S0–S2 | 需求澄清（5 项大白话提问）、经济/均衡/精致三方案对比、立创器件预选 | `gatepilot wish` | S1 方案拍板 |
| S3 | 参数化 `.eprj3` 起步工程 + 原理图蓝图/引脚规划 | `gatepilot scaffold` | - |
| S4 | 用户在 EDA 完善后执行投板门禁、隔离修复、多模型评审 | `validate` / `check` / `fix` / `review` | EDA 手工布线与 `G2/G3/G4` 铜皮修正 |
| S5 | 立创 BOM（焊接难度分级 + 防弹飞备件）、非电子件清单、打样参数卡 | `gatepilot bom-pack` | 采购前核对 |
| S6 | 贴合真实板框/孔位/边缘按键的 OpenSCAD 外壳 | `gatepilot enclosure` | - |
| S7–S8 | 零漂移 `.h`、上电自检固件、分步焊接表、万用表排错与总装验收 | `gatepilot handoff` | 通电前万用表防短路确认 |

### 2. 新增案例与产出示例

| 示例目录 | 对应阶段 | 关键产物 | 说明 |
| :--- | :---: | :--- | :--- |
| [`examples/wish_demo`](examples/wish_demo) | S0–S3 | [`architecture_options.md`](examples/wish_demo/architecture_options.md)、[`stage_s3/project`](examples/wish_demo/stage_s3/project)、[`project_journey.json`](examples/wish_demo/project_journey.json) | “桌面语音提醒小助手”一句话许愿 → 三方案白话对比卡（选定 `economy`）→ `usb_ldo` 起步工程 `54 x 82 mm`、4 角 M2 NPTH 孔全部放置、`format validate` 0 errors |
| [`examples/case03_bom_pack`](examples/case03_bom_pack) | S5 | [`lcsc_bom.csv`](examples/case03_bom_pack/lcsc_bom.csv)、[`pcb_order_card.md`](examples/case03_bom_pack/pcb_order_card.md)、[`shopping_list.md`](examples/case03_bom_pack/shopping_list.md) | 基于 `case03` 实板：46 颗器件聚合为 25 行 BOM、0 缺料，`beginner` 备件策略 |
| [`examples/case03_enclosure`](examples/case03_enclosure) | S6 | [`enclosure.scad`](examples/case03_enclosure/enclosure.scad)、[`enclosure_guide.md`](examples/case03_enclosure/enclosure_guide.md) | 36 点真实板框轮廓，外壳外尺寸 `52.50 x 79.50 x 20.20 mm`；自动识别 `U_MIC` 拾音孔、3 个侧按键开窗与拨动开关顶窗 |
| [`examples/case03_handoff`](examples/case03_handoff) | S7–S8 | [`board_pins.h`](examples/case03_handoff/board_pins.h)、[`bringup_selftest.c`](examples/case03_handoff/bringup_selftest.c)、[`soldering_checklist.md`](examples/case03_handoff/soldering_checklist.md)、[`troubleshooting_guide.md`](examples/case03_handoff/troubleshooting_guide.md) | 在原有头文件与焊接表之外，补充按键/ADC 分压/LED 上电自检骨架与“上电前防短路 + 五大故障决策树 + 总装验收”指南 |

### 3. 许愿式造物 CLI 演示脚本

```bash
# S0–S2：一句话许愿（先不带 --select 输出对比表；用户确认后带 --select 重跑锁定 S1）
gatepilot wish \
  --prompt "我想做一个桌面语音提醒小助手，支持锂电池和Type-C双供电、Wi-Fi联网、按键操作、新手可手焊，尺寸54x82mm并带M2安装孔" \
  --name WishVoiceDemo --out-dir ./tmp_wish
gatepilot wish --spec-json ./tmp_wish/design_spec.json --select economy --out-dir ./tmp_wish

# S3：生成参数化且通过 lceda-pro format validate 的 .eprj3 起步工程（自动回写 S3）
gatepilot scaffold --spec ./tmp_wish/design_spec.json --out-dir ./tmp_wish/stage_s3

# S4：在嘉立创 EDA 打开 ./tmp_wish/stage_s3/project 完善原理图/布线/铺铜并保存后，执行投板门禁、正反网表断言并签核 S4 指纹
gatepilot validate ./tmp_wish/stage_s3/project
gatepilot check ./tmp_wish/stage_s3/project
gatepilot assert-netlist ./tmp_wish/stage_s3/project --assertions path/to/netlist_assertions.json
gatepilot journey confirm --journey ./tmp_wish/project_journey.json --stage S4 --project ./tmp_wish/stage_s3/project --note "门禁全通过"

# S5–S8：先对导出 Gerber ZIP 做独立核验，再生成采购包/外壳/交接套件并由人工逐步 confirm
gatepilot verify-gerber path/to/Gerber.zip --project ./tmp_wish/stage_s3/project --bom path/to/BOM.csv
gatepilot bom-pack  ./tmp_wish/stage_s3/project --out-dir ./tmp_wish/stage_s5_bom --boards 2 --spare-mode beginner
gatepilot journey confirm --journey ./tmp_wish/project_journey.json --stage S5 --project ./tmp_wish/stage_s3/project --note "BOM与打样参数已核"
gatepilot enclosure ./tmp_wish/stage_s3/project --out-dir ./tmp_wish/stage_s6_enclosure --wall 2.0 --clearance 0.25
gatepilot handoff   ./tmp_wish/stage_s3/project --out-dir ./tmp_wish/stage_s7_handoff --template esp-idf
# 用户实测电源轨对 GND 无短路后确认 S8：
gatepilot journey confirm --journey ./tmp_wish/project_journey.json --stage S8 --project ./tmp_wish/stage_s3/project --note "通电前测阻正常"

# 对扩展底板 case03 复现 S5–S8 示例产物
gatepilot bom-pack  cases/case03_s31_voice_carrier_4layer --out-dir ./tmp_case03_bom
gatepilot enclosure cases/case03_s31_voice_carrier_4layer --out-dir ./tmp_case03_enclosure
gatepilot handoff   cases/case03_s31_voice_carrier_4layer --out-dir ./tmp_case03_handoff --mcu U1 --template esp-idf --prefix ZC
```

---

## 八、跨宿主 Agent `SKILL.md` 接入指南

仓库根目录 [`SKILL.md`](SKILL.md) 及 [`skills/lceda-gatepilot/SKILL.md`](skills/lceda-gatepilot/SKILL.md) 遵循通用 Agent Skills 规范，可直接安装或链接至 Claude Code、Codex CLI、Antigravity、Cursor、OpenCode、Gemini CLI 等任意支持 `SKILL.md` 的 AI 编码助手中，赋予其嘉立创 EDA 投板质检、隔离改版、多模型评审与软硬协同交接技能。

本仓库提供两份互补的技能，建议一并安装：

| 技能 | 路径 | 适用入口 |
| :--- | :--- | :--- |
| `lceda-gatepilot` | [`SKILL.md`](SKILL.md)（与 [`skills/lceda-gatepilot/SKILL.md`](skills/lceda-gatepilot/SKILL.md) 内容同步） | 全部子命令速查 + **双入口路由**：入口 A 已有 `.eprj3` 工程投板门禁与交付（S4–S8）；入口 B 从零许愿造物时转交下一技能 |
| `lceda-wish-to-hardware` | [`skills/lceda-wish-to-hardware/SKILL.md`](skills/lceda-wish-to-hardware/SKILL.md) | S0–S8 许愿式全链路：5 项大白话提问清单、S1/S4/S5/S8 人机闸门、`project_journey.json` 状态机追踪与完整命令链 |

接入方式：完整跨宿主安装脚本与四技能协同说明见 [`skills/README.md`](skills/README.md)；将 `skills/` 下两个目录整体复制或软链接到宿主 Agent 的技能目录（例如全局 `~/.agents/skills/`、项目级 `.claude/skills/` 等）即可，Agent 会依据 frontmatter 的 `description` 自动选择技能。

> 参赛提交核对清单、可直接粘贴的提交表单文本与评审材料索引请参阅 [`docs/competition_submission.md`](docs/competition_submission.md)。

---

## 九、已知能力边界

- 依赖本机 `lceda-pro` CLI 对工程目录下的 `.esch2`/`.epcb2`/`.epan2` 执行原生格式校验（遇到同时触发 `BLOCK` 与 `INCOMPLETE` 时优先返回 `1 BLOCK`）；当前嘉立创 EDA CLI 不直接提供 SPICE 仿真、高速 SI/PI 电磁场求解与热仿真，本工具对电源压降、退耦电容距离与 Strapping 的提示定位为“基于实板网表与拓扑上下文的 AI 辅助工程风险预警”。
- 对需挪动铜皮走线/过孔/NPTH 钻孔位置的阻断项（`G2` 过孔至阻焊间距 `<0.08mm`、`G3` 铜线侵入 RF 禁止区、`G4` NPTH 孔边破铜），`autofix` 刻意拒绝静默改铜，坚持交由工程师在编辑器内人工确认后再重新签核。
- `M6` 的 `scaffold` 基于两套内置基座模板（`usb_ldo` / `esp32_carrier`）参数化重写板框与安装孔，并不会根据需求自动绘制原理图或自动布线；S4 的原理图完善、布局布线与铺铜仍需用户在嘉立创 EDA 中完成。`wish` 的器件预选来自内置 `wish_catalog.json` 精选库，`bom-pack` 输出的 11 列 `lcsc_bom.csv` 为兼容既有 M6 自动化测试保持固定表头（`--boards > 1` 时其“单板用量”列实际为总需求基础量 `base_qty`，单板量请查看 `shopping_list.md`“单板”列）；`enclosure` 的拾音孔/侧按键/接口识别基于位号与封装关键字启发式，打印前请先用 OpenSCAD 预览核对。
- `M7` 的 `verify-gerber` 坚持零第三方依赖纯标准库实现，完整覆盖图层齐全性、Excellon (`LZ`/`TZ`/`G85` 槽孔全几何) 子集去重、Ucamco §6.5 板框公称尺寸、双向 1-to-1 孔位/孔径/槽型对齐（默认位置容差 `0.15 mm`、孔径容差下限 `0.05 mm`）以及免费打样红线（`jlc_rules`，快照 `JLC-CN-2026-12`，标为 `ESTIMATE`），未支持的 Gerber/Excellon 指令（如 `G91`/`G74`/`ICI,ON`/`%LPC`/`%SR`/未定义刀具/极小异常孔径/去重合并后仍存在未声明 `;TYPE=` 的钻孔）直接按 `INCOMPLETE`（退出码 `2`；若同时存在 `BLOCK` 项则总判 `1 BLOCK`）阻断；由于未执行全像素光栅化，%LPC 负片挖空几何与亚像素铜皮净距仍列入 `blind_spots` 供人工复核，且工具**严禁自动下单、自动批复弹窗或提交付款**。
- `case03_s31_voice_carrier_4layer` 为仓内随附的教学演示工程（目录名沿用 `_4layer`，当前工程内电层 `use=false`、实测活跃铜层为 Top/Bottom 2 层）；另外支持通过环境变量 `LCEDA_TEST_REAL_ZC_DIR` 对 2 层独立参考板（`Muse S31 Asuka ZeroCarrier`）进行只读验证，默认公开 `pytest` 测试套不依赖任何本机私有路径（其中真实工程原生格式校验用例需本机已安装 `lceda-pro` CLI）。

`#嘉立创EDA AI生态热身赛`
