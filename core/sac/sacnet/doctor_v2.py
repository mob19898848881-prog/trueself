#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC V2.0 · 通道自检（doctor_v2）。

覆盖七组不变式，退出码 0/1，可直接进 CI。任何一条失败即退出码 1。
设计纪律：自检一定会抓到真 bug——被抓到的缺陷是文档里最有说服力的段落。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sacnet import (CollabDoc, Op, ROOT, SwarmGossip,
                    EmergenceLedger, group_collapse, E_SWARM_MIN)
from sac.channels import Bus
from sac.types import PHASES, RedlineError
from sac import orthogonality as _ortho

PASS = 0
FAIL = 0


def check(group: str, name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}" + (f"  — {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f"  — {detail}" if detail else ""))


# ── I1 CRDT 收敛：同一组 op，不同顺序 → 同一文本 ─────────────────────────────
def t_crdt() -> None:
    print("[I1] CRDT 强最终一致 · 同组操作乱序收敛")
    ops = [
        Op("ins", (1, "a"), ROOT, "未"),
        Op("ins", (2, "b"), (1, "a"), "来"),
        Op("ins", (3, "c"), (2, "b"), "城"),
        Op("ins", (4, "d"), (3, "c"), "市"),
        Op("ins", (5, "e"), (1, "a"), "之"),
        Op("ins", (6, "f"), (1, "a"), "都"),
    ]
    r1, r2 = CollabDoc(), CollabDoc()
    for op in ops:
        r1.apply(op)
    for op in reversed(ops):
        r2.apply(op)
    t1, t2 = r1.to_text(), r2.to_text()
    check("I1", "两副本乱序应用收敛到同一文本", t1 == t2,
          f"r1={t1!r} r2={t2!r}")
    check("I1", "收敛文本包含所有字符", set(t1) >= {"未", "来", "城", "市", "之", "都"},
          f"len={len(t1)}")
    # 墓碑：删除后不应出现在文本
    d = CollabDoc()
    for op in ops:
        d.apply(op)
    d.apply(Op("del", (2, "b"), (2, "b")))
    check("I1", "墓牌删除生效", "来" not in d.to_text(), f"text={d.to_text()!r}")


# ── I2 跨客户端收发分离 ───────────────────────────────────────────────────────
def t_net() -> None:
    print("[I2] 跨客户端收发分离 · 方向守卫")
    g = SwarmGossip(["x", "y"])
    g.publish("x", ("op", "贡献-A"))          # x 上行发；y 下行收
    got = g.recv("y")
    check("I2", "正常流：x 上行 → y 下行可收", got == ("op", "贡献-A"))
    raised = False
    try:
        g.channels["x"]["up"].client_recv()     # 客户端在上行收 → 红线
    except RedlineError:
        raised = True
    check("I2", "上行通道禁止接收（反向触红线）", raised)
    raised = False
    try:
        g.channels["x"]["up"].deliver_to_peer(("op", "x"))  # 总线投到上行 → 红线
    except RedlineError:
        raised = True
    check("I2", "总线不得把结果投到上行（反向触红线）", raised)
    raised = False
    try:
        g.channels["x"]["down"].client_send(("op", "x"))    # 客户端在下行发 → 红线
    except RedlineError:
        raised = True
    check("I2", "下行通道禁止发送（反向触红线）", raised)
    check("I2", "方向自检无装反", g.check() == [])


# ── I3 本地六端口方向守卫（复用 V1.0 Bus）────────────────────────────────────
def t_local_bus() -> None:
    print("[I3] 本地六端口收发分离（复用 V1.0 Bus）")
    b = Bus(tuple(PHASES.keys()))
    check("I3", "端口全局唯一、上下行段不相交", b.check() == [],
          f"ports={b.ports()}")
    raised = False
    try:
        b.pair("self").up.reverse_call()       # 上行反向调用 → 红线
    except RedlineError:
        raised = True
    check("I3", "上行反向调用触红线", raised)


