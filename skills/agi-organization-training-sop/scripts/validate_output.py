#!/usr/bin/env python3
"""
validate_output.py - AGI Organization Training SOP 输出验证工具
用途：对任务输出进行格式、结构与约束的自动化验证
"""

import json
import os
import re
from datetime import datetime
from pathlib import Path

# ==================== 配置区 ====================

# 任务类型定义（扩展时在此添加）
TASK_TYPES = {
    "novel_outline": {
        "required_fields": ["ch_number", "title", "high_concept", "core_conflict", "scene", "fun_point", "hook", "cost"],
        "min_chapters": 1,
        "max_chapters": 100,
        "required_keywords": ["深度", "冲突", "转折", "悬念"],
        "forbidden_chars": ["——", "..."],  # 禁止字符污染
        "min_words_per_chapter": 2000,
    },
    "script_outline": {
        "required_fields": ["scene_id", "title", "characters", "dialogue_flow", "scene_description"],
        "min_scenes": 5,
        "max_scenes": 50,
        "required_keywords": ["冲突", "目标", "障碍"],
        "forbidden_chars": ["——", "..."],
    },
    "knowledge_summary": {
        "required_fields": ["topic", "source", "key_points", "conclusion"],
        "min_points": 3,
        "max_points": 15,
        "required_keywords": ["核心", "总结", "建议"],
        "forbidden_chars": ["——", "..."],
    }
}

# 审计日志路径模板
AUDIT_LOG_TEMPLATE = "depth_audit_log_{date}.md"

# ==================== 工具函数 ====================

def validate_structure(data: dict, task_type: str) -> dict:
    """验证结构完整性"""
    if task_type not in TASK_TYPES:
        return {"valid": False, "error": f"未知任务类型: {task_type}"}
    
    schema = TASK_TYPES[task_type]
    errors = []
    
    # 检查必填字段
    for field in schema["required_fields"]:
        if field not in data:
            errors.append(f"缺失必填字段: {field}")
    
    # 检查章节数量
    if "ch_number" in data:
        try:
            chapters = len(data["ch_number"])
            if chapters < schema["min_chapters"] or chapters > schema["max_chapters"]:
                errors.append(f"章节数量异常: {chapters} (限制: {schema['min_chapters']}-{schema['max_chapters']})")
        except:
            errors.append("章节计数失败，数据格式不符")
    
    # 检查关键词
    if "required_keywords" in schema:
        for kw in schema["required_keywords"]:
            if kw not in str(data).lower():
                errors.append(f"缺失关键词: {kw}")
    
    # 检查特殊字符
    if "forbidden_chars" in schema:
        for char in schema["forbidden_chars"]:
            if char in str(data):
                errors.append(f"检测到禁用字符: {char}")
    
    return {"valid": len(errors) == 0, "errors": errors}

def validate_word_count(data: str, task_type: str) -> dict:
    """验证字数约束"""
    if task_type not in TASK_TYPES:
        return {"valid": True, "error": "未知任务类型"}
    
    schema = TASK_TYPES[task_type]
    result = {"valid": True, "error": "无字数约束"}
    
    if "min_words_per_chapter" in schema:
        chapters_content = re.split(r'^\d+\.(?=\s|$)', str(data), flags=re.MULTILINE)
        for i, chapter in enumerate(chapters_content):
            if len(chapter.strip()) < schema["min_words_per_chapter"]:
                result["valid"] = False
                result["error"] = f"第 {i+1} 章字数不足: {len(chapter.strip())} 字"
    
    return result

def validate_output_file(file_path: str, task_type: str) -> dict:
    """完整验证流程：文件存在性 → 结构 → 内容 → 约束"""
    result = {"valid": True, "errors": []}
    
    # 1. 文件存在性
    if not os.path.exists(file_path):
        result["valid"] = False
        result["errors"].append(f"文件不存在: {file_path}")
        return result
    
    # 2. 读取内容
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
    except Exception as e:
        result["valid"] = False
        result["errors"].append(f"读取文件失败: {e}")
        return result
    
    # 3. 结构验证
    if "ch_number" in content:  # 假设是小说大纲
        data = {"ch_number": content.split("##")[1:] if "##" in content else []}
        struct_result = validate_structure(data, task_type)
        result["errors"].extend(struct_result["errors"])
        if not struct_result["valid"]:
            result["valid"] = False
    
    # 4. 字数验证
    content_result = validate_word_count(content, task_type)
    if "errors" in content_result:
        result["errors"].extend(content_result["errors"])
    elif not content_result["valid"]:
        result["errors"].append(content_result.get("error", "字数验证失败"))
    if not content_result["valid"]:
        result["valid"] = False

    return result

def generate_audit_log(task_type: str, file_path: str, validation_result: dict, audit_date: str = None) -> str:
    """生成审计日志"""
    if audit_date is None:
        audit_date = datetime.now().strftime("%Y%m%d")
    
    log_path = os.path.join(os.path.dirname(file_path), AUDIT_LOG_TEMPLATE.format(date=audit_date))
    
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        content_len = len(content)
    except:
        content_len = "未知"
    
    with open(log_path, 'a', encoding='utf-8') as f:
        f.write(f"# 审计记录 - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"## 任务类型: {task_type}\n")
        f.write(f"## 文件路径: {file_path}\n")
        f.write(f"## 审计时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        
        if validation_result["valid"]:
            f.write("### ✅ 验证通过\n")
        else:
            f.write("### ❌ 验证未通过\n")
            for error in validation_result["errors"]:
                f.write(f"- {error}\n")
        
        f.write(f"### 文件大小: {os.path.getsize(file_path)} 字节\n")
        f.write(f"### 字数统计: {content_len} 字符\n")
        f.write("\n---\n\n")
    
    return log_path

# ==================== 主入口 ====================

def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="AGI Output Validation Tool")
    parser.add_argument("file_path", help="任务输出文件的完整路径")
    parser.add_argument("--task-type", required=True, choices=list(TASK_TYPES.keys()), 
                       help="任务类型：novel_outline, script_outline, knowledge_summary")
    parser.add_argument("--output-log", action="store_true", 
                       help="生成审计日志")
    
    args = parser.parse_args()
    
    # 1. 验证文件
    if not os.path.isfile(args.file_path):
        print(f"❌ 错误: 文件不存在 {args.file_path}")
        return 1
    
    # 2. 读取内容
    try:
        with open(args.file_path, 'r', encoding='utf-8') as f:
            content = f.read()
    except Exception as e:
        print(f"❌ 读取文件失败: {e}")
        return 1
    
    # 3. 结构与内容验证
    validation_result = validate_output_file(args.file_path, args.task_type)
    
    # 4. 输出结果
    if validation_result["valid"]:
        print("✅ 验证通过")
        if args.output_log:
            log_path = generate_audit_log(args.task_type, args.file_path, validation_result)
            print(f"📝 审计日志已生成: {log_path}")
    else:
        print("❌ 验证未通过，发现以下问题:")
        for error in validation_result["errors"]:
            print(f"   - {error}")
        if args.output_log:
            log_path = generate_audit_log(args.task_type, args.file_path, validation_result)
            print(f"📝 审计日志已生成: {log_path}")
        return 1
    
    return 0

if __name__ == "__main__":
    exit(main())