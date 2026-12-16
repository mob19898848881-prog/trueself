# -*- coding: utf-8 -*-
"""裁决权归属 · 治理开关状态机。

用途
────────────────────────────────────────────────────────────
把《authority_pending.md》第六节的三个开关做成可执行、可审计、可回滚的状态机。
**本脚本自身绝不自动开启任何红区开关** —— 它只提供：
  · status  查询当前状态
  · plan    生成切换计划（不执行）
  · apply   按已授权计划执行（需显式 --confirm-authorized，且只允许切换到
            已登记为「已授权」的档位）
  · revert  回滚到上一档

设计约束（对齐宪法）：
  A1  红区默认硬停，未获作者确认前不得放开
  A2  状态变化必须显式留痕，不得伪装齐备
  A4  分档由代码判定，不由模型判定
  A5  每个档位绑定可证伪判据，不达标即不可启用
  A12 状态变更 ADD-only 追加，历史不可改写

零回归：默认档位 = 现状（红区硬停），不修改任何既有配置除非显式 apply。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path



# ── 路径解析（三级回落，发行版可迁移）────────────────────────────
_REPO_ROOT = Path(__file__).resolve().parents[2]
TRIUNE = TRIUNE_DIR = Path(os.environ.get("TRUESELF_TRIUNE_DIR",
                              str(_REPO_ROOT / "core" / "triune"))).expanduser()
STORE = Path(os.environ.get("TRUESELF_VERSIONSTORE",
                            str(_REPO_ROOT / "store"))).expanduser()
ENV = TRIUNE_DIR / ".env"
STATE = STORE / "authority_state.jsonl"

# ── 三个开关的定义 ──────────────────────────────────────────
# 每个开关给出：当前值、取值域、默认值、变更后果、可证伪判据
SWITCHES = {
    "redzone_autonomous": {
        "label": "红区是否允许自主执行",
        "env_key": "TRIUNE_REDZONE_HARDSTOP",
        "values": {
            "1": {"meaning": "红区硬停等人（现状）", "authorized": True},
            "0": {"meaning": "红区由 AI 自主执行（需乙路径配套）", "authorized": False},
        },
        "default": "1",
        "falsifiable_criterion": "本机可查：变更后 redzone_ledger.jsonl 须出现对应记录，"
                                 "且 redzone_drift.jsonl 须出现对应漂移条目",
        "risk": "放开后红区动作无人类事前拦截；若同时未启用追认机制，等于责任真空",
    },
    "post_hoc_ratification": {
        "label": "是否开启事后追认 + 紧急否决",
        "env_key": "TRIUNE_POSTHOC_RATIFY",
        "values": {
            "0": {"meaning": "不开启（现状）", "authorized": True},
            "1": {"meaning": "开启：不可逆动作 15 分钟冻结待生效、可逆动作 30 分钟窗口",
                  "authorized": False},
        },
        "default": "0",
        "falsifiable_criterion": "开启后每条红区登记须有 ratify_window 字段与判定结果；"
                                 "无该字段即视为未生效",
        "risk": "若追认永远默认通过，则退化为橡皮图章（极我指控的『空追认』）",
    },
    "authority_qualification": {
        "label": "AI 具备承接资格的判据是否启用",
        "env_key": "TRIUNE_AUTHORITY_QUALIFY",
        "values": {
            "0": {"meaning": "不启用（现状）", "authorized": True},
            "1": {"meaning": "启用：四项可证伪指标全达标才生成承接资格证据包",
                  "authorized": False},
        },
        "default": "0",
        "falsifiable_criterion": "evidence pack 必须含四项指标的实测值；任一未达标则不生成",
        "risk": "指标达标不等于真具备资格 —— 指标只是必要条件，不充分",
    },
}


def read_env() -> dict:
    vals = {}
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip()
    return vals


def current_state() -> dict:
    env = read_env()
    out = {}
    for key, spec in SWITCHES.items():
        out[key] = {
            "label": spec["label"],
            "env_key": spec["env_key"],
            "current": env.get(spec["env_key"], spec["default"]),
            "default": spec["default"],
            "values": spec["values"],
            "falsifiable_criterion": spec["falsifiable_criterion"],
            "risk": spec["risk"],
        }
    return out


def authorized_values() -> set:
    """已授权可用的取值集合。"""
    s = set()
    for key, spec in SWITCHES.items():
        for v, meta in spec["values"].items():
            if meta["authorized"]:
                s.add(f"{key}={v}")
    return s


def append_state(rec: dict) -> None:
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **rec}
    with STATE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def cmd_status(args) -> int:
    st = current_state()
    print("=" * 72)
    print("裁决权归属 · 治理开关状态")
    print("=" * 72)
    for key, v in st.items():
        cur = v["current"]
        auth = v["values"].get(cur, {}).get("authorized")
        mark = "已授权" if auth else "未授权"
        print(f"\n[{key}] {v['label']}")
        print(f"  env: {v['env_key']} = {cur}   （{mark}）")
        print(f"  默认值: {v['default']}")
        print(f"  可证伪判据: {v['falsifiable_criterion']}")
        print(f"  风险: {v['risk']}")
        print("  可选值：")
        for val, meta in v["values"].items():
            a = "✓已授权" if meta["authorized"] else "✗需作者确认"
            print(f"    {val}: {meta['meaning']}  [{a}]")

    if STATE.exists():
        rows = [l for l in STATE.read_text(encoding="utf-8").splitlines() if l.strip()]
        print(f"\n状态变更历史（ADD-only）：{len(rows)} 条")
        for l in rows[-5:]:
            try:
                r = json.loads(l)
                print(f"  {r.get('ts')} | {r.get('action')} | {r.get('detail','')}")
            except Exception:
                pass
    print("=" * 72)
    return 0


def cmd_plan(args) -> int:
    """生成切换计划但不执行。"""
    changes = []
    for spec in args.switch:
        if "=" not in spec:
            print(f"格式错误：{spec}（应为 key=value）")
            return 1
        key, val = spec.split("=", 1)
        if key not in SWITCHES:
            print(f"未知开关：{key}")
            return 1
        changes.append((key, val))

    st = current_state()
    print("=" * 72)
    print("切换计划（未执行）")
    print("=" * 72)
    all_authorized = True
    for key, val in changes:
        s = SWITCHES[key]
        cur = st[key]["current"]
        meta = s["values"].get(val)
        if meta is None:
            print(f"  ✗ {key}={val} 不是合法取值")
            all_authorized = False
            continue
        auth = meta["authorized"]
        if not auth:
            all_authorized = False
        print(f"\n  {key}: {cur} → {val}")
        print(f"    含义: {meta['meaning']}")
        print(f"    授权状态: {'已授权' if auth else '✗ 需作者确认'}")
        print(f"    判据: {s['falsifiable_criterion']}")
        print(f"    风险: {s['risk']}")
        if cur != val:
            print(f"    回滚: 置回 {cur}")
    print("\n" + "=" * 72)
    if all_authorized:
        print("全部变更项均已授权 → 可执行：python authority_switch.py apply "
              + " ".join(args.switch) + " --confirm-authorized")
    else:
        print("⚠ 含未授权项 —— 依 A1「红区一律不代裁」，本系统不会自行执行。")
        print("  请作者确认后，由授权人执行上述 apply 命令。")
    print("=" * 72)
    return 0


def cmd_apply(args) -> int:
    if not args.confirm_authorized:
        print("✗ 缺少 --confirm-authorized，拒绝执行（A1：未获确认不得放开红区）")
        return 1

    changes = []
    for spec in args.switch:
        if "=" not in spec:
            print(f"格式错误：{spec}")
            return 1
        key, val = spec.split("=", 1)
        if key not in SWITCHES:
            print(f"未知开关：{key}")
            return 1
        meta = SWITCHES[key]["values"].get(val)
        if meta is None:
            print(f"非法取值：{key}={val}")
            return 1
        if not meta["authorized"]:
            print(f"✗ {key}={val} 未经作者授权，拒绝执行")
            return 1
        changes.append((key, val))

    env = read_env()
    before = {k: env.get(SWITCHES[k]["env_key"], SWITCHES[k]["default"]) for k, _ in changes}
    after = {k: v for k, v in changes}

    # 写 .env（保留原行，只替换目标键；不存在则追加）
    lines = ENV.read_text(encoding="utf-8", errors="ignore").splitlines() if ENV.exists() else []
    targets = {SWITCHES[k]["env_key"]: v for k, v in changes}
    out = []
    seen = set()
    for line in lines:
        matched = None
        for ek, ev in targets.items():
            if line.strip().startswith(ek + "="):
                matched = ek
                break
        if matched:
            out.append(f"{matched}={targets[matched]}")
            seen.add(matched)
        else:
            out.append(line)
    for ek, ev in targets.items():
        if ek not in seen:
            out.append(f"{ek}={ev}")

    backup = ENV.with_suffix(f".env.bak.auth-{time.strftime('%Y%m%d-%H%M%S')}")
    if ENV.exists():
        backup.write_text(ENV.read_text(encoding="utf-8", errors="ignore"), encoding="utf-8")

    ENV.write_text("\n".join(out) + "\n", encoding="utf-8")

    append_state({"action": "apply", "before": before, "after": after,
                  "backup": str(backup), "authorized_by": "author-confirmed"})
    print(f"✓ 已应用：{after}")
    print(f"  回滚点：{backup}")
    print(f"  状态台账：{STATE}")
    return 0


def cmd_revert(args) -> int:
    if not STATE.exists():
        print("无变更历史")
        return 1
    rows = [json.loads(l) for l in STATE.read_text(encoding="utf-8").splitlines() if l.strip()]
    applied = [r for r in rows if r.get("action") == "apply"]
    if not applied:
        print("无 apply 记录")
        return 1
    last = applied[-1]
    before = last.get("before", {})
    if not before:
        print("该记录无 before 信息")
        return 1
    env = read_env()
    targets = {SWITCHES[k]["env_key"]: v for k, v in before.items()}
    lines = ENV.read_text(encoding="utf-8", errors="ignore").splitlines()
    out = []
    seen = set()
    for line in lines:
        matched = next((ek for ek in targets if line.strip().startswith(ek + "=")), None)
        if matched:
            out.append(f"{matched}={targets[matched]}")
            seen.add(matched)
        else:
            out.append(line)
    for ek, ev in targets.items():
        if ek not in seen:
            out.append(f"{ek}={ev}")
    ENV.write_text("\n".join(out) + "\n", encoding="utf-8")
    append_state({"action": "revert", "restored": before, "from": str(last.get("ts"))})
    print(f"✓ 已回滚到：{before}")
    return 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status")

    p = sub.add_parser("plan"); p.add_argument("switch", nargs="+")
    p = sub.add_parser("apply"); p.add_argument("switch", nargs="+")
    p.add_argument("--confirm-authorized", action="store_true")
    p = sub.add_parser("revert")

    args = ap.parse_args()
    if args.cmd == "status":
        return cmd_status(args)
    if args.cmd == "plan":
        return cmd_plan(args)
    if args.cmd == "apply":
        return cmd_apply(args)
    if args.cmd == "revert":
        return cmd_revert(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
