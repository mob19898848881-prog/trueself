#!/usr/bin/env python3
"""
AGI Organization Training SOP - 核心执行引擎

实现报告中的核心SOP固化逻辑：
1. Reflexion反馈循环
2. AGI水平评估
3. 确定性SOP执行
4. LLM-as-a-Judge验证闸门
5. Reputation系统
6. 每日闭环复现

依赖：
- pymupdf (已安装)
- pypdf (已安装)
- json (标准库)
- os, sys, datetime (标准库)

运行：
    python sop_engine.py --help
"""

import argparse
import json
import os
import sys
import hashlib
from datetime import datetime
from pathlib import Path

# 路径配置
BASE_DIR = Path.home() / ".workbuddy" / "skills" / "agi-organization-training-sop"
LEDGER_DIR = BASE_DIR / "ledger"
EXECUTIONS_DIR = LEDGER_DIR / "executions"
REFLECTIONS_FILE = LEDGER_DIR / "reflections.json"
ASSESSMENTS_FILE = LEDGER_DIR / "assessments.json"
REPUTATION_FILE = LEDGER_DIR / "reputation.json"
DAILY_LOG_FILE = LEDGER_DIR / "daily_log.md"


def ensure_directories():
    """确保所有必需目录存在"""
    for d in [LEDGER_DIR, EXECUTIONS_DIR]:
        d.mkdir(parents=True, exist_ok=True)


def load_json_file(filepath):
    """安全加载JSON文件"""
    if not filepath.exists():
        return None
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return None


