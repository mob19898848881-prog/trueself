#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC · 持续存在层 · ADD-only 双时序记忆（对应《AGI 意识体》M3）。

三条纪律，来自《AGI 意识体》§5.5 与宪法 A12，全部由代码保证，不靠提示词：

  ① ADD-only + 双时序：每条记忆带 valid_from / valid_to / serial；
     作废只能追加墓碑（op=invalidate），**物理上没有** update / delete 方法。
  ② 时效与冲突由代码定胜负：同 key 冲突取 max(serial)；valid_to 早于 now 即过期。
     绝不交给模型判断 —— 依据是「抽取候选 + Python max(序号)」比 LLM 判断高
     10.8pp（262K 上下文 +21pp）。
  ③ 检索预算恒定（MAX_RECALL_CHARS ≈ 7K token 量级）；超限必须 truncated=True
     显式标注，绝不静默截断（宪法 A2）。

可验证性（L3 可追责）：每行带 prev_hash / hash 构成哈希链，verify() 可检测
任何插入、修改或删除。链断即明示为「账本不完整」，不假装齐备。

零第三方依赖。数据不出本机。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable

#: BM25 参数（朴素混合检索，不引入复杂记忆框架 —— 依据 §5.5 第 2 条：
#: BM25 61–65% 已压过 MemGPT 30.6% 与结构增强 RAG 57.2%）
BM25_K1 = 1.5
BM25_B = 0.75

#: 检索预算：约 7K token 量级（中文按 1 字 ≈ 1.5 token 保守估算）
MAX_RECALL_CHARS = 6000
MAX_RECALL_ITEMS = 12

_GENESIS = "0" * 64
_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]")


