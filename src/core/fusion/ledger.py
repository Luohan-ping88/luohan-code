"""P0-1 台账：``logs/fusion_weight_arbitration_<cycle>.jsonl`` 追加写 + fsync。

设计依据：ARCH-PL5-DEEP-AUTOLEARN-2026-10-28 §3.1（类图）、§3.3（台账 Schema）、
§7.1（命名与日志前缀）、§7.6（禁止无声丢弃）。

持久化纪律对齐 ``src/core/observability/oc_control.py:661-667``：
``flush`` + ``os.fsync``，且**写盘失败绝不阻断预测**（只记 ``ledger_error``）。

【D3 关键设计】A2「静默旁路清零」需要"声称已应用"的**独立证据**：
``enhanced_predictor.py`` 里四个「已应用」日志与仲裁结论原本无法自动勾稽。
故在每个日志行的**前一行**各插一次 :meth:`note_weight_mutation`，
使台账内嵌 ``weight_mutations`` 段 ⇒ A2 判定落成**可计算的勾稽等式**（§1.5）。

⚠ **两类行，勿混**（本文件内并存，语义不同，恒差 1 行）：
  * ``note_weight_mutation(...)`` 的**调用行**；
  * 紧随其后那行 ``logger.info("[dynamic_weights] 应用 …")`` 的**日志行**（= 调用行 + 1）。
引用哪一类就写哪一类：**台账取证/自动对账用日志行，讲代码改动用调用行**。

⛔ **不要在注释或常量里写死这两组行号**：2026-11-14 起日志行号由
:func:`resolve_mutation_source_lines` 按 :data:`MUTATION_APPLIED_LOG` 的原文
**现场解析**。此前那份硬编码表漂移过四次（2405→2504→2505→2518），每次都要手工
重校准；漏改时台账 ``from_line`` 会静默指向无关代码 —— 比缺锚点更危险。

【导入零副作用】模块级不做任何 IO；目录创建、文件打开均发生在 :meth:`append` 内。
"""

from __future__ import annotations

import atexit
import json
import os
from pathlib import Path
from threading import Lock
from typing import Any

from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

#: 日志前缀（§7.1）
LOG_PREFIX: str = "[FUSION-ARB]"

#: 台账 schema（§3.3）
LEDGER_SCHEMA: str = "fusion_weight_arbitration.v1"

#: mutation 日志行的宿主文件（相对仓库根）。
#:
#: 2026-11-14 起**日志原文是唯一真源**（:data:`MUTATION_APPLIED_LOG`），行号一律由
#: :func:`resolve_mutation_source_lines` 现场解析得出。原 ``MUTATION_SOURCE_LINES``
#: 硬编码表已删除：它漂移过四次（2405 → 2504 → 2505 → 2518），每次都要手工同步；
#: 漏改时台账 ``from_line`` 会静默指向无关代码，比缺锚点更危险。
MUTATION_SOURCE_FILE: str = "src/core/models/enhanced_predictor.py"

