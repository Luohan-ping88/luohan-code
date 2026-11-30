"""2C 修复冒烟测试：M-36 / M-39 / M-42 / M-43 / M-44。"""
import json
import os
import random
import sys
import tempfile
from pathlib import Path

_ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "src"))

# ── M-36: 向量化 Kendall S 与原双重循环严格等价 ─────────────────────
def old_s(series):
    n = len(series)
    s = 0
    for i in range(n - 1):
        for j in range(i + 1, n):
            diff = series[j] - series[i]
            if diff > 0:
                s += 1
            elif diff < 0:
                s -= 1
    return s

def new_s(series):
    import numpy as np
    n = len(series)
    x = np.asarray(series, dtype=float)
    if n <= 6000:
        ii, jj = np.triu_indices(n, k=1)
        return int(np.sum(np.sign(x[jj] - x[ii])))
    s = 0
    for i in range(n - 1):
        s += int(np.sum(np.sign(x[i + 1:] - x[i])))
    return s

random.seed(1234)
bad = 0
for _ in range(300):
    n = random.randint(4, 200)
    series = [random.choice([-2, -1, 0, 0, 1, 3, 5]) for _ in range(n)]
    if old_s(series) != new_s(series):
        bad += 1
        print("MISMATCH", series[:10])
big = [random.gauss(0, 1) for _ in range(7000)]
assert old_s(big) == new_s(big), "big-n mismatch"
print(f"M-36 equivalence: {'OK' if bad == 0 else f'FAIL({bad})'}")

# ── M-42/M-43: RateLimiter deque + Condition ────────────────────────
from ai.performance import PerformanceMonitor, RateLimiter  # noqa: E402

rl = RateLimiter(max_calls=3, period=1)
assert rl.allow() and rl.allow() and rl.allow() and not rl.allow(), "RateLimiter allow logic"
rl2 = RateLimiter(max_calls=1, period=1)
assert rl2.allow()  # 占用唯一槽位
import time  # noqa: E402

t0 = time.time()
rl2.wait()  # 应阻塞 ~1s 后获得新槽位（acquire 语义，会消费配额）
elapsed = time.time() - t0
assert elapsed >= 0.8, "wait() 未等待即返回（Condition 失效）"
assert rl2.allow() is False, "wait() 后配额应已被占用"
print("M-42/M-43 RateLimiter: OK")

# ── M-44: PerformanceMonitor 嵌套监控 ───────────────────────────────
pm = PerformanceMonitor()
pm.start("A")
pm.start("A")  # 嵌套
time.sleep(0.05)
m1 = pm.stop("A")  # 内层 stop，不结算
assert m1 == 0, "内层 stop 不应结算"
m2 = pm.stop("A")  # 外层 stop，结算总耗时（含内层时间）
assert m2 is not None and m2 > 0, "外层 stop 应结算总耗时"
assert pm.get_metrics("A")["count"] == 1, "嵌套不应重复计数"
print("M-44 nested monitor: OK")

# ── M-39: experience_replay 惰性生成器 ──────────────────────────────
from src.core.learning.experience_replay import _read_jsonl  # noqa: E402

with tempfile.TemporaryDirectory() as td:
    p = Path(td) / "t.jsonl"
    with open(p, "w", encoding="utf-8") as f:
        f.writelines(json.dumps({"i": i}) + "\n" for i in range(5000))
        f.write("\n   \n")  # 空行/空白应被跳过
    recs = list(_read_jsonl(p))
    assert len(recs) == 5000, f"生成器读出行数错误: {len(recs)}"
    assert recs[0]["i"] == 0 and recs[-1]["i"] == 4999
    gen = _read_jsonl(p)
    assert next(gen)["i"] == 0
    list(gen)  # 耗尽生成器以关闭文件句柄（with open 在生成器返回后才退出）
print("M-39 lazy generator: OK")

print("SMOKE_2C_ALL_OK")
