# V2.0 CAL 校准闭环层 - 零网络确定性代码
# 核心组件：Brier score, Murphy decomposition, Reliability curve, Coverage, Dependence splitting, Semantic clustering
# 评估维度：模型预测概率的校准质量，以及预测是否与实际结果一致

import json
import math
from collections import defaultdict
from typing import Dict, List, Tuple, Any

# ==================== Brier score ====================

def brier_score(predictions: List[float], outcomes: List[int]) -> float:
    """
    计算 Brier score（二分类预测概率的均方误差）。
    
    参数:
        predictions: 预测概率列表 (0-1)
        outcomes: 实际结果列表 (0或1)
        
    返回:
        Brier score (越小越好，0 为完美预测)
    """
    if len(predictions) != len(outcomes):
        raise ValueError("预测数量和实际结果数量必须相同")
    if not predictions:
        return 1.0  # 空预测的默认值
    
    n = len(predictions)
    return sum((p - o) ** 2 for p, o in zip(predictions, outcomes)) / n

# ==================== Murphy decomposition ====================

def murphy_decomposition(predictions: List[float], outcomes: List[int]) -> Dict[str, float]:
    """
    计算 Murphy decomposition（Brier score 的分解：可靠性、分辨力、均值调节）。
    
    Murphy decomposition: Brier = Reliability - Resolution + Uncertainty
    
    参数:
        predictions: 预测概率列表
        outcomes: 实际结果列表
        
    返回:
        包含 reliability, resolution, uncertainty, brier 的字典
    """
    n = len(predictions)
    if n == 0:
        return {"reliability": 0, "resolution": 0, "uncertainty": 1, "brier": 1.0}
    
    # Brier score
    brier = brier_score(predictions, outcomes)
    
    # 不确定度 = p * (1-p) 的期望，其中 p 是所有预测的平均概率
    p_mean = sum(predictions) / n
    uncertainty = p_mean * (1 - p_mean)
    
    # 可靠性：将预测按“置信度桶”分组，计算每组实际发生频率
    # 简化：使用 10 个桶
    n_bins = 10
    bin_width = 1.0 / n_bins
    
    reliability = 0.0
    bin_counts = defaultdict(int)
    bin_outcomes = defaultdict(int)
    
    for p, o in zip(predictions, outcomes):
        bin_idx = min(int(p / bin_width), n_bins - 1)
        bin_counts[bin_idx] += 1
        bin_outcomes[bin_idx] += o
    
    for bin_idx in range(n_bins):
        bin_count = bin_counts.get(bin_idx, 0)
        if bin_count > 0:
            bin_mean_p = sum(
                p for p, o in zip(predictions, outcomes)
                if min(int(p / bin_width), n_bins - 1) == bin_idx
            ) / bin_count
            bin_actual_freq = bin_outcomes.get(bin_idx, 0) / bin_count
            reliability += (bin_count / n) * (bin_mean_p - bin_actual_freq) ** 2
    
    # 分辨力：预测区分实际结果的能力
    resolution = 0.0
    for bin_idx in range(n_bins):
        bin_count = bin_counts.get(bin_idx, 0)
        if bin_count > 0 and bin_outcomes.get(bin_idx, 0) > 0:
            bin_actual_freq = bin_outcomes.get(bin_idx, 0) / bin_count
            resolution += (bin_count / n) * (bin_actual_freq - p_mean) ** 2
    
    return {
        "reliability": round(reliability, 6),
        "resolution": round(resolution, 6),
        "uncertainty": round(uncertainty, 6),
        "brier": round(brier, 6)
    }

# ==================== Reliability curve ====================