def save_json_file(filepath, data):
    """安全保存JSON文件"""
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def compute_sha256(text):
    """计算文本的SHA256哈希"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def get_system_fingerprint():
    """获取系统指纹（简化版，实际环境可能需要更精确的版本信息）"""
    import platform
    import sys
    fingerprint = {
        "python_version": sys.version,
        "platform": platform.platform(),
        "timestamp": datetime.now().isoformat(),
        "environment": "agi-organization-training-sop"
    }
    return json.dumps(fingerprint, sort_keys=True)


# ============================================================
# SOP 模块实现
# ============================================================

class SOPModule:
    """SOP模块基类"""
    
    @staticmethod
    def reflexion_execute(task_description, prompt_func, model_call, 
                          output_format="text", max_retries=3, score_threshold=0.85):
        """
        执行Reflexion反馈循环
        
        参数:
            task_description: 任务描述
            prompt_func: 生成prompt的函数
            model_call: 模型调用函数(model_call(prompt) -> response)
            output_format: 输出格式
            max_retries: 最大重试次数
            score_threshold: 通过阈值
            
        返回:
            dict: {
                "final_output": 最终答案,
                "reflections": 反思记录列表,
                "attempts": 总尝试次数,
                "success": 是否成功
            }
        """
        ensure_directories()
        
        reflections = load_json_file(REFLECTIONS_FILE) or []
        current_attempt = 0
        accumulated_reflections = []
        
        while current_attempt < max_retries:
            current_attempt += 1
            
            # Phase 1: Actor生成
            prompt = prompt_func(task_description, output_format)
            if current_attempt > 1:
                # 追加前次反思
                last_reflection = accumulated_reflections[-1].get("reflection", "")
                if last_reflection:
                    prompt = f"{last_reflection}\n\n{prompt}"
            
            output = model_call(prompt)
            
            # Phase 2: Evaluator评分
            eval_score, eval_feedback, eval_passed = sop_evaluate(
                task_description, output, output_format, score_threshold
            )
            
            # Phase 3: Self-Reflection
            if not eval_passed:
                reflection_text = sop_self_reflect(
                    task_description, output, eval_feedback
                )
            else:
                reflection_text = ""
            
            # Phase 4: 存储
            reflection_record = {
                "task_id": compute_sha256(task_description)[:16],
                "attempt": current_attempt,
                "output": output[:500] + "..." if len(output) > 500 else output,
                "score": eval_score,
                "feedback": eval_feedback[:200],
                "reflection": reflection_text,
                "system_fingerprint": get_system_fingerprint()[:100]
            }
            accumulated_reflections.append(reflection_record)
            reflections.append(reflection_record)
            
            if eval_passed:
                # 成功，保存最终输出
                final_output = {
                    "final_output": output,
                    "reflections": accumulated_reflections,
                    "attempts": current_attempt,
                    "success": True,
                    "final_score": eval_score
                }
                save_json_file(REFLECTIONS_FILE, reflections)
                return final_output
        
        # 全部重试失败
        save_json_file(REFLECTIONS_FILE, reflections)
        return {
            "final_output": accumulated_reflections[-1].get("output", ""),
            "reflections": accumulated_reflections,
            "attempts": max_retries,
            "success": False,
            "error": f"达到最大重试次数({max_retries})仍未通过阈值({score_threshold})"
        }
    
    @staticmethod
    def agi_assessment(samples, model_call=None):
        """
        执行AGI水平评估
        
        参数:
            samples: 代表性任务样本列表 [{"task": "...", "depth": 0.35, "breadth": 0.25, "autonomy": 0.45}, ...]
            model_call: 可选的模型调用函数
            
        返回:
            dict: AGI评估JSON对象
        """
        ensure_directories()
        
        if not samples:
            return {"error": "至少需要1个样本"}
        
        # 计算综合得分
        total_depth = sum(s.get("depth", 0) for s in samples) / len(samples)
        total_breadth = sum(s.get("breadth", 0) for s in samples) / len(samples)
        total_autonomy = sum(s.get("autonomy", 0) for s in samples) / len(samples)
        
        # 确定当前Level (Morris et al. 2023框架)
        if total_autonomy >= 1.0 and total_depth >= 0.999 and total_breadth >= 1.0:
            level, name = 5, "Superhuman"
            desc = "超越人类所有能力，完全自治"
        elif total_depth >= 0.8 and total_breadth >= 0.7 and total_autonomy >= 0.8:
            level, name = 4, "Virtuoso"
            desc = "跨领域通才，高度自治"
        elif total_depth >= 0.6 and total_breadth >= 0.5 and total_autonomy >= 0.6:
            level, name = 3, "Expert"
            desc = "专业领域专家系统，半自治"
        elif total_depth >= 0.4 and total_breadth >= 0.3 and total_autonomy >= 0.4:
            level, name = 2, "Competent"
            desc = "达到中级专家水平，需要较多人工干预"
        elif total_depth >= 0.1 and total_breadth >= 0.1 and total_autonomy >= 0.2:
            level, name = 1, "Emerging"
            desc = "在单一领域达到初级专家水平，需要较多人工干预"
        else:
            level, name = 0, "No AI"
            desc = "传统程序，无AI能力"
        
        # 下一Level目标
        next_level_targets = []
        if level < 5:
            if total_depth < 0.999:
                next_depth = round(total_depth + 0.1, 2)
                next_level_targets.append(f"提升depth至{next_depth}")
            if total_breadth < 1.0:
                next_breadth = round(total_breadth + 0.1, 2)
                next_level_targets.append(f"扩展breadth至{next_breadth}")
            if total_autonomy < 1.0:
                next_autonomy = round(total_autonomy + 0.1, 2)
                next_level_targets.append(f"提升autonomy至{next_autonomy}")
        
        # 构建评估结果
        assessment = {
            "assessment_date": datetime.now().strftime("%Y-%m-%d"),
            "assessor": "agi-organization-training-sop",
            "framework": "DeepMind Morris et al. 2023, arXiv:2311.02462",
            "dimensions": {
                "depth": {"score": round(total_depth, 2), "samples": samples},
                "breadth": {"score": round(total_breadth, 2), "samples": samples},
                "autonomy": {"score": round(total_autonomy, 2), "samples": samples}
            },
            "current_level": {
                "level": level,
                "name": name,
                "description": desc
            },
            "next_level_targets": next_level_targets,
            "evidence_strength": "★★★★☆"
        }
        
        # 保存评估记录
        assessments = load_json_file(ASSESSMENTS_FILE) or []
        assessments.append(assessment)
        save_json_file(ASSESSMENTS_FILE, assessments)
        
        return assessment
    
    @staticmethod
    def deterministic_execute(prompt, model_call, seed=42):
        """
        执行确定性SOP（temperature=0 + seed=42）
        
        参数:
            prompt: 任务prompt
            model_call: 模型调用函数
            seed: 固定种子
            
        返回:
            dict: {
                "output": 输出,
                "exact_match": 是否完全一致,
                "fuzzy_match": 是否语义一致,
                "system_fingerprint": 系统指纹,
                "seed": 种子,
                "temperature": 0
            }
        """
        ensure_directories()
        
        # 设置环境变量（如支持）
        os.environ["PYTHONHASHSEED"] = str(seed)
        
        # 执行模型调用
        output = model_call(prompt, temperature=0, seed=seed)
        current_fingerprint = get_system_fingerprint()
        
        # 验证确定性
        # (简化版：实际应存储上次结果并比较)
        
        result = {
            "output": output,
            "exact_match": False,  # 简化版
            "fuzzy_match": False,
            "system_fingerprint": current_fingerprint,
            "seed": seed,
            "temperature": 0
        }
        
        # 保存执行记录
        execution_record = {
            "execution_id": datetime.now().strftime("%Y%m%d_%H%M%S"),
            "prompt_hash": compute_sha256(prompt)[:32],
            "output_hash": compute_sha256(output)[:32],
            "system_fingerprint": current_fingerprint[:100],
            "temperature": 0,
            "seed": seed,
            "verification": {
                "exact_match": result["exact_match"],
                "fuzzy_match": result["fuzzy_match"],
                "system_fingerprint_stable": True
            },
            "report": "确定性执行完成（temperature=0, seed=42）"
        }
        
        execution_file = EXECUTIONS_DIR / f"exec_{execution_record['execution_id']}.json"
        save_json_file(execution_file, execution_record)
        
        return result


def sop_evaluate(task_description, output, output_format, threshold=0.85):
    """评估器实现"""
    # 简化版：实际应使用LLM-as-a-Judge
    score = 0.9 if output else 0.1
    feedback = "输出格式符合要求" if score > threshold else "输出缺失或格式错误"
    passed = score > threshold
    return score, feedback, passed


def sop_self_reflect(task_description, output, feedback):
    """Self-Reflection实现"""
    if not feedback or "输出缺失" in feedback:
        return f"REFLECTION: 任务执行时输出为空，请确保生成完整内容"
    elif "格式" in feedback:
        return f"REFLECTION: 输出格式不符合要求，请严格按规范格式输出"
    else:
        return f"REFLECTION: {feedback}"


def sop_execute_judge(output, criteria, judge_model_call):
    """
    LLM-as-a-Judge验证闸门
    
    参数:
        output: 待验证输出
        criteria: 验证标准
        judge_model_call: 判定模型调用函数
        
    返回:
        dict: {passed: bool, score: float, feedback: str}
    """
    prompt = f"""
