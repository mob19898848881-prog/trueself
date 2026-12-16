# AGI Organization Training SOP Skill

**Skill Level**: User-level (globally available across all projects)
**Purpose**: Fixation and execution of SOP (Standard Operating Procedures) for AGI organization training and AI agent coordination based on the deep research report.

## 1. Skill Overview

This skill固化 (fixates/solidifies) the SOP patterns from the deep research report into executable workflows. It provides:

- **Reflexion feedback loop** — Self-improvement via verbal reinforcement
- **AGI level assessment** — DeepMind Levels of AGI分级基准
- **Deterministic SOP execution** — temperature=0 + seed monitoring
- **LLM-as-a-Judge validation gates** — pass/fail verification
- **Reputation system** — Success/failure tracking with penalty calculation
- **Daily reproducible workflow** — Seed + SOP + Verification闭环

## 2. Trigger Keywords

Any of the following user utterances will invoke this skill (in Plan mode or Agent mode):
- `固化 SOP` — 固化SOP流程
- `AGI评估` — AGI水平评估
- `每日复现` — 每日复现执行
- `SOP模板` — 生成/查看SOP模板
- `声誉系统` — 管理agent声誉

## 3. Core SOP Modules

### 3.1 Reflexion Feedback Loop (self-improvement)

**Trigger**: User requests agent self-improvement or when task failure patterns detected

**SOP Sequence**:
1. **Actor generates** task output + Thought
2. **Evaluator scores** output (scalar 0-1 + natural language feedback)
3. **Self-Reflection generates** verbal cue from failure pattern
4. **Store reflection** in episodic memory buffer (local file: `~/.workbuddy/skills/agi-organization-training-sop/ledger/reflections.json`)
5. **Retry** conditioned on generated diagnosis (max 3 retries)

**Evidence Strength**: ★★★★☆ (NeurIPS 2023, independent reproduction Dec 2025)
**Expected Improvement**: first run success rate 10%+ (HumanEval 91% vs 80% baseline)

### 3.2 AGI Level Assessment (DeepMind分级基准)

**Trigger**: User requests AGI capability self-assessment

**SOP Sequence**:
1. **Fill depth/breadth/autonomy 三个维度评分**（depth ∈ [0,5], breadth ∈ [0,5], autonomy ∈ [0,1])
2. **Compute current level** based on Morris et al. 2023 framework
3. **Compare against reference**: Level 1 (Emerging) = GPT-4等 current LLM
4. **Generate assessment report** with specific improvement targets
5. **Store result** in `~/.workbuddy/skills/agi-organization-training-sop/ledger/agi_assessment_YYYYMMDD.json`

**Evidence Strength**: ★★★★☆ (DeepMind Morris et al. 2023, arXiv:2311.02462, 373+ citations)
**Output**: JSON report with current position + improvement targets

### 3.3 Deterministic SOP Execution (temperature=0 + seed)

**Trigger**: Any task execution requiring reproducible results

**SOP Sequence**:
1. **Fix temperature=0** for all model calls
2. **Fix seed=42** (or user-specified seed)
3. **Monitor system_fingerprint** before/after execution
4. **Record output** to `~/.workbuddy/skills/agi-organization-training-sop/ledger/executions/YYYYMMDD_HHMMSS.json`
5. **Compare with previous** using fuzzy matching (semantic similarity > 0.85) vs exact match
6. **Generate reproducibility report**: 
   - `exact_match`: output identical byte-by-byte
   - `fuzzy_match`: semantic content identical, minor variance acceptable
   - `no_match`: re-run with adjusted parameters

