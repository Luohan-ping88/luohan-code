# PL5 贝叶斯收缩与共享预算联合解码：理论陈述与推导

> 轮次：2026-12-15（架构师 / 创新阶段）
> 代码：`src/research/pl5_bayes_decoder.py`（纯数学内核，无 IO、无日志、无隐式随机）
> 实验：`scripts/research/run_bayes_decoder_experiment.py` → `results.json`
> 单测：`tests/unit/test_bayes_decoder.py`（20 用例，1.9s）

本文只写**可被代码与数据核对的数学**。凡是实测结论，都标注它在 `results.json` 里的键，
便于逐条复算；凡是命题，都给证明或给"为什么这是定义域的性质"。

---

## 0. 记号与问题设定

开奖序列 $y_t=(y_{t,1},\dots,y_{t,5})\in\{0,\dots,9\}^5$，位置 $i\in\{1..5\}$ 对应
`wan/qian/bai/shi/ge`。训练窗计数

$$n_i(d)=\#\{t:\ y_{t,i}=d\},\qquad N_i=\sum_{d=0}^{9} n_i(d),\qquad \hat f_i(d)=n_i(d)/N_i .$$

**决策变量**是票集 $S=S_1\times\cdots\times S_5$，$S_i\subseteq\{0..9\}$，$k_i=|S_i|$，
总预算 $K=\sum_i k_i$（生产口径：$k_i\equiv 8$，$K=40$）。三个目标函数：

| 目标 | 表达式 | 用途 |
|---|---|---|
| 期望命中位数 | $\mathbb{E}[H]=\sum_i a_i,\quad a_i=\sum_{d\in S_i}p_i(d)$ | 与"每期平均中几个位置"直接对应 |
| 整注至少中 $m$ 位 | $J_m(S)=\Pr\{H\ge m\}$，$H=\sum_i \mathbf 1\{y_i\in S_i\}$ | 客户口径的"整注命中率" |
| 全中 | $J_5(S)=\prod_i a_i$ | 全中概率，$m=5$ 的特例 |

$J_m$ **只通过** $a=(a_1,\dots,a_5)$ 依赖 $S$：位置独立时 $H$ 是独立伯努利和
（Poisson–二项分布），故 $J_m(S)=\Pr\{\mathrm{PB}(a)\ge m\}$。这一点是第 2 节全部结论的支点。

---

## 1. M1：分层 Dirichlet–多项经验贝叶斯（HD-EB）

### 1.1 模型

$$
p_i \sim \mathrm{Dir}(\kappa m),\qquad n_i \mid p_i \sim \mathrm{Mult}(N_i,p_i),
$$

$m$ 是**跨位置共享**的数字边际（层级共享均值），$\kappa>0$ 是集中度。
位置先验共享同一个 $m$，差异只体现在各自计数上——这是"层级"的含义：
不是 5 个互不相关的先验，而是 5 个同族先验。

### 1.2 边际似然（$\kappa$ 的估计不碰测试期）

对 $p_i$ 积分掉 Dirichlet 先验：

$$
p(n_i\mid \kappa,m)
=\int \mathrm{Mult}(n_i;p_i)\,\mathrm{Dir}(p_i;\kappa m)\,\mathrm dp_i
=\underbrace{\frac{N_i!}{\prod_d n_i(d)!}}_{\text{与 }\kappa\text{ 无关}}
\cdot\frac{\Gamma(\kappa)}{\Gamma(\kappa+N_i)}\prod_{d}\frac{\Gamma(\kappa m_d+n_i(d))}{\Gamma(\kappa m_d)} .
$$

去掉与 $\kappa$ 无关的多项系数，得到 `dm_loglik` 的实现式

$$
\ell(\kappa)=\sum_i\Big[\log\Gamma(\kappa)-\log\Gamma(\kappa+N_i)+\sum_d\big(\log\Gamma(\kappa m_d+n_{i,d})-\log\Gamma(\kappa m_d)\big)\Big].
$$

`fit_kappa` 在对数网格（默认 $10^{-3}\sim10^{5}$，161 点）上取极大，再用三点抛物线细化。

> **为什么不用交叉验证挑 $\kappa$**：$\kappa$ 是先验超参，$\ell(\kappa)$ 只用**训练窗计数**，
> 因此在 walk-forward 里天然不含当期信息；若改用"在预测目标（log-loss）上搜 $\kappa$"，
> 训练期与测试期的边界就会被搜索过程反复穿过，等于用测试集调参。

