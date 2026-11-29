#!/usr/bin/env python3
"""
契约锁验证脚本 (validate_contract_lock.py)
=========================================
验证 extract_all_features(honor_contract=True) 重建出的「特征维度」== 契约(171列):
  - 特征列集合 == 契约
  - 特征列顺序 == 契约
  - 契约列无缺失、特征维度无多余列

【2026-08-31 语义修正·训练期 KeyError: 'bai'】
原断言「列数==171 且 无基础/真值列」是错的：它把「裁掉基础列」当成修复目标，
而生产契约实际要求「特征列 + 非特征/结构列」一起返回，因为:
  - EnhancedPL5Predictor.fit -> _fit_position_models 需 df[wan/qian/bai/shi/ge] 取 y
  - fit 需 df["period"] 记录 trained_period
  - _ensure_feature_consistency / _select_features 均以 base_cols 形式保留并透传
契约锁裁掉这些列 -> 8/30 周期训练全位置 KeyError 失败。故本脚本改为:
  特征维度必须严格 == 契约；基础/结构列必须被保留(而非被裁)。

同时对照 honor_contract=False(默认/探索) 行为, 证明原始 171->178 漂移确实存在。

用法:
  python scripts/validate_contract_lock.py              # 全量数据(需充足内存, 建议 >1GB free)
  python scripts/validate_contract_lock.py --rows 500   # 小切片(轻量, 仅验证列名可达性)

注意: 本脚本只读 latest.json 与 pl5_processed.csv, 不会写 latest.json。
      但 extract_all_features 内部仍会写 models/feature_importance_v9_*.pkl、
      特征缓存与 models/structural_break_state.json(原文"只读"表述不准确, 已更正),
      故建议在没有生产日循环运行时执行, 以免与运行进程争用同一批产物文件。
"""
import argparse
import json
import os
import sys

import pandas as pd

# 让脚本可在项目根目录直接运行
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BASIC_COLS = ["period", "date", "full_number", "wan", "qian", "bai", "shi", "ge"]


def load_contract():
    lv_path = os.path.join("models", "feature_versions", "latest.json")
    with open(lv_path, "r", encoding="utf-8") as f:
        lv = json.load(f)
    cols = lv.get("feature_cols") or []
    return cols, lv.get("version_id"), lv.get("feature_hash")


def build_engineer():
    from src.core.features.engineer import FeatureEngineer

    return FeatureEngineer(enable_parallel=False)


def load_purge():
    """R8 遗漏池 ride-along 列净化（契约单一真源，与生产登记/锁定/训练同源）。"""
    from src.core.features.engineer import purge_ridealong_from_contract

    return purge_ridealong_from_contract


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=0, help="仅取尾部 N 行(0=全量)")
    args = ap.parse_args()

    contract_cols, vid, vhash = load_contract()
    print(f"契约 version_id={vid} hash={vhash} feature_count={len(contract_cols)}")

    csv_path = os.path.join("data", "processed", "pl5_processed.csv")
    df = pd.read_csv(csv_path)
    if args.rows and args.rows > 0:
        df = df.tail(args.rows).reset_index(drop=True)
        print(f"使用尾部 {len(df)} 行 (轻量模式)")
    else:
        print(f"使用全量 {len(df)} 行")

    eng = build_engineer()

    print("\n--- honor_contract=False (默认/探索, 对照) ---")
    df_default = eng.extract_all_features(df.copy(), honor_contract=False)
    d_cols = list(df_default.columns)
    d_basic = [c for c in BASIC_COLS if c in d_cols]
    print(f"  默认输出列数 = {len(d_cols)} | 含基础列 = {d_basic}")
    print(f"  列集合 == 契约 : {set(d_cols) == set(contract_cols)}")
    print(f"  列顺序 == 契约 : {d_cols == contract_cols}")

    print("\n--- honor_contract=True (生产, 契约锁) ---")
    df_fixed = eng.extract_all_features(df.copy(), honor_contract=True)
    f_cols = list(df_fixed.columns)
    f_basic = [c for c in BASIC_COLS if c in f_cols]
    # 调用方实际使用的 feature_cols：显式排除基础/结构列(见 auto_scheduler_v8.py)
    f_feat = [c for c in f_cols if c not in BASIC_COLS]
    # 【2026-10-08 复检修复·O-48】R8 上线后，extract_all_features 会在契约之外追加
    # 15 个「遗漏候选池」列（只加不改纪律下的候选池，非契约列），生产侧一律经
    # engineer.purge_ridealong_from_contract() 净化后再登记/锁定/训练。
    # 本校验原先直接比对未净化列 ⇒ 自 10-05 起连续 3 轮恒定 FAIL(rc=1) 假失败，
    # 既淹没真实漂移告警，也让「契约锁严格校验」长期处于红灯。
    # 修复：与生产共用同一真源净化后再比对；契约侧若出现 ride-along 列
    # （= 10-06 事故签名：171→186 被登记进 latest.json）仍判 FAIL。
    _purge = load_purge()
    f_feat_p, f_ride = _purge(f_feat)
    c_cols_p, c_ride = _purge(contract_cols)
    print(f"  输出总列数 = {len(f_cols)} | 原始特征列 = {len(f_feat)} | 保留结构列 = {f_basic}")
    print(f"  [R8净化] 剔除契约外 ride-along 列 = {len(f_ride)}"
          f"{' (' + ', '.join(f_ride[:3]) + ' ...)' if f_ride else ''}")
    print(f"  净化后特征列 = {len(f_feat_p)} | 契约侧含 ride-along = {len(c_ride)} {c_ride[:3]}")
    f_feat = f_feat_p
    contract_cols = c_cols_p
    missing = [c for c in contract_cols if c not in f_cols]
    extra = [c for c in f_feat if c not in contract_cols]
    print(f"  特征列数 == {len(contract_cols)}  : {len(f_feat) == len(contract_cols)}")
    print(f"  特征列集合 == 契约: {set(f_feat) == set(contract_cols)}")
    print(f"  特征列顺序 == 契约: {f_feat == contract_cols}")
    print(f"  契约列缺失        : {len(missing)} {missing[:5]}")
    print(f"  特征维度多余列    : {len(extra)} {extra[:5]}")

    # 【2026-08-31 新增】训练就绪回归护栏：fit -> _fit_position_models 需 df[pos] 取 y
    need_pos = ["wan", "qian", "bai", "shi", "ge"]
    pos_missing = [p for p in need_pos if p not in f_cols]
    pos_ok = not pos_missing
    print(f"  训练就绪(五位置目标列可取): {pos_ok} 缺失={pos_missing}")
    print(f"  period 可取(记录 trained_period): {'period' in f_cols}")

    ok = (
        f_feat == contract_cols
        and len(missing) == 0
        and len(extra) == 0
        and pos_ok
        and len(c_ride) == 0  # 契约登记侧出现 ride-along = 10-06 事故签名，必须 FAIL
    )
    print("\n" + (f"RESULT: PASS —— 特征维度严格 == 契约 {len(contract_cols)} 列"
                   "(顺序一致, 无缺失/无多余), 且五位置目标列可取"
                   if ok else
                   "RESULT: FAIL —— 契约锁输出不符合生产契约, 见上方明细"))

    # 同时打印默认路径的漂移量, 作为对照证据
    d_missing = [c for c in contract_cols if c not in d_cols]
    print(f"[对照] 默认路径契约列缺失 = {len(d_missing)} (证明 171->178 漂移在默认路径存在)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
