"""
PL5 知识图谱（属性图）最小可用原型  v0.1
================================================
客户需求：真正的属性图知识库（节点 + 边），支撑四大能力：
  ① 闭环知识积累   Prediction -> HitRecord -> FEEDBACK_TO -> Model 全链路落图
  ② 关系发现归因   模型×位置命中率矩阵 / 高命中率模式 / 漂移×策略切换关联
  ③ 策略推理推荐   按数据分布相似度查历史最优策略 (PERFORMED_AT + SIMILAR_TO)
  ④ 可解释性审计   给定 prediction_id 遍历 9 步决策路径

设计约束（8GB 内存安全）：
  - 持久化用 SQLite 属性图（nodes / edges 表 + properties JSON 列），查询走 SQL。
  - 遍历只在「相关子图」上进行（NetworkX 可选；本实现用自写 BFS，零额外依赖）。
  - 禁全图常驻内存：df 仅摄取时一次性载入，图对象即 SQLite 文件。
  - 本模块为独立组件，不被日循环 import，不破坏现有 pipeline。

落盘：F:/PL5/knowledge_graph/graph.db
"""

from __future__ import annotations

import json
import logging
import math
import os
import sqlite3

from src.core.utils.time_utils import now_utc8

# 【C-19/M-61 修复 2026-09-07】本模块原用 print 输出运行信息，
# 生产环境（无 stdout 捕获）可观测性完全丧失。统一改为模块级 logger。
logger = logging.getLogger("PL5.src.core.knowledge_graph")

# ---- 路径 ----
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODELS_DIR = os.path.join(ROOT, "models")
LOGS_DIR = os.path.join(ROOT, "logs")
DATA_PROC = os.path.join(ROOT, "data", "processed", "pl5_processed.csv")
KG_DIR = os.path.join(ROOT, "knowledge_graph")
DB_PATH = os.path.join(KG_DIR, "graph.db")

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def _now() -> str:
    return now_utc8().isoformat()


def _js(obj) -> str:
    """安全 JSON 序列化（转换 numpy 类型）。"""

    def default(o):
        try:
            import numpy as np

            if isinstance(o, np.integer):
                return int(o)
            if isinstance(o, np.floating):
                return float(o)
            if isinstance(o, np.ndarray):
                return o.tolist()
        except Exception as e:
            logger.warning(f"[knowledge_graph.py] 静默异常已留痕: {e!r}", exc_info=True)
        return str(o)

    return json.dumps(obj, ensure_ascii=False, default=default)


def _unjs(s):
    if s is None:
        return None
    return json.loads(s)


def _cosine(a, b):
    if not a or not b:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


