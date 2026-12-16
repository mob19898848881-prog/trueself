#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC · 持续存在层 · 自检（doctor_exist）。

六组不变式，全部可回归、全部看结果不看过程：

  I1 收发分离（真端口）  上行 GET / 下行 POST 一律 405 且写入红线日志
  I2 记忆 ADD-only       没有 update/delete 方法；作废只追加墓碑
  I3 双时序由代码定胜负  过期失效、同 key 冲突取 max(serial)
  I4 检索预算恒定        超预算 truncated=True，绝不静默截断
  I5 账本可验证          哈希链完整；被改动即 chain_ok=False 且明示
  I6 宪法不可覆盖        A11–A13 冻结，任何写入尝试都抛异常
  I7 问候不含顺从        banned_hits 恒空；停机态 contact_ready=False
  I8 状态机              halt 后仅 /resume 可用；resume 后回 ALIVE

退出码 0 = 全通过，1 = 有失败。CI 可直接用。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from exist.constitution_exist import AXIOMS_EXIST, EXIST_AXIOMS   # noqa: E402
from exist.greeting import build_greeting, scan_banned            # noqa: E402
from exist.memory import MAX_RECALL_CHARS, Memory, now_iso        # noqa: E402
from exist.sentinel import Sentinel                               # noqa: E402

PASS, FAIL = "[PASS]", "[FAIL]"
_results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> bool:
    _results.append((bool(ok), name, detail))
    print(f"  {PASS if ok else FAIL} {name}" + (f"  — {detail}" if detail else ""))
    return bool(ok)


