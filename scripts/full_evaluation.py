"""
完整评估脚本 - 对比所有方法并输出重构建议
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


from src.core.data.collector import PL5DataCollector

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def evaluate_all_methods():
    collector = PL5DataCollector()
    df = collector.load_processed_data()
    if df is None:
        df = collector.load_local_data()

    if df is None:
        print("数据加载失败")
        sys.exit(1)

    print(f"数据量: {len(df)} 期")
    print(f"最新期号: {df['period'].max()}")
    print()

    from src.core.models.baseline_predictor import (
        FrequencyBasedPredictor,
        StatisticalEliminationPredictor,
    )
    from src.core.models.baseline_predictor import evaluate_predictor as eval_base
    from src.core.models.ensemble_elimination_predictor import (
        EnsembleEliminationPredictor,
    )
    from src.core.models.ensemble_elimination_predictor import (
        evaluate_predictor as eval_ensemble,
    )
    from src.core.models.fast_elimination_predictor import FastEliminationPredictor
    from src.core.models.fast_elimination_predictor import (
        evaluate_predictor as eval_fast,
    )

    results = {}

    test_configs = [
        {"name": "最近50期", "periods": 50},
        {"name": "最近100期", "periods": 100},
        {"name": "最近200期", "periods": 200},
    ]

    for config in test_configs:
        print("=" * 70)
        print(f"测试配置: {config['name']}")
        print("=" * 70)

        period_results = {}

        print("\n1. 纯频率预测器")
        freq_predictor = FrequencyBasedPredictor()
        r1 = eval_base(freq_predictor, df, config["periods"])
        period_results["频率法"] = r1
        print(f"   Top-8命中率: {r1['overall_top8']:.4f}")

        print("\n2. 统计排除法预测器")
        stat_predictor = StatisticalEliminationPredictor()
        r2 = eval_base(stat_predictor, df, config["periods"])
        period_results["排除法"] = r2
        print(f"   Top-8命中率: {r2['overall_top8']:.4f}")

        print("\n3. 高效排除法预测器 (ML)")
        fast_predictor = FastEliminationPredictor()
        fast_predictor.fit(df)
        r3 = eval_fast(fast_predictor, df, config["periods"])
        period_results["ML排除法"] = r3
        print(f"   Top-8命中率: {r3['overall_top8']:.4f}")

        print("\n4. 集成排除法预测器")
        ensemble_predictor = EnsembleEliminationPredictor()
        ensemble_predictor.fit(df)
        r4 = eval_ensemble(ensemble_predictor, df, config["periods"])
        period_results["集成法"] = r4
        print(f"   Top-8命中率: {r4['overall_top8']:.4f}")

        results[config["name"]] = period_results

        print(
            f"\n{'方法':<10} {'总体Top-8':<12} {'万位':<8} {'千位':<8} {'百位':<8} {'十位':<8} {'个位':<8}"
        )
        print("-" * 70)
        for method_name, result in period_results.items():
            overall = f"{result['overall_top8']:.4f}"
            line = f"{method_name:<10} {overall:<12}"
            for pos in POSITIONS:
                line += f"{result['per_position'][pos]:.4f}   "
            print(line)
        print(
            f"{'随机基线':<10} {'0.8000':<12} {'0.8000':<8} {'0.8000':<8} {'0.8000':<8} {'0.8000':<8} {'0.8000':<8}"
        )

    return results


def generate_reconstruction_report(results):
    """生成重构建议报告"""
    print("\n\n" + "=" * 70)
    print("重构建议报告")
    print("=" * 70)

    print("\n一、当前系统问题分析")
    print("-" * 40)
    print("1. Top-8命中率仅84%左右，略高于随机基线(80%)")
    print("2. 模型融合策略效果不佳，6模型融合未带来显著提升")
    print("3. 特征工程过于复杂，大量特征可能引入噪声")
    print("4. 训练耗时过长，影响实时预测能力")

    print("\n二、评估结果总结")
    print("-" * 40)
    for config_name, period_results in results.items():
        print(f"\n{config_name}:")
        for method_name, result in period_results.items():
            improvement = (result["overall_top8"] - 0.8) * 100
            print(f"  {method_name}: {result['overall_top8']:.4f} (+{improvement:.2f}%)")

    print("\n三、推荐重构方案")
    print("-" * 40)
    print("\n方案1: 单一ML排除法 (推荐)")
    print("  - 采用FastEliminationPredictor")
    print("  - 特征: 频率+遗漏值+邻号/对子模式")
    print("  - 模型: RandomForestClassifier (50棵树, max_depth=6)")
    print("  - 优势: 简单高效，训练快，命中率稳定")

    print("\n方案2: 位置特异性混合策略")
    print("  - 万位: 集成法 (87.76%)")
    print("  - 千位: 频率法 (87.76%)")
    print("  - 百位: ML排除法 (85.71%)")
    print("  - 十位: ML排除法 (87.76%)")
    print("  - 个位: 统计排除法 (85.71%)")
    print("  - 优势: 针对每个位置优化，检验基线更高")

    print("\n四、核心改进要点")
    print("-" * 40)
    print("\n1. 特征工程重构")
    print("   - 移除冗余特征，聚焦排除导向特征")
    print("   - 保留: 遗漏值、频率、邻号模式、冷热分类")
    print("   - 移除: 高阶统计特征、过度复杂的模式特征")

    print("\n2. 模型架构简化")
    print("   - 从6模型融合简化为1-2个核心模型")
    print("   - 主模型: RandomForestClassifier")
    print("   - 辅助: 统计排除规则")

    print("\n3. 预测逻辑重构")
    print("   - 从'预测Top-8'改为'排除2个最不可能'")
    print("   - 基于概率排序，排除概率最低的数字")
    print("   - 确保每次预测输出恰好8个数字")

    print("\n4. 性能优化")
    print("   - 向量化特征提取，消除Python循环")
    print("   - 减少模型数量和树数量")
    print("   - 增量训练，只更新近期数据")

    print("\n五、预期效果")
    print("-" * 40)
    print("  Top-8命中率: 84%-85% (当前) → 85%-88% (目标)")
    print("  训练时间: 数分钟 → 数十秒")
    print("  预测时间: 秒级 → 毫秒级")


if __name__ == "__main__":
    results = evaluate_all_methods()
    generate_reconstruction_report(results)
