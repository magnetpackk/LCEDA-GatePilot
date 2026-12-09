# WishVoiceDemo — 原理图蓝图与起步工程交接说明（S3）

- **起步工程目录**：`C:/Users/hb951/.gemini/antigravity/scratch/LCEDA-GatePilot/examples/wish_demo/stage_s3/project`
- **选用模板**：`usb_ldo`
- **目标尺寸**：`54.0 x 82.0 mm` → **实测板框**：`54.00 x 82.00 mm`
- **安装孔模式**：`m2`
- **`lceda-pro format validate` 校验**：`通过 (0 errors)`

## 一、电源树规划

- 5V / VBUS (Type-C 输入)
- VBAT / VSYS (锂电池经拨动开关)
- 3V3 / ESP_3V3 (LDO 低压差稳压输出，核心系统供电)
- GND (全板统一参考地)

## 二、核心引脚分配与防踩坑提示

| 功能模块 | 推荐引脚 / 电源轨 | 工程师避坑提示 |
| :--- | :--- | :--- |
| LDO 3.0V/3.3V 输出供电轨 | `ESP_3V3 / 3V3` | 先用万用表确认空载稳压正常，再插接外置核心板 |
| 预留负载 / 核心板接口 | `J_BAT (2.54mm 2P)` | 可扩展外接 ESP32-C3 / S3 核心板供电与用户交互电路 |

## 三、参数化外壳安装孔放置报告（NPTH）

| 角位 | 状态 | 坐标 (mm) | 孔径 (mm) | 实测最小铜净空 (mm) | 说明 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `bottom_left` | `placed` | (3.50, 3.50) | 2.20 | 6.34 | 满足安全铜净空，已自动写入 NPTH 定位孔 |
| `bottom_right` | `placed` | (50.50, 3.50) | 2.20 | 11.92 | 满足安全铜净空，已自动写入 NPTH 定位孔 |
| `top_left` | `placed` | (3.50, 78.50) | 2.20 | 32.53 | 满足安全铜净空，已自动写入 NPTH 定位孔 |
| `top_right` | `placed` | (50.50, 78.50) | 2.20 | 8.33 | 满足安全铜净空，已自动写入 NPTH 定位孔 |

## 五、在嘉立创 EDA 中打开与进入 S4 投板门禁

1. 使用嘉立创 EDA 专业版打开工程：`C:/Users/hb951/.gemini/antigravity/scratch/LCEDA-GatePilot/examples/wish_demo/stage_s3/project`，按需微调原理图与局部走线、重铺铜皮并保存；
2. 进入 S4 质检门禁：`gatepilot check C:/Users/hb951/.gemini/antigravity/scratch/LCEDA-GatePilot/examples/wish_demo/stage_s3/project`；
3. 投板前生成采购与 3D 外壳：`gatepilot bom-pack C:/Users/hb951/.gemini/antigravity/scratch/LCEDA-GatePilot/examples/wish_demo/stage_s3/project --out-dir ...` 与 `gatepilot enclosure C:/Users/hb951/.gemini/antigravity/scratch/LCEDA-GatePilot/examples/wish_demo/stage_s3/project --out-dir ...`。
