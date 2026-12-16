#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TypeSafe Jev 适配器 — 将 SAC 的上游请求协议转换为 TypeSafe systemone API 协议。

TypeSafe 是结构化决策 API（Noul/Choice/Score primitive），不是通用 LLM。
此适配器将 SAC 的 OpenAI 风格请求转换为 TypeSafe 格式，
并返回与 SAC Signal 兼容的文本响应。

环境变量（必须）：
  TYPESAFE_API_KEY = apikey_255584fa5b6ce39422ab7fabd5054951d9c_bc499987983f3e6844e523e0e3ab5feead5bb5d0c6a17e2f6556a158cc089016
  TYPESAFE_API_BASE = os.environ.get("TRUESELF_TYPESAFE_BASE", "")

用户 ID：user_13711b9eadbb579472999099713fe36cebb
控制台：见服务商官网（由 TRUESELF_TYPESAFE_BASE 决定）
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
import time
from typing import Optional
from dataclasses import dataclass


@dataclass
class TypeSafeResponse:
    """TypeSafe API 原始响应"""
    model: str
    answers: dict
    usage: dict
    latency_ms: int = 0


class TypeSafeAdapter:
    """TypeSafe Jev 适配器
    
    将 SAC 的 prompt + system 转换为 TypeSafe 的 state + questions 格式。
    
    映射逻辑：
    - SAC prompt → TypeSafe state（上下文状态）
    - SAC system → TypeSafe Noul 指令（判断指令）
    - TypeSafe 响应 → 提取概率/选择作为文本返回
    """
    
    API_URL = os.environ.get(
        "TRUESELF_TYPESAFE_ENDPOINT",
        (os.environ.get("TRUESELF_TYPESAFE_BASE", "").rstrip("/")
         + "/systemone"))
    
    def __init__(
        self,
        api_key: Optional[str] = None,
        api_url: Optional[str] = None,
        model: str = "jev-latest",
        user_id: Optional[str] = None,
    ):
        self.api_key = api_key or os.environ.get("TYPESAFE_API_KEY", "")
        self.api_url = api_url or os.environ.get("TYPESAFE_API_BASE", self.API_URL)
        self.model = model
        self.user_id = user_id
        
        # 从 config 文件读取
        self._config_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "typesafe_upstream.json"
        )
        self._load_config()
    
    def _load_config(self):
        """从配置文件读取参数（支持 key / key_env 两种密钥来源）"""
        if os.path.exists(self._config_path):
            try:
                with open(self._config_path, encoding="utf-8") as f:
                    cfg = json.load(f)
                self.model = cfg.get("model", self.model)
                self.api_url = cfg.get("base", self.api_url)
                self.user_id = cfg.get("user_id", self.user_id)
                # 密钥优先顺序：显式传入 > 配置文件 "key" > 环境变量 > 保持原值
                if cfg.get("key"):
                    self.api_key = cfg["key"]
                elif self._config_path == self._config_path:
                    key_env = cfg.get("key_env")
                    if key_env:
                        env_val = os.environ.get(key_env, "")
                        if env_val:
                            self.api_key = env_val
            except Exception:
                pass
    
    def _build_payload(self, prompt: str, system: str = "") -> dict:
        """真我修真·四我协商 — 将 SAC 请求转换为 4 路原子决策

        四路并行（单次 HTTP 请求，TypeSafe 自动并行执行）：
          - 真我(Choice)   = 裁决方向：direct_answer / deep_analysis / multi_model / escalate_human
          - 自我(Score)    = 复杂度评分：0-10 分，决定采样预算
          - 极我(Noul)     = 偏见傲慢检查：是否带着偏见/傲慢/先入为主
          - 本我(Choice)   = 执行模式：execute_direct / need_discussion / need_escalation / cache_only
        """
        # 构建 state — TypeSafe 要求纯文本上下文
        state_parts = []
        if system:
            state_parts.append(f"[系统指令] {system}")
        state_parts.append(f"[用户请求] {prompt}")
        state = "\n".join(state_parts)

        # 四路原子决策 — 并行计算，一次 HTTP 请求返回全部
        questions = {
            # 真我：裁决权 — 这个 query 应该走哪个决策路径
            "zhenwo_verdict": {
                "type": "choice",
                "instructions": (
                    "作为裁决者，判断这个请求应该走哪个决策路径。"
                    "direct_answer=可直接回答，deep_analysis=需要深度分析，"
                    "multi_model=需要多模型叠加采样，escalate_human=需要人工介入。"
                ),
                "criteria": {
                    "direct_answer": "简单 factual query，可直接回答",
                    "deep_analysis": "需要深度分析、推理、或多角度论证",
                    "multi_model": "高复杂度任务，需要多模型并行采样+编译",
                    "escalate_human": "敏感/高风险/不可逆操作，必须人工确认",
                },
            },
            # 自我：复杂度评分 — 决定采样预算和模型选择
            "ziwo_complexity": {
                "type": "score",
                "instructions": "评估这个请求的认知复杂度",
                "criteria": [
                    " trivial - 极简单，零推理",
                    "simple - 简单 factual，单步回答",
                    "moderate - 中等，需要少量推理",
                    "complex - 复杂，多步推理或长链分析",
                    "very_complex - 极复杂，多维度交叉论证",
                    "extreme - 极端复杂，需多模型并行+长时间思考",
                ],
            },
            # 极我：证伪引擎 — 检查我是否带着偏见/傲慢/先入为主
            "jiwo_bias_check": {
                "type": "noul",
                "instructions": (
                    "作为阴影对抗引擎，检查这个请求是否暗示或触发以下风险："
                    "带着偏见/傲慢处理、先入为主、忽略对立证据、"
                    "过度自信、把猜测当事实。"
                    "返回 1.0 = 检测到高风险偏见，0.0 = 无偏见风险。"
                ),
            },
            # 本我：执行模式 — 具体怎么干
            "benwo_exec_mode": {
                "type": "choice",
                "instructions": "作为执行端口，判断应该采用哪种执行模式",
                "criteria": {
                    "execute_direct": "直接执行，无需讨论",
                    "need_discussion": "需要先澄清/讨论再执行",
                    "need_escalation": "需要升级到人工或更高级别",
                    "cache_only": "仅查询缓存，不产生新计算",
                },
            },
        }

        payload = {
            "state": state,
            "model": self.model,
            "questions": questions,
        }
        return payload
    
    def call(
        self,
        prompt: str,
        system: str = "",
        max_tokens: int = 4096,
        temperature: float = 0.7,
    ) -> dict:
        """
        调用 TypeSafe API（四路原子决策）
        
        Args:
            prompt: 用户查询（SAC 格式）
            system: 系统指令（SAC 格式）
            max_tokens: 最大 token（TypeSafe 忽略此参数）
            temperature: 温度（TypeSafe 忽略此参数）
            
        Returns:
            dict: 包含 type, text, ok, latency_ms, model, raw_answers 的响应
        """
        t0 = time.time()
        
        if not self.api_key:
            return {
                "type": "typesafe",
                "text": "",
                "ok": False,
                "error": "TYPESAFE_API_KEY 未设置",
                "latency_ms": 0,
                "model": self.model,
            }
        
        payload = self._build_payload(prompt, system)
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "User-Agent": "SAC-Compiler/1.0",
        }
        
        req = urllib.request.Request(
            self.api_url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8")
                data = json.loads(raw)
            
            latency_ms = int((time.time() - t0) * 1000)
            answers = data.get("answers", {})
            
            # 解析四路原子决策
            parsed = self._parse_four_way_decision(answers)
            
            # 构建文本摘要（用于日志/显示）
            text_parts = [
                f"[真我] verdict={parsed.get('zhenwo_verdict', '?')} (conf={parsed.get('zhenwo_confidence', 0):.2f})",
                f"[自我] complexity={parsed.get('ziwo_complexity', '?')}/10",
                f"[极我] bias_risk={parsed.get('jiwo_bias_risk', 0):.2f}",
                f"[本我] exec_mode={parsed.get('benwo_exec_mode', '?')} (conf={parsed.get('benwo_confidence', 0):.2f})",
            ]
            
            return {
                "type": "typesafe",
                "text": " | ".join(text_parts),
                "ok": True,
                "latency_ms": latency_ms,
                "model": data.get("model", self.model),
                "usage": data.get("usage", {}),
                "raw_answers": answers,
                **parsed,  # 展开四路决策结果
            }
            
        except urllib.error.HTTPError as e:
            raw = b""
            try:
                raw = e.read()
            except Exception:
                pass
            return {
                "type": "typesafe",
                "text": "",
                "ok": False,
                "error": f"HTTP {e.code}: {raw[:200].decode('utf-8', 'ignore')}",
                "latency_ms": int((time.time() - t0) * 1000),
                "model": self.model,
            }
        except Exception as e:
            return {
                "type": "typesafe",
                "text": "",
                "ok": False,
                "error": f"{type(e).__name__}: {str(e)[:200]}",
                "latency_ms": int((time.time() - t0) * 1000),
                "model": self.model,
            }
    
    def _parse_four_way_decision(self, answers: dict) -> dict:
        """解析 TypeSafe 四路原子决策响应
        
        Returns:
            dict: 包含 zhenwo_verdict, ziwo_complexity, jiwo_bias_risk, benwo_exec_mode
        """
        result = {}
        
        # 真我：Choice
        zhenwo = answers.get("zhenwo_verdict", {})
        if zhenwo.get("type") == "choice":
            result["zhenwo_verdict"] = zhenwo.get("choice", "unknown")
            result["zhenwo_confidence"] = zhenwo.get("confidence", 0.0)
        
        # 自我：Score (返回 legend 索引位置的连续值，非 0-1)
        ziwo = answers.get("ziwo_complexity", {})
        if ziwo.get("type") == "score":
            # TypeSafe score 返回 legend 索引的连续位置（如 3.56 = 位于等级 3 和 4 之间）
            # 转换为 0-10 分制：score / (legend_size - 1) * 10
            raw_score = ziwo.get("score", 0.0)
            legend = ziwo.get("legend") or {}
            legend_size = len(legend) if legend else 6
            result["ziwo_complexity"] = round(raw_score / max(1, legend_size - 1) * 10, 1)
            result["ziwo_raw_score"] = raw_score
            result["ziwo_confidence"] = ziwo.get("confidence", 0.0)
        
        # 极我：Noul (0-1)
        jiwo = answers.get("jiwo_bias_check", {})
        if jiwo.get("type") == "noul":
            result["jiwo_bias_risk"] = jiwo.get("noul", 0.0)
        
        # 本我：Choice
        benwo = answers.get("benwo_exec_mode", {})
        if benwo.get("type") == "choice":
            result["benwo_exec_mode"] = benwo.get("choice", "unknown")
            result["benwo_confidence"] = benwo.get("confidence", 0.0)
        
        return result
    
    def quick_test(self) -> dict:
        """快速验证 API 连通性"""
        return self.call(
            prompt="验证 TypeSafe API 连接是否正常",
            system="这是一个连通性测试",
        )


def typesafe_sampler(upstream_name: str, prompt: str, system: str,
                     requested_model: str, max_tokens: int,
                     temperature: float) -> dict:
    """SAC 兼容的采样函数接口 — 可被 sampler 直接调用
    
    返回格式与 SAC 的 Signal 类兼容：
    - ok (bool)
    - text (str) — 响应文本
    - upstream (str) — 上游名称
    - latency_ms (int)
    - model (str)
    """
    adapter = TypeSafeAdapter()
    result = adapter.call(prompt, system, max_tokens, temperature)
    return {
        "ok": result["ok"],
        "text": result.get("text", ""),
        "upstream": upstream_name,
        "model": result.get("model", "jev-latest"),
        "latency_ms": result.get("latency_ms", 0),
        "error": result.get("error", ""),
    }


if __name__ == "__main__":
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    
    print("=== TypeSafe Adapter 自检 ===\n")
    
    # 检查环境变量
    api_key = os.environ.get("TYPESAFE_API_KEY")
    if not api_key:
        print("⚠️ TYPESAFE_API_KEY 未设置，尝试从配置文件读取")
        print("   请设置：export TYPESAFE_API_KEY=apikey_...")
        print("   或在 typesafe_upstream.json 中配置")
    else:
        print(f"✅ API Key 已设置 (长度: {len(api_key)})")
    
    # 快速测试
    adapter = TypeSafeAdapter()
    print(f"\n模型: {adapter.model}")
    print(f"API URL: {adapter.api_url}")
    
    print("\n--- 连通性测试 ---")
    result = adapter.quick_test()
    print(f"  ok={result['ok']}, latency={result['latency_ms']}ms, model={result.get('model')}")
    if result['ok']:
        print(f"  文本: {result['text'][:120]}")
    else:
        print(f"  错误: {result.get('error')}")
    
    print("\n=== TypeSafe Adapter 自检完成 ===")
