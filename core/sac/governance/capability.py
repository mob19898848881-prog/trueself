"""真我治理层 · 能力白名单与调用审计（GoV P3）

零侵入：只读 .workbuddy/plugins/*.json、skills 目录名
不读 mcp.json（用户禁区）
越界只告警（alerts.jsonl），不拦截
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backup  # noqa: E402

GOV_ROOT = Path(__file__).resolve().parent
WB_PLUGINS = Path(r"<WORKBUDDY_HOME>\plugins")
WB_SKILLS = Path(r"<WORKBUDDY_HOME>\skills")
ALERTS = GOV_ROOT / "alerts.jsonl"
POLICY_FILE = GOV_ROOT / "capability_policy.json"
BASELINE_FILE = GOV_ROOT / "capability_baseline.json"


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_json(path: Path, data: dict):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def collect() -> dict:
    """采集当前能力面：插件、skills、marketplace 概览"""
    inst = _load_json(WB_PLUGINS / "installed_plugins.json")
    cfg = _load_json(WB_PLUGINS / "configured-plugins.json")
    mkt = _load_json(WB_PLUGINS / "known_marketplaces.json")

    # installed: plugins dict -> key 即插件全名
    installed_plugins = list(inst.get("plugins", {}).keys())

    # configured: builtInMarketPlugins list -> name@marketplaceName
    configured = [f"{p.get('name')}@{p.get('marketplaceName')}"
                  for p in cfg.get("builtInMarketPlugins", [])]

    # skills 目录名
    skills = sorted([d.name for d in WB_SKILLS.iterdir() if d.is_dir()])

    # marketplace 概览
    marketplaces = list(mkt.keys())

    return {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "installed_plugins": installed_plugins,
        "configured_plugins": configured,
        "skills": skills,
        "marketplaces": marketplaces,
        "counts": {
            "installed": len(installed_plugins),
            "configured": len(configured),
            "skills": len(skills),
            "marketplaces": len(marketplaces)
        }
    }


def load_policy() -> dict:
    """capability_policy.json:
       {"allowed_plugins": [...], "allowed_skills": [...], "enabled": true}
       空列表 = 不限制
    """
    return _load_json(POLICY_FILE)


def check_policy(cap: dict) -> list[str]:
    """返回越界条目（空=合规）"""
    pol = load_policy()
    if not pol.get("enabled", True):
        return []

    alerts = []
    allowed_plugins = set(pol.get("allowed_plugins", []))
    allowed_skills = set(pol.get("allowed_skills", []))

    if allowed_plugins:
        for p in cap.get("installed_plugins", []):
            if p not in allowed_plugins:
                alerts.append(f"plugin:{p}")
        for p in cap.get("configured_plugins", []):
            if p not in allowed_plugins:
                alerts.append(f"plugin_configured:{p}")

    if allowed_skills:
        for s in cap.get("skills", []):
            if s not in allowed_skills:
                alerts.append(f"skill:{s}")

    return alerts


def alert(entries: list[str]):
    """追加告警到 alerts.jsonl"""
    if not entries:
        return
    ALERTS.parent.mkdir(parents=True, exist_ok=True)
    with ALERTS.open("a", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps({
                "ts": datetime.now().isoformat(timespec="seconds"),
                "type": "capability_policy_violation",
                "detail": e
            }, ensure_ascii=False) + "\n")


def save_baseline(cap: dict):
    _save_json(BASELINE_FILE, cap)


def load_baseline() -> dict:
    return _load_json(BASELINE_FILE)


def diff(baseline: dict, current: dict) -> dict:
    """新增/删除"""
    def setify(key): return set(baseline.get(key, [])), set(current.get(key, []))
    b_i, c_i = setify("installed_plugins")
    b_c, c_c = setify("configured_plugins")
    b_s, c_s = setify("skills")
    b_m, c_m = setify("marketplaces")

    return {
        "installed_plugins": {"added": sorted(c_i - b_i), "removed": sorted(b_i - c_i)},
        "configured_plugins": {"added": sorted(c_c - b_c), "removed": sorted(b_c - c_c)},
        "skills": {"added": sorted(c_s - b_s), "removed": sorted(b_s - c_s)},
        "marketplaces": {"added": sorted(c_m - b_m), "removed": sorted(b_m - c_m)},
        "summary": {
            "total_added": len(c_i - b_i) + len(c_c - b_c) + len(c_s - b_s) + len(c_m - b_m),
            "total_removed": len(b_i - c_i) + len(b_c - c_c) + len(b_s - c_s) + len(b_m - c_m)
        }
    }


def run_tick() -> dict:
    """心跳执行：采集 → 对比基线 → 策略检查 → 告警"""
    cap = collect()
    baseline = load_baseline()

    # 首次无基线 -> 写基线
    if not baseline:
        save_baseline(cap)
        return {"first_run": True, "capability": cap}

    # 对比基线
    changes = diff(baseline, cap)
    if changes["summary"]["total_added"] or changes["summary"]["total_removed"]:
        # 有变更：写入基线（只记录当前态），并产出变更日志
        save_baseline(cap)
        # 也写入 alerts 作为变更记录（非越界）
        with ALERTS.open("a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts": datetime.now().isoformat(timespec="seconds"),
                "type": "capability_changed",
                "detail": changes
            }, ensure_ascii=False) + "\n")

    # 策略检查
    violations = check_policy(cap)
    if violations:
        alert(violations)

    return {"first_run": False, "capability": cap, "changes": changes, "violations": violations}


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--collect", action="store_true", help="仅采集并打印")
    ap.add_argument("--check", action="store_true", help="仅策略检查（含越界）")
    ap.add_argument("--baseline", action="store_true", help="写入/刷新基线")
    ap.add_argument("--tick", action="store_true", help="完整心跳（采集+对比+检查）")
    ap.add_argument("--policy", help="查看/设置策略 JSON 文件路径（不传=默认 capability_policy.json）")
    args = ap.parse_args()

    sys.stdout.reconfigure(encoding="utf-8")

    if args.collect:
        cap = collect()
        print(json.dumps(cap, ensure_ascii=False, indent=1))
        return 0

    if args.check:
        cap = collect()
        v = check_policy(cap)
        print(f"越界条目: {len(v)}")
        for e in v[:20]:
            print(f"  - {e}")
        return 0

    if args.baseline:
        save_baseline(collect())
        print("基线已刷新")
        return 0

    if args.tick:
        r = run_tick()
        print(f"first_run={r.get('first_run')}  counts={r.get('capability',{}).get('counts',{})}")
        if not r.get("first_run"):
            ch = r.get("changes", {})
            print(f"  变更: +{ch.get('summary',{}).get('total_added',0)} -{ch.get('summary',{}).get('total_removed',0)}")
        print(f"  越界: {len(r.get('violations', []))}")
        return 0

    # 无参数 -> 打印简要
    cap = collect()
    print(f"installed={cap['counts']['installed']} configured={cap['counts']['configured']} "
          f"skills={cap['counts']['skills']} marketplaces={cap['counts']['marketplaces']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())