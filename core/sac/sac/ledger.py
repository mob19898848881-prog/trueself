#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC · 审计台账与预测误差闭环。

为什么必须有这一层
──────────────────
单模型客户端的输出是一团自述：是谁出的方案？哪套接入？哪轮调用？降级过吗？
界面不告诉你，日志里也没有 ⇒ **事后追责不可能**。
本模块把每一次协商的关键事实落盘，只追加、不覆盖、不删除。

闭环五环（对应体系 v2.0）
────────────────────────
  1 预测 Predict   自我产出**可证伪预期**（期限 + 可观测指标）
  2 动作 Act       本我执行
  3 观测 Observe   实际结果（与预期同量纲）
  4 比对 Compare   极我算预测误差
  5 更新 Update    真我重标定 ⇒ 权重注入下一轮

若第 1 环没产出可证伪预期，闭环在此断开 —— 系统会**显式写出来**，
而不是悄悄跳过。不可证伪的表述（"效果会更好"）视为不合格。

⚠️ 诚实说明：本模块的 `compare()` 是**机械比对**（词汇重叠 + 否定翻转检测），
   不是语义判定。生产环境应把这一步换成极我通道上的模型判定
   （那时它就是真正的"预测误差信号"）。机械版的意义是：
   零依赖、可回归测试、在没有 API key 时也能把闭环跑通。
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field, asdict

from .orthogonality import jaccard, normalize, shingles

__all__ = ["Ledger", "compare", "Verdict"]

_NEG = re.compile(r"(没有|并未|未能|失败|不对|错误|偏差|未达|不如|低于预期|反转|相反)")
_POS = re.compile(r"(达成|达到|符合|一致|命中|成功|验证通过|偏差.{0,4}以内)")
_NUM = re.compile(r"(-?\d+(?:\.\d+)?)\s*(%|个百分点|倍|ms|毫秒|秒|天|小时|个|条)?")


@dataclass
class Verdict:
    kind: str          # hit / partial / miss / reverse / unknown
    score: float       # 0~1 与预期的吻合度
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.kind in ("hit", "partial")


def compare(expected: str, actual: str) -> Verdict:
    """机械比对预期与实际。返回预测误差的粗分级。

    · 先做**数字对齐**：预期里出现的具体数值若在实际里出现 ⇒ 强命中信号
    · 再做词汇重叠（Jaccard）
    · 最后看否定翻转：实际里出现否定词而预期里没有 ⇒ 可能是反转
    """
    e, a = normalize(expected), normalize(actual)
    if not e or not a:
        return Verdict("unknown", 0.0, "预期或实际为空，无法比对")

    en, an = set(_NUM.findall(e)), set(_NUM.findall(a))
    sim = jaccard(shingles(e), shingles(a))

    score = sim
    if en and an:
        inter = len(en & an) / max(len(en), 1)
        score = 0.5 * sim + 0.5 * inter          # 数字对齐权重过半

    neg_a = bool(_NEG.search(actual))
    neg_e = bool(_NEG.search(expected))
    pos_a = bool(_POS.search(actual))

    if neg_a and not neg_e and score < 0.5:
        return Verdict("reverse", round(score, 4),
                       "实际出现否定表述且预期未含 ⇒ 判定为**反转**（预警应验）")
    if neg_a and not neg_e:
        return Verdict("miss", round(score, 4), "实际含否定表述 ⇒ 偏离")
    if pos_a and score >= 0.6:
        return Verdict("hit", round(score, 4), "实际含肯定表述且吻合度高 ⇒ 命中")
    if score >= 0.45:
        return Verdict("partial", round(score, 4), "部分吻合")
    if score >= 0.15:
        return Verdict("miss", round(score, 4), "吻合度低 ⇒ 偏离")
    return Verdict("unknown", round(score, 4), "信号不足，无法判定（宁可悬置，不要硬判）")


@dataclass
class Entry:
    id: str
    at: str
    event: str
    task: str = ""
    zone: str = ""
    E: float = 0.0
    mode: str = ""
    degraded: list[str] = field(default_factory=list)
    expectation: str = ""
    actual: str = ""
    verdict: str = ""
    score: float = 0.0
    roles: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)


