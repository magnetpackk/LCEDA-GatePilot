# LCEDA-GatePilot：面向嘉立创 EDA 专业版的投板门禁、闭环改版与软硬协同 AI Agent

`#嘉立创EDA AI生态热身赛`

**LCEDA-GatePilot** 是一款直接面向**嘉立创 EDA 专业版 CLI（`lceda-pro`，已实测 `JLCEDA Pro 4.1.126.e878aa07`，最低兼容 `>= v4.1.70`）**与 **`.eprj3` 文件夹化 V3 工程**的硬件开发闭环 Agent 工具链。它聚焦打样前后的“最后一公里”，将确定性几何质检、隔离副本闭环改版、多厂商大模型交叉审图与零漂移软硬协同交付串联成一条可复现、可审计、跨 AI 宿主的自动化工作流。

---

## 一、解决的核心痛点

1. **传统 DRC 盲区拦截**：自动检测丝印压焊盘（`G1`）、过孔距阻焊开窗过近（`G2`）、RF 天线区多层净空与 `POURED` 填充侵入（`G3`）、非金属化孔（`NPTH`）孔边铜距不足（`G4`）及 BOM 立创商城 `C` 料号与原理图一致性（`G5`），并对缺板框/未重铺铜/`PLANE` 内电层实施 fail-closed `INCOMPLETE`（退出码 `2`）拦截。
2. **隔离副本闭环改版**：所有自动改版操作仅在临时 staging 目录完成后原子发布至独立 `--out-dir`（严禁覆写原工程），按 V3 `DOCHEAD` 作用域与递增 `ticket` 精准写回，并强制运行 `lceda-pro format validate` 0 错误校验、网表/非目标电气不变量检查及回归对比（`RegressionDiff`）。
3. **多模型独立评审与语义互补**：基于确定性工程卷宗（支持 `--blind` 盲评），并发调度多厂商模型独立审图，输出 `(category, target)` 共识/分歧仲裁、虚构位号幻觉检测与单厂商失败计入分母的客观评测。实测表明多模型交叉审图可有效捕获纯几何 DRC 无法识别的“BOM 描述 vs 物理封装不匹配”等高价值语义问题。
4. **零漂移软硬协同交付**：以 PCB `PAD_NET` 为唯一真值并交叉核对原理图，自动识别无源上下拉与电阻分压网络（例如 `200k/100k -> 3.0x`），输出带工程 SHA-256 指纹的可编译 `.h` 头文件（`esp-idf` / `stm32-hal` / `arduino`）与 **100% 器件位号覆盖**的分阶段焊接核对清单。

---

## 二、总体架构

```text
.eprj3 / .esch2 / .epcb2 ──▶ [M1: eprj3_parser + eda_bridge (lceda-pro CLI)]
                                        │
                                        ▼ (ProjectSnapshot JSON)
                             [M2: dfm_engine (G1~G5) + autofix 隔离写回 + RegressionDiff]
                                        │
                    ┌───────────────────┴───────────────────┐
                    ▼                                       ▼
      [M3: 多模型并发评审 & 仲裁]                [M4: MCU .h 头文件 & 100% 分步焊接表]
      (19 家内置预设 / 本地 CLI 隔离沙箱)                    │
                    │                                       │
                    ▼                                       ▼
          benchmarks/runs/<run_id>/             examples/case03_handoff/
```

详细数据流、双盲架构审查修订记录与 V3 格式契约请参阅 [`docs/architecture.md`](docs/architecture.md) 与 [`docs/adr_001_multi_model_arch_review.md`](docs/adr_001_multi_model_arch_review.md)。

---

## 三、目标验收表（Milestone & Acceptance Matrix）

> 注：研发里程碑编号为 `M1–M5`，扩展 DFM 门禁规则编号为 `G1–G5`。

