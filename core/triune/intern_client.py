"""Intern-Decision-0.8B 客户端（真我系统快速决策层）

封装 Intern-Decision 的 DecisionEngine，提供 Jev 兼容接口。
支持三种决策类型：noul（是/否）、choice（多选一）、score（评分）。

使用方式：
  from intern_client import InternClient
  client = InternClient()  # 首次加载约 2-3s
  resp = client.predict({
      'model': 'intern-0.8b',
      'state': {'text': '议题内容'},
      'questions': {
          'useful': {'type': 'noul', 'instructions': '是否应该执行？'},
          'priority': {'type': 'choice', 'instructions': '优先级？', 'criteria': {
              'high': '紧急且重要', 'low': '不紧急'
          }}
      }
  })
  # resp['answers']['useful']['decision'] -> 'yes' / 'no'
  # resp['answers']['useful']['confidence'] -> 0.0-1.0
  # resp['answers']['priority']['choice'] -> 'high' / 'low'

环境变量：
  INTERN_MODEL_PATH  — 模型路径（默认：D:/models/.../Intern-Decision-0.8B）
  INTERN_DEVICE      — cuda / cpu（默认：cuda）
  INTERN_DTYPE       — float16 / float32（默认：float16，Pascal 不支持 BF16）
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

# ── 默认配置 ──────────────────────────────────────────────
_DEFAULT_MODEL_PATH = (
    "D:/models/models/Shanghai_AI_Laboratory--Intern-Decision-0.8B/snapshots/master"
)
MODEL_PATH = os.environ.get("INTERN_MODEL_PATH", _DEFAULT_MODEL_PATH)
DEVICE = os.environ.get("INTERN_DEVICE", "cuda")
DTYPE = os.environ.get("INTERN_DTYPE", "float16")
MAX_LENGTH = int(os.environ.get("INTERN_MAX_LENGTH", "4096"))

_lock = threading.Lock()
_engine = None
_engine_error = None


def _get_engine():
    """单例加载 DecisionEngine（首次约 2-3s，后续复用）。"""
    global _engine, _engine_error
    if _engine is not None:
        return _engine
    if _engine_error is not None:
        raise RuntimeError(_engine_error)

    with _lock:
        if _engine is not None:
            return _engine
        try:
            sys.path.insert(0, MODEL_PATH)
            from inference import DecisionEngine  # type: ignore[import]

            _engine = DecisionEngine(
                checkpoint=MODEL_PATH,
                dtype=DTYPE,
                device=DEVICE,
                max_length=MAX_LENGTH,
            )
        except Exception as e:  # noqa: BLE001
            _engine_error = f"{type(e).__name__}: {str(e)[:300]}"
            raise RuntimeError(_engine_error) from e
    return _engine


def predict(request: dict[str, Any]) -> dict[str, Any]:
    """Jev 兼容接口：接受 {state, questions} 请求，返回结构化决策。

    request 格式（与 TypeSafe Jev /v1/systemone 兼容）：
      {
        "model": "intern-0.8b",
        "state": {"text": "议题文本"},
        "questions": {
          "field_name": {
            "type": "noul" | "choice" | "score",
            "instructions": "问题文本",
            "criteria": {key: desc, ...} | [level1, level2, ...]
          }
        }
      }

    返回格式（与 Jev 兼容）：
      {
        "answers": {
          "field_name": {
            "type": "...",
            "confidence": 0.0-1.0,
            "probabilities": {...},
            "decision": value,
            "source": "local"
          }
        },
        "model": "Intern-Decision-0.8B",
        "backend": "hf",
        "timing": {"inference_ms": ...}
      }
    """
    t0 = time.time()
    engine = _get_engine()
    resp = engine.predict(request)
    resp["elapsed_ms"] = round((time.time() - t0) * 1000, 1)
    return resp


def health() -> dict[str, Any]:
    """健康检查：返回模型加载状态与设备信息。"""
    import torch  # noqa: PLC0415

    info = {
        "device": DEVICE,
        "dtype": DTYPE,
        "model_path": MODEL_PATH,
        "engine_loaded": _engine is not None,
        "cuda_available": torch.cuda.is_available(),
    }
    if torch.cuda.is_available():
        info["gpu"] = torch.cuda.get_device_name(0)
        info["vram_total_mb"] = round(
            torch.cuda.get_device_properties(0).total_memory / 1024 / 1024
        )
    return info


def start_http_server(port: int = 8090, host: str = "127.0.0.1") -> None:
    """启动 HTTP 服务（Jev 兼容 /v1/systemone 接口）。

    用法：
      python -m intern_client --serve --port 8090
      curl -X POST http://127.0.0.1:8090/v1/systemone -H 'Content-Type: application/json' \
           -d '{"model":"intern","state":{"text":"..."},"questions":{...}}'
    """
    from http.server import BaseHTTPRequestHandler, HTTPServer  # noqa: PLC0415

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path != "/v1/systemone":
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)
            try:
                req = json.loads(body.decode("utf-8"))
                resp = predict(req)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(resp, ensure_ascii=False).encode("utf-8"))
            except Exception as e:  # noqa: BLE001
                self.send_error(500, str(e)[:200])

        def log_message(self, fmt, *args):  # noqa: A003
            print(f"[intern] {fmt % args}")

    print(f"[intern] HTTP server on http://{host}:{port}/v1/systemone")
    HTTPServer((host, port), Handler).serve_forever()


# ── CLI ───────────────────────────────────────────────────
def main() -> int:
    import argparse  # noqa: PLC0415

    ap = argparse.ArgumentParser(description="Intern-Decision-0.8B 客户端")
    ap.add_argument("--serve", action="store_true", help="启动 HTTP 服务")
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--health", action="store_true", help="健康检查")
    ap.add_argument("--test", action="store_true", help="运行测试用例")
    args = ap.parse_args()

    sys.stdout.reconfigure(encoding="utf-8")

    if args.health:
        print(json.dumps(health(), ensure_ascii=False, indent=2))
        return 0

    if args.serve:
        start_http_server(args.port)
        return 0

    if args.test:
        req = {
            "model": "intern-0.8b",
            "state": {"text": "用户希望部署 Intern-Decision 到本地"},
            "questions": {
                "should_deploy": {"type": "noul", "instructions": "是否应该在本地部署？"},
                "priority": {
                    "type": "choice",
                    "instructions": "优先级？",
                    "criteria": {"high": "紧急且重要", "medium": "重要但不紧急", "low": "可延后"},
                },
                "severity": {
                    "type": "score",
                    "instructions": "对系统的影响程度？",
                    "criteria": [1, 2, 3, 4, 5],
                },
            },
        }
        t0 = time.time()
        resp = predict(req)
        print(f"Latency: {round(time.time()-t0, 3)}s (inference: {resp.get('timing', {}).get('inference_ms', 0)}ms)")
        print(json.dumps(resp, ensure_ascii=False, indent=2))
        return 0

    ap.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())