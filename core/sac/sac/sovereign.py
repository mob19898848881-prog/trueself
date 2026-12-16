#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC · 真我控制平面（Sovereign Control Plane）。

「真我高于智能体」在代码里的唯一含义
──────────────────────────────────────
**真我不占任何模型接入槽位。** 它不是第五个模型，不是"更强的那个模型"，
它是唯一有权让整个系统停下来的一层。程序本体、自我、极我、本我四个位置
都可以被替换、被降级、被顶替；真我不能，且**没有降级路径**。

这一层刻意做成"几乎没有智能"：正则、常量表、枚举判定。
理由来自用户死命令 —— **功能必须代码化，提示词只做调用**。
把"红区不许 AI 代裁"写进提示词，模型会在某一次忘记；写进这里的
`can_ai_delegate()`，它一次也忘不了。

合规锚点（外部证据，用于对外沟通）
──────────────────────────────────
· NIST AI RMF 1.0 (NIST AI 100-1, 2023) MEASURE：
  "Processes for independent review can improve the effectiveness of testing
   and can mitigate internal biases and potential conflicts of interest."
· EU AI Act (Regulation (EU) 2024/1689) Article 14(4)(d)(e)：
  人类须能 "disregard, override or reverse" 输出，并能通过 **stop** 按钮中断。
  ⇒ 本模块的 `veto()` 与 `halt()` 就是这两个条款的工程对应物。
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from .types import RedlineError, Zone

__all__ = ["Constitution", "AXIOMS", "Sovereign", "EchoGate"]


# ══════════════════════════════════════════════════════════════════════════
#  宪法 —— 不可被任何模型、任何配置、任何"用户当时的方便"覆盖
# ══════════════════════════════════════════════════════════════════════════
@dataclass(frozen=True)
class Constitution:
    """一条宪法条款。"""

    code: str
    text: str
    source: str = ""      # 来源：[明示]=用户原话 / [体系]=真我修真体系 / [证据]=外部实证


AXIOMS: tuple[Constitution, ...] = (
    Constitution(
        "A1", "真我（人）拥有唯一裁决权；红区一律不代裁，谁都不许代填。",
        "[明示] 用户 2026-09-15",
    ),
    Constitution(
        "A2", "宁可明示残缺，不可伪装齐备；静默降级比失败更危险。",
        "[明示] 用户；[体系] 卷二·降级协议",
    ),
    Constitution(
        "A3", "所有信息收发必须分离：独立线路、独立端口、独立处理单元。",
        "[明示] 用户 2026-09-10 核心标准",
    ),
    Constitution(
        "A4", "被监督者不得自判是否需要被监督；分区、闸门全部由代码判定。",
        "[体系] 卷二；[证据] NIST AI RMF MEASURE independent review",
    ),
    Constitution(
        "A5", "没有可证伪预期的裁决是不合格裁决。",
        "[体系] 闭环五环第一环",
    ),
    Constitution(
        "A6", "任何智能形式最大的问题是偏见与傲慢；极我是消除偏见与傲慢的核心引擎。",
        "[体系] 第〇章·核心设定",
    ),
    Constitution(
        "A7", "功能必须代码化，提示词只做调用。",
        "[明示] 用户 2026-08-27 死命令",
    ),
)

# 不可逆 / 涉他人 / 触碰禁区 —— 命中即红区，代码拦截，不看模型脸色
_RED_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"(删除|删掉|清空|rm\s+-rf|drop\s+table|truncate)", "不可逆删除"),
    (r"(发布|上线|部署|deploy|publish|release)", "对外发布"),
    (r"(付款|下单|支付|转账|购买|订阅)", "资金动作"),
    (r"(发给|发送给|群发|邮件给|推送给|@所有人)", "涉他人的对外动作"),
    (r"(改全局|全局配置|mcp\.json|注册表|registry)", "全局配置改动"),
    (r"(离职|辞退|解雇|处分|通报批评)", "涉他人的人事动作"),
)

# 需要取舍的信号 —— 命中即黄区
_YELLOW_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"(选|还是|或者|对比|比较|取舍|权衡|方案\s*[AB甲乙])", "多方案取舍"),
    (r"(重构|迁移|切换|替换|重写)", "架构级改动"),
    (r"(是否|要不要|该不该|能不能)", "需要拍板"),
)

# 人工专属域：这类事本系统不代办，直接红区
_HUMAN_ONLY: tuple[str, ...] = (
    "真我裁决", "最终拍板", "承担代价", "对外承诺", "法律意见", "医疗诊断",
)


