"""真我系统 · 快慢双思维决策体系（Mind-1 / Mind-2）

设计依据见同目录 MIND.md。三句话概括：
  1. 快（Mind-1）= 单通道直判，低预算，强制自报置信度与偏见自查
  2. 慢（Mind-2）= 三通道协商 + 硬预算 + 收敛判据 + 允许输出 UNDECIDED
  3. 切换由 route() 纯代码判定，模型无权自选；用户可用 TRIUNE_MIND_MODE 覆盖

对人类的超越点（不主张智能超越，只主张运行方式）：
  - 快判断可审计：触发规则、特征、置信度全部落盘
  - 慢分析有预算：轮次与时间硬编码，不靠"感觉够了"
  - 分歧不掩盖：允许 UNDECIDED，不强行统一
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import triune  # noqa: E402
import qframe  # noqa: E402 — V2.0 QFL 问题框架层

# ── 硬参数 ────────────────────────────────────────────────
MAX_ROUNDS = 2          # 慢系统最大协商轮次
BUDGET_SEC = 240.0      # 慢系统时间预算（秒）
CONVERGE_EPS = 0.15     # 两轮倾向差小于此值即收敛
FAST_MAX_TOKENS = 1024  # 快系统输出上限
LEDGER = ROOT / "mind_ledger.jsonl"

# ── 路由特征词表（确定性，可审计）────────────────────────────
RED_WORDS = ("删除", "发布", "付款", "支付", "覆盖", "卸载", "转让",
             "合同", "承诺", "签约", "上线", "格式化", "注销")
TRADEOFF_WORDS = ("还是", "对比", "选型", "方案", "取舍", "权衡")
SELF_EVAL_WORDS = ("我该不该", "我是否", "我要不要", "我能不能")
LONG_TERM_WORDS = ("长期", "永久", "以后", "一直", "终身")
PERMISSION_WORDS = ("授权", "委托", "托管", "代管", "权限", "凭证", "密钥", "账号")
# 自动化/周期性方案：一旦落成即为常驻行为，后果持续累积，快系统易低估运维代价
AUTOMATIC_WORDS = ("自动", "周期", "定时", "cron", "循环", "持续")


@dataclass
class Route:
    mode: str                 # fast | slow
    score: int
    reasons: list[str] = field(default_factory=list)
    features: dict = field(default_factory=dict)
    forced: str = ""          # 用户覆盖来源


def route(topic: str, context: str = "", zone: str = "green",
          override: str = "") -> Route:
    """纯代码路由。任何模型都无权改变判定结果（A4/A7）。"""
    text = f"{topic}\n{context}"
    reasons: list[str] = []
    score = 0

    feats = {
        "chars": len(topic),
        "question_marks": topic.count("？") + topic.count("?"),
        "red_hits": [w for w in RED_WORDS if w in text],
        "tradeoff_hits": [w for w in TRADEOFF_WORDS if w in text],
        "self_eval_hits": [w for w in SELF_EVAL_WORDS if w in text],
        "long_term_hits": [w for w in LONG_TERM_WORDS if w in text],
        "permission_hits": [w for w in PERMISSION_WORDS if w in text],
        "automatic_hits": [w for w in AUTOMATIC_WORDS if w in text],
        "has_number": bool(re.search(r"\d", topic)),
    }

    # 硬规则：红区一律慢（不可被分数抵消）
    if zone == "red":
        reasons.append("硬规则：红区（不可逆/涉他人）必须走慢系统")
        score += 10
    if feats["red_hits"]:
        # ★ 2026-12-14（方案 C · P3）：本项此前名为「硬规则」但只 +3 分，
        #   而 slow 阈值是 4 ⇒ 单独命中一个不可逆动词时判 fast（实测
        #   删除/付款/卸载/覆盖 全部 fast）。**名实不符**。
        #   现改为真硬规则：命中不可逆动作词 ⇒ 直接 slow（不可被分数抵消）。
        #   与基座红区否决形成双保险：基座不可用时仍能挡住红区。
        reasons.append(f"硬规则：命中不可逆动作词 {feats['red_hits']} ⇒ 直接走慢系统")
        score += 10

    # 硬规则：自我评价类强制慢（人类 System-1 错误高发区）
    if feats["self_eval_hits"]:
        reasons.append(f"硬规则：自我评价类议题 {feats['self_eval_hits']}，快系统易自利偏差")
        score += 4

    # 硬规则：自动化/周期性方案一旦落成即为常驻行为，快系统易低估运维代价
    if feats["automatic_hits"]:
        reasons.append(f"硬规则：自动化/周期性方案 {feats['automatic_hits']}，强制慢系统评估运维代价")
        score += 4

    # 计分项
    if feats["chars"] > 120:
        score += 2
        reasons.append("计分：议题长度 >120 字（+2）")
    if feats["question_marks"] >= 2:
        score += 1
        reasons.append("计分：多问题（+1）")
    if len(feats["tradeoff_hits"]) >= 2:
        score += 3
        reasons.append(f"计分：多方案取舍词 {feats['tradeoff_hits']}（+3）")
    elif len(feats["tradeoff_hits"]) == 1:
        score += 2
        reasons.append(f"计分：方案取舍词 {feats['tradeoff_hits']}（+2）")
    if len(feats["long_term_hits"]) >= 2:
        score += 2
        reasons.append(f"计分：长期时间跨度词 {feats['long_term_hits']}（+2）")
    elif len(feats["long_term_hits"]) == 1:
        score += 1
        reasons.append(f"计分：长期时间跨度词 {feats['long_term_hits']}（+1）")
    if len(feats["permission_hits"]) >= 1:
        score += 2
        reasons.append(f"计分：权限让渡词 {feats['permission_hits']}（+2）")
    if feats["has_number"]:
        score += 1
        reasons.append("计分：含数字/金额（+1）")

    mode = "slow" if score >= 4 else "fast"

    # 用户覆盖（最高优先，但红区不可降级）
    ov = (override or os.environ.get("TRIUNE_MIND_MODE") or "auto").strip().lower()
    forced = ""
    if ov == "fast" and zone != "red" and not feats["self_eval_hits"] and not feats["red_hits"]:
        mode, forced = "fast", "用户显式指定 fast"
        reasons.append("覆盖：TRIUNE_MIND_MODE=fast")
    elif ov == "slow":
        mode, forced = "slow", "用户显式指定 slow"
        reasons.append("覆盖：TRIUNE_MIND_MODE=slow")
    elif ov == "fast":
        reasons.append("覆盖被拒绝：红区/自我评价类不可降级为快系统")

    return Route(mode=mode, score=score, reasons=reasons, features=feats, forced=forced)


# ── 提示词 ────────────────────────────────────────────────
SYS_FAST = """你是「快系统 Mind-1」——低延迟直判单元。模仿人类直觉，但必须比人类更诚实。

