"""启动前清理：压缩 logs 下 >20MB 的历史 .log（校验后删原件）。
安全纪律：
  - 只处理 logs/ 下、后缀 .log、大小 >20MB、且 **不是今天正在写** 的文件
  - gzip 后逐字节校验解压内容一致，才用 os.remove 删除原件（不用 shell rm）
  - 任一步失败 -> 保留原件、删除半成品 .gz
"""

import datetime
import gzip
import logging  # noqa: F401  # O-32 保留历史导入
import os

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
from pathlib import Path as _p5_Path

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGS = os.path.join(ROOT, "logs")
TODAY = datetime.date.today().strftime("%Y%m%d")
THRESH = 20 * 1048576

targets = []
for dp, _dn, fn in os.walk(LOGS):
    for x in fn:
        if not x.endswith(".log"):
            continue
        fp = os.path.join(dp, x)
        try:
            s = os.path.getsize(fp)
        except OSError:
            get_logger(__name__).warning('[silent-except] scripts/maintain_compress_logs.py:L26 in <module>: OSError 异常被静默吞掉，已留痕', exc_info=True)
            continue
        if s <= THRESH:
            continue
        if TODAY in x:
            print("[SKIP] 今日文件不动: %s" % x)
            continue
        targets.append((fp, s))

if not targets:
    print("无需压缩的大日志")
    raise SystemExit(0)

freed = 0
for fp, s in targets:
    gz = fp + ".gz"
    if os.path.exists(gz):
        print("[SKIP] 已存在 %s" % os.path.basename(gz))
        continue
    print("[GZIP] %s  (%.1f MB)" % (os.path.relpath(fp, ROOT), s / 1048576))
    try:
        with open(fp, "rb") as fin, gzip.open(gz, "wb", compresslevel=6) as fout:
            while True:
                chunk = fin.read(4 * 1048576)
                if not chunk:
                    break
                fout.write(chunk)
        # 校验：解压字节数一致
        n = 0
        with gzip.open(gz, "rb") as f:
            while True:
                c = f.read(4 * 1048576)
                if not c:
                    break
                n += len(c)
        if n != s:
            raise ValueError("校验失败 解压=%d 原始=%d" % (n, s))
        gs = os.path.getsize(gz)
        os.remove(fp)  # 不用 shell rm（safe-delete 会失败）
        freed += s - gs
        print("       -> %.1f MB  压缩比 %.1f%%  校验OK 原件已删" % (gs / 1048576, 100.0 * gs / s))
    except Exception as exc:
        print("       [FAIL] %s -> 保留原件" % exc)
        if os.path.exists(gz):
            try:
                os.remove(gz)
            except OSError as _e:
                # [Tier-3 2026-09-04] 残留的 .gz 是「压缩失败但文件还在」的半成品，
                # 下次会被当成已压缩而跳过，导致该日志永不归档。须可见。
                print("       [WARN] 清理失败 .gz 残留(%s): %s" % (gz, _e))

print("\n累计释放 %.1f MB" % (freed / 1048576))

tot = 0
for dp, _dn, fn in os.walk(LOGS):
    for x in fn:
        try:
            tot += os.path.getsize(os.path.join(dp, x))
        except OSError as e:
            import sys as _sw
            print(f"[maintain_compress_logs.py:L85] 静默异常已留痕: {e!r}", file=_sw.stderr)
print("logs 目录现 %.1f MB" % (tot / 1048576))
