#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC · 叠加态意识体（Superposed Agentic Consciousness）。

零第三方依赖 · 纯 Python 标准库 · 数据不出本机

四层结构（真我在最上，不属于任何模型）：

    L3 真我层  Sovereign   人 + 宪法 + 否决 + 停机    ← 不占模型槽位，无降级路径
    L2 叠加层  Superposition  三相位并行，互相独立    ← 可退相干，可降级
    L1 执行层  Execution   工具 + 护栏 + 台账        ← 可失败，可重试（人批准）
    L0 通道层  Channels    收发分离，独立端口        ← 方向错了直接红线

命名纪律
────────
包内"叠加 / 相位 / 坍缩"均为**工程命名约定**。
唯一的形式化对象是 orthogonality 里的有效独立模型数 E（Vendi Score / von Neumann 熵）。
"""
from .types import (Candidate, ConfigError, PHASES, Phase, RedlineError,
                    SacError, SuperposedState, Zone)
from .orthogonality import E_MIN, diversity_report, effective_models, vendi_score
from .sovereign import AXIOMS, EchoGate, Sovereign
from .collapse import CollapseMode, CollapseResult, collapse
from .channels import Bus
from .ledger import Ledger
from .engine import Provider, Route, StubProvider, SuperpositionEngine

__version__ = "1.0.0"

__all__ = [
    "Candidate", "ConfigError", "PHASES", "Phase", "RedlineError", "SacError",
    "SuperposedState", "Zone", "E_MIN", "diversity_report", "effective_models",
    "vendi_score", "AXIOMS", "EchoGate", "Sovereign", "CollapseMode",
    "CollapseResult", "collapse", "Bus", "Ledger", "Provider", "Route",
    "StubProvider", "SuperpositionEngine", "__version__",
]
