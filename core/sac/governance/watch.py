"""真我治理层 · 定时观测器（GoV P1）

职责：按固定间隔采集宿主快照，与基线比对；漂移即告警并留痕。
边界：只读。不修改 WorkBuddy 任何文件，不注入、不 hook、不阻断升级。

漂移处理策略（关键）：
  升级是预期事件，不是威胁。故漂移告警一次后**更新基线**，
  避免后续每次采集都重复告警；基线迁移本身作为一条事件留痕。

铁律：
  - ADD-only（台账与告警均只追加）
  - 失败即记失败，不伪装成功
  - 观测间隔由 --interval 决定，默认 300s
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wb_watch  # noqa: E402

GOV_ROOT = Path(__file__).resolve().parent
ALERTS = GOV_ROOT / "alerts.jsonl"


def alert(rec: dict) -> None:
    GOV_ROOT.mkdir(parents=True, exist_ok=True)
    with ALERTS.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def observe_once(interval: int, quiet: bool = False, driven_by: str = "") -> dict:
    """采集一次并处理漂移。返回本次结果摘要。

    driven_by：标明触发源（sac-heartbeat / manual / session-watcher）。
    该字段必须落进台账，否则事后无法区分「持久化观测」与「会话级临时观测」。
    """
    snap = wb_watch.collect()
    base = wb_watch.load_baseline()
    drift = wb_watch.compare(snap, base)

    snap_rec = dict(snap)
    snap_rec["drift"] = drift
    if driven_by:
        snap_rec["driven_by"] = driven_by
    wb_watch.append(snap_rec)

    first = base is None
    moved = (not first) and drift != ["无漂移"]

    if first:
        wb_watch.save_baseline(snap)
        alert({"kind": "baseline_created", "ts": snap["ts"],
               "version": snap["version"], "exe_sha": snap["exe"].get("sha256", "")[:16]})
        if not quiet:
            print(f"[{snap['ts']}] 基线建立　{snap['version']}")
    elif moved:
        # 漂移告警一次，随后更新基线（升级是预期事件）
        alert({"kind": "drift", "ts": snap["ts"],
               "from_version": (base or {}).get("version", ""),
               "to_version": snap["version"],
               "detail": drift,
               "action": "baseline_updated"})
        wb_watch.save_baseline(snap)
        if not quiet:
            print(f"[{snap['ts']}] ⚠ 漂移：{'；'.join(drift)}　→ 基线已更新")
    else:
        if not quiet:
            print(f"[{snap['ts']}] 无漂移　{snap['version']}")

    return {"ts": snap["ts"], "version": snap["version"],
            "drift": drift, "alerted": moved,
            "driven_by": driven_by or "manual"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=int, default=300, help="观测间隔秒（默认 300）")
    ap.add_argument("--once", action="store_true", help="只观测一次后退出")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    sys.stdout.reconfigure(encoding="utf-8")
    observe_once(args.interval, quiet=args.quiet)
    if args.once:
        return 0

    print(f"进入定时观测，间隔 {args.interval}s（Ctrl+C 退出）")
    while True:
        time.sleep(args.interval)
        try:
            observe_once(args.interval, quiet=args.quiet)
        except KeyboardInterrupt:
            raise
        except Exception as e:  # noqa: BLE001 —— 观测失败也要留痕，不静默
            alert({"kind": "observer_error", "ts": datetime.now().isoformat(timespec="seconds"),
                   "error": f"{type(e).__name__}: {str(e)[:200]}"})
            print(f"观测异常：{type(e).__name__}: {str(e)[:160]}")


if __name__ == "__main__":
    raise SystemExit(main())