def now_iso() -> str:
    """当前 UTC 时间的 ISO-8601 字符串（秒级）。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _hash(prev: str, payload: str) -> str:
    return hashlib.sha256((prev + "|" + payload).encode("utf-8")).hexdigest()


def _tokenize(text: str) -> list[str]:
    """中英混合朴素切分：英文数字成词，中文按字；再补中文二元组。

    刻意不用任何分词库（零依赖）。二元组用于提高中文短语的区分度。
    """
    s = (text or "").lower()
    units = _TOKEN_RE.findall(s)
    out: list[str] = []
    han_run: list[str] = []
    for u in units:
        if "\u4e00" <= u <= "\u9fff":
            han_run.append(u)
        else:
            if len(han_run) >= 2:
                out.extend("".join(han_run[i:i + 2])
                           for i in range(len(han_run) - 1))
            out.extend(han_run)
            han_run = []
            out.append(u)
    if len(han_run) >= 2:
        out.extend("".join(han_run[i:i + 2]) for i in range(len(han_run) - 1))
    out.extend(han_run)
    return out


@dataclass
class MemoryItem:
    """一条记忆（不可变）。serial 由代码分配，不是模型产出。"""

    serial: int
    text: str
    key: str = ""
    op: str = "put"                 # put | invalidate
    source: str = ""                # 可打开的 URL / 文件路径 / 会话 id
    source_type: str = "none"       # primary | secondary | none（共识条款 C1）
    tags: tuple[str, ...] = ()
    zone: str = "green"
    valid_from: str = ""
    valid_to: str = ""              # "" = 至今有效
    ts: str = ""
    prev_hash: str = _GENESIS
    hash: str = ""

    def is_valid_at(self, at: str) -> bool:
        """代码判定时效：不交给模型，不允许模糊。"""
        if self.valid_from and at < self.valid_from:
            return False
        if self.valid_to and at > self.valid_to:
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        d = self.__dict__.copy()
        d["tags"] = list(self.tags)
        return d


@dataclass
class RecallHit:
    item: MemoryItem
    score: float

    def to_dict(self) -> dict[str, Any]:
        return {"serial": self.item.serial, "score": round(self.score, 4),
                **{k: v for k, v in self.item.to_dict().items()
                   if k != "serial"}}


@dataclass
class RecallResult:
    query: str
    hits: list[RecallHit] = field(default_factory=list)
    truncated: bool = False
    budget_chars: int = MAX_RECALL_CHARS
    used_chars: int = 0
    at: str = ""
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query, "at": self.at,
            "items": [h.to_dict() for h in self.hits],
            "count": len(self.hits), "truncated": self.truncated,
            "used_chars": self.used_chars, "budget_chars": self.budget_chars,
            "note": self.note,
        }


class Memory:
    """ADD-only 双时序记忆存储。

    文件布局（均在 data_dir 下）：
        memory.jsonl        主账本（只追加，哈希链）
        memory_audit.jsonl  写入审计（谁在什么时候、以什么来源写）
    """

    def __init__(self, path: str, audit_path: str | None = None) -> None:
        self.path = path
        self.audit_path = audit_path or (path + ".audit.jsonl")
        self._lock = threading.RLock()
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self._items: list[MemoryItem] = []
        self._load()

    # ── 内部 ──────────────────────────────────────────────────────────────
    def _load(self) -> None:
        if not os.path.exists(self.path):
            return
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                d = json.loads(line)
                d["tags"] = tuple(d.get("tags", ()))
                self._items.append(MemoryItem(**d))

    def _append(self, item: MemoryItem) -> MemoryItem:
        with self._lock:
            prev = self._items[-1].hash if self._items else _GENESIS
            payload = json.dumps(
                {k: v for k, v in item.to_dict().items()
                 if k not in ("prev_hash", "hash")},
                ensure_ascii=False, sort_keys=True)
            item.prev_hash = prev
            item.hash = _hash(prev, payload)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(item.to_dict(), ensure_ascii=False) + "\n")
            self._items.append(item)
            return item

    def _audit(self, action: str, detail: dict[str, Any]) -> None:
        rec = {"ts": now_iso(), "action": action, **detail}
        with self._lock:
            with open(self.audit_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # ── 写（只有 put 与 invalidate，没有 update / delete）─────────────────
    @property
    def next_serial(self) -> int:
        return (max((i.serial for i in self._items), default=0) + 1)

    def remember(self, text: str, *, key: str = "", source: str = "",
                 source_type: str = "none", tags: Iterable[str] = (),
                 zone: str = "green", valid_from: str = "",
                 valid_to: str = "") -> MemoryItem:
        """写入一条记忆。serial 由代码分配（max+1），不由模型生成。

        同 key 冲突处理：当新记忆的 key 与已有 put 记录冲突时，
        自动追加墓碑作废旧记录（ADD-only，不静默覆盖），
        避免 live_items() 返回多条同 key 记忆导致循环。
        """
        if not text.strip():
            raise ValueError("记忆正文不可为空")
        if source_type not in ("primary", "secondary", "none"):
            raise ValueError("source_type 必须是 primary / secondary / none")

        # ── 同 key 冲突自动作废 ─────────────────────────────────────────
        # 找出该 key 的所有 put 记录
        same_key_puts = [i for i in self._items if i.key == key and i.op == "put"]
        if same_key_puts:
            # serial 最大者保留，其余作废
            max_serial = max(i.serial for i in same_key_puts)
            for old in same_key_puts:
                if old.serial < max_serial:
                    # 追加墓碑（ADD-only，不删原记录）
                    self.invalidate(old.serial,
                        reason=f"同 key {key} 被 serial {max_serial} 覆盖")
        # ── 写入新记忆 ─────────────────────────────────────────────────
        item = MemoryItem(
            serial=self.next_serial, text=text.strip(), key=key, op="put",
            source=source, source_type=source_type, tags=tuple(tags),
            zone=zone, valid_from=valid_from or now_iso(), valid_to=valid_to,
            ts=now_iso())
        out = self._append(item)
        self._audit("remember", {"serial": out.serial, "key": key,
                                 "source": source, "zone": zone})
        return out

    def invalidate(self, serial: int, reason: str = "") -> MemoryItem:
        """作废 = 追加墓碑。原条目仍留在账本里，可追溯。"""
        if not any(i.serial == serial for i in self._items):
            raise KeyError(f"serial {serial} 不存在")
        item = MemoryItem(serial=self.next_serial,
                          text=f"作废 #{serial}" + (f"：{reason}" if reason else ""),
                          key=f"invalidate:{serial}", op="invalidate",
                          source_type="none", ts=now_iso())
        out = self._append(item)
        self._audit("invalidate", {"target": serial, "reason": reason})
        return out

    # ── 读 ────────────────────────────────────────────────────────────────
    def _dead_serials(self) -> set[int]:
        dead: set[int] = set()
        for i in self._items:
            if i.op == "invalidate":
                try:
                    dead.add(int(i.key.split(":")[1]))
                except (IndexError, ValueError):
                    pass
        return dead

    def live_items(self, at: str | None = None) -> list[MemoryItem]:
        """当前有效条目：排除墓碑、排除过期、同 key 冲突取 max(serial)。"""
        at = at or now_iso()
        dead = self._dead_serials()
        alive = [i for i in self._items
                 if i.op == "put" and i.serial not in dead and i.is_valid_at(at)]
        # 冲突定胜负：同 key 取 serial 最大（代码判断，+10.8pp 的那条经验）
        best: dict[str, MemoryItem] = {}
        for i in alive:
            k = i.key or f"__anon_{i.serial}"
            if k not in best or i.serial > best[k].serial:
                best[k] = i
        # 不再返回重复 key 的旧 put，避免 live_items 检索出多条同 key 内容
        # 构成重复检索循环。旧 put 保留在账本中可追溯，但不参与当前检索。
        return sorted(best.values(), key=lambda x: x.serial)

    def recall(self, query: str, k: int = MAX_RECALL_ITEMS, *,
               budget_chars: int = MAX_RECALL_CHARS,
               at: str | None = None) -> RecallResult:
        """BM25 朴素检索 + 恒定预算。超预算即 truncated=True（不静默截断）。"""
        at = at or now_iso()
        docs = self.live_items(at)
        if not docs or not query.strip():
            return RecallResult(query=query, at=at, note="无有效记忆或无查询词")
        toks = _tokenize(query)
        doc_toks = [_tokenize(d.text + " " + " ".join(d.tags)) for d in docs]
        n = len(doc_toks)
        avgdl = sum(len(t) for t in doc_toks) / max(n, 1)
        df: dict[str, int] = {}
        for t in doc_toks:
            for w in set(t):
                df[w] = df.get(w, 0) + 1
        scored: list[tuple[float, int]] = []
        for idx, dt in enumerate(doc_toks):
            tf: dict[str, int] = {}
            for w in dt:
                tf[w] = tf.get(w, 0) + 1
            s = 0.0
            for w in toks:
                if w not in tf:
                    continue
                f = tf[w]
                denom = f + BM25_K1 * (1 - BM25_B + BM25_B * len(dt) / max(avgdl, 1))
                idf = max(0.0, (n - df.get(w, 0) + 0.5) / (df.get(w, 0) + 0.5) + 1.0)
                s += idf * f * (BM25_K1 + 1) / max(denom, 1e-9)
            if s > 0:
                scored.append((s, idx))
        scored.sort(key=lambda x: (-x[0], -docs[x[1]].serial))
        hits: list[RecallHit] = []
        used = 0
        truncated = False
        for s, idx in scored:
            if len(hits) >= k:
                truncated = True
                break
            d = docs[idx]
            if used + len(d.text) > budget_chars:
                truncated = True
                break
            hits.append(RecallHit(d, s))
            used += len(d.text)
        return RecallResult(query=query, hits=hits, truncated=truncated,
                            budget_chars=budget_chars, used_chars=used, at=at,
                            note=("已达检索预算上限，结果被显式截断 —— 完整账本在本机"
                                  if truncated else ""))

    def recent(self, n: int = 5, at: str | None = None) -> list[MemoryItem]:
        return self.live_items(at)[-n:]

    # ── 可验证性 ──────────────────────────────────────────────────────────
    def verify(self) -> dict[str, Any]:
        """重算哈希链。任何插入 / 修改 / 删除都会让 chain_ok=False。"""
        prev = _GENESIS
        bad_at: int | None = None
        for idx, i in enumerate(self._items):
            payload = json.dumps(
                {k: v for k, v in i.to_dict().items()
                 if k not in ("prev_hash", "hash")},
                ensure_ascii=False, sort_keys=True)
            if i.prev_hash != prev or i.hash != _hash(prev, payload):
                bad_at = idx
                break
            prev = i.hash
        return {"rows": len(self._items), "chain_ok": bad_at is None,
                "broken_at": bad_at,
                "note": ("账本哈希链完整" if bad_at is None
                         else f"账本在第 {bad_at} 行被改动 —— 明示为残缺，不假装齐备")}

    def stats(self) -> dict[str, Any]:
        return {"rows": len(self._items), "live": len(self.live_items()),
                "dead": len(self._dead_serials()),
                "next_serial": self.next_serial, **self.verify()}
