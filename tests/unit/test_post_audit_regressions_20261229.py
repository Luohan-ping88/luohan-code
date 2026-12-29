"""提交后审计回归锁（2026-12-29）。

锁定的三个缺陷都属于「看似接线/原子，实则出口不一致或并发不安全」这一类：

1. 校准层只接在 final 出口：``send_report`` 优先复用 ``pre_sale_prediction.json``
   作为邮件与归档预测 ⇒ 校准在客户出口空转，且 final/pre_sale 两份产物口径
   分叉会触发 C5 确定性自检（O-42 同型：两份预测不一致 0/5）每晚误报。
2. 归档写入共用固定 ``prediction_archive.tmp``：多入口（预测前置归档 / 邮件落盘
   / 对账 / 手工 repair CLI）并发时交错写入，半截 JSON 经 replace 发布为正式
   归档 ⇒ 整库命中统计损坏，且读回校验在替换后才失败、无法回滚。
3. 启动锁 mtime 从不刷新：``cycle_recovery`` 以「mtime 超 15min ⇒ 无持有者」
   判陈旧并删除，仍被持有的锁会被误删；POSIX 上 unlink 后新启动器可重建同名
   文件再次加锁 ⇒ 双拉周期。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import scripts.prediction_archive as pa
from monitor import pl5_proc_utils as pu


def test_pre_sale_exit_applies_calibration_before_write():
    root = Path(__file__).resolve().parents[2]
    src = (root / "src" / "app" / "auto_scheduler_v8.py").read_text(encoding="utf-8")
    start = src.index("def task_pre_sale_prediction")
    end = src.index("def _determinism_shadow_check", start)
    body = src[start:end]
    assert "apply_to_prediction(" in body, "售前预测出口必须应用校准层"
    assert body.index("apply_to_prediction(") < body.index(
        "pre_sale_path"
    ), "校准必须在写入 pre_sale_prediction.json 之前应用"
    assert '"calibration": _ps_calib_meta' in body, "校准元数据须随产物留痕"


def test_archive_writer_uses_process_unique_tmp(tmp_path, monkeypatch):
    target = tmp_path / "prediction_archive.json"
    monkeypatch.setattr(pa, "ARCHIVE_JSON", target)

    # 预先占住旧固定名：若实现回退为共用 tmp，该哨兵必被覆盖/替换
    shared = tmp_path / "prediction_archive.tmp"
    shared.write_text("SENTINEL", encoding="utf-8")

    assert pa._save_archive({"2026319": {"period": 2026319}}) is True
    assert shared.read_text(encoding="utf-8") == "SENTINEL", "不得再用共用 tmp 名"
    assert json.loads(target.read_text(encoding="utf-8")) == {
        "2026319": {"period": 2026319}
    }
    assert list(tmp_path.glob("prediction_archive.json.*.tmp")) == []


def test_cycle_launch_lock_refreshes_mtime(tmp_path, monkeypatch):
    lock = tmp_path / "logs" / "cycle_launch.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_bytes(b" ")
    old = time.time() - 3600.0
    os.utime(lock, (old, old))
    monkeypatch.setattr(pu, "_CYCLE_LAUNCH_LOCK_PATH", lock)

    with pu.cycle_launch_lock(timeout=2.0):
        age = time.time() - lock.stat().st_mtime
        assert age < 5, "持有期间必须刷新锁文件 mtime（否则自愈层会误删活锁）"

    assert lock.read_bytes() == b" "
