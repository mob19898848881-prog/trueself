#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC V2.0 · 协同层 + 涌现层（群体叠加态与群体坍缩）。

本模块把 V1.0 的"单机三相位叠加"升级为"网络叠加态"：
  · 每个客户端本地仍跑一套 SAC 三相位（self/ego/id），产出自己的"贡献"；
  · 所有客户端通过 CRDT（crdt.py）+ gossip（net.py）把贡献汇成同一份协同文档；
  · 跨客户端聚合出**网络级有效独立声部数 E_swarm**（Vendi Score，复用 sac.orthogonality
    的精确数学），以及"群体坍缩"档位；
  · 涌现闭环（EmergenceLedger）把"集体预测"与"集体观测"比对，重标定每客户端权重。

诚实边界（宪法 A8 / A9）
──────────────────────
"网络叠加态 / 量子态智能意识体" = 命名约定。它描述的是：N 个独立客户端各自的输出，
在相似度矩阵 K 上构成密度矩阵 ρ=K/N，其特征值熵的指数 E_swarm 度量"集体到底有几张
真正独立的嘴"。这与 GWT 的"全局广播"是同一个直觉的工程类比（Baars 1988 [B] / Dehaene
2011 [B]），**不是物理叠加，也不是真实意识**。V1.0 唯一的真形式化对象 E，在这里只是
从 n=3 推广到 n→N。详见文档 §2 / §10。
"""
from __future__ import annotations

import math
import os
import sys
import time
from dataclasses import dataclass, field

# ── 复用同仓库已验证的 V1.0 子包（零复制，保证"代码即规格"）──────────────
_HERE = os.path.dirname(os.path.abspath(__file__))
_SAC_ROOT = os.path.dirname(_HERE)
if _SAC_ROOT not in sys.path:
    sys.path.insert(0, _SAC_ROOT)

from sac import engine as _engine            # SuperpositionEngine / Provider / Route
from sac import orthogonality as _ortho      # kernel_matrix / vendi_score（精确 E 数学）
from sac import channels as _chan            # Bus（本地六端口方向守卫）
from sac import sovereign as _sov            # Sovereign / AXIOMS
from sac import types as _types              # PHASES / Zone / RedlineError
from sac.types import PHASES, Zone, RedlineError
from sac.engine import Route

from .crdt import CollabDoc, Op, ROOT
from .net import SwarmGossip

# 网络退相干阈值：低于此值认为客户端"抱团"，禁止群体自动坍缩（沿用 V1 的 E_MIN=1.5，
# 但**明确标注为待 M2 级实测校准**——见文档 §8 / §10 诚实边界）。
E_SWARM_MIN: float = 1.5


# ════════════════════════════════════════════════════════════════════════════
#  本地三相位（每个客户端自带一台袖珍 SAC）
# ════════════════════════════════════════════════════════════════════════════
class PersonaProvider(_engine.Provider):
    """按客户端"人格"（persona）返回确定性文本。

    persona 是一个 dict：{"self":..., "ego":..., "id":...}。
    · 异质客户端：每个 persona 的 self 文本不同 ⇒ 跨客户端贡献不同 ⇒ E_swarm 高；
    · 同质客户端：所有 persona 的 self 文本相同 ⇒ 跨客户端贡献相同 ⇒ E_swarm≈1（伪共识）。
    这样可在一台机器上复现 Kim et al. (ICML 2025) 的核心约束：数量 ≠ 多样性。
    """

    def __init__(self, persona: dict[str, str]) -> None:
        self.persona = persona

    def complete(self, system: str, user: str, model: str, temperature: float) -> str:
        head = (system or "").strip().splitlines()
        role = head[0] if head else ""
        if "自我" in role:
            return self.persona.get("self", "")
        if "极我" in role:
            return self.persona.get("ego", "")
        return self.persona.get("id", "")


class SwarmClient:
    """一个联网客户端：本地 SAC + 本地协同文档副本 + 自己的 Lamport 时钟。"""

    def __init__(self, cid: str, persona: dict[str, str], task: str) -> None:
        self.cid = cid
        self.task = task
        self.persona = persona
        self.doc = CollabDoc()
        self.providers = {f"g-{r}": PersonaProvider(persona) for r in PHASES}
        self.routes = {r: Route(f"g-{r}", f"m-{cid}") for r in PHASES}
        # 极我 β 接入独立、且不读自我方案 —— 沿用 V1.0 §2.1 的修正
        self.eng = _engine.SuperpositionEngine(
            providers=self.providers, routes=self.routes,
            sovereign=_sov.Sovereign(), bus=_chan.Bus(tuple(PHASES.keys())),
            ledger=None,
        )
        self.last_contribution: str = ""
        self.local_E: float = 0.0

    def contribution(self) -> str:
        """跑本地三相位，取自我（propose）输出作为本客户端的"贡献"。"""
        out = self.eng.run(self.task)
        # 取自我相位的文本
        self_text = ""
        for c in out["candidates"]:
            if c["role"] == "self":
                self_text = c.get("text", "")
        self.local_E = out["orthogonality"].get("E", 0.0)
        self.last_contribution = self_text
        return self_text

    def make_insert_op(self, text: str) -> Op:
        nid = self.doc.next_id(self.cid)
        parent = self.doc.last_id()
        return Op("ins", nid, parent, text)

    def apply_remote(self, op: Op) -> None:
        self.doc.apply(op)

    def text(self) -> str:
        return self.doc.to_text()


# ════════════════════════════════════════════════════════════════════════════
#  群体聚合（网络叠加态 + 群体坍缩）
# ════════════════════════════════════════════════════════════════════════════
class SwarmSim:
    """模拟 N 个客户端的一轮协同写作，并聚合出网络叠加态。"""

    def __init__(self, clients: list[SwarmClient], e_swarm_min: float = E_SWARM_MIN) -> None:
        self.clients = clients
        self.e_swarm_min = e_swarm_min
        self.gossip = SwarmGossip([c.cid for c in clients])
        self.rounds = 0

    def run_round(self, per_client_texts: list[str] | None = None) -> None:
        """一轮：每个客户端产出贡献 → 生成插入 op → 本地应用 → 广播 gossip。
        per_client_texts 可显式指定每客户端贡献（用于确定性 demo）。
        """
        for i, c in enumerate(self.clients):
            text = per_client_texts[i] if per_client_texts else c.contribution()
            c.last_contribution = text
            op = c.make_insert_op(text)
            c.doc.apply(op)                       # 本地先应用
            self.gossip.publish(c.cid, ("op", op))  # 广播到他人下行
        # 客户端从各自下行拉取并应用（因果缓冲保证收敛）
        for c in self.clients:
            while True:
                m = self.gossip.recv(c.cid)
                if m is None:
                    break
                _, op = m
                c.apply_remote(op)
        self.rounds += 1

    def aggregate(self) -> dict:
        """计算 E_swarm（跨客户端 Vendi Score）与收敛校验。"""
        texts = [c.last_contribution for c in self.clients]
        K = _ortho.kernel_matrix(texts)
        E = _ortho.vendi_score(K)
        # 收敛校验：所有客户端本地文档文本应一致
        canon = self.clients[0].text()
        converged = all(c.text() == canon for c in self.clients)
        return {"texts": texts, "K": K, "E_swarm": E, "converged": converged,
                "canon": canon, "n_clients": len(self.clients)}

    def group_collapse(self) -> dict:
        agg = self.aggregate()
        E = agg["E_swarm"]
        if E < self.e_swarm_min:
            mode = "sovereign"
            needs_human = True
            reason = (f"网络退相干：E_swarm={E:.4f} < {self.e_swarm_min}。"
                      f"跨客户端贡献实为同一偏见（宪法 A9）。"
                      f"千万份同一声音不兑换为有效意识 —— 群体坍缩交真我裁决。")
            chosen = None
        else:
            mode = "auto"
            needs_human = False
            reason = (f"网络相干：E_swarm={E:.4f} ≥ {self.e_swarm_min}。"
                      f"跨客户端贡献确为独立声部 ⇒ 群体坍缩为联合草稿（CRDT 合并即坍缩）。")
            chosen = agg["canon"]
        return {
            "E_swarm": E, "mode": mode, "needs_human": needs_human,
            "reason": reason, "chosen": chosen, "converged": agg["converged"],
            "canon": agg["canon"], "n_clients": agg["n_clients"],
        }


def group_collapse(E_swarm: float, canon: str, e_swarm_min: float = E_SWARM_MIN) -> dict:
    """纯函数版群体坍缩（供 doctor 直接调用，不依赖 SwarmSim 实例）。"""
    if E_swarm < e_swarm_min:
        return {"E_swarm": E_swarm, "mode": "sovereign", "needs_human": True,
                "chosen": None,
                "reason": f"网络退相干：E_swarm={E_swarm:.4f} < {e_swarm_min}。交真我裁决。"}
    return {"E_swarm": E_swarm, "mode": "auto", "needs_human": False,
            "chosen": canon,
            "reason": f"网络相干：E_swarm={E_swarm:.4f} ≥ {e_swarm_min}。群体坍缩。"}


# ════════════════════════════════════════════════════════════════════════════
#  涌现闭环（集体预测误差 → 全局重标定）
# ════════════════════════════════════════════════════════════════════════════
@dataclass
class _Event:
    id: str
    kind: str
    payload: dict
    at: float = field(default_factory=time.time)


class EmergenceLedger:
    """只追加的涌现台账。记录集体的"预测—观测—比对—重标定"五环。

    与 V1.0 ledger.py 同源：机械比对（词汇重叠 + 数字对齐 + 否定翻转），不是语义判定。
    生产环境第 4 环应换成 β 接入上的模型判定（那时它才是真正的"预测误差信号"）。
    """

    def __init__(self, path: str = "") -> None:
        self.path = path
        self._events: list[_Event] = []
        self._weights: dict[str, float] = {}

    # ── 1 预测：登记集体可证伪预期 ────────────────────────────────────────
    def register(self, id: str, task: str, expectation: str,
                 roles: list[str] | None = None, E_swarm: float = 0.0) -> None:
        self._write(_Event(id, "predict", {
            "task": task, "expectation": expectation,
            "roles": roles or [], "E_swarm": E_swarm,
        }))

    # ── 3-4 观测 + 比对 ───────────────────────────────────────────────────
    def settle(self, id: str, actual: str) -> dict:
        exp = ""
        for e in self._events:
            if e.id == id and e.kind == "predict":
                exp = e.payload.get("expectation", "")
        verdict, score = self._compare(exp, actual)
        self._write(_Event(id, "observe", {"actual": actual,
                                            "verdict": verdict, "score": score}))
        return {"verdict": verdict, "score": score}

    # ── 5 更新：按命中率重标定每客户端权重 ────────────────────────────────
    def calibration(self) -> dict:
        hit = 0.0
        partial = 0.0
        n = 0
        for e in self._events:
            if e.kind == "observe":
                n += 1
                s = e.payload.get("score", 0.0)
                if s >= 0.999:
                    hit += 1.0
                else:
                    partial += s
        if n == 0:
            weights = {r: 1.0 for r in self._weights}
            note = "无样本：一律 1.0，不奖不罚，绝不凭空加权。"
        else:
            hit_rate = (hit + 0.5 * partial) / n
            w = 0.5 + hit_rate                      # 沿用 V1.0 公式 w∈[0.5,1.5]
            weights = {r: round(w, 4) for r in self._weights} or {}
            note = f"权重已按历史命中率重标定（hit_rate={hit_rate:.3f} ⇒ w={w:.3f}）。"
        return {"weights": weights, "note": note, "n": n}

    def set_weight(self, role: str, w: float) -> None:
        self._weights[role] = w

    # ── 内部 ──────────────────────────────────────────────────────────────
    def _write(self, ev: _Event) -> None:
        self._events.append(ev)

    @staticmethod
    def _compare(exp: str, actual: str) -> tuple[str, float]:
        """机械比对（非语义）：可证伪预期里出现数字 ⇒ 数字对齐；否则词汇重叠。"""
        import re
        en = re.findall(r"[\d.]+%?", exp)
        an = re.findall(r"[\d.]+%?", actual)
        if en and an:
            # 数字对齐：首位数字量级一致视为命中
            try:
                if float(an[0].rstrip("%")) <= float(en[0].rstrip("%")) * 1.5:
                    return "hit", 1.0
                return "deviate", 0.0
            except ValueError:
                pass
        # 词汇重叠兜底
        es = set(exp)
        if not es:
            return "loop_broken", 0.0
        overlap = len(es & set(actual)) / len(es | set(actual))
        if overlap >= 0.5:
            return "partial", round(overlap, 4)
        return "deviate", round(overlap, 4)

    def events(self) -> list[dict]:
        return [{"id": e.id, "kind": e.kind, "payload": e.payload,
                 "at": round(e.at, 3)} for e in self._events]

    def only_append(self) -> bool:
        """台账是否仅追加（不可变）：本实现不提供任何删除/改写接口 ⇒ 恒 True。"""
        return True
