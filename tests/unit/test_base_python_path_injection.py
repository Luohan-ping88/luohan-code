"""基座 Python DLL 路径派生 + 加载器弹框抑制 —— 回归锁（2026-10-29）。

缺陷定性（已实测确认，勿重新论证）：
  本仓库 ``venv\\Scripts\\python.exe`` 是基座
  ``C:\\Users\\Administrator\\AppData\\Local\\Programs\\Python\\Python312\\python.exe``
  的**同字节复制品**（md5 ef26d0ae12e1c39269efa78df4107443），``venv\\Scripts\\``
  下**没有** ``python312.dll``（手工复制型 venv 的正常形态，不是损坏）。
  ``python312.dll`` 由 **Windows 加载器阶段靠 PATH** 解析；``pyvenv.cfg`` 的
  ``home=`` 是 CPython 启动后由 getpath.c 才读的（只决定 ``sys.prefix``），
  加载器阶段根本用不到它。

  故：PATH 缺基座目录 ⇒ 进程创建即 ``rc=0xC0000135``(STATUS_DLL_NOT_FOUND)；
  若父进程无控制台（``capture_output=True`` / 计划任务 / GUI spawn），Windows
  还会在**用户桌面**弹「由于找不到 python312.dll」的 GUI 错误框（已真实发生）。
  用户 USER PATH 里同时有 Python312 / 314 / 311 / 310，基座一旦被装卸/改名，
  生产链就会静默变成 0xC0000135。

修复（两处，均为「派生 + 前置」而非硬编码）：
  A. ``monitor/pl5_proc_utils.py``：``base_python_dirs()`` 从 pyvenv.cfg 派生基座
     目录；``_prepend_base_python_to_path()`` 在 ``build_safe_env()`` 末尾把它们
     **前置**进子进程 PATH（幂等、可被 ``PL5_DISABLE_BASEPY_PATH=1`` 关闭）；
     ``suppress_loader_dialogs()`` 抑制加载器弹框（不改退出码）。
  B. ``scripts/run_audit_clean.py``：``_CLEAN_PATH`` 由硬编码改为
     ``_static_clean_path()``（pyvenv.cfg 派生，失败回退旧硬编码常量）。

⛔ 本测试**只读**：不写生产目录、不重建 venv、不往 venv\\Scripts 复制任何 DLL。
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from monitor import pl5_proc_utils as ppu  # noqa: E402

_VENV_PY = _REPO / "venv" / "Scripts" / "python.exe"
_PYVENV_CFG = _REPO / "venv" / "pyvenv.cfg"

# 基座根目录（2026-10-29 实测值；测试只用于「派生结果 vs 期望」比较，
# 不断言大小写 —— Windows 路径大小写不敏感，用 normcase 归一后比较）
_EXPECTED_BASE_HOME = (
    r"C:\Users\Administrator\AppData\Local\Programs\Python\Python312"
)

_STATUS_DLL_NOT_FOUND = 0xC0000135

# 干净克隆没有生产 venv/pyvenv.cfg；下列用例验证的是「真实基座 venv」前提，
# 缺前提时确定性 skip，而不是失败（2026-11-30 收口）。
_HAS_REAL_VENV = _PYVENV_CFG.is_file() and _VENV_PY.exists()
requires_real_venv = pytest.mark.skipif(
    not _HAS_REAL_VENV,
    reason="clean clone without production venv/pyvenv.cfg (requires real base Python)",
)
# 该用例锁定生产机上的历史 PATH 字面量（F:\\PL5\\...），仅在原生产路径生效。
requires_production_checkout = pytest.mark.skipif(
    not (
        _HAS_REAL_VENV
        and os.path.normcase(os.path.normpath(str(_REPO)))
        == os.path.normcase(os.path.normpath(r"F:\PL5"))
    ),
    reason="仅在原生产路径 F:\\PL5 的 venv 上校验历史 PATH 字面量",
)


def _key(p: object) -> str:
    """路径比较键：大小写 / 分隔符 / 尾斜杠归一（与实现侧 _path_key 同构）。"""
    return os.path.normcase(os.path.normpath(str(p)).rstrip("\\/"))


def _unsigned(rc: int) -> int:
    """把 subprocess 的 returncode 归一成 32 位无符号值（Windows 退出码）。"""
    return int(rc) & 0xFFFFFFFF


def _load_run_audit_clean():
    """按文件路径加载 scripts/run_audit_clean.py（不动 sys.path 顺序）。

    该脚本是纯 stdlib、刻意不 import monitor；用 spec_from_file_location 加载
    可避免污染 sys.path 影响其它用例。
    """
    path = _REPO / "scripts" / "run_audit_clean.py"
    spec = importlib.util.spec_from_file_location("_rac_for_path_lock", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def _clear_escape_valve(monkeypatch):
    """默认关闭逃生阀（开发机上若残留 PL5_DISABLE_BASEPY_PATH=1 会让注入全部失效）。"""
    monkeypatch.delenv(ppu.BASEPY_PATH_DISABLE_ENV, raising=False)


# ---------------------------------------------------------------------------
# 1. 真实 pyvenv.cfg -> 派生非空且首项是基座根目录
# ---------------------------------------------------------------------------


@requires_real_venv
def test_base_python_dirs_from_real_pyvenv_cfg():
    dirs = ppu.base_python_dirs()
    assert dirs, "真实 venv/pyvenv.cfg 必须能派生出基座目录（否则生产链将 0xC0000135）"
    assert _key(dirs[0]) == _key(_EXPECTED_BASE_HOME)
    # 基座根目录必须真实存在（否则就是「基座被卸载」的故障态）
    assert os.path.isdir(dirs[0])
    # 若存在则 DLLs 必须排第二（顺序：home 在前、home\DLLs 在后）
    dlls = os.path.join(dirs[0], "DLLs")
    if os.path.isdir(dlls):
        assert len(dirs) >= 2
        assert _key(dirs[1]) == _key(dlls)


# ---------------------------------------------------------------------------
# 2. 三种坏输入 -> [] 且绝不抛
# ---------------------------------------------------------------------------


def test_base_python_dirs_missing_cfg_returns_empty(tmp_path):
    missing = tmp_path / "nope" / "pyvenv.cfg"
    assert ppu.base_python_dirs(missing) == []


def test_base_python_dirs_no_home_line_returns_empty(tmp_path):
    cfg = tmp_path / "pyvenv.cfg"
    cfg.write_text(
        "include-system-site-packages = false\nversion = 3.12.9\n",
        encoding="utf-8",
    )
    assert ppu.base_python_dirs(cfg) == []


def test_base_python_dirs_home_points_to_missing_dir_returns_empty(tmp_path):
    cfg = tmp_path / "pyvenv.cfg"
    cfg.write_text(
        "home = %s\nversion = 3.12.9\n" % (tmp_path / "uninstalled" / "Python312"),
        encoding="utf-8",
    )
    assert ppu.base_python_dirs(cfg) == []


@pytest.mark.parametrize(
    "content",
    [
        "",  # 空文件
        "home\n",  # 有 home 但无 '='
        "home =\n",  # home 值为空
        "\x00\x01garbage\x02\nhome = \n",  # 二进制垃圾
    ],
)
def test_base_python_dirs_never_raises_on_garbage(tmp_path, content):
    cfg = tmp_path / "pyvenv.cfg"
    cfg.write_text(content, encoding="utf-8", errors="replace")
    assert ppu.base_python_dirs(cfg) == []


# ---------------------------------------------------------------------------
# 3. build_safe_env 产物：前置两项 + 原项一个不少 + 无重复
# ---------------------------------------------------------------------------


def _clean_base_env():
    """只有系统目录的最小 env（复现「PATH 里没有 Python312」的故障现场）。"""
    return {
        "PATH": r"C:\Windows\system32;C:\Windows",
        "SYSTEMROOT": r"C:\Windows",
        "TEMP": os.environ.get("TEMP", r"C:\Windows\Temp"),
        "TMP": os.environ.get("TMP", r"C:\Windows\Temp"),
    }


@requires_real_venv
def test_build_safe_env_prepends_base_dirs_and_keeps_originals():
    base = _clean_base_env()
    base_dirs = ppu.base_python_dirs()
    assert base_dirs, "前置用例前提：真实 pyvenv.cfg 必须可派生"

    env = ppu.build_safe_env(base)
    parts = [p for p in env["PATH"].split(os.pathsep) if p.strip()]

    # 前 len(base_dirs) 项 == 派生目录（home 在前、home\DLLs 在后）
    assert [_key(p) for p in parts[: len(base_dirs)]] == [_key(d) for d in base_dirs]
    # 原 PATH 项一个不少，且顺序保持
    assert [_key(p) for p in parts[len(base_dirs):]] == [
        _key(p) for p in base["PATH"].split(os.pathsep)
    ]
    # 无重复项
    keys = [_key(p) for p in parts]
    assert len(keys) == len(set(keys)), "PATH 出现重复项: %r" % (parts,)
    # 其它环境变量未被注入逻辑篡改（只看与 PATH 无关的项）
    assert env["SYSTEMROOT"] == base["SYSTEMROOT"]


@requires_real_venv
def test_build_safe_env_without_path_key_still_injects():
    """env 里**完全没有** PATH 键时也必须能工作（不让 KeyError 打断 launch）。"""
    base_dirs = ppu.base_python_dirs()
    assert base_dirs
    env = ppu.build_safe_env({"SYSTEMROOT": r"C:\Windows"})
    parts = [p for p in env["PATH"].split(os.pathsep) if p.strip()]
    assert [_key(p) for p in parts] == [_key(d) for d in base_dirs]


# ---------------------------------------------------------------------------
# 4. 幂等性：连续两次 build_safe_env，PATH 段数不增
# ---------------------------------------------------------------------------


@requires_real_venv
def test_build_safe_env_is_idempotent():
    base = _clean_base_env()
    env1 = ppu.build_safe_env(base)
    n1 = len([p for p in env1["PATH"].split(os.pathsep) if p.strip()])
    env2 = ppu.build_safe_env(env1)  # 第二次把第一次的结果当 base
    n2 = len([p for p in env2["PATH"].split(os.pathsep) if p.strip()])
    assert n2 == n1, "PATH 段数增长（%d -> %d）：每次 tick 都会越堆越长" % (n1, n2)
    assert env2["PATH"] == env1["PATH"]


# ---------------------------------------------------------------------------
# 5. 逃生阀 PL5_DISABLE_BASEPY_PATH=1
# ---------------------------------------------------------------------------


@requires_real_venv
def test_disable_escape_valve_preserves_path(monkeypatch):
    base = _clean_base_env()
    before = ppu.build_safe_env(base)["PATH"]  # 未设置逃生阀 -> 已注入
    assert _key(before.split(os.pathsep)[0]) != _key(base["PATH"].split(os.pathsep)[0])

    monkeypatch.setenv(ppu.BASEPY_PATH_DISABLE_ENV, "1")
    after = ppu.build_safe_env(base)["PATH"]
    assert after == base["PATH"], "逃生阀生效时 PATH 必须与注入前逐字一致"


# ---------------------------------------------------------------------------
# 6. 一致性锁：run_audit_clean._static_clean_path() 的基座两段 == base_python_dirs()
# ---------------------------------------------------------------------------


@requires_real_venv
def test_clean_path_base_segments_match_proc_utils():
    """两侧实现必须同源（改一侧必须同步改另一侧）。

    ``scripts/run_audit_clean.py`` 是纯 stdlib、刻意不 import monitor（它靠清洗
    env 逃逸 safe-delete 守卫），所以它独立实现了一份 pyvenv.cfg 解析。本用例
    就是这两份实现的一致性锁。
    """
    rac = _load_run_audit_clean()
    derived = ppu.base_python_dirs()
    assert derived, "前提：真实 pyvenv.cfg 必须可派生"

    parts = [p for p in rac._static_clean_path().split(";") if p.strip()]
    assert _key(parts[0]) == _key(_REPO / "venv" / "Scripts")
    # 第 2、3 段（基座 home 与 home\DLLs）必须逐项等于 base_python_dirs()
    assert len(parts) >= 1 + len(derived)
    assert [_key(p) for p in parts[1:1 + len(derived)]] == [_key(d) for d in derived]
    # 模块级常量与函数结果一致（外部引用 _CLEAN_PATH 不受影响）
    assert rac._CLEAN_PATH == rac._static_clean_path()


@requires_production_checkout
def test_clean_path_is_byte_identical_to_legacy_literal():
    """基座存在时，输出必须与改前的硬编码字符串**逐字相同**。

    旧值（2026-10-29 之前）：
      F:\\PL5\\venv\\Scripts;C:\\Users\\...\\Python312;C:\\Users\\...\\Python312\\DLLs
      ;C:\\Windows\\system32;C:\\Windows;C:\\Windows\\System32\\Wbem
      ;C:\\Windows\\System32\\WindowsPowerShell\\v1.0
    锁死它，保证今晚 22:45 的审计门 PATH 语义零变化。
    """
    rac = _load_run_audit_clean()
    legacy = ";".join(
        [r"F:\PL5\venv\Scripts"]
        + list(rac._FALLBACK_BASE_PY_DIRS)
        + list(rac._CLEAN_PATH_TAIL)
    )
    assert rac._static_clean_path() == legacy


def test_clean_path_falls_back_when_derivation_empty(tmp_path, monkeypatch):
    """派生失败（pyvenv.cfg 缺失）-> 必须回退硬编码常量，行为与改前一致。"""
    rac = _load_run_audit_clean()
    monkeypatch.setattr(rac, "ROOT", tmp_path)  # tmp_path/venv/pyvenv.cfg 不存在
    derived = rac._derive_base_python_dirs()
    assert derived == []
    got = rac._static_clean_path()
    assert _key(got.split(";")[0]) == _key(tmp_path / "venv" / "Scripts")
    assert [_key(p) for p in got.split(";")[1:1 + len(rac._FALLBACK_BASE_PY_DIRS)]] == [
        _key(p) for p in rac._FALLBACK_BASE_PY_DIRS
    ]


# ---------------------------------------------------------------------------
# 7. 决定性回归：这就是本次修复的因果证明（不要删）
# ---------------------------------------------------------------------------


@requires_real_venv
@pytest.mark.skipif(os.name != "nt", reason="DLL 加载器解析是 Windows 专有机制")
def test_decisive_loader_fails_without_base_on_path_then_succeeds_after_fix():
    """先证明缺陷真实存在（rc=0xC0000135），再证明修复有效（rc=0）。

    ⚠️ **必须先调用 suppress_loader_dialogs()**：下面第一次 subprocess.run 的
    子进程无控制台（capture_output=True），加载器一旦失败就会在**用户桌面**
    弹出「由于找不到 python312.dll，无法继续执行代码」的 GUI 错误框 —— 这条
    已经真实发生过，作者在跑本测试时被弹过。抑制只压弹框，**不改变退出码**，
    所以本用例的因果证明依然成立（rc 仍能被读到）。
    """
    ppu.suppress_loader_dialogs()
    assert _VENV_PY.exists(), "venv 解释器缺失: %s" % _VENV_PY

    base = _clean_base_env()  # PATH 里故意不含基座 Python312 目录
    probe_code = "import sys; print(sys.prefix)"

    # (1) 缺陷现场：PATH 只有系统目录 -> 加载器找不到 python312.dll
    broken = subprocess.run(
        [str(_VENV_PY), "-c", probe_code],
        env=base,
        capture_output=True,
        timeout=120,
    )
    assert _unsigned(broken.returncode) == _STATUS_DLL_NOT_FOUND, (
        "预期加载器失败 0xC0000135，实际 rc=%r stderr=%r -- 缺陷前提变了，"
        "请重新实测后再改本测试" % (broken.returncode, broken.stderr[-400:])
    )

    # (2) 修复后：build_safe_env 从同一个干净 env 派生 -> 基座目录被前置
    fixed_env = ppu.build_safe_env(base)
    fixed = subprocess.run(
        [str(_VENV_PY), "-c", probe_code],
        env=fixed_env,
        capture_output=True,
        timeout=120,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert fixed.returncode == 0, "rc=%r stderr=%r" % (fixed.returncode, (fixed.stderr or "")[-400:])
    assert _key(fixed.stdout.strip()) == _key(_REPO / "venv"), (
        "sys.prefix 必须仍是本仓库 venv（证明 PATH 前置没有改变解释器身份）: %r"
        % (fixed.stdout,)
    )
