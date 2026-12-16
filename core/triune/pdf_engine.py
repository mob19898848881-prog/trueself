#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
真我修真·三我协商引擎 - PDF生成引擎
实现协商结果到PDF的转换逻辑，支持无限章节扩展
"""

import json
import re
import os
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from jinja2 import Environment, FileSystemLoader


class PDFEngine:
    """PDF生成引擎 - 将协商结果转换为结构化PDF文档"""
    
    def __init__(self, output_dir: str = "./output"):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        
        # 加载Jinja2模板
        self.env = Environment(
            loader=FileSystemLoader(str(Path(__file__).parent / "templates")),
            autoescape=False
        )
        
        # 创建模板目录
        self.template_dir = Path(__file__).parent / "templates"
        if not self.template_dir.exists():
            self.template_dir.mkdir(exist_ok=True)
            
        # 预加载常用模板
        self.templates = {
            'cover': 'cover_template.j2',
            'intro': 'intro_template.j2',
            'chapter': 'chapter_template.j2',
            'appendix': 'appendix_template.j2',
            'footer': 'footer_template.j2'
        }
    
    def render_pdf(self, negotiation_result: Dict, output_format: str = "pdf") -> Path:
        """
        将协商结果渲染为PDF文件
        
        参数:
        - negotiation_result: 协商结果字典
        - output_format: 输出格式（目前仅支持pdf）
        
        返回:
        - Path: 生成的PDF文件路径
        """
        if output_format != "pdf":
            raise ValueError(f"不支持的输出格式: {output_format}")
            
        # 1. 准备渲染数据
        render_data = self._prepare_render_data(negotiation_result)
        
        # 2. 加载模板
        env = self.env
        template = env.get_template(self.templates['cover'])
        
        # 3. 渲染PDF内容
        pdf_content = template.render(**render_data)
        
        # 4. 生成PDF文件
        output_path = self.output_dir / f"negotiation_report_{datetime.now().strftime('%Y%m%d-%H%M%S')}.pdf"
        
        # 使用weasyprint渲染HTML为PDF
        from weasyprint import HTML
        HTML(string=pdf_content).write_pdf(str(output_path))
        
        return output_path
    
    def _prepare_render_data(self, result: Dict) -> Dict:
        """准备渲染所需数据"""
        # 基础信息
        data = {
            'title': f"三我协商报告 · {result['topic']}",
            'date': result['decision_date'],
            'predictions': result['predictions'],
            'self_plan': result['self_plan'],
            'contrast_plan': result['contrast_plan'],
            'weights': result['weights'],
            'status': result['status'],
            'channel_status': result['channel_status'],
            'verdict': result['verdict']
        }
        
        # 添加协商建议
        data['negotiation_suggestions'] = [
            "基于自我方案的可证伪预期进行验证",
            "审慎对待极我反题中的关键风险预警",
            "真我的裁决权始终是最终决定权",
            "协商过程需保持信息透明与追溯性"
        ]
        
        return data
    
    def generate_chapter_pdf(self, content: str, chapter_title: str, output_path: str) -> Path:
        """生成单章PDF文件"""
        template = self.env.get_template(self.templates['chapter'])
        render_data = {
            'chapter_title': chapter_title,
            'content': content,
            'page': 1
        }
        html_content = template.render(**render_data)
        from weasyprint import HTML
        HTML(string=html_content).write_pdf(output_path)
        return Path(output_path)


class NegotiationParser:
    """协商结果解析器 - 将协商结果转换为结构化数据"""
    
    @staticmethod
    def parse_negotiation_result(md_path: str) -> Dict:
        """解析协商结果Markdown文件"""
        with open(md_path, 'r', encoding='utf-8') as f:
            content = f.read()
            
        # 提取关键信息
        data = {
            'topic': _extract_field(content, '## 定境 · 议题', '# '),
            'context': _extract_field(content, '### 背景约束', '### '),
            'predictions': _extract_predictions(content),
            'self_plan': _extract_field(content, '## 自我方案', '`'),
            'contrast_plan': _extract_field(content, '## 极我反题', '`'),
            'verdict': _extract_field(content, '## 归一 · 真我裁决', '| '),
            'decision_date': _extract_field(content, '## 定境 · 议题', '· '),
            'status': 'open'  # 可根据实际情况更新
        }
        
        # 提取通道状态
        channel_status = {}
        for role in ['self', 'shadow', 'true']:
            status_field = f"### {role.capitalize()} · {role.capitalize()} · {role.capitalize()} · {role.capitalize()} · {role.capitalize()} · {role.capitalize()}"
            if role in content:
                # 从代码中提取实际状态
                content_section = _extract_section(content, f"### {role.capitalize()} · {role.capitalize()} · {role.capitalize()} · {role.capitalize()} · {role.capitalize()}")
                channel_status[role] = 'ok' if 'OK' in content_section else 'degraded'
            else:
                channel_status[role] = 'unknown'
                
        data['channel_status'] = channel_status
        return data
    
    @staticmethod
    def _extract_field(content: str, header: str, prefix: str) -> str:
        """提取特定字段内容"""
        lines = content.split('\n')
        in_section = False
        result_lines = []
        
        for line in lines:
            if line.strip() == header:
                in_section = True
                continue
            if in_section:
                if line.strip() == '' and result_lines:
                    break
                if line.strip().startswith(prefix):
                    content_part = line[len(prefix):].strip()
                    if content_part:
                        result_lines.append(content_part)
                        
        return '\n'.join(result_lines) if result_lines else ''
    
    @staticmethod
    def _extract_predictions(content: str) -> List[str]:
        """提取可证伪预期"""
        predictions = []
        lines = content.split('\n')
        in_section = False
        
        for line in lines:
            if '## 可证伪预期' in line:
                in_section = True
                continue
            if in_section and line.strip() and not line.startswith('|'):
                if '|' in line or '---' in line:
                    continue  # 跳过表格
                if line.strip():
                    predictions.append(line.strip())
                    
        return predictions
    
    @staticmethod
    def _extract_section(content: str, header: str) -> str:
        """提取特定章节内容（支持段落内空行，遇到下一个 ## 标题或文档结束才停止）"""
        lines = content.split('\n')
        start_idx = -1
        
        for i, line in enumerate(lines):
            if line.strip() == header:
                start_idx = i + 1
                break
        
        if start_idx == -1:
            return ''
        
        # 从 start_idx 开始找下一个 ## 标题或文档结束
        end_idx = len(lines)
        for j in range(start_idx, len(lines)):
            stripped = lines[j].strip()
            if stripped.startswith('## '):
                end_idx = j
                break
        
        # 返回内容，保留内部空行（段落分隔）
        return '\n'.join(lines[start_idx:end_idx]).strip()