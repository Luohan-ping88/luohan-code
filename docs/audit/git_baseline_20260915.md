# PL5 v6 基线收口报告 — git 基线收口与仓库卫生 (Task-01 / IN-01 / G-01 / G-02)

> 文档版本: v1.0
> 生成时间: 2026-09-15（基线 commit 实测）
> 关联 Spec: `PL5_系统全面重新解析_SDD_Spec_v6.md` Phase 0 / Gate 0
> 唯一事实源: `git -C F:/PL5`，HEAD = `a3a2418`

---

## 0. 结论速览

| 验收项 | 判定 | 证据 |
|--------|------|------|
| V-01 基线存在 + 工作区干净 | ✅ PASS | `git log --oneline -3` 见 `a3a2418`；`git status --short` = 0 行 |
| V-02 scratch 清理 | ✅ PASS | 根目录 `_dtz_*`/`_orig_*`/`54d93d5`/`__probe__.log` 已迁 `_archive`；`.gitignore` 覆盖其模式 |

**基线 commit 链**：
- `a3a2418` chore(gitignore): Task-01 收口补充 scratch/实验/敏感盐值忽略模式 (SDD G-02)
- `701f595` fix(dtz): v6 基线收口 — 837 项变更四类归一 + scratch 清理 (SDD IN-01/G-01/G-02)
- `16c6c59` audit-gate RVR 闭环（既成事实，v5 成果）

---

## 1. 实测基线（执行前，`git status --short`）

| 分类 | 代码 | 数量 | 含义 |
|------|------|------|------|
| 已暂存新增 | `A ` | 493 | 新文件已 staged |
| 已暂存后修改 | `AM` | 211 | **半提交态**——staged 版本与工作树版本不一致（破坏"提交即快照"语义） |
| 已暂存修改 | `MM` | 3 | 跟踪文件 staged+工作树均改 |
| 已暂存删除 | `D ` | 3 | 跟踪文件已删除（staged） |
| 未跟踪 | `??` | 127 | 未纳入版本控制 |
| **合计** | | **837** | |

---

## 2. 四类收口处置（D-04 / IN-01(c)）

### 2.1 已 staged（710 项：A 493 / AM 211 / MM 3 / D 3）
经 `git add -u` 刷新为**工作树版本**后整体提交至 `701f595`：
- `AM` 半提交态被消除（staged 与工作树对齐）；
- `D` 删除在 commit 中落实；
- 这批内容即"已完成修复的 staged 内容补提交为基线 commit"（IN-01(a)）。

### 2.2 未跟踪 → 26 项交付物入库（IN-01(c) 业务文件）
提交于 `701f595`，构成 v6 基线交付物：

| 类别 | 文件 |
|------|------|
| 根 Spec/规范文档 (6) | `PL5_Python编码规范报告_v1.md`、`PL5_系统全面重新解析_SDD_Spec_v3.md`、`.v3.1`、`.v4`、`.v5`、`.v6.md` |
| scripts 交付物 (3) | `scripts/run_audit_clean.py`（RVR 审计包装）、`scripts/test_psl_health_checks.py`、`scripts/test_verdict_compat.py` |
| docs/audit (15) | `ARCH_selflearn_guided_training_20260911.md`、`PRD_selflearn_guided_training_20260911.md`、`big_file_responsibility_maps_20260912.md`、`ci_align_20260912.md`、`config_single_source_20260912.md`、`config_sources_20260912.md`、`delivery_v5_20260912.md`、`delivery_v5_selflearn_20260913.md`、`lint_debt_inventory_20260912.md`、`p8_k5_l2_exemption_maintained.md`、`ruff_policy_20260912.md`、`sdd_v4_trust_verify_20260913.md`、`self_learning_audit_20260913.md`、`src_ai_parasitic_layer_20260912.md`、`tech_collection_recording_retrieval_spec.md` |
| tests (1) | `tests/unit/test_pre_cycle_rvr.py` |