### 1.3 后验均值

$$
\hat p_i(d)=\frac{n_i(d)+\kappa m_d}{N_i+\kappa}
=w_i\,\hat f_i(d)+(1-w_i)\,m_d,\qquad w_i=\frac{N_i}{N_i+\kappa}.
$$

**命题 1（凸组合与两个极限）**：$\hat p_i$ 恒为"位置自身频率"与"共享边际"的凸组合；
$\kappa\to0$ 时 $\hat p_i\to \hat f_i$（逐位置 MLE）；$\kappa\to\infty$ 时 $\hat p_i\to m$
（所有位置退化为同一分布）。逐格落在 $[\min(\hat f_i,m_d),\max(\hat f_i,m_d)]$。
*证明*：$w_i\in(0,1)$ 显然；两极限直接取极限即可。数值核对：`test_posterior_is_convex_combination_and_limits`。

> 注意 0.5 的 Laplace 平滑是**基线口径**（`laplace_probs`），不是本估计器的 $\kappa\to0$ 极限；
> 二者在零计数格上差 $0.5/(N_i+5)$，单测刻意区分了这一点。

### 1.4 为什么 $\kappa$ 会被推到上界（这不是估计失败）

单格 $d$ 的均方误差（$n\sim\mathrm{Bin}(N,p)$，$\mathbb{E}n=Np$，$\mathrm{Var}\,n=Np(1-p)$）：

$$
\mathbb{E}\big[(\hat p-p)^2\big]
=\frac{Np(1-p)+\kappa^2(m_d-p)^2}{(N+\kappa)^2}.
$$

若真值就是 $p=m_d$（即**位置之间没有差异**），则

$$
\mathbb{E}\big[(\hat p-m_d)^2\big]=\frac{N\,m_d(1-m_d)}{(N+\kappa)^2},
$$

对 $\kappa$ **单调递减**。也就是说：一旦数据与"各位置同分布"相容，最优收缩就是**无限收缩**，
边际似然把 $\hat\kappa$ 推到网格上界是**正确结论**而非数值故障。
实测（`walkforward.kappa_trace`）：12 次重拟合的 $\hat\kappa$ 全部 $=10^{5}$（上界）；
仅 `last_1000` 窗口为 $8.4\times10^{3}$（内点，说明细化逻辑正常）。

---

## 2. M2：共享预算下的联合解码

### 2.1 命题 2（可分离目标 → 逐位置 Top-k）

若每个位置的基数 $k_i$ **事先固定**，则
$\max\sum_i\sum_{d\in S_i}p_i(d)$ 的解是逐位置取 Top-$k_i$。
*证明*（交换论证）：若某位置选入 $a$ 却漏掉 $b$ 且 $p_i(b)>p_i(a)$，交换后目标严格增大，
且基数不变，矛盾。

### 2.2 定理 1（只固定总预算 → 全局阈值最优）

设 $K$ 固定、$k_i$ 自由。可行集恰为全体 $\binom{50}{K}$ 个 $K$ 元 (位置,数字) 子集
（每位置最多贡献 10 个），故解是**全体 50 个概率中最大的 $K$ 个**；
等价于存在公共阈值 $\tau$ 使 $k_i=\#\{d:p_i(d)\ge\tau\}$。
*证明*：同一个交换论证，只是交换范围扩大到跨位置；每个 $K$ 元子集都可行，故最优即 Top-$K$。

**推论 1（对生产口径的直接影响）**：生产的"每位置固定 Top-8"是**基数约束**解，
它在"总预算 $K=40$、$k_i$ 自由"的问题里**不是最优**，差额

$$
\Delta=\sum_i a_i(k_i^{\tau})-\sum_i a_i(8)\ \ge 0 .
$$

数值反例（`theory_checks.counterexamples.equal_vs_threshold`）：
$\Delta=0.01033$ 个位置（相对期望命中数 4.5979 → 4.6082，约 $+0.26\%$），
阈值分配为 $(9,7,8,8,8)$。

