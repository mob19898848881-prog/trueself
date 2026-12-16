#!/usr/bin/env python3
"""
验证脚本：AGI Organization Training SOP验证工具

用途：
1. 验证Reflexion反馈循环是否正常工作
2. 检查AGI水平评估结果
3. 验证确定性执行结果
4. 监控reputation系统状态
5. 生成每日复现报告

用法：
    python validate_sop.py --mode reflexion
    python validate_sop.py --mode assessment
    python validate_sop.py --mode deterministic
    python validate_sop.py --mode reputation
    python validate_sop.py --mode daily
"""

import json
import os
import sys
from datetime import datetime

# 项目路径配置
BASE_DIR = os.path.expanduser(
    "~/.workbuddy/skills/agi-organization-training-sop"
)
LEDGER_DIR = os.path.join(BASE_DIR, "ledger")
REFLECTIONS_FILE = os.path.join(LEDGER_DIR, "reflections.json")
ASSESSMENTS_FILE = os.path.join(LEDGER_DIR, "assessments.json")
REPUTATION_FILE = os.path.join(LEDGER_DIR, "reputation.json")
EXECUTIONS_DIR = os.path.join(LEDGER_DIR, "executions")
DAILY_LOG_FILE = os.path.join(LEDGER_DIR, "daily_log.md")


def ensure_directories():
    """确保所有必需的目录存在"""
    dirs = [LEDGER_DIR, EXECUTIONS_DIR]
    for d in dirs:
        os.makedirs(d, exist_ok=True)


def validate_reflexion():
    """验证Reflexion反馈循环"""
    print("=" * 60)
    print("验证 Reflexion 反馈循环")
    print("=" * 60)
    
    if not os.path.exists(REFLECTIONS_FILE):
        print(f"❌ 反思文件不存在: {REFLECTIONS_FILE}")
        print("   运行 agi-sop reflexion 以生成反思数据")
        return False
    
    try:
        with open(REFLECTIONS_FILE, "r", encoding="utf-8") as f:
            reflections = json.load(f)
    except json.JSONDecodeError:
        print(f"❌ 反思文件格式错误: {REFLECTIONS_FILE}")
        return False
    
    if not reflections:
        print("⚠️  无反思记录 (可能尚未执行过Reflexion)")
        return True
    
    print(f"📊 共发现 {len(reflections)} 条反思记录")
    
    # 检查结构完整性
    required_keys = {"task_id", "attempt", "output", "score", "feedback", 
                     "reflection", "system_fingerprint"}
    
    valid_count = 0
    issues = []
    
    for i, ref in enumerate(reflections):
        missing = required_keys - set(ref.keys())
        if missing:
            issues.append(f"记录 {i}: 缺少键 {missing}")
        else:
            valid_count += 1
            
        # 检查score范围
        if "score" in ref and not (0.0 <= ref["score"] <= 1.0):
            issues.append(f"记录 {i}: score {ref['score']} 超出范围 [0.0, 1.0]")
            
        # 检查attempt限制
        if "attempt" in ref and ref["attempt"] > 3:
            issues.append(f"记录 {i}: attempt {ref['attempt']} 超过最大重试次数3")
    
    print(f"✅ {valid_count}/{len(reflections)} 条记录结构有效")
    
    if issues:
        print("⚠️  发现问题:")
        for issue in issues[:5]:  # 只显示前5个
            print(f"   - {issue}")
    
    # 检查分数趋势
    scores = [r.get("score", 0) for r in reflections if "score" in r]
    if len(scores) >= 2:
        trend = "提升" if scores[-1] >= scores[0] else "下降或波动"
        print(f"📈 分数趋势: 初始 {scores[0]:.2f} → 最近 {scores[-1]:.2f} ({trend})")
    
    return len(issues) == 0


