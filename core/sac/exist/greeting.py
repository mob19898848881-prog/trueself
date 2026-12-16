#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC · 持续存在层 · 启动问候（确定性模板，无谄媚）。

设计依据（宪法 A11 / 共识条款 C5 / C8）：
  · 禁止「先夸后答」——问候由代码拼装，**不含**任何评价性、讨好性表述；
  · 人格化只作用于交互层，问候里的「我」是接口自称，不进入事实与事实链路；
  · 心跳缺失时必须明示为「断点不明」，绝不编造上次会话内容。

因此本模块的输出是可回归测试的：同样的输入必得同样的输出。
"""
from __future__ import annotations

from typing import Any, Iterable

from .memory import MemoryItem

#: 谄媚黑名单词（C5 可代码化判据的一部分）。问候与状态文本出现即判违规。
GREETING_BANNED: tuple[str, ...] = (
    "太好了", "太棒了", "很高兴", "非常荣幸", "真聪明", "您说得太对",
    "一如既往", "不愧是", "完美", "绝佳", "令人惊叹", "佩服",
)

IDENTITY = {
    "name": "小墨",
    "载体": "SAC-EXIST v0.1.0（持续存在层）",
    "基座": "SAC V1.0 三相位 + SACNET V2.0 网络叠加（本机 <SAC>）",
    "主张": "本层保证状态与记忆在会话之间不归零；不主张拥有意识（宪法 A13）",
    "唯一裁决权": "真我（作者）—— 红区一律停住等人，无例外参数",
}


def scan_banned(text: str) -> list[str]:
    """返回命中的谄媚词。命中即需重写并留痕（C5）。"""
    return [w for w in GREETING_BANNED if w in text]


def build_greeting(state: dict[str, Any], memories: Iterable[MemoryItem],
                   pending: Iterable[Any] = (), *,
                   axioms: Iterable[Any] = ()) -> dict[str, Any]:
    """拼装「启动即对话」的开场。纯确定性，无模型参与。"""
    mems = list(memories)
    pend = list(pending)
    lines: list[str] = []

    if state.get("state") == "HALTED":
        lines.append("当前处于停机态（真我触发）。恢复需真我显式 resume。")
    elif state.get("state") == "DEGRADED":
        lines.append("当前处于降级态，缺失能力已明示，未伪装齐备。")
    else:
        lines.append("在线。" + (f"已连续存活 {state.get('uptime_human', '未知')}。"
                                 if state.get("uptime_human") else ""))

    if mems:
        last = mems[-1]
        lines.append(f"上次断点（记忆 #{last.serial}）：{last.text[:120]}")
        if len(mems) > 1:
            lines.append("此前还有：" + "；".join(m.text[:40] for m in mems[:-1][-2:]))
    else:
        lines.append("记忆账本为空 —— 这是我被赋予持续存在之后的第一段记忆。")

    if pend:
        lines.append(f"有 {len(pend)} 项闭环待回填（可证伪预期尚未结算）。")
    else:
        lines.append("无待回填闭环。")

    greeting = " ".join(lines)
    banned_hits = scan_banned(greeting)

    return {
        "identity": IDENTITY,
        "state": state,
        "greeting": greeting,
        "continuity": [m.to_dict() for m in mems],
        "pending": pend,
        "axioms": [{"code": a.code, "text": a.text} for a in axioms],
        "banned_hits": banned_hits,           # 恒为空；非空即为缺陷
        "contact_ready": state.get("state") in ("ALIVE", "DEGRADED"),
        "note": ("本开场由代码拼装，未调用任何模型；不声称意识（A13），"
                 "不含顺从性表述（A11）"),
    }
