#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC-COMPILER · 编排器 —— 一轮「编译-反馈-持久化」全流程。

一轮 = 九步（全部确定性，除了 L0 的模型取样）：

    ① 读配置        config.json + gateway.json
    ② 构造反馈提示   从持久记忆里取「仍未决的冲突 + 已成立的共识」
    ③ 并行取样      多上游定点直连（每上游一次，不重试）
    ④ 本地编译      一致性/分歧/覆盖/信念度（无模型自评）
    ⑤ 外部验证      verifier 十条硬判据
    ⑥ 落台账        ADD-only + 哈希链（磁盘 = 上行/下行的唯一交接点）
    ⑦ 入记忆        L2 情节 + L3 语义 + 上游台账
    ⑧ 云端镜像      只推状态统计量（正文不出本机）
    ⑨ 生成闭环      下一轮注入上下文

调用方只有一个入口：`round_once()`。服务层、CLI、MCP 都走它。
"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Optional

from compiler.cloud import CloudLayer
from compiler.compile_ import Compiler
from compiler.ingest import Sampler
from compiler.memory_bridge import MemoryBridge
from compiler.selfopt import SelfOptimizer
from compiler.store import ArtifactStore, atomic_write_json
from compiler.types import CompiledArtifact, Signal
from compiler.verifier import Verifier

DEFAULT_CONFIG: dict[str, Any] = {
    "compiler": {
        "min_support": 2,
        "cluster_sim": 0.62,
        "claim_min_chars": 12,
        "claim_max": 24,
        "max_signals": 6,
    },
    "sampling": {
        "timeout": 150.0,
        "stream": True,
        "limit": 0,
        "max_tokens": 4096,
        "temperature": 0.7,
        "max_workers": 4,
        "exclude": [],
        "system": "",
    },
    "feedback": {
        "inject": True,
        "max_consensus": 3,
        "max_conflicts": 2,
    },
    "cloud": {
        "enabled": True,
        "backup": {"enabled": False, "endpoint": "", "token_env": "",
                   "allow_memory_body": False},
    },
    "ports": {"up": 8831, "down": 8841},
    "gateway_config": "",          # 空 = 默认 ~/.workbuddy/gateway.json
    "gateway_url": "http://127.0.0.1:8899/v1",
}


def merge_cfg(base: dict, over: dict) -> dict:
    out = json.loads(json.dumps(base))
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge_cfg(out[k], v)
        else:
            out[k] = v
    return out


