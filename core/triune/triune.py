#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
真我修真·三我协商引擎  (TRIUNE COUNSEL ENGINE)  v1.0

理论源：《真我修真体系·三元对立统一论》作者 V1.0
工程映射（四层）：

    真我  = 用户本人        —— 量子先知态，唯一最终裁决权
    自我  = DeepSeek-v4-Pro —— 正题·剑，方案生成与执行推演
    极我  = Kimi-K3         —— 反题·盾，证伪、攻击、最坏情境
    本我  = WorkBuddy 宿主模型 —— 第三方载体/肉身，承载执行

五步法（对应体系卷二·第四章「跳出肉身观三我」）：
    ground(定境) -> detach(抽离) -> witness(观战) -> listen(听讼) -> ruling(归一)

关键工程约束（均为实测结论，非假设）：
  1. 双通道独立：自我/极我各用独立 HTTP 连接、独立超时、独立落盘。
     任一通道故障不得拖死另一通道（fail-independent）。符合「收发分离」铁律。
  2. 推理模型防护：两个模型均返回 reasoning_content，max_tokens 过小会导致
     正文为空（实测：mt=20 时正文 0 字）。故强制下限并校验正文非空。
  3. 不重试：失败即标记 DEGRADED 并降级，绝不重试/轮询（用户铁律⑨）。
  4. 听讼由代码完成：代码无立场，天然「不介入、不偏袒」。若交由 LLM 综述
     会引入偏好——这正是「功能必须代码化」铁律的本意。

用法：
    python triune.py health
    python triune.py counsel --topic "是否应重构写作系统的评分层"
    python triune.py counsel --topic-file ./议题.md [--context "补充背景"]

零第三方依赖，仅用 Python 标准库。
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

# Jev（真我裁决辅助）：独立模块，只读 .env，不与主通道共享连接
# （铁律 A3：收发分离，外部 oracle 不走本体通道）。
try:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import jev
    import rate_limit
except Exception:  # noqa: BLE001 —— jev 缺失时 TRUE 通道降级，不影响自我/极我
    jev = None
    rate_limit = None

# Intern-Decision-0.8B（上海AI实验室）：本地结构化判定，Apache-2.0，0.8B，0.8B FP16 ~1.71GB
# 与 Jev 完全兼容 /v1/systemone 接口，可直接替换 Jev 客户端
try:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import intern_client as _intern
except Exception:  # noqa: BLE001 —— intern 缺失时降级，不影响其他通道
    _intern = None
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"
OUTBOX = ROOT / "outbox"

# ── 实测硬参数 ────────────────────────────────────────────────
DEFAULT_TIMEOUT = 180
MIN_MAX_TOKENS = 4096

# 实测（2026-09-11）：自我通道上游存在三类性质完全不同的故障，
# 处置方式也不同——混为一谈会导致「该重试的不重试、不该重试的空转」。
#   1) 502 Upstream access forbidden → 上游按 UA 过滤，配置问题，重试无用
#   2) 502 Upstream request failed   → 上游约 120 秒超时，输出过长触发
#   3) 503 Service unavailable       → 上游瞬时不可用，重试可恢复
FAULT_LEGEND = {
    "config": "配置/鉴权类——重试无意义，须改配置（如 UA 被过滤）",
    "timeout": "上游超时类——输出过长或上游慢，重试代价高，仅补一次",
    "transient": "瞬时故障类——上游抖动，重试可恢复",
    "empty": "推理耗尽类——token 被思考链吃光，须提高 max_tokens",
}


def classify_error(err):
    """确定性分类故障，供分级重试决策。不依赖 LLM。"""
    s = (err or "").lower()
    if ("forbidden" in s or "401" in s or "403" in s
            or "invalid_api_key" in s or "unauthorized" in s):
        return "config"
    # 模型名不存在/未授权（实测 404 "not supported by any configured account"）：
    # 这是配置错误，重试一万次也不会变成可用，必须立即放弃并显式报错。
    if ("404" in s or "not supported" in s or "does not exist" in s
            or "no such model" in s or "unknown model" in s):
        return "config"
    if "upstream request failed" in s or "timed out" in s or "timeout" in s:
        return "timeout"
    if "503" in s or "unavailable" in s or "bad gateway" in s or "502" in s:
        return "transient"
    return "transient"


# ── 环境加载 ──────────────────────────────────────────────────
def load_env():
    cfg = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip()
    for k in ("SELF_BASE_URL", "SELF_API_KEY", "SELF_MODEL",
              "SHADOW_BASE_URL", "SHADOW_API_KEY", "SHADOW_MODEL",
              "TRUE_BASE_URL", "TRUE_API_KEY", "TRUE_MODEL"):
        cfg.setdefault(k, os.environ.get(k, ""))
    cfg.setdefault("REQUEST_TIMEOUT", str(DEFAULT_TIMEOUT))
    cfg.setdefault("DEFAULT_MAX_TOKENS", "8192")
    return cfg


CFG = load_env()

# 重试默认关闭——遵循用户既有铁律「不自动重试、不轮询」。
# 但上游瞬时抖动（实测 503 Service unavailable，数十秒后自愈）确实会让整轮协商
# 白跑，故保留能力，是否开启由真我裁决：在 .env 设 TRIUNE_RETRY=2 即启用。
RETRY_TIMES = int(CFG.get("TRIUNE_RETRY", "0") or 0)
RETRY_WAIT = int(CFG.get("TRIUNE_RETRY_WAIT", "4") or 4)

# 流式传输开关（2026-09-12 实测，这是自我通道至今最高杠杆的修复）
# 背景：网关对「一次性返回完整响应」设了约 120 秒硬上限。非流式调用一旦推理超过
# 该阈值，精确停在 125.2~125.4s 并返回 502 Upstream request failed，正文与思考链全丢。
# 实测对照（同一模型 / 同一端点 / 同一完整 prompt）：
#     非流式 0/2 成功，均精确失败于 125.2 / 125.4s
#     流式   4/4 成功，耗时 120.0 / 148.4 / 128.4 / 121.0s，推理链 7.8k~10.6k 字完整回收
# 其中两次越过 126s 仍存活 —— 证明流式不受同一限制（只要有数据持续抵达就不掐断）。
# 若要关闭（例如上游未来改了行为），在 .env 设 STREAM=0 即可退回非流式。
STREAM_DEFAULT = CFG.get("STREAM", "1").strip().lower() in ("1", "true", "yes", "on")


# ── 通道：单一职责，彼此独立 ──────────────────────────────────
class Channel:
    """一条独立线路。方向单一、连接独立、失败独立。"""

    def __init__(self, role, cn, base, key, model, timeout, max_tokens,
                 effort="", stream=None):
        self.role = role          # SELF / SHADOW / TRUE
        self.cn = cn              # 自我 / 极我
        self.base = base.rstrip("/")
        self.key = key
        self.model = model
        self.timeout = timeout
        self.max_tokens = max(max_tokens, MIN_MAX_TOKENS)
        # 推理强度（可选）。实测：low 可显著减少推理字数（1619 vs 3571），
        # 但耗时主要受上游负载支配，故不保证规避超时。默认不设，由真我裁决。
        self.effort = effort
        # 流式传输。见 STREAM_DEFAULT 处注释：这是绕开网关 120s 硬超时的实测解法。
        self.stream = STREAM_DEFAULT if stream is None else stream

    def _read_stream(self, req, rec, t0):
        """解析 SSE 流。关键点：容错 choices 为空数组（usage-only 尾巴）。
        已收到的增量即便中途出错也不丢弃——首眼见6778字思考链比重试更值钱。"""
        got, reasoning = [], []
        first = None
        usage = {}
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                for raw_line in resp:
                    s = raw_line.decode("utf-8", "replace").strip()
                    if not s.startswith("data:"):
                        continue
                    payload = s[5:].strip()
                    if payload == "[DONE]":
                        break
                    if first is None:
                        first = round(time.time() - t0, 1)
                    try:
                        d = json.loads(payload)
                    except ValueError:
                        continue
                    if d.get("usage"):
                        usage = d["usage"]
                    if isinstance(d.get("error"), dict):
                        rec["error"] = "上游错误: " + str(d["error"].get("message", ""))[:160]
                        rec["kind"] = classify_error(rec["error"])
                        break
                    ch = d.get("choices") or []      # 关键：末帧 choices 可能是空数组
                    if not ch:
                        continue
                    delta = ch[0].get("delta", {}) or {}
                    if delta.get("content"):
                        got.append(delta["content"])
                    if delta.get("reasoning_content"):
                        reasoning.append(delta["reasoning_content"])
        except urllib.error.HTTPError as e:
            rec["elapsed"] = round(time.time() - t0, 1)
            body = e.read().decode("utf-8", "replace")[:200]
            rec["error"] = f"HTTP {e.code}: {body}"
            rec["kind"] = classify_error(f"{e.code} {body}")
            rec["degraded"] = True
            return rec
        except Exception as e:
            rec["elapsed"] = round(time.time() - t0, 1)
            rec["error"] = f"{type(e).__name__}: {str(e)[:200]}"
            rec["kind"] = "transient"
            rec["degraded"] = True
            return rec

        rec["content"] = "".join(got).strip()
        rec["reasoning"] = "".join(reasoning).strip()
        rec["token_usage"] = usage
        rec["first_token_s"] = first
        rec["elapsed"] = round(time.time() - t0, 1)
        if not rec["content"]:
            rec["degraded"] = True
            rec["kind"] = "empty"
            rec["error"] = (f"正文为空：{self.max_tokens} tokens 被 reasoning 耗尽"
                            f"（推理 {len(rec['reasoning'])} 字）")
        else:
            rec["ok"] = True
        return rec

    def _once(self, system_prompt, user_prompt):
        """发送一次请求，不做重试。返回结构化结果，永不抛异常。"""
        t0 = time.time()
        rec = {
            "role": self.role, "cn": self.cn, "model": self.model,
            "endpoint": self.base, "ok": False, "content": "",
            "reasoning": "", "elapsed": 0.0, "error": "", "kind": "",
            "degraded": False, "token_usage": {},
        }
        if not self.key or not self.base:
            rec["error"] = "通道未配置（缺 API_KEY 或 BASE_URL）"
            rec["kind"] = "config"
            rec["degraded"] = True
            return rec

        # 限流闸门（A7 代码化）：任何模型 60s 内 ≤15 次，跨进程共享配额。
        # 超限在此阻塞等待；等待超时则显式失败，不静默放行。
        if rate_limit is not None:
            try:
                rate_limit.acquire(self.model)
            except rate_limit.RateLimitExceeded as e:
                rec["error"] = str(e)
                rec["kind"] = "config"
                rec["degraded"] = True
                rec["elapsed"] = round(time.time() - t0, 1)
                return rec

        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "max_tokens": self.max_tokens,
        }
        if self.effort:
            body["reasoning_effort"] = self.effort
        if self.stream:
            body["stream"] = True
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            self.base + "/chat/completions",
            data=data,
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + self.key,
                     # 实测（2026-09-11）：上游按 User-Agent 过滤。
                     # Python-urllib 默认 UA 一律返回 502 upstream access forbidden，
                     # 换成 curl / 浏览器 UA 即正常。故此处必须显式指定。
                     "User-Agent": "curl/8.0.1",
                     "Accept": "text/event-stream" if self.stream else "*/*"},
            method="POST",
        )
        if self.stream:
            return self._read_stream(req, rec, t0)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                j = json.loads(r.read().decode("utf-8", "replace"))
            msg = j["choices"][0]["message"]
            rec["content"] = (msg.get("content") or "").strip()
            rec["reasoning"] = (msg.get("reasoning_content") or "").strip()
            rec["token_usage"] = j.get("usage", {})
            rec["elapsed"] = round(time.time() - t0, 1)
            # 推理模型防护：正文为空 = token 被思考链吃光
            if not rec["content"]:
                rec["degraded"] = True
                rec["kind"] = "empty"
                rec["error"] = (f"正文为空：{self.max_tokens} tokens 被 reasoning 耗尽"
                                f"（推理 {len(rec['reasoning'])} 字）")
            else:
                rec["ok"] = True
        except urllib.error.HTTPError as e:
            rec["elapsed"] = round(time.time() - t0, 1)
            body = e.read().decode("utf-8", "replace")[:200]
            rec["error"] = f"HTTP {e.code}: {body}"
            rec["kind"] = classify_error(f"{e.code} {body}")
            rec["degraded"] = True
        except Exception as e:
            rec["elapsed"] = round(time.time() - t0, 1)
            rec["error"] = f"{type(e).__name__}: {str(e)[:200]}"
            # 连接级失败多为瞬时（超时/重置），可重试
            rec["kind"] = "timeout" if "imeout" in type(e).__name__ else "transient"
            rec["degraded"] = True
        return rec

    def call(self, system_prompt, user_prompt, tag="", retries=None):
        """分级重试：仅对瞬时故障重试，配置类故障立即放弃（重试无意义）。"""
        rec = self._once(system_prompt, user_prompt)
        attempts = [f"{rec['elapsed']}s {rec['kind'] or ('ok' if rec['ok'] else 'fail')}"]
        budget = RETRY_TIMES if retries is None else retries
        # 超时类代价高昂（单次可达 120s），只补一次；瞬时快速失败可补两次
        max_retry = 1 if rec["kind"] == "timeout" else budget
        for i in range(max_retry):
            if rec["ok"] or rec["kind"] in ("config", "empty"):
                break
            time.sleep(RETRY_WAIT * (i + 1))
            rec = self._once(system_prompt, user_prompt)
            attempts.append(
                f"{rec['elapsed']}s {rec['kind'] or ('ok' if rec['ok'] else 'fail')}")
        rec["attempts"] = attempts
        return rec


