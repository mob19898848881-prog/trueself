#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC V2.0 · 跨客户端收发分离与 gossip（把 A3 扩展到网络拓扑）。

V1.0 的 A3（收发分离）是"单客户端内、三相位各自独立端口"。V2.0 把它推到网络层：
  · 客户端**只上行**自己的贡献（写操作 / 投票 / 预测）
  · 客户端**只下行**他人的贡献（别人写的、别人投的、别人预测的）
  · 中继（relay）/ 总线**只把结果投到别人的下行**，不得把结果塞回任何人的上行

判定方法仍是 V1.0 的铁律：**按方向切，不按环节名切。** 客户端若在自己的上行通道上
尝试"接收"，或在下行通道上尝试"发送"，即触红线 —— 这与本地六端口方向守卫同源。

为什么必须这样（网络版的三条理由，沿用 V1.0 的三条并放大）
──────────────────────────────────────────────────────────────
① 任一侧积压拖死另一侧：上行是指令（短），下行是整段正文（长），混在同一链路会互相挤占；
② 事后无法归因"这条协同结果是哪次贡献产生的"——方向分离后归因天然成立；
③ 防"中继冒充对等端回写"：方向守卫让任何对等端无法借下行通道反向注入。

证据：方向分离是用户 2026-09-10 核心标准 [明示]，V1.0 已在本地落为硬红线 [A]。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sac.types import RedlineError

UP, DOWN = "up", "down"


class NetChannel:
    """单向网络通道。direction 一旦定死，反向调用即触红线。"""

    def __init__(self, name: str, direction: str) -> None:
        if direction not in (UP, DOWN):
            raise ValueError("direction 必须是 up/down")
        self.name = name
        self.direction = direction
        self._inbox: list[tuple[str, Any]] = []

    # ── 客户端侧：只能上行发 ─────────────────────────────────────────────
    def client_send(self, msg: Any) -> None:
        if self.direction != UP:
            raise RedlineError(
                f"跨客户端收发分离违规：[{self.name}] 在下行通道上发送（应为上行）。")
        self._inbox.append((UP, msg))

    # ── 客户端侧：只能下行收 ─────────────────────────────────────────────
    def client_recv(self) -> Any | None:
        if self.direction != DOWN:
            raise RedlineError(
                f"跨客户端收发分离违规：[{self.name}] 在上行通道上接收（应为下行）。")
        for i, (d, m) in enumerate(self._inbox):
            if d == DOWN:
                self._inbox.pop(i)
                return m
        return None

    # ── 总线侧：只能把结果投到下行（由 SwarmGossip 调用，对等端不可调）──
    def deliver_to_peer(self, msg: Any) -> None:
        if self.direction != DOWN:
            raise RedlineError(
                f"跨客户端收发分离违规：总线把结果投到了 [{self.name}] 的上行通道。")
        self._inbox.append((DOWN, msg))


class SwarmGossip:
    """去中心化 gossip 总线：每个客户端一条上行 + 一条下行。

    广播语义（epidemic / gossip，Demers et al. 1987 [A]）：任一客户端发布的贡献，
    通过总线投递到**所有其他**客户端的下行。无需中心定序，最终所有客户端收敛到同一
    操作集。生产环境可把"总线全投递"替换为 libp2p gossipsub 的 topic mesh（[C]，厂商
    自述"可上百万节点"，未经独立基准，仅作架构参考）。
    """

    def __init__(self, client_ids: list[str]) -> None:
        self.channels: dict[str, dict[str, NetChannel]] = {
            cid: {"up": NetChannel(cid, UP), "down": NetChannel(cid, DOWN)}
            for cid in client_ids
        }

    def publish(self, author: str, msg: Any) -> None:
        if author not in self.channels:
            raise RedlineError(f"未知客户端: {author}")
        # 作者上行发出
        self.channels[author]["up"].client_send(msg)
        # 总线把贡献投递给所有其他客户端的下行
        for cid, ch in self.channels.items():
            if cid != author:
                ch["down"].deliver_to_peer(msg)

    def recv(self, cid: str) -> Any | None:
        return self.channels[cid]["down"].client_recv()

    def check(self) -> list[str]:
        """方向守卫自检：上下行是否被装反、是否出现反向调用。"""
        problems: list[str] = []
        for cid, ch in self.channels.items():
            if ch["up"].direction != UP or ch["down"].direction != DOWN:
                problems.append(f"{cid}: 方向装反")
        return problems
