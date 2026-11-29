# -*- coding: utf-8 -*-
"""R-3 回归锁：归档时间戳语义（tests/unit/test_prediction_archive_timestamp.py）。

事故（2026-11-04）：02:03 ``send_report`` 因 ``datetime`` 未定义崩溃 → 06:18 补发
邮件后，``data/archive/prediction_archive.json`` 里 2026294 期的
``predicted_at`` 由真实的 02:01 被改写成 06:18（``save_prediction()`` 每次都用
``datetime.now()`` 无条件覆盖）。

锁定行为：
  1. 首次归档、不传 predicted_at → predicted_at 存在 + archived_at 存在
  2. **重复归档、不传 predicted_at → predicted_at 保持首次值（核心回归）、
     archived_at 已更新**
  3. 显式传 predicted_at → 归档记录采用该值
  4. 重复归档 + 显式传新值 → 用显式值（显式优先于"保留原值"）
  5. O-25 前置归档（archive_prediction_if_absent）后 send_report 再归档 →
     原始 predicted_at 不被覆盖（真实事故路径）

隔离：所有落盘路径（ARCHIVE_DIR / ARCHIVE_JSON / REPORTS_DIR）用 monkeypatch
指向 ``tmp_path``，**绝不写生产 data/archive/**。
时间：``pa.datetime`` 被替换为可冻结的子类，避免同秒调用导致 archived_at 断言抖动。

运行: venv/Scripts/python.exe -m pytest tests/unit/test_prediction_archive_timestamp.py -q
"""

from __future__ import annotations

import json
from datetime import datetime as _real_datetime

import pytest

import scripts.prediction_archive as pa
import src.app.analyze_and_send as azs

# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------

def _preds():
    """构造 save_prediction 可接受的最小 predictions 结构（5 个位置）。"""
    return {
        pos: {
            "top_k": [1, 2, 3, 4, 5, 6, 7, 8],
            "probabilities": [0.2] * 8,
            "uncertainty": 0.9,
            # fused_probs 供保形/regret 使用，长度为 10（与线上结构一致）
            "fused_probs": [0.1] * 10,
            "model_top_k": {"stacking": [1, 2, 3, 4, 5, 6, 7, 8]},
        }
        for pos in ("wan", "qian", "bai", "shi", "ge")
    }


@pytest.fixture()
def archive_env(tmp_path, monkeypatch):
    """把 prediction_archive 的全部落盘路径指向 tmp，隔离生产 archive。"""
    archive_dir = tmp_path / "archive"
    monkeypatch.setattr(pa, "ARCHIVE_DIR", archive_dir)
    monkeypatch.setattr(pa, "ARCHIVE_JSON", archive_dir / "prediction_archive.json")
    monkeypatch.setattr(pa, "REPORTS_DIR", archive_dir / "reports")
    return archive_dir


class _FreezableDatetime(_real_datetime):
    """可冻结 now() 的 datetime 子类（保留 fromtimestamp 等原语义）。"""

    frozen: "_real_datetime | None" = None

    @classmethod
    def now(cls, tz=None):
        if cls.frozen is not None:
            return cls.frozen
        return _real_datetime.now(tz)


@pytest.fixture()
def freeze_clock(monkeypatch):
    """替换 pa.datetime，返回 setter：setter("2026-11-04T02:01:45")。"""
    monkeypatch.setattr(pa, "datetime", _FreezableDatetime)

    def _set(iso_text: str) -> None:
        _FreezableDatetime.frozen = _real_datetime.fromisoformat(iso_text)

    yield _set
    _FreezableDatetime.frozen = None


