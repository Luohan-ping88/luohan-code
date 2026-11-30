"""今晚 23:01 部署前冒烟：验证生产 pkl 与改动后代码的全链路兼容性。

只做只读/影子计算，绝不写任何生产文件（状态路径全部重定向到 tmp）。
覆盖今晚主链会走到的全部新代码路径：
  ① 生产 pkl 加载（enhanced_predictor，含 O-30 注入块所在模块）
  ② O-30 注入函数（开关 off -> 必须零影响）
  ③ 形态检测 v2（5 族）在真实序列上
  ④ 阻尼收缩权重更新（tmp 状态路径）
  ⑤ selection_bias 库（双报/选择偏差）
  ⑥ OC 双门离线不变量（开关 OFF / 空 effect_data 拦截 / 保守分类；设计 §5.3 阻塞项）

命令行参数（2026-11-14 新增）：
  改造前本脚本**全部是模块级顶层语句**——没有 main()、没有 argparse，于是任何参数
  （包括 --help）都被静默忽略，直接跑完六项检查。现在补上解析，且只做"减法"：
    --only NAME   只跑名字**包含** NAME 的检查项（子串匹配、大小写不敏感；可重复给出）
    --skip NAME   跳过名字**包含** NAME 的检查项（同上；可重复给出）
  --only 与 --skip 互斥，同时给出由 argparse 直接拒绝（退出码 2）。

  ⚠ 为什么必须写死下面三条安全语义（这不是可选项）：
  本脚本是**部署闸门**——退出码 0 才允许 23:01 加载新代码。改造前结尾的逻辑是
  「FAIL 为空 ⇒ 打印 ✅ 全部通过」。一旦加上过滤器而不管这条逻辑，`--only` 写成
  一个不存在的名字就会让六项全部被过滤掉、FAIL 自然为空，于是脚本**在什么都没验证
  的情况下报绿**——这比"参数被静默忽略"危险得多。故：
    1) 过滤后实际执行 0 项 ⇒ 显式 sys.exit(2)，永不报绿；
    2) --only/--skip 的任一关键字若一个检查项都没匹配上 ⇒ sys.exit(2)，并列出全部
       可用检查项名字；名字由 AST 从本文件**真实的 chk() 调用点**提取，不另立静态
       清单（两份字面量必然漂移，那正是本项目刚花两轮消灭的缺陷类型）；
    3) 只执行了一部分时，结尾措辞显式区分「本次只执行 N/6 项」，不把部分验证当成
       整体验证；
    4) 【2026-11-14 F3】部分执行且无失败 ⇒ **退出码 3**（不是 0）。措辞改了而退出码
       不改等于没改：调用方（部署脚本 / CI）看的是退出码，`--only pkl` 只跑 1/6 项
       也会被当成"部署安全"。退出码语义全表：0=全绿、1=有失败、2=参数/自检错误、
       3=部分验证（非整体通过）。
  无参数运行时的行为与退出码与改造前逐字一致——这是第一优先级，比新功能重要。
"""

import argparse
import ast
import pathlib
import sys
import tempfile

# 项目根用 __file__ 相对定位（勿写死 "F:/PL5"：换盘/换机即整脚本失效，且掩盖真实 CWD 假设）
_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
import numpy as np  # noqa: E402

# Windows 控制台默认 GBK：本脚本的 ✅ / ❌ 会抛 UnicodeEncodeError，把"部署前必跑"直接打断
# （2026-10-14 实测：chk() 打印首行即崩，脚本根本没跑到检查项）。保留原编码，
# 只把不可编码字符降级为替换符，确保 6 项检查一定能跑完并给出退出码。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except Exception as _e:
        # [O-84 2026-10-16] 原为 `except Exception: pass` —— 部署闸门脚本里的静默
        # 失败会掩盖环境异常。本处**只补留痕**（走 sys.__stderr__ 且 ascii() 转义，
        # 避免二次编码崩溃）：失败即沿用原编码，行为与退出码语义完全不变。
        try:
            sys.__stderr__.write(
                "[warn] stream.reconfigure failed (keep original encoding): %s\n"
                % ascii(_e)
            )
        except Exception:
            pass

FAIL = []

