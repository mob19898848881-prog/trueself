#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
真我修真·三我协商引擎（三通道协商逻辑）

实现三我协商的核心逻辑，包括：
1. 从决策记录中提取可证伪预期
2. 根据预期生成三方对立方案
3. 计算三方的决策权重
4. 根据决策权重生成最终协商结果
5. 实现协商结果的闭环验证
"""

import json
import re
from datetime import datetime
from typing import Dict, List, Optional, Tuple


def extract_predictions(self_content: str) -> List[str]:
    """
    从自我产出的正题中提取可证伪预期（格式：- 预期1：若方案成立，<期限内> 应观测到 <可客观核实的指标>
    
    返回：提取的预期列表
    """
    pattern = r"- 预期(\d+):\s*若方案成立，<(\d+)内>\s*应观测到\s*(.+?)(?=\n|$)"
    matches = re.findall(pattern, self_content)
    return [f"预期{i+1}：{period}内应观测到{description}" for i, (period, description) in enumerate(matches)]


def generate_contrasting_plan(self_plan: str, shadow_risks: List[str]) -> Dict[str, str]:
    """
    根据自我方案和极我反题生成对立方案
    
    输入：
    - self_plan: 自我方案的核心内容
    - shadow_risks: 极我反题中列出的风险
    
    返回：
    - 对立方案的核心内容
    """
    # 从自我方案中提取核心假设
    core_assumptions = _extract_core_assumptions(self_plan)
    
    # 极我反题中提取的关键风险
    critical_risks = [risk for risk in shadow_risks if _is_critical_risk(risk)]
    
    # 生成对立方案
    if critical_risks:
        # 使用极我反题中的关键风险作为对立方案的核心
        contrast_plan = _construct_contrast_plan(critical_risks, core_assumptions)
        return {
            "type": "极我推荐",
            "content": contrast_plan,
            "risks": critical_risks,
            "assumptions": core_assumptions
        }
    else:
        # 如果极我没有明确风险，使用自我方案的替代路径
        return {
            "type": "替代方案",
            "content": _generate_fallback_contrast(self_plan),
            "risks": [],
            "assumptions": core_assumptions
        }


def _extract_core_assumptions(self_plan: str) -> List[str]:
    """
    从自我方案中提取核心假设
    """
    # 简单提取方案中提到的关键假设
    assumptions = []
    # 示例：提取 "假设X成立" 这样的句子
    assumption_pattern = r"(假设|假设.*?成立|基于.*?假设|前提是.*?)"
    matches = re.findall(assumption_pattern, self_plan)
    
    # 过滤重复的假设
    unique_assumptions = []
    seen = set()
    for match in matches:
        if match not in seen:
            unique_assumptions.append(match)
            seen.add(match)
    
    return unique_assumptions


def _is_critical_risk(risk: str) -> bool:
    """
    判断极我反题中的风险是否为关键风险
    """
    # 示例：如果风险包含 "致命" 或 "严重" 关键字，则判定为关键风险
    return "致命" in risk or "严重" in risk


def _construct_contrast_plan(risks: List[str], assumptions: List[str]) -> str:
    """
    根据极我反题中的关键风险构建对立方案
    """
    contrast_plan = """
    对立方案：基于极我反题中的关键风险构建，以避免自我方案中的核心风险
    
    核心假设：
    """
    for assumption in assumptions:
        contrast_plan += f"- {assumption}\n"
    
    contrast_plan += """
    方案核心：
    1. 采用与自我方案相反的策略，以最大化极我反题中的关键风险被避免
    2. 通过替代路径或不同的假设来减少核心风险
    
    具体措施：
    """
    for risk in risks:
        contrast_plan += f"- 避免 {risk}\n"
    
    return contrast_plan


def _generate_fallback_contrast(self_plan: str) -> str:
    """
    生成自我方案的替代方案
    """
    # 简单提取自我方案的核心步骤
    steps = re.findall(r"\d\.\s*(.+?)(?:\n\d\.|\n|$)", self_plan)
    
    contrast_plan = """
    对立方案：基于自我方案的替代路径
    
    核心假设：
    """
    for step in steps:
        contrast_plan += f"- 与自我方案相反的假设：{step}\n"
    
    contrast_plan += """
    方案核心：
    1. 采用与自我方案相反的策略，以最大化不同的结果
    2. 通过不同的假设和步骤来实现相同的目标
    
    具体措施：
    """
    # 简单示例，实际需要更复杂的逻辑
    contrast_plan += "- 使用不同的资源分配策略\n"
    
    return contrast_plan


def calculate_decision_weights(self_result: Dict, shadow_result: Dict, true_result: Dict) -> Dict:
    """
    根据三方结果计算决策权重
    
    输入：
    - self_result: 自我结果字典
    - shadow_result: 极我结果字典
    - true_result: 真我结果字典
    
    返回：
    - 权重字典：{self_weight: float, shadow_weight: float, true_weight: float}
    """
    # 计算权重基于通道可用性和结果质量
    weights = {
        "self_weight": 0.4,
        "shadow_weight": 0.3,
        "true_weight": 0.3
    }
    
    # 如果通道失效，权重降低
    if not self_result.get("ok", True):
        weights["self_weight"] = max(0.1, weights["self_weight"] * 0.8)
    if not shadow_result.get("ok", True):
        weights["shadow_weight"] = max(0.1, weights["shadow_weight"] * 0.8)
    if not true_result.get("ok", True):
        weights["true_weight"] = max(0.1, weights["true_weight"] * 0.8)
    
    # 如果极我反题中有关键风险，增加极我权重
    if shadow_result.get("content", "") and "致命" in shadow_result["content"]:
        weights["shadow_weight"] = min(0.9, weights["shadow_weight"] + 0.2)
    
    return weights


def generate_negotiation_result(
    topic: str,
    context: str,
    self_result: Dict,
    shadow_result: Dict,
    true_result: Dict,
    predictions: List[str]
) -> Dict:
    """
    生成三我协商的最终结果
    
    输入：
    - topic: 议题
    - context: 背景约束
    - self_result: 自我结果字典
    - shadow_result: 极我结果字典
    - true_result: 真我结果字典
    - predictions: 可证伪预期
    
    返回：
    - 协商结果字典
    """
    # 1. 提取可证伪预期
    extracted_predictions = extract_predictions(self_result.get("content", ""))
    
    # 2. 生成对立方案
    self_plan = self_result.get("content", "")
    contrast_plan = generate_contrasting_plan(self_plan, shadow_result.get("content", "").split("\n"))
    
    # 3. 计算决策权重
    weights = calculate_decision_weights(self_result, shadow_result, true_result)
    
    # 4. 生成协商结果
    negotiation_result = {
        "topic": topic,
        "context": context,
        "predictions": extracted_predictions,
        "self_plan": self_plan,
        "contrast_plan": contrast_plan,
        "weights": weights,
        "verdict": "待真我裁决",
        "decision_date": datetime.now().isoformat(timespec="seconds"),
        "status": "open",
        "channel_status": {
            "self": self_result.get("ok", True),
            "shadow": shadow_result.get("ok", True),
            "true": true_result.get("ok", True)
        }
    }
    
    return negotiation_result


def render_negotiation_report(result: Dict) -> str:
    """
    将协商结果渲染为Markdown报告
    """
    report = []
    
    # 标题
    report.append(f"# 三我协商报告 · {result['topic']}")
    report.append(f"> 协商时间：{result['decision_date']}")
    report.append("")
    
    # 议题和背景
    report.append("## 定境 · 议题")
    report.append(f"{result['topic']}")
    if result.get("context"):
        report.append("### 背景约束")
        report.append(f"{result['context']}")
    report.append("")
    
    # 可证伪预期
    report.append("## 可证伪预期")
    for i, prediction in enumerate(result.get("predictions", [])):
        report.append(f"{i+1}. {prediction}")
    report.append("")
    
    # 自我方案
    report.append("## 自我方案")
    report.append("```")
    report.append(result['self_plan'])
    report.append("```")
    report.append("")
    
    # 极我反题
    report.append("## 极我反题")
    # Handle both string and dictionary cases
    if isinstance(result['contrast_plan'], dict):
        contrast_content = result['contrast_plan'].get('content', '')
    else:
        contrast_content = str(result['contrast_plan'])
    
    # Ensure we have content to display
    if contrast_content:
        # Display full contrast plan content, similar to self_plan
        report.append("```")
        report.append(contrast_content)
        report.append("```")
    else:
        report.append("无对立方案内容")
    report.append("")
    
    # 决策权重
    report.append("## 决策权重分布")
    report.append(f"- 自我权重：{result['weights']['self_weight']:.2f}")
    report.append(f"- 极我权重：{result['weights']['shadow_weight']:.2f}")
    report.append(f"- 真我权重：{result['weights']['true_weight']:.2f}")
    report.append("")
    
    # 协商结果
    report.append("## 协商结果")
    report.append("| 项目 | 内容 |")
    report.append("|------|-------|")
    report.append(f"| 协商结果 | 待真我裁决（用户最终决定） |")
    pred = result['predictions'][:3]
    report.append(f"| 预期验证 | {pred}... |")
    cs = result['channel_status']
    report.append(f"| 通道可用性 | 自我:{cs['self']} 极我:{cs['shadow']} 真我:{cs['true']} |")
    report.append("")
    
    # 协商建议
    report.append("## 协商建议")
    report.append("根据三方结果，建议真我考虑以下内容：")
    report.append("- 自我方案的核心假设和可证伪预期")
    report.append("- 极我反题中提到的关键风险")
    report.append("- 真我裁决辅助的参考意见")
    
    return "\n".join(report)


def update_negotiation_result(result: Dict, decision: str, note: str = "") -> Dict:
    """
    更新协商结果，标记为已裁决
    """
    result.update({
        "verdict": decision,
        "decision_date": datetime.now().isoformat(timespec="seconds"),
        "human_note": note,
        "status": "settled"
    })
    
    return result


def log_negotiation_result(result: Dict, path: str) -> None:
    """
    将协商结果写入文件
    """
    with open(path, "w", encoding="utf-8") as f:
        f.write(render_negotiation_report(result))
        f.write("\n" + "="*80 + "\n")
        f.write(f"# 协商结果记录")
        f.write(f"\n> 协商时间：{result['decision_date']}")
        f.write(f"\n> 协商结果：{result['verdict']}")
        f.write(f"\n> 用户备注：{result.get('human_note', '')}")
        
        # 添加预测误差报告部分
        f.write("\n" + "="*80 + "\n")
        f.write("## 预测误差报告")
        f.write(f"\n> 预期数量：{len(result['predictions'])} 条")
        
        # 如果有预测结果，可以在这里添加
        f.write("\n> 待真我裁决后，将生成预测误差报告以供复盘")