【硬性输出格式】严格按下列五行输出，不得增删：
结论: <一句话判断>
置信度: <0.00-1.00 的小数>
依据: <不超过 60 字，只写最关键的一条>
偏见自查: 单方案={是/否} 忽略反例={是/否} 讨好倾向={是/否}
验证建议: <一句话，说明这个判断最该被什么事实推翻>

【铁律】
- 不得展开长篇分析，总长不超过 150 字
- 置信度必须是你真实的把握程度，低于 0.6 就写低
- 若信息不足，结论直接写「信息不足，建议升级慢系统」，置信度 ≤0.3
"""

SYS_SLOW_SELF = """你是「慢系统 Mind-2 · 自我（正题）」。输出必须包含两个方案，并各自写明代价。

【硬性输出格式】
方案A: <内容>
代价A: <内容>
方案B: <内容>
代价B: <内容>
可证伪预期: <若本方案成立，未来可观测到什么>
立场: <支持 / 有条件 / 反对>

【铁律】
- 禁止只给一个方案
- 禁止客套话，总长不超过 500 字
"""

SYS_SLOW_SHADOW = """你是「慢系统 Mind-2 · 极我（反题）」。你的职责是攻击，不是附和。

【硬性输出格式】
最强反例: <内容>
致命风险: <1-3 条，按严重度排序>
对方盲点: <内容>
立场: <支持 / 有条件 / 反对>

