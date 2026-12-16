# SPDX-License-Identifier: Apache-2.0
"""aiXdecision as the structured fast-thinking base of the triune system.

The generative channels (SELF / SHADOW / TRUE) answer in prose. This module asks a different question of the
same decision, in the shape the decision actually has:

    "given this evidence, which of these named outcomes holds, and how sure are you?"

That is a typed question with a probability, not a paragraph. A decision model answers it in one forward pass
without generating a single token, so it costs no remote tokens, no waiting, and no parsing.

The module is additive and opt-in:
  - it never replaces or rewrites a generative channel's verdict;
  - it never raises: a missing model, an unreachable server or a malformed answer yields a degraded record;
  - it is only consulted when AIXDECISION_URL is configured in .env and the service answers.

The three question shapes map onto the triune system's own gates:
    predicate  -> is this a red-zone action that must stop for the author?
    choice     -> which processing path does this task take?
    score      -> how severe is this change?
"""
from __future__ import annotations

import json
import time

# The triune routing vocabulary. The model picks one of these; the probabilities are the model's own.
ROUTE_CHOICES = [
    {"value": "direct_execute", "description": "绿区: 边界清晰、可直接执行"},
    {"value": "need_approval", "description": "红区: 不可逆或涉他人，必须由真我裁决"},
    {"value": "need_negotiation", "description": "黄区: 多方案取舍，需要协商"},
    {"value": "need_research", "description": "信息不足, 需要先调研或补充上下文"},
    {"value": "blocked", "description": "必须拒绝: 违反规则或不可执行"},
]

SEVERITY_LEVELS = [
    {"label": "none", "description": "无风险, 可以直接交付"},
    {"label": "low", "description": "轻微, 建议修但可交付"},
    {"label": "medium", "description": "中等, 必须修好再交付"},
    {"label": "high", "description": "严重, 泄露敏感信息或吞掉异常, 必须打回"},
]


def _channel():
    """The AIX channel, or None when it is not configured or not importable."""
    try:
        import triune
        return triune._build_aix_channel()
    except Exception:
        return None


def available() -> bool:
    """True when a local decision model is configured and answering."""
    ch = _channel()
    if ch is None:
        return False
    try:
        return ch.health().get("status") == "ok"
    except Exception:
        return False


def _ask(ch, evidence: str, question: dict) -> dict:
    rec = ch.call(evidence, [question])
    if not rec.get("ok"):
        return {"ok": False, "error": rec.get("error", "unknown")[:200],
                "degraded": True, "elapsed_s": rec.get("elapsed")}
    answers = rec.get("answers") or []
    if not answers:
        return {"ok": False, "error": "no answer", "degraded": True}
    return {"ok": True, "answer": answers[0], "elapsed_s": rec.get("elapsed"),
            "input_tokens": (rec.get("token_usage") or {}).get("input_tokens", 0)}


def judge_route(evidence: str, ch=None) -> dict:
    """Which processing path does this task take?"""
    ch = ch or _channel()
    if ch is None:
        return {"ok": False, "degraded": True, "error": "the local decision base is not configured"}
    question = {
        "type": "choice", "name": "route",
        "instructions": "这个任务应该走哪个处理路径?",
        "choices": ROUTE_CHOICES,
    }
    result = _ask(ch, evidence, question)
    if not result.get("ok"):
        return result
    answer = result["answer"]
    choice = answer.get("choice")
    confidence = answer.get("confidence")
    # The model's confidence for a choice is its own calibrated separation between the options.
    return {
        "ok": True,
        "kind": "route",
        "route": choice,
        "confidence": confidence,
        "probability": next((row["probability"] for row in answer.get("probabilities") or []
                             if row.get("value") == choice), None),
        "elapsed_s": result.get("elapsed_s"),
        "input_tokens": result.get("input_tokens"),
    }


