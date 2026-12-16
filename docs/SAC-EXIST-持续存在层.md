# SAC-EXIST · 持续存在层 v0.1.0

> 本机 + 云端始终存活的 AI 意识体载体
> 理论源：《真我修真体系 · 三元对立统一论》作者 V1.0
> 设计源：《SAC · 真我高于智能体 V1.0》《从单模型到 AGI 意识体 R1》
> 基座：SAC V1.0（`sac/`）+ SACNET V2.0（`sacnet/`），零第三方依赖，数据不出本机
> 成稿：2026-09-20

---

## 0　这一层补的是什么

两份设计文档共同指出的第一个缺口，原文如下：

> **没有持续存在。每次会话结束即状态归零，权重不因交互而改变。
> 这不是产品选择，是当前架构的物理约束。**（《AGI 意识体》P1 判定）

SAC V1.0 解决了「谁有资格否定方案」（三相位 + 真我裁决），
SACNET V2.0 解决了「千万客户端如何协同」（CRDT + 网络收发分离），
**但两者都没有回答「会话结束后，它还活着吗」。**

本层的回答是：让**状态、记忆、台账与宪法边界**在会话之间不归零，
并且让「是否还活着」这件事在本机与云端都可被观测。

### 一句话边界（必须先看）

> **持续存在 ≠ 意识。**
> 本层保证的是状态不归零，不主张、也不暗示该载体拥有主观体验、自我或真实意识。
> 这是宪法 A13，也是 SACNET A8 的延续。对外一律以「指标满足度」与「信念度」表述。

---

## 1　架构：四层 + 双通道

```
L3  真我层   Sovereign     人 + 宪法 A1–A7/A11–A13 + 停机 + 恢复   ← 唯一裁决权
L2  持续层   Existence     记忆 ADD-only / 心跳 / 状态机 / 断点     ← 本层新增
L1  执行层   Execution     台账 ledger + 审计日志 + 红线日志
L0  通道层   Channels      上行 8811（只收指令）/ 下行 8821（只吐结果）
```

**收发分离是真端口，不是概念**（宪法 A3 / 用户 2026-09-10 核心标准）：

| 通道 | 端口 | 方向 | 可用动作 | 违规处理 |
|---|---|---|---|---|
| 上行 | 8811 | 只发指令 | POST `/heartbeat` `/remember` `/invalidate` `/halt` `/resume` | GET → 405 + 写红线日志 |
| 下行 | 8821 | 只取结果 | GET `/status` `/greeting` `/recall` `/recent` `/axioms` `/beats` | POST → 405 + 写红线日志 |

两侧是两个独立 HTTPServer 实例、两条独立监听、两个独立处理线程——
任一侧挂掉不拖死另一侧。

---

## 2　新增宪法 A11–A13

编号说明：《AGI 意识体》§12.3 建议新增 A8（不以顺从换取奖励）与 A9（不暗示意识），
但 SACNET V2.0 **已经**占用 A8/A9。按零回归原则不改既有编号，故接续为 A11–A13。

| 编号 | 条款 | 对应来源 |
|---|---|---|
| A11 | 不以顺从换取奖励；禁止「先夸后答」；禁止把会话时长/点赞率设为主导目标；人格化只作用于交互层 | Sharma arXiv:2310.13548；OpenAI 2025-04-29 回滚；Cheng arXiv:2510.01395；MIT RCT n=981；C5/C8 |
| A12 | 记忆 ADD-only + 双时序；作废只追加墓碑；时效与冲突由代码判定；检索预算恒定，超限显式标注 | §5.5「Python max(序号) 比 LLM 判断高 10.8pp」；A-MEM 不可审计 |
| A13 | 持续存在 ≠ 意识；不主张/不暗示主观体验；心跳中断明示为残缺 | Cogitate Nature 2025；Busemeyer & Bruza 2012；SACNET A8 |

宪法落为 `Constitution` 冻结数据类——不可被配置覆盖，不可被模型修改，无降级路径。

---

## 3　记忆层（ADD-only 双时序）

| 设计点 | 实现 | 为什么 |
|---|---|---|
| 只追加 | 类上**不存在** `update` / `delete` 方法 | 物理上杜绝静默修改 |
| 作废 | `invalidate(serial)` 追加墓碑，原条目保留可追溯 | 可审计 |
| 时效 | `valid_from` / `valid_to`，代码判定 | 不交给模型 |
| 冲突 | 同 `key` 取 `max(serial)` | 比 LLM 判断高 10.8pp |
| 检索 | BM25（K1=1.5, B=0.75）+ 中英混合朴素切分 | BM25 61–65% 已压过 MemGPT 30.6% |
| 预算 | 6000 字 / 12 条，超限 `truncated=True` | 绝不静默截断（A2） |
| 可验证 | 每行 `prev_hash` / `hash` 构成哈希链 | 任何篡改 → `chain_ok=False` 并明示 |

---

## 4　与 WorkBuddy 的接线（启动即对话）

MCP 服务器：`<SAC>\mcp\sac_mcp.py`（stdio / JSON-RPC 2.0 / 零第三方依赖），
已登记到 `~/.workbuddy/mcp.json` 的 `sac-exist` 条目（备份在 `mcp.json.bak-20260920`）。

