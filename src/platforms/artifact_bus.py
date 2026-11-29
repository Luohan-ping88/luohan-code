"""
四平台产物总线 (Platform Artifact Bus)
======================================

单一真相源：定义「复盘 / 科研 / 训练 / 预测 / 知识图谱」之间的**产物契约**，
提供 publish / consume / health_check，使闭环"机器可读、可监控、可校验"。

设计原则（沿用项目纪律）
------------------------
  * 所有交接默认门控（status=GATED），绝不破坏 11h 主日循环。
  * 链路可观测：health_check() 直接告诉你哪段是 LIVE、哪段是 GATED、哪段是 DECORATIVE。
  * 诚实优先：产物只搬运/汇总证据，不修饰、不升级、不注入伪信号。

落盘约定
--------
  publish 写入 {schema_version, published_at, producer, data}，消费者用 consume 取 data。
  路径全部相对 F:/PL5（src/platforms -> parents[2]）。
"""

from __future__ import annotations

import json
from collections import OrderedDict
from pathlib import Path

from src.core.utils.time_utils import now_utc8

# src/platforms/artifact_bus.py -> parents[2] = F:/PL5
_ROOT = Path(__file__).resolve().parents[2]
_LOGS = _ROOT / "logs"


def _artifact(
    name: str,
    producer: str,
    consumer: str,
    path: str,
    schema_version: str = "1.0",
    status: str = "GATED",
    note: str = "",
):
    PLATFORM_ARTIFACTS[name] = {
        "producer": producer,
        "consumer": consumer,
        "path": str(_ROOT / path) if not Path(path).is_absolute() else path,
        "schema_version": schema_version,
        "status": status,
        "note": note,
    }


# ── 产物契约表（单一真相源）──────────────────────────────────────────────
PLATFORM_ARTIFACTS: OrderedDict[str, dict] = OrderedDict()

# 复盘平台产物
_artifact(
    "review_strategy_library",
    "continuous_review",
    "review_to_research_bridge",
    "logs/review_kb/strategy_library.json",
    status="LIVE",
    note="复盘经 FDR+置换双门验证的策略库（特征策略逻辑产物）",
)
_artifact(
    "review_hyperparam_proposals",
    "continuous_review",
    "review_to_research_bridge",
    "logs/review_kb/review_hyperparam_proposals.json",
    status="LIVE",
    note="复盘提出的超参数/学习率候选提案（输入科研的假设），含 baseline_anchor",
)
_artifact(
    "review_hypotheses",
    "review_to_research_bridge",
    "task_research_sweep",
    "logs/research_inputs/review_hypotheses.json",
    status="LIVE",
    note="复盘→科研 候选假设导出（策略+超参/学习率+知识图谱致用三类，在线）",
)
_artifact(
    "review_rolling_window",
    "continuous_review(rolling_window_monitor)",
    "review_kb(消费/观测)",
    "logs/review_kb/rolling_window.json",
    status="LIVE",
    note="滚动窗口短期变化监测产物：每位置 digit 统计指标+预警信号；纯观测层，默认窗口10期",
)

# 科研平台产物
_artifact(
    "research_ledger",
    "task_research_sweep",
    "research_to_training_bridge",
    "logs/research_ledger.jsonl",
    status="LIVE",
    note="四重门台账；仅 edge_detected=True 才晋升为训练清单/锁（闭环已接通）",
)

# 训练平台产物
_artifact(
    "feature_strategy_manifest",
    "research_to_training_bridge",
    "task_train",
    "logs/research_outputs/feature_strategy_manifest.json",
    status="LIVE",
    note="科研验证过的特征策略清单",
)
_artifact(
    "research_lock",
    "research_to_training_bridge",
    "task_train(_load_or_run_hyperparams)",
    "logs/research_outputs/research_lock.json",
    status="LIVE",
    note="科研验证后的超参/特征锁；训练在 tuner 结果之上合并（修复影子配置），已开启",
)

# 预测平台产物
_artifact(
    "prediction_archive",
    "task_prediction",
    "continuous_review",
    "data/archive/prediction_archive.json",
    status="LIVE",
    note="预测结果；真实回灌复盘记录（学→训→推→复盘 闭环）",
)

# 知识图谱致用
_artifact(
    "kg_attribution",
    "send_report(KG 致用)",
    "continuous_review(KB)",
    "logs/review_kb/kg_attribution.json",
    status="LIVE",
    note="capability2 归因矩阵 / capability4 决策审计；作为证据源反推复盘/科研（1日滞后，已开启）",
)

# 经验回放库（自学习经验积累，对应「不先验定义噪声/上限，交由经验甄别」诉求）
_artifact(
    "experience_replay_store",
    "task_train / task_prediction",
    "self_learning(experience_replay.merit_ledger)",
    "logs/experience_replay/prediction_records.jsonl",
    status="LIVE",
    note="训练/预测产物 append-only 溯源库；供自学习模型跨多次部署回放真实样本外战绩，"
         "经验甄別噪声 vs 可信任信号（不丢弃被 FDR 拒绝的候选，留待更大样本重新审视）",
)


def _path(name: str) -> Path:
    return Path(PLATFORM_ARTIFACTS[name]["path"])


def publish(name: str, data, run_logger=None) -> bool:
    """发布一个产物（自动加 schema_version / 时间戳 / producer 信封）。"""
    art = PLATFORM_ARTIFACTS[name]
    p = _path(name)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": art["schema_version"],
            "published_at": now_utc8().isoformat(timespec="seconds"),
            "producer": art["producer"],
            "data": data,
        }
        # 【2026-08-27 修复】原子写：避免读者(predictor/self_learning)在写中途读到半截文件
        from src.core.utils.atomic_io import atomic_write_json

        atomic_write_json(p, payload)
        if run_logger:
            run_logger.info(f"[bus] publish {name} -> {p}")
        return True
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        if run_logger:
            run_logger.warning(f"[bus] publish {name} 失败: {e}")
        return False


def consume(name: str, default=None, run_logger=None):
    """读取一个产物（返回 data 字段；JSON 产物用此，jsonl 请直接读）。"""
    p = _path(name)
    if not p.exists():
        return default
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d.get("data", d)
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        if run_logger:
            run_logger.warning(f"[bus] consume {name} 失败: {e}")
        return default


def health_check(run_logger=None):
    """逐产物报告 status / 是否存在 / 消费者，便于监控闭环断点。"""
    rows = []
    for name, art in PLATFORM_ARTIFACTS.items():
        p = Path(art["path"])
        exists = p.exists()
        rows.append(
            {
                "artifact": name,
                "producer": art["producer"],
                "consumer": art["consumer"],
                "status": art["status"],
                "exists": exists,
                "path": art["path"],
                "note": art["note"],
            }
        )
    if run_logger:
        for r in rows:
            run_logger.info(
                f"[bus-health] {r['artifact']}: status={r['status']} "
                f"exists={r['exists']} -> {r['consumer']}"
            )
    return rows


if __name__ == "__main__":
    import pprint

    pprint.pprint(health_check())