def reliability_curve(predictions: List[float], outcomes: List[int], n_bins: int = 10) -> Dict[str, List]:
    """
    生成可靠性曲线数据点。
    
    参数:
        predictions: 预测概率列表
        outcomes: 实际结果列表
        n_bins: 桶的数量
        
    返回:
        包含桶边界、平均预测概率和实际发生频率的字典
    """
    bin_width = 1.0 / n_bins
    bins = []
    
    for i in range(n_bins + 1):
        low = i * bin_width
        high = (i + 1) * bin_width if i < n_bins else 1.0
        
        # 该桶内的预测和结果
        bin_preds = [p for p, o in zip(predictions, outcomes) if low <= p < high]
        bin_outs = [o for p, o in zip(predictions, outcomes) if low <= p < high]
        
        if bin_preds:
            avg_pred = sum(bin_preds) / len(bin_preds)
            actual_freq = sum(bin_outs) / len(bin_outs)
        else:
            avg_pred = 0.0
            actual_freq = 0.0
        
        bins.append({
            "range": f"[{low:.2f}, {high:.2f})",
            "avg_prediction": round(avg_pred, 4),
            "actual_frequency": round(actual_freq, 4),
            "count": len(bin_preds)
        })
    
    return {"bins": bins, "n_bins": n_bins}

# ==================== Coverage ====================

def coverage(predictions: List[float], outcomes: List[int], threshold: float = 0.5) -> Dict[str, Any]:
    """
    计算覆盖度——在给定阈值下，预测是否覆盖了所有实际情况。
    
    参数:
        predictions: 预测概率列表
        outcomes: 实际结果列表
        threshold: 决策阈值
        
    返回:
        覆盖度指标字典
    """
    predicted_positive = sum(1 for p in predictions if p >= threshold)
    actual_positive = sum(1 for o in outcomes if o == 1)
    
    # 覆盖度：预测为正的比例与实际正例比例的比率
    if actual_positive > 0:
        cover_ratio = predicted_positive / actual_positive
    else:
        cover_ratio = 1.0 if predicted_positive == 0 else float('inf')
    
    # 无覆盖风险：实际正例有但未被预测覆盖
    missed_positives = actual_positive - predicted_positive
    
    return {
        "threshold": threshold,
        "predicted_positive_count": predicted_positive,
        "actual_positive_count": actual_positive,
        "coverage_ratio": round(cover_ratio, 4),
        "missed_positives": max(0, missed_positives),
        "well_calibrated": cover_ratio >= 0.8 and cover_ratio <= 1.25
    }

# ==================== Dependence splitting ====================

def dependence_splitting(
    predictions: List[float],
    outcomes: List[int],
    split_features: List[str]
) -> Dict[str, Dict[str, float]]:
    """
    依赖分裂——按特征分裂数据以检测依赖关系。
    
    参数:
        predictions: 预测概率列表
        outcomes: 实际结果列表
        split_features: 用于分裂的特征列表（与预测/结果配对的标签）
        
    返回:
        按特征分组的每个组的 Brier score 和分解指标
    """
    if len(predictions) != len(outcomes) or len(predictions) != len(split_features):
        raise ValueError("预测、结果和特征长度必须相同")
    
    groups = defaultdict(lambda: {"predictions": [], "outcomes": []})
    
    for p, o, f in zip(predictions, outcomes, split_features):
        groups[f]["predictions"].append(p)
        groups[f]["outcomes"].append(o)
    
    result = {}
    for group_name, data in groups.items():
        pred = data["predictions"]
        out = data["outcomes"]
        if pred:
            result[group_name] = {
                "brier": round(brier_score(pred, out), 6),
                "count": len(pred)
            }
        else:
            result[group_name] = {
                "brier": 1.0,
                "count": 0
            }
    
    return result

# ==================== Semantic clustering ====================

