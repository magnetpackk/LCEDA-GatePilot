# 「嘉立创EDA AI驱动硬件开发工具生态热身赛」作品提交指南与表单文本

> 赛事主页：<https://oshwhub.com/activities/ai-hardware-tool-ecosystem>  
> 仓库地址：<https://github.com/magnetpackk/LCEDA-GatePilot>

---

## 一、参赛交付红线自查表

| 检查项 | 赛制硬要求 | 本仓库现状 |
| :--- | :--- | :--- |
| **必填话题标签** | `README.md` 与演示视频简介/标题均须包含 `#嘉立创EDA AI生态热身赛` | 已核验 [`README.md`](../README.md) 首尾保留该标签 |
| **立项目标完成度（AI 交叉核对）** | 立项目标与仓库代码、运行记录、测试结果、简述须一一对应（≥ 80%） | 已覆盖原定 `M1–M5` 100%，并超额扩展 `M6`（S0–S8 全链路）与 `M7`（独立 Gerber/网表断言） |
| **多厂商模型兼容性加分** | 同版本 + 同测试样例跨厂商实测，失败/超时计入分母，留存命令与记录 | 已完整归档于 [`benchmarks/runs/`](../benchmarks/runs/)，含 9 模型跨厂商纯盲评矩阵 |
| **跨机可复现与无运行时依赖** | 评委机直接 clone 后可执行 `pytest` 与公开示例 | 已消除所有硬编码私有路径；`pyproject.toml` `dependencies = []`（纯 Python 标准库） |
| **隐私与安全卫生** | 严禁提交 API Key、个人隐私绝对路径、严禁自动下单付款 | 仓库全量扫描零个人绝对路径、零真实密钥；`SKILL.md` 强制安全覆写禁止自动下单 |

---

## 二、提交作品表单可直接复制内容

### 1. 项目名称
```text
LCEDA-GatePilot
```
> 注：与立项审核名称、GitHub 仓库名、CLI 命令 `gatepilot` 完全一致。

### 2. GitHub 公开仓库地址
```text
https://github.com/magnetpackk/LCEDA-GatePilot
```

### 3. 立项目标完成情况简述（可直接粘贴）
```text
本项目已 100% 完成原定全部立项目标（M1–M5），并在此基础上超额完成 M6「许愿式 S0–S8 全链路硬件造物闭环」与 M7「独立制造包核验、正反网表断言及官方 CLI 深度集成（吸收 easyeda-cli-skill 与 pcb-skill 最佳实践）」。全仓库采用纯 Python 标准库实现（pyproject.toml dependencies = []，零第三方运行时依赖），经 8 轮三模型独立代码审查全票 PASS（0 P0 / 0 P1），默认公开自动化测试套 72 passed, 1 skipped（唯一跳过项为需外部参考板环境变量 LCEDA_TEST_REAL_ZC_DIR 的可选用例；启用参考板实测全量 73 passed），所有内置生成与测试工程均经本机嘉立创 EDA 专业版 CLI（JLCEDA Pro 4.1.126.e878aa07）实测验证：

1. M1 嘉立创 EDA CLI 桥接与 .eprj3 V3 解析器（已完成 100%）：
   深度封装 lceda-pro doctor、format validate、mode query、doc 渐进式查询、--code-file 长脚本通道与四级版本/持久化等待屏障（4.1.70/4.1.83/4.1.106/4.1.118），双版本共存自动阻断；完整实现多 DOCHEAD 作用域隔离与递增 ticket 日志重放，将 .esch2/.epcb2/.epan2 解析为标准化 ProjectSnapshot JSON（包含偏心焊盘 padOffset 旋转）。

2. M2 五项确定性扩展 DFM 门禁（G1–G5）与隔离副本闭环改版（已完成 100%）：
   量化检出丝印压焊盘（G1）、过孔距阻焊过近（G2）、RF 天线多层净空与 POURED 侵入（G3）、NPTH 孔边破铜（G4）及 BOM 立创 C 料号与原理图一致性（G5）；缺板框/陈旧铺铜/PLANE 内电层自动阻断（INCOMPLETE）。所有自动改版仅在隔离副本执行，强制通过 lceda-pro format validate（0 errors）、电气不变量检查与 RegressionDiff 对比，涉及改铜/移孔项交由人工确认。

3. M3 多厂商并发盲审与客观评测基准（已完成 100%）：
   内置 19 家模型厂商预设，基于确定性卷宗执行单轮只读对抗审图（含提示词注入边界、虚构位号幻觉检测、PASS+P0 一致性修正与 unverified_risks 隔离）。同版本同测试集跨厂商纯盲评（--blind）实测 9 款模型（覆盖 DeepSeek 官方、Codex GPT-6.2 Sol、Claude Opus 5.5、Gemini 4 Neon、OpenCode Go 免费模型与 DeepSeek V4.1 Flash、Cognition SWE 免费模型），全部失败与超时均如实计入分母，原始记录完整归档于 benchmarks/runs/（其中 5 款实现 3/3 全案零幻觉通过，并逆向捕获纯 DRC 漏检的 J_LCD 封装语义冲突）。

4. M4–M5 零漂移软硬协同交付与 3+ 真实案例（已完成 100%）：
   以 PCB PAD_NET 为唯一真值交叉核对原理图，自动识别分压比（如 200kΩ/100kΩ -> 3.0x），生成可编译 MCU 引脚头文件（esp-idf / stm32-hal / arduino）与 100% 器件位号覆盖的分步焊接核对表；随仓提供 3 个全部通过 format validate（0 errors）的 .eprj3 案例（case01 电源基线、case02 G1–G5 缺陷回归与修复验证、case03 真实 ESP32-S31 语音扩展底板）。

5. M6 超额扩展：许愿式 S0–S8 全链路造物闭环（已完成 100%）：
   面向非专业创客提供 gatepilot wish / scaffold / bom-pack / enclosure / handoff 与 project_journey.json 人机闸门状态机（S1 拍板、S4 门禁、S5 下单核对、S8 通电测阻安全确认），已落盘 4 组完整示例（含 0 错误起步工程、防弹飞备件立创 BOM 与打样参数抄写卡、提取 36 顶点真实板框的 OpenSCAD 参数化 3D 外壳、上电自检固件与万用表分段排错指南）。

6. M7 超额扩展：独立制造包核验与正反网表断言（已完成 100%）：
   - gatepilot assert-netlist：支持 must_connect / must_not_connect / must_be_open / pad_net_equals 四类正反断言（空断言集拦截 INCOMPLETE）及多子单元 SCH/PCB 对账，case01（15/15）与 case03（27/27）实测输出已落盘于 examples/m7_verification/；
   - gatepilot verify-gerber：纯标准库独立解析 RS-274X 与 Excellon（LZ/TZ/G85 槽孔全几何），基于 Kuhn 二分图匹配实证 Via ⊂ PTH 钻孔子集去重（Via 173 ⊂ PTH 225）、Ucamco §6.5 板框公称尺寸、免费打样券红线（JLC-CN-2026-12 ESTIMATE 口径）与 BOM/CPL 覆盖对账（公开夹具及独立 2 层参考板均实测 PASS，PTH 225/225 与 NPTH 7/7 双向 1-to-1 精准匹配，extra=0），严禁自动下单支付。

7. 跨宿主双入口 Skills 体系（已完成 100%）：
   封装 lceda-gatepilot（入口 A 投板核验交付）与 lceda-wish-to-hardware（入口 B 许愿全链路）自包含双技能套件（skills/README.md），已同步适配 Claude Code / Codex CLI / Antigravity / Cursor / OpenCode / Gemini CLI。

当前能力边界已在 README 与报告中诚实标注：暂不覆盖 SPICE 模拟仿真、高速 SI/PI 电磁场求解与全像素光栅化亚像素净距扫描（已将未覆盖项严格列入 blind_spots 并对 %LPC/%SR 触发 INCOMPLETE 阻断）。
```

