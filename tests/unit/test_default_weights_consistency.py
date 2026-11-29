"""契约一致性：融合默认权重必须是**单一真源**（2026-11-14 重构后）。

背景（实测，非推测）
------------------
同一份 6 模型权重曾在本仓写死 4 份字面量，因为各份归一化和都恰为 1.0，
**单看任何一份都自洽**，只有互相比对才暴露漂移（曾 hmm 0.10 vs 0.15、
mamba 0.20 vs 0.15，各偏 5pp）：
  1. enhanced_predictor.EnhancedPL5Predictor.DEFAULT_WEIGHTS  regret 失效时的兜底
  2. online_regret_weights.DEFAULT_WEIGHTS                    阻尼收缩锚点 + 样本不足回退
  3. adaptive/regime_router._IID_WEIGHTS                      IID 态建议权重（仅报告）
  4. self_learning._generate_strategy_suggestions 内的 base    策略建议的再平衡基准
     （第 4 份是本文件 (d) 的同值字面量 AST 守卫在重构时实测发现，非人工排查所得）
现唯一字面量收敛到 `src/core/constants.py::FUSION_DEFAULT_WEIGHTS`，四处一律
`dict(FUSION_DEFAULT_WEIGHTS)` 取副本。本测试同时锁四件事：
  (a) 四处取用值逐键相等且等于真源；
  (b) 四处都是**副本**（改一处不能污染真源或其他消费者）；
  (c) 真源字面量被直接钉死（防「几处一起改错」）；
  (d) 除 constants.py 外不得再出现同值 6 键字面量（防第 5 份拷贝复活）。

为何是这组值（方向不是偏好）
--------------------------
1. 有实证来历：2026-09-29 影子回放（真实 archive 187 期）选其为阻尼收缩锚点，
   命中率 0.7351 vs 均匀锚点 0.7297。
2. 它是实际生效值：`prediction_enhancements.regret_apply=true` ⇒ predict 每轮
   把 self.weights 覆盖成 `logs/regret_weights.json`，而该 state 长期 ≈ 这组值
   （实测 L∞=7.17e-04）。
3. 兜底值必须等于实际值，否则 regret 一失效权重就静默跳 5pp。

⛔ 反向数值已实测禁止
-------------------
`update_from_archive` 在真实 archive（n=60）上的 dw_linf：
  anchor=本组值（hmm .15/mamba .15）  7.710e-05  < floor 1e-4 ⇒ decision_skipped=True（不写盘）
  anchor=旧 enhanced 那份（.10/.20）  1.499e-02  > floor      ⇒ decision_skipped=False（写盘！）
即「统一常量」会顺手激活整条学习链并覆盖生产权重。本测试因此同时锁住
DECISION_FLOOR 不得下调（下调等于换一条路径激活同一件事）。
"""
import ast
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from src.core import constants as C
from src.core.adaptive import regime_router as rr
from src.core.models import online_regret_weights as rw
from src.core.models.enhanced_predictor import EnhancedPL5Predictor

ANCHOR = {
    "stacking": 0.25,
    "hmm": 0.15,
    "copula": 0.15,
    "bsts": 0.10,
    "mamba": 0.15,
    "itransformer": 0.20,
}


def _consumers():
    return (
        ("enhanced", EnhancedPL5Predictor.DEFAULT_WEIGHTS),
        ("online", rw.DEFAULT_WEIGHTS),
        ("regime_iid", rr._IID_WEIGHTS),
    )


def test_consumers_equal_single_source():
    """三处消费者逐键严格等于唯一真源（浮点严格相等，均为同一组字面量）。"""
    assert C.FUSION_DEFAULT_WEIGHTS == ANCHOR, (
        "唯一真源 FUSION_DEFAULT_WEIGHTS 被改动（实得 %r）" % (dict(C.FUSION_DEFAULT_WEIGHTS),)
    )
    for name, w in _consumers():
        assert set(w.keys()) == set(rw.MODELS), "%s 键集不等于 6 模型契约: %s" % (name, sorted(w))
        for m in rw.MODELS:
            assert w[m] == C.FUSION_DEFAULT_WEIGHTS[m], (
                "%s.%s = %r 与真源 %r 不一致（禁止再手抄字面量，改为 dict(FUSION_DEFAULT_WEIGHTS)）"
                % (name, m, w[m], C.FUSION_DEFAULT_WEIGHTS[m])
            )


def test_consumers_are_copies_not_aliases():
    """三处必须是副本：原地改动不能污染真源，也不能互相污染。

    这条防的是「重构时把 dict(...) 简写成直接赋值」——那样 `self.weights` 之类的
    就地更新会顺着别名改到常量真源，症状是首次预测后所有兜底值一起漂移，
    且极难定位（真源本身没有写操作）。
    """
    for name, w in _consumers():
        assert w is not C.FUSION_DEFAULT_WEIGHTS, (
            "%s 直接引用了真源对象（应为 dict(FUSION_DEFAULT_WEIGHTS) 副本）" % name
        )
    # 真源自身不可被消费者改动：改 enhanced 类属性后，真源与另外两处必须不变。
    EnhancedPL5Predictor.DEFAULT_WEIGHTS["stacking"] = 0.99
    try:
        assert C.FUSION_DEFAULT_WEIGHTS["stacking"] == 0.25, "真源被消费者原地改动污染"
        assert rw.DEFAULT_WEIGHTS["stacking"] == 0.25, "online 与 enhanced 共享了同一对象"
        assert rr._IID_WEIGHTS["stacking"] == 0.25, "regime 与 enhanced 共享了同一对象"
    finally:
        EnhancedPL5Predictor.DEFAULT_WEIGHTS["stacking"] = 0.25