**推论 2（为什么 PL5 上实测差异≈0）**：$\Delta$ 的大小由**位置间分布的差异**决定。
真实数据上 $\hat\kappa$ 触上界 ⇒ 各位置分布几乎相同 ⇒ 每位置的边际增益曲线几乎重合
⇒ 阈值分配退化为 $(\approx8,\dots,\approx8)$。实测（`walkforward.decoders.threshold40`
vs `top8_equal`）：预测期望命中数 $4.029823$ vs $4.029809$，差 $1.4\times10^{-5}$。
**结论：定理 1 是对的，但在本数据上可榨取的量不存在**——这正是 M4 门控要说的事。

### 2.3 定理 2（$J_m$ 不可分：闭式判据与"方向反转"）

**引理（多线性）**：$J_m(a)$ 对每个 $a_i$ 是 1 次多项式（把 $H\ge m$ 按命中集合展开，
每项为 $\prod_{i\in T}a_i\prod_{j\notin T}(1-a_j)$），故

$$
J_m(a+\delta e_i)-J_m(a)=\delta\cdot\frac{\partial J_m}{\partial a_i}
\quad\textbf{(精确等式，无高阶项)} .
$$

**三分位、$m=2$**：$J_2=a_1a_2+a_1a_3+a_2a_3-2a_1a_2a_3$，于是

$$
\frac{\partial J_2}{\partial a_1}=a_2+a_3-2a_2a_3 .
$$

若只能在基数 $(1,1,1)$ 上多给**一个**数字（预算 4），把该数字给位置 $i$ 的收益为
$\Delta_i=\delta_i\,(a_j+a_k-2a_ja_k)$，$\delta_i$ 为第 2 大数字概率。
**判据**：$i^\*=\arg\max_i \Delta_i$。数值校验 400/400 一致
（`theory_checks.theorem2_allocation_rule.agreement = 1.0`）。

**推论 3（符号规则）**：当 $\delta$ 近似相等时，

$$
\Delta_i-\Delta_j\ \propto\ (a_j-a_i)(1-2a_k),
$$

即：若其余位置的覆盖率都 $<\tfrac12$，多出的数字应给**已更强**的位置（强者更强）；
若都 $>\tfrac12$，则应给**更弱**的位置。这解释了为什么"每位置等 k"在两个目标下会同时失败。

### 2.4 定理 3（$m=5$ 的目标与 $m=1$ 方向相反）

$J_5=\prod_i a_i$，故 $\Delta_i=\delta_i\prod_{j\ne i}a_j=J_5\cdot\dfrac{\delta_i}{a_i}$：
**按相对边际增益 $\delta_i/a_i$ 分配**（相对——不是绝对）。
而期望命中数的准则是绝对增益 $\delta_i$。两者可以给出完全相反的分配：

* 绝对增益 → 数字堆到**概率高**的位置（阈值解）；
* 相对增益 → 数字堆到**分布平坦**的位置（$m=5$ 的 water-filling），因为平坦位置的
  $\delta_i$ 相对其覆盖率更高。

数值反例（`theory_checks.counterexamples.m2_vs_m5_direction`，同一组概率）：
$m=2$ 最优 $(4,6,10,10,10)$（集中），$m=5$ 最优 $(8,7,8,9,8)$（趋于均摊，
把第 9 个数字给了覆盖率最低的位置）；$J_5$ 由 $0.7298$ 升到 $0.7598$。
另一个实例（`m5_vs_equal`）：$J_5$ 从 $0.6575$ 升到 $0.6629$（$+0.54$pp）。

### 2.5 三种解码器在真实 holdout 上的表现

300 期 walk-forward（`walkforward.decoders`，总预算恒为 40）：

| 解码器 | 实测平均命中位数 | $P(\ge2)$ | $P(5)$ | 模型预测 $P(5)$ |
|---|---|---|---|---|
| `top8_equal`（生产口径） | 3.950 | 0.980 | 0.3567 | 0.3401 |
| `threshold40`（定理 1） | 3.933 | 0.9867 | 0.3367 | 0.3388 |
| `m2_optimal`（定理 2 穷举） | **4.003** | **1.000** | 0.2600 | 0.2605 |
| `m5_optimal`（定理 3） | 3.950 | 0.980 | 0.3567 | 0.3401 |
| `transfer_best`（单对转移启发式） | 3.967 | 0.9867 | 0.3400 | 0.3191 |

两点值得记录：

1. **预测—实测一致**：`m2_optimal` 的模型预测 $P(5)=0.2605$、实测 $0.26$；
   $P(\ge2)$ 预测 $1.0000$、实测 $1.0000$。说明"联合解码 + Poisson–二项"这条推理链
   在真实数据上是自洽的（不是拟合出来的巧合）。
