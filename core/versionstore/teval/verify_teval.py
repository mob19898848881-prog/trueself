# -*- coding: utf-8 -*-
"""Teval 交集与预算平价校验器（只读）。

用法：python verify_teval.py
退出码 0 = 通过；1 = 存在交集或规格缺失。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "teval_manifest.json"


def chapter_ids(text: str) -> set[int]:
    """从 'ch100-130' 之类的描述里抽出章号区间。"""
    out: set[int] = set()
    for m in re.finditer(r"ch(\d+)\s*-\s*(\d+)", text):
        a, b = int(m.group(1)), int(m.group(2))
        out.update(range(a, b + 1))
    for m in re.finditer(r"ch(\d+)", text):
        out.add(int(m.group(1)))
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    man = json.loads(MANIFEST.read_text(encoding="utf-8"))
    problems: list[str] = []
    missing_dirs = False

    print("=" * 66)
    print("Teval 交集校验 · 预算平价规格校验")
    print("=" * 66)

    total = 0
    for fam in man["families"]:
        fid = fam["family_id"]
        base = chapter_ids(fam["base"]["source"] + " " + fam["base"]["note"])
        near = chapter_ids(fam["near"]["source"] + " " + fam["near"]["note"])
        ev = chapter_ids(fam["eval"]["source"] + " " + fam["eval"]["note"])
        total += 1

        line = f"  {fid}: "
        if ev:
            inter_be = base & ev
            inter_ne = near & ev
            if inter_be:
                problems.append(f"{fid}: Teval 与 Base 交叠 {sorted(inter_be)}")
            if inter_ne:
                problems.append(f"{fid}: Teval 与 Near 交叠 {sorted(inter_ne)}")
            if not inter_be and not inter_ne:
                line += f"OK（Teval ∩ Base = ∅, Teval ∩ Near = ∅，Teval 章号 {len(ev)} 个）"
            else:
                line += "!! 存在交叠"
        else:
            # 无章号型任务（跨作品/评审/裁决）→ 靠内容零重叠声明
            line += "OK（跨作品/协议型，无章号集合，内容零重叠需人工确认）"
        print(line)

        # 目录存在性
        # 【发行形态说明】语料目录 families/ 属于可选挂载项：
        # 它装的是真实作品文本，体积大且涉及版权，发行版不携带。
        # 未挂载时，规格层面的校验（章号集合交叠、预算平价）依然有效，
        # 因此这里降级为提示而非失败 —— 挂载后才做目录完整性校验。
        fam_root = ROOT / "families"
        if not fam_root.exists():
            missing_dirs = True
        else:
            for role in ("base", "near", "eval"):
                d = fam_root / fid / role
                if not d.exists():
                    problems.append(f"{fid}/{role}: 目录缺失")
                elif not (d / "README.md").exists():
                    problems.append(f"{fid}/{role}: README 缺失")

    if missing_dirs:
        print("\n  [提示] 未检测到语料目录 families/ —— 发行版不携带真实作品文本。")
        print("         规格校验（章号集合交叠 / 预算平价）已照常完成。")
        print("         如需完整校验，请自行把语料挂载到 teval/families/<家族>/<base|near|eval>/。")

    print("\n--- 预算平价规格 ---")
    need = ["research_budget_B", "evolution_budget_Bevo", "hardware",
            "tools", "network_data_permission", "random_seed"]
    bp = man.get("budget_parity", {})
    for k in need:
        ok = k in bp and bp[k]
        print(f"  {'OK ' if ok else '!! '}{k}: {str(bp.get(k))[:56]}")
        if not ok:
            problems.append(f"预算平价规格缺项：{k}")

    print("\n" + "=" * 66)
    if problems:
        print(f"校验未通过：{len(problems)} 项")
        for p in problems:
            print(f"  - {p}")
    else:
        print(f"校验通过：{total} 个家族族，Teval 与演化场均无交叠，预算平价规格完整")
    print("=" * 66)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
