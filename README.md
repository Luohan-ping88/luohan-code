# PL5 排列五高阶数理分析预测系统

> 系统实际形态以本文件与 [docs/CODE_WIKI.md](docs/CODE_WIKI.md)、[docs/architecture/ARCHITECTURE.md](docs/architecture/ARCHITECTURE.md) 为准；
> 完整文档导航见 [docs/DOCUMENTATION_INDEX.md](docs/DOCUMENTATION_INDEX.md)。

## 系统概述

PL5 是一套单机自动化排列五分析与预测系统，核心是**日循环流水线**：
数据采集 → 特征工程（特征契约锁）→ 模型训练 → 样本外验证 → 预测 → 报告邮件 →
影子检测/自学习契约 → 可观测中心与统一健康快照。

- **统一入口**：`main.py`（`train` / `predict` / `analyze` / `schedule [--once]` / `status`）
- **日循环**：周期锚点 **23:01**；启动前审计门 `PL5_PreCycleAuditGate`（22:45）判定 `GATE_PASS` 后，
  由 guard/keepalive 自愈拉起 `pl5_daily.py schedule --once`。**23:00** 计划任务先唤醒机器
  （`--wake-only`），主链启动后第 0 步执行**数学理论阶段**（`math_theory`，1–2h 可配、超时降级不阻断），
  其可复核结论经白名单有界输入驱动随后的训练与预测。`PL5_DailyCycle` 计划任务
  已启用，但动作改为 **23:20 调用 `scripts/ensure_cycle_launch.py`**（幂等兜底：主链在跑或
  本周期已完成即退出，绝不绕过审计门/配额/内存/双拉锁——它复用 `monitor.pl5_guard._maybe_restart`
  这一条唯一启动路径）。`src/app/auto_scheduler_v8.py` 为**唯一执行器**：生产主链 **30 步**
  （`workflow_state.tasks`）、任务映射 **34 项**（`task_map`，含非逐期挂载处理器，两者口径不同）；
  上游失败自动阻断下游（`BLOCKED`）
- **自学习**：每周期末尾单点评估学习契约（`super_learning`，幂等），决策供下一周期训练消费
- **监控守护**：`monitor/pl5_guard.py` / `cycle_sentinel.py` + 统一告警中心
  （`src/core/monitoring/alert_center.py`）+ 健康聚合器（`health_aggregator.py`，四维 SLO）+
  周期终态不变量验真（`cycle_invariants.py`）

## 快速开始

```bash
# 安装依赖（Python 3.10–3.12）
pip install -r requirements.txt

# 常用命令
python main.py status             # 查看数据/模型/训练状态
python main.py train              # 训练
python main.py predict            # 预测
python main.py analyze            # 分析并发送邮件
python main.py schedule --once    # 单次完整日循环
python pl5_launcher.py            # 日循环守护启动器
```

配置：`config/model_config.yaml`（模型超参）、`config/scheduler_config_v8.json`（调度）、
`config/workflow_config.json`（任务链/回调开关）；凭据类配置只保留 `*.example.json` 模板。

## 历史遗留说明

`src/ai/` 为早期**寄生框架层**（REST API、Agent、工具注册等），经审计对生产代码零引用，
仅作归档保留，**禁止从生产代码导入**，`python -m src.ai.api` 不应在生产环境运行（实验态）。
其原始说明见 [docs/architecture/ARCHITECTURE.md](docs/architecture/ARCHITECTURE.md) 附录标记与
[docs/CODE_WIKI.md](docs/CODE_WIKI.md) §3.5。

## 部署形态说明

生产部署是 **Windows 计划任务 + 本地 venv** 的单机单实例形态，靠 `.scheduler_run_lock` 与
guard/keepalive 保证不并发；日循环由上述 23:01 锚点链路触发。

`Dockerfile` / `docker-compose.yml` 是**实验路径，不作为生产部署物**：镜像 `CMD` 指向已归档的
`src/ai/api.py`（见「历史遗留说明」），`HEALTHCHECK` 依赖 `python:3.12-slim` 未安装的 `curl`，
且 `.dockerignore` 与 compose 的 `volumes: .:/app` 口径不一致（全量挂载会覆盖忽略规则）。
在明确「保留并修复」或「移除」之前，不要把 Docker 写入生产部署链路。

## 文档索引

查看 [docs/DOCUMENTATION_INDEX.md](docs/DOCUMENTATION_INDEX.md) 获取完整文档导航
（活性文档 vs 带日期的历史审计/设计记录的分类说明）。
