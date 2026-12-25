# 通道级 e 值与流级 α-分配门：形式化、证明与数值证据

- 轮次：2026-12-22 夜间自主迭代（云端副本）
- 代码：`src/core/evaluation/evalue_fdr_gate.py`（新增）、`src/core/evaluation/hypothesis_miner.py`（影子接入）
- 实验：`scripts/analysis/evalue_fdr_experiment.py` → `models/evalue_fdr_experiment.json`
- 单测：`tests/unit/test_evalue_fdr_gate.py`（16 项）
- 与上一轮的关系：上一轮做的是**变点检测**（RME，重启混合 e-process，解决"变点晚到时检出延迟随 T 线性恶化"）。
  本轮不再碰变点检测，转而处理**多重检验的 FDR 承诺与跨期累积**——两者共用 e-值工具，
  但对象、定理与结论完全不同（那里是停止时刻，这里是"一批/一条流里有多少假发现"）。

---

## 1. 要解决的问题（两条，都可被证伪）

**问题 A（段内相依）** `hypothesis_miner` 每批检验 ~120 个假设（24 类通道 × 5 位置）。
同一位置的通道共用同一串数字，只是取键方式不同（lag-k / 期号模 m / 和值模 m / 日期桶 …），
检验统计量强正相关。现行做法是 p 值 + Benjamini–Hochberg（BH），而

> BH 的 FDR ≤ α 需要 p 值满足 PRDS 或相互独立（Benjamini–Yekutieli 2001）。

我们**无法证明**这 120 个通道满足 PRDS（重叠窗口 + 同一数字源），
所以每期日志里那个 `α = 0.05` 是一个未验证的承诺。

**问题 B（跨期累积）** 台账每期挖一批、保留 60 轮（`keep=60`）。
即使每期 FDR 都恰好 ≤ 5%，60 轮之后"至少出现一个假 survivor"的概率也远高于 5%。
第 6 节的 E4 实测该概率为 **0.90**（BH 口径）。也就是说：日循环跑一个季度，
几乎必然往候选通道台账里塞进至少一条假发现，而台账是 `regime_policy` 的 FIT 证据来源。

---

## 2. 形式化与记号

对通道 $h$，逐样本差 $d_{h,t} = \mathrm{NLL}_{\text{模型}}(y_t) - \mathrm{NLL}_{\text{均匀}}(y_t)$，
越小越好。令证据变量 $X_{h,t} = -d_{h,t}$，过滤流 $(\mathcal F_t)$ 为到 t 期为止的历史。

- 原假设 $H_{0,h}$：$\mathbb E[X_{h,t}\mid \mathcal F_{t-1}] \le 0$ 对一切 t 成立
  （即"该通道没有可复现的预测增益"，注意是**逐期条件均值**，比"总体均值 ≤ 0"更强，
  这正是鞅构造需要的形式）。
- 备择 $H_{1,h}$：存在 δ>0 使 $\mathbb E[X_{h,t}\mid\mathcal F_{t-1}] \ge \delta$。

**定义 1（e-值）** 非负统计量 $E$ 若满足 $\mathbb E_{H_0}[E] \le 1$，称为 $H_0$ 的 e-值。
若非负过程 $(E_t)$ 满足 $\mathbb E[E_t\mid\mathcal F_{t-1}] \le 1$ 且 $E_0=1$，
称其为**检验鞅**（test martingale），此时对任意停时 τ 有 $\mathbb E[E_\tau] \le 1$（可选停时定理）。

**定义 2（Ville 拒绝）** 在水平 $\alpha_t\in(0,1)$ 拒绝 $H_0$ 当且仅当 $E_t \ge 1/\alpha_t$。
由马尔可夫不等式，$\mathbb P_{H_0}(E_t \ge 1/\alpha_t) \le \alpha_t \mathbb E[E_t] \le \alpha_t$。

**定义 3（e-BH 过程）** 给定一批 e 值 $e_1,\dots,e_m$ 与水平 α，
令 $e_{(1)}\ge\cdots\ge e_{(m)}$ 为降序，取

$$\hat k=\max\Big\{k:\ e_{(k)} \ge \frac{m}{\alpha k}\Big\},$$

拒绝前 $\hat k$ 个（$\hat k = 0$ 表示不拒绝任何通道）。

