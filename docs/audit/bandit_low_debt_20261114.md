# Bandit LOW 技术债专项登记（2026-11-14）

**触发**：客户 11-14 拍板「做完善」，对第 60 轮遗留清单第 ① 项立专项。
**范围**：只做误报消除与专项登记，**不改 35 项业务代码**。

## 1. 本轮实际改动

| 项 | 真源 | 处置 |
|---|---|---|
| B105 两项纯误报 | `src/core/ssl_pretrain/migration.py:66/67`（`ADMISSION_PASS="ADMITTED"` / `ADMISSION_NOT_PASS="NOT_ADMITTED"` 状态常量被 bandit 误判为硬编码口令） | 行内 `# nosec B105 - 状态常量非口令`，**不改常量值**、不改 BOM/CRLF |
| 其余 35 项 | `reports/daily/daily_check_2026-11-13.md:84` 的 `### [P2] P2 (37 项)` 明细表 | 登记为 DEBT，不改代码 |

**复测**：`bandit -r src/ -f json -q` ⇒ 修前 **37 项**（B105 2 + 其余 35）、修后 **35 项**，**B105 = 0、HIGH/MED = 0**。
最小用例实测 `# nosec` / `# nosec B105` / 带中文说明三种写法在 bandit 1.9.4 下均生效。

## 2. 剩余 35 项构成（真源，非推测）

| 规则 | 项数 | 性质 |
|---|---|---|
| B112 | 11 | `try/except/continue` 静默异常编码习惯 |
| B110 | 10 | `try/except/pass` 静默异常编码习惯 |
| B603 | 6 | `subprocess` 无 shell 调用提示 |
| B404 | 5 | 导入 `subprocess` 提示 |
| B311 | 1 | `random` 非密码学用途提示 |
| B403 | 1 | `pickle` 导入提示 |
| B607 | 1 | 部分路径启动进程提示 |
| **合计** | **35** | 涉及 **22 个文件**（修前 37 项覆盖 23 个文件，`migration.py` 的 B105 两项消除后退出该集合）；Top：`src/app/auto_scheduler_v8.py` 7、`src/core/evaluation/archive_dataset.py` 3、`src/core/observability/oc_collectors.py` 3 |

自洽校验：修前体检报告 `P2=38` = Bandit P2 `37` + Git 健康 P2 `1`。本轮后 Bandit `35`，若其余检查项数不变，体检 P2 推演为 `36 = 35 + 1`（**推演，非当晚实测**；今晚 22:45 门复核）。

## 3. 不批量改代码的依据

1. **收益低**：全部 LOW、HIGH/MEDIUM 均为 0，已在 DEBT 白名单、不阻塞门禁（`pre_cycle_deep_audit.py:439` 把 `bandit_low` 归 DEBT）。
2. **风险高**：B110/B112 共 21 项涉及 `except` 体吞异常，改为显式日志会改变 23 个生产文件的运行时行为；与「不动生产主路径 / 稳定性 > 提速」冲突。
3. **口径已闭合**：B105 两项被证实为状态常量误判（`'ADMITTED'/'NOT_ADMITTED'` 是 SSL 门终态语义，见 `migration.py:64-68` 注释），是唯一可以在不改语义前提下消除的项，已消除。
4. **DEBT 白名单语义**：审计「判定口径」明确「DEBT 白名单（已登记技术债）不阻塞」，批量清理不构成放行前置。

## 4. 升级条件（何时改判）

- 任一轮出现 **HIGH 或 MEDIUM > 0** ⇒ 立即从 DEBT 升级 PROBLEM/BLOCK（现有分类器已实现，无需改动）。
- 某规则项数**较本基线 35 持续增长 ≥ 3 轮** ⇒ 立专项复检，判断是否有新代码引入。
- 若客户后续明确要求清理 B110/B112，须按「逐文件 + 编译 + 回归 + 生产健康」分批，禁止一次性批量改写 `except` 体。

## 5. 回退

- 去掉两行 `# nosec B105` 即恢复 37 项原状；常量值未变，无其它依赖。
- 本轮所有改动均为本地提交、未 push（`git remote -v` 为空）。

## 6. 关联

- 第 60 轮交付：`logs/daily_cycle_start_20261114.md`、`results/daily_cycle_start_20261114.html`
- 体检明细：`reports/daily/daily_check_2026-11-13.md:84`
- 分类真源：`scripts/pre_cycle_deep_audit.py` 的 `_classify_daily_check()` / `:439`