2. **目标之间有取舍**：`m2_optimal` 用 $P(5)$ 换 $P(\ge2)$（$0.3567\to0.2600$），
   而 `transfer_best` 给出中间解。**"哪个解码器更好"必须先确定业务目标**，
   不存在对三个目标同时最优的单一票集——这是定理 2 的直接后果。

---

## 3. M3：和值倾斜（sum-tilt）

### 3.1 定义

令 $p_{\text{model}}(s)=\Pr_p\{\sum_i y_i=s\}$ 为各位置后验的卷积（`digit_sum_pmf`），
$\hat p_{\text{emp}}(s)$ 为训练窗和值经验分布，定义

$$
r(s)=\frac{\hat p_{\text{emp}}(s)}{p_{\text{model}}(s)},\qquad
q(d_1..d_5)\ \propto\ \prod_i p_i(d_i)\cdot r\!\Big(\sum_i d_i\Big).
$$

### 3.2 命题 3（标定恒等式）

$$
\sum_s p_{\text{model}}(s)\,r(s)=\mathbb{E}_{p_{\text{model}}}[r(S)]=1 .
$$

数值核对（`sum_tilt.identity_E_model_r`）：$0.9999999999999996$。

### 3.3 命题 4（倾斜后边际的卷积公式——不需要枚举 $10^5$ 注）

记 $R_i$ 为**其余四个位置**的和值卷积，则

$$
q_i(d)=\frac{p_i(d)\sum_{t}R_i(t)\,r(d+t)}{Z},\qquad Z=\sum_s p_{\text{model}}(s)r(s).
$$

*证明*：$q_i(d)=\sum_{d_{-i}}q(d_{-i},d)\propto p_i(d)\sum_{d_{-i}}\big(\prod_{j\ne i}p_j(d_j)\big)r(d+\sum_{j\ne i}d_j)
=p_i(d)\sum_t R_i(t)r(d+t)$；归一化常数对五个位置**相同**，因为 $Z=\mathbb{E}_p[r(S)]$ 与 $i$ 无关。

这条恒等式给了实现上的两个好处：(a) 每期只需 5 次长度为 46 的卷积；(b) 它同时是**自检**——
若 $\{Z_i\}$ 不等，说明实现有错。实测 $\text{ptp}(Z)=2.2\times10^{-16}$，
并与三位置全枚举逐格一致（`test_tilted_marginals_identity_and_calibration`、
`test_tilted_marginals_absorb_ratio`）。

### 3.4 命题 5（收缩估计与 $\lambda$ 的偏差—方差含义）

$$
r_\lambda(s)=1+\lambda\big(\hat p_{\text{emp}}(s)/p_{\text{model}}(s)-1\big),\quad \lambda\in[0,1].
$$

* $\lambda=0$：完全不倾斜，误差 = 模型偏差，方差 0；
* $\lambda=1$：$q_S\propto p_{\text{model}}r=\hat p_{\text{emp}}$，和值分布**精确等于训练窗经验分布**，
  偏差→0 但方差 = 经验分布的抽样方差（$n=150\sim300$ 时 TV 噪声地板约 $0.15\sim0.18$）。

所以 $\lambda$ 必须在**独立验证段**上选，不能在评估段上选。实验用严格三段：
`fit`（估 $r$）→ `A`（选 $\lambda$）→ `B`（评估）。

实测：

| 数据 | 选定 $\lambda^\*$ | holdout 和值 TV（未倾斜 → 倾斜） | 噪声地板（$n=150$） |
|---|---|---|---|
| 真实 PL5 | **0.0** | $0.1567\to0.1567$ | mean $0.1755$，95% 分位 $0.2164$ |
| 合成 `sum_tilted` | **1.0** | $0.3470\to0.1017$ | ≈0.11 |

**解读**：真实数据的 $0.1567$ 落在噪声地板**以内** ⇒ 模型的和值分布已经与数据一致，
再倾斜只会拟合噪声（验证段 TV 随 $\lambda$ 单调上升：$0.188\to0.221$），
因此 $\lambda^\*=0$ 是**正确结论**。而合成数据上同一机制把 TV 压到噪声地板
（$0.347\to0.102$），说明 M3 在"结构真实存在"时确实能捞回来。
`tv_noise_floor` 提供的就是"先问这算不算大"的对照基线。

---

## 4. M4：KL 门控（零模型的选择决定功效）

