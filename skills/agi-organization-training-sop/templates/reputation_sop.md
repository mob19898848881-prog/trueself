# Reputation System SOP

## 证据强度
★★★★☆（Constitutional AI + MetaGPT + LLM-as-a-Judge 合成证据）

## 适用场景
- 多智能体团队的任务分配与协同
- 需要长期追踪 agent 可靠性的场景
- 防止"路径依赖"（低声誉 agent 永久被边缘化）

## 核心公式

```
success: reputation_score ← min(1.0, reputation_score × decay_factor + 0.01)
failure: reputation_score ← max(0.0, reputation_score - decay_factor × reputation_score × task_weight)

task_weight = 1.0 (标准任务)
decay_factor ∈ [0.9, 0.999]，推荐 0.99
```

## 执行流程

### Step 1: 代理注册
新代理注册时 reputation_score = 1.0，记录 creation_date。

### Step 2: 任务后更新
每次任务执行完成后（无论成功/失败），调用 update_reputation(agent_id, success=True/False)。

### Step 3: 任务分配加权
```
P(select agent i) ∝ reputation_score_i × task_fit_i
```
- task_fit = 该 agent 在同类任务历史表现（0-1）
- 高分代理优先，但保留探索概率 ε=0.1（避免 Matthew 效应）

### Step 4: 月度衰减
每月执行 decay_all()，所有分数 × decay_factor，防止长期不活动代理分数冻结。

### Step 5: 低分处置
- reputation < 0.3：记录警告，不自动移除（避免误杀）
- reputation < 0.1：标记为「待审查」，人工决定是否继续使用

## ADD-only 纪律
- 只追加，不覆盖：每次更新追加新记录，保留历史链
- 只追加墓碑：作废记录追加 tombstone，原记录保留在账本可追溯
- 时效代码判定：valid_from/valid_to/serial 由代码判定，不交给模型

## 反模式（明确不要做）
- ❌ 静默 UPDATE/DELETE 历史记录（违反 A12）
- ❌ 用模型判断 score 是否应被覆盖（应由代码判定）
- ❌ 路径依赖：低声誉代理永久被边缘化（每月衰减 + ε 探索）
- ❌ 将 reputation 作为唯一指标（应配合 success_count / task_count）

## 落地检查清单
- [ ] ledger/reputation.json 已创建
- [ ] update_reputation 已接入任务完成钩子
- [ ] 月度衰减已排程
- [ ] ε=0.1 探索概率已实现
- [ ] ADD-only 纪律已代码化（无 UPDATE/DELETE）