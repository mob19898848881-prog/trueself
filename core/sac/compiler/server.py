#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC-COMPILER · 双通道服务（收发分离的**物理实现**）。

    上行走廊  127.0.0.1:8831   只接受 POST（指令）。对本端口发 GET → 405。
    下行走廊  127.0.0.1:8841   只接受 GET（读取）。对本端口发 POST → 405。

为什么必须两个端口而不是一个端口的两个路由（用户级核心标准 2026-09-10）：
    "所有信息收发必须分离，各自独立线路和端口。按方向切，不按环节名切。"
    同一端口上，一次连接的方向是会话级的；读写共用意味着**发送失败会拖死接收**，
    而且"谁在什么时候发/收"无法从连接层审计。拆成两个端口后：
      · 上行堵塞（取样慢/上游超时）不会让下行读不到已有产物；
      · 下行可被无副作用的轮询/长轮询，而上行永远只有显式指令；
      · 任一侧挂掉，另一侧仍可用 —— 这正是"宁可失败不要锁"。

方向守卫是**代码强制**的，不依赖调用方自觉：
    UpHandler.do_GET   → 405
    DownHandler.do_POST → 405

交接点只有磁盘：上行把产物写进 ADD-only 台账；下行从台账与记忆账本读。
两侧**不共用任何内存缓冲区**，`Reader` 甚至拿不到 Pipeline 的 `last` 字段。
"""
from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

from compiler.memory_bridge import MemoryBridge
from compiler.store import ArtifactStore

MAX_BODY = 512 * 1024


def _json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


# ==========================================================================
# 下行读取器：只碰磁盘，绝不碰 Pipeline 的内存状态
# ==========================================================================

class Reader:
    """下行通道的唯一数据源。构造时只拿到**路径**，不拿到 Pipeline 对象。"""

    def __init__(self, artifacts_path: str, memory_path: str) -> None:
        self.artifacts_path = artifacts_path
        self.memory_path = memory_path

    def _store(self) -> ArtifactStore:
        return ArtifactStore(self.artifacts_path)

    def _mem(self) -> MemoryBridge:
        return MemoryBridge(self.memory_path)

    # -- 台账 ------------------------------------------------------------
    def status(self) -> dict:
        st = self._store()
        m = self._mem()
        s, ms = st.stats(), m.stats()
        return {
            "system": "SAC-COMPILER 接收编译器 v1.0",
            "channel": "down (read-only)",
            "rounds_in_ledger": s.get("rows", 0),
            "usable_rounds": s.get("usable_rounds", 0),
            "empty_rounds": s.get("empty_rounds", 0),
            "tiers": s.get("tiers", {}),
            "last_round_ts": s.get("last_ts"),
            "ledger_chain_ok": bool(st.verify().get("chain_ok")),
            "ledger_head": st.head_hash()[:16],
            "memory": {"rows": ms.get("rows"), "live": ms.get("live"),
                       "chain_ok": ms.get("chain_ok")},
            "upstreams_reliability": m.upstream_reliability(),
            "honesty": "产出「多模型信号一致度指标」；不声称任何载体具有意识（A13）。",
        }

    def artifacts(self, n: int = 5, *, full: bool = False) -> dict:
        rows = self._store().tail(max(0, n))
        if not full:
            rows = [{k: r.get(k) for k in
                     ("serial", "ts", "task", "n_ok", "n_total", "tier",
                      "confidence", "divergence_index", "coverage", "saturated",
                      "hash")} for r in rows]
        return {"n": len(rows), "items": rows}

    def artifact(self, serial: Optional[int] = None) -> dict:
        st = self._store()
        r = st.get(serial) if serial is not None else st.latest()
        return {"found": r is not None, "artifact": r}

    def stream_once(self, since_hash: str = "", timeout: float = 20.0,
                    step: float = 0.5) -> dict:
        """有界长轮询：本地磁盘水位检测（**不是**对上游的轮询）。

        上行写入台账 → 台账头哈希变化 → 本函数立刻返回新条目。
        到达 timeout 仍无变化则如实返回 changed=False（客户端自行决定是否续等）。
        整个等待被硬性限制在 timeout 内，绝不无限挂起。
        """
        deadline = time.time() + max(1.0, min(timeout, 60.0))
        st = self._store()
        last_change = None
        while time.time() < deadline:
            rows = st.rows()
            head = str(rows[-1].get("hash")) if rows else ""
            if head != (since_hash or ""):
                last_change = head
                return {"changed": True, "head": head,
                        "new": [r for r in rows if str(r.get("hash")) != since_hash][-3:],
                        "waited": round(timeout - (deadline - time.time()), 2)}
            time.sleep(max(0.2, step))
        return {"changed": False, "head": since_hash, "note": "本次等待窗口内无新产物。"}

    # -- 记忆 ------------------------------------------------------------
    def recall(self, q: str, k: int = 8) -> dict:
        return self._mem().recall(q, k=k)

    def recent(self, n: int = 10) -> dict:
        return self._mem().recent(n)

    def consensus(self, limit: int = 20) -> dict:
        return {"items": self._mem().live_consensus(limit)}

    def conflicts(self, limit: int = 20) -> dict:
        return {"items": self._mem().unresolved_conflicts(limit)}

    def verify(self) -> dict:
        st = self._store()
        m = self._mem()
        return {"ledger": st.verify(), "memory": m.verify()}

    def selfopt_history(self, n: int = 50) -> dict:
        p = os.path.join(os.path.dirname(self.artifacts_path), "compiler_selfopt.jsonl")
        if not os.path.exists(p):
            return {"items": []}
        out = []
        with open(p, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except Exception:                            # noqa: BLE001
                        continue
        return {"items": out[-max(0, n):]}


# ==========================================================================
# 上行走廊（POST only）
# ==========================================================================

def make_up_handler(pipeline, on_halt):
    class UpHandler(BaseHTTPRequestHandler):
        server_version = "SAC-COMPILER-UP/1.0"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *a):                          # noqa: A003
            pipeline.log("UP   " + (fmt % a))

        # --- 方向守卫 ---------------------------------------------------
        def do_GET(self):                                        # noqa: N802
            self._json({"error": "上行走廊只接受指令（POST）。读取请使用下行走廊 8841。",
                        "channel": "up", "direction": "send-only", "code": 405}, 405)

        # --- 主体 -------------------------------------------------------
        def do_POST(self):                                       # noqa: N802
            p = urlparse(self.path).path.rstrip("/") or "/"
            raw = self._read_body()
            try:
                q = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception as e:                               # noqa: BLE001
                self._json({"error": "invalid json: %s" % e, "code": 400}, 400)
                return
            try:
                if p in ("/compile", "/round"):
                    art = pipeline.round_once(
                        task=str(q.get("task") or ""),
                        prompt=str(q.get("prompt") or ""),
                        select=q.get("select") or None,
                        limit=int(q.get("limit") or 0),
                        mode=str(q.get("mode") or "round"),
                        publish_cloud=bool(q.get("publish_cloud", True)))
                    self._json({"ok": True, "artifact": art.to_dict()})
                    return
                if p == "/selfopt":
                    props = pipeline.selfopt.propose(int(q.get("window") or 20))
                    out = []
                    for pr in props:
                        gate = pipeline.selfopt.verify_proposal(
                            pr, window=int(q.get("window") or 20))
                        res = {}
                        if q.get("confirm") and q.get("target") == pr.target:
                            res = pipeline.selfopt.apply(
                                pr, confirm=True, window=int(q.get("window") or 20))
                        out.append({"proposal": pr.to_dict(), "gate": gate,
                                    "apply_result": res})
                    self._json({"ok": True, "n": len(out), "items": out})
                    return
                if p == "/selfopt/code":
                    pr = pipeline.selfopt.code_patch_proposal(
                        str(q.get("target") or ""), str(q.get("rationale") or ""),
                        str(q.get("diff") or ""))
                    self._json({"ok": True, "proposal": pr.to_dict()})
                    return
                if p == "/cloud/publish":
                    snap = pipeline.cloud.publish(pipeline.store, pipeline.memory.stats(),
                                                  pipeline.sampler.pool.ledger())
                    self._json({"ok": True, "snapshot": snap})
                    return
                if p == "/cloud/backup":
                    r = pipeline.cloud.backup(pipeline.store,
                                              endpoint=str(q.get("endpoint") or ""),
                                              token=str(q.get("token") or ""))
                    self._json({"ok": bool(r.get("ok")), "result": r})
                    return
                if p == "/selfcheck":
                    a = pipeline.store.latest()
                    if not a:
                        self._json({"ok": False, "reason": "台账为空"}, 404)
                        return
                    from compiler.types import CompiledArtifact
                    art = CompiledArtifact(**{k: v for k, v in a.items()
                                              if k in CompiledArtifact.__dataclass_fields__})
                    art.verifier = pipeline.verifier.check(
                        art, store=pipeline.store, memory=pipeline.memory.mem)
                    self._json({"ok": True, "serial": art.serial, "verifier": art.verifier})
                    return
                if p == "/halt":
                    self._json({"ok": True, "reason": str(q.get("reason") or ""),
                                "note": "上行走廊已收到停机指令，正在优雅关停。"})
                    threading.Thread(target=on_halt, daemon=True).start()
                    return
                self._json({"error": "unknown command: %s" % p, "code": 404}, 404)
            except Exception as e:                               # noqa: BLE001
                pipeline.log("UP 异常 %s：%s" % (p, e))
                self._json({"error": "%s: %s" % (type(e).__name__, e), "code": 500}, 500)

        # --- 工具 -------------------------------------------------------
        def _read_body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(min(n, MAX_BODY)) if n > 0 else b""

        def _json(self, obj, status: int = 200):
            b = _json_bytes(obj)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("X-SAC-Channel", "up")
            self.end_headers()
            self.wfile.write(b)

    return UpHandler


# ==========================================================================
# 下行走廊（GET only）
# ==========================================================================

def make_down_handler(reader: Reader):
    class DownHandler(BaseHTTPRequestHandler):
        server_version = "SAC-COMPILER-DOWN/1.0"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *a):                          # noqa: A003
            pass

        def do_POST(self):                                       # noqa: N802
            self._json({"error": "下行走廊只吐结果（GET）。写入请使用上行走廊 8831。",
                        "channel": "down", "direction": "receive-only", "code": 405}, 405)

        def do_GET(self):                                        # noqa: N802
            u = urlparse(self.path)
            p = u.path.rstrip("/") or "/"
            qs = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if p in ("/status", "/"):
                    self._json(reader.status()); return
                if p == "/artifacts":
                    self._json(reader.artifacts(int(qs.get("n", 5)),
                                                full=qs.get("full") == "1")); return
                if p == "/artifact/latest":
                    self._json(reader.artifact(None)); return
                if p.startswith("/artifact/"):
                    try:
                        s = int(p.rsplit("/", 1)[1])
                    except ValueError:
                        self._json({"error": "serial 必须是整数", "code": 400}, 400); return
                    self._json(reader.artifact(s)); return
                if p == "/memory/recall":
                    q = qs.get("q", "")
                    if not q:
                        self._json({"error": "缺少 q 参数", "code": 400}, 400); return
                    self._json(reader.recall(q, int(qs.get("k", 8)))); return
                if p == "/memory/recent":
                    self._json(reader.recent(int(qs.get("n", 10)))); return
                if p == "/memory/consensus":
                    self._json(reader.consensus(int(qs.get("limit", 20)))); return
                if p == "/memory/conflicts":
                    self._json(reader.conflicts(int(qs.get("limit", 20)))); return
                if p == "/verify":
                    self._json(reader.verify()); return
                if p == "/selfopt/history":
                    self._json(reader.selfopt_history(int(qs.get("n", 50)))); return
                if p == "/stream":
                    self._json(reader.stream_once(
                        since_hash=qs.get("since", ""),
                        timeout=float(qs.get("timeout", 20)),
                        step=float(qs.get("step", 0.5)))); return
                self._json({"error": "unknown read path: %s" % p, "code": 404}, 404)
            except Exception as e:                               # noqa: BLE001
                self._json({"error": "%s: %s" % (type(e).__name__, e), "code": 500}, 500)

        def _json(self, obj, status: int = 200):
            b = _json_bytes(obj)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-SAC-Channel", "down")
            self.end_headers()
            self.wfile.write(b)

    return DownHandler


# ==========================================================================
# 启动
# ==========================================================================

class PairServer:
    """同时拉起收发两个端口服务。任一侧端口被占用 → 报错退出，不偷偷换端口。"""

    def __init__(self, root: str, up_port: int, down_port: int,
                 pipeline=None, log=None) -> None:
        self.root = root
        self.up_port = int(up_port)
        self.down_port = int(down_port)
        self.log = log or (lambda m: print(m, flush=True))
        self.stop_event = threading.Event()

        if pipeline is None:
            from compiler.pipeline import Pipeline
            pipeline = Pipeline(root, log=self.log)
        self.pipeline = pipeline

        reader = Reader(os.path.join(root, "data", "compiler_artifacts.jsonl"),
                        os.path.join(root, "data", "compiler_memory.jsonl"))
        self.up = ThreadingHTTPServer(("127.0.0.1", self.up_port),
                                      make_up_handler(pipeline, self.stop_event.set))
        self.down = ThreadingHTTPServer(("127.0.0.1", self.down_port),
                                        make_down_handler(reader))
        self.up.daemon_threads = True
        self.down.daemon_threads = True
        self._t_up: Optional[threading.Thread] = None
        self._t_down: Optional[threading.Thread] = None

    def start(self) -> None:
        self._t_up = threading.Thread(target=self.up.serve_forever,
                                      name="up-8831", daemon=True)
        self._t_down = threading.Thread(target=self.down.serve_forever,
                                        name="down-8841", daemon=True)
        self._t_up.start()
        self._t_down.start()
        self.log("上行走廊（只收指令）  http://127.0.0.1:%d" % self.up_port)
        self.log("下行走廊（只吐结果）  http://127.0.0.1:%d" % self.down_port)

    def wait(self, timeout: Optional[float] = None) -> None:
        self.stop_event.wait(timeout=timeout)

    def stop(self) -> None:
        self.stop_event.set()
        for s in (self.up, self.down):
            try:
                s.shutdown()
                s.server_close()
            except Exception:                                    # noqa: BLE001
                pass
        self.log("双通道已关闭。")


def serve(root: str, up_port: int = 8831, down_port: int = 8841,
          log=None) -> int:
    """阻塞式启动（Ctrl+C 优雅退出）。端口被占用即报错返回，不换端口。"""
    lg = log or (lambda m: print(m, flush=True))
    for port, what in ((up_port, "上行"), (down_port, "下行")):
        if _port_busy(port):
            lg("端口 %d（%s走廊）已被占用 —— 不自动换端口，请先停掉旧实例。" % (port, what))
            return 2
    srv = PairServer(root, up_port, down_port, log=lg)
    srv.start()
    try:
        srv.wait()
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()
    return 0


def _port_busy(port: int) -> bool:
    import socket
    with socket.socket() as s:
        s.settimeout(0.6)
        return s.connect_ex(("127.0.0.1", port)) == 0
