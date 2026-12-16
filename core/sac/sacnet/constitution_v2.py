#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC V2.0 · 网络宪法（在 V1.0 宪法 A1–A7 之上新增网络条款）。

宪法不可被任何模型、任何配置、任何"规模 convenience"覆盖。
新增的 A8 / A9 / A10 是 V2.0 扩展的硬边界，也是本方案诚实的根基。
"""
from __future__ import annotations

from dataclasses import dataclass

from sac.sovereign import AXIOMS, Constitution

# A8 是最重要的一条：它把"量子态智能意识体"钉死为**命名约定**。
# 依据：
#   · Busemeyer & Bruza (2012) 官方页明确"does not assume a physics background
#     or a quantum brain" [A] —— 量子认知本身不主张物理量子大脑；
#   · Tononi IIT (2014) Φ 理论**不主张**网络聚合自动产生意识 [A]；
#   · 把网络共识写作"意识"属 Ryle (1949) 范畴错误 [C]。
NET_AXIOMS: tuple[Constitution, ...] = AXIOMS + (
    Constitution(
        "A8",
        "网络叠加态（千万客户端聚合）不声称真实意识；它是工程命名约定，"
        "不是物理断言，也不是本体新奇（强涌现）。界面与文档不得暗示它'有自我'。",
        "[体系]第〇章·核心设定；[证据]Busemeyer&Bruza 2012 不预设量子大脑；"
        "[证据]Tononi 2014 IIT 不主张网络聚合产生意识",
    ),
    Constitution(
        "A9",
        "同质客户端（同一基座 + 同一提示 + 同一数据）即使上千万个，E_swarm 仍≈1；"
        "数量不兑换为有效多样性，须靠接入 / 提示 / 立场多样性引入真实独立声部。",
        "[证据]Kim et al. ICML 2025 两模型同错时约 60% 同答、且越强越抱团",
    ),
    Constitution(
        "A10",
        "跨客户端收发分离沿用 A3：客户端只上行自己的贡献，只下行他人的贡献；"
        "中继不得把结果塞回任何上行通道。",
        "[明示]用户 2026-09-10 核心标准·网络扩展",
    ),
)


@dataclass(frozen=True)
class _Alias:
    """仅为导出方便：把 V1+A8..A10 合称 AXIOMS_V2。"""
    pass


AXIOMS_V2: tuple[Constitution, ...] = NET_AXIOMS
