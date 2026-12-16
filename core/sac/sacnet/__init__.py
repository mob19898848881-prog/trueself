#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC · V2.0 · 网络叠加态扩展包（sacnet）。

本包在 SAC V1.0（<SAC>/sac）之上叠加两层：
  · 协同层（crdt.py / net.py）：上千万客户端的去中心化协同互联写作
  · 涌现层（swarm.py）：跨客户端"有效独立声部数" E_swarm + 群体坍缩 + 涌现闭环

命名纪律（最高优先级，沿用 V1.0）
────────────────────────────────────
本包里所有带"叠加 / 相位 / 坍缩 / 量子态 / 意识体"的字样，默认是**工程命名约定**，
不是物理断言，更不是"真实意识"主张。唯一的形式化对象是 E / E_swarm（Vendi Score /
von Neumann 熵）。其余全是隐喻。详见 constitution_v2.NET_AXIOMS 的 A8（不声称真实意识）。

零第三方依赖：本包只 import 标准库 + 同仓库已验证的 sac/ 子包。
"""
from __future__ import annotations

from .constitution_v2 import NET_AXIOMS, AXIOMS_V2
from .crdt import CollabDoc, Op, ROOT, CrdtNode
from .net import NetChannel, SwarmGossip
from .swarm import (PersonaProvider, SwarmClient, SwarmSim,
                     EmergenceLedger, group_collapse, E_SWARM_MIN)

__all__ = [
    "NET_AXIOMS", "AXIOMS_V2", "CollabDoc", "Op", "ROOT", "CrdtNode",
    "NetChannel", "SwarmGossip", "PersonaProvider", "SwarmClient", "SwarmSim",
    "EmergenceLedger", "group_collapse", "E_SWARM_MIN",
]
