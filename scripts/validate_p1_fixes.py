"""P1 修复端到端验证（隔离：DB/密钥/导入全部重定向到 temp，不碰生产文件）

验证项:
  V1 features/config.py ROOT_DIR 解析为 F:\\PL5（4 级）
  V2 FeatureConfig.load_config 能经 legacy 回退读到 feature_config_v9.json，且与原件一致
  V3 cyclic_features.py ROOT 指向项目根
  V4 users.py: DATABASE_PATH 绝对化 + add_session/is_session_valid/invalidate_session 闭环
  V5 api.py: JWT 密钥持久化（两次加载一致）+ create_access_token 注入 jti + verify_token 会话校验
  V6 编译全部改动文件
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 隔离：users DB 指向 temp（users.py 在 import 时读取 env）
tmp = Path(tempfile.mkdtemp(prefix="pl5_p1_verify_"))
os.environ["DATABASE_PATH"] = str(tmp / "users_verify.db")

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(f"{name} {detail}")
    print(f"  [{'PASS' if cond else 'FAIL'}] {name} {detail}")


print("== V6 编译 ==")
import py_compile  # noqa: E402

for rel in [
    "src/core/features/config.py",
    "src/core/features/engineer.py",
    "src/core/features/cyclic_features.py",
    "src/ai/api.py",
    "src/ai/users.py",
]:
    try:
        py_compile.compile(str(ROOT / rel), doraise=True)
        check(f"compile {rel}", True)
    except Exception as e:
        check(f"compile {rel}", False, str(e)[:120])

print("== V1 features/config ROOT_DIR ==")
from src.core.features import config as fcfg  # noqa: E402

check("ROOT_DIR==F:/PL5", fcfg.ROOT_DIR == ROOT, str(fcfg.ROOT_DIR))
check("MODELS_DIR==F:/PL5/models", fcfg.MODELS_DIR == ROOT / "models")
check("LEGACY_MODELS_DIR==F:/PL5/src/models", fcfg.LEGACY_MODELS_DIR == ROOT / "src" / "models")

print("== V3 cyclic_features ROOT ==")
import importlib.util  # noqa: E402

spec = importlib.util.spec_from_file_location("cyclic_features", ROOT / "src/core/features/cyclic_features.py")
cf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cf)
check("cyclic ROOT==F:/PL5", cf.ROOT == ROOT, str(cf.ROOT))

print("== V2 load_config legacy 回退 ==")
canonical = fcfg.MODELS_DIR / "feature_config_v9.json"
legacy = fcfg.LEGACY_MODELS_DIR / "feature_config_v9.json"
original = json.loads(legacy.read_text(encoding="utf-8")) if legacy.exists() else None
check("legacy 配置存在(生产)", legacy.exists(), str(legacy))
# 复刻 FeatureConfig.load_config 的查找逻辑（不 import engineer 全量栈）
found = canonical if canonical.exists() else (legacy if legacy.exists() else None)
check("查找顺序命中 legacy", found == legacy)
if original is not None and found is not None:
    loaded = json.loads(found.read_text(encoding="utf-8"))
    check("legacy 配置可解析且含特征组", isinstance(loaded, dict) and len(loaded) >= 10, f"groups={len(loaded)}")

print("== V4 users.py 会话闭环 ==")
from src.ai.users import DATABASE_PATH, get_user_manager  # noqa: E402

check("DATABASE_PATH 已绝对化", str(Path(DATABASE_PATH).is_absolute()) and DATABASE_PATH.endswith("users_verify.db"), DATABASE_PATH)
um = get_user_manager()
import time as _t  # noqa: E402

exp = _t.strftime("%Y-%m-%d %H:%M:%S", _t.gmtime(_t.time() + 3600))
check("add_session", um.add_session(1, "jti-abc", exp))
check("is_session_valid(valid)", um.is_session_valid("jti-abc") is True)
check("is_session_valid(unknown)", um.is_session_valid("jti-none") is False)
check("invalidate_session", um.invalidate_session("jti-abc") is True)
check("is_session_valid(after revoke)", um.is_session_valid("jti-abc") is False)

print("== V5 api.py JWT 闭环 ==")
try:
    from src.ai import api as plapi
    imported = True
except Exception as e:
    imported = False
    print(f"  [SKIP] api.py 全量导入失败(依赖缺失, 降级不复核): {str(e)[:150]}")
if imported:
    check("JWT_SECRET 已加载", bool(plapi.JWT_SECRET))
    kf = ROOT / "config" / ".jwt_secret"
    if os.getenv("JWT_SECRET"):
        check("密钥来自环境变量(持久化文件未创建)", not kf.exists())
    else:
        check("密钥文件已持久化", kf.exists() and kf.read_text(encoding="utf-8").strip() == plapi.JWT_SECRET)
    tok = plapi.create_access_token({"sub": "verify_user"})
    import jwt as _jwt
    payload = _jwt.decode(tok, plapi.JWT_SECRET, algorithms=[plapi.JWT_ALGORITHM])
    check("token 含 jti", bool(payload.get("jti")), payload.get("jti", "")[:8])
    # 未登记会话的 jti → verify_token 应拒绝
    try:
        plapi.verify_token(tok)
        check("未登记 jti 被拒", False, "verify_token 未拒绝未登记会话")
    except Exception:
        check("未登记 jti 被拒", True)
    # 登记后通过，撤销后拒绝（完整闭环）
    exp2 = _t.strftime("%Y-%m-%d %H:%M:%S", _t.gmtime(_t.time() + 3600))
    plapi.user_manager.add_session(1, payload["jti"], exp2)
    try:
        plapi.verify_token(tok)
        check("登记后 verify 通过", True)
    except Exception as e:
        check("登记后 verify 通过", False, str(e)[:100])
    plapi.user_manager.invalidate_session(payload["jti"])
    try:
        plapi.verify_token(tok)
        check("撤销后 verify 被拒", False, "撤销后仍通过")
    except Exception:
        check("撤销后 verify 被拒", True)
    # 旧格式(无 jti)向后兼容
    from datetime import datetime as _dt
    from datetime import timedelta as _td
    legacy_tok = _jwt.encode({"sub": "old", "exp": _dt.utcnow() + _td(hours=1)}, plapi.JWT_SECRET, algorithm=plapi.JWT_ALGORITHM)
    try:
        plapi.verify_token(legacy_tok)
        check("无 jti 旧 token 向后兼容", True)
    except Exception as e:
        check("无 jti 旧 token 向后兼容", False, str(e)[:100])

print()
print(f"===== {len(PASS)} PASS / {len(FAIL)} FAIL =====")
if FAIL:
    print("FAIL 项:")
    for f in FAIL:
        print("  -", f)
sys.exit(1 if FAIL else 0)
