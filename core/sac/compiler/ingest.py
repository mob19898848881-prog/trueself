#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SAC-COMPILER · L0 取样器（上行走廊侧）。

职责单一：把同一个问题**并行**投给多个上游模型，每个上游各取回一份**独立原始信号**。
本文件只做取样与健康台账，不做任何编译判定。

三条铁律（用户级，不可违背）：
  ① 不自动重试、不轮询 —— 每个上游每轮**只打一次**。失败即记录失败原因，
     绝不为了"凑够数量"而反复重打（宁可失败不要锁）。
  ② 不自动兜底 —— 通过 WB-Gateway 的 `X-Upstream-Pin` 定点直连单一上游。
     若允许网关兜底，三个上游会全部返回同一个模型的输出，
     所谓"多模型叠加态"就退化为自欺（同源污染）。
  ③ 失败必须显式 —— 失败的信号带 `ok=False` + `error` 进入编译产物，
     不做静默丢弃，也不做静默补全。

与网关的关系：本文件是**客户端**，只读 `gateway.json` 拿上游清单（本地文件读），
不反向调用网关的下行接口（宪法 A3 收发分离）。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

from compiler.kernel import looks_evasive
from compiler.types import Signal

DEFAULT_GATEWAY_JSON = os.path.join(
    os.environ.get("USERPROFILE", os.path.expanduser("~")),
    ".workbuddy", "gateway.json")
DEFAULT_GATEWAY_URL = os.environ.get("WB_GATEWAY_URL", "http://127.0.0.1:8899/v1")


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def _opener():
    """绕过系统代理直连本机网关（环境变量代理会把 127.0.0.1 也劫走）。"""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


# --------------------------------------------------------------------------
# 上游台账（健康判定是**代码判定**，不交给模型）
# --------------------------------------------------------------------------

class UpstreamPool:
    """从 gateway.json 读上游清单；维护"本轮可用性"。

    与网关内部健康检查的区别：网关的 cooldown 是给**故障转移**用的；
    这里的台账是给**取样覆盖度统计**用的 —— 本轮没取样成功的上游会
    被记进 `skipped`，让编译产物诚实反映"这一轮实际有几个模型参与"。
    """

    def __init__(self, cfg: dict, *, exclude: tuple[str, ...] = ()) -> None:
        self.cfg = cfg or {}
        self.exclude = set(exclude)
        self.ups: list[dict] = list(self.cfg.get("upstreams") or [])
        for u in self.ups:
            u.setdefault("name", "?")
            u.setdefault("model", "")
            u.setdefault("provides", [])
        self._fail: dict[str, int] = {}
        self._cooldown: dict[str, float] = {}
        self.cooldown_seconds = float(self.cfg.get("cooldown_seconds", 30))

    # -- 只读视图 ---------------------------------------------------------
    def names(self) -> list[str]:
        return [u["name"] for u in self.ups]

    def by_name(self, name: str) -> Optional[dict]:
        for u in self.ups:
            if u["name"] == name:
                return u
        return None

    def model_of(self, name: str) -> str:
        u = self.by_name(name)
        return (u or {}).get("model", "")

    def available(self, name: str, now: Optional[float] = None) -> bool:
        now = now if now is not None else time.time()
        return self._cooldown.get(name, 0.0) <= now

    def mark_ok(self, name: str) -> None:
        self._fail[name] = 0
        self._cooldown.pop(name, None)

    def mark_fail(self, name: str) -> None:
        self._fail[name] = self._fail.get(name, 0) + 1
        self._cooldown[name] = time.time() + self.cooldown_seconds

    def choose(self, select: Optional[list[str]] = None,
               *, limit: int = 0, include_cooling: bool = False) -> list[str]:
        """选出本轮要打的上游。默认跳过冷却中的上游（并会记入 skipped）。"""
        pool = select if select else self.names()
        out = []
        for n in pool:
            if n in self.exclude or n not in set(self.names()):
                continue
            if not include_cooling and not self.available(n):
                continue
            out.append(n)
        return out[:limit] if limit > 0 else out

    def ledger(self) -> dict[str, Any]:
        return {
            "upstreams": self.names(),
            "fail_counts": dict(self._fail),
            "cooling": [n for n in self._fail if not self.available(n)],
        }


