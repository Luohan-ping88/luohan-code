# PL5 持久化归档迁移方案（Task #8 · M-5 · 2026-09-22）

> 状态：**仅方案，不实施**（本轮未改任何文件）。
> 目标：遏制 `logs/` 体积膨胀（当前 726 文件），把「时序追加」类数据从散落 JSON 迁到
> append-only JSONL / SQLite，同时保持现有读者**零改动兼容** + 一键回滚。

---

## 1. 现状盘点（按温度分层）

| 文件/目录 | 类型 | 增长性 | 当前读写方 | 建议层 |
|---|---|---|---|---|
| `scheduler_v8_status.json` | 热状态(小) | 覆盖写 | auto_scheduler_v8 / api(只读) | **Tier A 原地** |
| `email_send_lock.json` | 热状态(极小) | 覆盖写 | analyze_and_send | **Tier A 原地**（已 M-2 原子写） |
| `workflow_state.json` / `.pkl` | 热状态 | 覆盖写 | orchestrator | **Tier A 原地**（已原子写） |
| `prediction_archive.json` | 时序追加 | 每期 +5位置 | auto_scheduler_v8 / recheck | **Tier B JSONL** |
| `logs/prediction_records.jsonl` | 时序追加 | 每期 | experience_replay | 已是 JSONL ✅ |
| `health/*.json` | 时序快照 | 每轮 | process_monitor | **Tier B JSONL** |
| `logs/recheck_*.md` / `*.json` | 周期归档 | 每轮 | 复检脚本 | **Tier C SQLite** |
| `logs/sentinel_state.json` | 热状态(极小) | 覆盖写 | cycle_sentinel | **Tier A 原地**（已 M-2 原子写） |
| `workflow_state.json.snap_*` | 每日快照 | 每日1 | snapshot 脚本 | **Tier C 归档/清理** |

**结论**：真正需要迁移的是 **Tier B（append-only 时序）** 与 **Tier C（周期级归档）**；
Tier A 热状态保持原子 JSON 不动（已加固）。

---

## 2. 分层方案

### Tier B — append-only JSONL（替代 `prediction_archive.json` + `health/*.json`）
- 新文件：`logs/prediction_archive.jsonl`，每行一条 `{period, position, digits[8], fused_probs, ts}`。
- 写入：`atomic_write_text` 追加（先读尾行 offset 或开 `a` 模式 + `os.fsync`）；**不重写历史**。
- 读取适配器（`src/core/utils/archive_store.py`）：
  ```python
  def append_record(store: str, rec: dict) -> None: ...          # 原子追加
  def load_latest(store: str, n: int = 1) -> list[dict]: ...     # 读末尾 n 条
  def query_period(store: str, period: str) -> dict | None: ...  # 按 period 反查
  ```
- **向后兼容**：现有 `json.load(open("prediction_archive.json"))` 调用不改，由适配器在迁移期
  「双写」——新写入同时落 `.jsonl` 与原 `.json`（原 `.json` 仅保留最新一期摘要），待读者全迁后停双写。

### Tier C — SQLite（`logs/archive.db`，周期级汇总）
- 表：`cycles(period TEXT PK, cycle_date TEXT, status TEXT, started TEXT, ended TEXT, duration_s REAL)`
  `reports(period TEXT, kind TEXT, path TEXT, created TEXT)` `rechecks(period TEXT, passed INT, summary TEXT)`。
- 写入：每轮结束 / 复检后 `INSERT OR REPLACE`；`PRAGMA journal_mode=WAL`（崩溃安全）。
- 回灌：`scripts/backfill_archive.py` 从现有 `recheck_*.md` + `prediction_archive` 灌入，幂等（`INSERT OR REPLACE`）。
- 查询：`SELECT * FROM cycles WHERE cycle_date=?` 替代遍历 726 个文件。

---

## 3. 向后兼容策略（关键：不动现有调用点）
- 引入 **薄适配层** `src/core/utils/archive_store.py`，**不**逐一改 `json.load` 调用点。
- 迁移开关 `config/scheduler_config_v8.json` 的 `"archive_backend": "json" | "jsonl" | "sqlite"`，
  默认 `"json"`（不动行为）；逐 store 灰度切到 `jsonl`/`sqlite`，观察无异常再全切。
- 任何读者在 `archive_backend != json` 时走适配器；适配器先试新存储，缺失则回退原 JSON（双写期保证存在）。
  → **单存储故障不影响生产读取**，fail-open。

---

## 4. 回滚策略（一键）
- 迁移脚本每一步：**先 `cp` 原文件到 `backups/`（带日期戳）→ 新写入落 `*.new` → 校验通过 `os.replace` 切换**。
- SQLite 快照：`sqlite3 archive.db "VACUUM INTO backups/archive_<date>.db"`。
- 回滚入口：`scripts/restore_archive.py --from <date> --store prediction_archive`：
  把 `backups/` 对应副本 `os.replace` 回原位，并把 `archive_backend` 该 store 置回 `"json"`。
- 因采用「双写 + 适配层 + 开关」，回滚=切开关 + 还原文件，无需返写旧格式。

---

## 5. 风险与门槛
- SQLite：`sqlite3` 是标准库（venv 3.12 自带），无新依赖。⚠ 但 numpy 2.4.4 禁 TF，与本方案无关。
- JSONL 单行进退：一行损坏不影响他行（优于整 JSON 文件损坏），reader 跳过坏行并告警。
- WAL 文件：`archive.db-wal/-shm` 加入 `log_manager.critical_files` 排除清单（避免被清理脚本误删）。
- 迁移期**双写**会短暂双倍 I/O；选在 06:30 核验后低峰执行，避开 22:00 主链。

---

## 6. 分阶段落地（待拍板后执行）
1. **P0**：写 `archive_store.py` 适配层 + 单测（append/load_latest/query_period/回退）。
2. **P1**：`prediction_archive` 切 JSONL（双写 3 轮 → 停双写 → 旧 `.json` 转 snap）。
3. **P2**：`recheck_*` / `health` 切 SQLite + `backfill_archive.py` 回灌。
4. **P3**：`log_manager` 清理清单补 `*.db*` / `*.jsonl`，加 `restore_archive.py`。
5. 每步验收：`pytest tests/unit/test_archive_store.py` + 复检三件套 + 生产健康（guard/keepalive 存活）。

> 本轮仅交付方案；实施需另开专项并按「低风险先做」分批，每批带显式验证点。
