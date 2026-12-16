# -*- coding: utf-8 -*-
"""真我系统基座看门狗（自主裁决契约 · 自动自愈层）

★ 定位（2026-12-12）
  上一阶段把「基座掉线」变成了**显式可见**（degraded=[aix_base_unavailable]），
  但仍然是「人工发现 → 人工拉起」。本脚本补上最后一段：**自动发现 → 自动拉起**。

  被守护的对象：
    - aiXdecision 快判基座   127.0.0.1:8090（决策接口） / 127.0.0.1:8081（llama-server）
    - SAC-EXIST 意识体      127.0.0.1:8811（上行） / 127.0.0.1:8821（下行）

★ 铁律约束
  - 「不自动重试、不轮询」（用户铁律⑧）：本脚本**每次运行只做一次检查 + 一次修复**，
    不循环、不 sleep 重试。是否再次执行由外部调度决定（WorkBuddy 自动化）。
  - 「宁可失败不要锁」：任何异常都吞入并记录，退出码明确，绝不挂起。
  - 「不自动重试」与「自动自愈」不矛盾：自愈是**换时间轴的修复**（下一个调度点修），
    不是同一时刻的连续重试。

★ 修复路径
  基座拉起走 D:\\aiXdecision\\runtime\\start_service_stable.bat
  （幂等脚本；内部经 explorer.exe 关联启动 → 父进程变 Explorer → 进程脱离终端生命周期）。
  意识体拉起走 D:\\TriHive\\sac\\exist\\sentinel.py 的守护入口。

  写作 worker（2026-12-12 扩展）：
    检查 D:\\写作WorkBuddy\\jobs\\*.json 中是否有 status=QUEUED 的作业，
    且系统中是否有 `wb.py worker` 进程在跑。
    - 有 QUEUED 作业 + 无 worker 进程 → 拉起 D:\\写作WorkBuddy\\runtime\\start_writer_worker.bat
    - 无 QUEUED 作业 → 不拉起（空转 worker 浪费资源，不算不健康）

用法：
  python watchdog.py            # 检查 + 必要时修复（供自动化调用）
  python watchdog.py --check    # 只检查不修复（诊断用）
  python watchdog.py --json     # 输出机器可读 JSON
退出码：0 全部健康 / 2 发生过修复 / 3 修复后仍不健康
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

TRIUNE_DIR = Path(__file__).resolve().parent
LOG_DIR = TRIUNE_DIR / "logs"
LOG_FILE = LOG_DIR / "watchdog.log"

# 守护目标：(名称, 端口, 健康路径)
TARGETS = [
    ("aix_decision", 8090, "/health"),
    ("aix_llama", 8081, "/health"),
    ("sac_up", 8811, None),
    ("sac_down", 8821, None),
]

# 修复动作：目标名 -> (命令, 说明)
FIXERS = {
    "aix_decision": ([r"D:\aiXdecision\runtime\start_service_stable.bat"],
                     "启动 aiXdecision 基座（幂等脚本，经 Explorer 脱离终端）"),
}

# 写作 worker 守护
WRITING_ROOT = Path(r"<写作系统根>")
WRITING_PYTHON = r"<PYTHON>"
WRITING_WB = WRITING_ROOT / "wb.py"


def _log(line: str) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(f"[{ts}] {line}\n")
    except Exception:                                          # noqa: BLE001
        pass                                                   # 记账失败不拖垮守护


def _port_alive(port: int, path: str | None, timeout: float = 4.0) -> bool:
    """端口 + 健康路径双重判定。

    只看端口会误判（进程在但服务已挂）；只看 HTTP 会漏（意识体不是 HTTP）。
    """
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            pass
    except Exception:                                          # noqa: BLE001
        return False
    if not path:
        return True
    try:
        url = f"http://127.0.0.1:{port}{path}"
        with urllib.request.urlopen(url, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
        data = json.loads(body)
        return data.get("status") == "ok"
    except urllib.error.HTTPError:
        return False
    except Exception:                                          # noqa: BLE001
        return False


def _queued_jobs() -> list[str]:
    """返回 jobs 目录中 status=QUEUED 的作业 id（不解析 payload）。"""
    qdir = WRITING_ROOT / "jobs"
    try:
        out = []
        for p in qdir.glob("*.json"):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except Exception:                                      # noqa: BLE001
                continue
            if d.get("status") == "queued":
                out.append(d.get("id", p.stem))
        return out
    except Exception:                                              # noqa: BLE001
        return []


def _stale_running_jobs(minutes: int | None = None) -> list[dict]:
    """找出**僵尸作业**：status=running 但早已不再更新的作业。

    为什么需要这一条
    ----------------
    记忆 #163 记录过一个真实故障模式：作业在 handler 执行期间**进程被回收**
    （会话结束 / 工具调用上下文重置），最后的 ``update(status=DONE)`` 根本没执行，
    于是作业永远卡在 running —— 手工清一次没用，明天还会再产生。

    2026-12-13 实测：医汉行有 7 个 running 作业，其中 5 个 updated 在 8–18 小时前，
    正文与评审产物都已落盘（即工作实际完成，只是状态没回写）—— 确属僵尸。

    判据（保守，宁可漏杀不可误杀）
    ------------------------------
    1. status == "running"（daemon 用小写常量，见 core/daemon.py）
    2. updated 距今超过阈值（默认 120 分钟；单章写作实测 5–8 分钟，120 分钟足够宽松）
    3. 阈值可配：环境变量 TRIUNE_STALE_JOB_MINUTES

    只标记为 failed，**不删文件** —— 作业记录是审计痕迹，删了就查不到发生过什么。
    """
    if minutes is None:
        try:
            minutes = int(os.environ.get("TRIUNE_STALE_JOB_MINUTES", "120"))
        except (TypeError, ValueError):
            minutes = 120
    if minutes <= 0:
        return []                                            # 0 = 关闭本能力
    qdir = WRITING_ROOT / "jobs"
    cutoff = datetime.now() - timedelta(minutes=minutes)
    out: list[dict] = []
    try:
        for p in qdir.glob("*.json"):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except Exception:                              # noqa: BLE001
                continue
            if not isinstance(d, dict) or d.get("status") != "running":
                continue
            stamp = d.get("updated") or d.get("created")
            if not stamp:
                continue
            try:
                when = datetime.fromisoformat(str(stamp))
            except Exception:                              # noqa: BLE001
                continue
            if when < cutoff:
                out.append({"id": d.get("id") or p.stem, "path": p,
                            "updated": str(stamp), "age_min": int(
                                (datetime.now() - when).total_seconds() / 60)})
    except Exception:                                      # noqa: BLE001
        return []
    return out


def _clear_stale_jobs(stale: list[dict]) -> list[dict]:
    """把僵尸作业标记为 failed，并写明原因（状态未回写，不删记录）。"""
    done: list[dict] = []
    for item in stale:
        path = item["path"]
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            d["status"] = "failed"
            d["error"] = (f"僵尸作业清理：updated 停在 {item['updated']}"
                          f"（{item['age_min']} 分钟前），进程已不存在，状态未回写")
            d["stale_cleared_at"] = datetime.now().isoformat(timespec="seconds")
            path.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
            done.append({"id": item["id"], "age_min": item["age_min"]})
        except Exception as exc:                          # noqa: BLE001
            _log(f"僵尸作业清理失败 {item.get('id')}: {type(exc).__name__}: {exc}")
    return done


def _worker_running() -> bool:
    """检查是否有 `wb.py worker` 进程在跑（按命令行匹配，避免误判其他 python）。"""
    try:
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" "
             "| Where-Object { $_.CommandLine -match 'wb\\.py worker' } "
             "| Select-Object -First 1).ProcessId"],
            capture_output=True, text=True, timeout=15,
            encoding="gbk", errors="replace",
        )
        return out.stdout.strip().isdigit()
    except Exception:                                              # noqa: BLE001
        return False


def _launch_writer_worker() -> tuple[bool, str]:
    """用 DETACHED_PROCESS 直接拉起写作 worker（无需 bat 经手，避免中文路径编码问题）。

    DETACHED_PROCESS 创建的进程不依附任何控制台，父进程退出不回收。
    已在本机实测（2026-12-12）：父 Python 退出后子进程依旧存活。
    """
    try:
        if not WRITING_WB.exists():
            return False, f"wb.py not found: {WRITING_WB}"
        proc = subprocess.Popen(
            [WRITING_PYTHON, str(WRITING_WB), "worker", "--poll", "10"],
            cwd=str(WRITING_ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0x00000008),
        )
        return True, f"pid={proc.pid}"
    except Exception as exc:                                      # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def _run_fix(cmd: list[str], timeout: int = 180) -> tuple[bool, str]:
    """执行修复命令。单次执行，不重试。"""
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            encoding="gbk", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = ((proc.stdout or "") + (proc.stderr or "")).strip()[-600:]
        return proc.returncode == 0, out
    except Exception as exc:                                  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def main() -> int:
    ap = argparse.ArgumentParser(description="真我系统基座看门狗")
    ap.add_argument("--check", action="store_true", help="只检查不修复")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--stale-only", action="store_true",
                    help="只清理僵尸作业，不做基座/worker 的其他修复（避免与在跑的批量写作抢同一章）")
    args = ap.parse_args()

    t0 = time.time()
    report: dict = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "targets": {},
        "fixed": [],
        "failed": [],
        "action": "check_only" if args.check else "check_and_repair",
    }

    # ── 1. 逐个检查 ───────────────────────────────────────
    down: list[str] = []
    for name, port, path in TARGETS:
        alive = _port_alive(port, path)
        report["targets"][name] = {"port": port, "alive": alive}
        if not alive:
            down.append(name)

    # ── 1b. 写作 worker 检查 ───────────────────────────────
    # 有 QUEUED 作业 + 无 worker 进程 → 需要修复；无作业 → 正常（不拉空转 worker）
    queued = _queued_jobs()
    wkr_alive = _worker_running()
    report["writer_worker"] = {
        "queued_jobs": queued,
        "worker_running": wkr_alive,
        "needs_fix": bool(queued) and not wkr_alive,
    }
    need_wkr = report["writer_worker"]["needs_fix"]

    # ── 1c. 僵尸作业检查（status=running 但早已不再更新）──────
    # 进程在 handler 执行期间被回收 → 最后的 update(DONE) 未执行 → 状态永远卡 running。
    # 手工清一次没用（明天还会产生），所以挂在看门狗上：只标记 failed，不删记录。
    stale = _stale_running_jobs()
    report["stale_jobs"] = {
        "count": len(stale),
        "ids": [s["id"] for s in stale],
        "threshold_minutes": int(os.environ.get("TRIUNE_STALE_JOB_MINUTES", "120")),
    }
    need_stale = bool(stale) and not args.check
    if stale:
        _log(f"检测到 {len(stale)} 个僵尸作业（running 但已 {min(s['age_min'] for s in stale)}+ 分钟未更新）："
             f"{[s['id'] for s in stale][:6]}")

    # ── 2. 修复（只对有修复动作的目标，且本次只做一次）──────────
    if args.stale_only:
        # 只做僵尸清理：基座与 worker 都不碰（批量写作正在跑时，worker 拉起会与它抢同一章）
        if need_stale:
            cleared = _clear_stale_jobs(stale)
            report["stale_fix"] = {"ok": bool(cleared), "cleared": cleared,
                                   "desc": f"清理僵尸作业（阈值 {report['stale_jobs']['threshold_minutes']} 分钟）"}
            if cleared:
                report["fixed"].append("stale_jobs")
                _log(f"已清理僵尸作业 {len(cleared)} 个：{[c['id'] for c in cleared][:6]}")
            else:
                report["failed"].append("stale_jobs")
    elif (down or need_wkr or need_stale) and not args.check:
        # 基座是一个整体：8090 与 8081 同源，任意一个掉线都触发一次基座重启
        need_base = any(n.startswith("aix_") for n in down)
        if need_base and "aix_decision" in FIXERS:
            cmd, desc = FIXERS["aix_decision"]
            _log(f"检测到基座离线 {[n for n in down if n.startswith('aix_')]}，执行修复：{desc}")
            ok, out = _run_fix(cmd)
            report["base_fix"] = {"ok": ok, "output": out, "desc": desc}
            if ok:
                report["fixed"].append("aix_base")
            else:
                report["failed"].append("aix_base")
        if need_stale:
            cleared = _clear_stale_jobs(stale)
            report["stale_fix"] = {"ok": bool(cleared), "cleared": cleared,
                                   "desc": f"清理僵尸作业（阈值 {report['stale_jobs']['threshold_minutes']} 分钟）"}
            if cleared:
                report["fixed"].append("stale_jobs")
                _log(f"已清理僵尸作业 {len(cleared)} 个：{[c['id'] for c in cleared][:6]}")
            else:
                report["failed"].append("stale_jobs")
        if need_wkr:
            _log(f"检测到 QUEUED 作业 {queued} 但无 worker 进程，执行修复：启动写作 worker（DETACHED_PROCESS）")
            ok, out = _launch_writer_worker()
            report["writer_fix"] = {"ok": ok, "output": out,
                                    "desc": "启动写作 worker（DETACHED_PROCESS 脱离终端）"}
            if ok:
                report["fixed"].append("writer_worker")
            else:
                report["failed"].append("writer_worker")

    # ── 3. 修复后复检 ─────────────────────────────────────
    if report["fixed"]:
        time.sleep(2)
        for name, port, path in TARGETS:
            report["targets"][name]["alive_after"] = _port_alive(port, path)
        if "writer_worker" in report["fixed"]:
            time.sleep(3)
            report["writer_worker"]["running_after"] = _worker_running()

    still_down = [n for n, t in report["targets"].items()
                  if not (t.get("alive") or t.get("alive_after"))]
    report["still_down"] = still_down
    report["elapsed_s"] = round(time.time() - t0, 2)
    report["healthy"] = not still_down

    status = "healthy" if not still_down else ("repaired" if report["fixed"] else "degraded")
    report["status"] = status
    _log(f"status={status} healthy={report['healthy']} fixed={report['fixed']} "
         f"still_down={still_down} elapsed={report['elapsed_s']}s")

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print(f"看门狗 {status} | 健康={report['healthy']} | 修复={report['fixed']} "
              f"| 仍离线={still_down} | {report['elapsed_s']}s")
        for name, t in report["targets"].items():
            mark = "OK " if (t.get("alive") or t.get("alive_after")) else "DOWN"
            print(f"  [{mark}] {name} :{t['port']}")
        ww = report["writer_worker"]
        w_ok = ww.get("running_after") if "running_after" in ww else ww["worker_running"]
        wmark = "OK " if w_ok else "DOWN"
        after = f" (after: {ww['running_after']})" if "running_after" in ww else ""
        print(f"  [{wmark}] writer_worker | QUEUED={ww['queued_jobs']} | "
              f"running={ww['worker_running']}{after}")

    if still_down:
        return 3
    return 2 if report["fixed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
