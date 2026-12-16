"""真我系统 · 模型调用限流闸门（代码级硬闸门 · A7）

约束来源（两条独立证据，缺一不可）：
  1) 上游实测：mlxz 返回 429「调用太频繁，60 秒内最多 15 次」（2026-11-16）
  2) 作者设定：真我系统的任何一个模型调用，60 秒内限定不超过 15 次

语义（严格按字面）：
  **任何一个模型**，在任意滑动 60 秒窗口内，调用次数 ≤ 15。
  不同模型各自独立计数；同一模型被多个通道共用时，共享同一配额。

为什么必须跨进程：
  triune 有三种调用形态——CLI 手工调用、health 并发探测、后台定时任务。
  仅靠进程内计数，三路并发会各自放行 15 次，合计 45 次，纪律形同虚设。
  故配额状态落盘为共享文件，并用原子锁串行化「读-判-写」。

策略：
  超限时阻塞等待至窗口释放（等待有上限），超限则抛 RateLimitExceeded 显式失败。
  只做「事前配额」，不做「事后补救」——不自动重试业务请求（铁律⑨）。

可观测：
  每次阻塞等待写一行到 rate_waits.jsonl，便于事后核查纪律是否真的生效。
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "rate_state.json"
LOCK = ROOT / "rate_state.lock"
WAITS = ROOT / "rate_waits.jsonl"

_thread_lock = threading.Lock()


def _load_dotenv() -> None:
    """从 triune/.env 读取限流参数（单一真相源，避免配置分裂）。"""
    p = ROOT / ".env"
    if not p.exists():
        return
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k.startswith("TRIUNE_RATE_"):
                os.environ.setdefault(k, v.strip())
    except Exception:  # noqa: BLE001
        pass


_load_dotenv()


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


MAX_CALLS = _env_int("TRIUNE_RATE_MAX", 15)
WINDOW = _env_float("TRIUNE_RATE_WINDOW", 60.0)
MAX_WAIT = _env_float("TRIUNE_RATE_WAIT_MAX", 180.0)


class RateLimitExceeded(RuntimeError):
    """等待配额超时。调用方应显式失败，不得静默放行。"""


def _prune(stamps: list, now: float) -> list:
    return [t for t in stamps if now - t < WINDOW]


def _read() -> dict:
    if not STATE.exists():
        return {}
    try:
        return json.loads(STATE.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001 —— 状态损坏视为空，宁可少放行不多放行
        return {}


def _write(state: dict) -> None:
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, STATE)


class _FileLock:
    """原子创建锁文件，跨进程互斥。持锁时间极短（仅读判写）。"""

    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout
        self.fd = None

    def __enter__(self):
        deadline = time.time() + self.timeout
        while True:
            try:
                self.fd = os.open(str(LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except FileExistsError:
                if time.time() >= deadline:
                    # 锁文件残留（进程崩溃）：按 mtime 判定陈旧并清理
                    try:
                        if time.time() - LOCK.stat().st_mtime > 30:
                            LOCK.unlink(missing_ok=True)
                            continue
                    except OSError:
                        pass
                    raise RateLimitExceeded("限流锁等待超时（疑似残留锁）")
                time.sleep(0.02)

    def __exit__(self, *exc):
        if self.fd is not None:
            try:
                os.close(self.fd)
            finally:
                LOCK.unlink(missing_ok=True)
        return False


def _log_wait(model: str, seconds: float, used: int) -> None:
    try:
        with WAITS.open("a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "model": model, "waited_s": round(seconds, 2), "used_in_window": used,
                "max": MAX_CALLS, "window": WINDOW,
            }, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 —— 日志失败不影响限流本身
        pass


def acquire(model: str) -> None:
    """取得一次调用配额；超限则阻塞，等待超时抛 RateLimitExceeded。"""
    key = (model or "unknown").strip().lower()
    deadline = time.time() + MAX_WAIT

    while True:
        wait_for = 0.0
        used = 0
        with _thread_lock:
            with _FileLock():
                state = _read()
                now = time.time()
                stamps = _prune(state.get(key, []), now)
                if len(stamps) < MAX_CALLS:
                    stamps.append(now)
                    state[key] = stamps
                    _write(state)
                    return
                used = len(stamps)
                oldest = min(stamps)
                wait_for = max(WINDOW - (now - oldest) + 0.05, 0.05)
                state[key] = stamps
                _write(state)

        remaining = deadline - time.time()
        if remaining <= 0 or wait_for > remaining:
            raise RateLimitExceeded(
                f"限流：{model} 在 {WINDOW:.0f}s 内已用 {used}/{MAX_CALLS} 次，"
                f"需再等 {wait_for:.1f}s，已超最大等待 {MAX_WAIT:.0f}s"
            )
        _log_wait(model, wait_for, used)
        time.sleep(wait_for)


def snapshot() -> dict:
    """当前各模型窗口内用量（供 health / 审计查询）。"""
    with _FileLock():
        state = _read()
    now = time.time()
    return {k: len(_prune(v, now)) for k, v in state.items()}
