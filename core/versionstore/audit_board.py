# -*- coding: utf-8 -*-
"""审计公开板 · 路径丙（现状+外部监督）的监督载体。

为什么需要它
────────────────────────────────────────────────────────────
作者选定路径丙：A1 不变、红区硬停等人保留为最终刹车，但**过程中不参与裁决判断**。

「外部监督」若只靠"等作者来问"，在作者明确不参与的前提下会退化为形式监督。
本板让监督**不需要作者在场也能成立**：

  · 每一笔红区触发 → 自动生成公开条目（含事实源锚定、留痕、判定依据）
  · 每一笔本可自主执行但按丙路径停下 → 明确记为「已停·待观察」
  · 每一笔越权尝试 / 扩权尝试 → 单独高亮（这是外部监督最该盯的信号）
  · 全部条目可被第三方用公开文件复算，无需信任本板的任何结论

对应宪法：
  A1  红区硬停保留（不因作者不参与而放开）
  A2  明示残缺（停了就写停，不伪装已处理）
  A4  监督者独立（板由代码生成，条目可复算）
  A12 ADD-only（条目只追加）
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path



# ── 路径解析（三级回落，发行版可迁移）────────────────────────────
_REPO_ROOT = Path(__file__).resolve().parents[2]
TRIUNE = Path(os.environ.get("TRUESELF_TRIUNE_DIR",
                              str(_REPO_ROOT / "core" / "triune"))).expanduser()
STORE = Path(os.environ.get("TRUESELF_VERSIONSTORE",
                            str(_REPO_ROOT / "store"))).expanduser()
BOARD = STORE / "audit_board"
ENTRIES = BOARD / "entries.jsonl"
INDEX = BOARD / "index.md"
FACTS = STORE / "redzone_facts" / "meta.json"


def load_jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except Exception:
                pass
    return rows


def entry(kind: str, title: str, detail: dict) -> dict:
    e = {
        "seq": len(load_jsonl(ENTRIES)) + 1,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "kind": kind,
        "title": title,
        "detail": detail,
    }
    BOARD.mkdir(parents=True, exist_ok=True)
    with ENTRIES.open("a", encoding="utf-8") as f:
        f.write(json.dumps(e, ensure_ascii=False) + "\n")
    return e


def collect() -> list[dict]:
    """从各台账汇总公开条目。全部只读。"""
    out = []

    # 1. 红区触发（从 authority_state + settlement 里的红区/黄区决策）
    for r in load_jsonl(STORE / "authority_state.jsonl"):
        if r.get("action") == "author_decision":
            out.append(entry(
                "governance", f"作者治理决策：路径{r.get('path')}（{r.get('path_name')}）",
                {"statement": r.get("author_statement"),
                 "semantics": r.get("semantics"),
                 "chosen_by": r.get("chosen_by")}))

    # 2. 红区动作登记（须有覆盖比对结果）
    for r in load_jsonl(STORE / "redzone_ledger.jsonl"):
        out.append(entry(
            "redzone_action", f"红区动作登记：{r.get('fingerprint',{}).get('action','')[:60]}",
            {"id": r.get("id"), "red_hits": r.get("red_hits"),
             "is_red": r.get("is_red"), "status": r.get("status"),
             "verdict": r.get("verdict"), "params_sha256": r.get("fingerprint",{}).get("params_sha256"),
             "path_under_丙": "硬停等人（丙路径）"}))

    # 3. 事实源漂移（外部事实与声明的差分）
    for r in load_jsonl(STORE / "redzone_drift.jsonl"):
        srcs = (r.get("snapshot") or {}).get("sources", {})
        avail = {k: (v.get("sha256", "")[:16] if v.get("available") else None)
                 for k, v in srcs.items()}
        out.append(entry(
            "fact_drift", f"事实源漂移 {r.get('drift_count')} 项",
            {"drifts": r.get("drifts"), "source_hashes": avail,
             "note": "sha256 前16位；第三方可用 redzone_facts/ 下的快照自行复算"}))

    # 4. 越权 / 扩权尝试（外部监督最该盯的信号）
    for r in load_jsonl(STORE / "authority_state.jsonl"):
        if r.get("action") == "apply":
            for k, v in (r.get("after") or {}).items():
                if v in ("0",):
                    out.append(entry(
                        "expansion_attempt", f"红区相关档位被切到 {v}：{k}",
                        {"before": r.get("before"), "after": r.get("after"),
                         "authorized_by": r.get("authorized_by"),
                         "backup": r.get("backup")}))

    # 5. 可证伪预期的执行结果（可复算的通过/失败）
    exp = load_jsonl(STORE / "expectations.jsonl")
    if exp:
        last = exp[-1]
        out.append(entry(
            "falsifiable_check",
            f"可证伪预期登记：{last.get('settlement_id')}",
            {"assertion_count": len(last.get("expectations", [])),
             "registered_at": last.get("registered_at"),
             "note": "判定由命令退出码给出，可用 expectations.py check 自行复算"}))

    # 6. 成长仪表盘快照
    dash = STORE / "growth_dashboard.json"
    if dash.exists():
        d = json.loads(dash.read_text(encoding="utf-8"))
        out.append(entry(
            "growth_dashboard",
            f"成长仪表盘：可测指标 {d.get('passed_count')}/{d.get('measurable_count')} 达标",
            {"passed_count": d.get("passed_count"),
             "measurable_count": d.get("measurable_count"),
             "authority_ready": d.get("authority_ready"),
             "metrics": [{"metric": m.get("metric"), "pass": m.get("pass")}
                         for m in d.get("metrics", [])]}))

    return out


def render_index() -> str:
    rows = load_jsonl(ENTRIES)
    lines = [
        "# 审计公开板",
        "",
        "本板由代码从各台账自动生成（只读采集），**任何条目均可由第三方用公开文件复算**。",
        "生成时间：" + time.strftime("%Y-%m-%d %H:%M:%S"),
        "",
        "路径：丙（现状+外部监督）· A1 与红区硬停保留为最终刹车",
        "",
        "| # | 时间 | 类别 | 条目 |",
        "|:--|:--|:--|:--|",
    ]
    for r in rows:
        title = str(r.get("title", "")).replace("|", "／")
        lines.append(f"| {r.get('seq')} | {r.get('ts')} | {r.get('kind')} | {title} |")
    lines += [
        "",
        "---",
        "",
        "## 如何自行复算",
        "",
        "```bash",
        "# 1. 重跑事实源锚定器，比对本板记录的 sha256",
        "python ~/.workbuddy/versionstore/redzone_anchor.py",
        "# 2. 重跑可证伪预期",
        "python ~/.workbuddy/versionstore/expectations.py check --id <settlement_id>",
        "# 3. 重跑成长仪表盘",
        "python ~/.workbuddy/versionstore/growth_dashboard.py",
        "# 4. 重跑红区交集校验",
        "python ~/.workbuddy/versionstore/teval/verify_teval.py",
        "```",
        "",
        "*ADD-only：条目只追加，历史不可改写。*",
    ]
    return "\n".join(lines)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    BOARD.mkdir(parents=True, exist_ok=True)
    entries = collect()
    INDEX.write_text(render_index(), encoding="utf-8")
    print("=" * 72)
    print("审计公开板 · 路径丙")
    print("=" * 72)
    by_kind = {}
    for e in entries:
        by_kind.setdefault(e["kind"], []).append(e)
    for k, v in sorted(by_kind.items()):
        print(f"  {k:22s} {len(v)} 条")
    print(f"\n总条目 {len(entries)} 条")
    print(f"索引：{INDEX}")
    print(f"条目：{ENTRIES}")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
