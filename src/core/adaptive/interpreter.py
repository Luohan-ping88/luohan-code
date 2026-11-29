"""
模型解释器 (ModelInterpreter)  V11.0

提供「透明且可信」的可解释性输出：
  1. 特征归因：基学习器增益重要性(模型内禀) + 排列重要性(模型无关，轻量小样本)；
  2. 决策路径追踪：对 stacking 元学习器(LogisticRegression) 做
     coef × 元特征 的贡献分解，定位「哪个基学习器对哪个号码的输出 /
     一致性 / 不确定性」推动了最终预测，并生成自然语言决策路径；
  3. 多维分析：按位置、按语义特征组(奇偶/大小/质合/和值/跨度/冷热)、
     按时序聚合重要性；
  4. 输出结构化 JSON + 自包含 HTML 报告（含决策路径叙事与重要度条形图）。

所有步骤独立 try/except，部分失败不影响其余输出。
"""

from __future__ import annotations

import html
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
from pathlib import Path
from typing import Any

import numpy as np

from src.core.utils.logger import get_logger

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

_GROUP_KEYWORDS = [
    ("波动范围", ["gv_", "golden", "volatility", "volatility_range"]),
    ("奇偶", ["odd", "even", "parity"]),
    ("大小", ["big", "small", "large"]),
    ("质合", ["prime", "composite"]),
    ("和值", ["sum"]),
    ("跨度", ["span"]),
    ("冷热", ["hot", "cold", "occurrence", "occur", "freq"]),
    ("邻号", ["neighbor", "adjacent"]),
    ("重号", ["repeat", "dup"]),
    ("遗漏", ["miss", "omission", "absence"]),
    ("区间", ["zone", "section", "range"]),
    ("时序", ["lag", "trend", "roll", "ema", "slope", "diff", "recent"]),
]