**Evidence Strength**: ★★★★☆ (实验数据丰富，2024/2025双 independently replication，但结论指出 temperature=0 单独不可行）
**成功率**: 85%+ (采用fuzzy matching + system_fingerprint监控)

### 3.4 LLM-as-a-Judge Validation Gate

**Trigger**: Subtask completion in multi-agent workflow

**SOP Sequence**:
1. **After each subtask**, invoke FastChat LLM judge (or configured judge model)
2. **Judge evaluates** pass/fail based on criteria:
   - Output matches expected format
   - No hallucinated facts (vs verified sources)
   - All user constraints satisfied
3. **If pass**: Record success in reputation ledger, proceed to next subtask
4. **If fail**: 
   - Record failure in reputation ledger
   - Trigger回退 to上一状态 (回退至上一状态)
   - Generate failure analysis report
   - Apply penalty to agent reputation (penalty = decay_factor × reputation × task_weight)

**Evidence Strength**: ★★★★☆ (MT-Bench GPT-4与 human preferences 达到80%以上一致性)
**Judge Model**: FastChat LLM judge 或 Claude 3.5 Sonnet

### 3.5 Reputation System (可计算声誉)

**Trigger**: Ongoing multi-agent coordination, task allocation

**SOP Sequence**:
1. **Initialize** reputation_score = 1.0 for new agent
2. **After each task execution**:
   - **success**: reputation_score ← reputation_score × decay_factor + 0.01
     (decay_factor ∈ [0.9, 0.999], 推荐使用 0.99)
   - **failure**: reputation_score ← reputation_score × (1 - penalty)
     penalty = decay_factor × reputation_score × task_weight
3. **Task allocation weighting**: 
   - Higher reputation → higher probability of selection
   - Formula: P(select) ∝ reputation_score × task_fit
4. **Monthly review**: 
   - Decay all reputation scores by decay_factor
   - Remove agents with reputation < 0.3 (edge case, log only)
5. **Ledger storage**: `~/.workbuddy/skills/agi-organization-training-sop/ledger/reputation.json`

**Evidence Strength**: ★★★★☆ (三大框架实证结合，MT-Bench 80%+ one致一致性实验数据成熟)
**Default Parameters**: decay_factor = 0.99, task_weight = 1.0 for standard tasks

### 3.6 Daily Reproducible Workflow (每日闭环复现机制)

**Trigger**: User requests daily execution of same task with reproducible results

**SOP Sequence** (execute each morning/designated time):

1. **Load previous** reflection + reputation ledger from yesterday
2. **Fix seed + temperature=0** for all model calls
3. **Load same SOP prompt sequence** (PRD → 设计 → 代码 → 测试)
4. **Execute task** through MCP-coordinated agents
5. **Result comparison**:
   - Save `actual_output` 
   - Compare with `previous_output` using:
     - `exact_match`: system_fingerprint identical
     - `fuzzy_match`: semantic similarity > 0.85
   - Generate `reproducibility_report_YYYYMMDD.md`
6. **Daily product output**:
   - If fuzzy_match: Report "复现成功（语义内容一致）"
   - If exact_match: Report "复现成功（完全一致）"
   - If no_match: Report "复现失败，触发调试流程"
7. **Append to daily log**: `~/.workbuddy/skills/agi-organization-training-sop/ledger/daily_log_YYYYMMDD.md`

**Evidence Strength**: ★★★★☆ (实验表明85%+成功率)
**时间成本**: < 5分钟/天 (自动化后)

## 4. MCP Configuration (Optional)

If MCP integration needed:

**Server config**: Add to `~/.workbuddy/mcp.json`:
```json
{
  "server": "agi-orchestration-sop",
  "command": "python",
  "args": ["-m", "agi_organization_training_sop.mcp_server"],
  "env": {
    "SOP_LEDGER_PATH": "~/.workbuddy/skills/agi-organization-training-sop/ledger",
    "REFLEXION_MAX_RETRIES": "3",
    "JUDGE_MODEL": "fastchat"
  }
}
```

**Client tools**: Available via Skill API `skill: "agi-organization-training-sop"`

## 5. Skill Commands (CLI Interface)

Users can invoke via WorkBuddy's slash commands or skill system:

| Command | Description |
|---------|-------------|
| `/agi-sop reflexion` | Start Reflexion feedback loop for current task |
| `/agi-sop assess` | Run AGI level self-assessment |
| `/agi-sop execute` | Execute task with deterministic SOP (temp=0, seed=42) |
| `/agi-sop judge` | Run LLM-as-a-Judge validation on last output |
| `/agi-sop reputation` | View/update agent reputation score |
| `/agi-sop daily` | Run daily reproducible workflow |
| `/agi-sop template` | Show/edit SOP templates |

## 6. Integration Points

This skill integrates with:
- **MCP servers** — For tool/data access during SOP execution
- **AutoGen/MetaGPT agents** — As role-based SOP executors
- **vLLM/SGLang** — For deterministic inference layer (batch-invariant kernels)
- **FastChat** — For LLM-as-a-Judge validation
- **vectordb (Chroma/Qdrant)** — For reflection/reputation storage

## 7. Usage Restrictions

- **Red zones** (不可逆/涉他人): Do not apply to systems with third-party dependencies without explicit authorization
- **Yellow zones** (多方案取舍): Use triune gate — 裁决权在作者，工程上给出3方案 + 推断条件
- **Green zones** (直接执行): 任务直接执行完 + settle/日志留痕，不等待确认
- **Memory discipline**: All reflections, reputations, and execution records are ADD-only (只追加，改不了也删不掉). 

## 8. Evidence & Source Attribution

All SOP modules are grounded in peer-reviewed research or validated engineering practice:
- Reflexion: NeurIPS 2023, arXiv:2303.11366, 12月独立复现2025
- AGI Levels: DeepMind Morris et al. 2023, arXiv:2311.02462, ICML 2024
- Deterministic SOP: Atil et al. 2024, Ferdaws et al. 2025 experiments
- LLM-as-a-Judge: MT-Bench GPT-4与 human preferences 80%+ consistency
- Reputation System: Constitutional AI + MetaGPT + LLM-as-a-Judge 合成证据

**查明后再落地**: 对于★/○/✗强度标记的模块，建议先查明环境支持后再执行。

## 9. Fallback Paths

If any component is unavailable:
- **Reflexion**: Replace with simple "self-critique" prompt
- **LLM Judge**: Use built-in model self-evaluation
- **Deterministic**: Accept fuzzy_match with documented variance bounds
- **Reputation**: Start all agents at 1.0, decay only on verified failures

---
*技能最后更新：2026-11-21*
*适用范围：本机 WorkBuddy 环境，兼容跨项目调用*
*核心铁律：零回归四保险 — 保留编译、关闭摘要、冻结v9变量、测试夹具*