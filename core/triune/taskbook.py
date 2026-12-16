#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""任务能力账本 —— 用「既有真实任务」度量三我体系的智慧是否成长。

与 ledger.jsonl 的区别：
  ledger   = 单次协商的可证伪预期（决策维度，一次一结）
  taskbook = 同一任务上的多次介入（任务维度，可看时间序列）

为什么需要它：
  回答「体系在多跑任务后是否变聪明」，必须回答三件事——
    1. 有没有客观可观测的真值（不是模型自评）
    2. 有没有预登记的预测（不是事后归因）
    3. 有没有随时间变化的序列（不是单点快照）
  既有任务天然满足第 1 条（曝光量、上架成功率、评分、违规率都是客观数），
  本模块负责第 2、3 条。

铁律：
  - 判定一律由代码数值比较得出，**不交给 LLM**（功能必须代码化）
  - 预测必须在观测前登记**并锁定**，回填时不得修改 target
  - 无对照基线时须显式标注「无基线」
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TASKS = ROOT / "taskbook.jsonl"

OPS = {">=": lambda a, t: a >= t, "<=": lambda a, t: a <= t,
       ">": lambda a, t: a > t, "<": lambda a, t: a < t,
       "==": lambda a, t: abs(a - t) < 1e-9}


# ── 存取 ──────────────────────────────────────────────────────
def load():
    if not TASKS.exists():
        return []
    return [json.loads(l) for l in TASKS.read_text(encoding="utf-8").splitlines() if l.strip()]


def save(rows):
    TASKS.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8")


def find(tid):
    for r in load():
        if r["id"] == tid:
            return r
    return None


def _new_id(prefix):
    s = prefix.strip()
    slug = "".join(c for c in s if c.isalnum())
    return slug[:8] or "task"


# ── 命令 ──────────────────────────────────────────────────────
def cmd_init(name, metric, unit, baseline=None, baseline_note=""):
    rows = load()
    tid = _new_id(name)
    if any(r["id"] == tid for r in rows):
        tid = tid + "-" + datetime.now().strftime("%H%M")
    rows.append({
        "id": tid, "name": name, "metric": metric, "unit": unit,
        "baseline": baseline,
        "baseline_note": baseline_note or ("无基线" if baseline is None else ""),
        "created": datetime.now().isoformat(timespec="seconds"),
        "predictions": [],
    })
    save(rows)
    print(f"✓ 任务已建档: {tid}　{name}")
    print(f"  观测指标: {metric}（{unit}）　基线: "
          f"{baseline if baseline is not None else '未登记（无基线，命中率仍可算，趋势不可算）'}")
    print("  下一步: taskbook.py predict --task %s --target <值> --op >= --due <日期>" % tid)
    return 0


def cmd_predict(tid, target, op, due, note="", source=""):
    if op not in OPS:
        print(f"错误：op 必须是 {list(OPS)} 之一", file=sys.stderr)
        return 1
    rows = load()
    task = next((r for r in rows if r["id"] == tid), None)
    if not task:
        print(f"错误：任务 {tid} 不存在", file=sys.stderr)
        return 1
    if target is None:
        print("错误：预测必须是数值，不接受「效果会更好」这类不可证伪表述", file=sys.stderr)
        return 1
    pid = "P%d" % (len(task["predictions"]) + 1)
    task["predictions"].append({
        "pid": pid, "target": target, "op": op, "due": due,
        "note": note, "source": source or ("自我" if source == "" else source),
        "declared": datetime.now().isoformat(timespec="seconds"),
        "actual": None, "verdict": "",
    })
    save(rows)
    print(f"✓ 预测已锁定 {pid}: {metric_str(task)}{op}{target}　到期 {due}")
    print("  预测登记后即锁定，回填时不得修改。")
    return 0


def metric_str(t):
    return f"{t['metric']} "


def cmd_fill(tid, pid, actual):
    rows = load()
    task = next((r for r in rows if r["id"] == tid), None)
    if not task:
        print(f"错误：任务 {tid} 不存在", file=sys.stderr)
        return 1
    p = next((x for x in task["predictions"] if x["pid"] == pid), None)
    if not p:
        print(f"错误：预测 {pid} 不存在", file=sys.stderr)
        return 1
    hit = OPS[p["op"]](actual, p["target"])
    p["actual"] = actual
    p["verdict"] = "命中" if hit else "偏离"
    p["settled"] = datetime.now().isoformat(timespec="seconds")
    save(rows)
    print(f"{pid}: 预测 {p['op']}{p['target']} vs 实际 {actual} → {p['verdict']}")
    return 0


def _verdicts(task):
    return [p for p in task["predictions"] if p.get("verdict")]


