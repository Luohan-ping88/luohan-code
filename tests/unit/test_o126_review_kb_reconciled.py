"""O-126 / O-127 / O-128 回归锁（2026-11-01 复盘链路三缺陷）。

背景（实测，非推测）
--------------------
* 2026-08-29 把 continuous_review 锚在 ``data_fetch`` 之后，注释断言「唯一硬依赖是
  pl5_processed.csv」——**漏了它真正的数据源** ``prediction_archive.json`` 的
  ``reconciled/hits``，而那是 ``reconcile_archive`` 的产物。
  实测 2026-11-01：23:11:56 复盘 → 23:12:11 才回填命中。
* 叠加 ``record_cycle`` 的单向增量（``period <= last_p`` 跳过、永不回补），
  每期都以「未对账」状态入 KB，``hits`` 被兜底填 0 并永久冻结：
  KB 中 22/217 期 hits 全 0（2026284–2026291 连续 8 期）。
* 后果：CausalTracker 报「0.7733→0.2，Δ=-0.5733，p=0.0」伪崩塌 → 41 条 q<0.05
  → 2 条 ``lockable:True`` 超参提案（降 lr、增正则）；策略命中率被报成 0.5189（真值 0.7825）。
* 同期 ``publish()`` 写信封 ``{data:{...}}``，而 research_sweep 读**顶层**
  ``.get("hypotheses")`` → 复盘→科研闭环自上线起从未跑过一次（台账 381 条里
  review_hyperparam 复核 0 条）。
* 同期 ``knowledge_graph.capability2_attribution`` 里 ``edge[0]["props"]`` 误取
  （neighbors() 已返回 ``(edge, node)``）→ ``KeyError(0)``，自 2026-08-20 连续 26 轮
  被静默吞成「反推跳过(非致命): 0」，kg_attribution.json 停更 2.5 个月，
  而报告仍写「消费上一日 kg_attribution: True」。

铁律：静态断言必须先去注释（tokenize 剥 COMMENT），否则本文件/源码注释里
引用的被禁字面量会触发**假失败**（O-124 教训）；并配正向断言，防「删掉就算过」。
"""

from __future__ import annotations

import ast
import io
import json
import re
import tokenize
from pathlib import Path

import src.research.continuous_review as cr
from src.app.auto_scheduler_v8 import AutoSchedulerV8
from src.core.knowledge_graph import KnowledgeGraph

POS = ["wan", "qian", "bai", "shi", "ge"]
_ROOT = Path(__file__).resolve().parents[2]


# ══════════════════════════════════════════════════════════════════
#  工具
# ══════════════════════════════════════════════════════════════════
def _strip_comments(src: str) -> str:
    """剥掉所有 # 注释，返回去注释后的源码（保留字符串字面量）。"""
    toks = []
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type == tokenize.COMMENT:
            continue
        toks.append(tok)
    return tokenize.untokenize(toks)


def _compact(src: str) -> str:
    """去注释 + 去全部空白，便于做「代码形态」断言（不受换行/缩进影响）。"""
    return re.sub(r"\s+", "", _strip_comments(src))


def _read(rel: str) -> str:
    return (_ROOT / rel).read_text(encoding="utf-8")


def _mk_archive(periods: dict) -> dict:
    """periods: {period: (reconciled, hits_sum)} -> 归档结构。"""
    out = {}
    for p, (rec, hits) in periods.items():
        out[str(p)] = {
            "reconciled": rec,
            "actual": {q: 1 for q in POS} if rec else None,
            "hits": {q: {"top8": (hits > 0)} for q in POS} if rec else {},
            "predictions": {q: {"top_k": [1, 2, 3, 4, 5, 6, 7, 8], "probabilities": [0.1] * 8} for q in POS},
            "strategy": {"stable:all": "rfe"},
        }
    return out


