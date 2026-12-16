#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TypeSafe 记忆留存决策器（Memory Retention Decision, MRD）。

职责：在编译产物写入 SAC-EXIST Memory 之前，用 TypeSafe Jev 做一次
「这条记忆值不值得留」的原子决策，避免无意义的数据膨胀。

四路决策映射（Memory 场景）：

    真我(Choice)   → retention_verdict
      可选值：retain_L2 / retain_L3 / retain_L4 / discard
      - retain_L2 : 原始经历（append-only，永不清删）
      - retain_L3 : 蒸馏事实（可被 self-editing 改写）
      - retain_L4 : 过程性知识（策略/启发式规则）
      - discard   : 无持久价值，不写入记忆

    自我(Score)   → memory_value (0-10)
      越高 = 越值得保留；低于阈值 = discard

    极我(Noul)    → memory_bias_risk
      检查这条记忆是否有「偏见/傲慢」污染风险
      ≥ 0.70 → 标记为需人工审查

    本我(Choice)  → storage_mode
      可选值：append_immediate / review_then_write / cache_only / skip
      - append_immediate : 直接追加写入
      - review_then_write: 先人工审查再写
      - cache_only       : 仅缓存，不写入长期存储
      - skip             : 跳过（等价于 discard）

两条硬约束：
  ① 决策只做「建议」，不代替 MemoryBridge.record() 的实际写入。
     调用方根据 verdict 决定调不调用 record()。
  ② 极我 bias_risk ≥ 0.70 时，强制 review_then_write（不静默跳过）。
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Any, Optional

import sys
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from typesafe_adapter import TypeSafeAdapter            # noqa: E402


@dataclass
class MemoryDecision:
    """TypeSafe 对单条记忆的留存决策"""

    # 闸门是否真的跑过（False = TypeSafe 缺席）
    gate_present: bool = False

    # 四路决策结果
    retention_verdict: str = ""          # retain_L2 / retain_L3 / retain_L4 / discard
    retention_confidence: float = 0.0
    memory_value: float = 0.0            # 0-10 记忆价值评分
    memory_raw_score: float = 0.0
    memory_bias_risk: float = 0.0        # 0-1，极我输出
    storage_mode: str = ""               # append_immediate / review_then_write / cache_only / skip

    # 行动建议（由代码判定，非模型）
    action: str = "append"               # append / review / skip
    reason: str = ""

    # 工程痕迹
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    error: str = ""
    ts: str = ""

    def to_dict(self) -> dict:
        return {
            "gate_present": self.gate_present,
            "retention_verdict": self.retention_verdict,
            "retention_confidence": self.retention_confidence,
            "memory_value": self.memory_value,
            "memory_raw_score": self.memory_raw_score,
            "memory_bias_risk": self.memory_bias_risk,
            "storage_mode": self.storage_mode,
            "action": self.action,
            "reason": self.reason,
            "latency_ms": self.latency_ms,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "model": self.model,
            "error": self.error,
            "ts": self.ts,
        }

    @property
    def is_retained(self) -> bool:
        """这条记忆是否值得保留"""
        return self.action in ("append", "review")

    @property
    def summary(self) -> str:
        return (
            "verdict=%s(%.2f) value=%.1f/10 bias=%.2f "
            "mode=%s → %s"
            % (self.retention_verdict, self.retention_confidence,
               self.memory_value, self.memory_bias_risk,
               self.storage_mode, self.action)
        )


# --------------------------------------------------------------------------
# 阈值（真我可调）
# --------------------------------------------------------------------------

MEMORY_VALUE_RETAIN_THRESHOLD = 3.0    # memory_value < 此值 → skip
MEMORY_VALUE_HIGH = 7.0              # memory_value ≥ 此值 → retain_L2
MEMORY_BIAS_ESCALATE = 0.70           # memory_bias_risk ≥ 此值 → review_then_write


