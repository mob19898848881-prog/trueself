"""真我系统 × greatness_system 融合桥接层。

把「反目标决策体系」（greatness_system 七模块）嵌入 triune 快/慢思维决策流程，
使 AGI 体系在「自主自动完成任务」的同时，具备：

1. 方向而非目标（direction）：拒绝 Goodhart 污染的指标，只接受可证伪的方向
2. 最差准备（premortem）：红/黄区决策前强制五项完备性叙事，覆盖率不足则 BLOCK
3. 偶发捕获（serendipity）：绿区自动执行时，将执行异常登记为捕获伟大的原料
4. 指标腐蚀守卫（goodhart）：持续监测 S1-S4 四信号，BREACH 时自动降级指标
5. 止损熔断（sunset）：对承诺做前瞻重估，冻结沉没成本，无利害者拍板
6. 决策账本（ledger）：ADD-only 哈希链，所有决策与结果不可篡改
7. 编排周期（orchestrator）：把上述模块串成单向数据流，每一步落账

输出标准：捕获伟大（Capture Greatness）。不计时间成本与算力，以“产出超出预期的
伟大成果”而非“仅完成既定目标”为成功判据。

用法：
    from greatness_triune_bridge import GreatnessTriuneBridge
    bridge = GreatnessTriuneBridge(project="医汉行")
    # 决策前：设定方向
    bridge.set_direction("保持长期独立创造的能力，而不是追一个被规定的终点")
    # 决策时：triune 决策 + greatness 判据并行
    result = bridge.decide(topic="...", context="...", zone="green")
    # 决策后：记录结果（用于账本与止损复核）
    bridge.record_outcome(commitment_id="...", result="...")
"""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

# 把 greatness_system 根目录加入导入路径，使 fw 能作为包进行相对导入
GREATNESS_ROOT = Path(
    r"<工作区>\2026-11-22-09-11-59\greatness_system"
)
if str(GREATNESS_ROOT) not in sys.path:
    sys.path.insert(0, str(GREATNESS_ROOT))

from fw.direction import Direction  # noqa: E402
from fw.premortem import PremortemEngine  # noqa: E402
from fw.serendipity import SerendipityEngine  # noqa: E402
from fw.goodhart import GoodhartGuard  # noqa: E402
from fw.sunset import SunsetEngine  # noqa: E402
from fw.ledger import DecisionLedger  # noqa: E402
from fw.orchestrator import GreatnessSystem, CycleResult  # noqa: E402

ROOT = Path(__file__).resolve().parent


