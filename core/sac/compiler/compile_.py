#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC-COMPILER · 本地编译器（核心）。

一句话职责：把 N 份来自不同大模型的**原始信号**编译成**一份本地判定**，
并把这份判定既落成记忆、又变成下一轮的输入（闭环）。

七步流水线（全部确定性代码，无一处依赖模型自评）：

  ① 取信   → 只收 ok 信号；失败的显式留档（不静默丢）
  ② 切分   → 按句切 claim，抽数字/极性/关系标记
  ③ 聚合   → 分型加权核算相似度，贪心聚类（≥2 个**不同上游**才算共识）
  ④ 度量   → 分歧指数 D + 分通道分解 + **饱和显式报告**（RM-6）
  ⑤ 分级   → 证据等级 A/B/C/○/✗（按文档 §0.1 采信规则）
  ⑥ 合成   → 编译摘要 + 信念度（由代码算，不由模型自报）
  ⑦ 闭环   → 生成 feedback_prompt 注入下一轮；产物交 store 落盘

研究报告 §1 P5 硬约束（已写入宪法）：
    无外部 verifier 的 self-improvement 预期收益 ≈ 0 甚至为负。
    因此本编译器**不把"模型自评"写进任何一处分值**；
    信念度只由 (n_ok, coverage, D, saturated, 上游多样性) 五个可观测量决定。
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any, Optional

from compiler import kernel
from compiler.types import Claim, Cluster, CompiledArtifact, Signal

# --------------------------------------------------------------------------
# 配置默认值（可被 compiler/config.json 覆盖）
# --------------------------------------------------------------------------

DEFAULTS: dict[str, Any] = {
    "min_support": 2,             # 共识最少需要几个**不同上游**
    "cluster_sim": 0.62,          # 通用聚类阈值
    "conclusion_sim": 0.42,       # 结论句专用阈值（更低，但配 stance/contradiction 否决权）
    "agree_ratio": 0.45,          # 立场一致路径的词面下限系数
    "conflict_lo": 0.30,          # 与共识"沾边但不一致"的下界（判定异见）
    "conflict_hi": 0.78,          # 上界
    "claim_min_chars": 12,        # 太短的句子不作为 claim
    "claim_max": 24,              # 每条信号最多取多少 claim（防止长文淹没）
    "max_signals": 6,
    "tier_a_min_upstreams": 3,
    "tier_b_min_upstreams": 2,
    "evasive_penalty": 0.5,       # 疑似拒答信号的权重折减
    "saturation_anchor": kernel.SATURATION_ANCHOR,
    "saturation_spread": kernel.SATURATION_SPREAD,
}

_SENT_SPLIT = re.compile(r"(?<=[。！？；;!?\.])\s*|\n{1,}")
_HEADING = re.compile(r"^\s*(#{1,6}|[-*•]\s|\d+[.)、]\s)")

# 结论句标记：模型给出判断时，通常有一句短句承载"结论"
_CONCLUSION_MARK = re.compile(
    r"(结论|综上|因此|所以|故|可见|可见得|核心是|关键是|本质是|"
     r"应当|应该|建议|必须|不宜|不可|最佳|首选|优先级|优于|不如|先做|先上)")

# 低频"套话"片段：出现在几乎所有模型输出里，不构成有效主张
_BOILER = re.compile(r"(^以下是|总的来说|综上所述|总结一下|需要注意|希望对你有帮助|"
                     r"以上内容|仅供参考|如有疑问)")


# --------------------------------------------------------------------------
# ② 切分
# --------------------------------------------------------------------------

def split_claims(text: str, cfg: dict) -> list[Claim]:
    out: list[Claim] = []
    lo = int(cfg.get("claim_min_chars", 12))
    for chunk in _SENT_SPLIT.split(text or ""):
        s = _HEADING.sub("", (chunk or "").strip())
        if len(s) < lo or _BOILER.search(s):
            continue
        kind = "assert"
        pol = kernel.polarity(s)
        nums = kernel.numbers(s)
        if nums:
            kind = "number"
        if pol < 0:
            kind = "negate" if kind == "assert" else kind
        if kernel.looks_evasive(s):
            kind = "hedge"
        # 指纹：去掉标点/空白后的字符 4-gram 集合哈希（簇聚合用，防止近重复占位）
        key = _fingerprint(s)
        out.append(Claim(sid=-1, idx=len(out), text=s, kind=kind,
                         polarity=pol, numbers=nums, key=key))
        if len(out) >= int(cfg.get("claim_max", 24)):
            break
    return out


