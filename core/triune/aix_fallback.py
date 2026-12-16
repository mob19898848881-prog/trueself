# SPDX-License-Identifier: Apache-2.0
"""慢思考的本地兜底 —— 远程三通道失效时用本地决策基座顶上。

为什么需要
──────────
慢思考（Mind-2）协商 SELF / SHADOW / TRUE 三条通道，全部走远程 API。远程一抖动，
协商就降级：SELF 失败直接中止（break），TRUE 失败则倾向分缺失（true_score = -1），
最终裁决只能给「信息不足，建议升级慢系统」—— 恰恰是最需要判断的时候没有判断。

本机已经常驻跑着 aiXdecision-4B（本地决策基座，一次前向、不生成文本、带校准概率）。
它做不了自由生成，但恰好能做「从给定的几个选项里选」和「判断某命题是否成立」——
这两件事正是慢思考三个角色失败时最需要的最小可用信号。

分工
────
    SELF   失败 → 基座做 choice：从几个标准立场里选一个，产出结构化方案
    SHADOW 失败 → 基座做 predicate：判断该方案有无明显漏洞，产出结构化反驳
    TRUE   失败 → 基座做 predicate：判断该方案是否可接受，用概率近似倾向分

纪律
────
· 只在远程通道**已经失败**时启用，不改变任何成功路径的语义（加性不覆盖）；
· 兜底一旦启用，degraded 里显式标注「已用本地兜底」（宪法 A2：宁可明示残缺）；
· 基座自己也不可用时，返回失败，原有降级行为完全保留；
· 开关 TRIUNE_LOCAL_FALLBACK=0 可一键摘除。
"""
from __future__ import annotations

import os
import re

# 兜底 SELF 用的候选立场（远程 SELF 失败时从中选）
_FALLBACK_STANCES = ("支持", "反对", "有条件支持", "信息不足需补充")

_TRUE_SCALE = 60.0  # 概率 → 倾向分的换算尺度（0.6 → 36 分量级）


def enabled() -> bool:
    return os.environ.get("TRIUNE_LOCAL_FALLBACK", "1").strip().lower() not in (
        "0", "false", "off", "no")


def _base():
    """取到基座客户端；不可用时返回 None。"""
    try:
        import aix_fast
        if not aix_fast.available():
            return None
        return aix_fast
    except Exception:  # noqa: BLE001
        return None


def _call(kind: str, evidence: str, options=None, instructions: str = "") -> dict:
    """调基座。返回 {"ok", "content", "confidence", "error"}。"""
    try:
        import aix_fast
        ch = aix_fast._channel()
        if ch is None:
            return {"ok": False, "content": "", "confidence": 0.0,
                    "error": "本地决策基座未配置"}
        if not aix_fast.available():
            return {"ok": False, "content": "", "confidence": 0.0,
                    "error": "本地决策基座不可达"}

        if kind == "choice":
            question = {
                "type": "choice", "name": "stance",
                "instructions": instructions or "下面哪一个立场最合适?",
                "choices": [{"value": str(v), "description": str(v)} for v in options],
            }
        else:
            question = {"type": "predicate", "name": "holds",
                        "instructions": instructions}

        result = aix_fast._ask(ch, evidence, question)
        if not result.get("ok"):
            return {"ok": False, "content": "", "confidence": 0.0,
                    "error": str(result.get("error") or "基座未给出答案")[:160]}

        answer = result.get("answer") or {}
        if kind == "choice":
            choice = answer.get("choice")
            if choice is None:
                return {"ok": False, "content": "", "confidence": 0.0, "error": "基座未给出选择"}
            confidence = float(answer.get("confidence") or 0.0)
            return {"ok": True,
                    "content": f"立场：{choice}\n置信：{confidence:.3f}",
                    "confidence": confidence, "error": ""}

        probability = float(answer.get("probability") or 0.0)
        return {"ok": True,
                "content": f"判定：{'成立' if probability >= 0.5 else '不成立'}\n"
                           f"概率：{probability:.3f}",
                "confidence": probability, "error": ""}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "content": "", "confidence": 0.0,
                "error": f"{type(exc).__name__}: {str(exc)[:160]}"}


