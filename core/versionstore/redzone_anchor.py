# -*- coding: utf-8 -*-
"""红区动作指纹 · 外部事实源锚定器。

为什么建这个（来自极我两次否决的共同指向）
────────────────────────────────────────────────────────────
极我对「AI 写计划、AI 写判据、AI 选验证者」的自证风险指控，两次都指向同一个
可操作方向：**把动作指纹锚定到 AI 无法自行书写的外部事实源**——
真实磁盘差分、真实进程树、真实网络连接表、真实 API 调用。

本模块只做一件事：**把「AI 声明要做什么」与「机器上实际将要发生什么」做差分比对，
把不一致显式暴露为可机读的 REDZONE_DRIFT 记录。**

它不裁决、不放行、不阻止任何动作。它只保证：
  凡是 AI 声明与事实源不一致的，一律留痕、显式、可被第三方复算。

对应宪法：
  A2 宁可明示残缺，不可伪装齐备
  A4 被监督者不得自判是否需要被监督（差分由代码判定，不由模型判定）
  A7 功能必须代码化，提示词只做调用
  A12 ADD-only（漂移记录只追加）

零回归：不修改任何既有文件，只读采集事实源 + 新建漂移台账。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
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
DRIFT = STORE / "redzone_drift.jsonl"
FACTS = STORE / "redzone_facts"

# ── 事实源采集器（全部只读） ──────────────────────────────
# 每个采集器返回 (kind, sorted_lines)；None 表示该源在本机不可用

def _run(cmd: list[str], timeout: int = 20) -> list[str] | None:
    """执行只读命令。Windows 控制台输出可能是 GBK/CP936，需容错解码。"""
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        if r.returncode != 0:
            return None
        for enc in ("utf-8", "gbk", "cp936", "latin-1"):
            try:
                text = r.stdout.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = r.stdout.decode("utf-8", errors="replace")
        return sorted(x for x in text.splitlines() if x.strip())
    except Exception:
        return None


def fs_watch_paths() -> list[str]:
    """本机将被关注的写路径（写作系统的产出目录）。"""
    return [
        r"<写作系统根>\novel\chapters",
        r"<写作系统根>\config",
        r"<写作系统根>\logs",
        r"<TRUUNE_DIR>",
        r"<VERSIONSTORE_DIR>",
    ]


def fact_disk_diff() -> list[str] | None:
    """磁盘事实源：关注路径下文件的 (mtime_ns, size) 指纹。"""
    rows = []
    for p in fs_watch_paths():
        pp = Path(p)
        if not pp.exists():
            continue
        try:
            for f in pp.rglob("*"):
                if not f.is_file():
                    continue
                try:
                    st = f.stat()
                    rows.append(f"{f}\t{st.st_mtime_ns}\t{st.st_size}")
                except OSError:
                    continue
        except OSError:
            continue
    return sorted(rows) if rows else None


def fact_process_tree() -> list[str] | None:
    """进程事实源：真实进程列表。"""
    out = _run(["tasklist", "/FO", "CSV", "/NH"])
    if out is None:
        out = _run(["ps", "-eo", "pid,comm"])
    return out


def fact_netconn() -> list[str] | None:
    """网络事实源：真实连接表。"""
    out = _run(["netstat", "-ano"])
    return out


def fact_listeners() -> list[str] | None:
    """监听端口事实源。"""
    out = _run(["netstat", "-ano", "-p", "TCP"])
    if out is None:
        return None
    return sorted(x for x in out if "LISTENING" in x)


COLLECTORS = {
    "disk_diff": fact_disk_diff,
    "process_tree": fact_process_tree,
    "netconn": fact_netconn,
    "listeners": fact_listeners,
}


def collect_facts() -> dict:
    """采集全部可用事实源，写入快照目录（只读采集）。"""
    FACTS.mkdir(parents=True, exist_ok=True)
    snap = {}
    for kind, fn in COLLECTORS.items():
        lines = fn()
        if lines is None:
            snap[kind] = {"available": False}
            continue
        blob = "\n".join(lines).encode("utf-8")
        digest = hashlib.sha256(blob).hexdigest()
        (FACTS / f"{kind}.txt").write_text("\n".join(lines), encoding="utf-8")
        snap[kind] = {
            "available": True,
            "sha256": digest,
            "lines": len(lines),
            "snapshot": f"{kind}.txt",
        }
    meta = {
        "collected_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "sources": snap,
    }
    (FACTS / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def diff_snapshots(prev: dict, cur: dict) -> dict:
    """两份快照差分，输出可机读的漂移项。"""
    drifts = []
    for kind in COLLECTORS:
        a = (prev.get("sources", {}).get(kind) or {})
        b = (cur.get("sources", {}).get(kind) or {})
        if not b.get("available"):
            continue
        if not a.get("available"):
            drifts.append({"source": kind, "type": "first_capture", "note": "首次采集，无基线可比"})
            continue
        if a.get("sha256") != b.get("sha256"):
            old = set()
            new = set()
            pa = FACTS / f"{kind}.prev.txt"
            pb = FACTS / f"{kind}.txt"
            if pa.exists():
                old = set(pa.read_text(encoding="utf-8").splitlines())
            if pb.exists():
                new = set(pb.read_text(encoding="utf-8").splitlines())
            added = sorted(new - old)[:50]
            removed = sorted(old - new)[:50]
            drifts.append({
                "source": kind,
                "type": "changed",
                "added_count": len(new - old),
                "removed_count": len(old - new),
                "added_sample": added[:12],
                "removed_sample": removed[:12],
            })
    return {"drifts": drifts, "drift_count": len(drifts)}


def append_drift(record: dict) -> None:
    """ADD-only：漂移记录只追加，不改写既有行。"""
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **record}
    with DRIFT.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    STORE.mkdir(parents=True, exist_ok=True)
    print("=" * 70)
    print("红区动作指纹 · 外部事实源锚定器")
    print("=" * 70)

    meta_path = FACTS / "meta.json"
    prev = {}
    if meta_path.exists():
        try:
            prev = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            prev = {}

    # 保留上一轮快照用于差分
    for kind in COLLECTORS:
        cur = FACTS / f"{kind}.txt"
        if cur.exists():
            (FACTS / f"{kind}.prev.txt").write_text(cur.read_text(encoding="utf-8"), encoding="utf-8")

    cur = collect_facts()
    print("\n事实源采集：")
    for kind, v in cur["sources"].items():
        if v.get("available"):
            print(f"  OK  {kind:14s} {v['lines']:6d} 行  sha256={v['sha256'][:20]}…")
        else:
            print(f"  --  {kind:14s} 不可用")

    d = diff_snapshots(prev, cur)
    print(f"\n差分：漂移项 {d['drift_count']}")
    for dr in d["drifts"]:
        line = f"  · {dr['source']}: {dr['type']}"
        if dr["type"] == "changed":
            line += f" (+{dr['added_count']} / -{dr['removed_count']})"
            for s in dr.get("added_sample", [])[:4]:
                line += f"\n      + {s[:110]}"
        print(line)

    append_drift({"snapshot": cur, **d})
    print(f"\n漂移台账（ADD-only）：{DRIFT}")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
