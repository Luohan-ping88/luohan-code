# -*- coding: utf-8 -*-
"""O-9 等价性证明与验收扫描器。

用途：证明「except 块内 stderr 打点 -> 模块级 `_LOGGER`」的迁移**零行为变更**，
并作为 O-9 验收门禁的唯一取数口径（避免各人数出不同结果）。

做法：把有意的增删（logging 相关 import、`_LOGGER` 定义、注入器内联的 sys 导入、
留痕调用本身）归一化为哨兵，再比较 AST。任何 `return` / `raise` / `pass` 的增删、
except 变裸、分支重排都会被抓到。

═══ 验收口径（唯一权威，2026-09-24 定） ═══
  扫描根：src/ + monitor/（scripts/ 与 backups/ 不在 O-9 本轮范围）
  统计对象：except 块内的 `print(...)` 直接调用
  当前基线：见 `--scan` 输出；目标 0

用法：
    # 单文件等价性
    F:/PL5/venv/Scripts/python.exe scripts/verify_o9_equivalence.py <before.py> <after.py>
    # 全仓验收扫描（唯一取数口径）
    F:/PL5/venv/Scripts/python.exe scripts/verify_o9_equivalence.py --scan

批量（before 取自改动前那一版）：
    git diff --name-only -- 'src/*.py' 'monitor/*.py' | while read f; do
      git show "HEAD:$f" > /tmp/o9_b.py
      F:/PL5/venv/Scripts/python.exe scripts/verify_o9_equivalence.py /tmp/o9_b.py "$f" \
        | grep -q "^VERDICT: IDENTICAL" || echo "FAIL: $f"
    done

自检：注入 except 内 `return None` 变异必须输出 DIFF（否则验证器恒真，无意义）。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

TRACE_ATTRS = {"warning", "debug", "error", "info", "exception", "critical", "log", "print"}
LOGGER_HINTS = ("_LOGGER", "logger", "LOGGER", "log")
SCAN_ROOTS = ("src", "monitor")
TRACE_SENTINEL = "<TRACE>"

# 经评估的豁免项：这些文件的 except 内 print 是**裁定保留**，不是待修缺陷。
# 改动前必须先推翻对应评审结论，否则不得迁移。
EXEMPT = {
    "src/core/utils/log_manager.py": (
        "2026-09-09 技术债评审裁定：本模块保留 print，禁止改为 logger。"
        "文件头注释明示「绝不可在此文件内调用 logger.*」，并说明看板持续报出属"
        "「已知且经评估不改」项。（2026-09-04 事故：logger 在 Handler/rotator "
        "内会 re-enter emit->rollover 无限递归；本模块 cleanup/archive/rotate "
        "是最易被接入 rotator 的候选，故提前立警示牌。）"
    ),
}


class Normalize(ast.NodeTransformer):
    """把「留痕语句」「logging/_LOGGER 相关的新增 import 与赋值」归一化掉。"""

    def visit_Expr(self, node):
        v = node.value
        if isinstance(v, ast.Call):
            f = v.func
            nm = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else None)
            if nm in TRACE_ATTRS:
                return ast.Expr(value=ast.Constant(value=TRACE_SENTINEL))
        return self.generic_visit(node)

    def visit_Import(self, node):
        node.names = [
            a
            for a in node.names
            # 注入器内联导入（sys 别名 _sw）与新增的 logging 导入均属预期增删
            if not (a.name == "sys" and a.asname == "_sw")
            and not (a.name == "logging" and a.asname is None)
        ]
        return node if node.names else None

    def visit_Assign(self, node):
        for t in node.targets:
            if isinstance(t, ast.Name) and t.id == "_LOGGER":
                return None
        return self.generic_visit(node)


def _parse(path: str) -> ast.AST:
    """归一化后的树：用于等价性比对。"""
    tree = ast.parse(open(path, encoding="utf-8-sig", errors="ignore").read())
    tree = Normalize().visit(tree)
    ast.fix_missing_locations(tree)
    return tree


def _parse_raw(path: str) -> ast.AST:
    """未归一化的树：用于 S1~S5 断言（留痕调用必须还在原位置）。"""
    return ast.parse(open(path, encoding="utf-8-sig", errors="ignore").read())


def _handlers(tree: ast.AST) -> list[ast.ExceptHandler]:
    return [n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler)]


def _is_print(s: ast.stmt) -> bool:
    return (
        isinstance(s, ast.Expr)
        and isinstance(s.value, ast.Call)
        and isinstance(s.value.func, ast.Name)
        and s.value.func.id == "print"
    )


def _is_trace_call(s: ast.stmt) -> bool:
    """未归一化树上的留痕调用判定。"""
    if not isinstance(s, ast.Expr) or not isinstance(s.value, ast.Call):
        return False
    f = s.value.func
    if isinstance(f, ast.Attribute):
        return f.attr in TRACE_ATTRS and any(h in ast.unparse(f.value) for h in LOGGER_HINTS)
    return isinstance(f, ast.Name) and f.id in TRACE_ATTRS


def _is_logger_call(s: ast.stmt) -> bool:
    """未归一化树上的「logger 留痕调用」判定。**排除 print** —— print 是改造对象，
    若把它也算作留痕，S4b（已另有留痕）会被误判成全仓成立。"""
    return _is_trace_call(s) and not _is_print(s)


def _is_trace_sentinel(s: ast.stmt) -> bool:
    """归一化树上的留痕哨兵判定。"""
    return (
        isinstance(s, ast.Expr)
        and isinstance(s.value, ast.Constant)
        and s.value.value == TRACE_SENTINEL
    )


def _prints_in(handler: ast.ExceptHandler) -> list[ast.stmt]:
    """except 处理器「子树内」的全部 print —— 含嵌套 class/def 里的。

    只看 handler.body 的直接语句会漏掉「模块级 except 里定义兜底类、
    类方法内有 print」的形态（实测 src/research/continuous_review.py:L73 即此例），
    导致门禁漏计并在总数上与其他口径巧合对齐、长期无人察觉。
    """
    return [n for n in ast.walk(handler) if _is_print(n)]


def _unsafe_args(call: ast.Call) -> list[str]:
    """S3：留痕参数只允许「常量 / 已绑定局部名」。"""
    return [ast.unparse(a)[:40] for a in call.args if not isinstance(a, (ast.Constant, ast.Name))]


def audit_after(raw_after: ast.AST, nb: list, na: list) -> list[str]:
    """对改动后版本做 S1~S5 断言。nb/na 为归一化前后的 except 处理器列表。"""
    problems = []
    for i, h in enumerate(_handlers(raw_after)):
        trace_idx = [k for k, s in enumerate(h.body) if _is_logger_call(s)]
        prints = _prints_in(h)
        last = len(h.body) - 1

        # S1：一个 except 块内不应有多处 logger 留痕
        if len(trace_idx) > 1:
            problems.append(f"S1 except 块内出现 {len(trace_idx)} 处留痕 (L{h.body[0].lineno})")

        for k in trace_idx:
            # S5（绝对规则）：留痕调用之后不得再有语句
            if k != last:
                problems.append(f"S5 留痕调用之后仍有语句 (L{h.body[k].lineno})")
            bad = _unsafe_args(h.body[k].value)
            if bad:
                problems.append(f"S3 留痕参数含属性链/调用 (L{h.body[k].lineno}): {bad}")

        # S4：except 块内残留 print —— 分两型，修法不同
        for s in prints:
            if trace_idx:
                # 已另有 logger 留痕 -> print 是用户可见降级输出，抬出 except，禁止删除
                problems.append(
                    f"S4b except 内 print 属用户可见降级输出 (L{s.lineno}) —— "
                    f"抬出 except 保留功能，**禁止删除**"
                )
            else:
                problems.append(f"S4a except 内 print 当留痕用 (L{s.lineno}) —— 迁 _LOGGER")

        # S2（相对规则）：除留痕外，except 块内语句不得发生变化（针对本次改动）
        if i < len(nb) and i < len(na):
            b = [ast.dump(s) for s in nb[i].body if not _is_trace_sentinel(s)]
            a = [ast.dump(s) for s in na[i].body if not _is_trace_sentinel(s)]
            if b != a:
                problems.append(
                    f"S2 except 块内除留痕外语句发生变化 (L{h.body[0].lineno}): "
                    f"{len(b)} -> {len(a)} 条"
                )
    return problems


def scan() -> int:
    """全仓验收扫描：唯一的 print-in-except 取数口径。"""
    total, per = 0, {}
    for root in SCAN_ROOTS:
        for p in sorted(Path(root).rglob("*.py")):
            try:
                tree = ast.parse(p.read_text(encoding="utf-8-sig", errors="ignore"))
            except (SyntaxError, ValueError):
                continue
            # 按节点 id 去重：嵌套 except 里的 print 会被外层/内层各 walk 到一次
            seen: set[int] = set()
            n = 0
            for h in _handlers(tree):
                for s in _prints_in(h):
                    if id(s) not in seen:
                        seen.add(id(s))
                        n += 1
            if n:
                per[str(p).replace("\\", "/")] = n
                total += n
    exempt_n = sum(c for f, c in per.items() if f in EXEMPT)
    print(f"SCAN_ROOTS: {SCAN_ROOTS}  (scripts/ 与 backups/ 不在 O-9 本轮范围)")
    for f, c in sorted(per.items(), key=lambda kv: (-kv[1], kv[0])):
        tag = "  [EXEMPT 裁定保留]" if f in EXEMPT else ""
        print(f"  {c:3d}  {f}{tag}")
    for f, why in EXEMPT.items():
        print(f"  EXEMPT: {f}\n         {why}")
    action = total - exempt_n
    print(f"TOTAL print-in-except: {total}   | EXEMPT(裁定保留): {exempt_n}"
          f"   | ACTIONABLE: {action}   (目标 0)")
    return action


def main() -> int:
    if len(sys.argv) == 2 and sys.argv[1] == "--scan":
        return 1 if scan() else 0

    if len(sys.argv) != 3:
        print("usage: verify_o9_equivalence.py <before.py> <after.py> | --scan")
        return 2

    ta, tb = _parse(sys.argv[1]), _parse(sys.argv[2])
    module_same = ast.dump(ta) == ast.dump(tb)
    ha, hb = _handlers(ta), _handlers(tb)

    diffs = 0
    if len(ha) != len(hb):
        print(f"SITES: before={len(ha)} after={len(hb)}  <-- 站点数不一致")
        diffs += 1
    for i in range(max(len(ha), len(hb))):
        a = ast.dump(ha[i]) if i < len(ha) else None
        b = ast.dump(hb[i]) if i < len(hb) else None
        if a == b:
            print(f"  site#{i:03d} L{ha[i].lineno if i < len(ha) else '?'}: OK")
        else:
            print(f"  site#{i:03d} L{ha[i].lineno if i < len(ha) else '?'}: DIFF <-- 控制流/结构已变")
            diffs += 1

    problems = audit_after(_parse_raw(sys.argv[2]), ha, hb)
    for p in problems:
        print(f"  WARN {p}")

    verdict = module_same and diffs == 0
    print(f"SITES: {max(len(ha), len(hb))} | DIFF: {diffs} | SAFETY_WARN: {len(problems)}")
    print(f"VERDICT: {'IDENTICAL' if verdict else 'DIFFERENT'}")
    return 0 if verdict else 1


if __name__ == "__main__":
    raise SystemExit(main())