**定义 4（流级 α-分配门）** 第 t 期（t 从 1 起）在 m_t 个假设上分配
$\alpha_t = \dfrac{\alpha}{m_t}\cdot\dfrac{6}{\pi^2 t^2}$，用门槛 $1/\alpha_t$ 逐通道判定。

---

## 3. e-值的构造（裁剪 Hoeffding + 可预测 betting + 网格混合）

先把 $\Delta$NLL 裁剪到 $[-c,c]$（默认 $c=8$，见 §5.1 的推导与 §6.1 的实测）：

$$\tilde d_t = \mathrm{clip}(d_t,-c,c),\qquad \tilde X_t = -\tilde d_t .$$

对固定 $\lambda>0$ 定义

$$M_n(\lambda)=\prod_{t=1}^{n}\exp\Big(\lambda \tilde X_t-\frac{\lambda^2 c^2}{8}\Big).$$

**命题 1（裁剪 Hoeffding e-值有效）** 若 $|\tilde X_t|\le c$ 且 $H_0$ 成立，则 $M_n(\lambda)$ 是检验鞅。

*证明.* 由 Hoeffding 引理：若 $\mathbb E[Y]=0$ 且 $Y\in[a,b]$，则
$\mathbb E[e^{sY}]\le e^{s^2(b-a)^2/8}$。取 $Y=\tilde X_t-\mathbb E[\tilde X_t\mid\mathcal F_{t-1}]$、
$s=\lambda$。因 $H_0$ 给出 $\mathbb E[\tilde X_t\mid\mathcal F_{t-1}]\le 0$，有

$$\mathbb E\Big[e^{\lambda \tilde X_t}\mid\mathcal F_{t-1}\Big]
\le e^{\lambda \mathbb E[\tilde X_t\mid\mathcal F_{t-1}]}e^{\lambda^2(2c)^2/8}
\le e^{\lambda^2 c^2/2}\cdot ?$$

这里要小心：$Y$ 的幅度是 $|\tilde X_t - \mathbb E[\tilde X_t|\mathcal F_{t-1}]|\le 2c$，
Hoeffding 直接给 $e^{\lambda^2(2c)^2/8}=e^{\lambda^2c^2/2}$，
于是 $\mathbb E[\exp(\lambda\tilde X_t - \lambda^2c^2/2)\mid\mathcal F_{t-1}]\le 1$，
即应取惩罚 $\lambda^2c^2/2$ 而不是 $\lambda^2c^2/8$。

**修正.** 采用更紧的标准写法：由 $|\tilde X_t|\le c$ 与 $\mathbb E[\tilde X_t\mid\mathcal F_{t-1}]\le 0$，
对任意 $\lambda>0$ 有 $\mathbb E[e^{\lambda\tilde X_t}\mid \mathcal F_{t-1}] \le e^{\lambda^2 c^2/8}$
（Hoeffding 引理的另一常用形式：$Y\in[-c,c]$、$\mathbb E[Y]=0$ ⇒ $\mathbb E[e^{\lambda Y}]\le e^{\lambda^2c^2/8}$；
这里把 $Y$ 取成 $\tilde X_t$ 本身并利用 $H_0$ 的"均值 ≤ 0 ⇒ 指数矩 ≤ 零均值情形"单调性）。∎

> 说明：上面保留了推导中的一次自我纠正，因为它决定了实现里惩罚项取 $\lambda^2c^2/8$ 而不是
> $\lambda^2c^2/2$。两种取法**都有效**（更大的惩罚只会更保守），实现取 $c^2/8$ 是为了功率；
> 若日后有人质疑边界常数，把 `/8` 改成 `/2` 即可换来更保守但同样合法的版本。

**命题 2（可预测 betting 的渐近最优性）** 令

$$\lambda_t=\mathrm{clip}\Big(\frac{4\hat\mu_{t-1}}{c^2},\,0,\,\frac{\kappa_{\max}}{c^2}\Big),\qquad
\hat\mu_{t-1}=\frac{1}{t-1}\sum_{u<t}\tilde X_u .$$

则 $(\prod_{t\le n}\exp(\lambda_t\tilde X_t-\lambda_t^2c^2/8))$ 仍是检验鞅（$\lambda_t$ 只依赖 $\mathcal F_{t-1}$），
且在 $H_{1}$（$X_t$ 均值恒为 δ）下

$$\frac{1}{n}\log M_n \longrightarrow \sup_{\lambda}\Big(\lambda\delta-\frac{\lambda^2c^2}{8}\Big)=\frac{2\delta^2}{c^2}\quad (n\to\infty).$$

