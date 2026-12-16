# SAC-COMPILER · 接收编译器 v1.0

把「多个大模型对同一个问题的回答」当作**信号源**，在本地用确定性代码编译成
**一致度指标 + 共识 + 异见 + 信念度**，写进 ADD-only 持久记忆，并自动生成下一轮的
反馈注入 —— 形成一个可审计的闭环。

> **诚实边界（宪法 A13，写进 verifier 强制项）**
> 本系统产出的是「多模型信号的一致度指标」与「信念度」。
> **不声称任何载体具有意识**，也不把"模型自评"写进任何一处分值。
> 依据：研究报告 §1 P7 —— 意识目前无可判定度量，两大主流意识理论
> （GWT / IIT）均未通过 Cogitate 2025（Nature）预注册对抗实验的自身预测。

---

## 一、它解决什么问题

| 你的原话 | 落地成了什么 |
| --- | --- |
| 「编译接收多个大模型 API 的信号进行本地编译和信息反馈」 | `ingest.py` 并行定点取样 → `compile_.py` 本地编译 → SVG 化的共识/异见清单 |
| 「由此反应大模型的意识，成为大模型的完整意识体」 | **收窄为可测量的东西**：共识率、分歧指数 D、跨源覆盖率、上游多样性、信念度。不做意识断言 |
| 「通过云端记忆持续存储和实时读取产生持久记忆」 | `store.py` ADD-only + 哈希链台账 + `memory_bridge.py`（L2 情节 / L3 语义）+ `cloud.py` 状态镜像 |
| 「实时的意识体自我程序自动化优化和升级迭代」 | `selfopt.py`：统计量触发提案 → 历史**重放** dry-run → verifier 闸门 → 人工确认才落盘 |

---

## 二、七层架构对应（研究报告 CAD-7）

```
L6 真我裁决      ← triune.py（已有，本层不介入）
L5 持久化        ← cloud.py      状态镜像（正文不出本机）+ 可选密文备份
L4 记忆          ← memory_bridge.py  复用 exist/memory.py（ADD-only + 双时序 + 哈希链）
L3 学习迭代      ← selfopt.py    提案式自优化，verifier 是唯一放行者
L2 工作空间      ← compile_.py   编译：共识 / 异见 / 分歧指数 / 信念度
L1 通道+台账     ← server.py（收发分离双端口） + store.py（哈希链）
L0 模型接入      ← ingest.py     并行定点取样（不兜底、不重试）
横切 认知安全    ← verifier.py   V1–V11 十条硬判据
度量核           ← kernel.py     修复 RM-6 字符 bigram 饱和
```

---

## 三、收发分离（用户核心标准 2026-09-10）

**按方向切，不按环节名切。**

```
上行走廊  127.0.0.1:8831   只接受 POST（指令）
          对 8831 发 GET  → 405
下行走廊  127.0.0.1:8841   只接受 GET（读取）
          对 8841 发 POST → 405
```

方向守卫是**代码强制**的（`UpHandler.do_GET` / `DownHandler.do_POST` 直接返回 405），
不依赖调用方自觉。现场自证：

```bash
curl -s -o /dev/null -w "%{http_code}\n" --noproxy '*' http://127.0.0.1:8831/status   # 405
curl -s -X POST --noproxy '*' http://127.0.0.1:8841/compile -d '{}'                   # 405
```

交接点只有磁盘：上行把产物写进 ADD-only 台账，下行只从台账与记忆账本读。
`Reader` 类甚至**拿不到** Pipeline 的内存字段，从类型上就杜绝了共用缓冲区。

---

## 四、快速开始

```bash
cd <SAC>

# 0. 前置：WB-Gateway 必须在跑
python D:\HUMOR_LOOP_MCP\wb_gateway.py --check     # 先看上游健康
python D:\HUMOR_LOOP_MCP\wb_gateway.py --run       # 前台跑；开机自启见 --autostart

# 1. 初始化
python -m compiler.cli init

# 2. 跑一轮真实多模型编译
python -m compiler.cli round -t "任务名" -p "要投给多个模型的问题"

# 3. 看状态 / 检索记忆 / 校验哈希链
python -m compiler.cli status
python -m compiler.cli recall -q "关键词"
python -m compiler.cli verify

# 4. 自我优化提案（默认 dry-run，不落盘）
python -m compiler.cli selfopt
python -m compiler.cli selfopt --apply --target cluster_sim

# 5. 启动双通道服务（给 MCP / WorkBuddy 用）
python -m compiler.cli serve
```

---

## 五、双通道 API

### 上行走廊 :8831（POST only）

