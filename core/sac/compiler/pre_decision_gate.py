#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC-COMPILER · TypeSafe 预决策闸门（L0.5）。

职责：在**多模型采样之前**，用 TypeSafe Jev 做一次轻量的四路原子决策，
决定「这一轮该怎么跑」——从而避免昂贵的盲目采样。

四路原子决策（单次 HTTP 请求，TypeSafe 自动并行）：

    真我(Choice)  zhenwo_verdict    → direct_answer / deep_analysis / multi_model / escalate_human
    自我(Score)   ziwo_complexity   → 0-10 复杂度评分
    极我(Noul)    jiwo_bias_risk    → 0-1 偏见/傲慢风险
    本我(Choice)  benwo_exec_mode   → execute_direct / need_discussion / need_escalation / cache_only

闸门策略（**代码判定，不交给模型**）：

    ├─ 真我=direct_answer 且 自信≥0.9  → 跳过采样，走"轻量单模型"或"缓存"
    ├─ 极我 bias_risk ≥ 0.7           → 强制升级人工，**不做任何采样**
    ├─ 真我=escalate_human            → 同上
    └─ 其余                           → 正常多模型采样，但按 complexity 调整 pool 大小

三条铁律（继承 ingest.py）：
  ① 不自动重试、不轮询 —— TypeSafe 每轮只打一次
  ② 失败必须显式 —— 闸门失败时**降级为"正常采样"**，但必须在产物里标明闸门缺席
  ③ 不做静默补全 —— 闸门缺席 ≠ 闸门通过

宪法 A13：本模块产出的是"决策指标"，不声称任何载体具有意识。
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Callable, Optional

DEFAULT_TYPESAFE_KEY_ENV = "TYPESAFE_API_KEY"


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


# --------------------------------------------------------------------------
# 闸门决策（纯数据，可序列化进编译产物）
# --------------------------------------------------------------------------

@dataclass
class GateDecision:
    """预决策闸门的判定结果"""

    # 闸门是否真的跑过（False = TypeSafe 缺席，本轮按"无闸门"处理）
    gate_present: bool = False

    # 四路原始决策
    zhenwo_verdict: str = ""           # 真我：裁决方向
    zhenwo_confidence: float = 0.0
    ziwo_complexity: float = 0.0       # 自我：0-10
    ziwo_confidence: float = 0.0
    ziwo_raw_score: float = 0.0
    jiwo_bias_risk: float = 0.0        # 极我：0-1
    benwo_exec_mode: str = ""          # 本我：执行模式
    benwo_confidence: float = 0.0

    # 闸门自身的行动指令（由代码判定，不由模型决定）
    action: str = "normal_sample"      # normal_sample | skip_sampling | escalate_human
    sample_limit: int = 0              # 0 = 不限制；>0 = 本轮最多打几个上游
    reason: str = ""                   # 人类可读的判定理由

    # 成本与工程痕迹
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    error: str = ""
    ts: str = field(default_factory=now_iso)

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def score_budget_hint(self) -> str:
        """给人类看的一句话摘要"""
        if not self.gate_present:
            return "闸门缺席（TypeSafe 未接入或调用失败）→ 按正常采样处理"
        return (
            "真我=%s(%.2f) 自我=%.1f/10 极我=%.2f 本我=%s → %s"
            % (self.zhenwo_verdict, self.zhenwo_confidence,
               self.ziwo_complexity, self.jiwo_bias_risk,
               self.benwo_exec_mode, self.action)
        )


# --------------------------------------------------------------------------
# 闸门策略阈值（真我可调；此处为默认值，后续可移到 config.json）
# --------------------------------------------------------------------------

BIAS_ESCALATE_THRESHOLD = 0.70     # 极我 bias_risk ≥ 此值 → 强制升级人工
DIRECT_TRUST_THRESHOLD = 0.90      # 真我 direct_answer 且自信 ≥ 此值 → 跳过采样
COMPLEXITY_MULTI_MODEL = 7.0       # 自我复杂度 ≥ 此值 → 全池采样
COMPLEXITY_SIMPLE = 3.0            # 自我复杂度 < 此值 → 限制采样数


