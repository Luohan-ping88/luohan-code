"""全仓 py_compile 扫描：捕获语法/字节码错误，按文件报告。"""

import pathlib
import py_compile
import sys

ROOT = pathlib.Path(r"F:\PL5")
targets = []
for pat in [
    "src/**/*.py",
    "scripts/**/*.py",
    "knowledge_graph/**/*.py",
    "monitor/**/*.py",
    "cpp_core/**/*.py",
]:
    targets.extend(ROOT.glob(pat))
targets = sorted(set(targets))

fail = []
ok = 0
for f in targets:
    try:
        py_compile.compile(str(f), doraise=True)
        ok += 1
    except (py_compile.PyCompileError, SyntaxError, ValueError) as e:
        fail.append((str(f.relative_to(ROOT)), str(e).splitlines()[-1][:160]))

print(f"扫描文件数: {len(targets)}")
print(f"编译通过:   {ok}")
print(f"编译失败:   {len(fail)}")
if fail:
    print("--- 失败清单 ---")
    for rel, msg in fail:
        print(f"  [FAIL] {rel}\n        {msg}")
    sys.exit(1)
print("ALL_COMPILE_OK")
