#!/usr/bin/env python3
"""
动态特征组验证器
用于依据开奖数据的变化采用动态的多维特征组验证训练策略
"""
import logging
from typing import Any

import numpy as np
import pandas as pd

from src.core.config import LOGS_DIR, MODELS_DIR
from src.core.data.collector import PL5DataCollector
from src.core.features.engineer import FeatureEngineer
from src.core.features.feature_version_manager import load_contract_lock
from src.core.models.enhanced_predictor import EnhancedPL5Predictor
from src.core.utils.time_utils import now_utc8

logger = logging.getLogger("PL5.src.core.features.dynamic_validator")


class DynamicFeatureValidator:
    """动态特征组验证器

    用于依据开奖数据的变化采用动态的多维特征组验证训练策略
    能够适应开奖数据的变化及检验出最佳特征组合
    """

    def __init__(self):
        self.collector = PL5DataCollector()
        self.engineer = FeatureEngineer()
        self.best_feature_config = None
        self.validation_history = []

    def generate_feature_combinations(self) -> list[dict[str, Any]]:
        """生成多种特征组合策略

        Returns:
            List[Dict[str, Any]]: 特征组合策略列表
        """
        # 【2026-08-27 P0修复】
        # 1) 移除 full_features(select_top=None)：它是 785 列过度建模的来源，也是
        #    75<->785 契约翻转的根因之一，且用 100 样本测出的 0.85 是过拟合假象。
        # 2) 仅保留有界的 top-N 组合，避免 select_top=None / 极端值。
        # 【2026-08-31 P0-4 修复】除 select_top / method 维度外，新增「特征组」维度：
        #    DEFAULT_CONFIG 中 entropy/chaos/garch/granger/cross_correlation/
        #    cross_period_state 等特征组长期关闭，旧实现只调 select_top 永远测不到它们，
        #    客户期望的"智能动态应用多个特征组检验训练最优"从未发生。
        #    现按「特征组预设 × 有界 select_top」组合，使动态验证真正覆盖特征组开关探索。
        #    注：契约锁激活时本方法仍被 validate_and_update_features 短路（不进入），生产冻结。
        group_presets = [
            {"name": "baseline", "feature_groups": {}},
            {"name": "info_chaos", "feature_groups": {"entropy": True, "chaos": True}},
            {"name": "vol_causality", "feature_groups": {"garch": True, "granger": True}},
            {"name": "cross", "feature_groups": {"cross_correlation": True, "cross_period_state": True}},
        ]
        select_variants = [
            {"select_top": 50, "feature_selection_method": "rfe"},
            {"select_top": 100, "feature_selection_method": "rfe"},
        ]
        feature_combinations = []
        for _gp in group_presets:
            for _sv in select_variants:
                feature_combinations.append(
                    {
                        "name": f"{_gp['name']}_{_sv['feature_selection_method']}_{_sv['select_top']}",
                        "description": f"特征组={_gp['name']}, {_sv['feature_selection_method']}选前{_sv['select_top']}",
                        "select_top": _sv["select_top"],
                        "feature_selection_method": _sv["feature_selection_method"],
                        "feature_groups": _gp["feature_groups"],
                    }
                )

        # 若契约锁指定了 select_top 上下界，进一步裁剪候选组合，杜绝越界
        lock = load_contract_lock()
        if lock:
            lo = lock.get("min_select_top", 50)
            hi = lock.get("max_select_top", 200)
            feature_combinations = [
                c for c in feature_combinations
                if lo <= (c["select_top"] or 0) <= hi
            ]
            logger.info(
                f"[动态验证] 受契约锁约束，候选组合裁剪为 {len(feature_combinations)} 个 (select_top∈[{lo},{hi}])"
            )

        return feature_combinations

    def validate_feature_combination(
        self, df: pd.DataFrame, config: dict[str, Any]
    ) -> dict[str, Any]:
        """验证单个特征组合的性能

        Args:
            df: 输入数据
            config: 特征组合配置

        Returns:
            Dict[str, Any]: 验证结果
        """
        import time

        # region debug-point validate-combination-start
        time.time()
        logger.debug(f"[DEBUG] 开始验证特征组合: {config['name']} ({config['description']})")
        # endregion

        try:
            logger.info(f"验证特征组合: {config['name']} ({config['description']})")

            # 提取特征
            # region debug-point validate-combination-features
            logger.debug(f"[DEBUG] 特征组合 {config['name']}: 开始提取特征")
            # endregion
            # 【2026-08-31 P0-4】按组合特征组开关构造工程师；baseline(空组)复用默认配置
            _fg = config.get("feature_groups") or {}
            if _fg:
                engineer = FeatureEngineer(feature_group_overrides=_fg)
                logger.info(f"[动态验证] 组合 {config['name']} 启用特征组: {_fg}")
            else:
                engineer = self.engineer
            df_features = engineer.extract_all_features(
                df,
                select_top=config["select_top"],
                feature_selection_method=config["feature_selection_method"],
            )
            # region debug-point validate-combination-features-done
            logger.debug(
                f"[DEBUG] 特征组合 {config['name']}: 特征提取完成，特征数: {len(df_features.columns)}"
            )
            # endregion

            # 提取特征列
            feature_cols = [
                col
                for col in df_features.columns
                if col not in ["period", "date", "full_number", "wan", "qian", "bai", "shi", "ge"]
            ]

            # 划分训练集和测试集
            test_size = 20
            if len(df_features) < test_size * 2:
                logger.warning("数据量不足，使用全部数据进行验证")
                train_data = df_features
                test_data = df_features.tail(5)
            else:
                train_data = df_features.iloc[:-test_size]
                test_data = df_features.iloc[-test_size:]

            # 训练模型
            predictor = EnhancedPL5Predictor()
            predictor.fit(train_data, feature_cols)

            # 验证模型
            total_hits = 0
            total_tests = 0

            for i, row in test_data.iterrows():
                # 提取特征向量
                features_list = []
                for col in feature_cols:
                    val = row[col]
                    # 处理可能的 Inf/NaN 和类型问题
                    try:
                        val = float(val)
                        if np.isfinite(val):
                            features_list.append(val)
                        else:
                            features_list.append(0.0)
                    except (ValueError, TypeError):
                        features_list.append(0.0)

                features = np.array(features_list, dtype=np.float64)

                # 准备最近的原始数据
                recent_original_data = {}
                for pos in ["wan", "qian", "bai", "shi", "ge"]:
                    if pos in df.columns:
                        recent_data = df[pos].values[-20:] if len(df) >= 20 else df[pos].values
                        recent_original_data[pos] = recent_data

                # 预测
                predictions = predictor.predict(
                    features=features,
                    recent_original_data=recent_original_data,
                    top_k=8,
                    use_rl=False,
                    use_uncertainty=False,
                )

                # 验证预测结果
                for pos in ["wan", "qian", "bai", "shi", "ge"]:
                    actual_value = int(row[pos])
                    if pos in predictions and "top_k" in predictions[pos]:
                        top_k = predictions[pos]["top_k"]
                        if actual_value in top_k:
                            total_hits += 1
                        total_tests += 1

            # 计算准确率
            accuracy = total_hits / total_tests if total_tests > 0 else 0

            result = {
                "name": config["name"],
                "description": config["description"],
                "select_top": config["select_top"],
                "feature_selection_method": config["feature_selection_method"],
                "feature_groups": config.get("feature_groups", {}),
                "feature_count": len(feature_cols),
                "accuracy": accuracy,
                "hits": total_hits,
                "tests": total_tests,
                "timestamp": now_utc8().isoformat(),
            }

            logger.info(f"特征组合 {config['name']} 验证完成，准确率: {accuracy:.4f}")
            return result

        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"验证特征组合 {config['name']} 失败: {e}")
            return {
                "name": config["name"],
                "description": config["description"],
                "error": str(e),
                "timestamp": now_utc8().isoformat(),
            }

    def find_best_feature_combination(self, df: pd.DataFrame) -> dict[str, Any]:
        """寻找最佳特征组合

        Args:
            df: 输入数据

        Returns:
            Dict[str, Any]: 最佳特征组合配置
        """
        # 【2026-08-27 P0修复】生产特征契约锁：一旦锁定，直接返回锁定配置，
        # 严禁再跑动态搜索（动态搜索在 20 期小样本上噪声极大，曾造成 75<->785 翻转）。
        lock = load_contract_lock()
        if lock:
            cfg = lock.get("feature_config", {})
            logger.info(
                f"[动态验证] 契约锁已锁定，跳过动态搜索，直接使用锁定配置: {cfg}"
            )
            self.best_feature_config = {
                "select_top": cfg.get("select_top"),
                "feature_selection_method": cfg.get("feature_selection_method"),
                "feature_groups": cfg.get("feature_groups", {}),
            }
            return self.best_feature_config

        logger.info("开始寻找最佳特征组合...")

        # 生成特征组合策略
        feature_combinations = self.generate_feature_combinations()

        # 验证每个特征组合
        validation_results = []
        for config in feature_combinations:
            result = self.validate_feature_combination(df, config)
            if "error" not in result:
                validation_results.append(result)

        # 选择最佳特征组合
        if validation_results:
            # 【2026-08-27 P0修复】确定性择优：先按准确率降序，准确率相同时取特征数更少者
            # （奥卡姆剃刀，避免小样本噪声导致的 75<->785 翻转）。杜绝 max() 在并列时的不稳定取首。
            validation_results.sort(
                key=lambda x: (-float(x.get("accuracy", 0.0)), float(x.get("feature_count", 1e9)))
            )
            best_result = validation_results[0]
            logger.info(
                f"最佳特征组合: {best_result['name']}，准确率: {best_result['accuracy']:.4f}，"
                f"特征数: {best_result['feature_count']}（确定性择优：准确率降序+特征数升序）"
            )

            # 更新最佳特征配置（含特征组维度，使"智能动态应用多特征组"真正可被记录）
            self.best_feature_config = {
                "select_top": best_result["select_top"],
                "feature_selection_method": best_result["feature_selection_method"],
                "feature_groups": best_result.get("feature_groups", {}),
            }

            # 记录验证历史
            self.validation_history.append(
                {
                    "timestamp": now_utc8().isoformat(),
                    "best_feature_combination": best_result,
                    "all_results": validation_results,
                }
            )

            return self.best_feature_config
        else:
            logger.warning(
                "所有特征组合验证失败，回退到安全默认配置（select_top=100，避免全特征训练诱发OOM）"
            )
            return {"select_top": 100, "feature_selection_method": "rfe"}

    def get_best_feature_config(self) -> dict[str, Any]:
        """获取最佳特征配置

        Returns:
            Dict[str, Any]: 最佳特征配置
        """
        if self.best_feature_config is None:
            # 如果没有最佳配置，使用安全默认配置（避免 select_top=None 全特征训练）
            return {"select_top": 100, "feature_selection_method": "rfe"}
        return self.best_feature_config

    def validate_and_update_features(self, exploration_only: bool = False) -> dict[str, Any]:
        """验证并更新特征配置。

        Args:
            exploration_only: 为 True 时只做探索：候选**不写** ``best_feature_config.json``
                （生产契约文件），由调用方写入 ``models/feature_exploration.json``。
                训练主链（``force_validate=True``）固定使用该模式，防止 50/100 这类
                探索候选覆盖 171 契约（2026-12-28 观测审计 P0）。
        """
        # 【2026-08-27 P0修复】契约锁生效时：完全跳过数据加载与动态验证（避免反复抽 793 列、
        # 周期卡死在"三次佐证"、以及 75<->785 翻转），直接把锁定配置落地，与训练/预测保持一致。
        lock = load_contract_lock()
        if lock:
            cfg = lock.get("feature_config", {})
            logger.info(
                f"[动态验证] 契约锁已锁定，跳过动态验证，直接落地锁定配置: {cfg}"
            )
            self.best_feature_config = {
                "select_top": cfg.get("select_top"),
                "feature_selection_method": cfg.get("feature_selection_method"),
                "feature_groups": cfg.get("feature_groups", {}),
            }
            config_data = {
                "best_config": self.best_feature_config,
                "locked": True,
                "lock_reason": lock.get("reason", ""),
                "last_updated": now_utc8().isoformat(),
            }
            try:
                import json

                for config_dir in [MODELS_DIR, LOGS_DIR]:
                    config_path = config_dir / "best_feature_config.json"
                    with open(config_path, "w", encoding="utf-8") as f:
                        json.dump(config_data, f, indent=2, ensure_ascii=False)
                    logger.info(f"[契约锁] 锁定配置已保存到: {config_path}")
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.error(f"保存锁定配置失败: {e}")
            # 【2026-08-31 P0-5】契约锁激活时，附加只读影子验证（训练免费、不覆盖生产配置）
            self.run_shadow_validation()
            return {
                "success": True,
                "best_config": self.best_feature_config,
                "locked": True,
            }

        # 加载最新数据（使用 update_data 而非 load_processed_data，确保数据最新）
        df = self.collector.update_data()
        if df is None:
            logger.error("无法加载数据，使用默认特征配置")
            return {"success": False, "error": "无法加载数据"}

        # 寻找最佳特征组合
        best_config = self.find_best_feature_combination(df)

        # 【2026-12-28 契约守卫】探索模式：候选只回传给调用方（写 feature_exploration.json），
        # 绝不覆盖 best_feature_config.json —— 该文件是生产契约（171 列）的声明副本。
        if exploration_only:
            logger.info(
                "[动态验证] 探索模式：候选 %s 不写契约文件（由调用方写入探索文件）",
                best_config,
            )
            return {
                "success": True,
                "best_config": best_config,
                "validation_history": self.validation_history[-1:],
                "exploration": True,
                "report": {"all_results": self.validation_history[-5:]},
            }

        # 保存最佳特征配置（同时保存到 models 和 logs 目录，保持内容一致）
        config_data = {
            "best_config": best_config,
            "validation_history": self.validation_history[-5:],  # 只保存最近5次验证结果
            "last_updated": now_utc8().isoformat(),
        }
        try:
            import json

            for config_dir in [MODELS_DIR, LOGS_DIR]:
                config_path = config_dir / "best_feature_config.json"
                with open(config_path, "w", encoding="utf-8") as f:
                    json.dump(config_data, f, indent=2, ensure_ascii=False)
                logger.info(f"最佳特征配置已保存到: {config_path}")
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"保存最佳特征配置失败: {e}")

        return {
            "success": True,
            "best_config": best_config,
            "validation_history": self.validation_history[-1:],
        }

    # 【2026-08-31 P0-5 影子验证】契约锁激活时生产完全短路；此只读、训练免费、配置门控(默认关)
    # 的影子通道仅观测候选特征组组合并落盘到独立文件，绝不覆盖 best_feature_config.json、绝不加训练负载。
    def _shadow_validation_enabled(self) -> bool:
        try:
            from pathlib import Path as _P

            cfg_path = _P(__file__).resolve().parents[3] / "config" / "scheduler_config_v8.json"
            import json as _json

            if cfg_path.exists():
                with open(cfg_path, "r", encoding="utf-8") as f:
                    cfg = _json.load(f)
                return bool(
                    cfg.get("shadow_feature_validation", {}).get(
                        "enable_shadow_feature_validation", False
                    )
                )
        except Exception:  # 边界统一捕获全部异常（兜底）
            logger.debug("[影子验证] 读取配置失败，默认关闭")
        return False

    def run_shadow_validation(self) -> dict[str, Any] | None:
        """契约锁激活时的只读影子验证（训练免费、不覆盖生产配置）。

        仅调用 generate_feature_combinations()（廉价、不训练）生成候选特征组组合，
        用训练免费代理指标（select_top 升序=奥卡姆简化优先）排序并记录到独立的
        shadow_feature_validation.json，供人工/后续周期评估『若解锁会探索哪些组合』。
        绝不触发 validate_feature_combination（逐组合全模型训练），绝不写 best_feature_config.json。
        """
        lock = load_contract_lock()
        if not lock:
            logger.debug("[影子验证] 无契约锁，跳过（常规动态搜索已覆盖）")
            return None
        if not self._shadow_validation_enabled():
            logger.debug("[影子验证] 未启用（默认关闭），跳过")
            return None

        combos = self.generate_feature_combinations()  # 廉价，不训练
        if not combos:
            logger.debug("[影子验证] 无候选组合（受契约锁裁剪后为空），跳过")
            return None

        # 训练免费代理：select_top 越小越简单（奥卡姆），并列按名称稳定排序
        ranked = sorted(
            combos,
            key=lambda c: (float(c.get("select_top") or 1e9), str(c.get("name", ""))),
        )
        proxy_best = ranked[0] if ranked else None

        record = {
            "note": "TRAINING_FREE_PROXY：本记录为训练免费代理排序，非真实准确率；仅观测候选特征组组合。",
            "generated_at": now_utc8().isoformat(),
            "locked_config": lock.get("feature_config", {}),
            "candidate_count": len(combos),
            "candidates": [
                {
                    "name": c.get("name"),
                    "select_top": c.get("select_top"),
                    "feature_selection_method": c.get("feature_selection_method"),
                    "feature_groups": c.get("feature_groups", {}),
                }
                for c in ranked
            ],
            "proxy_best_by_occam": {
                "name": proxy_best.get("name") if proxy_best else None,
                "select_top": proxy_best.get("select_top") if proxy_best else None,
                "feature_groups": proxy_best.get("feature_groups", {}) if proxy_best else {},
            },
        }
        try:
            import json as _json

            written = []
            for d in [MODELS_DIR, LOGS_DIR]:
                sp = d / "shadow_feature_validation.json"
                with open(sp, "w", encoding="utf-8") as f:
                    _json.dump(record, f, indent=2, ensure_ascii=False)
                written.append(str(sp))
            logger.info(f"[影子验证] 候选组合 {len(combos)} 个已记录(训练免费代理)到: {written}")
            return record
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"[影子验证] 落盘失败: {e}")
            return None


if __name__ == "__main__":
    # 测试动态特征验证器
    validator = DynamicFeatureValidator()
    result = validator.validate_and_update_features()
    print(f"验证结果: {result}")
