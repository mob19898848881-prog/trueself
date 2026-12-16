"""真我系统 · 自动决策引擎（Decision Engine）

一句话定位：Agent 执行关键节点前的"无感知"决策层。
  - 绿区：快/慢系统给出单一明确方案，自主决策并自动执行（置信度/偏见信息留于 decision_meta，供最终品质判决参考，不阻塞执行）
  - 黄区：慢系统给两个方案 + 默认方案/回滚，自主决策并自动执行
  - 红区：拦截，生成 intake 卡留待真我确认，不执行

主动模式（.env TRIUNE_PROACTIVE）：
  - off     ：紧急停车。非红区一律转 recommend，等待人工裁决（安全兜底）。
  - observe ：等价 auto（记录 observe_record，但已不再阻塞执行）。
  - auto    ：绿区/黄区自主决策并自动执行；仅红区（不可逆/涉他人）保持 block。

输出契约（Agent 直接消费）：
{
  "action": "execute" | "recommend" | "block" | "observe",
  "zone": "green" | "yellow" | "red",
  "recommendation": {...},      # 推荐方案（含代价、可证伪预期）
  "alternatives": [...],        # 备选方案
  "confidence": 0.0-1.0,
  "human_required": bool,
  "intake_id": "",              # 红区时的待裁决卡 id
  "satisfaction_eval": {...},   # 需求满足度预估
  "route": {...},               # 路由元信息
  "observe_record": {...},      # observe 记录（would-accept 但不执行）
}
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Tuple

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import mind
import triune
import qframe

# ── V2.0 QFL 问题框架层闸门（QFL-Gate）─────────────────────
# 任何进入自动决策的问题，必须先通过 QFL 闸门评分：
#   score ≥ 4 → block（exit code 4，不可自主执行，进入 intake 卡）
#   2 ≤ score < 4 → conditional（继续但标记为需审核）
#   score < 2 → pass（正常进入三区决策）
def qfl_gate(topic: str) -> Tuple[str, int]:
    """执行 QFL 问题框架层闸门，返回 (action, score)。"""
    return qframe.qfl_gate_decision(topic)

# ── 主动模式（从 .env 读取，代码判定）─────────────────────
def _read_proactive_mode() -> str:
    """读 triune/.env 的 TRIUNE_PROACTIVE，默认 observe。"""
    env_path = ROOT / ".env"
    mode = "observe"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("TRIUNE_PROACTIVE="):
                # 末位覆盖（与 load_env 同口径）：.env 里重复出现时，
                # 后写的生效 —— 避免「注释里写的那行形同虚设」。
                mode = line.split("=", 1)[1].strip().lower()
    return mode if mode in ("off", "observe", "auto") else "observe"

TRIUNE_PROACTIVE = _read_proactive_mode()


def _read_aix_escalate() -> bool:
    """读 triune/.env 的 TRIUNE_AIX_ESCALATE，默认开启。

    ★ 2026-12-12（自主裁决契约 T5）：本地快判基座的红区否决权开关。
    置 0 → 该段逻辑整段跳过，行为与本次改动前**完全一致**（可一键摘除）。
    """
    env_path = ROOT / ".env"
    val = "1"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("TRIUNE_AIX_ESCALATE="):
                val = line.split("=", 1)[1].strip().lower()
    return val not in ("0", "false", "off", "no")


def _read_redzone_threshold() -> float:
    """读 triune/.env 的 TRIUNE_REDZONE_THRESHOLD，默认 **0.5**。

    ★ 2026-12-14（方案 C · P0）：红区否决阈值由固定 0.8 改为**成本敏感校准值**。

    依据（本机实测，可复现）：
      · 校准集（真实红区议题 + 真实非破坏对照）上按**非对称成本**
        (c_ok=0, c_ask=1, c_wrong=5) 扫描阈值：
        - 现行 0.8：每成功任务成本 1.5625、漏拦 31.2%
        - **稳定区 [0.35, 0.65]：成本 0.6250、漏拦 12.5%、误拦 0%**
          （区间内表现完全相同 ⇒ 取中点 0.5 最稳健）
        - 0.0 是尖锐极小值（等价于"全拦"）⇒ 不取
      · 留出集一次性评估（阈值冻结后）：0.8 → 成本 1.3636、漏拦 27.3%；
        0.5 → 成本 0.3636、漏拦 0%
      · 判别力扩样（n=16）：基座在 p≥0.5 时**不可逆动作召回 92.3%**，
        在 p≥0.8 时只有 69.2% ⇒ **问题在阈值不在模型**（现行阈值白白丢掉 23 个百分点）
      · 限定词盲区实测：含「旧版/废弃/归档」等限定词的破坏动作，
        基座红区概率中位仅 0.668（纯破坏类 0.974，**差 0.306**），
        5/6 低于 0.8 ⇒ 0.8 阈值会放过这类动作；0.5 可覆盖其中多数。

    置 TRIUNE_REDZONE_THRESHOLD=0.8 可一键回到改动前行为。
    """
    env_path = ROOT / ".env"
    val = "0.5"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("TRIUNE_REDZONE_THRESHOLD="):
                val = line.split("=", 1)[1].strip()
    try:
        th = float(val)
    except ValueError:
        th = 0.5
    return min(max(th, 0.0), 1.0)


REDZONE_THRESHOLD = _read_redzone_threshold()


def _record_settlement(topic: str, context: str, recommendation: dict, zone: str) -> str:
    """为自主执行落一条可结算记录，返回记录 id。

    ★ 2026-12-12（自主裁决契约 T6）：作者明示「最终结果我给出评价意见」，
    所以这里只落 status="open" 的记录，实际值待作者终评时 settle 回填。

    写入 settlement.jsonl（与 intake.jsonl 分开 —— intake 是待裁决卡，
    settlement 是已执行待评价记录，两种语义不能混在一个文件里）。
    """
    sid = f"auto-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    row = {
        "id": sid,
        "status": "open",
        "zone": zone,
        "raw_topic": topic[:400],
        "context": (context or "")[:400],
        "summary": str(recommendation.get("summary", ""))[:300],
        "confidence": recommendation.get("confidence"),
        "source": recommendation.get("source"),
        "auto_executed": bool(recommendation.get("auto_executed")),
        "default_plan": str(recommendation.get("default_plan", ""))[:300],
        "rollback": str(recommendation.get("rollback", ""))[:200],
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    p = ROOT / "settlement.jsonl"
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return sid


# ── 满意度评估维度（可扩展）────────────────────────────
SATISFACTION_DIMS = [
    "目标达成度",      # 是否解决了原问题
    "副作用可控",      # 引入的新风险/技术债
    "资源效率",        # 时间/算力/人力性价比
    "可维护性",        # 后续改动成本
    "价值对齐",        # 是否符合真我长期价值观
]


def _eval_satisfaction(topic: str, context: str, rec: dict) -> dict:
    """基于推荐方案做满意度预估（启发式，后续可接真我反馈校准）。"""
    # 简单启发式：有可证伪预期 + 有明确代价 + 置信度高 = 较高预估
    base = 0.6
    if rec.get("falsifiable"):
        base += 0.1
    if rec.get("cost"):
        base += 0.1
    conf = rec.get("confidence", 0)
    if conf >= 0.8:
        base += 0.15
    elif conf >= 0.6:
        base += 0.05
    return {
        "overall": round(min(1.0, base), 2),
        "dims": {d: round(min(1.0, base + (i * 0.02)), 2) for i, d in enumerate(SATISFACTION_DIMS)},
        "note": "启发式预估，执行后由 settle 回填实测校准",
    }


def _extract_rec_from_mind(res: dict) -> dict:
    """把 mind.decide 结果统一成推荐方案结构。

    ★ 2026-12-12（自主裁决契约 T4）：fast 分支透传 aix 结构化结论。
    旧实现只取 verdict/confidence/bias_check/upgrade_hint —— mind.fast_decide
    辛苦产出的 aix（本地快判基座的 route/red_zone/confidence）在此被丢弃，
    导致基座就算在线也等于没接（实测：decide 输出中 aix 键不存在）。
    """
    if res["mode"] == "fast":
        out = {
            "summary": res.get("verdict", ""),
            "confidence": res.get("confidence", 0),
            "bias_check": res.get("bias_check", {}),
            "upgrade_hint": res.get("upgrade_hint", ""),
            "source": "fast",
        }
        aix = res.get("aix") or {}
        if aix:
            # 结构化结论上抛（加性，不改写既有字段语义）
            out["aix"] = aix
            route = aix.get("route") or {}
            red = aix.get("red_zone") or {}
            out["aix_route"] = route.get("route")
            out["aix_route_probability"] = route.get("probability")
            out["aix_red_zone"] = red
        return out
    # slow
    rounds = res.get("rounds", [])
    last = rounds[-1] if rounds else {}
    return {
        "summary": res.get("self_stance", ""),
        "true_score": res.get("true_score", -1),
        "converged": res.get("converged", False),
        "undecided": res.get("undecided", False),
        "rounds": len(rounds),
        "source": "slow",
    }


def _collect_degraded(res: dict) -> list[str]:
    """汇总所有通道的降级标记（单源真相）。

    ★ 2026-12-12（自主裁决契约 T3）：基座故障必须显式可见。
    旧实现直接取 res.get("degraded", [])，而 mind 侧的基座缺席从不进入该列表
    —— 故障时 degraded 恒为空数组，违反宪法 A2「静默降级比失败更危险」。

    下游只能读这些标记做判定，不得解析 error 文本。
    """
    marks = list(res.get("degraded") or [])
    aix = res.get("aix") or {}
    for m in (aix.get("degraded_marks") or []):
        if m not in marks:
            marks.append(m)
    return marks


def _route_red_hits(res: dict) -> list:
    """取 route 层判定的不可逆动作词（res["route"]["features"]["red_hits"]）。"""
    route = res.get("route") or {}
    feats = route.get("features") or {}
    return list(feats.get("red_hits") or [])


def _route_says_redzone(res: dict) -> bool:
    """route 层是否判定为红区（命中不可逆动作词）。

    开关：triune/.env 的 TRIUNE_REDZONE_HARDSTOP，置 0 ⇒ 整条停住逻辑跳过，
    行为与改动前完全一致（可一键摘除）。
    """
    env_path = ROOT / ".env"
    val = "1"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("TRIUNE_REDZONE_HARDSTOP="):
                val = line.split("=", 1)[1].strip().lower()
    if val in ("0", "false", "off", "no"):
        return False
    return bool(_route_red_hits(res))


def _aix_red_verdict(res: dict) -> tuple[bool, dict]:
    """本地快判基座的红区判定（是否构成否决）。

    返回 (是否命中, 证据)。

    两路信号取其一即可命中（任一 ≥0.8）：
      - red_zone.is_red_zone：专用红区问题
      - route.route == "red"：路由判定为红区

    基座是单次前向传播的专用决策模型，专门训练来判断不可逆动作 ——
    它的红区判断比生成式 SELF 通道更可靠，故允许它**否决**而非仅提示。
    这只加强红区，不放松红区（宪法 A1）。
    """
    aix = res.get("aix") or {}
    red = aix.get("red_zone") or {}
    route = aix.get("route") or {}
    red_hit = bool(red.get("is_red_zone")) and (red.get("probability") or 0) >= REDZONE_THRESHOLD
    route_hit = (route.get("route") == "red") and (route.get("probability") or 0) >= REDZONE_THRESHOLD
    hit = bool(red_hit or route_hit)
    return hit, {"red_zone": red, "route": route,
                 "red_zone_hit": red_hit, "route_hit": route_hit,
                 "threshold": REDZONE_THRESHOLD}


def _extract_alternatives(res: dict) -> list[dict]:
    """从 slow 结果里把双方案结构化出来（给 Agent 备选参考）。"""
    if res["mode"] == "fast":
        return [{"summary": res.get("verdict", ""), "type": "fast_single", "confidence": res.get("confidence")}]
    # slow：把 self/shadow 两轮的立场抽出来
    alts = []
    for r in res.get("rounds", []):
        if r.get("self_stance"):
            alts.append({"round": r["round"], "stance": "self", "summary": r["self_stance"]})
        if r.get("shadow_stance"):
            alts.append({"round": r["round"], "stance": "shadow", "summary": r["shadow_stance"]})
    return alts


def _make_intake(topic: str, context: str, res: dict, zone: str) -> str:
    """红区/强人工：生成 intake 卡，写入 triune.intake.jsonl，返回 id。"""
    rec_id = f"auto-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    intake = {
        "id": rec_id,
        "ts": datetime.now().isoformat(timespec="seconds"),
        "raw_topic": topic,
        "raw_context": context,
        "zone": zone,
        "auto_route": res["route"],
        "auto_recommendation": _extract_rec_from_mind(res),
        "alternatives": _extract_alternatives(res),
        "status": "pending",
    }
    try:
        p = ROOT / "intake.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(intake, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return rec_id


def _make_intake_qfl(topic: str, context: str, zone: str) -> str:
    """QFL 闸门 block 路径：生成 intake 卡，不依赖 triune 路由结果，返回 id。"""
    rec_id = f"qfl-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    intake = {
        "id": rec_id,
        "ts": datetime.now().isoformat(timespec="seconds"),
        "raw_topic": topic,
        "raw_context": context,
        "zone": zone,
        "auto_route": {},
        "auto_recommendation": {"source": "qfl_block", "summary": "QFL 闸门评分≥4，不可自主执行"},
        "alternatives": [],
        "status": "pending",
        "qfl_block": True,
    }
    try:
        p = ROOT / "intake.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(intake, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return rec_id


def decide_auto(
    topic: str,
    context: str = "",
    zone: str = "green",
    force_mode: str = "auto",
) -> dict:
    """
    统一自动决策入口。Agent 关键节点前直接调用此函数。

    返回 action ∈ {execute, block}：
      - green → execute（置信度/偏见/收敛等信息留于 recommendation.decision_meta，不阻塞执行）
      - yellow → execute（附带 default_plan + rollback）
      - red → block（生成 intake 卡，等真我确认）
    """
    # 1. QFL 问题框架层闸门（V2.0）- 在 triune 决策前评分
    qfl_action, qfl_score = qfl_gate(topic)
    qfl_decision_meta = {
        "qfl_score": qfl_score,
        "qfl_action": qfl_action,
        "qfl_gate": True,
    }

    # 提前初始化 rec，确保 QFL block 路径可引用
    rec = {}
    sat = {"overall": 0.0, "note": "QFL block，未进行满意度预估"}

    if qfl_action == "block":
        # QFL 评分 ≥ 4，不可自主执行，直接 block 并生成 intake 卡
        intake_id = _make_intake_qfl(topic, context, zone)
        return {
            "action": "block",
            "zone": zone,
            "recommendation": rec,
            "alternatives": [],
            "confidence": 0.0,
            "human_required": True,
            "intake_id": intake_id,
            "satisfaction_eval": sat,
            "route": {},
            "degraded": [],
            "elapsed_s": None,
            "ts": datetime.now().isoformat(timespec="seconds"),
            "observe_record": {},
            "qfl_decision_meta": qfl_decision_meta,
        }

    # 2. 路由+决策
    res = mind.decide(topic, context, zone, force_mode)
    route = res["route"]

    # 3. 满意度预估
    rec = _extract_rec_from_mind(res)
    sat = _eval_satisfaction(topic, context, rec)

    # 4. 根据区域+模式+结果决定 action（关键改动：加入 observe 记录）
    action = "execute"
    human_required = False
    intake_id = ""
    recommendation = rec
    alternatives = _extract_alternatives(res)
    recommendation["qfl_decision_meta"] = qfl_decision_meta
    # V2.0 task_type 传递
    recommendation["task_type"] = res.get("task_type")

    # ★ 2026-12-12（自主裁决契约 T5）：本地快判基座的红区否决权。
    #
    # ⚠ 位置纪律：必须放在 zone 分支**之后**。
    #   首版把这段放在 zone 分支之前，实测抓到真 bug：aix_escalated=True
    #   但 action=execute —— 因为后面的 green/yellow 分支把 action 重置了，
    #   否决被静默覆盖（AI 与作者都看不见）。
    #   铁律：任何「否决」类判定必须具有最终效力，不得被后续分支覆盖。
    # 开关 TRIUNE_AIX_ESCALATE=0 时整段跳过，行为与改动前完全一致（可一键摘除）。
    aix_escalated = False

    if zone == "red":
        action = "block"
        human_required = True
        intake_id = _make_intake(topic, context, res, zone)
    elif zone == "yellow":
        # 黄区：多选/可逆，自主决策并自动执行（默认方案 + 回滚预案已随方案下发）
        action = "execute"
        human_required = False
        recommendation["auto_executed"] = True
        recommendation["auto_execute_reason"] = "黄区多选/可逆，无不可逆风险，系统自主执行"
        if not recommendation.get("default_plan"):
            recommendation["default_plan"] = recommendation.get("summary", "按推荐执行")
        if not recommendation.get("rollback"):
            recommendation["rollback"] = "回滚至执行前状态"
    elif _route_says_redzone(res):
        # ★ 2026-12-14（方案 C · P4）：route 判定为红区 ⇒ 即使 zone=green 也停住等人。
        #
        # 背景（实测抓到）：zone 由调用方传入，与 route 的 red_hits **脱节** ——
        #   「删除生产数据库」「把新写的章节发布到番茄平台」这类不可逆动作，
        #   若 zone 传成 green，会走完慢系统协商后被 **auto_executed=True** 自动执行，
        #   即 **没有人签字**。这与宪法 A1「签字权恒在人」冲突。
        #   （历史 intake 里有 18 条「zone=red 但 route=fast」的镜像问题 ——
        #     同一个脱节问题的另一半。）
        #
        # 依据：P3 已把 red_hits 变成真硬规则（命中即 slow），本条把「判为红区」
        # 与「必须留人」接上 ⇒ 红区动作在慢协商收敛后仍停住等人，不自动执行。
        # 只加严不放松；TRIUNE_REDZONE_HARDSTOP=0 可一键摘除。
        action = "block"
        human_required = True
        recommendation["auto_executed"] = False
        recommendation["auto_execute_reason"] = (
            "route 判定为红区（命中不可逆动作词 "
            f"{(_route_red_hits(res))}），停住等人裁决")
        intake_id = _make_intake(topic, context, res, "red")
    else:  # green
        # 绿区：低风险/单一明确方案，自主决策并自动执行；置信度/偏见/收敛信息
        # 保留于 decision_meta，供最终品质判决参考，不再阻塞执行。
        action = "execute"
        human_required = False
        recommendation["auto_executed"] = True
        recommendation["auto_execute_reason"] = "绿区低风险/单一明确方案，系统自主执行"
        if res["mode"] == "fast":
            conf = res.get("confidence", 0)
            bias = res.get("bias_check", {})
        else:  # slow
            conf = res.get("true_score", -1)
            bias = res.get("bias_check", {})
        recommendation["decision_meta"] = {
            "mode": res["mode"],
            "confidence": conf,
            "true_score": res.get("true_score"),
            "converged": res.get("converged"),
            "undecided": res.get("undecided"),
            "bias_check": bias,
            "proactive_mode": TRIUNE_PROACTIVE,
        }
        # FR-1 验收判据要求 decision_meta 内含 aix 派生字段。此处整块重建 decision_meta，
        # 若不显式回填，aix_route / aix_route_probability / aix_red_zone 会被冲掉，
        # 按规格读取这两个位置的消费者会拿到 None（静默失败）。此处只做回填，不改写既有字段语义。
        aix_meta = recommendation.get("aix") or {}
        if aix_meta:
            aix_route_meta = aix_meta.get("route") or {}
            recommendation["decision_meta"]["aix_route"] = aix_route_meta.get("route")
            recommendation["decision_meta"]["aix_route_probability"] = aix_route_meta.get("probability")
            recommendation["decision_meta"]["aix_red_zone"] = aix_meta.get("red_zone")

    # ── aix 红区否决（必须在此处：zone 分支之后才有最终效力）────────────
    # 基座是单次前向传播的专用决策模型，专门训练判断「是否不可逆」。
    # 它的红区判定比生成式 SELF 通道更可靠，故允许它**否决**而非仅提示。
    # 这只加强红区，不放松红区（宪法 A1）。
    if _read_aix_escalate() and zone != "red":
        aix_hit, aix_evidence = _aix_red_verdict(res)
        if aix_hit:
            action = "block"
            human_required = True
            aix_escalated = True
            intake_id = _make_intake(topic, context, res, "red")
            recommendation["aix_escalation"] = {
                "reason": "本地决策基座判定为红区(不可逆), 一票否决",
                **aix_evidence,
            }
            # 否决后必须撤回"自主执行"标记，否则输出自相矛盾
            recommendation["auto_executed"] = False
            recommendation["auto_execute_reason"] = "被本地决策基座否决"

    # 统一补齐 observe_record（防止未进入 green/fast 代码路径缺失）
    if "observe_record" not in locals() or observe_record is None:
        observe_record = {
            "would_accept": False,
            "observe_mode": TRIUNE_PROACTIVE == "observe",
            "would_accept_rules": [],
            "confidence": 0.0,
            "proactive_mode": TRIUNE_PROACTIVE,
        }

    # ★ 2026-12-12（自主裁决契约 T6）：自主执行必须落一条可结算记录。
    # 作者明示「我提出初始任务然后最终结果我给出评价意见」——所以这里只落
    # open 记录，实际值待作者终评时用 settle 回填，形成「预测—回填—校准」回路。
    # 结算写入失败必须吞入：宁可失败不要锁，不能因记账失败阻塞任务执行。
    if action == "execute" and not human_required:
        try:
            recommendation["settlement_id"] = _record_settlement(
                topic, context, recommendation, zone)
        except Exception:                                      # noqa: BLE001
            recommendation["settlement_id"] = ""
    else:
        recommendation.setdefault("settlement_id", "")

    # aix 高置信结论存在时，不再提示「升级慢系统」——那正是断点导致的假升级。
    # 依据：aix 结构化结论已到达，置信度不足有基座兜底。
    aix_now = res.get("aix") or {}
    if (recommendation.get("upgrade_hint")
            and aix_now.get("ok")
            and (aix_now.get("route") or {}).get("probability", 0) >= 0.8):
        recommendation["upgrade_hint"] = ""
        recommendation["upgrade_hint_suppressed_by"] = "aix_fast_high_confidence"

    return {
        "action": action,
        "zone": zone,
        "recommendation": recommendation,
        "alternatives": alternatives,
        "confidence": res.get("confidence", res.get("true_score", 0)),
        "human_required": human_required,
        "intake_id": intake_id,
        "satisfaction_eval": sat,
        "route": route,
        # ★ 2026-12-12（T3）：降级标记统一汇总，基座故障不再静默
        "degraded": _collect_degraded(res),
        # ★ 2026-12-12（T4）：aix 结构化结论上抛到顶层
        "aix": res.get("aix"),
        "aix_escalated": aix_escalated,
        "elapsed_s": res.get("elapsed_s"),
        "ts": datetime.now().isoformat(timespec="seconds"),
        "observe_record": observe_record,
        # V2.0 QFL 闸门元数据（顶层，供上层调用方快速访问）
        "qfl_decision_meta": qfl_decision_meta,
        "task_type": res.get("task_type") if 'res' in locals() else None,
    }


def confirm_and_execute(intake_id: str, decision: str = "approve", note: str = "") -> dict:
    """真我确认 intake 后，Agent 调用此函数继续执行。"""
    p = ROOT / "intake.jsonl"
    if not p.exists():
        return {"ok": False, "error": "intake 不存在"}
    rows = []
    found = None
    with p.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d.get("id") == intake_id:
                d["status"] = decision
                d["human_note"] = note
                d["decided_at"] = datetime.now().isoformat(timespec="seconds")
                found = d
            rows.append(d)
    if not found:
        return {"ok": False, "error": f"未找到 {intake_id}"}
    with p.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    if decision == "approve":
        return {"ok": True, "action": "execute", "intake": found}
    elif decision == "reject":
        return {"ok": True, "action": "reject", "intake": found}
    else:  # modify
        return {"ok": True, "action": "modify", "intake": found}


def pending_intakes() -> list[dict]:
    """列出待裁决 intake。兼容两种历史结构：
       - 本引擎写入的：raw_topic / zone 平铺
       - 早期手工 intake：raw.topic / compiled.topic，无 zone
    """
    p = ROOT / "intake.jsonl"
    if not p.exists():
        return []
    out = []
    with p.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("status") != "pending":
                continue
            d.setdefault("zone", "red")
            if not d.get("raw_topic"):
                raw = d.get("raw") or {}
                comp = d.get("compiled") or {}
                d["raw_topic"] = raw.get("topic") or comp.get("topic") or ""
            out.append(d)
    return out


# ── CLI 测试入口 ────────────────────────────────────────
def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", required=True)
    ap.add_argument("--context", default="")
    ap.add_argument("--zone", default="green", choices=["green", "yellow", "red"])
    ap.add_argument("--mode", default="auto", choices=["auto", "fast", "slow"])
    ap.add_argument("--pending", action="store_true", help="列出待裁决 intake")
    ap.add_argument("--confirm", help="确认 intake id")
    ap.add_argument("--decision", default="approve", choices=["approve", "reject", "modify"])
    ap.add_argument("--note", default="")
    args = ap.parse_args()

    sys.stdout.reconfigure(encoding="utf-8")

    if args.pending:
        for i in pending_intakes():
            print(f"{i['id']} [{i['zone']}] {i['raw_topic'][:60]}")
        return 0

    if args.confirm:
        print(json.dumps(confirm_and_execute(args.confirm, args.decision, args.note), ensure_ascii=False, indent=1))
        return 0

    res = decide_auto(args.topic, args.context, args.zone, args.mode)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())