class ModelInterpreter:
    """模型解释器。"""

    def __init__(
        self,
        sample_size: int = 500,
        n_repeats: int = 5,
        top_k: int = 8,
        enable_permutation: bool = True,
    ):
        self.sample_size = sample_size
        self.n_repeats = n_repeats
        self.top_k = top_k
        self.enable_permutation = enable_permutation

    # ------------------------------------------------------------------
    @staticmethod
    def _group_of(name: str) -> str:
        low = name.lower()
        for grp, kws in _GROUP_KEYWORDS:
            if any(k in low for k in kws):
                return grp
        return "其他"

    # ------------------------------------------------------------------
    def explain_position(
        self,
        predictor: Any,
        pos: str,
        X: np.ndarray,
        feature_cols: list[str],
        y: np.ndarray | None = None,
    ) -> dict[str, Any]:
        stacking = getattr(predictor, "stacking", {}).get(pos)
        if stacking is None:
            return {"position": pos, "available": False, "reason": "无 stacking 模型"}

        base_models = stacking.position_models.get(pos, {})
        meta = stacking.meta_models.get(pos)
        n_base = max(1, len(base_models))

        out: dict[str, Any] = {"position": pos, "available": True, "n_base": n_base}

        # 1) 基学习器内禀重要性
        base_imp: dict[str, float] = {}
        for name, model in base_models.items():
            try:
                fi = getattr(model, "feature_importances_", None)
                if fi is not None and len(fi) == len(feature_cols):
                    for f, v in zip(feature_cols, fi):
                        base_imp[f] = base_imp.get(f, 0.0) + float(v)
            except Exception:
                logger.warning('[silent-except] src/core/adaptive/interpreter.py:L95 in explain_position: Exception 异常被静默吞掉，已留痕', exc_info=True)
                continue
        if base_imp:
            s = sum(base_imp.values()) or 1.0
            base_imp = {k: v / s for k, v in base_imp.items()}
        out["base_importance"] = base_imp
        out["top_features"] = sorted(base_imp.items(), key=lambda x: -x[1])[: self.top_k]

        # 2) 决策路径（元学习器贡献分解）
        out["decision_path"] = self._decision_path(
            stacking, base_models, meta, n_base, X, feature_cols
        )

        # 3) 排列重要性（轻量、小样本、限时）
        if self.enable_permutation and y is not None and len(y) > 0:
            _enable_extra = True
            if hasattr(stacking, "meta_config"):
                _enable_extra = bool(stacking.meta_config.get("enable_meta_features", True))
            out["permutation_importance"] = self._permutation_importance(
                base_models, meta, X, y, feature_cols, n_base, enable_extra=_enable_extra
            )
            out["group_importance"] = self._group_importance(out["permutation_importance"])
        else:
            out["group_importance"] = self._group_importance(base_imp)

        return out

    # ------------------------------------------------------------------
    def _decision_path(
        self, stacking, base_models, meta, n_base, X, feature_cols
    ) -> dict[str, Any]:
        try:
            X = np.asarray(X, dtype=float)
            # 元特征是否启用「增强」需与训练时一致（否则维度不匹配）
            enable_extra = True
            if hasattr(stacking, "meta_config"):
                enable_extra = bool(stacking.meta_config.get("enable_meta_features", True))
            # 取代表性样本（最新一期，特征最完整，用于解释当前预测）
            x_row = X[-1:]
            raw = np.zeros((1, n_base * 10))
            base_names = list(base_models.keys())
            for b_idx, (name, model) in enumerate(base_models.items()):
                p = model.predict_proba(x_row)[0]
                classes = model.classes_
                for ci, c in enumerate(classes):
                    if 0 <= int(c) <= 9:
                        raw[0, b_idx * 10 + int(c)] = p[ci]

            enhanced = (
                stacking._compute_enhanced_meta_features(raw, n_base, n_classes=10)[0]
                if enable_extra
                else raw[0]
            )
            if meta is None or not hasattr(meta, "coef_"):
                return {"error": "元学习器无 coef_"}
            coef = np.asarray(meta.coef_)  # (n_classes, n_meta)
            contrib = coef * enhanced  # (n_classes, n_meta)

            # 用元学习器对 raw 做完整预测，得到 top 类
            try:
                meta_X = (
                    stacking._compute_enhanced_meta_features(raw, n_base, n_classes=10)
                    if enable_extra
                    else raw
                )
                logits = (
                    meta.decision_function(meta_X)[0]
                    if hasattr(meta, "decision_function")
                    else (coef @ enhanced + getattr(meta, "intercept_", 0))
                )
                top_class = int(np.argmax(logits))
            except Exception:  # 边界统一捕获全部异常（兜底）
                top_class = int(np.argmax(contrib.sum(axis=1)))

            class_contribs = contrib[top_class]
            order = np.argsort(-np.abs(class_contribs))[: self.top_k]
            contributions = []
            for idx in order:
                idx = int(idx)
                meaning = self._meta_feature_meaning(idx, n_base, base_names)
                contributions.append(
                    {
                        "meta_feature_index": idx,
                        "meaning": meaning,
                        "weight": round(float(class_contribs[idx]), 5),
                    }
                )

            # 自然语言决策路径
            narrative = self._build_narrative(top_class, contributions, base_names)
            return {
                "top_class": top_class,
                "n_meta_features": int(enhanced.shape[0]),
                "contributions": contributions,
                "narrative": narrative,
            }
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[Interpreter] 决策路径追踪失败(忽略): {exc}")
            return {"error": str(exc)}

    @staticmethod
    def _meta_feature_meaning(idx: int, n_base: int, base_names: list[str]) -> str:
        base_block = n_base * 10
        if idx < base_block:
            b = idx // 10
            d = idx % 10
            bn = base_names[b] if b < len(base_names) else f"base{b}"
            return f"基学习器[{bn}]对号码 {d} 的输出概率"
        if idx < base_block + 10:
            return f"各基学习器对号码 {idx - base_block} 预测概率的标准差(分歧度)"
        if idx == base_block + 10:
            return "预测熵(整体不确定性)"
        if idx == base_block + 11:
            return "基学习器一致性(agreement)"
        if idx == base_block + 12:
            return "基学习器两两相关性均值"
        return f"元特征#{idx}"

    @staticmethod
    def _build_narrative(top_class: int, contributions: list[dict], base_names) -> str:
        parts = []
        for c in contributions[:3]:
            direction = "推高" if c["weight"] > 0 else "压低"
            parts.append(f"{c['meaning']}({direction}, 权重={c['weight']:+.3f})")
        if not parts:
            return "决策路径信息不足。"
        return (
            f"模型对号码 {top_class} 给出最高置信度，主要由："
            + "；".join(parts)
            + "。整体决策由基学习器概率输出与一致性指标共同决定。"
        )

    # ------------------------------------------------------------------
    def _permutation_importance(
        self, base_models, meta, X, y, feature_cols, n_base, enable_extra: bool = True
    ) -> dict[str, float]:
        try:
            from sklearn.inspection import permutation_importance  # type: ignore
            from sklearn.metrics import accuracy_score  # type: ignore

            ys_all = np.asarray(y, dtype=float)
            valid = np.where(~np.isnan(ys_all))[0]
            if valid.size == 0:
                return {}
            n = min(self.sample_size, valid.size)
            idx = np.linspace(0, valid.size - 1, n, dtype=int)
            idx = valid[idx]
            Xs, ys = X[idx], ys_all[idx]

            class _Wrap:
                def __init__(self, bm, mt, nb, fm, enable_extra):
                    self.bm, self.mt, self.nb, self.fm = bm, mt, nb, fm
                    self.enable_extra = enable_extra

                # permutation_importance 要求 estimator 实现 fit（仅占位，不训练）
                def fit(self, Xp, yp=None):
                    return self

                def predict(self, Xp):
                    raw = np.zeros((len(Xp), self.nb * 10))
                    for b_idx, (_, model) in enumerate(self.bm.items()):
                        p = model.predict_proba(Xp)
                        classes = model.classes_
                        for ci, c in enumerate(classes):
                            if 0 <= int(c) <= 9:
                                raw[:, b_idx * 10 + int(c)] = p[:, ci]
                    meta_X = (
                        self.fm._compute_enhanced_meta_features(raw, self.nb, n_classes=10)
                        if self.enable_extra
                        else raw
                    )
                    return self.mt.predict(meta_X)

            wrap = _Wrap(base_models, meta, n_base, _StackingRef(base_models, n_base), enable_extra)

            r = permutation_importance(
                wrap,
                Xs,
                ys,
                n_repeats=self.n_repeats,
                random_state=42,
                n_jobs=1,
                scoring=lambda est, Xv, yv: accuracy_score(yv, est.predict(Xv)),
            )
            imp = {f: float(v) for f, v in zip(feature_cols, r.importances_mean)}
            s = sum(abs(v) for v in imp.values()) or 1.0
            return {k: v / s for k, v in imp.items()}
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[Interpreter] 排列重要性失败(忽略): {exc}")
            return {}

    def _group_importance(self, imp: dict[str, float]) -> dict[str, float]:
        groups: dict[str, float] = {}
        for f, v in imp.items():
            g = self._group_of(f)
            groups[g] = groups.get(g, 0.0) + abs(v)
        total = sum(groups.values()) or 1.0
        return {k: round(v / total, 4) for k, v in sorted(groups.items(), key=lambda x: -x[1])}


