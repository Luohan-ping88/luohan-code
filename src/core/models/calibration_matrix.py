"""校准矩阵（A1 Calibration Matrix）
====================================
用途：修正「模型融合概率 → 真实命中频率」的映射失真（可靠性实证：0.17 桶 +24pp、
0.15 桶 -12pp，见 docs/audit/探索_模式计算矩阵_20260920.md §5-A1）。

口径约定
--------
- 每位置独立 isotonic（等张回归）：输入 digit 的 fused_prob p，输出校准概率
  P(digit=该期真实开奖数字 | p)。完美校准时校准概率=p 的真实频率含义。
- **不改变候选排序**：校准只服务置信口径（B1 期级置信度 / B2 选择性出注的 τ 阈值
  语义），top-k 排序仍用原始概率（52 期证据：重排引入噪声）。
- 数据源：data/archive/prediction_archive.json 已对账期（邮件实际发送的权威口径，
  含 10 维 fused_probs + actual）。禁止未来数据：滚动拟合由调用方控制期号边界。

序列化
------
json 存 isotonic knots（X/Y thresholds）；推理用 np.interp（等价于
IsotonicRegression.predict 的 clip 线性插值），load 路径不依赖 sklearn。
"""

from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
from pathlib import Path
from typing import Any

import numpy as np

from src.core.utils.logger import get_logger

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CALIB_PATH = _ROOT / "models" / "calibration_matrix.json"
_ARCHIVE_PATH = _ROOT / "data" / "archive" / "prediction_archive.json"
POSITIONS = ("wan", "qian", "bai", "shi", "ge")
# 最少训练期数（低于此不产出映射，防小样本过拟合噪声进置信口径）
MIN_TRAIN_PERIODS = 15


def _collect_samples(
    archive: dict[str, Any],
    max_period: int | None = None,
) -> tuple[dict[str, list[tuple[float, int]]], dict[str, int]]:
    """从 archive 收集 (p, hit) 样本；max_period 限定「只用该期号之前」（防泄漏）。

    Returns:
        (samples, meta)：samples={pos: [(p, 1|0), ...]}；meta 含每位置样本数与期数。
    """
    samples: dict[str, list[tuple[float, int]]] = {p: [] for p in POSITIONS}
    n_periods = 0
    for key, rec in archive.items():
        try:
            per = int(rec.get("period"))
            if max_period is not None and per >= max_period:
                continue  # 泄漏边界：仅用 < max_period 的期
            if not (rec.get("reconciled") and rec.get("actual")):
                continue
            preds = rec.get("predictions") or {}
            fps = {p: (preds.get(p) or {}).get("fused_probs") or [] for p in POSITIONS}
            if not all(len(fps[p]) >= 10 for p in POSITIONS):
                continue
            # 2026-12-13 修复：先完成全部 5 位置的类型转换再写样本/计数。
            # 此前 n_periods 先自增、再按位置顺序逐位置 append，一旦某期 actual 缺键
            # 或含非数字，该期会被计入期数并留下「前半位置有样本、后半位置没有」的
            # 半截数据（实测 20 期归档坏 1 期 → n_periods=20、ge 少 10 条样本）。
            d_trues = {p: int(rec["actual"][p]) for p in POSITIONS}
            fps_v = {p: [float(v) for v in fps[p][:10]] for p in POSITIONS}
            n_periods += 1
            for p in POSITIONS:
                d_true = d_trues[p]
                for d in range(10):
                    samples[p].append((fps_v[p][d], 1 if d == d_true else 0))
        except (KeyError, TypeError, ValueError):
            continue
    meta = {"n_periods": n_periods, **{f"n_{p}": len(samples[p]) for p in POSITIONS}}
    return samples, meta