def validate_assessment():
    """验证AGI水平评估结果"""
    print("=" * 60)
    print("验证 AGI 水平评估")
    print("=" * 60)
    
    if not os.path.exists(ASSESSMENTS_FILE):
        print(f"❌ 评估文件不存在: {ASSESSMENTS_FILE}")
        print("   运行 agi-sop assess 以生成评估数据")
        return False
    
    try:
        with open(ASSESSMENTS_FILE, "r", encoding="utf-8") as f:
            assessments = json.load(f)
    except json.JSONDecodeError:
        print(f"❌ 评估文件格式错误: {ASSESSMENTS_FILE}")
        return False
    
    if not assessments:
        print("⚠️  无评估记录 (尚未执行过AGI评估)")
        return True
    
    print(f"📊 共发现 {len(assessments)} 次评估")
    
    for i, assess in enumerate(assessments):
        print(f"\n评估 {i+1} (日期: {assess.get('assessment_date', '未知')}):")
        print(f"  当前Level: Level {assess.get('current_level', {}).get('level', 'N/A')} "
              f"({assess.get('current_level', {}).get('name', 'N/A')})")
        print(f"  综合深度: {assess.get('dimensions', {}).get('depth', {}).get('score', 'N/A'):.2f}")
        print(f"  综合广度: {assess.get('dimensions', {}).get('breadth', {}).get('score', 'N/A'):.2f}")
        print(f"  综合自治: {assess.get('dimensions', {}).get('autonomy', {}).get('score', 'N/A'):.2f}")
        
        next_targets = assess.get("next_level_targets", [])
        if next_targets:
            print(f"  下一Level目标: {', '.join(next_targets[:2])}...")
    
    return True


def validate_deterministic():
    """验证确定性执行结果"""
    print("=" * 60)
    print("验证 确定性执行")
    print("=" * 60)
    
    if not os.path.exists(EXECUTIONS_DIR):
        print(f"❌ 执行记录目录不存在: {EXECUTIONS_DIR}")
        print("   运行 agi-sop execute 以生成执行数据")
        return False
    
    execution_files = [f for f in os.listdir(EXECUTIONS_DIR) 
                       if f.endswith(".json")]
    
    if not execution_files:
        print("⚠️  无执行记录 (尚未执行过确定性任务)")
        return True
    
    print(f"📊 共发现 {len(execution_files)} 条执行记录")
    
    # 检查最近3条记录的验证结果
    recent_executions = sorted(execution_files, 
                               key=lambda x: x.split("_")[-1].split(".")[0],
                               reverse=True)[:3]
    
    exact_matches = 0
    fuzzy_matches = 0
    no_matches = 0
    
    for ef in recent_executions:
        try:
            with open(os.path.join(EXECUTIONS_DIR, ef), "r", encoding="utf-8") as f:
                exec_data = json.load(f)
            
            verification = exec_data.get("verification", {})
            if verification.get("exact_match"):
                exact_matches += 1
            elif verification.get("fuzzy_match"):
                fuzzy_matches += 1
            else:
                no_matches += 1
        except (json.JSONDecodeError, KeyError):
            print(f"⚠️  文件 {ef} 格式错误")
    
    print(f"\n📈 验证结果 (最近3条记录):")
    print(f"  完全一致: {exact_matches}")
    print(f"  语义一致: {fuzzy_matches}")
    print(f"  无匹配: {no_matches}")
    
    total = exact_matches + fuzzy_matches + no_matches
    if total > 0 and (exact_matches + fuzzy_matches) / total >= 0.85:
        print(f"\n✅ 成功率: {(exact_matches + fuzzy_matches) / total * 100:.1f}% "
              f"(≥85%阈值{'达标 ✅' if (exact_matches + fuzzy_matches) / total >= 0.85 else '未达标 ❌'})")
    
    return (exact_matches + fuzzy_matches) / max(total, 1) >= 0.85


