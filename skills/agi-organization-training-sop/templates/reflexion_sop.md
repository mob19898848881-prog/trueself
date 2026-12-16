# Reflexion Feedback Loop SOP Template

## 适用场景
- Agent在复杂任务中失败
- 需要自我改进的编码/写作/推理任务
- 任何可重复验证的任务

## SOP执行流程

### Phase 1: Actor执行 (生成初始输出)
```python
# 固定参数
temperature = 0
seed = 42
system_fingerprint = get_system_fingerprint()

prompt = f"""
你是一个 {role}。请完成以下任务：
{task_description}

约束条件：
- temperature=0, seed=42
- 输出格式：{output_format}
- 必须包含Thought过程

请输出：
1. 最终答案
2. Thought过程（推理步骤）
"""
output = model.generate(prompt, temperature=0, seed=42)
```

### Phase 2: Evaluator评分 (标量 + 自然语言反馈)
```python
eval_prompt = f"""
你是一个严格的评估器。请评估以下输出：

任务：{task_description}
预期输出格式：{output_format}
实际输出：{output}

评估标准（0-1分）：
1. 格式正确性
2. 事实准确性  
3. 约束满足度
4. 推理完整性

输出格式：
SCORE: <0.0-1.0>
FEEDBACK: <具体的失败模式描述，用于后续Reflection>
PASSED: <true/false> (阈值：0.85)
"""
eval_result = judge_model.generate(eval_prompt, temperature=0)
```

### Phase 3: Self-Reflection生成口头线索
```python
if not eval_result.passed:
    reflection_prompt = f"""
你是一个Self-Reflector。基于以下失败反馈，生成一个简短的口头诊断线索，
用于下一次重试时引导Actor避免同类错误。

失败反馈：{eval_result.feedback}
失败输出：{output}
任务：{task_description}

生成要求：
- 简短（1-2句话）
- 具体可执行
- 可作为下一次prompt的前缀追加

输出格式：
REFLECTION: <诊断线索>
"""
    reflection = model.generate(reflection_prompt, temperature=0)
```

### Phase 4: 存储反思 + 重试
```python
# 存储到episodic memory
store_reflection({
    "task_id": task_id,
    "attempt": attempt_num,
    "output": output,
    "score": eval_result.score,
    "feedback": eval_result.feedback,
    "reflection": reflection.reflection,
    "system_fingerprint": system_fingerprint
})

# 重试（最多3次）
if attempt < 3 and not eval_result.passed:
    retry_prompt = f"{reflection.reflection}\n\n{prompt}"
    return execute_actor(retry_prompt)
```

## 关键参数
| 参数 | 默认值 | 说明 |
|------|--------|------|
| max_retries | 3 | 最大重试次数 |
| score_threshold | 0.85 | 通过阈值 |
| temperature | 0 | 确定性输出 |
| seed | 42 | 固定种子 |

## 证据等级
★★★★☆ (NeurIPS 2023, 独立复现2025-12)

## 落地检查清单
- [ ] temperature=0 已设置
- [ ] seed=42 已设置
- [ ] system_fingerprint 记录
- [ ] Evaluator prompt包含具体失败模式描述
- [ ] Reflection存储到ledger/reflections.json
- [ ] 最多3次重试逻辑正确