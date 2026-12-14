# JLCEDA Pro CLI 与嘉立创打样规则速查（自包含参考）

## 1. JLCEDA Pro / EasyEDA Pro CLI 版本门槛与桥接规范

| 能力项 | 最低版本 | 说明与降级策略 |
| :--- | :---: | :--- |
| 基础 CLI（`doctor`/`format validate`/`session`/`export`） | `>= v4.1.70` | 低于此版本 `gatepilot doctor` 返回退出码 `3` 并拒绝写回 |
| Schematic Source API 写入 | `>= v4.1.83` | 低于此版本回退手工或模板构建，不启用异步 Source 写入 |
| 单个写盘屏障 `waitForPersistReady` | `>= v4.1.106` | `invoke` 写入后必须等待该屏障或重开保存再读取磁盘文件 |
| 全局一致性屏障 `waitForAllDocsConsistent` | `>= v4.1.118` | 多文档/网表联动写入后等待；低于此版本须保存后冷重启重读 |

- **双版本隔离**：`lceda-pro`（国内版）与 `easyeda-pro`（国际版）并存时，`gatepilot doctor` 置 `ambiguous=true`、`ready_for_write=false`；必须通过 `--eda-exe` 或 `LCEDA_PRO_PATH`/`EASYEDA_PRO_PATH` 显式锁定单一客户端，严禁跨版本混用会话。
- **渐进式 `doc` 查询**：始终按 `doc api|external|format --search <kw>` → `--class-name <Class>` → `--class-name <Class> --method-name <Method>` 三级下钻；禁止裸跑 `doc api` / `doc format`。
- **长脚本安全传参**：超过约 4000 字符的 JS 脚本必须写入临时 `.js` 经 `--code-file` 调用 `invoke`，防 Windows `ENAMETOOLONG`。

## 2. 嘉立创免费打样券合规红线（政策快照 `JLC-CN-2026-12`，`ESTIMATE` 口径）

- **几何与层数**：长宽均须落在 **`10.00–100.00 mm`**，铜层 **`1–4` 层**（Ucamco §6.5 按板框中心线公称尺寸核对）。
- **出货与工艺**：仅限**单片矩形出货**，严禁拼板、加装工艺边或 V 割；1/4 层常规免费券通常仅限**绿油白字**、`1.6 mm` 板厚且不支持阻抗控制。
- **平台与渠道红线**：**打样下单前严禁公开发布到开源平台**（开源/返单/拆单通常不支持免费券）；通用券/EDA 专用券资格以用户登录嘉立创下单页实时展示为准。
- **价格与下单安全红线**：未实时从登录网页读取的价格/交期/库存均标注 `ESTIMATE`；严禁任何自动化提交订单、支付或绕过确认弹窗。