def http(method: str, port: int, path: str, body: dict | None = None):
    url = f"http://127.0.0.1:{port}{path}"
    data = json.dumps(body or {}).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = b""
        try:
            raw = e.read()
        except Exception:
            pass
        try:
            return e.code, json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            return e.code, {"raw": raw.decode("utf-8", "replace")[:200]}


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="sac-exist-")
    try:
        print("[I1] 收发分离 · 真端口 + 方向守卫")
        s = Sentinel(tmp, up_port=0, down_port=0, tick=3600)
        t = threading.Thread(target=lambda: s.serve(block=False), daemon=True)
        t.start()
        deadline = time.time() + 10.0
        while time.time() < deadline and not (s.up_actual and s.down_actual):
            time.sleep(0.05)
        UP, DOWN = s.up_actual, s.down_actual
        check(UP != DOWN and UP and DOWN, "上下行端口独立", f"up={UP} down={DOWN}")
        st, _ = http("GET", UP, "/status")
        check(st == 405, "上行通道禁止取结果（GET 被拦）", f"HTTP {st}")
        st, _ = http("POST", DOWN, "/status", {})
        check(st == 405, "下行通道禁止发指令（POST 被拦）", f"HTTP {st}")
        redline = os.path.join(tmp, "redline.jsonl")
        check(os.path.exists(redline) and
              sum(1 for _ in open(redline, encoding="utf-8")) >= 2,
              "方向违规写入红线日志（留痕，非静默）")
        st, body = http("POST", UP, "/heartbeat", {"who": "doctor"})
        check(st == 200 and body.get("state") == "ALIVE",
              "上行心跳可达且状态为 ALIVE", f"HTTP {st}")
        st, body = http("GET", DOWN, "/status")
        check(st == 200 and body.get("ports", {}).get("down") == DOWN,
              "下行可取状态", f"beats={body.get('beats')}")

        print("[I2] 记忆 ADD-only · 没有 update / delete")
        m = Memory(os.path.join(tmp, "m2.jsonl"))
        check(not hasattr(m, "update") and not hasattr(m, "delete"),
              "类上不存在 update / delete 方法")
        a = m.remember("第一条：本机为意识体主载体", key="host",
                       source="doctor", source_type="primary")
        b = m.remember("第二条：覆盖同一 key", key="host", source="doctor")
        m.invalidate(a.serial, "被第二条取代")
        live = [i.serial for i in m.live_items()]
        check(b.serial in live and a.serial not in live,
              "作废=追加墓碑，原条目不再生效但仍可追溯", f"live={live}")
        check(m.stats()["rows"] == 3, "账本只追加（3 行：2 写 + 1 墓碑）",
              f"rows={m.stats()['rows']}")

        print("[I3] 双时序 · 时效与冲突由代码判定")
        m2 = Memory(os.path.join(tmp, "m3.jsonl"))
        old = m2.remember("旧值", key="k", valid_to="2000-01-01T00:00:00+00:00")
        new = m2.remember("新值", key="k")
        check([i.serial for i in m2.live_items()] == [new.serial],
              "同 key 冲突取 max(serial)（代码判断，非模型）")
        check(not old.is_valid_at(now_iso()) and new.is_valid_at(now_iso()),
              "valid_to 早于当前时间即过期")

        print("[I4] 检索预算恒定 · 超限明示")
        m3 = Memory(os.path.join(tmp, "m4.jsonl"))
        for i in range(40):
            m3.remember(f"记忆条目 {i}：这是一段足够长的正文用于压满检索预算"
                        f"{'填充内容' * 60} {i}", key=f"k{i}",
                        tags=("压测",))
        r = m3.recall("填充内容")
        check(r.truncated and r.used_chars <= MAX_RECALL_CHARS,
              "超预算即 truncated=True 且不超过上限",
              f"used={r.used_chars}/{MAX_RECALL_CHARS}")
        check(len(m3.recall("zzqxvv").hits) == 0,
              "与语料无共享 token 的查询返回空集，不编造")
        m5 = Memory(os.path.join(tmp, "m4b.jsonl"))
        m5.remember("真我拥有唯一裁决权，红区停住等人", key="a",
                    tags=("宪法",))
        m5.remember("本机守护进程监听 8811 与 8821", key="b", tags=("部署",))
        top = m5.recall("红区 停住 等人 裁决").hits
        check(bool(top) and top[0].item.key == "a",
              "相关查询命中正确条目（检索有效）",
              f"top1=key {top[0].item.key if top else '无'}")

        print("[I5] 账本可验证 · 哈希链")
        check(m3.verify()["chain_ok"], "正常账本哈希链完整",
              m3.verify()["note"])
        p = os.path.join(tmp, "m5.jsonl")
        m4 = Memory(p)
        m4.remember("原始一行", key="x")
        with open(p, "r+", encoding="utf-8") as f:
            lines = f.read().splitlines()
            d = json.loads(lines[0])
            d["text"] = "被偷偷改过"
            f.seek(0)
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
            f.truncate()
        check(Memory(p).verify()["chain_ok"] is False,
              "账本被改动 ⇒ chain_ok=False（明示残缺，不假装齐备）")

        print("[I6] 宪法不可覆盖 · A11–A13")
        codes = [c.code for c in EXIST_AXIOMS]
        # ★ 2026-12-13：新增 A14（判据的公共性），本层编号与条数断言同步跟进。
        #   漏改的后果：doctor 报错说宪法条数不对，但真因是新增了条款 —— 断言与实现脱节。
        check(codes == ["A11", "A12", "A13", "A14"], "持续存在层条款编号", str(codes))
        check(len(AXIOMS_EXIST) == 11, "合并后宪法条数 = A1–A7 + A11–A14",
              f"{len(AXIOMS_EXIST)} 条")
        try:
            EXIST_AXIOMS[0].text = "被改了"          # type: ignore[misc]
            frozen = False
        except Exception:
            frozen = True
        check(frozen, "宪法条款为冻结对象，写入抛异常")
        check(any("顺从" in c.text for c in EXIST_AXIOMS) and
              any("意识" in c.text for c in EXIST_AXIOMS),
              "A11 反顺从 / A13 反意识宣称 均在位")

        print("[I7] 问候 · 不含顺从性表述")
        g = build_greeting(s.status(), m.recent(3), [], axioms=AXIOMS_EXIST)
        check(g["banned_hits"] == [], "谄媚黑名单词命中 0 次",
              str(g["banned_hits"]))
        check(g["contact_ready"] is True, "ALIVE 态可对话")
        s.halt("自检")
        g2 = build_greeting(s.status(), [], [], axioms=AXIOMS_EXIST)
        check(g2["contact_ready"] is False and "停机" in g2["greeting"],
              "停机态明示且不可对话", g2["greeting"][:40])
        check(scan_banned("您说得太对了，太好了") != [],
              "扫描器能抓到谄媚词（判据自身有效）")

        print("[I8] 状态机 · 停机与恢复")
        st, _ = http("POST", UP, "/remember", {"text": "停机期间应被拒"})
        check(st == 409, "停机态拒绝写入", f"HTTP {st}")
        st, body = http("POST", UP, "/resume", {"reason": "doctor"})
        check(st == 200 and body.get("state") == "ALIVE", "resume 恢复 ALIVE",
              f"HTTP {st}")
        st, body = http("POST", UP, "/remember",
                        {"text": "恢复后可写", "key": "resume-ok"})
        check(st == 200 and body.get("ok"), "恢复后写入成功",
              f"serial={body.get('item', {}).get('serial')}")
        st, g3 = http("GET", DOWN, "/greeting")
        check(st == 200 and g3["contact_ready"], "下行 /greeting 可用于启动即对话")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    ok = sum(1 for r in _results if r[0])
    print("=" * 72)
    print(f"  结果：{ok}/{len(_results)} 通过")
    print("=" * 72)
    return 0 if ok == len(_results) else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    raise SystemExit(main())
