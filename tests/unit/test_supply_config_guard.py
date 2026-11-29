"""tests/unit/test_supply_config_guard.py

【LBSC M1 2026-10-17】``lateral_supply`` 配置守卫 + 零接线证明（SDD §5.1 / §3）。

守卫语义（镜像 ``load_guidance_config`` 对 ``hard_set_enabled`` 的代码级拒绝范式）：
  - 默认全 OFF（``enabled=false`` / ``mode=shadow``）；
  - ``mode=gray``  → 回退 shadow（M2 未开，落地通道未接线）；
  - ``mode=enforce`` → 回退 shadow（M3 未开，须三出口 + 非劣效门）；
  - 非法 mode → 回退 shadow；
  - ⇒ **M1 生效模式恒为 shadow**（结构性零落地，任何配置都绕不过）。

接线边界守卫（M2 前置授权态，team-lead 2026-10-17 裁决）：全 src/ 树内唯一允许的
LBSC import = ``auto_scheduler_v8.py`` 导入 ``supply_controller``（v8 handler 经
``SupplyController`` 走唯一裁决点，强制单入口）；其余任何文件的 LBSC import 均
违规，v8 直接 import supply_contract/compute_quota 亦违规。

⛔ 测试绝不写真实 ``config/scheduler_config_v8.json``（哨兵 SENTINEL_WATCH_ROOTS
   含 config/）；一律经 ``config_path=`` 注入 tmp 文件。
运行: venv/Scripts/python.exe -m pytest tests/unit/test_supply_config_guard.py -q
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from src.core.self_learn_guidance.compute_quota import default_quota
from src.core.self_learn_guidance.supply_controller import (
    LATERAL_SUPPLY_KEY,
    SupplyConfig,
    SupplyController,
    load_supply_config,
)


def write_config(tmp_path: Path, section: dict | None, *, raw: str | None = None) -> Path:
    """生成一份 tmp 配置文件（绝不触碰生产 config/）。"""
    p = tmp_path / "scheduler_config_v8.json"
    if raw is not None:
        p.write_text(raw, encoding="utf-8")
    else:
        data = {}
        if section is not None:
            data[LATERAL_SUPPLY_KEY] = section
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# 默认 / 缺失 / 损坏
# ---------------------------------------------------------------------------
class TestDefaults:

    def test_missing_file_all_defaults(self, tmp_path):
        cfg = load_supply_config(tmp_path / "no_such.json")
        assert cfg.enabled is False
        assert cfg.mode == "shadow"
        assert cfg.effective_mode == "shadow"
        assert cfg.edge_supply_enabled is False
        assert cfg.drift_supply_enabled is False
        assert cfg.mode_guard_notes == []
        assert set(cfg.quota) == {"perception", "supply", "verify"}

    def test_absent_section_all_defaults(self, tmp_path):
        p = write_config(tmp_path, None)
        cfg = load_supply_config(p)
        assert cfg.enabled is False
        assert cfg.effective_mode == "shadow"

    def test_malformed_json_falls_back_loud(self, tmp_path):
        p = write_config(tmp_path, None, raw="{ this is not json ")
        cfg = load_supply_config(p)
        assert cfg.enabled is False
        assert cfg.effective_mode == "shadow"
        assert "CONFIG_INVALID" in cfg.mode_guard_notes

    def test_non_dict_section_falls_back(self, tmp_path):
        p = write_config(tmp_path, None, raw=json.dumps({LATERAL_SUPPLY_KEY: "garbage"}))
        cfg = load_supply_config(p)
        assert cfg.enabled is False
        assert cfg.effective_mode == "shadow"


# ---------------------------------------------------------------------------
# 模式守卫：M1 生效模式恒为 shadow
# ---------------------------------------------------------------------------
class TestModeGuard:

    def test_shadow_allowed(self, tmp_path):
        p = write_config(tmp_path, {"enabled": True, "mode": "shadow"})
        cfg = load_supply_config(p)
        assert cfg.enabled is True
        assert cfg.effective_mode == "shadow"
        assert cfg.mode_guard_notes == []

    def test_gray_forced_back_to_shadow(self, tmp_path):
        p = write_config(tmp_path, {"enabled": True, "mode": "gray"})
        cfg = load_supply_config(p)
        assert cfg.mode == "shadow"
        assert cfg.effective_mode == "shadow"
        assert "MODE_GRAY_NOT_ENABLED_M2" in cfg.mode_guard_notes

    def test_enforce_forced_back_to_shadow(self, tmp_path):
        p = write_config(tmp_path, {"enabled": True, "mode": "enforce"})
        cfg = load_supply_config(p)
        assert cfg.mode == "shadow"
        assert cfg.effective_mode == "shadow"
        assert "MODE_ENFORCE_NOT_ENABLED_M3" in cfg.mode_guard_notes

    def test_illegal_mode_forced_back_to_shadow(self, tmp_path):
        p = write_config(tmp_path, {"enabled": True, "mode": "bogus"})
        cfg = load_supply_config(p)
        assert cfg.mode == "shadow"
        assert cfg.effective_mode == "shadow"
        assert "CONFIG_INVALID" in cfg.mode_guard_notes

    @pytest.mark.parametrize("mode", ["shadow", "gray", "enforce", "bogus", ""])
    def test_effective_mode_is_always_shadow_in_m1(self, tmp_path, mode):
        # ⛔ 结构性断言：无论配置写什么，M1 生效模式恒 shadow（零落地）
        p = write_config(tmp_path, {"enabled": True, "mode": mode})
        assert load_supply_config(p).effective_mode == "shadow"

    def test_controller_honours_forced_shadow(self, tmp_path):
        p = write_config(tmp_path, {"enabled": True, "mode": "enforce",
                                    "drift_supply_enabled": True})
        cfg = load_supply_config(p)
        c = SupplyController(cfg,
                             ledger_path=tmp_path / "s.jsonl",
                             quota_ledger_path=tmp_path / "q.jsonl")
        out = c.evaluate_cycle({"cycle": 1, "drift_level": "severe"})
        for rec in out["contracts"]:
            assert rec["landable"] is False
            assert rec["landing"]["reason"] == "MODE_SHADOW_NO_LANDING"


# ---------------------------------------------------------------------------
# 双钥匙之二：landing_enabled（Archi 加固①，防单键误翻）
# ---------------------------------------------------------------------------
class TestLandingEnabledKey:

    def test_landing_enabled_defaults_false(self, tmp_path):
        # false 是安全态而非错误：缺省不告警、不进 mode_guard_notes
        p = write_config(tmp_path, {"enabled": True, "mode": "shadow"})
        cfg = load_supply_config(p)
        assert cfg.landing_enabled is False
        assert cfg.mode_guard_notes == []

    def test_landing_enabled_explicit_true_roundtrips(self, tmp_path):
        p = write_config(tmp_path, {"enabled": True, "mode": "shadow",
                                    "landing_enabled": True})
        cfg = load_supply_config(p)
        assert cfg.landing_enabled is True

    def test_landing_disabled_blocks_when_mode_gate_forced_open(
            self, tmp_path, monkeypatch):
        # 双钥匙语义锁：mode 门被强制放行（monkeypatch landing_allowed）后，
        # landing_enabled=False 仍拦截一切契约落地 -> reason=LANDING_DISABLED
        import src.core.self_learn_guidance.supply_controller as sc

        def _force_allow(_c, *, mode=None):
            return True, "MODE_GATE_FORCED_OPEN"

        monkeypatch.setattr(sc, "landing_allowed", _force_allow)
        c = SupplyController(
            SupplyConfig(enabled=True, mode="shadow", effective_mode="shadow",
                         drift_supply_enabled=True, landing_enabled=False,
                         quota=default_quota()),
            ledger_path=tmp_path / "s.jsonl",
            quota_ledger_path=tmp_path / "q.jsonl")
        out = c.evaluate_cycle({"cycle": 1, "drift_level": "mild"})
        assert out["contracts"], "须有契约才可断言"
        for rec in out["contracts"]:
            assert rec["landable"] is False
            assert rec["landing"]["reason"] == "LANDING_DISABLED"

    def test_landing_enabled_true_keeps_forced_open_landing(self, tmp_path, monkeypatch):
        # 反向锁：钥匙打开 + mode 门强制放行 -> 不被本键拦截（防恒拦实现漂移）
        import src.core.self_learn_guidance.supply_controller as sc

        def _force_allow(_c, *, mode=None):
            return True, "MODE_GATE_FORCED_OPEN"

        monkeypatch.setattr(sc, "landing_allowed", _force_allow)
        c = SupplyController(
            SupplyConfig(enabled=True, mode="shadow", effective_mode="shadow",
                         drift_supply_enabled=True, landing_enabled=True,
                         quota=default_quota()),
            ledger_path=tmp_path / "s.jsonl",
            quota_ledger_path=tmp_path / "q.jsonl")
        out = c.evaluate_cycle({"cycle": 1, "drift_level": "mild"})
        assert out["contracts"]
        for rec in out["contracts"]:
            assert rec["landable"] is True
            assert rec["landing"]["reason"] == "MODE_GATE_FORCED_OPEN"


# ---------------------------------------------------------------------------
# quota 合并与布尔解析
# ---------------------------------------------------------------------------
class TestQuotaSection:

    def test_quota_partial_override(self, tmp_path):
        p = write_config(tmp_path, {
            "enabled": True, "mode": "shadow",
            "quota": {"supply": {"duration_s": 60}}})
        cfg = load_supply_config(p)
        assert cfg.quota["supply"]["duration_s"] == 60.0
        assert cfg.quota["supply"]["mem_mb"] > 0
        assert set(cfg.quota) == {"perception", "supply", "verify"}

    def test_quota_invalid_keys_dropped(self, tmp_path):
        p = write_config(tmp_path, {
            "enabled": True, "mode": "shadow",
            "quota": {"gpu": {"mem_mb": 1}, "supply": {"gpu_hours": 2, "mem_mb": 5}}})
        cfg = load_supply_config(p)
        assert cfg.quota["supply"]["mem_mb"] == 5.0
        assert "gpu" not in cfg.quota

    def test_bool_parsing_tolerant(self, tmp_path):
        p = write_config(tmp_path, {"enabled": "true", "mode": "shadow",
                                    "drift_supply_enabled": 1})
        cfg = load_supply_config(p)
        assert cfg.enabled is True
        assert cfg.drift_supply_enabled is True


# ---------------------------------------------------------------------------
# 接线边界守卫（M2 前置授权态，team-lead 2026-10-17 裁决）
# ---------------------------------------------------------------------------
class TestZeroWiring:

    def test_lbsc_import_wiring_within_authorized_boundary(self):
        """M2 前置授权态：全 src/ 树内，唯一允许的 LBSC import =
        ``src/app/auto_scheduler_v8.py`` 导入 ``supply_controller``
        （v8 handler 经 ``SupplyController`` 走唯一裁决点，强制单入口，
        对齐 oc_control 唯一写回点纪律）。

        授权边界白名单 = {("src/app/auto_scheduler_v8.py", "supply_controller")}：
          a) 任何其他文件 import 三个 LBSC 模块任一 -> 违规；
          b) auto_scheduler_v8.py 直接 import supply_contract / compute_quota ->
             违规（须经 SupplyController 单入口）；
          c) auto_scheduler_v8.py 对 supply_controller 的 import 语句数 <= 2
             （惰性 import 在 handler 内 + 可能的模块级引用，防重复泛滥）。
        三个 LBSC 模块互相 import（quota<-contract<-controller 链）属包内聚合，
        扫描时排除三模块自身，不算违规。
        """
        root = Path(__file__).resolve().parents[2]
        src_root = root / "src"
        lbsc_modules = {
            "src/core/self_learn_guidance/supply_contract.py",
            "src/core/self_learn_guidance/supply_controller.py",
            "src/core/self_learn_guidance/compute_quota.py",
        }
        allowed_file = "src/app/auto_scheduler_v8.py"
        pattern = re.compile(
            r"^\s*(?:from|import)\s+\S*(supply_contract|supply_controller|compute_quota)",
            re.MULTILINE,
        )
        offenders: list[str] = []
        v8_import_counts: dict[str, int] = {}
        for py in src_root.rglob("*.py"):
            rel = py.relative_to(root).as_posix()
            if rel in lbsc_modules:
                continue
            try:
                text = py.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            hits = pattern.findall(text)
            if not hits:
                continue
            if rel != allowed_file:
                offenders.append(rel)
                continue
            for mod in hits:
                v8_import_counts[mod] = v8_import_counts.get(mod, 0) + 1
        # a) 白名单外零接线
        assert offenders == [], "发现未授权接线（不在授权边界白名单）: %s" % offenders
        # b) v8 只许经 supply_controller 单入口
        smuggled = sorted(set(v8_import_counts) - {"supply_controller"})
        assert smuggled == [], (
            "auto_scheduler_v8 越界直接 import（须经 SupplyController 单入口）: %s"
            % smuggled
        )
        # c) import 语句数防泛滥（实测当前 1 处惰性 import @ handler 内）
        assert v8_import_counts.get("supply_controller", 0) <= 2, (
            "auto_scheduler_v8 对 supply_controller 的 import 语句数超限: %d"
            % v8_import_counts.get("supply_controller", 0)
        )

    def test_package_init_untouched_by_lbsc(self):
        """``self_learn_guidance/__init__.py`` 不得因 LBSC 新增 import（无副作用纪律）。"""
        init = Path(__file__).resolve().parents[2] / (
            "src/core/self_learn_guidance/__init__.py")
        text = init.read_text(encoding="utf-8")
        assert "supply_contract" not in text
        assert "supply_controller" not in text
        assert "compute_quota" not in text