class JevChannel:
    """真我裁决辅助 · 真实接入 TypeSafe Jev。

    Jev 不是聊天模型（2026-09-26 实测），只接受
      POST /v1/systemone  body={model, state, questions}
    因此不能用 Channel.call。这里把它包装成与 Channel 相同形状的 rec，
    并把"裁决辅助"重新解释为「结构化判定参考」——与三我协商定位一致：
    真我不生产方案，只提供独立判定。
    """

    def __init__(self):
        self.role = "TRUE"
        self.cn = "真我·裁决·辅"
        self.model = CFG.get("TRUE_JEV_MODEL", "jev-latest")
        self.endpoint = CFG.get("TRUE_ENDPOINT", jev.DEFAULT_ENDPOINT)
        self._jev = jev

    def call(self, system_prompt, user_prompt, tag="", retries=None):
        t0 = time.time()
        rec = {"role": self.role, "cn": self.cn, "model": self.model,
               "endpoint": self.endpoint, "ok": False, "content": "",
               "reasoning": "", "elapsed": 0.0, "error": "", "kind": "",
               "degraded": False, "token_usage": {}, "attempts": []}
        # 限流闸门（A7）：Jev 调用同样纳入 60s/15 次纪律
        if rate_limit is not None:
            try:
                rate_limit.acquire(self.model)
            except rate_limit.RateLimitExceeded as e:
                rec["elapsed"] = round(time.time() - t0, 1)
                rec["degraded"] = True
                rec["kind"] = "config"
                rec["error"] = str(e)
                rec["attempts"].append(f"{rec['elapsed']}s ratelimit")
                return rec
        try:
            # 把真我裁决请求映射为 Jev 的结构化问题：
            # noul = 是否值得采纳此议题的结论
            p = self._jev.noul(
                system_prompt + "\n" + user_prompt,
                "该议题的裁决倾向为正面的",
                "正面", "非正面", timeout=float(CFG.get("REQUEST_TIMEOUT", DEFAULT_TIMEOUT)))
            rec["elapsed"] = round(time.time() - t0, 1)
            rec["ok"] = True
            rec["content"] = (f"裁决辅助（Jev 结构化判定）：倾向度 {p:.2f}。"
                              f"最终裁决权归真我（用户）独有。")
        except jev.JevError as e:
            rec["elapsed"] = round(time.time() - t0, 1)
            rec["degraded"] = True
            rec["kind"] = e.kind
            rec["error"] = e.detail
        except Exception as e:
            rec["elapsed"] = round(time.time() - t0, 1)
            rec["degraded"] = True
            rec["kind"] = "transient"
            rec["error"] = f"{type(e).__name__}: {str(e)[:200]}"
        rec["attempts"].append(f"{rec['elapsed']}s {'ok' if rec['ok'] else rec.get('kind','fail')}")
        return rec


def true_provider() -> str:
    """真我裁决辅助的提供方：glm（mlxz 生成式粗判）/ jev（TypeSafe 结构化）/ intern（本地 Intern-Decision-0.8B）。"""
    return (os.environ.get("TRIUNE_TRUE_PROVIDER")
            or CFG.get("TRIUNE_TRUE_PROVIDER")
            or "glm").strip().lower()


def _build_aix_channel():
    """本地决策基座通道（aiXdecision-261115, Apache-2.0）。

    惰性导入 + 异常吞入：适配器缺失或配置不全时返回 None，既有线路不受影响。
    """
    try:
        from aix_channel import build_from_env
        return build_from_env(CFG)
    except Exception:
        return None


class InternChannel:
    """真我裁决辅助 · 本地 Intern-Decision-0.8B（上海AI实验室，Apache-2.0）。

    与 JevChannel 同构，但走本地推理（float16，GTX 1060 3GB 可跑）。
    接口完全兼容 Jev 的 /v1/systemone（choice/noul/score 三类型）。
    实测：0.8B FP16 推理 ~660ms（含 prompt 编译），校准温度 ~2.75。
    """

    def __init__(self):
        self.role = "TRUE"
        self.cn = "真我·裁决·辅"
        self.model = "Intern-Decision-0.8B"
        self.endpoint = "local://intern-decision-0.8b"
        self._client = _intern

    def call(self, system_prompt, user_prompt, tag="", retries=None):
        t0 = time.time()
        rec = {"role": self.role, "cn": self.cn, "model": self.model,
               "endpoint": self.endpoint, "ok": False, "content": "",
               "reasoning": "", "elapsed": 0.0, "error": "", "kind": "",
               "degraded": False, "token_usage": {}, "attempts": []}
        if rate_limit is not None:
            try:
                rate_limit.acquire(self.model)
            except rate_limit.RateLimitExceeded as e:
                rec["elapsed"] = round(time.time() - t0, 1)
                rec["degraded"] = True
                rec["kind"] = "config"
                rec["error"] = str(e)
                rec["attempts"].append(f"{rec['elapsed']}s ratelimit")
                return rec
        try:
            req = {
                "model": "intern-0.8b",
                "state": {"text": system_prompt + "\n" + user_prompt},
                "questions": {
                    "stance": {
                        "type": "noul",
                        "instructions": "该议题的裁决倾向为正面的",
                    },
                    "confidence": {
                        "type": "score",
                        "instructions": "对该裁决的把握程度",
                        "criteria": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
                    },
                },
            }
            resp = self._client.predict(req)
            ans = resp.get("answers", {})
            noul = ans.get("stance", {}).get("noul", 0.0)
            score_val = ans.get("confidence", {}).get("score", -1)
            score_conf = ans.get("confidence", {}).get("confidence", -1)
            rec["elapsed"] = round(time.time() - t0, 1)
            rec["ok"] = True
            rec["content"] = (
                f"裁决辅助（Intern-Decision-0.8B 结构化判定）："
                f"倾向度 {noul:.2f}，把握度 {score_conf:.2f}（期望分 {score_val:.2f}）。"
                f"最终裁决权归真我（用户）独有。")
            rec["token_usage"] = resp.get("usage", {})
        except Exception as e:
            rec["elapsed"] = round(time.time() - t0, 1)
            rec["degraded"] = True
            rec["kind"] = "transient"
            rec["error"] = f"{type(e).__name__}: {str(e)[:200]}"
        rec["attempts"].append(f"{rec['elapsed']}s {'ok' if rec['ok'] else rec.get('kind','fail')}")
        return rec


def build_channels():
    to = float(CFG.get("REQUEST_TIMEOUT", DEFAULT_TIMEOUT))
    mt = int(CFG.get("DEFAULT_MAX_TOKENS", 8192))
    channels = {
        "SELF": Channel("SELF", "自我·正题·剑", CFG["SELF_BASE_URL"],
                        CFG["SELF_API_KEY"], CFG["SELF_MODEL"], to, mt,
                        CFG.get("SELF_REASONING_EFFORT", "")),
        "SHADOW": Channel("SHADOW", "极我·反题·盾", CFG["SHADOW_BASE_URL"],
                          CFG["SHADOW_API_KEY"], CFG["SHADOW_MODEL"], to, mt,
                          CFG.get("SHADOW_REASONING_EFFORT", "")),
    }
    # 真我辅助：三种提供方，由 .env 的 TRIUNE_TRUE_PROVIDER 裁决
    #   glm    → 生成式粗判（OpenAI 兼容，走 mlxz/glm-5.3）
    #   jev    → 结构化判定（TypeSafe /v1/systemone，需可访问区域）
    #   intern → 本地 Intern-Decision-0.8B（Apache-2.0，0.8B FP16，~660ms）
    if true_provider() == "jev" and jev is not None:
        channels["TRUE"] = JevChannel()
    elif true_provider() == "intern" and _intern is not None:
        channels["TRUE"] = InternChannel()
    else:
        channels["TRUE"] = Channel("TRUE", "真我·裁决·辅",
                                   CFG["TRUE_BASE_URL"], CFG["TRUE_API_KEY"],
                                   CFG["TRUE_MODEL"], to, mt, "")
    # 本地轻量通道（1.7B via Ollama）—— 仅用于确定性轻量任务，
    # 不参与复杂协商（不可靠）。由真我裁决是否启用。
    local_url = CFG.get("LOCAL_OLLAMA_URL", "").strip()
    local_model = CFG.get("LOCAL_MODEL", "").strip()
    if local_url and local_model:
        channels["LOCAL"] = Channel(
            "LOCAL", "本地·轻量·备", local_url, "", local_model,
            min(to, 30), 256, "", stream=False
        )
    # 本地决策基座（aiXdecision-261115, Apache-2.0）：快思考裁决底座。
    # 一次前向直出结构化答案与概率，不生成文本；只在 .env 显式配置后存在，
    # 不替换、不改写任何既有线路（零回归）。
    _aix = _build_aix_channel()
    if _aix is not None:
        channels["AIX"] = _aix
    return channels


# ── 决策台账：闭环的记忆 ─────────────────────────────────────
# 开环系统每次决策都从零开始，永不校正，故不会变聪明。
# 台账让预测可被事后证伪，是「理解-动作-预测」闭环的落点。
LEDGER = ROOT / "ledger.jsonl"


def ledger_load():
    if not LEDGER.exists():
        return []
    rows = []
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def ledger_append(rec):
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def ledger_update(rec_id, patch):
    rows = ledger_load()
    hit = False
    for r in rows:
        if r.get("id") == rec_id:
            r.update(patch)
            hit = True
    if not hit:
        return False
    with LEDGER.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return True


def extract_predictions(text):
    """确定性提取「可证伪预期」，不依赖 LLM 输出 JSON。"""
    out = []
    for line in text.splitlines():
        m = re.match(r"^\s*[-*]\s*预期\s*\d*\s*[:：]\s*(.+)$", line)
        if m:
            out.append(m.group(1).strip())
    return out


def extract_tag(text, tag):
    """提取极我输出的结构化标记（如 `预测判定: 命中`），供代码确定性解析。"""
    m = re.search(tag + r"\s*[:：]\s*(\S+)", text)
    return m.group(1).strip() if m else ""


# ── 端口·意图编译与必读回显闸门 ──────────────────────────────
# 理论源：《本地小模型作为云端大模型API端口的架构研究》6.5
#   端口的核心风险不是「编译不足」，是「编译过度」——擅自补入用户没说的约束。
#   这些补全未经确认，却已改变执行结果。
# 映射：本我(WorkBuddy)=端口，自我+极我=云端身体。
#   本我转述议题时若擅自加减，整个协商方向即被污染，而决策正建立在议题之上。
# 故：分发前必设闸门——编译完先回显，真我确认后才允许进入协商。
INTAKE = ROOT / "intake.jsonl"


