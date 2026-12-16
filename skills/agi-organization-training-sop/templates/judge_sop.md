# LLM-as-a-Judge 验证闸门 SOP

## 证据强度
★★★★☆（MT-Bench GPT-4与 human preferences 80%+ 一致性）

## 适用场景
- 多智能体工作流中每个子任务完成后的质量闸门
- 需要可审计的 pass/fail 判据
- 替代人工抽检的自动化验收

## 执行流程

### Step 1: 判定标准结构化
每个子任务必须预先声明**可证伪的验收判据**（声明式，非步骤式）：
```
criteria = {
  "format": "输出必须为 JSON，含 answer / reasoning / confidence 三字段",
  "fact": "reasoning 中引用的每个事实必须可在 sources 中找到出处",
  "constraint": "不得出现禁用词表中的任何词",
  "threshold": "confidence ∈ [0,1] 且 answer 非空"
}
```

### Step 2: 判定执行
```
judge_prompt = f"""
你是独立验证闸门。只依据下列判据判定，不重新完成任务。

判据：
{criteria}

待验证输出：
{output}

严格输出 JSON：
{{"passed": bool, "score": 0.0-1.0, "violations": [具体违规项], "verdict": "一句话结论"}}
"""
verdict = judge_model(judge_prompt, temperature=0, seed=42)
```

### Step 3: 闸门动作
| verdict.passed | 动作 |
|---|---|
| true | 记录 success 到 reputation ledger，流转下一子任务 |
| false | 记录 failure，回退至上一状态，附 violations 重新生成 |

### Step 4: 防作弊（关键）
LLM judge 自身有 bias（position/verbosity/self-enhancement），必须代码化制衡：
1. **判定与执行分离**：judge 不得是执行该子任务的同一模型实例（A3 收发分离）
2. **判据回显**：judge 输出必须逐条引用判据编号，禁止自由发挥
3. **人工抽检**：每日随机抽 5% 判定结果人工复核，误差率 >5% 触发判据修订
4. ** Judge 漂移监控**：同一输出重复判定 3 次，结论不一致则标记为「判据歧义」

## 反模式（明确不要做）
- ❌ 用执行者自己判定自己（自判是否需被监督，违反 A4）
- ❌ 判据写成步骤流程而非可证伪断言
- ❌ 只判 pass/fail 不记录 violations（无法迭代）
- ❌ judge 输出自然语言结论（不可机读，无法进 ledger）

## 落地检查清单
- [ ] 判据为声明式可证伪断言
- [ ] judge 与执行者实例分离
- [ ] 判定结果写入 ledger（含 violations）
- [ ] 回退路径已实现
- [ ] 每日抽检机制已排程