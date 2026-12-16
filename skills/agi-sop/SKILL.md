# AGI Organization Training SOP - Entrypoint Skill

**Alias**: `/agi-organization-training-sop`  
**Purpose**: Shortcut command entry point for AGI Organization Training SOP operations.

## Usage

You can use either of the following commands:

- **`/agi-sop`** — Quick startup check (same as `startup_check.py --quick`)
- **`/agi-organization-training-sop`** — Full skill access with all commands

## Available Sub-commands (invoke as `/agi-sop <command>` or `/agi-organization-training-sop <command>`)

| Command | Description |
|---------|-------------|
| `startup` | 快速自检 — 检查 ledger 完整性、声誉状态 |
| `assess` | AGI水平评估 — 运行 AGI 分级基准测试 |
| `reflexion` | Reflexion 反馈循环 — 任务自我改进 |
| `daily` | 每日复现 — 固定 seed + temperature=0 |
| `deterministic` | 确定性执行 — temp=0 + seed=42 |
| `judge` | Judge 验证 — LLM-as-a-Judge |
| `reputation` | 声誉管理 — 查看/更新 agent 分数 |
| `template` | 查看 SOP 模板列表 |
| `validate` | SOP 验证 — 运行 validate_sop.py 全模块 |
| `full` | 完整运行 — 所有模块依次执行 |

## Technical Details

- This skill is an **alias** that delegates to the full implementation at `~/.workbuddy/skills/agi-organization-training-sop/`
- All SOP modules, templates, and ledger data are shared
- The full skill ID is `agi-organization-training-sop` for advanced usage

## Quick Reference

| Action | Command |
|--------|---------|
| 快速启动检查 | `/agi-sop startup` |
| AGI水平评估 | `/agi-sop assess` |
| Reflexion反馈 | `/agi-sop reflexion` |
| 确定性执行 | `/agi-sop deterministic` |
| 声誉管理 | `/agi-sop reputation` |
| 每日复现 | `/agi-sop daily` |
| SOP验证 | `/agi-sop validate` |
| 完整运行 | `/agi-sop full` |

## Integration

To use with WorkBuddy slash commands, simply type:
```
/agi-sop startup
/agi-sop assess
/agi-sop daily
```

Or use the full name:
```
/agi-organization-training-sop startup
```

## Evidence & Source

- **Base Skill**: `~/.workbuddy/skills/agi-organization-training-sop/SKILL.md`
- **All Templates**: `~/.workbuddy/skills/agi-organization-training-sop/templates/`
- **Engine**: `~/.workbuddy/skills/agi-organization-training-sop/scripts/sop_engine.py`
- **Validation**: `~/.workbuddy/skills/agi-organization-training-sop/scripts/validate_sop.py`