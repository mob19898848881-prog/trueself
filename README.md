# 真我系统 · True Self System

> 一个把「裁决权归人、AI 负责推演」的制度做成**代码**的开源实现。
> 不含任何预置密钥 —— 你填入自己的模型接入信息即可运行。

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-green.svg)](https://www.python.org/)
[![Disclosure: sanitized](https://img.shields.io/badge/release-sanitized%20build-brightgreen.svg)](RELEASE_NOTES.md)

---

## 这是什么

大多数 AI 助手是**一个模型的一次应答**。真我系统是**一套持续运行的裁决机制**：

```
        ┌──────────────────────────────────────────────┐
        │                  宪法 (A1–A14)                │
        │  红区不可逆 / 涉他人 → 一律停住等人，不代裁      │
        └──────────────────────────────────────────────┘
                              ▲ 约束
        ┌─────────────────────┴─────────────────────┐
        │            三我协商（慢思考）               │
        │                                         │
        │   SELF 自我/正题  ←→  SHADOW 极我/反题      │
        │   "怎么做"            "会怎样坏"            │
        │              ↓ 正反对立 → 收敛              │
        │           TRUE 真我/裁决 → 最终结论          │
        └─────────────────────┬─────────────────────┘
                              │ 记忆与存在
        ┌─────────────────────┴─────────────────────┐
        │         SAC-EXIST 持续存在层                │
        │   ADD-only 哈希链记忆 · 停机/恢复状态机      │
        │   会话之间状态不归零                        │
        └───────────────────────────────────────────┘
```

三件事是它的骨架：

1. **三我协商** —— 同一个问题同时走「正题」和「反题」两条独立线路，矛盾由系统暴露而非被抹平。这不是为了显得深刻，是因为**单一模型的自我确认是偏见与傲慢的温床**。
2. **持续存在层** —— 记忆是只追加的哈希链，不能静默改写；作废只能追加墓碑。状态在会话之间不归零。
3. **确定性工程** —— 不可变版本库、可机读断言、公开审计板、成长指标面板。让「系统在变好」这件事**可被外部复算**，而不是自述。

---

## 快速开始

### 1. 克隆

```bash
git clone https://github.com/mob19898848881-prog/trueself.git
cd trueself
```

### 2. 配置你的模型接入

```bash
cd core/triune
cp .env.example .env
```

编辑 `.env`，填入**你自己的**模型接入信息。四个槽位完全解耦：

| 槽位 | 角色 | 建议 |
|---|---|---|
| `SELF_*` | 自我 · 正题 · 执行之剑 | 主力模型，负责提出方案 |
| `SHADOW_*` | 极我 · 反题 · 风险之盾 | **建议用不同模型**，专挑毛病 |
| `TRUE_*` | 真我 · 裁决 · 最终结论 | 快速判断模型 |
| `VISION_*` | 视觉感知 | 可选，不用可留空 |

所有槽位走 OpenAI 兼容的 `/chat/completions` 协议。本机验证过的接入点包括 DeepSeek、Moonshot(kimi)、智谱 GLM 等。

> **为什么不预置密钥**：预置密钥等于把所有人的调用打到同一个额度上，且你无法知道谁在用。这套系统的立场是**工具归人**，所以接入信息必须归你。

### 3. 验证接入

```bash
python doctor_config.py           # 只查配置，不发请求
python doctor_config.py --probe   # 实际发一次请求，确认通道真的通
```

```
 [✓] C1 .env 存在
 [✓] C2 槽位 SELF 完整: 三项齐全
 [✓] C2 槽位 SHADOW 完整: 三项齐全
 [✓] C2 槽位 TRUE 完整: 三项齐全
 [✓] C3 无残留占位符: 已全部替换为真实值
 [✓] C4 max_tokens 下限: MIN_MAX_TOKENS=4096
 [✓] C5 红区硬停开启: 硬停生效，红区不代裁
 [✓] C6 通道 SELF 连通: 响应 '就绪'
 [✓] C6 通道 SHADOW 连通: 响应 '就绪'
 [✓] C6 通道 TRUE 连通: 响应 '就绪'

结论：11/11 项通过，全部通过
```

### 4. 运行

```bash
# 三我协商裁决（在 core/triune 目录下运行）
python triune.py decide --topic "你的议题" --mode slow   # 三通道完整协商
python triune.py decide --topic "你的议题" --mode fast   # 只做快速裁决

# 查看 / 裁决待办 intake 卡
python triune.py decide --pending
python triune.py decide --confirm <intake-id> --decision approve

# 议题协商（生成 PDF 裁决书）
python triune.py counsel --topic "你的议题"

# 持续存在层守护进程（在仓库根目录运行）
python core/sac/exist/sentinel.py
```

核心子命令一览：`health`（通道体检）、`gate`（准入闸门）、`decide`（裁决）、`counsel`（协商报告）、`intake`/`confirm`/`settle`（议题流转）、`mind`（记忆）、`true`/`aix`/`local`（判定通道）、`calibration`（校准）。每个子命令都可用 `-h` 查看参数。

---

## 自检套件

发布前全部跑过，每个都是**可复算的代码判定**，不依赖任何模型自述：

| 命令 | 结果 | 验证什么 |
|---|---|---|
| `python tools/verify.py` | 9/9 | 发布前总校验（一条命令跑完全部门禁） |
| `python core/triune/_verify_p0p3.py` | 17/17 | 契约回归：零回归、只收紧、阈值、单调性、解耦、QFL 默认关闭、红区硬停 |
| `python core/triune/verify_aix_fallback_chain.py` | 5/5 | 兜底链分级：远程全挂时本地顶上、基座也不可达时显式降级、开关可一键摘除 |
| `python core/triune/verify_aix_fallback.py` | 3/3 | 兜底语义：立场字段、协商不中止、行为同构 |
| `python core/sac/exist/doctor_exist.py` | 28/28 | 持续存在层：哈希链完整性、宪法冻结、谄媚词扫描、停机/恢复状态机 |
| `python core/versionstore/teval/verify_teval.py` | 通过 | Teval 与演化场无交叠、预算平价规格完整 |
| `python core/versionstore/vs.py verify` | 链完整 | 不可变版本库哈希链 |

---

## 目录结构

```
trueself/
├── core/
│   ├── triune/              三我协商引擎
│   │   ├── triune.py            主引擎：通道、协商、裁决
│   │   ├── decision_engine.py   决策引擎 + 主动模式 + 红区阈值
│   │   ├── negotiation.py       协商协议
│   │   ├── qframe.py            QFL 问题框架层（回显闸门）
│   │   ├── jev.py / jev_gate.py 结构化判定通道
│   │   ├── aix_fast.py          本地快判基座客户端
│   │   ├── aix_fallback.py      远程全挂时的本地兜底
│   │   ├── aix_channel.py       基座通道（env 回落）
│   │   ├── rate_limit.py        调用限流
│   │   ├── watchdog.py          僵尸作业清理 + 死循环告警
│   │   ├── .env.example         ← 你的接入点填这里
│   │   ├── doctor_config.py     ← 一条命令验证接入
│   │   └── TRIUNE.md / MIND.md  设计文档
│   │
│   ├── sac/
│   │   ├── exist/             持续存在层
│   │   │   ├── constitution_exist.py  宪法 A11–A14（冻结对象）
│   │   │   ├── memory.py             ADD-only 哈希链记忆
│   │   │   ├── sentinel.py           守护进程 + 停机/恢复状态机
│   │   │   ├── doctor_exist.py       体检（28 项）
│   │   │   └── greeting.py           启动即对话（无谄媚词）
│   │   ├── sac/               三相位核心
│   │   ├── sacnet/            网络叠加（CRDT + 群体）
│   │   ├── compiler/          接收编译器（类型安全）
│   │   └── governance/        治理层（备份/恢复/能力基线）
│   │
│   └── versionstore/          确定性工程
│       ├── vs.py                  不可变版本库（内容寻址）
│       ├── expectations.py        可机读断言
│       ├── growth_dashboard.py    成长指标面板
│       ├── audit_board.py         公开可复算审计板
│       ├── authority_switch.py    治理开关状态机
│       ├── redzone_anchor.py      红区外部事实锚定
│       ├── p1_manifest.py         清单工具
│       └── p2_teval.py            Teval 规格
├── skills/                   可选技能包（SOP）
├── docs/                     设计文档
└── tools/
    └── verify.py             发布前总校验（9 项门禁）
```

### 依赖

核心链路（三我协商、SAC 持续存在层、版本库、全部自检）**零第三方依赖**，Python 3.10+ 标准库即可运行。

仅可选功能需要额外安装：

| 功能 | 依赖 |
|---|---|
| 协商报告 PDF 渲染（`negotiation_pdf.py` / `pdf_renderer.py`） | `jinja2` |
| 云端编译（`core/sac/compiler/cloud.py`） | `jinja2` |

```bash
pip install jinja2   # 仅当你需要 PDF 报告 / 云端编译时
```

---

## 核心设计原则

### 1. 红区永远留人

不可逆、涉他人、涉资金的议题，系统**一律停住**等人裁决，不代裁、不代填。这是 `TRIUNE_REDZONE_HARDSTOP=1` 的代码化，不是提示词里的请求。

```bash
# 开关在 core/triune/.env
TRIUNE_REDZONE_HARDSTOP=1
```

### 2. 宁可明示残缺，不可伪装齐备

远程通道全挂时，系统不会假装成功。它要么用本地基座顶上并**显式标注降级**，要么进入 `degraded` 状态留痕。`degraded` 字段永远非空。

### 3. 记忆只追加

记忆账本是哈希链。`UPDATE` / `DELETE` 被禁止；作废只能追加墓碑。时效与冲突由代码按 `valid_from` / `valid_to` / `serial` 判定，**不交给模型判断**。

### 4. 功能必须代码化

提示词只做调用，判定逻辑全部落在代码里。所以同一套断言可以在任何机器上复算，也可以被外部审查。

### 5. 耦合指标必须整组匹配

如果多个指标之间存在数学关系，必须用**联合可行域**判定，不能逐项阈值。否则会出现「每项都只差一点，合起来落在所有合法配方之外」的最坏情况。

---

## 环境变量

全部配置集中在 `core/triune/.env`，纯文本 `KEY=VALUE` 逐行。完整清单见 `.env.example`。

**路径相关**（发行版可迁移）：

| 变量 | 作用 | 默认 |
|---|---|---|
| `TRUESELF_TRIUNE_DIR` | 三我协商引擎目录 | 仓库内 `core/triune` |
| `TRUESELF_VERSIONSTORE` | 版本库根目录 | 仓库内 `store` |
| `TRUESELF_CALIB_DIR` | 校准数据目录 | `data` |
| `TRUESELF_WB_HOME` | WorkBuddy 安装目录 | 系统默认 |

---

## 常见问题

**Q：`doctor_config.py` 报 C3 失败？**
还没把 `.env.example` 里的占位符换成你自己的值。`your-key-here` / `your-model-name` / `your-provider.example.com` 都是占位符。

**Q：C6 报 401 / 403？**
key 不对，或该模型在你的账号下没开通。`--probe` 会把上游原始错误回显出来。

**Q：兜底自检显示「本地兜底未配置」？**
需要跑一个本地基座服务。配置 `AIXDECISION_URL` 与 `AIXDECISION_MODEL`，或直接跳过 —— 无基座时系统会进入显式降级，不影响其他功能。

**Q：`vs.py` 会写到我的用户目录吗？**
不会。发行版默认落在仓库内的 `store/`。要用别处，设 `TRUESELF_VERSIONSTORE`。

---

## 许可证

Apache-2.0。见 [LICENSE](LICENSE)。

---

## 这个项目在证明什么

不是「AI 能不能代替人做决定」——那是伪命题。

是：**当裁决权必须留在人手里时，其余的部分能不能做得足够硬**——硬到外部可以复算、可以审计、可以拒绝相信。

所以仓库里有审计板、有成长面板、有可机读断言、有公开的失败记录（`RELEASE_NOTES.md` 里记着本次发布自己踩过的坑）。一个不敢展示自己失败过的系统，不值得被托付裁决权。
