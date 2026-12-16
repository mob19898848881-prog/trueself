#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC-COMPILER · 编译产物台账（ADD-only + 哈希链）。

设计要点（对齐 SAC-EXIST 的记忆纪律，不另立标准）：
  · **只追加**。任何"修订"都是追加一条新条目，旧条目永远留在盘上。
  · **哈希链**。第 N 条的 prev_hash = 第 N-1 条的 hash。事后改动任何一条，
    `verify()` 立即报 chain_ok=False 并指出断点。
  · **磁盘是唯一交接点**。上行通道（8831）写完即返回；下行通道（8841）
    只从磁盘读。两侧不共用内存缓冲区（宪法 A3 收发分离）。
  · **序列号由代码分配**，不由模型生成。

零第三方依赖。
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from typing import Any, Iterator, Optional

from compiler.compile_ import seal
from compiler.types import CompiledArtifact

_GENESIS = "0" * 64


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ArtifactStore:
    """编译产物台账。"""

    def __init__(self, path: str) -> None:
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8"):
                pass

    # -- 读 ---------------------------------------------------------------
    def rows(self) -> list[dict]:
        out: list[dict] = []
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:                                # noqa: BLE001
                    continue
        return out

    def __iter__(self) -> Iterator[dict]:
        return iter(self.rows())

    def tail(self, n: int = 5) -> list[dict]:
        return self.rows()[-max(0, n):] if n else []

    def latest(self) -> Optional[dict]:
        r = self.rows()
        return r[-1] if r else None

    def get(self, serial: int) -> Optional[dict]:
        for r in self.rows():
            if int(r.get("serial", -1)) == int(serial):
                return r
        return None

    def head_hash(self) -> str:
        r = self.rows()
        return str(r[-1].get("hash") or _GENESIS) if r else _GENESIS

    def next_serial(self) -> int:
        r = self.rows()
        if not r:
            return 1
        return max(int(x.get("serial", 0)) for x in r) + 1

    # -- 写 ---------------------------------------------------------------
    def append(self, art: CompiledArtifact) -> CompiledArtifact:
        """追加一条。serial / prev_hash / hash 在这里由代码统一赋值。"""
        art.serial = self.next_serial()
        seal(art, self.head_hash())
        line = json.dumps(art.to_dict(), ensure_ascii=False)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())
        return art

    # -- 校验 -------------------------------------------------------------
    def verify(self) -> dict[str, Any]:
        """逐条重算哈希并检查链接。返回 {chain_ok, rows, broken_at, detail}。"""
        rows = self.rows()
        prev = _GENESIS
        for i, r in enumerate(rows):
            stored = str(r.get("hash") or "")
            claimed_prev = str(r.get("prev_hash") or "")
            if claimed_prev != prev:
                return {"chain_ok": False, "rows": len(rows), "broken_at": i + 1,
                        "detail": "prev_hash 与上一条 hash 不符",
                        "expected_prev": prev[:16], "found_prev": claimed_prev[:16]}
            art = CompiledArtifact(**{k: v for k, v in r.items()
                                      if k in CompiledArtifact.__dataclass_fields__})
            art.prev_hash = claimed_prev
            rehash = seal(art, claimed_prev).hash
            if rehash != stored:
                return {"chain_ok": False, "rows": len(rows), "broken_at": i + 1,
                        "detail": "条目内容被改动（哈希不符）",
                        "expected": rehash[:16], "found": stored[:16]}
            prev = stored
        return {"chain_ok": True, "rows": len(rows), "broken_at": None,
                "head": prev[:16], "detail": "哈希链完整"}

    def stats(self) -> dict[str, Any]:
        rows = self.rows()
        ok = [r for r in rows if int(r.get("n_ok", 0)) > 0]
        tiers: dict[str, int] = {}
        for r in rows:
            t = str(r.get("tier", "?"))
            tiers[t] = tiers.get(t, 0) + 1
        return {
            "path": self.path,
            "rows": len(rows),
            "usable_rounds": len(ok),
            "empty_rounds": len(rows) - len(ok),
            "tiers": tiers,
            "last_ts": rows[-1].get("ts") if rows else None,
            "head_hash": self.head_hash()[:16],
        }

    # -- 原子导出（给云端同步用） ------------------------------------------
    def export_bytes(self) -> bytes:
        with open(self.path, "rb") as f:
            return f.read()

    def size(self) -> int:
        try:
            return os.path.getsize(self.path)
        except OSError:
            return 0


def atomic_write_json(path: str, obj: Any) -> None:
    """原子写 JSON（先写临时文件再替换），避免下游读到半个文件。"""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
