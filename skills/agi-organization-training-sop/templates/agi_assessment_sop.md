# AGI Level Assessment SOP Template

## 框架来源
DeepMind Morris et al., 2023, arXiv:2311.02462, ICML 2024
证据强度：★★★★☆（373+引用，成为AGI进度评估主流框架）

## 评估维度

### 1. 深度 (Depth) ∈ [0, 5]
相对于专家人类性能的任务完成阈值：
- 0%: 无法完成任务
- 20%: 能完成基础步骤
- 40%: 达到初级专家水平
- 60%: 达到中级专家水平
- 80%: 达到高级专家水平
- 99.9%+: 超越人类专家

### 2. 广度 (Breadth) ∈ [0, 5]
跨领域的任务覆盖度：
- 0: 单一任务
- 1: 单一领域（如数学）
- 2: 2-3个相关领域
- 3: 多个领域
- 4: 广泛领域覆盖
- 5: 通用跨领域

### 3. 自治 (Autonomy) ∈ [0, 1]
人类干预的程度：
- 0: 完全依赖人类指令
- 0.25: 需要频繁人工干预
- 0.5: 半自治，关键节点人工确认
- 0.75: 大部分自治，偶尔人工介入
- 1.0: 完全自治

## AGI等级映射（Morris et al. 2023）

| Level | 名称 | Depth | Breadth | Autonomy | 典型系统 |
|-------|------|-------|---------|----------|----------|
| 0 | No AI | 0 | 0 | 0 | 传统程序 |
| 1 | Emerging | 0.1 | 0.1 | 0.2 | GPT-4等当前LLM |
| 2 | Competent | 0.4 | 0.3 | 0.4 | 高级研究助理 |
| 3 | Expert | 0.6 | 0.5 | 0.6 | 专业领域专家系统 |
| 4 | Virtuoso | 0.8 | 0.7 | 0.8 | 跨领域通才 |
| 5 | Superhuman | 0.999 | 1.0 | 1.0 | 超越人类所有能力 |

## 评估执行流程

### Step 1: 任务采样
从当前系统中采样3-5个代表性任务，覆盖不同领域。

### Step 2: 三维度评分
对每个任务，分别评估depth/breadth/autonomy。

### Step 3: 计算综合得分
```
综合深度 = 平均(depth_scores)
综合广度 = 平均(breadth_scores)
综合自治 = 平均(autonomy_scores)
```

### Step 4: 确定当前等级
对照上表，找到最接近的Level。

### Step 5: 生成改进目标
输出下一Level所需的具体能力提升项。

## 输出格式

```json
{
  "assessment_date": "YYYY-MM-DD",
  "assessor": "agi-organization-training-sop",
  "framework": "DeepMind Morris et al. 2023, arXiv:2311.02462",
  "dimensions": {
    "depth": {"score": 0.35, "samples": [...]},
    "breadth": {"score": 0.25, "samples": [...]},
    "autonomy": {"score": 0.45, "samples": [...]}
  },
  "current_level": {
    "level": 1,
    "name": "Emerging",
    "description": "在单一领域达到初级专家水平，需要较多人工干预"
  },
  "next_level_targets": [
    "提升depth至0.4（中级专家水平）",
    "扩展breadth至0.3（2-3个领域）",
    "提升autonomy至0.5（半自治）"
  ],
  "evidence_strength": "★★★★☆"
}
```

## 落地检查清单
- [ ] 已采样3-5个代表性任务
- [ ] 三维度评分完成
- [ ] 综合得分计算正确
- [ ] 当前Level对照表确认
- [ ] 下一Level改进目标明确
- [ ] 结果存储到ledger/agi_assessment_YYYYMMDD.json