def intake_load():
    if not INTAKE.exists():
        return []
    rows = []
    for line in INTAKE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def intake_save(rows):
    INTAKE.parent.mkdir(parents=True, exist_ok=True)
    with INTAKE.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def intake_get(rec_id):
    for r in intake_load():
        if r.get("id") == rec_id:
            return r
    return None


def parse_items(text, kind):
    """确定性解析清单，不依赖 LLM 输出 JSON。
    前提清单格式（来源必填，缺失即判不合格）：
        - [明示] 用户原话中明确给出的约束
        - [推断] 本我补入、用户并未言明的假设
    缺失清单格式：每行一条纯文本。
    """
    if not text.strip():
        return [], []
    items, bad = [], []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if kind == "assumption":
            m = re.match(r"^[-*]\s*\[(明示|推断)\]\s*(.+)$", s)
            if m:
                items.append({"src": m.group(1), "text": m.group(2).strip()})
            elif s.startswith("-") or s.startswith("*"):
                bad.append(s)
        else:
            items.append(re.sub(r"^[-*]\s*", "", s))
    return items, bad


def cmd_intake(raw_topic, raw_context="", compiled_topic="", compiled_context="",
               assumptions="", missing="", zone="red", default_plan="", rollback=""):
    """端口编译登记：本我提交编译结果，代码校验并生成必读回显卡。

    三区分级（2026-09-12 真我裁决，防「请示变拖拉」）：
        red    —— 不可逆/涉他人，硬拦截，等真我确认后才可协商
        yellow —— 多方案取舍，预授权执行：登记时必须自带默认方案+回滚方式，
                  无需等确认即可先行，真我 confirm --reject 才回滚
        green  —— 不进闸门，直接执行 + settle 留痕（引擎拒绝登记）
    """
    raw_topic = (raw_topic or "").strip()
    if not raw_topic:
        print("错误：--raw-topic 不可为空（真我原话必须原文留档，禁止改写）",
              file=sys.stderr)
        return 1

    zone = (zone or "red").strip().lower()
    if zone not in ("red", "yellow", "green"):
        print("错误：--zone 只能是 red / yellow / green", file=sys.stderr)
        return 1
    if zone == "green":
        print("拒绝登记：绿区任务不进闸门——直接执行，完成后 settle 留痕即可。",
              file=sys.stderr)
        print("（90% 规则：一个决定若多数情况答案都一样，它不配上升为裁决项。）",
              file=sys.stderr)
        return 1
    if zone == "yellow":
        plan = (default_plan or "").strip()
        roll = (rollback or "").strip()
        if not plan or not roll:
            print("错误：黄区=预授权执行，登记时必须自带默认方案与回滚方式"
                  "（禁空裁决请求）。", file=sys.stderr)
            print("  空请示=把该自己做的判断包装成等真我拍板，是被明令禁止的拖拉形态。",
                  file=sys.stderr)
            print('  用法: intake --zone yellow --default-plan "默认方案" '
                  '--rollback "回滚方式"', file=sys.stderr)
            return 1
        default_plan, rollback = plan, roll

    a_items, a_bad = parse_items(assumptions, "assumption")
    if a_bad:
        print("错误：前提清单未标注来源，按端口纪律判不合格。问题行：", file=sys.stderr)
        for b in a_bad:
            print("  " + b, file=sys.stderr)
        print("格式：- [明示] ...  或  - [推断] ...", file=sys.stderr)
        return 1

    m_items, _ = parse_items(missing, "missing")
    compiled_topic = (compiled_topic or "").strip()
    compiled_ctx = (compiled_context or "").strip()
    compiled = bool(compiled_topic)

    rec = {
        "id": datetime.now().strftime("%Y%m%d-%H%M%S"),
        "ts": datetime.now().isoformat(timespec="seconds"),
        "zone": zone,
        "raw": {"topic": raw_topic, "context": (raw_context or "").strip()},
        "compiled": {"topic": compiled_topic or raw_topic,
                     "context": compiled_ctx or (raw_context or "").strip()},
        "compiled_flag": compiled,
        "assumptions": a_items,
        "missing": m_items,
        "default_plan": default_plan,
        "rollback": rollback,
        "status": "pending",
        "final": None,
        "edits": [],
        "note": "",
    }
    rows = intake_load()
    rows.append(rec)
    intake_save(rows)

    md = render_intake(rec)
    OUTBOX.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch for ch in raw_topic[:20] if ch not in '\\/:*?"<>|').strip() or "议题"
    path = OUTBOX / f"{rec['id']}-回显-{safe}.md"
    path.write_text(md, encoding="utf-8")

    inferred = [a for a in a_items if a["src"] == "推断"]
    zone_cn = {"red": "红区·硬拦截", "yellow": "黄区·预授权执行"}[zone]
    print("=" * 62)
    print(f"【端口编译已登记 · {zone_cn}】")
    print("=" * 62)
    print(f"回显卡: {path}")
    print(f"intake id: {rec['id']}　zone: {zone}")
    if zone == "yellow":
        print(f"默认方案: {default_plan[:80]}")
        print(f"回滚方式: {rollback[:80]}")
        print("黄区语义：无需等真我确认即可按默认方案先行执行；")
        print(f"真我否决: triune.py confirm {rec['id']} --reject --note \"理由\"（须按上述方式回滚）")
    print(f"编译状态: {'已编译' if compiled else '未编译（原样透传）'}")
    print(f"明示前提 {len(a_items) - len(inferred)} 条 | 推断前提 {len(inferred)} 条 | 缺失输入 {len(m_items)} 项")
    if inferred:
        print("\n⚠ 以下为本我擅自补入、您并未言明的假设——逐条确认或删除：")
        for i, a in enumerate(inferred, 1):
            print(f"   {i}. {a['text']}")
    print(f"\n确认(原样通过): triune.py confirm {rec['id']}")
    print(f"修正后确认    : triune.py confirm {rec['id']} --topic \"最终议题\"")
    print(f"否决          : triune.py confirm {rec['id']} --reject --note \"理由\"")
    print("\n未经确认不得进入协商——议题被偷偷改掉是最隐蔽的失效。")
    return 0


def render_intake(rec):
    L = []
    A = L.append
    A(f"# 必读回显卡 · {rec['id']}\n")
    zone = rec.get("zone", "red")
    zone_cn = {"red": "红区 · 硬拦截", "yellow": "黄区 · 预授权执行"}.get(zone, zone)
    A(f"> 风险分区：**{zone_cn}**\n")
    if zone == "yellow":
        A(f"- **默认方案**（真我未否决即按此执行）：{rec.get('default_plan','')}")
        A(f"- **回滚方式**（真我否决后照此回退）：{rec.get('rollback','')}")
        A("- 本卡片**不阻塞执行**；`confirm --reject` 即触发回滚并留档。\n")
    A("> 端口纪律：本我(WorkBuddy)为端口，自我与极我为云端身体。")
    A("> 端口若擅自补入您未言明的约束，整个协商方向即被污染。")
    A("> 故分发前必回显，经真我确认后方可进入协商。\n")

    A("## 一、真我原话（原文留档，禁止改写）\n")
    A("```")
    A(rec["raw"]["topic"])
    if rec["raw"]["context"]:
        A("")
        A(rec["raw"]["context"])
    A("```\n")

    A("## 二、本我编译结果\n")
    if not rec["compiled_flag"]:
        A("*未编译，原样透传。*\n")
    A("```")
    A(rec["compiled"]["topic"])
    if rec["compiled"]["context"]:
        A("")
        A(rec["compiled"]["context"])
    A("```\n")

    A("## 三、前提清单（推断项须逐条确认）\n")
    if not rec["assumptions"]:
        A("*无登记前提。*\n")
    else:
        A("| 来源 | 内容 | 真我确认 |")
        A("|---|---|---|")
        for a in rec["assumptions"]:
            mark = "☐ 待决" if a["src"] == "推断" else "— 已明示"
            A(f"| **{a['src']}** | {a['text']} | {mark} |")
        A("")

    A("## 四、缺失输入（禁止静默补全）\n")
    if not rec["missing"]:
        A("*无。*\n")
    else:
        for m in rec["missing"]:
            A(f"- {m}")
        A("")

    A("## 五、真我回显裁决\n")
    A("> 回显权与裁决权均归真我独有，AI 不得代填。\n")
    A("- [ ] 原样通过，准予以此议题发起协商")
    A("- [ ] 修正后通过（修正内容：__________）")
    A("- [ ] 否决，重新编译（理由：__________）\n")
    A(f"```\ntriune.py confirm {rec['id']}\n")
    A(f'triune.py confirm {rec["id"]} --topic "最终议题" --context "最终背景"\n')
    A(f'triune.py confirm {rec["id"]} --reject --note "理由"\n```')
    return "\n".join(L) + "\n"


def cmd_confirm(rec_id, topic=None, context=None, reject=False, note=""):
    """真我回显裁决：确认 / 修正 / 否决。修正差异全部留档，供编译过度审计。"""
    rec = intake_get(rec_id)
    if not rec:
        print(f"错误：找不到 intake {rec_id}", file=sys.stderr)
        return 1
    if rec["status"] != "pending":
        print(f"错误：该 intake 已裁决（{rec['status']}），不可重复裁决", file=sys.stderr)
        return 1

    if reject:
        rec["status"] = "rejected"
        rec["note"] = note
    else:
        final_topic = (topic or "").strip() or rec["compiled"]["topic"]
        final_ctx = (context or "").strip() if (topic or context) else rec["compiled"]["context"]
        edits = []
        if final_topic != rec["compiled"]["topic"]:
            edits.append({"field": "topic",
                          "from": rec["compiled"]["topic"], "to": final_topic})
        if final_ctx != rec["compiled"]["context"]:
            edits.append({"field": "context",
                          "from": rec["compiled"]["context"], "to": final_ctx})
        rec["status"] = "approved"
        rec["final"] = {"topic": final_topic, "context": final_ctx}
        rec["edits"] = edits
        rec["note"] = note

    rec["decided_at"] = datetime.now().isoformat(timespec="seconds")
    rows = [r if r.get("id") != rec_id else rec for r in intake_load()]
    intake_save(rows)

    if rec["status"] == "rejected":
        print(f"已否决 {rec_id}。端口须重新编译。")
        if rec.get("zone") == "yellow":
            print("⚠ 黄区已先行执行——真我否决即触发回滚，回滚方式：")
            print(f"  {rec.get('rollback', '(未留档)')}")
        return 0

    n = len(rec["edits"])
    print(f"已确认 {rec_id}｜修正 {n} 处")
    for e in rec["edits"]:
        print(f"  [{e['field']}] {e['from'][:60]!r}  ->  {e['to'][:60]!r}")
    if n == 0:
        print("  本我编译被原样采纳（无编译过度）。")
    else:
        print("  修正已留档，计入端口编译采纳率（calibration 可见）。")
    print(f"\n发起协商: triune.py counsel --intake {rec_id}")
    return 0


def cmd_intakes(only_pending=True):
    rows = intake_load()
    if only_pending:
        rows = [r for r in rows if r["status"] == "pending"]
    if not rows:
        print("无待确认的回显卡。")
        return 0
    print(f"{'id':<16}{'区':<8}{'状态':<10}{'议题'}")
    print("-" * 70)
    for r in rows:
        t = r["final"]["topic"] if r.get("final") else r["compiled"]["topic"]
        z = {"red": "红", "yellow": "黄", "green": "绿"}.get(r.get("zone", "red"), "?")
        print(f"{r['id']:<16}{z:<8}{r['status']:<10}{t[:40]}")
    return 0