class Pipeline:
    """接收编译器的编排器。线程安全（编译过程加锁，避免并发写台账）。"""

    def __init__(self, root: str, cfg: Optional[dict] = None,
                 *, log=None) -> None:
        self.root = root
        self.cfg = merge_cfg(DEFAULT_CONFIG, cfg or {})
        self.log = log or (lambda m: None)
        self.data_dir = os.path.join(root, "data")
        os.makedirs(self.data_dir, exist_ok=True)

        gcfg = self.cfg.get("gateway_config") or os.path.join(
            os.environ.get("USERPROFILE", os.path.expanduser("~")),
            ".workbuddy", "gateway.json")
        sc = self.cfg["sampling"]
        self.sampler = Sampler(
            gateway_url=self.cfg.get("gateway_url") or "http://127.0.0.1:8899/v1",
            config_path=gcfg,
            timeout=float(sc.get("timeout", 150.0)),
            stream=bool(sc.get("stream", True)),
            exclude=tuple(sc.get("exclude") or ()),
            sink=lambda m: self.log("  " + m))

        self.store = ArtifactStore(os.path.join(self.data_dir, "compiler_artifacts.jsonl"))
        self.memory = MemoryBridge(os.path.join(self.data_dir, "compiler_memory.jsonl"))
        self.cloud = CloudLayer(root, self.cfg.get("cloud"))
        self.compiler = Compiler(self.cfg.get("compiler"))
        self.verifier = Verifier(self.cfg.get("compiler"))
        self.selfopt = SelfOptimizer(root, self.cfg, store=self.store,
                                     config_path=os.path.join(root, "compiler", "config.json"))
        self.rounds = 0
        self.last: Optional[CompiledArtifact] = None
        self.last_error = ""
        # 一轮内部要"追加后补写尾行"，必须串行化，避免并发把哈希链写坏
        self.lock = threading.Lock()

    # ------------------------------------------------------------------
    # ② 反馈：把持久记忆回灌进本轮提示
    # ------------------------------------------------------------------
    def build_feedback(self) -> str:
        fb = self.cfg.get("feedback") or {}
        if not fb.get("inject", True):
            return ""
        rel = self.memory.upstream_reliability()
        conflicts = self.memory.unresolved_conflicts(int(fb.get("max_conflicts", 2)))
        consensus = self.memory.live_consensus(int(fb.get("max_consensus", 3)))
        if not (conflicts or consensus or rel):
            return ""
        L = ["【本地持久记忆回灌｜由代码从 ADD-only 记忆账本读取，非模型自述】"]
        if consensus:
            L.append("· 此前已成立的共识（本轮不必重复）：")
            for c in consensus:
                L.append("   - " + " ".join(c["text"].split())[:130])
        if conflicts:
            L.append("· 此前**仍未解决**的冲突（本轮请明确表态或指出哪一方错）：")
            for c in conflicts:
                L.append("   - " + " ".join(c["text"].split())[:150])
        if rel:
            good = [k for k, v in rel.items() if v.get("success_rate", 0) >= 0.8 and v["total"] >= 2]
            bad = [k for k, v in rel.items() if v.get("success_rate", 1) < 0.5 and v["total"] >= 2]
            if good:
                L.append("· 历史上稳定的上游：%s" % ", ".join(sorted(good)[:4]))
            if bad:
                L.append("· 历史上不稳定的上游：%s" % ", ".join(sorted(bad)[:4]))
        return "\n".join(L)

    # ------------------------------------------------------------------
    # 一轮
    # ------------------------------------------------------------------
    def round_once(self, *, task: str, prompt: str,
                   select: Optional[list[str]] = None,
                   limit: int = 0, mode: str = "round",
                   publish_cloud: bool = True) -> CompiledArtifact:
        with self.lock:
            return self._round_once(task=task, prompt=prompt, select=select,
                                    limit=limit, mode=mode,
                                    publish_cloud=publish_cloud)

    def _round_once(self, *, task: str, prompt: str,
                    select: Optional[list[str]] = None,
                    limit: int = 0, mode: str = "round",
                    publish_cloud: bool = True) -> CompiledArtifact:
        t0 = time.time()
        self.rounds += 1
        self.log("=== 第 %d 轮开始：%s ===" % (self.rounds, task or "(未命名)"))
        sc = self.cfg["sampling"]

        # ② 反馈注入
        fb = self.build_feedback()
        final_prompt = prompt if not fb else ("%s\n\n%s" % (prompt, fb))
        if fb:
            self.log("已注入持久记忆反馈（%d 字符）" % len(fb))

        # ③ 取样
        signals: list[Signal] = self.sampler.sample(
            final_prompt, task=task, select=select,
            limit=int(limit or sc.get("limit") or 0),
            system=str(sc.get("system") or ""),
            max_tokens=int(sc.get("max_tokens", 4096)),
            temperature=float(sc.get("temperature", 0.7)),
            max_workers=int(sc.get("max_workers", 4)))

        # ④ 编译
        sid_map = {i: s.upstream for i, s in enumerate(
            [x for x in signals if x.ok and x.text.strip()])}
        art = self.compiler.compile(task=task, prompt=final_prompt, signals=signals,
                                    serial=self.store.next_serial(), mode=mode,
                                    upstream_sid=sid_map)

        # ⑤ 落台账（序列号/prev_hash/hash 在此最终确定）
        art = self.store.append(art)

        # ⑥ 验证
        art.verifier = self.verifier.check(art, store=self.store, memory=self.memory.mem)

        # ⑦ 记忆
        try:
            art.verifier["memory"] = self.memory.record(art)
        except Exception as e:                                    # noqa: BLE001
            art.verifier["memory"] = {"error": "%s: %s" % (type(e).__name__, e)}
            self.log("记忆写入失败：%s" % e)
        # 验证结果发生变化 → 重封一次链（保证 verifier 结论也在哈希里）
        art = self._reseal(art)

        # ⑧ 云端镜像
        if publish_cloud:
            try:
                snap = self.cloud.publish(self.store, self.memory.stats(),
                                          self.sampler.pool.ledger())
                art.verifier["cloud"] = {"mirror": snap.get("mirror_written")}
            except Exception as e:                                # noqa: BLE001
                art.verifier["cloud"] = {"error": "%s: %s" % (type(e).__name__, e)}

        self.last = art
        self.log("=== 第 %d 轮完成：%d/%d 上游，D=%.3f，等级 %s，耗时 %.1fs ==="
                 % (self.rounds, art.n_ok, art.n_total, art.divergence_index,
                    art.tier, time.time() - t0))
        return art

    def _reseal(self, art: CompiledArtifact) -> CompiledArtifact:
        """重写台账最后一行（仅在追加后补充 verifier 字段时使用）。

        注意：这**不是**就地改写历史 —— 只对"刚写入的这一行"补全，
        并在重封后重新计算哈希链尾。若中途异常，verify() 会报破损而非静默通过。
        """
        from compiler.compile_ import seal
        rows = self.store.rows()
        if not rows or int(rows[-1].get("serial", -1)) != art.serial:
            return art
        prev = str(rows[-2].get("hash")) if len(rows) > 1 else "0" * 64
        seal(art, prev)
        rows[-1] = art.to_dict()
        tmp = self.store.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        os.replace(tmp, self.store.path)
        return art

    # ------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        st = self.store.stats()
        chain = self.store.verify()
        m = self.memory.stats()
        up = self.memory.upstream_reliability()
        return {
            "system": "SAC-COMPILER 接收编译器 v1.0",
            "root": self.root,
            "rounds_run": self.rounds,
            "rounds_in_ledger": st.get("rows", 0),
            "usable_rounds": st.get("usable_rounds", 0),
            "tiers": st.get("tiers", {}),
            "ledger_chain_ok": bool(chain.get("chain_ok")),
            "memory": {"rows": m.get("rows"), "live": m.get("live"),
                       "chain_ok": m.get("chain_ok")},
            "upstreams": {
                "configured": self.sampler.pool.names(),
                "reliability": up,
                "pool": self.sampler.pool.ledger(),
            },
            "last_round": {
                "serial": getattr(self.last, "serial", None),
                "ts": getattr(self.last, "ts", None),
                "n_ok": getattr(self.last, "n_ok", None),
                "tier": getattr(self.last, "tier", None),
                "confidence": getattr(self.last, "confidence", None),
            },
            "ports": self.cfg.get("ports"),
            "honesty": ("本系统产出「多模型信号的一致度指标」；"
                        "不声称任何载体具有意识（宪法 A13）。"),
        }

    def write_status_file(self) -> str:
        p = os.path.join(self.data_dir, "compiler_status.json")
        atomic_write_json(p, self.status())
        return p
