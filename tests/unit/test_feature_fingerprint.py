"""回归锁：特征工程「输入指纹」统计口径。

冻结四件事：
  c1  仅有**真实指纹**的打点才参与去重统计；插桩前的旧日志（无 [FE-FP]）必须拒绝给结论
      —— 否则 20 次会被误并成 1 个指纹，得出「可省 95%」的假结论
  c2  [FE-FP] 行与随后的 FEATURE_ENGINEERING duration 正确配对
  c3  可省时长 = Σ(重复次数−1) × 该指纹单次时长
  c4  任务归因（任务内重复 = 调用次数 − 唯一指纹数）
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _load():
    path = os.path.join(ROOT, "scripts", "feature_input_fingerprint.py")
    spec = importlib.util.spec_from_file_location("fefp_lock", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FEFP = _load()


def _fp(md5, rows=7753):
    return (
        f"[00:00:01] [INFO] [FE-FP] {md5} rows={rows} last=2026278 draw=5-8-3-8-3 "
        f"top=None method=rfe contract=1"
    )


def _dur(sec):
    return f"[00:13:49] [INFO] [OPERATION_SUCCESS] FEATURE_ENGINEERING | duration={sec*1000:.2f}ms"


LOG_OK = "\n".join(
    [
        "[00:00:00] [INFO] 执行任务: deep_strategy_optimization",
        _fp("aaaaaaaaaaaa"),
        _dur(800.0),
        "[00:14:00] [INFO] 执行任务: deep_strategy_optimization",
        _fp("aaaaaaaaaaaa"),          # 同指纹 ⇒ 可复用
        _dur(820.0),
        "[00:28:00] [INFO] 执行任务: training",
        _fp("aaaaaaaaaaaa"),          # 同指纹（跨任务）
        _dur(810.0),
        "[00:42:00] [INFO] 执行任务: training",
        _fp("bbbbbbbbbbbb"),          # 不同指纹（例如不同 select_top）
        _dur(300.0),
    ]
) + "\n"

# 插桩前的旧日志：只有 duration，没有 [FE-FP]
LOG_OLD = "\n".join(
    [f"[00:0{i}:00] [INFO] 执行任务: training\n{_dur(800.0)}" for i in range(3)]
) + "\n"


def _write(tmp_path, text, name="log.txt"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return str(p)


def test_c1_real_fingerprints_are_counted(tmp_path):
    res = FEFP.summarize(FEFP.parse(_write(tmp_path, LOG_OK)))
    assert res["calls"] == 4
    assert res["unique_fingerprints"] == 2
    assert res["total_seconds"] == 800.0 + 820.0 + 810.0 + 300.0


def test_c1b_old_log_without_fingerprints_is_refused(tmp_path):
    parsed = FEFP.parse(_write(tmp_path, LOG_OLD))
    assert len(parsed["rows"]) == 3
    assert FEFP.summarize(parsed) is None, "无真实指纹时必须拒绝给结论（曾误并成 1 个指纹）"


def test_c1c_main_exits_3_on_old_log(tmp_path):
    rc = FEFP.main(
        ["--log", _write(tmp_path, LOG_OLD), "--json-out", str(tmp_path / "o.json"), "--quiet"]
    )
    assert rc == 3
    assert not (tmp_path / "o.json").exists(), "拒绝时不应产出 JSON（避免下游误用）"


def test_c2_pairing_is_sequential(tmp_path):
    parsed = FEFP.parse(_write(tmp_path, LOG_OK))
    fps = [r[1] for r in parsed["rows"]]
    assert fps == ["aaaaaaaaaaaa", "aaaaaaaaaaaa", "aaaaaaaaaaaa", "bbbbbbbbbbbb"]
    secs = [r[3] for r in parsed["rows"]]
    assert secs == [800.0, 820.0, 810.0, 300.0]


def test_c3_saveable_is_dup_times_per_call(tmp_path):
    res = FEFP.summarize(FEFP.parse(_write(tmp_path, LOG_OK)))
    g = [x for x in res["groups"] if x["fingerprint"] == "aaaaaaaaaaaa"][0]
    assert g["count"] == 3
    assert g["per_call"] == (800.0 + 820.0 + 810.0) / 3
    assert g["duplicate_calls"] == 2
    assert g["saveable_seconds"] == pytest_approx(g["per_call"] * 2)
    assert res["saveable_seconds"] == pytest_approx(g["per_call"] * 2)


def pytest_approx(v):
    import pytest

    return pytest.approx(v)


def test_c4_task_attribution(tmp_path):
    res = FEFP.summarize(FEFP.parse(_write(tmp_path, LOG_OK)))
    by = {t["task"]: t for t in res["by_task"]}
    assert by["deep_strategy_optimization"]["calls"] == 2
    assert by["deep_strategy_optimization"]["unique_fingerprints"] == 1
    assert by["deep_strategy_optimization"]["intra_task_duplicates"] == 1
    assert by["training"]["calls"] == 2
    assert by["training"]["intra_task_duplicates"] == 0  # 两个不同指纹


def test_c5_json_shape(tmp_path):
    out = tmp_path / "fp.json"
    rc = FEFP.main(["--log", _write(tmp_path, LOG_OK), "--json-out", str(out), "--quiet"])
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    for k in ("calls", "unique_fingerprints", "total_seconds", "saveable_seconds",
              "groups", "by_task", "unfingerprinted_calls"):
        assert k in data
    assert data["unfingerprinted_calls"] == 0
