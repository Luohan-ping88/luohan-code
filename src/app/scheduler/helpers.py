"""调度器辅助函数（从 auto_scheduler_v8.py 迁出，SDD Task-02）。

仅搬运、不改逻辑。原模块通过
``from src.app.scheduler.helpers import _out_of_sample_top1, _is_task_success, _json_safe``
兼容再导出。
"""


def _out_of_sample_top1(
    val_predictor, df_features, feature_cols, positions, verification_window, logger
):
    """对验证窗口做前向预测，返回 Top-1 平均精度（样本外，无数据泄漏）。

    【B6修复】val_predictor 必须在「不含验证窗口」的数据上训练后传入，
    本函数仅对验证窗口做前向预测，不接触任何训练行，保证评估真实。
    """
    if verification_window < 2 or val_predictor is None:
        return 0.0
    correct_top1 = 0
    total = 0
    for i in range(len(df_features) - verification_window, len(df_features) - 1):
        test_row = df_features.iloc[i]
        test_features = test_row[feature_cols].values.astype(float)
        recent_data = {pos: df_features[pos].values[max(0, i - 10) : i] for pos in positions}
        actual = {pos: int(df_features[pos].iloc[i + 1]) for pos in positions}
        try:
            pred = val_predictor.predict(
                test_features, recent_data, top_k=8, feature_names=feature_cols
            )
            for pos in positions:
                top_k = pred.get(pos, {}).get("top_k", [])
                if actual[pos] in top_k[:1]:
                    correct_top1 += 1
                total += 1
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"  回测样本 {i} 预测失败: {e}")
    return (correct_top1 / total) if total > 0 else 0.0


def _is_task_success(result) -> bool:
    """统一的任务返回值「成功」判定（M-23）。

    旧判定有两种写法，各有缺陷：
      - `result is True or (isinstance(result, tuple) and result is not None)`
        → 后半段的 `result is not None` 恒真，等价于 `isinstance(result, tuple)`，
          于是 **任何元组**（含空元组 `()` 与失败元组 `(False, "err")`）都被判成功；
      - `result is not None and isinstance(result, tuple)`
        → 返回 dict / 字符串的处理器被一律判失败（假失败）。

    本函数按返回值形态分层判定，既修掉上述两处错误，又保持与历史返回值兼容。

    Args:
        result: 任务处理器的返回值

    Returns:
        是否判定为成功
    """
    if result is None:
        return False
    if isinstance(result, bool):
        return result
    if isinstance(result, dict):
        status = result.get("status")
        if status is None:
            status = result.get("success")
        if status is not None:
            if isinstance(status, bool):
                return status
            return str(status).upper() in (
                "SUCCESS",
                "SUCCESS_WITH_WARNING",
                "OK",
                "COMPLETED",
                "PASSED",
            )
        # 返回了非空 dict 但没有状态字段，视为有产出即成功
        return True
    if isinstance(result, (tuple, list)):
        if len(result) == 0:
            return False  # 空序列 = 无产出，判失败
        # 兼容历史写法 (False, "错误信息")
        return result[0] is not False
    return bool(result)


def _json_safe(o):
    """递归将 numpy 类型转为原生类型，避免 json.dump 崩溃（修复 B7）。"""
    try:
        import numpy as _np
    except ImportError:
        _np = None
    if isinstance(o, dict):
        return {k: _json_safe(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_json_safe(v) for v in o]
    if _np is not None:
        if isinstance(o, _np.integer):
            return int(o)
        if isinstance(o, _np.floating):
            return float(o)
        if isinstance(o, _np.bool_):
            return bool(o)
        if isinstance(o, _np.ndarray):
            return o.tolist()
    return o