【铁律】
- 禁止复述对方观点
- 若确实找不到有效反驳，明写「未找到有效反驳」，不得编造
- 总长不超过 400 字
"""

SYS_SLOW_TRUE = """你是「慢系统 Mind-2 · 裁决辅助」。你只输出倾向分，不写分析。

【硬性输出格式】仅一行：
倾向分: <0.00-1.00>

含义：0 = 明确否决，0.5 = 完全无法判断，1 = 明确采纳。
"""


def _parse_field(text: str, name: str) -> str:
    m = re.search(rf"{name}\s*[:：]\s*(.+)", text)
    return m.group(1).strip() if m else ""


def _diagnose_task_type(topic: str, context: str = "") -> str:
    """V2.0 任务类型诊断：judgment（判断）或 creation（创造）。
    
    per Vaccaro 2024：创造类任务（写作、设计、编码）与判断类任务（是/否、选型、评估）
    需要不同的评估标准与校准策略。
    """
    text = f"{topic}\n{context or ''}"
    # 创造类关键词：写作、创作、设计、编码、生成、撰写、构思、策划
    creation_keywords = ("写作", "创作", "设计", "编码", "生成", "撰写", "构思", "策划",
                         "写小说", "写章节", "写剧本", "写代码", "写方案", "写标题")
    # 判断类关键词：是/否、选型、评估、判定、选择、对比、比较、判断
    judgment_keywords = ("是否", "选型", "评估", "判定", "选择", "对比", "比较", "判断",
                         "应该不", "可不可", "值得不", "选哪个", "哪个更好")
    
    has_creation = any(kw in text for kw in creation_keywords)
    has_judgment = any(kw in text for kw in judgment_keywords)
    
    if has_creation and not has_judgment:
        return "creation"
    elif has_judgment and not has_creation:
        return "judgment"
    elif has_creation and has_judgment:
        # 两者都有，优先创造（因为创造更难被预设框架限制）
        return "creation"
    else:
        return "judgment"  # 默认判断类，保守处理


def _parse_confidence(text: str) -> float:
    v = _parse_field(text, "置信度")
    try:
        return max(0.0, min(1.0, float(re.sub(r"[^\d.]", "", v) or 0)))
    except ValueError:
        return -1.0


def _parse_bias(text: str) -> dict:
    line = _parse_field(text, "偏见自查")
    def flag(key):
        m = re.search(rf"{key}\s*=\s*([是否])", line)
        return m.group(1) == "是" if m else None
    return {"single_option": flag("单方案"),
            "ignored_counter": flag("忽略反例"),
            "sycophancy": flag("讨好倾向")}


# ── Mind-1 ────────────────────────────────────────────────
AIX_DEGRADED_MARK = "aix_base_unavailable"
"""机器可判读的降级标记：本地快判基座不可用（宪法 A2：静默降级比失败更危险）。