# ================================================= 命令行参数与检查项过滤（2026-11-14 新增）
# 铁律：本块的任何失败都不得让脚本"静默跑完全部检查"——那正是被修掉的原缺陷。
# 要么按选定范围正常运行，要么带着明确的退出码 2 停下。


def _build_arg_parser() -> argparse.ArgumentParser:
    """构造参数解析器；--only/--skip 互斥。

    Returns:
        已配置好的 ``ArgumentParser``（未 parse，无副作用）。
    """
    parser = argparse.ArgumentParser(
        prog="pre_deploy_smoke.py",
        description=(
            "今晚 23:01 部署前冒烟（只读/影子，不写生产）。"
            "无参数 = 跑全部检查项，行为与引入参数前一致。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--only",
        metavar="NAME",
        action="append",
        default=None,
        help="只跑名字包含 NAME 的检查项（子串匹配、大小写不敏感；可重复给出）",
    )
    group.add_argument(
        "--skip",
        metavar="NAME",
        action="append",
        default=None,
        help="跳过名字包含 NAME 的检查项（子串匹配、大小写不敏感；可重复给出）",
    )
    return parser


def _discover_check_names() -> list[str]:
    """从本文件**真实的 chk() 调用点**提取全部检查项名字（唯一真源，无静态清单）。

    实现说明：用 ``ast`` 解析本文件自身，收集所有 ``chk("<字面量>", fn)`` 调用的第一个
    实参，并按 ``lineno`` 排序（不依赖 ast.walk 的遍历顺序）。

    为什么选这条路径：检查项名字本就硬编码在六次 ``chk()`` 调用里。任何"再维护一份名字
    清单"的做法都会立刻产生第二份真源——`--list` 之所以不实现，正是同一理由。AST 提取
    让"清单"永远恒等于"调用点"，改调用点即自动同步，零维护。

    Returns:
        按调用顺序排列的检查项名字列表。
    """
    src = pathlib.Path(__file__).read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(__file__))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Name) and func.id == "chk"):
            continue
        if not node.args:
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            found.append((getattr(node, "lineno", 0), first.value))
    found.sort(key=lambda item: item[0])
    return [name for _, name in found]


# --help 在这里就由 argparse 打印并 exit(0)：不执行任何检查项（改造前 --help 会跑完六项）
_ARGS = _build_arg_parser().parse_args()
_PLANNED: list[str] = _discover_check_names()
_ALL_CHECK_NAMES: list[str] = []
_EXECUTED: list[str] = []
_SKIPPED: list[str] = []

if not _PLANNED:
    # 自检：调用点解析为空说明脚本结构被改坏（例如六次 chk() 被改成循环）。
    # 此时任何过滤判定都无意义，且"0 项 == 0 项"会伪装成全绿 —— 必须在这里停下。
    print("=" * 84)
    print("❌ 自检失败：未能从 chk() 调用点解析出任何检查项名字（脚本结构被改动？）")
    print("→ 未执行任何检查项 ⇒ 无法判定部署安全（退出码 2）")
    print("=" * 84)
    sys.exit(2)


def _matches(patterns: list[str] | None, name: str) -> bool:
    """子串匹配（大小写不敏感）。

    Args:
        patterns: 关键字列表；``None`` / 空列表 ⇒ 不匹配任何项。
        name: 检查项名字。

    Returns:
        任一关键字是 ``name`` 的大小写不敏感子串 ⇒ True。
    """
    if not patterns:
        return False
    lowered = name.lower()
    return any(str(p).lower() in lowered for p in patterns)


def _selected(name: str) -> bool:
    """本轮是否应当执行该检查项。

    Args:
        name: 检查项名字。

    Returns:
        True ⇒ 执行；False ⇒ 打印"未选中"并跳过。**无参数时恒为 True**（改造前行为）。
    """
    if _ARGS.only:
        return _matches(_ARGS.only, name)
    if _ARGS.skip:
        return not _matches(_ARGS.skip, name)
    return True


