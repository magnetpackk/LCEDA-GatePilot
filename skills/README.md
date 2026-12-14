# LCEDA-GatePilot Agent Skills 安装与协同指南

本目录提供 **自包含、开箱即用** 的跨宿主 Agent Skills 套件（遵循通用 `SKILL.md` + `references/` 规范），可零配置接入 Claude Code、Codex CLI、Cursor、Antigravity、OpenCode、Gemini CLI 等任意支持 Agent Skills 的 AI 编码工具。

---

## 一、双入口技能一览

| 技能目录 | Skill 名称 | 适用入口 | 自包含核心文件 |
| :--- | :--- | :--- | :--- |
| [`lceda-gatepilot/`](lceda-gatepilot/) | `lceda-gatepilot` | **入口 A**：已有 `.eprj3` 工程或导出 Gerber/BOM/CPL 制造包的投板质检、隔离改版、网表断言、多模型盲审与软硬协同交付 | [`SKILL.md`](lceda-gatepilot/SKILL.md)（与仓根 [`../SKILL.md`](../SKILL.md) 字节同步）、[`references/jlc_and_cli_rules.md`](lceda-gatepilot/references/jlc_and_cli_rules.md) |
| [`lceda-wish-to-hardware/`](lceda-wish-to-hardware/) | `lceda-wish-to-hardware` | **入口 B**：尚无工程的一句话硬件许愿，驱动 S0–S8 全链路闭环（澄清、白话三方案、立创预选、起步工程、采购包、3D 外壳、焊接排错与人工闸门） | [`SKILL.md`](lceda-wish-to-hardware/SKILL.md)、[`references/jlc_and_cli_rules.md`](lceda-wish-to-hardware/references/jlc_and_cli_rules.md) |

> 双入口自动路由：无论用户通过哪一个技能触发，Agent 都会根据“手里是否已有 `.eprj3`/Gerber 工程”自动路由切换。

---

## 二、设计借鉴与独立性/安全声明

1. **开源最佳实践吸收与完全自包含**：
   - 在架构设计上吸收借鉴了 [`easyeda/easyeda-cli-skill`](https://github.com/easyeda/easyeda-cli-skill)（多客户端探测、渐进式 `doc` 查询、`--code-file` 与 Source API 等待屏障）与 [`daishuge/pcb-skill`](https://github.com/daishuge/pcb-skill)（低成本手焊友好原则、独立 Gerber/Excellon 解析、`Via ⊂ PTH` 子集去重、正反网表断言）的工程思想；
   - 本套件**完全独立封装为纯 Python 标准库 CLI（`pyproject.toml` `dependencies = []`）**，未复制或强依赖上述外部仓库代码，安装本目录两个 Skill 后即可独立闭环运行。
2. **安全覆写铁律（Security Override）**：
   - **严禁自动启动浏览器/桌面自动批复监控器（auto-approve watcher）**；
   - **严禁自动加购、自动下单或提交付款**——工具仅交付经核验的 Gerber ZIP、BOM/CPL 与下单参数抄写卡，所有打样/采购下单与付款必须由人类工程师亲自操作；
   - 所有改版与交付输出均强制隔离写往独立目录，严禁原地覆写原工程、Gerber ZIP 或断言文件。

---

## 三、跨宿主一键安装 / 软链接命令

> 在执行前请确保已将仓库 clone 至本地并完成 `pip install -e .`（或确保 `gatepilot` 在对应环境的 `PATH` 中）。

### Windows PowerShell（推荐目录联接或复制至全局/项目级技能目录）

```powershell
# 示例 1：安装至通用全局 ~/.agents/skills/（Codex CLI / Antigravity / OpenCode 等通用目录）
$repo = "D:\path\to\LCEDA-GatePilot"
$dest = Join-Path $HOME ".agents\skills"
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item -Recurse -Force "$repo\skills\lceda-gatepilot"        "$dest\lceda-gatepilot"
Copy-Item -Recurse -Force "$repo\skills\lceda-wish-to-hardware" "$dest\lceda-wish-to-hardware"

# 示例 2：若使用 Claude Code 项目级或全局技能目录，可将上面 $dest 改为：
#   Join-Path $HOME ".claude\skills"
#   或当前项目下的 ".\.claude\skills"
```

### macOS / Linux Bash

```bash
REPO="/path/to/LCEDA-GatePilot"

# 方式 A：软链接至通用全局技能目录 ~/.agents/skills/（推荐，git pull 自动同步）
mkdir -p "$HOME/.agents/skills"
ln -sfn "$REPO/skills/lceda-gatepilot"        "$HOME/.agents/skills/lceda-gatepilot"
ln -sfn "$REPO/skills/lceda-wish-to-hardware" "$HOME/.agents/skills/lceda-wish-to-hardware"

# 方式 B：Claude Code / Cursor 项目级目录
mkdir -p .claude/skills
ln -sfn "$REPO/skills/lceda-gatepilot"        ".claude/skills/lceda-gatepilot"
ln -sfn "$REPO/skills/lceda-wish-to-hardware" ".claude/skills/lceda-wish-to-hardware"
```

---

## 四、本地快速自检

安装完成后，在任意支持 Agent Skills 的宿主中对话验证，或在终端执行：

```bash
gatepilot doctor
gatepilot --help
```