def semantic_clustering(
    predictions: List[float],
    outcomes: List[int],
    texts: List[str],
    cluster_method: str = "kmeans"
) -> Dict[str, Any]:
    """
    语义聚类——按语义相似性聚类预测结果，统计每类的校准质量。
    注意：此处使用基于关键词的简化聚类，实际可使用 embedding + 聚类算法。
    
    参数:
        predictions: 预测概率列表
        outcomes: 实际结果列表
        texts: 对应的文本描述列表
        cluster_method: 聚类方法
        
    返回:
        聚类结果字典，包含每类的评估指标
    """
    # 简化实现：基于预测概率范围聚类
    n_clusters = min(5, len(predictions))
    
    # 简单的概率范围划分
    p_min = min(predictions)
    p_max = max(predictions)
    bin_width = (p_max - p_min) / n_clusters if n_clusters > 1 else 1.0
    
    clusters = {}
    for i in range(n_clusters):
        low = p_min + i * bin_width
        high = p_min + (i + 1) * bin_width if i < n_clusters - 1 else p_max
        
        # 该聚类内的预测和结果
        cluster_preds = [
            p for p, o, t in zip(predictions, outcomes, texts)
            if low <= p < high or (i == n_clusters - 1 and p == high)
        ]
        cluster_outs = [
            o for p, o, t in zip(predictions, outcomes, texts)
            if low <= p < high or (i == n_clusters - 1 and p == high)
        ]
        
        if cluster_preds:
            clusters[f"cluster_{i}"] = {
                "range": f"[{low:.2f}, {high:.2f})",
                "count": len(cluster_preds),
                "avg_prediction": round(sum(cluster_preds) / len(cluster_preds), 4),
                "actual_frequency": round(sum(cluster_outs) / len(cluster_outs), 4),
                "brier": round(brier_score(cluster_preds, cluster_outs), 6)
            }
        else:
            clusters[f"cluster_{i}"] = {
                "range": f"[{low:.2f}, {high:.2f})",
                "count": 0,
                "avg_prediction": 0.0,
                "actual_frequency": 0.0,
                "brier": 1.0
            }
    
    return {"clusters": clusters, "n_clusters": n_clusters}

# ==================== 校准评估报告 ====================

def calibration_report(
    predictions: List[float],
    outcomes: List[int],
    texts: List[str] = None
) -> Dict[str, Any]:
    """
    生成完整校准评估报告，整合 Brier、Murphy decomposition、可靠性曲线、
    覆盖度和依赖分裂/语义聚类结果。
    
    参数:
        predictions: 预测概率列表
        outcomes: 实际结果列表
        texts: 可选的文本描述列表
        
    返回:
        完整校准报告字典
    """
    n = len(predictions)
    if n == 0:
        return {"error": "无预测数据"}
    
    # 基础指标
    brier = brier_score(predictions, outcomes)
    murphy = murphy_decomposition(predictions, outcomes)
    cov = coverage(predictions, outcomes)
    reliability_data = reliability_curve(predictions, outcomes)
    
    report = {
        "summary": {
            "total_predictions": n,
            "brier_score": brier,
            "overall_calibration": "well_calibrated" if brier < 0.2 else "needs_improvement"
        },
        "murphy_decomposition": murphy,
        "coverage": cov,
        "reliability_curve": reliability_data,
    }
    
    # 语义聚类（如果提供了文本）
    if texts and len(texts) == n:
        report["semantic_clustering"] = semantic_clustering(predictions, outcomes, texts)
    else:
        report["semantic_clustering"] = {"note": "无文本输入，使用概率范围聚类"}
    
    # 依赖分裂（如果提供了特征）
    # 此处简化，不自动包含依赖分裂，需显式调用 dependence_splitting
    
    # 校准建议
    if murphy["reliability"] > 0.1:
        report["recommendations"] = ["模型存在可靠性问题，建议进行可靠性校正"]
    else:
        report["recommendations"] = ["模型校准良好"]
    
    if not cov["well_calibrated"]:
        report["recommendations"].append("覆盖度不足，建议调整决策阈值或扩展预测范围")
    
    return report

# ==================== 导出入口 ====================

def main() -> None:
    """命令行测试入口"""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--predictions", required=True, help="JSON 列表，如 [0.8, 0.6, 0.3, 0.9]")
    ap.add_argument("--outcomes", required=True, help="JSON 列表，如 [1, 0, 0, 1]")
    ap.add_argument("--texts", default="", help="JSON 字符串列表，可选")
    ap.add_argument("--action", choices=["report", "brier", "murp"], default="report")
    args = ap.parse_args()
    
    predictions = json.loads(args.predictions)
    outcomes = json.loads(args.outcomes)
    texts = json.loads(args.texts) if args.texts else None
    
    if args.action == "brier":
        score = brier_score(predictions, outcomes)
        print(f"Brier score: {score:.4f}")
    elif args.action == "murp":
        murphy = murphy_decomposition(predictions, outcomes)
        print(f"Murphy decomposition: {json.dumps(murphy, ensure_ascii=False, indent=2)}")
    elif args.action == "report":
        report = calibration_report(predictions, outcomes, texts)
        print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()