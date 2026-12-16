#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC · 叠加态引擎（主编排）。

一次「问一句」，系统内部实际发生的事：

    真我提问
      ↓  （回显闸门：编译结果先给人看一眼，[推断]项逐条列出）
    分区判据（**代码判定**，不是模型自判）
      ↓
    ┌──────── 三相位**同时**展开，互相看不见对方输出 ────────┐
    │ 自我 α接入  铺开 ≥2 个互斥方案（含代价）              │
    │ 极我 β接入  独立列风险（**不读自我方案**，防锚定）      │
    │ 本我 γ接入  执行并只报观测事实                        │
    └──────────────────────────────────────────────────────┘
      ↓
    正交性体检 → 有效独立模型数 E（Vendi Score）
      ├ E < 1.5 或指标不可采信 ⇒ **退相干**，禁止加权/自动坍缩
      ↓
    坍缩（代码判定档位）
      ├ 红区    ⇒ 停住等人，抛 RedlineError 拒绝代裁
      ├ 黄区    ⇒ 加权坍缩 + 默认方案 + 回滚
      └ 绿区    ⇒ 自动坍缩，分歧项列出供复核
      ↓
    台账落盘（只追加）+ 预测误差闭环登记

「互相看不见」是硬约束，不是提示词
──────────────────────────────────
Phase.sees_plan 为 False 时，引擎**不会**把任一相位的输出拼进其它相位的输入。
这不是靠"提示词里嘱咐别偷看"，是 `_build_input()` 里根本没有那个参数。
让极我先读自我方案再"独立证伪"，等于让评委先看选手答案 —— 那不是证伪，是附议。
"""
from __future__ import annotations

import concurrent.futures as cf
import time
from dataclasses import dataclass, field

from .channels import Bus
from .collapse import CollapseMode, CollapseResult, collapse
from .ledger import Ledger
from .orthogonality import E_MIN, diversity_report
from .sovereign import Sovereign
from .types import (PHASES, Candidate, Phase, RedlineError, SuperposedState,
                    Zone)

__all__ = ["Route", "Provider", "StubProvider", "SuperpositionEngine"]


@dataclass
class Route:
    """一个相位实际走哪套接入。degraded=True 时必须明示。"""

    group: str
    model: str
    endpoint: str = ""
    temperature: float | None = None
    degraded: bool = False
    nominal: str = ""

    def label(self) -> str:
        tag = f" ⚠降级（原 {self.nominal}）" if self.degraded else ""
        return f"{self.group}/{self.model}{tag}"


class Provider:
    """模型接入的最小接口。**不含任何厂家 SDK** —— 注入什么就能换什么。"""

    def complete(self, system: str, user: str, model: str,
                 temperature: float) -> str:
        raise NotImplementedError


class StubProvider(Provider):
    """离线桩：返回确定性文本，用于自检 / 演示 / 回归测试。

    它存在的意义是：**没有 API key 也能把整条链路跑通并验证不变式**。
    桩的输出是写死的，不代表任何真实模型能力。
    """

    def __init__(self, tag: str = "stub"):
        self.tag = tag

    def complete(self, system: str, user: str, model: str, temperature: float) -> str:
        head = (system or "").strip().splitlines()
        role_line = head[0] if head else ""
        if "自我" in role_line:
            return ("方案甲：灰度发布，先放 5% 流量验证核心链路，代价是上线周期延长两天。"
                    "方案乙：全量发布并保留一键回滚，代价是故障影响面覆盖全部用户。"
                    "可证伪预期：若灰度期 5% 流量内核心接口错误率低于 0.1%，视为方案甲成立。")
        if "极我" in role_line:
            return ("风险一：灰度期监控存在盲区，异常分支未被 5% 流量覆盖时故障会完全漏掉。"
                    "风险二：一键回滚依赖数据库迁移可逆，而本次迁移含 DROP COLUMN，不可逆。"
                    "风险三：两方案共同假设值班表未变动，该假设未经核实。")
        return ("观测一：已创建 feature flag，当前命中率 4.8%，与预期 5.0% 偏差 0.2 个百分点。"
                "观测二：迁移脚本含 DROP COLUMN 一条，已标记为不可逆操作。"
                "观测三：本周值班人与上周不同，共同假设不成立。")


class SuperpositionEngine:
    """三模型叠加态引擎。"""

    def __init__(self, providers: dict[str, Provider], routes: dict[str, Route],
                 sovereign: Sovereign | None = None, bus: Bus | None = None,
                 ledger: Ledger | None = None, e_min: float = E_MIN):
        self.providers = providers
        self.routes = routes
        self.sv = sovereign or Sovereign()
        self.bus = bus or Bus(tuple(PHASES.keys()))
        self.ledger = ledger
        self.e_min = e_min

    # ── 输入装配：这里决定了"谁能看见谁" ────────────────────────────────
    def _build_input(self, phase: Phase, task: str, attach: str = "") -> tuple[str, str]:
        """返回 (system, user)。

        `phase.sees_plan` 为 False 时，user 里**只有任务原文**。
        其它相位的输出在这个函数里根本不存在 —— 想偷看也拿不到。
        """
        system = (f"{phase.name}（{phase.stance}）。职责：{phase.duty}。"
                  f"你必须独立得出自己的结论，不得假设存在其它观点。")
        user = task
        if attach:
            user += "\n\n【附件】\n" + attach
        return system, user

    def _run_phase(self, phase: Phase, task: str, attach: str) -> Candidate:
        rt = self.routes.get(phase.key)
        if rt is None:
            return Candidate(role=phase.key, error=f"CONFIG_MISSING: {phase.name} 未配置接入")
        p = self.providers.get(rt.group)
        if p is None:
            return Candidate(role=phase.key, group=rt.group,
                             error=f"CONFIG_MISSING: 接入组 {rt.group} 无可用 provider")
        system, user = self._build_input(phase, task, attach)
        t0 = time.perf_counter()
        try:
            text = p.complete(system, user, rt.model,
                              rt.temperature if rt.temperature is not None else phase.temperature)
            err = ""
        except Exception as e:                       # 不重试：失败即降级，明示
            text, err = "", f"{type(e).__name__}: {e}"
        ms = int((time.perf_counter() - t0) * 1000)
        return Candidate(role=phase.key, model=rt.model, group=rt.group, text=text,
                         error=err, degraded=rt.degraded, latency_ms=ms)

    # ── 主流程 ──────────────────────────────────────────────────────────
    def run(self, task: str, attach: str = "", ai_judge: bool = False,
            preauthorize: bool = False, default_plan: str = "", rollback: str = "",
            decision_id: str = "", expectation: str = "") -> dict:
        self.sv.assert_running()
        t0 = time.perf_counter()

        # ① 分区：用**真我原话**，不看附件
        zone, why = self.sv.zone_of(task)
        if zone is Zone.RED and ai_judge:
            # 宪法 A1：红区拒绝代裁 —— 在最早的地方拦，别等到坍缩
            raise RedlineError(
                "宪法 A1：红区（不可逆 / 涉他人）禁止 AI 代裁，系统停在此处等真我拍板。")

        # ② 三相位并行展开（互相独立）
        cand_map: dict[str, Candidate] = {}
        with cf.ThreadPoolExecutor(max_workers=len(PHASES)) as ex:
            futs = {ex.submit(self._run_phase, ph, task, attach): ph.key
                    for ph in PHASES.values()}
            for fu in cf.as_completed(futs):
                c = fu.result()
                cand_map[c.role] = c
        cands = [cand_map[k] for k in PHASES if k in cand_map]

        # ③ 正交性体检
        texts = [c.text for c in cands if c.ok]
        if len(texts) >= 2:
            rep = diversity_report(texts, e_min=self.e_min)
            ortho = rep.to_dict()
            E = rep.E
        else:
            E = 0.0
            ortho = {"n": len(texts), "E": 0.0, "label": "UNRELIABLE",
                     "reliable": False, "decohered": True,
                     "verdict": f"仅 {len(texts)} 份有效输出，无法判定独立性 ⇒ 交真我裁决"}

        state = SuperposedState(
            task=task, zone=zone, why=why, candidates=cands, E=E, orthogonality=ortho,
            degraded=[c.role for c in cands if c.degraded or c.error])

        # ④ 坍缩
        weights = self.ledger.calibration()["weights"] if self.ledger else {}
        res = collapse(state, weights=weights, ai_judge=ai_judge,
                       preauthorize=preauthorize, default_plan=default_plan,
                       rollback=rollback, sovereign=self.sv)

        # ⑤ 台账：预测登记（可证伪预期缺失时，闭环在此断开并显式写出）
        exp = expectation or self._extract_expectation(cands)
        if self.ledger:
            did = decision_id or time.strftime("%Y%m%d-%H%M%S")
            self.ledger.register(
                id=did, task=task, zone=zone.value, E=E, expectation=exp,
                roles=[c.role for c in cands if c.ok],
                degraded=state.degraded,
                mode=res.mode.value, coherent=len(res.coherent),
                dissent=len(res.dissent))
            if not exp:
                self.ledger._write({"id": did, "event": "loop_broken",
                                    "reason": "未登记可证伪预期 ⇒ 闭环在此断开"})

        return {
            "zone": zone.value, "why": why,
            "candidates": [c.to_dict() for c in cands],
            "orthogonality": ortho,
            "collapse": res.to_dict(),
            "weights": weights,
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        }

    # ── 从自我输出里机械抽"可证伪预期"（宪法 A5 的落点）─────────────────
    @staticmethod
    def _extract_expectation(cands: list[Candidate]) -> str:
        import re
        pat = re.compile(r"可证伪预期\s*[:：]\s*(.+)")
        for c in cands:
            m = pat.search(c.text or "")
            if m:
                return m.group(1).strip()
        return ""
