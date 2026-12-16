#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC-COMPILER · 云端持久层（状态镜像 + 可选密文备份 + 实时读取）。

三条线，**互不复用端口与连接**（宪法 A3 收发分离在云端同样成立）：

  ┌ 上行线 · 状态镜像（默认开启）
  │   只推「状态与统计量」：存活、轮次、上游成功率、记忆条数、哈希链是否完整。
  │   与 SAC-EXIST mirror.py 同一条纪律 —— 云端让人能看见"还在不在"，
  │   但看不见任何正文（宪法 A13 / 数据主权）。
  │
  ├ 上行线 · 密文备份（**默认关闭，需显式开启**）
  │   把台账原件压缩后上传到你自己的对象存储/网盘。开启方式写在 config.json：
  │       "cloud": {"backup": {"enabled": true, "endpoint": "...", "token_env": "..."}}
  │   传输必须走 HTTPS；静态存储建议用户侧再加一层加密（age / gpg）。
  │   本模块**不做自研加密**——自研密码学是负资产，宁可明说不对，不假装很安全。
  │
  └ 下行线 · 恢复读取（`restore_from_backup`）
      只在本地台账丢失时调用，独立函数、独立连接，不与上行线共用状态。

云端不是"记忆本体"。**本机盘是唯一真相**，云端是异地副本与存在性证明。
"""
from __future__ import annotations

import base64
import gzip
import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Optional

from compiler.store import ArtifactStore, atomic_write_json

DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "mirror_path": "",                 # 空 = <root>/cloud/site/compiler_status.json
    "backup": {
        "enabled": False,
        "endpoint": "",
        "token_env": "",
        "allow_memory_body": False,
        "max_bytes": 8 * 1024 * 1024,
    },
}


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


class CloudLayer:
    """云端持久层。所有网络动作都是**显式触发**的，不做后台轮询（铁律九）。"""

    def __init__(self, root: str, cfg: Optional[dict] = None) -> None:
        self.root = root
        self.cfg = dict(DEFAULT_CFG)
        if cfg:
            for k, v in cfg.items():
                if isinstance(v, dict) and isinstance(self.cfg.get(k), dict):
                    self.cfg[k].update(v)
                else:
                    self.cfg[k] = v
        self.mirror_path = (self.cfg.get("mirror_path")
                            or os.path.join(root, "cloud", "site", "compiler_status.json"))

    # ------------------------------------------------------------------
    # 上行线 1 · 状态镜像
    # ------------------------------------------------------------------
    def build_snapshot(self, store: ArtifactStore, mem_stats: dict,
                       pool_ledger: Optional[dict] = None,
                       extra: Optional[dict] = None) -> dict[str, Any]:
        st = store.stats()
        chain = store.verify()
        snap: dict[str, Any] = {
            "kind": "sac-compiler-status",
            "synced_at": _now(),
            "version": "1.0",
            "rounds": st.get("rows", 0),
            "usable_rounds": st.get("usable_rounds", 0),
            "empty_rounds": st.get("empty_rounds", 0),
            "tiers": st.get("tiers", {}),
            "last_round_ts": st.get("last_ts"),
            "ledger_chain_ok": bool(chain.get("chain_ok")),
            "ledger_head": chain.get("head"),
            "memory": {
                "rows": mem_stats.get("rows"),
                "live": mem_stats.get("live"),
                "chain_ok": mem_stats.get("chain_ok"),
            },
            "upstreams": pool_ledger or {},
            "ports": {"up": 8831, "down": 8841},
            "note": "云端只公示状态与统计量。编译正文、信号原文、记忆正文一律不出本机。",
            "disclaimer": ("本层不声称任何载体具有意识；本页展示的是"
                           "「多模型信号编译」的运行指标（宪法 A13）。"),
        }
        if extra:
            snap.update(extra)
        return snap

    def publish(self, store: ArtifactStore, mem_stats: dict,
                pool_ledger: Optional[dict] = None,
                extra: Optional[dict] = None) -> dict[str, Any]:
        """写本地镜像文件（默认动作）。不联网。"""
        snap = self.build_snapshot(store, mem_stats, pool_ledger, extra)
        if self.cfg.get("enabled", True):
            atomic_write_json(self.mirror_path, snap)
            snap["mirror_written"] = self.mirror_path
        else:
            snap["mirror_written"] = None
            snap["note"] = "镜像已按配置关闭（cloud.enabled=false）。"
        return snap

    def push_status(self, snapshot: dict, endpoint: str,
                    token: str = "", timeout: float = 12.0) -> dict:
        """把**状态镜像**推到远端（小体积 JSON）。不含任何正文。"""
        return self._post(endpoint, snapshot, token, timeout)

    # ------------------------------------------------------------------
    # 上行线 2 · 密文备份（默认关闭）
    # ------------------------------------------------------------------
    def backup_enabled(self) -> bool:
        b = self.cfg.get("backup") or {}
        return bool(self.cfg.get("enabled", True) and b.get("enabled")
                    and b.get("endpoint"))

    def build_backup_blob(self, store: ArtifactStore) -> bytes:
        """压缩台账原件 → 单块 blob。默认不加密，由 HTTPS + 用户侧加密兜底。"""
        raw = store.export_bytes()
        limit = int((self.cfg.get("backup") or {}).get("max_bytes",
                                                       8 * 1024 * 1024))
        if len(raw) > limit:
            raw = raw[-limit:]                    # 只留最近的一段，并如实标注
            truncated = True
        else:
            truncated = False
        payload = {
            "kind": "sac-compiler-ledger-backup",
            "ts": _now(),
            "truncated": truncated,
            "bytes_raw": len(raw),
            "sha256_head": store.head_hash(),
            "data_b64": base64.b64encode(gzip.compress(raw, 6)).decode("ascii"),
        }
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def backup(self, store: ArtifactStore, *, endpoint: str = "",
               token: str = "", timeout: float = 40.0) -> dict:
        """显式触发一次备份。未开启则明确返回 skipped，不假装成功。"""
        b = self.cfg.get("backup") or {}
        ep = endpoint or b.get("endpoint") or ""
        if not b.get("enabled"):
            return {"ok": False, "skipped": True,
                    "reason": "密文备份默认关闭。请在 config.json 的 "
                              "cloud.backup.enabled 置 true 并填 endpoint。"}
        if not ep:
            return {"ok": False, "skipped": True, "reason": "未配置 endpoint。"}
        if not b.get("allow_memory_body"):
            return {"ok": False, "skipped": True,
                    "reason": "allow_memory_body=false：按宪法 A13，记忆正文不出本机。"}
        if not str(ep).lower().startswith("https://"):
            return {"ok": False, "skipped": True,
                    "reason": "拒绝非 HTTPS 端点（明文上传记忆正文不可接受）。"}
        tk = token or os.environ.get(str(b.get("token_env") or ""), "")
        blob = self.build_backup_blob(store)
        r = self._post(ep, json.loads(blob.decode("utf-8")), tk, timeout)
        r["bytes"] = len(blob)
        return r

    # ------------------------------------------------------------------
    # 下行线 · 恢复读取
    # ------------------------------------------------------------------
    def restore_from_backup(self, url: str, token: str = "",
                            dest_path: str = "", timeout: float = 40.0) -> dict:
        """独立的下行路径：从远端取回台账 blob 并落成新文件（**不覆盖**现有台账）。"""
        if not url.lower().startswith("https://"):
            return {"ok": False, "reason": "拒绝非 HTTPS 端点。"}
        req = urllib.request.Request(url, headers={
            "Accept": "application/json",
            **({"Authorization": "Bearer %s" % token} if token else {}),
        })
        try:
            with _opener().open(req, timeout=timeout) as resp:
                obj = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return {"ok": False, "reason": "HTTP %s" % e.code}
        except Exception as e:                                    # noqa: BLE001
            return {"ok": False, "reason": "%s: %s" % (type(e).__name__, e)}
        try:
            raw = gzip.decompress(base64.b64decode(obj["data_b64"]))
        except Exception as e:                                    # noqa: BLE001
            return {"ok": False, "reason": "解包失败: %s" % e}
        dest = dest_path or (os.path.join(self.root, "data",
                                          "compiler_artifacts.restored.jsonl"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(raw)
        return {"ok": True, "restored_to": dest, "bytes": len(raw),
                "truncated": bool(obj.get("truncated")),
                "note": "已还原为**新文件**，未覆盖现有台账；请人工比对后决定是否采用。"}

    # ------------------------------------------------------------------
    @staticmethod
    def _post(endpoint: str, obj: dict, token: str, timeout: float) -> dict:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(endpoint, data=body, method="POST", headers={
            "Content-Type": "application/json; charset=utf-8",
            **({"Authorization": "Bearer %s" % token} if token else {}),
        })
        try:
            with _opener().open(req, timeout=timeout) as resp:
                return {"ok": True, "status": int(getattr(resp, "status", 200)),
                        "resp": resp.read()[:400].decode("utf-8", "ignore")}
        except urllib.error.HTTPError as e:
            return {"ok": False, "status": int(e.code),
                    "reason": e.read()[:400].decode("utf-8", "ignore")}
        except Exception as e:                                    # noqa: BLE001
            return {"ok": False, "reason": "%s: %s" % (type(e).__name__, e)}
