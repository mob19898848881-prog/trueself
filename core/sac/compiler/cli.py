#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC-COMPILER · 命令行入口。

用法（在 D:\\TriHive\\sac 目录下）：
    python -m compiler.cli init                     初始化（写配置、建目录）
    python -m compiler.cli status                   看状态（不联网）
    python -m compiler.cli round -t "任务" -p "问题"  跑一轮真实编译（联网，需网关在线）
    python -m compiler.cli recall -q "关键词"        检索持久记忆
    python -m compiler.cli verify                   校验台账与记忆的哈希链
    python -m compiler.cli selfopt                  自我优化提案（默认 dry-run）
    python -m compiler.cli selfopt --apply --target cluster_sim
    python -m compiler.cli mirror                   写云端状态镜像
    python -m compiler.cli serve                    启动双通道服务（8831 / 8841）
"""
from __future__ import annotations

import argparse
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from compiler.pipeline import DEFAULT_CONFIG, Pipeline, merge_cfg   # noqa: E402
from compiler.store import atomic_write_json                        # noqa: E402

CONFIG_PATH = os.path.join(_HERE, "config.json")


def _load() -> dict:
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                return merge_cfg(DEFAULT_CONFIG, json.load(f))
        except Exception as e:                                      # noqa: BLE001
            print("配置读取失败（改用默认值）：%s" % e)
    return json.loads(json.dumps(DEFAULT_CONFIG))


def _pipe(cfg: dict, quiet: bool = False) -> Pipeline:
    return Pipeline(_ROOT, cfg, log=(lambda m: None) if quiet
                    else (lambda m: print(m, flush=True)))


def cmd_init(a) -> int:
    cfg = _load() if os.path.exists(CONFIG_PATH) else json.loads(
        json.dumps(DEFAULT_CONFIG))
    if a.force or not os.path.exists(CONFIG_PATH):
        atomic_write_json(CONFIG_PATH, cfg)
        print("已写配置：%s" % CONFIG_PATH)
    else:
        print("配置已存在（未覆盖）：%s" % CONFIG_PATH)
    for d in ("data", os.path.join("cloud", "site")):
        os.makedirs(os.path.join(_ROOT, d), exist_ok=True)
    print("目录就绪：data/  cloud/site/")
    print(json.dumps(cfg, ensure_ascii=False, indent=2))
    return 0


def cmd_status(a) -> int:
    p = _pipe(_load(), quiet=True)
    print(json.dumps(p.status(), ensure_ascii=False, indent=2))
    return 0


def cmd_round(a) -> int:
    cfg = _load()
    if a.select:
        cfg.setdefault("sampling", {})["select"] = [
            s.strip() for s in a.select.split(",") if s.strip()]
    p = _pipe(cfg)
    art = p.round_once(task=a.task or "", prompt=a.prompt or "",
                       limit=a.limit or 0,
                       publish_cloud=not a.no_cloud)
    print()
    print(art.compiled_text)
    print()
    print("—— 外部 verifier ——")
    v = art.verifier
    print("通过 %s/%s  硬失败 %s" % (v.get("n_pass"), v.get("n_total"),
                                     v.get("hard_failures") or "无"))
    p.write_status_file()
    return 0


def cmd_recall(a) -> int:
    p = _pipe(_load(), quiet=True)
    r = p.memory.recall(a.q or "", k=a.k or 8)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0


def cmd_verify(a) -> int:
    p = _pipe(_load(), quiet=True)
    out = {"ledger": p.store.verify(), "memory": p.memory.verify()}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    ok = out["ledger"].get("chain_ok") and out["memory"].get("chain_ok")
    return 0 if ok else 1


def cmd_selfopt(a) -> int:
    p = _pipe(_load(), quiet=True)
    props = p.selfopt.propose(window=a.window or 20)
    if not props:
        print("窗口内没有触发任何优化规则"
              "（这是正常的 —— 不为了有结果而造提案）。")
        return 0
    rc = 0
    for pr in props:
        g = p.selfopt.verify_proposal(pr, window=a.window or 20)
        print("=" * 72)
        print("[%s] %s → %s" % (pr.pid, pr.kind, pr.target))
        print("理由：%s" % pr.rationale)
        print("增量：%s" % json.dumps(pr.deltas, ensure_ascii=False))
        print("dry-run：%s" % json.dumps(g.get("dry_run", {}), ensure_ascii=False))
        print("verifier：%s" % json.dumps(g.get("verifier", {}), ensure_ascii=False))
        print("闸门：%s" % ("通过" if g.get("passed") else "未通过（不落盘）"))
        if a.apply:
            if a.target and a.target != pr.target:
                print("跳过应用（--target 指定的是 %s）" % a.target)
                continue
            res = p.selfopt.apply(pr, confirm=True, window=a.window or 20)
            print("应用结果：%s" % json.dumps(res, ensure_ascii=False))
            if not res.get("applied"):
                rc = 1
    return rc


def cmd_mirror(a) -> int:
    p = _pipe(_load(), quiet=True)
    snap = p.cloud.publish(p.store, p.memory.stats(), p.sampler.pool.ledger())
    print(json.dumps(snap, ensure_ascii=False, indent=2))
    return 0


def cmd_serve(a) -> int:
    from compiler.server import serve
    cfg = _load()
    ports = cfg.get("ports") or {}
    return serve(_ROOT, up_port=int(a.up or ports.get("up", 8831)),
                 down_port=int(a.down or ports.get("down", 8841)))


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:                                               # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(
        prog="compiler.cli",
        description="SAC-COMPILER 接收编译器 —— 多模型信号 → 本地编译 → 持久记忆 → 闭环")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="初始化配置与目录")
    p.add_argument("--force", action="store_true", help="覆盖已有配置")
    p.set_defaults(fn=cmd_init)

    sub.add_parser("status", help="状态（不联网）").set_defaults(fn=cmd_status)

    p = sub.add_parser("round", help="跑一轮真实编译（需 WB-Gateway 在线）")
    p.add_argument("-t", "--task", default="", help="任务名")
    p.add_argument("-p", "--prompt", default="", help="要投给多模型的问题")
    p.add_argument("--select", default="", help="只打这些上游，逗号分隔")
    p.add_argument("--limit", type=int, default=0, help="最多打几个上游")
    p.add_argument("--no-cloud", action="store_true", help="本轮不写云端镜像")
    p.set_defaults(fn=cmd_round)

    p = sub.add_parser("recall", help="检索持久记忆")
    p.add_argument("-q", "--query", dest="q", required=True)
    p.add_argument("-k", type=int, default=8)
    p.set_defaults(fn=cmd_recall)

    sub.add_parser("verify", help="校验哈希链").set_defaults(fn=cmd_verify)

    p = sub.add_parser("selfopt", help="自我优化提案（默认 dry-run）")
    p.add_argument("--apply", action="store_true", help="确认落盘（默认只提案）")
    p.add_argument("--target", default="", help="指定要应用的旋钮名")
    p.add_argument("--window", type=int, default=20)
    p.set_defaults(fn=cmd_selfopt)

    sub.add_parser("mirror", help="写云端状态镜像").set_defaults(fn=cmd_mirror)

    p = sub.add_parser("serve", help="启动双通道服务")
    p.add_argument("--up", type=int, default=0)
    p.add_argument("--down", type=int, default=0)
    p.set_defaults(fn=cmd_serve)

    a = ap.parse_args(argv)
    return int(a.fn(a) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