def _abort_if_unmatched(flag: str, patterns: list[str]) -> None:
    """【安全语义 2】任一关键字一个检查项都没匹配上 ⇒ 打印全部可用名字后 exit(2)。

    逐个关键字判定（而非"整体命中率>0"）：`--only pkl --only 打错的名字` 里的错字必须
    单独暴露，否则错字会被前一个正确关键字掩盖，退化成静默少跑。

    Args:
        flag: 触发本次校验的参数名（``--only`` / ``--skip``，仅用于报错文案）。
        patterns: 该参数收到的全部关键字。
    """
    unmatched = [p for p in patterns if not any(_matches([p], n) for n in _PLANNED)]
    if not unmatched:
        return
    print("=" * 84)
    print(f"❌ 参数错误：{flag} 的以下关键字未匹配到任何检查项：{unmatched}")
    print(f"   可用检查项共 {len(_PLANNED)} 项（顺序即执行顺序，派生自 chk() 调用点）：")
    for idx, nm in enumerate(_PLANNED, 1):
        print(f"     {idx}. {nm}")
    print("→ 未执行任何检查项 ⇒ 无法判定部署安全（退出码 2）")
    print("=" * 84)
    sys.exit(2)


_abort_if_unmatched("--only", _ARGS.only or [])
_abort_if_unmatched("--skip", _ARGS.skip or [])


def chk(name, fn):
    """执行单项检查（签名与返回语义与改造前完全一致）。

    过滤只决定"是否调用 fn"，**不改变任何判定逻辑**：成功仍 ``return r``，失败仍
    捕获异常、记入 ``FAIL`` 并 ``return None``。

    Args:
        name: 检查项名字（同时用于 --only/--skip 的子串匹配）。
        fn: 无参可调用对象。

    Returns:
        ``fn()`` 的返回值；被过滤或失败时返回 ``None``。
    """
    _ALL_CHECK_NAMES.append(name)
    if not _selected(name):
        _SKIPPED.append(name)
        print(f"  [skip] {name}  -> 未选中，未执行")
        return None
    _EXECUTED.append(name)
    try:
        r = fn()
        print(f"  ✅ {name}" + (f"  -> {r}" if r is not None else ""))
        return r
    except Exception as exc:
        print(f"  ❌ {name}  -> {type(exc).__name__}: {exc}")
        FAIL.append((name, f"{type(exc).__name__}: {exc}"))
        return None


print("=" * 84)
print("今晚 23:01 部署前冒烟（只读/影子，不写生产）")
print("=" * 84)

# ① 生产 pkl 加载
print("\n① 生产 pkl 加载")


def load_pkl():
    """用生产自己的加载路径（ModelVersionManager / 类方法）只读打开，不触发 save。"""
    p = _ROOT / "models" / "enhanced_predictor_v10.pkl"
    if not p.exists():
        return f"pkl 不存在（跳过）: {p}"
    # 模块可导入 + 主类存在，是今晚 import 链的最小保证
    from src.core.models import enhanced_predictor as ep_mod

    assert hasattr(ep_mod, "EnhancedPL5Predictor"), "主类缺失"
    # 用生产 RestrictedUnpickler 只读解析，验证 pkl 与当前代码契约兼容
    from src.core.utils.safe_pickle import safe_pickle_load

    state = safe_pickle_load(p)
    n = len(state) if hasattr(state, "__len__") else "?"
    return f"主类 OK；pkl 只读解析成功，state 键数 {n}"


chk("enhanced_predictor_v10.pkl 兼容", load_pkl)

# ② O-30 注入：开关 off 必须零影响
print("\n② O-30 注入（默认必须零影响）")


def o30_off():
    import src.core.models.enhanced_predictor as ep

    assert ep.O30_PATTERN_INJECT_ENABLED is False, "开关必须为 False"
    p = np.ones(10) / 10.0
    out, applied = ep._o30_apply_pattern_injection(p, [3, 7])
    assert applied is False, "开关关闭时不得注入"
    assert np.allclose(out, p), "开关关闭时数值不得变化"
    return "开关 False，零注入、零数值影响"


chk("O-30 注入零影响", o30_off)

# ③ 形态检测 v2（真实序列）
print("\n③ 形态检测 v2（真实历史序列）")