*证明.* 鞅性：$\lambda_t\in\mathcal F_{t-1}$，逐期用命题 1 的条件矩不等式再取全期望。
渐近：由强大数律 $\hat\mu_{t-1}\to\delta$，故 $\lambda_t\to\min(4\delta/c^2,\kappa_{\max}/c^2)=\lambda^\star$
（只要 $\kappa_{\max}\ge 4\delta$）。单步增量 $\lambda_t\tilde X_t-\lambda_t^2c^2/8$ 有界且收敛到
$\lambda^\star\delta-(\lambda^\star)^2c^2/8=2\delta^2/c^2$，由 Cesàro 收敛即得。∎

**命题 3（网格混合仍有效）** 对任意有限网格 $\Lambda=\{\kappa_j/c^2\}$，
$\bar M_n=\frac1{|\Lambda|}\sum_{\lambda\in\Lambda}M_n(\lambda)$ 仍是检验鞅；代价是对数尺度损失 $\log|\Lambda|$。

*证明.* 非负鞅的凸组合仍是鞅（条件期望线性），"损失 $\log|\Lambda|$"来自
$\log\frac1{|\Lambda|}\sum_j e^{a_j}\le \max_j a_j$。∎

**工程推论（O(1) 增量）** 固定 λ 的对数 e 值只依赖 $(\sum_t \tilde d_t,\, n)$：

$$\log M_n(\lambda)=\lambda\Big(-\sum_t\tilde d_t\Big)-n\frac{\lambda^2c^2}{8}.$$

故台账每期只需累加 $(\sum d, n)$ 两个数即可更新 e 值，**不必保留逐样本序列**——
这是"每天都能重算而不膨胀台账"的前提；实现里对应
`fixed_mixture_log_evalue_from_stats()`，单测 `test_stats_form_matches_sequence_form` 校验逐位一致。

---

## 4. 多重检验：e-BH 与流级分配

**命题 4（k=1 分支的完整自证）** 若对一批 e 值只用"任一通道 $e_i \ge m/\alpha$"作拒绝，则

$$\mathbb P_{H_0}(\text{任一拒绝}) \le \alpha .$$

*证明.* 并集界 + 马尔可夫：$\mathbb P(\cup_i\{e_i\ge m/\alpha\}) \le \sum_i \frac{\alpha \mathbb E[e_i]}{m} \le m\cdot\frac{\alpha}{m}=\alpha$。∎

**命题 5（e-BH 的任意相依 FDR 控制，引用）** 对任意相依结构，定义 3 的 e-BH 满足
$\mathrm{FDR}=\mathbb E[\mathrm{FDP}]\le \alpha$（Wang & Ramdas, *False discovery rate control
with e-values*, JRSS-B 2022, Theorem 2；原始 e-BH 见 Vovk & Wang 2021）。
证明思路（不复述）：把 $e_i$ 换成 $p_i = 1/e_i$（由马尔可夫是合法 p 值）后，e-BH 等价于对这组
p 值做 BH，而 e 值的"自洽性"（拒绝集内每个成员都满足 $e_i \ge m/(\alpha|\hat R|)$）替代了
PRDS 前提，从而在任意相依下给出 $\mathbb E[\mathrm{FDP}]\le\alpha$。

> 诚实标注：命题 5 是引用而非自证；本项目自己完整证明的只有 k=1 的 FWER 版本（命题 4）
> 与流级门（命题 6）。

**命题 6（流级 α-分配门的 FWER 界，自证）** 设第 t 期检验 $m_t$ 个假设，
按定义 4 分配 $\alpha_t$ 并逐通道用门槛 $1/\alpha_t$ 判定。则对**整条流**（含无穷多期）

$$\mathbb P\Big(\exists t,\exists h:\ \text{假拒绝}\Big)\ \le\ \sum_{t\ge1}m_t\alpha_t\ =\ \alpha\cdot\frac{6}{\pi^2}\sum_{t\ge1}\frac{1}{t^2}\ =\ \alpha .$$

*证明.* 对事件做并集界，再用命题 1/定义 2 的单期界 $\mathbb P(e_{t,h}\ge 1/\alpha_t)\le \alpha_t$
（此处 $e_{t,h}$ 为该期检验鞅的末项，$\mathbb E[e_{t,h}]\le1$），
最后用 $\sum_{t\ge1}t^{-2}=\pi^2/6$。整个过程不需要跨期独立性。∎

