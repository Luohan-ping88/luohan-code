"""生成可 ``git apply -p1`` 的补丁（新增文件 → unified diff）。

用法：``python make_patch.py``（默认把 prototype/ 下的 gate_v2 包与测试打进
``patches/0001-feat-gate-v2-tiered-acceptance.patch``）。
"""

from __future__ import annotations

import difflib
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # /workspace/pl5-gate-redesign-20261225
PROTO = ROOT / "prototype"
OUT = ROOT / "patches" / "0001-feat-gate-v2-tiered-acceptance.patch"

FILES = sorted(
    [p for p in (PROTO / "src" / "core" / "evaluation" / "gate_v2").rglob("*.py")]
    + [p for p in (PROTO / "tests" / "unit").glob("test_gate_v2_*.py")]
)


def rel(path: Path) -> str:
    return path.relative_to(PROTO).as_posix()


def main() -> None:
    chunks: list[str] = []
    for path in FILES:
        target = rel(path)
        text = path.read_text(encoding="utf-8")
        diff = list(
            difflib.unified_diff(
                [],
                text.splitlines(keepends=True),
                fromfile="/dev/null",
                tofile=f"b/{target}",
                n=3,
            )
        )
        header = (
            f"diff --git a/{target} b/{target}\n"
            f"new file mode 100644\n"
            f"index 0000000..{hashlib.sha1(text.encode()).hexdigest()[:7]}\n"
        )
        chunks.append(header + "".join(diff))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(chunks), encoding="utf-8")
    print(f"wrote {OUT} ({len(FILES)} files, {OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
