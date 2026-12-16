# Deterministic SOP Execution Template

## 核心挑战
LLM在 temperature=0 + 固定种子下仍非确定性（Atil et al., 2024; Ferdaws et al., 2025实验）。
- 2024年：5种模型×8任务×10次重复，准确率波动达15个百分点
- Mixtral 8x7B：同一数学问题最好75%，最差3%
- GPT-4o：88%最好至44%最差（中位数69%）

## 解决方案

### 方案A：API级确定性（推荐用于生产环境）

```python
# OpenAI API
response = client.chat.completions.create(
    model="gpt-4o",
    messages=[...],
    temperature=0,
    seed=42,
    # 监控system_fingerprint变化
)

# 验证
assert response.system_fingerprint == expected_fingerprint
```

### 方案B：本地确定性（推荐用于高敏感任务）

```bash
# vLLM with batch-invariant kernels
vllm serve meta-llama/Llama-3.1-8B-Instruct \
    --enable-deterministic --seed 42 \
    --gpu-memory-utilization 0.9

# 或 SGLang
python -m sglang.launch_server \
    --model-path meta-llama/Llama-3.1-8B-Instruct \
    --seed 42 --enable-deterministic
```

### 方案C：语义确定性（fallback，接受微小variance）

```python
def execute_with_fuzzy_verification(prompt, seed=42):
    output1 = model.generate(prompt, temperature=0, seed=seed)
    output2 = model.generate(prompt, temperature=0, seed=seed)
    
    similarity = semantic_similarity(output1, output2)
    if similarity > 0.85:
        return output1, "fuzzy_match"
    elif output1 == output2:
        return output1, "exact_match"
    else:
        return None, "no_match"
```

## 执行流程

### Step 1: 环境检查
- [ ] 确认模型支持seed参数
- [ ] 确认temperature=0已设置
- [ ] 记录初始system_fingerprint

### Step 2: 执行任务
```python
result = execute_task(
    prompt=sop_prompt,
    temperature=0,
    seed=42,
    system_fingerprint_monitor=True
)
```

### Step 3: 验证输出
```python
verification = {
    "exact_match": result.output == previous_output,
    "fuzzy_match": semantic_similarity(result.output, previous_output) > 0.85,
    "system_fingerprint_stable": result.fingerprint == previous_fingerprint
}

if verification["exact_match"]:
    report("复现成功（完全一致）")
elif verification["fuzzy_match"]:
    report("复现成功（语义内容一致）")
else:
    report("复现失败，触发调试流程")
```

### Step 4: 记录结果
```json
{
  "execution_id": "YYYYMMDD_HHMMSS",
  "prompt_hash": "sha256(prompt)",
  "output_hash": "sha256(output)",
  "system_fingerprint": "...",
  "temperature": 0,
  "seed": 42,
  "verification": {
    "exact_match": true,
    "fuzzy_match": true,
    "system_fingerprint_stable": true
  },
  "report": "复现成功（完全一致）"
}
```

## 证据等级
★★★★☆（实验数据丰富，2024/2025双 independently replication）

## 落地检查清单
- [ ] temperature=0 已设置
- [ ] seed已固定
- [ ] system_fingerprint记录
- [ ] 语义相似度阈值0.85已设置
- [ ] 无exact match时的fallback逻辑已实现
- [ ] 执行记录已持久化到ledger/executions/