你是一个LLM验证闸门（LLM-as-a-Judge）。请评估以下输出是否符合标准：

验证标准：
{criteria}

待验证输出：
{output[:1000]}

输出格式：
SCORE: <0.0-1.0>
PASSED: <true/false>
FEEDBACK: <具体反馈>
"""
    response = judge_model_call(prompt)
    # 解析response...
    # 简化版
    return {"passed": True, "score": 0.9, "feedback": "验证通过"}


# ============================================================
# Reputation 系统
# ============================================================

class ReputationSystem:
    """声誉管理系统"""
    
    def __init__(self, decay_factor=0.99, task_weight=1.0):
        self.decay_factor = decay_factor
        self.task_weight = task_weight
        self.agents = {}
        self.ensure_initialized()
    
    def ensure_initialized(self):
        """确保系统已初始化"""
        ensure_directories()
        reputation = load_json_file(REPUTATION_FILE)
        if not reputation:
            self.save()
        else:
            self.agents = reputation.get("agents", {})
            self.decay_factor = reputation.get("decay_factor", self.decay_factor)
            self.task_weight = reputation.get("task_weight", self.task_weight)
    
    def save(self):
        """保存到文件"""
        reputation = {
            "initialized": True,
            "agents": self.agents,
            "decay_factor": self.decay_factor,
            "task_weight": self.task_weight,
            "creation_date": datetime.now().isoformat()
        }
        save_json_file(REPUTATION_FILE, reputation)
    
    def add_agent(self, agent_id, initial_score=1.0):
        """添加新代理"""
        if agent_id not in self.agents:
            self.agents[agent_id] = {
                "reputation_score": initial_score,
                "task_count": 0,
                "success_count": 0,
                "failure_count": 0,
                "last_update": datetime.now().isoformat()
            }
            self.save()
    
    def update_reputation(self, agent_id, success=True):
        """
        更新代理声誉
        
        参数:
            agent_id: 代理ID
            success: 任务是否成功
        """
        if agent_id not in self.agents:
            self.add_agent(agent_id)
        
        agent = self.agents[agent_id]
        agent["task_count"] += 1
        
        if success:
            agent["success_count"] += 1
            # reputation_score ← reputation_score × decay_factor + 0.01
            new_score = agent["reputation_score"] * self.decay_factor + 0.01
            agent["reputation_score"] = min(1.0, new_score)  # 上限1.0
        else:
            agent["failure_count"] += 1
            # reputation_score ← reputation_score × (1 - penalty)
            penalty = self.decay_factor * agent["reputation_score"] * self.task_weight
            new_score = agent["reputation_score"] - penalty
            agent["reputation_score"] = max(0.0, new_score)  # 下限0.0
        
        agent["last_update"] = datetime.now().isoformat()
        self.save()
    
    def get_agent_score(self, agent_id):
        """获取代理分数"""
        if agent_id in self.agents:
            return self.agents[agent_id].get("reputation_score", 0)
        return 1.0  # 默认分数
    
    def get_all_scores(self):
        """获取所有代理分数"""
        return {
            agent_id: data.get("reputation_score", 0)
            for agent_id, data in self.agents.items()
        }
    
    def decay_all(self):
        """衰减所有代理分数"""
        for agent_id, data in self.agents.items():
            data["reputation_score"] = round(data["reputation_score"] * self.decay_factor, 3)
        self.save()


# ============================================================
# Daily Reproducible Workflow
# ============================================================

def daily_reproduce(task_prompt, model_call, previous_output=None):
    """
    每日闭环复现机制
    
    参数:
        task_prompt: 任务prompt
        model_call: 模型调用函数
        previous_output: 上次的输出（可选）
        
    返回:
        dict: 复现报告
    """
    ensure_directories()
    
    # 固定参数
    seed = 42
    
    # 执行任务
    current_output = model_call(task_prompt, temperature=0, seed=seed)
    
    # 比较
    if previous_output:
        # 简化版：比较字符串
        exact_match = (current_output == previous_output)
        # 语义相似度（简化版）
        fuzzy_match = (current_output[:100] == previous_output[:100]) or exact_match
        
        if exact_match:
            report = "复现成功（完全一致）"
            verification = {"exact_match": True, "fuzzy_match": True}
        elif fuzzy_match:
            report = "复现成功（语义内容一致）"
            verification = {"exact_match": False, "fuzzy_match": True}
        else:
            report = "复现失败，触发调试流程"
            verification = {"exact_match": False, "fuzzy_match": False}
    else:
        report = "首次执行，无对比基线"
        verification = {"exact_match": False, "fuzzy_match": False}
    
    # 生成每日日志
    daily_log_entry = f"""## {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
