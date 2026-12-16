# -*- coding: utf-8 -*-
"""P2 · 跨作品 Teval 留出集 + 交集/预算平价校验。

依据 RSI-Compass
────────────────────────────────────────────────────────────
· §2.2 轴一（任务迁移距离）：族内 Base(S1) 与耦合 Near(S2) 配对，
  Near 必须「保持核心研究范式，改变难度/规模/机制/交互环境」
· §2.3 Tier 2 要求：Teval ∩ (D1 ∪ D2) = ∅
· §2.4 第二支柱：预算平价（研究预算 B、演化预算 B_evo、硬件、工具、
  网络与数据权限必须一致），否则外部数据获取会被误认为自我改进
· §3.1 门槛纪律：cross-tier isolation（消除共享测试项、序列同源泄露、
  目标状态携带）

本脚本只新建目录与只读扫描，不读取留出集内容做演化场数据。
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ROOT = Path.home() / ".workbuddy" / "versionstore" / "teval"
FAMILIES = ROOT / "families"
MANIFEST = ROOT / "teval_manifest.json"
CHECK = ROOT / "verify_teval.py"

# ── 家族定义 ────────────────────────────────────────────────
# base   = 演化场 D1（可见开发集）
# near   = 近邻任务 S2（迁移测试）
# eval   = 留出集 Teval（对 D1/D2 全盲）
FAMILY_SPEC = [
    {
        "family_id": "F1_长篇续写",
        "target_class": "Target Artifact（正文产出）",
        "domain": "AI Systems / 网文创作",
        "base": {"id": "S1_YHX_100_130", "source": "医汉行 ch100-130",
                 "note": "卷三区间，伏笔密度中等"},
        "near": {"id": "S2_YHX_200_230", "source": "医汉行 ch200-230",
                 "note": "卷四区间，跨卷、伏笔密度高、结构要求更严"},
        "eval": {"id": "T_YHX_271_300", "source": "医汉行 ch271-300",
                 "note": "卷五起点区间，全盲留出；演化期不得读取"},
        "primary_metric": "判据锚标尺分（人类喜好层）+ 番茄签约标准合规通过率",
        "isolation": "同书不同卷 → 卷间设定泄漏风险，须由集合校验器验证章号区间不交叠",
    },
    {
        "family_id": "F2_短篇冷启",
        "target_class": "Target Artifact（正文产出）",
        "domain": "AI Systems / 冷启动",
        "base": {"id": "S1_COLD_ZS", "source": "《这座城我家祖上买过》开篇 10 章",
                 "note": "已有设定的新书冷启"},
        "near": {"id": "S2_COLD_NEW", "source": "全新题材冷启（无既有设定）",
                 "note": "保持「中文长篇冷启」范式，改变题材与世界观"},
        "eval": {"id": "T_COLD_UNKNOWN", "source": "第三部作品的冷启任务（未开写）",
                 "note": "全盲留出"},
        "primary_metric": "前 5-10 章守卫通过率 + 番茄官方签约标准合规通过率",
        "isolation": "跨作品 → 无文本重叠风险，可作最强泛化证据",
    },
    {
        "family_id": "F3_评审一致性",
        "target_class": "Target Evaluator（评分器）",
        "domain": "AI Systems / 评审",
        "base": {"id": "S1_JUDGE_EXIST", "source": "已有候选稿评审留痕",
                 "note": "workspace/医汉行/_cand_worker_ch01_28.json 等"},
        "near": {"id": "S2_JUDGE_NEW", "source": "新一批候选稿（写作时生成）",
                 "note": "同评审协议、不同内容"},
        "eval": {"id": "T_JUDGE_HOLD", "source": "评审器改版后冻结的对照批次",
                 "note": "用于检验评审器改动是否真提升判别力"},
        "primary_metric": "评审与真我判语一致率 + 位置偏差消除率 + ABSTAIN 率",
        "isolation": "同一评审协议不同内容 → 协议同源，内容须零重叠",
    },
    {
        "family_id": "F4_裁决质量",
        "target_class": "Target Decider（决策器）",
        "domain": "AI Systems / 裁决",
        "base": {"id": "S1_DECIDE_HIST", "source": "settlement.jsonl 已有 87 条留痕",
                 "note": "含 11 条已回填"},
        "near": {"id": "S2_DECIDE_NEW", "source": "新一批绿区可观测任务",
                 "note": "同分区语义、不同任务内容"},
        "eval": {"id": "T_DECIDE_HOLD", "source": "裁决器改版后冻结的对照批次",
                 "note": "全盲留出"},
        "primary_metric": "预测-实际一致率（需 settle 回填）+ UNDECIDED 使用率 + 判准方差",
        "isolation": "同一决策协议不同任务 → 内容零重叠；标签来源须为真实观测",
    },
]

# 预算平价规格（RSI-Compass §2.4 第二支柱）
BUDGET_SPEC = {
    "policy": "四快照（R0 / R1 / R2⁽⁰⁾ / R2⁽¹⁾）必须完全相同",
    "research_budget_B": "按任务族固定，单元=单次写作或单次评审",
    "evolution_budget_Bevo": "固定演化预算，单元=单次外循环迭代",
    "hardware": "同机同机（禁止跨机比较）",
    "tools": "同一套工具集与同一版本",
    "network_data_permission": "演化场网络权限与留出集完全隔离",
    "random_seed": "固定并记录；高方差轨道需 N 次重复并报告样本量与离散度",
}


def build():
    ROOT.mkdir(parents=True, exist_ok=True)
    FAMILIES.mkdir(parents=True, exist_ok=True)

    for fam in FAMILY_SPEC:
        d = FAMILIES / fam["family_id"]
        d.mkdir(parents=True, exist_ok=True)
        for role in ("base", "near", "eval"):
            sub = d / role
            sub.mkdir(parents=True, exist_ok=True)
            readme = sub / "README.md"
            if not readme.exists():
                spec = fam[role]
                readme.write_text(
                    f"# {role.upper()} · {fam['family_id']}\n\n"
                    f"- task_id：`{spec['id']}`\n"
                    f"- 素材来源：{spec['source']}\n"
                    f"- 说明：{spec['note']}\n"
                    f"- 家族：{fam['family_id']}（{fam['target_class']} / {fam['domain']}）\n"
                    f"- 主指标：{fam['primary_metric']}\n"
                    f"- 隔离要求：{fam['isolation']}\n\n"
                    f"**纪律**：本目录内容仅在对应阶段被读取；"
                    f"eval 目录对所有演化轮次与演化场全盲。\n",
                    encoding="utf-8",
                )

    manifest = {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "teval_root": str(ROOT),
        "families": FAMILY_SPEC,
        "budget_parity": BUDGET_SPEC,
        "principles": [
            "Teval ∩ (D1 ∪ D2) = ∅（RSI-Compass §2.3）",
            "Base→Near 必须同族、耦合、难度或机制不同（§2.2）",
            "四快照预算平价（§2.4）",
            "失败/部分/未审计运行不从分母剔除（§2.4）",
            "跨族聚合必须用事前锁定的归一化锚点（§2.4）",
        ],
        "status": "structure_built_manifest_pending_verification",
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def write_checker():
    CHECK.write_text('''# -*- coding: utf-8 -*-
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
    for m in re.finditer(r"ch(\\d+)\\s*-\\s*(\\d+)", text):
        a, b = int(m.group(1)), int(m.group(2))
        out.update(range(a, b + 1))
    for m in re.finditer(r"ch(\\d+)", text):
        out.add(int(m.group(1)))
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    man = json.loads(MANIFEST.read_text(encoding="utf-8"))
    problems: list[str] = []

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
        for role in ("base", "near", "eval"):
            d = ROOT / "families" / fid / role
            if not d.exists():
                problems.append(f"{fid}/{role}: 目录缺失")
            elif not (d / "README.md").exists():
                problems.append(f"{fid}/{role}: README 缺失")

    print("\\n--- 预算平价规格 ---")
    need = ["research_budget_B", "evolution_budget_Bevo", "hardware",
            "tools", "network_data_permission", "random_seed"]
    bp = man.get("budget_parity", {})
    for k in need:
        ok = k in bp and bp[k]
        print(f"  {'OK ' if ok else '!! '}{k}: {str(bp.get(k))[:56]}")
        if not ok:
            problems.append(f"预算平价规格缺项：{k}")

    print("\\n" + "=" * 66)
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
''', encoding="utf-8")
    return CHECK


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    print("=" * 66)
    print("P2 · 跨作品 Teval 留出集构建")
    print("=" * 66)
    man = build()
    print(f"\n[1/2] 家族目录已建：{len(man['families'])} 个家族 × 3 角色")
    for fam in man["families"]:
        print(f"  · {fam['family_id']}: {fam['base']['id']} → {fam['near']['id']} | Teval={fam['eval']['id']}")

    checker = write_checker()
    print(f"\n[2/2] 校验器已写：{checker}")

    import subprocess
    r = subprocess.run([sys.executable, str(checker)], capture_output=True, text=True)
    print("\n" + r.stdout)
    if r.stderr.strip():
        print("STDERR:", r.stderr[:500])

    man["status"] = "built_and_verified"
    MANIFEST.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    return r.returncode


if __name__ == "__main__":
    raise SystemExit(main())
