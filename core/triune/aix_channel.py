# SPDX-License-Identifier: Apache-2.0
"""aiXdecision channel for the triune decision engine.

A local decision model (aiXdecision-261115, Apache-2.0) that answers typed questions directly: one forward pass,
no generation, a probability distribution over the offered options. It is used as the fast-thinking base: the
high-frequency, boundary-clear judgements (which option, is the condition met, how severe) are answered locally in
milliseconds-to-seconds instead of being sent to a remote generator.

The channel is additive. It is only present when the environment configures it, and it never replaces or rewrites an
existing channel: the existing SELF / SHADOW / TRUE lines keep their own routes, and the caller decides whether to
consult this one. A failure of this channel is reported as a degraded result, never as a failure of the decision.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request


class AixDecisionChannel:
    """A typed-decision line to a local aiXdecision server (POST /v1/decisions)."""

    role = "AIX"
    cn = "本我·快判·基座"

    def __init__(self, base: str, model: str, timeout: int = 30, max_questions: int = 64):
        self.base = base.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.max_questions = max_questions

    def _post(self, payload: dict) -> dict:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.base + "/v1/decisions", body, {"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def call(self, evidence: str, questions: list[dict] | str = "", *args, **kwargs) -> dict:
        """evidence: the material the questions are judged against.

        questions: a list of {"name", "type", "instructions"} plus the options of the type:
            predicate -> no options
            choice    -> "choices": [{"value", "description"?}, ...]
            score     -> "levels":  [{"label", "description"?}, ...]

        The generic channel interface calls a line as call(system_prompt, user_prompt) and the health probe adds a
        third positional argument. This line takes no system prompt, so a string in the second position is treated as
        the question text of a predicate and the extra arguments are ignored.
        """
        t0 = time.time()
        rec = {
            "role": self.role, "cn": self.cn, "model": self.model,
            "endpoint": self.base, "ok": False, "content": "",
            "reasoning": "", "elapsed": 0.0, "error": "", "kind": "",
            "degraded": False, "token_usage": {}, "answers": [],
        }
        if isinstance(questions, str):
            questions = [{"type": "predicate", "name": "predicate", "instructions": questions}]
        try:
            payload = {
                "model": self.model,
                "input": evidence if isinstance(evidence, str) else json.dumps(evidence, ensure_ascii=False),
                "questions": questions[: self.max_questions],
            }
            data = self._post(payload)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:200]
            rec["error"] = f"HTTP {exc.code}: {body}"
            rec["kind"] = "http"
            rec["degraded"] = True
            rec["elapsed"] = round(time.time() - t0, 2)
            return rec
        except Exception as exc:                                  # noqa: BLE001 - a channel must never raise
            rec["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            rec["kind"] = "transient"
            rec["degraded"] = True
            rec["elapsed"] = round(time.time() - t0, 2)
            return rec

        rec["answers"] = data.get("answers", [])
        rec["content"] = json.dumps(rec["answers"], ensure_ascii=False, indent=1)
        usage = data.get("usage") or {}
        rec["token_usage"] = usage
        rec["ok"] = bool(rec["answers"])
        if not rec["ok"]:
            rec["degraded"] = True
            rec["kind"] = "empty"
            rec["error"] = "决策服务未返回任何答案"
        rec["elapsed"] = round(time.time() - t0, 2)
        return rec

    def health(self) -> dict:
        try:
            with urllib.request.urlopen(self.base + "/health", timeout=8) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as exc:                                  # noqa: BLE001
            return {"status": "unavailable", "error": f"{type(exc).__name__}: {str(exc)[:160]}"}


def build_from_env(cfg: dict) -> AixDecisionChannel | None:
    """The channel exists only when the environment configures it (the additive, zero-regression rule).

    【可移植性补丁】cfg 缺失时回落到 os.environ。
    原因：cfg 来自 .env 文件解析，而 .env 是本机私有凭证文件、不会随发行版分发。
    仅有 .env 的部署方式会让本模块在他人环境里永远拿不到基座地址（静默降级）。
    回落是加性的：.env 有值时行为完全不变（零回归），仅在缺失时才启用新路径。
    """
    def _get(key: str, default: str = "") -> str:
        v = str(cfg.get(key, "")).strip()
        if v:
            return v
        return str(os.environ.get(key, default) or "").strip()

    base = _get("AIXDECISION_URL")
    model = _get("AIXDECISION_MODEL")
    if not base or not model:
        return None
    try:
        timeout = int(_get("AIXDECISION_TIMEOUT", "30") or 30)
    except ValueError:
        timeout = 30
    return AixDecisionChannel(base, model, timeout)
