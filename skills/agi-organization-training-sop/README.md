# AGI Organization Training SOP - 项目概览

## 架构总览
```
~/.workbuddy/skills/agi-organization-training-sop/
├── SKILL.md                    # Skill主定义
├── MCP_INTEGRATION.md          # MCP集成指南
├── templates/                  # SOP模板
│   ├── reflexion_sop.md        # Reflexion反馈循环
│   ├── agi_assessment_sop.md   # AGI水平评估
│   ├── deterministic_sop.md    # 确定性执行
│   ├── judge_sop.md            # LLM-as-a-Judge验证
│   ├── reputation_sop.md       # 声誉系统
│   └── daily_sop.md            # 每日复现
├── scripts/                    # 执行引擎
│   ├── sop_engine.py           # 核心SOP引擎
│   └── validate_sop.py         # 验证工具
└── ledger/                     # 数据账本
    ├── reflections.json        # 反思记录
    ├── assessments.json        # AGI评估记录
    ├── reputation.json         # 声誉账本
    └── daily_log.md            # 每日日志
```

## 快速开始

### 1. 查看SOP模板
```bash
python scripts/sop_engine.py template --name reflexion_sop
```

### 2. 执行AGI评估
```bash
python scripts/sop_engine.py assess --samples '[{"task":"...","depth":0.3,...}]'
```

### 3. 执行Reflexion
```bash
python scripts/sop_engine.py reflexion --task "写一个Python函数计算斐波那契数列"
```

### 4. 声誉系统
```bash
python scripts/sop_engine.py reputation --agent-id agent-1 --success
```

### 5. 每日复现
```bash
python scripts/sop_engine.py daily --prompt "生成今日工作总结"
```

### 6. 验证SOP状态
```bash
python scripts/validate_sop.py reflexion
python scripts/validate_sop.py assessment
python scripts/validate_sop.py deterministic
python scripts/validate_sop.py reputation
python scripts/validate_sop.py daily
```

## 核心SOP执行流程

```
[用户请求]
    │
    ▼
[SOP Engine: sop_engine.py]
    │
    ├── Reflexion (失败→反思→重试)
    ├── AGI Assess (分级基准)
    ├── Deterministic (temperature=0+seed=42)
    ├── Judge (LLM-as-a-Judge验证)
    ├── Reputation (可计算声誉)
    └── Daily (每日复现)
    │
    ▼
[LEDGER: 持久化记录]
    ├── reflections.json
    ├── assessments.json
    ├── reputation.json
    └── daily_log.md
    │
    ▼
[结果输出]
```

## 证据强度总览
| SOP | 证据 | 落地建议 |
|-----|------|----------|
| Reflexion | ★★★★☆ | 立即可用 |
| AGI Assess | ★★★★☆ | 立即可用 |
| Deterministic | ★★★★☆ | 立即可用 |
| Judge | ★★★★☆ | 立即可用 |
| Reputation | ★★★★☆ | 立即可用 |
| Daily | ★★★★☆ | 立即可用 |

## 零回归四保险
- 保留编译：所有模板文件可独立阅读
- 关闭摘要：不自动摘要，保持完整信息
- 冻结v9变量：SOP参数固定，不自动漂移
- 测试夹具：validate_sop.py 提供冒烟测试

## 铁律（不可违背）
1. **ADD-only**：只追加记录，不覆盖不删除
2. **收发分离**：Judge与执行者分离
3. **代码判定**：时效/冲突由代码判定，不交给模型
4. **可证伪**：所有判据必须可机读可验证

---
*最后更新：2026-11-21*