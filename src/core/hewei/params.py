"""和尾形态学链引擎 · 参数与冻结表（SPEC v1.0 §6.2 / §4.5 / 附录 B）。

设计要点：
- 单一真源 = ``config/hewei_chain.yaml``。``enabled`` 默认 false：客户确认冻结参数前，
  日循环不挂链、引擎拒绝进入验证段（SPEC §7 步骤 0「复述确认」）。
- 参数一经进入验证段即冻结：``HeWeiParams.frozen_payload()`` 给出确定性内容，
  ``frozen_signature()`` 给出 sha256 指纹，引擎把两者一并写进产物，供事后核对
  「验证段一个参数都没改」（SPEC §5 规则冻结）。
- 无新增外部依赖：仅用仓库既有的 PyYAML + 标准库。
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from src.core.config import CONFIG_DIR

CONFIG_PATH = CONFIG_DIR / "hewei_chain.yaml"

# SPEC 附录 B 状态与枚举约定（不得扩充）
SHAPES = ("same", "up", "down")
THRESHOLD_MODES = ("ge_E", "ge_E_minus_1", "ge_ratio")
# 「排除力度」口径：active_periods = 仅触发排除的期平均（§9.1「稳定排除」读法）；
# all_periods = 全部验证期平均（最保守）。两者都入产物，裁决按此项选择。
EXCLUDE_POWER_BASES = ("active_periods", "all_periods")

# 逼近阈值文案（用于产物与邮件，与 SPEC §4.5 原文一致）
THRESHOLD_LABELS = {
    "ge_E": "C ≥ E",
    "ge_E_minus_1": "C ≥ E − 1",
    "ge_ratio": "C ≥ 0.8 · E",
}

N_POSITIONS_DEFAULT = 5

# 配置文件允许的顶层键（含仅作文档用途的说明键）
_ALLOWED_KEYS = frozenset(
    {
        "spec_version",
        "enabled",
        "mode",
        "params_frozen",
        "combos",
        "shapes",
        "gap",
        "windows",
        "threshold_mode",
        "threshold_ratio",
        "resample_times",
        "resample_z",
        "min_sample",
        "window_spread_tol",
        "train_ratio",
        "due_horizon",
        "max_exclude_per_position",
        "min_exclude_power",
        "exclude_power_basis",
        "alpha",
        "control_trials",
        "control_seed",
        "resonance_min_members",
        "death_value_mismatch",
        "death_gap_mismatch",
        "n_positions",
        "note",
        "pending_customer_confirmation",
    }
)


class HeWeiConfigError(ValueError):
    """配置缺失/非法。调用方（日循环任务）按 fail-open 处理，不影响主链。"""


@dataclass(frozen=True)
class ComboTerm:
    """相加项：``offset`` 期前的第 ``positions`` 位参与相加取尾。

    ``offset=0`` 指链成员自身那一期（回测时该期已开奖，属历史已知，不构成前视）；
    ``offset>0`` 指该期往前推的一期（如 offset=2 表示上上期）。
    """

    offset: int
    positions: tuple[int, ...]


@dataclass(frozen=True)
class Combo:
    """一个相加组合（SPEC §2.2 组合自由度）。"""

    combo_id: str
    terms: tuple[ComboTerm, ...]

    @property
    def positions(self) -> tuple[int, ...]:
        """该组合覆盖的位（升序去重）：分位置排除指标按此归属。"""
        out: list[int] = []
        for term in self.terms:
            for pos in term.positions:
                if pos not in out:
                    out.append(pos)
        return tuple(sorted(out))

    def to_dict(self) -> dict[str, Any]:
        return {
            "combo_id": self.combo_id,
            "terms": [
                {"offset": t.offset, "positions": list(t.positions)} for t in self.terms
            ],
            "covered_positions": list(self.positions),
        }


@dataclass(frozen=True)
class HeWeiParams:
    """全部冻结参数的不可变快照（SPEC §6.2 核心参数 + §4.4/§5 协议参数）。"""

    enabled: bool
    mode: str
    params_frozen: bool
    combos: tuple[Combo, ...]
    shapes: tuple[str, ...]
    gap: int
    windows: tuple[int, ...]
    threshold_mode: str
    threshold_ratio: float
    resample_times: int
    resample_z: float
    min_sample: int
    window_spread_tol: float
    train_ratio: float
    due_horizon: int
    max_exclude_per_position: int
    min_exclude_power: float
    exclude_power_basis: str
    alpha: float
    control_trials: int
    control_seed: int
    resonance_min_members: int
    death_value_mismatch: bool
    death_gap_mismatch: bool
    n_positions: int = N_POSITIONS_DEFAULT
    note: str = ""
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    # ── 派生量 ────────────────────────────────────────────────
    def threshold(self, extreme: int) -> int:
        """逼近阈值 E → 具体次数门限（SPEC §4.5，仅三种可选口径）。"""
        extreme = max(1, int(extreme))
        if self.threshold_mode == "ge_E":
            return extreme
        if self.threshold_mode == "ge_E_minus_1":
            return max(1, extreme - 1)
        if self.threshold_mode == "ge_ratio":
            return max(1, math.ceil(self.threshold_ratio * extreme))
        raise HeWeiConfigError(f"未知逼近阈值口径: {self.threshold_mode}")

    def threshold_label(self) -> str:
        return THRESHOLD_LABELS.get(self.threshold_mode, self.threshold_mode)

    def varieties(self) -> tuple[tuple[str, str, int], ...]:
        """形态分层键 =（组合, 形态, 间隔 d），极值按此分层统计（SPEC §4.3）。"""
        return tuple(
            (combo.combo_id, shape, self.gap)
            for combo in self.combos
            for shape in self.shapes
        )

    def frozen_payload(self) -> dict[str, Any]:
        """冻结参数的确定性内容（不含极值表；极值由引擎单独附加）。"""
        return {
            "combos": [c.to_dict() for c in self.combos],
            "shapes": list(self.shapes),
            "gap": self.gap,
            "windows": list(self.windows),
            "threshold_mode": self.threshold_mode,
            "threshold_ratio": self.threshold_ratio,
            "resample_times": self.resample_times,
            "resample_z": self.resample_z,
            "min_sample": self.min_sample,
            "window_spread_tol": self.window_spread_tol,
            "train_ratio": self.train_ratio,
            "due_horizon": self.due_horizon,
            "max_exclude_per_position": self.max_exclude_per_position,
            "min_exclude_power": self.min_exclude_power,
            "exclude_power_basis": self.exclude_power_basis,
            "alpha": self.alpha,
            "control_trials": self.control_trials,
            "control_seed": self.control_seed,
            "resonance_min_members": self.resonance_min_members,
            "death_value_mismatch": self.death_value_mismatch,
            "death_gap_mismatch": self.death_gap_mismatch,
            "n_positions": self.n_positions,
        }

    def frozen_signature(self) -> str:
        """冻结指纹：参数内容 + 极值表的 sha256（极值表由引擎注入 ``raw["extremes"]``）。"""
        payload = {"params": self.frozen_payload(), "extremes": self.raw.get("extremes")}
        blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def with_extremes(self, extremes: dict[str, Any]) -> HeWeiParams:
        """附加极值表后返回新快照（不可变风格，避免验证段被就地篡改）。"""
        raw = dict(self.raw)
        raw["extremes"] = extremes
        return HeWeiParams(
            **{**self.__dict__, "raw": raw}
        )


# ── 加载与校验 ────────────────────────────────────────────────
def _as_bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    raise HeWeiConfigError(f"{name} 必须是布尔值，实际={value!r}")


def _as_int(value: Any, name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise HeWeiConfigError(f"{name} 必须是整数，实际={value!r}")
    if minimum is not None and value < minimum:
        raise HeWeiConfigError(f"{name} 必须 ≥ {minimum}，实际={value}")
    return value


def _as_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise HeWeiConfigError(f"{name} 必须是数值，实际={value!r}")
    return float(value)


def _as_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise HeWeiConfigError(f"{name} 必须是非空字符串，实际={value!r}")
    return value.strip()


def _parse_combo(raw: Any, n_positions: int, used_ids: set[str]) -> Combo:
    if not isinstance(raw, dict):
        raise HeWeiConfigError(f"combos 元素必须是映射，实际={raw!r}")
    combo_id = _as_str(raw.get("id") or raw.get("combo_id"), "combos[].id")
    if combo_id in used_ids:
        raise HeWeiConfigError(f"组合 id 重复: {combo_id}")
    used_ids.add(combo_id)

    terms_raw = raw.get("terms")
    if not isinstance(terms_raw, list) or not terms_raw:
        raise HeWeiConfigError(f"组合 {combo_id} 缺少 terms")
    terms: list[ComboTerm] = []
    for term in terms_raw:
        if not isinstance(term, dict):
            raise HeWeiConfigError(f"组合 {combo_id} 的 term 必须是映射")
        offset = _as_int(term.get("offset", 0), f"组合 {combo_id} 的 offset", minimum=0)
        positions_raw = term.get("positions")
        if not isinstance(positions_raw, list) or not positions_raw:
            raise HeWeiConfigError(f"组合 {combo_id} 的 positions 不能为空")
        positions = tuple(
            _as_int(p, f"组合 {combo_id} 的 position", minimum=1) for p in positions_raw
        )
        bad = [p for p in positions if p > n_positions]
        if bad:
            raise HeWeiConfigError(f"组合 {combo_id} 位置越界: {bad}（共 {n_positions} 位）")
        terms.append(ComboTerm(offset=offset, positions=positions))
    return Combo(combo_id=combo_id, terms=tuple(terms))


def params_from_mapping(raw: dict[str, Any]) -> HeWeiParams:
    """从映射构造并校验冻结参数（缺键一律报错，不静默取默认值）。"""
    if not isinstance(raw, dict):
        raise HeWeiConfigError("和尾链配置必须是映射")

    unknown_keys = sorted(set(raw) - _ALLOWED_KEYS)
    if unknown_keys:
        # 键名写错等于参数悄悄失效 → 直接报错，而不是静默忽略。
        raise HeWeiConfigError(f"未知配置键（疑似拼写错误）: {unknown_keys}")

    def pick(key: str, default: Any = None) -> Any:
        if key in raw:
            return raw[key]
        if default is not None:
            return default
        raise HeWeiConfigError(f"缺少必填参数: {key}")

    n_positions = _as_int(pick("n_positions", N_POSITIONS_DEFAULT), "n_positions", minimum=1)
    combos_raw = raw.get("combos")
    if not isinstance(combos_raw, list) or not combos_raw:
        raise HeWeiConfigError("combos 不能为空（SPEC §6.2 须显式给出相加组合）")
    used: set[str] = set()
    combos = tuple(_parse_combo(c, n_positions, used) for c in combos_raw)

    shapes_raw = raw.get("shapes")
    if not isinstance(shapes_raw, list) or not shapes_raw:
        raise HeWeiConfigError("shapes 不能为空（same / up / down 至少一种）")
    shapes = tuple(_as_str(s, "shapes[]") for s in shapes_raw)
    if len(set(shapes)) != len(shapes):
        raise HeWeiConfigError(f"shapes 重复: {list(shapes)}")
    unknown = [s for s in shapes if s not in SHAPES]
    if unknown:
        raise HeWeiConfigError(f"未知形态: {unknown}（仅允许 {list(SHAPES)}）")

    windows_raw = raw.get("windows")
    if not isinstance(windows_raw, list) or not windows_raw:
        raise HeWeiConfigError("windows 不能为空（SPEC §4.4 多窗口交叉）")
    windows = tuple(sorted({_as_int(w, "windows[]", minimum=2) for w in windows_raw}))

    threshold_mode = _as_str(pick("threshold_mode"), "threshold_mode")
    if threshold_mode not in THRESHOLD_MODES:
        raise HeWeiConfigError(f"未知逼近阈值口径: {threshold_mode}（仅 {list(THRESHOLD_MODES)}）")

    params = HeWeiParams(
        enabled=_as_bool(pick("enabled", False), "enabled"),
        mode=_as_str(pick("mode", "shadow"), "mode"),
        params_frozen=_as_bool(pick("params_frozen", False), "params_frozen"),
        combos=combos,
        shapes=shapes,
        gap=_as_int(pick("gap"), "gap", minimum=1),
        windows=windows,
        threshold_mode=threshold_mode,
        threshold_ratio=_as_float(pick("threshold_ratio", 0.8), "threshold_ratio"),
        resample_times=_as_int(pick("resample_times", 20), "resample_times", minimum=2),
        resample_z=_as_float(pick("resample_z", 2.0), "resample_z"),
        min_sample=_as_int(pick("min_sample", 5), "min_sample", minimum=1),
        window_spread_tol=_as_float(pick("window_spread_tol", 0.25), "window_spread_tol"),
        train_ratio=_as_float(pick("train_ratio"), "train_ratio"),
        due_horizon=_as_int(pick("due_horizon", 1), "due_horizon", minimum=1),
        max_exclude_per_position=_as_int(
            pick("max_exclude_per_position", 2), "max_exclude_per_position", minimum=1
        ),
        min_exclude_power=_as_float(pick("min_exclude_power", 2.0), "min_exclude_power"),
        exclude_power_basis=_as_str(
            pick("exclude_power_basis", "active_periods"), "exclude_power_basis"
        ),
        alpha=_as_float(pick("alpha", 0.05), "alpha"),
        control_trials=_as_int(pick("control_trials", 200), "control_trials", minimum=1),
        control_seed=_as_int(pick("control_seed", 20270102), "control_seed"),
        resonance_min_members=_as_int(
            pick("resonance_min_members", 1), "resonance_min_members", minimum=1
        ),
        death_value_mismatch=_as_bool(
            pick("death_value_mismatch", True), "death_value_mismatch"
        ),
        death_gap_mismatch=_as_bool(pick("death_gap_mismatch", True), "death_gap_mismatch"),
        n_positions=n_positions,
        note=str(raw.get("note") or ""),
        raw=dict(raw),
    )

    if not 0.0 < params.train_ratio < 1.0:
        raise HeWeiConfigError(f"train_ratio 必须落在 (0,1)，实际={params.train_ratio}")
    if not 0.0 < params.alpha < 1.0:
        raise HeWeiConfigError(f"alpha 必须落在 (0,1)，实际={params.alpha}")
    if not 0.0 < params.threshold_ratio <= 1.0:
        raise HeWeiConfigError(f"threshold_ratio 必须落在 (0,1]，实际={params.threshold_ratio}")
    if params.window_spread_tol < 0:
        raise HeWeiConfigError("window_spread_tol 不能为负")
    if params.max_exclude_per_position > params.n_positions:
        raise HeWeiConfigError("max_exclude_per_position 不能超过总位数")
    if params.exclude_power_basis not in EXCLUDE_POWER_BASES:
        raise HeWeiConfigError(
            f"未知排除力度口径: {params.exclude_power_basis}（仅 {list(EXCLUDE_POWER_BASES)}）"
        )
    if not (params.death_value_mismatch or params.death_gap_mismatch):
        # SPEC §3.3「满足任一即判中断」：两条判据全关等于没有中断判据 → 非法。
        raise HeWeiConfigError("中断判据不能全部关闭（SPEC §3.3）")
    return params


def load_params(path: Path | None = None) -> HeWeiParams:
    """读取 ``config/hewei_chain.yaml`` 并校验。

    Raises:
        HeWeiConfigError: 文件缺失、YAML 非法或参数不合法。
    """
    target = Path(path) if path is not None else CONFIG_PATH
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise HeWeiConfigError(f"和尾链配置读取失败({target}): {exc}") from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise HeWeiConfigError(f"和尾链配置 YAML 解析失败({target}): {exc}") from exc
    if not isinstance(raw, dict):
        raise HeWeiConfigError(f"和尾链配置根节点必须是映射: {target}")
    return params_from_mapping(raw)


def hewei_enabled(path: Path | None = None) -> bool:
    """日循环挂链开关（fail-open：读不到/解析失败一律视为关闭）。"""
    try:
        return load_params(path).enabled
    except HeWeiConfigError:
        return False
