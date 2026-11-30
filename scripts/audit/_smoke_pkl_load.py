import io
import sys

sys.path.insert(0, r"F:\PL5")
sys.path.insert(0, r"F:\PL5\src")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
from pathlib import Path  # noqa: E402

from src.core.utils.safe_pickle import safe_pickle_load  # noqa: E402

pkls = list(Path(r"F:\PL5\models").rglob("*.pkl"))
print(f"发现 pkl 文件: {len(pkls)}")
ok, fail = 0, 0
for p in pkls:
    try:
        obj = safe_pickle_load(p)
        ok += 1
    except Exception as e:
        fail += 1
        print(f"  [拒绝/失败] {p.name}: {repr(e)[:100]}")
print(f"受限制反序列化结果: OK={ok} 拒绝={fail}")