def _load(archive_dir):
    return json.loads((archive_dir / "prediction_archive.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 1. 首次归档：两个字段都要有
# ---------------------------------------------------------------------------

def test_first_archive_writes_predicted_and_archived_at(archive_env, freeze_clock):
    """首次归档、不传 predicted_at → predicted_at 与 archived_at 均存在。"""
    freeze_clock("2026-11-04T02:01:45")
    rec = pa.save_prediction(period=2026294, predictions=_preds(), source="final_prediction")

    assert rec["predicted_at"] == "2026-11-04T02:01:45"
    assert rec["archived_at"] == "2026-11-04T02:01:45"

    stored = _load(archive_env)["2026294"]
    assert stored["predicted_at"] == "2026-11-04T02:01:45"
    assert stored["archived_at"] == "2026-11-04T02:01:45"


# ---------------------------------------------------------------------------
# 2. 核心回归：重复归档不得改写 predicted_at
# ---------------------------------------------------------------------------

def test_rearchive_keeps_original_predicted_at(archive_env, freeze_clock):
    """重复归档、不传 predicted_at → predicted_at 保持首次值，archived_at 更新。"""
    # 02:01 首次归档
    freeze_clock("2026-11-04T02:01:45")
    pa.save_prediction(period=2026294, predictions=_preds(), source="final_prediction")
    first = _load(archive_env)["2026294"]
    assert first["predicted_at"] == "2026-11-04T02:01:45"

    # 06:18 补发邮件重跑（事故时刻）
    freeze_clock("2026-11-04T06:18:53")
    rec = pa.save_prediction(
        period=2026294, predictions=_preds(), email_html="<html>mail</html>", source="email"
    )
    stored = _load(archive_env)["2026294"]

    # 核心断言：历史预测时间不被篡改
    assert stored["predicted_at"] == "2026-11-04T02:01:45"
    assert rec["predicted_at"] == "2026-11-04T02:01:45"
    # 归档时刻必须反映本次写入
    assert stored["archived_at"] == "2026-11-04T06:18:53"
    assert stored["archived_at"] != first["archived_at"]
    # 邮件信息仍被补全（原覆盖语义不变）
    assert stored["source"] == "email"


# ---------------------------------------------------------------------------
# 3. 显式传入优先（首次归档）
# ---------------------------------------------------------------------------

def test_explicit_predicted_at_is_used(archive_env, freeze_clock):
    """显式传 predicted_at="2026-11-04T02:01:45" → 归档记录用它（而非当时系统时间）。"""
    freeze_clock("2026-11-04T06:18:53")
    pa.save_prediction(
        period=2026294,
        predictions=_preds(),
        source="precomputed_reuse",
        predicted_at="2026-11-04T02:01:45",
    )
    stored = _load(archive_env)["2026294"]
    assert stored["predicted_at"] == "2026-11-04T02:01:45"
    # archived_at 仍是本次落盘时刻
    assert stored["archived_at"] == "2026-11-04T06:18:53"


# ---------------------------------------------------------------------------
# 4. 显式值优先于"保留原值"（同一运行内的小幅差异，未触发 H-2 拦截）
# ---------------------------------------------------------------------------

def test_explicit_predicted_at_overrides_preserved_value(archive_env, freeze_clock):
    """重复归档 + 显式传新值（与首次差 3m15s < 600s）→ 用显式值（显式 > 保留）。

    【H-2 2026-11-04】原用例显式传 05:30:00（与首次 02:01:45 差 3h28m），在新规则下
    会被判定为「重跑覆盖」而保留原值 —— 与本用例"显式优先"的意图冲突。故把显式值
    收进阈值带内（02:05:00），继续锁定"H-2 未触发时显式值仍然优先"这条语义；
    「超阈值被拦」由 test #8-1 单独覆盖（阈值本身不放宽）。
    """
    freeze_clock("2026-11-04T02:01:45")
    pa.save_prediction(period=2026294, predictions=_preds(), source="final_prediction")
    assert _load(archive_env)["2026294"]["predicted_at"] == "2026-11-04T02:01:45"

    freeze_clock("2026-11-04T06:18:53")
    pa.save_prediction(
        period=2026294,
        predictions=_preds(),
        source="email",
        predicted_at="2026-11-04T02:05:00",   # 与首次差 195s < 600s ⇒ 合法修正
    )
    stored = _load(archive_env)["2026294"]
    assert stored["predicted_at"] == "2026-11-04T02:05:00"
    assert stored["archived_at"] == "2026-11-04T06:18:53"


# ---------------------------------------------------------------------------
# 5. 真实事故路径：O-25 前置归档 → send_report 覆盖
# ---------------------------------------------------------------------------

def test_send_report_after_preposition_archive_keeps_time(archive_env, freeze_clock, tmp_path):
    """final_prediction 前置归档(02:01) → send_report 迟到覆盖(06:18) 时保留 02:01。"""
    freeze_clock("2026-11-04T02:01:45")
    first = pa.archive_prediction_if_absent(
        2026294, _preds(), source="final_prediction"
    )
    assert first["action"] == "archived"
    assert first["rec"]["predicted_at"] == "2026-11-04T02:01:45"

    freeze_clock("2026-11-04T06:18:53")
    rec = pa.save_prediction(
        period=2026294, predictions=_preds(), email_html="<html>mail</html>", source="email"
    )
    assert rec["predicted_at"] == "2026-11-04T02:01:45"
    assert rec["archived_at"] == "2026-11-04T06:18:53"
    # 幂等入口本身不重复写（回归 O-25 语义）
    again = pa.archive_prediction_if_absent(2026294, _preds(), source="final_prediction")
    assert again["action"] == "skipped"

    # 【方案(b) 扩展断言】payload 无时间字段 → 回读 logs 得到 02:01:45，
    # 归档里的 predicted_at 必须与 logs 同源，**绝不等于归档时刻 06:18:53**。
    logs_dir = tmp_path / "logs"
    _write_logs_doc(
        logs_dir, "final_prediction.json",
        {"next_period": "2026294", "prediction_time": "2026-11-04T02:01:45+08:00"},
    )
    assert azs._extract_predicted_at(_preds()) is None          # payload 确实无时间字段
    logs_time = azs._read_predicted_at_from_logs(logs_dir, 2026294, "precomputed_reuse")
    assert logs_time == "2026-11-04T02:01:45+08:00"
    assert logs_time[:19] == rec["predicted_at"]                # 与 logs 同源（02:01:45）
    assert rec["predicted_at"] != "2026-11-04T06:18:53"         # 未被归档时刻冒充


# ---------------------------------------------------------------------------
# 6. 兼容性：不传 predicted_at 的旧调用方不报错 / 空串按未传处理
# ---------------------------------------------------------------------------

def test_empty_predicted_at_falls_back_to_clock(archive_env, freeze_clock):
    """predicted_at="" 视同未传（向后兼容：旧调用方传空串也不报错）。"""
    freeze_clock("2026-11-04T02:01:45")
    rec = pa.save_prediction(period=2026295, predictions=_preds(), predicted_at="")
    assert rec["predicted_at"] == "2026-11-04T02:01:45"
    assert rec["archived_at"] == "2026-11-04T02:01:45"


# ---------------------------------------------------------------------------
# 7. 方案(b)：logs 落盘回读兜底（_read_predicted_at_from_logs）
# ---------------------------------------------------------------------------

def _write_logs_doc(logs_dir, filename, doc, raw_text=None):
    """在 tmp 日志目录写一份产物（raw_text 存在时直接写原文，用于坏 JSON 场景）。"""
    logs_dir.mkdir(parents=True, exist_ok=True)
    path = logs_dir / filename
    if raw_text is not None:
        path.write_text(raw_text, encoding="utf-8")
    else:
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_logs_fallback_requires_period_match(tmp_path):
    """期号匹配才采信；期号不匹配一律 None（关键防陈旧）。"""
    logs_dir = tmp_path / "logs"
    _write_logs_doc(
        logs_dir, "final_prediction.json",
        {"next_period": "2026294", "prediction_time": "2026-11-04T02:01:45+08:00"},
    )
    # 匹配 → 返回原时间（带时区串原样保留）
    assert azs._read_predicted_at_from_logs(logs_dir, 2026294, "precomputed_reuse") == (
        "2026-11-04T02:01:45+08:00"
    )
    # int / 数字字符串两种入参都支持
    assert azs._read_predicted_at_from_logs(logs_dir, "2026294", "precomputed_reuse") == (
        "2026-11-04T02:01:45+08:00"
    )
    # 期号不匹配 → 绝不用陈旧产物冒充本期
    assert azs._read_predicted_at_from_logs(logs_dir, 2026293, "precomputed_reuse") is None


def test_logs_fallback_skipped_for_instant_inference(tmp_path):
    """source 非 precomputed_reuse（即时推理）→ 不读盘，直接 None。"""
    logs_dir = tmp_path / "logs"
    _write_logs_doc(
        logs_dir, "final_prediction.json",
        {"next_period": "2026294", "prediction_time": "2026-11-04T02:01:45+08:00"},
    )
    assert azs._read_predicted_at_from_logs(
        logs_dir, 2026294, "instant_inference"
    ) is None


def test_logs_fallback_corrupt_json_returns_none(tmp_path):
    """文件损坏/非 dict/缺字段 → 返回 None 且绝不抛异常。"""
    logs_dir = tmp_path / "logs"
    _write_logs_doc(logs_dir, "final_prediction.json", None, raw_text="{ not-json ]")
    assert azs._read_predicted_at_from_logs(logs_dir, 2026294, "precomputed_reuse") is None
    # 顶层为 list 也降级 None
    _write_logs_doc(logs_dir, "final_prediction.json", None, raw_text="[1, 2, 3]")
    assert azs._read_predicted_at_from_logs(logs_dir, 2026294, "precomputed_reuse") is None
    # 期号对但没有任何时间字段 → None（不臆造）
    _write_logs_doc(logs_dir, "final_prediction.json", {"next_period": "2026294"})
    assert azs._read_predicted_at_from_logs(logs_dir, 2026294, "precomputed_reuse") is None
    # 目录不存在 → None
    assert azs._read_predicted_at_from_logs(
        tmp_path / "no_such_dir", 2026294, "precomputed_reuse"
    ) is None


def test_logs_fallback_prefers_final_then_pre_sale(tmp_path):
    """final_prediction.json 优先；其缺失/期号不符时才用 pre_sale_prediction.json。"""
    logs_dir = tmp_path / "logs"
    # 只有 pre_sale（final 缺失）
    _write_logs_doc(
        logs_dir, "pre_sale_prediction.json",
        {"next_period": "2026294", "pre_sale_time": "2026-11-04T02:02:52+08:00"},
    )
    assert azs._read_predicted_at_from_logs(logs_dir, 2026294, "precomputed_reuse") == (
        "2026-11-04T02:02:52+08:00"
    )
    # final 存在且期号匹配 → final 优先
    _write_logs_doc(
        logs_dir, "final_prediction.json",
        {"next_period": "2026294", "prediction_time": "2026-11-04T02:01:45+08:00"},
    )
    assert azs._read_predicted_at_from_logs(logs_dir, 2026294, "precomputed_reuse") == (
        "2026-11-04T02:01:45+08:00"
    )
    # final 期号陈旧（上期）→ 落到 pre_sale（本期）
    _write_logs_doc(
        logs_dir, "final_prediction.json",
        {"next_period": "2026293", "prediction_time": "2026-11-03T02:01:00+08:00"},
    )
    assert azs._read_predicted_at_from_logs(logs_dir, 2026294, "precomputed_reuse") == (
        "2026-11-04T02:02:52+08:00"
    )


def test_logs_fallback_feeds_archive_when_payload_has_no_time(archive_env, freeze_clock, tmp_path):
    """端到端：payload 无时间字段 + 首次入库在 06:18 → predicted_at 取 logs 的 02:01:45。"""
    logs_dir = tmp_path / "logs"
    _write_logs_doc(
        logs_dir, "final_prediction.json",
        {"next_period": "2026294", "prediction_time": "2026-11-04T02:01:45+08:00"},
    )
    payload = _preds()
    assert azs._extract_predicted_at(payload) is None  # ① 空
    fallback = azs._read_predicted_at_from_logs(logs_dir, 2026294, "precomputed_reuse")

    freeze_clock("2026-11-04T06:18:53")  # ② 首次入库发生在 06:18
    rec = pa.save_prediction(
        period=2026294, predictions=payload, source="precomputed_reuse", predicted_at=fallback
    )
    stored = _load(archive_env)["2026294"]
    assert stored["predicted_at"] == "2026-11-04T02:01:45+08:00"   # 与 logs 同源
    assert stored["archived_at"] == "2026-11-04T06:18:53"          # 归档时刻单独可审计
    assert rec["predicted_at"] == "2026-11-04T02:01:45+08:00"


# ---------------------------------------------------------------------------
# 8. H-2：重跑覆盖拦截（显式值比已归档值晚 > PREDICTED_AT_REWIND_TOLERANCE_S 秒）
# ---------------------------------------------------------------------------

class _RecordingLogger:
    """捕获 pa.logger 的 (level, message) 序列（避免依赖全局 logging 配置）。"""

    def __init__(self):
        self.records = []

    def _log(self, level, msg, *args, **_kwargs):
        text = str(msg)
        if args:
            try:
                text = text % args
            except Exception:
                text = text + " " + " ".join(str(a) for a in args)
        self.records.append((level, text))

    def debug(self, msg, *args, **kwargs):
        self._log("DEBUG", msg, *args, **kwargs)

    def info(self, msg, *args, **kwargs):
        self._log("INFO", msg, *args, **kwargs)

    def warning(self, msg, *args, **kwargs):
        self._log("WARNING", msg, *args, **kwargs)

    def error(self, msg, *args, **kwargs):
        self._log("ERROR", msg, *args, **kwargs)

    def warnings(self):
        return [text for level, text in self.records if level == "WARNING"]


def _first_archive_0201(archive_env, freeze_clock):
    """辅助：以 02:01:45 完成首次归档（不传 predicted_at）。"""
    freeze_clock("2026-11-04T02:01:45")
    pa.save_prediction(period=2026294, predictions=_preds(), source="final_prediction")
    assert _load(archive_env)["2026294"]["predicted_at"] == "2026-11-04T02:01:45"


def test_h2_rewind_beyond_tolerance_keeps_original(archive_env, freeze_clock, monkeypatch):
    """H-2-1 超阈值（02:01:45 → 06:18:53，差 4h17m）→ 保留原值 + WARNING 留痕。"""
    recorder = _RecordingLogger()
    monkeypatch.setattr(pa, "logger", recorder, raising=True)
    assert pa.PREDICTED_AT_REWIND_TOLERANCE_S == 600

    _first_archive_0201(archive_env, freeze_clock)

    freeze_clock("2026-11-04T06:18:53")
    rec = pa.save_prediction(
        period=2026294,
        predictions=_preds(),
        source="email",
        predicted_at="2026-11-04T06:18:53",   # 全周期重跑后 final 的「新」时间
    )
    stored = _load(archive_env)["2026294"]
    # 核心断言：历史预测时间被保住
    assert stored["predicted_at"] == "2026-11-04T02:01:45"
    assert rec["predicted_at"] == "2026-11-04T02:01:45"
    # 但本次确实又写了一次（archived_at 更新）
    assert stored["archived_at"] == "2026-11-04T06:18:53"
    # WARNING 必须能让人一眼看出发生了什么
    warns = recorder.warnings()
    assert warns, "H-2 拦截必须留 WARNING"
    assert any("重跑覆盖" in w and "保留原值" in w for w in warns)
    assert any("2026-11-04T06:18:53" in w and "2026-11-04T02:01:45" in w for w in warns)
    assert any("分钟" in w and "600" in w for w in warns)


def test_h2_within_tolerance_adopts_explicit_value(archive_env, freeze_clock, monkeypatch):
    """H-2-2 未超阈值（差 3m15s）→ 采用显式值，且**不**产生拦截 WARNING。"""
    recorder = _RecordingLogger()
    monkeypatch.setattr(pa, "logger", recorder, raising=True)

    _first_archive_0201(archive_env, freeze_clock)

    freeze_clock("2026-11-04T06:18:53")
    pa.save_prediction(
        period=2026294,
        predictions=_preds(),
        source="email",
        predicted_at="2026-11-04T02:05:00",   # 195s < 600s
    )
    stored = _load(archive_env)["2026294"]
    assert stored["predicted_at"] == "2026-11-04T02:05:00"
    assert stored["archived_at"] == "2026-11-04T06:18:53"
    assert not any("重跑覆盖" in w for w in recorder.warnings())


def test_h2_earlier_explicit_value_is_adopted(archive_env, freeze_clock, monkeypatch):
    """H-2-3 显式值**更早**（01:30:00 < 02:01:45）→ 直接采用，不受阈值限制。"""
    recorder = _RecordingLogger()
    monkeypatch.setattr(pa, "logger", recorder, raising=True)

    _first_archive_0201(archive_env, freeze_clock)

    freeze_clock("2026-11-04T06:18:53")
    pa.save_prediction(
        period=2026294,
        predictions=_preds(),
        source="email",
        predicted_at="2026-11-04T01:30:00",
    )
    stored = _load(archive_env)["2026294"]
    assert stored["predicted_at"] == "2026-11-04T01:30:00"
    assert stored["archived_at"] == "2026-11-04T06:18:53"
    assert not any("重跑覆盖" in w for w in recorder.warnings())


def test_h2_unparsable_explicit_value_is_rejected(archive_env, freeze_clock, monkeypatch):
    """H-2-R3 不可解析的显式值**被拒绝**：不写入 predicted_at，且有 WARNING 留痕。

    背景（QA 场景 9）：旧实现"解析失败 ⇒ 沿用显式值"，会把 "not-a-time" 写进归档，
    此后该期 ``_prev_dt`` 永远为 None ⇒ H-2 重跑覆盖守卫对该期**永久失效**
    （污染后的下一次 06:18:53 重跑被直接采纳且无 WARNING）。
    """
    recorder = _RecordingLogger()
    monkeypatch.setattr(pa, "logger", recorder, raising=True)

    # ① 有原值 ⇒ 拒绝显式值后回落 tier②：保留原值
    _first_archive_0201(archive_env, freeze_clock)
    freeze_clock("2026-11-04T06:18:53")
    rec = pa.save_prediction(
        period=2026294,
        predictions=_preds(),
        source="email",
        predicted_at="not-a-time",
    )
    stored = _load(archive_env)["2026294"]
    assert stored["predicted_at"] == "2026-11-04T02:01:45"   # 原值，未被垃圾串污染
    assert rec["predicted_at"] == "2026-11-04T02:01:45"
    assert stored["archived_at"] == "2026-11-04T06:18:53"
    warns = recorder.warnings()
    assert any("不可解析" in w and "拒绝" in w for w in warns), warns
    assert any("not-a-time" in w for w in warns)             # 留痕带原始值

    # ② 首建（无原值）⇒ 拒绝显式值后回落 tier③：now() 兜底，且**不等于**垃圾串
    rec_new = pa.save_prediction(
        period=2026297,
        predictions=_preds(),
        source="email",
        predicted_at="2026-13-45T99:99:99",                  # 非法但形似 ISO
    )
    assert rec_new["predicted_at"] == "2026-11-04T06:18:53"   # 冻结时钟的 now()
    assert rec_new["predicted_at"] != "2026-13-45T99:99:99"
    assert any("2026-13-45T99:99:99" in w for w in recorder.warnings())


def test_h2_unparsable_value_does_not_disable_guard_for_that_period(archive_env, freeze_clock, monkeypatch):
    """H-2-R3 回归锁：一次不可解析值之后，该期守卫**仍然有效**（不再永久失效）。"""
    recorder = _RecordingLogger()
    monkeypatch.setattr(pa, "logger", recorder, raising=True)

    _first_archive_0201(archive_env, freeze_clock)

    # 先污染一次（被拒绝，不落盘）
    freeze_clock("2026-11-04T04:00:00")
    pa.save_prediction(period=2026294, predictions=_preds(), predicted_at="not-a-time")
    assert _load(archive_env)["2026294"]["predicted_at"] == "2026-11-04T02:01:45"

    # 再来一次真正的重跑覆盖（06:18:53，晚 4h17m）⇒ 守卫必须仍在岗
    freeze_clock("2026-11-04T06:18:53")
    pa.save_prediction(
        period=2026294, predictions=_preds(), predicted_at="2026-11-04T06:18:53"
    )
    stored = _load(archive_env)["2026294"]
    assert stored["predicted_at"] == "2026-11-04T02:01:45"
    assert any("重跑覆盖" in w for w in recorder.warnings())


def test_h2_guard_only_applies_to_explicit_value(archive_env, freeze_clock):
    """H-2 边界：tier②（未传值）与 tier③（首次归档）不受该校验影响。"""
    freeze_clock("2026-11-04T02:01:45")
    rec_first = pa.save_prediction(period=2026296, predictions=_preds())   # tier③
    assert rec_first["predicted_at"] == "2026-11-04T02:01:45"

    freeze_clock("2026-11-04T06:18:53")
    rec_second = pa.save_prediction(period=2026296, predictions=_preds())  # tier②
    assert rec_second["predicted_at"] == "2026-11-04T02:01:45"            # 保留
    assert rec_second["archived_at"] == "2026-11-04T06:18:53"


# ---------------------------------------------------------------------------
# 9. 阈值边界（锁 '>' 而非 '>='）与混合时区（H-2-R1 回归锁）
# ---------------------------------------------------------------------------

def test_h2_boundary_600_exact_is_not_blocked(archive_env, freeze_clock, monkeypatch):
    """差**恰好** 600s ⇒ 采用显式值（锁定比较是 `>` 而不是 `>=`）。"""
    recorder = _RecordingLogger()
    monkeypatch.setattr(pa, "logger", recorder, raising=True)
    assert pa.PREDICTED_AT_REWIND_TOLERANCE_S == 600

    _first_archive_0201(archive_env, freeze_clock)          # 02:01:45

    freeze_clock("2026-11-04T06:18:53")
    pa.save_prediction(
        period=2026294,
        predictions=_preds(),
        source="email",
        predicted_at="2026-11-04T02:11:45",                 # 恰好 +600s
    )
    stored = _load(archive_env)["2026294"]
    assert stored["predicted_at"] == "2026-11-04T02:11:45"   # 未被拦
    assert stored["archived_at"] == "2026-11-04T06:18:53"
    assert not any("重跑覆盖" in w for w in recorder.warnings())


def test_h2_boundary_601_is_blocked(archive_env, freeze_clock, monkeypatch):
    """差 601s ⇒ 保留原值（越过阈值 1 秒即拦）。"""
    recorder = _RecordingLogger()
    monkeypatch.setattr(pa, "logger", recorder, raising=True)

    _first_archive_0201(archive_env, freeze_clock)          # 02:01:45

    freeze_clock("2026-11-04T06:18:53")
    pa.save_prediction(
        period=2026294,
        predictions=_preds(),
        source="email",
        predicted_at="2026-11-04T02:11:46",                 # +601s
    )
    stored = _load(archive_env)["2026294"]
    assert stored["predicted_at"] == "2026-11-04T02:01:45"   # 被拦，保留原值
    assert stored["archived_at"] == "2026-11-04T06:18:53"
    assert any("重跑覆盖" in w for w in recorder.warnings())


def test_h2_mixed_timezone_does_not_raise(archive_env, freeze_clock, monkeypatch):
    """H-2-R1：归档 naive + 显式 `+08:00`（生产实际组合）⇒ 不抛 TypeError 且正确拦截。"""
    recorder = _RecordingLogger()
    monkeypatch.setattr(pa, "logger", recorder, raising=True)

    _first_archive_0201(archive_env, freeze_clock)           # 归档内是 naive 串
    stored_before = _load(archive_env)["2026294"]["predicted_at"]
    assert "+" not in stored_before and stored_before == "2026-11-04T02:01:45"

    freeze_clock("2026-11-04T06:18:53")
    # 显式值带 +08:00（logs 产物的真实形态）；不抛异常
    pa.save_prediction(
        period=2026294,
        predictions=_preds(),
        source="email",
        predicted_at="2026-11-04T06:18:53+08:00",
    )
    stored = _load(archive_env)["2026294"]
    # 真实时刻差 = 4h17m ⇒ 必须拦（naive 侧按 +08:00 补齐后才对得上）
    assert stored["predicted_at"] == "2026-11-04T02:01:45"
    assert any("重跑覆盖" in w for w in recorder.warnings())


def test_h2_utc_offset_strings_compare_by_real_instant(archive_env, freeze_clock, monkeypatch):
    """H-2-R1：显式 `+00:00` 时必须按**真实时刻**比较（修 QA 8e/8g 的漏拦）。

    · 同一真实时刻（本地 naive 02:01:45 ≡ UTC 18:01:45 前一日）⇒ 差 0 ⇒ 不拦；
    · 真实晚 1200s ⇒ 差 1200 > 600 ⇒ **必须拦**（旧实现算成 −27600s 静默漏拦）。
    """
    recorder = _RecordingLogger()
    monkeypatch.setattr(pa, "logger", recorder, raising=True)

    _first_archive_0201(archive_env, freeze_clock)           # 02:01:45 (+08:00 语义)

    # ① 同一真实时刻：+08:00 的 02:01:45 == +00:00 的 2026-11-03T18:01:45
    freeze_clock("2026-11-04T06:18:53")
    pa.save_prediction(
        period=2026294,
        predictions=_preds(),
        source="email",
        predicted_at="2026-11-03T18:01:45+00:00",
    )
    stored = _load(archive_env)["2026294"]
    assert stored["predicted_at"] == "2026-11-03T18:01:45+00:00"   # 差 0，不拦
    assert not any("重跑覆盖" in w for w in recorder.warnings())

    # ② 真实晚 1200s：+00:00 的 18:21:45 == 本地 02:21:45
    pa.save_prediction(
        period=2026294,
        predictions=_preds(),
        source="email",
        predicted_at="2026-11-03T18:21:45+00:00",
    )
    stored2 = _load(archive_env)["2026294"]
    assert stored2["predicted_at"] == "2026-11-03T18:01:45+00:00"  # 拦下，保留上一值
    warns = recorder.warnings()
    assert any("重跑覆盖" in w and "20.0 分钟" in w for w in warns), warns