class CalibrationMatrix:
    """每位置 isotonic 校准映射 + 期级校准置信度。"""

    def __init__(self) -> None:
        self._knots: dict[str, dict[str, list[float]]] = {}  # pos -> {x: [...], y: [...]}
        self._meta: dict[str, Any] = {"fitted": False}

    # ── 拟合 ────────────────────────────────────────────────────────────
    def fit(
        self,
        samples: dict[str, list[tuple[float, int]]],
        meta: dict[str, Any] | None = None,
    ) -> bool:
        """拟合每位置 isotonic（sklearn PAVA）；样本/期数不足的位置跳过。"""
        try:
            from sklearn.isotonic import IsotonicRegression
        except ImportError:
            logger.warning("[calibration] sklearn 不可用，校准矩阵跳过拟合")
            return False

        n_periods = (meta or {}).get("n_periods", 0)
        if n_periods < MIN_TRAIN_PERIODS:
            logger.info(
                f"[calibration] 训练期数 {n_periods} < {MIN_TRAIN_PERIODS}，不拟合（防小样本过拟合）"
            )
            return False

        self._knots = {}
        for pos in POSITIONS:
            pts = samples.get(pos) or []
            if len(pts) < MIN_TRAIN_PERIODS * 5:
                continue
            xs = np.array([p for p, _ in pts], dtype=float)
            ys = np.array([h for _, h in pts], dtype=float)
            ir = IsotonicRegression(out_of_bounds="clip")
            ir.fit(xs, ys)
            self._knots[pos] = {
                "x": [round(float(v), 6) for v in ir.X_thresholds_],
                "y": [round(float(v), 6) for v in ir.y_thresholds_],
            }
        self._meta = {
            "fitted": bool(self._knots),
            "n_periods": n_periods,
            "n_positions": len(self._knots),
            **{k: v for k, v in (meta or {}).items() if k != "n_periods"},
        }
        logger.info(
            f"[calibration] 拟合完成: {len(self._knots)}/5 位置, {n_periods} 期训练样本"
        )
        return self._meta["fitted"]

    def fit_from_archive(
        self, archive_path: Path | str = _ARCHIVE_PATH, max_period: int | None = None
    ) -> bool:
        """从 archive 拟合（max_period=None 用全部已对账期）。"""
        path = Path(archive_path)
        if not path.exists():
            logger.warning(f"[calibration] archive 不存在: {path}")
            return False
        try:
            archive = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            logger.warning(f"[calibration] archive 读取失败: {e}")
            return False
        samples, meta = _collect_samples(archive, max_period=max_period)
        return self.fit(samples, meta=meta)

    # ── 推理（np.interp，不依赖 sklearn）────────────────────────────────
    def calibrate_probs(self, pos: str, probs: list[float]) -> list[float] | None:
        """单位置 10 维概率 → 校准概率（不归一；口径=各 digit 独立命中概率）。"""
        kn = self._knots.get(pos)
        if not kn or len(probs) < 10:
            return None
        cal = np.interp(np.array(probs[:10], dtype=float), kn["x"], kn["y"])
        return [float(max(0.0, min(1.0, v))) for v in cal]

    def period_confidence(self, per_pos_probs: dict[str, list[float]]) -> dict[str, Any] | None:
        """期级校准置信度（B1/B2 消费口径）。

        Args:
            per_pos_probs: {pos: 10 维 fused_probs}
        Returns:
            {
              "cal_top8_all5": 5 位置全中 Top-8 的校准概率（位置独立连乘，每位置 top8 校准和 clamp≤1），
              "cal_top8_min_pos": 最弱位置的校准 Top-8 覆盖概率，
              "cal_top5_all5": 5 位置全中 Top-5 的校准概率，
              "cal_pos_sums": 各位置 10 数字校准概率和（健康 ≈1.0，偏离大=映射失真诊断），
              "cal_n_periods": 训练期数（溯源），
            }；任一位置无映射时返回 None（fail-closed，不产出半截置信）。

        注意（2026-12-13 P2-2 评估）：``cal_top8_all5`` 是「五位置独立连乘」近似，
        实测系统性高估（103 期预测均值 0.3872 vs 实际全中率 0.2524；OOS 43 期
        0.3617 vs 0.2791）。该字段只应作上限参考，保守置信请用 ``cal_top8_min_pos``；
        失真程度每次重拟合写入 ``meta.diag``（joint_mean_q / joint_hit / joint_overconf）。
        """
        top8_cal: list[float] = []
        top5_cal: list[float] = []
        pos_sums: dict[str, float] = {}
        for pos in POSITIONS:
            probs = per_pos_probs.get(pos)
            if probs is None:
                return None
            cal = self.calibrate_probs(pos, probs)
            if cal is None:
                return None
            order = sorted(cal, reverse=True)
            # clamp：每位置校准概率和理论上 ≈1（每期恰 1 个真实数字）；top-k 和
            # 超过 1 说明该位置映射失真/过拟合，clamp 至 1 保证期级概率 ∈[0,1]。
            top8_cal.append(min(1.0, sum(order[:8])))
            top5_cal.append(min(1.0, sum(order[:5])))
            pos_sums[pos] = round(sum(cal), 4)
        prod8 = 1.0
        for v in top8_cal:
            prod8 *= v
        prod5 = 1.0
        for v in top5_cal:
            prod5 *= v
        return {
            "cal_top8_all5": round(prod8, 6),
            "cal_top8_min_pos": round(min(top8_cal), 6),
            "cal_top5_all5": round(prod5, 6),
            # 诊断：各位置 10 数字校准概率和（健康 ≈1.0；偏离大=映射失真，消费方可过滤）
            "cal_pos_sums": pos_sums,
            "cal_n_periods": self._meta.get("n_periods", 0),
        }

    # ── 状态/序列化 ─────────────────────────────────────────────────────
    def is_ready(self) -> bool:
        return bool(self._knots) and len(self._knots) == len(POSITIONS)

    def meta(self) -> dict[str, Any]:
        return dict(self._meta)

    def save(self, path: Path | str = DEFAULT_CALIB_PATH) -> bool:
        """json 原子写（复用 atomic_io）。"""
        try:
            from src.core.utils.atomic_io import atomic_write_json

            atomic_write_json(
                Path(path),
                {
                    "schema_version": "1.0",
                    "knots": self._knots,
                    "meta": self._meta,
                },
            )
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[calibration] 保存失败: {e!r}")
            return False

    @classmethod
    def load(
        cls, path: Path | str = DEFAULT_CALIB_PATH, max_age_days: float | None = 45.0
    ) -> "CalibrationMatrix | None":
        """读 json 重建（np.interp 推理，不依赖 sklearn）；缺失/损坏/过期返回 None。"""
        p = Path(path)
        if not p.exists():
            return None
        if max_age_days is not None:
            try:
                import time as _time

                age_days = (_time.time() - p.stat().st_mtime) / 86400.0
                if age_days > float(max_age_days):
                    logger.warning(
                        "[calibration] 校准矩阵已过期 %.1f 天 > %.1f 天，拒绝消费并回退原始概率: %s",
                        age_days,
                        float(max_age_days),
                        p,
                    )
                    return None
                if age_days > float(max_age_days) * 0.67:
                    logger.warning(
                        "[calibration] 校准矩阵接近过期 %.1f 天（阈值 %.1f 天），请安排重拟合: %s",
                        age_days,
                        float(max_age_days),
                        p,
                    )
            except OSError as _age_e:
                logger.warning(f"[calibration] 校准矩阵年龄检查失败(按可用处理): {_age_e!r}")
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            cm = cls()
            cm._knots = {
                pos: {
                    "x": [float(v) for v in kn["x"]],
                    "y": [float(v) for v in kn["y"]],
                }
                for pos, kn in (data.get("knots") or {}).items()
            }
            cm._meta = data.get("meta") or {"fitted": bool(cm._knots)}
            if not cm._knots:
                return None
            return cm
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as e:
            logger.warning(f"[calibration] 加载失败(返回 None，置信口径回退原始概率): {e}")
            return None


