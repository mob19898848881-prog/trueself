"""真我治理层 · 宿主可观测性采集器（GoV / Observer）

定位：只读。不修改 WorkBuddy 任何文件，不注入、不 hook、不碰注册表。
职责：采集宿主的「身份事实」并与基线比对，发现漂移即留痕。

为什么这样做而不是篡改二进制：
  受控执行的实质是「可观测 + 可审计 + 可干预 + 可回滚」。
  这四件事在文件系统只读层面即可达成，且不随 WorkBuddy 升级失效——
  升级恰恰是我们想观测的事件，而不是要阻断的威胁。

铁律：
  - ADD-only 台账（A12），禁止 UPDATE / DELETE
  - 密钥与用户数据不入台账（④）
  - 失败即记失败，不伪装成功（A2）
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

GOV_ROOT = Path(__file__).resolve().parent
LEDGER = GOV_ROOT / "ledger.jsonl"
BASELINE = GOV_ROOT / "baseline.json"

WB_HOME = Path(os.environ.get(
    "TRUESELF_WB_HOME",
    str(Path.home() / "AppData" / "Local" / "Programs" / "WorkBuddy"),
))
WB_EXE = WB_HOME / "WorkBuddy.exe"
WB_ASAR = WB_HOME / "resources" / "app.asar"
WB_VERSION_FILE = WB_HOME / "version"


def sha256(path: Path, limit_mb: int | None = None) -> str:
    """计算文件哈希。limit_mb 可限制读取量（大文件抽样）。"""
    h = hashlib.sha256()
    read = 0
    cap = None if limit_mb is None else limit_mb * 1024 * 1024
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
            read += len(chunk)
            if cap is not None and read >= cap:
                h.update(b"__TRUNCATED__")
                break
    return h.hexdigest()


def file_facts(path: Path) -> dict:
    if not path.exists():
        return {"path": str(path), "exists": False}
    st = path.stat()
    return {
        "path": str(path),
        "exists": True,
        "size": st.st_size,
        "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        "sha256": sha256(path, limit_mb=64),
    }


def running_processes() -> list[dict]:
    """只用 tasklist（标准命令），不依赖 psutil。"""
    try:
        out = subprocess.run(
            ["tasklist", "/fo", "csv", "/fi", "IMAGENAME eq WorkBuddy.exe"],
            capture_output=True, text=True, timeout=20,
            encoding="utf-8", errors="replace",
        ).stdout
        rows = list(csv.reader(io.StringIO(out)))
        procs = []
        for r in rows:
            if len(r) >= 2 and r[0].lower().startswith("workbuddy"):
                procs.append({"pid": r[1], "session": r[2] if len(r) > 2 else "",
                              "mem": r[4] if len(r) > 4 else ""})
        return procs
    except Exception as e:  # noqa: BLE001
        return [{"error": f"{type(e).__name__}: {str(e)[:120]}"}]


def collect() -> dict:
    version = ""
    if WB_VERSION_FILE.exists():
        version = WB_VERSION_FILE.read_text(encoding="utf-8", errors="replace").strip()
    return {
        "kind": "host_snapshot",
        "ts": datetime.now().isoformat(timespec="seconds"),
        "host": "WorkBuddy",
        "version": version,
        "exe": file_facts(WB_EXE),
        "asar": file_facts(WB_ASAR),
        "processes": running_processes(),
    }


def load_baseline() -> dict | None:
    if not BASELINE.exists():
        return None
    try:
        return json.loads(BASELINE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def compare(cur: dict, base: dict | None) -> list[str]:
    """漂移检测：版本 / exe 哈希 / asar 哈希。只报事实，不下判断。"""
    if not base:
        return ["首次采集，已建立基线"]
    drift = []
    if cur.get("version") != base.get("version"):
        drift.append(f"版本变更: {base.get('version')} -> {cur.get('version')}")
    for key in ("exe", "asar"):
        c, b = cur.get(key, {}), base.get(key, {})
        if c.get("exists") and b.get("exists"):
            if c.get("size") != b.get("size"):
                drift.append(f"{key} 大小变更: {b.get('size')} -> {c.get('size')}")
            if c.get("sha256") != b.get("sha256"):
                drift.append(f"{key} 哈希变更（前64MB）")
    return drift or ["无漂移"]


def append(record: dict) -> None:
    GOV_ROOT.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def save_baseline(snap: dict) -> None:
    base = {k: snap[k] for k in ("version", "exe", "asar") if k in snap}
    base["saved_at"] = snap["ts"]
    BASELINE.write_text(json.dumps(base, ensure_ascii=False, indent=1), encoding="utf-8")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    snap = collect()
    base = load_baseline()
    drift = compare(snap, base)

    rec = dict(snap)
    rec["drift"] = drift
    rec["baseline_at"] = (base or {}).get("saved_at", "")
    append(rec)

    print(f"WorkBuddy {snap['version']}　PID: "
          f"{', '.join(p.get('pid', '?') for p in snap['processes']) or '未运行'}")
    print(f"exe  : {snap['exe'].get('size', 0):,} B  {snap['exe'].get('sha256', '')[:16]}…")
    print(f"asar : {snap['asar'].get('size', 0):,} B  {snap['asar'].get('sha256', '')[:16]}…")
    print("漂移 : " + "；".join(drift))
    print(f"台账 : {LEDGER}")

    if base is None:
        save_baseline(snap)
        print("基线 : 已写入 ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
