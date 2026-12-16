#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC · 公共类型与错误。

命名纪律（重要）
──────────────
本文件里所有带"叠加 / 相位 / 坍缩"字样的名字，都是**工程命名约定**，
不是物理断言。哪些是定理、哪些是隐喻，见 orthogonality.py 顶部与
docs 的「诚实边界」一节。禁止在注释里把隐喻写成定理。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

__all__ = [
    "RedlineError", "ConfigError", "SacError",
    "Zone", "Phase", "PHASES", "Candidate", "SuperposedState",
]

# 真我裁决之上再无上诉；这几类错误不许被 try/except 吞掉后继续跑
class SacError(Exception):
    """SAC 基础错误。"""


class ConfigError(SacError):
    """配置缺失或自相矛盾。宁可明示残缺，不可伪装齐备。"""


class RedlineError(SacError):
    """触红线：不可逆越权、收发分离违规、红区代裁。必须中断，不许降级继续。"""


class Zone(str, Enum):
    """任务分区。**由代码判定，不由模型自判** —— 见设计文档 §4.2。"""

    RED = "red"        # 不可逆 / 涉他人 / 触宪法 ⇒ 停住等人
    YELLOW = "yellow"  # 多方案取舍 ⇒ 可预授权，但须带默认方案与回滚
    GREEN = "green"    # 可逆 ⇒ 直接执行完再留痕


@dataclass(frozen=True)
class Phase:
    """一个相位 = 一条独立模型接入 + 一个固定立场 + 一个温度。

    「相位」取自波的相位：三个相位在同一议题上**同时**展开，互不看见对方输出。
    这里是命名约定，不是物理叠加。

    正交性靠三件事同时拉开（缺一不可）：
      ① 独立接入：不同 base_url / api_key / 模型（不共用端点）
      ② 固定立场：propose / falsify / observe，写死在系统提示里
      ③ 温度差异：发散度不同，避免同温共振

    ⚠️ 关键约束：`sees_plan=False` 的相位**不得**看到其它相位的输出。
       一旦让极我先读到自我的方案，锚定效应会立刻把两者的错误相关性
       拉上去 —— 那"三张独立票"就只剩一张半。
    """

    key: str
    name: str
    stance: str          # propose / falsify / observe
    temperature: float
    sees_plan: bool      # 是否允许看到其它相位的输出
    duty: str = ""

    @property
    def label(self) -> str:
        return f"{self.name}（{self.stance}）"


# 三相位 —— 唯一真源。界面、提示词、台账全部读它，谁都不许在别处再写一份
# （本项目因"同一概念两处各写一份"烂过两次：版本号四份、角色归属表两份。）
PHASES: dict[str, Phase] = {
    "self": Phase("self", "自我", "propose", 0.7, False,
                  "铺开 ≥2 个互斥方案，每个方案必须附代价与可证伪预期"),
    "ego": Phase("ego", "极我", "falsify", 0.3, False,
                 "独立列出最可能崩塌的前提、反例、最坏情境、不可逆点"),
    "id": Phase("id", "本我", "observe", 0.2, False,
                "执行并只报观测到的事实，不做价值判断、不写建议"),
}


@dataclass
class Candidate:
    """一个相位的一次产出。尚未坍缩，因此**不许**在此阶段互相打分。"""

    role: str
    model: str = ""
    group: str = ""              # 实际用了哪套接入
    text: str = ""
    error: str = ""
    degraded: bool = False       # 本次是不是借了别人的接入
    usage: dict = field(default_factory=dict)
    latency_ms: int = 0

    @property
    def ok(self) -> bool:
        return not self.error and bool(self.text.strip())

    def to_dict(self) -> dict[str, Any]:
        return {"role": self.role, "model": self.model, "group": self.group,
                "degraded": self.degraded, "error": self.error, "text": self.text,
                "latency_ms": self.latency_ms,
                "chars": len(self.text), "usage": self.usage}


@dataclass
class SuperposedState:
    """叠加态：N 个候选并存，尚未做选择。

    这一层的数据结构刻意**没有** score / rank / winner 字段。
    理由：一旦给它打分，就是让某个模型（或某段代码里的隐式偏好）提前坍缩，
    「听讼不偏袒」就破了。打分只在 collapse 里发生，且判定逻辑全部可见。
    """

    task: str
    zone: Zone = Zone.GREEN
    why: list[str] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    E: float = 0.0                       # 有效独立模型数
    orthogonality: dict = field(default_factory=dict)
    degraded: list[str] = field(default_factory=list)

    @property
    def ok_count(self) -> int:
        return sum(1 for c in self.candidates if c.ok)

    @property
    def texts(self) -> list[str]:
        return [c.text for c in self.candidates if c.ok]

    def by_role(self, role: str) -> Candidate | None:
        for c in self.candidates:
            if c.role == role:
                return c
        return None
