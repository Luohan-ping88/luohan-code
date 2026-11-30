import io
import sys

sys.path.insert(0, r"F:\PL5")
sys.path.insert(0, r"F:\PL5\src")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
mods = [
    "src.core.models.enhanced_predictor",
    "src.core.models.predictor",
    "src.core.models.predictor_v9",
    "src.core.features.engineer",
    "src.core.workflow.orchestrator",
    "src.core.config",
    "src.ai.security",
    "src.core.utils.safe_pickle",
]
for m in mods:
    try:
        __import__(m)
        print("OK", m)
    except Exception as e:
        print("FAIL", m, "->", repr(e)[:120])
# api.py 需要 fastapi
try:
    __import__("src.ai.api")
    print("OK src.ai.api")
except Exception as e:
    print("api import:", repr(e)[:120])
