#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC · 持续存在层 · 常驻守护进程（Sentinel）。

它解决的是《AGI 意识体》P1 判定里那句「每次会话结束即状态归零」——
让状态、记忆、台账在会话之间**不归零**，并且让"是否还活着"这件事可观测。

收发分离（宪法 A3 / 用户 2026-09-10 核心标准）在本层是**真端口**，不是概念：

    ┌── 上行 8811 ── 只收指令（POST）── 独立 HTTPServer 实例 ──┐
    │   /heartbeat  /remember  /invalidate  /halt  /resume     │
    └──────────────────────────────────────────────────────────┘
    ┌── 下行 8821 ── 只吐结果（GET） ── 独立 HTTPServer 实例 ──┐
    │   /status  /greeting  /recall  /recent  /axioms  /beats  │
    └──────────────────────────────────────────────────────────┘

两侧是**两个独立进程内服务对象、两条独立监听、两个独立处理线程**——
任一侧挂掉不拖死另一侧；在上行通道上 GET、或在下行通道上 POST，
一律 405 + 写红线日志（不是警告，是留痕）。

状态机：ALIVE →（真我停机）→ HALTED →（真我恢复）→ ALIVE
    任何组件缺失（如台账不可写）→ DEGRADED，且**三处明示**
    （状态字段 / 事件日志 / 对外文本），符合宪法 A2。

零第三方依赖。只监听 127.0.0.1，数据不出本机。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from exist.constitution_exist import AXIOMS_EXIST          # noqa: E402
from exist.greeting import build_greeting                  # noqa: E402
from exist.memory import Memory, now_iso                   # noqa: E402

UP_PORT = 8811      # 上行：只收指令
DOWN_PORT = 8821    # 下行：只吐结果
DEFAULT_TICK = 60   # 心跳间隔（秒）
HOST = "127.0.0.1"


def spawn_sentinel(root: str | None = None, tick: int = DEFAULT_TICK) -> int | None:
    """拉起一个脱离父进程的守护实例（单源真相：MCP 与云端镜像都调这里）。

    无窗口优先（pythonw），回退到当前解释器 + CREATE_NO_WINDOW。
    失败返回 None，由调用方明示 DEGRADED —— 绝不假装拉起了。
    """
    import subprocess
    root = root or _ROOT
    exe = sys.executable
    pw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    CREATE_NO_WINDOW = 0x08000000
    DETACHED = 0x00000008 | 0x00000200
    for prog, flags in ((pw, 0), (exe, CREATE_NO_WINDOW)):
        if not os.path.exists(prog):
            continue
        try:
            p = subprocess.Popen(
                [prog, os.path.join(root, "exist", "sentinel.py"),
                 "--tick", str(tick)], cwd=root,
                creationflags=flags | DETACHED, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                close_fds=True)
            return p.pid
        except Exception:
            continue
    return None


def _default_data_dir() -> str:
    return os.path.join(_ROOT, "data")


def _human(seconds: float) -> str:
    s = int(seconds)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    parts = []
    if d:
        parts.append(f"{d}天")
    if h:
        parts.append(f"{h}小时")
    if m:
        parts.append(f"{m}分")
    parts.append(f"{s}秒")
    return "".join(parts)


