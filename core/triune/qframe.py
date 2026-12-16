# V2.0 QFL 问题框架层 - 零网络确定性代码
# 五条判定规则：预设探测、锚点提取、开放性判定、陈述句识别、三路可能性空间
# 闸门压力分：presup命中+2, anchors命中+1, closed+4, mixed+3, statement+2, missing命中+1
# score ≥ 4 → block; score ≥ 2 → conditional; 否则 pass
# 退出代码：4=block, 0=pass, 2=conditional

import re
import sys
from typing import Dict, List, Tuple

# ==================== QFL 判定规则实现 ====================

def count_presup(topic: str) -> int:
    """预设探测：是否包含预设的关键词（如：问题、需求、目标、目标、原因、原因）"""
    keywords = ['问题', '需求', '目标', '原因', '需求', '目的']
    text = topic.lower()
    return sum(1 for kw in keywords if kw.lower() in text)

def count_anchors(topic: str) -> int:
    """锚点提取：是否包含具体锚点（如：具体场景、具体数据、具体用户、具体时间、具体成本）"""
    anchors = ['具体', '数据', '用户', '时间', '成本', '结果', '案例']
    text = topic.lower()
    return sum(1 for a in anchors if a.lower() in text)

def count_openness(topic: str) -> int:
    """开放性判定：是否包含开放性表达（如：可能、或许、或许可以、或许应该、或许会、或许应该）"""
    open_phrases = ['可能', '或许', '或许可以', '或许应该', '或许会', '或许应该']
    text = topic.lower()
    return sum(1 for p in open_phrases if p.lower() in text)

def count_statement(topic: str) -> int:
    """陈述句识别：是否包含陈述句（如：是、不是、可以、不能、应该、不应该、必须、必须不）"""
    statement_words = ['是', '不是', '可以', '不能', '应该', '不应该', '必须', '必须不']
    text = topic.lower()
    return sum(1 for s in statement_words if s.lower() in text)


# ★ 2026-12-14（方案 C · P2）：陈述句识别的**修正版**。
#
# 修正前的实测缺陷（校准集 + 留出集）：
#   · `count_statement` 是**裸子串匹配**且**不去重**：
#     单字 '是' 命中**任何**含"是"字的句子
#     （"成本**不是**问题"、"**应该**先修台账"、"这个结果**不是**我们想要的"…），
#     且 '是' 与 '不是' 同时命中 ⇒ +4 分，'应该' 与 '不应该' 同理；
#   · 该项贡献了 **65%** 的误拦分（statement 22 / 总误拦分 33）；
#   · 陈述词陷阱组（8 条自然陈述句）block 率 **62.5%**。
#
# 修正规则（依据：LLM 语义路由的生产实践 —— 关键词法在复杂语义上错误率 15–40%，
#   模型分类 2–5%；此处先用最保守的**规则侧**修正，模型侧判定见 core/qfl_v2.py）：
#   1. **去掉单字 '是'** —— 中文里它是极常见助词，单独出现不携带"指令不清晰"信息
#   2. **去重**：'不应该' 覆盖 '应该'；'必须不' 覆盖 '必须'
#   3. **保留否定式**（'不是'/'不能'/'不应该'）—— 它们确实携带"约束/否定"信息
#   4. 命中数**封顶 2**，避免长句堆词刷分
#
# ★★ 但本修正版**经真实语料验证后被否决，默认不启用**（2026-12-14）★★
#
#   在**真实历史议题**（非自造）的留出集上实测（n=23）：
#     · statement 项命中分布：v1 = {clear: 1, **vague: 7**}，
#       v2 修正版 = {clear: 1}
#       ⇒ statement 项在真实语料上**主要在拦"该拦的"**（7 条 vague），只误拦 1 条 clear；
#     · 成本表现（c_ok=0, c_ask=1, c_wrong=5）：
#       v1 现行    每任务成本 1.6087、漏拦 7/14（50.0%）、误拦 2
#       v2 修正版  每任务成本 2.6957、漏拦 12/14（85.7%）、误拦 2  ← **更差**
#
#   ⇒ 修正版把 vague 的命中全删光 ⇒ 漏拦暴涨而误拦未减少 ⇒ **否决**。
#
#   ★ 教训（已记入报告）：上一轮"statement 贡献 65% 误拦分"的结论
#     来自**自造的 36 条语料**（其中 6 条"陈述词陷阱"是本人构造的）
#     ⇒ **自证**。在真实语料上归因完全相反。
#     凡归因类结论，必须在**非自造语料**上复算一遍。
#
#   本函数保留于此（不删除），供将来以**真实语料**重新评估；
#   默认 version="v1" ⇒ 行为与 2026-07 完全一致（零回归）。
_STATEMENT_V2 = ["不是", "可以", "不能", "不应该", "必须不", "应该", "必须", "应当"]