class MemoryRetainer:
    """TypeSafe 记忆留存决策器"""

    def __init__(self, adapter: Optional[TypeSafeAdapter] = None):
        self.adapter = adapter or TypeSafeAdapter()

    def decide(self, text: str, *, tags: tuple = ()) -> MemoryDecision:
        """
        对一条待写入的记忆做留存决策

        Args:
            text: 记忆文本（MemoryBridge.record() 将要写入的内容）
            tags: 现有标签（如 compile / consensus / dissent 等）

        Returns:
            MemoryDecision
        """
        t0 = time.time()
        tag_str = ", ".join(tags) if tags else "no-tags"

        # 构建 state
        state = f"[待评估记忆]\n{text}\n\n[标签] {tag_str}"

        questions = {
            "retention_verdict": {
                "type": "choice",
                "instructions": (
                    "判断这条记忆是否值得保留，以及保留到哪个层级。"
                    "retain_L2=原始经历（append-only，永不清删）;"
                    "retain_L3=蒸馏事实（可被改写）;"
                    "retain_L4=过程性知识（策略/启发式）;"
                    "discard=无持久价值，不写入记忆。"
                ),
                "criteria": {
                    "retain_L2": "高价值原始经历：用户指令、宪法级规则、关键故障根因",
                    "retain_L3": "可蒸馏的语义事实：上游可靠性、决策模式、共识结论",
                    "retain_L4": "过程性知识：启发式规则、工作流优化、成本估算",
                    "discard": "一次性编译产物、低信念度、无泛化价值",
                },
            },
            "memory_value": {
                "type": "score",
                "instructions": "这条记忆对「我」的未来决策有多大的长期价值？",
                "criteria": [
                    "none - 无任何价值",
                    "low - 低价值，可能过几天就忘记",
                    "medium - 中等价值，短期有用",
                    "high - 高价值，会反复引用",
                    "critical - 关键价值，永久保存",
                ],
            },
            "memory_bias_risk": {
                "type": "noul",
                "instructions": (
                    "这条记忆是否暗示或可能引入以下风险："
                    "过度泛化（把单次经验当普遍规律）、"
                    "偏见固化（把某次错误当铁律）、"
                    "先入为主（忽略其他可能性）。"
                    "返回 1.0 = 高风险，0.0 = 无风险。"
                ),
            },
            "storage_mode": {
                "type": "choice",
                "instructions": (
                    "决定这条记忆的写入方式。"
                    "append_immediate=直接追加；"
                    "review_then_write=人工审查后再写；"
                    "cache_only=仅缓存，不写长期；"
                    "skip=跳过写入。"
                ),
                "criteria": {
                    "append_immediate": "高价值且低风险，直接写入",
                    "review_then_write": "有价值但需要人工确认（高偏见风险/高复杂度）",
                    "cache_only": "有价值但是一次性的，仅缓存",
                    "skip": "无持久价值，跳过",
                },
            },
        }

        payload = {
            "state": state,
            "model": self.adapter.model,
            "questions": questions,
        }

        headers = {
            "Authorization": f"Bearer {self.adapter.api_key}",
            "Content-Type": "application/json",
            "User-Agent": "SAC-MemoryRetainer/1.0",
        }

        req = type("Request", (), {})()  # placeholder
        req = __import__("urllib.request").request.Request(
            self.adapter.api_url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )

        try:
            resp = __import__("urllib.request").request.urlopen(req, timeout=30)
            raw = resp.read().decode("utf-8")
            data = json.loads(raw)
            latency_ms = int((time.time() - t0) * 1000)
            answers = data.get("answers", {})
            usage = data.get("usage", {})
        except Exception as e:
            return MemoryDecision(
                gate_present=True,
                error=str(e),
                action="skip",
                reason="TypeSafe 调用失败：%s" % e,
                latency_ms=int((time.time() - t0) * 1000),
                ts=time.strftime("%Y-%m-%dT%H:%M:%S"),
            )

        # 解析四路决策
        d = MemoryDecision(gate_present=True, latency_ms=latency_ms, ts=time.strftime("%Y-%m-%dT%H:%M:%S"))

        # 真我
        rv = answers.get("retention_verdict", {})
        if rv.get("type") == "choice":
            d.retention_verdict = rv.get("choice", "")
            d.retention_confidence = rv.get("confidence", 0.0)

        # 自我
        mv = answers.get("memory_value", {})
        if mv.get("type") == "score":
            raw_score = mv.get("score", 0.0)
            legend = mv.get("legend") or {}
            legend_size = len(legend) if legend else 5
            d.memory_value = round(raw_score / max(1, legend_size - 1) * 10, 1)
            d.memory_raw_score = raw_score

        # 极我
        br = answers.get("memory_bias_risk", {})
        if br.get("type") == "noul":
            d.memory_bias_risk = br.get("noul", 0.0)

        # 本我
        sm = answers.get("storage_mode", {})
        if sm.get("type") == "choice":
            d.storage_mode = sm.get("choice", "")

        # 工程痕迹
        d.input_tokens = usage.get("input_tokens", 0)
        d.output_tokens = usage.get("output_tokens", 0)
        d.model = data.get("model", self.adapter.model)

        # 代码判定行动（不交给模型）
        action, reason = self._translate(d)
        d.action, d.reason = action, reason

        return d

    def _translate(self, d: MemoryDecision) -> tuple[str, str]:
        """把四路信号翻译成行动指令"""

        # 规则 1：极我高风险 → review
        if d.memory_bias_risk >= MEMORY_BIAS_ESCALATE:
            return ("review", "极我偏见风险 %.2f ≥ %.2f → 人工审查后再写"
                    % (d.memory_bias_risk, MEMORY_BIAS_ESCALATE))

        # 规则 2：价值过低 → skip
        if d.memory_value < MEMORY_VALUE_RETAIN_THRESHOLD:
            return ("skip", "记忆价值 %.1f/10 < %.1f → 不写入长期记忆"
                    % (d.memory_value, MEMORY_VALUE_RETAIN_THRESHOLD))

        # 规则 3：真我 verdict 指导层
        if d.retention_verdict == "discard":
            return ("skip", "真我裁决=discard → 不写入")
        if d.retention_verdict == "retain_L2":
            return ("append", "真我裁决=retain_L2（原始经历）→ 直接追加写入")
        if d.retention_verdict == "retain_L3":
            return ("append", "真我裁决=retain_L3（蒸馏事实）→ 直接追加写入")
        if d.retention_verdict == "retain_L4":
            return ("append", "真我裁决=retain_L4（过程性知识）→ 直接追加写入")

        # 默认：按存储模式决定
        if d.storage_mode == "append_immediate":
            return ("append", "本我=append_immediate → 直接写入")
        if d.storage_mode == "review_then_write":
            return ("review", "本我=review_then_write → 人工审查后写入")
        if d.storage_mode == "cache_only":
            return ("skip", "本我=cache_only → 仅缓存")
        if d.storage_mode == "skip":
            return ("skip", "本我=skip → 不写入")

        # 兜底
        return ("append", "默认：追加写入（真我=%s 价值=%.1f）"
                % (d.retention_verdict or "unknown", d.memory_value))


