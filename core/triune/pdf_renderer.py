"""
PDF Renderer for 三我协商引擎
支持封面 + 无限页章节模式，完整的中文排版与页码/目录/水印
"""

import os
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Any
from datetime import datetime
from jinja2 import Environment, FileSystemLoader, Template

from negotiation import generate_negotiation_result, render_negotiation_report


class PDFRenderer:
    """PDF渲染引擎 - 两遍法生成（首遍生成HTML+目录，二遍回填页码）"""
    
    def __init__(self, template_dir: Optional[str] = None, style_config_path: Optional[str] = None):
        self.template_dir = template_dir or str(Path(__file__).parent / "templates")
        self.style_config = self._load_style_config(style_config_path)
        self.env = Environment(loader=FileSystemLoader(self.template_dir))
        self.temp_dir = Path(tempfile.gettempdir()) / "triune_pdf"
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        
    def _load_style_config(self, config_path: Optional[str]) -> Dict:
        """加载样式配置"""
        if config_path and Path(config_path).exists():
            with open(config_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        
        default_config = Path(__file__).parent / "templates" / "style_config.json"
        if default_config.exists():
            with open(default_config, 'r', encoding='utf-8') as f:
                return json.load(f)
        
        # 返回默认配置
        return {
            "page": {"size": "A4", "margins": {"top": "2cm", "bottom": "2cm", "left": "2cm", "right": "2cm"}},
            "fonts": {"primary": {"family": "Microsoft YaHei", "size": "12pt"}},
            "colors": {"primary": "#000000"},
            "header_footer": {"show_page_numbers": True},
            "toc": {"enabled": True},
            "watermark": {"enabled": True}
        }
    
    def render_negotiation_to_pdf(
        self,
        topic: str,
        context: str,
        self_result: Dict,
        shadow_result: Dict,
        true_result: Dict,
        output_path: str,
        decision: Optional[str] = None,
        note: Optional[str] = None
    ) -> bool:
        """
        将协商结果渲染为PDF
        
        Args:
            topic: 议题标题
            context: 背景约束
            self_result: 自我结果
            shadow_result: 极我结果
            true_result: 真我结果
            output_path: 输出PDF路径
            decision: 真我裁决结果
            note: 用户备注
            
        Returns:
            是否成功
        """
        # 1. 执行协商
        negotiation_result = generate_negotiation_result(
            topic=topic,
            context=context,
            self_result=self_result,
            shadow_result=shadow_result,
            true_result=true_result,
            predictions=[]
        )
        
        # 2. 如果有裁决，更新结果
        if decision:
            negotiation_result = self._apply_decision(negotiation_result, decision, note)
        
        # 3. 生成Markdown报告
        md_report = render_negotiation_report(negotiation_result)
        
        # 4. 转换为HTML并生成PDF
        return self._markdown_to_pdf(md_report, output_path, negotiation_result)
    
    def _apply_decision(self, result: Dict, decision: str, note: Optional[str]) -> Dict:
        """应用真我裁决"""
        from negotiation import update_negotiation_result
        return update_negotiation_result(result, decision, note or "")
    
    def _markdown_to_pdf(self, markdown_content: str, output_path: str, negotiation_data: Dict) -> bool:
        """将Markdown转换为PDF（两遍法）"""
        try:
            # 准备模板数据
            template_data = self._prepare_template_data(negotiation_data, markdown_content)
            
            # 第一遍：生成HTML
            html_path = self.temp_dir / f"{Path(output_path).stem}_pass1.html"
            self._render_html(template_data, str(html_path), pass_num=1)
            
            # 第二遍：使用WeasyPrint生成PDF（自动处理页码、目录、水印）
            return self._html_to_pdf(str(html_path), output_path)
            
        except Exception as e:
            print(f"PDF生成失败: {e}")
            return False
    
    def _prepare_template_data(self, negotiation_data: Dict, markdown_content: str) -> Dict:
        """准备模板数据"""
        channel_status = negotiation_data.get("channel_status", {})
        
        # 解析markdown中的预测预期
        predictions = negotiation_data.get("predictions", [])
        self_plan = negotiation_data.get("self_plan", "")
        
        # Handle both string and dictionary cases for contrast_plan
        raw_contrast_plan = negotiation_data.get("contrast_plan", "")
        if isinstance(raw_contrast_plan, dict):
            contrast_plan = raw_contrast_plan.get("content", "")
        else:
            contrast_plan = str(raw_contrast_plan)
        
        weights = negotiation_data.get("weights", {})
        
        return {
            "title": negotiation_data.get("topic", "三我协商报告"),
            "date": negotiation_data.get("decision_date", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            "status": negotiation_data.get("status", "open"),
            "channel_status": channel_status,
            "predictions": predictions,
            "self_plan": self_plan,
            "contrast_plan": contrast_plan,
            "weights": {
                "self_weight": weights.get("self_weight", 0) * 100 if weights.get("self_weight", 0) < 1 else weights.get("self_weight", 0),
                "shadow_weight": weights.get("shadow_weight", 0) * 100 if weights.get("shadow_weight", 0) < 1 else weights.get("shadow_weight", 0),
                "true_weight": weights.get("true_weight", 0) * 100 if weights.get("true_weight", 0) < 1 else weights.get("true_weight", 0)
            },
            "verdict": negotiation_data.get("verdict", "待真我裁决"),
            "human_note": negotiation_data.get("human_note", ""),
            "markdown_content": markdown_content
        }
    
    def _render_html(self, data: Dict, output_path: str, pass_num: int = 1) -> None:
        """渲染HTML模板"""
        template = self.env.get_template("cover_template.j2")
        
        # 注入CSS样式
        css = self._generate_css()
        
        html_content = template.render(
            **data,
            css=css,
            pass_num=pass_num
        )
        
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(html_content)
    
    def _generate_css(self) -> str:
        """生成内联CSS"""
        config = self.style_config
        fonts = config.get("fonts", {})
        colors = config.get("colors", {})
        page = config.get("page", {})
        margins = page.get("margins", {})
        
        # fonts.primary is a string (font family), not an object
        primary_font = fonts.get("primary", "Microsoft YaHei, PingFang SC, sans-serif")
        font_family = primary_font
        
        # Extract font size and line height from fonts if they exist as separate properties
        font_size = fonts.get('size', '12pt')
        line_height = fonts.get('line_height', 1.6)
        
        return f"""
        @page {{
            size: {page.get('size', 'A4')};
            margin: {margins.get('top', '2cm')} {margins.get('right', '2cm')} {margins.get('bottom', '2cm')} {margins.get('left', '2cm')};
            @bottom-center {{
                content: counter(page) " / " counter(pages);
                font-family: {font_family};
                font-size: 10pt;
                color: #666;
            }}
        }}
        
        body {{
            font-family: {font_family};
            line-height: {line_height};
            color: {colors.get('text', '#333')};
            font-size: {font_size};
        }}
        
        .cover {{
            text-align: center;
            padding: 30%;
            border: 2px solid {colors.get('primary', '#333')};
            margin-bottom: 2cm;
            page-break-after: always;
        }}
        
        .title {{ font-size: 2.5cm; font-weight: bold; margin-bottom: 1cm; color: {colors.get('text', '#000')}; }}
        .subtitle {{ font-size: 1.5cm; margin: 0.5cm 0; color: {colors.get('text_dim', '#666')}; }}
        .meta {{ margin-top: 2cm; font-size: 1cm; color: {colors.get('text_dim', '#666')}; }}
        
        .toc {{ page-break-before: always; margin-top: 1cm; }}
        .toc h2 {{ font-size: 1.8cm; margin-bottom: 0.5cm; color: {colors.get('text', '#000')}; }}
        .toc-list {{ font-size: 1cm; line-height: 2; }}
        
        .content {{ page-break-before: always; margin-top: 1cm; }}
        .section {{ margin-bottom: 1cm; }}
        .section h2 {{ font-size: 1.5cm; margin-bottom: 0.5cm; color: {colors.get('text', '#000')}; border-bottom: 2px solid {colors.get('primary', '#333')}; padding-bottom: 0.2cm; }}
        .section h3 {{ font-size: 1.2cm; margin: 0.5cm 0; color: {colors.get('text_dim', '#333')}; }}
        
        table {{ width: 100%; border-collapse: collapse; margin: 0.5cm 0; }}
        th, td {{ border: 1px solid {colors.get('border', '#333')}; padding: 0.3cm; text-align: left; }}
        th {{ background-color: {colors.get('background', '#f5f5f5')}; font-weight: bold; color: {colors.get('primary', '#000')}; }}
        
        .warning {{ background-color: #fff3cd; border-left: 4px solid {colors.get('warning', '#ffc107')}; padding: 0.5cm; margin: 0.5cm 0; }}
        .success {{ background-color: #d4edda; border-left: 4px solid {colors.get('success', '#28a745')}; padding: 0.5cm; margin: 0.5cm 0; }}
        
        .watermark {{
            position: fixed;
            top: 50%; left: 50%;
            transform: translate(-50%, -50%) rotate(45deg);
            font-size: 8cm;
            color: rgba(0,0,0,0.05);
            pointer-events: none;
            z-index: -1;
            white-space: nowrap;
        }}
        
        pre {{ font-family: {fonts.get('mono', 'Consolas')}, monospace; white-space: pre-wrap; }}
        code {{ font-family: {fonts.get('mono', 'Consolas')}, monospace; }}
        """
    
    def _html_to_pdf(self, html_path: str, output_path: str) -> bool:
        """使用WeasyPrint将HTML转换为PDF"""
        try:
            # 确保输出目录存在
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            
            # 使用WeasyPrint
            cmd = [
                "python", "-m", "weasyprint",
                html_path,
                output_path
            ]
            
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            
            if result.returncode != 0:
                print(f"WeasyPrint错误: {result.stderr}")
                # 尝试备选方案：使用playwright
                return self._html_to_pdf_playwright(html_path, output_path)
            
            print(f"PDF生成成功: {output_path}")
            return True
            
        except subprocess.TimeoutExpired:
            print("PDF生成超时")
            return False
        except Exception as e:
            print(f"PDF生成异常: {e}")
            return False
    
    def _html_to_pdf_playwright(self, html_path: str, output_path: str) -> bool:
        """备选方案：使用Playwright生成PDF"""
        try:
            from playwright.sync_api import sync_playwright
            
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page()
                page.goto(f"file://{html_path}")
                
                # 等待渲染完成
                page.wait_for_load_state("networkidle")
                
                # 生成PDF
                page.pdf(
                    path=output_path,
                    format="A4",
                    margin={"top": "2cm", "bottom": "2cm", "left": "2cm", "right": "2cm"},
                    print_background=True,
                    display_header_footer=True,
                    header_template="",
                    footer_template='<div style="font-size:10px; text-align:center; width:100%;">'
                                    '<span class="pageNumber"></span> / '
                                    '<span class="totalPages"></span>'
                                    '</div>'
                )
                browser.close()
            
            print(f"Playwright PDF生成成功: {output_path}")
            return True
            
        except ImportError:
            print("Playwright未安装，无法使用备选方案")
            return False
        except Exception as e:
            print(f"Playwright PDF生成失败: {e}")
            return False
    
    def render_multi_chapter_pdf(
        self,
        chapters: List[Dict],
        output_path: str,
        cover_data: Optional[Dict] = None
    ) -> bool:
        """
        多章节PDF生成（封面 + 无限页章节）
        
        Args:
            chapters: 章节列表，每项包含 title, content, optional metadata
            output_path: 输出路径
            cover_data: 封面数据（可选）
            
        Returns:
            是否成功
        """
        try:
            # 生成完整HTML
            full_html = self._build_full_html(chapters, cover_data)
            
            # 写入临时文件
            html_path = self.temp_dir / f"{Path(output_path).stem}_full.html"
            with open(html_path, 'w', encoding='utf-8') as f:
                f.write(full_html)
            
            # 转换为PDF
            return self._html_to_pdf(str(html_path), output_path)
            
        except Exception as e:
            print(f"多章节PDF生成失败: {e}")
            return False
    
    def _build_full_html(self, chapters: List[Dict], cover_data: Optional[Dict]) -> str:
        """构建完整的多章节HTML"""
        config = self.style_config
        css = self._generate_css()
        
        # 封面
        cover_html = ""
        if cover_data:
            cover_template = self.env.get_template("cover_template.j2")
            cover_html = cover_template.render(**cover_data, css=css)
        
        # 章节
        chapter_template = self.env.get_template("chapter_template.j2")
        chapters_html = ""
        
        for i, chapter in enumerate(chapters):
            chapter_data = {
                "chapter_title": chapter.get("title", f"第{i+1}章"),
                "page": i + 1,
                "last_page": len(chapters),
                "content": chapter.get("content", ""),
                "loop": type('obj', (object,), {'last': i == len(chapters) - 1})()
            }
            chapters_html += chapter_template.render(**chapter_data)
        
        # 组合完整HTML
        return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <title>{cover_data.get('title', '文档') if cover_data else '文档'}</title>
    <style>{css}</style>
</head>
<body>
    {cover_html}
    {chapters_html}
</body>
</html>"""


# 便捷函数
def render_negotiation_pdf(
    topic: str,
    context: str,
    self_result: Dict,
    shadow_result: Dict,
    true_result: Dict,
    output_path: str,
    decision: Optional[str] = None,
    note: Optional[str] = None
) -> bool:
    """快速生成协商PDF"""
    renderer = PDFRenderer()
    return renderer.render_negotiation_to_pdf(
        topic, context, self_result, shadow_result, true_result,
        output_path, decision, note
    )


if __name__ == "__main__":
    # 测试
    renderer = PDFRenderer()
    
    test_result = renderer.render_negotiation_to_pdf(
        topic="测试议题：是否启用新架构",
        context="当前系统运行稳定，但新架构有性能提升潜力",
        self_result={"content": "建议渐进式迁移，保持兼容性", "ok": True},
        shadow_result={"content": "风险：迁移可能破坏现有功能，回滚成本高", "ok": True},
        true_result={"content": "参考意见：分阶段验证，设置熔断机制", "ok": True},
        output_path="./test_negotiation.pdf"
    )
    
    print(f"测试结果: {'成功' if test_result else '失败'}")