def _diagnostics(
    cm: "CalibrationMatrix", archive: dict[str, Any], min_periods: int = 30
) -> dict[str, Any]:
    """校准健康自检（描述性，不改任何映射与输出）。

    2026-12-13 P2-2 评估发现：``cal_top8_all5`` 用「五位置独立连乘」，实测 103 期
    预测均值 0.3872 而实际全中率仅 0.2524（OOS 43 期 0.3617 vs 0.2791），系统性过度
    自信；per-digit isotonic 本身的 ECE 则明显优于原始概率（0.0548→0.0251）。
    故保留映射、把失真量化进 ``meta.diag`` 并告警，供消费方改用 ``cal_top8_min_pos``。
    """
    confs: list[float] = []
    hits: list[int] = []
    joint_q: list[float] = []
    joint_hit: list[int] = []
    for rec in archive.values():
        try:
            if not (rec.get("reconciled") and rec.get("actual")):
                continue
            preds = rec.get("predictions") or {}
            fps = {p: (preds.get(p) or {}).get("fused_probs") or [] for p in POSITIONS}
            if not all(len(fps[p]) >= 10 for p in POSITIONS):
                continue
            for p in POSITIONS:
                cal = cm.calibrate_probs(p, fps[p])
                if cal is None:
                    continue
                y = int(rec["actual"][p])
                confs.append(max(cal))
                hits.append(1 if int(np.argmax(np.asarray(fps[p][:10], float))) == y else 0)
            conf = cm.period_confidence(fps)
            if conf:
                joint_q.append(float(conf["cal_top8_all5"]))
                joint_hit.append(
                    1
                    if all(
                        int(rec["actual"][p]) in np.argsort(-np.asarray(fps[p][:10], float))[:8].tolist()
                        for p in POSITIONS
                    )
                    else 0
                )
        except (KeyError, TypeError, ValueError):
            continue
    if len(joint_q) < min_periods or not confs:
        return {}
    confs_a = np.asarray(confs, float)
    hits_a = np.asarray(hits, float)
    edges = np.linspace(0.0, 1.0, 11)
    ece_num = 0.0
    for i in range(10):
        m = (confs_a >= edges[i]) & (confs_a <= edges[i + 1]) if i == 0 else (
            confs_a > edges[i]) & (confs_a <= edges[i + 1])
        if m.sum():
            ece_num += float(m.sum()) * abs(float(hits_a[m].mean()) - float(confs_a[m].mean()))
    diag = {
        "n_eval_periods": len(joint_q),
        "ece_top1_cal": round(ece_num / len(confs_a), 4),
        "joint_mean_q": round(float(np.mean(joint_q)), 4),
        "joint_hit": round(float(np.mean(joint_hit)), 4),
        "joint_overconf": round(float(np.mean(joint_q) - np.mean(joint_hit)), 4),
    }
    return diag