def count_statement_v2(topic: str) -> int:
    """陈述句识别（修正版）：去单字 '是'、去重、封顶 2。"""
    text = topic.lower()
    hits = set()
    for w in _STATEMENT_V2:
        if w in text:
            hits.add(w)
    if "不应该" in hits:
        hits.discard("应该")
    if "必须不" in hits:
        hits.discard("必须")
    return min(len(hits), 2)

def count_3path(topic: str) -> int:
    """三路可能性空间：是否包含三路选择（如：方案A、方案B、方案C；A/B/C；三种可能）"""
    three_path = ['方案', 'A', 'B', 'C', '三种', '三个', '三个方案']
    text = topic.lower()
    return sum(1 for p in three_path if p.lower() in text)

def calculate_qfl_score(topic: str, version: str = "v1") -> int:
    """计算 QFL 问题框架层总分。

    version="v1" → 原实现（默认，行为与 2026-07 一致）
    version="v2" → 修正版（仅 statement 项改判，其余同）
    """
    score = 0
    score += count_presup(topic) * 2      # 预设探测 +2
    score += count_anchors(topic) * 1      # 锚点提取 +1
    score += count_openness(topic) * 4     # 开放性判定 +4
    if version == "v2":
        score += count_statement_v2(topic) * 2   # 陈述句识别（修正版）+2
    else:
        score += count_statement(topic) * 2      # 陈述句识别 +2
    score += count_3path(topic) * 1        # 三路可能性空间 +1
    return score

def qfl_gate_decision(topic: str, context: str = "", version: str = "v1") -> Tuple[str, int]:
    """
    QFL 问题框架层闸门决策
    返回 (action, score)：
    - action: "block" (score ≥ 4), "conditional" (2 ≤ score < 4), "pass" (score < 2)
    - score: 计算出的总分
    """
    score = calculate_qfl_score(topic, version)
    
    # 根据分数决定 action
    if score >= 4:
        action = "block"
        exit_code = 4
    elif score >= 2:
        action = "conditional"
        exit_code = 2
    else:
        action = "pass"
        exit_code = 0
    
    return action, score

# ==================== 辅助函数 ====================

def extract_presup(topic: str) -> List[str]:
    """提取预设探测关键词"""
    keywords = ['问题', '需求', '目标', '原因', '需求', '目的']
    return [kw for kw in keywords if kw.lower() in topic.lower()]

def extract_anchors(topic: str) -> List[str]:
    """提取锚点关键词"""
    anchors = ['具体', '数据', '用户', '时间', '成本', '结果', '案例']
    return [a for a in anchors if a.lower() in topic.lower()]

def extract_openness(topic: str) -> List[str]:
    """提取开放性表达"""
    open_phrases = ['可能', '或许', '或许可以', '或许应该', '或许会', '或许应该']
    return [p for p in open_phrases if p.lower() in topic.lower()]

def extract_statement(topic: str) -> List[str]:
    """提取陈述句关键词"""
    statement_words = ['是', '不是', '可以', '不能', '应该', '不应该', '必须', '必须不']
    return [s for s in statement_words if s.lower() in topic.lower()]

def extract_3path(topic: str) -> List[str]:
    """提取三路可能性空间关键词"""
    three_path = ['方案', 'A', 'B', 'C', '三种', '三个', '三个方案']
    return [p for p in three_path if p.lower() in topic.lower()]

# ==================== 导出入口 ====================

def main() -> None:
    """命令行测试入口"""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", required=True)
    ap.add_argument("--context", default="")
    args = ap.parse_args()
    
    score = calculate_qfl_score(args.topic)
    action, _ = qfl_gate_decision(args.topic)
    
    print(f"QFL Score: {score}")
    print(f"Action: {action}")
    print(f"Exit Code: {4 if action == 'block' else 2 if action == 'conditional' else 0}")
    
    # 输出详细分解
    print("\n--- 分解 ---")
    print(f"预设探测 (presup): {count_presup(args.topic)} × 2 = {count_presup(args.topic) * 2}")
    print(f"锚点提取 (anchors): {count_anchors(args.topic)} × 1 = {count_anchors(args.topic) * 1}")
    print(f"开放性判定 (openness): {count_openness(args.topic)} × 4 = {count_openness(args.topic) * 4}")
    print(f"陈述句识别 (statement): {count_statement(args.topic)} × 2 = {count_statement(args.topic) * 2}")
    print(f"三路可能性空间 (3-path): {count_3path(args.topic)} × 1 = {count_3path(args.topic) * 1}")

if __name__ == "__main__":
    main()