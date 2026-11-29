"""tests/unit/test_production_write_isolation.py

【O-8 防回归总闸】任何 pytest 用例都不得写生产台账 / 生产状态 / 生产数据。

2026-09-27 事故复盘催生本文件的三层断言：
  L1 **清单完整性**：``ISOLATION_TARGET_MODULES`` 每个模块可导入；``ISOLATION_EXEMPT_CONSTANTS``
     每个 key 都真实存在（防“写了豁免却拼写错误 -> 实际上漏隔离仍在裸奔”）。
  L2 **运行时覆盖**：在 autouse 隔离夹具生效的上下文里，凡符合写路径命名、
     且解析值落在生产根目录、且未豁免的模块级常量，都必须已在沙盒内。
     ——将来谁再新增 ``_XXX_FILE``，此断言会先红，不必等人肉发现污染。
  L3 **行为验证**：直接调用高擎的日常写入口（write_card / log_error / save_version /
     merit_ledger），断言生产文件**字节未变**，同时沙盒侧确有产物落地（防“写被吞 = 假绿”）。

此外对哨兵自身做自测（``sentinel_classify`` / ``sentinel_diff`` / ``sentinel_scan_markers``）：
防回归设施同样是代码，没有自测就等于不存在。
"""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from tests.conftest import (
    ISOLATION_EXEMPT_CONSTANTS,
    ISOLATION_TARGET_MODULES,
    _resolves_under_production,
    _seed_from_production,
    isolate_module_paths,
    production_roots,
    sentinel_classify,
    sentinel_diff,
    sentinel_scan_markers,
    sentinel_snapshot,
)

_LOGGER = logging.getLogger("tests.unit.production_write_isolation")


def _sha256_and_size(path: Path) -> tuple[str, int]:
    """返回文件的 sha256 与字节数（缺失文件返回空串与 -1）。"""
    if not path.exists():
        return ("", -1)
    data = path.read_bytes()
    return (hashlib.sha256(data).hexdigest(), len(data))


def _synthetic_card(card_id: str = "DC-ISOLATION-TEST-K1-0000000") -> dict[str, Any]:
    """最小合法的方向卡 dict（write_card 接受 dict，无需构造 DirectionCard）。"""
    return {
        "card_id": card_id,
        "generated_at": "2026-09-27T00:00:00.000000+08:00",
        "data_fingerprint": "ISOLATION_PROBE",
        "state_signature": {"generated_at": "2026-09-27T00:00:00.000000+08:00"},
        "knob": "K1",
        "direction": {"category": "short_window_break", "summary": "隔离探针", "readings": {}},
        "strength": "L0_OBSERVE",
        "bound": 0.0,
        "gate_verdict": "BELOW_GATE",
        "evidence": {
            "paired_diff": None,
            "p_perm": None,
            "fdr_q": None,
            "n": None,
            "n_perm": None,
            "seed": None,
            "note": "隔离探针：不得出现在生产台账",
        },
        "rationale": {
            "thought_tags": ["short_window_deviation"],
            "evidence_refs": ["short_window_break:NA"],
            "counter_evidence": "无（本卡为隔离探针）",
        },
        "valid_until": "2026-09-28T00:00:00.000000+08:00",
        "applied": False,
        "rollback_token": f"RB-{card_id}-00000000",
    }


# ═══════════════════════════════════════════════════════════════
# L1 · 清单完整性
# ═══════════════════════════════════════════════════════════════


def test_isolation_registry_non_empty():
    """隔离清单不得为空（防止有人误删整份清单后 CI 还全绿）。"""
    assert len(ISOLATION_TARGET_MODULES) >= 10, "隔离模块清单异常收窄，疑似被误改"
    assert "src.core.self_learn_guidance.card_ledger" in ISOLATION_TARGET_MODULES, (
        "card_ledger 是方向卡台账的唯一真实写入者，缺席即复现 2026-09-27 事故"
    )
    assert "src.core.data.collector" in ISOLATION_TARGET_MODULES
    assert "src.core.utils.error_handler" in ISOLATION_TARGET_MODULES