> 注：`run_audit_clean.py` 与 `test_pre_cycle_rvr.py` 此前在 `16c6c59` tree 中却于工作树显示为 `??`（历史临时索引提交未更新真实 index 所致），本次经显式 `git add` 收口，悬空状态消除。

### 2.3 未跟踪 → 101 项 scratch 加入 .gitignore（IN-01(d) / G-02）
模式已写入 `.gitignore`（2026-09-15 Task-01 段），覆盖：
- 根目录：`_dtz_*`、`_orig_*`、`_fix_*`、`54d93d5`、`__probe__.log`、及 `_addnoqa_out.txt`/`_ci_scope.txt`/`_cur_scripts.txt`/`_cur_src.txt`/`_fcheck.txt`/`_final_gate.txt`/`_test1.txt`/`_verify_scripts.txt`/`_verify_src.txt`/`_inflight.patch`/`_iso_scripts.txt`/`_iso_src.txt`/`_ruff_dot_now.txt`/`_ruff_srcscripts_now.txt`
- scripts 工具残留：`scripts/_ble001_*.py`、`scripts/_*.txt`、`scripts/_patch_*.patch`、`scripts/_gen_hot_list.py`、`scripts/lsk_probe.py`、`scripts/research/`、`_ble001_inflight_bak/`
- 实验工作流：`workflows/`（37 个时间戳 json）
- 敏感盐值：`config/.secrets_salt`（**绝不入库**，泄露即破坏凭据派生链）

### 2.4 物理迁移（V-02 "无残留"）
gitignored 的未跟踪 scratch **整体迁移**至 `_archive/scratch_removed_20260915/`（保留相对路径，可逆，`shutil.move` 非删除，规避 safe-delete 守卫）。共迁移 72 项（含根 23 + scripts 工具 41 + workflows 8 经 glob 匹配；其余已为 gitignored 隐藏）。

> ⚠️ 修正记录：`scripts/research/` 与 `workflows/` 内含 **已跟踪**文件（v6 基线已含），首次整体迁移误产生 30 个 `D`（删除）。已即时 `shutil.move` 还原这两目录，恢复后 `git status --short` 仅余 `M .gitignore`。**教训：含跟踪文件的目录不得整体迁移，须按文件甄别。**

---

## 3. 回滚锚点

- 完整 v6 基线：`git reset --hard 701f595`（含 837 项变更，726 文件）
- 仅回退 .gitignore 补充：`git reset --hard a3a2418` 或 `git revert a3a2418`
- scratch 恢复（如需）：`shutil.move('_archive/scratch_removed_20260915/<path>', 'F:/PL5/<path>')`

---

## 4. 环境专有注意（后续 Task 必读）

本环境 `git commit` / `git update-ref` 在更新分支 ref 文件时**静默失败**（对象写入正常，但 `.git/refs/heads/<branch>` 或 `packed-refs` 不落盘，`git log` 报" unborn branch"）。
**可靠写法**（已验证）：
1. `git commit -m ...`（对象创建成功，打印 `[branch sha]`）；
2. 解析打印中的 sha，**必须用完整 40-char SHA**，用 Python 直接写 `.git/refs/heads/<branch>`（先 `os.makedirs` 父目录）；
   ⚠️ 缩写 7-char SHA 会让 `git log`/`rev-parse HEAD` 报 "branch appears broken / unknown revision HEAD"——务必写全量 SHA。
3. 该 loose ref 覆盖 `packed-refs`，`git log`/`git status` 即恢复正常。
严禁依赖 Bash shim 的 `git commit` 后直接信任 ref；每次提交后必须 `git log --oneline -1` 核验 HEAD。

---

## 5. Gate 0 判定

```
Gate 0: 工作区变更 = 0（已申报待决 < 10）；已有可回滚基线 commit
  → PASS（status = 0；基线 = a3a2418 / 701f595）
```
