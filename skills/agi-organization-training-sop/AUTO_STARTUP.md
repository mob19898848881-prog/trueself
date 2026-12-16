# AGI Organization Training SOP - 自动化启动与对话集成方案

## 已创建的Automation定时任务

| 任务名称 | 频率 | 下次运行 | 用途 |
|---------|------|----------|------|
| **AGI-SOP-每小时声誉巡检** | 每小时 | 2026-11-22 00:00 | 声誉衰减 + ledger完整性检查 + 自动初始化 |
| **AGI-SOP-每日完整验证** | 每日 02:00 | 2026-11-22 02:00 | 全模块 validate + 健康报告 → daily_log.md |

## 启动/对话触发脚本

### 1. 快速自检（对话开始时，< 100ms）
```bash
python ~/.workbuddy/skills/agi-organization-training-sop/scripts/startup_check.py --quick
```
输出：ledger完整状态、agent数量、reputation分数

### 2. 完整验证（每日首次对话或手动触发）
```bash
python ~/.workbuddy/skills/agi-organization-training-sop/scripts/startup_check.py --full
```
输出：validate_sop.py 完整验证结果

### 3. 任务执行前（可选，由用户主动触发）
```bash
python ~/.workbuddy/skills/agi-organization-training-sop/scripts/sop_engine.py execute --prompt "任务描述"
```

## 使用方式

### 在WorkBuddy对话中自动调用
用户可在对话开始时说：
> **"执行AGI-SOP启动检查"** → AI自动运行 startup_check.py --quick

或在任务执行前：
> **"AGI-SOP启动"** → AI自动运行完整验证

### 手动调用命令
| 命令 | 说明 |
|------|------|
| `/agi-sop startup` | 快速自检 |
| `/agi-sop startup-full` | 完整验证 |
| `/agi-sop daily` | 每日复现 |
| `/agi-sop reflexion` | 反馈循环 |
| `/agi-sop assess` | AGI评估 |
| `/agi-sop reputation` | 声誉管理 |
| `/agi-sop judge` | Judge验证 |
| `/agi-sop template` | 查看SOP模板 |

## 文件结构
```
~/.workbuddy/skills/agi-organization-training-sop/
├── SKILL.md              # Skill主定义
├── AUTO_STARTUP.md       # 本文件
├── MCP_INTEGRATION.md    # MCP集成指南
├── README.md             # 项目概览
├── templates/            # 6大SOP模板
├── scripts/
│   ├── sop_engine.py     # 核心执行引擎
│   ├── validate_sop.py   # 验证工具
│   └── startup_check.py  # 启动自检脚本
└── ledger/
    ├── reflections.json  # 反思记录
    ├── assessments.json  # AGI评估
    ├── reputation.json   # 声誉账本
    ├── daily_log.md      # 每日日志
    └── executions/       # 执行记录
```

## 自动化任务管理

### 查看当前自动化
```
automation_update(mode="list")
```

### 暂停/恢复
```
automation_update(mode="update", id="<automation_id>", status="PAUSED")
automation_update(mode="update", id="<automation_id>", status="ACTIVE")
```

### 删除
```
automation_update(mode="delete", id="<automation_id>")
```

## 下一步

1. ✅ 自动化定时任务已创建（每小时 + 每日）
2. ✅ 启动自检脚本已创建并测试通过
3. ✅ Skill定义已更新（含启动检查说明）
4. ⏳ 可选：将 startup_check.py 添加到 Windows 启动项

如需在每次WorkBuddy启动时自动运行，请将以下命令添加到Windows启动文件夹：
```
python %USERPROFILE%\.workbuddy\skills\agi-organization-training-sop\scripts\startup_check.py --quick
```