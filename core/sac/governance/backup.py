"""真我治理层 · 用户侧配置备份（GoV P2）

边界（严格）：
  - 只备份用户空间 <WORKBUDDY_HOME> 下的治理相关内容
  - 不碰安装目录、不碰 WorkBuddy.exe / app.asar、不碰 mcp.json（用户禁区）

清单原则：
  值得备份 = 不可再生（配置、技能、身份、记忆）
  不备份   = 可重建或含隐私噪音（cache / blobs / sessions / binaries / app / plugin cache）

为什么备份是「抗升级」的关键：
  WorkBuddy 升级只覆盖安装目录，用户目录本不被动；但升级/重装/误操作
  仍可能重置 settings 或清空 skills。有快照即可复位，不必破解任何程序。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

GOV_ROOT = Path(__file__).resolve().parent
SNAPSHOTS = GOV_ROOT / "snapshots"
WB = Path(r"<WORKBUDDY_HOME>")

# 单文件清单（相对 .workbuddy）
FILES = [
    "settings.json",
    "SOUL.md",
    "IDENTITY.md",
    "USER.md",
    "MEMORY.md",
    "plugins/configured-plugins.json",
    "plugins/installed_plugins.json",
    "plugins/known_marketplaces.json",
]

# 整目录清单（相对 .workbuddy）
DIRS = ["skills"]


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _walk_digest(root: Path) -> dict:
    """目录树的相对路径 → sha256 映射，用于事后比对差异。"""
    out = {}
    if not root.exists():
        return out
    for p in sorted(root.rglob("*")):
        if p.is_file():
            try:
                out[str(p.relative_to(root)).replace("\\", "/")] = _sha(p)
            except OSError:
                out[str(p.relative_to(root)).replace("\\", "/")] = "unreadable"
    return out


def snapshot(label: str = "") -> dict:
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = SNAPSHOTS / ts
    dest.mkdir(parents=True, exist_ok=True)

    manifest = {"ts": ts, "label": label, "source": str(WB),
                "files": {}, "dirs": {}, "missing": []}

    for rel in FILES:
        src = WB / rel
        if not src.exists():
            manifest["missing"].append(rel)
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
        manifest["files"][rel] = {"size": src.stat().st_size, "sha256": _sha(src)}

    for rel in DIRS:
        src = WB / rel
        if not src.exists():
            manifest["missing"].append(rel)
            continue
        target = dest / rel
        shutil.copytree(src, target, dirs_exist_ok=True)
        digest = _walk_digest(src)
        manifest["dirs"][rel] = {"count": len(digest), "files": digest}

    (dest / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")

    total = sum(f["size"] for f in manifest["files"].values())
    total += sum(sum(1 for _ in (dest / d).rglob("*")) for d in manifest["dirs"])
    manifest["_summary"] = {"files": len(manifest["files"]),
                            "dirs": list(manifest["dirs"]),
                            "missing": manifest["missing"]}
    return {"ts": ts, "path": str(dest), "summary": manifest["_summary"]}


def list_snapshots() -> list[dict]:
    if not SNAPSHOTS.exists():
        return []
    rows = []
    for d in sorted(SNAPSHOTS.iterdir()):
        mf = d / "manifest.json"
        if not d.is_dir() or not mf.exists():
            continue
        try:
            m = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        rows.append({"ts": m.get("ts", d.name), "label": m.get("label", ""),
                     "files": len(m.get("files", {})),
                     "dirs": list(m.get("dirs", {}).keys()),
                     "path": str(d)})
    return rows


def prune(keep: int = 5) -> list[str]:
    """只删 snapshots 下的旧快照目录。不触碰任何其他位置。"""
    rows = list_snapshots()
    if len(rows) <= keep:
        return []
    removed = []
    for r in rows[:-keep]:
        p = Path(r["path"])
        if p.parent == SNAPSHOTS:          # 二次确认：绝不越界删除
            shutil.rmtree(p, ignore_errors=True)
            removed.append(p.name)
    return removed


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="")
    ap.add_argument("--prune", type=int, default=0, help="保留最近 N 个（0=不清理）")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()

    if args.list:
        for r in list_snapshots():
            print(f"  {r['ts']}  {r['label'][:24]:<24} files={r['files']} dirs={r['dirs']}")
        return 0

    res = snapshot(args.label)
    print(f"快照完成：{res['ts']}")
    print(f"  路径：{res['path']}")
    print(f"  文件：{res['summary']['files']} 个　目录：{res['summary']['dirs']}")
    if res["summary"]["missing"]:
        print(f"  缺失：{', '.join(res['summary']['missing'])}")
    if args.prune:
        removed = prune(args.prune)
        print(f"  清理：{len(removed)} 个旧快照 → {removed if removed else '无'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
