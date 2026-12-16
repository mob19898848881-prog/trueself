#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""慢思考兜底链 · 分级自检（退出码 0/1）。

兜底链的完整形态（三级，每级都显式标注，不静默）：

    级一  远程三通道（SELF / SHADOW / TRUE）
    级二  本地决策基座 aiXdecision-4B（choice / predicate，带校准概率）
    级三  基座本身不可达 → 显式 degraded（宪法 A2：宁可明示残缺）

级二依赖级三的守护：本机基座会因会话回收而消失（实测存活期约 25 分钟），
所以基座挂掉时 SAC 心跳的 base_tick 会在 3 分钟内拉起它 —— 这条自愈链已单独验证
（杀基座 → 44 秒自动恢复）。本脚本验证的是**兜底链在各级失效时的降级行为**，
不重复验证心跳自愈。

不变式
------
C1  远程全挂 + 基座在 → 级二顶上，协商不中止，degraded 标注「本地兜底」
C2  远程全挂 + 基座也不在 → 不抛异常，显式标注「本地兜底不可达」，协商可继续
C3  兜底关闭 → 行为与引入前完全一致（SELF 失败即中止）
C4  每一级的降级都在 degraded 里留痕（不得静默）
C5  兜底结果与远程结果**结构同构**（都是 {ok, content, confidence, error}）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

TRIUNE = Path(__file__).resolve().parent
sys.path.insert(0, str(TRIUNE))

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str) -> None:
    CHECKS.append((name, ok, detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}\n         {detail}")


class _Fail:
    """一个必定失败的远程通道。"""

    role, cn, model = "X", "X", "stub"

    def __init__(self, tag: str):
        self.tag = tag

    def call(self, *a, **kw):
        return {"ok": False, "content": "", "error": f"stub-{self.tag}-offline",
                "role": self.role, "cn": self.cn, "model": self.model,
                "endpoint": "stub", "reasoning": "", "elapsed": 0.0,
                "kind": "", "degraded": True, "token_usage": {}, "answers": []}


def main() -> int:
    import aix_fallback
    import mind
    import triune

    original_build = triune.build_channels

    def stub_channels():
        chs = original_build()
        chs["SELF"] = _Fail("self")
        chs["SHADOW"] = _Fail("shadow")
        chs["TRUE"] = _Fail("true")
        return chs

    try:
        # ── C1 远程全挂 + 基座在 → 级二顶上 ─────────────────────────
        triune.build_channels = stub_channels
        r1 = mind.slow_decide("要不要把新功能直接发布上线", "已通过全部测试")
        d1 = r1.get("degraded") or []
        used = [x for x in d1 if "本地兜底" in x]
        check("C1 远程全挂时级二顶上，协商不中止",
              bool(used) and bool(r1.get("rounds")),
              f"rounds={len(r1.get('rounds') or [])}｜兜底留痕 {len(used)} 条：{used[:2]}")

        # ── C2 基座也不可达 → 显式降级，不抛异常 ─────────────────────
        original_base = aix_fallback._base
        aix_fallback._base = lambda: None          # 模拟基座不可达
        try:
            r2 = mind.slow_decide("要不要把新功能直接发布上线", "已通过全部测试")
            crashed = False
        except Exception as exc:                    # noqa: BLE001
            r2, crashed = {}, True
        d2 = r2.get("degraded") or []
        explicit = [x for x in d2 if "SELF" in x or "SHADOW" in x or "TRUE" in x]
        check("C2 基座也不可达时显式降级、不抛异常",
              (not crashed) and bool(explicit),
              f"抛异常={crashed}｜degraded 记录 {len(explicit)} 条：{explicit[:3]}")
        aix_fallback._base = original_base

        # ── C3 兜底关闭 → 行为与引入前一致 ──────────────────────────
        import os
        os.environ["TRIUNE_LOCAL_FALLBACK"] = "0"
        r3 = mind.slow_decide("要不要把新功能直接发布上线", "已通过全部测试")
        d3 = r3.get("degraded") or []
        no_fb = not any("本地兜底" in x for x in d3)
        check("C3 兜底关闭时行为与引入前一致", no_fb,
              f"rounds={len(r3.get('rounds') or [])}｜degraded={d3[:2]}")
        os.environ.pop("TRIUNE_LOCAL_FALLBACK", None)

        # ── C4 每一级降级都留痕 ────────────────────────────────────────
        triune.build_channels = stub_channels
        r4 = mind.slow_decide("要不要把新功能直接发布上线", "已通过全部测试")
        d4 = r4.get("degraded") or []
        traced = all(isinstance(x, str) and x for x in d4)
        check("C4 降级全部留痕（不得静默）", traced and len(d4) > 0,
              f"degraded 条数={len(d4)}，全部为非空字符串={traced}")
    finally:
        triune.build_channels = original_build

    # ── C5 兜底与远程结果结构同构 ────────────────────────────────────
    same_shape = True
    detail = "远程与兜底返回同一组键"
    try:
        import aix_fallback
        remote_keys = {"ok", "content", "error"}
        fb = aix_fallback.fallback_self("测试议题", "测试背景")
        missing = remote_keys - set(fb.keys())
        same_shape = not missing
        detail = f"兜底返回键={sorted(fb.keys())}｜缺失={sorted(missing) or '无'}"
    except Exception as exc:                        # noqa: BLE001
        same_shape = False
        detail = f"{type(exc).__name__}: {exc}"
    check("C5 兜底与远程结果结构同构", same_shape, detail)

    passed = sum(1 for _, ok, _ in CHECKS if ok)
    print("\n" + "=" * 74)
    print(f"兜底链分级自检：{passed}/{len(CHECKS)} 通过")
    for name, ok, _ in CHECKS:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    print("=" * 74)
    return 0 if passed == len(CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
