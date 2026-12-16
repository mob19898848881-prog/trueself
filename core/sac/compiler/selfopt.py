#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC-COMPILER · 自我优化层（提案式 + verifier 闸门 + 可回滚）。

把用户诉求「实时的意识体自我程序自动化优化和升级迭代的能力」落成**工程事实**，
而不是营销话术。做法严格按研究报告的硬约束：

  §1 P5 / §5.1  无外部 verifier 的自我改进收益 ≈ 0 → **verifier 是唯一放行者**
  §5.6          ADAS / Gödel / DGM 无独立复现，AI4AI-Bench 最强系统也只走完 <1/5 路程
                → **自改代码不作为主路径**；本层只允许改**自己的配置参数**，
                   改代码只产出 diff 供人工评审，永不自动落地
  §11 RM-4      先有 verifier，再谈 self-improve
  §7.1          checkpoint ≠ durable execution → 每次应用前原子写 + 备份 + 回滚路径

三层闸门：
    ① 提案层   —— 由**统计量**触发的确定性规则（不是模型"反思"）
    ② 沙箱层   —— 用历史真实信号**重放**，比较关键指标是否退化
    ③ 确认层   —— dry_run 默认开；`--apply` 才落盘，且落盘前再跑一次 verifier

被改的只有 `compiler/config.json` 里的**四个旋钮**（都在 kernel/compile 中可解释），
每一次改动都带 rollback 字段与理由，append 到 `data/compiler_selfopt.jsonl`。
"""
from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any, Optional

from compiler.compile_ import DEFAULTS, Compiler
from compiler.store import ArtifactStore, atomic_write_json
from compiler.types import CompiledArtifact, PatchProposal, Signal
from compiler.verifier import Verifier

# 允许被自动调整的旋钮（白名单 —— 白名单之外一律拒绝）
TUNABLE: dict[str, tuple[float, float]] = {
    "min_support": (2, 3),
    "cluster_sim": (0.45, 0.82),
    "claim_max": (8, 40),
    "claim_min_chars": (8, 24),
}

SELFOPT_LEDGER = "compiler_selfopt.jsonl"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def _clamp(key: str, val: float) -> float:
    lo, hi = TUNABLE[key]
    v = max(lo, min(hi, float(val)))
    return int(round(v)) if float(lo).is_integer() and float(hi).is_integer() else round(v, 3)


class SelfOptimizer:
    """提案 → 沙箱重放 → verifier → (人工) 应用。"""

    def __init__(self, root: str, cfg: dict, *, store: Optional[ArtifactStore] = None,
                 config_path: str = "") -> None:
        self.root = root
        self.cfg = cfg or {}
        self.compiler_cfg = dict(DEFAULTS)
        self.compiler_cfg.update(self.cfg.get("compiler") or {})
        self.config_path = config_path or os.path.join(root, "compiler", "config.json")
        self.store = store or ArtifactStore(
            os.path.join(root, "data", "compiler_artifacts.jsonl"))
        self.ledger_path = os.path.join(root, "data", SELFOPT_LEDGER)

    # ------------------------------------------------------------------
    # ① 提案层：统计量 → 规则 → 候选增量
    # ------------------------------------------------------------------
    def propose(self, window: int = 20) -> list[PatchProposal]:
        rows = self.store.tail(window)
        if not rows:
            return []
        n = len(rows)
        empty = sum(1 for r in rows if int(r.get("n_ok", 0)) == 0)
        sat = sum(1 for r in rows if r.get("saturated"))
        usable = [r for r in rows if int(r.get("n_ok", 0)) > 0]
        covs = [float(r.get("coverage", 0.0)) for r in usable] or [0.0]
        cons = [len(r.get("consensus") or []) for r in usable] or [0]
        divs = [float(r.get("divergence_index", 0.0)) for r in usable] or [0.0]
        mean_cov = sum(covs) / len(covs)
        mean_div = sum(divs) / len(divs)
        zero_cons_ratio = sum(1 for c in cons if c == 0) / max(1, len(cons))

        out: list[PatchProposal] = []
        cur = self.compiler_cfg

        # 规则 R1：饱和占比高 → 提高聚类阈值，让"聚类"只在真的很像时才发生
        if sat / n >= 0.4:
            tgt = _clamp("cluster_sim", cur["cluster_sim"] + 0.06)
            out.append(self._mk(
                "R1-抗饱和", "cluster_sim", tgt,
                "近 %d 轮中 %d 轮核函数饱和（RM-6）；提高聚类阈值可减少长文本"
                "共同语感造成的假聚类，提升区分度。" % (n, sat),
                evidence=["近 %d/%d 轮 saturated=True" % (sat, n),
                          "研究报告 §2 M2 / §11 RM-6"],
                deltas={"cluster_sim": [cur["cluster_sim"], tgt]},
                caution="研究报告判定 RM-6 为 P0 且「换核函数待真我裁决」——"
                        "本提案只是保守微调，不能替代换核决策。"))

        # 规则 R2：有信号但共识全无 → 聚类过严，放宽
        if zero_cons_ratio >= 0.6 and empty / n < 0.5:
            tgt = _clamp("cluster_sim", cur["cluster_sim"] - 0.05)
            out.append(self._mk(
                "R2-共识缺失", "cluster_sim", tgt,
                "%d%% 的有效轮次零共识 —— 很可能是不同模型表述差异被聚类阈值挡在门外，"
                "放宽阈值以让语义等价的主张能聚合。"
                % int(zero_cons_ratio * 100),
                evidence=["零共识轮次占比 %.2f" % zero_cons_ratio,
                          "均值覆盖率 %.3f" % mean_cov],
                deltas={"cluster_sim": [cur["cluster_sim"], tgt]}))

        # 规则 R3：覆盖率低 → 多取一些句子（长回答里信息在后半段）
        if mean_cov < 0.35 and usable:
            tgt = _clamp("claim_max", cur["claim_max"] + 6)
            out.append(self._mk(
                "R3-覆盖率低", "claim_max", tgt,
                "平均跨源覆盖率仅 %.3f，说明参与比较的主张太稀；"
                "提高每信号取句上限，让更多主张进入比较池。" % mean_cov,
                evidence=["均值覆盖率 %.3f" % mean_cov,
                          "均值分歧 D %.3f" % mean_div],
                deltas={"claim_max": [cur["claim_max"], tgt]}))

        # 规则 R4：空轮占比高 → 是上游健康问题，不是参数问题
        if empty / n >= 0.3:
            out.append(self._mk(
                "R4-空轮告警", "none", None,
                "%d/%d 轮没有取到任何有效信号。这是**上游健康问题，不是参数问题** ——"
                "调参无法修复，请检查 WB-Gateway 上游额度与连通性。" % (empty, n),
                evidence=["空轮占比 %.2f" % (empty / n),
                          "研究报告 §2 资产盘点：上游可用性 1/4"],
                deltas={}, actionable=False,
                caution="本层拒绝用调参掩盖上游故障。"))

        return out

    def _mk(self, pid_name: str, target: str, value,
            rationale: str, evidence: list[str], deltas: dict,
            caution: str = "", actionable: bool = True) -> PatchProposal:
        return PatchProposal(
            pid=uuid.uuid4().hex[:12], ts=_now(),
            kind="config", target=target,
            rationale=rationale + (("\n⚠ " + caution) if caution else ""),
            evidence=evidence, deltas=deltas,
            note="" if actionable else "需人工介入：本提案不可自动应用。")

    # ------------------------------------------------------------------
    # ② 沙箱层：历史真实信号重放
    # ------------------------------------------------------------------
    def dry_run(self, proposal: PatchProposal, window: int = 20) -> dict[str, Any]:
        if not proposal.deltas or proposal.target == "none":
            return {"ok": False, "reason": "无可重放增量（告警类提案）", "replay": 0}

        cand = dict(self.compiler_cfg)
        cand.update({k: v[1] for k, v in proposal.deltas.items()})
        base = Compiler(self.compiler_cfg)
        test = Compiler(cand)

        rows = [r for r in self.store.tail(window) if int(r.get("n_ok", 0)) > 0]
        if not rows:
            return {"ok": False, "reason": "窗口内无可用轮次", "replay": 0}

        before, after, worse = [], [], []
        for r in rows:
            sigs = [Signal(**{k: v for k, v in s.items()
                              if k in Signal.__dataclass_fields__})
                    for s in r.get("signals", [])]
            a1 = base.compile(task=r.get("task", ""), prompt="", signals=sigs,
                              serial=int(r.get("serial", 0)), mode="replay")
            a2 = test.compile(task=r.get("task", ""), prompt="", signals=sigs,
                              serial=int(r.get("serial", 0)), mode="replay")
            before.append({"cov": a1.coverage, "cons": len(a1.consensus),
                           "D": a1.divergence_index, "sat": a1.saturated})
            after.append({"cov": a2.coverage, "cons": len(a2.consensus),
                          "D": a2.divergence_index, "sat": a2.saturated})
            if a1.coverage - a2.coverage > 0.05 or len(a2.consensus) < len(a1.consensus):
                worse.append(a1.serial)

        def avg(rs, k):
            return round(sum(x[k] for x in rs) / len(rs), 4) if rs else 0.0

        summary = {
            "replay": len(rows),
            "before": {"coverage": avg(before, "cov"), "consensus": avg(before, "cons"),
                       "D": avg(before, "D"), "saturated_rounds": sum(1 for x in before if x["sat"])},
            "after": {"coverage": avg(after, "cov"), "consensus": avg(after, "cons"),
                      "D": avg(after, "D"), "saturated_rounds": sum(1 for x in after if x["sat"])},
            "degraded_serials": worse[:10],
        }
        # 判据：共识数不得减少，覆盖率下降不得超 0.05，饱和轮次不得增加
        ok = (summary["after"]["consensus"] >= summary["before"]["consensus"] - 1e-9
              and summary["after"]["coverage"] >= summary["before"]["coverage"] - 0.05
              and summary["after"]["saturated_rounds"] <= summary["before"]["saturated_rounds"])

        # 「不退化」不等于「有收益」。研究报告 §1 P5 的同一逻辑：
        # 没有可测收益的变更不该落盘 —— 白白增加不可解释的状态。
        b, a_ = summary["before"], summary["after"]
        neutral = (abs(a_["coverage"] - b["coverage"]) < 1e-9
                   and abs(a_["consensus"] - b["consensus"]) < 1e-9
                   and a_["saturated_rounds"] == b["saturated_rounds"])
        summary["neutral"] = neutral
        summary["verdict"] = ("无实测差异" if neutral else
                              ("有实测改善" if ok else "出现退化"))
        return {"ok": ok, "neutral": neutral, "summary": summary}

    def verify_proposal(self, proposal: PatchProposal,
                        window: int = 20) -> dict[str, Any]:
        """完整闸门：dry-run 重放 + verifier 硬判据 + 收益非空。"""
        dr = self.dry_run(proposal, window=window)
        proposal.dry_run_result = dr
        # verifier 在候选配置下重新编译最近一轮，检查硬判据
        rows = [r for r in self.store.tail(3) if int(r.get("n_ok", 0)) > 0]
        verdicts = []
        if rows and proposal.deltas:
            cand = dict(self.compiler_cfg)
            cand.update({k: v[1] for k, v in proposal.deltas.items()})
            test = Compiler(cand)
            vf = Verifier(cand)
            for r in rows:
                sigs = [Signal(**{k: v for k, v in s.items()
                                  if k in Signal.__dataclass_fields__})
                        for s in r.get("signals", [])]
                a = test.compile(task=r.get("task", ""), prompt="", signals=sigs,
                                 serial=int(r.get("serial", 0)), mode="replay")
                verdicts.append(vf.check(a, store=None, memory=None))
        passed = bool(dr.get("ok")) and all(v["passed"] for v in verdicts) if verdicts \
            else bool(dr.get("ok"))
        proposal.verifier_passed = passed
        return {"passed": passed, "dry_run": dr,
                "neutral": bool(dr.get("neutral")),
                "benefit_required": ("本提案在历史重放中**没有可测收益** —— "
                                     "闸门只能放行「不退化」，"
                                     "是否值得变更需真我裁决。"
                                     if dr.get("neutral") else "有可测差异"),
                "verifier": {"n": len(verdicts),
                             "all_passed": all(v["passed"] for v in verdicts) if verdicts else None,
                             "detail": [v["hard_failures"] for v in verdicts]}}

    # ------------------------------------------------------------------
    # ③ 确认层：落盘（默认不开）
    # ------------------------------------------------------------------
    def apply(self, proposal: PatchProposal, *, confirm: bool = False,
              window: int = 20) -> dict[str, Any]:
        if not confirm:
            return {"applied": False,
                    "reason": "未获确认。自我优化默认 dry-run；"
                              "落盘需显式 confirm（黄区预授权纪律）。"}
        if not proposal.deltas or proposal.target == "none":
            return {"applied": False, "reason": "告警类提案不含可应用增量。"}

        gate = self.verify_proposal(proposal, window=window)
        if not gate.get("passed"):
            return {"applied": False, "reason": "verifier 未通过 —— 拒绝落盘。",
                    "gate": gate}
        for k in proposal.deltas:
            if k not in TUNABLE:
                return {"applied": False, "reason": "旋钮 %s 不在白名单，拒绝。" % k}

        old_cfg = {}
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    old_cfg = json.load(f)
            except Exception:                                    # noqa: BLE001
                old_cfg = {}
        new_cfg = json.loads(json.dumps(old_cfg))
        comp = dict(new_cfg.get("compiler") or {})
        for k, (_old, new) in proposal.deltas.items():
            comp[k] = new
        new_cfg["compiler"] = comp

        bak = self.config_path + ".bak.%s" % time.strftime("%Y%m%d_%H%M%S")
        try:
            if old_cfg:
                with open(bak, "w", encoding="utf-8") as f:
                    json.dump(old_cfg, f, ensure_ascii=False, indent=2)
            atomic_write_json(self.config_path, new_cfg)
        except Exception as e:                                    # noqa: BLE001
            return {"applied": False, "reason": "落盘失败：%s" % e}

        proposal.applied = True
        proposal.rollback = "copy %s -> %s" % (bak, self.config_path)
        rec = {"ts": _now(), "pid": proposal.pid, "target": proposal.target,
               "deltas": proposal.deltas, "rationale": proposal.rationale,
               "evidence": proposal.evidence, "dry_run": proposal.dry_run_result,
               "backup": bak, "rollback": proposal.rollback}
        with open(self.ledger_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return {"applied": True, "config": self.config_path, "backup": bak,
                "rollback": proposal.rollback, "rec": rec}

    # ------------------------------------------------------------------
    def code_patch_proposal(self, target_file: str, rationale: str,
                            diff: str) -> PatchProposal:
        """代码级改动**只产出提案**，永不自动落地（§5.6 硬约束）。"""
        p = PatchProposal(
            pid=uuid.uuid4().hex[:12], ts=_now(), kind="code",
            target=target_file, rationale=rationale,
            evidence=["研究报告 §5.6：自修改 agent 无独立复现；AI4AI-Bench 最强 0.250"],
            deltas={}, applied=False,
            note="代码改动必须人工评审 + 沙箱 + 单测通过后才可落地；本层不自动应用。")
        rec = {"ts": _now(), "pid": p.pid, "kind": "code", "target": target_file,
               "rationale": rationale, "diff_chars": len(diff or ""),
               "applied": False}
        with open(self.ledger_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return p

    def history(self, n: int = 50) -> list[dict]:
        if not os.path.exists(self.ledger_path):
            return []
        out = []
        with open(self.ledger_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except Exception:                            # noqa: BLE001
                        continue
        return out[-n:]