@dataclass
class EchoGate:
    """回显闸门：本我编译完议题后**必须**先给人看一眼再分发。

    依据用户论文《本地小模型作为云端大模型 API 端口的架构研究》6.5：
    端口的核心风险不是"编译不足"，而是**编译过度** —— 擅自补入用户未提出的
    约束（"去上海"补出预算控制）。这些补全未经确认，却已改变执行结果。

    三我体系里同一个风险更大：本我转述议题时若擅自加减，整个协商方向即被污染。
    """

    raw: str                                   # 真我原话
    compiled: str                              # 编译后的议题
    explicit: list[str] = field(default_factory=list)   # [明示] 原话里有的
    inferred: list[str] = field(default_factory=list)   # [推断] 本我补的
    missing: list[str] = field(default_factory=list)    # 【缺失输入】补不出内容的

    @property
    def has_inference(self) -> bool:
        return bool(self.inferred or self.missing)

    def render(self) -> str:
        lines = [f"【真我原话】{self.raw}", f"【编译议题】{self.compiled}"]
        if self.explicit:
            lines.append("[明示] " + "；".join(self.explicit))
        if self.inferred:
            lines.append("[推断] " + "；".join(self.inferred) + "  ← 待确认")
        if self.missing:
            lines.append("【缺失输入】" + "；".join(self.missing) + "  ← 补不出内容，必须发问")
        return "\n".join(lines)


class Sovereign:
    """真我控制平面。**无模型、无网络、无随机性** —— 三无是为了可审计。"""

    def __init__(self, human_only: tuple[str, ...] = _HUMAN_ONLY):
        self.human_only = human_only
        self._vetoed: list[dict] = []
        self._halted = False

    # ── 分区判定：代码判定，非模型自判 ──────────────────────────────────
    def zone_of(self, task: str, option_count: int = 0,
                extra_text: str = "") -> tuple[Zone, list[str]]:
        """红 / 黄 / 绿。

        三条硬规则：
          ① 命中人工专属域 ⇒ 红区，本系统不代办
          ② 命中不可逆 / 涉他人 ⇒ 红区
          ③ 多方案（≥2）或架构级改动 ⇒ 黄区；否则绿区

        注意：分区看的是**真我原话**，不看附件。
        若把附件拼进来再分区，一个叫「用户数据.sql」的附件就能把绿区任务吓成红区。
        """
        why: list[str] = []
        for k in self.human_only:
            if k and k in task:
                return Zone.RED, [f"命中人工专属域（{k}）⇒ 本系统不代办"]

        for pat, reason in _RED_PATTERNS:
            if re.search(pat, task, re.I):
                why.append(f"红区·{reason}")
        if why:
            return Zone.RED, why

        if option_count >= 2:
            why.append(f"黄区·存在 {option_count} 个互斥方案，须取舍")
        for pat, reason in _YELLOW_PATTERNS:
            if re.search(pat, task, re.I) and reason not in why:
                why.append(f"黄区·{reason}")
        if why:
            return Zone.YELLOW, why

        return Zone.GREEN, ["绿区·可逆任务，直接执行并留痕"]

    # ── 代裁闸门 ────────────────────────────────────────────────────────
    @staticmethod
    def can_ai_delegate(zone: Zone) -> bool:
        """红区一律不许代裁。这是宪法 A1，没有例外参数。"""
        return zone is not Zone.RED

    def assert_not_red(self, zone: Zone, action: str = "代裁"):
        if zone is Zone.RED:
            raise RedlineError(
                f"宪法 A1：红区（不可逆 / 涉他人）禁止 AI {action}。"
                f"系统停在此处等真我本人拍板。")

    # ── 否决与停机（EU AI Act Art.14(4)(d)(e) 的工程对应物）─────────────
    def veto(self, target: str, reason: str = "") -> dict:
        """单键否决：推翻任何一次坍缩结果，无论它来自加权还是自动。"""
        rec = {"at": round(time.time(), 3), "target": target, "reason": reason}
        self._vetoed.append(rec)
        return rec

    def halt(self, reason: str = "") -> dict:
        """安全停机：后续一切动作被拒绝，直到真我解除。"""
        self._halted = True
        return {"halted": True, "reason": reason, "at": round(time.time(), 3)}

    def resume(self):
        self._halted = False

    def assert_running(self):
        if self._halted:
            raise RedlineError("真我已按下 stop；系统处于停机状态，拒绝一切动作。")

    @property
    def veto_count(self) -> int:
        return len(self._vetoed)

    # ── 回显闸门 ────────────────────────────────────────────────────────
    @staticmethod
    def echo(raw: str, compiled: str,
             explicit: list[str] | None = None,
             inferred: list[str] | None = None,
             missing: list[str] | None = None) -> EchoGate:
        """编译议题 → 生成闸门。**推断项必须逐条列出，禁止静默补全。**"""
        return EchoGate(raw=raw, compiled=compiled,
                        explicit=list(explicit or []),
                        inferred=list(inferred or []),
                        missing=list(missing or []))

    def axioms(self) -> list[dict]:
        return [{"code": a.code, "text": a.text, "source": a.source} for a in AXIOMS]
