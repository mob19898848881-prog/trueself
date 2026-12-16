#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC V2.0 · 序列 CRDT（协同写作的收敛层）。

为什么是 CRDT 而不是 OT / 中心服务器定序
────────────────────────────────────────
协同写作要支撑"上千万客户端海量时间使用"，中心服务器定序（Google Docs / Figma 的
做法）会成单点瓶颈与单点故障（见 R1 取证：Google Docs 单文档硬上限仅 100 并发，
且为厂商政策非工程事实）。CRDT 的卖点是**强最终一致（SEC）**：任意副本在收到同一组
操作后，无需中心协调即收敛到同一状态（Shapiro et al. 2011 [A]；Roh et al. 2011 RGA [A]）。

本实现：RGA 的树形变体（happened-before 序）
─────────────────────────────────────────
每个字符是一个节点，带唯一 id=(lamport, actor)。插入时引用"插入位置之前的那个节点"
作为 parent。线性序 = 对父节点的深度优先遍历（DFS 前序），同父的子节点按 id 排序。
删除 = 墓碑（tombstone），不物理删除，保证收敛。

收敛性论证（可复核）：
  给定任意两个副本收到**同一组** (id, parent, ch) 操作（顺序任意），二者构造的
  (parent, id) 树结构完全相同 ⇒ DFS 前序完全相同 ⇒ 文本完全相同。这不需要任何中心时钟，
  只需因果交付（child 晚于 parent 到达），由 SwarmGossip 的因果缓冲保证。

证据分级：CRDT 收敛理论 = A（Shapiro/RGA 同行评审）。本实现是 A 级理论的工程落地，
不是新理论。
"""
from __future__ import annotations

from dataclasses import dataclass

ROOT = ("__root__", "__root__")


@dataclass
class CrdtNode:
    id: tuple          # (lamport:int, actor:str)
    parent: tuple      # 节点 id 或 ROOT
    ch: str
    deleted: bool = False


@dataclass
class Op:
    """一个协同编辑操作。kind="ins" 插入；kind="del" 墓碑删除。"""
    kind: str
    id: tuple
    parent: tuple
    ch: str = ""


class CollabDoc:
    """一个客户端本地的协同文档副本（序列 CRDT，树形 RGA）。"""

    def __init__(self) -> None:
        self.nodes: dict[tuple, CrdtNode] = {}
        self._pending: list[Op] = []
        self._lamport = 0

    # ── 时钟与 id ────────────────────────────────────────────────────────
    def bump(self, seen: int) -> None:
        if seen > self._lamport:
            self._lamport = seen

    def next_id(self, actor: str) -> tuple:
        self._lamport += 1
        return (self._lamport, actor)

    def last_id(self) -> tuple:
        """当前 DFS 序里"最后一个节点"的 id；空文档返回 ROOT。
        用作插入的 parent ⇒ 语义是"追加到末尾"。"""
        return max(self.nodes) if self.nodes else ROOT

    # ── 操作应用（含因果缓冲）────────────────────────────────────────────
    def apply(self, op: Op) -> None:
        # 因果交付：parent 必须已存在（或就是 ROOT），否则挂起
        if op.kind == "ins" and op.id in self.nodes:
            return  # 幂等：同 id 不重复插入
        if op.parent != ROOT and op.parent not in self.nodes:
            self._pending.append(op)
            return
        if op.kind == "ins":
            self.nodes[op.id] = CrdtNode(op.id, op.parent, op.ch)
        else:  # del：墓碑，且墓碑优先（任一侧标记删除即删除）
            if op.id in self.nodes:
                self.nodes[op.id].deleted = True
        self._drain()

    def _drain(self) -> None:
        changed = True
        while changed:
            changed = False
            still: list[Op] = []
            for op in self._pending:
                if op.parent == ROOT or op.parent in self.nodes:
                    if op.kind == "ins" and op.id not in self.nodes:
                        self.nodes[op.id] = CrdtNode(op.id, op.parent, op.ch)
                    elif op.kind == "del" and op.id in self.nodes:
                        self.nodes[op.id].deleted = True
                    changed = True
                else:
                    still.append(op)
            self._pending = still

    # ── 线性化（DFS 前序）────────────────────────────────────────────────
    def to_text(self) -> str:
        children: dict[tuple, list[tuple]] = {}
        for nid, node in self.nodes.items():
            children.setdefault(node.parent, []).append(nid)
        for k in children:
            children[k].sort(key=lambda x: x)  # 同父子节点按 id 排序（确定性）
        out: list[str] = []

        def dfs(pid: tuple) -> None:
            for cid in children.get(pid, []):
                node = self.nodes[cid]
                if not node.deleted:
                    out.append(node.ch)
                dfs(cid)

        dfs(ROOT)
        return "".join(out)

    # ── 合并（用于离线/弱网重连后全量对账）──────────────────────────────
    def merge(self, other: "CollabDoc") -> None:
        for nid, node in other.nodes.items():
            if nid not in self.nodes:
                self.nodes[nid] = node
            elif node.deleted:
                self.nodes[nid].deleted = True
        for op in other._pending:
            self.apply(op)

    def op_count(self) -> int:
        return len(self.nodes)

    def pending_count(self) -> int:
        return len(self._pending)
