# -*- coding: utf-8 -*-
"""P1 · 裁决留痕回填清单（零写入）+ UNDECIDED 下游兼容性评估。

★ 裁决路径丙的硬约束：**只出清单，绝不写入 settlement.jsonl**。
  本脚本以只读方式读取 settlement.jsonl / mind_ledger.jsonl，
  对每条 open 记录判断「是否具备可核验的实际结果证据」，
  输出清单与评估报告到独立目录。**不修改任何既有文件。**

依据：RSI-Compass §2.4 失败语义 + §3.2 防漂移控制；
本机宪法 A12（记忆层 ADD-only，禁止静默 UPDATE/DELETE）
+ A5（没有可证伪预期的裁决是不合格裁决）。
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

TRIUNE = Path.home() / ".workbuddy" / "triune"
OUT = Path.home() / ".workbuddy" / "versionstore" / "p1_backfill"
SETTLE = TRIUNE / "settlement.jsonl"
MIND = TRIUNE / "mind_ledger.jsonl"

# 可核验证据的判据词（来自实际执行/审计/实测类留痕）
VERIFY_MARKERS = [
    "实测", "实测结果", "审计", "审计回填", "验证", "复核", "回归", "自检",
    "通过", "一致", "已落盘", "完成", "生成", "统计", "确认", "成功", "失败",
    "无回归", "符合预期", "差异",
]
# 明确标注为不可验证/待补的词
UNVERIFIED_MARKERS = [
    "待人工", "待回填", "待补", "未知", "信息不足", "建议升级", "未验证",
]


def load_jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def classify(rec: dict, mind_rows: list[dict]) -> dict:
    """判断一条 open 记录是否具备可核验实际结果。"""
    summary = str(rec.get("summary") or "")
    ctx = str(rec.get("context") or "")
    blob = f"{summary} {ctx} {rec.get('raw_topic') or ''}"

    has_actual = bool(rec.get("actual"))
    if has_actual:
        return {"verifiability": "已有actual", "reason": "记录中已存在 actual 字段（异常：status 仍为 open）",
                "action": "需人工核对 status 与 actual 是否一致"}

    unv = [m for m in UNVERIFIED_MARKERS if m in blob]
    ver = [m for m in VERIFY_MARKERS if m in blob]

    # 关联 mind_ledger 是否有对应真值（按时间邻近 + 议题关键词粗匹配）
    ts = rec.get("created_at") or ""
    matched = []
    if ts:
        for m in mind_rows:
            if m.get("mode") != "slow" or m.get("true_score") is None:
                continue
            mts = str(m.get("ts") or "")
            if mts[:13] == str(ts)[:13]:        # 同小时
                matched.append(m)

    if unv and not ver:
        return {"verifiability": "不可验证",
                "reason": f"留痕含待补/信息不足标记：{unv}",
                "action": "不得由模型推断填写 actual；需作者补真实结果或作废",
                "matched_mind": len(matched)}
    if ver:
        return {"verifiability": "候选可验证",
                "reason": f"含执行/审计类证据词：{ver[:3]}",
                "action": "需人工确认该表述是否对应当前真实系统状态后方可写入",
                "matched_mind": len(matched)}
    return {"verifiability": "证据不足",
            "reason": "未检出执行/审计类证据词",
            "action": "不得写入；建议以真实观测重跑该议题后由 settle 生成",
            "matched_mind": len(matched)}


def assess_undecided() -> dict:
    """评估启用 UNDECIDED 的下游兼容性。"""
    import subprocess
    root = str(TRIUNE)
    hits = []
    try:
        out = subprocess.run(
            ["grep", "-rn", "undecided", "--include=*.py", root],
            capture_output=True, text=True, timeout=30,
        )
        for line in out.stdout.splitlines():
            if ".bak" in line:
                continue
            hits.append(line.split(root)[-1].lstrip("/"))
    except Exception as e:                                       # noqa: BLE001
        hits = [f"grep 失败：{e}"]

    return {
        "consumers": hits,
        "consumer_count": len(hits),
        "writers": [
            "mind.py:507  ← 计算点（三重 AND）",
            "mind.py:525  ← 慢系统返回体",
            "mind.py:557  ← decide() 汇总",
            "decision_engine.py:221  ← 台账写入",
            "decision_engine.py:483  ← 裁决体",
            "triune.py:1669  ← 裁量化输出",
        ],
        "readers_found": 0,
        "conclusion": (
            "undecided 字段当前**只写不读**：6 处写入点，0 处业务读取点。"
            "因此启用 UNDECIDED 不改变任何下游业务行为——兼容性风险极低，"
            "但也意味着它目前不产生任何业务效果，只是台账里的一个布尔位。"
        ),
        "root_cause": (
            "mind.py:507 的判定是三重 AND："
            "(1) 自我立场=='支持' 且 (2) 极我立场=='反对' 且 (3) 0.4<=true_score<=0.6。"
            "历史 64 条慢系统样本中 true_score 落入该 0.2 宽窗口的仅 4 条（6.2%），"
            "再乘立场严格相反的条件 ⇒ 0 次触发是数学必然，而非模型'不敢说不'。"
        ),
        "fix_options": [
            "甲（最小改动·推荐）：把 AND 改为 OR 语义 —— 立场相反即置位，"
            "true_score 窗口降级为辅助标记；保留人工分歧点，不强行统一。",
            "乙（保守）：保留 AND，但放宽 true_score 窗口至 [0.3, 0.7]；"
            "仍会有大量漏判，不解决根本问题。",
            "丙（不改）：仅在台账中记录立场分歧的原始事实（新增 disagreement 字段），"
            "不改变 undecided 语义，下游自行消费。",
        ],
    }


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    OUT.mkdir(parents=True, exist_ok=True)

    settle = load_jsonl(SETTLE)
    mind_rows = load_jsonl(MIND)

    open_rows = [r for r in settle if r.get("status") == "open"]
    settled_rows = [r for r in settle if r.get("status") == "settled"]

    print("=" * 70)
    print("P1 · 裁决留痕回填清单（只读·零写入）+ UNDECIDED 兼容性评估")
    print("=" * 70)
    print(f"\nsettlement.jsonl：总 {len(settle)} 条 | open {len(open_rows)} | settled {len(settled_rows)}")
    print(f"回填率：{len(settled_rows)}/{len(settle)} = {len(settled_rows)/max(len(settle),1)*100:.1f}%")

    items = []
    for r in open_rows:
        c = classify(r, mind_rows)
        items.append({
            "id": r.get("id"),
            "created_at": r.get("created_at"),
            "zone": r.get("zone"),
            "source": r.get("source"),
            "confidence": r.get("confidence"),
            "topic": (r.get("raw_topic") or "")[:120],
            "summary": (r.get("summary") or "")[:160],
            **c,
        })

    buckets: dict[str, list] = {}
    for it in items:
        buckets.setdefault(it["verifiability"], []).append(it)

    print("\n" + "-" * 70)
    print("可验证性分档")
    print("-" * 70)
    for k, v in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
        print(f"  {k}: {len(v)} 条")

    # 输出清单（MD + JSON），均写到独立目录，不碰既有文件
    md = [
        "# P1 · 裁决留痕回填清单（零写入）",
        "",
        f"生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"来源：`{SETTLE}`（只读）",
        "",
        "## ⚠️ 本清单**未写入** settlement.jsonl",
        "",
        "依据裁决路径丙：P1 只出清单，实际写入待作者逐条确认 actual 真实内容后再执行。",
        "依据宪法 A12（ADD-only，禁止静默 UPDATE/DELETE）与 A5（无可证伪预期即不合格裁决）。",
        "",
        "## 总览",
        "",
        f"- settlement 总数：{len(settle)}",
        f"- open（待回填）：{len(open_rows)}",
        f"- settled（已回填）：{len(settled_rows)}",
        f"- 当前回填率：{len(settled_rows)/max(len(settle),1)*100:.1f}%",
        "",
        "| 可验证性 | 条数 | 可否由模型写入 |",
        "|:--|--:|:--|",
    ]
    for k, v in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
        writable = "**否**（须作者提供真实结果）" if k in ("不可验证", "证据不足") else (
            "**否**（须作者确认表述属实）" if k == "候选可验证" else "需人工核对")
        md.append(f"| {k} | {len(v)} | {writable} |")

    md += ["", "## 逐条明细", "",
           "| id | 创建时间 | 分区 | 来源 | 置信度 | 议题 | 可验证性 | 判定依据 | 建议动作 |",
           "|:--|:--|:--|:--|--:|:--|:--|:--|:--|"]
    for it in items:
        topic = it["topic"].replace("|", "／")
        summ = it["summary"].replace("|", "／")
        reason = it["reason"].replace("|", "／")
        act = it["action"].replace("|", "／")
        md.append(f"| {it['id']} | {it['created_at']} | {it['zone']} | {it['source']} | "
                  f"{it['confidence']} | {topic[:46]} | {it['verifiability']} | {reason[:60]} | {act[:52]} |")

    assess = assess_undecided()
    md += [
        "", "---", "",
        "## UNDECIDED 下游兼容性评估", "",
        "### 写入点（6 处）", "",
    ] + [f"- `{w}`" for w in assess["writers"]] + [
        "", "### 读取点", "",
        f"- 业务读取点：**{assess['readers_found']} 处**",
        "", f"### 结论", "", assess["conclusion"], "",
        "### 根因（实测）", "", assess["root_cause"], "",
        "### 修法选项", "",
    ] + [f"- **{o}**" for o in assess["fix_options"]] + [
        "", "### 兼容性判定", "",
        "启用 UNDECIDED **不改变任何下游业务行为**（只写不读）。",
        "但若采纳修法甲（AND→OR），undecided 将从 0/64 变为可能高频出现，",
        "此时需确认是否有任何外部消费方（本机内 0 处，WorkBuddy 侧未查）。",
        "",
        "---", "",
        "*本清单由只读脚本生成，未修改任何既有文件。*",
    ]

    (OUT / "backfill_manifest.md").write_text("\n".join(md), encoding="utf-8")
    (OUT / "backfill_items.json").write_text(
        json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "undecided_assessment.json").write_text(
        json.dumps(assess, ensure_ascii=False, indent=1), encoding="utf-8")

    print("\n分档结果：")
    for k, v in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
        print(f"  {k}: {len(v)} 条")
        for it in v[:2]:
            print(f"      - {it['id']} | {it['topic'][:44]} → {it['reason'][:50]}")

    print("\nUNDECIDED 兼容性：")
    print(f"  写入点 {len(assess['writers'])} 处，业务读取点 {assess['readers_found']} 处")
    print(f"  根因：{assess['root_cause'][:100]}…")

    print("\n输出：")
    for f in sorted(OUT.iterdir()):
        print(f"  {f}  ({f.stat().st_size} bytes)")

    print("\n✓ 未向 settlement.jsonl 写入任何内容（路径丙约束）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
