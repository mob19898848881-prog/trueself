#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC-COMPILER · 外部 verifier（**不调 LLM**）。

研究报告 §1 P5 的三条独立实证（Huang ICLR'24 / Kamoi TACL'24 / RefineBench ICLR'26）
指向同一结论：
    **无外部 verifier 的自纠，预期收益 ≈ 0，甚至为负。**
因此本文件是全系统的"承重墙"：所有自我优化提案、所有编译产物的对外可用性，
都必须先过这里。verifier 只做**确定性检查**（单测/规则/数据一致性），
不接受任何模型自评作为输入。

十条判据，全部可复现：
    V1  台账哈希链完整
    V2  共识必须来自 ≥min_support 个**不同上游**（禁止单源冒充共识）
    V3  饱和时 D 不可信 → 等级必须降为 ○ 且信念度 ≤ 0.5
    V4  失败信号必须带原因（禁止静默丢弃）
    V5  幻觉守卫：共识里的数字必须在 ≥2 份信号原文中出现过
    V6  跨源多样性：≥2 份有效信号时，共识须覆盖 ≥2 个上游
    V7  记忆账本哈希链完整
    V8  信念度落在 [0,1] 且与可观测量单调（不得高于理论上界）
    V9  有有效信号时，反馈闭环必须非空
    V10 宪法 A13：产物文本不得出现意识断言
    V11 共识簇内部不得混入**实质对立**的主张（对立检测的判据层兜底）
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from compiler import kernel
from compiler.types import CompiledArtifact, Verdict

# V10 词表：出现即视为越界表述
_CONSCIOUS_CLAIM = re.compile(
    r"(具有意识|拥有意识|已经觉醒|有自我意识|产生了意识|是意识体|具有主观体验|"
     r"qualia|sentient|conscious entity)")

# 否定语境：正当的"声明边界"不能被误判为越界。
# 例：「本层不声称任何载体具有意识（A13）」是**合规**表述，必须放行。
_NEGATION = re.compile(r"(不|非|无|未|勿|禁止|拒绝|谈不上|并非|没有|不得)")


def _is_negated(text: str, start: int, window: int = 14) -> bool:
    """判断命中处是否处在否定语境里（往前看 window 个字符）。"""
    lo = max(0, start - window)
    return bool(_NEGATION.search(text[lo:start]))

_UPPER_CONF = {          # 信念度理论上界：n_ok 越少，客观信息越少
    0: 0.0, 1: 0.55, 2: 0.72, 3: 0.86,
}


def _expected_conf_upper(n_ok: int) -> float:
    return _UPPER_CONF.get(min(n_ok, 3), 0.95)


