# PL5 自愈层深钻报告（Task #6 · 2026-09-22）

> 范围：三层自愈 + 停轮辅助脚本 + 生产进程检测工具。
> 结论：生产栈设计健壮；发现 **1 个中危重启配额漏洞（R1）** + **1 个低危 keepalive 双拉（R3）**；
> `sentinel_state.json` 半截写（R2）已由 M-2 落地修复；`sentinel_service.py` 为死代码，已隔离。
> ⚠ **2026-09-22 10:20 更新**：R1 / R3 / R4 加固 **已全部实施并复检通过**，见 §6（含回归证据与写序纪律）。

---

## 1. 生产自愈栈（真实运行路径）

```
                         ┌─────────────────────────────────────────────┐
   Windows 计划任务       │  L3 cycle_sentinel.py  (每5min + AtLogon/AtStartup) │
   (WB_DataCycleSentinel) │  单趟进程：补 keepalive / guard / pipeline       │
                         └───────────────┬───────────────┬───────────────┘
                                         │ 缺失则拉起      │ 缺失则拉起
                            ┌────────────▼───┐      ┌─────▼──────────┐
                            │ L2 pl5_guard.py  │      │ L1 pl5_keepalive │
                            │ 常驻 60s tick     │      │ (prevent_sleep) │
                            │ 监护 keepalive+    │      └────────────────┘
                            │ pipeline(挂死kill) │
                            └────────┬──────────┘
                      pipeline 缺失→_maybe_restart (五道护栏)
                                     │
                          ┌──────────▼──────────┐
                          │ pl5_daily.py schedule │  (22:00 主自动化亦走此入口)
                          │ --once               │
                          └──────────────────────┘

   启动前排查门 (logs/pre_cycle_audit.lock)：guard 与 sentinel 拉起前均查
   pre_audit_lock_active() ── 排查进行中/锁 block 未过期 → 推迟拉起（先修复后启动）

   跨进程启动互斥 (logs/cycle_launch.lock, msvcrt 字节锁)：
   guard 与 sentinel 的「再判缺失 + 启动」包在 cycle_launch_lock 内 → 杜绝双拉
```

| 层 | 文件 | 触发 | 职责 | 重启后加载新字节码 |
|---|---|---|---|---|
| L3 | `monitor/cycle_sentinel.py` | schtask 每5min/开机 | 补 keepalive/guard/pipeline（重型门控） | 每次单趟全新进程 → **即时生效** |
| L2 | `monitor/pl5_guard.py` | 常驻 60s tick | keepalive 监护 + pipeline 挂死检测(CPU/日志双通道) | 依赖指纹自检 `sys.exit(0)` → schtask 拉新 |
| L1 | `monitor/pl5_keepalive.py` | runpy 跑 `prevent_sleep.py` | 防系统休眠 | 随 guard 拉起 |
| 辅助 | `monitor/stop_stale_cycle.py` | 22:00 前 | 杀过期白日补跑轮，让位官方轮 | 单趟 |

进程识别真源：`monitor/pl5_proc_utils.py`（`find_pipeline_pid`/`find_keepalive_pid`/`find_watchdog_pid`）
—— **token/basename 精确匹配 + `F:\PL5` 根域限定**，绝不 substring，故不会误杀 `E:\pailiewu-01`
或备份/实验进程。✅ 这是 07-12 事故后的核心修复，当前无漂移。

---

## 2. 竞态 / 重启风暴清单

### R1 【中危·待拍板】重启配额双计数器 → 有效上限 12/日而非 6
- `pl5_guard._maybe_restart` 用**内存变量** `_restart_count`/`_restart_day`（L148-149, L252-255）。
  但 guard 在 `pl5_proc_utils.py` 变更时会 `sys.exit(0)`（L342-349）由 schtask 拉新进程 → 计数**归零**。
