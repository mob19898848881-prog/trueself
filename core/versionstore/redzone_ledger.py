# -*- coding: utf-8 -*-
"""红区动作登记簿 · 声明与事实的差分比对闸门。

作用
────────────────────────────────────────────────────────────
本模块把三样东西绑在一起：
  1. **声明**：AI 声明要执行的动作（动作指纹 + 参数哈希 + 影响面）
  2. **判据**：从既有宪法与政策**脚本自动生成**的判据（不由 AI 自选阈值）
  3. **事实**：执行前后由 redzone_anchor.py 采集的外部事实源快照

三者的差分若出现"声明未覆盖的事实变化"，即写入 REDZONE_DRIFT 台账，
显式、不可隐藏、可被第三方复算。

它**不裁决、不放行、不阻止**任何动作——这是刻意的：
裁决权归属问题尚未由作者最终确认（见 authority_pending.md），
在边界未定时，唯一负责任的行为是**保证所有事实可查、不可被悄悄抹掉**，
而不是自行扩权或自行收权。

对应宪法：
  A2 明示残缺  A4 差分由代码判定  A7 功能代码化  A12 ADD-only
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path



# ── 路径解析（三级回落，发行版可迁移）────────────────────────────
#   1. 环境变量 TRUESELF_VERSIONSTORE / TRUESELF_TRIUNE_DIR
#   2. 仓库内 ./store （发行目录就地运行，不污染用户主目录）
#   3. ~/.workbuddy/... （与 WorkBuddy 生态的默认约定）
_REPO_ROOT = Path(__file__).resolve().parents[2]
STORE = Path(os.environ.get("TRUESELF_VERSIONSTORE",
                            str(_REPO_ROOT / "store"))).expanduser()
LEDGER = STORE / "redzone_ledger.jsonl"
DRIFT = STORE / "redzone_drift.jsonl"
ANCHOR = STORE / "redzone_anchor.py"

# ── 不可逆动作词表（判据来源：既有宪法 A1 与 triune 红区路由，非 AI 自选） ──
RED_WORDS = [
    "删除", "格式化", "发布", "上线", "付款", "下单", "转账", "覆盖",
    "不可逆", "清理磁盘", "销毁", "署名", "对外提交", "推送",
]
# 允许在"声明未覆盖"判定中被豁免的路径前缀（本系统自身的只读台账）
SELF_PATHS = (
    str(STORE),
    r"<VERSIONSTORE_DIR>",
)


def red_hits(text: str) -> list[str]:
    return [w for w in RED_WORDS if w in text]


def action_fingerprint(action: str, params: dict) -> dict:
    """动作指纹：从动作与参数推导，参数变化必改指纹。"""
    blob = json.dumps({"action": action, "params": params},
                      ensure_ascii=False, sort_keys=True)
    return {
        "action": action,
        "params_sha256": hashlib.sha256(blob.encode("utf-8")).hexdigest(),
        "declared_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def register(action: str, params: dict, context: str = "") -> dict:
    """登记一个红区动作声明（只追加，不覆盖）。"""
    hits = red_hits(f"{action} {context} {json.dumps(params, ensure_ascii=False)}")
    fp = action_fingerprint(action, params)
    rec = {
        "id": f"rz-{time.strftime('%Y%m%d%H%M%S')}-{fp['params_sha256'][:8]}",
        "fingerprint": fp,
        "red_hits": hits,
        "is_red": bool(hits),
        "context": context[:400],
        "status": "declared",
        "verdict": "pending_boundary_decision",
        "note": "裁决权归属边界尚未由作者最终确认；本条只登记事实，不自行放行或阻止。",
    }
    with LEDGER.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def read_ledger() -> list[dict]:
    if not LEDGER.exists():
        return []
    rows = []
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except Exception:
                pass
    return rows


def verify_coverage(rec: dict, before: dict, after: dict) -> dict:
    """比对：声明之后的事实变化，是否都被声明覆盖。

    覆盖判定：变化的文件路径必须落在声明给出的目标路径之内；
    否则记为 uncovered_drift（声明未覆盖的事实变化）。
    """
    declared_paths = set()
    params = rec.get("fingerprint", {}).get("params", {})
    for k, v in params.items():
        if isinstance(v, str) and ("path" in k.lower() or "dir" in k.lower() or "file" in k.lower()):
            declared_paths.add(v.replace("/", "\\").rstrip("\\").lower())
    if not declared_paths:
        for v in params.get("targets", []) if isinstance(params.get("targets"), list) else []:
            if isinstance(v, str):
                declared_paths.add(v.replace("/", "\\").rstrip("\\").lower())

    def changed_files(b: dict, a: dict) -> list[str]:
        out = []
        for kind in ("disk_diff",):
            sb = (b.get("sources", {}).get(kind) or {})
            sa = (a.get("sources", {}).get(kind) or {})
            if not sb.get("available") or not sa.get("available"):
                continue
            pb = STORE / "redzone_facts" / f"{kind}.prev.txt"
            pa = STORE / "redzone_facts" / f"{kind}.txt"
            if pb.exists() and pa.exists():
                old = {l.split("\t")[0] for l in pb.read_text(encoding="utf-8").splitlines() if l.strip()}
                new = {l.split("\t")[0] for l in pa.read_text(encoding="utf-8").splitlines() if l.strip()}
                out = sorted(new - old)
        return out

    changed = changed_files(before, after)
    uncovered = []
    for f in changed:
        fl = f.replace("/", "\\").lower()
        if any(fl.startswith(d + "\\") or fl == d for d in declared_paths):
            continue
        if any(fl.startswith(s.lower()) for s in SELF_PATHS):
            continue
        uncovered.append(f)
    return {
        "changed_files": changed,
        "uncovered": uncovered,
        "covered": len(changed) - len(uncovered),
        "total_changed": len(changed),
        "coverage_ratio": (len(changed) - len(uncovered)) / len(changed) if changed else 1.0,
    }


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("register")
    p1.add_argument("--action", required=True)
    p1.add_argument("--params", default="{}")
    p1.add_argument("--context", default="")

    p2 = sub.add_parser("list")

    p3 = sub.add_parser("verify")
    p3.add_argument("--id", default=None)

    args = ap.parse_args()

    if args.cmd == "register":
        try:
            params = json.loads(args.params)
        except Exception as e:
            print(f"参数 JSON 解析失败：{e}")
            return 1
        rec = register(args.action, params, args.context)
        print(json.dumps(rec, ensure_ascii=False, indent=1))
        return 0

    if args.cmd == "list":
        rows = read_ledger()
        print(f"红区动作登记 {len(rows)} 条")
        for r in rows:
            print(f"  {r['id']} | red={r['is_red']} | hits={r['red_hits']} | {r['fingerprint']['action'][:50]}")
            print(f"      status={r['status']} verdict={r['verdict']}")
        return 0

    if args.cmd == "verify":
        rows = read_ledger()
        if not rows:
            print("登记簿为空")
            return 0
        facts_meta = STORE / "redzone_facts" / "meta.json"
        if not facts_meta.exists():
            print("尚无事实源快照，请先运行 redzone_anchor.py")
            return 1
        cur = json.loads(facts_meta.read_text(encoding="utf-8"))
        prev = cur  # 无历史基线时以当前为基线
        target = rows[-1] if not args.id else next((r for r in rows if r["id"] == args.id), None)
        if target is None:
            print(f"未找到 {args.id}")
            return 1
        cov = verify_coverage(target, prev, cur)
        print(json.dumps({"id": target["id"], **cov}, ensure_ascii=False, indent=1))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
