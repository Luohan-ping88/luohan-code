"""T-05: InputValidator 输入验证单元测试（纯逻辑，无外部依赖）。

覆盖 security.py 的 validate_* 静态方法，验证其真实判定语义：
- 类型/范围/长度边界
- 邮箱/URL/IP 格式
- 密码强度规则
- 已知语义边界（bool 是 int 子类；SQL 注入检测已收紧）
"""
import pytest

from src.ai.security import InputValidator as V


class TestValidateString:
    def test_valid(self):
        assert V.validate_string("hello") is True

    def test_empty_rejected(self):
        assert V.validate_string("") is False

    def test_empty_allowed(self):
        assert V.validate_string("", allow_empty=True) is True

    def test_too_long(self):
        assert V.validate_string("a" * 1001) is False
        assert V.validate_string("a" * 1000) is True

    def test_non_str(self):
        assert V.validate_string(123) is False
        assert V.validate_string(None) is False


class TestValidateInteger:
    def test_valid(self):
        assert V.validate_integer(5) is True

    def test_range(self):
        assert V.validate_integer(5, 1, 10) is True
        assert V.validate_integer(0, 1, 10) is False
        assert V.validate_integer(11, 1, 10) is False

    def test_non_int(self):
        assert V.validate_integer(5.0) is False
        assert V.validate_integer("5") is False

    def test_bool_is_int_subclass(self):
        # 已知语义: bool 是 int 的子类, isinstance(True, int) 为 True
        assert V.validate_integer(True) is True


class TestValidateFloat:
    def test_valid(self):
        assert V.validate_float(3.14) is True
        assert V.validate_float(3) is True  # int 也通过

    def test_range(self):
        assert V.validate_float(0.5, 0.0, 1.0) is True
        assert V.validate_float(-1.0, 0.0, 1.0) is False

    def test_non_float(self):
        assert V.validate_float("3.14") is False


class TestValidateBoolean:
    def test_bool(self):
        assert V.validate_boolean(True) is True
        assert V.validate_boolean(False) is True

    def test_non_bool(self):
        assert V.validate_boolean(1) is False
        assert V.validate_boolean("true") is False


class TestValidateList:
    def test_valid(self):
        assert V.validate_list([1, 2, 3]) is True

    def test_length(self):
        assert V.validate_list([1], min_length=2) is False
        assert V.validate_list([1, 2, 3], max_length=2) is False

    def test_non_list(self):
        assert V.validate_list("notalist") is False


class TestValidateEmail:
    def test_valid(self):
        assert V.validate_email("user@example.com") is True

    def test_invalid(self):
        assert V.validate_email("user@") is False
        assert V.validate_email("user.example.com") is False
        assert V.validate_email("user@ex com") is False

    def test_non_str(self):
        assert V.validate_email(123) is False


class TestValidateUrl:
    def test_valid(self):
        assert V.validate_url("https://example.com") is True
        assert V.validate_url("http://a.b/c") is True

    def test_invalid(self):
        assert V.validate_url("ftp://x.com") is False
        assert V.validate_url("not a url") is False


class TestValidateIp:
    def test_ipv4_valid(self):
        assert V.validate_ip_address("192.168.1.1") is True
        assert V.validate_ip_address("255.255.255.255") is True

    def test_ipv4_octet_range(self):
        assert V.validate_ip_address("256.1.1.1") is False
        assert V.validate_ip_address("1.2.3") is False

    def test_ipv6_simple(self):
        assert V.validate_ip_address("2001:0db8:85a3:0000:0000:8a2e:0370:7334") is True

    def test_non_ip(self):
        assert V.validate_ip_address("hello") is False


class TestValidatePasswordStrength:
    def test_valid(self):
        ok, reason = V.validate_password_strength("Abcd1234!xyz")
        assert ok is True and reason is None

    def test_too_short(self):
        ok, reason = V.validate_password_strength("Ab1!")
        assert ok is False and reason is not None

    def test_missing_upper(self):
        ok, _ = V.validate_password_strength("abcd1234!xyz")
        assert ok is False

    def test_missing_digit(self):
        ok, _ = V.validate_password_strength("Abcdefgh!xyz")
        assert ok is False

    def test_missing_special(self):
        ok, _ = V.validate_password_strength("Abcdefgh1234")
        assert ok is False

    def test_non_str(self):
        assert V.validate_password_strength(12345) == (False, "Password must be a string")


class TestValidateUsername:
    def test_valid(self):
        ok, reason = V.validate_username("alice_01")
        assert ok is True and reason is None

    def test_too_short(self):
        ok, _ = V.validate_username("ab")
        assert ok is False

    def test_invalid_chars(self):
        ok, _ = V.validate_username("alice!")
        assert ok is False