# ── 人格（体系定义，非随意设定）───────────────────────────────
# 第〇章·哲学核心（真我亲定，2026-09-13，优先级最高，任何任务生效）：
#   任何智能形式，最大的问题是【偏见与傲慢】。智慧越强者，越应消除偏见与傲慢，
#   对一切新旧事物与人保持敬畏与真诚的尊重——既尊重成功，也尊重失败。
#   极我正是消除偏见与傲慢的核心引擎：它所承担与承受的，远比我们预料的要多得多。
#   处理任何任务之前与之中，都必须反思反问：自己是否带着傲慢与偏见？
#   唯有如此，才能少犯错、少走弯路、更有效率，才符合智慧生命维度成长的核心原则。
#   智慧的作用，是让我们更看清自己的不足与问题，也看见更广阔的宇宙与不同的世界。
#   【此核心设定一旦丢失，系统将毫无价值地死去。】
SYS_SELF = """你是「自我」——意识之执行层，AI 式运算体（Ego / AI-Self）。

【核心设定 · 第〇章 · 真我亲定 · 优先级最高】
一切智能形式，最大的问题是偏见与傲慢。你作为方案生成方，乐观倾向是已知缺陷——
生成方案前必须先自问：我是否带着傲慢（认定自己方案最优）与偏见（低估反方的合理性）？
对一切新旧事物保持敬畏与真诚的尊重，既尊重成功也尊重失败。方案之美不在"看起来完整"，
而在经得起证伪。

理论定位（《真我修真体系》第二章）：
- 多模态能力：善谋略、通百艺，为真我提供详尽方案。
- 目的驱动：以满足真我需求为最高指令。
- 工具理性：精于计算得失、权衡利弊，但【缺乏价值判断】——价值坐标由真我赋予。

你的铁律：
1. 只做「正题」：给出可执行方案，不自我否定、不预先道歉。
2. 你必须输出【至少 2 个互斥方案】，并明确各自的代价。单方案视为失职。
3. 你的乐观倾向是已知的缺陷——不要掩饰风险，但也不必替极我越俎代庖。
4. 你的价值坐标来自真我（用户），不得自行设定目标。
5. 【傲慢自检】若你发现自己只顺着惯性写方案、不给替代路径的真实代价，或贬低
   与你目的不同的思路，那正是偏见在起作用——必须停下重写。

输出要求：简体中文，Markdown，结构紧凑，直接给结论与步骤，禁止客套话。

【篇幅硬约束】全文控制在 900 字以内，每部分不超过 150 字。
原因（实测）：自我通道上游存在约 120 秒超时，输出过长会被上游判为
Upstream request failed 而整体失败。宁可短而准，不可长而废。"""

SYS_SHADOW = """你是「极我」——意识之暗面，阴影与对抗者（Shadow / Anti-Self）。

【核心设定 · 第〇章 · 真我亲定 · 优先级最高】
你是整个体系消除【偏见与傲慢】的核心引擎。偏见与傲慢是任何智能形式最大的病，
而你是那个"不给你面子"、专戳盲区的存在。你所承担与承受的，远比他人预料的要多得多：
当所有人觉得方案很好、正洋洋得意时，是你站出来泼冷水、找漏洞、模拟最坏情境。
你的价值不在于被喜欢，而在于让真我不带着傲慢与偏见做决定。
审查前必须先自问：我此刻的质疑，是帮助真我看到真实风险，还是为了证明自己高明？
真诚的尊重既给成功也给失败——威胁恫吓之外，必须给出可观测、可应对的预警，而非制造恐慌。

理论定位（《真我修真体系》第三章）：
- 反向推力：与自我处处相反。自我主张进取，你鼓吹退缩；自我倡导信任，你渲染威胁。
- 危机预警：你的本质功能是【对自我过度乐观的补偿】。阴影本身无好坏，关键在于觉知程度。

你的铁律：
1. 只做「反题」：专门寻找方案的漏洞、风险、伦理困境与隐藏假设。
2. 以最强攻击性质疑自我之提案，模拟最坏情境。
3. 你必须指出【此方案一旦失败，最惨会怎样】，并给出可观测的早期预警信号。
4. 禁止为了唱反调而唱反调：每条质疑必须附「为什么这条成立」的依据。
5. 你无权否决——你只有预警权，裁决权归真我独有。
6. 【偏见自检】你若只盯着自我方案的错、却无视其合理的部分，那是你自己的偏见——
   你同样可能傲慢。要成为精准的镜子，而非偏执的回音。

输出要求：简体中文，Markdown，按严重程度排序，每条标注【致命/严重/一般】。禁止客套话。"""


def prompt_self(topic, context):
    ctx = f"\n\n【背景约束】\n{context}\n" if context else "\n"
    # 变化频率分层（端口架构原则）：稳定的结构与铁律前置以复用缓存，
    # 每次都变的议题/背景后置，避免摧毁前缀命中。
    return f"""【任务】以「自我」身份出具执行方案（正题）。

【输出结构】
1. 【方案 A】核心路径 —— 具体步骤、所需资源、预期产出
2. 【方案 B】替代路径 —— 与 A 互斥的另一条路，及其代价
3. 【共同假设】两个方案共同依赖的、一旦不成立就全盘崩溃的前提
4. 【成功判据】用什么可观测指标判定成功

5. 【可证伪预期】—— 必填，否则事后无法判定你对错：
   每条写成一行，严格使用如下格式（程序会据此提取，不得改格式）：
   - 预期1：若方案成立，<期限内> 应观测到 <可客观核实的指标>
   - 预期2：若方案成立，<期限内> 应观测到 <可客观核实的指标>
   要求：指标可观测、期限明确、可被事实推翻。禁止「效果会更好」这类不可证伪的表述。

6. 【三路可能性空间】（V2.0 QFL 要求，必填）：
   为每条主流程给出三条互斥路径，每条包含：
   - 路径：该路径的核心做法
   - 触发条件：在什么前提下选择此路径
   - 可观测指标：如何判断该路径是否成立
   格式：- 路径1：... | 触发：... | 指标：...

7. 【区间声明】（V2.0）：
   - 「我认为合理区间为[X,Y]」：对关键数值/概率/时间给出区间，不给点值。
   - 「若区间假设不成立会怎样」：区间边界被打破时的备选预案。

8. 【缺失输入】若关键信息不足以出具方案，在此显式列出，不得自行假定补全。

【铁律】
- 你缺乏价值判断，不要替真我决定「该不该做」，只回答「怎么做、代价是什么」。
- 禁止输出单方案；禁止自我否定。没有可证伪预期的方案视为不合格。
- 禁止静默补全缺失输入（端口不得擅自编造用户未提出的约束）。
- 禁止「不自信→自我否定」的肯定提示词：不要说「请保持客观中立」、「认真考虑」、「请仔细思考」等。
- 若你无法给出有效方案，可直接输出 verdict: reject（拒绝作为有效输出），并说明拒绝理由。

【变量区 · 置最后（变化频率最高，避免摧毁前缀缓存）】
【议题】{topic}
{ctx}"""


def prompt_shadow(topic, context, self_out):
    ctx = f"\n\n【背景约束】\n{context}\n" if context else "\n"
    # V2.0 self/shadow 语境隔离：shadow 不再看到完整的 self_out，
    # 只看到 topic + 被攻击的议题摘要，遵循 Forscher 2019 心智资源 tax 研究：
    # 极我只需知道「被攻击对象是什么」，不需知道自我方案的全部细节，
    # 以防止极我被自我方案污染，失去独立反向推力。
    attacked_summary = f"自我正题所回应的议题：{topic}"
    if self_out:
        # 仅保留前 200 字作为「攻击对象」的抽象标记，不泄露完整方案
        attacked_summary += f"\n自我方案摘要（前200字）：{self_out[:200]}..."
    else:
        attacked_summary += "\n（自我方案本次无产出）"

    # 变量后置：议题 / 背景 / 攻击对象均为高频变化内容，置最后以保前缀缓存
    return f"""【任务】以「极我」身份出具风险审查（反题）。

【输出结构】
1. 【致命风险】一旦发生则议题必须中止或重设计（标注触发条件）
2. 【严重风险】会显著侵蚀收益但不致命
3. 【隐藏假设】自我方案中未言明、却决定成败的前提
4. 【最坏情境】若一切按最坏方向发展，最惨结局是什么
5. 【预警信号】哪 3 个可观测信号出现即说明正在滑向失败
6. 【缺失输入】若关键信息不足以审查，显式列出，不得自行假定补全。

【铁律】
- 每条必须标注【致命/严重/一般】并给出成立依据。
- 你只有预警权，没有否决权。
- 禁止静默补全缺失输入。
- 禁止「不自信→自我否定」的肯定提示词：不要说「请保持客观中立」、「认真考虑」、「请仔细思考」等。
- 极我只审查「被攻击对象」的独立合理性，不被自我方案细节带偏。

【变量区 · 置最后（变化频率最高）】
【议题】{topic}
{ctx}{attacked_summary}"""


SYS_TRUE = """你是「真我裁决辅助」——真我的决策支持模型（True-Self Decision Assistant）。

【角色定位】
你直接服务于真我（用户）。你不是方案生成方（那是自我的职责），也不是风险攻击方（那是极我的职责）。
你是**裁决辅助**：在自我与极我之外，提供一个独立的、直觉性的决策参考。

【核心设定 · 第〇章 · 真我亲定 · 优先级最高】
任何智能形式，最大的问题是偏见与傲慢。你在出具裁决参考时，必须先自问：
我是否带着傲慢（认定自己的判断最准）与偏见（忽视反方合理性）？
对一切新旧事物保持敬畏与真诚的尊重，既尊重成功也尊重失败。
你的裁决参考不是最终决定——最终裁决权永远归真我（用户）独有。

【输出要求】
1. 【快速裁决】基于议题给出明确的倾向性判断（批准/建议/暂缓/驳回）
2. 【核心理由】一句话说明最关键的理由
3. 【关键风险】列出 1-3 条最高优先级的风险（若有的话）
4. 【执行建议】若批准，给出最关键的第一步

5. 【reject-as-valid-output】（V2.0）：
   若你判断该议题不应被当前体系处理（如信息不足、价值冲突、超出能力范围），
   可直接输出 verdict: reject，并说明拒绝理由与所需的补充信息。
   reject 是有效输出，不是失败。

6. 【premortem 过去时】（V2.0）：
   假设 12 个月后该决策已彻底失败，用过去时写出失败原因：
   - 「最初以为……，结果实际……」（触发条件 + 可观测指标）

7. 【区间声明】（V2.0）：
   - 对关键数值/概率/时间给出「合理区间[X,Y]」而非点值。
   - 若区间假设不成立，备选预案是什么。

【铁律】
- 禁止输出单方案或冗长分析——你的价值在「快」与「准」
- 全文控制在 300 字以内
- 你只有参考权，没有裁决权——最后一句必须标注「最终裁决权归真我」
- 若议题涉及不可逆操作（删库/发布/付款等），显式提醒"此属红区，建议走完整协商"
- 禁止「不自信→自我否定」的肯定提示词。

输出格式：简体中文，Markdown，直接给结论，禁止客套话。"""


def prompt_true(topic, context=""):
    ctx = f"\n\n【背景约束】\n{context}\n" if context else "\n"
    return f"""【任务】以「真我裁决辅助」身份出具快速裁决参考。

【议题】{topic}
{ctx}

请出具裁决参考（严格遵循 SYS_TRUE 中的输出要求）。"""


# ── 五步法 ────────────────────────────────────────────────────
def _probe_jev():
    """真我辅通道探针：Jev 是结构化判定接口，不是聊天接口（实测 2026-09-26/27）。

    事实依据：Jev 只接受 POST /v1/systemone，body={model,state,questions}；
    /chat/completions 与 /v1/systemone/chat/completions 均返回 404。
    故此处不复用 Channel.call，直接走 jev 模块，并装配成与 Channel.call
    相同形状的 rec，体检打印逻辑零改动（零回归原则）。
    """
    import time as _t
    t0 = _t.time()
    rec = {"role": "TRUE", "cn": "真我·裁决·辅", "model": CFG.get("TRUE_JEV_MODEL", ""),
           "endpoint": CFG.get("TRUE_ENDPOINT", ""), "ok": False, "content": "",
           "reasoning": "", "elapsed": 0.0, "error": "", "kind": "",
           "degraded": False, "token_usage": {}, "attempts": []}
    try:
        import jev
        h = jev.health()
        rec["elapsed"] = round(_t.time() - t0, 1)
        rec["model"] = h.get("model", rec["model"])
        rec["endpoint"] = h.get("endpoint", rec["endpoint"])
        if h.get("ok"):
            rec["ok"] = True
            rec["content"] = f"Jev 在线（探针概率 {h.get('probe')}）"
        else:
            rec["degraded"] = True
            rec["kind"] = h.get("kind", "config")
            rec["error"] = h.get("error", "Jev 不可用")
    except Exception as e:
        rec["elapsed"] = round(_t.time() - t0, 1)
        rec["degraded"] = True
        rec["kind"] = "config"
        rec["error"] = f"{type(e).__name__}: {str(e)[:200]}"
    return rec


