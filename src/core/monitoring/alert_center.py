"""统一告警中心（AlertCenter）。

背景（审计 H8）：
  - `monitor/alert_system.py` 因缺失符号不可导入；
  - `src/core/monitoring/alerting.py` 只被零扇入的 health_check 引用；
  - 生产实际告警只剩 auto_scheduler.send_alert 的邮件，没有去重/确认/恢复闭环。

本模块只做一件事：把“产生 → 去重 → 确认 → 恢复”做成一个可审计状态机，
落盘 `models/alert_state.json`（原子写）。通知仍由调用方决定（邮件/日志）。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger

logger = get_logger(__name__)

ROOT = Path(__file__).resolve().parents[3]
STATE_PATH = ROOT / "models" / "alert_state.json"
LOCK_PATH = ROOT / "models" / "alert_state.lock"
_TZ = timezone(timedelta(hours=8))
_MAX_HISTORY = 2000

# 【O-112 2026-10-27】告警来源指纹采集 —— 事故驱动。
# 2026-10-27T08:07:25 出现一条 `severity=critical / source=pl5_guard / dedup_key=restart_cap`
# 的告警，但三条独立证据都否定了它来自守护进程的正常 tick：
#   ① `restart cap (6) reached today; pipeline not restarted`（pl5_guard.py:439 的告警文案）
#      在 logs/ 全目录零命中 —— 而 raise_alert 之前一行必然先 log.error 同一句式；
#   ② logs/restart_cap.json 当日从未被写（mtime 仍是 2026-10-26T23:09:47，
#      restart_day=2026-10-26/count=1）⇒ 10-27 的 read_restart_cap() 只会返回 (0,'2026-10-27')；
#   ③ pl5_guard.log 在 08:07:53/54 走的是 `today's cycle already succeeded -> skip restart`
#      ——该 return 位于配额检查之前，物理上不可能到达 raise 分支。
# 结论：台账可被旁路调用者写入，且事后无法追溯「谁写的」。
# 对策：新建条目时记录 pid / 进程名 / 调用点，使同类污染可在下一次立即归因。


def _capture_provenance() -> dict[str, Any]:
    """采集写入方指纹；任何字段取不到都不影响告警本身。"""
    try:
        frame = sys._getframe(2)  # 0=_capture_provenance 1=raise_alert 2=调用方
        caller = f"{Path(frame.f_code.co_filename).name}:{frame.f_lineno}"
    except Exception:  # 边界统一捕获异常（取不到指纹不得阻断告警）
        caller = "unknown"
    try:
        argv0 = Path(sys.argv[0]).name if sys.argv and sys.argv[0] else "unknown"
    except Exception:
        argv0 = "unknown"
    return {"pid": os.getpid(), "argv0": argv0, "caller": caller}


@dataclass
class Alert:
    alert_id: str
    severity: str
    source: str
    message: str
    dedup_key: str
    status: str
    owner: str
    first_seen: str
    last_seen: str
    count: int
    acknowledged_at: str | None = None
    resolved_at: str | None = None
    resolve_reason: str | None = None
    provenance: dict[str, Any] | None = None


class AlertCenter:
    def __init__(self, path: Path | str | None = None):
        # 【O-112】默认参数改为 None 再在调用期解析 STATE_PATH。
        # 原写法 `path: Path | str = STATE_PATH` 把路径**绑定在函数定义期**，
        # 于是任何「patch alert_center.STATE_PATH 再重建实例」的隔离手段全部失效
        # （含 tests/conftest.py 的哨兵反射隔离）——这是测试能写到生产台账的机制根因。
        self.path = Path(path) if path is not None else Path(STATE_PATH)
        self._state = self._load()
        # 首个进程启动时即落一个空状态，保证 registry 巡检/读者不会看到“缺失”。
        if not self.path.exists():
            self._save()

    def _load(self) -> dict[str, Any]:
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    raw.setdefault("alerts", {})
                    raw.setdefault("history", [])
                    return raw
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[alert_center] 状态读取失败(重建): {exc!r}")
        return {
            "schema": "pl5.alert_state/1.0",
            "updated_at": None,
            "alerts": {},
            "history": [],
        }

    @contextmanager
    def _lock(self, timeout_s: float = 5.0) -> Iterator[None]:
        """跨进程轻量文件锁：alert 由 scheduler / guard / sentinel 多方写入。"""
        deadline = time.time() + timeout_s
        fd = None
        while time.time() < deadline:
            try:
                fd = os.open(str(LOCK_PATH), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except FileExistsError:
                time.sleep(0.05)
        try:
            yield
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                try:
                    LOCK_PATH.unlink()
                except OSError:
                    pass

    def _save(self) -> None:
        self._state["updated_at"] = datetime.now(_TZ).isoformat()
        # 【O-8b 2026-10-28】每次落盘都记录「谁写的」（pid / 进程名 / 调用点）。
        # 动因：`models/alert_state.json` 同时是**生产守护进程的合法写入目标**
        # （cycle_sentinel 每 5 分钟 tick 一次会 raise/resolve system_health 告警）
        # 和**测试绝不能碰的生产台账**。O-8 哨兵只看 (size, mtime_ns)，无法区分
        # 「测试越界写」与「活进程并发写」⇒ 任何超过 5 分钟的 pytest 会话
        # （如 22:45 审计门跑全量 19 分钟）都会被判硬失败 ⇒ 假 GATE_BLOCK（≈23h）。
        # 有了这个字段，哨兵可以按**写入方 pid** 判定（pid == 本进程 ⇒ 必究）。
        # 键名前缀 `_` 表示元数据，与 alerts/history 同级但语义独立。
        try:
            self._state["_last_writer"] = _capture_provenance()
        except Exception:  # 元数据失败绝不阻断落盘本身
            self._state["_last_writer"] = {"pid": os.getpid(), "argv0": "unknown", "caller": "unknown"}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, self._state, indent=2)

    @staticmethod
    def _fingerprint(source: str, dedup_key: str, message: str) -> str:
        raw = f"{source}|{dedup_key}|{message}".encode("utf-8", errors="ignore")
        return hashlib.sha1(raw, usedforsecurity=False).hexdigest()[:16]

    def raise_alert(
        self,
        severity: str,
        source: str,
        message: str,
        dedup_key: str = "",
        owner: str = "",
    ) -> Alert:
        """产生/更新告警；同一指纹在 open/acked 状态时只累加 count，不重复建条目。"""
        now = datetime.now(_TZ).isoformat()
        alert_id = self._fingerprint(source, dedup_key, message)
        with self._lock():
            self._state = self._load()
            alerts = self._state["alerts"]
            item = alerts.get(alert_id)
            if item and item.get("status") in {"open", "acked"}:
                item["last_seen"] = now
                item["count"] = int(item.get("count", 1)) + 1
                item["severity"] = severity
                item["owner"] = owner or item.get("owner", "")
                alert = Alert(**item)
            else:
                item = {
                    "alert_id": alert_id,
                    "severity": severity,
                    "source": source,
                    "message": message,
                    "dedup_key": dedup_key,
                    "status": "open",
                    "owner": owner,
                    "first_seen": now,
                    "last_seen": now,
                    "count": 1,
                    "acknowledged_at": None,
                    "resolved_at": None,
                    "resolve_reason": None,
                    "provenance": _capture_provenance(),
                }
                alerts[alert_id] = item
                self._state["history"].append({"event": "raised", **item})
                alert = Alert(**item)
            self._state["history"] = self._state["history"][-_MAX_HISTORY:]
            self._save()
        return alert

    def ack(self, alert_id: str, owner: str = "") -> bool:
        with self._lock():
            self._state = self._load()
            item = self._state["alerts"].get(alert_id)
            if not item:
                return False
            item["status"] = "acked"
            item["owner"] = owner or item.get("owner", "")
            item["acknowledged_at"] = datetime.now(_TZ).isoformat()
            self._state["history"].append({"event": "acked", **item})
            self._state["history"] = self._state["history"][-_MAX_HISTORY:]
            self._save()
            return True

    def resolve(
        self,
        source: str,
        dedup_key: str | None = None,
        reason: str = "",
    ) -> int:
        """恢复：把匹配 source(+dedup_key) 的 open/acked 告警置为 resolved。"""
        now = datetime.now(_TZ).isoformat()
        resolved = 0
        with self._lock():
            self._state = self._load()
            for item in self._state["alerts"].values():
                if item.get("source") != source:
                    continue
                if dedup_key is not None and item.get("dedup_key") != dedup_key:
                    continue
                if item.get("status") not in {"open", "acked"}:
                    continue
                item["status"] = "resolved"
                item["resolved_at"] = now
                item["resolve_reason"] = reason
                self._state["history"].append({"event": "resolved", **item})
                resolved += 1
            self._state["history"] = self._state["history"][-_MAX_HISTORY:]
            if resolved:
                self._save()
        return resolved

    def expire_stale(self, max_age_days: float = 3.0) -> int:
        """把「长期未被重新触发」的 open/acked 告警置为 expired。

        【O-112 2026-10-27】判据刻意只依赖告警自身的再触发语义：任何**仍然存在**的
        条件会在下一次巡检再次 raise_alert ⇒ count++ 且 last_seen 前移。
        因此 `last_seen` 超过 max_age_days 仍未前移 ⇒ 该条件已消失或写入方已不存在，
        条目属于「僵尸」，不会自动消失（历史实测 3 条 system_health 告警累计
        193/283/118 次、跨 2 天仍 open），只能靠本方法主动退场。
        默认 3 天：足以覆盖「周末停跑 + 假期」造成的正常静默，不会误杀周级条件。
        退场事件写入 history，可审计、可追溯，不是静默删除。
        """
        now_dt = datetime.now(_TZ)
        cutoff = (now_dt - timedelta(days=float(max_age_days))).isoformat()
        expired = 0
        with self._lock():
            self._state = self._load()
            for item in self._state["alerts"].values():
                if item.get("status") not in {"open", "acked"}:
                    continue
                if str(item.get("last_seen") or "") > cutoff:
                    continue
                item["status"] = "expired"
                item["resolved_at"] = now_dt.isoformat()
                item["resolve_reason"] = (
                    f"expired: 超过 {max_age_days:g} 天未被重新触发"
                    f"(last_seen={item.get('last_seen')})"
                )
                self._state["history"].append({"event": "expired", **item})
                expired += 1
            self._state["history"] = self._state["history"][-_MAX_HISTORY:]
            if expired:
                self._save()
        if expired:
            logger.warning(
                "[alert_center] 退场 %d 条僵尸告警（>%g 天未再触发）: %s",
                expired,
                max_age_days,
                [
                    f"{i.get('source')}/{i.get('dedup_key')}"
                    for i in self._state["alerts"].values()
                    if i.get("status") == "expired"
                ][-expired:],
            )
        return expired

    def active(self, severity: str | None = None) -> list[dict[str, Any]]:
        self._state = self._load()
        rows = [
            item
            for item in self._state["alerts"].values()
            if item.get("status") in {"open", "acked"}
        ]
        if severity:
            rows = [r for r in rows if r.get("severity") == severity]
        return sorted(rows, key=lambda r: str(r.get("last_seen") or ""), reverse=True)

    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        self._state = self._load()
        return list(self._state["history"])[-limit:]

    def summary(self) -> dict[str, Any]:
        active = self.active()
        by_sev: dict[str, int] = {}
        for item in active:
            by_sev[item["severity"]] = by_sev.get(item["severity"], 0) + 1
        return {
            "active": len(active),
            "by_severity": by_sev,
            "open": sum(1 for a in active if a.get("status") == "open"),
            "acked": sum(1 for a in active if a.get("status") == "acked"),
        }


_global: AlertCenter | None = None


def get_alert_center() -> AlertCenter:
    """模块级单例；若 STATE_PATH 被重定向（测试隔离/演练），自动重建指向新路径。"""
    global _global
    if _global is None or Path(_global.path) != Path(STATE_PATH):
        _global = AlertCenter()
    return _global


def raise_alert(severity: str, source: str, message: str, dedup_key: str = "", owner: str = "") -> dict[str, Any]:
    try:
        return get_alert_center().raise_alert(severity, source, message, dedup_key, owner).__dict__
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[alert_center] raise 失败(非阻断): {exc!r}")
        return {}


def resolve_alert(source: str, dedup_key: str | None = None, reason: str = "") -> int:
    try:
        return get_alert_center().resolve(source, dedup_key, reason)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[alert_center] resolve 失败(非阻断): {exc!r}")
        return 0


def expire_stale_alerts(max_age_days: float = 3.0) -> int:
    """僵尸告警退场（见 AlertCenter.expire_stale）。失败即跳过，绝不阻断调用方。"""
    try:
        return get_alert_center().expire_stale(max_age_days)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[alert_center] expire 失败(非阻断): {exc!r}")
        return 0