| 里程碑 | 核心模块 | 量化验收标准 | 当前进度 |
| :---: | :--- | :--- | :---: |
| **M1** | **嘉立创 EDA CLI 桥接与 `.eprj3` 解析器** | 实质调用 `lceda-pro` CLI（`doctor`、`format validate`、会话与格式自发现），完整解析多 `DOCHEAD` + 增量 `ticket` V3 日志为 `ProjectSnapshot` JSON | **已完成**（`test_m1` 5/5 通过） |
| **M2** | **5 项确定性扩展 DFM 门禁（`G1–G5`）与闭环改版** | 量化检测 `G1–G5` 几何与 BOM 门禁，支持隔离工作副本 V3 增量写回、`lceda-pro format validate` 闭环校验与电气不变量验证 | **已完成**（`test_m2` 6/6 通过，经 Codex + Devin 双盲审查加固） |
| **M3** | **多模型独立交叉评审与多厂商基准测试** | 并发多模型审图、共识/分歧仲裁、幻觉检测与优雅降级；支持 19 家预设厂商并在 `benchmarks/runs/` 留存 `run_manifest.json` | **已完成**（`test_m3` 7/7 通过 + 4 模型家族 12 次实跑存档） |
| **M4** | **软硬协同引脚头文件与分步焊接表生成** | 以 PCB `PAD_NET` 为真值交叉核对原理图，识别上下拉/分压比，输出可编译 `.h` 与 100% 器件位号分步焊接清单 | **已完成**（`test_m4` 3/3 通过，实板 15 GPIO + 46/46 器件 100% 覆盖） |
| **M5** | **通用 `SKILL.md` 与 ≥3 个可运行测试案例** | 提供跨宿主 Agent `SKILL.md`、完整端到端 `pytest` 单测与 3 个全部通过 `lceda-pro format validate` 的 `.eprj3` 案例 | **已完成**（3 案例 0 格式错误 + `SKILL.md` + `test_m5` 端到端验证） |

---

## 四、快速安装与实操演示

> 环境要求：Python `>= 3.10`、嘉立创 EDA 专业版桌面客户端 `>= v4.1.70`（已验证 `JLCEDA Pro 4.1.126.e878aa07`）。

```bash
git clone <your-repo-url>
cd LCEDA-GatePilot
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# Linux / macOS: source .venv/bin/activate
pip install -e ".[dev]"

# 运行全量自动化单元测试（涵盖 M1–M5 及真实工程 CLI 校验）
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
| [`cases/case03_s31_voice_carrier_4layer`](cases/case03_s31_voice_carrier_4layer) | 真实 4 层 ESP32-S31 语音终端扩展底板（46 器件、173 过孔、934 走线、33 网络） | `OK` (`0 errors`) | `CONDITIONAL_PASS`（`BLOCK=0`, `G2–G5=PASS`） | 完整复现 15 个 GPIO 头文件（[`examples/case03_handoff/board_pins.h`](examples/case03_handoff/board_pins.h)）与 46/46 器件分步焊接表（[`examples/case03_handoff/soldering_checklist.md`](examples/case03_handoff/soldering_checklist.md)） |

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

# 4. 对真实 4 层板 case03 生成可编译 C 引脚头文件与 100% BOM 分步焊接清单
gatepilot handoff cases/case03_s31_voice_carrier_4layer --out-dir ./tmp_case03_handoff --mcu U1 --template esp-idf --prefix ZC
```

---

## 六、多厂商独立交叉评审与基准评测（含可复现记录）

工具内置 **19 家模型厂商预设**（`deepseek`、`qwen`、`glm`、`kimi`、`doubao`、`hunyuan`、`wenxin`、`minimax`、`yi`、`siliconflow`、`openrouter`、`openai`、`anthropic`、`gemini`、`ollama` 及本地隔离 Agent `codex_sol`、`devin_opus`、`devin_gemini`、`devin_swe`）。

### 1. 同版本同测试集多模型家庭实测结果（`v0_1_0` 初测 → `v0_1_1_blind` 盲评复测）

使用同一工具版本（`LCEDA-GatePilot v0.1.0` + `JLCEDA Pro 4.1.126.e878aa07`）与同一份结构化工程卷宗 `dossier.md`（由 SHA-256 锁定各厂商输入逐字节一致；`v0_1_1_blind` 开启 `--blind` 隐去确定性 DFM 结论，并对 `case02` 收紧为仅允许 `BLOCK`），在本地隔离空沙箱中实测三大独立模型家族。全部日志（含初测 [`v0_1_0_multi_vendor`](benchmarks/runs/v0_1_0_multi_vendor/summary.json) 与勘误 [`ERRATA_v0_1_0.md`](benchmarks/ERRATA_v0_1_0.md)）均完整留存，超时及分歧一律计入分母：

