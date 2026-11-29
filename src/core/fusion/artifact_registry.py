"""学习产物消费台账（Artifact Consumption Registry）—— P0-2 / T04。

## 存在理由

本仓已多次出现同一类**静默丢弃**缺陷：学习产物被正确计算、正确落盘、日志
还打印了"已应用"，但它从未进入融合数值或训练输入。典型三例（均实测）：

| 产物 | 现象 | 断点类型 |
|---|---|---|
| ``logs/regret_weights.json`` | 每周期被读并被写进 ``self.weights``，而 ``self.weights`` 在融合上的唯一读点被 ``strategy_override`` 抢占 | ``conditional_blocked`` |
| ``logs/applied_strategy_weights.json`` | 有读取代码，但 A/B 实验 ``paused`` ⇒ 永不应用 | ``conditional_blocked`` |
| ``logs/feature_policy.json`` | 文档声称 ``engineer.extract_all_features`` 读取应用；**该文件从未被产出，也无任何读取点** | ``no_reader`` |

于是"有代码""有日志""有文件"三者都不能证明"被消费"。唯一可靠的判据是
**逐产物列出读取点（file:line）并由机器复验**。本模块即该判据的载体。

## 设计要点

* **零副作用**：导入期只读常量；``build_registry`` 只 ``stat`` + 只读 ``src/``。
  仅 ``write_registry`` 显式写 ``logs/``。
* **不自证**：读取点由 ``_find_readers`` 在 ``src/`` 内**实搜**得到，而不是被
  声明后直接采信。声明值与实测值不一致 ⇒ ``DECLARED_MISMATCH``，台账自曝矛盾。
* **不判好坏**：只判"能否被消费到"，不含任何命中率/校准类指标（R2）。

## reader_path 词表（五值，架构文档 §3.4）

``main_chain_predict`` / ``main_chain_contract`` / ``report_fallback`` /
``shadow`` / ``offline_tool``，外加 ``none`` 表示**已知无消费方**。

## breakpoint 词表（四值，架构文档 §3.4）

``no_reader`` / ``unreachable_code`` / ``conditional_blocked`` / ``silent_discard``。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

READER_PATHS: tuple[str, ...] = (
    "main_chain_predict",
    "main_chain_contract",
    "report_fallback",
    "shadow",
    "offline_tool",
    "none",
)

BREAKPOINTS: tuple[str, ...] = (
    "no_reader",
    "unreachable_code",
    "conditional_blocked",
    "silent_discard",
)

#: 读取 API 标记（出现任一即视为该行邻域是"读"）
_READ_MARKERS: tuple[str, ...] = (
    "read_text(",
    "json.loads(",
    "json.load(",
    "_read_json(",
    "load_weights(",
    "load_regime(",
    "load_fusion_policy(",
    "get_regime_weights(",
    ".exists()",
)

#: 写入 API 标记（出现任一且无读取标记 ⇒ 判定为"写"）
_WRITE_MARKERS: tuple[str, ...] = (
    "atomic_write_json(",
    "write_text(",
    "json.dump(",
    "os.replace(",
    "mkdir(",
)


@dataclass
class ArtifactSpec:
    """单个学习产物的静态声明（读取点由运行时实搜复验）。"""

    name: str
    rel_path: str
    producer: str
    declared_reader_path: str
    note: str = ""
    #: 已知断点；``None`` 表示声明为"应可消费"
    known_breakpoint: str | None = None
    #: 间接读取锚点：读该产物的**函数/符号名**。用于路径字面量不出现在读取点的情形
    #: （如 engineer 经 ``get_invalid_features()`` 间接读 mask）。每一项都会被实搜复验：
    #: 必须存在 ``def`` 且存在 ≥1 处调用点，否则不计入。
    reader_symbols: tuple[str, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)


#: 产物清单。``declared_reader_path`` 必须与 ``_find_readers`` 的实测结果同向
#: （声明 ``none`` ⟺ 实测 0 个读取点），否则台账报 ``DECLARED_MISMATCH``。
ARTIFACTS: tuple[ArtifactSpec, ...] = (
    ArtifactSpec(
        name="regret_weights",
        rel_path="logs/regret_weights.json",
        producer="src/core/models/online_regret_weights.py",
        declared_reader_path="main_chain_predict",
        known_breakpoint="conditional_blocked",
        note=(
            "enhanced_predictor.py:2503 读入并写 self.weights，但 self.weights 在融合上的"
            "唯一读点 _get_dynamic_weights(:4664) 被 strategy_override 抢占 ⇒ 计算后作废"
        ),
    ),
    ArtifactSpec(
        name="regime_state",
        rel_path="logs/regime_state.json",
        producer="src/core/adaptive/regime_router.py",
        declared_reader_path="main_chain_predict",
        known_breakpoint="conditional_blocked",
        note="同一处置路径：:2426 写 self.weights，仍被 strategy_override 遮蔽",
    ),
    ArtifactSpec(
        name="experience_replay_policy",
        rel_path="logs/experience_replay_policy.json",
        producer="src/core/self_learning.py (experience_replay 分支)",
        declared_reader_path="main_chain_predict",
        known_breakpoint="conditional_blocked",
        note=(
            "不受 phase2 A/B 门控（客户明确诉求），但仍依赖 _get_dynamic_weights 才能"
            "进融合 ⇒ 与 regret/regime 同病"
        ),
    ),
    ArtifactSpec(
        name="applied_strategy_weights",
        rel_path="logs/applied_strategy_weights.json",
        producer="src/core/self_learning.py (ensemble_weights 分支)",
        declared_reader_path="main_chain_predict",
        known_breakpoint="conditional_blocked",
        note="A/B 实验 phase2_self_learning_weights 长期 paused ⇒ :2452 永不进入（O-110 已把该判定前移以降噪）",
    ),
    ArtifactSpec(
        name="phase2_ab_experiment",
        rel_path="logs/phase2_ab_experiment.json",
        producer="A/B 实验注册器",
        declared_reader_path="main_chain_predict",
        note="作为 applied_strategy_weights 的门控输入被 _phase2_ab_active 读取",
    ),
    ArtifactSpec(
        name="fusion_policy",
        rel_path="logs/fusion_policy.json",
        producer="src/core/self_learning.py (fusion_action 分支)",
        declared_reader_path="main_chain_predict",
        note="window_winners_fusion.load_fusion_policy 读取；该融合层默认 enabled=false（纯影子）",
    ),
    ArtifactSpec(
        name="weight_set_recommendation",
        rel_path="models/weight_set_recommendation.json",
        producer="src/core/evaluation/weight_set_evaluator.py",
        declared_reader_path="shadow",
        note=(
            "T05 接线后由 enhanced_predictor._resolve_fusion_weights 读取并注入 "
            "FusionContext.weight_set_recommendation ⇒ 进入影子候选。**刻意不应用**："
            "fusion_arbitration.json 的 weight_set.apply=false，gate_weight_set 的 "
            "apply_switch 恒不过 ⇒ 只留痕、不改 p_final（R3 影子不碰数值）。"
        ),
    ),
    ArtifactSpec(
        name="evaluation_feedback",
        rel_path="models/evaluation_feedback.json",
        producer="src/core/self_learning.py (evaluation_feedback 分支)",
        declared_reader_path="report_fallback",
        note="D8：其 model_weights 为竞争权重源，与 strategy_weights 数值不同且无仲裁 ⇒ 长期静默落败",
    ),
    ArtifactSpec(
        name="feature_policy",
        rel_path="logs/feature_policy.json",
        producer="src/core/self_learning.py:4894 (feature_action 分支，条件触发)",
        declared_reader_path="none",
        known_breakpoint="no_reader",
        note=(
            "【E-4】self_learning.py:4875 旧注释声称 engineer.extract_all_features 读取应用，"
            "实测 src/ 内零读取点、且该文件从未被产出（feature_action 分支从未触发）。"
            "已按实测更正注释，台账长期登记为 no_reader。"
        ),
    ),
    ArtifactSpec(
        name="auto_feature_discoveries",
        rel_path="logs/auto_feature_discoveries.json",
        producer="src/core/features/auto_feature_learner.py",
        declared_reader_path="none",
        known_breakpoint="no_reader",
        note=(
            "【E-5·同类新发现】self_learning.py:3760 注释声称 ``add_features: 来自 "
            "auto_feature_discoveries.json 中过三门的候选``，但实测该文件**零读取点**："
            "候选实际由调用方经 ``source_metrics`` 注入，文件本身无人读。"
            "当前 auto_feature_discovery=false ⇒ 文件也不存在 ⇒ 现阶段无实际损失，"
            "但注释与实现不符，属同类「静默假声明」。"
        ),
    ),
    ArtifactSpec(
        name="invalid_feature_mask",
        rel_path="logs/invalid_feature_mask.json",
        producer="src/core/features/auto_feature_learner.py (run_invalid_feature_detection)",
        declared_reader_path="main_chain_contract",
        reader_symbols=("get_invalid_features",),
        note=(
            "engineer.py:2581 经 ``get_invalid_features()`` 间接读取（路径字面量不出现在读取点，"
            "故需符号级锚点）。门控 ``feature_auto_learning.invalid_feature_detection=false`` ⇒ 空转"
        ),
    ),
)


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent.parent


def _scan_src(repo_root: Path) -> list[tuple[str, str]]:
    """返回 ``[(rel_file, line_text), ...]``（仅 src/ 下 .py）。"""
    out: list[tuple[str, str]] = []
    for p in (Path(repo_root) / "src").rglob("*.py"):
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        rel = str(p.relative_to(repo_root)).replace("\\", "/")
        for i, ln in enumerate(text.splitlines(), 1):
            out.append((f"{rel}:{i}", ln))
    return out


def _find_readers(src_lines: list[tuple[str, str]], rel_path: str, name: str) -> list[dict[str, str]]:
    """在 ``src/`` 内实搜该产物的**读取**点。

    判定（保守，宁可漏判"读"也不误判成"读"）：
      * 行内出现完整 ``rel_path`` 字面量，或出现 ``"<basename>"`` 且 ``name`` 匹配；
      * 剔除纯注释行（``#`` 起首）；
      * 在该行 ±6 行窗口内找读取 API 标记；命中 ⇒ reader；
      * 仅命中写入 API ⇒ writer（不计入 reader）；
      * 两者皆无 ⇒ mention（docstring/日志文本，不计入）。
    """
    base = Path(rel_path).name
    needle = f"/{base}"
    idx = [i for i, (_, ln) in enumerate(src_lines) if (rel_path in ln or needle in ln or base in ln)]
    readers: list[dict[str, str]] = []
    seen: set[str] = set()
    for i in idx:
        loc, ln = src_lines[i]
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        # 只认"确实提到该产物"的行，避免 basename 过短造成大面积误命中
        if rel_path not in ln and base not in ln:
            continue
        window = "\n".join(t for _, t in src_lines[max(0, i - 6): i + 7])
        is_read = any(m in window for m in _READ_MARKERS)
        is_write = any(m in window for m in _WRITE_MARKERS)
        if not is_read:
            continue
        if is_write and not is_read:
            continue
        if loc in seen:
            continue
        seen.add(loc)
        readers.append({"at": loc, "snippet": s[:160]})
    return readers


def _find_symbol_readers(src_lines: list[tuple[str, str]], symbols: tuple[str, ...]) -> list[dict[str, str]]:
    """按**函数/符号**找间接读取点（路径字面量不出现在读取点的情形）。

    每个符号必须同时满足：
      ① 存在 ``def <sym>(`` 定义；
      ② 存在 ≥1 处 ``<sym>(`` 调用点（排除 ``def`` 行与注释行）。
    否则该符号不计入 —— 防止「声明一个不存在的函数」虚构读取者。
    """
    out: list[dict[str, str]] = []
    for sym in symbols:
        has_def = any(f"def {sym}(" in ln for _, ln in src_lines)
        if not has_def:
            continue
        calls = [
            (loc, ln.strip())
            for loc, ln in src_lines
            if f"{sym}(" in ln and f"def {sym}(" not in ln and not ln.strip().startswith("#")
        ]
        if not calls:
            continue
        loc, snip = calls[0]
        out.append({"at": loc, "snippet": snip[:160], "via_symbol": sym})
    return out


def build_registry(repo_root: Path | None = None) -> dict[str, Any]:
    """构建台账（只读 + stat，零写入）。

    Returns:
        ``{"schema":..., "generated_at":..., "artifacts":[...], "summary":{...}}``
    """
    root = Path(repo_root) if repo_root is not None else _repo_root()
    src_lines = _scan_src(root)

    items: list[dict[str, Any]] = []
    for spec in ARTIFACTS:
        p = root / spec.rel_path
        present = p.exists()
        size = age = None
        if present:
            try:
                st = p.stat()
                size = int(st.st_size)
                import time as _t

                age = round((_t.time() - st.st_mtime) / 3600.0, 2)
            except Exception:
                size = age = None

        readers = _find_readers(src_lines, spec.rel_path, spec.name)
        indirect = _find_symbol_readers(src_lines, spec.reader_symbols)
        n_read = len(readers) + len(indirect)

        if not present:
            effective = "ABSENT"
        elif n_read == 0:
            effective = "ORPHAN"
        elif spec.known_breakpoint:
            effective = "BLOCKED"
        else:
            effective = {
                "main_chain_predict": "CONSUMED",
                "main_chain_contract": "CONSUMED",
                "shadow": "SHADOW",
                "report_fallback": "REPORT_ONLY",
                "offline_tool": "OFFLINE_TOOL",
                "none": "ORPHAN",
            }.get(spec.declared_reader_path, "UNCLASSIFIED")

        bp = spec.known_breakpoint
        declared_none = spec.declared_reader_path == "none"
        mismatch = declared_none != (n_read == 0)
        if mismatch:
            bp = "no_reader" if declared_none else "silent_discard"

        items.append(
            {
                "artifact": spec.name,
                "path": spec.rel_path,
                "present": present,
                "size_bytes": size,
                "age_hours": age,
                "producer": spec.producer,
                "reader_path": spec.declared_reader_path,
                "reader_count": n_read,
                "readers": readers,
                "indirect_readers": indirect,
                "effective": effective,
                "breakpoint": bp,
                "declared_mismatch": bool(mismatch),
                "note": spec.note,
            }
        )

    orphan = [i["artifact"] for i in items if i["effective"] in ("ORPHAN", "ABSENT")]
    absents = [i["artifact"] for i in items if not i["present"]]
    mismatched = [i["artifact"] for i in items if i["declared_mismatch"]]
    blocked = [i["artifact"] for i in items if i["breakpoint"]]
    return {
        "schema": "learning_artifact_registry.v1",
        "repo_root": str(root),
        "artifacts": items,
        "summary": {
            "n": len(items),
            "consumed": sum(1 for i in items if i["effective"] == "CONSUMED"),
            "blocked": sum(1 for i in items if i["effective"] == "BLOCKED"),
            "shadow": sum(1 for i in items if i["effective"] == "SHADOW"),
            "orphan_or_absent": orphan,
            "absent": absents,
            "declared_mismatch": mismatched,
            "known_breakpoints": blocked,
            "invariant": "declared_mismatch==[] （声明与实测读取点同向）",
        },
    }


def write_registry(repo_root: Path | None = None, out_rel: str = "logs/learning_artifact_registry.json") -> Path:
    """构建并原子写出台账。返回落盘路径。"""
    from src.core.utils.atomic_io import atomic_write_json

    root = Path(repo_root) if repo_root is not None else _repo_root()
    rec = build_registry(root)
    out = root / out_rel
    out.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(out, rec)
    return out


def main(argv: list[str] | None = None) -> int:
    """CLI：``python -m src.core.fusion.artifact_registry [--json]``。"""
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    rec = build_registry()
    if "--json" in args:
        print(json.dumps(rec, ensure_ascii=False, indent=2))
        return 0
    s = rec["summary"]
    print(
        f"[ARTIFACT-REG] n={s['n']} consumed={s['consumed']} "
        f"blocked={s['blocked']} shadow={s['shadow']}"
    )
    for i in rec["artifacts"]:
        flag = "!" if i["effective"] in ("ORPHAN", "ABSENT") else " "
        print(
            f" {flag} {i['artifact']:28s} {i['effective']:12s} "
            f"readers={i['reader_count']:2d} present={str(i['present']):5s} "
            f"bp={i['breakpoint'] or '-'}"
        )
    if s["declared_mismatch"]:
        print(f"[ARTIFACT-REG] DECLARED_MISMATCH={s['declared_mismatch']}")
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
