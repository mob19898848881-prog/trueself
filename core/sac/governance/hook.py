"""GoV 观测挂载点 —— 由 SAC-EXIST 心跳驱动（P1 持久化）

为什么要挂心跳而不是新起一个常驻进程：
  SAC-EXIST 已经是本机唯一的常驻守护（上行 8811 / 下行 8821，60s 心跳）。
  再起一个 watcher 进程，等于复制一套生命周期管理，且会话结束就死。
  挂到既有心跳上：零新增进程、零新增持久化机制、随守护常驻。

设计约束（零回归）：
  - tick() 永不抛异常给调用方。任何失败都吞入并记录，心跳不受影响。
  - 采集有间隔（默认 300s），不是每 60s 都算哈希。
  - 状态只落文件，不依赖进程内状态（守护重启后自然恢复）。
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

GOV_ROOT = Path(__file__).resolve().parent
STATE_FILE = GOV_ROOT / "hook_state.json"

sys.path.insert(0, str(GOV_ROOT))


def _interval() -> float:
    try:
        return float(os.environ.get("GOV_WATCH_INTERVAL", "300") or 300)
    except ValueError:
        return 300.0


def _last_ts() -> float:
    if not STATE_FILE.exists():
        return 0.0
    try:
        return float(json.loads(STATE_FILE.read_text(encoding="utf-8")).get("last", 0))
    except Exception:  # noqa: BLE001
        return 0.0


def _save_ts(ts: float) -> None:
    try:
        STATE_FILE.write_text(json.dumps({"last": ts}), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def tick(force: bool = False) -> dict | None:
    """由心跳调用。到点则采集一次；未到点直接返回 None。"""
    now = time.time()
    interval = _interval()
    if not force and (now - _last_ts()) < interval:
        return None

    # 先记时间戳，避免采集失败时心跳把重试拖成忙等
    _save_ts(now)

    try:
        import watch
        result = watch.observe_once(int(interval), quiet=True, driven_by="sac-heartbeat")
        return result
    except Exception as e:  # noqa: BLE001 —— 绝不让观测异常影响心跳
        try:
            import watch as _w
            _w.alert({
                "kind": "observer_error",
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "error": f"{type(e).__name__}: {str(e)[:200]}",
                "driven_by": "sac-heartbeat",
            })
        except Exception:  # noqa: BLE001
            pass
        return {"error": f"{type(e).__name__}: {str(e)[:160]}",
                "driven_by": "sac-heartbeat"}


CAP_STATE = GOV_ROOT / "cap_state.json"
CAP_INTERVAL = 86400  # 能力面检查：每天一次


def _cap_last() -> float:
    if not CAP_STATE.exists():
        return 0.0
    try:
        return float(json.loads(CAP_STATE.read_text(encoding="utf-8")).get("last", 0))
    except Exception:  # noqa: BLE001
        return 0.0


def capability_tick(force: bool = False) -> dict | None:
    """能力面审计（P3）：到点则比对插件/skills 变更与白名单。"""
    import os as _os
    try:
        _interval = float(_os.environ.get("GOV_CAP_INTERVAL", "") or CAP_INTERVAL)
    except ValueError:
        _interval = CAP_INTERVAL

    now = time.time()
    if not force and (now - _cap_last()) < _interval:
        return None
    try:
        CAP_STATE.write_text(json.dumps({"last": now}), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    try:
        import capability
        return capability.run_tick()
    except Exception as e:  # noqa: BLE001 —— 审计失败不许拖累心跳
        try:
            import watch as _w
            _w.alert({"kind": "capability_error",
                      "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                      "error": f"{type(e).__name__}: {str(e)[:200]}",
                      "driven_by": "sac-heartbeat"})
        except Exception:  # noqa: BLE001
            pass
        return {"error": f"{type(e).__name__}: {str(e)[:160]}"}


BASE_STATE = GOV_ROOT / "base_state.json"
BASE_LAUNCHER = Path(r"D:\aiXdecision\runtime\launcher.py")
BASE_PYTHON = Path(r"<PYTHON>")
BASE_PORTS = (8090, 8081)
BASE_INTERVAL = 180  # 基座自愈检查：3 分钟一次


def _base_last() -> float:
    if not BASE_STATE.exists():
        return 0.0
    try:
        return float(json.loads(BASE_STATE.read_text(encoding="utf-8")).get("last", 0))
    except Exception:  # noqa: BLE001
        return 0.0


def _base_ports_up() -> list[int]:
    """Which of the base ports answer right now."""
    import socket
    up = []
    for port in BASE_PORTS:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(2.0)
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    up.append(port)
        except Exception:  # noqa: BLE001
            continue
    return up


def base_tick(force: bool = False) -> dict | None:
    """基座自愈：aiXdecision 决策接口(8090) 与权重服务(8081) 掉线时拉起。

    为什么挂在心跳上：这个基座是被会话回收的，不是崩溃的（实测 2026-12-12：服务无异常退出记录，
    但进程消失）。WorkBuddy 的自动化调度只支持到 HOURLY，做不到分钟级；而心跳每 60 秒一次且随
    SAC-EXIST 常驻，是本机唯一能做到分钟级的挂载点。

    纪律（对齐铁律⑧）：
      - 每次只检查一次、只修一次，不在一次调用里循环重试；
      - 拉起走 launcher.py，它本身幂等（已在跑就直接跳过）；
      - 全部异常吞入并落 alert，绝不让守护失败影响心跳；
      - 间隔由 GOV_BASE_INTERVAL 控制，置 0 可关闭本钩子。
    """
    try:
        interval = float(os.environ.get("GOV_BASE_INTERVAL", "") or BASE_INTERVAL)
    except ValueError:
        interval = BASE_INTERVAL
    if interval <= 0:
        return None

    now = time.time()
    if not force and (now - _base_last()) < interval:
        return None
    try:
        BASE_STATE.write_text(json.dumps({"last": now}), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    try:
        up = _base_ports_up()
        if len(up) == len(BASE_PORTS):
            return {"healthy": True, "ports": up, "action": "none"}

        # 只在确实掉线时拉起；launcher 是幂等的
        import subprocess
        result = subprocess.run(
            [str(BASE_PYTHON), str(BASE_LAUNCHER)],
            capture_output=True, text=True, timeout=300,
            encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        # 拉起后给模型一点加载时间，再复查一次（只复查一次，不重试）
        import time as _t
        _t.sleep(20)
        after = _base_ports_up()
        report = {
            "healthy": len(after) == len(BASE_PORTS),
            "ports_before": up,
            "ports_after": after,
            "action": "restarted" if after else "restart_failed",
            "rc": result.returncode,
        }
        if not report["healthy"]:
            try:
                import watch as _w
                _w.alert({"kind": "aix_base_down",
                          "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                          "error": f"ports still down after restart: {after}",
                          "driven_by": "sac-heartbeat"})
            except Exception:  # noqa: BLE001
                pass
        return report
    except Exception as e:  # noqa: BLE001 —— 自愈失败不许拖累心跳
        try:
            import watch as _w
            _w.alert({"kind": "aix_base_error",
                      "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                      "error": f"{type(e).__name__}: {str(e)[:200]}",
                      "driven_by": "sac-heartbeat"})
        except Exception:  # noqa: BLE001
            pass
        return {"error": f"{type(e).__name__}: {str(e)[:160]}", "driven_by": "sac-heartbeat"}


def tick_all(force: bool = False) -> dict:
    """心跳总入口：宿主观测 + 能力面审计 + 基座自愈，各自独立节流、独立异常域。"""
    out = {
        "host_watch": tick(force=force),
        "capability": capability_tick(force=force),
        "aix_base": base_tick(force=force),
    }
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(tick_all(force=True), ensure_ascii=False, indent=1))