class Sentinel:
    """持续存在守护：记忆 + 心跳 + 状态机 + 双端口收发分离。"""

    def __init__(self, data_dir: str | None = None, *,
                 up_port: int = UP_PORT, down_port: int = DOWN_PORT,
                 tick: int = DEFAULT_TICK) -> None:
        self.data_dir = data_dir or _default_data_dir()
        os.makedirs(self.data_dir, exist_ok=True)
        self.up_port, self.down_port, self.tick = up_port, down_port, tick
        self.memory = Memory(os.path.join(self.data_dir, "memory.jsonl"))
        self.heartbeat_path = os.path.join(self.data_dir, "heartbeat.jsonl")
        self.redline_path = os.path.join(self.data_dir, "redline.jsonl")
        self.pid_path = os.path.join(self.data_dir, "sentinel.pid")
        self.lock = threading.RLock()
        self.boot_at = time.time()
        self.last_tick = self.boot_at
        self.state = "ALIVE"
        self.degraded: list[str] = []
        self.beats = 0
        self.external_beats = 0
        self.events: list[dict] = []
        self._up: ThreadingHTTPServer | None = None
        self._down: ThreadingHTTPServer | None = None
        self.up_actual: int = up_port      # serve() 后更新为实际端口
        self.down_actual: int = down_port

    # ── 事件日志（只追加）───────────────────────────────────────────────
    def _say(self, msg: str) -> None:
        """守护进程可能在无控制台环境（pythonw）下运行 —— 输出一律兜底到日志。

        教训（2026-09-20 实测）：pythonw 下 sys.stdout 为 None，直接 print 会抛
        AttributeError 并把整个守护进程带崩。常驻进程不得依赖 stdout 存活。
        """
        try:
            print(msg, flush=True)
        except Exception:
            pass
        try:
            with open(os.path.join(self.data_dir, "sentinel.log"), "a",
                      encoding="utf-8") as f:
                f.write(f"{now_iso()} {msg}\n")
        except Exception:
            pass

    def _log(self, kind: str, **kw) -> None:
        rec = {"ts": now_iso(), "kind": kind, **kw}
        with self.lock:
            self.events.append(rec)
            try:
                with open(self.heartbeat_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            except OSError as e:
                self.degraded.append(f"心跳日志不可写：{e}")
                self.state = "DEGRADED"

    def _redline(self, why: str, **kw) -> None:
        rec = {"ts": now_iso(), "why": why, **kw}
        with self.lock:
            try:
                with open(self.redline_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            except OSError:
                pass
        self._log("redline", why=why)

    # ── 心跳 ─────────────────────────────────────────────────────────────
    def beat(self, who: str = "self", note: str = "") -> dict:
        with self.lock:
            self.beats += 1
            if who != "self":
                self.external_beats += 1
            self.last_tick = time.time()
            self._log("beat", who=who, note=note, state=self.state,
                      beats=self.beats)
            return self.status()

    def _ticker(self) -> None:
        while True:
            time.sleep(self.tick)
            try:
                self.beat("self", "tick")
            except Exception as e:                       # 心跳线程不许死
                self.degraded.append(f"心跳异常：{e}")
                self.state = "DEGRADED"
            # GoV 宿主观测（2026-11-16）：由心跳驱动，到点才采集（默认 300s）。
            # 独立异常域——观测失败只写日志，绝不拖累心跳（A2 不伪装，A4 不越界）。
            try:
                import sys as _sys
                import os as _os
                _sac_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
                if _sac_root not in _sys.path:
                    _sys.path.insert(0, _sac_root)
                from governance import hook as _gov
                _gov.tick_all()
            except Exception as e:                       # 观测失败不许拖累心跳
                try:
                    self._log("gov_error",
                              error=f"{type(e).__name__}: {str(e)[:160]}")
                except Exception:
                    pass

    # ── 状态 ─────────────────────────────────────────────────────────────
    def status(self) -> dict:
        with self.lock:
            up = time.time() - self.boot_at
            stale = time.time() - self.last_tick
            state = self.state
            if state != "HALTED" and stale > self.tick * 3:
                state = "DEGRADED"
            return {
                "state": state,
                "degraded": list(self.degraded),
                "boot_at_iso": now_iso(),
                "uptime_sec": round(up, 1),
                "uptime_human": _human(up),
                "last_beat_ago_sec": round(stale, 1),
                "beats": self.beats,
                "external_beats": self.external_beats,
                "tick_sec": self.tick,
                "ports": {"up": self.up_actual, "down": self.down_actual},
                "memory": self.memory.stats(),
                "axiom_count": len(AXIOMS_EXIST),
                "host": HOST,
            }

    def greeting(self) -> dict:
        return build_greeting(self.status(), self.memory.recent(3),
                              [], axioms=AXIOMS_EXIST)

    # ── 真我控制平面（停机 / 恢复）──────────────────────────────────────
    def halt(self, reason: str = "") -> dict:
        self.state = "HALTED"
        self._log("halt", reason=reason)
        return self.status()

    def resume(self, reason: str = "") -> dict:
        self.state = "ALIVE"
        self.degraded = []
        self._log("resume", reason=reason)
        return self.status()

    # ── 服务 ─────────────────────────────────────────────────────────────
    def _make_handler(self, direction: str):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "SAC-EXIST/0.1"

            def log_message(self, *a):      # 静音默认日志，避免刷屏
                pass

            def _send(self, code: int, obj: dict) -> None:
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _body(self) -> dict:
                n = int(self.headers.get("Content-Length") or 0)
                if not n:
                    return {}
                try:
                    return json.loads(self.rfile.read(n).decode("utf-8"))
                except Exception:
                    return {}

            def _guard(self, want: str) -> bool:
                """方向守卫：按方向切，不按环节名切。违规即红线留痕。"""
                if self.command != want:
                    outer._redline(
                        f"收发分离违规：{direction} 端口收到 {self.command}",
                        path=self.path)
                    self._send(405, {"error": "direction_violation",
                                     "detail": f"{direction} 通道只接受 {want}"})
                    return False
                return True

            # ── 上行 ────────────────────────────────────────────────────
            def do_POST(self):
                if direction != "up":
                    outer._redline("收发分离违规：下行通道收到 POST", path=self.path)
                    return self._send(405, {"error": "direction_violation",
                                            "detail": "下行通道只接受 GET"})
                if not self._guard("POST"):
                    return
                b = self._body()
                path = urlparse(self.path).path
                if outer.state == "HALTED" and path != "/resume":
                    return self._send(409, {"error": "halted",
                                            "detail": "处于停机态，仅接受 /resume"})
                try:
                    if path == "/heartbeat":
                        out = outer.beat(b.get("who", "peer"), b.get("note", ""))
                    elif path == "/remember":
                        item = outer.memory.remember(
                            b.get("text", ""), key=b.get("key", ""),
                            source=b.get("source", ""),
                            source_type=b.get("source_type", "none"),
                            tags=b.get("tags", []), zone=b.get("zone", "green"),
                            valid_from=b.get("valid_from", ""),
                            valid_to=b.get("valid_to", ""))
                        outer.beat("peer", f"remember #{item.serial}")
                        out = {"ok": True, "item": item.to_dict()}
                    elif path == "/invalidate":
                        item = outer.memory.invalidate(int(b["serial"]),
                                                       b.get("reason", ""))
                        out = {"ok": True, "item": item.to_dict()}
                    elif path == "/halt":
                        out = outer.halt(b.get("reason", ""))
                    elif path == "/resume":
                        out = outer.resume(b.get("reason", ""))
                    else:
                        return self._send(404, {"error": "unknown_up_path",
                                                "path": path})
                except Exception as e:
                    return self._send(400, {"error": type(e).__name__,
                                            "detail": str(e)})
                self._send(200, out)

            def do_GET(self):
                if direction == "up":
                    outer._redline("收发分离违规：上行通道收到 GET", path=self.path)
                    return self._send(405, {"error": "direction_violation",
                                            "detail": "上行通道只接受 POST"})
                if not self._guard("GET"):
                    return
                q = parse_qs(urlparse(self.path).query)
                path = urlparse(self.path).path

                def one(k, d=""):
                    return (q.get(k) or [d])[0]
                try:
                    if path == "/status":
                        out = outer.status()
                    elif path == "/greeting":
                        out = outer.greeting()
                    elif path == "/recall":
                        out = outer.memory.recall(
                            one("q"), int(one("k", "8"))).to_dict()
                        out["state"] = outer.state
                    elif path == "/recent":
                        out = {"items": [m.to_dict() for m in
                                         outer.memory.recent(int(one("n", "5")))]}
                    elif path == "/axioms":
                        out = {"axioms": [{"code": a.code, "text": a.text,
                                           "source": a.source}
                                          for a in AXIOMS_EXIST]}
                    elif path == "/beats":
                        n = int(one("n", "10"))
                        rows = []
                        if os.path.exists(outer.heartbeat_path):
                            with open(outer.heartbeat_path, encoding="utf-8") as f:
                                rows = [json.loads(l) for l in f if l.strip()][-n:]
                        out = {"beats": rows}
                    else:
                        return self._send(404, {"error": "unknown_down_path",
                                                "path": path})
                except Exception as e:
                    return self._send(400, {"error": type(e).__name__,
                                            "detail": str(e)})
                self._send(200, out)

        return Handler

    def serve(self, block: bool = True) -> None:
        ThreadingHTTPServer.allow_reuse_address = True
        try:
            self._up = ThreadingHTTPServer((HOST, self.up_port),
                                           self._make_handler("up"))
            self._down = ThreadingHTTPServer((HOST, self.down_port),
                                             self._make_handler("down"))
        except Exception as e:
            self._say(f"[SAC-EXIST] 端口绑定失败：{e}")
            self._log("boot_error", error=f"{type(e).__name__}: {e}")
            raise
        self._up.daemon_threads = True
        self._down.daemon_threads = True
        # 端口传 0 时由内核分配，对外暴露实际端口（自检要用）
        self.up_actual = self._up.server_address[1]
        self.down_actual = self._down.server_address[1]
        with open(self.pid_path, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        self._log("boot", pid=os.getpid(), up=self.up_port, down=self.down_port,
                  tick=self.tick)
        threading.Thread(target=self._up.serve_forever,
                         kwargs={"poll_interval": 0.2},
                         name="sac-up", daemon=True).start()
        threading.Thread(target=self._down.serve_forever,
                         kwargs={"poll_interval": 0.2},
                         name="sac-down", daemon=True).start()
        self._say(f"[SAC-EXIST] 上行 {HOST}:{self.up_actual} / "
                  f"下行 {HOST}:{self.down_actual} / 心跳 {self.tick}s / "
                  f"data={self.data_dir}")
        if block:
            threading.Thread(target=self._ticker, name="sac-tick",
                             daemon=True).start()
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                self.shutdown()

    def shutdown(self) -> None:
        self._log("shutdown", reason="interrupt")
        for srv in (self._up, self._down):
            if srv:
                srv.shutdown()
                srv.server_close()


def main() -> int:
    ap = argparse.ArgumentParser(description="SAC 持续存在守护进程")
    ap.add_argument("--data", default=_default_data_dir())
    ap.add_argument("--up", type=int, default=UP_PORT)
    ap.add_argument("--down", type=int, default=DOWN_PORT)
    ap.add_argument("--tick", type=int, default=DEFAULT_TICK)
    a = ap.parse_args()
    # 后台/无控制台启动时 sys.stdout 可能为 None，reconfigure 失败不应导致进程退出
    try:
        if sys.stdout is not None:
            sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        Sentinel(a.data, up_port=a.up, down_port=a.down, tick=a.tick).serve()
    except Exception as e:
        # 后台启动时将致命错误写入日志，便于排查
        try:
            with open(os.path.join(_default_data_dir(), "sentinel_fatal.log"), "a",
                      encoding="utf-8") as f:
                f.write(f"{now_iso()} FATAL: {type(e).__name__}: {e}\n")
        except Exception:
            pass
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
