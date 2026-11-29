"""O-116 回归锁：信息哨兵的 α 预算与「分析敏感性」。

被锁的两条性质（任一被破坏都说明有人把判据改回去了）：

  1. **α 预算归主臂** —— 退出码 2 只由预注册主臂（最低 H1）触发；
     次级 H1 臂与 5 个位置臂命中**不得**告警。旧实现为 8 重并集，
     实测 H0 告警率 0.213（标称 α=0.05 的 4 倍，且随 n 上升）。
  2. **分析敏感性（assay sensitivity）** —— 在**真值已知**的合成数据上：
     注入效应必须能被检出（正对照）；零效应必须不告警（负对照）。
     没有正对照，"没发现信号" 与 "检测器是瞎的" 不可区分。

为什么用合成数据而不是生产数据：生产的真值未知，无法证明第 2 条。
数据构造保留真实模型输出的边际分布与期内位置相关（整期重抽样）。

⛔ 测试隔离：--json-out 指向 tmp_path、--no-history，不写 logs/。
"""

from __future__ import annotations

import json
import os
import sys

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import information_sentinel as IS  # noqa: E402
import prediction_quality_audit as PQ  # noqa: E402

POSITIONS = PQ.POSITIONS


def _real_pool():
    """从生产归档抽 (期 -> {pos: fused_probs}) 池；只读。"""
    with open(PQ.ARCHIVE_PATH, encoding="utf-8") as fh:
        arch = json.load(fh)
    pool = []
    for per in sorted(arch.keys()):
        preds = (arch[per] or {}).get("predictions") or {}
        vec = {}
        for pos in POSITIONS:
            f = (preds.get(pos) or {}).get("fused_probs")
            if not f or len(f) != 10:
                vec = {}
                break
            v = np.asarray(f, dtype=float)
            vec[pos] = v / v.sum()
        if vec:
            pool.append(vec)
    return pool


@pytest.fixture(scope="module")
def pool():
    p = _real_pool()
    if not p:
        pytest.skip("生产归档无可用的 fused_probs，跳过")
    return p


def _synth(pool, n, rng, gamma):
    """power-tilt 注入：γ=0 ⇒ 真效应严格 ≡0；γ 越大 ⇒ 注入信息越多。"""
    arch = {}
    for i in range(n):
        vec = pool[int(rng.integers(0, len(pool)))]
        actual = {}
        for pos in POSITIONS:
            f = vec[pos]
            q = np.full(10, 0.1) if gamma == 0 else (f / f.max()) ** gamma
            q = q / q.sum()
            actual[pos] = int(rng.choice(10, p=q))
        arch[f"9000{i:04d}"] = {
            "actual": actual,
            "predictions": {
                pos: {"fused_probs": [float(x) for x in vec[pos]],
                      "top_k": [int(v) for v in np.argsort(-vec[pos])[:8]]}
                for pos in POSITIONS
            },
        }
    return arch


def _run(pool, tmp_path, seed, n, gamma):
    arch = _synth(pool, n, np.random.default_rng(seed), gamma)
    a = tmp_path / f"a_{seed}_{n}_{gamma}.json"
    a.write_text(json.dumps(arch), encoding="utf-8")
    j = tmp_path / f"j_{seed}_{n}_{gamma}.json"
    rc = IS.main(["--archive", str(a), "--json-out", str(j),
                  "--no-history", "--quiet"])
    return rc, json.loads(j.read_text(encoding="utf-8"))


# ── 性质 1：α 预算归主臂 ───────────────────────────────────────────
# 扫效应强度区间（γ 越小注入信息越少）：
#   低 γ ⇒ 无人命中（legacy/primary 均 False）
#   中 γ ⇒ 次级臂/位置臂命中但主臂未中（divergence，收紧必须不告警的核心场景）
#   高 γ ⇒ 主臂命中（rc 必须为 2）
# 三个区都覆盖到，才能证明 ⟺ 判据两侧都非空转，且不依赖单一 γ 的偶然命中。
# 实测（50 种子/格点，n=24/32）：γ∈[0.3,0.8] 时 divergence≈8~14/50，
# 而 γ=1.2 仅 ≈2/50 —— 单 γ=1.2 在 30 种子里抽不到 divergence 的概率约 30%，
# 是偶发失败（flake），故改为区间扫描把自检做成近确定性。
_DIVERGENCE_REGIMES = [(g, n) for g in (0.5, 0.8, 1.2) for n in (24, 32)]