def cmd_report():
    rows = load()
    if not rows:
        print("无任务记录。先: taskbook.py init --name \"任务名\" --metric \"指标\" --unit \"单位\" --baseline <值>")
        return 0
    print("=" * 74)
    print("任务能力账本 —— 三我体系在既有任务上的实证")
    print("=" * 74)
    tot, hit = 0, 0
    for t in rows:
        vs = _verdicts(t)
        h = sum(1 for v in vs if v["verdict"] == "命中")
        tot += len(vs)
        hit += h
        rate = round(h / len(vs) * 100) if vs else None
        print(f"\n【{t['id']}】{t['name']}")
        print(f"   指标 {t['metric']}（{t['unit']}）　基线 "
              f"{t['baseline'] if t['baseline'] is not None else '未登记'}")
        if not vs:
            print("   预测 0 条 —— **无法证明任何能力**，须先登记预测")
            continue
        print(f"   预测 {len(vs)} 条 / 命中 {h}  → 命中率 {rate}%")
        for v in vs:
            mark = "✓" if v["verdict"] == "命中" else "✗"
            print(f"     {mark} {v['pid']} {v['op']}{v['target']} vs {v['actual']}  "
                  f"(声明 {v['declared'][:10]})")
    print("\n" + "-" * 74)
    print(f"总计：{tot} 条预测 / 命中 {hit}"
          + (f" → 综合命中率 {round(hit/tot*100)}%" if tot else " → **零样本，无法判定**"))
    return 0


def cmd_curve(tid):
    """同一任务随时间的能力曲线 —— 这是「是否在成长」的直接证据。"""
    t = find(tid)
    if not t:
        print(f"错误：任务 {tid} 不存在", file=sys.stderr)
        return 1
    vs = _verdicts(t)
    print(f"=== {t['id']} {t['name']} 能力曲线 ===")
    print(f"指标 {t['metric']}（{t['unit']}）　基线 {t['baseline']}")
    if len(vs) < 4:
        print(f"\n已结算 {len(vs)} 条 —— **少于 4 条，不构成趋势**。")
        print(("需要 ≥4 条才能谈成长：少于 4 条时，任何「变好了」的说法都可能是噪声。\n"
               "这与 P1 实验同一纪律：n=1 不是实验。"))
        return 0
    half = len(vs) / 2
    early, late = vs[:half], vs[half:]
    e = sum(1 for v in early if v["verdict"] == "命中") / len(early)
    l = sum(1 for v in late if v["verdict"] == "命中") / len(late)
    print(f"\n  前半段（{len(early)} 条）命中率 {round(e*100)}%")
    print(f"  后半段（{len(late)} 条）命中率 {round(l*100)}%")
    delta = round((l - e) * 100)
    if delta > 0:
        verdict = f"↑ 提升 {delta} 个百分点"
    elif delta == 0:
        verdict = "→ 持平"
    else:
        verdict = f"↓ 下降 {abs(delta)} 个百分点（**须警觉**：劣化优先于自我表扬）"
    print(f"  → {verdict}")
    print(f"\n样本 {len(vs)} 条，仍属小样本。判据建议：≥8 条且后半段显著高于前半段才宣称成长。")
    return 0


def cmd_list():
    rows = load()
    if not rows:
        print("无任务。")
        return 0
    print(f"{'id':<12}{'任务':<26}{'预测':<6}{'已结算':<8}基线")
    print("-" * 66)
    for t in rows:
        vs = _verdicts(t)
        print(f"{t['id']:<12}{t['name'][:24]:<26}{len(t['predictions']):<6}{len(vs):<8}"
              f"{t['baseline']}")
    return 0


def main():
    ap = argparse.ArgumentParser(description="任务能力账本")
    sub = ap.add_subparsers(dest="cmd")

    i = sub.add_parser("init", help="为一个既有任务建档")
    i.add_argument("--name", required=True)
    i.add_argument("--metric", required=True, help="客观可观测指标名")
    i.add_argument("--unit", required=True)
    i.add_argument("--baseline", type=float, default=None, help="干预前基线值")
    i.add_argument("--baseline-note", default="")

    p = sub.add_parser("predict", help="登记一条数值预测并锁定")
    p.add_argument("--task", required=True)
    p.add_argument("--target", type=float, required=True)
    p.add_argument("--op", default=">=", choices=list(OPS))
    p.add_argument("--due", required=True, help="观测日期 YYYY-MM-DD")
    p.add_argument("--note", default="")
    p.add_argument("--source", default="自我", help="预测来源：自我/本我代拟/其他")

    f = sub.add_parser("fill", help="回填实际观测值，代码判定命中/偏离")
    f.add_argument("--task", required=True)
    f.add_argument("--pid", required=True)
    f.add_argument("--actual", type=float, required=True)

    c = sub.add_parser("curve", help="同一任务的能力曲线")
    c.add_argument("--task", required=True)

    sub.add_parser("report", help="全任务汇总")
    sub.add_parser("list", help="列出任务")

    args = ap.parse_args()
    if args.cmd == "init":
        return cmd_init(args.name, args.metric, args.unit, args.baseline, args.baseline_note)
    if args.cmd == "predict":
        return cmd_predict(args.task, args.target, args.op, args.due, args.note, args.source)
    if args.cmd == "fill":
        return cmd_fill(args.task, args.pid, args.actual)
    if args.cmd == "curve":
        return cmd_curve(args.task)
    if args.cmd == "report":
        return cmd_report()
    if args.cmd == "list":
        return cmd_list()
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