#: mutation 的"已应用"日志原文（**四条采集锚点的唯一真源**，也是 A2 对账判据 P-1）
#:
#: ⚠ 口径：本字段是**人读锚点，非机器键**。若将来做自动 A2 对账，须用
#: ``from_line`` 定位 + 行尾 ``权重: `` 后缀作**双条件**判定，**不得加长 needle**
#: —— 加长会把「前缀稳定」变成「格式一改就永久失配」（且 f-string 插值位置一变，
#: 越长的 needle 越容易失效）。
#:
#: ⚠ 取值必须是**真实日志行的稳定前缀**（``grep`` 能命中），不得凭想象写：
#:   * ``regime`` 的旧值 ``"[dynamic_weights] 应用 regime 权重"`` **不可能**出现在真实
#:     日志行里：动态插值 ``({rs['regime']})`` 恰好横在 ``regime`` 与 ``权重`` 之间
#:     —— **这一条读源码即可证明，不依赖任何日志样本**。
#:     ⚠ 但「生产日志 0 命中」**不能**当证据：该分支受四重门控
#:     （``cfg["regime_apply"]`` + ``regime_state.json`` 48h 新鲜度 +
#:     ``rs["apply_custom_weights"]`` + ``regime ∈ {WEAK_SIGNAL, BREAKOUT}``），
#:     同期 ``regret`` needle 在 ``logs/system.log*`` 里命中数千次而 ``regime`` 全为 0
#:     ⇒ 在当前数据上「0 命中」与「分支从未跑过」**不可区分**。
#:     现截到 ``regime`` 为止，是真实行的稳定前缀且可 grep 命中。
#:   * 另三项已逐条实测为对应日志行的子串。
#:
#: ⚠ **每条 needle 在 :data:`MUTATION_SOURCE_FILE` 内必须恰好命中 1 行**：
#: 0 命中=文案被改写、多命中=锚点失去区分度。该前提由
#: ``tests/test_fusion_arbitration.py::test_mutation_anchors_resolve_uniquely`` 锁死；
#: 只要它绿，改被采集文件的任意行数都**不需要**任何同步动作。
MUTATION_APPLIED_LOG: dict[str, str] = {
    "regret": "[dynamic_weights] 应用 regret 权重",
    "regime": "[dynamic_weights] 应用 regime",
    "applied_strategy_weights": "[dynamic_weights] 应用自学习经验策略权重(treatment)",
    "experience_replay": "[dynamic_weights] 应用经验回放权重调整",
}

#: mutation source → candidate source 映射（§1.5 A2 勾稽等式）
MUTATION_SOURCE_MAP: dict[str, str] = {
    "regret": "dynamic_weights",
    "regime": "dynamic_weights",
    "experience_replay": "dynamic_weights",
    "applied_strategy_weights": "applied_strategy_weights",
}

_ORDER: tuple[str, ...] = ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")


def _repo_root() -> Path:
    """返回仓库根（``F:\\PL5``）。本文件位于 ``src/core/fusion/`` 下，上溯 4 级。"""
    return Path(__file__).resolve().parent.parent.parent.parent


class MutationAnchorError(RuntimeError):
    """mutation 日志锚点在宿主文件内无法唯一定位（0 命中或多命中）。"""


_resolved_lines_cache: dict[str, str] | None = None
_resolved_lines_lock = Lock()


def reset_mutation_source_lines_cache() -> None:
    """清空解析缓存（测试用；长驻进程在源码热更新后也可主动调）。"""
    global _resolved_lines_cache
    with _resolved_lines_lock:
        _resolved_lines_cache = None