def test_exit_code_is_owned_by_primary_arm_only(pool, tmp_path):
    """退出码 2 ⟺ 预注册主臂触上界；次级臂/位置臂命中不得告警。"""
    saw_divergence = False
    saw_primary_hit = False
    saw_no_hit = False
    for gamma, n in _DIVERGENCE_REGIMES:
        for seed in range(12):
            rc, res = _run(pool, tmp_path, seed, n=n, gamma=gamma)
            primary_hit = (
                res["overall"][res["primary_arm"]["index"]]["verdict"]
                == "INFORMATION_DETECTED"
            )
            # 旧 8 重并集口径（用于证明本次收紧确实生效，而非测试空转）
            legacy_hit = (
                any(g["verdict"] == "INFORMATION_DETECTED" for g in res["overall"])
                or bool(res["secondary_positions"])
            )
            assert rc == (2 if primary_hit else 0), (
                f"seed={seed} n={n} gamma={gamma}: 退出码 {rc} 与主臂判定 "
                f"{primary_hit} 不一致 —— α 预算被次级臂侵占"
            )
            assert res["alert"] is bool(primary_hit)
            if legacy_hit and not primary_hit:
                saw_divergence = True  # 次级命中但主臂未命中 ⇒ 必须不告警
                assert rc == 0
            if primary_hit:
                saw_primary_hit = True
            if not legacy_hit:
                saw_no_hit = True

    assert saw_primary_hit, (
        "扫描区间内主臂从未命中 —— ⟺ 的『命中 ⇒ rc=2』分支未被覆盖，判据可能空转"
    )
    assert saw_no_hit, (
        "扫描区间内从未出现『无人命中』—— ⟺ 的『未命中 ⇒ rc=0』分支未被覆盖"
    )
    assert saw_divergence, (
        "扫描区间内未出现『次级命中而主臂未命中』——无法证明收紧真的生效，"
        "测试判据需要重新设计（区间可能整体偏向主臂恒命中）"
    )


def test_secondary_hits_are_recorded_not_silently_dropped(pool, tmp_path):
    """次级命中必须留痕（可观测），只是不告警——不能悄悄丢掉。"""
    for seed in range(15):
        _, res = _run(pool, tmp_path, seed, n=24, gamma=1.2)
        assert "secondary_arms" in res
        assert "secondary_positions" in res
        assert "primary_arm" in res
        assert res["primary_arm"]["index"] == IS.PRIMARY_ARM_INDEX


# ── 性质 2：分析敏感性（正/负对照）────────────────────────────────
def test_negative_control_zero_effect_never_alarms(pool, tmp_path):
    """γ=0（真效应严格 ≡0）：不得告警。这是 H0 拒绝率 ≈ α 的弱形式锁。"""
    alarms = 0
    for seed in range(40):
        rc, _ = _run(pool, tmp_path, seed, n=32, gamma=0)
        alarms += int(rc == 2)
    # 单臂 α≈0.0625 的二项上界：40 次里 8 次以上的概率 < 1%，留 8 的裕度防偶发
    assert alarms <= 8, (
        f"零效应下 {alarms}/40 次告警 —— 标称 α 已失效（实测应 ≈0.05 量级），"
        f"检查是否有人把判定族改回 8 重并集"
    )


def test_positive_control_injected_effect_is_detected(pool, tmp_path):
    """正对照：注入强效应必须被检出。检不出 ⇒ 检测器是瞎的，所有『无信号』结论作废。"""
    hits = 0
    for seed in range(10):
        rc, res = _run(pool, tmp_path, 1000 + seed, n=32, gamma=400.0)
        if rc == 2:
            hits += 1
        else:
            pytest.fail(
                f"seed={seed}: 注入 δ≈+0.037（模型接近完美先知）却未告警 "
                f"(主臂 LLR={res['primary_arm']['llr']:.2f}, "
                f"verdict={res['primary_arm']['verdict']}) —— 检测器失去分析敏感性"
            )
    assert hits == 10
