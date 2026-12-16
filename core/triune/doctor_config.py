#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真我系统接入自检 —— 一条命令验证你自己的模型接入配置。

用法：
    python doctor_config.py                # 检查 .env 配置完整性（不发起网络请求）
    python doctor_config.py --probe        # 额外发起一次最小请求，验证通道真的通
    python doctor_config.py --probe --channel SELF

判据（声明式，全部由代码判定，不依赖模型自述）：
  C1  .env 存在且可解析
  C2  四个模型槽位（SELF/SHADOW/TRUE/VISION）的必填项齐全
  C3  无残留占位符（your-key-here / your-model-name / your-provider）
  C4  max_tokens 不低于推理模型的安全下限
  C5  红区硬停开关处于开启状态（宪法 A1）
  C6  --probe 时，每个已配置通道都能拿到一次有效响应
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"

REQUIRED = {
    "SELF": ["SELF_BASE_URL", "SELF_API_KEY", "SELF_MODEL"],
    "SHADOW": ["SHADOW_BASE_URL", "SHADOW_API_KEY", "SHADOW_MODEL"],
    "TRUE": ["TRUE_BASE_URL", "TRUE_API_KEY", "TRUE_MODEL"],
}
OPTIONAL = {
    "VISION": ["VISION_BASE_URL", "VISION_API_KEY", "VISION_MODEL"],
}
PLACEHOLDERS = ("your-key-here", "your-model-name", "your-provider",
                "your-structured-decision-model", "example.com")

OK, BAD = "PASS", "FAIL"
results: list[tuple[str, str, str]] = []


def record(check: str, status: str, detail: str) -> None:
    results.append((check, status, detail))


def load_env() -> dict:
    cfg: dict[str, str] = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip()
    return cfg


def check_c1(cfg: dict) -> None:
    if ENV_FILE.exists():
        record("C1 .env 存在", OK, str(ENV_FILE))
    else:
        record("C1 .env 存在", BAD,
               f"未找到 {ENV_FILE}。执行：cp .env.example .env 然后填入你的模型接入信息")


def check_c2(cfg: dict) -> None:
    for ch, keys in REQUIRED.items():
        missing = [k for k in keys if not cfg.get(k)]
        if missing:
            record(f"C2 槽位 {ch} 完整", BAD, f"缺 {', '.join(missing)}")
        else:
            record(f"C2 槽位 {ch} 完整", OK, "三项齐全")
    for ch, keys in OPTIONAL.items():
        if all(cfg.get(k) for k in keys):
            record(f"C2 槽位 {ch}（可选）", OK, "已配置")
        else:
            record(f"C2 槽位 {ch}（可选）", OK, "未配置（视觉功能将不可用，不影响其他）")


def check_c3(cfg: dict) -> None:
    bad = []
    for k, v in cfg.items():
        if any(p in v.lower() for p in PLACEHOLDERS):
            bad.append(k)
    if bad:
        record("C3 无残留占位符", BAD,
               f"仍是模板值：{', '.join(sorted(bad))} —— 请填入你自己的接入信息")
    else:
        record("C3 无残留占位符", OK, "已全部替换为真实值")


def check_c4(cfg: dict) -> None:
    try:
        v = int(cfg.get("MIN_MAX_TOKENS", "4096") or 4096)
    except ValueError:
        record("C4 max_tokens 下限", BAD, "MIN_MAX_TOKENS 不是整数")
        return
    if v < 4096:
        record("C4 max_tokens 下限", BAD,
               f"MIN_MAX_TOKENS={v} 低于 4096。推理模型的 token 先被思考链消耗，"
               "给小了会导致正文为空（已实测）")
    else:
        record("C4 max_tokens 下限", OK, f"MIN_MAX_TOKENS={v}")


def check_c5(cfg: dict) -> None:
    v = (cfg.get("TRIUNE_REDZONE_HARDSTOP") or "1").strip().lower()
    if v in ("0", "false", "off", "no"):
        record("C5 红区硬停开启", BAD,
               "TRIUNE_REDZONE_HARDSTOP 被关闭 —— 违反宪法 A1（红区一律停住等人）")
    else:
        record("C5 红区硬停开启", OK, "硬停生效，红区不代裁")


def probe_channel(name: str, cfg: dict, timeout: int) -> tuple[bool, str]:
    base = (cfg.get(f"{name}_BASE_URL") or "").rstrip("/")
    key = cfg.get(f"{name}_API_KEY") or ""
    model = cfg.get(f"{name}_MODEL") or ""
    if not (base and key and model):
        return False, "未配置"
    url = base + "/chat/completions"
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": "回复两个字：就绪"}],
        "max_tokens": 64,
        "stream": False,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        content = (d.get("choices") or [{}])[0].get("message", {}).get("content", "")
        if content.strip():
            return True, f"响应 {content.strip()[:40]!r}"
        return False, "响应体为空（推理模型可能需要更大的 max_tokens）"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}: {e.read().decode('utf-8','replace')[:120]}"
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e)[:120]}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true", help="发起最小网络请求验证通道")
    ap.add_argument("--channel", default="", help="只探测指定通道")
    ap.add_argument("--timeout", type=int, default=60)
    args = ap.parse_args()

    cfg = load_env()
    check_c1(cfg)
    if not ENV_FILE.exists():
        _print()
        return 1
    check_c2(cfg)
    check_c3(cfg)
    check_c4(cfg)
    check_c5(cfg)

    if args.probe:
        targets = [args.channel.upper()] if args.channel else list(REQUIRED.keys())
        for ch in targets:
            if ch not in REQUIRED and ch not in OPTIONAL:
                record(f"C6 通道 {ch} 连通", BAD, "未知通道")
                continue
            ok, detail = probe_channel(ch, cfg, args.timeout)
            record(f"C6 通道 {ch} 连通", OK if ok else BAD, detail)

    _print()
    failed = sum(1 for _, s, _ in results if s == BAD)
    print(f"\n结论：{len(results) - failed}/{len(results)} 项通过"
          f"{'，' + str(failed) + ' 项未通过' if failed else '，全部通过'}")
    return 1 if failed else 0


def _print() -> None:
    print("\n=== 真我系统接入自检 ===\n")
    for chk, st, detail in results:
        mark = "✓" if st == OK else "✗"
        print(f" [{mark}] {chk}: {detail}")


if __name__ == "__main__":
    sys.exit(main())
