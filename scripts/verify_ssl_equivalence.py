# -*- coding: utf-8 -*-
"""off 臂等价性凭证：AST 归一化比较 + 自检变异注入。

本设计对既有生产 .py **零改动**，因此「升级前」（``git show HEAD:<file>``）
与「升级后」（工作树文件）的关键训练链函数应判 ``IDENTICAL``。

参照 ``scripts/verify_o9_equivalence.py`` 范式：
  归一化 = ``ast.parse`` + ``ast.dump(include_attributes=False)``
  （忽略注释 / 空白 / 行号，保留常量、控制流与 docstring 文本）；
  任何 ``return`` / ``raise`` / 常量改动都会被检出。

⛔ 自检变异注入（强制）：人为把一个 ``return`` 改成不同的返回值、
再把一个 ``return`` 改成 ``raise``，验证器必须输出 DIFF；否则验证器恒真，
等价结论无意义。

产物：``.tmp/ssl_pretrain_20261106/equivalence_proof.json``（只落 .tmp/）。
"""
from __future__ import annotations

import argparse
import ast
import copy
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPORT_DIR = ".tmp/ssl_pretrain_20261106/"

# 升级前训练链关键函数（既有生产 .py，本次零改动）。
TARGETS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("src/app/auto_scheduler_v8.py", ("task_train",)),
    (
        "src/core/models/enhanced_predictor.py",
        ("fit", "predict", "predict_position"),
    ),
    ("src/core/data/collector.py", ("update_data",)),
)


def _git_baseline(relpath: str) -> str:
    """取「升级前」基线：git HEAD 中的文件原文（显式解码 UTF-8）。"""
    proc = subprocess.run(
        ["git", "show", f"HEAD:{relpath}"],
        cwd=str(ROOT),
        capture_output=True,
        timeout=60,
    )
    if proc.returncode != 0:
        message = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git show HEAD:{relpath} 失败：{message}")
    return proc.stdout.decode("utf-8", errors="strict")


def _function_nodes(
    source: str, names: tuple[str, ...]
) -> tuple[ast.Module, dict[str, ast.AST]]:
    """解析源码并按名字提取函数节点（含嵌套函数，如 predict_position）。"""
    tree = ast.parse(source)
    wanted = set(names)
    nodes: dict[str, ast.AST] = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in wanted
        ):
            nodes[node.name] = node
    return tree, nodes


def _compare_sources(
    before_src: str, after_src: str, names: tuple[str, ...]
) -> list[dict[str, Any]]:
    """逐函数比较归一化 AST dump，返回逐函数明细。"""
    _, before_nodes = _function_nodes(before_src, names)
    _, after_nodes = _function_nodes(after_src, names)
    rows: list[dict[str, Any]] = []
    for name in names:
        before = before_nodes.get(name)
        after = after_nodes.get(name)
        if before is None or after is None:
            rows.append(
                {
                    "name": name,
                    "identical": False,
                    "reason": "升级前或升级后缺少该函数节点",
                    "before_sha256": "",
                    "after_sha256": "",
                }
            )
            continue
        dump_before = ast.dump(before, include_attributes=False)
        dump_after = ast.dump(after, include_attributes=False)
        rows.append(
            {
                "name": name,
                "identical": bool(dump_before == dump_after),
                "reason": "ast.dump(include_attributes=False) 逐字节一致"
                if dump_before == dump_after
                else "归一化 AST 已改变",
                "before_sha256": hashlib.sha256(
                    dump_before.encode("utf-8")
                ).hexdigest()[:16],
                "after_sha256": hashlib.sha256(
                    dump_after.encode("utf-8")
                ).hexdigest()[:16],
            }
        )
    return rows


class _ReturnToRaise(ast.NodeTransformer):
    """自检用：把函数内第一个 ``return`` 替换为 ``raise RuntimeError(...)``。"""

    def __init__(self) -> None:
        self.done = False

    def visit_Return(self, node: ast.Return) -> ast.AST:  # noqa: N802
        if self.done:
            return node
        self.done = True
        return ast.Raise(
            exc=ast.Call(
                func=ast.Name(id="RuntimeError", ctx=ast.Load()),
                args=[ast.Constant(value="__SSL_SELFTEST_RAISE_MUTATION__")],
                keywords=[],
            )
        )


def _selftest(
    node_maps: dict[str, tuple[ast.Module, dict[str, ast.AST]]]
) -> dict[str, Any]:
    """自检变异注入：验证比较判据确实能检出 return / raise 变更。"""
    site = "none"
    baseline_dump = ""
    for relpath, (_, nodes) in node_maps.items():
        for name, node in nodes.items():
            if any(isinstance(child, ast.Return) for child in ast.walk(node)):
                site = f"{relpath}::{name}"
                baseline_dump = ast.dump(node, include_attributes=False)
                target = node
                break
        if baseline_dump:
            break
    if not baseline_dump:
        return {
            "pass": False,
            "site": site,
            "return_mutation_detected": False,
            "raise_mutation_detected": False,
            "reason": "未找到含 return 的函数节点，无法执行自检变异注入",
        }

    # 变异 1：改一个 return 的返回值。
    return_mutated = copy.deepcopy(target)
    for child in ast.walk(return_mutated):
        if isinstance(child, ast.Return):
            child.value = ast.Constant(
                value="__SSL_SELFTEST_RETURN_MUTATION__"
            )
            break
    return_detected = (
        ast.dump(return_mutated, include_attributes=False) != baseline_dump
    )

    # 变异 2：把一个 return 改成 raise。
    raise_mutated = copy.deepcopy(target)
    _ReturnToRaise().visit(raise_mutated)
    raise_detected = (
        ast.dump(raise_mutated, include_attributes=False) != baseline_dump
    )

    passed = bool(return_detected and raise_detected)
    return {
        "pass": passed,
        "site": site,
        "return_mutation_detected": bool(return_detected),
        "raise_mutation_detected": bool(raise_detected),
        "criterion": "ast.dump(include_attributes=False) 与正式比较完全相同的判据",
        "reason": (
            "两类变异均被判为 DIFF ⇒ 验证器非恒真"
            if passed
            else "自检变异未被检出 ⇒ 验证器恒真，等价结论作废"
        ),
    }