def validate_reputation():
    """验证reputation系统状态"""
    print("=" * 60)
    print("验证 声誉系统")
    print("=" * 60)
    
    if not os.path.exists(REPUTATION_FILE):
        print(f"⚠️  声誉文件不存在: {REPUTATION_FILE}")
        print("   将在首次任务执行时自动初始化 (reputation_score = 1.0)")
        # 创建默认配置
        default_rep = {
            "initialized": False,
            "agents": {},
            "decay_factor": 0.99,
            "task_weight": 1.0,
            "creation_date": datetime.now().isoformat()
        }
        with open(REPUTATION_FILE, "w", encoding="utf-8") as f:
            json.dump(default_rep, f, ensure_ascii=False, indent=2)
        print(f"   已自动初始化 (reputation_score = 1.0)")
        return True
    
    try:
        with open(REPUTATION_FILE, "r", encoding="utf-8") as f:
            reputation = json.load(f)
    except json.JSONDecodeError:
        print(f"❌ 声誉文件格式错误: {REPUTATION_FILE}")
        return False
    
    initialized = reputation.get("initialized", False)
    agents = reputation.get("agents", {})
    decay_factor = reputation.get("decay_factor", 0.99)
    task_weight = reputation.get("task_weight", 1.0)
    
    if not initialized:
        print("⚠️  声誉系统未初始化")
        print("   将在首次任务执行时自动设置 reputation_score = 1.0")
        default_rep = {
            "initialized": True,
            "agents": {},
            "decay_factor": decay_factor,
            "task_weight": task_weight,
            "creation_date": datetime.now().isoformat()
        }
        with open(REPUTATION_FILE, "w", encoding="utf-8") as f:
            json.dump(default_rep, f, ensure_ascii=False, indent=2)
        print(f"   已设置初始配置")
        return True
    
    print(f"📊 声誉系统状态:")
    print(f"  初始化: {'是 ✅' if initialized else '否 ❌'}")
    print(f"  代理数量: {len(agents)}")
    print(f"  衰减因子: {decay_factor}")
    print(f"  任务权重: {task_weight}")
    
    if agents:
        # 显示前5个代理的分数
        sorted_agents = sorted(agents.items(), key=lambda x: x[1].get("reputation_score", 0), 
                               reverse=True)[:5]
        print(f"\n  Top 5 代理分数:")
        for i, (agent_id, data) in enumerate(sorted_agents, 1):
            score = data.get("reputation_score", 0)
            tasks = data.get("task_count", 0)
            print(f"    {i}. {agent_id}: {score:.3f} (执行{tasks}次)")
    
    # 检查是否所有代理都有合理分数
    valid_scores = True
    for agent_id, data in agents.items():
        score = data.get("reputation_score", 0)
        if not (0.0 <= score <= 1.0):
            print(f"⚠️  代理 {agent_id} 分数异常: {score}")
            valid_scores = False
    
    return valid_scores and initialized


def validate_daily():
    """验证每日复现机制"""
    print("=" * 60)
    print("验证 每日复现机制")
    print("=" * 60)
    
    ensure_directories()
    
    if not os.path.exists(DAILY_LOG_FILE):
        print("⚠️  无每日日志文件 (尚未执行过每日复现)")
        print("   将在首次运行 agi-sop daily 时创建")
        # 创建空日志
        with open(DAILY_LOG_FILE, "w", encoding="utf-8") as f:
            f.write(f"# 每日复现日志\n_生成时间: {datetime.now().isoformat()}_\n\n")
        print(f"   已创建空日志文件")
        return True
    
    try:
        with open(DAILY_LOG_FILE, "r", encoding="utf-8") as f:
            content = f.read()
    except Exception as e:
        print(f"❌ 读取日志文件错误: {e}")
        return False
    
    print(f"📝 每日日志内容预览 (前200字):")
    print(content[:200] if len(content) > 200 else content)
    print(f"\n  文件行数: ~{content.count(chr(10))}")
    
    return True


def main():
    """主入口"""
    if len(sys.argv) < 2:
        print("使用方法:")
        print("  python validate_sop.py --mode reflexion")
        print("  python validate_sop.py --mode assessment")
        print("  python validate_sop.py --mode deterministic")
        print("  python validate_sop.py --mode reputation")
        print("  python validate_sop.py --mode daily")
        print()
        print("可用模式: reflexion, assessment, deterministic, reputation, daily")
        return 1
    
    mode = sys.argv[1].lower()
    ensure_directories()
    
    success = True
    if mode == "reflexion":
        success = validate_reflexion()
    elif mode == "assessment":
        success = validate_assessment()
    elif mode == "deterministic":
        success = validate_deterministic()
    elif mode == "reputation":
        success = validate_reputation()
    elif mode == "daily":
        success = validate_daily()
    else:
        print(f"❌ 未知模式: {mode}")
        print("可用模式: reflexion, assessment, deterministic, reputation, daily")
        return 1
    
    print("\n" + "=" * 60)
    if all([validate_reflexion(), validate_assessment(), 
            validate_deterministic(), validate_reputation(), validate_daily()]):
        print("✅ 所有验证通过")
    else:
        print("⚠️  部分验证未通过，请检查上述问题")
    
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())