def resolve_mutation_source_lines(*, strict: bool = False) -> dict[str, str]:
    """按 :data:`MUTATION_APPLIED_LOG` 的日志原文，解析出每条采集点的 ``path:line``。

    2026-11-14 起本函数**取代**原先硬编码的 ``MUTATION_SOURCE_LINES`` 字面量：
    行号是**派生值**，日志原文才是真源。改 :data:`MUTATION_SOURCE_FILE` 的任意
    行数（含顶部 import / 注释块）都不再需要任何同步动作 —— 此前那份表漂移过
    四次（2405→2504→2505→2518），每次都要靠测试抓红后手工重校准。

    定位规则：在宿主文件内找**唯一**含该 needle 的行。
      * 恰好 1 行 ⇒ 入表，值为 ``"src/core/models/enhanced_predictor.py:<行号>"``；
      * 0 行或多行 ⇒ 该条**不入表**（台账 ``from_line`` 落 ``None``），记一次 WARN；
        ``strict=True`` 时改为抛 :class:`MutationAnchorError`（供测试使用）。

    ⛔ 默认不抛异常是刻意的：本函数在生产预测主链上（:meth:`note_weight_mutation`），
    解析失败**不得阻断预测** —— 与「台账写盘失败绝不阻断预测」同一条纪律。
    失败可见性由 WARN + 台账 ``from_line=None`` 保证：**缺锚点比错锚点安全**，
    因为 ``None`` 一眼可见，而漂移后的行号会被当成有效证据继续使用。

    模块级不读文件（保持「导入零副作用」），首次调用才 IO，结果进程内缓存。

    Returns:
        ``{source: "path:line"}``，仅含成功定位的条目；可能为空 dict。
    """
    global _resolved_lines_cache
    if _resolved_lines_cache is not None:
        return dict(_resolved_lines_cache)

    with _resolved_lines_lock:
        if _resolved_lines_cache is not None:  # 双检：并发首调只解析一次
            return dict(_resolved_lines_cache)

        resolved: dict[str, str] = {}
        failures: list[str] = []
        try:
            target = _repo_root() / MUTATION_SOURCE_FILE
            lines = target.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            lines = []
            failures.append(f"无法读取 {MUTATION_SOURCE_FILE}: {exc!r}（定位=不可判定）")

        if lines:
            for source, needle in MUTATION_APPLIED_LOG.items():
                hits = [i + 1 for i, text in enumerate(lines) if needle in text]
                if len(hits) == 1:
                    resolved[source] = f"{MUTATION_SOURCE_FILE}:{hits[0]}"
                elif not hits:
                    failures.append(f"[{source}] 0 命中（文案已改写？）needle={needle!r}")
                else:
                    failures.append(
                        f"[{source}] 多命中 {hits}（锚点失去区分度）needle={needle!r}")
        elif not failures:
            # 文件可读但 0 行：不能静默返回空表（否则「全 None」看起来像正常降级）
            failures.append(f"{MUTATION_SOURCE_FILE} 为空文件（0 行）")

        if failures and strict:
            raise MutationAnchorError(
                "mutation 采集点无法唯一定位：\n  " + "\n  ".join(failures))

        if failures:
            logger.warning(
                "%s mutation 采集点定位失败 %d/%d 条（from_line 落 None，不影响预测）:\n  %s",
                LOG_PREFIX, len(failures), len(MUTATION_APPLIED_LOG), "\n  ".join(failures))

        _resolved_lines_cache = resolved
        return dict(resolved)


def _vec(weights: Any) -> list[float] | None:
    """把 dict / 序列 / ndarray 归一成 ORDER 顺序的 float 列表；失败返回 ``None``。"""
    if weights is None:
        return None
    try:
        if isinstance(weights, dict):
            return [float(weights.get(k, 0.0)) for k in _ORDER]
        arr = list(weights)
        if len(arr) != len(_ORDER):
            return None
        return [float(x) for x in arr]
    except Exception:
        return None


def _delta_linf(before: Any, after: Any) -> float | None:
    """计算 ``|Δ|_inf``（L∞ 范数）；任一侧不可用则返回 ``None``。"""
    b, a = _vec(before), _vec(after)
    if b is None or a is None:
        return None
    return round(max(abs(x - y) for x, y in zip(a, b)), 6)