class _StackingRef:
    """用于排列重要性内部重建元特征的轻量引用（捕获 base_models 与 n_base）。"""

    def __init__(self, base_models, n_base):
        self._bm = base_models
        self._nb = n_base

    def _compute_enhanced_meta_features(self, raw, n_base, n_classes=10):
        from src.core.models.enhanced_predictor import StackingEnsemble

        return StackingEnsemble._compute_enhanced_meta_features(raw, n_base, n_classes)


# ----------------------------------------------------------------------
#  HTML 渲染
# ----------------------------------------------------------------------
def render_interpret_html(report: dict[str, Any], path: Path) -> Path:
    """将解释报告渲染为自包含 HTML。"""
    pos_blocks = []
    for pos, pdata in report.get("positions", {}).items():
        if not pdata.get("available"):
            pos_blocks.append(f"<h3>位置 {pos}</h3><p>无可用模型</p>")
            continue
        top_feats = "".join(
            f"<li>{html.escape(str(f))}: {v:.4f}</li>" for f, v in pdata.get("top_features", [])[:8]
        )
        dp = pdata.get("decision_path", {})
        narrative = html.escape(dp.get("narrative", "—"))
        contribs = "".join(
            f"<li>{html.escape(c['meaning'])} → 权重 {c['weight']:+.4f}</li>"
            for c in dp.get("contributions", [])[:5]
        )
        gi = "".join(
            f"<li>{html.escape(g)}: {v:.3f}</li>"
            for g, v in pdata.get("group_importance", {}).items()
        )
        # 重要度条形图
        imp = pdata.get("permutation_importance") or dict(pdata.get("base_importance", {}))
        bars = _bars(imp, pdata.get("top_features", []))
        pos_blocks.append(f"""
        <div class="pos">
          <h3>位置 {pos}</h3>
          <div class="card">
            <h4>决策路径（目标号码 {dp.get('top_class','?')}）</h4>
            <p class="narrative">{narrative}</p>
            <details><summary>贡献分解 Top</summary><ul>{contribs}</ul></details>
          </div>
          <div class="card"><h4>特征重要度</h4>{bars}</div>
          <div class="card two">
            <div><h4>Top 特征</h4><ul>{top_feats}</ul></div>
            <div><h4>语义组重要度</h4><ul>{gi}</ul></div>
          </div>
        </div>""")

    html_doc = f"""<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<title>PL5 模型解释报告 {report.get('cycle','')}</title>
<style>
 body{{font-family:-apple-system,'Segoe UI',sans-serif;background:#f6f8fb;color:#1c2733;margin:0;padding:24px}}
 h1{{color:#16324f}} h3{{color:#1f4e79;border-bottom:2px solid #cfe0f5;padding-bottom:6px}}
 .pos{{margin:18px 0;background:#fff;border-radius:12px;padding:16px;box-shadow:0 1px 4px rgba(0,0,0,.08)}}
 .card{{background:#fbfdff;border:1px solid #e3edf7;border-radius:10px;padding:12px;margin:10px 0}}
 .card.two{{display:flex;gap:16px}}.card.two>div{{flex:1}}
 .narrative{{background:#eef6ff;padding:10px;border-radius:8px;line-height:1.6}}
 .bar{{display:flex;align-items:center;margin:3px 0;font-size:13px}}
 .bar .nm{{width:180px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
 .bar .track{{flex:1;background:#eef;height:14px;border-radius:7px;overflow:hidden}}
 .bar .fill{{height:100%;background:linear-gradient(90deg,#4a90e2,#16324f)}}
 ul{{margin:6px 0;padding-left:20px}} li{{margin:2px 0}}
 .summary{{background:#16324f;color:#fff;padding:14px;border-radius:10px}}
</style></head><body>
<h1>PL5 模型解释与决策路径报告</h1>
<div class="summary">周期 {html.escape(str(report.get('cycle','')))} ｜ 漂移等级 {html.escape(str(report.get('drift_level','')))} ｜
学习模式 {html.escape(str(report.get('learning_mode','')))} ｜ 策略 {html.escape(str(report.get('strategy','')))}</div>
{''.join(pos_blocks)}
</body></html>"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html_doc, encoding="utf-8")
    return path


def _bars(imp: dict[str, float], top_feats) -> str:
    if not imp:
        return "<p>无</p>"
    items = sorted(imp.items(), key=lambda x: -abs(x[1]))[:10]
    mx = max((abs(v) for _, v in items), default=1.0) or 1.0
    rows = []
    for f, v in items:
        pct = max(2, int(abs(v) / mx * 100))
        rows.append(
            f'<div class="bar"><div class="nm">{html.escape(str(f))}</div>'
            f'<div class="track"><div class="fill" style="width:{pct}%"></div></div></div>'
        )
    return "".join(rows)
