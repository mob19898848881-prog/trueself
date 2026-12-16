#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC V2.0 · 端到端演示（demo_v2）。

在单台机器上模拟"上千万客户端协同写作"的两类极端与涌现闭环，输出真实 JSON。
注意：演示使用确定性 PersonaProvider，**不代表任何真实模型能力**——它验证的是
控制流、CRDT 收敛、E_swarm 度量与群体坍缩档位，不是模型质量。
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sacnet.engine_v2 import run_swarm, run_emergence, TASK


def main() -> int:
    out: dict = {"task": TASK, "scenarios": []}

    # 场景一：异质客户端（观点不同）→ 网络相干
    s1 = run_swarm("heterogeneous", n=8, rounds=1)
    out["scenarios"].append({"name": "S1 异质客户端协同", **s1})

    # 场景二：同质客户端（同一基座+同一提示）→ 网络退相干（伪共识）
    s2 = run_swarm("homogeneous", n=8, rounds=1)
    out["scenarios"].append({"name": "S2 同质客户端协同", **s2})

    # 场景三：更大规模异质（概念上逼近"千万级"的映射）
    s3 = run_swarm("heterogeneous", n=12, rounds=2)
    out["scenarios"].append({"name": "S3 异质客户端·两轮收敛", **s3})

    # 场景四：涌现闭环
    s4 = run_emergence()
    out["scenarios"].append({"name": "S4 涌现闭环", **s4})

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