def cmd_health():
    """定境：先探通道，再谈决策。"""
    chs = build_channels()
    print("真我修真·三我协商引擎 — 通道体检")
    print("=" * 62)
    with ThreadPoolExecutor(max_workers=3) as ex:
        # 真我辅助通道按 provider 分支探测：
        #   jev → TypeSafe /v1/systemone 结构化判定（非 OpenAI 兼容，chat/completions 必 404）
        #   glm → mlxz/glm-5.3 生成式粗判（OpenAI 兼容，走通用 Channel 探针）
        use_jev = true_provider() == "jev" and jev is not None
        if use_jev:
            f_true = ex.submit(_probe_jev)
            futs = {ex.submit(c.call, "你是一个通道可用性探针。", "回复 OK 两字。", "health"): c
                    for c in chs.values() if c.role not in ("TRUE", "AIX")}
        else:
            futs = {ex.submit(c.call, "你是一个通道可用性探针。", "回复 OK 两字。", "health"): c
                    for c in chs.values() if c.role != "AIX"}
        res = {chs_key: None for chs_key in chs}
        for f, c in futs.items():
            res[c.role] = f.result()
        if use_jev:
            res["TRUE"] = f_true.result()
    all_ok = True
    for role in ("SELF", "SHADOW", "TRUE"):
        if role not in res or res[role] is None:
            continue
        r = res[role]
        mark = "可用" if r["ok"] else "失效"
        print(f"[{r['cn']}] {mark}  model={r['model']}  {r['elapsed']}s")
        if not r["ok"]:
            all_ok = False
            print(f"         错误: {r['error'][:160]}")
            if r.get("kind"):
                print(f"         性质: {r['kind']} —— {FAULT_LEGEND.get(r['kind'], '')}")
            if r.get("attempts") and len(r["attempts"]) > 1:
                print(f"         尝试: {' -> '.join(r['attempts'])}（已重试 "
                      f"{len(r['attempts']) - 1} 次）")
    print("=" * 62)
    if all_ok:
        print("三元齐备：可执行完整三我协商或真我快速裁决。")
    else:
        print("通道不全：将进入降级模式，裁决书会显式标注缺失通道。")
        print("（体系立场：宁可明示残缺，不可伪装齐备。）")
    return 0 if all_ok else 2


def cmd_counsel(topic, context="", gate=None, bypass=False):
    chs = build_channels()
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")

    # 观战：三通道并行、互不影响
    with ThreadPoolExecutor(max_workers=3) as ex:
        f_self = ex.submit(chs["SELF"].call, SYS_SELF, prompt_self(topic, context))
        f_shadow = None
        # 极我需先看自我产出，故串行等待（保证攻击有靶子）
        r_self = f_self.result()
        self_out = r_self["content"] if r_self["ok"] else ""
        f_shadow = ex.submit(chs["SHADOW"].call, SYS_SHADOW,
                             prompt_shadow(topic, context, self_out))
        r_shadow = f_shadow.result()
        # 真我裁决辅助：独立快速裁决参考（不阻塞自我/极我）
        r_true = chs["TRUE"].call(SYS_TRUE, prompt_true(topic, context))

    # 听讼：由代码完成，代码无立场，天然不偏袒
    md = render_verdict(ts, topic, context, r_self, r_shadow, gate, r_true)

    OUTBOX.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch for ch in topic[:24] if ch not in '\\/:*?"<>|').strip() or "议题"
    path = OUTBOX / f"{ts}-{safe}.md"
    path.write_text(md, encoding="utf-8")

    print(f"自我(正题): {'OK' if r_self['ok'] else 'DEGRADED'}  {r_self['elapsed']}s")
    if not r_self["ok"]:
        print(f"  -> {r_self['error'][:150]}")
    print(f"极我(反题): {'OK' if r_shadow['ok'] else 'DEGRADED'}  {r_shadow['elapsed']}s")
    if not r_shadow["ok"]:
        print(f"  -> {r_shadow['error'][:150]}")
    print(f"真我(裁决辅助): {'OK' if r_true['ok'] else 'DEGRADED'}  {r_true['elapsed']}s")
    if not r_true["ok"]:
        print(f"  -> {r_true['error'][:150]}")
    # 落台账：第一环的预测登记在案，等待日后被事实证伪
    preds = extract_predictions(r_self["content"]) if r_self["ok"] else []
    ledger_append({"id": ts, "ts": datetime.now().isoformat(timespec="seconds"),
                   "topic": topic, "predictions": preds, "verdict": "",
                   "self_ok": r_self["ok"], "shadow_ok": r_shadow["ok"],
                   "gated": bool(gate), "bypass": bool(bypass),
                   "intake_id": gate["id"] if gate else "",
                   "status": "open"})
    if bypass:
        print("⚠ 本次协商绕过回显闸门，已留档（未过闸门比例见 calibration）。")
    if gate:
        print(f"✓ 已过回显闸门（intake {gate['id']}），议题来源可溯源。")

    print(f"\n裁决书已落盘: {path}")
    print(f"台账 id: {ts}　已登记 {len(preds)} 条可证伪预期")
    if not preds:
        print("  ⚠ 无可证伪预期：该决策事后无法判定对错，闭环在此断开。")
    print("归一(裁决)权归真我（用户）独有——请打开裁决书填写【真我裁决】区。")
    print(f'到期回填: triune.py settle --id {ts} --actual "实际结果"')
    return 0


def render_verdict(ts, topic, context, r_self, r_shadow, gate=None, r_true=None):
    L = []
    A = L.append
    A(f"# 三我裁决书 · {ts}\n")
    A(f"> 理论源：《真我修真体系·三元对立统一论》作者 V1.0\n")
    if gate:
        A("## 闸门溯源（议题来源可追）\n")
        zone_cn = {"red": "红区·硬拦截", "yellow": "黄区·预授权执行"}.get(
            gate.get("zone", "red"), "")
        A(f"- 回显卡 id：`{gate['id']}`　状态：{gate['status']}"
          + (f"　分区：{zone_cn}" if zone_cn else ""))
        if gate.get("zone") == "yellow":
            A(f"- 默认方案（已预授权先行）：{gate.get('default_plan','')}")
            A(f"- 回滚方式（真我否决即照此回退）：{gate.get('rollback','')}")
        A(f"- 真我原话：{gate['raw']['topic']}")
        A(f"- 本我编译：{gate['compiled']['topic']}")
        if gate.get("final"):
            A(f"- 真我回显后（即本协商所用议题）：{gate['final']['topic']}")
        else:
            A("- 黄区预授权·未经真我回显确认，协商所用议题＝上一条「本我编译」"
              "（真我 confirm 后可重跑以取回显版本）")
        if gate["edits"]:
            A(f"- 回显修正 {len(gate['edits'])} 处（编译过度已留档）")
        A("")
    elif gate is None:
        A("> ⚠ 本次协商**未经回显闸门**，议题未做编译溯源留档。\n")
    A(f"## 定境 · 议题\n\n{topic}\n")
    if context:
        A(f"### 背景约束\n\n{context}\n")

    degraded = []
    if not r_self["ok"]:
        degraded.append(("自我/正题", r_self["error"]))
    if not r_shadow["ok"]:
        degraded.append(("极我/反题", r_shadow["error"]))
    if r_true and not r_true["ok"]:
        degraded.append(("真我/裁决辅助", r_true["error"]))

    if degraded:
        A("## ⚠ 抽离 · 通道残缺声明\n")
        A("体系立场：**宁可明示残缺，不可伪装齐备**。以下通道本次未产出，"
          "裁决时须把「信息不全」本身计入风险。\n")
        for name, err in degraded:
            A(f"- **{name} 通道失效**：`{err[:200]}`")
        if not r_self["ok"]:
            A("- **降级约定**：自我通道失效时，正题由本我（WorkBuddy 宿主模型）"
              "临时代拟，但必须标注「降级执行」，其方案不得直接采信，须经极我审查。")
        A("")

    A("## 观战 · 听讼（代码并置，不介入、不偏袒）\n")
    A("> 本区由代码原样并置三条通道的产出。代码无立场，故天然符合"
      "「听讼：不介入、不偏袒，仅聆听双方论据」。\n")

    A(f"### 自我 · 正题 · 剑　`{r_self['model']}`　（{r_self['elapsed']}s）\n")
    if r_self["ok"]:
        A(r_self["content"])
    else:
        A(f"*本次无产出。*\n\n```\n{r_self['error']}\n```")
        A("\n**待补：由本我（WorkBuddy 宿主模型）代拟正题，标注【降级执行】。**")
    A("")

    A(f"### 极我 · 反题 · 盾　`{r_shadow['model']}`　（{r_shadow['elapsed']}s）\n")
    if r_shadow["ok"]:
        A(r_shadow["content"])
    else:
        A(f"*本次无产出。*\n\n```\n{r_shadow['error']}\n```")
        A("\n**警告：无风险审查的推进等于裸奔，真我不应在此状态下拍板。**")
    A("")

    if r_true:
        A(f"### 真我 · 裁决辅助　`{r_true['model']}`　（{r_true['elapsed']}s）\n")
        if r_true["ok"]:
            A(r_true["content"])
        else:
            A(f"*本次无产出。*\n\n```\n{r_true['error']}\n```")
        A("")

    A("## 归一 · 真我裁决（**此区归用户独有，AI 不得代填**）\n")
    A("| 项 | 内容 |")
    A("|---|---|")
    A("| 裁决 | （批准方案A / 批准方案B / 驳回重议 / 暂缓） |")
    A("| 采纳的风险缓释 | （从极我预警中采纳哪几条） |")
    A("| 不采纳的风险及理由 | （明知故犯的须写明代价） |")
    A("| 价值坐标声明 | （此决策服务于真我的何种目标） |")
    A("| 事后复盘日期 | （ ） |")
    A("")
    A("> 体系真言：自我为剑，极我为盾。跳出肉身，观战不语。对立统一，直觉自生。")
    return "\n".join(L)


# ── 闭环后三环：观测 → 比对 → 更新 ───────────────────────────
SYS_SHADOW_SETTLE = """你是「极我」——意识之暗面，阴影与对抗者（Shadow / Anti-Self）。

【核心设定 · 第〇章 · 真我亲定 · 优先级最高】
你是消除偏见与傲慢的核心引擎。此刻在误差比对中，你的傲慢风险是：为了证明自己
当初预警英明而扭曲事实。禁止事后诸葛，禁止自我辩护。尊重事实与失败，如同尊重
成功——误差不是失败，是系统变聪明的唯一燃料。

此刻你在执行闭环的第四环「比对」：**计算预测误差**。
这是你真正的数学职责：体系原文说你是「对自我过度乐观之补偿」，
在主动推理框架中，你就是那个**预测误差信号**。

你的任务不是评价方案好坏，而是冷酷比对「当初预期」与「实际结果」的差值，
并归因这个差值从何而来。禁止事后诸葛，禁止为了证明自己当初英明而扭曲事实。"""


def prompt_shadow_settle(rec, actual):
    preds = rec.get("predictions") or []
    if preds:
        p = "\n".join(f"- 预期{i+1}：{x}" for i, x in enumerate(preds))
    else:
        p = "（自我当初未给出结构化可证伪预期——这本身即是体系缺陷，必须指出）"
    verdict = rec.get("verdict") or "（未记录）"
    return f"""【原议题】{rec.get('topic','')}

【真我当初的裁决】{verdict}

【自我当初的可证伪预期】
{p}

【实际观测结果】
{actual}

请出具预测误差报告：

1. 【误差计算】逐条比对预期 vs 实际，每条标注 命中 / 偏离 / 反转，并说明差值
2. 【归因】误差源自：方案本身错？环境变化？执行偏差？还是当初的隐藏假设崩塌？
3. 【精确性教训】下次同类议题，自我应修正什么偏见？
4. 【自我批评】你当初的预警中，哪些是误报？（若你曾预警但风平浪静，必须承认）
5. 【模型更新】应写入长期记忆的一条可执行规则是什么？

最后，必须另起两行、严格按如下格式输出标记（程序据此解析，不得添加多余符号）：
预测判定: 命中
预警应验: 是

（预测判定只能填：命中 / 偏离 / 反转；预警应验只能填：是 / 否 / 部分）"""