class Ledger:
    """只追加的 jsonl 台账。**永不覆盖，永不删除。**"""

    def __init__(self, path: str):
        self.path = path
        d = os.path.dirname(os.path.abspath(path))
        if d:
            os.makedirs(d, exist_ok=True)

    def _write(self, rec: dict):
        rec.setdefault("at", time.strftime("%Y-%m-%dT%H:%M:%S"))
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # ── 1 预测：登记一次决策 ────────────────────────────────────────────
    def register(self, id: str, task: str, zone: str, E: float = 0.0,
                 expectation: str = "", roles: list[str] | None = None,
                 degraded: list[str] | None = None, **extra) -> Entry:
        e = Entry(id=id, at="", event="predict", task=task[:300], zone=zone,
                  E=round(E, 4), expectation=expectation,
                  roles=list(roles or []), degraded=list(degraded or []),
                  extra=extra)
        self._write({**asdict(e)})
        return e

    # ── 3-4 观测与比对 ──────────────────────────────────────────────────
    def settle(self, id: str, actual: str) -> dict:
        """回填实际结果，机械算预测误差。找不到 id 就明说，不静默失败。"""
        rows = self.read()
        target = None
        for r in rows:
            if r.get("id") == id and r.get("event") == "predict":
                target = r
        if target is None:
            return {"ok": False, "error": f"NO_SUCH_ID: {id} 未在台账中登记"}

        exp = target.get("expectation", "")
        if not exp:
            v = Verdict("unknown", 0.0, "该决策**未登记可证伪预期** ⇒ 闭环在此断开")
        else:
            v = compare(exp, actual)

        self._write({"id": id, "event": "settle", "actual": actual[:500],
                     "verdict": v.kind, "score": v.score, "note": v.note})
        return {"ok": True, "id": id, "verdict": v.kind, "score": v.score,
                "note": v.note, "expectation": exp, "actual": actual}

    # ── 5 更新：精确性重标定 ────────────────────────────────────────────
    def calibration(self) -> dict:
        """算各相位的历史可信度，输出下一轮要用的权重。

        权重公式（刻意简单、可解释）：
            w = 0.5 + hit_rate          ∈ [0.5, 1.5]
          · 命中率 = (hit + 0.5×partial) / 已回填样本数
          · 无样本 ⇒ w = 1.0（不奖不罚，不许凭空加权）
        """
        rows = self.read()
        preds = {r["id"]: r for r in rows if r.get("event") == "predict"}
        settles = [r for r in rows if r.get("event") == "settle"]

        stats: dict[str, dict] = {}
        for s in settles:
            p = preds.get(s.get("id"), {})
            for role in p.get("roles", []) or []:
                st = stats.setdefault(role, {"n": 0, "hit": 0, "partial": 0,
                                             "miss": 0, "reverse": 0, "unknown": 0})
                st["n"] += 1
                k = s.get("verdict", "unknown")
                st[k] = st.get(k, 0) + 1

        weights: dict[str, float] = {}
        for role, st in stats.items():
            if st["n"] == 0:
                weights[role] = 1.0
                continue
            hit_rate = (st["hit"] + 0.5 * st["partial"]) / st["n"]
            weights[role] = round(0.5 + hit_rate, 4)

        total = len(preds)
        return {
            "predictions": total,
            "settled": len(settles),
            "open": total - len({s.get("id") for s in settles}),
            "weights": weights,
            "detail": stats,
            "note": ("无回填样本 ⇒ 权重一律 1.0（不奖不罚）。"
                     if not weights else "权重已按历史命中率重标定。"),
        }

    def pending(self) -> list[dict]:
        rows = self.read()
        settled = {r.get("id") for r in rows if r.get("event") == "settle"}
        return [{"id": r["id"], "task": r.get("task", "")[:80],
                 "zone": r.get("zone", ""), "expectation": r.get("expectation", "")}
                for r in rows
                if r.get("event") == "predict" and r.get("id") not in settled]

    def read(self) -> list[dict]:
        if not os.path.exists(self.path):
            return []
        out = []
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue          # 坏行跳过，但文件本身不动（只追加原则）
        return out
