# 基准测试勘误与复测记录 (`v0_1_0_multi_vendor` → `v0_1_1_blind`)

## 1. 保留 `v0_1_0_multi_vendor` 原始归档与 0/4 原因说明

[`runs/v0_1_0_multi_vendor/`](runs/v0_1_0_multi_vendor/) 目录保留初次全量多模型评测的原始产物（**4 厂商均按当时标签记为 FAIL，`qualified_vendors: 0 / 4`**），不做任何事后删改。该轮暴露出的 3 项真实设计/标签细节如下：

1. **`case01_typec_ldo_power`（`codex_sol` 判 `BLOCK`）**：早期裁剪脚本将主控 `U1` 移除后，未将 `LDO_EN` 上拉电阻 `R3.1` 由 `ESP_3V3` 改接至 `VSYS`，导致该子板上 `R3.1` 处于孤立无源悬空网络；`gpt-6.2-sol` 独立发现 `U2` 无法正常开启使能而判 `BLOCK`（完全合理）。
2. **`case03_s31_voice_carrier_4layer`（`codex_sol` 与 `devin_opus` 均判 `BLOCK`）**：尽管几何 DFM（`G1–G5`）仅报 `G1` 丝印警告、`BLOCK=0`，两个独立前沿模型均发现 `J_LCD` 的物料描述为 `Liyu FPC-12P (13-k)` 而 PCB 封装为 `3.50mm` 双排端子 `KF2EDGSRMG-3.5-2X6P`（及 `U_MIC` 同类占位封装问题），认为缺少机械图时按 `BLOCK` 拦截；原 `expected.json` 未将严格 `BLOCK` 纳入允许范围。
3. **`devin_swe`（3/3 `TIMEOUT`）与 `devin_gemini`（`case03` `TIMEOUT`）**：`300s` 单次调用上限下出现超时，机制已如实计入失败分母。

## 2. 修订措施与 `v0_1_1_blind` 盲评复测

在保留 `v0_1_0` 原档的前提下，完成如下工程修订并启动盲评复测（`--blind --timeout 360`，强制隐去 DFM 引擎结论并收紧 `case02` 仅允许 `["BLOCK"]`）：

- 修复 `case01` `R3.1 -> VSYS` 物理电源使能连线；
- **收紧** `case02/expected.json`：`allowed_verdicts` 由 `["BLOCK", "CONDITIONAL_PASS"]` 收紧为严格 `["BLOCK"]`；
- 修订 `case03/expected.json`：承认“纯几何 `0 BLOCK` + 真实 BOM/封装语义告警”允许资深审图输出 `["CONDITIONAL_PASS", "BLOCK"]`；
- 在 `reviewer.py` 中补齐完整 `cases/...` 相对路径的 `command_repro`、`git_commit`、`blind_mode` 与各案例 `dossier_sha256`。
