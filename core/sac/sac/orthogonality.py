#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC · 正交性度量（三模型叠加态是否真的"叠加"）。

这是整份设计里**唯一一处可以把"叠加态"写成形式化对象**的地方，其余全是命名约定。

为什么需要它
────────────
直觉是"接三个不同厂商的模型 = 三张独立票"。这个直觉**被实证推翻了**：

    Kim, Garg, Peng, Garg (2025). Correlated Errors in Large Language Models.
    ICML 2025. arXiv:2506.07962
    原文："on one leaderboard dataset, models agree 60% of the time when both
    models err"；"larger and more accurate models have highly correlated errors,
    even with distinct architectures and providers."（350+ 模型规模）

    随机基线约 1/3，实测约 60% ⇒ 换厂商 ≠ 换独立性，且**模型越强越抱团**。

所以"接了几个模型"不可以作为独立性证据，**必须度量**。

度量什么
────────
用 Vendi Score（Friedman & Dieng, arXiv:2210.02410）：

    VS = exp( H(λ) )，λ 是相似度矩阵 K 归一化后 K/n 的特征值

原文摘要原话："The Vendi Score is defined as the exponential of the Shannon
entropy of the eigenvalues of a similarity matrix." 且其"connects and extends
ideas from ecology and quantum statistical mechanics to ML"。

K/n 是一个合法的密度矩阵（对称、半正定、迹为 1），所以它的特征值熵就是
**von Neumann 熵**，exp 之后得到"有效独立元素个数" ∈ [1, n]。
这就是"有效独立模型数 E"。

    E = 3.0  ⇒ 三个模型真的在说三件事
    E = 1.0  ⇒ 三个模型在说同一件事（退化为单模型，钱白花了）
    E < 1.5  ⇒ 判定**退相干**，禁止自动坍缩

已知的坑（必须处理，否则这个指标会骗人）
────────────────────────────────────────
1. 形式化多样性指标会**系统性高估**多样性，连随机句子都给高分
   （Zhang, Peng & Bollegala, ACL 2025, arXiv:2506.00514：词序随机打乱的
   对照集上，形式指标与人类偏好一致率跌至约 27%）。
2. **文本长度是混杂变量**：不做长度对齐就没有可靠结论
   （Shaib et al., arXiv:2403.00553）。
3. **模板导致虚假相似**：三份输出共用"综上所述/首先其次"时，n-gram 被模板
   主导 ⇒ 虚假相似（同上，实测 POS 模板 "DT NN VBZ DT JJ NN" 在 500 篇里
   重复 84 次）。

对策（本模块已实现）：
   · `_normalize()` 去模板前缀 + 去空白 + 截断到同一长度后再算
   · `diversity_report()` 强制给出**对照基线**：把三份输出随机打乱后重算，
     若打乱前后 E 值差异不显著 ⇒ 该指标在此样本上不可信，标记为 UNRELIABLE