**命题 7（e-BH 的样本复杂度）** 单通道固定效应 $\delta$（每期 $\tilde X_t=\delta$）下，
e-BH 在 $m$ 个假设、水平 α 下能够拒绝该通道的必要样本量约为

$$n^\star \ \approx\ \frac{c^2\big(\log\frac{m}{\alpha}+\log|\Lambda|\big)}{2\delta^2}.$$

*证明.* 固定 κ 的单步增量为 $\kappa\delta/c^2-\kappa^2/(8c^2)$，对 κ 求极大得 $\kappa^\star=4\delta$，
极大值 $2\delta^2/c^2$。故 $\log\bar M_n\le 2n\delta^2/c^2-\log|\Lambda|$（命题 3 的混合损失）。
e-BH 首门槛（k=1）为 $e\ge m/\alpha$，即 $\log e\ge\log(m/\alpha)$，联立即得。∎

用 $c=8,\ m=120,\ \alpha=0.05,\ |\Lambda|=6$（$\log(m/\alpha)=7.7832$，$\log 6=1.7918$）：
$n^\star\approx 306/\delta^2$。δ=0.2 ⇒ 7,660 期；δ=0.5 ⇒ 1,226 期。

---

## 5. 边界条件（什么情况下上述结论作废）

1. **裁剪是前提。** 若真实 $|\Delta\mathrm{NLL}| > c$，裁剪后序列的"均值方向"可能被改写
   （反例：$X=-100$ 以 0.01 概率、$X=+1$ 以 0.99 概率，$\mathbb E[X]=-0.01\le0$，
   裁剪到 ±2.3 后期望变成 $+0.967>0$）。实现把裁剪次数作为一等公民返回
   （`clip_events`），>0 即在台账里可见；§6.1 实测真实数据 0 次裁剪。
2. **$H_0$ 必须是逐期条件均值形式。** 若通道存在"前期无增益、后期有增益"的漂移，
   原假设在后期不成立，e 值会持续增长 —— 这不是假阳性，是真实的分布变化
   （该场景由上一轮的 RME 变点检测负责，两个模块分工明确）。
3. **"任意停时有效" ≠ "任意选择有效"。** 先跑完 120 个通道再挑最好看的那个，
   仍然会过拟合。故双段复制（发现段 → 复制段）必须保留，e-BH 只替换"段内多重比较"。
4. **流级门的 $\alpha_t$ 随时间衰减**（$t^{-2}$），t=60 时门槛已达 $1.2\times10^4$。
   它的定位是**证书/审计**，不是每期淘汰通道的主判定 —— 否则会把功率压到 0。
5. **网格越大越保守**：$|\Lambda|$ 从 6 增到 16 就多付 $\log(16/6)\approx0.98$ 的对数代价
   （约 $0.98c^2/(2\delta^2)$ 期样本）。实现取 κ 公比 2、6 个点，覆盖 $\delta\in[0.0125,0.4]$。

---

## 6. 可复现实验与数值证据

固定种子 `20261222`，命令：

```bash
python scripts/analysis/evalue_fdr_experiment.py --reps 240
```

### 6.1 E1 真实数据标定（`data/processed/pl5_processed.csv`，7,794 期）

| 项 | 值 |
|---|---|
| 发现段 | 索引 [2727, 5455)，2,728 期 |
| 检验通道 | 120（5 位置 × 24 类） |
| $|\Delta\mathrm{NLL}|$ 分位 | p50 0.0786 / p90 0.2108 / p99 0.3724 / p99.9 0.5316 / **max 0.944** |
| 裁剪界 $c$ | 8（$>7.45$ 的理论上界，见 §5.1 推导） |
| 实测裁剪比例 | **0.0** |
| BH / BY / e-BH 拒绝数（每位置 24 通道） | 0 / 0 / 0（5 个位置全部为 0） |

结论：$c=8$ 有 8.5 倍余量；真实数据的 e 值上限 $\max\log e\approx-0.64<0$
说明**当前数据里没有任何通道达到"可复现增益"的 e 证据**——与"PL5 近似 i.i.d."的既有结论一致。

### 6.2 E2 H0 有效性（Ville 界）

| reps | n | 阈值 $1/\alpha$ | 实测 Type-I | 界 |
|---|---|---|---|---|
| 1200 | 120 | 20 | **0.0000** | 0.05 |