def test_default_weights_form_distribution():
    """三处都必须是合法分布（和为 1、每项为正）。"""
    for name, w in _consumers():
        assert abs(sum(w.values()) - 1.0) < 1e-9, "%s 权重和 != 1: %r" % (name, sum(w.values()))
        assert all(v > 0 for v in w.values()), "%s 存在非正权重: %r" % (name, w)


def test_contract_keys_match_coerce():
    """DEFAULT_WEIGHTS 键序必须与融合契约 _CONTRACT_6 一致（补齐时不引入非契约键）。"""
    assert tuple(EnhancedPL5Predictor.DEFAULT_WEIGHTS.keys()) == tuple(
        EnhancedPL5Predictor._CONTRACT_6
    ), "DEFAULT_WEIGHTS 键序与 _CONTRACT_6 不一致，_coerce_contract_weights 会错位补齐"


def test_no_duplicate_literal_outside_single_source():
    """src/ 下不得再出现「同值 6 键权重字面量」（防第 4 份拷贝复活）。

    只标记**数值完全相同**的字典字面量：WEAK_SIGNAL/BREAKOUT 的建议权重、predictor.py
    的旧 4 模型权重等虽然键名重叠，但数值不同，属不同语义，不误报。
    """
    root = Path(__file__).resolve().parents[2] / "src"
    dupes = []
    for path in root.rglob("*.py"):
        if path.parent.name == "core" and path.name == "constants.py":
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        # 便宜预筛：AST 只解析可能含 6 模型键的文件，避免全仓 parse 拖慢测试
        if '"stacking"' not in text or '"itransformer"' not in text:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Dict) or len(node.keys) != len(ANCHOR):
                continue
            got = {}
            for k, v in zip(node.keys, node.values):
                if not isinstance(k, ast.Constant) or not isinstance(k.value, str):
                    got = None
                    break
                if not isinstance(v, ast.Constant) or not isinstance(v.value, (int, float)):
                    got = None
                    break
                got[k.value] = float(v.value)
            if got == ANCHOR:
                dupes.append("%s:%d" % (path.relative_to(root.parent).as_posix(), node.lineno))
    assert not dupes, (
        "以下位置重复写死了融合默认权重字面量（应改 dict(FUSION_DEFAULT_WEIGHTS)）：\n  "
        + "\n  ".join(dupes)
    )


def test_self_learning_base_uses_single_source():
    """self_learning 的策略建议基准必须等于真源（第 4 份拷贝的行为级回归）。

    该方法产出的 ensemble_weights 会经 apply_suggestion -> predictor.apply_strategy_weights
    直接进下一期预测融合，且 `base` 会随 source_metrics 落盘进 suggestion_history；
    若基准与真源漂移，等于以「策略建议」的名义静默改权重，事后只能从历史文件反推。
    静态守卫（(d)）只能拦住「字面量复活」，拦不住「换成另一组数值但不同源」，故补本用例。
    """
    from src.core.self_learning import SelfLearningSystem

    class _Stub:
        def diagnose_weaknesses(self, min_samples=5):
            return {
                "weak_models": [
                    {"model": "hmm", "mean_top3_rate": 0.10, "samples": 12},
                    {"model": "mamba", "mean_top3_rate": 0.20, "samples": 12},
                ]
            }

    sugs = SelfLearningSystem._generate_strategy_suggestions(_Stub())
    assert sugs, "弱模型证据充分时应产出策略建议（否则本用例失去判别力）"
    base = sugs[0].source_metrics.get("base")
    assert base == C.FUSION_DEFAULT_WEIGHTS, (
        "策略建议基准与真源不一致: %r（该值会进 source_metrics 并影响再平衡权重）" % (base,)
    )


def test_decision_floor_not_lowered():
    """DECISION_FLOOR 是决策盲区门禁而非可调旋钮（O-35 实测 1e-4 为盲区下界）。

    下调它 = 让 i.i.d. 噪声 Δw 越过死区、制造无谓换号 churn（噪声容忍悖论）。
    本断言与权重同源约束配套：若有人靠调 floor 来「让学习动起来」，
    会同时触发本测试与 test_consumers_equal_single_source 的约束链。
    """
    assert rw.DECISION_FLOOR_DEFAULT == 1e-4, (
        "DECISION_FLOOR 被改为 %r；O-35 实测盲区下界为 1e-4，"
        "严禁为激活学习而下调（见 online_regret_weights.py 常量注释）"
        % (rw.DECISION_FLOOR_DEFAULT,)
    )


def test_shrink_and_baseline_defaults_locked():
    """阻尼收缩默认参数锁定（2026-09-29 方案 A 影子回放的拐点值）。"""
    assert rw.SHRINK_DEFAULT == 0.30, "shrink 拐点 0.3（更大收益递减），改动需重跑 187 期回放"
    assert rw.BASELINE_MODE_DEFAULT == "mean", "best 模式含极值选择偏差，已废弃"
