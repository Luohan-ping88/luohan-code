"""读取 data/raw/pl5_history.txt 末行期号（O(1) 尾读，fail-open）。

用途：人批准校正产物的「到期期号」判定（apply 时算 expires_period，
predict 时按当前最新期号过滤过期条目）。仅读末行，不全量加载，热路径安全。
"""
from __future__ import annotations

from pathlib import Path


def read_latest_period(hist_path: Path | str) -> int | None:
    """返回数据文件末行的期号（首列整数）；缺失/损坏/空文件返回 None。

    fail-open：任何异常都返回 None，调用方据此跳过到期过滤或跳过落地。
    """
    try:
        p = Path(hist_path)
        if not p.exists():
            return None
        with p.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            if size == 0:
                return None
            # 末行一般 < 64B，读末尾 4KB 足够（兼顾潜在长尾噪声行）
            f.seek(max(0, size - 4096), 0)
            chunk = f.read().decode("utf-8", "ignore")
        text = chunk.strip()
        if not text:
            return None
        last = text.splitlines()[-1]
        return int(last.split()[0])
    except Exception:
        return None