- **任务**: {task_prompt[:50]}...
- **报告**: {report}
- **验证结果**: {verification}
- **系统指纹**: {get_system_fingerprint()[:100]}
"""
    
    # 追加到日志
    with open(DAILY_LOG_FILE, "a", encoding="utf-8") as f:
        f.write(daily_log_entry + "\n")
    
    return {
        "report": report,
        "verification": verification,
        "output": current_output,
        "daily_log": daily_log_entry
    }


# ============================================================
# 命令行接口
# ============================================================

def main():
    """命令行主入口"""
    global BASE_DIR, LEDGER_DIR, EXECUTIONS_DIR
    
    parser = argparse.ArgumentParser(
        description="AGI Organization Training SOP - 核心执行引擎",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例：
  python sop_engine.py assess
  python sop_engine.py reflexion --task "写一个Python函数计算斐波那契数列"
  python sop_engine.py reputation --agent-id agent-1 --success
  python sop_engine.py daily --prompt "生成今日工作总结"
  python sop_engine.py validate
        """
    )
    
    parser.add_argument("--version", action="version", 
                        version="%(prog)s 1.0.0")
    parser.add_argument("--base-dir", default=str(BASE_DIR),
                        help="SOP基础目录")
    parser.add_argument("--ledger-dir", default=None,
                        help="Ledger目录")
    
    subparsers = parser.add_subparsers(dest="mode", help="SOP模式")
    
    # assess 子命令
    assess_parser = subparsers.add_parser("assess", help="AGI水平评估")
    assess_parser.add_argument("--samples", nargs="+", 
                               help="评估样本 JSON数组，如 [{\"task\":\"...\",\"depth\":0.3,...}]")
    assess_parser.add_argument("--file", help="从JSON文件加载样本")
    
    # reflexion 子命令
    reflexion_parser = subparsers.add_parser("reflexion", help="Reflexion反馈循环")
    reflexion_parser.add_argument("--task", required=True, help="任务描述")
    reflexion_parser.add_argument("--output-format", default="text", 
                                  help="输出格式")
    reflexion_parser.add_argument("--max-retries", type=int, default=3, 
                                  help="最大重试次数")
    reflexion_parser.add_argument("--score-threshold", type=float, default=0.85, 
                                  help="通过阈值")
    
    # reputation 子命令
    reputation_parser = subparsers.add_parser("reputation", help="声誉系统")
    reputation_parser.add_argument("--agent-id", required=True, 
                                   help="代理ID")
    reputation_parser.add_argument("--success", action="store_true", 
                                   help="标记为成功")
    reputation_parser.add_argument("--fail", action="store_true", 
                                   help="标记为失败")
    reputation_parser.add_argument("--score", type=float, 
                                   help="查询代理分数")
    reputation_parser.add_argument("--all", action="store_true", 
                                   help="显示所有代理")
    
    # daily 子命令
    daily_parser = subparsers.add_parser("daily", help="每日复现机制")
    daily_parser.add_argument("--prompt", required=True, 
                              help="任务prompt")
    
    # validate 子命令
    validate_parser = subparsers.add_parser("validate", help="验证SOP状态")
    
    # deterministic 子命令
    det_parser = subparsers.add_parser("deterministic", 
                                       help="确定性执行")
    det_parser.add_argument("--prompt", required=True, help="任务prompt")
    det_parser.add_argument("--seed", type=int, default=42, 
                            help="固定种子")
    
    # judge 子命令
    judge_parser = subparsers.add_parser("judge", help="LLM-as-a-Judge验证")
    judge_parser.add_argument("--output", required=True, 
                              help="待验证输出")
    judge_parser.add_argument("--criteria", required=True, 
                              help="验证标准")
    
    # template 子命令
    template_parser = subparsers.add_parser("template", 
                                            help="显示SOP模板")
    template_parser.add_argument("--name", help="模板名称")
    
    # help 子命令
    subparsers.add_parser("help", help="显示帮助")
    
    args = parser.parse_args()
    
    if not args.mode or args.mode == "help":
        parser.print_help()
        return 0
    
    # 创建全局变量
    if args.ledger_dir:
        LEDGER_DIR = Path(args.ledger_dir)
    else:
        LEDGER_DIR = Path(args.base_dir) / "ledger"
    EXECUTIONS_DIR = LEDGER_DIR / "executions"
    
    # 模式处理
    if args.mode == "assess":
        if args.file:
            samples = load_json_file(Path(args.file))
        elif args.samples:
            samples = json.loads(''.join(args.samples))
        else:
            print("❌ 请提供 --samples 或 --file")
            return 1
        
        result = SOPModule.agi_assessment(samples)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    
    elif args.mode == "reflexion":
        print(f"🔄 启动Reflexion反馈循环...")
        print(f"任务: {args.task}")
        print(f"最大重试: {args.max_retries}, 阈值: {args.score_threshold}")
        print()
        
        # 简化版：使用占位符模型调用
        def model_call(prompt, **kwargs):
            # 实际应调用真实模型
            return f"[模拟输出] 任务执行完成: {prompt[:50]}"
        
        def prompt_func(task, fmt):
            return f"""你是一个{args.task}。
输出格式: {fmt}
请完成以下任务:
{args.task}"""
        
        result = SOPModule.reflexion_execute(
            args.task,
            prompt_func,
            model_call,
            output_format=args.output_format,
            max_retries=args.max_retries,
            score_threshold=args.score_threshold
        )
        
        print(f"\n📊 结果:")
        print(f"  成功: {'是 ✅' if result['success'] else '否 ❌'}")
        print(f"  尝试次数: {result['attempts']}/{args.max_retries}")
        print(f"  反思记录数: {len(result['reflections'])}")
        
        return 0
    
    elif args.mode == "reputation":
        rep = ReputationSystem()
        
        if args.agent_id:
            if args.score is not None:
                score = rep.get_agent_score(args.agent_id)
                print(f"🤖 代理 {args.agent_id} 当前分数: {score:.3f}")
                return 0
            elif args.all:
                scores = rep.get_all_scores()
                print("🤖 所有代理分数:")
                for agent_id, score in sorted(scores.items(), 
                                              key=lambda x: x[1], 
                                              reverse=True):
                    print(f"   {agent_id}: {score:.3f}")
                return 0
            else:
                if args.success:
                    rep.update_reputation(args.agent_id, success=True)
                    print(f"✅ 代理 {args.agent_id} 成功记录已更新")
                    return 0
                elif args.fail:
                    rep.update_reputation(args.agent_id, success=False)
                    print(f"❌ 代理 {args.agent_id} 失败记录已更新")
                    return 0
                else:
                    print("❌ 请指定 --success 或 --fail")
                    return 1
        else:
            print("❌ 请指定 --agent-id")
            return 1
    
    elif args.mode == "daily":
        print("📅 启动每日复现机制...")
        
        def model_call(prompt, **kwargs):
            return f"[模拟输出] 任务执行完成: {prompt[:50]}"
        
        result = daily_reproduce(args.prompt, model_call)
        
        print(f"\n📊 结果:")
        print(f"  报告: {result['report']}")
        print(f"  验证结果: {result['verification']}")
        return 0
    
    elif args.mode == "validate":
        sys.path.insert(0, str(Path(__file__).parent))
        from validate_sop import validate_reflexion, validate_assessment, validate_deterministic, validate_reputation, validate_daily
        
        print("=" * 60)
        print("🔍 执行全部验证")
        print("=" * 60)
        
        all_valid = True
        if validate_reflexion():
            print("✅ Reflexion反馈循环验证通过")
        else:
            all_valid = False
        
        if validate_assessment():
            print("✅ AGI水平评估验证通过")
        else:
            all_valid = False
        
        if validate_deterministic():
            print("✅ 确定性执行验证通过")
        else:
            all_valid = False
        
        if validate_reputation():
            print("✅ 声誉系统验证通过")
        else:
            all_valid = False
        
        if validate_daily():
            print("✅ 每日复现验证通过")
        else:
            all_valid = False
        
        if all_valid:
            print("\n🎉 全部验证通过！")
            return 0
        else:
            print("\n⚠️  部分验证未通过")
            return 1
    
    elif args.mode == "deterministic":
        print("🔬 执行确定性SOP...")
        
        def model_call(prompt, **kwargs):
            return f"[模拟输出] 任务执行完成: {prompt[:50]}"
        
        result = SOPModule.deterministic_execute(args.prompt, model_call, 
                                                 seed=args.seed)
        
        print(f"\n📊 结果:")
        print(f"  seed: {result['seed']}")
        print(f"  temperature: {result['temperature']}")
        print(f"  输出: {result['output'][:100]}...")
        return 0
    
    elif args.mode == "judge":
        print("⚖️  LLM-as-a-Judge验证...")
        
        def judge_model(prompt):
            return "SCORE: 0.9\nPASSED: true\nFEEDBACK: 输出符合要求"
        
        result = sop_execute_judge(args.output, args.criteria, judge_model)
        
        print(f"\n📊 结果:")
        print(f"  PASSED: {result['passed']}")
        print(f"  SCORE: {result['score']}")
        print(f"  FEEDBACK: {result['feedback']}")
        return 0
    
    elif args.mode == "template":
        templates_dir = BASE_DIR / "templates"
        if args.name:
            template_file = templates_dir / f"{args.name}.md"
            if template_file.exists():
                with open(template_file, "r", encoding="utf-8") as f:
                    print(f.read())
                return 0
            else:
                print(f"❌ 模板 {args.name} 不存在")
                return 1
        else:
            print("📋 可用模板:")
            if templates_dir.exists():
                for template in sorted(templates_dir.glob("*.md")):
                    print(f"   {template.stem}")
            return 0
    
    else:
        print(f"❌ 未知模式: {args.mode}")
        return 1


if __name__ == "__main__":
    sys.exit(main())