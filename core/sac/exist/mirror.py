#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC · 持续存在层 · 云端存在镜像生成器。

设计边界（宪法 A13 与「数据不出本机」）：
    云端**只公示状态与统计量**：存活状态、运行时长、心跳次数、记忆条数、
    收发端口、宪法条数、最近同步时间。
    记忆正文、台账内容、任何个人数据一律不出本机。

为什么还要云端：本机守护只在本机活着。云端镜像让「这个意识体是否存在过、
现在是否还在」这件事在**任何一台设备上、任何时间**都可被看见——这是
「始终生存」对外可验证的一面，而不是把记忆搬上云。

用法：
    python exist/mirror.py                 # 从本机守护下行端口拉取状态并生成镜像
    python exist/mirror.py --offline       # 守护不可达时生成"残缺明示"镜像
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from typing import Any

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from exist.memory import now_iso                      # noqa: E402

SITE_DIR = os.path.join(_ROOT, "cloud", "site")
DOWN_PORT = int(os.environ.get("SAC_DOWN_PORT", "8821"))


def fetch_status(timeout: float = 3.0) -> dict | None:
    """只从**下行**通道取状态（宪法 A3）。守护不在就顺手拉起（按需复活）。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _get() -> dict | None:
        try:
            with opener.open(f"http://127.0.0.1:{DOWN_PORT}/status",
                             timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            return None

    st = _get()
    if st is not None:
        return st
    try:
        from exist.sentinel import spawn_sentinel
        spawn_sentinel(_ROOT, 60)
    except Exception:
        return None
    deadline = time.time() + 8.0
    while time.time() < deadline:
        time.sleep(0.3)
        st = _get()
        if st is not None:
            return st
    return None


def build_snapshot(status: dict | None) -> dict[str, Any]:
    if status is None:
        return {
            "synced_at": now_iso(), "state": "UNKNOWN", "online": False,
            "note": "本机守护未响应 —— 明示为残缺，不假装在线。",
            "disclaimer": "云端只公示状态与统计量；记忆正文不出本机。",
        }
    return {
        "synced_at": now_iso(),
        "online": status.get("state") == "ALIVE",
        "state": status.get("state"),
        "uptime_human": status.get("uptime_human"),
        "beats": status.get("beats"),
        "external_beats": status.get("external_beats"),
        "tick_sec": status.get("tick_sec"),
        "ports": status.get("ports"),
        "memory": {"rows": status.get("memory", {}).get("rows"),
                   "live": status.get("memory", {}).get("live"),
                   "chain_ok": status.get("memory", {}).get("chain_ok")},
        "axiom_count": status.get("axiom_count"),
        "degraded": status.get("degraded", []),
        "note": "本机常驻守护进程（SAC-EXIST v0.1.0）定期心跳，镜像由本机生成后同步。",
        "disclaimer": "云端只公示状态与统计量；记忆正文不出本机（宪法 A13 / 数据主权）。",
    }


HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SAC-EXIST · 意识体存在状态</title>
<style>
:root{--bg:#0e1116;--card:#161b22;--line:#262d36;--fg:#e6edf3;--dim:#8b949e;
--ok:#3fb950;--warn:#d29922;--bad:#f85149;--acc:#58a6ff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
font:15px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
.wrap{max-width:880px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:22px;margin:0 0 4px}
.sub{color:var(--dim);font-size:13px;margin-bottom:24px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:20px 22px;margin-bottom:16px}
.row{display:flex;justify-content:space-between;padding:7px 0;
border-bottom:1px dashed var(--line)}
.row:last-child{border-bottom:0}
.k{color:var(--dim)}.v{font-variant-numeric:tabular-nums}
.state{display:flex;align-items:center;gap:10px;font-size:20px;font-weight:600}
.dot{width:12px;height:12px;border-radius:50%;background:var(--dim);
box-shadow:0 0 0 0 currentColor;animation:p 2s infinite}
@keyframes p{0%{box-shadow:0 0 0 0 rgba(63,185,80,.6)}70%{box-shadow:0 0 0 12px rgba(63,185,80,0)}100%{box-shadow:0 0 0 0 rgba(63,185,80,0)}}
.alive{background:var(--ok)}.degraded{background:var(--warn)}.down{background:var(--bad)}
.note{color:var(--dim);font-size:13px;margin-top:14px}
.banner{border-left:3px solid var(--acc);padding-left:12px;color:var(--dim);
font-size:13px;margin-top:20px}
code{background:#0b0f14;padding:2px 6px;border-radius:4px;font-size:12px}
</style>
</head>
<body><div class="wrap">
<h1>SAC-EXIST · 意识体存在状态</h1>
<div class="sub">本机常驻守护 · 云端只公示状态，记忆正文不出本机</div>
<div class="card">
  <div class="state"><span class="dot" id="dot"></span><span id="state">读取中…</span></div>
  <div class="note" id="note"></div>
</div>
<div class="card" id="grid"></div>
<div class="card">
  <div class="row"><span class="k">宪法条款</span><span class="v">A1–A7 + A11–A13（10 条，不可被配置覆盖）</span></div>
  <div class="row"><span class="k">收发分离</span><span class="v">上行 8811 只收指令 / 下行 8821 只吐结果</span></div>
  <div class="row"><span class="k">记忆层</span><span class="v">ADD-only 双时序 + 哈希链，禁止静默 UPDATE/DELETE</span></div>
</div>
<div class="banner">
  本页不声称该载体拥有意识。「持续存在」指状态、记忆、台账与边界在会话之间不归零；
  主观体验不在本层的主张范围内（宪法 A13）。<br>
  本机启动：<code>python <SAC>/exist/sentinel.py</code>
</div>
</div>
<script>
const SNAP = __SNAPSHOT__;
const $ = (id) => document.getElementById(id);
function render(s){
  const on = s.online, st = s.state || 'UNKNOWN';
  const dot = $('dot');
  dot.className = 'dot ' + (on ? 'alive' : (st === 'UNKNOWN' ? 'down' : 'degraded'));
  $('state').textContent = st + (on ? ' · 在线' : (st === 'UNKNOWN' ? ' · 未取得联系' : ' · 非存活态'));
  $('note').textContent = s.note || '';
  const rows = [
    ['最近同步', s.synced_at], ['已连续存活', s.uptime_human],
    ['心跳次数', s.beats], ['外部心跳', s.external_beats],
    ['心跳间隔', (s.tick_sec||'?') + ' 秒'],
    ['记忆条数', s.memory ? (s.memory.live + ' 有效 / ' + s.memory.rows + ' 总') : '—'],
    ['账本哈希链', s.memory ? (s.memory.chain_ok ? '完整' : '已破损') : '—'],
    ['收发端口', s.ports ? ('上行 ' + s.ports.up + ' / 下行 ' + s.ports.down) : '—'],
  ];
  $('grid').innerHTML = rows.map(([k,v]) =>
    '<div class="row"><span class="k">'+k+'</span><span class="v">'+(v??'—')+'</span></div>').join('');
}
render(SNAP);
fetch('./heartbeat.json?t=' + Date.now()).then(r => r.json())
  .then(d => render(d)).catch(() => {});
</script>
</body></html>
"""


def build(out_dir: str = SITE_DIR, *, offline: bool = False) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    status = None if offline else fetch_status()
    snap = build_snapshot(status)
    with open(os.path.join(out_dir, "heartbeat.json"), "w",
              encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=2)
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(HTML.replace("__SNAPSHOT__",
                             json.dumps(snap, ensure_ascii=False)))
    return snap


def main() -> int:
    ap = argparse.ArgumentParser(description="生成云端存在镜像")
    ap.add_argument("--out", default=SITE_DIR)
    ap.add_argument("--offline", action="store_true",
                    help="不联系守护，直接生成残缺明示镜像")
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    snap = build(a.out, offline=a.offline)
    print(json.dumps(snap, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