def build_equivalence_proof(report_dir: str | Path = DEFAULT_REPORT_DIR) -> dict:
    """生成 off 臂等价性凭证并写入 ``.tmp/``，返回凭证 dict。

    Raises:
        RuntimeError: 目录越出 ``.tmp/``、git 基线不可用、源码无法解码/解析。
    """
    out_dir = Path(report_dir)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    resolved = out_dir.resolve()
    tmp_root = (ROOT / ".tmp").resolve()
    if not resolved.is_relative_to(tmp_root):
        raise RuntimeError(
            f"等价性凭证目录越出 .tmp 白名单：{resolved}；⛔ 不写 logs/ models/ data/ config/"
        )
    out_dir.mkdir(parents=True, exist_ok=True)

    files_detail: list[dict[str, Any]] = []
    node_maps: dict[str, tuple[ast.Module, dict[str, ast.AST]]] = {}
    all_identical = True
    for relpath, names in TARGETS:
        before_src = _git_baseline(relpath)
        after_path = ROOT / relpath
        if not after_path.is_file():
            raise RuntimeError(f"升级后生产文件缺失：{after_path}")
        after_src = after_path.read_text(encoding="utf-8", errors="strict")
        _, after_nodes = _function_nodes(after_src, names)
        node_maps[relpath] = (ast.parse(after_src), after_nodes)
        rows = _compare_sources(before_src, after_src, names)
        identical = all(row["identical"] for row in rows)
        all_identical = all_identical and identical
        files_detail.append(
            {
                "file": relpath,
                "functions": rows,
                "identical": bool(identical),
                "before_source_sha256": hashlib.sha256(
                    before_src.encode("utf-8")
                ).hexdigest(),
                "after_source_sha256": hashlib.sha256(
                    after_src.encode("utf-8")
                ).hexdigest(),
            }
        )

    selftest = _selftest(node_maps)
    verdict = "IDENTICAL" if (all_identical and selftest["pass"]) else "DIFF"
    proof: dict[str, Any] = {
        "proof_version": "1.0.0",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "baseline": "git HEAD（升级前）",
        "candidate": "工作树（升级后）",
        "normalization": "ast.parse + ast.dump(include_attributes=False)",
        "production_files_unchanged": bool(all_identical),
        "files": files_detail,
        "selftest": selftest,
        "verdict": verdict,
        "note": (
            "本设计对既有生产 .py 零改动，故应判 IDENTICAL；"
            "自检变异注入未通过时一律判 DIFF，⛔ 不出具恒真等价结论"
        ),
        "proof_path": str(out_dir / "equivalence_proof.json"),
    }
    (out_dir / "equivalence_proof.json").write_text(
        json.dumps(proof, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return proof


def main(argv: list[str] | None = None) -> int:
    """CLI 主入口：打印逐文件结论、自检变异结果与总裁定。"""
    parser = argparse.ArgumentParser(
        description="off 臂 AST 等价性凭证（含自检变异注入）"
    )
    parser.add_argument(
        "--report-dir",
        default=DEFAULT_REPORT_DIR,
        help="凭证输出目录，必须落在 .tmp/ 下（默认 %(default)s）",
    )
    args = parser.parse_args(argv)
    try:
        proof = build_equivalence_proof(args.report_dir)
    except Exception as exc:
        print(f"[失败] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3

    print(f"BASELINE: {proof['baseline']}  vs  CANDIDATE: {proof['candidate']}")
    print(f"NORMALIZATION: {proof['normalization']}")
    for item in proof["files"]:
        labels = ", ".join(
            f"{row['name']}={'IDENTICAL' if row['identical'] else 'DIFF'}"
            for row in item["functions"]
        )
        print(
            f"  {item['file']}: {'IDENTICAL' if item['identical'] else 'DIFF'} "
            f"| {labels}"
        )
    selftest = proof["selftest"]
    print(
        "SELFTEST: "
        f"{'PASS' if selftest['pass'] else 'FAIL'} | "
        f"site={selftest['site']} | "
        f"return 变异检出={selftest['return_mutation_detected']} | "
        f"raise 变异检出={selftest['raise_mutation_detected']}"
    )
    print(f"  原因: {selftest['reason']}")
    print(f"既有生产 .py 零改动: {proof['production_files_unchanged']}")
    print(f"VERDICT: {proof['verdict']}")
    print(f"PROOF: {proof['proof_path']}")
    return 0 if proof["verdict"] == "IDENTICAL" else 1


if __name__ == "__main__":
    raise SystemExit(main())