# ══════════════════════════════════════════════════════════════════
#  O-126a 主链顺序：对账必须先于复盘
# ══════════════════════════════════════════════════════════════════
class TestO126aChainOrder:
    def _order(self) -> list[str]:
        obj = AutoSchedulerV8.__new__(AutoSchedulerV8)
        obj.config = {
            "continuous_review": {"enabled": True},
            "process_monitor": {"enabled": True},
            "research_sweep": {"enabled": True},
        }
        obj.custom_tasks = []
        obj._custom_tasks = []
        obj.orchestrator = None
        obj._build_task_map()
        return list(obj.custom_tasks)

    def test_reconcile_before_continuous_review(self):
        order = self._order()
        assert "reconcile_archive" in order and "continuous_review" in order
        assert order.index("reconcile_archive") < order.index("continuous_review"), (
            "复盘必须排在 reconcile_archive 之后 —— 否则读到未对账归档，hits 全被当 0"
        )

    def test_review_still_before_evaluation_and_research_sweep(self):
        order = self._order()
        # 08-29 的前置诉求（本周期假设可被 research_sweep 消费）不得回归
        assert order.index("continuous_review") < order.index("evaluation")
        assert order.index("continuous_review") < order.index("research_sweep")
        assert order.index("research_sweep") < order.index("send_report")

    def test_process_monitor_does_not_jump_ahead_of_reconcile(self):
        order = self._order()
        assert order.index("process_monitor") < order.index("reconcile_archive")

    def test_anchor_is_not_hardcoded_data_fetch(self):
        """正向断言：锚点退化链首选 reconcile_archive（防有人改回 data_fetch）。

        【2026-12-15 架构重构】锚点声明从 if/else 代码块迁到
        ``src/app/scheduler/task_registry.GATED_TASKS``，断言随之指向声明式真源。
        """
        from src.app.scheduler.task_registry import GATED_TASKS

        gate = next(g for g in GATED_TASKS if g.task == "continuous_review")
        assert gate.anchor == "reconcile_archive", "首选锚点必须是 reconcile_archive（已对账）"
        assert gate.alternate == ("before", "send_report"), "回退锚点应为 send_report 之前"
        assert gate.env_flag == "PL5_REVIEW_AFTER_DATA"
        # 反向：旧写法 "_anchor = "data_fetch" if _after_data else "send_report"" 必须消失
        code = _compact(_read("src/app/auto_scheduler_v8.py"))
        assert '_anchor="data_fetch"if_after_data' not in code


