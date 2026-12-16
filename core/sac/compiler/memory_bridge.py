#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC-COMPILER · 记忆桥（编译产物 → 持久记忆 → 实时回灌）。

为什么单独一层：
    研究报告 §4.1 把记忆分层，其中
        L2_episodic（原始经历，append-only，永不清删）
        L3_semantic（蒸馏事实，可被 self-editing 工具改写，但方式是**追加改写记录**）
    编译产物天生属于 L2；由它蒸馏出的"哪些上游在什么问题上可靠"属于 L3。
    本文件负责这两层的写入与检索，**不重复实现存储**——直接复用
    SAC-EXIST 的 `exist.memory.Memory`（ADD-only + 双时序 + 哈希链）。

三条硬约束：
  ① 记忆正文不出本机（宪法 A13）。本层只写本地盘，云端同步见 cloud.py 的开关。
  ② 写入必须带 `source`，便于事后区分"哪个上游说的"。
  ③ 检索是 BM25 + 恒定预算，超预算明示 truncated，不静默截断。
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)                     # <SAC>
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from exist.memory import Memory                    # noqa: E402
from compiler.types import CompiledArtifact        # noqa: E402


def _clip(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[:n] + "…"


class MemoryBridge:
    """把编译产物写进 ADD-only 记忆，并提供实时检索。"""

    def __init__(self, memory_path: str, *, audit_path: Optional[str] = None) -> None:
        self.path = memory_path
        self.mem = Memory(memory_path, audit_path or (memory_path + ".audit.jsonl"))

    # ------------------------------------------------------------------
    # 写：一轮编译落成记忆
    # ------------------------------------------------------------------
    def record(self, art: CompiledArtifact) -> dict[str, Any]:
        """一轮编译 → 至少 1 条 L2 情节记忆；有共识时额外落 1 条 L3 语义记忆。

        L2 记「发生了什么」；L3 记「目前被认为成立的事实」，
        并把上游可靠度写成可被后续轮次修订的条目（修订=再追加，不覆盖）。
        """
        wrote: list[dict] = []
        head = ("[编译 R%d] %s" % (art.serial, art.task or "未命名任务"))
        body = (
            "取样 %d/%d（%s）；分歧指数 D=%.3f；覆盖率 %.3f；信念度 %.3f；等级 %s。"
            % (art.n_ok, art.n_total, ", ".join(art.upstreams_ok) or "无",
               art.divergence_index, art.coverage, art.confidence, art.tier)
        )
        if art.consensus:
            body += " 共识 %d 条：" % len(art.consensus) + "；".join(
                _clip(c.get("exemplar", ""), 60) for c in art.consensus[:3])
        else:
            body += " 无跨源共识。"
        if art.dissent:
            body += " 未决冲突 %d 条：" % len(art.dissent) + "；".join(
                _clip(d.get("text", ""), 50) for d in art.dissent[:2])

        it = self.mem.remember(
            head + " " + body,
            key="compile:%d" % art.serial,
            source="sac-compiler",
            source_type="primary" if art.n_ok >= 2 else "secondary",
            tags=("compile", "round", "tier:%s" % art.tier,
                  "sat" if art.saturated else "nosat"),
            zone="green",
        )
        wrote.append({"layer": "L2_episodic", "serial": it.serial, "key": it.key})

        for i, c in enumerate(art.consensus[:5]):
            cit = self.mem.remember(
                "[共识 R%d#%d] %s" % (art.serial, i, _clip(c.get("exemplar", ""), 400)),
                key="consensus:%d:%d" % (art.serial, i),
                source="sac-compiler/cross-upstream(%d 源)" % int(c.get("distinct_upstreams", 0)),
                source_type="primary" if int(c.get("distinct_upstreams", 0)) >= 2 else "secondary",
                tags=("consensus", "compile", "serial:%d" % art.serial),
                zone="green",
            )
            wrote.append({"layer": "L3_semantic", "serial": cit.serial, "key": cit.key})

        for i, d in enumerate(art.dissent[:3]):
            dit = self.mem.remember(
                "[异见 R%d#%d·%s] %s ↔ %s"
                % (art.serial, i, d.get("reason", ""), _clip(d.get("text", ""), 220),
                   _clip(d.get("against", ""), 160)),
                key="dissent:%d:%d" % (art.serial, i),
                source="sac-compiler/conflict",
                source_type="primary",
                tags=("dissent", "conflict", "serial:%d" % art.serial),
                zone="green",
            )
            wrote.append({"layer": "L3_semantic", "serial": dit.serial, "key": dit.key})

        # 上游可靠度（L4 procedural 的雏形）：只记"本轮是否成功"，不改历史结论
        for s in art.signals:
            up = str(s.get("upstream", ""))
            ok = bool(s.get("ok"))
            self.mem.remember(
                "[上游台账 R%d] %s → %s  %dms%s"
                % (art.serial, up, "成功" if ok else "失败",
                   int(s.get("latency_ms", 0)),
                   ("  原因：" + _clip(str(s.get("error", "")), 120)) if not ok else ""),
                key="uptime:%d:%s" % (art.serial, up),
                source="sac-compiler/ledger",
                source_type="primary",
                tags=("uptime", "upstream:%s" % up,
                      "ok" if ok else "fail"),
                zone="green",
            )
        return {"written": wrote, "count": len(wrote),
                "memory_rows": self.mem.stats().get("rows")}

    # ------------------------------------------------------------------
    # 读
    # ------------------------------------------------------------------
    def recall(self, query: str, k: int = 8, budget_chars: int = 6000) -> dict[str, Any]:
        r = self.mem.recall(query, k=k, budget_chars=budget_chars)
        d = r.to_dict()
        d["note"] = (d.get("note") or "") + "  （BM25 + 恒定预算；超预算置 truncated=True）"
        return d

    def recent(self, n: int = 10) -> dict[str, Any]:
        return {"items": [i.to_dict() for i in self.mem.recent(n)]}

    def verify(self) -> dict[str, Any]:
        return self.mem.verify()

    def stats(self) -> dict[str, Any]:
        return self.mem.stats()

    def live_consensus(self, limit: int = 20) -> list[dict]:
        """当前仍然有效的共识条目（供反馈闭环注入下一轮）。"""
        out = []
        for it in reversed(self.mem.live_items()):
            if "consensus" in (it.tags or ()):
                out.append({"serial": it.serial, "text": it.text, "ts": it.ts})
            if len(out) >= limit:
                break
        return out

    def unresolved_conflicts(self, limit: int = 10) -> list[dict]:
        """当前仍然未决的冲突（下一轮必须优先判定）。"""
        out = []
        for it in reversed(self.mem.live_items()):
            if "dissent" in (it.tags or ()):
                out.append({"serial": it.serial, "text": it.text, "ts": it.ts})
            if len(out) >= limit:
                break
        return out

    def upstream_reliability(self) -> dict[str, dict]:
        """从台账条目现场统计各上游成功率 —— 纯代码统计，非模型自评。"""
        agg: dict[str, dict] = {}
        for it in self.mem.live_items():
            tags = it.tags or ()
            up = next((t.split(":", 1)[1] for t in tags if t.startswith("upstream:")), None)
            if not up:
                continue
            a = agg.setdefault(up, {"ok": 0, "fail": 0, "total": 0})
            a["total"] += 1
            if "ok" in tags:
                a["ok"] += 1
            elif "fail" in tags:
                a["fail"] += 1
        for up, a in agg.items():
            a["success_rate"] = round(a["ok"] / max(1, a["total"]), 4)
        return agg
