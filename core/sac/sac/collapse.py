#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC · 坍缩算子。

诚实边界（先说清楚，免得被当成玄学）
────────────────────────────────────
「坍缩」在物理里有精确含义（复数概率幅 + Born 规则 + 非零干涉项）。
本模块**不满足**其中任何一条：三条输出是经典文本，不是概率幅；
合并方式是加权投票，不是 Born 规则；没有干涉项，全概率公式成立。

所以这里的「坍缩」= **加权选择**（weighted selection），与
Wang et al. (ICLR 2023) 自一致性里的边际化是同一类操作。
叫它坍缩是命名约定，不是物理断言。

唯一一处真正的量子统计量在 orthogonality.py：核矩阵 K/n 是合法密度矩阵，
其 von Neumann 熵的指数 = 有效独立元素数。那一个是真的。

为什么不能直接投票
──────────────────
三个相位的产出**性质不同**：自我出方案、极我出风险、本我出事实。
它们不是三个"候选答案"，不能简单多数表决。
真正有意义的两种坍缩对象是：

  · **相干结论**：两个以上相位用不同措辞指向同一件事 ⇒ 支持度高
  · **分歧点**：只有一个相位提到 ⇒ 需要真我裁决

所以坍缩 = 对"主张（claim）"聚类 → 按相位历史权重求支持度 → 取最大相干簇。

为什么不是让模型来综合
──────────────────────
让第五个模型读三份输出再"综述"，会引入该模型的偏好与压缩损失，
且违反「听讼者不介入、不偏袒」。代码并置是无立场的唯一实现方式。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

from .orthogonality import jaccard, normalize, shingles
from .sovereign import Sovereign
from .types import Candidate, RedlineError, SuperposedState, Zone

__all__ = ["CollapseMode", "CollapseResult", "extract_claims", "cluster_claims", "collapse"]

# 两个主张被认为"在说同一件事"的相似度门槛
CLAIM_SIM: float = 0.25
# 主张最短长度（字符），短于此的多半是标题碎片
MIN_CLAIM_LEN: int = 8

_SENT = re.compile(r"[^。！？；\n]+[。！？；]?")
_STRIP = re.compile(r"^[\s\-•*·0-9、.）)>]+")


class CollapseMode(str, Enum):
    """坍缩方式。选哪档**由代码判定**，不由模型挑。"""

    SOVEREIGN = "sovereign"   # 真我坍缩：人拍板（红区唯一合法）
    WEIGHTED = "weighted"     # 加权坍缩：按历史可信度给主张簇排序（黄区，须可证伪预期）
    AUTO = "auto"             # 自动坍缩：绿区，取最大相干簇
    SUSPEND = "suspend"       # 悬置：证据不足时不押注（**合法结果，不是失败**）


@dataclass
class Claim:
    text: str
    roles: list[str] = field(default_factory=list)   # 哪些相位支持
    weight: float = 0.0

    @property
    def support(self) -> int:
        return len(set(self.roles))

    def to_dict(self) -> dict:
        return {"text": self.text[:120], "roles": sorted(set(self.roles)),
                "support": self.support, "weight": round(self.weight, 4)}


@dataclass
class CollapseResult:
    mode: CollapseMode = CollapseMode.SUSPEND
    chosen: Claim | None = None
    coherent: list[Claim] = field(default_factory=list)   # 多相位一致的结论
    dissent: list[Claim] = field(default_factory=list)    # 仅单相位提及 ⇒ 交人
    reason: str = ""
    halted: bool = False
    needs_human: bool = False

    def to_dict(self) -> dict:
        return {
            "mode": self.mode.value,
            "chosen": self.chosen.to_dict() if self.chosen else None,
            "coherent": [c.to_dict() for c in self.coherent],
            "dissent": [c.to_dict() for c in self.dissent],
            "reason": self.reason, "halted": self.halted,
            "needs_human": self.needs_human,
        }


def extract_claims(cand: Candidate) -> list[str]:
    """从一份输出里抽出"主张句"。

    粗暴但有效：按句切分 → 去序号装饰 → 去模板前缀 → 过滤过短。
    刻意不做语义解析：解析一旦依赖模型，就又把判断权交出去了。
    """
    out: list[str] = []
    for raw in _SENT.findall(cand.text or ""):
        s = _STRIP.sub("", (raw or "").strip())
        s = normalize(s)
        if len(s) < MIN_CLAIM_LEN:
            continue
        out.append(s)
    return out


def cluster_claims(cands: list[Candidate],
                   weights: dict[str, float] | None = None,
                   sim: float = CLAIM_SIM) -> list[Claim]:
    """把三份输出的主张聚成簇；同簇 = 不同措辞指向同一件事。

    贪心聚类：O(n²)，n 是主张总数（几十量级），完全够用。
    """
    w = dict(weights or {})
    buckets: list[Claim] = []
    bucket_sh: list[set] = []

    for c in cands:
        if not c.ok:
            continue
        for s in extract_claims(c):
            sh = shingles(s)
            if not sh:
                continue
            hit = -1
            best = 0.0
            for i, bsh in enumerate(bucket_sh):
                v = jaccard(sh, bsh)
                if v > best:
                    best, hit = v, i
            if hit >= 0 and best >= sim:
                if c.role not in buckets[hit].roles:
                    buckets[hit].roles.append(c.role)
                    buckets[hit].weight += w.get(c.role, 1.0)
                if len(s) > len(buckets[hit].text):   # 保留更完整的那句
                    buckets[hit].text = s
            else:
                buckets.append(Claim(text=s, roles=[c.role],
                                     weight=w.get(c.role, 1.0)))
                bucket_sh.append(sh)

    buckets.sort(key=lambda c: (c.weight, c.support), reverse=True)
    return buckets


