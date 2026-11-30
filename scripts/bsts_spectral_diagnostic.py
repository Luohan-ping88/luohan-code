"""BSTS 频谱分解诊断 —— 频域特征挖掘。

对排列五五位 digit 序列逐一拟合 BayesianStructuralTimeSeries（真实频谱 BSTS），
调用其 spectral_decomposition() 做完整 FFT 功率谱分解，并用**蒙特卡洛白噪声零假设**
(200 次同长度白噪声模拟) 判定主频是否统计显著（99% 阈值）。

用于检验："数字序列中是否存在可被频域方法挖掘的周期性/季节性强结构？"
与既有 multiwindow_periodic_analysis（离散 mod-k 独立性）互为补充：本脚本看连续频谱。

输出：results/bsts_spectral_<date>.json + 控制台摘要。
只读诊断，内存安全。
"""

import json
import os
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LOKY_MAX_CPU_COUNT", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")

from src.core.models.advanced_sequence import BayesianStructuralTimeSeries  # noqa: E402

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
MAX_PERIOD = 200


def main():
    t0 = time.time()
    df = pd.read_csv(ROOT / "data/processed/pl5_processed.csv")
    summary = {}
    print("================ BSTS 频谱分解诊断 ================")
    all_sig = []
    for pos in POSITIONS:
        vals = df[pos].values.astype(float)
        bsts = BayesianStructuralTimeSeries()
        bsts.fit(vals)
        spec = bsts.spectral_decomposition(max_period=MAX_PERIOD, mc_trials=200)
        peaks = spec.get("dominant_peaks", [])
        sig = [p for p in peaks if p["significant"]]
        all_sig.extend(sig)
        summary[pos] = {
            "n": spec.get("n"),
            "max_snr": round(spec.get("max_snr", 0), 3),
            "mc_threshold_99": round(spec.get("mc_threshold_99", 0), 3),
            "spectral_flatness": round(spec.get("spectral_flatness", 0), 4),
            "n_significant_peaks": len(sig),
            "top_peaks": [
                {
                    "period": p["period"],
                    "snr": round(p["snr"], 2),
                    "power_fraction": round(p["power_fraction"], 5),
                    "significant": p["significant"],
                }
                for p in peaks[:5]
            ],
        }
        print(
            f'\n[{pos}]  n={spec.get("n")}  max_SNR={spec.get("max_snr",0):.2f}  '
            f'MC99阈值={spec.get("mc_threshold_99",0):.2f}  谱平坦度={spec.get("spectral_flatness",0):.4f}'
        )
        print(f"  显著主频数: {len(sig)}  (跨5位置期望 ~0.05，纯噪声下应为0)")
        for p in peaks[:5]:
            flag = " ★显著" if p["significant"] else ""
            print(
                f'    period={p["period"]:>4}  SNR={p["snr"]:>6.2f}  '
                f'功率占比={p["power_fraction"]:.4%}{flag}'
            )

    conclusion = (
        (
            "未发现任何统计显著的频域主频（全部被白噪声零假设解释）→ "
            "数字序列在频域无强周期/季节结构，与离散 mod-k 检验(FDR显著位=0)一致。"
        )
        if len(all_sig) == 0
        else (f"发现 {len(all_sig)} 个疑似显著主频，需进一步多窗口稳定增益验证后再考虑启用。")
    )

    result = {
        "positions": summary,
        "n_significant_peaks_total": len(all_sig),
        "conclusion": conclusion,
    }
    out = ROOT / "results" / f'bsts_spectral_{time.strftime("%Y%m%d")}.json'
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结论: {conclusion}")
    print(f"结果已写入: {out}")
    print(f"耗时 {time.time()-t0:.1f}s")
    return result


if __name__ == "__main__":
    main()
