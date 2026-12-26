# PL5 激进探索轮 · 2026-12-25 夜

> 分支：`research/pl5-radical-20261225`（从 `main` @ `7a78f72` 拉出，不合并、不改 `main`、不推 `main`）
> 对象：GitHub `Luohan-ping88/luohan-code` 云端副本；只读仓库数据，不启动日循环，不接触凭据。
> 性质：**激进探索**，允许失败与负结果；门控只用于判断能否晋升主链，本轮不申请晋升。

---

## 30 秒结论

| # | 方向 | 结论 | 证据 |
|---|---|---|---|
| W1 | 数学理论 / 范式挑战：算法可压缩性 + 非概率判据 | 5 位置的 KT 边际 e 值 `max E_t ≤ 2.50`（门槛 20）；LZ76 与 GF(2)/GF(5) 线性复杂度均落在 iid 零分布内 ⇒ **未检出可压缩结构** | `results/w1_compressibility.json` |
| W1 | 验证逻辑：多重查看到底多危险 | 38 次查看下，固定样本卡方"至少一次拒绝"误报 **0.860**；e 过程 5 位置族级校准 **0.033** | 同上 `multiple_look` |
| W2 | 高风险：确定性微观状态模型 | LCG / Z10 仿射 / 20 位 GF(2) 仿射三类全部在 ≤5 期转移内被否证；**阳性对照全部通过**（检测器有功效，不是永远失败） | `results/w2_microstate.json` |
| W3 | 场景应用：覆盖设计 | 证明并实测 `C(S)=(1/10)Σd_j ≤ min(k,10)/2`；对角 8 注实测 3.984 vs 理论 4.000（CI 覆盖）；EV 恒为 −1 元/注 | `results/w3_coverage_design.json` |
| W4 | 训练策略：在线多任务 vs 马尔可夫收缩 | 两模型均 `FAIL_HARM`（+0.058 / +0.246 nats/期）；随机打乱期序后同样差 ⇒ **无可利用时间结构** | `results/w4_online_training.json` |

**一句话**：本轮没有找到信号；但把"没有信号"从一句口号变成了四组可复现的否证实验，并补上了
任意时有效验证、算法随机性判据、确定性模型否证、覆盖精确解四块拼图。

---

## 交付物

| 文件 | 内容 |
|---|---|
| [PROPOSITION.md](PROPOSITION.md) | 5 条可复核命题与证明：KT e 值、赌注 e 过程、覆盖设计最优、确定性否证逻辑、多重查看对比；每条含假设、证明、失效边界、与前序工作的关系 |
| [EXPERIMENT_LOG.md](EXPERIMENT_LOG.md) | 探索日志：四个工作流的做法/结果/失败/负结果；7 条被否决方向及原因 |
| [ROADMAP.md](ROADMAP.md) | 跨轮次《激进探索路线图》：8 项已完成、5 项进行中、6 项已否决；每条带下一步可证伪实验 |
| `code/common.py` | 数据读取、KT e 值闭式、赌注 e 过程、LZ76、Berlekamp–Massey、MC 零分布、Wilson CI |
| `code/w1_compressibility.py` | W1 实验（KT / 赌注 / LZ76 / BM / 多重查看） |
| `code/w2_microstate.py` | W2 实验（LCG gcd 复原、GF(2)/GF(5) 仿射求解、碰撞检验、阳性对照） |
| `code/w3_coverage_design.py` | W3 实验（精确覆盖、真实数据、随机搜索上界、与仓库 optimizer 交叉验证） |
| `code/w4_online_training.py` | W4 实验（walk-forward 马尔可夫 KT / 多项逻辑回归 / 打乱对照） |
| `code/run_all.sh` | 一键复现四个实验 |
| `results/*.json` / `results/*.csv` | 全部指标、置信区间、MC 分位、判定 |

---

## 复现

```bash
cd <repo>
bash deliverables/radical_20261225/code/run_all.sh
# 或逐个：
/home/trae/venv-pl5/bin/python deliverables/radical_20261225/code/w1_compressibility.py
/home/trae/venv-pl5/bin/python deliverables/radical_20261225/code/w2_microstate.py
/home/trae/venv-pl5/bin/python deliverables/radical_20261225/code/w3_coverage_design.py
/home/trae/venv-pl5/bin/python deliverables/radical_20261225/code/w4_online_training.py
```

- 环境：Python 3.10–3.13（本轮实测 3.13.5），numpy / scipy / scikit-learn；**不依赖 pandas**。
- 数据：`data/processed/pl5_processed.csv`（7794 期，2004-11-14 … 2026-11-29），只读。
- 固定种子 `20261225`；W2 阳性对照种子 7；W4 的 sklearn `random_state=20261225`。
- 单核实测：W1 ≈ 70s，W2 ≈ 2s，W3 ≈ 6s，W4 ≈ 90s。

---

## 边界声明（必须与结论一起读）

1. **没有找到信号，也不宣称找到**。W1 的 KT/赌注 e 值、LZ76、BM 全部未越过任意时有效门槛；
   W4 的两个模型都显著差于均匀（`FAIL_HARM`），不是"欠功效"。
2. **否证只覆盖三类确定性模型**（LCG、Z10 仿射、20 位 GF(2) 仿射）。物理摇奖机、混沌系统、
   带外部熵的生成器不在其中；"拒绝三类"不等于"证明随机"。
3. **LZ76/BM 只在前缀上算**（2000 / 1200 期），原因是教科书实现 O(n²)；全史结论待后缀自动机
   与位并行 BM 补齐，已写入路线图 B1。
4. **覆盖优化不是盈利策略**：命题 3 推论给出 EV = −1 元/注，与票集无关；它只改变 ≥m 位命中的
   概率结构，可用于过程监测/覆盖运营，不得用于宣称回本。
5. **多重查看实验是 Monte Carlo 证据**（B=300），不是解析定理；族级 0.033 与 Ville 并集界一致。
6. 本轮不申请进入主链/生产；门控 v2 的 PASS/FAIL/INCONCLUSIVE 判定只用于记录结论性质。

---

## 与前序轮次的关系

- 2026-12-20：已提出预测得分鞅 `∏10q_t(X_t)` 与 Ville 界、过程监测 e-process/CUSUM；
  本轮**沿用并补充**了族级校准与固定样本对照，不重复宣称首次提出。
- 2026-12-24：SIB 已给出 MDE/功效/多重检验税；本轮把"欠功效"与"训练策略失败"分开：
  W4 的判定是 `FAIL_HARM`（方向明确、e(harm) 极大），不是 `UNDERPOWERED`。
- 2026-12-25：门控 v2 已给出五类主张的分级判据；本轮 W1–W4 的结论按其语义标注
  （W4 为 `FAIL`，W1/W2 为"未检出"即 `INCONCLUSIVE`/探索轨可合并，W3 为 `PASS`（DECISION 类））。