def pattern_v2():
    from src.core.analysis.pattern_exhaustion import detect_pattern_exhaustion

    digits = {p: [] for p in ["wan", "qian", "bai", "shi", "ge"]}
    for line in (_ROOT / "data" / "raw" / "pl5_history.txt").open(
        encoding="utf-8", errors="replace"
    ):
        parts = line.split()
        if len(parts) < 7:
            continue
        try:
            vals = [int(parts[i]) for i in range(2, 7)]
        except ValueError:
            continue
        for p, v in zip(["wan", "qian", "bai", "shi", "ge"], vals):
            digits[p].append(v)
    seq = digits["wan"][-200:]
    tail = seq[-10:]
    from collections import Counter

    c = Counter(tail)
    over = sorted(d for d, n in c.items() if n > len(tail) / 10 + 0.5)
    r = detect_pattern_exhaustion(seq, over, 10)
    assert set(r) >= {"exhausted", "exhausted_digits", "kind"}
    return f"over={over} -> exhausted={r['exhausted']} kind={r.get('kind')}"


chk("detect_pattern_exhaustion v2", pattern_v2)

# ④ 阻尼收缩（tmp 状态路径）
print("\n④ 阻尼收缩权重更新（tmp 状态，不碰生产）")


def regret():
    from src.core.models import online_regret_weights as rw

    tmp = pathlib.Path(tempfile.mkdtemp())
    orig = rw.STATE_PATH
    try:
        rw.STATE_PATH = tmp / "regret_weights.json"
        r = rw.update_from_archive(
            _ROOT / "data" / "archive" / "prediction_archive.json"
        )
        w = r["weights"]
        assert abs(sum(w.values()) - 1.0) < 1e-6, "权重必须归一化"
        assert r["meta"]["baseline_mode"] == "mean", "基线必须为 mean"
        assert abs(r["meta"]["shrink"] - 0.30) < 1e-9, "收缩必须为 0.30"
        ref, best = r["meta"]["ref_rate"], r["meta"]["best_rate"]
        assert ref <= best + 1e-9, "均值基线不得高于 max 基线"
        return (f"sum=1.0, baseline={r['meta']['baseline_mode']}, "
                f"shrink={r['meta']['shrink']}, ref={ref} <= best={best}")
    finally:
        rw.STATE_PATH = orig


chk("update_from_archive 阻尼收缩", regret)

# ⑤ selection_bias 库
print("\n⑤ selection_bias 库")


def bias_lib():
    from src.core.self_learn_guidance.selection_bias import (
        dual_report,
        e_max_normal,
        estimate_selection_bias,
    )

    assert abs(e_max_normal(6) - 1.2672) < 1e-3
    b = estimate_selection_bias(0.0327, 6)
    assert abs(b * 100 - 4.14) < 0.1
    dr = dual_report({"mean_diff": 0.0169, "se": 0.0317},
                     {"mean_diff": -0.0167, "se": 0.05}, m=5)
    assert dr["sign_flip"] is True
    return f"E[max6]={e_max_normal(6):.4f}, 偏差={b*100:.2f}pp, 符号翻转识别 OK"


chk("selection_bias", bias_lib)

# ⑥ OC 双门离线不变量（设计 §5.3 部署前阻塞项；只读 + tmp，绝不碰生产）
print("\n⑥ OC 双门离线不变量（ADR-01）")