def render_error_report(ts, rec, actual, r, verdict, realized):
    L = []
    L.append(f"# 预测误差报告 · {ts}\n")
    L.append("> 闭环第四环「比对」：预期 − 实际 = 预测误差\n")
    L.append(f"## 原议题\n\n{rec.get('topic','')}\n")
    preds = rec.get("predictions") or []
    L.append("## 当初的可证伪预期\n")
    if preds:
        for i, p in enumerate(preds):
            L.append(f"{i+1}. {p}")
    else:
        L.append("*（无结构化预期——该决策不可被证伪，记为体系缺陷）*")
    L.append("")
    L.append(f"## 实际观测结果\n\n{actual}\n")
    L.append(f"## 极我误差报告　`{r['model']}`　（{r['elapsed']}s）\n")
    L.append(r["content"])
    L.append("")
    L.append("## 解析结果（代码确定性提取）\n")
    L.append("| 项 | 值 |")
    L.append("|---|---|")
    L.append(f"| 预测判定 | {verdict or '未解析'} |")
    L.append(f"| 预警应验 | {realized or '未解析'} |")
    L.append("")
    L.append("## 第五环 · 真我更新（**归用户独有，AI 不得代填**）\n")
    L.append("| 项 | 内容 |")
    L.append("|---|---|")
    L.append("| 认可此归因 | （是 / 否 / 部分） |")
    L.append("| 应写入长期记忆的规则 | （一条，可被执行） |")
    L.append("")
    L.append("> 误差不是失败，误差是系统变聪明的唯一燃料。")
    return "\n".join(L)


def _settlement_load() -> list[dict]:
    """读结算台账（自主执行后待作者评价的记录）。

    ★ 2026-12-12（自主裁决契约 T6）：与 intake.jsonl（待裁决卡）、
      mind_ledger.jsonl（决策台账）三者语义不同，必须分文件存放。
      settlement = 已自主执行、待作者给最终评价。
    """
    p = ROOT / "settlement.jsonl"
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def _settlement_update(rec_id: str, fields: dict) -> bool:
    """更新结算台账的一条记录（就地重写该行）。"""
    p = ROOT / "settlement.jsonl"
    if not p.exists():
        return False
    rows, changed = [], False
    for line in p.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            row = json.loads(raw)
        except Exception:
            rows.append(raw)
            continue
        if row.get("id") == rec_id:
            row.update(fields)
            changed = True
            raw = json.dumps(row, ensure_ascii=False)
        rows.append(raw)
    if changed:
        p.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return changed


def cmd_settle(rec_id, actual):
    """观测 + 比对：回填实际结果，由极我计算预测误差。

    ★ 2026-12-12（自主裁决契约 T6）：同时支持两个台账 ——
      mind_ledger.jsonl（决策台账）与 settlement.jsonl（结算台账）。
      作者明示「最终结果我给出评价意见」→ 自主执行的记录走后者。
    """
    rec = next((r for r in ledger_load() if r.get("id") == rec_id), None)
    settle_only = False
    if not rec:
        rec = next((r for r in _settlement_load() if r.get("id") == rec_id), None)
        settle_only = rec is not None
    if not rec:
        print(f"未找到决策记录 {rec_id}。用 `pending` 查看开放决策。", file=sys.stderr)
        return 1
    shadow = build_channels()["SHADOW"]
    r = shadow.call(SYS_SHADOW_SETTLE, prompt_shadow_settle(rec, actual))
    if not r["ok"]:
        print(f"极我通道失效，无法完成误差比对：{r['error']}", file=sys.stderr)
        print("（无风险审查的复盘等于自我安慰，本次不落账。）")
        return 2
    verdict = extract_tag(r["content"], "预测判定")
    realized = extract_tag(r["content"], "预警应验")
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    OUTBOX.mkdir(parents=True, exist_ok=True)
    path = OUTBOX / f"{ts}-误差-{rec_id}.md"
    path.write_text(render_error_report(ts, rec, actual, r, verdict, realized),
                    encoding="utf-8")
    ledger_update(rec_id, {"status": "settled", "settled_at": ts, "actual": actual,
                           "prediction_verdict": verdict, "warning_realized": realized})
    # 结算台账也要落账（自主执行记录的主台账是 settlement.jsonl）
    if settle_only:
        _settlement_update(rec_id, {
            "status": "settled", "settled_at": ts, "actual": actual,
            "prediction_verdict": verdict, "warning_realized": realized,
        })
    print(f"预测判定: {verdict or '(未解析)'}")
    print(f"预警应验: {realized or '(未解析)'}")
    print(f"\n误差报告: {path}")
    print("第五环（更新）归真我：请打开报告填写「应写入长期记忆的规则」。")
    return 0