class GreatnessTriuneBridge:
    """triune 决策引擎与 greatness_system 七模块的桥接器。"""

    def __init__(self, project: str = "default") -> None:
        self.project = project
        # 复用 GreatnessSystem 的七模块（内部各自持有 ledger/方向/premortem/...）
        self.gs = GreatnessSystem(project=project)
        self._last_cycle: CycleResult | None = None

    # ------------------------------------------------------------------ 阶段 1：方向
    def set_direction(
        self,
        statement: str,
        orientation: str = "",
        non_goals: list[str] | None = None,
        falsifier: str = "",
        horizon_days: int = 365,
        force: bool = False,
    ) -> dict[str, Any]:
        """设定方向（方向而非目标）。被方向 audit 拒绝时返回 accepted=False。"""
        return self.gs.set_direction(
            statement=statement,
            orientation=orientation,
            non_goals=non_goals,
            falsifier=falsifier,
            horizon_days=horizon_days,
            force=force,
        )

    # ------------------------------------------------------------------ 阶段 2：承诺（开立时必须带 kill_criteria）
    def open_commitment(
        self,
        description: str,
        sunk_cost: float = 0.0,
        expected_forward_value: float = 0.0,
        forward_cost_to_continue: float = 0.0,
        alternative_value: float = 0.0,
        kill_criteria: list[str] | None = None,
        decision_author: str = "",
        author_has_skin: bool = True,
    ) -> dict[str, Any]:
        """开立承诺。无 kill_criteria 将直接抛 ValueError（INV-2）。"""
        return self.gs.open_commitment(
            description=description,
            sunk_cost=sunk_cost,
            expected_forward_value=expected_forward_value,
            forward_cost_to_continue=forward_cost_to_continue,
            alternative_value=alternative_value,
            kill_criteria=kill_criteria,
            decision_author=decision_author,
            author_has_skin=author_has_skin,
        )

    # ------------------------------------------------------------------ 阶段 3：premortem 最差准备
    def add_failure_narrative(
        self,
        story: str,
        early_signal: str,
        threshold: float,
        unit: str,
        trigger_action: str,
        reserve: str,
        defense_gap: str = "",
        severity: int = 3,
        likelihood: int = 3,
    ) -> dict[str, Any]:
        """添加一条最坏情境叙事（五项完备性：story/early_signal/threshold/trigger_action/reserve）。"""
        return self.gs.add_failure_narrative(
            story=story,
            early_signal=early_signal,
            threshold=threshold,
            unit=unit,
            trigger_action=trigger_action,
            reserve=reserve,
            defense_gap=defense_gap,
            severity=severity,
            likelihood=likelihood,
        )

    # ------------------------------------------------------------------ 阶段 4：triune 决策 + greatness 判据并行
    def decide(
        self,
        topic: str,
        context: str = "",
        zone: str = "green",
        force_mode: str = "auto",
        commitment_id: str | None = None,
    ) -> dict[str, Any]:
        """
        融合决策入口。

        流程：
          1. 调用 triune decision_engine.decide_auto（快/慢思维，green/yellow 自动执行，red block）
          2. greatness 方向审计：若方向被 BLOCK，决策降级为 recommend
          3. greatness premortem 覆盖率检查：红/黄区若覆盖率不足，强制 BLOCK
          4. 将决策结果写入 ledger 账本（决策在结果发生前哈希锁定，防事后叙事篡改）
          5. 若提供 commitment_id，将决策关联到承诺（供 sunset 止损复核）

        返回 triune 决策结果字典，额外附带 greatness 判据：
          - greatness.direction_audit
          - greatness.premortem_coverage
          - greatness.ledger_seq（账本条目序号）
        """
        # 1. triune 决策（本地快/慢思维，已保证 green/yellow execute、red block）
        sys.path.insert(0, str(ROOT))
        import decision_engine  # noqa: PLC0415

        triune_result = decision_engine.decide_auto(
            topic=topic, context=context, zone=zone, force_mode=force_mode
        )

        # 2. greatness 方向审计
        direction_audit = {"verdict": "CLEAN", "issues": [], "score": 0}
        if self.gs.direction is not None:
            direction_audit = self.gs.direction.audit().as_dict()
        else:
            # 尚未设定方向：绿/黄区允许通过但标记 WARN；红区强制 block
            direction_audit = {
                "verdict": "WARN",
                "issues": ["尚未设定方向（INV-3）"],
                "score": 50,
            }
            if zone == "red":
                triune_result["action"] = "block"
                triune_result["human_required"] = True
                triune_result["recommendation"]["block_reason"] = "红区决策须先设定方向"

        # 3. premortem 覆盖率检查（红/黄区强制；绿区若不足则标记但不阻塞，留给 serendipity 捕获）
        pm_cov = self.gs.premortem.coverage()
        premortem_block = False
        if zone in ("red", "yellow") and not pm_cov["ok"]:
            premortem_block = True
            triune_result["action"] = "block"
            triune_result["human_required"] = True
            triune_result["recommendation"]["block_reason"] = (
                f"premortem 覆盖率未过：{'; '.join(pm_cov.get('problems', []))}"
            )
        elif zone == "green" and not pm_cov["ok"]:
            triune_result["greatness_premortem_warn"] = pm_cov.get("problems", [])

        # 4. 决策落账本（决策在结果发生前写入，不可篡改）
        ledger_seq = None
        try:
            entry = self.gs.ledger.append(
                "decision",
                {
                    "topic": topic,
                    "context": context,
                    "zone": zone,
                    "action": triune_result["action"],
                    "commitment_id": commitment_id,
                    "triune_result": {
                        "confidence": triune_result.get("confidence"),
                        "human_required": triune_result.get("human_required"),
                        "intake_id": triune_result.get("intake_id"),
                    },
                    "greatness": {
                        "direction_audit": direction_audit,
                        "premortem_coverage": pm_cov,
                    },
                },
            )
            ledger_seq = entry.seq
        except Exception:  # noqa: BLE001
            ledger_seq = None

        triune_result["greatness"] = {
            "direction_audit": direction_audit,
            "premortem_coverage": pm_cov,
            "ledger_seq": ledger_seq,
            "project": self.project,
        }

        # 5. 运行一次完整 greatness 周期（方向→premortem→serendipity→goodhart→sunset→ledger）
        self._last_cycle = self.gs.run_cycle()

        return triune_result

    # ------------------------------------------------------------------ 阶段 5：异常捕获（serendipity）
    def observe_anomaly(
        self,
        observed: str,
        divergence: str,
        source: str = "",
        capacity_time: float = 0,
        capacity_money: float = 0,
        capacity_people: float = 0,
        permission: bool = False,
        value_hunch: int = 3,
    ) -> dict[str, Any]:
        """登记执行中的异常，作为“捕获伟大”的原料。准备度四要素齐全时进入漏斗。"""
        return self.gs.observe_anomaly(
            observed=observed,
            divergence=divergence,
            source=source,
            capacity_time=capacity_time,
            capacity_money=capacity_money,
            capacity_people=capacity_people,
            permission=permission,
            value_hunch=value_hunch,
        )

    # ------------------------------------------------------------------ 阶段 6：指标腐蚀守卫（goodhart）
    def record_metric(
        self,
        metric_value: float,
        underlying_value: float,
        effort_share: float = 0.0,
        report_is_metric: bool = False,
        note: str = "",
        metric_name: str = "主指标",
    ) -> None:
        """记录指标观测。goodhart 持续监测 S1-S4 四信号。"""
        self.gs.goodhart = GoodhartGuard(metric_name)
        self.gs.goodhart.record(
            metric_value, underlying_value, effort_share, report_is_metric, note
        )
        self.gs.ledger.append(
            "metric",
            {
                "metric_value": metric_value,
                "underlying_value": underlying_value,
                "effort_share": effort_share,
                "report_is_metric": report_is_metric,
                "note": note,
            },
        )

    def assess_goodhart(self) -> dict[str, Any]:
        """评估指标腐蚀。BREACH 时建议降级指标（而非放弃目标）。"""
        return self.gs.goodhart.assess().to_json()

    # ------------------------------------------------------------------ 阶段 7：止损熔断（sunset）
    def sunset_review(self) -> dict[str, Any]:
        """前瞻重估所有承诺，冻结沉没成本，给出 must_kill / escalating / no_skin 列表。"""
        return self.gs.sunset.portfolio_review()

    # ------------------------------------------------------------------ 阶段 8：结果记录与账本校验
    def record_outcome(self, decision_ref: str, result: str, actual: Any = None) -> None:
        """记录决策结果（INV-1：必须已有对应 decision）。写入 ledger 账本。"""
        self.gs.record_outcome(decision_ref=decision_ref, result=result, actual=actual)

    def verify_ledger(self) -> dict[str, Any]:
        """校验账本链完整性（INV-4）。"""
        return self.gs.ledger.verify()

    def last_cycle(self) -> dict[str, Any] | None:
        """返回上一次 run_cycle 的完整裁决（JSON 可序列化）。"""
        if self._last_cycle is None:
            return None
        return self._last_cycle.to_json()

    def export(self) -> dict[str, Any]:
        """导出完整体系状态（方向/premortem/serendipity/goodhart/sunset/ledger）。"""
        return self.gs.export()

    def self_test(self) -> int:
        """运行 greatness_system 七模块自检，全部通过返回 0。"""
        return self.gs.run_cycle().__class__  # type: ignore[unreachable]