统计量

$$
T=\sum_i \mathrm{KL}\big(\hat f_i\,\|\,m\big),\qquad
\hat p=\frac{1+\#\{T_{\text{null}}\ge T_{\text{obs}}\}}{1+n_{\text{sim}}} .
$$

两种零模型（`kl_gate(null_model=...)`）：

| 零模型 | 生成方式 | 检验的假设 | 实测功效 |
|---|---|---|---|
| `"pooled"`（默认） | $n_i\sim\mathrm{Mult}(N_i,m)$ | 各位置只是同一分布 $m$ 的独立抽样（**位置异质性**） | 强位置偏置数据上 $p=0.0025$ → `EDGE_DETECTED` |
| `"hierarchical"` | $p_i\sim\mathrm{Dir}(\hat\kappa m)$，$n_i\sim\mathrm{Mult}(N_i,p_i)$ | 扣除"随机效应"后是否还有余量（GOF） | 同一数据 $p=0.5212$ → `BELOW_GATE` |

**命题 6（为什么默认不是 hierarchical）**：当 $\hat\kappa$ 也由同一批数据估计时，
零模型族 $\{\mathrm{Dir}(\kappa m)\}$ 会把备择假设（位置间有真实差异）**吸收进 $\kappa$**，
零分布随之后移，$p$ 值被抬高——这是"用数据估计零模型"的固有代价（GOF 检验的经典性质）。
因此凡是"这期有没有可榨取的位置结构"这类**准入判断**，必须用 `pooled`。
`hierarchical` 只保留给"扣除随机效应后还剩多少结构"的诊断场景。

**语义边界（与仓库既有约定一致）**：`BELOW_GATE` 只表示**未达准入门**
（不据此提权、不纳入可信集、不锐化），**不表示**判为噪声，也**不得**用于回溯否决局部模式。
见 `src/core/adaptive/signal_gate.py` 的模块注释。

真实数据四个窗口（`kl_gates`）两种零模型**全部 `BELOW_GATE`**
（$p$：all $0.998/0.999$、last-1000 $0.273/0.464$、last-300 $0.99/0.99$、last-100 $0.855/0.833$）。
合成 `iid_uniform` 对照同样不报警（$p=1.000/0.995$）⇒ **size 正确**。

---

## 5. 数值验证清单（逐条可复算）

| 结论 | 位置 | 实测 |
|---|---|---|
| 命题 1：凸组合与两极限 | `test_posterior_is_convex_combination_and_limits` | 通过 |
| 命题 2：$\kappa$ 边际似然可回收量级 | `test_fit_kappa_recovers_concentration` | $\kappa_{\text{true}}=50$，估计落在 $(12,250)$ |
| §1.4：i.i.d. 数据下强收缩最优 | `test_fit_kappa_shrinks_hard_on_iid_uniform` | $\hat\kappa>1000$（网格上界 $10^5$） |
| 命题 4：$\kappa\to0$ 极限 = 未平滑 MLE | 同上 | 通过 |
| Poisson–二项 vs 全枚举 | `test_poisson_binomial_matches_enumeration` | $\le10^{-12}$ |
| 定理 1 vs 穷举最优 | `theory_checks.theorem1_...` | 300 实例中 0 次次优，最大 gap $8.9\times10^{-16}$ |
| 定理 2 闭式判据 | `theory_checks.theorem2_allocation_rule` | 400/400 一致 |
| 定理 2/3 反例 | `theory_checks.counterexamples.*` | 见 §2.3–2.4 |
| 命题 3 标定恒等式 | `sum_tilt.identity_E_model_r` | $1-4\times10^{-16}$ |
| 命题 4 边际卷积公式 | `test_tilted_marginals_absorb_ratio` | 与三位置全枚举一致 |
| M4 size / power | `synthetic_controls.*`、`kl_gates.*` | 见 §4 |
| M3 三段式 | `sum_tilt.*`、`synthetic_controls.sum_tilted.sum_tilt` | 见 §3.4 |

复现：

```bash
nice -n 15 .venv/bin/python scripts/research/run_bayes_decoder_experiment.py
nice -n 15 .venv/bin/python -m pytest tests/unit/test_bayes_decoder.py -q
```

固定种子 `20261215`，单进程，实测总耗时 **4.7s**（`meta.timings_s`），
在日循环占用约 1 核的情况下对主链无明显影响。