#### A. 纯盲评复测汇总（[`v0_1_1_blind`](benchmarks/runs/v0_1_1_blind/summary.json)，`--blind --timeout 360`：**2 / 3 厂商全案达标**）

| Vendor ID | 底层模型（独立家族） | 完成与均值耗时 | 幻觉率（虚构位号） | `expected.json` 命中 | 盲评表现 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `devin_opus` | `claude-opus-5-5-high` (Anthropic) | 3/3 完成，`137.9s` | **0 / 3 案均 0** | **3/3 (`PASS`)** | 准确放行 `case01`、盲评拦截 `case02` (`BLOCK`)，并独立指出 `case03` `J_LCD`/`U_MIC` 封装语义冲突 |
| `devin_gemini` | `gemini-4-neon-high` (Google) | 3/3 完成，`242.5s` | **0 / 3 案均 0** | **3/3 (`PASS`)** | 盲评准确分辨 `case01` (`PASS`)、`case02` (`BLOCK`) 与 `case03` (`CONDITIONAL_PASS`/`BLOCK`) |
| `codex_sol` | `gpt-6.2-sol` (OpenAI) | 3/3 完成，`61.2s` | **0 / 3 案均 0** | `2/3` | 三案结论分别精准给出 `PASS` / `BLOCK` / `BLOCK`；仅因在干净板 `case01` 返回空 `findings: []` 被非空靶标规则判未命中 |

#### B. 早期非盲全量初测存档（[`v0_1_0_multi_vendor`](benchmarks/runs/v0_1_0_multi_vendor/summary.json)，`blind_mode=false, timeout=300s`：**0 / 4 达标**，完整保留）

- 在未修订前，4 厂商成绩为 `codex_sol` `1/3`（在 `case01` 精准抓出 `R3.1` 悬空 `ESP_3V3` 与 `case03` `J_LCD`）、`devin_opus` `2/3`、`devin_gemini` `2/3`（`case03` `300s` 超时，该超时用例不计幻觉率）、`devin_swe` `0/3`（均 `300s` 超时）。正是该轮失败客观倒逼修复了 `case01` 电路与 `case03` 语义标注，详见 [`benchmarks/ERRATA_v0_1_0.md`](benchmarks/ERRATA_v0_1_0.md)。

> **工程闭环案例**：除多模型帮我们发现测试子集缺线与语义封装错配外，Codex (`gpt-6.2-sol`) 终审还指出了 `board_pins.h` 注释中 `200kΩ/100kΩ` 曾被正则截断为 `20Ω/10Ω` 的隐蔽缺陷——我们在提交前已完成修复并通过回归测试复验（[`examples/case03_handoff/board_pins.h`](examples/case03_handoff/board_pins.h)）。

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

## 七、跨宿主 Agent `SKILL.md` 接入指南

仓库根目录 [`SKILL.md`](SKILL.md) 及 [`skills/lceda-gatepilot/SKILL.md`](skills/lceda-gatepilot/SKILL.md) 遵循通用 Agent Skills 规范，可直接安装或链接至 Claude Code、Codex CLI、Antigravity、Cursor、OpenCode、Gemini CLI 等任意支持 `SKILL.md` 的 AI 编码助手中，赋予其嘉立创 EDA 投板质检、隔离改版、多模型评审与软硬协同交接技能。

---

## 八、已知能力边界

- 依赖本机 `lceda-pro` CLI 进行 `.eprj3`/`.esch2`/`.epcb2` 原生格式校验；当前嘉立创 EDA CLI 不直接提供 SPICE 仿真、高速 SI/PI 电磁场求解与热仿真，本工具对电源压降、退耦电容距离与 Strapping 的提示定位为“基于实板网表与拓扑上下文的 AI 辅助工程风险预警”。
- 对需挪动铜皮走线/过孔/NPTH 钻孔位置的阻断项（`G2` 过孔至阻焊间距 `<0.08mm`、`G3` 铜线侵入 RF 禁止区、`G4` NPTH 孔边破铜），`autofix` 刻意拒绝静默改铜，坚持交由工程师在编辑器内人工确认后再重新签核。

`#嘉立创EDA AI生态热身赛`
