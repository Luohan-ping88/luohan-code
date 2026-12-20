"""
T-06 API 层单元测试（认证 / 安全校验 / 速率限制 / 错误处理）

覆盖 src/ai/api.py 的纯逻辑与无副作用辅助：
  - _validate_llm_base_url（仅放行显式允许的 HTTPS 端点，拒绝 http/未列名/None）
  - create_access_token / verify_token（JWT 签发→校验 往返一致）
  - RateLimitMiddleware._get_endpoint_category（路径→类别映射）
  - RateLimitMiddleware._check_and_consume（配额消费 / 超限 429 / 反复违规 403 封禁）
  - _request_error（稳定客户端错误 400）

均不发起真实 HTTP 请求；RateLimitMiddleware 直接用 __new__ 构造并注入 config/状态。
"""

import os

import pytest
from fastapi import HTTPException

# 【O-8 生产零写入 2026-12-20】src/ai/api.py 在**导入期**调用
# _load_or_create_jwt_secret()：无 JWT_SECRET 环境变量时会把随机密钥写进
# config/.jwt_secret。测试只验纯逻辑，不该在导入时污染生产 config/，故在任何
# 导入之前先注入测试专用密钥（该模块优先读环境变量，命中后不再落盘）。
os.environ.setdefault("JWT_SECRET", "unit-test-only-secret-not-for-production")

import src.ai.api as api  # noqa: E402


# ───────────────────────────────────────────────────────────────────────────
# _validate_llm_base_url（安全校验）
# ───────────────────────────────────────────────────────────────────────────
class TestValidateLlmBaseUrl:
    def test_none_returns_none(self, monkeypatch):
        monkeypatch.setenv("LLM_ALLOWED_BASE_URLS", "")
        assert api._validate_llm_base_url(None) is None

    def test_allowed_https_passes(self, monkeypatch):
        monkeypatch.setenv("LLM_ALLOWED_BASE_URLS", "https://api.example.com, https://b.com/")
        assert api._validate_llm_base_url("https://api.example.com/") == "https://api.example.com"

    def test_http_rejected(self, monkeypatch):
        monkeypatch.setenv("LLM_ALLOWED_BASE_URLS", "http://api.example.com")
        with pytest.raises(ValueError):
            api._validate_llm_base_url("http://api.example.com")

    def test_not_in_allowlist_rejected(self, monkeypatch):
        monkeypatch.setenv("LLM_ALLOWED_BASE_URLS", "https://api.example.com")
        with pytest.raises(ValueError):
            api._validate_llm_base_url("https://evil.example.org")


# ───────────────────────────────────────────────────────────────────────────
# JWT 往返
# ───────────────────────────────────────────────────────────────────────────
class TestJwtRoundTrip:
    def test_create_and_verify(self, monkeypatch):
        # create_access_token 注入的 jti 需通过 user_manager 会话校验才放行
        monkeypatch.setattr(api.user_manager, "is_session_valid", lambda jti: True)
        payload = {"sub": "alice", "role": "admin"}
        token = api.create_access_token(payload)
        decoded = api.verify_token(token)
        assert decoded["sub"] == "alice"
        assert decoded["role"] == "admin"
        assert "jti" in decoded  # 修复 P1-3：自动注入会话标识

    def test_tampered_token_rejected(self):
        token = api.create_access_token({"sub": "alice"})
        with pytest.raises(HTTPException):
            api.verify_token(token + "tampered")

    def test_wrong_secret_rejected(self, monkeypatch):
        # 先用真实密钥签发，再替换密钥使 verify 解码失败
        token = api.create_access_token({"sub": "alice"})
        monkeypatch.setattr(api, "JWT_SECRET", "a-different-secret")
        with pytest.raises(HTTPException):
            api.verify_token(token)


# ───────────────────────────────────────────────────────────────────────────
# RateLimitMiddleware（配额 / 封禁）
# ───────────────────────────────────────────────────────────────────────────
def _make_rl(config=None):
    mw = api.RateLimitMiddleware.__new__(api.RateLimitMiddleware)
    mw.config = config or {
        "default": {"max_requests": 3, "window_seconds": 60},
        "auth": {"max_requests": 2, "window_seconds": 60},
    }
    mw.block_duration_seconds = 300
    mw.requests = {}
    mw.blocked_ips = {}
    mw._last_cleanup = 0.0
    mw._lock = __import__("threading").RLock()
    return mw


class TestRateLimit:
    def test_endpoint_category_mapping(self):
        mw = _make_rl()
        assert mw._get_endpoint_category("/api/auth/login") == "auth"
        assert mw._get_endpoint_category("/api/agents") == "api"
        assert mw._get_endpoint_category("/predict/next") == "strict"
        assert mw._get_endpoint_category("/health") == "default"

    def test_within_limit_allows(self):
        mw = _make_rl()
        now = 1000.0
        for _ in range(3):
            ok, code, _ = mw._check_and_consume("1.2.3.4", "/health", now)
            assert ok is True and code == 200
        # 第 4 次超出 default 上限 3 → 429
        ok, code, content = mw._check_and_consume("1.2.3.4", "/health", now)
        assert ok is False and code == 429

    def test_auth_stricter_limit(self):
        mw = _make_rl()
        now = 2000.0
        # auth 上限 2
        assert mw._check_and_consume("9.9.9.9", "/api/auth/login", now)[0] is True
        assert mw._check_and_consume("9.9.9.9", "/api/auth/login", now)[0] is True
        ok, code, _ = mw._check_and_consume("9.9.9.9", "/api/auth/login", now)
        assert ok is False and code == 429

    def test_repeated_violations_block_ip(self):
        mw = _make_rl()
        now = 3000.0
        ip = "5.5.5.5"
        # default 上限 3：前 3 次放行，其后每次超限累计 1 次违规；
        # 违规达到 5 次 → 封禁 403（带 TTL）
        codes = [mw._check_and_consume(ip, "/health", now)[1] for _ in range(9)]
        assert 429 in codes
        assert codes[-1] == 403  # 反复违规后封禁
        assert codes[-2] == 403

    def test_window_expiry_resets(self):
        mw = _make_rl()
        ip = "7.7.7.7"
        # 在 t=0 用满 3 次
        for _ in range(3):
            assert mw._check_and_consume(ip, "/health", 0.0)[0] is True
        # 超出 → 429
        assert mw._check_and_consume(ip, "/health", 0.0)[1] == 429
        # 窗口（60s）过去后配额重置 → 重新放行
        assert mw._check_and_consume(ip, "/health", 61.0)[0] is True


# ───────────────────────────────────────────────────────────────────────────
# _request_error（稳定错误契约）
# ───────────────────────────────────────────────────────────────────────────
class TestRequestError:
    def test_returns_400_http_exception(self):
        err = api._request_error("do_thing", RuntimeError("boom"))
        assert isinstance(err, HTTPException)
        assert err.status_code == 400
        assert "do_thing failed" in err.detail
