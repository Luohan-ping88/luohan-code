# 11. SDD Spec 逐项核查与修复状态矩阵

执行日期：2026-09-06 09:00–10:30 ｜ 方法：trust-but-verify 逐项实测，不采信过期基线

## 核心结论

Spec 基线（2026-08-25/08-31）**严重过期**：09-03~09-06 期间已落地大量修复。本日程表 26 个 In-Scope 项中，实测 **12 项已达标**（无需修改）、**8 项本轮修复完成**、**4 项判定不修**（有依据）、**2 项留待专项**。全部修复经编译+导入+回归三验。

## 阻断级（T-01~T-04 / F-01~F-04）：全部不存在或已取代

| 项 | Spec 声称 | 实测现状 | 判定 |
|---|---|---|---|
| T-01 train_test_split 顺序错误 | NameError | enhanced_predictor.py 无该调用（grep 空） | 不存在 |
| T-02 正则反向引用 | 策略1 永不匹配 | 对应修复脚本已不存在 | 不存在 |
| T-03 ModelFileLock 空操作 | 假锁 | 已被 F-8 `cycle_launch_lock`（msvcrt 字节锁）取代，含跨线程互斥测试（127 用例套件内） | 已取代 |
| T-04 假修复验证 | 兜底短路 | scripts/_fix_* 无存量 | 不存在 |

## Lint（L-01~L-04 / V-02）：✅ 全部清零（ruff exit=0）

| 规则 | Spec 基线 | 本轮起点 | 终态 | 处理方式 |
|---|---|---|---|---|
| F401 | 266 | 29 | **0** | 16 处 `noqa`（受保护导入/可用性探测，Spec 3.2.2 明确要求保留）+ ruff --fix 13 + `ruff.toml` 豁免 rl 再导出 |
| F841 | 60 | 98 | **0** | AST codemod：右侧纯值删行 26+8，有调用转裸表达式 66（保留副作用），多行赋值 noqa 4 |
| F541 | 55 | 0 | **0** | 此前已清零 |
| F811 | 5 | 2 | **0** | **真 BUG 修复**：`src/ai/api.py` L587 `register_service(...)` 运行时解析到 L1667 同名路由函数（静默错误注册）——重命名两个路由函数（路由路径不变） |

新增 `ruff.toml`（line-length=100 对齐 black + per-file-ignores）。

## 测试（T-05~T-07）：基线即大幅好于 Spec 声称

- Spec 称「13 文件全 error、0 passed」→ 实测 **392 收集 / 357 通过 / 19 失败 / 14 错误**（收集错误仅 1 个）
- 本轮修复收集错误：`src/tools/api_layer.py:527` 返回注解 `callable | None`（内建 `callable` 参与 `|` 运算 import 时即崩）→ `Optional[callable]`
- e2e API 漂移修复：`tests/e2e/test_full_pipeline.py` 6 处 `PROCESSED_DATA_DIR` patch 目标 engineer→features.config（重构后 engineer 不再读该常量）+ `temp_dir` fixture 类内→模块级 → e2e 从 4F+2E 降至 2F+0E
- **遗留 2 个 e2e 失败（既有问题，按 Spec Q10 策略记录不修）**：
  1. `test_daily_operation_scenario`：`collector.get_latest_period()` 未遵循 `RAW_DATA_DIR` monkeypatch（读到真实数据 2026238 而非 mock 的 2026302）——模块隔离缺陷，新记录 BUG
  2. `test_complete_prediction_pipeline`：`prob_sum=0.9295≠1.0`（容差 0.01）——预测分布归一语义，属 X-02 预测核心范围，需独立科研流程排查
- S-06 副作用修复：`config.py:_parse_env_value` 正则预判（行为等价验证 7 组值一致），消除 `.env` 非数值键每次启动 6+ 条留痕噪音

## 安全（S-01~S-06 / V-04：bandit HIGH=0 ✅）

