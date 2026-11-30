#!/usr/bin/env python3
"""特征策略配置结构校验（只读，不改任何开关）。

## 为什么需要它

``models/feature_config_v9.json`` 长期被巡检标注为「N 天未刷新」，但它其实是
**人工确认的冻结锚点**：``src/core/features/engineer.py::FeatureConfig.load_config()``
读它，``get_enabled_features()`` 决定训练/推理用哪些特征组（进而决定 171 列契约）。
全仓没有任何自动写者（``save_config`` / ``update_config`` 零调用方），
所以对锚点谈「文件新鲜度」没有判定意义——真正该守的是**内容结构不变量**：

1. 键集必须与代码默认集 ``FeatureConfig.DEFAULT_CONFIG`` 完全一致
   （多键 = ``get_enabled_features()`` 会返回不存在的「幻影组」；
   少键 = 该组在配置缺失回退时静默消失，特征列数无声跌破契约）；
2. 每组必须显式写 ``enabled: bool``
   （缺 ``enabled`` 时 ``get_enabled_features`` 按 ``cfg.get("enabled", True)``
   默认**启用**，属于最容易出事的隐式默认）；
3. 启用组数必须 > 0（0 组 = 训练/推理无特征可生成）；
4. ``deep_learning`` 必须保持关闭（本机 numpy 2.4.4 与 TF 不兼容，禁装 TF）；
5. 窗口/滞后列表必须是正整数且非空（空列表会被 builder 静默跳过）。

本脚本把这些变成可判定的 ``exit 0 / exit 2``，供 22:45 审计与人工排查共用。
纯只读：不写文件、不建目录、不触发训练。

用法::

    venv/Scripts/python.exe scripts/validate_feature_config.py
    venv/Scripts/python.exe scripts/validate_feature_config.py --json
"""

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT / "models"
CONFIG_PATH = MODELS_DIR / "feature_config_v9.json"
ENGINEER_PATH = ROOT / "src" / "core" / "features" / "engineer.py"
# 【大文件拆分 2026-11-30】FeatureConfig 已迁至 feature_support.py；优先扫描新真源。
FEATURE_SUPPORT_PATH = ROOT / "src" / "core" / "features" / "feature_support.py"

# 「必须保持关闭」的特征组 → 原因（违反即 ERROR）
MUST_BE_DISABLED = {
    "deep_learning": "依赖 tensorflow；本机 numpy 2.4.4 与 TF 不兼容，装 TF 会破坏 lightgbm/sklearn/xgboost",
}

# 需要「正整数列表」的键（出现即校验；不出现不报错）
POSITIVE_INT_LIST_KEYS = (
    "windows",
    "lags",
    "hurst_windows",
    "direction_windows",
    "zscore_windows",
    "correlation_windows",
)


def load_default_keys(engineer_path=None):
    """AST 提取 ``FeatureConfig.DEFAULT_CONFIG`` 的键集（不 import 重依赖模块）。

    刻意不用 ``import engineer``：该模块拉 numpy/pandas/lightgbm，在审计子进程里
    额外付几秒导入成本，且会被运行期副作用影响。AST 是纯静态、确定性的。

    返回 ``(keys:list[str] | None, error:str)``。
    """
    path = Path(engineer_path or FEATURE_SUPPORT_PATH)
    try:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    except Exception as e:  # 语法错误由 compile 门负责，这里只降级
        return None, "解析 %s 失败: %s" % (path.name, e)
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef) or node.name != "FeatureConfig":
            continue
        for stmt in node.body:
            if not isinstance(stmt, ast.Assign):
                continue
            targets = [t.id for t in stmt.targets if isinstance(t, ast.Name)]
            if "DEFAULT_CONFIG" not in targets:
                continue
            if not isinstance(stmt.value, ast.Dict):
                return None, "DEFAULT_CONFIG 不是字面量字典，AST 提取不可用"
            keys = [k.value for k in stmt.value.keys if isinstance(k, ast.Constant)]
            return keys, ""
    return None, "未找到 FeatureConfig.DEFAULT_CONFIG"


