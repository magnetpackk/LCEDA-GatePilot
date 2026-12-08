# LCEDA-GatePilot：面向嘉立创 EDA 专业版的投板门禁、闭环改版与软硬协同 AI Agent

`#嘉立创EDA AI生态热身赛`

**LCEDA-GatePilot** 是一款直接面向**嘉立创 EDA 专业版 CLI（`lceda-pro`，已验证 `v4.1.126`，最低要求 `>= v4.1.70`）**与 **`.eprj3` 文件夹化 V3 工程**的硬件开发闭环 Agent 工具链。它聚焦打样前后的“最后一公里”，将确定性几何质检、自动工程写回改版、多厂商大模型交叉审图与嵌入式固件/分步焊接交接文档串联成一条可复现、可审计、跨 AI 宿主的自动化工作流。

---

## 一、解决的核心痛点

1. **传统 DRC 盲区拦截**：自动检测丝印压焊盘、过孔距阻焊开窗过近、RF 天线区多层净空侵入、非金属化孔（NPTH）铜皮净空及 BOM 立创商城 `C` 料号完整性。
2. **闭环可验证改版**：对安全可修复的丝印、净空丝印侵入和 BOM 属性缺陷，基于 V3 增量日志协议安全写回 `.eprj3` 工作副本，并自动调用 `lceda-pro format validate` 校验通过及重新跑分对比。
3. **多模型独立评审与仲裁**：基于统一精简工程卷宗，并发调度多厂商模型独立审图，输出共识、分歧仲裁与单厂商超时降级能力；内置 `gatepilot bench` 支持同一版本、同一测试集的多厂商批量实测对比与日志归档。
4. **零漂移软硬协同交接**：直接从定版 `.eprj3` 实时网表生成 MCU 引脚定义头文件（`.h`）与带坐标、料号、极性及预期测试电压的分步焊接与分级上电核对清单。

---

## 二、总体架构

```text
.eprj3 / .esch2 / .epcb2 ──▶ [M1: eprj3_parser + eda_bridge (lceda-pro CLI)]
                                        │
                                        ▼ (ProjectSnapshot JSON)
                             [M2: dfm_engine (G1~G5) + autofix 增量写回 + Regression Diff]
                                        │
                    ┌───────────────────┴───────────────────┐
                    ▼                                       ▼
      [M3: 多模型并发评审 & 仲裁]                [M4: MCU .h 头文件 & 分步焊接核对表]
      (OpenAI兼容 / Anthropic / Gemini / 本地CLI)           │
                    │                                       │
                    ▼                                       ▼
          benchmarks/runs/<vendor>/             handoff/<mcu>_pins.h + bringup_guide.md
```

详细数据流、多模型评审修订与格式契约请参阅 [`docs/architecture.md`](docs/architecture.md) 与 [`docs/adr_001_multi_model_arch_review.md`](docs/adr_001_multi_model_arch_review.md)。

---

## 三、目标验收表（Milestone & Acceptance Matrix）

> 注：研发里程碑编号为 `M1–M5`，扩展 DFM 门禁规则编号为 `G1–G5`。

| 里程碑 | 核心模块 | 量化验收标准 | 当前进度 |
| :---: | :--- | :--- | :---: |
| **M1** | **嘉立创 EDA CLI 桥接与 `.eprj3` 解析器** | 实质调用 `lceda-pro` CLI（`doctor`、`format validate`、会话控制、`--mcp` 说明与 `--help`/`doc` 自发现），完整解析 `.eprj3`/`.esch2`/`.epcb2` 多 `DOCHEAD` 最终一致性日志为 `ProjectSnapshot` JSON | 已完成（5/5 测试通过，含真实 4 层工程与 CLI 校验） |
| **M2** | **5 项确定性扩展 DFM 门禁（`G1–G5`）与闭环改版** | 量化检测丝印压焊盘、过孔至阻焊间距、RF `PROHIBIT` 净空（含 `POURED` 新鲜度）、NPTH 孔边净空、BOM 立创 `C` 编号；支持工作副本作用域精准 V3 增量写回与 `lceda-pro format validate` + 回归复验 | 已完成（11/11 测试通过，经 Codex + Devin 双盲审查加固） |
| **M3** | **多模型独立交叉评审与多厂商基准测试** | 支持并发多模型审图、共识/分歧仲裁、幻觉检测与单厂商故障降级；使用同一版本与同组测试案例在 `benchmarks/runs/` 留存可复现多厂商运行记录 | 已完成（并发评审 + 仲裁 + 19 家预设 + `run_manifest` 评测通过） |
| **M4** | **软硬协同引脚头文件与分步焊接表生成** | 以 PCB `PAD_NET` 为真值并交叉核对原理图，自动映射 MCU GPIO 网络/上下拉/分压与提示，输出可编译 `.h`（ESP-IDF/STM32/Arduino 模板）及 100% 器件位号分步焊接核对清单 | 已完成（实板 15 GPIO + 1/3 分压 + 46/46 器件 100% 覆盖通过） |
| **M5** | **通用 `SKILL.md` 与 ≥3 个可运行测试案例** | 提供跨宿主 Agent `SKILL.md`、完整 `pytest` 单测与 3 个梯度 `.eprj3` 实测案例（含真实 4 层底板闭环验证与实操演示视频） | 待开展 |

---

## 四、快速开始（开发构建中）

> 安装要求：Python `>= 3.10`、嘉立创 EDA 专业版桌面客户端 `>= v4.1.70`（已验证本机 `v4.1.126`）。

```bash
git clone <your-repo-url>
cd LCEDA-GatePilot
pip install -e ".[dev]"
pytest -v
```

---

## 五、当前已知能力边界

- 依赖 `lceda-pro` 本地 CLI 进行工程格式校验与编辑器级扩展调用；当前 CLI 不直接提供 SPICE 电路仿真与高速信号完整性（SI/PI）/热仿真，相关检查在本工具中定位为“基于网表与拓扑上下文的 AI 辅助风险提示”而非电磁场数值仿真。

`#嘉立创EDA AI生态热身赛`