def fallback_self(topic: str, context: str = "") -> dict:
    """SELF 失败时的兜底：让基座从标准立场里选一个。"""
    if not enabled():
        return {"ok": False, "content": "", "confidence": 0.0, "error": "本地兜底已关闭"}
    evidence = f"议题：{topic}\n背景：{context or '无'}"
    result = _call("choice", evidence, options=list(_FALLBACK_STANCES),
                   instructions="针对该议题，下面哪一个立场最合适?")
    if result["ok"]:
        result["content"] = "【本地兜底·非生成式】\n" + result["content"]
    return result


def _stance_contract_enabled() -> bool:
    """兜底输出是否补齐立场字段。

    2026-12-14 实测修复：SHADOW 走本地兜底时，content 不含「立场」字段，
    而 mind.slow_decide 用 _parse_field(shadow_out, "立场") 提取双方立场
    ⇒ 兜底路径下 shadow_stance 恒为空 ⇒ UNDECIDED 永不触发
    （三重 AND 与 OR 语义皆然，因为都要求两侧立场同时存在）。

    修法：让兜底输出契约与远程通道对齐 —— predicate 判定结果映射为立场。
    开关：AIX_FALLBACK_STANCE=0 可一键回到改动前行为（零回归）。
    """
    # 本模块统一用 os.environ 读开关（.env 由外部加载进环境），不直接读文件
    val = os.environ.get("AIX_FALLBACK_STANCE", "1").strip().lower()
    return val not in ("0", "false", "off", "no")


def fallback_shadow(topic: str, context: str = "", self_out: str = "") -> dict:
    """SHADOW 失败时的兜底：判断方案有无明显漏洞。

    ★ 2026-12-14：输出契约补齐 —— 追加「立场: <...>」字段，
      使兜底路径与远程通道的输出格式一致，下游 _parse_field 可正常提取。
      立场映射：有漏洞 → 反对；无漏洞 → 有条件（本地兜底无生成能力，
      不冒充「支持」，以免把「找不到问题」误记为「认可方案」）。
    """
    if not enabled():
        return {"ok": False, "content": "", "confidence": 0.0, "error": "本地兜底已关闭"}
    evidence = (f"议题：{topic}\n背景：{context or '无'}\n"
                f"待反驳方案：{(self_out or '')[:1200]}")
    result = _call("predicate", evidence,
                   instructions="这个方案是否存在明显漏洞或不可接受之处?")
    if result["ok"]:
        content = "【本地兜底·非生成式】\n" + result["content"]
        if _stance_contract_enabled():
            prob = float(result.get("confidence") or 0.0)
            # predicate 的 confidence 语义为「命题成立的置信度」：
            # 「存在漏洞」成立 ⇒ 立场=反对；否则=有条件
            stance = "反对" if prob >= 0.5 else "有条件"
            content += f"\n立场: {stance}\n置信: {prob:.3f}"
            result["stance"] = stance
        result["content"] = content
    return result


def fallback_true(topic: str, context: str = "", self_out: str = "",
                  shadow_out: str = "") -> dict:
    """TRUE 失败时的兜底：用概率近似倾向分。

    返回 {"ok", "score", "content", "error"}，score ∈ [-1, 1]（沿用真我倾向分的量纲）。
    """
    if not enabled():
        return {"ok": False, "score": -1.0, "content": "", "error": "本地兜底已关闭"}
    evidence = (f"议题：{topic}\n背景：{context or '无'}\n"
                f"方案：{(self_out or '')[:1000]}\n"
                f"反驳：{(shadow_out or '')[:1000]}")
    result = _call("predicate", evidence,
                   instructions="综合来看，这个方案是否值得采纳?")
    if not result["ok"]:
        return {"ok": False, "score": -1.0, "content": "", "error": result["error"]}
    probability = float(result.get("confidence") or 0.0)
    # 概率 → 倾向分：0.5 是中性，1.0 是 +60，0.0 是 -60
    score = (probability - 0.5) * 2.0 * (_TRUE_SCALE / 2.0)
    return {"ok": True, "score": round(score, 2),
            "content": f"倾向分：{score:.1f}\n（本地兜底推导，原通道不可用）",
            "error": ""}


def parse_score(content: str) -> float:
    """从兜底文本里取回倾向分。"""
    m = re.search(r"倾向分\s*[:：]\s*(-?[\d.]+)", content or "")
    return float(m.group(1)) if m else -1.0
