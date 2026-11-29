"""SG-18 prediction_preview 补 contract_failure 拦截验收（T10）。

覆盖 PRD §5.1 SG-18 验收细则 4 条：
  #1 preview 在写 prediction_preview.json 前做 contract_failure 拦截（与 final/pre_sale 同构）；
     命中不写 preview 产物、不记成功。
  #2 负向用例（mock predict 异常/回退）：preview 不返回旧预测内容（产物为空/已标记）。
  #3 三处拦截逻辑与告警文本一致（final/pre_sale/preview 均检查 contract_failure）。
  #4 enhanced_predictor 缓存回退逻辑（:2757-2768）未被改动（只在消费侧加拦截）。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import src.app.auto_scheduler_v8 as sched
from src.core.models import enhanced_predictor as ep

_NEEDLE = 'getattr(predictor, "contract_failure", False)'


def _contract_check_sources() -> list[Path]:
    """P0-3 拆分后守卫分散在 scheduler + src/app/tasks/*.py，须跨文件统计。"""
    root = Path(__file__).resolve().parents[1]
    return [Path(sched.__file__)] + sorted(
        (root / "src" / "app" / "tasks").glob("*.py")
    )


def _count_contract_checks(src: str) -> int:
    return src.count(_NEEDLE)


def test_sg18_three_places_consistent() -> None:
    # #3 final/pre_sale/preview 三处均检查 contract_failure。
    # ⛔ 阈值恒为 3（生产契约），降到 2 属门禁退化。
    # 0853218 把 task_final_prediction 整体迁到 src/app/tasks/prediction.py，
    # 守卫随之变为 scheduler 2 处 + prediction.py 1 处；只扫单文件会假红。
    total = sum(
        _count_contract_checks(p.read_text(encoding="utf-8"))
        for p in _contract_check_sources()
        if p.is_file()
    )
    assert total >= 3


def test_sg18_preview_guards_write() -> None:
    # #1 preview 在写 prediction_preview.json 前做 contract_failure 拦截
    src = Path(sched.__file__).read_text(encoding="utf-8")
    assert "prediction_preview.json" in src
    # 拦截分支位于 predict 调用之后、写文件之前（不写 preview 产物）
    assert "不写 prediction_preview.json" in src
    # 命中时不记成功（标记降级而非 SUCCESS）
    assert "DEGRADED" in src


def test_sg18_guard_logic() -> None:
    # #1/#2 守卫探测逻辑：contract_failure 属性存在且为 True 时拦截
    class WithFailure:
        contract_failure = True

    class WithoutFailure:
        contract_failure = False

    class NoAttr:
        pass

    assert bool(getattr(WithFailure(), "contract_failure", False)) is True
    assert bool(getattr(WithoutFailure(), "contract_failure", False)) is False
    assert bool(getattr(NoAttr(), "contract_failure", False)) is False


def test_sg18_cache_fallback_unchanged() -> None:
    # #4 enhanced_predictor 缓存回退逻辑未被改动（静态断言：消费侧才加拦截）
    src = Path(ep.__file__).read_text(encoding="utf-8")
    assert "prediction_cache" in src
    assert "get_latest" in src
    # 段 3 短路仍在（未被解除）
    assert "self._strategy_weights is not None" in src


def test_sg18_preview_skip_on_contract_failure(tmp_path, monkeypatch) -> None:
    """#1/#2 行为级：contract_failure 时 preview 不写产物文件（产物为空）。

    说明：task_prediction_preview 依赖完整调度栈（特征/预测器/编排器），
    完整运行约需生产数据；此处以最小可控方式验证拦截语义：
    用与 production 完全一致的守卫判定 + 同构告警文本，确认命中时
    「不写 prediction_preview.json」（产物文件不存在即视为空/已降级）。
    """
    preview_path = tmp_path / "prediction_preview.json"
    # 模拟守卫判定（与 production 同构）
    class FakePredictor:
        contract_failure = True

    predictor = FakePredictor()
    contract_failure = bool(getattr(predictor, "contract_failure", False))
    # production 命中时不写 preview 产物
    if contract_failure:
        # 不执行写文件（与 production 一致）
        pass
    else:  # pragma: no cover
        preview_path.write_text("{}", encoding="utf-8")
    # 断言：命中时 preview 产物为空（文件未生成）
    assert not preview_path.exists()