def extract_conclusion(text: str, cfg: dict) -> Optional[Claim]:
    """抽取"结论句"并单独标为 kind='conclusion'。

    实测驱动的必要性：两条来自不同模型、**结论完全一致**（都答"先做故障转移"）
    的 70 字回答，整体相似度只有 0.27 —— 因为它们的**论据**完全不同
    （一边算可用性 99%→99.99%，一边算风险 10 倍）。
    整体比较必然失败，但两者的结论句几乎逐字相同。
    所以结论必须被单独抽出来参与聚类，否则跨模型共识永远形不成。
    """
    sents = []
    for chunk in _SENT_SPLIT.split(text or ""):
        s = _HEADING.sub("", (chunk or "").strip())
        if len(s) < 4 or _BOILER.search(s):
            continue
        sents.append(s)
    if not sents:
        return None
    cands = [s for s in sents if _CONCLUSION_MARK.search(s)]
    if not cands:
        cands = [min(sents, key=len)]        # 没有标记句时退化为最短句
    # 取"最短的候选" —— 结论句通常短而确定；长句里混着论据
    pick = min(cands, key=len)
    if len(pick) < 4:
        return None
    return Claim(sid=-1, idx=-1, text=pick, kind="conclusion",
                 polarity=kernel.polarity(pick), numbers=kernel.numbers(pick),
                 key=_fingerprint(pick))


_PUNCT = re.compile(r"[\s,，。；;：:、！!？?“”\"'（）()【】\[\]—\-…·]+")


