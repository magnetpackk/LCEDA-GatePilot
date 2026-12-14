# M7 公开可复现核验示例（`examples/m7_verification`）

本目录收录 **M7 阶段**（吸收 [`easyeda/easyeda-cli-skill`](https://github.com/easyeda/easyeda-cli-skill) 与 [`daishuge/pcb-skill`](https://github.com/daishuge/pcb-skill) 工程实战）的 3 组公开实测输出，**不依赖任何本机私有工程或外部下载文件**，评委与开发者可在仓库根目录直接复现。

---

## 一、输出文件与核验要点

| 文件 | 对应命令 | 实测结论 | 关键核验数据 |
| :--- | :--- | :---: | :--- |
| [`case01_netlist_assert.json`](case01_netlist_assert.json) | `gatepilot assert-netlist` (`case01`) | **`PASS`** (`rc=0`) | 15/15 条正反断言通过（含 4 条短路互斥反例、2 条悬空引脚本确认与 13/13 SCH/PCB 器件对账） |
| [`case03_netlist_assert.json`](case03_netlist_assert.json) | `gatepilot assert-netlist` (`case03`) | **`PASS`** (`rc=0`) | 27/27 条断言通过（7 条互斥反例 + 15 个 ESP32-S31 GPIO 焊盘精准绑定 + 46/46 器件属性零差异） |
| [`case01_gerber_verify.json`](case01_gerber_verify.json) | `gatepilot verify-gerber` (`case01`) | **`PASS`** (`rc=0`) | 2 层 `48.0 x 75.0 mm`、`Drill_PTH_Through_Subset.DRL` (3 孔) ⊂ `Drill_PTH_Through.DRL` (5 孔) 去重后 5/5 双向 1-to-1 精准对齐、`clean_2l_case01_bom.csv` UTF-16 TAB 7 行 13 位号零缺漏、`jlc_free_envelope.eligible_geometry=true` |

---

## 二、一键复现命令

在 `LCEDA-GatePilot` 仓库根目录（激活虚拟环境或使用 `python -m lceda_gatepilot.cli`）运行：

```bash
# 1. case01 电源子板正反网表断言 + SCH/PCB 对账
gatepilot assert-netlist cases/case01_typec_ldo_power \
  --assertions cases/case01_typec_ldo_power/netlist_assertions.json

# 2. case03 ESP32-S31 语音扩展底板正反网表断言 + GPIO 与电源轨校验
gatepilot assert-netlist cases/case03_s31_voice_carrier_4layer \
  --assertions cases/case03_s31_voice_carrier_4layer/netlist_assertions.json

# 3. 独立 Gerber / Excellon 钻孔子集去重 / BOM 交叉对账（纯标准库零依赖）
gatepilot verify-gerber tests/fixtures/m7/clean_2l_case01.zip \
  --project cases/case01_typec_ldo_power \
  --bom tests/fixtures/m7/clean_2l_case01_bom.csv
```