def oc_double_gate():
    from src.core.observability import oc_control

    # (a) 【ADR-05 修订 2026-11-07 客户令打通】真实 apply 开关改为 env 驱动默认开
    #     （OC_APPLY_ENABLED=0 熔断）。不变量改为锁「开关是 bool 且随 env 熔断语义」；
    #     「禁静默改预测」由 (c)+(d) 与「写回只追加台账、不碰生产产物」保证。
    assert isinstance(oc_control.OC_APPLY_ENABLED, bool), "OC_APPLY_ENABLED 必须是 bool"
    import os as _os

    _saved = _os.environ.get("OC_APPLY_ENABLED")
    try:
        _os.environ["OC_APPLY_ENABLED"] = "0"
        assert oc_control._apply_switch_from_env() is False, "env=0 必须熔断"
        _os.environ["OC_APPLY_ENABLED"] = "1"
        assert oc_control._apply_switch_from_env() is True, "env=1 必须开启"
    finally:
        if _saved is None:
            _os.environ.pop("OC_APPLY_ENABLED", None)
        else:
            _os.environ["OC_APPLY_ENABLED"] = _saved
    # (b) 闭式可达性：门一 MDE 有限且 < SEA(0.02 的 10 倍量级上限)，防分辨率地板死门
    mde1 = oc_control._gate1_mde(59.0)
    assert mde1 is not None and 0.0 < mde1 < 0.20, f"门一闭式 MDE 异常: {mde1}"
    # (c) 空 effect_data 走真门 ⇒ 不通过、零回写、不落台账
    tmp = pathlib.Path(tempfile.mkdtemp())
    empty = oc_control.apply_promotion(
        actuator="regime", effect_data={}, repo_root=tmp, apply_enabled=False
    )
    assert empty["double_gate_passed"] is False, "空 effect_data 不得通过双门"
    assert empty["applied"] is False, "空 effect_data 不得写回"
    assert not (tmp / "logs" / "oc_promotion_ledger.jsonl").exists(), "不得留下台账"
    # (d) §F 桥接：样本不足恒不得判 NO_ACTIONABLE_EDGE（保守优先）
    c = oc_control._classify("BELOW_GATE", 0.001, 0.02, insufficient_sample=True)
    assert c == "INCONCLUSIVE_LOW_POWER", f"保守分类错误: {c}"
    return f"开关 env 熔断语义 OK；门一 MDE(59)={mde1:.4f}；空数据拦截；保守分类 OK"


chk("OC 双门离线不变量", oc_double_gate)

print("\n" + "=" * 84)

# 【安全语义 1】过滤后 0 项被执行 ⇒ 绝不能报绿。
# 否则 `--skip <能匹配全部 6 项的关键字>` 会让 FAIL 为空，脚本在什么都没验证的情况下
# 打印"可安全加载新代码" —— 部署闸门级别的假绿，比原缺陷（参数被忽略）严重得多。
_TOTAL = len(_PLANNED)
if not _EXECUTED:
    print("❌ 未执行任何检查项 ⇒ 无法判定部署安全（本闸门不报绿）")
    print(f"   本轮 --only/--skip 过滤掉了全部 {_TOTAL} 项检查：")
    for idx, nm in enumerate(_PLANNED, 1):
        print(f"     {idx}. {nm}")
    print("→ 请显式指定至少一项检查后重跑；退出码 2")
    sys.exit(2)

if FAIL:
    print(f"❌ 部署前冒烟失败 {len(FAIL)} 项：")
    for n, e in FAIL:
        print(f"   - {n}: {e}")
    print("→ 今晚 23:01 前必须修复")
    sys.exit(1)

if len(_EXECUTED) == _TOTAL:
    # 全跑且全绿：文案与改造前逐字一致（下游可能按此文本判定）
    print("✅ 全部通过：今晚 23:01 可安全加载新代码")
else:
    # 【安全语义 3】部分执行不得冒充整体验证
    print(
        f"✅ 部分通过：本次只执行 {len(_EXECUTED)}/{_TOTAL} 项，"
        f"未选中 {len(_SKIPPED)} 项：{'、'.join(_SKIPPED)}"
    )
    print("   ⚠ 未选中项未参与判定：部分验证 ≠ 整体验证，不得据此声明可安全加载新代码")
    # 【安全语义 4·2026-11-14 F3】退出码必须跟上措辞。
    # 缺陷形态：措辞已经改成"部分通过"，但退出码仍是 0 —— 而本脚本是**部署闸门**，
    # 调用方（部署脚本 / CI）判定依据是退出码而非中文文案。于是 `--only pkl`
    # 只跑了 1/6 项也会被当成"部署安全"。故部分执行 ⇒ 退出码 3（区别于
    # 全绿 0 / 失败 1 / 参数或自检错误 2），并在输出里写明这个码的含义。
    print()
    print("=" * 84)
    print(
        f"⚠ 退出码 3 = 部分验证（{len(_EXECUTED)}/{_TOTAL} 项），非整体通过；"
        "需要整体结论请不带参数重跑"
    )
    print("=" * 84)
    sys.exit(3)
print("=" * 84)
