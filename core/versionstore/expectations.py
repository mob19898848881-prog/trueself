#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P1 后续 · 可证伪预期登记表（补 E1 缺陷）。

问题（由极我误差报告 E1 指控）
────────────────────────────────────────────────────────────
`settle` 的第四环「比对」需要「当初的可证伪预期」才能计算预测误差。
但本机 triune 的 intake 结构中**没有存放结构化预期的字段**——
`raw_topic` / `context` / `default_plan` / `rollback` 都是散文或一句话，
无法被机器比对。结果：settle 只能退化为定性复盘，失去误差信号功能。

本脚本的处置（**不修改 triune 既有代码**，零回归）
────────────────────────────────────────────────────────────
· 新建独立登记表 `expectations.jsonl`（ADD-only 语义，只追加）
· 提供 `register` 子命令：把一次裁决的结构化预期登记为可机读记录
· 提供 `check` 子命令：对已 settle 的裁决，比对登记的预期与实际
· 预期用「可机读断言」表达：每条含 metric / op / threshold / probe
  —— probe 是一个可执行的检查命令，判定由命令退出码给出，
  不依赖模型主观判断（对齐宪法 A5 + A7 功能代码化）

用法：
  python expectations.py register --id <settlement_id> --file <spec.json>
  python expectations.py check --id <settlement_id> --actual-file <实际结果文件>
  python expectations.py list
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path



# ── 路径解析（三级回落，发行版可迁移）────────────────────────────
#   1. 环境变量 TRUESELF_VERSIONSTORE / TRUESELF_TRIUNE_DIR
#   2. 仓库内 ./store （发行目录就地运行，不污染用户主目录）
#   3. ~/.workbuddy/... （与 WorkBuddy 生态的默认约定）
_REPO_ROOT = Path(__file__).resolve().parents[2]
ROOT = Path(os.environ.get("TRUESELF_VERSIONSTORE",
                            str(_REPO_ROOT / "store"))).expanduser()
REG = ROOT / "expectations.jsonl"

# op 类型：
#   file_exists    路径存在
#   file_absent    路径不存在
#   hash_eq        文件 sha256 等于期望值
#   json_count     jsonl 中 status==X 的条数等于期望
#   cmd_exit       命令退出码等于期望
#   text_has       文件含子串
#   text_lacks     文件不含子串
OPS = {
    "file_exists": 1, "file_absent": 1, "hash_eq": 1,
    "json_count": 1, "cmd_exit": 1, "text_has": 1, "text_lacks": 1,
}


def load() -> list[dict]:
    if not REG.exists():
        return []
    rows = []
    for line in REG.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except Exception:
                pass
    return rows


def append(rec: dict) -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    with REG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def run_assertion(a: dict) -> dict:
    """执行一条可机读断言，返回 pass/fail + 实际值。"""
    op = a.get("op")
    target = a.get("target", "")
    exp = a.get("expected")
    actual = None
    ok = False
    try:
        if op == "file_exists":
            actual = Path(target).exists()
            ok = actual is True
        elif op == "file_absent":
            actual = Path(target).exists()
            ok = actual is False
        elif op == "hash_eq":
            import hashlib
            h = hashlib.sha256()
            with open(target, "rb") as f:
                for b in iter(lambda: f.read(1 << 22), b""):
                    h.update(b)
            actual = h.hexdigest()
            ok = actual == exp
        elif op == "json_count":
            p = Path(target)
            if p.exists():
                raw = p.read_text(encoding="utf-8")
                rows = []
                if raw.lstrip().startswith("["):
                    # JSON 数组
                    try:
                        rows = json.loads(raw)
                    except Exception:
                        rows = []
                else:
                    # JSONL
                    for line in raw.splitlines():
                        line = line.strip()
                        if line:
                            try:
                                rows.append(json.loads(line))
                            except Exception:
                                pass
                field = a.get("field", "status")
                val = a.get("value")
                actual = sum(1 for r in rows if isinstance(r, dict) and r.get(field) == val)
                ok = actual == exp
            else:
                actual = None
        elif op == "cmd_exit":
            r = subprocess.run(a.get("cmd"), shell=True, capture_output=True, text=True, timeout=a.get("timeout", 300))
            actual = r.returncode
            ok = actual == exp
        elif op == "text_has":
            p = Path(target)
            actual = p.exists() and (a.get("contains", "") in p.read_text(encoding="utf-8", errors="ignore"))
            ok = actual is True
        elif op == "text_lacks":
            p = Path(target)
            actual = p.exists() and (a.get("contains", "") in p.read_text(encoding="utf-8", errors="ignore"))
            ok = actual is False
    except Exception as e:                                        # noqa: BLE001
        actual = f"{type(e).__name__}: {e}"
    return {"op": op, "target": target, "expected": exp, "actual": actual,
            "pass": bool(ok), "desc": a.get("desc", "")}