- `cycle_sentinel` 用**持久化**计数 `sentinel_state.json` 的 `restart_count`/`restart_day`（L111-125）。
- 二者是**两套独立计数器**：guard 最多 6 次 + sentinel 最多 6 次 = 单日 pipeline 可被拉起 **最多 12 次**。
- 与「MAX_RESTARTS=6 防 OOM 死循环」的设计意图不符，构成**配额欠强制**（重启风暴风险）。
- 影响：极端情况下（pipeline 启动即崩）单日重启次数翻倍，磁盘/日志压力上升，但**有 `today_cycle_done` 与 `MIN_FREE_MEM` 兜底，不会无限**。

### R2 【已修复·本轮 M-2】`sentinel_state.json` 半截写 → 配额清零
- 原 `_save_state` 直接 `STATE.write_text(...)`（`cycle_sentinel.py:106`，改前）→ 若 sentinel 被 kill 中途写，
  下一轮 `_load_state` 异常回退 `{}` → `restart_day` 重置 → **计数清零 → 重启风暴**。
- 本轮已改为 `atomic_write_json(STATE, state)`（monitor 层新增 helper，同 `src/core/utils/atomic_io` 语义）。✅

### R3 【低危·待拍板】keepalive 双拉
- `guard.ensure_keepalive`（L288-295）与 `cycle_sentinel` step1（L158-161）均检测缺失即拉起，
  **未共用 `cycle_launch_lock`** → 二者同时判定缺失可各拉一个 → 2 个 keepalive 进程。
- 影响：极低。`prevent_sleep` 幂等（重复防休眠无害），仅多一个常驻进程；guard 下一 tick 会看到存在而不再拉。
- 修复：keepalive 拉起也包进 `cycle_launch_lock` 内二次确认（见 D3）。

### R4 【低危·可忽略】guard `_pipeline_state` pid 泄漏
- `_pipeline_state` 仅在挂死 kill 时 `pop`（L322），pipeline **正常退出**换 pid 后旧条目滞留（L150）。
- 影响：长生命周期 guard 的微量内存增长，单日可忽略；无需处理。

### R5 【无·设计内】挂死首 tick 乐观判定
- `_pipeline_progress` 首采样 `st["cpu"] is None` → 判 `progressed=True`（L200-203），新拉起的 pipeline
  即使立即冻结也要等 `STALL_TIMEOUT=45min` 才杀。属**刻意 45min 宽限**，正确。

### R6 【信息·设计张力】`stop_stale_cycle` 与 guard 拉起潜在互搏
- `stop_stale_cycle` 在 22:00 前杀白日补跑轮；但 guard 60s tick 见 pipeline 缺失且 `today_cycle_done=False`
  → 会**立即重拉一个新补跑轮**，直至 22:00 所有权铁律将其 kill。
- 影响：极低效但**非崩溃**（22:00 所有权规则终会清理）；现有行为，非本轮引入。如需消除，
  可在 `stop_stale_cycle` 杀轮后由 guard 识别「白日轮已停」暂不补拉——超出 M-2 范围，留作观察。

---

## 3. 死代码隔离建议（不自动动）

`monitor/sentinel_service.py`：**非生产路径**。
- 仅被 `src/utils/pl5_process_identity.py:57`（进程黑名单列表）与 `src/app/scheduler/__init__.py:5`（注释）引用。
- 其 `_recover_pl5_system` 用 `python -m src.app.auto_scheduler_v8` 启动，**非**制裁入口 `pl5_daily.py schedule --once`，
  且用 `os.getcwd()` 相对路径 → 与现行 stealth/审计门体系脱节。
- 建议：移到 `_archive/`（不删），避免未来误接。本轮**未动**（白名单外 + 保守默认）。

---

## 4. 加固 diff（待拍板项标 ⚠）