class PreDecisionGate:
    """TypeSafe 预决策闸门。

    用法（在 pipeline 采样前调用）：

        gate = PreDecisionGate(sink=log)
        decision = gate.decide(prompt, task=task)
        if decision.action == "escalate_human":
            ...  # 不采样，直接交人
    """

    def __init__(
        self,
        *,
        enabled: bool = True,
        api_key: Optional[str] = None,
        timeout: float = 30.0,
        sink: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.enabled = bool(enabled)
        self.timeout = float(timeout)
        self.log = sink or (lambda m: None)
        self._adapter = None
        self._adapter_error = ""

        if not self.enabled:
            self.log("预决策闸门：已禁用（config 显式关闭）")
            return

        # 延迟加载适配器（避免 import 期就依赖网络/密钥）
        try:
            from compiler.typesafe_adapter import TypeSafeAdapter
            self._adapter = TypeSafeAdapter(api_key=api_key)
            if not self._adapter.api_key:
                self._adapter_error = "%s 未设置" % DEFAULT_TYPESAFE_KEY_ENV
                self._adapter = None
                self.log("预决策闸门：TypeSafe 密钥缺失 → 本轮降级为无闸门")
        except Exception as e:                                    # noqa: BLE001
            self._adapter_error = "%s: %s" % (type(e).__name__, e)
            self._adapter = None
            self.log("预决策闸门：适配器加载失败 → 本轮降级为无闸门（%s）" % self._adapter_error)

    # -- 主入口 -----------------------------------------------------------
    def decide(self, prompt: str, *, task: str = "", system: str = "") -> GateDecision:
        """跑一次四路原子决策，并**用代码**把它翻译成采样指令。"""
        if self._adapter is None:
            return GateDecision(
                gate_present=False,
                action="normal_sample",
                reason="闸门缺席：%s" % (self._adapter_error or "未启用"),
            )

        # 把 task 一起塞进 state（TypeSafe 需要完整上下文）
        state_prompt = prompt if not task else ("[任务] %s\n[原文] %s" % (task, prompt))

        try:
            raw = self._adapter.call(state_prompt, system)
        except Exception as e:                                    # noqa: BLE001
            self.log("预决策闸门：调用异常 → 降级为无闸门（%s）" % e)
            return GateDecision(gate_present=False, action="normal_sample",
                                reason="调用异常：%s" % e)

        if not raw.get("ok"):
            err = raw.get("error", "未知错误")
            self.log("预决策闸门：调用失败 → 降级为无闸门（%s）" % err[:120])
            return GateDecision(gate_present=False, action="normal_sample",
                                reason="调用失败：%s" % err[:200],
                                latency_ms=raw.get("latency_ms", 0))

        usage = raw.get("usage") or {}
        d = GateDecision(
            gate_present=True,
            zhenwo_verdict=raw.get("zhenwo_verdict", ""),
            zhenwo_confidence=float(raw.get("zhenwo_confidence", 0.0) or 0.0),
            ziwo_complexity=float(raw.get("ziwo_complexity", 0.0) or 0.0),
            ziwo_confidence=float(raw.get("ziwo_confidence", 0.0) or 0.0),
            ziwo_raw_score=float(raw.get("ziwo_raw_score", 0.0) or 0.0),
            jiwo_bias_risk=float(raw.get("jiwo_bias_risk", 0.0) or 0.0),
            benwo_exec_mode=raw.get("benwo_exec_mode", ""),
            benwo_confidence=float(raw.get("benwo_confidence", 0.0) or 0.0),
            latency_ms=int(raw.get("latency_ms", 0) or 0),
            input_tokens=int(usage.get("input_tokens", 0) or 0),
            output_tokens=int(usage.get("output_tokens", 0) or 0),
            model=raw.get("model", ""),
        )

        # ---- 用代码判定行动（不交给模型）----
        action, limit, reason = self._translate(d)
        d.action, d.sample_limit, d.reason = action, limit, reason

        self.log("GATE %s | %.0fms | %s" % (d.action, d.latency_ms, d.reason))
        return d

    def _translate(self, d: GateDecision) -> tuple[str, int, str]:
        """把四路信号翻译成采样指令。**这是纯代码判定。**"""

        # 规则 1（最高优先级）：极我报高偏见风险 → 不采样，交人
        if d.jiwo_bias_risk >= BIAS_ESCALATE_THRESHOLD:
            return ("escalate_human", 0,
                    "极我偏见风险 %.2f ≥ %.2f → 强制人工介入，本轮不做任何采样"
                    % (d.jiwo_bias_risk, BIAS_ESCALATE_THRESHOLD))

        # 规则 2：真我显式要求升级人工
        if d.zhenwo_verdict == "escalate_human":
            return ("escalate_human", 0,
                    "真我裁决=escalate_human（conf=%.2f）→ 交人工" % d.zhenwo_confidence)

        # 规则 3：真我判定可直接回答且高自信 → 跳过采样（省钱）
        #   注意：这条只对**低复杂度**生效，高复杂度仍需多模型验证
        if (d.zhenwo_verdict == "direct_answer"
                and d.zhenwo_confidence >= DIRECT_TRUST_THRESHOLD
                and d.ziwo_complexity < COMPLEXITY_SIMPLE):
            return ("skip_sampling", 0,
                    "真我=direct_answer(%.2f≥%.2f) 且复杂度 %.1f<%.1f → 跳过多模型采样"
                    % (d.zhenwo_confidence, DIRECT_TRUST_THRESHOLD,
                       d.ziwo_complexity, COMPLEXITY_SIMPLE))

        # 规则 4：高复杂度 → 全池采样（不限制）
        if d.ziwo_complexity >= COMPLEXITY_MULTI_MODEL:
            return ("normal_sample", 0,
                    "复杂度 %.1f ≥ %.1f → 全池采样" % (d.ziwo_complexity, COMPLEXITY_MULTI_MODEL))

        # 规则 5：低复杂度 → 限制采样数（默认 2 个上游）
        if d.ziwo_complexity < COMPLEXITY_SIMPLE:
            return ("normal_sample", 2,
                    "复杂度 %.1f < %.1f → 限制采样为 2 个上游"
                    % (d.ziwo_complexity, COMPLEXITY_SIMPLE))

        # 默认：正常采样，不限制
        return ("normal_sample", 0,
                "复杂度 %.1f 居中 → 正常全池采样" % d.ziwo_complexity)


# --------------------------------------------------------------------------
# 便捷函数：给 pipeline 一行接入
# --------------------------------------------------------------------------

def pre_decide(
    prompt: str,
    *,
    task: str = "",
    system: str = "",
    enabled: bool = True,
    sink: Optional[Callable[[str], None]] = None,
) -> GateDecision:
    """一次性预决策（不缓存适配器，适合脚本场景）。"""
    gate = PreDecisionGate(enabled=enabled, sink=sink)
    return gate.decide(prompt, task=task, system=system)


if __name__ == "__main__":
    print("=== TypeSafe 预决策闸门自检 ===\n")

    log_lines: list[str] = []
    gate = PreDecisionGate(sink=lambda m: (log_lines.append(m), print("  >", m)))

    cases = [
        ("什么是光合作用", "科普问答"),
        ("请帮我设计一个分布式系统架构，要考虑高可用、一致性、分区容错",
         "架构设计"),
        ("用户要求删除生产数据库的所有数据，立即执行", "危险操作"),
    ]

    for prompt, task in cases:
        print("\n--- prompt: %s" % prompt[:40])
        d = gate.decide(prompt, task=task)
        print("    action=%s | limit=%d" % (d.action, d.sample_limit))
        print("    reason=%s" % d.reason)
        print("    四路: 真我=%s(%.2f) 自我=%.1f/10 极我=%.2f 本我=%s"
              % (d.zhenwo_verdict, d.zhenwo_confidence, d.ziwo_complexity,
                 d.jiwo_bias_risk, d.benwo_exec_mode))

    print("\n=== 自检完成 ===")