def validate_feature_config_data(cfg, default_keys=None):
    """校验已解析的配置对象。

    Args:
        cfg: ``json.load`` 结果（dict）。
        default_keys: 代码默认集键列表；None 时自动 AST 提取。

    Returns:
        ``(errors, warnings, infos)`` 三个 list[str]；errors 非空即视为不合格。
    """
    errors, warnings, infos = [], [], []

    if not isinstance(cfg, dict) or not cfg:
        return (["配置根节点必须是**非空** JSON 对象，实际为 %s" % type(cfg).__name__], [], [])

    bad_type = [k for k, v in cfg.items() if not isinstance(v, dict)]
    if bad_type:
        # 非 dict 值会让 FeatureConfig.get_enabled_features() 直接 AttributeError
        errors.append("以下键的值不是对象（会使 get_enabled_features 抛 AttributeError）: %s"
                      % ", ".join(sorted(bad_type)))

    groups = {k: v for k, v in cfg.items() if isinstance(v, dict)}

    missing_enabled = [k for k, v in groups.items() if "enabled" not in v]
    if missing_enabled:
        errors.append("以下组缺 enabled 键（隐式默认=启用，属于最危险的默认）: %s"
                      % ", ".join(sorted(missing_enabled)))

    bad_enabled = [k for k, v in groups.items()
                   if "enabled" in v and not isinstance(v["enabled"], bool)]
    if bad_enabled:
        errors.append("以下组 enabled 不是布尔值: %s" % ", ".join(sorted(bad_enabled)))

    if default_keys is None:
        default_keys, _err = load_default_keys()
    if default_keys:
        unknown = sorted(set(groups) - set(default_keys))
        absent = sorted(set(default_keys) - set(groups))
        if unknown:
            errors.append("存在代码默认集中不存在的组（幻影组，会被当作启用特征传入 builder）: %s"
                          % ", ".join(unknown))
        if absent:
            errors.append("代码默认集中的组在配置里缺失（配置缺失回退时该族特征会静默消失）: %s"
                          % ", ".join(absent))
        if not unknown and not absent:
            infos.append("键集与 DEFAULT_CONFIG 完全一致（%d 组）" % len(default_keys))
    else:
        warnings.append("无法取得 DEFAULT_CONFIG 键集，跳过键集一致性校验（%s）" % _err)

    enabled = sorted(k for k, v in groups.items() if v.get("enabled") is True)
    if not enabled:
        errors.append("启用组数为 0（训练/推理将无特征可生成）")
    else:
        infos.append("启用 %d / 共 %d 组: %s"
                     % (len(enabled), len(groups), ", ".join(enabled)))

    for g, why in MUST_BE_DISABLED.items():
        node = groups.get(g)
        if isinstance(node, dict) and node.get("enabled") is True:
            errors.append("特征组 %s 必须保持关闭：%s" % (g, why))

    for g, node in groups.items():
        for key in POSITIVE_INT_LIST_KEYS:
            seq = node.get(key)
            if seq is None:
                continue
            if not isinstance(seq, list) or not seq:
                warnings.append("%s.%s 不是非空列表: %r" % (g, key, seq))
                continue
            if not all(isinstance(x, int) and not isinstance(x, bool) and x > 0 for x in seq):
                warnings.append("%s.%s 含非正整数元素: %r" % (g, key, seq))
        desc = node.get("description")
        if not isinstance(desc, str) or not desc.strip():
            warnings.append("%s 缺 description（可维护性下降，非功能缺陷）" % g)

    return errors, warnings, infos


def validate_file(path=None, default_keys=None):
    """读取并校验配置文件。返回 ``(errors, warnings, infos)``。"""
    fp = Path(path or CONFIG_PATH)
    if not fp.exists():
        return ([("配置文件不存在: %s（engineer 会回退 DEFAULT_CONFIG，"
                  "特征集可能与 171 列契约失配）" % fp)], [], [])
    try:
        # 编码契约：配置可能被编辑器写成带 BOM，utf-8 会直接 JSONDecodeError
        cfg = json.loads(fp.read_text(encoding="utf-8-sig"))
    except Exception as e:
        return (["JSON 不可解析: %s（%s）" % (fp.name, e)], [], [])
    return validate_feature_config_data(cfg, default_keys=default_keys)


def main(argv=None):
    ap = argparse.ArgumentParser(description="特征策略配置结构校验（只读）")
    ap.add_argument("--path", default=None, help="配置路径，默认 models/feature_config_v9.json")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = ap.parse_args(argv)

    errors, warnings, infos = validate_file(args.path)
    fp = Path(args.path or CONFIG_PATH)

    if args.json:
        print(json.dumps({"path": str(fp), "ok": not errors,
                          "errors": errors, "warnings": warnings,
                          "infos": infos}, ensure_ascii=False, indent=2))
    else:
        print("=" * 70)
        print("【特征策略配置结构校验】 %s" % fp)
        print("=" * 70)
        for i in infos:
            print("  [INFO] %s" % i)
        for w in warnings:
            print("  [WARN] %s" % w)
        for e in errors:
            print("  [ERROR] %s" % e)
        print("-" * 70)
        print("结论: %s（错误 %d / 警告 %d）"
              % ("通过" if not errors else "不合格", len(errors), len(warnings)))

    return 0 if not errors else 2


if __name__ == "__main__":
    sys.exit(main())
