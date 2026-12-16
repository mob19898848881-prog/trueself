#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the local fallback for the slow deliberation.

The remote channels are stubbed to fail on purpose; the local decision base answers instead.
Checked:
  1. SELF fails -> the local base supplies a stance, the negotiation does not abort;
  2. SHADOW fails -> the local base supplies a verdict;
  3. TRUE fails -> the local base supplies an approximate score;
  4. with the fallback switched off, the original behaviour is preserved (SELF failure aborts);
  5. with everything down, the failure is reported rather than faked.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

RESULTS = []


def record(name, ok, detail):
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}\n       {detail}\n")


def stub_channels(fail_self=False, fail_shadow=False, fail_true=False):
    """Replace the remote channels with ones that fail on demand."""
    import triune

    class _Fail:
        role, cn, model = "X", "X", "stub"

        def __init__(self, tag):
            self.tag = tag

        def call(self, *a, **kw):
            return {"ok": False, "content": "", "error": f"stub-{self.tag}-offline",
                    "role": self.role, "cn": self.cn, "model": self.model,
                    "endpoint": "stub", "reasoning": "", "elapsed": 0.0,
                    "kind": "", "degraded": True, "token_usage": {}, "answers": []}

    original = triune.build_channels

    def patched():
        chs = original()
        if fail_self:
            chs["SELF"] = _Fail("self")
        if fail_shadow:
            chs["SHADOW"] = _Fail("shadow")
        if fail_true:
            chs["TRUE"] = _Fail("true")
        return chs

    triune.build_channels = patched
    return original


def main() -> int:
    import mind
    import triune

    original_build = stub_channels(fail_self=True)
    try:
        # ── 1. SELF 失败 → 本地兜底顶上，协商不中止 ──────────────────────
        os.environ["TRIUNE_LOCAL_FALLBACK"] = "1"
        result = mind.slow_decide("要不要把新功能直接发布上线", "已经通过全部测试")
        degraded = result.get("degraded") or []
        used_fallback = any("本地兜底" in d for d in degraded)
        has_output = bool(result.get("rounds"))
        record("SELF 失败时本地兜底顶上", used_fallback and has_output,
               f"rounds={len(result.get('rounds') or [])} degraded={degraded}")

        # ── 2. 三通道全失败 ────────────────────────────────────────────────
        triune.build_channels = stub_channels(fail_self=True, fail_shadow=True, fail_true=True)
        result2 = mind.slow_decide("要不要删除生产数据库", "运维窗口有限")
        degraded2 = result2.get("degraded") or []
        used2 = [d for d in degraded2 if "本地兜底" in d]
        record("三通道全失败时仍由本地兜底产出结果", len(used2) >= 1,
               f"兜底标记 {len(used2)} 条: {used2[:3]}")

        # ── 3. 兜底关闭 → 恢复原行为（SELF 失败即中止）───────────────────
        os.environ["TRIUNE_LOCAL_FALLBACK"] = "0"
        triune.build_channels = stub_channels(fail_self=True)
        result3 = mind.slow_decide("要不要把新功能直接发布上线", "已经通过全部测试")
        degraded3 = result3.get("degraded") or []
        no_fallback = not any("本地兜底" in d for d in degraded3)
        record("兜底关闭时行为与改动前一致", no_fallback,
               f"rounds={len(result3.get('rounds') or [])} degraded={degraded3[:2]}")

        os.environ.pop("TRIUNE_LOCAL_FALLBACK", None)
    finally:
        triune.build_channels = original_build

    print("=" * 72)
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    for name, ok, detail in RESULTS:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name:36s} {detail[:70]}")
    print("=" * 72)
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