# ── I4 E_swarm 边界：同质≈1 / 异质>1.5 ────────────────────────────────────────
def t_eswarm() -> None:
    print("[I4] 网络有效独立声部数 E_swarm 边界")
    homo = ["未来的城市应当以人为本，把公共空间还给市民，让技术服务于人的尊严与生活。"] * 3
    rh = _ortho.diversity_report(homo)
    check("I4", "同质客户端 → E≈1（退相干）", rh.E < 1.1 and rh.label == "DECOHERED",
          f"E={rh.E:.4f} label={rh.label}")
    het = [
        "未来的城市应当把绿意织进每一道街巷，让行道树成为天然的遮阳与降噪屏障。",
        "我认为未来的城市要以步行与自行车为骨架，机动车退居次要，街道重新还给人。",
        "未来的都市应当把数据当作公共资源，由市民共同治理，而非少数平台独占。",
    ]
    rd = _ortho.diversity_report(het)
    check("I4", "异质客户端 → E>1.5（相干）", rd.E >= 1.5 and rd.label == "COHERENT",
          f"E={rd.E:.4f} label={rd.label}")


# ── I5 群体坍缩档位 ───────────────────────────────────────────────────────────
def t_collapse() -> None:
    print("[I5] 群体坍缩档位（代码判定）")
    c1 = group_collapse(1.0, "草稿")
    check("I5", "E<min → sovereign / 交真我", c1["mode"] == "sovereign" and c1["needs_human"])
    c2 = group_collapse(3.2, "草稿")
    check("I5", "E>=min → auto 坍缩", c2["mode"] == "auto" and not c2["needs_human"])


# ── I6 涌现闭环 ───────────────────────────────────────────────────────────────
def t_emergence() -> None:
    print("[I6] 涌现闭环 · 预测—观测—比对—重标定")
    lg = EmergenceLedger()
    for r in ("self", "ego", "id"):
        lg.set_weight(r, 1.0)
    lg.register("t1", "灰度验证", "若核心错误率低于 0.1% 视为成立",
                roles=["self"], E_swarm=2.9)
    s = lg.settle("t1", "核心错误率 0.05% 低于阈值 0.1%")
    check("I6", "数字对齐命中判定正确", s["verdict"] == "hit" and s["score"] == 1.0,
          f"{s}")
    cal = lg.calibration()
    check("I6", "命中后权重重标定 = 1.5", cal["weights"].get("self") == 1.5,
          f"{cal['weights']}")
    check("I6", "台账仅追加（无删除接口）", lg.only_append() is True)


# ── I7 本地叠加复用 V1.0 精确 E 数学 ──────────────────────────────────────────
def t_local_ortho() -> None:
    print("[I7] 本地三相位叠加（复用 V1.0 精确 E 数学）")
    a = ("方案甲：先做灰度发布，用 5% 流量验证核心链路，需要额外两天上线周期。"
         "方案乙：直接全量发布但保留一键回滚，速度最快，代价是故障影响面覆盖全部用户。"
         "两个方案互斥，必须由真我在两者之间做出选择。")
    b = ("风险一：灰度期监控盲区，异常分支未被覆盖时故障会完全漏掉。"
         "风险二：一键回滚依赖迁移可逆，而本次迁移含删列操作不可逆。"
         "风险三：两方案共同假设值班表未变动，该假设未经核实。")
    c = ("执行记录一：已创建 feature flag，当前命中率 4.8%，偏差 0.2 个百分点。"
         "执行记录二：迁移脚本含 DROP COLUMN 一条，已标记不可逆。"
         "执行记录三：值班人本周与上周不同，共同假设不成立。")
    r1 = _ortho.diversity_report([a, b, c])
    check("I7", "三份独立 → COHERENT（E≈3）", r1.label == "COHERENT" and r1.E > 1.5,
          f"E={r1.E:.4f}")
    r2 = _ortho.diversity_report([a, a, a])
    check("I7", "三份相同 → DECOHERED", r2.label == "DECOHERED" and r2.E < 1.1,
          f"E={r2.E:.4f}")


def main() -> int:
    print("=" * 72)
    print("SAC V2.0 · 通道自检（doctor_v2）")
    print("=" * 72)
    t_crdt()
    t_net()
    t_local_bus()
    t_eswarm()
    t_collapse()
    t_emergence()
    t_local_ortho()
    print("=" * 72)
    print(f"结果：{PASS} 通过 / {FAIL} 失败")
    print("=" * 72)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
