#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
三我协商系统 PDF 生成模块
实现协商结果到PDF的完整转换流程
"""

import os
import sys
import json
import argparse
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from datetime import datetime

from negotiation import generate_negotiation_result, render_negotiation_report, update_negotiation_result
from pdf_renderer import PDFRenderer, render_negotiation_pdf


class NegotiationPDFGenerator:
    """三我协商系统 PDF 生成器"""
    
    def __init__(self, output_dir: str = "output"):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.renderer = PDFRenderer()
        
    def generate_pdf_from_negotiation(
        self,
        topic: str,
        context: str,
        self_result: Dict,
        shadow_result: Dict,
        true_result: Dict,
        decision: Optional[str] = None,
        note: Optional[str] = None,
        output_path: Optional[str] = None
    ) -> Tuple[bool, str]:
        """
        从协商结果生成PDF
        
        Args:
            topic: 议题
            context: 背景约束
            self_result: 自我结果
            shadow_result: 极我结果
            true_result: 真我结果
            decision: 真我裁决结果
            note: 用户备注
            output_path: 输出路径（可选，自动生成文件名）
            
        Returns:
            Tuple[bool, str]: (成功, PDF路径)
        """
        # 1. 执行协商
        predictions = self_result.get("predictions", [])
        negotiation_result = generate_negotiation_result(
            topic=topic,
            context=context,
            self_result=self_result,
            shadow_result=shadow_result,
            true_result=true_result,
            predictions=predictions
        )
        
        # 2. 应用裁决
        if decision:
            negotiation_result = update_negotiation_result(negotiation_result, decision, note or "")
        
        # 3. 生成PDF
        if not output_path:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_path = self.output_dir / f"negotiation_{timestamp}.pdf"
        
        success = render_negotiation_pdf(
            topic=topic,
            context=context,
            self_result=self_result,
            shadow_result=shadow_result,
            true_result=true_result,
            output_path=str(output_path),
            decision=decision,
            note=note
        )
        
        return success, str(output_path)
    
    def generate_pdf_from_markdown(
        self,
        markdown_path: str,
        output_path: Optional[str] = None
    ) -> Tuple[bool, str]:
        """
        从Markdown协商报告生成PDF
        """
        try:
            with open(markdown_path, 'r', encoding='utf-8') as f:
                markdown_content = f.read()
            
            # 解析Markdown
            negotiation_data = self._parse_markdown(markdown_content)
            
            # 生成PDF
            if not output_path:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                output_path = self.output_dir / f"negotiation_{timestamp}.pdf"
            
            success = self.renderer._markdown_to_pdf(markdown_content, str(output_path), negotiation_data)
            
            return success, str(output_path)
            
        except Exception as e:
            print(f"PDF生成失败: {e}")
            return False, ""
    
    def _parse_markdown(self, markdown: str) -> Dict:
        """解析Markdown协商报告"""
        data = {
            "topic": "",
            "context": "",
            "predictions": [],
            "self_plan": "",
            "contrast_plan": "",
            "weights": {"self_weight": 0, "shadow_weight": 0, "true_weight": 0},
            "verdict": "",
            "decision_date": "",
            "status": ""
        }
        
        # 解析逻辑（简化版）
        lines = markdown.split('\n')
        in_section = False
        
        for line in lines:
            if line.startswith("## 定境 · 议题"):
                in_section = True
                continue
            if in_section and line.startswith("### 背景约束"):
                data["context"] = line[6:].strip()
            if line.startswith("## 可证伪预期"):
                in_section = True
                continue
            if in_section and line.startswith("### "):
                data["predictions"].append(line[4:].strip())
            if line.startswith("## 自我方案"):
                in_section = True
                self_plan_lines = []
                in_code_block = False
                continue
            if in_section and line.startswith("```"):
                if not in_code_block:
                    in_code_block = True
                else:
                    in_code_block = False
                    data["self_plan"] = "\n".join(self_plan_lines)
            elif in_code_block:
                self_plan_lines.append(line)
            if line.startswith("## 极我反题"):
                in_section = True
                contrast_plan_lines = []
                in_code_block = False
                continue
            if in_section and line.startswith("```"):
                if not in_code_block:
                    in_code_block = True
                else:
                    in_code_block = False
                    data["contrast_plan"] = "\n".join(contrast_plan_lines)
            elif in_code_block:
                contrast_plan_lines.append(line)
            if line.startswith("## 决策权重分布"):
                in_section = True
                continue
            if in_section and line.startswith("- 自我权重:"):
                data["weights"]["self_weight"] = float(line[8:].strip().split("%")[0])
            if in_section and line.startswith("- 极我权重:"):
                data["weights"]["shadow_weight"] = float(line[8:].strip().split("%")[0])
            if in_section and line.startswith("- 真我权重:"):
                data["weights"]["true_weight"] = float(line[8:].strip().split("%")[0])
            if line.startswith("## 协商结果"):
                in_section = True
                continue
            if line.startswith("| 协商结果 |"):
                data["verdict"] = line.split("|")[2].strip()
        
        return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="三我协商系统 PDF 生成器")
    parser.add_argument("--topic", required=True, help="议题标题")
    parser.add_argument("--context", required=True, help="背景约束")
    parser.add_argument("--self-result", required=True, help="自我结果JSON文件")
    parser.add_argument("--shadow-result", required=True, help="极我结果JSON文件")
    parser.add_argument("--true-result", required=True, help="真我结果JSON文件")
    parser.add_argument("--decision", help="真我裁决结果")
    parser.add_argument("--note", help="用户备注")
    parser.add_argument("--output", help="输出PDF路径")
    parser.add_argument("--markdown", help="从Markdown文件生成PDF")
    
    args = parser.parse_args()
    
    generator = NegotiationPDFGenerator()
    
    if args.markdown:
        # 从Markdown生成PDF
        success, output_path = generator.generate_pdf_from_markdown(args.markdown, args.output)
        print(f"PDF生成{'成功' if success else '失败'}: {output_path}")
    else:
        # 从协商结果生成PDF
        with open(args.self_result) as f:
            self_result = json.load(f)
        with open(args.shadow_result) as f:
            shadow_result = json.load(f)
        with open(args.true_result) as f:
            true_result = json.load(f)
        
        success, output_path = generator.generate_pdf_from_negotiation(
            topic=args.topic,
            context=args.context,
            self_result=self_result,
            shadow_result=shadow_result,
            true_result=true_result,
            decision=args.decision,
            note=args.note,
            output_path=args.output
        )
        
        print(f"PDF生成{'成功' if success else '失败'}: {output_path}")