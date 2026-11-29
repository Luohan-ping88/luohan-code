"""OC 结构化状态登记（看得清）。

读取现有子系统 state JSON（只读），聚合为统一快照
models/observability_center_state.json。对缺失/损坏文件优雅跳过，
绝不写回任何既有 state 文件。纯 stdlib。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

STATE_SCHEMA_VERSION = "oc.state/1.0"
_TZ = timezone(timedelta(hours=8))


def _iso_now() -> str:
    return datetime.now(_TZ).isoformat()


def _shallow_summary(obj: Any, max_keys: int = 40, max_len: int = 200) -> dict:
    """安全浅层抽取：仅第一层键 + 少量标量；大数组只报长度，避免载入巨量数据。"""
    if not isinstance(obj, dict):
        return {"_type": type(obj).__name__}
    out: dict[str, Any] = {}
    for i, (k, v) in enumerate(obj.items()):
        if i >= max_keys:
            out["_truncated"] = True
            break
        if isinstance(v, (dict, list)):
            out[k] = f"<{type(v).__name__} len={len(v)}>"
        else:
            s = str(v)
            out[k] = s if len(s) <= max_len else s[:max_len] + "..."
    return out


class OcStateBuilder:
    """累积各采集器的发现，最终 build()/write() 出统一状态快照。"""

    def __init__(self, repo_root: Path):
        self.repo_root = Path(repo_root)
        self.subsystem_states: dict[str, dict] = {}
        self.observations: dict = {"present": False}
        self.shadow: dict = {}
        self.changepoint: dict = {"present": False}
        self.signal_gate: dict = {"present": False}
        self.detection: dict = {"present": False}
        self.learning_artifacts: dict = {"present": False}
        self.gates: dict = {}
        self.rechecks: dict = {}
        self.sources_missing: list[str] = []

    def add_subsystem_state(
        self, name: str, path: Path, present: bool,
        summary: Optional[dict] = None, error: Optional[str] = None,
    ) -> None:
        self.subsystem_states[name] = {
            "path": str(path),
            "present": present,
            "summary": summary if summary is not None else {},
            "error": error,
        }
        if not present:
            self.sources_missing.append(str(path))

    def set_observations(self, info: dict) -> None:
        self.observations = info
        if not info.get("present"):
            self.sources_missing.append(info.get("path", "observations"))

    def set_shadow(self, info: dict) -> None:
        self.shadow = info
        if not info.get("present"):
            self.sources_missing.append(info.get("path", "shadow"))

    def set_changepoint(self, info: dict) -> None:
        self.changepoint = info
        if not info.get("present"):
            self.sources_missing.append(info.get("path", "changepoint"))

    def set_signal_gate(self, info: dict) -> None:
        self.signal_gate = info
        if not info.get("present"):
            self.sources_missing.append(info.get("path", "signal_gate"))

    def set_detection(self, info: dict) -> None:
        """检测架构 v1 报告/状态机（只读；为 logs/detection_report.json 补消费侧）。"""
        self.detection = info
        if not info.get("present"):
            self.sources_missing.append(info.get("path", "detection_report"))

    def set_learning_artifacts(self, info: dict) -> None:
        """A 类学习产物观测（审计追溯 + 过程稳定性）。**只登记事实，不做质量判定。**"""
        self.learning_artifacts = info
        if not info.get("present"):
            self.sources_missing.append(info.get("path", "learning_artifacts"))

    def set_gate(self, name: str, info: dict) -> None:
        self.gates[name] = info

    def set_recheck(self, name: str, exit_code: Optional[int], note: str = "") -> None:
        self.rechecks[name] = {"exit": exit_code, "note": note}

    def build(self) -> dict:
        return {
            "schema_version": STATE_SCHEMA_VERSION,
            "built_at": _iso_now(),
            "repo_root": str(self.repo_root),
            "subsystem_states": self.subsystem_states,
            "observations": self.observations,
            "shadow": self.shadow,
            "changepoint": self.changepoint,
            "signal_gate": self.signal_gate,
            "detection": self.detection,
            "learning_artifacts": self.learning_artifacts,
            "gates": self.gates,
            "rechecks": self.rechecks,
            "sources_missing": sorted(set(self.sources_missing)),
            "sources_missing_count": len(set(self.sources_missing)),
        }

    def write(self, models_dir: Path) -> Path:
        out = Path(models_dir) / "observability_center_state.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        payload = self.build()
        try:
            from src.core.utils.atomic_io import atomic_write_json

            # 统一原子写（tmp+fsync+os.replace，自带 WinError 32 退避）：状态被巡检/晨报
            # 读取，直写留下的半截 JSON 会被判成"源缺失/解析失败"并触发误告警
            # —— 同 signal_gate_state 的既有教训。
            atomic_write_json(out, payload, indent=2)
        except ImportError:  # pragma: no cover —— 独立脚本路径下退化为直写（保功能）
            out.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )
        return out