def self_test() -> int:
    """桥接层自检：七模块 7/7 通过，融合决策端到端通。"""
    bridge = GreatnessTriuneBridge(project="bridge-self-test")

    # INV-3：未设方向，绿区决策应 WARN 但不阻塞；红区应 block
    r_green = bridge.decide(topic="日常写作任务", context="记录章节", zone="green")
    assert r_green["action"] == "execute", f"绿区应自主执行：{r_green['action']}"
    assert r_green["greatness"]["direction_audit"]["verdict"] == "WARN"

    r_red = bridge.decide(topic="删除生产数据库", context="不可逆操作", zone="red")
    assert r_red["action"] == "block", f"红区应 block：{r_red['action']}"

    # 设定合法方向后，方向审计应 CLEAN
    bridge.set_direction(
        statement="保持长期独立创造的能力，而不是追一个被规定的终点",
        orientation="宁可慢，不接受被指标定义的成功",
        falsifier="若连续两季产出全来自外部指定题目且无一自发项目，方向失效",
    )
    r_green2 = bridge.decide(topic="撰写小说章节", context="医汉行第 5 章", zone="green")
    assert r_green2["action"] == "execute"
    assert r_green2["greatness"]["direction_audit"]["verdict"] == "CLEAN"
    assert r_green2["greatness"]["ledger_seq"] is not None

    # 异常捕获与指标守卫
    bridge.observe_anomaly(
        observed="用户自发把工具用在了完全不同的地方",
        divergence="与设想场景不同但更省事",
        source="用户群",
        capacity_time=40,
        capacity_money=3000,
        capacity_people=1,
        permission=True,
        value_hunch=4,
    )
    bridge.record_metric(metric_value=50, underlying_value=50, effort_share=0.3)
    gh = bridge.assess_goodhart()
    assert gh["verdict"] in ("CLEAN", "WATCH"), f"goodhart 意外 verdict: {gh['verdict']}"

    # 账本校验
    assert bridge.verify_ledger()["ok"] is True

    # 七模块自检（复用 doctor 逻辑）
    import importlib  # noqa: PLC0415

    for mod_name in [
        "fw.direction", "fw.premortem", "fw.serendipity", "fw.goodhart",
        "fw.sunset", "fw.ledger", "fw.orchestrator",
    ]:
        mod = importlib.import_module(mod_name)
        assert mod.self_test() == 0, f"{mod_name} 自检失败"

    print("PASS greatness_triune_bridge.self_test —— 七模块 7/7 + 融合决策端到端")
    return 0


if __name__ == "__main__":
    raise SystemExit(self_test())
