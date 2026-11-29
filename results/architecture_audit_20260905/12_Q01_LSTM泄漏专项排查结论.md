# 12. Q-01 LSTM 特征泄漏专项排查结论

排查日期：2026-09-06 11:04 ｜ 结论：**不适用（Spec 基线错误），无需修复**

## Spec 声称

> Q-01: 消除 LSTM 特征训练集预测泄漏（fit 用训练数据做特征工程），涉及 src/core/features/engineer.py

## 实测证据链（三重不成立）

### 1. 泄漏修复在基线 commit 之前就已落地

`git log -S` 显示 `[F-01] 修复训练集预测泄漏` 标记存在于 **baseline commit ce53576（2026-08-25）**——即 Spec 编写时（09-06）代码早已是修复后版本。修复内容（`engineer.py` L1552-1555 并行分支 / L1611-1614 串行分支，两分支一致）：

```python
model.fit(X, y, epochs=10, batch_size=32, verbose=0)
# [F-01] 修复训练集预测泄漏：仅对训练范围外(最后一个窗口)预测
predict_data = sequence_data[-1:]           # 只用最后一个窗口（纯历史数据）
features = model.predict(predict_data, verbose=0)
feature_series[-1] = features.flatten()[-1]  # 仅写下一期位置，历史行全 0
```

修复前版本对全部窗口 `model.predict(sequence_data)`（含训练用过的窗口）——正是 Spec 指控的泄漏；修复后仅对训练范围外的最后窗口预测，历史行为 0，无泄漏。

对齐性核验：`X = sequence_data[:-1]`（窗口 0..n-2，共 len-window_size 个）与 `y = df[pos].iloc[window_size:]`（长度 len-window_size）一一对应，窗口 i 的标签为行 i+window_size ✓。

### 2. 整段代码是生产死路径

`_add_deep_learning_features`（L1498）依赖 `import tensorflow`（L1512）。实测：

```
ModuleNotFoundError: No module named 'tensorflow'
```

本机 numpy 2.4.4 与 TF 不兼容（铁律：禁止引入 TF），故生产中该函数**永远走 ImportError 分支**（L1618-1619）直接跳过，LSTM 特征从不生成。

### 3. 特征契约中不存在 LSTM 列

契约真源 `models/enhanced_predictor_v10.pkl` 内 `feature_cols`：171 列，**无任何 lstm 列**；`best_feature_config.json` 同样不含。LSTM 从未进入生产特征契约。

## 判定

- **Q-01 关闭（不适用）**：Spec 指控的问题在基线前已修复，且修复代码在生产中不可达。
- 附带观察（非缺陷）：并行/串行两分支存在 ~30 行重复实现（质量债）；`deep_learning.enabled` 默认 True 但被 TF 缺失兜底——若未来安装 TF（需 numpy<2，与现状冲突），该特征组将自动激活并可能破坏 171 列契约。**建议**：在 `_add_deep_learning_features` 入口增加「契约外特征组默认关闭」护栏（属新增逻辑，需拍板后另立任务，本轮不动）。
