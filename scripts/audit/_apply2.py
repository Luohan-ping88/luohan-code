import io
import re
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
FILES = [r"F:\PL5\src\core\models\pl5_elimination_predictor.py", r"F:\PL5\src\core\policies\library.py"]
for fp in FILES:
    with open(fp, encoding="utf-8") as f:
        t = f.read()
    n = len(re.findall(r"pickle\.load\(", t))
    t = re.sub(r"^(import pickle\s*)$", r"\1\nfrom src.core.utils.safe_pickle import RestrictedUnpickler", t, count=1, flags=re.MULTILINE)
    t = re.sub(r"pickle\.load\(([^)]+)\)", r"RestrictedUnpickler(\1).load()", t)
    with open(fp, "w", encoding="utf-8", newline="") as f:
        f.write(t)
    print(f"{fp.split(chr(92))[-1]:<34} 替换 {n} 处")
