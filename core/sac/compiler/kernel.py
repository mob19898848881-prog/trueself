#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC-COMPILER · 相似度核（修复 SAC-M2 的 RM-6 饱和缺陷）。

背景（研究报告 §2 M2 实测教训 + §11 RM-6）：
    SAC v1.0 用**字符 bigram Jaccard** 做 E 值度量。在中文长文本上该核会饱和：
    110 组真实三相位 E≈2.983，退化组 E≈1.888，差距仅 0.019，
    任何常数阈值都无法触发告警（E_MIN=1.5 实测不成立）。

本文件的修法（分型加权核，Type-Split Weighted Kernel）：
    不把整段文本压成一个 bigram 集合，而是**按特征类型分通道**各自算 Jaccard，
    再加权合成。字符 bigram 只占低权重，被判据性强的通道（数字/单位、否定极性、
    关系标记）压住。这样长文本的"共同语感"不会把真实分歧淹没。

    同时 kernel 会**主动报告饱和**（`saturation_report`），
    饱和时把 `saturated=True` 一路带到编译产物里，绝不假装指标可用。

零第三方依赖；纯确定性函数，可用单测完全覆盖。
"""
from __future__ import annotations

import math
import re
from typing import Any, Iterable, Optional

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------

# 「相似度」通道权重（只影响"两段话像不像"）。
# 注意：**数字不在此列**。实测教训：两个模型回答同一问题时引用各自的支撑数字
# （99%/99.99% vs 1%/10%）是完全正常的，若把数字集合的 Jaccard 计入相似度，
# 会把两条**结论一致**的回答打到 0.04。数字只应作为"是否冲突"的证据，
# 且必须配合词面邻近（见 contradiction()）。
SIM_CHANNELS: dict[str, float] = {
    "neg": 0.20,      # 否定/肯定标记
    "rel": 0.14,      # 关系标记：因果 / 转折 / 比较 / 条件
    "word": 0.28,     # 实义词（2–4 字 CJK 片段 + ASCII 词）
    "unigram": 0.26,  # 单字（去停用词）：短文本上最稳的重叠信号
    "bigram": 0.12,   # 字符 bigram：只作兜底语感（RM-6 的饱和主因，权重刻意压低）
}

# 数字**不参与**相似度：实测教训 —— 两个模型回答同一问题时各自引用自己的支撑数字
# 是完全正常的，把数字集合的余弦计入相似度会把两条结论一致的回答打到 0.27。
# 数字只作为"是否冲突"的证据，且必须配合词面邻近（见 contradiction()）。
NUM_CHANNEL_EXCLUDED_FROM_SIM = True

# 供 kernel_eval / 诊断用的展示顺序（含数字，便于看它为什么是 0）
TYPE_WEIGHTS: dict[str, float] = {**SIM_CHANNELS, "num": 0.0}

# 停用词：只用于剔除**无语义**的高频片段，不参与任何判定逻辑
_STOP_WORDS = frozenset("""
的 了 和 与 及 或 是 在 有 也 就 都 而 并 被 把 对 从 到 为 以 之 其 这 那 一个
一种 进行 通过 以及 但是 因为 所以 如果 那么 可以 需要 我们 你们 他们 它们
已经 还是 这样 那样 什么 怎么 如何 目前 现在 可能 应该 必须 一定 非常 比较
一些 很多 大量 相关 方面 情况 问题 内容 部分 方式 时候 由于 因此 然后 同时
""".split())

# 单字停用集合（单字通道专用）
_STOP_CHARS = frozenset("的 了 和 与 及 或 是 在 有 也 就 都 而 并 被 把 对 从 到 为 以 之 其 这 那 个 一 上 下 里 后 前 中 时 会 能 要 很 更 最 又 不 没 无 非 未 我 你 他 它 们 你 把 让 于 由 因 所 但 却 还 只 再 才 已 并 且 或 者 等 各 该 此 本 该".split())

_NUM_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(%|％|个百分点|倍|毫秒|ms|秒|分钟|小时|天|周|月|年|GB|MB|KB|TB|条|个|次|人|元|万元)?")
_CJK_RUN = re.compile(r"[\u4e00-\u9fff]{2,}")
_ASCII_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{1,}")
_NEG_MARK = re.compile(r"(不|未|无|非|没有|并未|无法|不能|不会|不再|否认|否定|缺少|缺乏)")
_POS_MARK = re.compile(r"(是|已|可|能|会|有|确认|成立|有效|正确|成功|支持|证实)")
_NEG_CHARS = "不未无没非"

# 反义组：(正向侧, 反向侧)。用于检出**实质对立**，不只是措辞差异。
# P3 实测教训：仅靠否定词计数不够 —— "不能/不可行"里的"能/可"会被正向词表
# 误记为肯定，导致 polarity=0 而绕过极性惩罚。因此改为"分侧净方向"判定。
_ANTONYM_GROUPS: tuple[tuple[str, re.Pattern, re.Pattern], ...] = (
    ("方向", re.compile(r"(提升|提高|增加|上升|增长|加快|变好|改善)"),
     re.compile(r"(下降|降低|减少|下滑|回落|放慢|变差|恶化)")),
    ("优劣", re.compile(r"(优于|高于|超过|领先|强于|好于)"),
     re.compile(r"(劣于|低于|不如|落后|弱于|差于)")),
    ("成立", re.compile(r"(成立|有效|可行|正确|成功|支持|证实)"),
     re.compile(r"(不成立|无效|不可行|错误|失败|不支持|证伪|推翻)")),
    ("必要", re.compile(r"(需要|必须|应当|建议)"),
     re.compile(r"(不需要|无需|不必|不建议|避免|禁止)")),
    ("风险", re.compile(r"(风险低|风险小|较低的风险|安全)"),
     re.compile(r"(风险高|风险大|较高的风险|危险|不安全)")),
)
_REL_MARKS: tuple[tuple[str, re.Pattern], ...] = (
    ("cause", re.compile(r"(因为|由于|因此|所以|导致|造成|根因|源于|以致|从而)")),
    ("contrast", re.compile(r"(但是|然而|不过|相反|反而|却|尽管|虽然|而其实)")),
    ("compare", re.compile(r"(优于|低于|高于|强于|弱于|好于|差于|超过|不如|优于|相当于|比.{0,6}更)")),
    ("condition", re.compile(r"(如果|若|只要|除非|前提|条件下|当.{0,8}时|假设)")),
    ("quant", re.compile(r"(约|大约|左右|至少|至多|不超过|不低于|上限|下限)")),
)

_EVASION_HINT = re.compile(r"(无法回答|不知道|不清楚|不能回答|抱歉|无能為力|无能为力|I cannot|I don't know)")

# 数字冲突的同句门槛：word 通道余弦达到此值才认为"在同一句话里报了不同数字"
NUM_CONFLICT_LEX_MIN = 0.45

# 「优先级选择」抽取：决策类问题最常见的分歧轴就是"先做 A 还是先做 B"。
# 实测教训（2026-09-21 第三轮）：kimi-k3 答"级联路由优先于故障转移"，
# deepseek 答"先做故障转移，再做级联路由" —— 结论完全相反，
# 但两者词面高度相似（都出现"故障转移/级联路由/优先"），
# 反义组与极性都判不出来，导致**最关键的分歧没有进入异见清单**。
_ORDER_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9_\-]{2,10})\s*(?:应|应当|应该|要|需|须)?\s*优先于\s*"
    r"([\u4e00-\u9fffA-Za-z0-9_\-]{2,10})")
_FIRST_RE = re.compile(
    r"(?:首先|先|优先)(?:做|上|用|选|采用|实施|执行|安排|保障|落地)?\s*"
    r"([\u4e00-\u9fffA-Za-z0-9_\-]{2,10}?)(?:[，,。；;、]|再做|然后|其次|$)")


# --------------------------------------------------------------------------
# 特征抽取
# --------------------------------------------------------------------------

def _num_tokens(text: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for m in _NUM_RE.finditer(text):
        raw, unit = m.group(1), (m.group(2) or "")
        # 归一化：去掉千分位，统一百分号
        v = raw.replace(",", "")
        if unit in ("％",):
            unit = "%"
        out["%s%s" % (v, unit)] = 1.0
    return out


def _pol_tokens(text: str) -> dict[str, float]:
    """否定/肯定标记计数。**排除被否定词包住的正向词**（"不能/不可行"不算肯定）。

    这是 P3 实测暴露的缺陷：原实现把"不能"里的"能"、"不可行"里的"可行"
    记成正向，于是两条互斥主张的 polarity 同时为 0 → 绕过极性惩罚
    → 被误聚成"共识"。这是正确性问题，不是调参问题。
    """
    neg = sum(1 for _ in _NEG_MARK.finditer(text))
    pos = 0
    for m in _POS_MARK.finditer(text):
        prev = text[m.start() - 1] if m.start() > 0 else ""
        if prev in _NEG_CHARS:
            continue                       # "不能" 里的 能 → 不计正向
        pos += 1
    out: dict[str, float] = {}
    if neg:
        out["neg_mark"] = float(neg)
    if pos:
        out["pos_mark"] = float(pos)
    return out


def sides(text: str) -> dict[str, str]:
    """每个反义组上的净方向：'up' / 'down' / 'flat'。

    先定位反向侧跨度，再把落在其中的正向侧匹配剔除 —— 避免"不可行"
    同时被两侧命中而净方向归零。
    """
    out: dict[str, str] = {}
    for name, p_pos, p_neg in _ANTONYM_GROUPS:
        negs = list(p_neg.finditer(text))
        neg_spans = [(m.start(), m.end()) for m in negs]
        pos = [m for m in p_pos.finditer(text)
               if not any(s <= m.start() < e for s, e in neg_spans)
               and (text[m.start() - 1] if m.start() > 0 else "") not in _NEG_CHARS]
        np_, nn = len(pos), len(negs)
        if np_ == 0 and nn == 0:
            continue
        out[name] = "up" if np_ > nn else ("down" if nn > np_ else "flat")
    return out


def priority_choice(text: str) -> Optional[str]:
    """抽取"被排在第一位的那件事"。抽不到返回 None（**绝不做猜测**）。

    先试"X优先于Y"（更明确），再退到"先做X / 首先X / 优先X"。
    """
    m = _ORDER_RE.search(text or "")
    if m:
        return m.group(1).strip("的将把")
    m = _FIRST_RE.search(text or "")
    if m:
        return m.group(1).strip("的将把")
    return None


def _same_choice(a: Optional[str], b: Optional[str]) -> bool:
    if not a or not b:
        return False
    return a == b or a in b or b in a


def contradiction(a: str, b: str, *, fa: dict | None = None,
                  fb: dict | None = None) -> tuple[float, list[str]]:
    """实质对立强度 ∈ [0,1] 与原因列表。**与"措辞差异"是完全不同的判定。**

    四类证据（全部可复核）：
      ① 反义组净方向相反（提升↔降低 / 可行↔不可行 / 优于↔劣于 …）—— 最可靠
      ② 优先级选择相反（"先做 A" vs "先做 B"）—— 决策类问题的关键分歧轴
      ③ 极性相反（一方肯定、一方否定）
      ④ 数字锚点冲突 —— **必须配合词面邻近**才成立

    ④ 的邻近前置条件是实测教训：两个模型回答同一问题时各自引用**自己的**支撑数字
    （99%/99.99% vs 1%/10%/10倍）是正常现象，不是矛盾。原实现只看"数字集合无交集"
    就判 0.30 对立，会把两条结论一致的回答打成对立（实测 D 被虚高到 0.96）。
    现在要求两侧词面同句余弦 ≥ 0.45 时，数字无交集才算冲突。
    """
    fa = fa if fa is not None else features(a)
    fb = fb if fb is not None else features(b)
    reasons: list[str] = []
    score = 0.0

    sa, sb = sides(a), sides(b)
    for g in sa:
        x, y = sa.get(g), sb.get(g)
        if x and y and x != "flat" and y != "flat" and x != y:
            score += 0.45
            reasons.append("反义组[%s]：%s ↔ %s" % (g, x, y))

    pa_, pb_ = priority_choice(a), priority_choice(b)
    if pa_ and pb_ and not _same_choice(pa_, pb_):
        score += 0.60                      # 优先级相反是决策题里最强的不一致证据
        reasons.append("优先级相反：先做「%s」↔ 先做「%s」" % (pa_, pb_))

    pa = _polarity_of(fa.get("neg") or {})
    pb = _polarity_of(fb.get("neg") or {})
    if pa and pb and pa * pb < 0:
        score += 0.35
        reasons.append("极性相反（%.2f ↔ %.2f）" % (pa, pb))

    na = set((fa.get("num") or {}).keys())
    nb = set((fb.get("num") or {}).keys())
    if na and nb and not (na & nb):
        # 只有在"句子层面几乎在同一句话"时，数字不同才是冲突。
        # 用 word 通道（而非 unigram）：unigram 只反映"同题材"，
        # 两个模型谈同一话题时 unigram 天然高，不足以证明它们在说同一句话。
        lex = _cosine(fa.get("word") or {}, fb.get("word") or {})
        if lex >= float(NUM_CONFLICT_LEX_MIN):
            score += 0.30
            reasons.append("数字锚点冲突（同句邻近 %.2f）：%s ↔ %s"
                           % (lex, sorted(na)[:3], sorted(nb)[:3]))
        else:
            reasons.append("双方各自引用不同支撑数字（不作为对立证据，"
                           "同句邻近仅 %.2f）" % lex)
    return min(1.0, score), reasons


def _rel_tokens(text: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for name, pat in _REL_MARKS:
        c = len(pat.findall(text))
        if c:
            out[name] = float(c)
    return out


def _word_tokens(text: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for run in _CJK_RUN.findall(text):
        # 2–4 字滑窗；剔除纯停用词片段
        L = len(run)
        for n in (2, 3, 4):
            if L < n:
                continue
            for i in range(0, L - n + 1):
                w = run[i:i + n]
                if w in _STOP_WORDS:
                    continue
                out[w] = out.get(w, 0.0) + 1.0
    for m in _ASCII_WORD.finditer(text):
        w = m.group(0).lower()
        out[w] = out.get(w, 0.0) + 1.0
    return out


def _unigram_tokens(text: str) -> dict[str, float]:
    """单字（去停用词）。短文本上唯一稳定的重叠信号。

    实测驱动：两条结论一致的 70 字回答（分属不同模型）在 word 通道
    （2–4 字 n-gram）上只有 0.10 的重叠，在单字通道上则显著更高。
    """
    out: dict[str, float] = {}
    for m in re.finditer(r"[\u4e00-\u9fff]", text or ""):
        ch = m.group(0)
        if ch in _STOP_CHARS:
            continue
        out[ch] = out.get(ch, 0.0) + 1.0
    for m in _ASCII_WORD.finditer(text or ""):
        w = m.group(0).lower()
        out[w] = out.get(w, 0.0) + 1.0
    return out


def _bigram_tokens(text: str) -> dict[str, float]:
    t = re.sub(r"\s+", "", text)
    out: dict[str, float] = {}
    for i in range(len(t) - 1):
        g = t[i:i + 2]
        out[g] = out.get(g, 0.0) + 1.0
    return out


_EXTRACTORS = {
    "num": _num_tokens,
    "neg": _pol_tokens,
    "rel": _rel_tokens,
    "word": _word_tokens,
    "unigram": _unigram_tokens,
    "bigram": _bigram_tokens,
}


def features(text: str) -> dict[str, dict[str, float]]:
    """返回 {通道名: {特征: 计数}}。"""
    text = text or ""
    return {k: fn(text) for k, fn in _EXTRACTORS.items()}


# --------------------------------------------------------------------------
# 相似度
# --------------------------------------------------------------------------

def _jaccard_weighted(a: dict[str, float], b: dict[str, float]) -> float:
    """加权（计数式）Jaccard：Σmin / Σmax。两集合皆空 → 0.0（不参与合成）。"""
    if not a and not b:
        return 0.0
    keys = set(a) | set(b)
    inter = sum(min(a.get(k, 0.0), b.get(k, 0.0)) for k in keys)
    union = sum(max(a.get(k, 0.0), b.get(k, 0.0)) for k in keys)
    if union <= 0:
        return 0.0
    return inter / union


def _cosine(a: dict[str, float], b: dict[str, float]) -> float:
    """TF 余弦。两集合皆空 → 0.0（不参与合成）。

    为什么不用 Jaccard：实测教训。两条结论一致但措辞不同的 70 字中文回答，
    Jaccard 只给 0.10（因为表述用词不同、集合大小也不同），而余弦给到 0.5+。
    Jaccard 对"集合大小差异"过于敏感，不适合用来判"不同模型是否在说同一件事"。
    余弦保留在 kernel_eval.py 的对照组里继续使用，以便随时回看这个差异。
    """
    if not a or not b:
        return 0.0
    dot = 0.0
    for k, v in a.items():
        w = b.get(k)
        if w:
            dot += v * w
    if dot <= 0:
        return 0.0
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    if na <= 0 or nb <= 0:
        return 0.0
    return dot / (na * nb)


def cosine_channels(a: str, b: str, fa: dict | None = None,
                    fb: dict | None = None) -> dict[str, float]:
    """逐通道余弦（诊断用，也供 stance 判定复用）。"""
    fa = fa if fa is not None else features(a)
    fb = fb if fb is not None else features(b)
    return {k: round(_cosine(fa.get(k) or {}, fb.get(k) or {}), 4)
            for k in SIM_CHANNELS}


def sim(a: str, b: str, *, fa: dict | None = None, fb: dict | None = None,
        contra: float | None = None) -> float:
    """多通道加权余弦相似度 ∈ [0,1]，并叠加**实质对立抑制**。

    两步：
      ① 只在实际出现的通道上做加权平均（自动重归一），避免"两段都没提数字"
         被当成数字通道的 0 分而被系统性拉低；
      ② 减去实质对立分量（反义组方向相反 / 极性相反 / 数字锚点冲突）。
         没有这一步，两条措辞几乎相同但结论相反的主张会被聚成"共识"——
         这是接收编译器最致命的错误模式（实测见 kernel_eval.py 的 P2/P3）。
    """
    fa = fa if fa is not None else features(a)
    fb = fb if fb is not None else features(b)
    num = 0.0
    den = 0.0
    for kind, w in SIM_CHANNELS.items():
        A, B = fa.get(kind) or {}, fb.get(kind) or {}
        if not A and not B:
            continue
        num += _cosine(A, B) * w
        den += w
    if den <= 0:
        return 0.0
    s = num / den
    c = contradiction(a, b, fa=fa, fb=fb)[0] if contra is None else contra
    if c > 0:
        s *= (1.0 - 0.80 * c)          # 对立越强，相似度压得越低
    return max(0.0, min(1.0, s))


def stance(a: str, b: str) -> str:
    """立场关系：'agree' / 'opposite' / 'neutral'。

    只比较**双方都表态**的反义组、优先级选择与极性；一方没表态就不计入。
    这是"不同模型是否得出了同一结论"的直接判据，与"措辞像不像"是两件事。
    """
    pa_, pb_ = priority_choice(a), priority_choice(b)
    if pa_ and pb_ and not _same_choice(pa_, pb_):
        return "opposite"
    sa, sb = sides(a), sides(b)
    both = [g for g in sa if g in sb]
    if any(sa[g] != sb[g] and "flat" not in (sa[g], sb[g]) for g in both):
        return "opposite"
    pa, pb = polarity(a), polarity(b)
    if pa and pb and pa * pb < 0:
        return "opposite"
    if both and all(sa[g] == sb[g] for g in both):
        return "agree"
    return "neutral"


def _polarity_of(neg: dict[str, float]) -> float:
    n = neg.get("neg_mark", 0.0)
    p = neg.get("pos_mark", 0.0)
    if n == 0 and p == 0:
        return 0.0
    return (p - n) / max(1.0, p + n)


def polarity(text: str) -> float:
    """文本级极性 ∈ [-1,1]。"""
    return _polarity_of(_pol_tokens(text))


def numbers(text: str) -> tuple[str, ...]:
    """抽取 (数值+单位) 元组 —— 幻觉守卫的锚点。"""
    return tuple(sorted(_num_tokens(text).keys()))


def pairwise(texts: list[str]) -> list[list[float]]:
    fs = [features(t) for t in texts]
    n = len(texts)
    m = [[0.0] * n for _ in range(n)]
    for i in range(n):
        m[i][i] = 1.0
        for j in range(i + 1, n):
            v = sim(texts[i], texts[j], fa=fs[i], fb=fs[j])
            m[i][j] = m[j][i] = v
    return m


# --------------------------------------------------------------------------
# 饱和检测（RM-6 的正面修复）
# --------------------------------------------------------------------------

SATURATION_ANCHOR = 0.82      # 高于此值认为核已进入饱和区（默认阈值，可被配置覆盖）
SATURATION_SPREAD = 0.06      # 同时要求极差极小，才判定为"饱和"而非"真一致"


def saturation_report(matrix: list[list[float]]) -> dict[str, Any]:
    """显式报告核函数是否饱和。

    判据（两条同时成立才算饱和）：
      ① 最小成对相似度 > anchor  —— 所有对都"很像"
      ② 极差 < spread            —— 且彼此之间没有区分度
    只满足①（真的一致）不算饱和；只满足②（都差不多但都不高）也不算。
    """
    vals: list[float] = []
    n = len(matrix)
    for i in range(n):
        for j in range(i + 1, n):
            vals.append(matrix[i][j])
    if not vals:
        return {"saturated": False, "n_pairs": 0, "note": "信号不足，无法评估"}
    lo, hi = min(vals), max(vals)
    mean = sum(vals) / len(vals)
    hit1 = lo > SATURATION_ANCHOR
    hit2 = (hi - lo) < SATURATION_SPREAD
    return {
        "saturated": bool(hit1 and hit2),
        "n_pairs": len(vals),
        "min": round(lo, 4),
        "max": round(hi, 4),
        "mean": round(mean, 4),
        "spread": round(hi - lo, 4),
        "anchor": SATURATION_ANCHOR,
        "reason": ("成对相似度全部高于锚点且极差极小 —— 核函数在该样本上已饱和，"
                   "分歧指标不可信（RM-6）") if (hit1 and hit2)
                  else ("存在区分度" if not hit1 else "极差偏小但均值未触锚点"),
        "advice": "换用分型核后仍饱和时，应改用实体级对比或人工抽检，不要用该指标下结论。",
    }


def shannon_bits(counts: Iterable[int]) -> float:
    """香农熵（bit），用于簇分布的集中度刻画。确定性地板函数，无第三方依赖。"""
    cs = [c for c in counts if c > 0]
    tot = sum(cs)
    if tot <= 0:
        return 0.0
    h = 0.0
    for c in cs:
        p = c / tot
        h -= p * math.log2(p)
    return h


def looks_evasive(text: str) -> bool:
    """拒答/空转的粗判（只作次级信号，最终由 verifier + 规则判定）。"""
    t = (text or "").strip()
    if len(t) < 8:
        return True
    return bool(_EVASION_HINT.search(t[:120]))
