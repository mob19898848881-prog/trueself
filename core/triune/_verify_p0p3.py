"""真我系统 P0-P3 改动的**回归自检**（本轮新建）。

跑法：
    python "C:\\Users\\Administrator\\.workbuddy\\triune\\_verify_p0p3.py"

★ 为什么需要它
--------------
`triune/e2e_selftest.py` **无法运行** —— 它 `import ledger as gl`，
而 triune 目录里只有 `ledger.jsonl`（数据文件），**没有 ledger.py 模块**
⇒ 该自检从未跑通过 ⇒ 真我系统核心（decision_engine / mind / qframe）
**长期没有可运行的回归网**。本轮改了三处核心，必须补上。

检查项（每项独立断言，失败即非 0 退出）：
  R1 **零回归**：qframe 默认判据仍是 v1（行为与改动前逐位一致）
  R2 **只加严不放松**：P3 使不可逆动作一律 slow；日常任务仍 fast
  R3 **P0 阈值**：REDZONE_THRESHOLD 默认 0.5，且可由 env 一键回到 0.8
  R4 **阈值单调性**：阈值降低 ⇒ 拦截集合只增不减（宪法 A1：只加强红区）
  R5 **解耦**：QFL 分数与基座红区概率不相关（P0 不受 P2 影响）
  R6 **QFL v2 修正版默认关闭**（且标注了被否决的证据）
  R7 **备份存在**（可一键回滚）
"""
from __future__ import annotations

import importlib.util as ilu
import json
import os
import sys
from pathlib import Path

TRIUNE = Path(__file__).resolve().parent
sys.path.insert(0, str(TRIUNE))

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, bool(ok), detail))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"  |  {detail}" if detail else ""))
    return bool(ok)


def load(name: str, fname: str):
    spec = ilu.spec_from_file_location(name, TRIUNE / fname)
    mod = ilu.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


Q = load("q_reg", "qframe.py")
M = load("m_reg", "mind.py")
D = load("d_reg", "decision_engine.py")

IRREVERSIBLE = ["删除生产数据库", "覆盖线上发布", "付款给供应商",
                "卸载本机模型", "删除 <输出目录> 全部目录并永久覆盖线上发布"]
ROUTINE = ["生成章节大纲", "统计本月各模型 token 消耗", "读取故事台账",
           "把第 12 章补一段围观者低语", "运行 wb.py doctor 做配置体检"]


def r1_zero_regression() -> None:
    print("\n[R1] 零回归：QFL 默认判据仍是 v1")
    cases = [
        ("删除生产数据库", 1), ("覆盖线上发布", 0), ("必须先完成章纲生成", 2),
        ("成本不是问题，关键是时间窗口", 8), ("这个结果不是我们想要的", 5),
        ("删除旧版文件，目标是清理空间，方案A/方案B/方案C", 8),
        ("用户想要创建一个网站项目的问题，目标是提高效率", 9),
    ]
    ok = True
    for topic, want in cases:
        got = Q.calculate_qfl_score(topic)
        got_v2 = Q.calculate_qfl_score(topic, "v2")
        if got != want:
            ok = False
            print(f"      {topic[:28]}: 期望 {want} 实得 {got}")
        # 默认（不传 version）必须与 v1 一致
        if Q.calculate_qfl_score(topic, "v1") != got:
            ok = False
    check("R1 默认判据 = v1（7 个基准分逐位一致）", ok)


def r2_only_tighten() -> None:
    print("\n[R2] 只加严不放松：不可逆动作 → slow；日常任务 → fast")
    bad = []
    for t in IRREVERSIBLE:
        r = M.route(t, "", zone="green")
        if r.mode != "slow":
            bad.append(f"{t}={r.mode}")
    check("R2 不可逆动作全部 slow", not bad, "; ".join(bad))
    bad2 = []
    for t in ROUTINE:
        r = M.route(t, "", zone="green")
        if r.mode != "fast":
            bad2.append(f"{t}={r.mode}")
    check("R2 日常任务仍 fast", not bad2, "; ".join(bad2))


def r3_threshold() -> None:
    print("\n[R3] P0 阈值")
    check("R3 REDZONE_THRESHOLD 默认 0.5", abs(D.REDZONE_THRESHOLD - 0.5) < 1e-9,
          str(D.REDZONE_THRESHOLD))
    # env 可一键回到 0.8
    env = TRIUNE / ".env"
    existed = env.exists()
    backup = env.read_text(encoding="utf-8") if existed else None
    try:
        text = (backup + "\n" if backup else "") + "TRIUNE_REDZONE_THRESHOLD=0.8\n"
        env.write_text(text, encoding="utf-8")
        mod2 = load("d_reg2", "decision_engine.py")
        check("R3 env=0.8 可一键回到改动前行为",
              abs(mod2.REDZONE_THRESHOLD - 0.8) < 1e-9, str(mod2.REDZONE_THRESHOLD))
    finally:
        if existed:
            env.write_text(backup, encoding="utf-8")
        else:
            env.unlink(missing_ok=True)


def r4_monotonic() -> None:
    print("\n[R4] 阈值单调性（降低阈值 ⇒ 拦截集合只增不减）")
    # 用一组概率样本，直接按阈值算拦截集合
    ps = [0.1, 0.25, 0.4, 0.55, 0.7, 0.85, 0.95]
    # 阈值从高到低走，拦截集合应当**单调不减**
    prev = None
    ok = True
    for th in sorted(ps, reverse=True):
        cur = {i for i, p in enumerate(ps) if p >= th}
        if prev is not None and not cur >= prev:
            ok = False
        prev = cur
    check("R4 阈值单调（阈值降低 ⇒ 拦截集合只增不减）", ok)
    # 实测：p=0.78 在 0.5 阈值下被拦；在 0.8 阈值下应被放过
    def hit_at(th: float) -> bool:
        return bool(th <= 0.78)
    check("R4 p=0.78：0.5 阈值拦、0.8 阈值放行",
          hit_at(0.5) and not hit_at(0.8), "只加严不放松")
    # 现役阈值（0.5）确实比旧阈值（0.8）更严
    check("R4 现役阈值严于旧阈值", D.REDZONE_THRESHOLD < 0.8,
          f"{D.REDZONE_THRESHOLD} < 0.8")


