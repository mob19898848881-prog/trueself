# AGI Organization Training SOP - MCP Server Configuration

## 本机MCP集成（可选）

如需将SOP固化为MCP服务，以便Cherry Studio/Claude Desktop调用：

### 步骤1: 创建MCP Server文件
```python
# ~/.workbuddy/skills/agi-organization-training-sop/scripts/mcp_server.py
# (基于MCP协议 2026-07-28规范)
```

### 步骤2: 添加到mcp.json
```json
{
  "mcpServers": {
    "agi-organization-training-sop": {
      "command": "python",
      "args": ["-m", "agi_organization_training_sop.mcp_server"],
      "env": {
        "SOP_LEDGER_PATH": "~/.workbuddy/skills/agi-organization-training-sop/ledger",
        "REFLEXION_MAX_RETRIES": "3",
        "JUDGE_MODEL": "fastchat",
        "REPUTATION_DECAY_FACTOR": "0.99"
      }
    }
  }
}
```

### 步骤3: 可用MCP Tools
| Tool Name | Description | Input Schema |
|-----------|-------------|--------------|
| `sop_reflexion` | 执行Reflexion反馈循环 | {task, output_format, max_retries, threshold} |
| `sop_assess` | AGI水平评估 | {samples: [{task, depth, breadth, autonomy}]} |
| `sop_judge` | LLM-as-a-Judge验证 | {output, criteria} |
| `sop_reputation` | 声誉系统操作 | {agent_id, action: add/update/score/all} |
| `sop_daily` | 每日复现 | {prompt} |
| `sop_deterministic` | 确定性执行 | {prompt, seed} |
| `sop_template` | 显示SOP模板 | {name} |

### 步骤4: 验证MCP连接
```bash
# 测试MCP server
python -c "import json; print('MCP config valid' if 'agi-organization-training-sop' in json.load(open('~/.workbuddy/mcp.json'))['mcpServers'] else 'Not configured')"
```

### 注意事项
- MCP 2026-07-28规范要求stateless protocol core
- 需要移除session/handshake，使用MRTR（Multi Round-Trip Requests）
- 用户必须明确consent所有数据访问
- 工具代表任意代码执行，需小心安全边界