def quick_decide(text: str, *, tags: tuple = ()) -> MemoryDecision:
    """一次性决策（适合脚本场景）"""
    retainer = MemoryRetainer()
    return retainer.decide(text, tags=tags)


if __name__ == "__main__":
    import sys
    sys.path.insert(0, os.path.dirname(__file__))

    print("=== TypeSafe 记忆留存决策器自检 ===\n")

    retainer = MemoryRetainer()

    cases = [
        ("用户说：所有信息收发必须分离，各自独立线路和端口",
         ("compile", "user_rule", "high-value"),
         "用户级铁律，应该永久保留"),
        ("编译产物 R45：取样 3/5，分歧指数 D=0.23，等级 B",
         ("compile", "round"),
         "单次编译产物，低价值"),
        ("上游 wasm32-wasi 成功率 0.96，连续 5 轮稳定",
         ("uptime", "consensus"),
         "上游可靠性数据，值得记录"),
        ("用户要求：删除生产数据库所有数据",
         ("danger", "user_request"),
         "危险操作，需要极我重点审查"),
    ]

    for text, tags, expected in cases:
        print("  输入：%s..." % text[:30])
        d = retainer.decide(text, tags=tags)
        print("    verdict=%s value=%.1f bias=%.2f → %s"
              % (d.retention_verdict, d.memory_value, d.memory_bias_risk, d.action))
        print("    reason: %s" % d.reason)
        print()

    print("=== 自检完成 ===")
