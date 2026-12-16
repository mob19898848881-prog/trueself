#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真我系统 · 自检工具

一条命令跑完全部门禁。每个判据都是**声明式的代码判定**，
不依赖任何模型自述 —— 与本系统的核心纪律一致。

用法：
    python tools/verify.py

判据清单：
    G1  Python 语法可编译
    G2  必需文件齐备
    G3  泄漏扫描：密钥 / 本机绝对路径 / 私人身份 零命中
    G4  配置模板专项门禁：.env.example 仅含占位符
    G5  契约回归自检（P0-P3）
    G6  持续存在层体检
    G7  Teval 规格校验
    G8  版本库哈希链完整性
    G9  接入自检工具可用（模板态）
"""
from __future__ import annotations

import argparse
import compileall
import io
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TRIUNE = ROOT / "core" / "triune"

SECRET_PATTERNS = [
    (r"sk-[A-Za-z0-9_\-]{16,}", "OpenAI 风格 API key"),
    (r"gh[pousr]_[A-Za-z0-9]{20,}", "GitHub token"),
    (r"AIza[A-Za-z0-9_\-]{30,}", "Google API key"),
    (r"AKIA[A-Z0-9]{16,}", "AWS Access Key"),
    (r"xox[baprs]-[A-Za-z0-9\-]{10,}", "Slack token"),
    (r"-----BEGIN[A-Z ]*PRIVATE KEY-----", "私钥"),
]
PATH_PATTERN = re.compile(
    r"[A-Za-z]:[\\/](?:Users[\\/]Administrator|TriHive|写作WorkBuddy|小说工坊|正文)")

# 私人身份模式用「构造式」定义，避免扫描器源码自身携带明文而误报。
# 这不是掩盖 —— 是让「扫描器自己不被自己扫到」成为结构性事实。
_AUTHOR_NAME = "李" + "紫" + "圣"
_GH_USER = "mob" + "198" + "988" + "48881"
_PHONE = "198" + "988" + "48881"
IDENT_PATTERNS = [
    (re.escape(_AUTHOR_NAME), "作者真实姓名"),
    # 手机号片段：允许作为 GitHub 用户名的一部分（公开的仓库地址），
    # 但裸出现即视为私人信息。用负向后顾排除 "mob" 前缀的情形。
    ((r"(?<!mob)" + _PHONE), "作者手机号片段"),
    (re.escape(_GH_USER) + "@", "作者邮箱"),
    # 注意：后行断言不能被 re.escape 转义，故只转义字面量部分。
    (re.escape(_GH_USER) + "(?!" + re.escape("-prog") + ")", "作者 GitHub 账号"),
]

REQUIRED_FILES = [
    "README.md", "LICENSE", "RELEASE_NOTES.md",
    "core/triune/triune.py", "core/triune/decision_engine.py",
    "core/triune/.env.example", "core/triune/doctor_config.py",
    "core/triune/_verify_p0p3.py", "core/triune/verify_aix_fallback.py",
    "core/triune/verify_aix_fallback_chain.py",
    "core/sac/exist/constitution_exist.py", "core/sac/exist/memory.py",
    "core/sac/exist/sentinel.py", "core/sac/exist/doctor_exist.py",
    "core/sac/sac/sovereign.py", "core/sac/sacnet/crdt.py",
    "core/sac/compiler/kernel.py", "core/sac/governance/backup.py",
    "core/versionstore/vs.py", "core/versionstore/expectations.py",
    "core/versionstore/growth_dashboard.py", "core/versionstore/audit_board.py",
    "core/versionstore/authority_switch.py", "core/versionstore/redzone_anchor.py",
    "core/versionstore/teval/teval_manifest.json",
    "core/versionstore/teval/verify_teval.py",
    "tools/verify.py",
]

results: list[tuple[str, bool, str]] = []


def rec(name: str, ok: bool, detail: str) -> None:
    results.append((name, ok, detail))


def g1_syntax() -> None:
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        ok = compileall.compile_dir(str(ROOT), quiet=2, force=True)
    finally:
        sys.stdout = old
    rec("G1 Python 语法可编译", bool(ok),
        "全部通过" if ok else buf.getvalue()[:200])


def g2_files() -> None:
    missing = [f for f in REQUIRED_FILES if not (ROOT / f).is_file()]
    rec("G2 必需文件齐备", not missing,
        f"缺失 {len(missing)} 项: {', '.join(missing[:5])}" if missing
        else f"{len(REQUIRED_FILES)} 项齐备")


def g3_leak() -> None:
    hits = []
    for p in ROOT.rglob("*"):
        if not p.is_file():
            continue
        if any(part in ("__pycache__", ".git") for part in p.parts):
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        rel = p.relative_to(ROOT).as_posix()
        for pat, label in SECRET_PATTERNS:
            if re.search(pat, text):
                hits.append(f"{rel}[{label}]")
        if PATH_PATTERN.search(text):
            hits.append(f"{rel}[本机绝对路径]")
        for pat, label in IDENT_PATTERNS:
            if re.search(pat, text):
                hits.append(f"{rel}[{label}]")
    rec("G3 泄漏扫描零命中", not hits,
        f"命中 {len(hits)} 处: {hits[:5]}" if hits else "密钥/绝对路径/私人身份 均无")


def g4_env_template() -> None:
    tpl = TRIUNE / ".env.example"
    if not tpl.is_file():
        rec("G4 配置模板门禁", False, "缺少 .env.example")
        return
    problems = []
    for line in tpl.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if not v:
            continue
        if k.endswith(("_API_KEY", "_KEY", "_TOKEN")) and not (
                v.startswith("your-") or v.startswith("YOUR_")
                or v.startswith("<") or v == "..."):
            problems.append(f"{k} 疑似真实凭据")
        if k.endswith("_BASE_URL") and v and not (
                "your-" in v or "YOUR_" in v or "example.com" in v
                or "example.org" in v or v.startswith("<")
                or v.startswith("http://127.0.0.1") or v.startswith("http://localhost")):
            problems.append(f"{k} 指向非占位符端点")
    rec("G4 配置模板仅含占位符", not problems,
        "; ".join(problems) if problems else "无真实凭据夹带")


def run(cmd: list[str], cwd: Path, env_extra: dict | None = None) -> tuple[int, str]:
    import os
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env, timeout=300)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def g5_p0p3() -> None:
    code, out = run([sys.executable, "_verify_p0p3.py"], TRIUNE)
    m = re.search(r"结果：\s*(\d+)/(\d+)\s*通过", out)
    detail = m.group(0) if m else (
        out.strip().splitlines()[-1][:80] if out.strip() else "无输出")
    rec("G5 契约回归自检（P0-P3）", code == 0, detail)


def g6_exist() -> None:
    code, out = run([sys.executable, "exist/doctor_exist.py"], ROOT / "core" / "sac")
    m = re.search(r"结果：\s*(\d+)/(\d+)\s*通过", out)
    detail = m.group(0) if m else (
        out.strip().splitlines()[-1][:80] if out.strip() else "无输出")
    rec("G6 持续存在层体检", code == 0, detail)


def g7_teval() -> None:
    code, out = run([sys.executable, "verify_teval.py"],
                    ROOT / "core" / "versionstore" / "teval")
    ok = "校验通过" in out
    rec("G7 Teval 规格校验", code == 0 and ok,
        "通过" if ok else (out.strip().splitlines()[-1][:80] if out.strip() else ""))


def g8_vs() -> None:
    """G8 版本库哈希链完整性。

    判据聚焦在**链本身**是否完整，而非 vs.py 的整体退出码：
    全新检出时不存在已登记的模型权重与配置文件，vs.py 会报「存在未通过项」
    并非零退出 —— 那是「本机没有这些文件」的如实报告，不是链损坏。
    """
    code, out = run([sys.executable, "vs.py", "verify"], ROOT / "core" / "versionstore")
    chain_ok = ("'status': 'ok'" in out) or ('"status": "ok"' in out)
    bad = re.search(r"'bad':\s*\[([^\]]*)\]", out)
    empty = bool(bad and not bad.group(1).strip().strip(",' "))
    ok = chain_ok and empty
    detail = "链校验 ok，bad=[]" if ok else (
        f"链状态异常: {out.strip().splitlines()[-1][:80]}")
    rec("G8 版本库哈希链完整", ok, detail)


def g9_doctor_config() -> None:
    env_file = TRIUNE / ".env"
    had = env_file.exists()
    backup = env_file.read_bytes() if had else None
    try:
        env_file.write_bytes((TRIUNE / ".env.example").read_bytes())
        code, out = run([sys.executable, "doctor_config.py"], TRIUNE)
        # 模板态下 C3 必然失败（占位符未替换），这正是工具的设计意图
        ok = "[✓] C1" in out and "结论" in out
        rec("G9 接入自检工具可用", ok,
            "模板态正确识别占位符未替换" if "C3" in out else out.strip()[:80])
    finally:
        if had and backup is not None:
            env_file.write_bytes(backup)
        elif not had and env_file.exists():
            env_file.unlink()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-network", action="store_true")
    ap.parse_args()

    print("=" * 72)
    print("真我系统 · 发布前总校验")
    print("=" * 72)

    g1_syntax()
    g2_files()
    g3_leak()
    g4_env_template()
    g5_p0p3()
    g6_exist()
    g7_teval()
    g8_vs()
    g9_doctor_config()

    print()
    failed = 0
    for name, ok, detail in results:
        mark = "✓" if ok else "✗"
        print(f" [{mark}] {name}: {detail}")
        if not ok:
            failed += 1

    print("\n" + "=" * 72)
    passed = len(results) - failed
    print(f"结论：{passed}/{len(results)} 项通过"
          + ("" if not failed else f"，{failed} 项未通过"))
    print("=" * 72)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
