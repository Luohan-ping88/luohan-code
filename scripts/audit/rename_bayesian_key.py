# 精确替换独立 "bayesian"/'bayesian' 权重键为 "bsts"（不动 bayesian_quantifier 等复合标识符）
import io
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
FILES = [
    r"F:\PL5\src\core\models\enhanced_predictor.py",
    r"F:\PL5\src\core\learning\experience_replay.py",
    r"F:\PL5\src\core\self_learning.py",
    r"F:\PL5\src\core\config.py",
]
for fp in FILES:
    with open(fp, "r", encoding="utf-8") as f:
        t = f.read()
    n1 = t.count('"bayesian"')
    n2 = t.count("'bayesian'")
    t = t.replace('"bayesian"', '"bsts"').replace("'bayesian'", "'bsts'")
    with open(fp, "w", encoding="utf-8", newline="") as f:
        f.write(t)
    print(f"{fp.split(chr(92))[-1]:<28} 替换 \"bayesian\"={n1}  'bayesian'={n2}")
# 同步更新注释里的 (bayesian=BSTS) 字面说明
ep = r"F:\PL5\src\core\models\enhanced_predictor.py"
with open(ep, encoding="utf-8") as f:
    t = f.read()
t = t.replace("(bayesian=BSTS", "(bsts=BSTS").replace("BSTS 模型,", "BSTS 模型,")
with open(ep, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("注释 (bayesian=BSTS)->(bsts=BSTS) 已同步")