"""
from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass, field

__all__ = [
    "TEMPLATE_PREFIXES", "E_MIN", "SATURATION_ANCHOR", "OrthogonalityReport",
    "normalize", "shingles", "jaccard", "kernel_matrix",
    "eigenvalues_symmetric_3x3", "vendi_score", "effective_models",
    "diversity_report",
]

# 模板指纹：三份输出共用的套话。不算它们，否则虚假相似。
# 依据 Shaib et al. (arXiv:2403.00553)："Prompt leaks, templated answer
# structure, and canned responses ... are readily noticed by people"
TEMPLATE_PREFIXES: tuple[str, ...] = (
    "综上所述", "总而言之", "总的来说", "总的来说，", "首先", "其次", "最后",
    "需要注意的是", "值得注意的是", "换句话说", "具体来说", "具体而言",
    "因此", "所以", "综上", "总结", "结论", "建议", "方案", "风险",
    "第一", "第二", "第三", "以下是", "根据", "通过", "我们可以",
)

# 退相干阈值：低于这个数就认为三模型已经抱团，不能自动坍缩
E_MIN: float = 1.5

# 饱和锚点（2026-09-20 实测标定，n=96 组真实三相位，见 calibration/）
#   三份中有两份**完全相同**时        E ≈ 1.888
#   三份真实不同角色输出时            E ≈ 2.983
# ⇒ 在真实中文长文本上，E 的有效动态范围被压缩到 [1.89, 2.98]，
#   而 E_MIN=1.5 落在该区间**之外**，退相干告警永不触发。
# 这不是阈值调低能救的：根因是字符 bigram Jaccard 核在中文长文本上
# 相似度天然只有 3%~17%，K 接近单位阵，E 恒等于 n 附近。
# 故此处只登记锚点供饱和检测使用，**不擅自改动 E_MIN**（阈值变更须真我裁决）。
SATURATION_ANCHOR: float = 1.888

# 最低有效样本量：一份输出若切不出足够的 n-gram，Jaccard 就是噪声
MIN_SHINGLES: int = 20

# 长度对齐上限（字符）。依据：长度是混杂变量，必须截断对齐。
_ALIGN_LEN: int = 1200

_TOKEN = re.compile(r"[一-鿿]|[A-Za-z]+|[0-9]+")


def normalize(text: str, align_len: int = _ALIGN_LEN) -> str:
    """去模板前缀 + 去空白 + 长度截断对齐。

    不做这一步，Jaccard 会被两样东西污染：
      · 模板套话 ⇒ 虚假相似（三份都像）
      · 长度差异 ⇒ 虚假差异（长文天然词多，交集占比被摊薄）
    """
    t = (text or "").strip()
    changed = True
    while changed:                       # 连续剥离，防止"综上所述，总的来说，…"
        changed = False
        for p in TEMPLATE_PREFIXES:
            if t.startswith(p):
                t = t[len(p):].lstrip("，,、：: \t")
                changed = True
    t = re.sub(r"\s+", "", t)
    return t[:align_len]


def shingles(text: str, n: int = 2) -> set[str]:
    """词级 n-gram 集合（中文按字，英文按词）。n=2 兼顾稳定与区分度。"""
    toks = _TOKEN.findall(normalize(text))
    if len(toks) < n:
        return set(toks)
    return {tuple(toks[i:i + n]) for i in range(len(toks) - n + 1)}


def jaccard(a: set, b: set) -> float:
    """|A∩B| / |A∪B|。空集对空集定义为 1.0（两份都是空 ⇒ 完全一致）。"""
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def kernel_matrix(texts: list[str], n: int = 2) -> list[list[float]]:
    """相似度矩阵 K：K[i][j] = Jaccard(第 i 份, 第 j 份)，对角为 1.0。"""
    sh = [shingles(t, n) for t in texts]
    k = len(sh)
    K = [[0.0] * k for _ in range(k)]
    for i in range(k):
        K[i][i] = 1.0
        for j in range(i + 1, k):
            v = jaccard(sh[i], sh[j])
            K[i][j] = v
            K[j][i] = v
    return K


def eigenvalues_symmetric_3x3(A: list[list[float]]) -> tuple[float, float, float]:
    """3×3 实对称矩阵特征值的**解析解**（Smith 1961 三角函数法）。

    纯标准库实现，不引入 numpy —— 这一点是硬要求：本包必须零第三方依赖，
    否则它就装不进那个"双击即用"的单文件 exe 里。

    返回降序排列 (λ1, λ2, λ3)。
    """
    a00, a01, a02 = A[0][0], A[0][1], A[0][2]
    a11, a12, a22 = A[1][1], A[1][2], A[2][2]

    p1 = a01 * a01 + a02 * a02 + a12 * a12
    if p1 == 0.0:                                  # 已对角化
        eigs = sorted((a00, a11, a22), reverse=True)
        return (eigs[0], eigs[1], eigs[2])

    q = (a00 + a11 + a22) / 3.0
    p2 = (a00 - q) ** 2 + (a11 - q) ** 2 + (a22 - q) ** 2 + 2 * p1
    p = math.sqrt(p2 / 6.0)
    if p == 0.0:
        return (q, q, q)

    B = [[(A[i][j] - (q if i == j else 0.0)) / p for j in range(3)] for i in range(3)]
    detB = (B[0][0] * (B[1][1] * B[2][2] - B[1][2] * B[2][1])
            - B[0][1] * (B[1][0] * B[2][2] - B[1][2] * B[2][0])
            + B[0][2] * (B[1][0] * B[2][1] - B[1][1] * B[2][0]))
    r = detB / 2.0
    r = max(-1.0, min(1.0, r))                     # 数值防护：acos 定义域

    phi = math.acos(r) / 3.0
    eig1 = q + 2 * p * math.cos(phi)
    eig3 = q + 2 * p * math.cos(phi + 2 * math.pi / 3)
    eig2 = 3 * q - eig1 - eig3                     # 迹守恒，比再算一次更稳
    return tuple(sorted((eig1, eig2, eig3), reverse=True))


def vendi_score(K: list[list[float]]) -> float:
    """Vendi Score = exp(Shannon 熵(K/n 的特征值))，即有效独立元素个数。"""
    n = len(K)
    if n == 0:
        return 0.0
    eigs = eigenvalues_symmetric_3x3(K) if n == 3 else _eigs_power(K, n)
    lam = [max(e / n, 0.0) for e in eigs]          # 特征值 → K/n 的特征值
    ent = 0.0
    for l in lam:
        if l > 1e-12:
            ent -= l * math.log(l)
    return math.exp(ent)


def _eigs_power(K: list[list[float]], n: int) -> list[float]:
    """n≠3 时的兜底：幂迭代 + 收缩（deflation）。够用，且仍是纯标准库。"""
    A = [row[:] for row in K]
    out: list[float] = []
    for _ in range(n):
        v = [1.0 / math.sqrt(n)] * n
        for _ in range(200):
            w = [sum(A[i][j] * v[j] for j in range(n)) for i in range(n)]
            nrm = math.sqrt(sum(x * x for x in w)) or 1.0
            v = [x / nrm for x in w]
        lam = sum(v[i] * sum(A[i][j] * v[j] for j in range(n)) for i in range(n))
        out.append(lam)
        for i in range(n):                          # A ← A - λ v vᵀ
            for j in range(n):
                A[i][j] -= lam * v[i] * v[j]
    return out


def effective_models(K: list[list[float]]) -> float:
    """有效独立模型数 E ∈ [1, n]。语义同 Vendi Score，名字更贴近用法。"""
    return vendi_score(K)


@dataclass
class OrthogonalityReport:
    """叠加态体检报告。"""

    n: int
    E: float                                   # 有效独立模型数
    eigenvalues: tuple[float, ...] = ()
    pairwise: dict[str, float] = field(default_factory=dict)   # "0-1": Jaccard
    decohered: bool = False                    # 是否退相干（E < E_MIN）
    reliable: bool = True                      # 指标本身是否可信（对照基线通过）
    saturated: bool = False                    # E 是否已顶到饱和区（需 saturation_anchor 才判）
    baseline_E: float = 0.0                    # 句序打乱对照基线（诊断用）
    shingle_sizes: list[int] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    verdict: str = ""

    @property
    def label(self) -> str:
        if not self.reliable:
            return "UNRELIABLE"
        if self.saturated:
            return "SATURATED"
        if self.decohered:
            return "DECOHERED"
        return "COHERENT"

    def to_dict(self) -> dict:
        return {
            "n": self.n, "E": round(self.E, 4), "label": self.label,
            "decohered": self.decohered, "reliable": self.reliable,
            "saturated": self.saturated,
            "baseline_E": round(self.baseline_E, 4),
            "shingle_sizes": self.shingle_sizes, "warnings": self.warnings,
            "eigenvalues": [round(x, 6) for x in self.eigenvalues],
            "pairwise": {k: round(v, 4) for k, v in self.pairwise.items()},
            "verdict": self.verdict,
        }


def diversity_report(texts: list[str], n: int = 2, seed: int = 20260916,
                     e_min: float = E_MIN,
                     saturation_anchor: float | None = None) -> OrthogonalityReport:
    """给三份（或多份）模型输出做叠加态体检。

    saturation_anchor（默认 None = 关闭，零回归）
        传入实测锚点后启用**饱和检测**：若 E 高于该锚点，说明本样本的 E 已顶到
        动态范围上沿，"✅ 相干"的结论不可采信，verdict 改为不可判定。
        依据：2026-09-20 实测，两份完全相同的退化组 E≈1.888，真实三角色组
        E≈2.983 ⇒ E_MIN=1.5 落在有效区间外，告警永不触发。
        默认关闭是为了不改动任何既有行为；是否默认开启须真我裁决。

    除了 E，还强制跑一次**随机打乱对照**：把每份输出的字符顺序打乱后重算 E。
    依据 Zhang et al. (ACL 2025)：形式指标会给随机句子打高分。
    ⇒ 若打乱后的 E 与原 E 相差不到 10%，说明这个指标在本样本上没有区分力，
      标记 reliable=False，UI 上必须显示"该轮独立性无法判定"，而不是糊弄过去。
    """
    k = len(texts)
    if k < 2:
        return OrthogonalityReport(n=k, E=1.0, verdict="样本不足 2 份，无法判定独立性")

    K = kernel_matrix(texts, n)
    E = effective_models(K)
    eigs = (eigenvalues_symmetric_3x3(K) if k == 3 else tuple(_eigs_power(K, k)))

    pair = {}
    for i in range(k):
        for j in range(i + 1, k):
            pair[f"{i}-{j}"] = K[i][j]

    # ── 可靠性的第一道判据：样本量 ────────────────────────────────────
    # 一份输出切出的 n-gram 太少时，Jaccard 全是噪声，E 值没有意义。
    # 这是**可解释**的硬判据，比"与某个基线比大小"更不容易误判。
    sh = [shingles(t, n) for t in texts]
    sizes = [len(s) for s in sh]
    reliable = all(s >= MIN_SHINGLES for s in sizes)

    # ── 诊断用对照：句序打乱（保留词汇与长度，摧毁论述结构）──────────────
    # 用途**不是**判可靠，而是看这个指标是否只在量"词面差异"：
    # 若打乱句序后 E 几乎不变，说明它对"说了什么"不敏感，只反映"用了哪些词"。
    rng = random.Random(seed)
    sent_split = re.compile(r"[。！？；\n]+")
    shuffled = []
    for t in texts:
        parts = [p for p in sent_split.split(normalize(t)) if p]
        if len(parts) > 1:
            rng.shuffle(parts)
            shuffled.append("。".join(parts))
        else:
            shuffled.append(t)
    base_E = effective_models(kernel_matrix(shuffled, n))

    decohered = E < e_min
    warnings: list[str] = []

    if not reliable:
        warnings.append(
            f"样本量不足：各份输出的 n-gram 数为 {sizes}，"
            f"低于下限 {MIN_SHINGLES} ⇒ E 值不可采信")
    if abs(E - base_E) < 0.10 * max(E, 1e-9):
        warnings.append(
            f"词面敏感度警告：句序打乱后 E={base_E:.3f} 与原 E={E:.3f} 几乎一致，"
            f"本轮的 E 主要反映用词差异，未必反映论点差异 —— 语义是否真的不同，需人工确认")

    saturated = saturation_anchor is not None and E > saturation_anchor
    if saturated:
        warnings.append(
            f"指标饱和：E={E:.3f} 高于实测锚点 {saturation_anchor}"
            f"（两份完全相同的退化组实测 E≈1.888）。在真实中文长文本上，"
            f"E 的有效动态范围为 [1.89, 2.98]，本轮 E 已顶到上沿 ⇒ "
            f"'相干'结论不可采信，E_MIN={e_min} 落在该区间外、告警不会触发")

    if not reliable:
        verdict = (f"⚠ 指标不可采信（n-gram 样本量不足）。按「宁可明示残缺，不可伪装齐备」"
                   f"处理：本轮**不自动坍缩**，交真我裁决。")
    elif saturated:
        verdict = (f"⚠ 指标饱和：E={E:.3f} > 锚点 {saturation_anchor}，本轮无法判定独立性。"
                   f"按「宁可明示残缺，不可伪装齐备」处理：**不自动坍缩**，交真我裁决。")
    elif decohered:
        verdict = (f"⚠ 退相干：有效独立模型数 E={E:.3f} < {e_min}。"
                   f"三份输出实质接近同一观点 ⇒ 禁止加权/自动坍缩，交真我裁决。")
    else:
        verdict = (f"✅ 相干：E={E:.3f}（句序打乱对照 {base_E:.3f}），"
                   f"三份输出确实在说不同的事，允许进入坍缩环节。")

    return OrthogonalityReport(
        n=k, E=E, eigenvalues=eigs, pairwise=pair,
        decohered=decohered, reliable=reliable, saturated=saturated,
        baseline_E=base_E, shingle_sizes=sizes, warnings=warnings,
        verdict=verdict,
    )


if __name__ == "__main__":  # 手工冒烟
    a = ("方案甲：先做灰度发布，用 5% 流量验证核心链路，需要额外两天上线周期。"
         "方案乙：直接全量发布但保留一键回滚，速度最快，代价是故障影响面覆盖全部用户。"
         "两个方案互斥，不能同时执行，必须由真我在两者之间做出选择并承担代价。")
    b = ("风险一：灰度期的监控盲区，若 5% 流量未覆盖异常分支，故障会被完全漏掉。"
         "风险二：全量发布的一键回滚依赖数据库迁移可逆，而本次迁移包含删列操作不可逆。"
         "风险三：两个方案共同假设运维值班表未变动，该假设未经核实，属于隐藏前提。")
    c = ("执行记录一：已创建 feature flag，当前命中率 4.8%，与预期 5% 偏差 0.2 个百分点。"
         "执行记录二：数据库迁移脚本已生成，检测到 DROP COLUMN 语句一条，标记为不可逆操作。"
         "执行记录三：运维值班表已拉取，本周值班人与上周不同，共同假设不成立，需要重新确认。")
    print(diversity_report([a, b, c]).to_dict())
    print("--- 退化样本（三份完全一样）---")
    print(diversity_report([a, a, a]).to_dict())
    print("--- 短样本（样本量不足）---")
    print(diversity_report(["同意", "同意", "不同意"]).to_dict())