def _joint_coherence(
    cm: "CalibrationMatrix", archive: dict[str, Any], min_periods: int = 30
) -> dict[str, Any]:
    """联合覆盖相干性诊断（第三十六轮新增，只写 ``meta.joint_coherence``）。

    动机：``_diagnostics`` 只给出「过度自信总量」，无法回答「该修边际还是修依赖」。
    本函数把总量拆成 边际校准项 + 依赖项（恒等式见
    ``src/core/models/joint_hit_coherence.py`` 模块 docstring 第二节），并给出
    MEJ 校正后的联合估计、命中数分布 RPS 与命中指示 φ——全部是**描述性诊断**，
    不改变任何预测数值/排序/置信输出。
    """
    try:
        from src.core.models.joint_hit_coherence import POSITIONS as JC_POS
        from src.core.models.joint_hit_coherence import summarize
    except ImportError as e:  # 可选增强项：缺失即跳过，不影响重拟合
        logger.debug("[calibration] 相干性诊断跳过(import): %s", e)
        return {}

    q_rows: list[list[float]] = []
    hit_rows: list[list[int]] = []
    for rec in archive.values():
        try:
            if not (rec.get("reconciled") and rec.get("actual")):
                continue
            preds = rec.get("predictions") or {}
            fps = {p: (preds.get(p) or {}).get("fused_probs") or [] for p in JC_POS}
            if not all(len(fps[p]) >= 10 for p in JC_POS):
                continue
            q_row: list[float] = []
            hit_row: list[int] = []
            for p in JC_POS:
                cal = cm.calibrate_probs(p, fps[p])
                if cal is None:
                    q_row = []
                    break
                q_row.append(float(min(1.0, float(np.sort(np.asarray(cal, float))[-8:].sum()))))
                hit_row.append(
                    1
                    if int(rec["actual"][p])
                    in np.argsort(-np.asarray(fps[p][:10], float))[:8].tolist()
                    else 0
                )
            if not q_row:
                continue
            q_rows.append(q_row)
            hit_rows.append(hit_row)
        except (KeyError, TypeError, ValueError):
            continue
    if len(q_rows) < min_periods:
        return {}
    return summarize(q_rows, hit_rows)


