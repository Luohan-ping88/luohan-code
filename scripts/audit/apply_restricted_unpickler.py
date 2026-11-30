# 将散落的裸 pickle.load(X) 统一改为 RestrictedUnpickler(X).load()，并补导入。
import io
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
FILES = [
    r"F:\PL5\src\agents\model_registry.py",
    r"F:\PL5\src\core\cache\multi_level_cache.py",
    r"F:\PL5\src\core\features\exploration\genetic.py",
    r"F:\PL5\src\core\features\exploration\importance.py",
    r"F:\PL5\src\core\features\exploration\symbolic.py",
    r"F:\PL5\src\core\features\exploration\validator.py",
    r"F:\PL5\src\core\features\feature_selector.py",
    r"F:\PL5\src\core\models\enhanced_elimination_predictor.py",
    r"F:\PL5\src\core\models\model_version_manager.py",
]
for fp in FILES:
    with open(fp, encoding="utf-8") as f:
        t = f.read()
    if "RestrictedUnpickler" in t:
        print(f"SKIP(已处理): {fp.split(chr(92))[-1]}")
        continue
    n = len(re.findall(r"pickle\.load\(", t))
    if n == 0:
        print(f"无 pickle.load: {fp.split(chr(92))[-1]}")
        continue
    # 补导入：在首次 import pickle 行后插入
    t = re.sub(r"^(import pickle\s*)$", r"\1\nfrom src.core.utils.safe_pickle import RestrictedUnpickler", t, count=1, flags=re.MULTILINE)
    # 替换 pickle.load(X) -> RestrictedUnpickler(X).load()
    t = re.sub(r"pickle\.load\(([^)]+)\)", r"RestrictedUnpickler(\1).load()", t)
    with open(fp, "w", encoding="utf-8", newline="") as f:
        f.write(t)
    print(f"{fp.split(chr(92))[-1]:<34} 替换 {n} 处")