@pytest.mark.parametrize("modname", ISOLATION_TARGET_MODULES)
def test_isolation_target_module_importable(modname):
    """清单里的每个模块都必须能导入 —— 导入失败会被 fixture 静默跳过，等于没隔离。"""
    import importlib

    mod = importlib.import_module(modname)
    assert mod is not None
    for attr in dir(mod):
        if not attr.isupper() or not attr.endswith(("_PATH", "_DIR", "_FILE")):
            continue
        key = f"{modname}.{attr}"
        if key in ISOLATION_EXEMPT_CONSTANTS:
            continue
        try:
            value = getattr(mod, attr)
        except Exception:  # 惰性/moduleproperty 属性：无法静态判定，跳过
            continue
        if not isinstance(value, (str, Path)):
            continue
        # 落在生产根目录的写路径常量，要么已被重定向（见 L2），要么在豁免表内
        assert not _resolves_under_production(value), (
            f"{key} 仍指向生产路径 {value}：请加入隔离（多数情况自动生效）"
            f"或以充分理由写入 ISOLATION_EXEMPT_CONSTANTS"
        )


def test_exempt_constants_are_real_and_documented():
    """每个豁免都必须真实存在且写明理由（禁止靠拼错的 key 绕过隔离）。"""
    import importlib

    for key, reason in ISOLATION_EXEMPT_CONSTANTS.items():
        modname, _, attr = key.rpartition(".")
        assert modname and attr, f"豁免 key 格式应为 '模块.常量'，实际: {key}"
        assert len(reason.strip()) >= 10, f"豁免 {key} 未写明理由"
        mod = importlib.import_module(modname)
        assert hasattr(mod, attr), f"豁免 {key} 指向不存在的常量（拼写错误？）"


# ═══════════════════════════════════════════════════════════════
# L2 · 运行时覆盖（autouse 夹具已在其它用例语境生效，这里显式再跑一遍可复用的 API）
# ═══════════════════════════════════════════════════════════════


def test_module_isolation_redirects_write_constants(tmp_path, monkeypatch):
    """``isolate_module_paths`` 必须把命中规则的常量全部搬出生产根。"""
    sandbox = tmp_path / "probe_sandbox"
    sandbox.mkdir(parents=True, exist_ok=True)
    applied = isolate_module_paths(sandbox, monkeypatch)
    assert applied, "隔离未命中任何常量 —— 反射规则或清单失效"

    import importlib

    for modname, attrs in applied.items():
        mod = importlib.import_module(modname)
        for attr in attrs:
            value = getattr(mod, attr)
            assert str(value).startswith(str(sandbox)), (
                f"{modname}.{attr} 未被重定向到沙盒: {value}"
            )
            assert not _resolves_under_production(value), f"{modname}.{attr} 仍在生产根内"


# ═══════════════════════════════════════════════════════════════
# L3 · 行为验证：真实写入口的产物必须落在沙盒
# ═══════════════════════════════════════════════════════════════


def test_write_card_never_touches_production(tmp_path, monkeypatch):
    """方向卡写入案：生产 direction_cards_latest.json 字节不变 + 沙盒确有产物。"""
    from src.core.config import LOGS_DIR
    from src.core.self_learn_guidance import card_ledger

    prod_latest = LOGS_DIR / "direction_cards" / "direction_cards_latest.json"
    before = _sha256_and_size(prod_latest)

    card_ledger.write_card(_synthetic_card(), rejected=False)

    after = _sha256_and_size(prod_latest)
    assert before == after, "write_card 触碰了生产 direction_cards_latest.json"

    sandboxed = card_ledger._LEDGER_DIR / "direction_cards_latest.json"
    assert sandboxed.exists(), "卡片未落到沙盒（写入被吞 -> 用例会假绿）"
    payload = json.loads(sandboxed.read_text(encoding="utf-8"))
    assert any(c.get("data_fingerprint") == "ISOLATION_PROBE" for c in payload.get("accepted", []))