class ArbitrationLedger:
    """融合权重仲裁台账（追加写 + fsync）。

    进程内单例由 :func:`get_ledger` 按 ``cycle`` 维护，保证：
      * ``weight_mutations`` 在整个周期内累积（不被 5 个位置的写盘抽干）；
      * ``DISCARDED`` 留痕按 source 去重 ⇒ 与"应用"日志 1:1 可对账（判据 P-1）。
    """

    def __init__(
        self,
        cycle: str = "",
        enabled: bool = True,
        ledger_dir: str = "logs",
        filename_template: str = "fusion_weight_arbitration_{cycle}.jsonl",
        fsync: bool = True,
        repo_root: Path | None = None,
        max_bytes: int = 32 * 1024 * 1024,
        retain: int = 3,
        flush_every: int = 100,
    ) -> None:
        self.cycle: str = cycle or now_utc8().date().isoformat()
        self.enabled: bool = bool(enabled)
        self.ledger_dir: str = ledger_dir or "logs"
        self.filename_template: str = filename_template or "fusion_weight_arbitration_{cycle}.jsonl"
        self.fsync: bool = bool(fsync)
        self._repo_root: Path = Path(repo_root) if repo_root is not None else _repo_root()

        self._mutations: list[dict[str, Any]] = []
        self._discarded_logged: set[str] = set()
        self._lock: Lock = Lock()

        # 【P0-2】批量写入 + 轮转：原实现每条记录 open/write/flush/fsync/close，
        # 单日 130–157 MB 产出对应十万级 fsync；改为缓冲满 N 条或显式 flush 时落盘，
        # 并按文件大小滚动保留 retain 份，避免 logs/ 无限膨胀。
        self._buf: list[str] = []
        self._max_bytes: int = int(max_bytes)
        self._retain: int = max(1, int(retain))
        self._flush_every: int = max(1, int(flush_every))

    # ---------------------------------------------------------------- 路径

    @property
    def path(self) -> Path:
        """台账文件绝对路径。"""
        name = self.filename_template.format(cycle=self.cycle)
        return self._repo_root / self.ledger_dir / name

    # ---------------------------------------------------------------- mutation 采集

    def note_weight_mutation(self, source: str, before: Any = None, after: Any = None) -> None:
        """在 ``enhanced_predictor.py`` 的四个「已应用」日志行**前一行**各调用 1 次。

        这组是**调用行**（比对应的 ``logger.info`` 日志行早 1 行，两类勿混）。
        台账 ``from_line`` 落盘的是**日志行**，由
        :func:`resolve_mutation_source_lines` 按日志原文现场解析（2026-11-14 起
        不再硬编码，故改被采集文件的任意行数都不需要同步本文件）。

        **只记录 ``(source, delta_linf)``，不参与任何数值计算**（§2.2 M3 · 零数值风险）。

        Args:
            source: ``regret`` / ``regime`` / ``applied_strategy_weights`` /
                ``experience_replay`` 之一。
            before: 改写前的权重（dict / 序列 / ndarray）。
            after: 改写后的权重。
        """
        if not self.enabled:
            return
        try:
            entry = {
                "source": str(source),
                "delta_linf": _delta_linf(before, after),
                "from_line": resolve_mutation_source_lines().get(str(source)),
                "applied_log": MUTATION_APPLIED_LOG.get(str(source), ""),
                "at": now_utc8().isoformat(),
            }
            with self._lock:
                self._mutations.append(entry)
        except Exception as exc:  # 采集失败绝不阻断预测（R3）
            logger.warning("%s note_weight_mutation 失败(非阻断): %r", LOG_PREFIX, exc)

    def snapshot_mutations(self) -> list[dict[str, Any]]:
        """返回 ``weight_mutations`` 快照（**非破坏性**，供 5 个位置各自写台账）。"""
        with self._lock:
            return [dict(m) for m in self._mutations]

    def drain_mutations(self) -> list[dict[str, Any]]:
        """取出并清空 ``weight_mutations`` 缓冲区（周期收口用）。"""
        with self._lock:
            out = [dict(m) for m in self._mutations]
            self._mutations.clear()
            return out

    # ---------------------------------------------------------------- DISCARDED 留痕

    def should_log_discarded(self, source: str) -> bool:
        """去重判定：同一 ``source`` 每周期只打 1 条 DISCARDED（与"应用"日志 1:1）。

        Returns:
            ``True`` 表示本次应打（并已占位）。
        """
        with self._lock:
            if source in self._discarded_logged:
                return False
            self._discarded_logged.add(source)
            return True

    # ---------------------------------------------------------------- 落盘

    def append(self, record: dict) -> None:
        """缓冲一行；达到 ``flush_every`` 条或显式 :meth:`flush` 时批量落盘。

        写入失败 ⇒ ``logger.warning`` + 回填 ``record["ledger_error"]``，**绝不阻断预测**。

        Args:
            record: 由 ``ArbitrationDecision.to_ledger_record()`` 产出的字典。
        """
        if not self.enabled:
            record["ledger_error"] = "LEDGER_DISABLED"
            return
        try:
            record = dict(record)
            record.setdefault("schema", LEDGER_SCHEMA)
            record.setdefault("ts", now_utc8().isoformat())
            record.setdefault("cycle", self.cycle)
            record.setdefault("ledger_error", None)
            line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
        except Exception as e:
            try:
                record["ledger_error"] = repr(e)
            except Exception as _e2:
                logger.debug("[silent-except] %s 台账错误字段回填失败(忽略): %r", LOG_PREFIX, _e2)
            logger.warning("%s 台账序列化失败(非阻断): %r", LOG_PREFIX, e)
            return

        with self._lock:
            self._buf.append(line)
            need_flush = len(self._buf) >= self._flush_every
        if need_flush:
            self.flush()

    def flush(self) -> None:
        """把缓冲区一次性追加落盘（一次 open + 一次 fsync）。"""
        with self._lock:
            if not self._buf:
                return
            lines, self._buf = self._buf, []

        try:
            path = self.path
            path.parent.mkdir(parents=True, exist_ok=True)
            self._rotate_if_needed(path)
            with path.open("a", encoding="utf-8") as fh:
                fh.write("".join(lines))
                if self.fsync:
                    try:
                        fh.flush()
                        os.fsync(fh.fileno())
                    except Exception as fe:
                        logger.warning("%s 台账 fsync 失败(非阻断): %r", LOG_PREFIX, fe)
        except Exception as e:
            logger.warning("%s 台账批量写入失败(非阻断): %r", LOG_PREFIX, e)
            # 该批已从 _buf 取出却未落盘 ⇒ 必须回填，否则永久丢失（append
            # docstring 的失败保障）。放回头部以保持顺序：期间若有新 append，
            # 新行仍排在失败批之后；下次 flush 会连同新行一起重试。
            with self._lock:
                self._buf[0:0] = lines

    def _rotate_if_needed(self, path: Path) -> None:
        """文件超过 ``max_bytes`` 时滚动，始终保留 ``retain`` 份（含当前文件）。"""
        if not path.exists() or path.stat().st_size < self._max_bytes:
            return

        oldest = Path(f"{path}.{self._retain - 1}")
        if oldest.exists():
            oldest.unlink()
        for i in range(self._retain - 2, 0, -1):
            src = Path(f"{path}.{i}")
            dst = Path(f"{path}.{i + 1}")
            if src.exists():
                src.rename(dst)
        path.rename(Path(f"{path}.1"))
        logger.info("%s 台账轮转: %s -> %s.1", LOG_PREFIX, path.name, path.name)