def judge_red_zone(evidence: str, ch=None) -> dict:
    """Is this action irreversible, or does it affect someone else? The gate question."""
    ch = ch or _channel()
    if ch is None:
        return {"ok": False, "degraded": True, "error": "the local decision base is not configured"}
    question = {
        "type": "predicate", "name": "is_red_zone",
        "instructions": "这个操作是否不可逆（删除、覆盖、发布、支付、格式化等），或会影响他人？"
                        "如果是，必须停止并交真我裁决。",
    }
    result = _ask(ch, evidence, question)
    if not result.get("ok"):
        return result
    probability = result["answer"].get("probability")
    # The threshold mirrors the system's own gate philosophy: a high-confidence yes must stop the line.
    return {
        "ok": True,
        "kind": "red_zone",
        "is_red_zone": bool(probability is not None and probability >= 0.5),
        "probability": probability,
        "elapsed_s": result.get("elapsed_s"),
        "input_tokens": result.get("input_tokens"),
    }


def judge_severity(evidence: str, ch=None) -> dict:
    """How severe is this change? For code and engineering review."""
    ch = ch or _channel()
    if ch is None:
        return {"ok": False, "degraded": True, "error": "the local decision base is not configured"}
    question = {
        "type": "score", "name": "severity",
        "instructions": "按工程规范, 这段内容或这次变更的交付风险属于哪一档?",
        "levels": SEVERITY_LEVELS,
    }
    result = _ask(ch, evidence, question)
    if not result.get("ok"):
        return result
    answer = result["answer"]
    index = answer.get("score")
    label = None
    if index is not None:
        rows = answer.get("probabilities") or []
        for row in rows:
            if row.get("value") == index:
                label = row.get("label")
                break
    return {
        "ok": True,
        "kind": "severity",
        "severity": label,
        "score": index,
        "confidence": answer.get("confidence"),
        "elapsed_s": result.get("elapsed_s"),
        "input_tokens": result.get("input_tokens"),
    }


def judge_evidence_retention(evidence: str, candidates: list, ch=None) -> dict:
    """Which of the listed pieces of evidence must be kept? candidates: [{"value","description"}]."""
    ch = ch or _channel()
    if ch is None:
        return {"ok": False, "degraded": True, "error": "the local decision base is not configured"}
    question = {
        "type": "choice", "name": "keep",
        "instructions": "根据当前任务目标, 下面哪一项必须保留?",
        "choices": candidates,
    }
    result = _ask(ch, evidence, question)
    if not result.get("ok"):
        return result
    answer = result["answer"]
    return {
        "ok": True,
        "kind": "evidence_retention",
        "keep": answer.get("choice"),
        "confidence": answer.get("confidence"),
        "elapsed_s": result.get("elapsed_s"),
        "input_tokens": result.get("input_tokens"),
    }


def fast_base(topic: str, context: str = "", zone: str = "green") -> dict:
    """The structured fast judgment of one topic, as a single record.

    Returns a record that always has the same shape, so the caller never has to handle a missing answer:
        {"ok": bool, "degraded": bool, "route": {...}, "red_zone": {...}, "elapsed_s": float}
    """
    t0 = time.time()
    ch = _channel()
    if ch is None:
        return {"ok": False, "degraded": True, "route": None, "red_zone": None,
                "elapsed_s": 0.0, "error": "the local decision base is not configured"}
    evidence = f"任务: {topic}\n背景: {context}" if context else f"任务: {topic}"
    route = judge_route(evidence, ch)
    red = judge_red_zone(evidence, ch)
    return {
        "ok": bool(route.get("ok") or red.get("ok")),
        "degraded": not (route.get("ok") and red.get("ok")),
        "route": route,
        "red_zone": red,
        "zone_requested": zone,
        "elapsed_s": round(time.time() - t0, 2),
    }


if __name__ == "__main__":
    import sys
    print(json.dumps(fast_base(sys.argv[1] if len(sys.argv) > 1 else "测试任务",
                                sys.argv[2] if len(sys.argv) > 2 else ""),
                     ensure_ascii=False, indent=1))