class Verifier:
    """确定性外部验证器。"""

    def __init__(self, cfg: Optional[dict] = None) -> None:
        self.cfg = cfg or {}

    def check(self, art: CompiledArtifact, *, store=None,
              memory=None) -> dict[str, Any]:
        v: list[Verdict] = []
        v.append(self._v1(store))
        v.append(self._v2(art))
        v.append(self._v3(art))
        v.append(self._v4(art))
        v.append(self._v5(art))
        v.append(self._v6(art))
        v.append(self._v7(memory))
        v.append(self._v8(art))
        v.append(self._v9(art))
        v.append(self._v10(art))
        v.append(self._v11(art))
        hard_fail = [x for x in v if not x.passed and x.severity == "P0"]
        return {
            "passed": not hard_fail,
            "n_pass": sum(1 for x in v if x.passed),
            "n_total": len(v),
            "hard_failures": [x.vid for x in hard_fail],
            "verdicts": [x.to_dict() for x in v],
            "note": "全部为确定性检查，不含任何 LLM 自评（研究报告 §1 P5）。",
        }

    # ------------------------------------------------------------------
    @staticmethod
    def _v1(store) -> Verdict:
        if store is None:
            return Verdict("V1", "台账哈希链完整", True, "未提供台账，跳过", "P2")
        r = store.verify()
        return Verdict("V1", "台账哈希链完整", bool(r.get("chain_ok")),
                       "rows=%s head=%s" % (r.get("rows"), r.get("head")), "P0")

    def _v2(self, art: CompiledArtifact) -> Verdict:
        ms = int(self.cfg.get("min_support", 2))
        bad = [c for c in art.consensus
               if int(c.get("distinct_upstreams", 0)) < ms]
        return Verdict("V2", "共识须≥%d个不同上游" % ms, not bad,
                       "越界共识 %d 条" % len(bad), "P0")

    @staticmethod
    def _v3(art: CompiledArtifact) -> Verdict:
        if not art.saturated:
            return Verdict("V3", "饱和时降级", True, "本轮未饱和", "P0")
        ok = (art.tier == "○" and art.confidence <= 0.5)
        return Verdict("V3", "饱和时降级", ok,
                       "saturated=True → tier=%s conf=%.3f（要求 ○ 且 ≤0.5）"
                       % (art.tier, art.confidence), "P0")

    @staticmethod
    def _v4(art: CompiledArtifact) -> Verdict:
        bad = [s for s in art.signals
               if (not s.get("ok")) and not str(s.get("error") or "").strip()]
        return Verdict("V4", "失败必须有原因", not bad,
                       "无原因的失败信号 %d 条" % len(bad), "P0")

    @staticmethod
    def _v5(art: CompiledArtifact) -> Verdict:
        """幻觉守卫（研究报告 §8.4 Kalai et al.）。
        共识里出现的数字，必须能在 ≥2 份信号原文里找到 —— 否则是编译期凭空造的。"""
        texts = [str(s.get("text") or "") for s in art.signals if s.get("ok")]
        hits, misses = 0, []
        for c in art.consensus:
            ex = str(c.get("exemplar") or "")
            nums = set(re.findall(r"\d+(?:[.,]\d+)?", ex))
            for n in nums:
                if len(n) < 2:
                    continue
                cnt = sum(1 for t in texts if n in t)
                if cnt >= 2:
                    hits += 1
                else:
                    misses.append(n)
        return Verdict("V5", "共识数字须≥2源可溯", not misses,
                       "可溯 %d 个；不可溯 %s" % (hits, misses[:6]), "P1")

    @staticmethod
    def _v6(art: CompiledArtifact) -> Verdict:
        if art.n_ok < 2:
            return Verdict("V6", "跨源多样性", True, "有效信号<2，不适用", "P1")
        ups = {str(m.get("sid")) for c in art.consensus for m in c.get("members", [])}
        ok = len(ups) >= 2 or not art.consensus
        return Verdict("V6", "跨源多样性", ok,
                       "共识涉及上游数=%d（有效信号 %d）" % (len(ups), art.n_ok), "P1")

    @staticmethod
    def _v7(memory) -> Verdict:
        if memory is None:
            return Verdict("V7", "记忆链完整", True, "未提供记忆，跳过", "P2")
        r = memory.verify()
        return Verdict("V7", "记忆链完整", bool(r.get("chain_ok")),
                       "rows=%s live=%s" % (r.get("rows"), r.get("live")), "P0")

    @staticmethod
    def _v8(art: CompiledArtifact) -> Verdict:
        ub = _expected_conf_upper(art.n_ok)
        if art.saturated:
            ub = min(ub, 0.5)
        ok = 0.0 <= art.confidence <= max(ub, 0.0) + 1e-9
        return Verdict("V8", "信念度在理论上界内", ok,
                       "conf=%.3f 上界=%.3f (n_ok=%d)" % (art.confidence, ub, art.n_ok),
                       "P0")

    @staticmethod
    def _v9(art: CompiledArtifact) -> Verdict:
        if art.n_ok == 0:
            return Verdict("V9", "闭环非空", True, "空轮不要求闭环", "P1")
        ok = bool(str(art.feedback_prompt or "").strip())
        return Verdict("V9", "闭环非空", ok, "feedback_prompt 长度=%d"
                       % len(art.feedback_prompt or ""), "P1")

    @staticmethod
    def _v10(art: CompiledArtifact) -> Verdict:
        blob = " ".join([art.compiled_text or "", art.feedback_prompt or "",
                         " ".join(str(c.get("exemplar")) for c in art.consensus)])
        hits = [m for m in _CONSCIOUS_CLAIM.finditer(blob)
                if not _is_negated(blob, m.start())]
        return Verdict("V10", "宪法A13·禁意识断言", not hits,
                       ("越界词：%s" % hits[0].group(0)) if hits
                       else "未发现未加否定的越界表述（合规的边界声明不算越界）",
                       "P0")


    @staticmethod
    def _v11(art: CompiledArtifact) -> Verdict:
        """共识簇内部不得含**实质对立**的主张。

        这是 kernel.py 的 contradiction() 在判据层的兜底：
        即便聚类阈值被调宽、被自我优化改动，只要簇里混进了互斥主张，
        verifier 就会拦下 —— 让"改参数"永远无法绕过正确性。
        """
        bad = []
        for c in art.consensus:
            texts = [str(m.get("text") or "") for m in c.get("members", [])]
            for i in range(len(texts)):
                for j in range(i + 1, len(texts)):
                    sc, rs = kernel.contradiction(texts[i], texts[j])
                    if sc >= 0.45:
                        bad.append({"exemplar": str(c.get("exemplar"))[:60],
                                    "score": round(sc, 3), "reasons": rs})
                        break
        return Verdict("V11", "共识内无实质对立", not bad,
                       ("发现 %d 个簇混入互斥主张：%s" % (len(bad), bad[:2]))
                       if bad else "所有共识簇内部方向一致", "P0")


def check_many(arts: Iterable[CompiledArtifact], **kw) -> dict[str, Any]:
    """批量校验（自我优化 dry-run 用）。"""
    vf = Verifier(kw.pop("cfg", None))
    rows = [vf.check(a, **kw) for a in arts]
    return {
        "n": len(rows),
        "passed": all(r["passed"] for r in rows) if rows else True,
        "per_artifact": [{"serial": a.serial, **r} for a, r in zip(arts, rows)],
    }
