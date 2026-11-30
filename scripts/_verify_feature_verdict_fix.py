"""回归验证: _consult_feature_experiment_verdict 的 `_json` NameError + None 格式化修复.

背景 (2026-08-06 生产日志):
    [WARNING] [feature_experiment] 裁定文件读取失败 ...: name '_json' is not defined
根因: 该函数只 `import glob as _glob`, 而唯一的 `import json as _json` 位于
      task_feedback_learning 的局部作用域 -> 恒抛 NameError -> 被上层 except 吞掉
      -> 裁定咨询自实现以来从未真正生效 (静默失效, 与 decorrelate 掩码从未落盘同型).

本脚本纯只读验证: auto_apply 恒为 False, 函数只记日志, 不改任何生产文件.
临时裁定文件全部写入 tempdir, 不污染 results/.
"""

import json
import logging
import shutil
import sys
import tempfile
from pathlib import Path

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.app.auto_scheduler_v8 import AutoSchedulerV8  # noqa: E402
from src.app.auto_scheduler_v8 import logger as SCHED_LOGGER  # noqa: E402

# 该模块用 get_logger('scheduler') 而非 getLogger(__name__)，捕获必须挂在这个对象上。
_TARGET = getattr(SCHED_LOGGER, "logger", SCHED_LOGGER)  # 兼容包装器型 logger


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        try:
            self.records.append((record.levelname, record.getMessage()))
        except Exception:
            # 捕获处理器内部：record 解析失败属预期边界，刻意静默，避免递归/未定义 logger
            get_logger(__name__).warning('[silent-except] scripts/_verify_feature_verdict_fix.py:L41 in emit: Exception 异常被静默吞掉，已留痕', exc_info=True)

    def text(self):
        return "\n".join(f"{lv}|{m}" for lv, m in self.records)


class _Stub:
    """最小替身: 只提供被测函数用到的两个属性, 避免实例化整个调度器."""

    def __init__(self, base_dir, auto_apply=False):
        self.base_dir = Path(base_dir)
        self.config = {"feature_experiments": {"auto_apply": auto_apply}}

    consult = AutoSchedulerV8._consult_feature_experiment_verdict


def _run(tmp, doc, name="feature_experiment_verdict_20260806.json"):
    (Path(tmp) / "results").mkdir(parents=True, exist_ok=True)
    p = Path(tmp) / "results" / name
    if isinstance(doc, str):
        p.write_text(doc, encoding="utf-8")
    else:
        p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    logger = _TARGET
    cap = _Capture()
    logger.addHandler(cap)
    old = logger.level
    logger.setLevel(logging.INFO)
    err = None
    try:
        _Stub(tmp).consult()
    except Exception as e:  # 函数契约: 绝不向外抛
        err = f"{type(e).__name__}: {e}"
    finally:
        logger.removeHandler(cap)
        logger.setLevel(old)
    return err, cap.text()


GOOD = {
    "verdict": {"cyclic": False, "decorrelate": False, "both": False},
    "per_variant": {
        v: {"stable_gain": -0.000625, "min_bh_q": 1.0, "n_sig_positions": 0}
        for v in ("cyclic", "decorrelate", "both")
    },
}


def main():
    tmp = tempfile.mkdtemp(prefix="pl5_verdict_")
    results = []
    try:
        # V1 正常裁定: 不得再出现 NameError, 必须真正读到并逐变体输出
        # 2026-08-22 格式变更: 每变体输出 [生产真值|裁定[门类型]]; config 无启用开关 -> 全部"候选(未启用)"
        err, log = _run(tmp, GOOD)
        ok = (
            err is None
            and "_json" not in log
            and "裁定文件读取失败" not in log
            and "裁定来源" in log
            and log.count("候选(未启用)") == 3
            and "裁定[accuracy]" in log
            and "裁定[stability]" in log
            and "stable_gain=-0.0006" in log
            and "auto_apply=False" in log
        )
        results.append(("V1 正常裁定被真正读取(无 NameError, 输出生产真值+门类型)", ok, log[-320:]))

        # V2 字段为 null: 原 `:+.4f` 会 TypeError, 修复后应输出 n/a 且不抛
        bad = json.loads(json.dumps(GOOD))
        bad["per_variant"]["cyclic"] = {
            "stable_gain": None,
            "min_bh_q": None,
            "n_sig_positions": None,
        }
        err, log = _run(tmp, bad)
        ok = err is None and "TypeError" not in log and "stable_gain=n/a" in log
        results.append(("V2 null 字段不抛 TypeError(输出 n/a)", ok, log[-200:]))

        # V3 per_variant 缺失/为 null: 不得抛
        err, log = _run(tmp, {"verdict": {}, "per_variant": None})
        ok = err is None and log.count("候选(未启用)") == 3
        results.append(("V3 per_variant=null 不抛", ok, log[-160:]))

        # V4 损坏 JSON: 应走 except 且原因是 JSON 解析错, 而非 NameError
        err, log = _run(tmp, "{not-json")
        ok = err is None and "裁定文件读取失败" in log and "_json' is not defined" not in log
        results.append(("V4 坏 JSON 报解析错而非 NameError", ok, log[-200:]))

        # V5 无裁定文件: 走 "未找到" 分支
        empty = tempfile.mkdtemp(prefix="pl5_verdict_empty_")
        try:
            (Path(empty) / "results").mkdir(parents=True, exist_ok=True)
            logger = _TARGET
            cap = _Capture()
            logger.addHandler(cap)
            logger.setLevel(logging.INFO)
            try:
                _Stub(empty).consult()
                e5 = None
            except Exception as e:
                e5 = f"{type(e).__name__}: {e}"
            finally:
                logger.removeHandler(cap)
            ok = e5 is None and "未找到裁定文件" in cap.text()
            results.append(("V5 无裁定文件走跳过分支", ok, cap.text()[-160:]))
        finally:
            shutil.rmtree(empty, ignore_errors=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("=" * 78)
    print("特征裁定咨询修复回归")
    print("=" * 78)
    npass = 0
    for name, ok, detail in results:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
        if not ok:
            print("       ---- log tail ----")
            for ln in detail.splitlines():
                print("       " + ln)
        npass += bool(ok)
    print("-" * 78)
    print(f"结果: {npass}/{len(results)} 通过")
    return 0 if npass == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
