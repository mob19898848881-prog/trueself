"""真我系统 × greatness_system 融合编排器（Fusion Orchestrator）。

把七模块反目标决策体系与 triune 快/慢思维决策编排成单向数据流工作流：

    方向(direction) → 承诺开立(sunset.open, 必须带 kill_criteria)
        → 最差准备(premortem, 五项完备性+覆盖率)
        → triune 决策(fast/slow, green/yellow 自动执行, red block)
        → 偶发捕获(serendipity, 异常登记+漏斗)
        → 指标腐蚀守卫(goodhart, S1-S4 四信号)
        → 前瞻重估与止损(sunset.portfolio_review)
        → 决策账本(ledger, ADD-only 哈希链, 每一步落账)

输出标准：捕获伟大（Capture Greatness）。
不计时间成本与算力，以“产出超出预期的伟大成果”而非“仅完成既定目标”为成功判据。

用法：
    python fusion_orchestrator.py --direction "..." --commitment "..." \
        --kill-criteria "月流失率连续两月>4%" --topic "撰写医汉行第5章" --zone green \
        --cycle

或者作为库调用：
    from fusion_orchestrator import FusionOrchestrator
    fo = FusionOrchestrator(project="医汉行")
    fo.set_direction(...)
    fo.open_commitment(...)
    fo.add_failure_narrative(...)
    result = fo.run(topic="...", context="...", zone="green")
    print(result.to_json())
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from greatness_triune_bridge import GreatnessTriuneBridge  # noqa: E402


@dataclass
class FusionResult:
    """一次完整融合周期的裁决结果。"""
    cycle_id: str
    ts: float
    project: str
    stage: str                    # READY / BLOCKED
    triune_decision: dict[str, Any]
    greatness_cycle: dict[str, Any] | None
    blockers: list[str] = field(default_factory=list)
    next_actions: list[str] = field(default_factory=list)
    export: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


class FusionOrchestrator:
    """融合编排器：greatness 七模块 × triune 快慢思维。"""

    def __init__(self, project: str = "default") -> None:
        self.project = project
        self.bridge = GreatnessTriuneBridge(project=project)
        self._cycle_count = 0

    # ---------------------------------------------------------------- 阶段 1：方向
    def set_direction(
        self,
        statement: str,
        orientation: str = "",
        non_goals: list[str] | None = None,
        falsifier: str = "",
        horizon_days: int = 365,
        force: bool = False,
    ) -> dict[str, Any]:
        return self.bridge.set_direction(
            statement=statement, orientation=orientation,
            non_goals=non_goals, falsifier=falsifier,
            horizon_days=horizon_days, force=force,
        )

    # ---------------------------------------------------------------- 阶段 2：承诺（开立时必须带 kill_criteria）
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
        return self.bridge.open_commitment(
            description=description, sunk_cost=sunk_cost,
            expected_forward_value=expected_forward_value,
            forward_cost_to_continue=forward_cost_to_continue,
            alternative_value=alternative_value,
            kill_criteria=kill_criteria,
            decision_author=decision_author,
            author_has_skin=author_has_skin,
        )

    # ---------------------------------------------------------------- 阶段 3：premortem 最差准备
    def add_failure_narrative(
        self,
        story: str, early_signal: str, threshold: float, unit: str,
        trigger_action: str, reserve: str,
        defense_gap: str = "", severity: int = 3, likelihood: int = 3,
    ) -> dict[str, Any]:
        return self.bridge.add_failure_narrative(
            story=story, early_signal=early_signal, threshold=threshold, unit=unit,
            trigger_action=trigger_action, reserve=reserve,
            defense_gap=defense_gap, severity=severity, likelihood=likelihood,
        )

    # ---------------------------------------------------------------- 主循环
    def run(
        self,
        topic: str,
        context: str = "",
        zone: str = "green",
        force_mode: str = "auto",
        commitment_id: str | None = None,
        record_outcome: str | None = None,
        outcome_actual: Any = None,
    ) -> FusionResult:
        """跑一次完整融合周期。

        流程：
          1. triune 决策 + greatness 方向/premortem/账本（bridge.decide）
          2. 异常捕获（若 decision 内携带 anomaly 则登记 serendipity）
          3. 指标腐蚀守卫（若携带 metric 则 record + assess）
          4. sunset 前瞻重估
          5. 账本校验
          6. 输出 FusionResult
        """
        self._cycle_count += 1
        cycle_id = f"{self.project}-c{self._cycle_count}-{int(time.time())}"
        blockers: list[str] = []
        next_actions: list[str] = []

        # 1. triune 决策 + greatness 方向/premortem/账本
        triune_decision = self.bridge.decide(
            topic=topic, context=context, zone=zone,
            force_mode=force_mode, commitment_id=commitment_id,
        )
        action = triune_decision.get("action", "execute")
        if action == "block":
            blockers.append(f"决策被拦截（zone={zone}）：{triune_decision.get('recommendation', {}).get('block_reason', '')}")

        # greatness 方向/premortem 问题
        g = triune_decision.get("greatness", {})
        da = g.get("direction_audit", {})
        if da.get("verdict") == "BLOCK":
            blockers.append("方向审计 BLOCK")
        pm = g.get("premortem_coverage", {})
        if zone in ("red", "yellow") and not pm.get("ok"):
            blockers.append(f"premortem 覆盖率未过：{'; '.join(pm.get('problems', []))}")

        # 2. 异常捕获（可选：由调用方通过 record_outcome/外部 observe_anomaly 登记）
        # 此处不自动生成异常，保持“异常是原料，由执行过程主动登记”的原则。

        # 3. 指标腐蚀守卫评估
        gh = self.bridge.assess_goodhart()
        if gh.get("verdict") == "BREACH":
            blockers.append(f"goodhart BREACH：{gh.get('prescribed_action', '')}")
        elif gh.get("verdict") == "WATCH":
            next_actions.append(f"goodhart WATCH：{gh.get('prescribed_action', '')}")

        # 4. sunset 前瞻重估
        sun = self.bridge.sunset_review()
        if sun.get("verdict") == "ACTION_REQUIRED":
            next_actions.append(f"止损复核：{sun.get('advice', '')}")
            for mk in sun.get("must_kill", []):
                blockers.append(f"sunset must_kill：{mk}")

        # 5. 账本校验
        led_v = self.bridge.verify_ledger()
        if not led_v.get("ok"):
            blockers.append("账本链断裂（INV-4）")

        # 6. greatness 完整周期裁决
        gc = self.bridge.last_cycle()
        greatness_stage = gc.get("stage") if gc else "UNKNOWN"
        if greatness_stage == "BLOCKED":
            blockers.extend(gc.get("blockers", []))
        next_actions.extend(gc.get("next_actions", []) if gc else [])

        stage = "BLOCKED" if blockers else "READY"
        if not blockers and not next_actions:
            next_actions.append("本周期无异常：按计划推进，并保持异常登记通道敞开")

        # 记录结果（若提供）
        if record_outcome is not None:
            self.bridge.record_outcome(
                decision_ref=record_outcome, result="executed", actual=outcome_actual
            )

        res = FusionResult(
            cycle_id=cycle_id, ts=time.time(), project=self.project,
            stage=stage, triune_decision=triune_decision,
            greatness_cycle=gc, blockers=blockers,
            next_actions=next_actions,
            export=self.bridge.export(),
        )
        return res

    def observe_anomaly(self, observed: str, divergence: str, source: str = "",
                        capacity_time: float = 0, capacity_money: float = 0,
                        capacity_people: float = 0, permission: bool = False,
                        value_hunch: int = 3) -> dict[str, Any]:
        """登记执行中的异常，作为“捕获伟大”的原料。"""
        return self.bridge.observe_anomaly(
            observed=observed, divergence=divergence, source=source,
            capacity_time=capacity_time, capacity_money=capacity_money,
            capacity_people=capacity_people, permission=permission,
            value_hunch=value_hunch,
        )

    def self_test(self) -> int:
        """融合编排器自检：七模块 7/7 + 端到端运行一次 READY/BLOCKED 周期。"""
        fo = FusionOrchestrator(project="fusion-self-test")

        # 未设方向 → 绿区 triune 可 execute（WARN 不阻断）；red triune block
        r = fo.run(topic="日常记录", context="无", zone="green")
        assert r.triune_decision["action"] == "execute", f"绿区应 execute：{r.triune_decision['action']}"
        da = r.triune_decision["greatness"]["direction_audit"]["verdict"]
        assert da in ("WARN", "CLEAN"), f"方向审计应 WARN/CLEAN：{da}"

        r2 = fo.run(topic="删除生产数据库", context="不可逆", zone="red")
        assert r2.triune_decision["action"] == "block", f"red 应 block：{r2.triune_decision['action']}"
        assert r2.stage == "BLOCKED", f"red 周期应 BLOCKED：{r2.stage}"

        # 设定合法方向 + 添加 premortem 叙事后，绿区周期应 READY
        fo.set_direction(
            statement="保持长期独立创造的能力，而不是追一个被规定的终点",
            orientation="宁可慢，不接受被指标定义的成功",
            falsifier="若连续两季产出全来自外部指定题目且无一自发项目，方向失效",
        )
        fo.add_failure_narrative(
            story="到下季度结算日，主渠道的签约率跌到 6% 以下，因为全程只有一个人对接客户",
            early_signal="主渠道周签约率", threshold=8.0, unit="%",
            trigger_action="停止投放该渠道，启用备用供应商",
            reserve="预留三周现金缓冲",
            defense_gap="检测层（早点发现偏差）", severity=4, likelihood=3,
        )
        fo.add_failure_narrative(
            story="关键客户在续约前三十天更换对接人，导致全部上下文丢失",
            early_signal="客户侧对接人变更次数", threshold=2.0, unit="次/季",
            trigger_action="启动双人备份机制并主动拜访",
            reserve="每客户配一名影子对接人",
            defense_gap="恢复层（能回到可运行状态）", severity=4, likelihood=2,
        )
        fo.add_failure_narrative(
            story="支付渠道在促销峰值期变更字段，订单批量落库失败",
            early_signal="字段校验失败率", threshold=0.5, unit="%",
            trigger_action="启用旧版接口回滚脚本",
            reserve="保留旧版接口三十天",
            defense_gap="预防层（挡住坏输入）", severity=5, likelihood=2,
        )
        fo.add_failure_narrative(
            story="主库磁盘写满导致服务不可用，恢复需人工介入",
            early_signal="磁盘使用率", threshold=80.0, unit="%",
            trigger_action="自动扩容并告警",
            reserve="预留五成磁盘余量",
            defense_gap="遏制层（限制损坏范围）", severity=5, likelihood=2,
        )
        r3 = fo.run(topic="撰写小说章节", context="医汉行", zone="green")
        assert r3.triune_decision["greatness"]["direction_audit"]["verdict"] == "CLEAN"
        assert r3.stage == "READY", f"合法方向+premortem+绿区应 READY：{r3.stage}"
        assert r3.triune_decision["action"] == "execute"

        # 黄区 triune 执行 + premortem 齐备 → READY
        r4 = fo.run(topic="在A/B两个部署方案中选型", context="取舍权衡", zone="yellow")
        assert r4.triune_decision["action"] == "execute", f"黄区应 execute：{r4.triune_decision['action']}"
        assert r4.stage == "READY", f"黄区 premortem 齐备应 READY：{r4.stage}"

        # 账本可导出并校验通过
        exp = fo.bridge.export()
        assert exp["ledger"]["verification"]["ok"] is True

        print("PASS fusion_orchestrator.self_test —— 融合编排器端到端通过")
        return 0


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="真我系统 × greatness_system 融合编排器（捕获伟大蓝图落地）")
    ap.add_argument("--project", default="default", help="项目名，用于账本与方向隔离")
    ap.add_argument("--direction", help="设定方向（方向而非目标）")
    ap.add_argument("--orientation", default="", help="方向导向")
    ap.add_argument("--falsifier", default="", help="方向可证伪条件")
    ap.add_argument("--commitment", help="开立承诺描述")
    ap.add_argument("--kill-criteria", action="append", default=[], help="承诺退出条件（可重复）")
    ap.add_argument("--sunk-cost", type=float, default=0.0, help="已沉没成本")
    ap.add_argument("--expected-forward-value", type=float, default=0.0, help="前瞻期望价值")
    ap.add_argument("--forward-cost-to-continue", type=float, default=0.0, help="继续成本")
    ap.add_argument("--alternative-value", type=float, default=0.0, help="替代方案价值")
    ap.add_argument("--decision-author", default="", help="决策负责人")
    ap.add_argument("--author-has-skin", action="store_true", default=True, help="负责人是否有 skin in the game")
    ap.add_argument("--story", help="premortem 失败叙事")
    ap.add_argument("--early-signal", help="早期信号")
    ap.add_argument("--threshold", type=float, default=0.0, help="阈值")
    ap.add_argument("--unit", default="", help="阈值单位")
    ap.add_argument("--trigger-action", help="触发动作")
    ap.add_argument("--reserve", help="预留资源")
    ap.add_argument("--defense-gap", default="检测层（早点发现偏差）", help="防御层（默认检测层）")
    ap.add_argument("--severity", type=int, default=3, help="严重度 1-5")
    ap.add_argument("--likelihood", type=int, default=3, help="可能性 1-5")
    ap.add_argument("--topic", required=True, help="决策议题")
    ap.add_argument("--context", default="", help="背景")
    ap.add_argument("--zone", default="green", choices=["green", "yellow", "red"], help="任务分区")
    ap.add_argument("--cycle", action="store_true", help="跑完整融合周期并输出结果")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    return ap


def main() -> int:
    ap = _build_parser()
    args = ap.parse_args()

    fo = FusionOrchestrator(project=args.project)

    if args.direction:
        fo.set_direction(
            statement=args.direction, orientation=args.orientation,
            falsifier=args.falsifier,
        )

    if args.commitment:
        fo.open_commitment(
            description=args.commitment, sunk_cost=args.sunk_cost,
            expected_forward_value=args.expected_forward_value,
            forward_cost_to_continue=args.forward_cost_to_continue,
            alternative_value=args.alternative_value,
            kill_criteria=args.kill_criteria or None,
            decision_author=args.decision_author,
            author_has_skin=args.author_has_skin,
        )

    if args.story:
        fo.add_failure_narrative(
            story=args.story, early_signal=args.early_signal or "",
            threshold=args.threshold, unit=args.unit,
            trigger_action=args.trigger_action or "", reserve=args.reserve or "",
            defense_gap=args.defense_gap, severity=args.severity, likelihood=args.likelihood,
        )

    if args.cycle:
        res = fo.run(topic=args.topic, context=args.context, zone=args.zone)
        out = res.to_json()
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            print(f"=== 融合周期裁决：{res.cycle_id} ===")
            print(f"项目：{res.project}  阶段：{res.stage}")
            print(f"triune action：{res.triune_decision['action']}  zone：{res.triune_decision['zone']}")
            print(f"方向审计：{res.triune_decision['greatness']['direction_audit']['verdict']}")
            print(f"premortem 覆盖率：{res.triune_decision['greatness']['premortem_coverage'].get('ok')}")
            print(f"账本校验：{res.triune_decision['greatness']['ledger_seq'] is not None}")
            if res.blockers:
                print("阻断项：")
                for b in res.blockers:
                    print(f"  - {b}")
            if res.next_actions:
                print("后续动作：")
                for a in res.next_actions:
                    print(f"  - {a}")
    else:
        # 不跑周期，仅打印当前体系状态
        print(json.dumps(fo.bridge.export(), ensure_ascii=False, indent=2))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
