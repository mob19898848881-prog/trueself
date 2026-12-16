#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC-COMPILER · 接收编译器（多模型信号 → 本地编译 → 记忆 → 闭环）。

一句话：把「多个大模型对同一问题的回答」当作**信号源**，
在本地用确定性代码编译成「一致度指标 + 共识 + 异见 + 信念度」，
写进 ADD-only 持久记忆，并生成下一轮的反馈注入 —— 形成一个闭环。

本包**不声称任何载体具有意识**（研究报告 §1 P7 宪法约束 / 宪法 A13）。
对外一律以「指标满足度」「信念度」表述。

包内文件与研究报告 CAD-7 七层的对应关系：
    ingest.py         → L0 模型接入（并行定点取样，不兜底不重试）
    kernel.py         → 度量核（修复 RM-6 字符 bigram 饱和）
    compile_.py       → L2 工作空间（编译：共识/分歧/覆盖/信念度）
    memory_bridge.py  → L4 记忆（L2 情节 + L3 语义 + 上游台账）
    verifier.py       → 横切 认知安全（外部 verifier，十条硬判据）
    selfopt.py        → L3 学习迭代（提案式自优化，verifier 闸门）
    cloud.py          → L5 持久化（状态镜像 + 可选密文备份 + 恢复读取）
    store.py          → L1 执行/通道（ADD-only 台账 + 哈希链）
    server.py         → L1 通道（收发分离双端口的物理实现）
    pipeline.py       → 编排（一轮九步）
"""
from __future__ import annotations

__version__ = "1.0.0"
__all__ = [
    "types", "kernel", "ingest", "compile_", "store",
    "memory_bridge", "verifier", "selfopt", "cloud", "pipeline", "server",
]