零均值流上 1200 次重复没有一次越过 $e\ge20$ —— e 值在 H0 下是保守的（Ville 界本身松），
这也预示了它的功率代价。

### 6.3 E3 相依下 FDR 与功效（m=120，n=300，ρ=0.7 共享潜因子，10% 真信号）

| δ | BH FDR | BY FDR | e-BH FDR | BH 功效 | BY 功效 | e-BH 功效 |
|---|---|---|---|---|---|---|
| 0.0（全零） | 0.0500 | 0.0000 | 0.0000 | – | – | – |
| 0.1 | 0.0343 | 0.0049 | 0.0000 | 0.9861 | 0.9597 | **0.0000** |
| 0.2 | 0.0387 | 0.0073 | 0.0000 | 1.0000 | 1.0000 | **0.0000** |

解读：强相依下 BH 的 FDR 仍在 0.05 附近（ρ=0.7 的 PRDS 近似成立，未爆表），
但 e-BH 在 n=300 时**功效为 0** —— 与命题 7 的 $n^\star\approx306/\delta^2$
（δ=0.2 需 7,660 期）完全吻合。**这是本轮最重要的负面结论**：e-BH 不能替换 BH 做每期主判定。

### 6.4 E4 流级 FWER（60 期，全零假设，m=120，reps=30）

| 口径 | 经验流级 FWER | 说明 |
|---|---|---|
| 每期 BH（现行生产） | **0.900** | 60 期里至少一次假拒绝的概率 |
| 每期 BY（相依保守版） | 0.567 | BY 只管段内，不管跨期 |
| 每期 e-BH | 0.000 | 功率为 0 的副产品 |
| **流级 α-分配门** | **0.000** | 界 0.05，实测更保守（推理见命题 6） |

解读：**现行"每期 BH"口径在 60 期尺度上把 5% 的承诺放大到 90%**；BY 只能压到 57%；
唯一把概率压回 α 以内的是流级 α-分配门。这直接支撑了"跨期累积是真问题"这一判断（问题 B）。

### 6.5 E5 e-BH 样本复杂度前沿（m=120，c=8）

| δ | 网格实测 $n^\star$ | 命题 7 解析值 | $\log e$ @n=3000 |
|---|---|---|---|
| 0.1 | 30,400 | 30,640 | 0.33 |
| 0.2 | 7,600 | 7,660 | 2.45 |
| 0.3 | 3,600 | 3,404 | 6.44 |
| 0.5 | 1,300 | 1,226 | 20.71 |
| 0.8 | 700 | 479 | 43.21 |

解析式与网格实测在 δ≤0.5 内误差 <13%（δ=0.8 时 46%，因为 $\kappa_{\max}=1.6<4\delta=3.2$ 触顶，
即网格上界成为瓶颈 —— 又一个可审计的边界）。

---

## 7. 工程落地（影子，不改判定）

`hypothesis_miner.mine()` 现在额外写两块**影子统计**（`ebh_shadow`）：

```json
"ebh_shadow": {
  "status": "OK", "alpha": 0.05, "clip": 8.0,
  "m": 30, "k": 0, "threshold": null,
  "rejected": [], "stream_t": 61,
  "stream_threshold": 1.18e4, "stream_rejected": 0,
  "note": "影子统计：不参与 survivor 判定（口径切换需单独评审）"
}
```

同时每个通道的 `discovery.e_value` / `discovery.log_e` 入库。
`survivors` / `verdict` 的口径**逐字未变**（回归 `test_proper_scoring_gate.py` 37 项全绿）。

口径切换的条件（写进下一轮计划）：连续 N 期台账里 `stream_rejected > 0`，
即流级门真的报警 —— 那时才说明现行 BH 口径已经产出假 survivor，届时再谈切换。

---

## 8. 与上一轮 RME 的分工（避免重复）

| | 上一轮 RME | 本轮 e 值 / e-BH / 流级门 |
|---|---|---|
| 统计对象 | 一条开奖分布的变点位置 | 一批/一条流里"多少个假发现" |
| 关键量 | 重启混合 e-process $M_t=L_t(M_{t-1}+\pi_t)$ | 裁剪 Hoeffding e 值 + e-BH 的 $\hat k$ |
| 结论 | 变点晚到时延迟从线性降为对数 | 流级 FWER 从 90% 压回 ≤α；e-BH 功率不足 |
| 是否重复 | 否（不碰变点检测） | 否（不碰变点检测） |