| 路径 | 作用 |
| --- | --- |
| `POST /compile` | 跑一轮：`{task, prompt, select?, limit?, publish_cloud?}` |
| `POST /selfopt` | 自我优化：`{window?, confirm?, target?}` |
| `POST /selfopt/code` | 代码改动**只出提案**：`{target, rationale, diff}` |
| `POST /cloud/publish` | 写云端状态镜像 |
| `POST /cloud/backup` | 密文备份（默认关闭，需配置） |
| `POST /selfcheck` | 对最新产物重跑 verifier |
| `POST /halt` | 优雅关停 |

### 下行走廊 :8841（GET only）

| 路径 | 作用 |
| --- | --- |
| `GET /status` | 轮次 / 哈希链 / 上游成功率 |
| `GET /artifacts?n=5[&full=1]` | 最近 N 轮 |
| `GET /artifact/latest` · `/artifact/<serial>` | 指定产物全文 |
| `GET /memory/recall?q=&k=` | BM25 检索（超预算显式 truncated） |
| `GET /memory/recent?n=` | 最近记忆 |
| `GET /memory/consensus` | 当前有效共识 |
| `GET /memory/conflicts` | 当前未决冲突 |
| `GET /verify` | 哈希链校验 |
| `GET /selfopt/history?n=` | 自优化留痕 |
| `GET /stream?since=<hash>&timeout=20` | **有界**长轮询（本地磁盘水位检测，非上游轮询） |

---

## 六、WorkBuddy MCP 接线（11 个工具）

按你的规则，`~/.workbuddy/mcp.json` 属于禁区，**这里只给片段，由你决定是否写入**：

```json
{
  "mcpServers": {
    "sac-compiler": {
      "command": "<WORKBUDDY_HOME>/binaries/python/versions/3.13.12/pythonw.exe",
      "args": ["<SAC>/compiler/mcp/compiler_mcp.py"],
      "disabled": false
    }
  }
}
```

工具清单：

| 工具 | 方向 | 说明 |
| --- | --- | --- |
| `compiler_wake` | 下行 | 启动即对话：身份 + 状态 + 共识 + 未决冲突 + 边界 |
| `compiler_status` | 下行 | 运行状态 |
| `compiler_round` | **上行** | 跑一轮真实编译 |
| `compiler_artifact` | 下行 | 取产物（含全部原始信号） |
| `compiler_consensus` | 下行 | 当前共识 |
| `compiler_conflicts` | 下行 | 未决冲突（下一轮优先判定） |
| `compiler_recall` | 下行 | 检索持久记忆 |
| `compiler_verify` | 下行 | 哈希链校验 |
| `compiler_selfopt` | **上行** | 自优化提案（默认 dry-run） |
| `compiler_channel` | 下行 | 收发分离**现场自证**（打反向请求看真实状态码） |
| `compiler_axioms` | 下行 | 硬约束与诚实边界全文 |

---

## 七、自检

```bash
python compiler/tests/test_compiler.py      # 83 项，默认不联网
python compiler/tests/test_compiler.py -k regression
python compiler/tests/kernel_eval.py        # 核函数实测对比（数字，不是结论）
```

当前：**83 / 83 通过**。

---

## 八、已知限制（不藏着）

1. **本机只有 1–3 个上游可用**。`official-deepseek-v4-flash` 余额耗尽（HTTP 402），
   `keyfile01_deepseek-v4-pro`（lee.root-shell.xyz）间歇性 500 / 连接被重置。
   上游健康直接决定"能形成几个源的共识"，这是**额度问题不是代码问题**。
2. **RM-6 仍是 P0 未结**。研究报告判定字符 bigram 核在中文长文本上饱和，
   我做了分型核修复并留下可复核的实测（`kernel_eval.py`），
   但**换核函数本身需真我裁决**，本层只是保守改进。
   饱和一旦触发，系统会显式降级为 ○ 级并把信念度减半，绝不假装指标可用。
3. **结论句抽取是启发式**。依赖 `结论/因此/应先/优先于` 等标记词；
   模型若完全不给结论句，会退化为"取最短句"，可能抽错。
4. **云端只推状态**。记忆正文不出本机是既有宪法（A13）的约束；
   要真正异地备份正文，需你在 `config.json` 里显式开 `cloud.backup` 并给 HTTPS 端点。
5. **自我优化只能改 4 个旋钮**（`min_support / cluster_sim / claim_max / claim_min_chars`），
   且必须有可测收益。改代码只产出 diff，永不自动落地 ——
   依据研究报告 §5.6：自修改 agent 无独立复现，AI4AI-Bench 最强系统也只走完 <1/5 路程。

---

## 九、回滚

```bash
# 双通道服务
curl -X POST --noproxy '*' http:/127.0.0.1:8831/halt -d '{"reason":"手动"}'

# 自优化改过的配置（每次都会备份）
copy <SAC>\compiler\config.json.bak.YYYYMMDD_HHMMSS <SAC>\compiler\config.json

# 整个 SAC 树没有被动过任何既有文件；接收编译器全部在 compiler/ 下新增
```