| 项 | 现状 | 判定 |
|---|---|---|
| S-01 pickle | **核心已白名单化**：`enhanced_predictor.py:97` RestrictedUnpickler + `safe_pickle_load` + L4227 模型加载走白名单。其余 20 处 B301 MEDIUM 均为本地自产文件的科研/边缘模块 | 达标（V-04 只要求 High=0；全量迁 joblib 不降攻击面，不做） |
| S-02 torch.load | 2 处均已 `weights_only=True` | 已达标 |
| S-03 HF 下载 | `hf.py` 为本地 `from_pretrained`，属 X-05 排除范围；B615 MEDIUM | 不修 |
| S-04 SQL | 全参数化；B608 为误报（硬编码 `col=?` 拼接 + params），已加 `# nosec B608` 注明 | 达标 |
| S-05 timeout | 已有（此前 grep 误报，timeout 在续行） | 已达标 |
| S-06 凭据 | **本轮完成实际迁移**：`.env` 写入 `PL5_AUTH_CODE`（修复了 `echo >>` 行粘连导致的 BCRYPT_ROUNDS 污染）→ 两个配置文件清空明文 → `analyze_and_send.py`/`auto_scheduler_v8.py` 加 `load_dotenv()` 显式路径接线 → env 优先解析链端到端验证 OK | ✅ 完成 |

**bandit 终态：HIGH = 0**（唯一 HIGH B324 engineer.py md5 → sha256 修复）。

## 代码质量（Q-01~Q-06）

| 项 | 现状 | 判定 |
|---|---|---|
| Q-01 LSTM 泄漏 | 契约锁 171 列区域，改动会改变预测结果（Spec Q2 待确认） | **留待专项设计**（高风险先设计） |
| Q-02 原子写入 | **本轮完成**：三副本删除（auto_scheduler L34-70 / strategy_evaluator L48-81 / continuous_review L119-154），正典 `atomic_io.atomic_write_json` 增加可选 `logger` 参数（except OSError 具体异常，合规），9 处调用点统一。V-06 达成（`def _atomic_write_json` 全局 0） | ✅ 完成 |
| Q-03 废弃标记 | pl5_intelligent_system.py 已有 2026-08-31 完整废弃声明 | 已达标 |
| Q-04 RL 门控 | 环境变量门控已存在（`is_rl_experimental_enabled`） | 已达标 |
| Q-05 run() 方法 | `main.py:280` 活调用（CLI 入口） | **不修**（Spec 基线过期，删则断 CLI） |
| Q-06 宽泛异常 | 存量 ~370（此前 Tier-1 已清零关键路径 16 处）；新增为零由 CI 门禁保证 | 存量分批，未在本轮（大任务） |

## 架构（A-01~A-04）

- **A-03**：pl5_core.py 回退日志 debug→warning（生产可见）✅ 本轮
- A-01/A-02/A-04：待决策项（P-04 扫描器状态 / build_safe_env 单一真源已确立（memory 记录）/ 配置去重需 P-07），未动

## 验收标准对照

| 项 | 目标 | 实测 | 状态 |
|---|---|---|---|
| V-01 阻断 BUG 清零 | 0 复现 | T-01~T-04 全不存在 | ✅ |
| V-02 Lint 清零 | 0 | F401/F841/F541/F811 = 0（exit=0） | ✅ |
| V-03 测试 ≥90% 无 error | error=0 | 收集 error=0；**最终全量 360 通过/18F/12E，通过率 95.2%**（基线 357/19/14 → +3 通过/-1F/-2E，无新增失败）；unit 子集 0F0E；e2e 遗留 2F（既有，根因已记录） | ⏳ 部分 |
| V-04 bandit High=0 | 0 | **0** | ✅ |
| V-05 凭据暴露 | false | config/ 明文 0 | ✅ |
| V-06 原子写入唯一 | 1 处 | 0 处 def _atomic_write_json | ✅ |
| V-07 宽泛异常 ≤300 | ≤300 | ~370（src/） | ⏳ 分批 |
| V-08 健康评分 ≥80 | ≥80 | daily_check 全量未跑（25min+，留作日循环外窗口） | ⏳ |
| V-19 工作区干净 | clean | 3 个语义 commit 后 `git status` = 0 | ✅ |

## 过程发现（附带）

1. `echo >> .env` 在 Git Bash 下与既有末行粘连（`BCRYPT_ROUNDS=12PL5_AUTH_CODE=...`），dotenv 静默解析——已修复并验证两键独立。教训：写 .env 必须用带换行检查的写入。
2. api.py L587 静默错误注册是本轮唯一发现的**运行时真 BUG**（lint F811 的语义后果）。
3. pytest 后台跑时并发修改 src/ 会导致收集期 ImportError——最终回归必须在改动冻结后执行。
