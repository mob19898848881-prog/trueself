# -*- coding: utf-8 -*-
"""P0 · 不可变版本库 + 权重 SHA-256 校验。

设计约束（来自 RSI-Compass §2.1 冻结快照纪律 / §3.2 溯源与防漂移控制）
────────────────────────────────────────────────────────────
· 每个版本是**内容寻址**节点：node_id = sha256(内容) 前 16 位
· 节点不可变：写入后不修改，只追加新节点
· 每个节点记录：父节点、改动摘要、证据（哈希）、创建时间
· 校验脚本只读扫描既有文件，产出凭证，不修改被扫文件

零回归：本脚本只新建目录与只读扫描，不触碰任何既有文件。
"""
from __future__ import annotations

import hashlib
import json
import os
import os
import sys
import time
from pathlib import Path

# 版本库根目录。三级回落，优先级由高到低：
#   1. 环境变量 TRUESELF_VERSIONSTORE —— 显式指定
#   2. 仓库内 ./store —— 在发行目录里就地运行，不污染用户主目录
#   3. ~/.workbuddy/versionstore —— 与 WorkBuddy 生态的默认约定
# 发行版默认落在仓库内，避免使用者不小心写入自己机器的真实工作目录。
_REPO_ROOT = Path(__file__).resolve().parents[2]
STORE = Path(os.environ.get("TRUESELF_VERSIONSTORE",
                            str(_REPO_ROOT / "store"))).expanduser()
NODES = STORE / "nodes"
CHAIN = STORE / "chain.jsonl"
MANIFEST = STORE / "manifest.json"

# 本地裁决基座权重目录（可选，用于登记权重哈希）。
MODEL_DIR = Path(os.environ.get(
    "TRUESELF_MODEL_DIR", str(_REPO_ROOT / "store" / "model")))

# 需登记哈希的既有配置（只读扫描，不改）
TRACKED_CONFIGS = [
    Path("<写作系统根>/config/models.json"),
    Path("<写作系统根>/config/pipeline.json"),
    Path("<写作系统根>/config/creative_recipes.json"),
    Path("<写作系统根>/config/quality_anchor.json"),
    Path("<写作系统根>/config/author_decisions.json"),
    Path("<写作系统根>/config/baseline_thresholds.json"),
    Path("<写作系统根>/config/loop_config.json"),
    Path.home() / ".workbuddy/triune/settlement.jsonl",
    Path.home() / ".workbuddy/triune/intake.jsonl",
    Path.home() / ".workbuddy/triune/mind_ledger.jsonl",
    Path.home() / ".workbuddy/triune/ledger.jsonl",
]


