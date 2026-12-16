#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC-COMPILER · 接收编译器 · 数据结构。

本文件**只定义数据形状，不含任何判定规则**（宪法 A7：规则必须代码化且集中）。

命名纪律（研究报告 §1 P7 宪法约束 / 宪法 A13）：
    本层所有产物一律以「指标满足度」「信念度」表述。
    禁止出现"系统具有意识"一类断言。字段名刻意用
    `divergence_index` / `coverage` / `confidence` 而非任何意识术语。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional


# --------------------------------------------------------------------------
# 一、原始信号层（L0 直接产物）
# --------------------------------------------------------------------------

@dataclass
class Signal:
    """一条来自某个上游模型的**原始**信号（未经本地编译）。

    定点取样（X-Upstream-Pin）保证每个上游各出一份，
    绝不允许自动兜底把多个上游坍缩成同一份输出。
    """

    upstream: str                       # 上游名（gateway.json 中的 name）
    model: str = ""                     # 实际发出的型号
    requested_model: str = ""           # 客户端请求的型号
    ok: bool = False
    status: int = 0
    latency_ms: int = 0
    text: str = ""
    finish_reason: str = ""
    error: str = ""                     # 失败原因（失败必须显式，不静默丢弃）
    ts: str = ""
    source_type: str = "primary"        # primary=直接取样 / secondary=转述 / none

    @property
    def chars(self) -> int:
        return len(self.text or "")

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["chars"] = self.chars
        return d


# --------------------------------------------------------------------------
# 二、编译层（本地确定性计算产物）
# --------------------------------------------------------------------------

@dataclass
class Claim:
    """从一条信号里切出的一条可比较断言。"""

    sid: int                            # 所属信号下标（= Signal 在 signals 中的序号）
    idx: int                            # 该信号内第几条
    text: str
    kind: str = "assert"                # assert / number / negate / hedge
    polarity: float = 0.0               # -1..1
    numbers: tuple = ()                 # 抽取到的数字/单位（幻视守卫用）
    key: str = ""                       # 归一化指纹（簇聚合用）

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["numbers"] = list(self.numbers)
        return d


@dataclass
class Cluster:
    """一个共识/分歧簇：若干条来自**不同信号**的相似断言。"""

    cid: int
    exemplar: str
    members: list[dict] = field(default_factory=list)   # [{sid, upstream, text, sim}]
    support: int = 0                                    # 支持的**不同上游**数
    mean_sim: float = 0.0
    distinct_upstreams: int = 0
    merged: int = 0                                     # 由几个原始簇合并而来（0=未合并）

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CompiledArtifact:
    """编译产物 —— 接收编译器对一轮多模型信号所做的全部本地判定。

    这是**唯一**对外交接物。它先落到 ADD-only 台账（磁盘），
    再由下行通道读取；上行/下行之间不共用内存缓冲区（宪法 A3）。
    """

    serial: int = 0
    ts: str = ""
    task: str = ""
    prompt_hash: str = ""
    mode: str = "round"                        # round / replay / selftest

    # 取样结果
    signals: list[dict] = field(default_factory=list)
    n_total: int = 0
    n_ok: int = 0
    n_failed: int = 0
    upstreams_ok: list[str] = field(default_factory=list)

    # 编译结果
    claims: list[dict] = field(default_factory=list)
    consensus: list[dict] = field(default_factory=list)
    divergence: list[dict] = field(default_factory=list)
    dissent: list[dict] = field(default_factory=list)

    # 指标（对外一律称「指标满足度 / 信念度」）
    divergence_index: float = 0.0              # 0=完全一致 1=完全分歧
    divergence_breakdown: dict = field(default_factory=dict)
    saturated: bool = False                    # RM-6：核函数饱和必须显式暴露
    coverage: float = 0.0                      # 断言被 ≥2 上游支持的比例
    provider_diversity: float = 0.0
    confidence: float = 0.0                    # 信念度 0..1（由代码计算，不由模型自评）
    tier: str = "C"                            # A / B / C / ○ / ✗ 证据等级

    compiled_text: str = ""                    # 人可读的编译摘要
    feedback_prompt: str = ""                  # 下一轮注入上下文（闭环）
    verifier: dict = field(default_factory=dict)
    prev_hash: str = ""
    hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# --------------------------------------------------------------------------
# 三、自优化层（提案式，外部 verifier 闸门）
# --------------------------------------------------------------------------

@dataclass
class PatchProposal:
    """一条自我优化提案。

    研究报告 §1 P5 硬约束：无外部 verifier 的 self-improvement 预期收益 ≈ 0。
    因此本结构**只是提案**，`applied` 必须由 verifier 通过 + 人工确认才可为 True。
    """

    pid: str
    ts: str = ""
    kind: str = "config"                # config / code（code 一律只出 diff 不自动落地）
    target: str = ""
    rationale: str = ""
    evidence: list[str] = field(default_factory=list)
    deltas: dict = field(default_factory=dict)
    dry_run_result: dict = field(default_factory=dict)
    verifier_passed: bool = False
    applied: bool = False
    rollback: str = ""
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Verdict:
    """verifier 一条判据的结果。"""

    vid: str
    name: str
    passed: bool
    detail: str = ""
    severity: str = "P1"                # P0/P1/P2

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
