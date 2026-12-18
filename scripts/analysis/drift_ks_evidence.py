#!/usr/bin/env python
"""DriftDetector KS 通道 before/after 举证（2026-12-18）。

用 `git show HEAD:src/core/adaptive/drift_detector.py` 的旧实现与新实现，
在同一合成数据上对比 KS 统计量，证明修复前该通道恒为 0（永久 no-op）。

用法：.venv/bin/python scripts/analysis/drift_ks_evidence.py
输出：docs/reports/drift_ks_before_after_2026-12-18.json
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def _load_old():
    src = subprocess.run(
        ["git", "show", "HEAD:src/core/adaptive/drift_detector.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    tmp = ROOT / "logs" / "_old_drift_detector.py"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(src, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("_old_drift_detector", tmp)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = mod  # dataclass 需要模块已注册
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    import src.core.adaptive.drift_detector as dd

    OldDet = _load_old().DriftDetector
    NewDet = dd.DriftDetector
    # O-8 零生产写入：把两套实现的基线/历史落盘路径都重定向到 logs/ 临时文件
    baseline_tmp = ROOT / "logs" / "_evidence_drift_baseline.json"
    history_tmp = ROOT / "logs" / "_evidence_drift_history.json"
    for target in (dd, sys.modules["_old_drift_detector"]):
        target._BASELINE_PATH = baseline_tmp
        target._HISTORY_PATH = history_tmp
    rng = np.random.default_rng(1)
    ref = rng.normal(0, 1, (3000, 3))
    names = [f"f{i}" for i in range(3)]
    cases = {
        "same": rng.normal(0, 1, (3000, 3)),
        "shift+2sigma": rng.normal(2.0, 1.0, (3000, 3)),
        "scale_x3": rng.normal(0.0, 3.0, (3000, 3)),
    }
    out: dict = {"generated_at": __import__("datetime").datetime.now().isoformat()}
    for tag in ("old", "new"):
        det = (OldDet if tag == "old" else NewDet)()
        det.reference = None
        det.fit_reference(ref, names)
        rows = {}
        for name, data in cases.items():
            rep = det.detect(data, names)
            ks_values = [f["ks"] for f in rep["features"]]
            rows[name] = {
                "ks_per_feature": ks_values,
                "max_ks": max(ks_values) if ks_values else 0.0,
                "level": rep["level"],
                "ks_flagged_count": rep.get("ks_flagged_count"),
            }
        out[tag] = rows
    out["verdict"] = {
        "old_ks_all_zero": all(
            v == 0.0 for r in out["old"].values() for v in r["ks_per_feature"]
        ),
        "new_discriminates": (
            out["new"]["same"]["max_ks"] < out["new"]["shift+2sigma"]["max_ks"]
            and out["new"]["same"]["max_ks"] < out["new"]["scale_x3"]["max_ks"]
        ),
    }
    dst = ROOT / "docs/reports/drift_ks_before_after_2026-12-18.json"
    dst.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    (ROOT / "logs" / "_old_drift_detector.py").unlink(missing_ok=True)
    baseline_tmp.unlink(missing_ok=True)
    history_tmp.unlink(missing_ok=True)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print("written:", dst)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