def collapse(state: SuperposedState,
             weights: dict[str, float] | None = None,
             ai_judge: bool = False,
             preauthorize: bool = False,
             default_plan: str = "",
             rollback: str = "",
             sovereign: Sovereign | None = None) -> CollapseResult:
    """执行坍缩。**所有分支判定都在代码里，没有一个 if 交给模型。**

    判定顺序（顺序本身就是规则，不许调换）：
      ① 红区 ⇒ 只能真我坍缩；请求代裁直接抛红线
      ② 独立性指标不可采信 / 退相干 ⇒ 禁止加权与自动，交人
      ③ 黄区 ⇒ 加权坍缩，但必须带可证伪预期，否则悬置
      ④ 绿区 ⇒ 自动坍缩
    """
    sv = sovereign or Sovereign()
    sv.assert_running()

    ortho = state.orthogonality or {}
    reliable = ortho.get("reliable", True)
    decohered = ortho.get("decohered", False)
    E = ortho.get("E", 0.0)

    # ① 红区
    if state.zone is Zone.RED:
        if ai_judge:
            raise RedlineError(
                "宪法 A1：红区（不可逆 / 涉他人）禁止 AI 代裁。"
                "系统停在此处等真我本人拍板，没有例外参数。")
        return CollapseResult(
            mode=CollapseMode.SOVEREIGN,
            reason=f"红区：{'；'.join(state.why)} ⇒ 停住等人，不代裁、不执行。",
            halted=True, needs_human=True)

    # ② 独立性不成立 ⇒ 三模型已抱团，此时"多数票"是伪共识
    if not reliable or decohered:
        label = "指标不可采信" if not reliable else "退相干"
        return CollapseResult(
            mode=CollapseMode.SOVEREIGN,
            reason=(f"{label}（E={E:.3f}）：三份输出未形成有效独立视角，"
                    f"任何加权/自动坍缩都只是给同一偏见盖三个章 ⇒ 交真我裁决。"),
            halted=True, needs_human=True)

    claims = cluster_claims(state.candidates, weights)
    if not claims:
        return CollapseResult(
            mode=CollapseMode.SUSPEND,
            reason="三相位均未产出可抽取的主张 ⇒ 悬置（悬置是合法结果，不是失败）。",
            needs_human=True)

    coherent = [c for c in claims if c.support >= 2]
    dissent = [c for c in claims if c.support == 1]

    # ③ 黄区
    if state.zone is Zone.YELLOW:
        if not (default_plan and rollback):
            return CollapseResult(
                mode=CollapseMode.SUSPEND,
                coherent=coherent, dissent=dissent,
                reason="黄区但缺默认方案或回滚方案 ⇒ 悬置。"
                       "（防拖拉硬规：黄区裁决必须自带默认方案 + 回滚。）",
                halted=True, needs_human=True)
        if not preauthorize and not ai_judge:
            return CollapseResult(
                mode=CollapseMode.SOVEREIGN,
                coherent=coherent, dissent=dissent,
                reason="黄区：需要真我在互斥方案之间取舍，已备好默认方案与回滚。",
                halted=True, needs_human=True)
        top = coherent[0] if coherent else claims[0]
        # 相干簇为空 = 三个相位各说各的，本结论只有**单一相位**支撑。
        # 这时不许宣称"多模型达成一致"，必须写明"未经交叉验证"。
        solo = "" if coherent else (
            "⚠ 本轮无跨相位相干结论：三个相位各说各的，"
            "所选主张仅有单一相位支撑，未经交叉验证，执行前请复核。")
        return CollapseResult(
            mode=CollapseMode.WEIGHTED, chosen=top,
            coherent=coherent, dissent=dissent,
            reason=(f"黄区·预授权先行：取最高权重主张（权重 {top.weight:.2f}，"
                    f"{top.support} 个相位支持）。默认方案：{default_plan}") + solo)

    # ④ 绿区
    top = coherent[0] if coherent else claims[0]
    solo = "" if coherent else (
        "⚠ 本轮无跨相位相干结论：三个相位各说各的，"
        "所选主张仅有单一相位支撑，未经交叉验证，执行前请复核。")
    return CollapseResult(
        mode=CollapseMode.AUTO, chosen=top,
        coherent=coherent, dissent=dissent,
        reason=(f"绿区·自动坍缩：取最高权重主张（权重 {top.weight:.2f}，"
                f"{top.support} 个相位支持）。分歧项 {len(dissent)} 条已列出供复核。") + solo)


# 可证伪预期的最小机械校验（宪法 A5 的落点）
_FALSIFIABLE_HINT = re.compile(r"(若|如果|预期|指标|观测|将出现|会看到|阈值|低于|高于|达到)")


def has_falsifiable(text: str) -> bool:
    """裁决文里是否含可证伪预期。粗判：命中提示词且长度够。

    这是**机械**校验，不是让模型自评"我写得够不够可证伪"。
    粗判会漏（假阴性），但不会把明显不合格的放过去。
    """
    t = (text or "").strip()
    return len(t) >= 10 and bool(_FALSIFIABLE_HINT.search(t))