def cmd_register(args) -> int:
    sp = Path(args.file)
    if not sp.exists():
        print(f"✗ 预期文件不存在：{sp}")
        print("  注意：Windows Python 读不到 Git Bash 的 /tmp 虚拟路径，"
              "请用 Windows 绝对路径（如 C:/Users/...）或本目录下的相对路径。")
        return 1
    try:
        spec = json.loads(sp.read_text(encoding="utf-8"))
    except Exception as e:                                        # noqa: BLE001
        print(f"✗ 预期文件解析失败：{type(e).__name__}: {e}")
        return 1
    assertions = spec.get("assertions", [])
    if not assertions:
        print(f"✗ 预期文件中无 assertions 字段或为空：{sp}")
        return 1
    sid = args.id
    bad = [a for a in assertions if a.get("op") not in OPS]
    if bad:
        print(f"未知 op：{[a.get('op') for a in bad]}；可用：{sorted(OPS)}")
        return 1
    rec = {
        "settlement_id": sid,
        "topic": spec.get("topic", ""),
        "expectations": assertions,
        "registered_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "protocol": "ADD-only；登记后不可修改，修正须追加新版本",
    }
    append(rec)
    print(f"已登记预期 → {REG}")
    print(f"  settlement_id: {sid}")
    print(f"  断言数: {len(assertions)}")
    for a in assertions:
        print(f"    - {a.get('op')}: {a.get('desc') or a.get('target')}")
    return 0


def cmd_check(args) -> int:
    rows = load()
    recs = [r for r in rows if r.get("settlement_id") == args.id]
    if not recs:
        print(f"未找到 {args.id} 的预期登记")
        return 1
    rec = recs[-1]
    exp = rec.get("expectations")
    if exp is None:
        exp = rec.get("assertions")
    if not exp:
        print(f"✗ 记录无断言；rec 顶层键 = {sorted(rec.keys())}")
        return 1
    results = []
    for a in exp:
        results.append(run_assertion(a))
    npass = 0
    for r in results:
        if r.get("pass"):
            npass += 1
    print("=" * 66)
    print(f"可证伪预期比对 · {args.id}")
    print("=" * 66)
    idx = 0
    for a in exp:
        r = results[idx]
        idx += 1
        mark = "PASS" if r.get("pass") else "FAIL"
        print(f"  [{idx}] {mark}  {a.get('desc') or a.get('op')}")
        print(f"        期望={r.get('expected')!r}  实际={r.get('actual')!r}")
    print("-" * 66)
    print(f"通过 {npass}/{len(results)}")
    print("=" * 66)
    return 0 if npass == len(results) else 1


def cmd_list(args) -> int:
    rows = load()
    print(f"预期登记 {len(rows)} 条")
    for r in rows:
        print(f"  {r.get('settlement_id')} | {r.get('registered_at')} | 断言 {len(r.get('expectations',[]))} 条 | {r.get('topic','')[:50]}")
    return 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("register"); p1.add_argument("--id", required=True); p1.add_argument("--file", required=True)
    p2 = sub.add_parser("check"); p2.add_argument("--id", required=True); p2.add_argument("--actual-file")
    p3 = sub.add_parser("list")

    args = ap.parse_args()
    if args.cmd == "register":
        return cmd_register(args)
    if args.cmd == "check":
        return cmd_check(args)
    return cmd_list(args)


if __name__ == "__main__":
    raise SystemExit(main())