def _fingerprint(s: str) -> str:
    t = _PUNCT.sub("", s)
    grams = sorted({t[i:i + 4] for i in range(max(0, len(t) - 3))})
    return hashlib.sha1("|".join(grams).encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------
# ③ 聚类
# --------------------------------------------------------------------------

def cluster_claims(claims: list[Claim], cfg: dict) -> list[Cluster]:
    """对**跨信号**的 claim 做贪心聚类。同一条信号内部不聚类（不算共识）。

    三条汇聚路径（前两条对所有 claim 生效，第三条只对结论句生效）：
      ① 词面相似     sim >= cluster_sim                      （通用，默认 0.62）
      ② 立场一致     stance == 'agree' 且 sim >= cluster_sim*agree_ratio
      ③ 结论趋同     sim >= conclusion_sim 且 非对立          （默认 0.42）

    为什么③要单独设一个更低的阈值，并配一对**否决权**：
      结论句天然短（十几个字）、措辞差异大，通用阈值 0.62 会把真正一致的结论
      挡在门外 —— 实测两条结论（"故障转移应优先于级联路由。" vs
      "结论：在本地网关里，应先做故障转移，再做级联路由。"）只有 0.486。
      但放低阈值会引入误聚风险，因此③必须同时满足：
        · stance != 'opposite'（反义组方向不得相反）
        · contradiction < 0.30（不得有实质对立证据）
      这两条否决权让"结论趋同"只在**确有同向判断**时成立。

    ⚠ ②③ 都**不适用于普通论据句**，这是实测教训：
      对立的两个结论（"先做故障转移" vs "先做级联路由"）里都出现了"减少/降低"
      （一个说减少停机时间、一个说降低成本），基于反义组的立场判定会误判 agree；
      若允许论据句走②，两个相反的结论会被聚成"共识"。
      结论对不对，只能由结论句之间比，不能由论据里的偶然同向词决定。
    """
    thr = float(cfg.get("cluster_sim", 0.62))
    ratio = float(cfg.get("agree_ratio", 0.45))
    cthr = float(cfg.get("conclusion_sim", 0.42))
    clusters: list[Cluster] = []
    for cl in claims:
        best: Optional[Cluster] = None
        best_sim = 0.0
        best_path = ""
        for c in clusters:
            if any(m["sid"] == cl.sid for m in c.members):
                continue                      # 同一上游的复述不算共识
            s = kernel.sim(cl.text, c.exemplar)
            st = kernel.stance(cl.text, c.exemplar)
            contra = kernel.contradiction(cl.text, c.exemplar)[0]
            c_is_conc = any(m.get("kind") == "conclusion" for m in c.members)
            both_conc = (cl.kind == "conclusion") and c_is_conc
            if s >= thr:
                hit, path = True, "词面"
            elif both_conc and st == "agree" and s >= thr * ratio:
                hit, path = True, "结论一致"
            elif both_conc and s >= cthr and st != "opposite" and contra < 0.30:
                hit, path = True, "结论趋同"
            else:
                hit, path = False, ""
            if hit and s > best_sim:
                best, best_sim = c, s
                best_path = path
        if best is None:
            clusters.append(Cluster(cid=len(clusters), exemplar=cl.text,
                                    members=[], support=0, mean_sim=1.0))
            best = clusters[-1]
            best_sim = 1.0
            best_path = "新簇"
        best.members.append({"sid": cl.sid, "text": cl.text,
                             "sim": round(best_sim, 4), "kind": cl.kind,
                             "numbers": list(cl.numbers), "via": best_path,
                             "stance": kernel.stance(cl.text, best.exemplar)})
        ups = {m["sid"] for m in best.members}
        best.support = len(ups)
        best.mean_sim = round(sum(m["sim"] for m in best.members) / len(best.members), 4)
        # 范例取最长的一条（信息量最大），不是取第一条
        best.exemplar = max((m["text"] for m in best.members), key=len)
    for c in clusters:
        c.distinct_upstreams = len({m["sid"] for m in c.members})
    return merge_duplicate_clusters(clusters, cfg)


def merge_duplicate_clusters(clusters: list[Cluster], cfg: dict) -> list[Cluster]:
    """合并"实质上同一个簇"的重复簇。

    实测驱动的必要性：贪心聚类时，同一个主张可能被两条措辞不同的 claim
    各自开成一簇（因为范例文本不同、相似度略低于阈值），
    于是最终报告里出现两行**内容一模一样**的共识 —— 看起来像两条独立结论，
    实际上是一条。这会虚增共识数量，破坏"共识条数"作为指标的可信度。

    合并判据（任一命中）：
      · 范例指纹相同
      · 范例相似度 >= merge_sim（默认 0.92）
    合并后取并集成员，support 按**不同上游**重算。
    """
    if len(clusters) < 2:
        return clusters
    msim = float(cfg.get("merge_sim", 0.92))
    out: list[Cluster] = []
    for c in clusters:
        target = None
        for o in out:
            same_fp = _fingerprint(c.exemplar) == _fingerprint(o.exemplar)
            if same_fp or kernel.sim(c.exemplar, o.exemplar) >= msim:
                target = o
                break
        if target is None:
            out.append(c)
            continue
        seen = {m["sid"] for m in target.members}
        for m in c.members:
            if m["sid"] not in seen:
                target.members.append(m)
                seen.add(m["sid"])
        target.distinct_upstreams = len(seen)
        target.support = len(seen)
        target.exemplar = max((m["text"] for m in target.members), key=len)
        nums = [m["sim"] for m in target.members if m.get("via") != "新簇"]
        target.mean_sim = round(sum(nums) / len(nums), 4) if nums else 1.0
        target.merged = getattr(target, "merged", 0) + 1
    for i, c in enumerate(out):
        c.cid = i
    return out


# --------------------------------------------------------------------------
# 编译主流程
# --------------------------------------------------------------------------

class Compiler:
    """接收编译器。无状态（除配置），便于单测与沙箱重放。"""

    def __init__(self, cfg: Optional[dict] = None) -> None:
        self.cfg = dict(DEFAULTS)
        if cfg:
            self.cfg.update(cfg)

    # -- 公开入口 ---------------------------------------------------------
    def compile(self, *, task: str, prompt: str, signals: list[Signal],
                hint: str = "", serial: int = 0, mode: str = "round",
                upstream_sid: Optional[dict[int, str]] = None) -> CompiledArtifact:
        art = CompiledArtifact(
            serial=serial, ts=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
            task=task, prompt_hash=hashlib.sha1(
                (prompt or "").encode("utf-8")).hexdigest()[:16], mode=mode)

        # ① 取信：ok 的进编译；失败的显式留档
        ok_sigs = [s for s in signals if s.ok and s.text.strip()][
            : int(self.cfg.get("max_signals", 6))]
        art.n_total = len(signals)
        art.n_ok = len(ok_sigs)
        art.n_failed = art.n_total - art.n_ok
        art.upstreams_ok = [s.upstream for s in ok_sigs]
        art.signals = [s.to_dict() for s in signals]

        if not ok_sigs:
            art.tier = "✗"
            art.confidence = 0.0
            art.compiled_text = self._empty_text(signals)
            art.feedback_prompt = self._feedback(art, [], [])
            art.verifier = {"skipped": "无有效信号，未进入编译"}
            art.hash = self._hash(art, "")
            self._finalize(art, upstream_sid)
            return art

        # ② 切分（含结论句单独抽出 —— 见 extract_conclusion 的实测理由）
        claims: list[Claim] = []
        for i, s in enumerate(ok_sigs):
            for cl in split_claims(s.text, self.cfg):
                cl.sid = i
                claims.append(cl)
            conc = extract_conclusion(s.text, self.cfg)
            if conc is not None:
                conc.sid = i
                conc.idx = -1
                claims.append(conc)
        art.claims = [c.to_dict() for c in claims]

        # ③ 聚合
        clusters = cluster_claims(claims, self.cfg)
        ms = int(self.cfg.get("min_support", 2))
        consensus = [c for c in clusters if c.distinct_upstreams >= ms]
        consensus.sort(key=lambda c: (-c.distinct_upstreams, -c.mean_sim))
        singles = [c for c in clusters if c.distinct_upstreams < ms]
        art.consensus = [c.to_dict() for c in consensus]

        # ④ 度量
        texts = [s.text for s in ok_sigs]
        matrix = kernel.pairwise(texts)
        sat = kernel.saturation_report(matrix)
        sat["anchor"] = float(self.cfg.get("saturation_anchor", kernel.SATURATION_ANCHOR))
        art.saturated = bool(sat.get("saturated"))
        art.divergence_index, art.divergence_breakdown = self._divergence(texts, matrix)
        art.divergence_breakdown["saturation"] = sat
        art.divergence = self._divergence_pairs(matrix, ok_sigs, upstream_sid)
        art.dissent = self._dissent(singles, consensus)
        art.coverage = self._coverage(ok_sigs, consensus)
        art.provider_diversity = round(
            len({m["sid"] for c in consensus for m in c.members}) / max(1, len(ok_sigs)), 4)

        # ⑤⑥ 分级 + 信念度
        art.tier = self._tier(art, consensus, ms)
        art.confidence = self._confidence(art)

        # ⑦ 合成 + 闭环
        art.compiled_text = self._render(art, ok_sigs, consensus, singles)
        art.feedback_prompt = self._feedback(art, consensus, art.dissent)
        art.hash = self._hash(art, "")
        self._finalize(art, upstream_sid)
        return art

    # -- ④ 分歧度量 -------------------------------------------------------
    def _divergence(self, texts: list[str],
                    matrix: list[list[float]]) -> tuple[float, dict]:
        n = len(texts)
        vals = [matrix[i][j] for i in range(n) for j in range(i + 1, n)]
        if not vals:
            return 0.0, {"note": "单信号，无法度量分歧", "n_pairs": 0,
                         "per_channel": {}, "robust": 0.0}
        mean = sum(vals) / len(vals)
        sv = sorted(vals)
        median = sv[len(sv) // 2]
        feat = [kernel.features(t) for t in texts]
        ch: dict[str, float] = {}
        for kind in kernel.TYPE_WEIGHTS:
            sub = []
            for i in range(n):
                for j in range(i + 1, n):
                    fa = feat[i].get(kind) or {}
                    fb = feat[j].get(kind) or {}
                    if fa or fb:
                        sub.append(kernel._jaccard_weighted(fa, fb))
            if sub:
                m = sum(sub) / len(sub)
                ch[kind] = round(1.0 - m, 4)
        return round(1.0 - mean, 4), {
            "n_pairs": len(vals), "mean_sim": round(mean, 4),
            "robust": round(1.0 - median, 4),
            "per_channel_divergence": ch,
            "note": "D = 1 - 平均相似度；robust = 1 - 中位相似度（抗离群）。",
        }

    @staticmethod
    def _divergence_pairs(matrix: list[list[float]], ok_sigs: list[Signal],
                          sid_map: Optional[dict[int, str]]) -> list[dict]:
        n = len(ok_sigs)
        pairs = [(matrix[i][j], i, j) for i in range(n) for j in range(i + 1, n)]
        pairs.sort()
        out = []
        for s, i, j in pairs[:3]:                 # 只看最分歧的 3 对
            if s > 0.75:
                break
            out.append({
                "a": sid_map.get(i, ok_sigs[i].upstream) if sid_map else ok_sigs[i].upstream,
                "b": sid_map.get(j, ok_sigs[j].upstream) if sid_map else ok_sigs[j].upstream,
                "sim": round(s, 4),
                "a_head": ok_sigs[i].text[:90],
                "b_head": ok_sigs[j].text[:90],
            })
        return out

    def _dissent(self, singles: list[Cluster],
                 consensus: list[Cluster]) -> list[dict]:
        """异见 = 单源且与共识冲突的主张。**这是全系统对用户最有价值的产出。**

        三类冲突（任一命中即收录）：
          ① 立场/优先级相反 —— 实测最重要的遗漏：第三轮里 kimi-k3 答
             "级联路由优先于故障转移"、另两个答"先做故障转移"，
             词面相似度不低（都出现同样两个名词），反义组和极性都判不出，
             于是**最关键的分歧没有进异见清单**。现在由 priority_choice 兜住。
          ② 词面沾边但不一致（sim ∈ [conflict_lo, conflict_hi]）+ 极性相反
          ③ 数字锚点冲突（同句邻近下的数字不一致）
        """
        lo = float(self.cfg.get("conflict_lo", 0.30))
        hi = float(self.cfg.get("conflict_hi", 0.78))
        out: list[dict] = []
        for s in singles:
            for c in consensus:
                sm = kernel.sim(s.exemplar, c.exemplar)
                st = kernel.stance(s.exemplar, c.exemplar)
                ctr, why = kernel.contradiction(s.exemplar, c.exemplar)
                ps, pc = kernel.polarity(s.exemplar), kernel.polarity(c.exemplar)
                nconflict = self._number_conflict(s, c)
                reason = ""
                if st == "opposite" or ctr >= 0.45:
                    reason = "结论方向相反"
                elif (lo <= sm <= hi) and (ps and pc and ps * pc < 0):
                    reason = "极性相反"
                elif (lo <= sm <= hi) and nconflict:
                    reason = "数值不一致"
                if reason:
                    out.append({
                        "text": s.exemplar,
                        "against": c.exemplar[:120],
                        "sim": round(sm, 4),
                        "polarity": round(ps, 3),
                        "contradiction": round(ctr, 3),
                        "number_conflict": nconflict,
                        "reason": reason,
                        "why": why[:3],
                    })
                    break
        out.sort(key=lambda d: (-d["contradiction"], -d["sim"]))
        return out[:6]

    @staticmethod
    def _number_conflict(s: Cluster, c: Cluster) -> bool:
        """数字锚点不一致 → 高价值异见（幻觉最容易出现在数字上）。"""
        def nums(cl: Cluster) -> set:
            out: set = set()
            for m in cl.members:
                out |= set(m.get("numbers") or [])
            return out
        A, B = nums(s), nums(c)
        return bool(A and B and not (A & B))

    @staticmethod
    def _coverage(ok_sigs: list[Signal], consensus: list[Cluster]) -> float:
        if not ok_sigs:
            return 0.0
        covered = {m["sid"] for c in consensus for m in c.members}
        return round(len(covered) / len(ok_sigs), 4)

    # -- ⑤ 证据分级 -------------------------------------------------------
    def _tier(self, art: CompiledArtifact, consensus: list[Cluster],
              min_support: int) -> str:
        if art.saturated:
            return "○"          # 指标不可信 → 明示，不硬给等级
        if not consensus:
            return "C"          # 无任何跨源共识 → 只作调参起点
        ta = int(self.cfg.get("tier_a_min_upstreams", 3))
        tb = int(self.cfg.get("tier_b_min_upstreams", 2))
        strong = [c for c in consensus
                  if c.distinct_upstreams >= ta and c.mean_sim >= 0.72]
        if strong and art.coverage >= 0.66:
            return "A"
        if art.coverage >= 0.5 or any(c.distinct_upstreams >= tb for c in consensus):
            return "B"
        return "C"

    # -- ⑥ 信念度（纯代码计算，不由模型自评） ------------------------------
    def _confidence(self, art: CompiledArtifact) -> float:
        if art.n_ok == 0:
            return 0.0
        base = min(1.0, art.n_ok / 3.0)                 # 上游数量
        base *= 0.55 + 0.45 * art.coverage              # 覆盖度
        base *= 0.5 + 0.5 * art.provider_diversity      # 跨源多样性
        base *= (1.0 - 0.6 * art.divergence_index)      # 分歧惩罚
        if art.saturated:
            base *= 0.5                                  # 指标不可信 → 减半并明示
        return round(max(0.0, min(1.0, base)), 4)

    # -- ⑦ 合成 -----------------------------------------------------------
    @staticmethod
    def _empty_text(signals: list[Signal]) -> str:
        lines = ["【编译结果】0 份有效信号 —— 明示为空轮，不伪装成功。"]
        for s in signals:
            lines.append("  · %-30s %s" % (s.upstream, (s.error or "失败")[:120]))
        lines.append("下一步：检查 WB-Gateway 上游健康（python wb_gateway.py --check）"
                     "或补充额度后重跑。")
        return "\n".join(lines)

    def _render(self, art: CompiledArtifact, ok_sigs: list[Signal],
                consensus: list[Cluster], singles: list[Cluster]) -> str:
        L: list[str] = []
        L.append("【接收编译器 · 编译产物】serial=%d  %s" % (art.serial, art.ts))
        L.append("任务：%s" % (art.task or "(未命名)"))
        L.append("取样：%d/%d 有效上游 → %s"
                 % (art.n_ok, art.n_total, ", ".join(art.upstreams_ok) or "无"))
        if art.n_failed:
            L.append("失败留档：")
            for s in (x for x in art.signals if not x["ok"]):
                L.append("  · %-30s %s" % (s["upstream"], (s["error"] or "")[:130]))
        L.append("")
        L.append("指标（指标满足度，非意识断言）：")
        L.append("  · 证据等级        %s" % art.tier)
        L.append("  · 信念度          %.3f   （由 n_ok/覆盖度/多样性/分歧度 计算）"
                 % art.confidence)
        L.append("  · 分歧指数 D      %.3f   稳健值 %.3f"
                 % (art.divergence_index, art.divergence_breakdown.get("robust", 0.0)))
        L.append("  · 跨源覆盖率      %.3f" % art.coverage)
        L.append("  · 上游多样性      %.3f" % art.provider_diversity)
        if art.saturated:
            L.append("  · ⚠ 核函数饱和    %s" % art.divergence_breakdown
                     .get("saturation", {}).get("reason", ""))
        L.append("")
        if consensus:
            L.append("共识（≥%d 个不同上游支持，最多列 6 条）："
                     % int(self.cfg.get("min_support", 2)))
            for c in consensus[:6]:
                L.append("  [%d源 sim=%.2f] %s" % (c.distinct_upstreams, c.mean_sim,
                                                   _clip(c.exemplar, 190)))
        else:
            L.append("共识：无。各上游在本轮问题上没有形成任何跨源一致主张 ——"
                     "这本身是一条重要信号（问题过于开放 / 模型分布差异大 / 采样噪声）。")
        if art.dissent:
            L.append("")
            L.append("异见（单源且与共识冲突 —— 最高价值，需人工看）：")
            for d in art.dissent[:4]:
                L.append("  · [%s sim=%.2f] %s" % (d["reason"], d["sim"], _clip(d["text"], 150)))
                L.append("      对撞：%s" % _clip(d["against"], 110))
        if art.divergence:
            L.append("")
            L.append("最大分歧对：")
            for p in art.divergence[:2]:
                L.append("  · %s ↔ %s  sim=%.3f" % (p["a"], p["b"], p["sim"]))
        L.append("")
        L.append("编译方式：多通道加权余弦（neg/rel/word/unigram/bigram 分通道），"
                 "叠加反义组/极性/数字三类实质对立抑制；仅代码计算，无模型自评参与。")
        L.append("诚实边界：本层只产出「多模型信号的一致度指标」，"
                 "不声称任何载体具有意识（宪法 A13）。")
        return "\n".join(L)

    def _feedback(self, art: CompiledArtifact, consensus: list[Cluster],
                  dissent: list[dict]) -> str:
        """下一轮注入上下文 —— 这是"信息反馈 / 闭环"的实体。

        研究报告 §5.2 Reflexion：把失败的教训回灌进下一次尝试才是有效学习。
        但 §1 P5 又要求：不能把模型自评当裁判。因此这里回灌的是
        **代码算出的分歧与异见**，而非模型自己的反思文本。
        """
        L = ["【上一轮编译反馈｜由本地代码生成，非模型自述】"]
        L.append("· 取样覆盖：%d/%d 上游成功；分歧指数 D=%.3f（>0.5 表示上游分歧大）"
                 % (art.n_ok, art.n_total, art.divergence_index))
        if art.saturated:
            L.append("· 指标警告：核函数在本样本上饱和，D 不可信，本轮结论仅作参考。")
        if consensus:
            L.append("· 已形成共识（%d 条），下一轮**不要重复这些**，只补它们没覆盖的部分："
                     % len(consensus))
            for c in consensus[:3]:
                L.append("   - %s" % _clip(c.exemplar, 120))
        else:
            L.append("· 上一轮没有任何跨源共识：请把问题**收窄**为可判定的具体子问题。")
        if dissent:
            L.append("· 存在未解决冲突，下一轮必须**优先判定**：")
            for d in dissent[:2]:
                L.append("   - %s" % _clip(d["text"], 110))
        L.append("· 输出要求：直接给结论，禁止复述本反馈内容。")
        return "\n".join(L)

    # -- 哈希链 -----------------------------------------------------------
    @staticmethod
    def _hash(art: CompiledArtifact, prev: str) -> str:
        core = {
            "ts": art.ts, "task": art.task, "prompt_hash": art.prompt_hash,
            "n_ok": art.n_ok, "n_total": art.n_total,
            "upstreams_ok": art.upstreams_ok,
            "consensus": [c.get("exemplar") for c in art.consensus],
            "dissent": [d.get("text") for d in art.dissent],
            "D": art.divergence_index, "cov": art.coverage,
            "conf": art.confidence, "tier": art.tier,
            "prev": prev,
        }
        return hashlib.sha256(json.dumps(core, ensure_ascii=False,
                                         sort_keys=True).encode("utf-8")).hexdigest()

    def _finalize(self, art: CompiledArtifact,
                  sid_map: Optional[dict[int, str]]) -> None:
        if sid_map:
            for c in art.consensus:
                for m in c.get("members", []):
                    m["upstream"] = sid_map.get(int(m["sid"]), str(m["sid"]))


def _clip(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[:n] + "…"


def seal(art: CompiledArtifact, prev: str) -> CompiledArtifact:
    """落盘前封链：把上一条的哈希写进本条的 prev_hash，再算本条 hash。

    哈希链的作用：任何一条历史编译产物被事后改动，`verify()` 立刻报破损。
    这让"持久记忆"是可审计的，而不是一团可以静默改写的文本。
    """
    art.prev_hash = prev or ""
    art.hash = Compiler._hash(art, art.prev_hash)
    return art


def build_round(cfg: dict | None, *, task: str, prompt: str,
                signals: list[Signal], serial: int = 0,
                mode: str = "round") -> CompiledArtifact:
    """便捷入口：编译一轮。"""
    sid_map = {i: s.upstream for i, s in enumerate(
        [x for x in signals if x.ok and x.text.strip()])}
    return Compiler(cfg).compile(task=task, prompt=prompt, signals=signals,
                                 serial=serial, mode=mode, upstream_sid=sid_map)