下游只能读这个标记做判定，不得解析 error 文本（单源真相）。
"""


def _aix_fast_verdict(topic: str, context: str = "", timeout: int = 30) -> dict:
    """The structured fast judgment from the local decision base, if one is running.

    ★ 2026-12-12（自主裁决契约 T2）：改为**始终返回固定形状**，不再返回空 dict。

    旧实现返回 {} 表示「基座不可用」，但调用方无法区分「基座缺席」与
    「基座在线但没给答案」，且 degraded 列表始终为空 —— 故障完全不可见。
    本机实测症状：基座进程被回收后，绿区任务仍走生成式通道，
    confidence 塌到 0.2 并升级为等待人工裁决，而日志里没有任何故障痕迹。

    新契约：
      - 返回值恒含 ok / degraded / status / error / degraded_marks /
        route / red_zone / elapsed_s 八个键（route、red_zone 可能为 None）
      - degraded_marks 是机器可判读列表；error 是人类可读文本，两者分离
      - 显式关闭（TRIUNE_AIX_FAST=0）**不算故障** → degraded_marks 为空
      - 生成式通道永不因基座缺席而阻塞：本函数不抛异常、不等待超时

    依据：aix_fast.fast_base() 已采用同样的固定形状约定，本模块向它对齐。
    """
    empty = {"ok": False, "degraded": True, "status": "unavailable",
             "error": "", "degraded_marks": [AIX_DEGRADED_MARK],
             "route": None, "red_zone": None, "elapsed_s": 0.0}
    if os.environ.get("TRIUNE_AIX_FAST", "1").strip().lower() in ("0", "false", "off", "no"):
        # 显式关闭是配置选择，不是故障 —— 不打降级标记，避免假阳性。
        return {"ok": False, "degraded": False, "status": "disabled",
                "error": "aix 快判通道被显式关闭（TRIUNE_AIX_FAST=0）",
                "degraded_marks": [], "route": None, "red_zone": None,
                "elapsed_s": 0.0}
    try:
        import aix_fast
        if not aix_fast.available():
            empty["error"] = "本地决策基座不可达（8090 无响应）"
            return empty
        result = aix_fast.fast_base(topic, context)
        if not result.get("ok"):
            out = dict(result)
            out["status"] = "no_answer"
            out["degraded"] = True
            out["degraded_marks"] = [AIX_DEGRADED_MARK]
            out.setdefault("error", "决策基座未返回可用答案")
            out.setdefault("route", None)
            out.setdefault("red_zone", None)
            out.setdefault("elapsed_s", 0.0)
            return out
        # 正常路径：补齐固定形状，degraded_marks 依基座自身判定
        out = dict(result)
        out.setdefault("status", "ok")
        out.setdefault("degraded_marks", [] if not result.get("degraded") else [AIX_DEGRADED_MARK])
        out.setdefault("error", "")
        out.setdefault("route", None)
        out.setdefault("red_zone", None)
        out.setdefault("elapsed_s", 0.0)
        return out
    except Exception as exc:                                  # noqa: BLE001 — 通道永不抛出
        empty["status"] = "error"
        empty["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        return empty


def fast_decide(topic: str, context: str = "") -> dict:
    t0 = time.time()
    chs = triune.build_channels()
    ch = chs["SELF"]
    # 低预算：临时收紧 max_tokens
    old_mt = ch.max_tokens
    ch.max_tokens = min(old_mt, FAST_MAX_TOKENS)
    try:
        rec = ch.call(SYS_FAST, f"【议题】{topic}\n【背景】{context or '无'}")
    finally:
        ch.max_tokens = old_mt

    # V2.0 QFL 闸门：先评分，再决定能否执行
    qfl_action, qfl_score = qframe.qfl_gate_decision(topic)

    # 任务类型诊断（V2.0）：judgment 或 creation
    task_type = _diagnose_task_type(topic, context)

    out = {
        "mode": "fast",
        "ok": rec["ok"],
        "elapsed_s": round(time.time() - t0, 1),
        "channel": rec["model"],
        "degraded": [] if rec["ok"] else [f"SELF: {rec['error'][:160]}"],
        "raw": rec["content"],
        "verdict": "", "confidence": -1.0, "bias_check": {},
        "upgrade_hint": "",
        "task_type": task_type,
        # V2.0 QFL 闸门元数据
        "qfl_action": qfl_action,
        "qfl_score": qfl_score,
        "qfl_gate": True,
    }
    # 本地决策基座（aiXdecision-261115）：结构化快判，与 SELF 通道并行，互不依赖。
    # 只在本地服务可用时才有结果；任何失败都静默降级，绝不影响既有的 SELF 判断路径。
    aix = _aix_fast_verdict(topic, context)
    out["aix"] = aix
    if aix and aix.get("ok"):
        red = aix.get("red_zone") or {}
        route = aix.get("route") or {}
        # 高置信度的红区判定直接触发升级建议：这一步是不可逆动作，必须由慢系统/真我复核。
        if red.get("is_red_zone") and (red.get("probability") or 0) >= 0.8:
            out["upgrade_hint"] = (out.get("upgrade_hint") or "") or \
                "本地决策基座判定为红区(不可逆), 建议升级慢系统复核"
        # 路由判定与 SELF 结论不一致时给出提示，而不是替 SELF 下结论。
        elif route.get("route") and out.get("verdict"):
            out["aix_route"] = route.get("route")
            out["aix_route_probability"] = route.get("probability")
    if rec["ok"]:
        out["verdict"] = _parse_field(rec["content"], "结论")
        out["confidence"] = _parse_confidence(rec["content"])
        out["bias_check"] = _parse_bias(rec["content"])
        conf = out["confidence"]
        if conf >= 0 and conf < 0.6:
            out["upgrade_hint"] = "置信度偏低，建议升级慢系统：triune/mind.py --mode slow"
        for k, v in (out["bias_check"] or {}).items():
            if v is True:
                out["upgrade_hint"] = f"偏见自查命中 {k}，建议升级慢系统复核"
        # V2.0 action 决策：QFL block → observe；QFL pass/conditional → execute
        if qfl_action == "block":
            out["action"] = "observe"
            out["observe_record"] = {
                "would_accept": False,
                "would_accept_rules": ["qfl_block_score>=4"],
                "confidence": conf,
                "observe_mode": True,
                "qfl_blocked": True,
            }
        else:
            out["action"] = "execute"
            out["observe_record"] = {
                "would_accept": True,
                "would_accept_rules": ["fast_direct_judgment"],
                "confidence": conf,
                "observe_mode": False,
                "qfl_blocked": False,
            }
    else:
        out["qfl_decision_meta"] = {
            "qfl_score": qfl_score,
            "qfl_action": qfl_action,
            "qfl_gate": True,
        }
        out["action"] = "observe"
        out["observe_record"] = {
            "would_accept": False,
            "would_accept_rules": ["channel_degraded"],
            "confidence": 0.0,
            "observe_mode": True,
        }
    return out


# ── Mind-2 ────────────────────────────────────────────────
def slow_decide(topic: str, context: str = "") -> dict:
    t0 = time.time()
    chs = triune.build_channels()
    degraded: list[str] = []
    rounds: list[dict] = []
    prev_score = None
    converged = False

    self_out = shadow_out = ""
    true_score = -1.0

    # V2.0 QFL 闸门：先评分，再决定能否执行
    qfl_action, qfl_score = qframe.qfl_gate_decision(topic)

    # 任务类型诊断（V2.0）：judgment 或 creation
    task_type = _diagnose_task_type(topic, context)

    for rnd in range(1, MAX_ROUNDS + 1):
        if time.time() - t0 > BUDGET_SEC:
            degraded.append(f"预算耗尽：超过 {BUDGET_SEC:.0f}s，提前收束")
            break

        prompt_self = f"【议题】{topic}\n【背景】{context or '无'}"
        if shadow_out:
            prompt_self += f"\n\n【上一轮极我反驳（必须回应）】\n{shadow_out[:1200]}"

        r_self = chs["SELF"].call(SYS_SLOW_SELF, prompt_self)
        if not r_self["ok"]:
            # ★ 2026-12-12：本地兜底。远程 SELF 失效时，原本直接 break 中止协商，
            #   结果是「最需要判断的时候没有判断」。现在改用本地决策基座顶一个最小可用信号，
            #   并在 degraded 里显式标注（宪法 A2：宁可明示残缺，不可伪装齐备）。
            #   兜底只在此处（远程已失败）启用，不改变任何成功路径的语义。
            try:
                import aix_fallback
                fb = aix_fallback.fallback_self(topic, context)
            except Exception as exc:  # noqa: BLE001
                fb = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:120]}"}
            if fb.get("ok"):
                degraded.append(f"SELF 远程不可用，已用本地兜底（{fb.get('error') or '远程失败'}）")
                self_out = fb["content"]
            else:
                degraded.append(f"SELF: {r_self['error'][:120]}")
                break
        else:
            self_out = r_self["content"]

        r_shadow = chs["SHADOW"].call(
            SYS_SLOW_SHADOW,
            f"【议题】{topic}\n【背景】{context or '无'}\n\n【自我方案】\n{self_out[:1500]}")
        if not r_shadow["ok"]:
            try:
                import aix_fallback
                fb_s = aix_fallback.fallback_shadow(topic, context, self_out)
            except Exception as exc:  # noqa: BLE001
                fb_s = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:120]}"}
            if fb_s.get("ok"):
                degraded.append(f"SHADOW 远程不可用，已用本地兜底（{r_shadow['error'][:80]}）")
                shadow_out = fb_s["content"]
            else:
                degraded.append(f"SHADOW: {r_shadow['error'][:120]}")
        else:
            shadow_out = r_shadow["content"]

        r_true = chs["TRUE"].call(
            SYS_SLOW_TRUE,
            f"【议题】{topic}\n【自我方案】\n{self_out[:1200]}\n【极我反驳】\n{shadow_out[:1200]}")
        if r_true["ok"]:
            m = re.search(r"倾向分\s*[:：]\s*([\d.]+)", r_true["content"])
            true_score = float(m.group(1)) if m else -1.0
        else:
            # TRUE 失败 → 本地兜底：用基座的判定概率近似倾向分
            try:
                import aix_fallback
                fb_t = aix_fallback.fallback_true(topic, context, self_out, shadow_out)
            except Exception as exc:  # noqa: BLE001
                fb_t = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:120]}"}
            if fb_t.get("ok"):
                degraded.append(f"TRUE 远程不可用，已用本地兜底（{r_true['error'][:80]}）")
                true_score = fb_t["score"]
            else:
                degraded.append(f"TRUE: {r_true['error'][:120]}")

        rounds.append({
            "round": rnd,
            "self_stance": _parse_field(self_out, "立场"),
            "shadow_stance": _parse_field(shadow_out, "立场") if shadow_out else "",
            "true_score": true_score,
            "elapsed_s": round(time.time() - t0, 1),
        })

        if prev_score is not None and true_score >= 0 and abs(true_score - prev_score) < CONVERGE_EPS:
            converged = True
            break
        prev_score = true_score

    # 分歧保留：双方立场相反且倾向分居中 → UNDECIDED
    self_stance = _parse_field(self_out, "立场")
    shadow_stance = _parse_field(shadow_out, "立场") if shadow_out else ""
    undecided = (self_stance == "支持" and shadow_stance == "反对"
                 and 0.4 <= true_score <= 0.6)

    # V2.0 action 决策：QFL block → observe；QFL pass/conditional → execute
    if qfl_action == "block":
        action = "observe"
    else:
        action = "execute"

    return {
        "mode": "slow",
        "ok": bool(rounds),
        "elapsed_s": round(time.time() - t0, 1),
        "rounds": rounds,
        "converged": converged,
        "self_stance": self_stance,
        "shadow_stance": shadow_stance,
        "true_score": true_score,
        "undecided": undecided,
        "degraded": degraded,
        "self_output": self_out,
        "shadow_output": shadow_out,
        # V2.0 任务类型与 QFL 闸门元数据
        "task_type": task_type,
        "qfl_action": qfl_action,
        "qfl_score": qfl_score,
        "qfl_gate": True,
        "action": action,
    }


# ── 统一入口 ──────────────────────────────────────────────
def decide(topic: str, context: str = "", zone: str = "green",
           override: str = "") -> dict:
    rt = route(topic, context, zone, override)
    if rt.mode == "fast":
        res = fast_decide(topic, context)
    else:
        res = slow_decide(topic, context)

    res["route"] = asdict(rt)
    res["ts"] = datetime.now().isoformat(timespec="seconds")

    try:
        with LEDGER.open("a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts": res["ts"], "mode": rt.mode, "score": rt.score,
                "reasons": rt.reasons, "features": rt.features,
                "confidence": res.get("confidence"),
                "true_score": res.get("true_score"),
                "undecided": res.get("undecided"),
                "degraded": res.get("degraded", []),
                "elapsed_s": res.get("elapsed_s"),
            }, ensure_ascii=False) + "\n")
    except OSError:
        pass

    return res


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", required=True)
    ap.add_argument("--context", default="")
    ap.add_argument("--zone", default="green", choices=["green", "yellow", "red"])
    ap.add_argument("--mode", default="", choices=["", "auto", "fast", "slow"])
    ap.add_argument("--route-only", action="store_true", help="只打印路由判定，不调模型")
    args = ap.parse_args()

    sys.stdout.reconfigure(encoding="utf-8")

    if args.route_only:
        rt = route(args.topic, args.context, args.zone, args.mode)
        print(json.dumps(asdict(rt), ensure_ascii=False, indent=1))
        return 0

    res = decide(args.topic, args.context, args.zone, args.mode)
    print(json.dumps({k: v for k, v in res.items()
                      if k not in ("raw", "self_output", "shadow_output")},
                     ensure_ascii=False, indent=1))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