# ══════════════════════════════════════════════════════════════════
#  O-126b 回补：假 0 必须被归档真值覆盖，未对账期不得落盘
# ══════════════════════════════════════════════════════════════════
class TestO126bBackfill:
    def _setup(self, tmp_path, monkeypatch, archive: dict, preset: list[dict]):
        kbdir = tmp_path / "review_kb"
        kbdir.mkdir(parents=True, exist_ok=True)
        (kbdir / "inference_log.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in preset) + ("\n" if preset else ""),
            encoding="utf-8",
        )
        arch = tmp_path / "prediction_archive.json"
        arch.write_text(json.dumps(archive, ensure_ascii=False), encoding="utf-8")
        monkeypatch.setattr(cr, "_KB_DIR", kbdir)
        monkeypatch.setattr(cr, "_ARCHIVE", arch)
        monkeypatch.setattr(cr, "_VERIFIED", tmp_path / "verified_missing.json")
        return kbdir

    @staticmethod
    def _fake_zero(period: str) -> dict:
        return {
            "period": period,
            "strategy": {"stable:all": "rfe"},
            "predictions": {q: {"top_k": [1, 2, 3, 4, 5, 6, 7, 8]} for q in POS},
            "actual": None,
            "hits": {q: 0.0 for q in POS},
            "reconciled": False,
            "tags": [],
        }

    def test_backfill_replaces_fake_zero(self, tmp_path, monkeypatch):
        kbdir = self._setup(
            tmp_path,
            monkeypatch,
            _mk_archive({2026301: (True, 5)}),
            [self._fake_zero("2026301")],
        )
        summary = cr.InferenceRecorder().record_cycle()
        assert summary["backfilled"] == 1, "假 0 期必须被回补重写"
        rows = [
            json.loads(ln)
            for ln in (kbdir / "inference_log.jsonl").read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        assert len(rows) == 1
        assert rows[0]["reconciled"] is True
        assert all(rows[0]["hits"][q] == 1.0 for q in POS), "hits 必须来自归档真值，而不是兜底 0"

    def test_unreconciled_period_is_not_written(self, tmp_path, monkeypatch):
        kbdir = self._setup(
            tmp_path, monkeypatch, _mk_archive({2026302: (False, 0)}), []
        )
        summary = cr.InferenceRecorder().record_cycle()
        assert summary["new_inferences"] == 0, "未对账期不得落盘（否则等于用 0 冒充未命中）"
        body = (kbdir / "inference_log.jsonl").read_text(encoding="utf-8")
        assert body.strip() == ""

    def test_idempotent_second_run(self, tmp_path, monkeypatch):
        kbdir = self._setup(
            tmp_path,
            monkeypatch,
            _mk_archive({2026303: (True, 3)}),
            [self._fake_zero("2026303")],
        )
        cr.InferenceRecorder().record_cycle()
        mtime1 = (kbdir / "inference_log.jsonl").stat().st_mtime_ns
        summary2 = cr.InferenceRecorder().record_cycle()
        assert summary2["new_inferences"] == 0 and summary2["backfilled"] == 0
        assert (kbdir / "inference_log.jsonl").stat().st_mtime_ns == mtime1, (
            "无变化时不得重写文件（避免每轮制造 mtime 噪声）"
        )

    def test_no_single_way_increment_left(self):
        code = _compact(_read("src/research/continuous_review.py"))
        # 反向：旧的单向增量判据必须消失
        assert "ifint(period)<=last_p:continue" not in code
        # 正向：upsert 的两条主路径必须在（新增 + 回补）
        assert 'merged[period]=built' in code
        assert 'backfilled+=1' in code


# ══════════════════════════════════════════════════════════════════
#  O-126c 统计口径：未对账期不得进入 KB / 因果 / 挖掘 / 提案
# ══════════════════════════════════════════════════════════════════
class TestO126cStatisticalGate:
    def _kb(self, tmp_path, monkeypatch, rows: list[dict]):
        kbdir = tmp_path / "review_kb"
        kbdir.mkdir(parents=True, exist_ok=True)
        (kbdir / "inference_log.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
        )
        (kbdir / "data_changelog.jsonl").write_text("", encoding="utf-8")
        monkeypatch.setattr(cr, "_KB_DIR", kbdir)
        return kbdir

    @staticmethod
    def _rec(period: int, hit: float, reconciled: bool) -> dict:
        return {
            "period": str(period),
            "strategy": {"stable:all": "rfe"},
            "predictions": {q: {"top_k": [1, 2, 3, 4, 5, 6, 7, 8]} for q in POS},
            "actual": {q: 1 for q in POS} if reconciled else None,
            "hits": {q: hit for q in POS},
            "reconciled": reconciled,
        }

    def test_kb_strategy_stats_exclude_unreconciled(self, tmp_path, monkeypatch):
        rows = [self._rec(2026200 + i, 1.0, True) for i in range(10)]
        rows += [self._rec(2026210 + i, 0.0, False) for i in range(10)]  # 假 0
        self._kb(tmp_path, monkeypatch, rows)
        kb = cr.KnowledgeBase().build()
        assert len(kb.inferences) == 20
        assert len(kb.reconciled_inferences) == 10
        s = kb.strategies['{"stable:all": "rfe"}']
        assert s["n_used"] == 10, "未对账期不得计入样本量"
        assert s["overall_hit_rate"] == 1.0, "假 0 不得把命中率拉低"

    def test_causal_tracker_ignores_unreconciled(self, tmp_path, monkeypatch):
        rows = [self._rec(2026200 + i, 1.0, True) for i in range(20)]
        rows += [self._rec(2026220 + i, 0.0, False) for i in range(20)]
        kbdir = self._kb(tmp_path, monkeypatch, rows)
        # 一条数据变化事件落在假 0 段之前，旧实现会据此报「命中率崩塌」
        (kbdir / "data_changelog.jsonl").write_text(
            json.dumps({"cur_max_period": "2026219", "note": "test"}, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        kb = cr.KnowledgeBase().build()
        links = cr.CausalTracker(kb).track(window=5)
        for lk in links:
            assert lk["after_hit_rate"] == 1.0, (
                "假 0 段不允许参与因果窗口 —— 否则会产出 Δ≈-0.57、p=0 的伪崩塌"
            )

    def test_proposer_requires_fdr_q(self, tmp_path, monkeypatch):
        monkeypatch.setattr(cr, "_KB_DIR", tmp_path)
        kb = cr.KnowledgeBase()
        # 裸 p 极小但 BH 后不显著 -> 不得提案
        links_raw = [
            {
                "type": "data_change→performance",
                "event": "x",
                "before_hit_rate": 0.8,
                "after_hit_rate": 0.6,
                "delta": -0.2,
                "p_value": 0.001,
                "fdr_q": 0.42,
            }
        ]
        out = cr.HyperparamProposer().propose(kb, links_raw)
        assert out["proposals"] == 0, "多重比较未过门不得产出 lockable 提案"
        # BH 后显著 -> 允许 1 条
        links_sig = [dict(links_raw[0], fdr_q=0.01)]
        out2 = cr.HyperparamProposer().propose(kb, links_sig)
        assert out2["proposals"] == 1

    def test_proposer_no_raw_p_only_path(self):
        """O-126c：显著判定必须以 BH 校正后的 fdr_q<0.05 为准（禁止裸 p）。

        2026-11-05 修正：原断言是**逐字锁**（写死 `l.get("fdr_q")...`），
        源码把循环变量 `l` 改名为 `lk` 即假红（与 11-03 `test_fusion_arbitration`
        同类过严）。改为 **AST 语义断言**：只锁「被比较的是 fdr_q 且阈值 0.05」
        这一语义，不锁变量名；注释天然不参与 AST，无需另行剥注释。
        """
        tree = ast.parse(_read("src/research/continuous_review.py"))

        def _mentions(node: ast.AST, key: str) -> bool:
            return any(
                isinstance(n, ast.Constant) and n.value == key for n in ast.walk(node)
            )

        fdr_cmp = 0
        raw_p_cmp = 0
        for node in ast.walk(tree):
            if not isinstance(node, ast.Compare):
                continue
            for op, rhs in zip(node.ops, node.comparators):
                if not isinstance(op, ast.Lt):
                    continue
                if not (
                    isinstance(rhs, ast.Constant)
                    and isinstance(rhs.value, (int, float))
                    and abs(float(rhs.value) - 0.05) < 1e-12
                ):
                    continue
                if _mentions(node.left, "fdr_q"):
                    fdr_cmp += 1
                elif _mentions(node.left, "p_value"):
                    raw_p_cmp += 1

        assert fdr_cmp >= 1, "显著判定必须以 fdr_q<0.05 为准（BH 校正后），未找到该语义比较"
        assert raw_p_cmp == 0, (
            "提案与显著性统计不得直接用裸 p（70+ 条同时检验必假阳性）"
        )


# ══════════════════════════════════════════════════════════════════
#  O-127 平台总线信封：消费方必须读 data 层
# ══════════════════════════════════════════════════════════════════
class TestO127Envelope:
    def test_bus_publish_then_consume_roundtrip(self, tmp_path, monkeypatch):
        import src.platforms.artifact_bus as bus

        p = tmp_path / "review_hypotheses.json"
        monkeypatch.setitem(
            bus.PLATFORM_ARTIFACTS,
            "review_hypotheses",
            dict(bus.PLATFORM_ARTIFACTS["review_hypotheses"], path=str(p)),
        )
        payload = {"hypotheses": [{"kind": "kg"}], "count": 1}
        assert bus.publish("review_hypotheses", payload) is True
        raw = json.loads(p.read_text(encoding="utf-8"))
        assert "data" in raw and raw["data"] == payload, "publish 写的是信封"
        assert raw.get("hypotheses") is None, "顶层本来就没有 hypotheses —— 这正是 O-127"
        assert bus.consume("review_hypotheses")["hypotheses"] == payload["hypotheses"]

    def test_scheduler_consumes_via_bus(self):
        code = _compact(_read("src/app/auto_scheduler_v8.py"))
        # 正向：走总线 consume
        assert '_bus.consume("review_hypotheses",default={})' in code
        # 反向：旧的「直接 json.loads 读顶层」必须消失（注释已被 _strip_comments 剥掉）
        assert "_json.loads(_rh.read_text" not in code
        assert '_rh.read_text(encoding="utf-8")).get("hypotheses"' not in code


# ══════════════════════════════════════════════════════════════════
#  O-128 KG 归因：KeyError(0) 根治 + 新鲜度门
# ══════════════════════════════════════════════════════════════════
class TestO128KgAttribution:
    def test_capability2_does_not_raise_on_feedback_edge(self, tmp_path):
        """最小图上复现原 KeyError(0)：USED + HAS_HIT + FEEDBACK_TO 同时存在。"""
        kg = KnowledgeGraph(db_path=str(tmp_path / "kg.db"))
        try:
            model_id = kg.add_node("Model", {"type": "stacking", "key": "stacking"})
            pred_id = kg.add_node("Prediction", {"period": "2026301"})
            hit_id = kg.add_node(
                "HitRecord", {"position": "wan", "is_hit_top8": True, "actual_digit": 3}
            )
            kg.add_edge(pred_id, model_id, "USED", {"position": "wan", "weight": 0.5})
            kg.add_edge(pred_id, hit_id, "HAS_HIT", {"position": "wan"})
            kg.add_edge(hit_id, model_id, "FEEDBACK_TO", {"model_top8_hit": True})
            out = kg.capability2_attribution()
        finally:
            kg.close()
        assert out["model_position_real_coverage"] == 1
        assert tuple(out["model_position_hit_matrix"]["stacking|wan"]) == (1.0, 0.5), (
            "必须按真实 USED 权重归因出 100% 命中；旧实现在此抛 KeyError(0)"
        )

    def test_no_edge_indexing_left(self):
        code = _compact(_read("src/core/knowledge_graph.py"))
        assert 'edge[0]["props"]' not in code
        assert 'edge["props"]' in code

    def test_consume_kg_attribution_rejects_stale(self, tmp_path, monkeypatch):
        monkeypatch.setattr(cr, "_KB_DIR", tmp_path)
        (tmp_path / "kg_attribution.json").write_text(
            json.dumps(
                {
                    "attribution": {"x": 1},
                    "explain": {"trace": []},
                    "generated_at": "2026-08-19T19:32:29",
                }
            ),
            encoding="utf-8",
        )
        kb = cr.KnowledgeBase()
        out = cr.consume_kg_attribution(kb)
        assert out["consumed"] is False and out.get("stale") is True
        assert "kg_feedback" not in (kb.feature_state or {}), "过期产物不得折回 KB"

    def test_consume_kg_attribution_accepts_fresh(self, tmp_path, monkeypatch):
        from datetime import timedelta

        from src.core.utils.time_utils import now_utc8

        monkeypatch.setattr(cr, "_KB_DIR", tmp_path)
        fresh = (now_utc8() - timedelta(hours=2)).isoformat(timespec="seconds")
        (tmp_path / "kg_attribution.json").write_text(
            json.dumps(
                {"attribution": {"m": 1}, "explain": {"trace": []}, "generated_at": fresh}
            ),
            encoding="utf-8",
        )
        kb = cr.KnowledgeBase()
        out = cr.consume_kg_attribution(kb)
        assert out["consumed"] is True
        assert kb.feature_state["kg_feedback"]["has_attribution"] is True

    def test_bridge_rejects_stale_kg_hypothesis(self, tmp_path, monkeypatch):
        import src.research.review_to_research_bridge as r2r

        p = tmp_path / "kg_attribution.json"
        monkeypatch.setattr(r2r, "_KG_PATH", p)
        p.write_text(
            json.dumps(
                {
                    "attribution": {"dead": 1},
                    "explain": {"trace": []},
                    "generated_at": "2026-08-19T19:32:29",
                }
            ),
            encoding="utf-8",
        )
        assert r2r._kg_hypotheses() == [], "停更 2.5 个月的归因不得当成新假设送进科研门"

    def test_bridge_accepts_fresh_kg_hypothesis(self, tmp_path, monkeypatch):
        from datetime import timedelta

        import src.research.review_to_research_bridge as r2r
        from src.core.utils.time_utils import now_utc8

        p = tmp_path / "kg_attribution.json"
        monkeypatch.setattr(r2r, "_KG_PATH", p)
        fresh = (now_utc8() - timedelta(hours=2)).isoformat(timespec="seconds")
        p.write_text(
            json.dumps({"attribution": {"m": 1}, "explain": {"t": []}, "generated_at": fresh}),
            encoding="utf-8",
        )
        hyps = r2r._kg_hypotheses()
        assert len(hyps) == 1
        assert hyps[0]["kind"] == "kg"
        assert hyps[0]["kg_age_hours"] <= 36.0