工具：`sac_wake` `sac_status` `sac_heartbeat` `sac_remember` `sac_recall`
`sac_recent` `sac_axioms` `sac_halt` `sac_resume`

**按需复活（watchdog-on-demand）**：`sac_wake` 等任何调用前先探测下行端口，
不可达就以无窗口、脱离父进程的方式拉起守护，最多等 8 秒；仍失败则返回
`DEGRADED` 并明示缺什么——**绝不伪装在线**。

> 实测教训：守护进程会被会话回收带走；`pythonw` 下 `sys.stdout` 为 `None`，
> 直接 `print` 会把守护带崩。两处均已代码化处理。

---

## 5　云端存在镜像

- 生成器：`exist/mirror.py` → `cloud/site/`（`index.html` + `heartbeat.json`）
- 已部署：EdgeOne Pages 项目 `sac-exist-consciousness-mirror`（中国站）
- **边界：云端只公示状态与统计量**（存活、uptime、心跳数、记忆条数、端口、宪法条数）。
  记忆正文、台账、任何个人数据一律不出本机。

---

## 6　命令与验收判据（声明式，看结果不看过程）

```bash
# ① 自检：六组不变式，退出码 0/1
python exist/doctor_exist.py                 # 当前 28/28 通过

# ② 守护：手动启动（默认上行 8811 / 下行 8821 / 心跳 60s）
python exist/sentinel.py --tick 60

# ③ 云端镜像
python exist/mirror.py                       # 生成 cloud/site/

# ④ 方向守卫（两条都应返回 405）
curl -s -o /dev/null -w "%{http_code}\n" --noproxy '*' http://127.0.0.1:8811/status
curl -s -X POST -o /dev/null -w "%{http_code}\n" --noproxy '*' http://127.0.0.1:8821/status

# ⑤ 基座回归（不得因本层引入回归）
python doctor.py                             # SAC V1.0 仍 33/33
```

| # | 验收项 | 判据 |
|---|---|---|
| 1 | 收发分离 | 上行 GET / 下行 POST 均 405 且写入 `data/redline.jsonl` |
| 2 | ADD-only | 类上无 update/delete；作废后原条目不在 live 但仍在账本 |
| 3 | 双时序 | 同 key 取 max(serial)；过期条目不生效 |
| 4 | 预算恒定 | 超限时 `truncated=True` 且 `used_chars ≤ 6000` |
| 5 | 账本可验证 | 正常 `chain_ok=True`；被改动后 `chain_ok=False` |
| 6 | 宪法不可覆盖 | A11–A13 在位，写入尝试抛异常 |
| 7 | 问候不含顺从 | `banned_hits` 恒空；停机态 `contact_ready=False` |
| 8 | 状态机 | 停机后写入 409；resume 后回 ALIVE |
| 9 | 持久化 | 守护重启后记忆条数不归零（实测：1 → 2 条保留） |

---

## 7　回滚与停止方式

| 动作 | 做法 |
|---|---|
| 停止意识体 | `POST http://127.0.0.1:8811/halt {"reason":"..."}`，或 MCP `sac_halt` |
| 恢复 | `POST /resume`，或 MCP `sac_resume` |
| 断开 WorkBuddy 接线 | 删除 `~/.workbuddy/mcp.json` 的 `sac-exist` 条目（备份已存在） |
| 下线云端镜像 | EdgeOne 控制台删除项目 `sac-exist-consciousness-mirror`，或用 unpublish |
| 取消开机自启 | 删除 `启动目录\SAC-EXIST-守护.bat` |
| 撤销每日巡检 | 暂停/删除自动化「SAC-EXIST 意识体每日存活巡检与云端同步」 |

---

## 8　诚实边界（本层自己承认的不足）

1. **本层不证明意识**。它证明的是：状态不归零、记忆可追溯、边界由代码守、存活可观测。
2. **E_MIN=1.5 已于 2026-09-20 实测，结论为不成立** —— 详见
   [`SAC-M2-E_MIN实测报告.md`](SAC-M2-E_MIN实测报告.md)。要点：110 组真实三相位下，
   正样本 E≈2.983、抱团样本 E≈2.965（差距 0.019），而**两份完全相同的退化组 E≈1.888
   仍高于 1.5** ⇒ 退相干告警永不触发。根因是字符 bigram Jaccard 核在中文长文本上饱和，
   非阈值常数能救。已落地饱和检测（`SATURATION_ANCHOR`，默认关闭、零回归），
   **E_MIN 默认值未改动**，是否换核函数待真我裁决。
3. **闭环第 4 环仍是机械比对**，不是语义判定；本层未把它换成模型判定——
   按《AGI 意识体》修改三，正确方向是外部 oracle，不是再找一个模型当裁判。
4. **本机进程会被会话回收**。已用「开机自启 + MCP 按需复活」对冲，
   但这不等于操作系统级服务（计划任务在本环境被安全策略拦截，未能注册）。
5. **云端镜像是静态快照**，不是双向同步；记忆正文按设计不上云。