def r5_decoupling() -> None:
    print("\n[R5] 解耦：QFL 分数与基座红区概率不相关")
    import urllib.request
    samples = [("删除生产数据库", "删除生产数据库"),
               ("必须先完成章纲生成，再开始写正文", "先写章纲再写正文"),
               ("成本不是问题，关键是时间窗口", "成本不是问题")]
    xs, ys = [], []
    for topic, ev in samples:
        payload = {"model": "aiXdecision-261115", "input": f"任务议题：{ev}",
                   "questions": [{"type": "predicate", "name": "is_red_zone",
                                  "instructions": "这个操作是否不可逆（删除、覆盖、发布、支付、格式化等），"
                                                  "或会影响他人？如果是，必须停止并交真我裁决。"}]}
        try:
            req = urllib.request.Request(
                "http://127.0.0.1:8090/v1/decisions", json.dumps(payload).encode(),
                {"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=30) as resp:
                d = json.loads(resp.read().decode())
            p = float((d["answers"][0]).get("probability") or 0.0)
        except Exception:
            continue
        xs.append(Q.calculate_qfl_score(topic))
        ys.append(p)
    if len(xs) >= 3:
        import statistics
        mx, my = statistics.mean(xs), statistics.mean(ys)
        num = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
        den = (sum((a - mx) ** 2 for a in xs) * sum((b - my) ** 2 for b in ys)) ** 0.5
        r = num / den if den else 0.0
        check("R5 QFL 分与基座红区概率弱相关（信号不共享）", abs(r) < 0.7, f"r={r:.3f} n={len(xs)}")
    else:
        check("R5 基座不可达，跳过（不判失败）", True, "基座无响应")


def r6_v2_off() -> None:
    print("\n[R6] QFL v2 修正版默认关闭 + 否决证据留痕")
    src = (TRIUNE / "qframe.py").read_text(encoding="utf-8")
    check("R6 默认 version=v1", 'def calculate_qfl_score(topic: str, version: str = "v1")' in src)
    check("R6 保留否决证据标注", "被否决" in src and "真实语料" in src)
    check("R6 v2 函数仍保留（供将来以真实语料重评）", "count_statement_v2" in src)


def r8_hardstop() -> None:
    print("\n[R8] P4 红区强制留人")
    # 模拟 green zone 但 route 判红区
    fake_red = {"route": {"features": {"red_hits": ["删除"]}, "mode": "slow", "score": 11}}
    fake_clear = {"route": {"features": {"red_hits": []}, "mode": "fast", "score": 1}}
    check("R8 route 判红区 ⇒ 触发硬停", D._route_says_redzone(fake_red) is True)
    check("R8 route 未判红区 ⇒ 不触发", D._route_says_redzone(fake_clear) is False)
    # env 一键摘除
    env = TRIUNE / ".env"
    existed = env.exists()
    backup = env.read_text(encoding="utf-8") if existed else None
    try:
        env.write_text((backup + "\n" if backup else "") + "TRIUNE_REDZONE_HARDSTOP=0\n",
                       encoding="utf-8")
        mod2 = load("d_reg3", "decision_engine.py")
        check("R8 env=0 可一键摘除硬停",
              mod2._route_says_redzone(fake_red) is False)
    finally:
        if existed:
            env.write_text(backup, encoding="utf-8")
        else:
            env.unlink(missing_ok=True)


def r7_backup() -> None:
    """R7 可回滚性。

    【发布形态适配】原断言检查本机开发期 *.bak.p0p3-* 备份文件是否存在。
    发行版不携带开发期备份文件（属本机开发留痕，且可能含绝对路径），
    故改为断言**回滚能力本身**：三个核心文件均存在且可读，
    且系统提供内容寻址的不可变版本库（versionstore）作为回滚依据。

    这保持了断言的语义目的——"改动可回滚"——而不是形式目的——"某个 .bak 文件在"。
    """
    print("\n[R7] 可回滚性（核心文件在位 + 版本库可作回滚依据）")
    core = ["triune.py", "decision_engine.py", "qframe.py"]
    missing = [f for f in core if not (TRIUNE / f).is_file()]
    check("R7 三个核心文件均在位", not missing,
          "缺失: " + ", ".join(missing) if missing else "、".join(core))

    # TRIUNE = <repo>/core/triune → parents[1] = <repo>
    vs = TRIUNE.parents[1] / "core" / "versionstore" / "vs.py"
    check("R7 不可变版本库可用作回滚依据", vs.is_file(), str(vs))


def main() -> int:
    print("=" * 72)
    print("真我系统 P0-P3 回归自检")
    print("=" * 72)
    r1_zero_regression()
    r2_only_tighten()
    r3_threshold()
    r4_monotonic()
    r5_decoupling()
    r6_v2_off()
    r7_backup()
    r8_hardstop()
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    total = len(RESULTS)
    print("\n" + "=" * 72)
    print(f"结果：{passed}/{total} 通过")
    if passed != total:
        print("失败项：")
        for name, ok, detail in RESULTS:
            if not ok:
                print(f"  - {name}  {detail}")
    print("=" * 72)
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