# ---------------------------------------------------------------------------
# 知识图谱存储
# ---------------------------------------------------------------------------
class KnowledgeGraph:
    def __init__(self, db_path: str = DB_PATH):
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self.db = sqlite3.connect(db_path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self._ensure_schema()

    def _ensure_schema(self):
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS nodes (
                id TEXT PRIMARY KEY,
                type TEXT NOT NULL,
                properties TEXT,
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS edges (
                id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                target TEXT NOT NULL,
                type TEXT NOT NULL,
                properties TEXT,
                created_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_nodes_type ON nodes(type);
            CREATE INDEX IF NOT EXISTS idx_edges_source ON edges(source);
            CREATE INDEX IF NOT EXISTS idx_edges_target ON edges(target);
            CREATE INDEX IF NOT EXISTS idx_edges_type ON edges(type);
            """)
        self.db.commit()

    # ---- 写 ----
    def add_node(self, ntype: str, props: dict, node_id: str | None = None) -> str:  # 需人工确认（隐式 Optional）
        node_id = node_id or f"{ntype}:{props.get('key', _now())}"
        self.db.execute(
            "INSERT OR REPLACE INTO nodes(id, type, properties, created_at) VALUES(?,?,?,?)",
            (node_id, ntype, _js(props), _now()),
        )
        return node_id

    def add_edge(self, source: str, target: str, etype: str, props: dict | None = None) -> str:  # 需人工确认（隐式 Optional）
        eid = f"e::{source}|{etype}|{target}"
        self.db.execute(
            "INSERT OR IGNORE INTO edges(id, source, target, type, properties, created_at) VALUES(?,?,?,?,?,?)",
            (eid, source, target, etype, _js(props or {}), _now()),
        )
        return eid

    def commit(self):
        self.db.commit()

    # ---- 读 ----
    def get_node(self, node_id: str):
        row = self.db.execute(
            "SELECT id,type,properties FROM nodes WHERE id=?", (node_id,)
        ).fetchone()
        if not row:
            return None
        return {"id": row[0], "type": row[1], "props": _unjs(row[2])}

    def nodes_of(self, ntype: str):
        for row in self.db.execute("SELECT id,type,properties FROM nodes WHERE type=?", (ntype,)):
            yield {"id": row[0], "type": row[1], "props": _unjs(row[2])}

    def edges(self, source=None, target=None, etype=None):
        clauses, params = [], []
        if source is not None:
            clauses.append("source=?")
            params.append(source)
        if target is not None:
            clauses.append("target=?")
            params.append(target)
        if etype is not None:
            clauses.append("type=?")
            params.append(etype)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        for row in self.db.execute(
            f"SELECT id,source,target,type,properties FROM edges{where}", params  # nosec B608 -- where 子句仅由硬编码 "col=?" 片段拼成，值经 params 参数化，无注入面
        ):
            yield {
                "id": row[0],
                "source": row[1],
                "target": row[2],
                "type": row[3],
                "props": _unjs(row[4]),
            }

    def neighbors(self, node_id: str, etype=None, direction="both"):
        """返回相邻节点（轻量子图，不载入全图）。"""
        res = []
        if direction in ("out", "both"):
            for e in self.edges(source=node_id, etype=etype):
                n = self.get_node(e["target"])
                if n:
                    res.append((e, n))
        if direction in ("in", "both"):
            for e in self.edges(target=node_id, etype=etype):
                n = self.get_node(e["source"])
                if n:
                    res.append((e, n))
        return res

    def rebuild(self):
        self.db.executescript("DROP TABLE IF EXISTS nodes; DROP TABLE IF EXISTS edges;")
        self._ensure_schema()

    def close(self):
        self.db.commit()
        self.db.close()

    # =======================================================================
    # 摄取（从现有 artifacts，增量派生；rebuild 即全量重算）
    # =======================================================================
    def ingest(self, verbose: bool = True):
        self.rebuild()
        df = self._load_draws_df()
        self._ingest_draws(df)
        self._ingest_strategies_and_models()
        self._ingest_contexts(df)
        self._ingest_predictions_final()
        self._ingest_predictions_archive(df)
        self._ingest_drifts()
        self._ingest_patterns()
        self._ingest_suggestions()
        # 外部『科研平台技术集合』技术报告 ingestion（2026-09-10 新增，Intent G）。
        # 纯增量、安全 no-op：目录缺失/空时直接返回，不动既有摄取与生产日循环。
        self._ingest_tech_collection()
        self.commit()
        if verbose:
            nn = self.db.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
            ne = self.db.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
            logger.info(f"[KG] 摄取完成：nodes={nn} edges={ne} -> {DB_PATH}")

    def _load_draws_df(self):
        import pandas as pd

        df = pd.read_csv(DATA_PROC)
        # 统一 period 为字符串
        df["period"] = df["period"].astype(str)
        return df

    def _ingest_draws(self, df):
        """Draw 节点（开奖真值）。"""
        for _, r in df.iterrows():
            period = str(r["period"])
            digits = {p: int(r[p]) for p in POSITIONS}
            self.add_node(
                "Draw",
                {"key": period, "period": period, "date": str(r.get("date", "")), "digits": digits},
                node_id=f"draw:{period}",
            )

    def _load_json(self, path):
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:  # 边界统一捕获全部异常（兜底）
            return None

    def _ingest_strategies_and_models(self):
        evals = self._load_json(os.path.join(MODELS_DIR, "strategy_evaluation_history.json")) or []
        combo = self._load_json(os.path.join(MODELS_DIR, "strategy_combo_weights.json")) or {}
        best_winner = {}  # strategy -> best win_rate
        model_seen = set()
        for ev in evals:
            strategies = ev.get("strategies", {}) or {}
            best = ev.get("best_strategy", {}) or {}
            best_name = best.get("name")
            if best_name:
                best_winner[best_name] = max(
                    best_winner.get(best_name, 0.0), float(best.get("score", 0.0))
                )
            for sname, scfg in strategies.items():
                cfg = scfg.get("strategy_config", {}) if isinstance(scfg, dict) else {}
                mw = cfg.get("model_weights", {}) or {}
                sid = f"strategy:{sname}"
                self.add_node(
                    "Strategy",
                    {
                        "key": sname,
                        "name": sname,
                        "description": cfg.get("description", ""),
                        "model_weights": mw,
                        "win_rate": best_winner.get(sname, 0.0),
                        "is_best_in_eval": (sname == best_name),
                    },
                    node_id=sid,
                )
                for m, w in mw.items():
                    if m not in model_seen:
                        model_seen.add(m)
                        self.add_node(
                            "Model", {"key": m, "type": m, "version": "live"}, node_id=f"model:{m}"
                        )
        # combo_weights 作为策略融合权重的附注
        if combo.get("weights"):
            self.add_node(
                "StrategyCombo",
                {
                    "key": "combo",
                    "weights": combo["weights"],
                    "updated_at": combo.get("updated_at"),
                },
                node_id="strategycombo:main",
            )
        # 补落成已知策略节点（adaptor known_strategies / combo 键），避免 FEEDBACK_TO/TRIGGERED 悬空
        adaptor = self._load_json(os.path.join(MODELS_DIR, "strategy_adaptor_state.json")) or {}
        perf = adaptor.get("performance", {}) or {}
        for name in adaptor.get("known_strategies", []) or []:
            if self.get_node(f"strategy:{name}"):
                continue
            arr = perf.get(name)
            wr = (sum(arr) / len(arr)) if isinstance(arr, list) and arr else 0.0
            self.add_node(
                "Strategy",
                {"key": name, "name": name, "win_rate": round(wr, 4), "from_adaptor": True},
                node_id=f"strategy:{name}",
            )
        for name in combo.get("weights") or {}:
            if not self.get_node(f"strategy:{name}"):
                self.add_node(
                    "Strategy",
                    {"key": name, "name": name, "win_rate": 0.0, "from_combo": True},
                    node_id=f"strategy:{name}",
                )

    def _ingest_contexts(self, df):
        """Context = 数据分布窗口（来自各次回测），支撑 SIMILAR_TO + PERFORMED_AT。"""
        evals = self._load_json(os.path.join(MODELS_DIR, "strategy_evaluation_history.json")) or []
        evals = sorted(evals, key=lambda e: e.get("timestamp", ""))
        total = len(df)
        ctx_nodes = []
        for i, ev in enumerate(evals):
            tw = int(ev.get("test_window", 20))
            start = max(0, total - (len(evals) - i) * tw)
            window = df.iloc[start : start + tw]
            vec = self._dist_vector(window)
            best = ev.get("best_strategy", {}) or {}
            bname = best.get("name")
            cid = f"context:eval_{i}"
            cprops = {
                "key": f"eval_{i}",
                "eval_timestamp": ev.get("timestamp"),
                "window_start_period": str(window.iloc[0]["period"]) if len(window) else "",
                "window_end_period": str(window.iloc[-1]["period"]) if len(window) else "",
                "best_strategy": bname,
                "best_win_rate": float(best.get("score", 0.0)),
                "dist": vec,
            }
            self.add_node("Context", cprops, node_id=cid)
            ctx_nodes.append((cid, vec, bname, float(best.get("score", 0.0))))
            if bname:
                self.add_edge(
                    f"strategy:{bname}",
                    cid,
                    "PERFORMED_AT",
                    {"win_rate": float(best.get("score", 0.0))},
                )
        # SIMILAR_TO：基于分布余弦相似度
        for a in range(len(ctx_nodes)):
            for b in range(a + 1, len(ctx_nodes)):
                ca, va, _, _ = ctx_nodes[a]
                cb, vb, _, _ = ctx_nodes[b]
                sim = _cosine(va, vb)
                if sim >= 0.95:
                    self.add_edge(ca, cb, "SIMILAR_TO", {"similarity": round(sim, 4)})
                    self.add_edge(cb, ca, "SIMILAR_TO", {"similarity": round(sim, 4)})
        return ctx_nodes

    @staticmethod
    def _dist_vector(window_df) -> list:
        """5 位 × 10 数字 = 50 维归一化频率向量。"""
        vec = [0.0] * 50
        n = max(1, len(window_df))
        for _, r in window_df.iterrows():
            for pi, p in enumerate(POSITIONS):
                d = int(r[p]) if p in r else 0
                vec[pi * 10 + d] += 1.0
        return [v / n for v in vec]

    def _ingest_predictions_final(self):
        fp = self._load_json(os.path.join(LOGS_DIR, "final_prediction.json"))
        if not fp:
            return
        next_period = str(fp.get("next_period", ""))
        preds = fp.get("predictions", {}) or {}
        # 关联最新回测的最优策略
        evals = self._load_json(os.path.join(MODELS_DIR, "strategy_evaluation_history.json")) or []
        best_name = (evals[-1].get("best_strategy", {}) or {}).get("name") if evals else None
        pred_id = f"pred:{next_period}"
        self.add_node(
            "Prediction",
            {
                "key": next_period,
                "period": next_period,
                "source": "final",
                "top_k": {p: (preds.get(p, {}).get("top_k") or []) for p in POSITIONS},
                "strategy": best_name,
            },
            node_id=pred_id,
        )
        # PREDICTS -> Draw（若已开奖）
        draw_id = f"draw:{next_period}"
        if self.get_node(draw_id):
            self.add_edge(pred_id, draw_id, "PREDICTS", {})
        # GENERATED_BY -> Strategy
        if best_name:
            self.add_edge(pred_id, f"strategy:{best_name}", "GENERATED_BY", {})
            # USED -> Model（权重来自该策略 model_weights）
            strat = self.get_node(f"strategy:{best_name}")
            if strat:
                for m, w in (strat["props"].get("model_weights") or {}).items():
                    self.add_edge(pred_id, f"model:{m}", "USED", {"weight": float(w)})

    def _ingest_predictions_archive(self, df):
        """Prediction + HitRecord + FEEDBACK_TO（闭环核心）。

        主源：data/archive/prediction_archive.json —— 含**真实**逐期 predictions.top_k /
        actual / hits，且 predictions[pos].weights_used 是**真实**逐位模型融合权重。
        → 据此构建真实 USED 边 + 按权重比例的模型×位置命中率归因 + 真实 FEEDBACK_TO→Model，
          无需 proxy。仅当归档缺失时回退到 verified_predictions.json。
        """
        archive = self._load_json(os.path.join(ROOT, "data", "archive", "prediction_archive.json"))
        if archive:
            records = list(archive.values())
            using_archive = True
        else:
            records = self._load_json(os.path.join(LOGS_DIR, "verified_predictions.json")) or []
            using_archive = False
        # 仅高层 Strategy 未逐期落库（归档无 strategy 字段）→ GENERATED_BY 用活跃策略代理(标注)
        adaptor = self._load_json(os.path.join(MODELS_DIR, "strategy_adaptor_state.json")) or {}
        ctx_best = adaptor.get("context_best", {}) or {}
        active_strategy = next(iter(ctx_best.values()), None) if ctx_best else None
        for rec in records:
            period = str(rec.get("period", ""))
            pred_id = f"pred:{period}"
            if using_archive:
                preds = rec.get("predictions", {}) or {}
                top_k = {p: (preds.get(p, {}).get("top_k") or []) for p in POSITIONS}
                actual = rec.get("actual") or {}
                hits = rec.get("hits", {}) or {}
                src = rec.get("source", "archive")
                # 真实逐期策略(预测时写入归档)；缺失则回退代理
                rec_strategy = rec.get("strategy")
            else:
                top_k = {}
                actual = {p: int(rec.get(p, -1)) for p in POSITIONS}
                top8 = rec.get("top8", {}) or {}
                hits = {p: {"top8": top8.get(p, 0), "top3": top8.get(p, 0)} for p in POSITIONS}
                src = "verified"
                rec_strategy = None
            self.add_node(
                "Prediction",
                {
                    "key": period,
                    "period": period,
                    "source": src,
                    "top_k": top_k,
                    "strategy": rec_strategy or active_strategy,
                },
                node_id=pred_id,
            )
            # 真实模型融合权重 → 真实 USED 边 + 记录每位所用模型(供 FEEDBACK_TO)
            models_for_pos = {p: [] for p in POSITIONS}
            if using_archive:
                for pos in POSITIONS:
                    wu = (preds.get(pos, {}) or {}).get("weights_used") or {}
                    for m, w in wu.items():
                        if not self.get_node(f"model:{m}"):
                            self.add_node(
                                "Model",
                                {"key": m, "type": m, "version": "live"},
                                node_id=f"model:{m}",
                            )
                        self.add_edge(
                            pred_id, f"model:{m}", "USED", {"weight": float(w), "position": pos}
                        )
                        models_for_pos[pos].append((m, float(w)))
            # 高层策略：归档有真实 strategy → 真实 GENERATED_BY；否则用活跃策略代理(标注)
            gen_strategy = rec_strategy or active_strategy
            if gen_strategy:
                self.add_edge(
                    pred_id,
                    f"strategy:{gen_strategy}",
                    "GENERATED_BY",
                    {} if rec_strategy else {"proxy": True},
                )
            draw_id = f"draw:{period}"
            if self.get_node(draw_id):
                self.add_edge(pred_id, draw_id, "PREDICTS", {})
            if not hits:
                continue
            for pos in POSITIONS:
                h = hits.get(pos, {}) or {}
                hit_id = f"hit:{period}:{pos}"
                is_top8 = float(h.get("top8", 0)) >= 1.0
                is_top3 = float(h.get("top3", 0)) >= 1.0
                act = actual.get(pos)
                self.add_node(
                    "HitRecord",
                    {
                        "key": f"{period}:{pos}",
                        "period": period,
                        "position": pos,
                        "is_hit_top8": is_top8,
                        "is_hit_top1": is_top3,
                        "actual_digit": (int(act) if isinstance(act, (int, float)) else act),
                    },
                    node_id=hit_id,
                )
                self.add_edge(pred_id, hit_id, "HAS_HIT", {})
                if self.get_node(draw_id):
                    self.add_edge(draw_id, hit_id, "VERIFIED_BY", {})
                # 真实闭环：HitRecord -> FEEDBACK_TO -> 所用 Model(s)，gain 按权重比例
                for m, w in models_for_pos[pos]:
                    model_top_k = (
                        (preds.get(pos, {}) or {}).get("model_top_k", {}) if using_archive else {}
                    )
                    model_digits = model_top_k.get(m, []) if isinstance(model_top_k, dict) else []
                    model_top3_hit = bool(act in model_digits[:3]) if act is not None else False
                    model_top8_hit = bool(act in model_digits[:8]) if act is not None else False
                    self.add_edge(
                        hit_id,
                        f"model:{m}",
                        "FEEDBACK_TO",
                        {
                            "weight": w,
                            "gain": (1.0 if model_top8_hit else 0.0),
                            "model_top3_hit": model_top3_hit,
                            "model_top8_hit": model_top8_hit,
                        },
                    )

    def _ingest_drifts(self):
        """Drift 节点（来自 feedback_learning_history 的 strategy_issues）。"""
        fh = self._load_json(os.path.join(MODELS_DIR, "feedback_learning_history.json")) or []
        for entry in fh:
            ts = entry.get("timestamp", "")
            for issue in entry.get("strategy_issues", []) or []:
                cat = issue.get("category", "unknown")
                sev = issue.get("severity", "low")
                did = f"drift:{ts}:{cat}"
                self.add_node(
                    "Drift",
                    {
                        "key": f"{ts}:{cat}",
                        "timestamp": ts,
                        "category": cat,
                        "severity": sev,
                        "description": issue.get("description", ""),
                    },
                    node_id=did,
                )
                # 简化：TRIGGERED 到最新最优策略
                # 【2026-09-11 F1】源数据 strategy_issues 无目标策略字段，无法推断 -> 跳过建边
                # （历史行为：本分支自 09-08 起因 _tgt 未定义每夜抛 NameError，
                #   导致 ingest() 在 commit() 前中断、graph.db 归零。修复后本类边仍不生成，
                #   capability2.drift_strategy_switch 维持空数组，与故障期一致，非回归。）
                # 扩展点：若数据侧后续补充目标策略字段，在此恢复 add_edge 建边逻辑。

    def _ingest_patterns(self):
        """高命中率模式：verified_predictions 中逐位 top8 命中率。"""
        vp = self._load_json(os.path.join(LOGS_DIR, "verified_predictions.json")) or []
        cnt = {p: [0, 0] for p in POSITIONS}  # [hit, total]
        for entry in vp:
            top8 = entry.get("top8", {}) or {}
            for p in POSITIONS:
                cnt[p][1] += 1
                if float(top8.get(p, 0)) >= 1.0:
                    cnt[p][0] += 1
        for p in POSITIONS:
            total = cnt[p][1]
            if total == 0:
                continue
            rate = cnt[p][0] / total
            self.add_node(
                "Pattern",
                {
                    "key": f"high_top8_hit:{p}",
                    "position": p,
                    "pattern": f"top8_hit_on_{p}",
                    "hit_rate": round(rate, 4),
                    "sample_size": total,
                    "high": rate >= 0.9,
                },
                node_id=f"pattern:high_top8_hit:{p}",
            )

    def _ingest_suggestions(self):
        sh = self._load_json(os.path.join(MODELS_DIR, "suggestion_history.json")) or []
        for s in sh:
            sid = f"suggestion:{s.get('id', s.get('timestamp', ''))}"
            self.add_node(
                "Suggestion",
                {
                    "key": s.get("id"),
                    "timestamp": s.get("timestamp"),
                    "category": s.get("category"),
                    "priority": s.get("priority"),
                    "title": s.get("title"),
                    "status": s.get("status"),
                    "parameter": s.get("parameter"),
                },
                node_id=sid,
            )
            # SUGGESTS -> 相关策略（按 category 近似匹配策略名）
            cat = (s.get("category") or "").lower()
            for strat in self.nodes_of("Strategy"):
                if cat and cat in (strat["props"].get("name", "").lower()):
                    self.add_edge(sid, strat["id"], "SUGGESTS", {})
                    break

    # -----------------------------------------------------------------------
    # 外部『科研平台技术集合』技术报告 ingestion（2026-09-10，Intent G）
    # 纯增量、安全 no-op：目录缺失/空时直接返回，不影响既有摄取与生产日循环。
    # 实际落图逻辑在 src/core/knowledge_graph_tech_collection.py；
    # 每个指标以 node_id = "tech_indicator:<knowledge_point>" 落点，
    # 使「按知识点取指标」成为 O(1) 主键直查，避免全图扫描。
    # -----------------------------------------------------------------------
    def _ingest_tech_collection(self):
        tc_dir = os.path.join(ROOT, "data", "tech_collection")
        if not os.path.isdir(tc_dir):
            return
        try:
            import glob

            files = glob.glob(os.path.join(tc_dir, "*.json"))
        except Exception:
            return
        if not files:
            return
        from src.core.knowledge_graph_tech_collection import ingest_tech_collection_dir

        try:
            ingest_tech_collection_dir(self, tc_dir)
        except Exception as e:
            logger.warning(f"[KG] 技术集合摄取跳过（{e!r}）", exc_info=True)

    def get_tech_indicator(self, knowledge_point: str):
        """O(1) 主键直查：按知识点取单条技术指标。

        例：kg.get_tech_indicator("position.wan.training_loss")
        """
        return self.get_node(f"tech_indicator:{knowledge_point}")

    def query_tech_indicators(
        self, domain=None, position=None, model=None, metric=None
    ):
        """表作用域内的精确检索（不触发全图遍历）。

        仅在 TechIndicator 表上做 WHERE type=? 初筛，再于 Python 侧按字段过滤
        （properties 为 JSON 文本，避免依赖序列化分隔符的 LIKE 脆弱匹配）。
        用于「某位置/某模型/某 domain 的全部技术指标」这类聚合切入。
        """
        out = []
        for row in self.db.execute(
            "SELECT id,type,properties FROM nodes WHERE type=?", ("TechIndicator",)
        ):
            props = _unjs(row[2])
            if props is None:
                continue
            if domain is not None and props.get("domain") != domain:
                continue
            if position is not None and props.get("position") != position:
                continue
            if model is not None and props.get("model") != model:
                continue
            if metric is not None and props.get("metric") != metric:
                continue
            out.append(props)
        return out

    # -----------------------------------------------------------------------
    # 智能自学习消费层（Intent G 升级 · 2026-09-10）
    # 以 O(1) 知识点主键为首选通道，为智能自学习模型提供「精准切入、避免全量搜索」
    # 的上下文检索能力，强化其能力边界。本层为纯只读 API，不修改任何节点/边，
    # 不改动既有生产决策路径——自学习模型可按需调用本方法拉取最新周期的技术上下文。
    # -----------------------------------------------------------------------
    def get_latest_tech_indicator(self, knowledge_point: str):
        """O(1) 主键直查最新周期的技术指标。

        ingest 对同 node_id 以 INSERT OR REPLACE 覆盖，故节点即「最新周期视角」。
        语义等价于 get_tech_indicator，单独命名以明示「最新」语义供消费层调用。
        """
        return self.get_tech_indicator(knowledge_point)

    def _ti_val(self, knowledge_point):
        n = self.get_tech_indicator(knowledge_point)
        return n["props"].get("value") if n else None

    @staticmethod
    def _kp(domain: str, metric: str, position=None, model=None, strategy=None) -> str:
        """构造与 ingestor（make_knowledge_point）完全一致的 knowledge_point slug。

        关键：domain / anchor / metric 一律小写，与 knowledge_graph_tech_collection.
        make_knowledge_point 的归一化规则严格对齐，避免手写 slug 因大小写漂移而主键错位
        （这正是 2026-09-10 O(1) 检索失效的根因类别）。
        """
        parts = [str(domain).strip().lower()]
        if position is not None:
            parts.append(str(position).strip().lower())
        elif model is not None:
            parts.append(str(model).strip().lower())
        elif strategy is not None:
            parts.append(str(strategy).strip().lower())
        parts.append(str(metric).strip().lower())
        return ".".join(parts)

    def retrieve_for_self_learning(self) -> dict:
        """为智能自学习模型聚合最新周期『科研平台技术集合』关键上下文（全 O(1) 主键直查）。

        返回结构化知识快照，供自学习模型在生成建议 / 经验回溯 / 自我进化时作为精准上下文切入，
        **完全避免全图遍历**。本方法纯只读，不写图、不改动既有生产决策路径。

        知识点主键定位方式（每一条都是主键 O(1)，无全量搜索；slug 经 _kp() 与 ingest 对齐）：
          consensus.<pos>.consensus_8code / consensus_consistency / consensus_coverage
                    / consensus_head_agree / consensus_robust_digits / consensus_majority_top8
          signal_gate.cumulative_hypotheses / quadruple_gate_pass_count
                    / direction_arbitration_d2_verdict / regime_exploitation_d5_state
                    / kg_meta_selector_verdict
          regime.polarization_state_layer_d / polarization_vr_q10 / polarization_hurst / polarization_memory
          model.top8_hit_rate_10cycle_mean / _baseline / _trend
        """
        POS = ["wan", "qian", "bai", "shi", "ge"]
        consensus = {}
        for pos in POS:
            node = self.get_tech_indicator(self._kp("consensus", "consensus_8code", position=pos))
            if not node:
                continue
            consensus[pos] = {
                "consensus_8code": node["props"].get("value"),
                "consistency": self._ti_val(self._kp("consensus", "consensus_consistency", position=pos)),
                "coverage": self._ti_val(self._kp("consensus", "consensus_coverage", position=pos)),
                "head_agree": self._ti_val(self._kp("consensus", "consensus_head_agree", position=pos)),
                "robust_digits": self._ti_val(self._kp("consensus", "consensus_robust_digits", position=pos)),
                "majority_top8": self._ti_val(self._kp("consensus", "consensus_majority_top8", position=pos)),
            }
        return {
            "consensus_by_position": consensus,
            "signal_gate": {
                "cumulative_hypotheses": self._ti_val(self._kp("signal_gate", "cumulative_hypotheses")),
                "quadruple_gate_pass_count": self._ti_val(self._kp("signal_gate", "quadruple_gate_pass_count")),
                "D2_verdict": self._ti_val(self._kp("signal_gate", "direction_arbitration_d2_verdict")),
                "D5_state": self._ti_val(self._kp("signal_gate", "regime_exploitation_d5_state")),
                "kg_meta_selector_verdict": self._ti_val(self._kp("signal_gate", "kg_meta_selector_verdict")),
            },
            "regime": {
                "polarization_state": self._ti_val(self._kp("regime", "polarization_state_layer_d")),
                "VR_q10": self._ti_val(self._kp("regime", "polarization_vr_q10")),
                "Hurst": self._ti_val(self._kp("regime", "polarization_hurst")),
                "memory": self._ti_val(self._kp("regime", "polarization_memory")),
            },
            "model": {
                "top8_hit_rate_10cycle_mean": self._ti_val(self._kp("model", "top8_hit_rate_10cycle_mean")),
                "top8_hit_rate_10cycle_baseline": self._ti_val(self._kp("model", "top8_hit_rate_10cycle_baseline")),
                "top8_hit_rate_10cycle_trend": self._ti_val(self._kp("model", "top8_hit_rate_10cycle_trend")),
            },
            "retrieved_at": _now(),
        }

    # =======================================================================
    # 四大能力查询 API
    # =======================================================================
    def capability1_closed_loop(self, pred_id: str | None = None):  # 需人工确认（隐式 Optional）
        """① 闭环落图：Prediction -> HitRecord -> FEEDBACK_TO -> Model/Strategy。"""
        if pred_id is None:
            # 默认取第一个有命中记录的 verified 预测
            row = self.db.execute(
                "SELECT DISTINCT source FROM edges WHERE type='HAS_HIT' LIMIT 1"
            ).fetchone()
            if not row:
                return None
            pred_id = row[0]
        pred = self.get_node(pred_id)
        if not pred:
            return {"error": f"prediction not found: {pred_id}"}
        chain = {"prediction": pred["props"], "hit_records": [], "feedback_targets": []}
        for e, hit in self.neighbors(pred_id, "HAS_HIT", direction="out"):
            hr = {"hit": hit["props"]}
            fbs = []
            for fe, tgt in self.neighbors(hit["id"], "FEEDBACK_TO", direction="out"):
                fbs.append(
                    {
                        "target_type": tgt["type"],
                        "target": tgt["props"],
                        "gain": fe["props"].get("gain"),
                        "weight": fe["props"].get("weight"),
                    }
                )
            hr["feedback"] = fbs
            chain["hit_records"].append(hr)
            for f in fbs:
                chain["feedback_targets"].append(f)
        chain["prediction_id"] = pred_id
        return chain

    def capability2_attribution(self):
        """② 关系发现归因。"""
        # (a) 模型×位置命中率矩阵：基于**真实** USED 边(weights_used)，按权重比例归因
        #     model_pos[(model,pos)] = [加权命中之和, 权重之和]；命中率 = 加权命中/权重和
        model_pos = {}
        real_used = 0
        for e in self.edges(etype="USED"):
            if e["props"].get("proxy"):
                continue
            real_used += 1
            pred_id = e["source"]
            model = self.get_node(e["target"])
            if not model:
                continue
            mname = model["props"].get("type")
            pos = e["props"].get("position")
            w = float(e["props"].get("weight", 0.0))
            if pos is None:
                continue
            for he, hit in self.neighbors(pred_id, "HAS_HIT", direction="out"):
                if hit["props"].get("position") != pos:
                    continue
                key = (mname, pos)
                st = model_pos.setdefault(key, [0.0, 0.0])
                st[1] += w
                feedback = self.neighbors(hit["id"], "FEEDBACK_TO", direction="out")
                # 【O-128·2026-11-01】原为 `edge[0]["props"]` —— 但 neighbors() 返回的是
                # [(edge_dict, node_dict), ...]，`for edge, target in feedback` 已把 edge_dict
                # 解到 edge，再取 [0] 变成 dict[0] -> KeyError(0)。
                # 后果：capability2_attribution 自 2026-08-20 起连续 26 轮抛 KeyError(0)，
                # 被 send_report 的 `except ... as _ke2` 静默吞成「反推跳过(非致命): 0」，
                # kg_attribution.json 永久停更在 2026-08-19，而报告仍声称「消费上一日」。
                model_feedback = next(
                    (edge["props"] for edge, target in feedback if target["id"] == e["target"]),
                    None,
                )
                if model_feedback and model_feedback.get("model_top8_hit"):
                    st[0] += w
        model_pos_matrix = {
            f"{k[0]}|{k[1]}": (round(v[0] / v[1], 4) if v[1] else 0.0, round(v[1], 3))
            for k, v in model_pos.items()
        }
        # (b) 各位置总体命中率（verified 全量）
        pos_rate = {}
        for pnode in self.nodes_of("Pattern"):
            pos_rate[pnode["props"].get("position")] = {
                "hit_rate": pnode["props"].get("hit_rate"),
                "sample_size": pnode["props"].get("sample_size"),
                "high": pnode["props"].get("high"),
            }
        # (c) 漂移×策略切换关联
        drift_switch = []
        for d in self.nodes_of("Drift"):
            for e, tgt in self.neighbors(d["id"], "TRIGGERED", direction="out"):
                drift_switch.append({"drift": d["props"], "triggered_strategy": tgt["props"]})
        return {
            "model_position_hit_matrix": model_pos_matrix,
            "model_position_real_coverage": real_used,
            "model_position_note": (
                "基于归档 predictions[pos].weights_used 的**真实**逐位模型融合权重，"
                "按权重比例归因；覆盖 %d 条真实 USED 边，无 proxy。" % real_used
            ),
            "position_overall_hit_rate": pos_rate,
            "drift_strategy_switch": drift_switch,
            "patterns": [p["props"] for p in self.nodes_of("Pattern")],
        }

    def capability3_recommend(
        self,
        top_k: int = 3,
        k: int = 8,
        n_perm: int = 300,
        perm_seed: int = 20260805,
        perm_alpha: float = 0.05,
        min_weight: float = 50.0,
        subsample: int = 1000,
        min_records: int = 30,
    ):
        """③ FDR 门控元选择器（生产激活版，替代原 no-op 的 Context 相似度推荐）。

        基于能力②的真实「模型×位置」OOS 命中矩阵，对每个 (模型,位置) 做：
          1) 二项检验 vs 数学基线 BASELINE[k]（k=8 → 0.80）
          2) Benjamini-Hochberg FDR 跨全部 (模型,位置) 多重比较校正
          3) 位置标签置换零分布门（label-shuffle，检验是否真比随机位置分配更好）
        仅对「FDR 拒绝 且 置换通过」的边缘生成**有界**重加权建议（lift∈[1.0,1.25]）。

        设计意图（回应"模型应据每位置准确率自适应"）：模型命中率是对其 OOS 质量的真实量的
        有噪声估计（非噪声），据此做模型选择/重加权是标准 meta-learning；但须过 FDR+置换
        门控，避免在小样本无校正下过拟合残差。当前数据未显出可拒绝 i.i.d. 的证据（科研平台四重门未达准入门、
        未据此提权），故常态应输出 "BELOW_GATE / 不调整"——但机制是活的，与"FDR 门控 / 不留伪信号"纪律一致。
        默认仅产出建议（由调用方写 ledger），不写回生产；auto_apply 由调用方据配置决定。
        """
        import time

        import numpy as np

        from src.core.evaluation.walkforward_evaluator import (
            BASELINE,
            binomial_two_sided_p,
            fdr_bh,
        )

        # ---- 1) 采集真实 (模型,位置) 命中记录（非 proxy 的 USED 边）----
        records = []  # (model_name, pos_name, is_hit, weight, pred_id)
        for e in self.edges(etype="USED"):
            if e["props"].get("proxy"):
                continue
            pred_id = e["source"]
            model = self.get_node(e["target"])
            if not model:
                continue
            mname = model["props"].get("type")
            pos = e["props"].get("position")
            w = float(e["props"].get("weight", 0.0))
            if pos is None or w <= 0:
                continue
                is_hit = False
            for he, hit in self.neighbors(pred_id, "HAS_HIT", direction="out"):
                if hit["props"].get("position") != pos:
                    continue
                feedback = self.neighbors(hit["id"], "FEEDBACK_TO", direction="out")
                is_hit = any(
                    target["id"] == model["id"] and edge["props"].get("model_top8_hit")
                    for edge, target in feedback
                )
                break
            records.append((mname, pos, is_hit, w, pred_id))

        if len(records) < 10:
            return {
                "verdict": "NO_DATA",
                "n_records": len(records),
                "recommendations": [],
                "notes": "图谱 USED 边不足，无法评估",
            }

        # ---- 2) 聚合 → 每 (模型,位置) 二项检验 ----
        agg = {}  # key -> [weighted_hits, weight_sum, raw_hits, raw_records]
        for mname, pos, is_hit, w, _pid in records:
            key = (mname, pos)
            st = agg.setdefault(key, [0.0, 0.0, 0, 0])
            st[1] += w
            st[3] += 1
            if is_hit:
                st[0] += w
                st[2] += 1

        p0 = BASELINE.get(k, 0.80)
        tests = []
        for (mname, pos), (wh, ws, raw_hits, raw_records) in agg.items():
            if ws < min_weight or raw_records < min_records:
                continue
            rate = wh / ws
            # 显著性检验必须使用真实预测期数，不能把融合权重总和当样本数。
            pval = binomial_two_sided_p(raw_hits, raw_records, p0)
            tests.append(
                {
                    "model": mname,
                    "position": pos,
                    "rate": round(rate, 4),
                    "raw_rate": round(raw_hits / raw_records, 4),
                    "n": raw_records,
                    "k": raw_hits,
                    "weight_sum": round(ws, 4),
                    "p": pval,
                }
            )

        if not tests:
            return {
                "verdict": "NO_DATA",
                "n_records": len(records),
                "recommendations": [],
                "notes": f"无 (模型,位置) 同时达到 min_weight={min_weight} 和 min_records={min_records} 阈值",
            }

        # ---- 3) FDR-BH 多重比较校正 ----
        pvals = [t["p"] for t in tests]
        reject_mask, adj_p = fdr_bh(pvals)
        for i, t in enumerate(tests):
            t["adj_p"] = float(adj_p[i])
            t["fdr_reject"] = bool(reject_mask[i])

        # ---- 4) 位置标签置换零分布门（向量化, 子采样加速）----
        perm_info = self._meta_permutation_gate(
            records,
            k=k,
            n_perm=n_perm,
            seed=perm_seed,
            alpha=perm_alpha,
            min_weight=min_weight,
            subsample=subsample,
        )

        # ---- 5) 边缘裁定：FDR 拒绝 且 置换通过 ----
        fdr_edge = bool(reject_mask.any())
        edges = [t for t in tests if t["fdr_reject"] and perm_info.get("perm_passed")]

        if edges:
            verdict = "EDGE_DETECTED (binomial + FDR-BH + permutation)"
        elif fdr_edge:
            # 【2026-09-10 语义限定】保留 NO_EDGE 前缀（下游有字符串消费），
            # 但括号内说明改为「准入门」语义：非判定该信号为噪声/伪信号。
            verdict = "NO_EDGE (仅未达准入门: FDR 通过但置换门未过 -> 不提权, 非判定为噪声)"
        else:
            verdict = (
                "NO_EDGE (仅未达准入门: 与 i.i.d. 检验基线一致, 未显出可拒绝 i.i.d. 的证据; "
                "非判定为噪声, 不得用于回溯否决局部模式)"
            )

        # ---- 6) 有界重加权建议 ----
        recommendations = []
        for t in edges:
            evidence = min(1.0, -np.log10(max(t["adj_p"], 1e-6)) / 3.0)
            lift = round(1.0 + 0.25 * evidence, 4)
            recommendations.append(
                {
                    "model": t["model"],
                    "position": t["position"],
                    "observed_rate": t["rate"],
                    "baseline": p0,
                    "raw_rate": t["raw_rate"],
                    "samples": t["n"],
                    "p": round(t["p"], 6),
                    "adj_p": round(t["adj_p"], 6),
                    "weight_multiplier": lift,
                    "evidence": round(evidence, 3),
                }
            )
        recommendations.sort(key=lambda r: r["adj_p"])

        return {
            "verdict": verdict,
            "n_records": len(records),
            "n_tests": len(tests),
            "fdr_edge": fdr_edge,
            "perm": perm_info,
            "recommendations": recommendations[:top_k] if top_k else recommendations,
            "all_tests": tests,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "verdict_note": (
                "准入闸门结论（非真伪判定）：NO_EDGE 仅表示全历史统计未达准入门，"
                "不表示信号为噪声/伪信号，不得用于回溯否决局部时效性模式；"
                "局部模式看条件分布与波动范围：src/core/analysis/local_state_kinetics.py。"
            ),
            "notes": (
                "仅对通过 FDR+置换 的边缘建议有界重加权; 常态为未达准入门"
                "(与 i.i.d. 检验基线一致: 未显出可拒绝 i.i.d. 的证据) —— 仅表示不提权, 非判定为噪声。"
            ),
        }

    def _meta_permutation_gate(
        self,
        records,
        k=8,
        n_perm=300,
        seed=20260805,
        alpha=0.05,
        min_weight=50.0,
        subsample=1000,
    ):
        """位置标签置换零分布门（借鉴 experiment_runner._permutation_gate 思路）。

        原假设：(模型,位置) 无特异性 —— 命中记录的位置标签可交换。
        做法：对每个预测，仅在其记录内部打乱位置标签（保留 model 与 is_hit 不变），
        重算每 (模型,位置) 命中率，取「最大标准化偏离」作统计量；重复 n_perm 次得零分布。
        经验 p = (1 + #{null_stat >= obs_stat}) / (1 + n_perm)。
        大数据下对预测做确定性子采样以提速（不影响零分布估计有效性）。
        """
        from collections import defaultdict

        import numpy as np

        from src.core.evaluation.walkforward_evaluator import BASELINE, POSITIONS

        recs = records
        if len(recs) > subsample:
            rng0 = np.random.default_rng(seed)
            idx = rng0.choice(len(recs), size=subsample, replace=False)
            recs = [recs[i] for i in idx]

        models = sorted({r[0] for r in recs})
        m2i = {m: i for i, m in enumerate(models)}
        p2i = {p: i for i, p in enumerate(POSITIONS)}
        M, P = len(models), len(POSITIONS)

        cell = np.array([m2i[r[0]] * P + p2i[r[1]] for r in recs], dtype=np.int64)
        hit = np.array([1.0 if r[2] else 0.0 for r in recs], dtype=np.float64)
        w = np.array([r[3] for r in recs], dtype=np.float64)
        n_cells = M * P
        p0 = BASELINE.get(k, 0.80)

        # 按预测分组（置换仅在该预测内部打乱位置）
        pred_groups = defaultdict(list)
        for i, r in enumerate(recs):
            pred_groups[r[4]].append(i)
        pred_ids = list(pred_groups.keys())

        def compute_stat(cells):
            khit = np.bincount(cells, weights=hit, minlength=n_cells)
            ws = np.bincount(cells, weights=w, minlength=n_cells)
            nonzero = ws >= min_weight
            if not nonzero.any():
                return 0.0
            rate = np.zeros(n_cells)
            rate[nonzero] = khit[nonzero] / ws[nonzero]
            se = np.sqrt(p0 * (1.0 - p0) / np.maximum(ws, 1.0))
            dev = np.zeros(n_cells)
            dev[nonzero] = (rate[nonzero] - p0) / se[nonzero]
            return float(np.max(np.abs(dev)))

        stat_obs = compute_stat(cell)
        if n_perm <= 0:
            return {
                "n": 0,
                "p_perm": 1.0,
                "perm_passed": False,
                "stat_obs": stat_obs,
                "notes": "置换门关闭",
            }

        rng = np.random.default_rng(seed)
        perm_stats = np.empty(n_perm, dtype=np.float64)
        for b in range(n_perm):
            perm_cell = cell.copy()
            for pid in pred_ids:
                idxs = pred_groups[pid]
                positions = perm_cell[idxs] % P
                shuffled = rng.permutation(positions)
                perm_cell[idxs] = (perm_cell[idxs] // P) * P + shuffled
            perm_stats[b] = compute_stat(perm_cell)

        ge = int(np.sum(perm_stats >= stat_obs - 1e-12))
        p_perm = (1.0 + ge) / (1.0 + n_perm)
        return {
            "n": n_perm,
            "p_perm": float(p_perm),
            "perm_passed": bool(p_perm < alpha),
            "stat_obs": stat_obs,
            "notes": f"position-label-shuffle 零分布, subsample={len(recs)}, alpha={alpha}",
        }

    def capability4_explain(self, pred_id: str | None = None):  # 需人工确认（隐式 Optional）
        """④ 可解释性审计：给定 prediction_id 遍历 9 步决策路径。"""
        if pred_id is None:
            row = self.db.execute(
                "SELECT DISTINCT source FROM edges WHERE type='HAS_HIT' LIMIT 1"
            ).fetchone()
            if not row:
                return None
            pred_id = row[0]
        pred = self.get_node(pred_id)
        if not pred:
            return {"error": f"prediction not found: {pred_id}"}
        steps = []
        steps.append(
            (
                "1.预测生成",
                f"Prediction {pred_id} (period={pred['props'].get('period')}, source={pred['props'].get('source')})",
            )
        )
        # 策略选定
        for e, strat in self.neighbors(pred_id, "GENERATED_BY", direction="out"):
            steps.append(
                (
                    "2.策略选定",
                    f"Strategy {strat['props'].get('name')} (win_rate={strat['props'].get('win_rate')})",
                )
            )
            for pe, ctx in self.neighbors(strat["id"], "PERFORMED_AT", direction="out"):
                steps.append(
                    (
                        "2b.适用数据分布",
                        f"Context {ctx['id']} (best_strategy={ctx['props'].get('best_strategy')})",
                    )
                )
        # 权重融合
        for e, model in self.neighbors(pred_id, "USED", direction="out"):
            steps.append(
                (
                    "3.权重融合",
                    f"Model {model['props'].get('type')} weight={e['props'].get('weight')}",
                )
            )
        # 开奖验证
        for e, draw in self.neighbors(pred_id, "PREDICTS", direction="out"):
            steps.append(("4.开奖验证", f"Draw {draw['id']} digits={draw['props'].get('digits')}"))
            for ve, hit in self.neighbors(draw["id"], "VERIFIED_BY", direction="out"):
                steps.append(
                    (
                        "5.命中记录",
                        f"HitRecord {hit['id']} pos={hit['props'].get('position')} top8_hit={hit['props'].get('is_hit_top8')} actual={hit['props'].get('actual_digit')}",
                    )
                )
        # 反馈更新
        for e, hit in self.neighbors(pred_id, "HAS_HIT", direction="out"):
            for fe, tgt in self.neighbors(hit["id"], "FEEDBACK_TO", direction="out"):
                steps.append(
                    (
                        "6.反馈更新",
                        f"HitRecord {hit['id']} -> FEEDBACK_TO {tgt['type']} {tgt['props'].get('name', tgt['props'].get('key'))} (gain={fe['props'].get('gain')})",
                    )
                )
        return {"prediction_id": pred_id, "trace": steps}


# ---------------------------------------------------------------------------
# CLI / 演示
# ---------------------------------------------------------------------------
def build(verbose: bool = True) -> KnowledgeGraph:
    kg = KnowledgeGraph()
    kg.ingest(verbose=verbose)
    return kg


def demo():
    kg = build()
    print("\n================ 能力① 闭环落图 ================")
    cl = kg.capability1_closed_loop()
    print(json.dumps(cl, ensure_ascii=False, indent=2, default=str)[:1500])

    print("\n================ 能力② 关系归因 ================")
    at = kg.capability2_attribution()
    print(
        "模型×位置命中率矩阵(真实,权重比例):",
        json.dumps(at["model_position_hit_matrix"], ensure_ascii=False),
    )
    print("  覆盖率说明:", at["model_position_note"])
    print("各位置总体命中率:", json.dumps(at["position_overall_hit_rate"], ensure_ascii=False))
    print("漂移×策略切换关联数:", len(at["drift_strategy_switch"]))
    for d in at["drift_strategy_switch"][:3]:
        print("  -", d["drift"].get("category"), "->", d["triggered_strategy"].get("name"))

    print("\n================ 能力③ FDR 门控元选择器 ================")
    meta = kg.capability3_recommend()
    print(
        f"  verdict={meta.get('verdict')}  n_records={meta.get('n_records')}  n_tests={meta.get('n_tests')}"
    )
    if meta.get("perm"):
        print(
            f"  置换门: p_perm={meta['perm'].get('p_perm')}  perm_passed={meta['perm'].get('perm_passed')}"
        )
    recs = meta.get("recommendations", [])
    if recs:
        for r in recs:
            print(
                f"  EDGE {r['model']}@{r['position']} rate={r['observed_rate']} adj_p={r['adj_p']} -> 权重×{r['weight_multiplier']}"
            )
    else:
        print("  (当前无通过 FDR+置换 的边缘 → 不调整；机制已激活)")

    print("\n================ 能力④ 可解释审计 ================")
    ex = kg.capability4_explain()
    if ex:
        for step in ex.get("trace", []):
            print(f"  {step[0]}: {step[1]}")
    kg.close()


if __name__ == "__main__":
    demo()