def sha256_file(p: Path, chunk: int = 1 << 22) -> tuple[str, int]:
    h = hashlib.sha256()
    n = 0
    with p.open("rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
            n += len(b)
    return h.hexdigest(), n


def node_id(digest: str) -> str:
    return digest[:16]


def write_node(kind: str, subject: str, digest: str, size: int,
               parent: str | None, summary: str, evidence: dict | None = None) -> dict:
    """写一个不可变节点。node_id 由内容哈希决定。"""
    nid = node_id(digest)
    payload = {
        "node_id": nid,
        "kind": kind,
        "subject": subject,
        "sha256": digest,
        "bytes": size,
        "parent": parent,
        "summary": summary,
        "evidence": evidence or {},
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "immutable": True,
    }
    NODES.mkdir(parents=True, exist_ok=True)
    fp = NODES / f"{nid}.json"
    if fp.exists():
        # 已存在 → 不可变，直接返回既有节点
        return json.loads(fp.read_text(encoding="utf-8"))
    fp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    with CHAIN.open("a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return payload


def verify_model() -> dict:
    """校验裁决模型权重与其余文件，比对官方 MODEL_FILES.json 基准。"""
    mf_path = MODEL_DIR / "MODEL_FILES.json"
    if not mf_path.exists():
        return {"status": "skipped", "reason": f"未找到 {mf_path}"}
    official = json.loads(mf_path.read_text(encoding="utf-8"))
    results = {}
    for name, meta in official.get("files", {}).items():
        fp = MODEL_DIR / name
        if not fp.exists():
            results[name] = {"status": "missing"}
            continue
        digest, size = sha256_file(fp)
        ok = digest == meta.get("sha256")
        results[name] = {
            "status": "verified" if ok else "MISMATCH",
            "sha256": digest,
            "expected": meta.get("sha256"),
            "bytes": size,
            "bytes_expected": meta.get("bytes"),
        }
        write_node(
            kind="model_file",
            subject=f"aiXdecision-261115/{name}",
            digest=digest,
            size=size,
            parent=None,
            summary=f"裁决模型权重文件哈希登记（{name}）",
            evidence={"official_manifest": str(mf_path), "match": ok},
        )
    verified = sum(1 for v in results.values() if v.get("status") == "verified")
    total = len(results)
    mismatch = [k for k, v in results.items() if v.get("status") == "MISMATCH"]
    return {
        "status": "all_verified" if verified == total and total else ("partial" if verified else "failed"),
        "verified": verified,
        "total": total,
        "mismatch": mismatch,
        "missing": [k for k, v in results.items() if v.get("status") == "missing"],
        "results": results,
    }


def register_configs() -> dict:
    """只读扫描既有配置，登记哈希（不修改）。"""
    out = {}
    for p in TRACKED_CONFIGS:
        try:
            if not p.exists():
                out[str(p)] = {"status": "missing"}
                continue
            digest, size = sha256_file(p)
            out[str(p)] = {"status": "registered", "sha256": digest, "bytes": size}
            write_node(
                kind="config_snapshot",
                subject=str(p),
                digest=digest,
                size=size,
                parent=None,
                summary=f"既有配置哈希登记：{p.name}",
                evidence={"readonly_scan": True},
            )
        except Exception as e:                                   # noqa: BLE001
            out[str(p)] = {"status": "error", "error": f"{type(e).__name__}: {e}"}
    return out


def verify_chain() -> dict:
    """校验链完整性：node_id 必须等于 sha256 前16位。"""
    if not CHAIN.exists():
        return {"status": "no_chain", "rows": 0}
    rows = []
    bad = []
    for line in CHAIN.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except Exception:
            bad.append({"line": "unparsable"})
            continue
        rows.append(r)
        if r.get("node_id") != node_id(r.get("sha256", "")):
            bad.append({"node_id": r.get("node_id"), "reason": "node_id 与内容哈希不符"})
        fp = NODES / f"{r.get('node_id')}.json"
        if not fp.exists():
            bad.append({"node_id": r.get("node_id"), "reason": "节点文件缺失"})
    return {"status": "ok" if not bad else "broken", "rows": len(rows), "bad": bad}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    STORE.mkdir(parents=True, exist_ok=True)
    NODES.mkdir(parents=True, exist_ok=True)

    print("=" * 66)
    print("P0 · 不可变版本库 + 权重 SHA-256 校验")
    print("=" * 66)

    print("\n[1/4] 校验裁决模型权重（9GB，需时较长）…")
    vm = verify_model()
    print(f"      状态: {vm['status']}  已验证 {vm.get('verified')}/{vm.get('total')}")
    for k, v in vm.get("results", {}).items():
        mark = "OK " if v.get("status") == "verified" else "!! "
        print(f"      {mark}{k}: {v.get('status')} {str(v.get('sha256'))[:24]}…")

    print("\n[2/4] 登记既有配置哈希（只读扫描）…")
    cfgs = register_configs()
    ok = sum(1 for v in cfgs.values() if v.get("status") == "registered")
    print(f"      登记 {ok}/{len(cfgs)} 个文件")
    for k, v in cfgs.items():
        if v.get("status") != "registered":
            print(f"      !! {Path(k).name}: {v.get('status')}")

    print("\n[3/4] 校验版本链完整性…")
    vc = verify_chain()
    print(f"      {vc}")

    print("\n[4/4] 写 manifest…")
    manifest = {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "store": str(STORE),
        "node_count": len(list(NODES.glob("*.json"))),
        "model_verification": vm,
        "configs_registered": cfgs,
        "chain": vc,
        "principle": "内容寻址 · 不可变 · 只追加 · 校验方可采信",
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"      manifest: {MANIFEST}")

    print("\n" + "=" * 66)
    ok_all = vm["status"] == "all_verified" and vc.get("status") == "ok"
    print(f"P0 完成：{'全部通过' if ok_all else '存在未通过项，见上'}")
    print("=" * 66)
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
