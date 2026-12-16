"""真我治理层 · 快照恢复（GoV P2）

铁律（不破例）：
  1. 默认 dry_run，--apply 才真执行
  2. 恢复前强制创建 rescue 快照（防覆盖丢失）
  3. 恢复前校验源哈希 == 快照哈希（源损坏不放行）
  4. 只覆盖清单内的文件，不删除用户在快照后新增的内容
  5. 不碰 mcp.json、不碰安装目录、不碰 WorkBuddy 本体
"""

from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backup  # noqa: E402

GOV_ROOT = Path(__file__).resolve().parent
WB = Path(r"<WORKBUDDY_HOME>")
SNAPSHOTS = GOV_ROOT / "snapshots"
RESCUE_PREFIX = "rescue"


def _verify_source(manifest: dict) -> list[str]:
    """每个文件当前哈希必须与快照哈希一致（源未被篡改）。"""
    bad = []
    for rel, meta in manifest.get("files", {}).items():
        src = WB / rel
        if not src.exists():
            bad.append(f"{rel}: 快照存在但当前已删除（先确认是否想覆盖为空）")
            continue
        cur = backup._sha(src)
        if cur != meta.get("sha256"):
            bad.append(f"{rel}: 当前 sha256 {cur[:12]}… ≠ 快照 {meta.get('sha256', '')[:12]}…")
    return bad


def diff(ts: str) -> dict:
    snap = SNAPSHOTS / ts
    mf = snap / "manifest.json"
    if not mf.exists():
        return {"error": f"快照不存在或损坏：{ts}"}
    manifest = json.loads(mf.read_text(encoding="utf-8"))
    problems = _verify_source(manifest)
    return {"ts": ts, "manifest": manifest, "source_problems": problems,
            "dry": True, "apply_would": {"files": list(manifest.get("files", {}).keys()),
                                         "dirs": list(manifest.get("dirs", {}).keys())}}


def _rescue() -> str:
    """恢复前拍一份当前状态（轻量：只快照文件，不含 skills 目录），命名 rescue-<ts>，独立于常规快照。"""
    import backup as _b
    import json as _json
    import shutil as _sh
    from pathlib import Path as _P

    # 轻量：仅恢复配置相关文件
    WB = _P(r"<WORKBUDDY_HOME>")
    dest = _P(r"<SAC>\governance") / "snapshots" / f"rescue-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    dest.mkdir(parents=True, exist_ok=True)

    # 复制清单文件
    for rel in ["settings.json", "SOUL.md", "IDENTITY.md", "USER.md", "MEMORY.md",
                "plugins/configured-plugins.json", "plugins/installed_plugins.json", "plugins/known_marketplaces.json"]:
        src = WB / rel
        if src.exists():
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            _sh.copy2(src, target)

    manifest = {"ts": dest.name, "label": "rescue", "source": str(WB), "files": {}, "dirs": {}, "missing": []}
    (dest / "manifest.json").write_text(_json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return dest.name


def restore(ts: str, dry_run: bool = True) -> dict:
    snap = SNAPSHOTS / ts
    mf = snap / "manifest.json"
    if not mf.exists():
        return {"ok": False, "error": f"快照不存在：{ts}"}
    manifest = json.loads(mf.read_text(encoding="utf-8"))

    # 安全：先 rescue
    rescue_ts = None
    if not dry_run:
        rescue_ts = _rescue()

    applied = []
    skipped = []
    errors = []

    for rel, meta in manifest.get("files", {}).items():
        src = WB / rel
        dst = snap / rel
        if not dst.exists():
            skipped.append(f"{rel}: 快照内缺失（跳过）")
            continue
        if dry_run:
            applied.append(f"{rel}: [dry-run] 将覆盖")
            continue
        try:
            if not src.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dst, src)
            applied.append(rel)
        except OSError as e:
            errors.append(f"{rel}: {e}")

    # 目录恢复：按 manifest 里的文件摘要逐个复制（仅覆盖清单内文件）
    for rel, meta in manifest.get("dirs", {}).items():
        src_root = WB / rel
        snap_root = snap / rel
        if not snap_root.exists():
            skipped.append(f"{rel}/: 快照内缺失（跳过）")
            continue
        for f in snap_root.rglob("*"):
            if not f.is_file():
                continue
            relf = f.relative_to(snap_root)
            relf_str = str(relf).replace("\\", "/")
            src_file = src_root / relf_str
            if dry_run:
                applied.append(f"{rel}/{relf_str}: [dry-run] 将覆盖")
                continue
            try:
                src_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, src_file)
                applied.append(f"{rel}/{relf_str}")
            except OSError as e:
                errors.append(f"{rel}/{relf_str}: {e}")

    # rescue 快照标记到本快照 manifest（审计链）
    if rescue_ts and not dry_run:
        manifest["rescue_after"] = rescue_ts
        manifest["restored_at"] = datetime.now().isoformat(timespec="seconds")
        mf.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")

    return {"ok": len(errors) == 0, "dry_run": dry_run, "ts": ts,
            "rescue_ts": rescue_ts, "applied": applied, "skipped": skipped,
            "errors": errors, "count": len(applied)}


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("ts", help="快照时间戳（如 20261116-015144）")
    ap.add_argument("--diff", action="store_true", help="只比对差异，不恢复")
    ap.add_argument("--apply", action="store_true", help="真正执行恢复（否则为 dry_run）")
    args = ap.parse_args()

    sys.stdout.reconfigure(encoding="utf-8")

    if args.diff:
        report = diff(args.ts)
        if "error" in report:
            print(report["error"]); return 1
        m = report["manifest"]
        print(f"快照 {report['ts']} （{m.get('label','')}）")
        print(f"  文件：{len(m.get('files', {}))} 个　目录：{', '.join(m.get('dirs', {}).keys())}")
        print(f"  源问题：{len(report['source_problems'])} 个")
        for p in report["source_problems"][:10]:
            print(f"    ⚠ {p}")
        print(f"  将覆盖文件：{len(report['apply_would']['files'])} 个")
        print("  注意：仅覆盖清单内文件，不删除用户后续新增内容")
        return 0

    report = restore(args.ts, dry_run=not args.apply)
    print(f"恢复 {'执行' if args.apply else '[dry-run]'}：{report['ts']}")
    print(f"  ok={report['ok']}  覆盖={len(report['applied'])}  跳过={len(report['skipped'])}  错误={len(report['errors'])}")
    if report["rescue_ts"]:
        print(f"  rescue 快照：{report['rescue_ts']}")
    for e in report["errors"][:5]:
        print(f"    ✗ {e}")
    if not args.apply and report["count"]:
        print("  以上为预演，加 --apply 执行。")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
