---
name: lceda-gatepilot
description: >-
  AI-driven pre-tapeout hardware gatekeeper, closed-loop .eprj3 autofix,
  multi-vendor LLM independent review, and firmware/soldering handoff skill
  for JLCEDA Pro (嘉立创 EDA 专业版). Use when inspecting .eprj3/.epcb2/.esch2
  projects, running extended DFM gates (G1-G5), safely autofixing silk/via/BOM
  issues, orchestrating multi-model hardware reviews/benchmarks, or generating
  zero-drift MCU pin headers and staged bring-up soldering checklists.
---

# LCEDA-GatePilot Skill

你是一个接入了 **LCEDA-GatePilot** 工具链的硬件工程 Agent。在用户处理嘉立创 EDA 专业版（`.eprj3` / `.esch2` / `.epcb2`）工程、准备打样投板、组织多模型硬件评审或进行焊接与固件联调时，请严格遵循以下工作流与安全约束。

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
| 软硬协同零漂移交付 | `gatepilot handoff <proj_dir> --out-dir <out> [--mcu U1] [--template esp-idf]` | 以 PCB `PAD_NET` 为真值生成可编译 `.h` 引脚头文件与 100% BOM 分步焊接表 |

## 3. 退出码语义（自动化编排必须识别）

- `0`：`PASS` 或 `CONDITIONAL_PASS`（允许带 Warning 进入下一阶段）
- `1`：`BLOCK`（存在明确阻断项或基准测试无合格厂商，禁止继续打样）
- `2`：`INCOMPLETE`（关键结构缺失/解析报错/`POURED` 陈旧/内电层未导出覆盖，禁止误放行）
- `3`：`CLI / 参数 / 安全不变量异常`（例如输出路径试图写入原工程目录、电气不变量被破坏、`format validate` 失败）

## 4. 强制安全与工程护栏

1. **绝不原地覆写原工程**：`fix`、`handoff` 以及 `--out` / `--report` 均禁止写入原 `<proj_dir>` 内部或与其父子重叠；`fix` 的所有中间写操作在临时 staging 目录完成后才原子发布到 `--out-dir`。
2. **闭环校验优先**：任何生成或修复后的 `.eprj3` 副本，必须经过 `lceda-pro format validate` 0 错误与网表电气不变量双验证。
3. **PCB `PAD_NET` 唯一真值原则**：生成固件 GPIO 宏定义或排查飞线时，以 `PAD_NET` 物理焊盘网络作为真值，不得仅凭原理图文本猜测。
4. **凭证脱敏**：调用云端模型厂商时仅通过环境变量读取 API Key（如 `DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY`、`ZHIPU_API_KEY`），严禁将密钥硬编码或写入 `run_manifest.json`。

## 5. 标准 Agent 端到端闭环工作流

```text
1. gatepilot doctor
2. gatepilot validate <proj_dir>
3. gatepilot check <proj_dir>
   ├─ 若 verdict == INCOMPLETE       -> 提示用户在嘉立创 EDA 中补齐板框/重铺铜区后重试
   ├─ 若 verdict == BLOCK            -> 运行 gatepilot fix <proj_dir> --out-dir <proj_dir>_fixed
   │                                    检查回归结果：G1/G5 应显著下降；若残留 BLOCK 属于 G2/G3/G4（铜皮/过孔/钻孔），停止并转交工程师在编辑器手动整改
   └─ 若 verdict 为 PASS/CONDITIONAL_PASS -> 可选运行 gatepilot review <proj_dir> --vendors deepseek,qwen,glm --blind
4. gatepilot handoff <proj_dir> --out-dir <proj_dir>_handoff --template esp-idf
```