def test_error_logger_never_touches_production(tmp_path, monkeypatch):
    """错误台账案：生产 logs/errors/errors_<今日>.jsonl 字节不变。"""
    from datetime import datetime

    from src.core.config import LOGS_DIR
    from src.core.utils.error_handler import error_logger

    today = datetime.now().strftime("%Y%m%d")
    prod_errors = LOGS_DIR / "errors" / f"errors_{today}.jsonl"
    before = _sha256_and_size(prod_errors)

    error_logger.log_error(RuntimeError("隔离探针"), operation="isolation_probe")

    after = _sha256_and_size(prod_errors)
    assert before == after, "log_error 触碰了生产错误台账"

    written = sorted(error_logger.log_dir.glob("errors_*.jsonl"))
    assert written, "错误记录未落到沙盒"
    assert "isolation_probe" in written[-1].read_text(encoding="utf-8")


def test_data_version_manager_never_touches_production(tmp_path, monkeypatch):
    """数据版本案：生产 models/data_version.json 字节不变（2026-09-27 直接受害者）。"""
    from src.core.config import MODELS_DIR
    from src.core.data.collector import DataVersionManager

    prod_version = MODELS_DIR / "data_version.json"
    before = _sha256_and_size(prod_version)

    df = pd.DataFrame({"period": ["2026001", "2026002"], "wan": [1, 2]})
    DataVersionManager().save_version(df, source="test")

    after = _sha256_and_size(prod_version)
    assert before == after, "save_version 触碰了生产 data_version.json"

    manager = DataVersionManager()
    assert str(manager.version_file) != str(prod_version)
    assert manager.version_file.exists(), "版本记录未落到沙盒"


def test_collector_data_paths_are_seeded_from_production(tmp_path, monkeypatch):
    """采集器的读写路径重定向后，仍能以真实数据做种子（读语义不退化）。"""
    from src.core.config import PROCESSED_DATA_DIR, RAW_DATA_DIR
    from src.core.data.collector import PL5DataCollectorV8

    collector = PL5DataCollectorV8()
    # 写路径必须不在生产根内
    assert not _resolves_under_production(collector.processed_data_path)
    assert not _resolves_under_production(collector.raw_data_path)
    # 读语义必须与生产一致：种子文件存在且内容与生产相同
    prod_csv = PROCESSED_DATA_DIR / "pl5_processed.csv"
    prod_txt = RAW_DATA_DIR / "pl5_history.txt"
    if prod_csv.exists():
        assert collector.processed_data_path.exists(), "种子未复制 -> 采集器读语义被改变"
        assert _sha256_and_size(prod_csv) == _sha256_and_size(collector.processed_data_path)
    if prod_txt.exists():
        assert _sha256_and_size(prod_txt) == _sha256_and_size(collector.raw_data_path)


def test_merit_ledger_writes_only_sandbox(tmp_path, monkeypatch):
    """战绩台账案：生产 merit_ledger.json 字节不变，且沙盒侧确实重算出了非空结果。"""
    from src.core.config import LOGS_DIR
    from src.core.learning import experience_replay as er

    prod_merit = LOGS_DIR / "experience_replay" / "merit_ledger.json"
    before = _sha256_and_size(prod_merit)

    ledger = er.merit_ledger()

    after = _sha256_and_size(prod_merit)
    assert before == after, "merit_ledger() 触碰了生产 merit_ledger.json"
    # 只读输入仍指向生产 —— 这是显式豁免的预期效果（隔离不得抽空输入样本）
    assert _resolves_under_production(er._PREDICTION_FILE), (
        "_PREDICTION_FILE 被误隔离：merit 会退化为空样本，改变派生台账语义"
    )
    assert isinstance(ledger, dict) and ledger, "沙盒侧未产出战绩结果"
    assert er._MERIT_FILE.exists(), "战绩未落到沙盒"


# ═══════════════════════════════════════════════════════════════
# 哨兵自测：防回归设施自身也必须有测试
# ═══════════════════════════════════════════════════════════════


