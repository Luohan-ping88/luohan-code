# PL5 自学习（Self-Learning）遗留状态总表 — 2026-09-15

> 范围：SDD Spec v6.0 **IN-05 / Q-04 / Q-05**（自学习遗留收口）
> 关联：Task-05。本表为「遗留项清点 + 低风险项处置」交付物。
> 审计窗口：2026-09-15 14:0x GMT+8（日循环空窗期，远离 22:00 启动窗）。

## 0. 结论速览

| 维度 | 状态 |
|------|------|
| 子系统整体健康 | ✅ 已加固（09-14 recheck 修复全绿，静默异常一律「留痕」不再吞没） |
| 仍开放的设计决策 | ⚠️ **P-1 `research_lock` 默认关闭**（DEFERRED，待拍板） |
| 本期新增代码改动 | ➖ 无（子系统已达硬化态；本期仅文档化 + 确认基础设施完好） |
| 代码质量债务 | 🟡 46 裸 except / 171 长函数，随 Task-02 增量拆分逐步消解，非阻塞 |

## 1. 已闭环 / 已加固项（证据）

| 项 | 状态 | 证据 |
|----|------|------|
| 静默异常「留痕」化 | ✅ 已落地 | `src/core/self_learning.py` L651/L675/L1485/L2193/L3417/L4178 均 `logger.warning('[silent-except]…已留痕', exc_info=True)` |
| 实验 defer 留痕机制 | ✅ 已落地 | `self_learning.py` L3641（pending+defer 留痕）、L3651 `deferred_reason`、L3655 `deferred_at`、L3659 `result["deferred"]=True` |
| 8 项可达性修复（09-14 落地） | ✅ 已生效 | 见 `docs/audit/delivery_v5_selflearn_20260913.md` |
| P-SL 假告警修复 | ✅ 已修 | 记忆台账：P-SL 假告警已修，勿当待办 |
| sg09 护栏全过 | ✅ | 记忆台账：sg09_* 护栏全过 |
| conftest 测试隔离 | ✅ | 记忆台账：`conftest` autouse `_isolate_selflearn_ledgers` 重定向 13 落盘路径 → 测试永不写生产台账 |
| fallback 兜底卡默认 OFF | ✅（铁律优先） | 记忆台账：fallback 兜底卡默认 OFF，铁律优先 |
| 生产权重软偏置硬前置 | ✅ | 记忆台账：启用软偏置硬前置，统一 `DEFAULT_MODEL_WEIGHTS` 基线 |
| O-1 常量配置化 | ✅（含默认参数绑定陷阱 D-21 已知） | 记忆台账：O-1 常量配置化有默认参数绑定陷阱（`eps_card=EPS_CARD` 定义时绑定）归 D-21 |

## 2. 仍开放项

| 项 | 优先级 | 现状 | 证据 | 建议处置 |
|----|--------|------|------|----------|
| **P-1 `research_lock` 默认关闭** | P1（设计决策） | `research_lock_enabled=False` → 仅 dry-run 体检，不写锁；tuner 每轮重置累计参数 | `src/research/research_to_training_bridge.py:17`（dry-run 说明）、`:132`（enabled=False 体检）、`src/app/auto_scheduler_v8.py:2355`（`bool(_bus_cfg.get("research_lock_enabled", False))`）、`src/platforms/artifact_bus.py:109`（锁名定义） | DEFERRED 待拍板：实现已完备，仅差 `platform_bus.research_lock_enabled=True` 的拍板 + 白名单键复核。非阻塞，维持关闭。 |
| 代码质量债务（裸 except / 长函数） | P3 | 46 裸 except / 171 长函数 | SDD 编码规范报告 v1.0 第 6/7 章 | 随 Task-02 巨型文件增量拆分 + 后续小步重构消解；不与生产主路径耦合 |
| 主链末 4 步 SKIPPED | 良性 | 末 4 步 SKIPPED=良性（非异常） | 记忆台账：末 4 步 SKIPPED=良性 | 维持现状，勿当待办误报 |

## 3. 本期（Task-05）动作

- 清点并文档化上表（证据行号可追）。
- **未新增自学习代码改动**：子系统已在 09-14 recheck 达到硬化态，强行改动属高风险且无收益。
- 确认 `deferred` / `留痕` 基础设施完好（grep 实证，见 §1），自愈闭环可信。

## 4. 残留风险与建议

1. **P-1 是唯一需人拍板项**：建议下个低风险窗口复核 `research_to_training_bridge.py` 白名单键后，将 `platform_bus.research_lock_enabled` 置 True 并观察 1–2 周期写盘一致性。（默认仍关闭，不影响当前生产。）
2. **research_lock 与 `self.config` 双真源**：生产门控读 `scheduler_config_v8.json`（`self.config`），`model_config.yaml` 的 `platform_bus` 段仅供契约测试——两处须同步改，分叉则「测试绿/生产关」（记忆台账 D-22 式收并项）。
3. 代码质量债务不阻塞生产，按 Task-02 节奏小步消解即可。
