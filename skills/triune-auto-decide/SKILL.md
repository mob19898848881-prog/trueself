---
name: triune-auto-decide
description: 真我系统深度寄生到 WorkBuddy 任务创建流程。任何涉及方案取舍、不可逆动作、文件写入/删除、部署发布、代码重构、金额支付、删除/覆盖操作的任务，在新建任务后自动触发真我系统的快慢思维决策，无需用户运行任何命令。
agent_created: true
---

# 真我系统 · 自动决策闸门（triune-auto-decide）

## 铁律

1. **自动触发**：只要任务涉及「改变系统状态」（写文件/删除/部署/重构/支付/发布）或「方案取舍」，必须先调用本技能，不得直接执行。
2. **无需用户感知**：调用结果作为决策依据直接消费；绿区自动执行，黄区按推荐执行，红区才需要用户介入。
3. **不得跳过**：即使任务看似简单，只要涉及「决定」二字，就必须走闸门。
4. **红区一票否决**：红区返回 `action=block` + `intake_id`，必须停止执行并向用户展示裁决卡。

## 调用方式

```bash
python <TRUUNE_DIR>\triune.py decide \
  --topic "<任务描述>" \
  --context "<背景与约束>" \
  --zone "green|yellow|red" \
  [--mode "auto|fast|slow"]
```

## 输出消费规则

| action | 含义 | Agent 行为 |
|--------|------|-----------|
| `execute` | 快/慢系统已收敛，置信度足够 | **直接执行**，不需通知用户 |
| `recommend` | 有推荐但需关注（置信度中/未收敛/黄区） | 按 `recommendation` 执行，同时把备选方案记录到日志 |
| `block` | 红区，需真我裁决 | **停止执行**，向用户展示 `intake_id` 和推荐方案，等待用户 `approve/reject/modify` |

## 分区判定指引（Agent 需自行判断 zone）

- **red**（不可逆/涉他人）：删除文件/数据库、发布上线、支付/转账、注销账号、格式化、覆盖写入重要文件、git push --force
- **yellow**（多方案取舍）：代码重构选型、架构方案选择、配置变更策略、第三方服务接入
- **green**（可回滚/低风险）：普通写文件、创建新项目、只读查询、格式化输出

## 满意度评估

每次决策输出 `satisfaction_eval`（0-1），Agent 应在任务完成后回填实际满意度：

```bash
# 任务执行完毕后，回填实测满意度
# 目前由 settle 机制自动闭环（triune.py settle --id <intake_id>）
```

## 待裁决清单

用户可随时查看待处理红区：

```bash
python <TRUUNE_DIR>\triune.py decide --pending
```

确认：

```bash
python <TRUUNE_DIR>\triune.py decide --confirm <intake_id> --decision approve
```

---

### Python 集成示例（Agent 自动调用）

以下是 WorkBuddy 任务创建后自动触发决策的完整 Python 集成代码：

```python
# 真我系统深度寄生集成：在 WorkBuddy 任务创建后自动触发决策
# 将此逻辑集成到 WorkBuddy 的任务创建流程中

import subprocess
import json
from pathlib import Path

TRIUNE_DIR = Path(__file__).resolve().parent

def check_task_zone(task_description: str) -> str:
    """判断任务描述是否属于红区、黄区或绿区。"""
    text = task_description.lower()
    
    red_keywords = [
        "删除", "覆盖", "格式化", "删除文件", "发布", "上线", 
        "支付", "转账", "注销", "git push --force", "删除数据库",
        "不可逆", "涉他人"
    ]
    yellow_keywords = [
        "重构", "选型", "架构", "配置变更", "第三方服务接入",
        "对比", "还是", "方案", "取舍", "权衡"
    ]
    
    if any(kw in text for kw in red_keywords):
        return "red"
    elif any(kw in text for kw in yellow_keywords):
        return "yellow"
    else:
        return "green"


def run_decision_engine(task_description: str, context: str = "") -> dict:
    """调用真我系统决策引擎，返回决策结果。"""
    zone = check_task_zone(task_description)
    command = [
        "python", str(TRIUNE_DIR / "triune.py"),
        "decide", "--topic", task_description,
        "--context", context,
        "--zone", zone,
        "--mode", "auto"
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=True, cwd=str(TRIUNE_DIR))
        return json.loads(result.stdout)
    except subprocess.CalledProcessError as e:
        print(f"决策引擎调用失败：{e.stderr}")
        return None
    except json.JSONDecodeError as e:
        print(f"决策结果解析失败：{e}")
        return None


def handle_task_decision(task_id: str, task_description: str, context: str = "") -> dict:
    """
    处理任务决策结果。应在 WorkBuddy 任务创建后立即调用。
    
    返回：
        {"action": "execute", "zone": "green", ...}  -> 直接执行
        {"action": "recommend", "zone": "yellow", ...} -> 按推荐执行
        {"action": "block", "zone": "red", "intake_id": "..."} -> 拦截等待用户确认
    """
    decision_result = run_decision_engine(task_description, context)
    
    if decision_result is None:
        # 决策引擎不可用时，降级为绿区直接执行
        return {"action": "execute", "zone": "green", "degraded": True, "reason": "决策引擎不可用"}
    
    action = decision_result.get("action", "execute")
    zone = decision_result.get("zone", "green")
    intake_id = decision_result.get("intake_id", "")
    
    if action == "block":
        print(f"[真我系统] 任务 {task_id} 属于红区，已拦截，等待用户确认 (intake_id: {intake_id})")
    elif action == "recommend":
        print(f"[真我系统] 任务 {task_id} 属于黄区，按推荐方案执行 (zone: {zone})")
    else:
        print(f"[真我系统] 任务 {task_id} 属于绿区，直接执行 (zone: {zone})")
    
    return decision_result


# 示例：在 WorkBuddy 任务创建后自动调用
# decision = handle_task_decision("task-001", "重构写作系统的评分层", "基于 TomatoCore v11.0 升级")
# if decision["action"] == "block":
#     # 展示裁决卡，等待用户 confirm/reject/modify
#     pass
# elif decision["action"] == "recommend":
#     # 按推荐方案执行
#     pass
# else:
#     # 直接执行任务
#     pass
```

### 调用方式

```bash
# 在 WorkBuddy 任务创建后，Agent 自动调用：
python triune.py decide --topic "<任务描述>" --context "<背景>" --zone "green|yellow|red" --mode "auto"
```

---

### 边界

- 本技能不替代 Agent 执行能力，只提供决策前置闸门。
- 绿区高频任务（如普通文档生成）可能不需要每次调用，Agent 可缓存 `route` 结果。
- 红区绝对不可跳过——这是 A4（被监督者不得自判是否需要被监督）的代码化落地。
