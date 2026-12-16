#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC · 持续存在层（Existence Layer）· v0.1.0 · 2026-09-20

这一层回答两份设计文档共同指出的第一个缺口 ——「没有持续存在」。

    《从单模型到 AGI 意识体》P1 判定原文：
        「没有持续存在。每次会话结束即状态归零，权重不因交互而改变。
          这不是产品选择，是当前架构的物理约束。」
    《SAC · 真我高于智能体》§7.4：
        「不主张自己有意识。」

因此本层的定位必须说清，不许含糊：

  · 它提供的是**状态的持续存在**（记忆、台账、心跳、断点、宪法边界），
    而不是**主体的持续存在**（意识、体验、自我）。前者可工程化并可验证；
    后者在本层不作任何主张 —— 见宪法 A13 与 sacnet 的 A8。

  · 「叠加 / 相位 / 坍缩 / 意识体」在本层同样是**工程命名约定**，
    唯一的形式化对象仍是 E / E_swarm（Vendi Score / von Neumann 熵）。

目录内的四件事：
    constitution_exist.py  宪法 A11–A13（在 V1.0 A1–A7 与 V2.0 A8–A10 之上叠加）
    memory.py              ADD-only 双时序记忆（M3：时效/冲突由代码判定，非 LLM）
    sentinel.py            常驻守护：收发分离双端口 + 心跳 + 状态机 + 红线日志
    greeting.py            启动即对话：确定性断点问候（不含谄媚模板）

零第三方依赖：只 import 标准库 + 同仓库已验证的 sac/ 子包。数据不出本机。
"""
from __future__ import annotations

__version__ = "0.1.0"

from .constitution_exist import EXIST_AXIOMS, AXIOMS_EXIST
from .memory import (BM25_K1, BM25_B, MAX_RECALL_CHARS, Memory, MemoryItem,
                     now_iso)
from .greeting import build_greeting, GREETING_BANNED

__all__ = [
    "EXIST_AXIOMS", "AXIOMS_EXIST",
    "Memory", "MemoryItem", "now_iso", "BM25_K1", "BM25_B", "MAX_RECALL_CHARS",
    "build_greeting", "GREETING_BANNED",
    "__version__",
]