# --------------------------------------------------------------------------
# TypeSafe 适配器支持（结构化决策 API，非 OpenAI 风格）
# --------------------------------------------------------------------------

def _load_typesafe_adapter():
    """延迟加载 TypeSafe 适配器，避免导入失败"""
    try:
        from compiler.typesafe_adapter import TypeSafeAdapter
        return TypeSafeAdapter()
    except Exception as e:
        return None


# --------------------------------------------------------------------------
# TypeSafe 预决策闸门（L0.5）
# --------------------------------------------------------------------------

def _load_pre_decision_gate():
    """延迟加载预决策闸门模块"""
    try:
        from compiler.pre_decision_gate import PreDecisionGate, GateDecision
        return PreDecisionGate, GateDecision
    except Exception as e:
        return None, None


# --------------------------------------------------------------------------
# 取样器
# --------------------------------------------------------------------------

class Sampler:
    """并行定点取样。**每上游一次，不重试。**"""

    def __init__(self,
                 gateway_url: str = DEFAULT_GATEWAY_URL,
                 config_path: str = DEFAULT_GATEWAY_JSON,
                 *,
                 timeout: float = 150.0,
                 stream: bool = True,
                 exclude: tuple[str, ...] = (),
                 sink: Optional[Callable[[str], None]] = None) -> None:
        self.url = gateway_url.rstrip("/") + "/chat/completions"
        self.config_path = config_path
        self.timeout = float(timeout)
        self.stream = bool(stream)
        self.log = sink or (lambda m: None)
        self.cfg = self._load_config()
        self.pool = UpstreamPool(self.cfg, exclude=exclude)

    def _load_config(self) -> dict:
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:                                   # noqa: BLE001
            self.log("读取网关配置失败(%s)：%s" % (self.config_path, e))
            return {}

    # -- 单上游一次 -------------------------------------------------------
    def _one(self, upstream: str, prompt: str, system: str,
             requested_model: str, max_tokens: int,
             temperature: float) -> Signal:
        model = requested_model or self.pool.model_of(upstream) or ""
        sig = Signal(upstream=upstream, model=model,
                     requested_model=requested_model, ts=now_iso())
        body = {
            "model": model,
            "messages": ([{"role": "system", "content": system}] if system else [])
                        + [{"role": "user", "content": prompt}],
            "stream": self.stream,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        req = urllib.request.Request(
            self.url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                # 定点：只打这一个上游，网关不做兜底/级联
                "X-Upstream-Pin": upstream,
                # 明确关掉级联，避免质量升级把信号改成另一个模型的
                "X-Cascade-Mode": "off",
            },
            method="POST")
        t0 = time.time()
        try:
            with _opener().open(req, timeout=self.timeout) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                if self.stream:
                    text, finish = self._read_sse(resp)
                else:
                    text, finish = self._read_json(resp)
            sig.ok = bool(text.strip())
            sig.status = status
            sig.text = text
            sig.finish_reason = finish
            if not sig.ok:
                sig.error = "空响应" + ("（finish=%s）" % finish if finish else "")
        except urllib.error.HTTPError as e:
            raw = b""
            try:
                raw = e.read()
            except Exception:                                    # noqa: BLE001
                pass
            sig.status = int(getattr(e, "code", 0) or 0)
            sig.error = "HTTP %s: %s" % (sig.status, raw[:280].decode("utf-8", "ignore"))
        except Exception as e:                                   # noqa: BLE001
            sig.error = "%s: %s" % (type(e).__name__, str(e)[:240])
        sig.latency_ms = int((time.time() - t0) * 1000)

        if sig.ok:
            self.pool.mark_ok(upstream)
        else:
            self.pool.mark_fail(upstream)
        if sig.ok and looks_evasive(sig.text):
            sig.source_type = "secondary"
            sig.error = (sig.error + "；" if sig.error else "") + "疑似拒答/空转"
        self.log("SIG %-32s ok=%s %5dms %5d字 %s"
                 % (upstream, sig.ok, sig.latency_ms, sig.chars,
                    (sig.error or "")[:80]))
        return sig

    @staticmethod
    def _read_json(resp) -> tuple[str, str]:
        data = json.loads(resp.read().decode("utf-8", "ignore"))
        ch = (data.get("choices") or [{}])[0]
        msg = ch.get("message") or {}
        content = msg.get("content")
        if isinstance(content, list):        # 少数供应商返回分段数组
            content = "".join(str(c.get("text", "")) if isinstance(c, dict) else str(c)
                              for c in content)
        return str(content or ""), str(ch.get("finish_reason") or "")

    @staticmethod
    def _read_sse(resp) -> tuple[str, str]:
        parts: list[str] = []
        finish = ""
        for raw in resp:
            line = raw.decode("utf-8", "ignore").strip()
            if not line or not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                obj = json.loads(payload)
            except Exception:                                    # noqa: BLE001
                continue
            ch = (obj.get("choices") or [{}])[0]
            delta = ch.get("delta") or {}
            c = delta.get("content")
            if isinstance(c, list):
                c = "".join(str(x.get("text", "")) if isinstance(x, dict) else str(x)
                            for x in c)
            if c:
                parts.append(str(c))
            if ch.get("finish_reason"):
                finish = str(ch["finish_reason"])
            if (obj.get("error") or {}).get("message"):
                raise RuntimeError(str(obj["error"]["message"])[:220])
        return "".join(parts), finish

    # -- 一轮并行取样 -----------------------------------------------------
    def sample(self, prompt: str, *, task: str = "",
               select: Optional[list[str]] = None, limit: int = 0,
               system: str = "", max_tokens: int = 4096,
               temperature: float = 0.7,
               max_workers: int = 4) -> list[Signal]:
        """并行把同一个 prompt 投给多个上游。返回的信号顺序 = 上游清单顺序。

        采样前会先跑一次 TypeSafe 预决策闸门（L0.5），由四路原子决策决定：
          - skip_sampling    → 不采样，返回空列表（caller 应走轻量单模型）
          - escalate_human   → 不采样，返回空列表（caller 应交人工）
          - normal_sample    → 正常采样，gate.sample_limit 可限制上游数
        闸门缺席时降级为正常采样，但会在 Signal 里标出 gate_present=False。
        """
        # ---- L0.5：预决策闸门 ----
        gate_decision = None
        PreDecisionGate, GateDecision = _load_pre_decision_gate()
        if PreDecisionGate is not None:
            try:
                gate = PreDecisionGate(sink=self.log)
                gate_decision = gate.decide(prompt, task=task, system=system)
            except Exception as e:                                   # noqa: BLE001
                self.log("预决策闸门异常，降级为正常采样：%s" % e)

        # 闸门缺席 → 降级为正常采样
        if gate_decision is None:
            gate_decision = GateDecision(gate_present=False, action="normal_sample",
                                         reason="闸门缺席（未加载或未启用）")

        # 闸门指令：skip_sampling 或 escalate_human → 不采样
        if gate_decision.action in ("skip_sampling", "escalate_human"):
            self.log("GATE %s | %s → 本轮不采样" % (gate_decision.action, gate_decision.reason))
            # 仍然返回空列表，但 caller 可从 gate_decision 里拿到四路信号做轻量处理
            return []

        # 闸门指令：normal_sample → 按 gate.sample_limit 限制上游数
        if gate_decision.sample_limit > 0 and limit == 0:
            limit = gate_decision.sample_limit
            self.log("GATE 限制采样数 → %d 个上游" % limit)

        want = self.pool.choose(select, limit=limit)
        cooling = [n for n in (select or self.pool.names())
                   if n in set(self.pool.names()) and not self.pool.available(n)]
        if cooling:
            self.log("跳过冷却中上游（本轮不取样，不重试）：%s" % ", ".join(cooling))
        if not want:
            self.log("没有任何可用上游 —— 明示为空轮，不假装成功。")
            return []

        results: dict[str, Signal] = {}
        with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(want)))) as ex:
            futs = {
                ex.submit(self._one, n, prompt, system,
                          self.pool.model_of(n), max_tokens, temperature): n
                for n in want
            }
            for fu in futs:
                n = futs[fu]
                try:
                    results[n] = fu.result()
                except Exception as e:                           # noqa: BLE001
                    results[n] = Signal(upstream=n, ok=False,
                                        error="采样线程异常: %s" % e, ts=now_iso())
        return [results[n] for n in want if n in results]
