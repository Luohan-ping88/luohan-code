"""结构审计（A 节支撑数据）：一次性静态扫描，产出可复现指标。

统计口径（与 2026-12-29 轮 `audit_eve.py` 对齐，便于跨轮相减）：
  - 规模：src/ 下 .py 的文件数、物理行数、AST 函数/类数；
  - 长函数：>=400 行 与 >=800 行的函数清单（含文件与起止行）；
  - 深分支：if/for/while/try/BoolOp 计数，report 前 15；
  - 异常面：`except Exception` / 裸 `except:` / `except Exception: pass|continue`；
  - 重复常量：形如 `NAME = ...` 的模块级常量名出现次数（POSITIONS / MODEL_NAMES 等）；
  - 路径注入：`sys.path.insert` 出现次数（反映包结构不可导入的历史债）；
  - 运行态入库：`git ls-files data models results logs` 计数；
  - 测试规模：tests/ 下 test_*.py 与 test_ 函数数；
  - CI：workflow YAML 的 jobs / steps 数。

产物：results/audit_structure.json
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

import eve_common as C

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "src"


def _git(*args: str) -> str:
    try:
        out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=120)
        return out.stdout
    except Exception as exc:  # 静态审计脚本，git 不可用不应阻断
        return f"<git error: {exc!r}>"


def repo_files() -> dict:
    files = sorted(SRC.rglob("*.py"))
    total_loc = 0
    funcs = classes = 0
    long_funcs = []
    deep = []
    per_dir = Counter()
    per_dir_loc = Counter()
    for f in files:
        try:
            text = f.read_text(encoding="utf-8")
            tree = ast.parse(text)
        except (SyntaxError, UnicodeDecodeError):
            continue
        loc = text.count("\n") + 1
        total_loc += loc
        rel = str(f.relative_to(ROOT))
        top = rel.split("/")[1] if rel.count("/") >= 1 else rel
        per_dir[top] += 1
        per_dir_loc[top] += loc
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                funcs += 1
                n = (node.end_lineno or node.lineno) - node.lineno + 1
                br = sum(1 for x in ast.walk(node)
                         if isinstance(x, (ast.If, ast.For, ast.While, ast.Try, ast.BoolOp)))
                if n >= 400:
                    long_funcs.append({"file": rel, "name": node.name, "lines": n,
                                       "branches": br, "start": node.lineno})
                if n >= 80:
                    deep.append({"file": rel, "name": node.name, "lines": n, "branches": br})
            elif isinstance(node, ast.ClassDef):
                classes += 1
    long_funcs.sort(key=lambda d: -d["lines"])
    deep.sort(key=lambda d: -d["branches"])
    return {
        "n_files": len(files),
        "total_loc": total_loc,
        "n_functions": funcs,
        "n_classes": classes,
        "files_by_dir": dict(per_dir.most_common()),
        "loc_by_dir": dict(per_dir_loc.most_common()),
        "long_functions_ge400": long_funcs,
        "branchy_functions_top15": deep[:15],
    }


PATTERNS = {
    "except_Exception": re.compile(r"except\s+Exception"),
    "bare_except": re.compile(r"except\s*:"),
    "swallowed": re.compile(r"except[^\n]*:\s*\n\s*(pass|continue)\b"),
    "sys_path_insert": re.compile(r"sys\.path\.insert"),
    "module_const": re.compile(r"^([A-Z][A-Z0-9_]{2,})\s*=", re.M),
}


def text_metrics() -> dict:
    out = {k: 0 for k in ("except_Exception", "bare_except", "swallowed", "sys_path_insert")}
    consts = Counter()
    for f in sorted(SRC.rglob("*.py")):
        try:
            text = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for k in out:
            out[k] += len(PATTERNS[k].findall(text))
        consts.update(PATTERNS["module_const"].findall(text))
    out["top_duplicated_constants"] = consts.most_common(12)
    out["n_scanned_files"] = len(list(SRC.rglob("*.py")))
    return out


def runtime_artifacts() -> dict:
    tracked = {}
    for d in ("data", "models", "results", "logs"):
        tracked[d] = len([x for x in _git("ls-files", d).splitlines() if x.strip()])
    return {"tracked_files_by_dir": tracked, "tracked_total": sum(tracked.values())}


def tests_metrics() -> dict:
    n_files = n_tests = 0
    for f in sorted((ROOT / "tests").rglob("test_*.py")):
        n_files += 1
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        n_tests += sum(1 for node in ast.walk(tree)
                       if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                       and node.name.startswith("test_"))
    return {"n_test_files": n_files, "n_test_functions": n_tests}


def ci_metrics() -> dict:
    path = ROOT / ".github" / "workflows" / "ci-cd.yml"
    try:
        import yaml

        d = yaml.safe_load(path.read_text(encoding="utf-8"))
        jobs = d.get("jobs", {})
        return {"jobs": len(jobs), "steps": sum(len(j.get("steps", [])) for j in jobs.values())}
    except Exception as exc:
        return {"error": repr(exc)}


def main() -> None:
    payload = {
        "env": C.dump_env(),
        "repo": repo_files(),
        "text": text_metrics(),
        "runtime_artifacts": runtime_artifacts(),
        "tests": tests_metrics(),
        "ci": ci_metrics(),
    }
    C.write_json("audit_structure.json", payload)
    print(json.dumps({k: payload[k] for k in ("tests", "ci", "runtime_artifacts")},
                     ensure_ascii=False, indent=2))
    print("files", payload["repo"]["n_files"], "loc", payload["repo"]["total_loc"],
          "funcs", payload["repo"]["n_functions"])
    print("long>=400:", [(d["file"], d["name"], d["lines"]) for d in payload["repo"]["long_functions_ge400"]])
    print("text", payload["text"]["except_Exception"], payload["text"]["bare_except"],
          payload["text"]["swallowed"], payload["text"]["sys_path_insert"])
    print("consts", payload["text"]["top_duplicated_constants"])


if __name__ == "__main__":
    main()