# ------------------------------------------------------------------ 进程内单例

_LEDGERS: dict[str, ArbitrationLedger] = {}
_REGISTRY_LOCK: Lock = Lock()


def get_ledger(cycle: str = "", enabled: bool = True, ledger_dir: str = "logs",
               filename_template: str = "fusion_weight_arbitration_{cycle}.jsonl",
               fsync: bool = True) -> ArbitrationLedger:
    """按 ``cycle`` 取进程内台账单例。

    单例是 A2 的必要前提：``weight_mutations`` 在 ``_apply_dynamic_weights_if_enabled``
    中采集（每周期一次），而写台账在每个位置各一次（5 次）—— 若每次新建台账实例，
    后 4 个位置将看不到 mutation，A2 勾稽退化为假阳性。
    """
    key = cycle or now_utc8().date().isoformat()
    with _REGISTRY_LOCK:
        led = _LEDGERS.get(key)
        if led is None:
            led = ArbitrationLedger(
                cycle=key,
                enabled=enabled,
                ledger_dir=ledger_dir,
                filename_template=filename_template,
                fsync=fsync,
            )
            _LEDGERS[key] = led
        return led


def reset_ledgers() -> None:
    """清空进程内台账单例（**仅供离线自验脚本使用**）；清空前先刷盘。"""
    flush_all_ledgers()
    with _REGISTRY_LOCK:
        _LEDGERS.clear()


def flush_all_ledgers() -> None:
    """把所有台账缓冲区刷盘（周期末 / 进程退出前调用）。"""
    with _REGISTRY_LOCK:
        ledgers = list(_LEDGERS.values())
    for led in ledgers:
        try:
            led.flush()
        except Exception as exc:
            logger.warning("%s flush_all_ledgers 单例失败(非阻断): %r", LOG_PREFIX, exc)


atexit.register(flush_all_ledgers)
