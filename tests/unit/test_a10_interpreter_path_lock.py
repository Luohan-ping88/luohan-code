"""A10-A 回归锁：venv 路径 + 入口脚本解释器钉定。

背景（2026-10-25）：
- 仓库从 `E:\\PL5` 迁到 `F:\\PL5` 后，venv 内 39 个文件仍残留旧盘路径：
  `activate.bat` / `activate` / `pyvenv.cfg` + 36 个 console launcher 的内嵌 shebang。
  后果不是"报错"，而是 `pip.exe` / `f2py.exe` **rc=1 且零输出**（静默失败）。
- `start.bat` 等入口脚本用裸 `python`，双击时命中 PATH 上的任意解释器
  （系统 3.12 / 托管 3.13），会用错环境跑生产、并把依赖装错地方。
- `scripts/watchdog.ps1` 为 UTF-8 无 BOM：PowerShell 5.1 按 ANSI 读，
  中文字符串破坏引号配对 ⇒ 语法树 9 处错误（看门狗根本无法运行）。

本测试全部为**只读静态检查**，不启动任何子进程、不写生产目录。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
VENV = REPO / "venv"

# 已被钉到 venv 的入口脚本（必须显式引用 %PL5_PY% / venv 路径）
PINNED_BATS = [
    "start.bat",
    "start_daemon.bat",
    "start_pl5_foreground.bat",
    "start_pl5_reliable.bat",
    "stop_service.bat",
]

# 已知未钉定、且**故意不动**的脚本（部署工具链 / C++ 构建，语义可能不同，待拍板）
ALLOWED_UNPINNED_BATS = {
    "cpp_core/build_cpp.bat",  # pybind 构建辅助，非生产入口
    "scripts/deploy/deploy.bat",  # 部署工具链
    "scripts/deploy/install_dependencies.bat",  # 面向新机器的装依赖脚本（语义不同）
    "scripts/deploy/setup_windows_service.bat",  # 服务安装
}

STALE = ("E:" + chr(92) + "PL5").encode()
STALE_FWD = b"E:/PL5"

# 允许出现 python 字样的行：注释、echo、以及 PL5_PY 的定义/校验行
_OK_LINE = re.compile(r"^\s*(rem\b|::|echo\b)", re.IGNORECASE)
_PY = re.compile(r"(?<![\w\\])python(w)?(\.exe)?\b", re.IGNORECASE)


def _decode_bat(p: Path) -> str:
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("gbk", "replace")


def _bare_python_lines(text: str) -> list[tuple[int, str]]:
    bad = []
    for i, line in enumerate(text.splitlines(), 1):
        if _OK_LINE.match(line):
            continue
        # 已钉定的变量引用（%PL5_PY% / %PL5_PYW% / %PYTHONW%）视同已钉定
        if (
            "venv" + chr(92) + "Scripts" in line
            or "%PL5_PY%" in line
            or "%PL5_PYW%" in line
            or "%PYTHONW%" in line
        ):
            continue
        if _PY.search(line):
            bad.append((i, line.strip()[:100]))
    return bad


# ---------------------------------------------------------------- venv 路径
@pytest.mark.skipif(not VENV.is_dir(), reason="本机无 venv，跳过")
def test_venv_config_and_activators_have_no_stale_drive():
    targets = ["pyvenv.cfg", "Scripts/activate.bat", "Scripts/activate"]
    offenders = []
    for rel in targets:
        p = VENV / rel
        if not p.is_file():
            continue
        raw = p.read_bytes()
        if STALE in raw or STALE_FWD in raw:
            offenders.append(rel)
    assert not offenders, f"venv 内仍有旧盘路径 E: 引用: {offenders}"


@pytest.mark.skipif(not (VENV / "Scripts").is_dir(), reason="本机无 venv/Scripts，跳过")
def test_console_launchers_have_no_stale_shebang():
    """36 个 console launcher 的内嵌 shebang 曾是 E:，会导致静默 rc=1。"""
    bad = []
    for p in sorted((VENV / "Scripts").iterdir()):
        if not p.is_file():
            continue
        try:
            head = p.read_bytes()[:4096]
        except OSError:
            continue
        if b"#!E:" in head or b"#!E:/" in head:
            bad.append(p.name)
    assert not bad, f"console launcher 仍内嵌 E: shebang: {bad[:10]}"


# ---------------------------------------------------------------- 入口脚本
@pytest.mark.parametrize("name", PINNED_BATS)
def test_pinned_bat_has_no_bare_python(name: str):
    p = REPO / name
    assert p.is_file(), f"缺少入口脚本 {name}"
    text = _decode_bat(p)
    bad = _bare_python_lines(text)
    assert not bad, f"{name} 仍有裸 python 调用（应用 %PL5_PY%）: {bad}"


@pytest.mark.parametrize("name", PINNED_BATS)
def test_pinned_bat_references_venv(name: str):
    text = _decode_bat(REPO / name)
    assert "%PL5_PY%" in text, f"{name} 未定义/未使用 %PL5_PY%"
    assert "venv" in text and "Scripts" in text, f"{name} 未引用 venv\\Scripts"
    # 若用 pythonw 变量启动，必须由 venv 赋值（原 start_daemon 用 where pythonw.exe 取任意环境）
    if "%PYTHONW%" in text or "%PL5_PYW%" in text:
        assert "venv" + chr(92) + "Scripts" + chr(92) + "pythonw.exe" in text, (
            f"{name} 使用 pythonw 变量但未钉到 venv\\Scripts\\pythonw.exe"
        )


def test_start_bat_is_crlf_encoded():
    """cmd 对 .bat 的行尾/编码敏感：必须是 CRLF，且能按 GBK 解码（中文不被截断）。"""
    raw = (REPO / "start.bat").read_bytes()
    lf_only = raw.count(b"\n") - raw.count(b"\r\n")
    assert lf_only == 0, f"start.bat 存在 {lf_only} 处 LF-only 行尾，cmd 解析会错位"
    raw.decode("gbk")  # 抛 UnicodeDecodeError 即失败


def test_no_new_unpinned_bat():
    """防止新增/回退：任何含裸 python 的 .bat 必须已钉定或在已知豁免清单内。

    ⚠️ ``.tmp/`` 与 ``tmp/`` 同等排除（2026-10-28）：两者都是本仓库的一次性
    探针暂存区——``tmp/`` 是历史名，``.tmp/`` 是现行约定（"一次性探针放
    .tmp/"）。A10-C 验证期间在 ``.tmp/`` 下造了 12 个探针 .bat
    （smoke_A/B/C、deployproj 副本、starttest 等），若计入扫描会让**全量套件
    恒红**；而 22:45 审计门跑全量、红即 GATE_BLOCK（爆炸半径 23h）⇒ 属于
    「假阳性比它要防的缺陷更易触发」。生产 .bat 只存在于仓库根（start.bat）
    与 ``scripts/deploy/``，不受本排除影响。
    """
    offenders = []
    for p in REPO.rglob("*.bat"):
        s = str(p.relative_to(REPO)).replace("\\", "/")
        if s.startswith(("venv/", "venv_tf/", "_archive/", "tmp/", ".tmp/", ".git/")):
            continue
        if not _bare_python_lines(_decode_bat(p)):
            continue
        if p.name in PINNED_BATS:
            continue  # 由 test_pinned_bat_has_no_bare_python 负责报告
        if s in ALLOWED_UNPINNED_BATS:
            continue
        offenders.append(s)
    assert not offenders, (
        "以下 .bat 含裸 python 且不在豁免清单内（新增场景请钉 %PL5_PY%，"
        f"或把理由写进 ALLOWED_UNPINNED_BATS）: {offenders}"
    )


# ---------------------------------------------------------------- PowerShell
def test_ps1_with_non_ascii_has_bom():
    """PS 5.1 对无 BOM 的 UTF-8 按 ANSI 解码，中文字符串会让语法树崩。

    watchdog.ps1 就是这样静默失效的（9 处语法错误）。
    规则：含非 ASCII 字节的 .ps1 必须带 UTF-8 BOM。
    """
    offenders = []
    for p in REPO.rglob("*.ps1"):
        s = str(p.relative_to(REPO)).replace("\\", "/")
        if s.startswith(("venv/", "venv_tf/", "_archive/", "tmp/", ".tmp/", ".git/")):
            continue
        raw = p.read_bytes()
        if all(b < 128 for b in raw):
            continue  # 纯 ASCII 无需 BOM
        if not raw.startswith(b"\xef\xbb\xbf"):
            offenders.append(s)
    assert not offenders, f"以下 .ps1 含非 ASCII 但缺 UTF-8 BOM（PS 5.1 会误解析）: {offenders}"
