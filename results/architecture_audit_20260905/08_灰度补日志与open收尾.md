# 灰度补日志与 open 收尾（2026-09-06 第二轮）

> 接续 07。本轮完成路线图前两项：open_no_with 排除项收尾 + NOLOG_LOGIC 生产热区灰度（工程判定后仅补真正需要的）。

## A. open_no_with 收尾（该项闭环）

| 站点 | 处置 | 依据 |
|---|---|---|
| `src/app/analyze_and_send.py` L293/L394/L581 | ✅ 已转换（with 包裹，语义等价） | 只读 `json.load(open(Path))`；Edit 逐个改 + grep 复核（L293/L394/L581 落地，残留 `json.load(open(` = 0）；py_compile + 导入双过 |
| `monitor/pl5_proc_utils.py:91` | ⛔ **判定不改** | `f=open(lock)` 后有显式 `finally: f.close()`——**无任何实际泄漏**；且为 F-8 跨进程启动互斥锁（防 guard/sentinel TOCTOU 双拉），为纯风格收益动最高危并发原语，风险/收益不成比例 |

最终计数：27 处检出 → **24 处已转换**（scripts 20 + monitoring 1 + analyze_and_send 3）+ 1 处判定不改 + 2 处为 export 镜像副本（已随重镜像同步）。

## B. NOLOG_LOGIC 灰度——工程判定结果（非盲补）

先精确复扫生产热区 6 文件的现状，逐文件判定：

| 文件 | 剩余无日志 handler | 判定 | 处置 |
|---|---:|---|---|
| `src/core/monitoring/health_check.py` | 8 | 错误信息只进返回值、**不进 system.log**——监护者失效无持久痕（P0 理由）；仅检查自身抛异常时触发（低频高信号） | ✅ **补 8 处** `logger.warning(..., exc_info=True)`（仅插入，不改控制流/返回值） |
| `src/app/auto_scheduler_v8.py` | 19 | 多为设计内回退（`ImportError` 降级 L273、值 coerce L3906、锁竞争 `FileExistsError` 属正常路径 L1109/L1205）或委托错误处理器（L1145/L1212 `_on_run_lock_error`） | ⛔ 不补（会刷屏/误报正常流） |
| `src/research/continuous_review.py` | 15（扫描值） | **13/15 已有 `_log(..., 'warning')` 本地辅助**（初版扫描器只认 `logger.attr` 属性调用，属假阳性）；仅 L106 `return str(s)` 真无日志（低价值 coerce） | ⛔ 不补 |
| `monitor/pl5_guard.py` | 4 | 全为设计内回退：L60 指纹失败→None（import 期一次）、L158/L206 零值约定、**L168 进程退出检测的正常路径**（判活看 CPU 增量，周期正常结束时必触发，补日志必刷屏） | ⛔ 不补 |
| `src/core/self_learning.py` | 12 | `apply_*` 失败已把异常文本写入 `result['message']` 流向建议报告（L3177/3229/3286/3343/3428）；其余为类型 coerce 回退 | ⛔ 不补（信息已流向下游） |

**灰度结论**：427 处 NOLOG_LOGIC 中，真正值得补的是「监护者自身失效不留持久痕」这一类。本轮已补 health_check 8 处；其余经逐文件工程判定为设计内回退/已委托/已流向下游，盲补反而引入刷屏与误报。

## C. 新发现 C-03（只标注，未改）

`monitor/pl5_guard.py:154` `_latest_prod_log_mtime()` 的 glob 为 `daily_cycle_run_PROD_*.log`（仅未压缩）。
生产 PROD 日志已改 gzip 轮转（实测 `daily_cycle_run_PROD_20260904.log.gz`，裸 `.log` 周期完成后被压缩）：
- 周期运行中：当日裸 `.log` 存在 → glob 正常 → **当前无故障**；
- 脆弱性：若压缩发生在周期中途，日志 mtime 信号失效，判活退化为仅 CPU 增量单通道。
修复涉及守卫判活语义（glob 是否含 `.log.gz`、gz mtime 语义），**属语义变更需拍板**，未动。

## D. 验证三件套（全过）

- py_compile：analyze_and_send + health_check 全过；
- 回归：**99/99 passed**（2.47s）；
- 导入冒烟：两文件 IMPORT OK；
- grep 复核：`[health_check]` 计数=8；`json.load(open(` 残留=0；清单替换 2/2 落地。

## E. 交付物更新

- `export/` 新增镜像：`src/app/analyze_and_send.py`、`src/core/monitoring/health_check.py`
- `export/CHANGES_open_with.md` 更新为 18 文件/24 处
- 本轮工具：`tools/health_check_nolog_codemod.py`

## F. 剩余路线图（收敛后）

1. **C-03**：`pl5_guard` glob gzip 兼容——需拍板（语义变更）
2. **全项目 85% 单测**：需 engineer/enhanced_predictor/self_learning 训练夹具
3. black 全量重写、docstring 自动补全：维持保守立场（大 diff / 伪造语义）
