"""配置结构校验（单一 schema 的唯一实现，CI 门与脚本共用）。

## 为什么需要它

`config/` 下有 23 个 JSON，此前**没有任何结构约束**：代码里的默认值与文件双写，
键删了/改成字符串/布尔写成 1 都只有到运行期才炸（上一轮 P0-2「特征配置双源漂移」
就是这个模式）。本模块把「结构」变成可执行的断言：

* **缺键 = 失败**：Git 跟踪的模板被删键，等于运行期静默回落默认值 —— 必须显式评审；
* **类型变更 = 失败**：``"enabled": true`` → ``"enabled": "true"`` 之类；
* **新增键 = 提示**（不失败）：允许迭代，但会打印出来，配合 ``--snapshot`` 显式入库；
* **取值范围/枚举**：只对显式登记的键生效，避免拍脑袋加约束。

## schema 形态（JSON 友好、无第三方依赖）

```json
{
  "kind": "object",                 // object|array|str|int|float|bool|null|number
  "required": ["k1", "k2"],         // 必须存在的键
  "types": {"k1": "str"},           // 已知键的类型
  "enum": {"k1": [..]},             // 允许取值
  "range": {"k1": [0, 100]},        // 数值闭区间
  "children": {"section": {...}}    // 嵌套子结构（递归同形态）
}
```

基线由 :func:`derive_schema` 从现有文件推导（``--snapshot``），之后 ``--check``
就是在跑「结构棘轮」：只许不改坏，改了要在评审里显式更新基线。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

__all__ = ["derive_schema", "type_name", "validate"]

_TYPE_CHECKS = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "str": lambda v: isinstance(v, str),
    "bool": lambda v: isinstance(v, bool),
    "int": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "float": lambda v: isinstance(v, float),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "null": lambda v: v is None,
}


def type_name(value: Any) -> str:
    """把 Python 值映射成 schema 里用的类型名（bool 先于 int 判断）。"""
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "str"
    if value is None:
        return "null"
    return "unknown"


def derive_schema(payload: Any, depth: int = 0, max_depth: int = 3) -> dict:
    """从现有 JSON 值推导 schema（``--snapshot`` 用；深 ``max_depth`` 层后停止下钻）。"""
    kind = type_name(payload)
    schema: dict[str, Any] = {"kind": kind}
    if kind == "object":
        schema["required"] = sorted(payload.keys())
        schema["types"] = {str(k): type_name(v) for k, v in payload.items()}
        if depth < max_depth:
            children = {}
            for k, v in payload.items():
                if type_name(v) in ("object", "array"):
                    children[str(k)] = derive_schema(v, depth + 1, max_depth)
            if children:
                schema["children"] = children
    elif kind == "array":
        # 数组元素结构常异构（如 buckets 里 predicate 的 threshold 有 int/str/缺失），
        # 用它做「首元素模板」会产生大量假阳性；这里只约束「是数组」，不下钻元素结构。
        schema["required"] = []
        schema["types"] = {}
    return schema


def _check_value(path: str, value: Any, schema: dict, errors: list[str], notes: list[str]) -> None:
    kind = schema.get("kind", "any")
    if kind != "any" and type_name(value) != kind:
        # number 兼容 int（JSON 里 1 与 1.0 无差别，但 bool 不算）
        if not (kind == "number" and type_name(value) in ("int", "float")):
            errors.append(f"{path}: 类型 {type_name(value)} ≠ schema {kind}")
            return

    if kind == "object":
        required = set(schema.get("required") or [])
        types = schema.get("types") or {}
        for key in sorted(required - set(value.keys())):
            errors.append(f"{path}.{key}: 缺少必需键（删键等于运行期静默回落默认值）")
        for key, want in types.items():
            if key in value:
                got = type_name(value[key])
                if got != want and not (want == "number" and got in ("int", "float")):
                    errors.append(f"{path}.{key}: 类型 {got} ≠ 基线 {want}")
        for key in sorted(set(value.keys()) - required):
            notes.append(f"{path}.{key}: 新增键（非失败，可用 --snapshot 入库）")
        for key, sub in (schema.get("children") or {}).items():
            if key in value:
                _check_value(f"{path}.{key}", value[key], sub, errors, notes)
    elif kind == "array":
        sub = (schema.get("children") or {}).get("[]")
        if sub:
            for i, item in enumerate(value):
                _check_value(f"{path}[{i}]", item, sub, errors, notes)

    for key, allowed in (schema.get("enum") or {}).items():
        if isinstance(value, dict) and key in value and value[key] not in allowed:
            errors.append(f"{path}.{key}: {value[key]!r} 不在允许集合 {allowed}")
    for key, bounds in (schema.get("range") or {}).items():
        if isinstance(value, dict) and key in value:
            v = value[key]
            if type_name(v) not in ("int", "float"):
                errors.append(f"{path}.{key}: 区间约束要求数值，得到 {type_name(v)}")
                continue
            lo, hi = bounds
            if not (lo <= v <= hi):
                errors.append(f"{path}.{key}: {v} 超出区间 [{lo}, {hi}]")


def validate(payload: Any, schema: dict, name: str = "$") -> tuple[list[str], list[str]]:
    """校验并返回 ``(errors, notes)``；errors 非空即结构不合规。"""
    errors: list[str] = []
    notes: list[str] = []
    _check_value(name, payload, schema, errors, notes)
    return errors, notes


def load_json(path: Path) -> Any:
    """读取 UTF-8 JSON（失败直接抛，交给调用方决定是否降级）。"""
    return json.loads(Path(path).read_text(encoding="utf-8"))
