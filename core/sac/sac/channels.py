#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC · 收发分离（核心标准，最高优先级）。

铁律原文（用户 2026-09-10）：
    **发送（上行/请求）与接收（下行/响应）必须走独立线路、独立端口、
    独立处理单元，严禁共用一条链路。**

判定方法：**按方向切，不按环节名切。**
凡是"发出去"的走上行链路，"收回来"的走下行链路，两者不得复用同一个
端口 / 进程 / 模型 / 缓冲区。

TriHive v0.8.0 只有一对端口（7789 / 7790）。SAC 是三相位并行，
所以是**三对**：每个相位一条上行、一条下行，共 6 个端口，互不相同。
装配时若发现任何两个端口相同，直接抛红线 —— 这是硬检查，不是警告。

为什么不让一个队列干两件事
──────────────────────────
① 任一侧积压会拖死另一侧（历史事故：发送端排队时接收端也堵住）；
② 接收端体量问题：下行要扛模型返回的整段正文（数千字），
   上行只发短指令（数百字）。同一缓冲区必然互相挤占；
③ 一旦共用，事后无法归因"这条结果是哪条请求回来的"。
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field

from .types import RedlineError

__all__ = ["UP", "DOWN", "Envelope", "Channel", "ChannelPair", "Bus", "MAX_INLINE_BODY"]

UP, DOWN = "uplink", "downlink"

# 轻量处理单元扛得住的上限。超了必须改走对象存储拿 URL，不许静默截断。
MAX_INLINE_BODY = 64 * 1024

# 三相位端口基址。上行 / 下行各占一段，永不相交。
UP_BASE = 7781
DOWN_BASE = 7791


@dataclass
class Envelope:
    id: str
    direction: str
    kind: str
    payload: dict
    size: int
    at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {"id": self.id, "direction": self.direction, "kind": self.kind,
                "size": self.size, "at": round(self.at, 3)}


class Channel:
    """单向通道。direction 一旦定死，反向调用即触红线。"""

    def __init__(self, name: str, direction: str, port: int, capacity: int = 4096):
        if direction not in (UP, DOWN):
            raise ValueError("direction 必须是 uplink/downlink")
        self.name = name
        self.direction = direction
        self.port = port
        self._q: queue.Queue = queue.Queue(maxsize=capacity)
        self._dropped = 0
        self._sent = 0
        self._lock = threading.Lock()

    def _assert_dir(self, want: str, action: str):
        if self.direction != want:
            raise RedlineError(
                f"收发分离违规：试图在 `{self.name}`({self.direction}) 上做 {action}。"
                f"上行 {UP_BASE}段 / 下行 {DOWN_BASE}段 必须各自独立端口与队列。")

    @property
    def is_uplink(self) -> bool:
        return self.direction == UP

    def put_command(self, kind: str, payload: dict, ident: str = "") -> Envelope:
        """投递**指令**。只允许上行通道 —— 下行通道上发指令立即触红线。"""
        return self._emit(UP, "投递指令", kind, payload, ident)

    def put_result(self, kind: str, payload: dict, ident: str = "") -> Envelope:
        """投递**观测/结果**。只允许下行通道 —— 上行通道上收结果立即触红线。"""
        return self._emit(DOWN, "投递观测结果", kind, payload, ident)

    def _emit(self, want: str, action: str, kind: str, payload: dict,
              ident: str) -> Envelope:
        # 方向守卫 —— 这是「收发分离」真正被强制执行的地方。
        # 按方向切：指令只能往上行走，结果只能往下行走，反过来就是红线。
        self._assert_dir(want, action)
        body = str(payload)
        if len(body) > MAX_INLINE_BODY:
            self._dropped += 1
            raise RedlineError(
                f"{self.name} 载荷 {len(body)} 字节 > 上限 {MAX_INLINE_BODY}。"
                f"请改走对象存储传 URL —— **绝不静默截断**（截断等于伪造结果）。")
        env = Envelope(id=ident or f"{self.name}-{self._sent}", direction=self.direction,
                       kind=kind, payload=payload, size=len(body))
        with self._lock:
            self._sent += 1
            self._q.put(env, block=False)
        return env

    def take(self, timeout: float = 0.0) -> Envelope | None:
        """取件：上行侧取走指令，下行侧拉取结果。**各自取各自方向的东西。**"""
        self._assert_dir(UP if self.is_uplink else DOWN,
                         "取走指令" if self.is_uplink else "拉取结果")
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def reverse_call(self):
        """显式反向调用 —— 永远是红线。留着它是为了测试方向守卫真的会拦。"""
        self._assert_dir(DOWN if self.is_uplink else UP, "反向调用")

    @property
    def dropped(self) -> int:
        return self._dropped

    def stats(self) -> dict:
        return {"name": self.name, "direction": self.direction, "port": self.port,
                "sent": self._sent, "pending": self._q.qsize(), "dropped": self._dropped}


class ChannelPair:
    """一个相位的一对独立通道。"""

    def __init__(self, role: str, up_port: int, down_port: int):
        if up_port == down_port:
            raise RedlineError(f"{role}: 上行与下行端口不得相同（{up_port}）")
        self.role = role
        self.up = Channel(f"{role}.up", UP, up_port)
        self.down = Channel(f"{role}.down", DOWN, down_port)

    def stats(self) -> dict:
        return {"role": self.role, "uplink": self.up.stats(), "downlink": self.down.stats()}


class Bus:
    """三相位 × 收发分离的总线。装配时校验端口全局唯一。"""

    def __init__(self, roles: tuple[str, ...] = ("self", "ego", "id")):
        self._pairs: dict[str, ChannelPair] = {}
        seen: dict[int, str] = {}
        for i, r in enumerate(roles):
            up, down = UP_BASE + i, DOWN_BASE + i
            for p, tag in ((up, f"{r}.up"), (down, f"{r}.down")):
                if p in seen:
                    raise RedlineError(f"端口冲突：{p} 已被 {seen[p]} 占用，又要给 {tag}")
                seen[p] = tag
            self._pairs[r] = ChannelPair(r, up, down)
        self._seen = seen

    def pair(self, role: str) -> ChannelPair:
        if role not in self._pairs:
            raise RedlineError(f"未知相位: {role}")
        return self._pairs[role]

    def ports(self) -> dict[str, dict[str, int]]:
        return {r: {"uplink": p.up.port, "downlink": p.down.port}
                for r, p in self._pairs.items()}

    def check(self) -> list[str]:
        """四项不变式自检，返回问题清单（空 = 通过）。"""
        problems = []
        ups, downs = set(), set()
        for r, p in self._pairs.items():
            ups.add(p.up.port)
            downs.add(p.down.port)
            if p.up.port == p.down.port:
                problems.append(f"{r}: 收发端口相同")
            if not p.up.is_uplink or p.down.is_uplink:
                problems.append(f"{r}: 方向装反")
        if ups & downs:
            problems.append(f"上行端口段与下行端口段相交: {sorted(ups & downs)}")
        if len(ups) != len(self._pairs) or len(downs) != len(self._pairs):
            problems.append("存在端口重复分配")
        return problems

    def stats(self) -> dict:
        return {r: p.stats() for r, p in self._pairs.items()}