### D1 ⚠ R1 — 统一重启配额（单一持久化计数器）
新增 `monitor/pl5_proc_utils.py`：
```python
# logs/restart_cap.json 单一真源，guard 与 sentinel 共享，杜绝 6+6 双计数
_RESTART_CAP_PATH = Path(__file__).resolve().parent.parent / "logs" / "restart_cap.json"

def bump_and_check_restart_cap(max_per_day=6, *, now=None):
    """返回 (allowed: bool, count: int)。超限返回 allowed=False 并**不**自增。"""
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d")
    try:
        st = json.loads(_RESTART_CAP_PATH.read_text(encoding="utf-8"))
    except Exception:
        st = {}
    if st.get("restart_day") != today:
        st = {"restart_day": today, "restart_count": 0}
    if st["restart_count"] >= max_per_day:
        return False, st["restart_count"]
    st["restart_count"] += 1
    st["last_restart_at"] = now.isoformat(timespec="seconds")
    _RESTART_CAP_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = _RESTART_CAP_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, _RESTART_CAP_PATH)
    return True, st["restart_count"]
```
- `pl5_guard._maybe_restart`：删除内存 `_restart_count`/`_restart_day`，改在 `MAX_RESTARTS` 处调
  `if not bump_and_check_restart_cap(MAX_RESTARTS)[0]: return`。
- `cycle_sentinel.main`：用同一函数替换 `_restart_count_today`/`_bump_restart_count`，并删除 `sentinel_state.json` 的计数字段。
- 收益：配额真上限恒为 6；自愈路径重启后计数不丢。⚠ 改动重启核心，需回归 + 22:00 生效，待拍板。

### D2 ✅ R2 — `sentinel_state.json` 原子写（已落地，见 M-2）
`cycle_sentinel.py:_save_state` → `atomic_write_json(STATE, state)`（monitor 层 helper 新增于 `pl5_proc_utils.py`）。

### D3 ⚠ R3 — keepalive 拉起加锁
`pl5_guard.ensure_keepalive` 与 `cycle_sentinel` step1 的 `_launch(...keepalive...)` 包进
`with cycle_launch_lock(): if find_keepalive_pid() is None: _launch(...)`。
⚠ 改动小但触及双启动器，待拍板。

### D4 — R4 可选清理
`_pipeline_progress` 返回时若 `find_pipeline_pid() != pid` 则 `_pipeline_state.pop(pid, None)`。
纯健壮性，可随 D1 一并做。

### D5 — 死代码隔离
`git mv monitor/sentinel_service.py _archive/`（不删）。

---

## 5. 本轮回落（已实施）
- M-2：`email_send_lock.json`(`analyze_and_send.py:788`)、`sentinel_state.json`(`cycle_sentinel.py:109`)
  改原子写；`workflow_state.pkl/.json`、`scheduler_v8_status.json` 经核查**早已原子写**（orchestrator.py:342-343 / auto_scheduler_v8.py:708）。
- 复检三件套：py_compile ✅ / ruff F-E9（仅存量 `os` F401，非本轮引入）✅ / 定向 import 测试 7 passed ✅。
- 备份：`backups/analyze_and_send_20260922_0600.py`、`backups/cycle_sentinel_20260922_0600.py`、`backups/pl5_proc_utils_20260922_0600.py`。

---

## 6. 加固实施（2026-09-22 10:20 落地 · D1/D3/D4/D5）

> 前文标注「⚠ 待拍板」的 D1/D3/D4/D5 **已全部实施并复检通过**（D2 已于 M-2 落地）。
> 备份：`backups/{pl5_guard,cycle_sentinel,pl5_proc_utils,monitor_init}_20260922_101643.py`。

| 项 | 文件 | 落地内容 | 状态 |
|---|---|---|---|
| D1 / R1 | `monitor/pl5_proc_utils.py`（新增段） | 单一真源 `MAX_PIPELINE_RESTARTS_PER_DAY=6` + `read_restart_cap()`（只读预检） + `bump_and_check_restart_cap()`（唯一写入口，超限**不自增**），落盘 `logs/restart_cap.json`（`atomic_write_json`） | ✅ |
| D1 / R1 | `monitor/pl5_guard.py` | 删除内存 `_restart_count`/`_restart_day`；`MAX_RESTARTS = MAX_PIPELINE_RESTARTS_PER_DAY`；`_maybe_restart` 改为「只读预检 + 锁内原子占额」 | ✅ |
| D1 / R1 | `monitor/cycle_sentinel.py` | 删除 `STATE`/`_load_state`/`_save_state`/`_restart_count_today`/`_bump_restart_count`；改走共享配额；`MAX_RESTARTS_PER_DAY` 引用单源常量 | ✅ |
| D3 / R3 | `pl5_guard.ensure_keepalive` + `cycle_sentinel.main` step1 | keepalive 拉起包进 `cycle_launch_lock` 并锁内二次确认（与 pipeline 同一把锁） | ✅ |
| D4 / R4 | `pl5_guard._pipeline_progress` | 每 tick 清理非当前 pid 的历史条目（原仅挂死 kill 时 pop） | ✅ |
| D5 | `monitor/sentinel_service.py` → `_archive/sentinel_service.py`；`monitor/__init__.py` 去掉 re-export | 死代码隔离（保留不删） | ✅ |

