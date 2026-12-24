# PL5 预测技能可识别性报告

> 生成时间：2026-12-24T23:32:52　样本量 n = **7794** 期（α=0.05，power=0.80）
> 结论口径：低于 MDE 的命中率差异**不可识别**，不得作为『策略有效』的证据。

## 1. 当前分辨率（MDE）

| 口径 | 基线 p0 | 精确 MDE | 相对基线 | δ=1pp 所需期数 | δ=2pp | δ=5pp |
|---|---|---|---|---|---|---|
| Top-1 命中 | 0.1 | 0.86 pp | 8.6% | 5728 | 1471 | 253 |
| Top-3 命中 | 0.3 | 1.31 pp | 4.4% | 13065 | 3286 | 534 |
| 逐位置命中（top-8 覆盖） | 0.8 | 1.12 pp | 1.4% | 9764 | 2408 | 368 |

## 2. 多重检验税

- 同批比较 **30** 个假设（5 位置 × 6 模型）：样本量需求 × **2.31**
- 只比 5 个位置：× **1.62**

## 3. 序贯检验（SPRT）的样本节省

- 检验 Top-1 提升 1.0pp（p0=0.1）：固定 n 需 **5728** 期，
  序贯 ASN(H1) ≈ **3531** 期，节省 **38%**
- 边界：log_A=2.773（接受 H1）/ log_B=-1.558（接受 H0）

## 4. 样本外基准的三态判定

| 模型 | 指标 | n | 观测命中 | 基线 | MDE | p 值 | 判定 |
|---|---|---|---|---|---|---|---|
| learned_fusion | top1 | 320 | 9.38% | 10% | 4.64 pp | 0.6722 | **UNDERPOWERED** |
| learned_fusion | top3 | 320 | 31.56% | 30% | 6.80 pp | 0.2896 | **UNDERPOWERED** |
| uniform_models | top1 | 320 | 10.62% | 10% | 4.64 pp | 0.3812 | **UNDERPOWERED** |
| uniform_models | top3 | 320 | 30.31% | 30% | 6.80 pp | 0.4725 | **UNDERPOWERED** |
| production_weights | top1 | 320 | 10.31% | 10% | 4.64 pp | 0.4531 | **UNDERPOWERED** |
| production_weights | top3 | 320 | 29.69% | 30% | 6.80 pp | 0.5695 | **UNDERPOWERED** |
| uniform | top1 | 320 | 10.94% | 10% | 4.64 pp | 0.3138 | **UNDERPOWERED** |
| uniform | top3 | 320 | 31.87% | 30% | 6.80 pp | 0.2497 | **UNDERPOWERED** |

## 5. 口径边界

- MDE = 最小可检出效应（绝对命中率差）；低于它的差异不可识别，不得当作证据。
- 判定口径一律用精确二项（mde_exact / classify_claim）；正态近似只做设计估算。
- Stein 下界给出任何检验都绕不过的样本量量级，用于否决『再多跑几期就能证明』的乐观预期。

## 6. 复现

```bash
python -m pytest tests/unit/test_skill_identifiability.py -q   # 数学验证（含 SPRT 蒙特卡洛）
python scripts/analysis/skill_benchmark.py                     # 样本外基准
python scripts/analysis/skill_identifiability.py               # 本报告
```