---

## 三、演示视频对齐说明

- **推荐提交 v3 八幕成品演示视频**：[`LCEDA-GatePilot_Demo_v3_1080p.mp4`](https://github.com/magnetpackk/LCEDA-GatePilot/releases/download/v0.1.0-competition/LCEDA-GatePilot_Demo_v3_1080p.mp4)（GitHub Release 页面：<https://github.com/magnetpackk/LCEDA-GatePilot/releases/tag/v0.1.0-competition>，`1920x1080` / `30fps` / `7748 帧` / `258.28 秒`（4 分 18 秒）/ `61,362,592 字节`（约 `58.52 MiB`），H.264 + AAC 48kHz 立体声，SHA-256 `c1853548507aac7bd5d63c8dbd02bc8e2788220080d8d1f147617b9f951511da`，`#嘉立创EDA AI生态热身赛`，Fish Audio 音色 ID `fbe02f8306fc4d3d915e9871722a39d5`）。
- **v3 完整 8 幕内容覆盖**：
  1. **第 1–4 幕（M1–M6 开场、许愿造物、DRC 四层补强与 9 模型盲评）**：动态对齐新版配音时间轴，包含异常/条件变化处理演示（`POURED`/`PLANE` 返回 `2 INCOMPLETE`、`case02` `WARN: 19 -> 14`、`BLOCK: 3 (G2/G3/G4 交人工)`、盲评独立捕获 `J_LCD` 封装冲突）；
  2. **新增第 5 幕（M7 独立核验与正反网表断言）**：展示 `assert-netlist`（`case01 15/15`、`case03 27/27`、空断言集 `2 INCOMPLETE`）与 `verify-gerber`（`Via 173 ⊂ PTH 225` Kuhn 二分图去重 232 孔、`PTH 225/225 + NPTH 7/7`、`extra=0`、`Ucamco §6.5`、`JLC-CN-2026-12 ESTIMATE` 与 `%LPC/%SR` 阻断 / 严禁自动下单支付）；
  3. **第 6–8 幕（S5–S8 采购外壳与终章验证收官）**：46 器件 25 行 BOM + 36 点圆角 OpenSCAD 外壳、ESP32-S31 `15/15` GPIO + `3.0000x` 分压宏、以及 **`72+1 / 73` pytest、`0 errors` format validate、`8 轮 · 0 P0/P1` 三模型代码审查、`dependencies = []`、双入口自包含 Skills 与 GitHub 开源地址**。