def test_sentinel_classify_tiers():
    """共享写槽与模型缓存不得被判为硬失败，生产台账必须被判为硬失败。"""
    assert sentinel_classify("logs/pl5_guard.log") == "live"
    assert sentinel_classify("logs/system.log") == "live"
    assert sentinel_classify("logs/errors/errors_20260927.jsonl") == "hard"
    assert sentinel_classify("logs/direction_cards/direction_cards_latest.json") == "hard"
    assert sentinel_classify("models/data_version.json") == "hard"
    assert sentinel_classify("models/cache/aa/bb.cache") == "warn"


def test_sentinel_diff_detects_new_removed_and_modified(tmp_path, monkeypatch):
    """哨兵要能分辨新增 / 消失 / 修改三类变更。"""
    changes = sentinel_diff(
        {"logs/errors/a.jsonl": (10, 111)},
        {
            "logs/errors/a.jsonl": (20, 222),  # modified -> hard
            "logs/errors/c.jsonl": (5, 333),  # new -> hard
        },
    )
    assert any("c.jsonl" in item for item in changes["hard"])
    assert any("a.jsonl" in item for item in changes["hard"])

    removed = sentinel_diff({"logs/errors/a.jsonl": (10, 111)}, {})
    assert any("文件消失" in item for item in removed["hard"])


def test_sentinel_scan_markers_flags_synthetic_lines(tmp_path, monkeypatch):
    """共享写槽新增内容里出现测试夹具字样 -> 必须被标记捕获。"""
    import tests.conftest as conftest_mod

    monkeypatch.setattr(conftest_mod, "project_root", tmp_path)
    target = tmp_path / "logs" / "system.log"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("正常生产行\n", encoding="utf-8")
    baseline = 0
    with open(target, "a", encoding="utf-8") as handle:
        handle.write('{"operation":"test_operation","component":"test_component"}\n')

    markers = sentinel_scan_markers("logs/system.log", baseline)
    # 从头扫描时也会命中 prod 行里的字符集吗？不会 —— 只匹配明确的合成标记
    assert "test_operation" in markers


def test_production_roots_are_the_real_roots():
    """production_roots 必须落到项目真实的四大生产根，而不是某个沙盒。"""
    roots = {str(p) for p in production_roots()}
    joined = " | ".join(sorted(roots))
    assert "logs" in joined and "models" in joined and "data" in joined and "health" in joined
    assert "tmp" not in joined.replace("pl5_pytest", ""), "生产根不应指向临时目录"


def test_seed_helper_copies_real_content(tmp_path, monkeypatch):
    """``_seed_from_production``：源存在即复制同内容；源缺失不抛。"""
    from src.core.config import RAW_DATA_DIR

    target = tmp_path / "seed_history.txt"
    _seed_from_production("data/raw/pl5_history.txt", target)
    source = RAW_DATA_DIR / "pl5_history.txt"
    if source.exists():
        assert _sha256_and_size(source) == _sha256_and_size(target)
    else:  # 源缺失时不得抛异常（仅记录），且不生成空壳之外的东西
        assert not target.exists()

    missing = tmp_path / "seed_missing.txt"
    _seed_from_production("data/raw/__definitely_missing__.txt", missing)
    assert not missing.exists()


def test_full_snapshot_is_reproducible():
    """连续两次快照（无写入发生时）必须完全一致 —— 否则哨兵会天天误报。

    常驻基础设施（guard / keepalive / sentinel）持续往自己的日志槽追加，属外部噪声，
    不计入本断言；它们是否被污染由 ``sentinel_scan_markers`` 那一层负责。
    """
    first = sentinel_snapshot()
    second = sentinel_snapshot()

    quiet = sorted(set(first) & set(second))
    quiet = [k for k in quiet if sentinel_classify(k) != "live"]

    created_or_removed = [k for k in set(first) ^ set(second) if sentinel_classify(k) != "live"]
    assert not created_or_removed, f"快照不稳定，增减项: {created_or_removed[:5]}"

    mismatch = [k for k in quiet if first[k] != second[k]]
    assert not mismatch, f"快照元数据不稳定: {mismatch[:5]}"
