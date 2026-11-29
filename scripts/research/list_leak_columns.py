# -*- coding: utf-8 -*-
"""清点特征工程前视（leak）列完整清单 —— 批次 A 交付物 / 批次 B 验收工装。

用法（在仓库根目录）：
    PL5_CAUSAL_MARKOV_FFT=1 venv/Scripts/python.exe scripts/research/list_leak_columns.py

原理：与 scripts/research/test_prefix_invariance.py 同源比对逻辑，但输出
「全部不一致列名」而非样例——供批次 B（契约 v10 + 全模型重训）清点范围。

输出：
    results/leak_columns_<date>.json   结构化清单（逐列 + 家族分组计数）
    stdout 摘要表
"""
import collections
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "research"))

CAUSAL = os.environ.get("PL5_CAUSAL_MARKOV_FFT", "").strip().lower() in ("1", "true", "yes")
KS = (260, 290)


def main():
    from test_prefix_invariance import build_engineer, extract, load_raw

    import numpy as np

    t0 = time.time()
    print(f"[leak-scan] CAUSAL_MARKOV_FFT={CAUSAL} ks={KS}")
    df = load_raw()
    eng = build_engineer()

    full = extract(eng, df)
    print(f"[leak-scan] 全量矩阵 {full.shape[0]} 行 x {full.shape[1]} 列 ({time.time()-t0:.0f}s)")

    leak: dict[str, list[int]] = {}
    for k in KS:
        part = extract(eng, df.iloc[:k])
        print(f"[leak-scan] k={k} 截断矩阵 {part.shape} ({time.time()-t0:.0f}s)")
        for c in full.columns:
            a = part[c].iloc[-1]
            b = full[c].iloc[k - 1]
            try:
                fa, fb = float(a), float(b)
                # equal_nan=True：两侧同为 NaN（如窗口 > 数据长度的合法缺失）
                # 视为一致——NaN 是"该行该特征无值"的合法状态，不是前视。
                same = np.isclose(fa, fb, rtol=1e-9, atol=1e-12, equal_nan=True)
            except (TypeError, ValueError):
                same = bool(a == b)
            if not same:
                leak.setdefault(c, []).append(k)

    def family(col: str) -> str:
        base = col
        for p in ("wan", "qian", "bai", "shi", "ge"):
            base = base.replace(f"{p}_", "POS_")
        base = re.sub(r"_\d+$", "_N", base)
        return base

    fam = collections.Counter(family(c) for c in leak)
    out = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "causal_markov_fft": CAUSAL,
        "ks": list(KS),
        "n_total_columns": int(full.shape[1]),
        "n_leak_columns": len(leak),
        "family_counts": dict(sorted(fam.items(), key=lambda x: -x[1])),
        "columns": {c: sorted(ks) for c, ks in sorted(leak.items())},
    }
    out_dir = ROOT / "results"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / f"leak_columns_{time.strftime('%Y%m%d')}.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[leak-scan] 前视列 {len(leak)} / {full.shape[1]}（{time.time()-t0:.0f}s）")
    print("[leak-scan] 家族分组（列数降序）:")
    for f, n in sorted(fam.items(), key=lambda x: -x[1]):
        print(f"    {n:4d}  {f}")
    print(f"[leak-scan] 明细 -> {out_path}")


if __name__ == "__main__":
    main()
