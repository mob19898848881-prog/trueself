#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC V2.0 · 场景编排（在单台机器上复现"上千万客户端协同写作"的收敛与涌现）。

本模块把 sacnet 包串起来跑三类场景：
  · heterogeneous  —— 异质客户端（不同人格/不同提示）：E_swarm 高，群体相干；
  · homogeneous    —— 同质客户端（同一基座+同一提示）：E_swarm≈1，网络退相干（伪共识）；
  · emergence      —— 涌现闭环：集体预测 vs 集体观测，重标定权重。
真实部署时，heterogeneous 的"异质"来自端侧异构（不同设备/数据/本地小模型 +
固定立场，见文档 §3 / R3 取证：llama.cpp / Transformer.js / Gemini Nano 等）。
"""
from __future__ import annotations

from .swarm import (SwarmClient, SwarmSim, EmergenceLedger, E_SWARM_MIN)

TASK = "为「未来城市」写一句开场白，作为协同草稿的第一句。"

# 同质人格：所有客户端用同一份文本 → 跨客户端贡献完全相同（Kim et al. 的伪共识）
HOMOGENEOUS = {
    "self": "未来的城市应当以人为本，把公共空间还给市民，让技术服务于人的尊严与生活。",
    "ego": "风险在于若只追求技术效率，公共空间会被监控与广告侵占，人的主体性被稀释。",
    "id": "观测到当前多数新城规划仍以车行尺度与商业面积为首要指标。",
}

# 异质人格：每个客户端观点不同 → 跨客户端贡献确为独立声部
HETERO = [
    {"self": "未来的城市应当把绿意织进每一道街巷，让行道树成为天然的遮阳与降噪屏障。",
     "ego": "风险在于绿化若只做景观而不接雨水系统，旱季反而加重灌溉能耗。",
     "id": "观测到现有街区行道树断带严重，连续遮阴不足百米。"},
    {"self": "我认为未来的城市要以步行与自行车为骨架，机动车退居次要，街道重新还给人。",
     "ego": "风险在于若缺乏连贯的自行车廊道，骑行仍会被迫与机动车混行而危险。",
     "id": "观测到老城路网密度高但缺乏连续的非机动车专用通道。"},
    {"self": "未来的都市应当把数据当作公共资源，由市民共同治理，而非少数平台独占。",
     "ego": "风险在于数据公有若缺乏审计，仍可能被运营方以聚合之名私下变现。",
     "id": "观测到多个出行 App 的隐私条款将轨迹数据用于模型训练。"},
    {"self": "我设想未来的城市建筑多为可生长的模块，按人口与季节自行拆拼组合。",
     "ego": "风险在于模块化若依赖单一厂商接口，反而形成更深的锁定与脆弱。",
     "id": "观测到当前装配式构件标准尚未跨厂商互通。"},
    {"self": "未来的城市应把雨水与废热回收成能源，让基础设施本身成为循环系统。",
     "ego": "风险在于回收系统若与市政管网耦合过紧，单点故障会放大成片区停摆。",
     "id": "观测到试点小区的中水回用率不足设计值的四成。"},
    {"self": "我认为未来的城市要保留足够多的低成本角落，让年轻人不被房价挤出创造。",
     "ego": "风险在于低成本空间若缺乏产权保障，会被更新运动快速清退。",
     "id": "观测到市中心可负担商铺五年内减少了约三成。"},
    {"self": "未来的城市应当让公共交通像空气一样免费且随处可达，通勤不再是负担。",
     "ego": "风险在于全免若缺乏财政闭环，运维质量会随补贴退坡而塌方。",
     "id": "观测到部分城市公交通勤分担率已连续两年下滑。"},
    {"self": "我设想未来的城市以社区为单位自治，重大工程由邻里投票决定去留。",
     "ego": "风险在于社区自治若缺少跨区协调，会陷入邻避而拖延必要基建。",
     "id": "观测到多个社区对变电站选址的协商已搁置超过一年。"},
]


def _clients(kind: str, n: int) -> list[SwarmClient]:
    if kind == "homogeneous":
        return [SwarmClient(f"c{i}", HOMOGENEOUS, TASK) for i in range(n)]
    pers = (HETERO * ((n // len(HETERO)) + 1))[:n]
    return [SwarmClient(f"c{i}", pers[i], TASK) for i in range(n)]


def run_swarm(kind: str = "heterogeneous", n: int = 8, rounds: int = 1) -> dict:
    clients = _clients(kind, n)
    sim = SwarmSim(clients)
    for _ in range(rounds):
        sim.run_round()
    agg = sim.aggregate()
    gc = sim.group_collapse()
    return {
        "kind": kind, "n": n, "rounds": rounds,
        "E_swarm": gc["E_swarm"], "mode": gc["mode"],
        "needs_human": gc["needs_human"], "converged": gc["converged"],
        "reason": gc["reason"], "canon": gc["canon"],
        "contributions": agg["texts"],
    }


def run_emergence() -> dict:
    lg = EmergenceLedger()
    for r in ("self", "ego", "id"):
        lg.set_weight(r, 1.0)
    lg.register("em-1", TASK,
                "若协同草稿收敛且 E_swarm 达到 6.0，视为成立",
                roles=["self", "ego", "id"], E_swarm=2.9)
    settle = lg.settle("em-1", "协同草稿已收敛，E_swarm=6.1，达到阈值 6.0")
    cal = lg.calibration()
    return {"settle": settle, "calibration": cal, "only_append": lg.only_append()}