def refit_default(
    archive_path: Path | str = _ARCHIVE_PATH,
    save_path: Path | str = DEFAULT_CALIB_PATH,
) -> dict[str, Any]:
    """从最新归档重拟合并落盘（日循环对账后自动调用）。

    仅在 5 位置全部拟合成功时覆盖旧文件，避免用残缺矩阵替换可用矩阵；
    任何失败都返回原因而不抛异常（调用方告警但不阻断主链）。
    背景：此前只有 ``python -m src.core.models.calibration_matrix`` 手动入口，
    日循环无人调用 ⇒ 矩阵 46.6 天未更新，触发 14 天 TTL 拒绝消费（P2-2）。
    """
    cm = CalibrationMatrix()
    try:
        ok = cm.fit_from_archive(archive_path)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[calibration] 重拟合异常(保留旧文件): {exc!r}")
        return {"ok": False, "reason": f"fit_exception: {exc!r}"}
    if not ok or not cm.is_ready():
        logger.warning(f"[calibration] 重拟合未就绪(保留旧文件): {cm.meta()}")
        return {"ok": False, "reason": "not_ready", "meta": cm.meta()}
    # 健康自检：量化期级连乘的过度自信（只写 meta，不改映射/输出）
    _arch: dict[str, Any] = {}
    try:
        _arch = json.loads(Path(archive_path).read_text(encoding="utf-8"))
        _arch = _arch.get("records", _arch)
        _diag = _diagnostics(cm, _arch)
        if _diag:
            cm._meta["diag"] = _diag
            if float(_diag.get("joint_overconf", 0.0)) > 0.10:
                logger.warning(
                    "[calibration] 期级 Top8 连乘过度自信 %.4f（预测 %.4f vs 实际 %.4f，n=%d）；"
                    "消费方应改用 cal_top8_min_pos",
                    _diag["joint_overconf"], _diag["joint_mean_q"], _diag["joint_hit"],
                    _diag["n_eval_periods"],
                )
    except Exception as _de:  # 诊断失败不影响重拟合落盘
        logger.debug("[calibration] 健康自检跳过: %s", _de)
    # 【第三十六轮】联合覆盖相干性诊断：把过度自信拆成「边际校准项 + 依赖项」
    try:
        if _arch:
            _joint = _joint_coherence(cm, _arch)
            if _joint:
                cm._meta["joint_coherence"] = _joint
    except Exception as _je:  # 诊断增强项失败同样不阻断落盘
        logger.debug("[calibration] 联合相干性诊断跳过: %s", _je)
    if not cm.save(save_path):
        return {"ok": False, "reason": "save_failed", "meta": cm.meta()}
    return {"ok": True, "meta": cm.meta(), "path": str(save_path)}


def load_default(max_age_days: float | None = None) -> CalibrationMatrix | None:
    """惰性加载默认路径校准矩阵（缺失/损坏/过期返回 None，调用方零侵入回退）。

    【第十轮 P2-2 2026-12-03】max_age_days=None 时从 artifact_freshness 配置解析
    TTL（默认 14 天；回滚开关 artifact_freshness.enabled=false → 旧 45 天）。
    显式传入数值仍以传入值为准。
    """
    if max_age_days is None:
        try:
            from src.core.evidence_guard import resolve_max_age_days

            max_age_days = resolve_max_age_days("calibration_matrix_max_age_days", 45.0)
        except Exception as _te:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[calibration] TTL 策略解析失败(回退 45 天): {_te!r}")
            max_age_days = 45.0
    return CalibrationMatrix.load(DEFAULT_CALIB_PATH, max_age_days=max_age_days)


if __name__ == "__main__":
    # CLI: 拟合并落盘（python -m src.core.models.calibration_matrix）
    import sys

    cm = CalibrationMatrix()
    ok = cm.fit_from_archive()
    print(json.dumps(cm.meta(), ensure_ascii=False, indent=2))
    if ok and cm.save():
        print(f"已保存: {DEFAULT_CALIB_PATH}")
        sys.exit(0)
    print("拟合未产出（样本不足或无位置通过）")
    sys.exit(1)