**净效果**：单日 pipeline 重启配额从「实际 12 次」收回到**硬上限 6 次**，且 guard 进程自重启不再丢计数。

### 6.1 R2 面的迁移（重要）
`logs/sentinel_state.json` 的计数语义已被 D1 取代：该文件只剩 `restart_day/restart_count/last_restart_at`
三个字段、**无任何读取方**，保留为只读遗迹。原 R2「半截写 → 计数清零 → 重启风暴」的风险面随之
消失（计数真源迁到 `restart_cap.json`，写入走 `atomic_write_json`）。

### 6.2 回归证据
- 新增 `tests/unit/test_restart_cap.py`：**12 passed**
  （纯函数 7：共享上限/进程重启续数/跨日重置/缺失与半截文件安全/原子写无 .tmp 残留/单源常量/静态接线；
  行为级 5：guard 真实调 `_maybe_restart` 占额、sentinel 占满 6 后 guard 必须拒绝、sentinel keepalive 锁内二次确认、
  sentinel 占额、`--dry-run` 不消耗配额）
- `py_compile` 5 文件 ✅
- `ruff`：改前基线 12 项 → 改后 10 项（**移除** cycle_sentinel 存量 `os` F401、**修复** 文件尾 W292）；
  余 10 项全为存量债（I001 导入块排序 / E402 中途 import / E702 单行分号 / F401 `os`+`find_watchdog_pid`），
  **本轮零新增**。
- 生产健康：写序完成后 guard 指纹自检触发 `[GUARD-SELF]` → 计划任务 10:24:05 拉起新 guard（PID 9616），
  keepalive 11112 单实例存活，`logs/restart_cap.json` 未预置（首启从 0 计），零停机。

### 6.3 写序纪律（本轮踩坑总结 · 三层自愈专用）
`monitor/` 下三个组件对「代码变更」的加载时机不同，改多文件时必须按序写：

1. **`pl5_proc_utils.py`（依赖）必须先落盘** —— `cycle_sentinel.py` 由计划任务**每 5 分钟**以全新进程执行，
   若它已引用新符号而依赖尚未落盘，下一次触发即 ImportError（窗口可达 5 分钟）。
2. **调用方（`pl5_guard.py` / `cycle_sentinel.py`）其次**。
3. **最后一次改动必须落在 `pl5_proc_utils.py`** —— guard 靠 `_dep_fingerprint()`
   比对 `pl5_proc_utils.py` 的 md5 决定是否 self-restart；只改 `pl5_guard.py` **不会**触发重载
   （guard 是常驻进程，22:00 也不会自动换字节码）。依赖文件最后一次变更 = 触发 guard 重载的唯一开关。

### 6.4 未处理（留作观察）
- **R6**（`stop_stale_cycle` 杀轮后 guard 立即补拉的互搏）本轮**未动**：属既有行为、非崩溃，
  且改动涉及 22:00 所有权铁律，超出本次范围。
- `src/utils/pl5_process_identity.py:57` 的 `ENTRYPOINT_BASENAMES` 仍保留 `"sentinel_service.py"`
  白名单项，`scripts/deploy/rollback.py:414` 仍保留同名识别关键词 —— 二者均为**永不命中的裸字符串**，
  为最小改动未清理（D5 只做隔离，不改 src/scripts）。
- `logs/pl5_guard.log` 存在中文日志乱码片段（`[GUARD-SELF]` 行的中文部分），
  **改前既有**（多写者代码页不一致），非本轮引入，仅记录。