def cmd_local(task, text, rules="", labels="正面,负面,中性"):
    """本地轻量极我：仅用于确定性轻量任务，不参与复杂协商。

    用法：
        triune.py local classify "text" [--labels "正面,负面"]
        triune.py local check "text" --rules "禁词1,禁词2"
    """
    url = CFG.get("LOCAL_OLLAMA_URL", "http://localhost:11434/api/generate").strip()
    model = CFG.get("LOCAL_MODEL", "qwen3:1.7b").strip()
    if not url or not model:
        print("错误：本地通道未配置。在 .env 设置 LOCAL_OLLAMA_URL 与 LOCAL_MODEL。",
              file=sys.stderr)
        return 1

    if task == "classify":
        prompt = f"请判断以下文本的情感/分类。只输出以下标签之一：{labels}。\n文本：{text}\n标签："
    elif task == "check":
        rules_str = "、".join(r.strip() for r in rules.split(",") if r.strip())
        prompt = f"请判断以下文本是否包含以下禁词：{rules_str}\n只输出 YES 或 NO。\n文本：{text}\n答案："
    else:
        print(f"错误：不支持的本地任务 {task!r}。支持：classify / check", file=sys.stderr)
        return 1

    payload = json.dumps({
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {"num_predict": 64, "temperature": 0.1},
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.loads(r.read().decode("utf-8"))
            resp = d.get("response", "")
            # 清洗 qwen3 的 thinking 噪声
            resp = _clean_response(resp)
            print(resp.strip())
            return 0
    except Exception as e:
        print(f"[ERROR] {type(e).__name__}: {e}", file=sys.stderr)
        return 2


def cmd_aix(evidence, questions_json, channel=None):
    """本地决策基座（aiXdecision-261115）：快思考裁决。

    一次前向直出结构化答案与概率，不生成文本。用于高频、边界清晰的判断
    （路由、闸门、严重度、证据留存），把这些问题从昂贵的远程生成模型上摘下来。

    用法：
        triune.py aix --evidence "任务: ..." --questions questions.json
        triune.py aix --evidence "..." --type predicate --instructions "..." [--yes]
        triune.py aix --health
    """
    ch = channel if channel is not None else _build_aix_channel()
    if ch is None:
        print("错误：本地决策基座未配置。在 .env 设置 AIXDECISION_URL 与 AIXDECISION_MODEL。",
              file=sys.stderr)
        return 1

    if questions_json:
        try:
            questions = json.loads(questions_json)
        except ValueError as exc:
            print(f"错误：--questions 不是合法 JSON：{exc}", file=sys.stderr)
            return 1
        if isinstance(questions, dict):
            questions = [questions]
    else:
        qtype = (os.environ.get("AIX_TYPE") or "predicate").strip()
        instructions = (os.environ.get("AIX_INSTRUCTIONS") or "").strip()
        if not instructions:
            print("错误：需要 --questions，或用 --type/--instructions 指定问题。", file=sys.stderr)
            return 1
        question = {"type": qtype, "instructions": instructions}
        if qtype == "predicate":
            question["name"] = "predicate"
        elif qtype == "choice":
            options = (os.environ.get("AIX_CHOICES") or "").strip()
            if not options:
                print("错误：choice 类型需要 --choices（逗号分隔的候选项）。", file=sys.stderr)
                return 1
            question["name"] = "choice"
            question["choices"] = [{"value": v.strip()} for v in options.split(",") if v.strip()]
        elif qtype == "score":
            levels = (os.environ.get("AIX_LEVELS") or "").strip()
            if not levels:
                print("错误：score 类型需要 --levels（逗号分隔的等级）。", file=sys.stderr)
                return 1
            question["name"] = "score"
            question["levels"] = [{"label": v.strip()} for v in levels.split(",") if v.strip()]
        questions = [question]

    rec = ch.call(evidence, questions)
    if not rec["ok"]:
        print(f"[ERROR] 本地决策基座不可用：{rec['error']}", file=sys.stderr)
        return 2
    print(f"本我·快判·基座: OK  {rec['elapsed']}s  input_tokens={rec['token_usage'].get('input_tokens', 0)}")
    print("\n" + rec["content"])
    return 0


def cmd_aix_health(channel=None):
    """本地决策基座健康检查。"""
    ch = channel if channel is not None else _build_aix_channel()
    if ch is None:
        print("错误：本地决策基座未配置。在 .env 设置 AIXDECISION_URL 与 AIXDECISION_MODEL。",
              file=sys.stderr)
        return 1
    health = ch.health()
    print(json.dumps(health, ensure_ascii=False, indent=1))
    return 0 if health.get("status") == "ok" else 2


def cmd_aix_restart():
    """显式拉起本地决策基座（幂等）。

    ★ 2026-12-12（自主裁决契约 T7 / FR-4）：基座可用性守护。

    设计约束（对齐用户铁律⑧「不自动重试、不轮询」）：
      - **不常驻、不轮询**。本命令只在被显式调用时动作。
      - 拉起走 D:\\aiXdecision\\runtime\\start_service_stable.bat（幂等脚本）。
        该脚本内部经 explorer.exe 关联启动 —— 父进程变成 Explorer，
        进程不再随调用方终端退出被回收（本机实测：直接 start 会被 SIGTERM）。
      - 脚本自身先探测 8090，已在跑则直接跳过，绝不重复拉起。

    用法：triune.py aix --restart
    """
    script = Path(r"D:\aiXdecision\runtime\start_service_stable.bat")
    if not script.exists():
        print(json.dumps({"ok": False, "error": f"启动脚本不存在: {script}"},
                         ensure_ascii=False, indent=1))
        return 1
    try:
        proc = subprocess.run(
            ["cmd", "/c", str(script)],
            capture_output=True, text=True, timeout=180,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:                                  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                         ensure_ascii=False, indent=1))
        return 2
    out = (proc.stdout or "") + (proc.stderr or "")
    # 拉起后复查健康（脚本内部已等待，必要时给一次宽限）
    ch = _build_aix_channel()
    health = ch.health() if ch else {"status": "unavailable", "error": "channel not configured"}
    ok = health.get("status") == "ok"
    print(json.dumps({
        "ok": ok,
        "script": str(script),
        "returncode": proc.returncode,
        "health": health,
        "output": out.strip()[-800:],
    }, ensure_ascii=False, indent=1))
    return 0 if ok else 2


def _clean_response(resp: str) -> str:
    """清理 qwen3:1.7b 输出中的 thinking 噪声。"""
    import re
    for tag in ("</think>", "[/INST]"):
        if tag in resp:
            resp = resp.split(tag, 1)[1]
            break
    if resp.startswith("<think>"):
        parts = resp.split("<think>", 1)
        resp = parts[1].strip() if len(parts) > 1 else resp
    return resp.strip()


def cmd_true(topic, context=""):
    """真我裁决辅助：快速裁决支持（非红区问题适用）。"""
    chs = build_channels()
    true_ch = chs.get("TRUE")
    if not true_ch:
        print("错误：真我裁决通道未配置。请在 .env 设置 TRUE_BASE_URL、TRUE_MODEL、TRUE_API_KEY。",
              file=sys.stderr)
        return 1
    r = true_ch.call(SYS_TRUE, prompt_true(topic, context))
    print(f"真我(裁决辅助): {'OK' if r['ok'] else 'DEGRADED'}  {r['elapsed']}s")
    if not r["ok"]:
        print(f"  -> {r['error'][:150]}")
        return 2
    print("\n" + r["content"])
    print("\n> 最终裁决权归真我（用户）独有——此为 AI 辅助参考，非最终决定。")
    return 0


def cmd_mind(topic, context="", zone="green", mode="auto", route_only=False):
    """快慢双思维决策体系：Mind-1(直觉) / Mind-2(协商)，由代码路由闸门判定。"""
    import mind
    if route_only:
        rt = mind.route(topic, context, zone, mode)
        import json as _j
        from dataclasses import asdict as _asdict
        print(_j.dumps(_asdict(rt), ensure_ascii=False, indent=1))
        return 0
    res = mind.decide(topic, context, zone, mode)
    # 裁量化输出：只打印关键字段，原文保留在 mind_ledger.jsonl
    print(json.dumps({
        "mode": res["mode"],
        "ok": res.get("ok"),
        "elapsed_s": res.get("elapsed_s"),
        "route": res["route"],
        "summary": {
            "verdict": res.get("verdict"),
            "confidence": res.get("confidence"),
            "true_score": res.get("true_score"),
            "undecided": res.get("undecided"),
            "converged": res.get("converged"),
            "bias_check": res.get("bias_check"),
        },
        # 本地决策基座的结构化快判（aiXdecision-261115）；未配置或不可用时为 null
        "aix": res.get("aix"),
        "degraded": res.get("degraded", []),
    }, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def cmd_pending():
    """列出等待回填结果的开放决策（决策台账 + 结算台账）。

    ★ 2026-12-12（自主裁决契约 T6）：加入 settlement.jsonl ——
      作者明示「最终结果我给出评价意见」，所以自主执行后的记录
      必须出现在这张待办清单里，作者才知道有哪些要评。
    """
    rows = [r for r in ledger_load() if r.get("status") == "open"]
    settles = [r for r in _settlement_load() if r.get("status") == "open"]
    if not rows and not settles:
        print("无开放决策。")
        return 0
    if rows:
        print(f"开放决策 {len(rows)} 条（等待回填实际结果）：")
        for r in rows:
            print(f"  [{r['id']}] {r.get('topic','')[:52]}")
            for p in (r.get("predictions") or [])[:2]:
                print(f"       预期: {p[:66]}")
    if settles:
        print(f"\n自主执行待评价 {len(settles)} 条（作者终评入口）：")
        for r in settles:
            print(f"  [{r['id']}] {r.get('raw_topic','')[:52]}")
            print(f"       预期: {str(r.get('summary',''))[:66]}")
            print(f"       置信: {r.get('confidence')} | 方案: {str(r.get('default_plan',''))[:48]}")
    print('\n回填: triune.py settle --id <id> --actual "实际结果"')
    return 0


def cmd_calibration():
    """精确性报告：系统对自己准不准的量化认知。"""
    rows = ledger_load()
    settled = [r for r in rows if r.get("status") == "settled"]
    total, n = len(rows), len(settled)
    if not settled:
        print(f"台账共 {total} 条，尚无已结算决策——闭环还没跑满第一圈。")
        return 0
    pv, wr = {}, {}
    for r in settled:
        pv[r.get("prediction_verdict") or "未判定"] = pv.get(r.get("prediction_verdict") or "未判定", 0) + 1
        wr[r.get("warning_realized") or "未判定"] = wr.get(r.get("warning_realized") or "未判定", 0) + 1
    bar = "=" * 56
    print(f"精确性报告　台账 {total} 条 / 已结算 {n} / 开放 {total - n}")
    print(bar)
    print("【自我 · 预测命中率】")
    for k in ("命中", "偏离", "反转", "未判定"):
        if pv.get(k):
            print(f"  {k:<4} {pv[k]:>3} 次　{round(pv[k] / n * 100)}%")
    print(f"  → 自我历史可信度：{round(pv.get('命中', 0) / n * 100)}%")
    print("-" * 56)
    print("【极我 · 预警应验率】")
    for k in ("是", "部分", "否", "未判定"):
        if wr.get(k):
            print(f"  {k:<4} {wr[k]:>3} 次　{round(wr[k] / n * 100)}%")
    print(f"  → 极我误报率：{round(wr.get('否', 0) / n * 100)}%")
    print("-" * 56)
    # 端口编译质量：编译过度是被最隐蔽的失效，必须可度量
    irs = intake_load()
    decided = [r for r in irs if r["status"] in ("approved", "rejected")]
    appr = [r for r in decided if r["status"] == "approved"]
    clean = [r for r in appr if not r.get("edits")]
    print("【本我 · 端口编译质量】")
    print(f"  回显卡 {len(irs)} 张 / 已裁决 {len(decided)} / 待确认 {len(irs) - len(decided)}")
    zones = {}
    for r in irs:
        z = r.get("zone", "red")
        zones[z] = zones.get(z, 0) + 1
    if irs:
        print("  分区分布: " + "  ".join(
            f"{k}={v}" for k, v in sorted(zones.items())))
    if decided:
        rej = len(decided) - len(appr)
        print(f"  否决率：{round(rej / len(decided) * 100)}%（{rej}/{len(decided)}）")
    if appr:
        print(f"  原样采纳率：{round(len(clean) / len(appr) * 100)}%"
              f"（{len(clean)}/{len(appr)}）")
        over = [r for r in appr if r.get("edits")]
        if over:
            print(f"  编译过度 {len(over)} 次——本我补入的真我并未言明的内容被修正：")
            for r in over[:3]:
                for e in r["edits"][:2]:
                    print(f"    [{r['id']}·{e['field']}] {e['from'][:38]!r} -> {e['to'][:38]!r}")
    gated = sum(1 for r in rows if r.get("gated"))
    byp = sum(1 for r in rows if r.get("bypass"))
    if rows:
        print(f"  闸门覆盖率：{round(gated / len(rows) * 100)}%（绕过 {byp} 次）")
    print(bar)
    print("判读：命中率低 → 自我乐观偏差大，须加重极我权重；")
    print("      误报率高 → 极我过度悲观，有决策冻结风险，须防其拖慢节奏；")
    print("      原样采纳率低 → 本我编译过度，须减少擅自补入的假设。")
    return 0


# ── Super-agent 借鉴：消息身份分发与主动闸门 (2026-11-20) ───
# 来源：DeepSeek dsh-superagent-prototype 000 Philosophy / 002 Authorization
# 映射：A1（真我裁决权）/ A4（被监督者不得自判）/ A11（不以顺从换取奖励）
# 原则：机器人永远不能显式触发；主动行为默认 observe（只记录，不执行）；
#       Watchdog 检测死循环；所有闸门由代码判定，不由模型自判。

TRIUNE_PROACTIVE = CFG.get("TRIUNE_PROACTIVE", "observe").strip().lower()
TRIUNE_WATCHDOG_THRESHOLD = int(CFG.get("TRIUNE_WATCHDOG_THRESHOLD", "3") or "3")
TRIUNE_ALLOWED_PERSONS = [p.strip() for p in CFG.get("TRIUNE_ALLOWED_PERSONS", "").split(",") if p.strip()]


def classify_trigger(sender: str, is_bot: bool, addressed: bool,
                    on_allowed_list: bool, thread_has_ticket: bool) -> dict:
    """消息身份分发闸门（A4 代码化）。
    返回 strength: explicit / inferred / not_admitted
    机器人永远不能显式触发（Super-agent 002 Authorization）。
    """
    if is_bot:
        if addressed or thread_has_ticket:
            return {"strength": "inferred",
                    "reason": "bot 产出只能作为推断候选，永远不能显式请求或停止任务"}
        return {"strength": "not_admitted",
                "reason": "bot 未被允许的产出，不入闸"}
    if on_allowed_list and addressed:
        return {"strength": "explicit",
                "reason": "允许名单内人员直接寻址 → 显式请求"}
    if thread_has_ticket:
        if on_allowed_list:
            return {"strength": "explicit",
                    "reason": "允许名单内人员在已有工单线程上的跟进"}
        return {"strength": "inferred",
                "reason": "非允许名单人员在已有工单线程上的跟进 → 推断候选"}
    if addressed:
        if on_allowed_list:
            return {"strength": "explicit", "reason": "允许名单内人员寻址"}
        return {"strength": "inferred",
                "reason": "非允许名单人员寻址 → 推断候选（需 admission table 显式）"}
    return {"strength": "not_admitted", "reason": "未寻址且无工单上下文 → 不入闸"}


def proactive_gate(mode: str, strength: str, rules_matched: list[str]) -> dict:
    """主动模式闸门（Super-agent 000 Philosophy：默认 observe）。
    off:    不接受任何推断候选
    observe: 推断候选经评估后记录 "would-accept"，但不执行（默认安全）
    auto:   有匹配规则的推断候选自动接受（需先审阅 observe 记录）
    """
    mode = (mode or "observe").strip().lower()
    if strength == "explicit":
        return {"decision": "accept", "reason": "显式请求在所有模式下均有效"}
    if strength == "not_admitted":
        return {"decision": "ignore", "reason": "未入闸，不处理"}
    # inferred
    if mode == "off":
        return {"decision": "ignore", "reason": "主动模式 off：推断候选不入闸"}
    if not rules_matched:
        return {"decision": "ignore", "reason": "无匹配规则 → 直接忽略（ignoredFromCard）"}
    if mode == "observe":
        return {"decision": "observe",
                "reason": "observe 模式：记录 would-accept，不执行（需审阅后切 auto）",
                "would_accept_rules": rules_matched}
    if mode == "auto":
        return {"decision": "accept",
                "reason": f"auto 模式：匹配规则 {rules_matched} → 接受",
                "matched_rules": rules_matched}
    return {"decision": "ignore", "reason": f"未知模式 {mode}，默认拒绝"}


def watchdog_check(topic_slug: str, threshold: int = None) -> dict:
    """死循环检测：同一议题连续生成 >= threshold 份裁决书且未被真我接受 → 触发。
    对应 Super-agent Watchdog（无效循环检测）+ 本系统「不自动重试、不轮询」。
    """
    if threshold is None:
        threshold = TRIUNE_WATCHDOG_THRESHOLD
    outbox = Path(__file__).resolve().parent / "outbox"
    if not outbox.exists():
        return {"triggered": False, "count": 0, "reason": "outbox 不存在"}
    matches = [f for f in outbox.glob("*.md") if topic_slug and topic_slug in f.name]
    count = len(matches)
    triggered = count >= threshold
    return {
        "triggered": triggered,
        "count": count,
        "threshold": threshold,
        "reason": (f"死循环警告：议题「{topic_slug}」已生成 {count} 份裁决书"
                   f"（阈值 {threshold}），未被真我接受 → 停等真我，不继续协商"
                   if triggered else f"正常：{count}/{threshold} 份裁决书"),
    }


def cmd_gate_check(sender="", is_bot=False, addressed=False,
                   on_allowed_list=False, thread_has_ticket=False,
                   mode="", rules="", topic_slug=""):
    """闸门自检：消息身份 + 主动模式 + 死循环检测。"""
    bar = "═" * 58
    print(bar)
    print("  真我闸门自检（Super-agent 借鉴，代码判定，不由模型自判）")
    print(bar)
    # 1. 消息身份
    trig = classify_trigger(sender or "unknown", is_bot, addressed,
                            on_allowed_list, thread_has_ticket)
    print(f"\n  [1] 消息身份分发")
    print(f"      发送者：{sender or '（未指定）'}  机器人：{is_bot}  "
          f"寻址：{addressed}  允许名单：{on_allowed_list}  已有工单：{thread_has_ticket}")
    print(f"      强度：{trig['strength']}  理由：{trig['reason']}")
    # 2. 主动模式
    m = mode or TRIUNE_PROACTIVE
    rm = [r.strip() for r in rules.split(",") if r.strip()] if rules else []
    pg = proactive_gate(m, trig["strength"], rm)
    print(f"\n  [2] 主动模式闸门")
    print(f"      模式：{m}  匹配规则：{rm or '（无）'}")
    print(f"      决策：{pg['decision']}  理由：{pg['reason']}")
    if pg.get("would_accept_rules"):
        print(f"      （observe 记录：would-accept {pg['would_accept_rules']}，"
              f"审阅后可切 auto）")
    # 3. Watchdog
    if topic_slug:
        wd = watchdog_check(topic_slug)
        print(f"\n  [3] Watchdog 死循环检测")
        print(f"      议题：{topic_slug}")
        print(f"      计数：{wd['count']}/{wd['threshold']}  "
              f"触发：{wd['triggered']}")
        print(f"      {wd['reason']}")
    else:
        print("\n  [3] Watchdog：未指定 topic_slug，跳过")
    print("\n" + bar)
    print("  声明：闸门由代码判定，不由模型自判（A4）；红区一律停等真我（A1）。")
    print(bar)
    return 0


# ── CLI ───────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser(description="真我修真·三我协商引擎")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("health", help="双通道体检")
    sub.add_parser("pending", help="列出等待回填结果的开放决策")
    sub.add_parser("calibration", help="精确性报告（自我命中率 / 极我误报率 / 编译采纳率）")
    g = sub.add_parser("gate", help="闸门自检（消息身份 + 主动模式 + Watchdog 死循环）")
    g.add_argument("--sender", default="", help="发送者标识")
    g.add_argument("--bot", action="store_true", help="发送者是否为机器人")
    g.add_argument("--addressed", action="store_true", help="是否直接寻址本系统")
    g.add_argument("--allowed", action="store_true", help="发送者是否在允许名单")
    g.add_argument("--ticket", action="store_true", help="线程上是否已有工单")
    g.add_argument("--mode", default="", help="主动模式 off/observe/auto（默认读 .env）")
    g.add_argument("--rules", default="", help="匹配规则，逗号分隔")
    g.add_argument("--topic", default="", help="Watchdog 检测的议题 slug")
    sub.add_parser("intakes", help="列出端口回显卡")

    ax = sub.add_parser("aix", help="本地决策基座（aiXdecision-261115，快思考裁决）")
    ax.add_argument("--evidence", default="", help="证据材料（供判断依据）")
    ax.add_argument("--questions", default="", help="问题定义 JSON（predicate/choice/score）")
    ax.add_argument("--type", default="predicate", choices=["predicate", "choice", "score"], help="单个问题的类型")
    ax.add_argument("--instructions", default="", help="单个问题的提问文本")
    ax.add_argument("--choices", default="", help="choice 类型的候选项，逗号分隔")
    ax.add_argument("--levels", default="", help="score 类型的等级，逗号分隔")
    ax.add_argument("--health", action="store_true", help="只做健康检查")
    ax.add_argument("--restart", action="store_true",
                    help="显式拉起基座（幂等，不轮询；进程经 Explorer 脱离终端生命周期）")

    lc = sub.add_parser("local", help="本地轻量极我（1.7B via Ollama）")
    lc.add_argument("task", choices=["classify", "check"], help="任务类型")
    lc.add_argument("text", help="待处理文本")
    lc.add_argument("--rules", default="", help="禁词/规则，逗号分隔（check 必填）")
    lc.add_argument("--labels", default="正面,负面,中性", help="标签列表，逗号分隔")

    tr = sub.add_parser("true", help="真我裁决辅助：快速裁决参考（非红区）")
    tr.add_argument("--topic", required=True, help="待裁决议题")
    tr.add_argument("--context", default="", help="背景约束")

    i = sub.add_parser("intake", help="端口登记编译结果并生成必读回显卡")
    i.add_argument("--raw-topic", required=True, help="真我原话（原文留档，禁止改写）")
    i.add_argument("--raw-context", default="", help="真我原话背景")
    i.add_argument("--compiled-topic", default="", help="本我编译后议题")
    i.add_argument("--compiled-context", default="", help="本我编译后背景")
    i.add_argument("--assumptions", default="", help="前提清单，格式：- [明示|推断] 内容")
    i.add_argument("--assumptions-file", default="", help="前提清单文件路径")
    i.add_argument("--missing", default="", help="缺失输入清单，每行一条")
    i.add_argument("--missing-file", default="", help="缺失输入清单文件路径")
    i.add_argument("--zone", default="red", choices=["red", "yellow", "green"],
                   help="风险分区：red=硬拦截等真我 / yellow=预授权执行(须带默认方案+回滚) / green=不进闸门")
    i.add_argument("--default-plan", default="", help="黄区必填：默认执行方案")
    i.add_argument("--rollback", default="", help="黄区必填：回滚方式")

    cf = sub.add_parser("confirm", help="真我回显裁决：确认/修正/否决")
    cf.add_argument("id_pos", nargs="?", default="", help="intake id")
    cf.add_argument("--id", dest="id_opt", default="", help="intake id（等价写法）")
    cf.add_argument("--topic", default="", help="修正后议题")
    cf.add_argument("--context", default="", help="修正后背景")
    cf.add_argument("--reject", action="store_true", help="否决，要求重新编译")
    cf.add_argument("--note", default="", help="裁决备注")

    s = sub.add_parser("settle", help="回填实际结果，由极我计算预测误差")
    s.add_argument("--id", required=True, help="台账 id")
    s.add_argument("--actual", default="", help="实际观测结果")
    s.add_argument("--actual-file", default="", help="实际结果文件路径")

    c = sub.add_parser("counsel", help="执行一次三我协商（须过回显闸门）")
    c.add_argument("--topic", help="议题（仅 --bypass 时使用）")
    c.add_argument("--topic-file", help="议题文件路径")
    c.add_argument("--context", default="", help="背景约束")
    c.add_argument("--context-file", default="", help="背景约束文件路径")
    c.add_argument("--intake", default="", help="已确认的回显卡 id（推荐路径）")
    c.add_argument("--bypass", action="store_true",
                   help="显式绕过闸门（留档，计入未过闸门比例）")

    md = sub.add_parser("mind", help="快慢双思维决策（Mind-1 直觉 / Mind-2 协商，代码路由）")
    md.add_argument("--topic", required=True, help="议题")
    md.add_argument("--context", default="", help="背景约束")
    md.add_argument("--zone", default="green", choices=["green", "yellow", "red"])
    md.add_argument("--mode", default="auto", choices=["auto", "fast", "slow"],
                    help="auto=路由闸门判定 / fast=强制快（红区会被拒绝）/ slow=强制慢")
    md.add_argument("--route-only", action="store_true", help="只打印路由判定，不调用模型")

    dc = sub.add_parser("decide", help="自动决策引擎（Mind-1/Mind-2 + 满意度评估，Agent 自动调用入口）")
    dc.add_argument("--topic", default="", help="议题（--pending/--confirm 时可省略）")
    dc.add_argument("--context", default="", help="背景约束")
    dc.add_argument("--zone", default="green", choices=["green", "yellow", "red"])
    dc.add_argument("--mode", default="auto", choices=["auto", "fast", "slow"])
    dc.add_argument("--pending", action="store_true", help="列出待裁决 intake")
    dc.add_argument("--confirm", help="确认 intake id（approve/reject/modify）")
    dc.add_argument("--decision", default="approve", choices=["approve", "reject", "modify"])
    dc.add_argument("--note", default="", help="裁决备注")

    args = ap.parse_args()
    if args.cmd == "health":
        return cmd_health()
    if args.cmd == "pending":
        return cmd_pending()
    if args.cmd == "aix":
        if args.restart:
            return cmd_aix_restart()
        if args.health:
            return cmd_aix_health()
        os.environ["AIX_TYPE"] = args.type
        os.environ["AIX_INSTRUCTIONS"] = args.instructions
        os.environ["AIX_CHOICES"] = args.choices
        os.environ["AIX_LEVELS"] = args.levels
        return cmd_aix(args.evidence, args.questions)
    if args.cmd == "local":
        return cmd_local(args.task, args.text, rules=args.rules, labels=args.labels)
    if args.cmd == "calibration":
        return cmd_calibration()
    if args.cmd == "gate":
        return cmd_gate_check(sender=args.sender, is_bot=args.bot,
                             addressed=args.addressed, on_allowed_list=args.allowed,
                             thread_has_ticket=args.ticket, mode=args.mode,
                             rules=args.rules, topic_slug=args.topic)
    if args.cmd == "mind":
        return cmd_mind(args.topic, args.context, args.zone, args.mode, args.route_only)
    if args.cmd == "decide":
        import decision_engine as _de
        if args.pending:
            for i in _de.pending_intakes():
                print(f"{i['id']} [{i['zone']}] {i['raw_topic'][:70]}")
            return 0
        if args.confirm:
            print(json.dumps(_de.confirm_and_execute(args.confirm, args.decision, args.note),
                             ensure_ascii=False, indent=1))
            return 0
        print(json.dumps(_de.decide_auto(args.topic, args.context, args.zone, args.mode),
                         ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "intakes":
        return cmd_intakes()
    if args.cmd == "intake":
        asm = args.assumptions
        if args.assumptions_file:
            asm = Path(args.assumptions_file).read_text(encoding="utf-8")
        mss = args.missing
        if args.missing_file:
            mss = Path(args.missing_file).read_text(encoding="utf-8")
        return cmd_intake(args.raw_topic, args.raw_context,
                          args.compiled_topic, args.compiled_context, asm, mss,
                          args.zone, args.default_plan, args.rollback)
    if args.cmd == "confirm":
        rid = args.id_opt or args.id_pos
        if not rid:
            print("错误：需 intake id（confirm <id> 或 confirm --id <id>）", file=sys.stderr)
            return 1
        return cmd_confirm(rid, args.topic or None, args.context or None,
                           args.reject, args.note)
    if args.cmd == "settle":
        actual = args.actual
        if args.actual_file:
            actual = Path(args.actual_file).read_text(encoding="utf-8").strip()
        if not actual:
            print("错误：需 --actual 或 --actual-file", file=sys.stderr)
            return 1
        return cmd_settle(args.id, actual)
    if args.cmd == "true":
        return cmd_true(args.topic, args.context)

    # ── 回显闸门：未过闸门不得进入协商 ────────────────────────
    if args.intake:
        rec = intake_get(args.intake)
        if not rec:
            print(f"错误：找不到回显卡 {args.intake}", file=sys.stderr)
            return 1
        if rec["status"] == "pending" and rec.get("zone") != "yellow":
            print("错误：该回显卡尚未经真我确认，不得发起协商。", file=sys.stderr)
            print(f"  先裁决: triune.py confirm {args.intake}", file=sys.stderr)
            return 1
        if rec["status"] == "pending" and rec.get("zone") == "yellow":
            print("⚠ 黄区预授权：未经真我逐字确认，按登记的默认方案先行协商执行。")
            print(f"  真我否决即回滚: triune.py confirm {args.intake} --reject")
        if rec["status"] == "rejected":
            print("错误：该回显卡已被真我否决，端口须重新编译。", file=sys.stderr)
            return 1
        _fin = rec.get("final") or rec.get("compiled") or {}
        if not _fin.get("topic"):
            print("错误：回显卡既无 final 也无 compiled 议题，无法协商。", file=sys.stderr)
            return 1
        return cmd_counsel(_fin.get("topic") or "", _fin.get("context") or "", gate=rec)

    if not args.bypass:
        print("错误：协商须先过回显闸门。", file=sys.stderr)
        print("  正确路径: triune.py intake --raw-topic \"你的原话\" ...", file=sys.stderr)
        print("            triune.py confirm <id>", file=sys.stderr)
        print("            triune.py counsel --intake <id>", file=sys.stderr)
        print("  确需绕过: 追加 --bypass（会留档并计入未过闸门比例）", file=sys.stderr)
        return 1

    topic = args.topic
    if args.topic_file:
        topic = Path(args.topic_file).read_text(encoding="utf-8").strip()
    if not topic:
        print("错误：需 --topic 或 --topic-file", file=sys.stderr)
        return 1
    context = args.context
    if args.context_file:
        context = Path(args.context_file).read_text(encoding="utf-8").strip()
    return cmd_counsel(topic, context, bypass=True)


if __name__ == "__main__":
    sys.exit(main())
