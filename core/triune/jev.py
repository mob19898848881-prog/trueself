"""TypeSafe Jev —— 外部裁决 oracle 客户端。

重要事实（2026-09-26 实测，勿凭印象）：
  Jev **不是** OpenAI 兼容的聊天模型。它不生成正文，只做结构化判定：
    POST <结构化判定服务地址>/systemone
    body = {"model": "jev-latest",
            "state": <所有问题共同指向的内容（字符串/对象/数组）>,
            "questions": {名字: {"type": "noul"|"choice"|"score", ...}}}
  返回：noul → 概率 0~1；choice → choice+confidence+probabilities；
        score → score+confidence+probabilities（score 为等级加权期望，可落在整数之间）。
  鉴权：Authorization: Bearer <KEY>；UA 用 curl/8.0.1（沿用既有经验，防网关过滤）。
  端点探测记录：GET /v1/models 与 /openapi.json 可用；
    /v1/chat/completions 与 /v1/systemone/chat/completions 均为 404（它不是聊天接口）。

设计立场（与体系铁律一致）：
  - 不自动重试。失败即抛/即记，交由调用方决定（铁律⑨）。
  - 凭据只从 .env 读，日志一律脱敏（铁律④）。
  - 它是**外部 oracle**：不参与生成，只参与判定。
    这与「验证者必须知道生成器不知道的东西」一致 —— Jev 不看到生成端的推理链。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"

DEFAULT_ENDPOINT = os.environ.get(
    "TRUE_ENDPOINT",
    "https://your-provider.example.com/v1/systemone")
DEFAULT_MODEL = "jev-latest"
DEFAULT_TIMEOUT = 60.0
UA = "curl/8.0.1"


def _load_env() -> dict:
    cfg = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip()
    for k in ("TRUE_API_KEY", "TRUE_ENDPOINT", "TRUE_JEV_MODEL"):
        cfg.setdefault(k, os.environ.get(k, ""))
    return cfg


CFG = _load_env()

# 端点就是完整 URL，不再由客户端拼接 /chat/completions（实测 404）。
ENDPOINT = (CFG.get("TRUE_ENDPOINT") or DEFAULT_ENDPOINT).strip()
API_KEY = CFG.get("TRUE_API_KEY", "").strip()
MODEL = (CFG.get("TRUE_JEV_MODEL") or DEFAULT_MODEL).strip()


class JevError(RuntimeError):
    """Jev 调用失败。kind 用于分类：config / transient / empty。"""

    def __init__(self, kind: str, detail: str):
        super().__init__(f"[{kind}] {detail}")
        self.kind = kind
        self.detail = detail


def _post(payload: dict, timeout: float = DEFAULT_TIMEOUT) -> dict:
    if not API_KEY:
        raise JevError("config", "TRUE_API_KEY 未配置（检查 triune/.env）")
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        ENDPOINT, data=data,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + API_KEY,
                 "User-Agent": UA},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        kind = "config" if e.code in (401, 403, 404, 422) else "transient"
        raise JevError(kind, f"HTTP {e.code}: {body}")
    except Exception as e:  # 超时等
        raise JevError("transient", f"{type(e).__name__}: {e}")


def ask(state, questions: dict, model: str | None = None,
        timeout: float = DEFAULT_TIMEOUT) -> dict:
    """一次请求多个问题。questions 见模块文档；返回 answers 字典。"""
    payload = {"model": model or MODEL, "state": state, "questions": questions}
    resp = _post(payload, timeout=timeout)
    return resp.get("answers", {})


def noul(state, instructions: str, true_c: str, false_c: str,
         **kw) -> float:
    """是/否判定，返回 yes(true) 的概率 0~1。"""
    q = {"type": "noul", "instructions": instructions,
         "criteria": {"true": true_c, "false": false_c}}
    ans = ask(state, {"q": q}, **kw).get("q", {})
    return float(ans.get("noul", float("nan")))


def choice(state, instructions: str, criteria: dict, **kw) -> tuple[str, float]:
    """多选一，返回 (选中的名字, 置信度)。"""
    q = {"type": "choice", "instructions": instructions, "criteria": criteria}
    ans = ask(state, {"q": q}, **kw).get("q", {})
    return ans.get("choice", ""), float(ans.get("confidence", float("nan")))


def score(state, instructions: str, criteria: list, **kw) -> tuple[float, float]:
    """评分，返回 (期望分, 置信度)。criteria 为等级描述列表。"""
    q = {"type": "score", "instructions": instructions, "criteria": criteria}
    ans = ask(state, {"q": q}, **kw).get("q", {})
    return float(ans.get("score", float("nan"))), float(ans.get("confidence", float("nan")))


def health(timeout: float = 30.0) -> dict:
    """体检：最小代价确认 endpoint+key+model 可用。"""
    try:
        p = noul("状态：正常", "系统是否在线？",
                 "在线", "离线", timeout=timeout)
        return {"ok": True, "model": MODEL, "endpoint": ENDPOINT, "probe": p}
    except JevError as e:
        return {"ok": False, "model": MODEL, "endpoint": ENDPOINT,
                "kind": e.kind, "error": e.detail}


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(health(), ensure_ascii=False, indent=1))
