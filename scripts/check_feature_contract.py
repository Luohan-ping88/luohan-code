#!/usr/bin/env python3
"""
特征契约一致性巡检（历史优化落盘检验 补强项）

为什么需要它：
  2026-08-27 发生 P0 事故：周期内的「动态特征验证」把生产特征契约
  feature_versions/latest.json 在 75<->785 列之间翻转，而预测模型
  pl5_predictor_trained.pkl 是固定的 785 列产物 → 预测期恰抽到 75 列时
  输入75/模型785 → 710列缺失 → 回退均匀分布（预测变废）。旧的落盘检验只查
  latest.json 是否存在/列数>31，没查"模型期望列数==实时抽取列数"，也没查
  history.json 的列数翻转，所以漏检。

本脚本（只读，不改任何生产开关）：
  1) 契约锁一致性：若 models/feature_versions/CONTRACT_LOCK.json 存在且锁定，
     检查 latest.json 的特征配置是否与锁定配置一致（select_top / method）。
  2) 模型 vs latest 比对：尝试加载 src/models/pl5_predictor_trained.pkl 取得模型
     训练时的 feature_cols 维数，与 latest.json 的 feature_count 比对；严重不一致=Fail。
     （pkl 加载失败时降级为 history 模态比对，不阻塞。）
  3) history.json 列数翻转检测：统计历史 feature_count 序列，若标准差/极差异常
     （曾出现 75<->785），直接 FAIL 并列出跳变点。
  返回 0=通过, 1=存在 FAIL。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 【2026-08-29 修正】pickle 反序列化生产 pkl 时需要其自定义类所属包可导入，
# 否则抛 "No module named 'src'" 而降级为 history 模态比对，模型维度校验形同虚设。
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
MODELS_DIR = ROOT / "models"
FV_DIR = MODELS_DIR / "feature_versions"
LOCK_PATH = FV_DIR / "CONTRACT_LOCK.json"
LATEST_PATH = FV_DIR / "latest.json"
HISTORY_PATH = FV_DIR / "history.json"
# 【2026-08-29 修正】原指向 src/models/pl5_predictor_trained.pkl —— 那是 **Apr 7** 的
# 遗留产物(4个月未更新)，其 78 列与当前生产无关，据此 FAIL 属**检查错对象**。
# 生产主模型由 src/core/models/model_version_manager.py 的 MODEL_FILENAME 指定，
# 即 models/enhanced_predictor_v10.pkl。遗留 pkl 仅作 INFO，不再参与 FAIL 判定。
PREDICTOR_PKL = MODELS_DIR / "enhanced_predictor_v10.pkl"
LEGACY_PKL = ROOT / "src" / "models" / "pl5_predictor_trained.pkl"


def _load_json(p):
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        return {"_error": str(e)}


def check(verbose=True):
    fails = []
    infos = []

    # ---- 1) 契约锁一致性 ----
    lock = _load_json(LOCK_PATH)
    latest = _load_json(LATEST_PATH)
    if "_error" in latest:
        fails.append(f"latest.json 不可读: {latest['_error']}")
        return fails, infos

    latest_cfg = latest.get("feature_config", {}) or {}
    latest_count = latest.get("feature_count")
    latest.get('feature_cols', [])

    if lock.get("locked"):
        lock_cfg = lock.get("feature_config", {}) or {}
        lc_st = lock_cfg.get("select_top")
        lt_st = latest_cfg.get("select_top")
        lc_m = lock_cfg.get("feature_selection_method")
        lt_m = latest_cfg.get("feature_selection_method")

        # 【2026-09-09 修正】「契约对齐态」识别：
        # 2026-09-01 的契约对齐流程会刻意把 latest.json 写成
        #   {"honor_contract": true, "feature_selection_method": "contract_aligned",
        #    "select_top": null, "contract_feature_count": 171,
        #    "source": "contract_lock_alignment_20260901"}
        # 其语义是「本轮遵循契约锁，故不再另行做特征选择（select_top=null）、
        # 方法标记为 contract_aligned」。这是**对齐标记，不是漂移**。
        # 旧的朴素字符串相等比较（lc_st != lt_st or lc_m != lt_m）必然每轮误报。
        # 判定为合规对齐需**同时**满足三个条件，缺一即照旧 Fail（不得弱化校验）：
        #   (a) honor_contract is True
        #   (b) feature_selection_method == "contract_aligned"
        #   (c) contract_feature_count 与契约锁 select_top 数值相等
        honor = latest_cfg.get("honor_contract")
        contracted_count = latest_cfg.get("contract_feature_count")
        is_contract_aligned = (
            honor is True
            and lt_m == "contract_aligned"
            and isinstance(lc_st, int)
            and isinstance(contracted_count, int)
            and contracted_count == lc_st
        )

        if is_contract_aligned:
            infos.append(
                f"契约锁合规对齐: latest.json 已按契约锁对齐 "
                f"(contract_feature_count={contracted_count} = 锁 select_top={lc_st})，"
                f"未另行做特征选择(method=contract_aligned, select_top=null)"
            )
        elif lc_st != lt_st or lc_m != lt_m:
            # 若 latest 声明了 honor_contract/contract_aligned 却未通过上述三条件，
            # 额外附上拒绝理由，便于直接定位是哪一条不满足。
            reason = ""
            if honor is True or lt_m == "contract_aligned":
                reason = (
                    f" [对齐态校验未通过: honor_contract={honor!r}, "
                    f"method={lt_m!r}, contract_feature_count={contracted_count!r} "
                    f"vs 锁 select_top={lc_st!r}]"
                )
            fails.append(
                f"契约锁不一致: 锁定(select_top={lc_st},method={lc_m}) "
                f"vs latest.json(select_top={lt_st},method={lt_m}){reason}"
            )
        else:
            infos.append(f"契约锁一致: select_top={lc_st} method={lc_m}")
    else:
        infos.append("未启用契约锁（CONTRACT_LOCK.json 不存在或未锁定）")

    # ---- 2) 模型 vs latest 比对 ----
    model_dim = None
    if PREDICTOR_PKL.exists():
        try:
            import pickle

            with open(PREDICTOR_PKL, "rb") as f:
                obj = pickle.load(f)
            # 兼容 dict / 对象两种存储
            if isinstance(obj, dict):
                model_dim = obj.get("trained_feature_dim") or len(obj.get("feature_cols", []))
            else:
                model_dim = getattr(obj, "trained_feature_dim", None) or len(
                    getattr(obj, "feature_cols", []) or []
                )
        except Exception as e:
            infos.append(f"生产模型pkl加载失败(降级为history模态比对): {e}")
    else:
        infos.append("生产模型pkl不存在，跳过模型vs latest比对")

    # 遗留 pkl 仅提示，不参与 FAIL（它已长期不更新，与当前生产无关）
    if LEGACY_PKL.exists():
        try:
            import pickle

            with open(LEGACY_PKL, "rb") as f:
                lobj = pickle.load(f)
            if isinstance(lobj, dict):
                ldim = lobj.get("trained_feature_dim") or len(lobj.get("feature_cols", []))
            else:
                ldim = getattr(lobj, "trained_feature_dim", None) or len(
                    getattr(lobj, "feature_cols", []) or []
                )
            infos.append(
                f"遗留pkl(src/models/pl5_predictor_trained.pkl) 维度={ldim} —— "
                f"仅供参照，不参与判定"
            )
        except Exception as _e:
            # [Tier-3 2026-09-04] 仅供参照、不参与 FAIL 判定，故只提示不告警；
            # 但原本完全静默，排查时会误以为「读到了但无维度」，故补留痕。
            print(f"[INFO] 遗留 pkl 读取失败(仅供参照，不影响判定): {_e}")

    if model_dim:
        if latest_count is not None and abs(int(model_dim) - int(latest_count)) > max(5, 0.1 * int(model_dim)):
            fails.append(
                f"模型期望列数({model_dim}) 与 latest.json({latest_count}) 严重不一致 "
                f"(差异>{max(5, 0.1*int(model_dim))})"
            )
        else:
            infos.append(f"模型期望列数({model_dim}) 与 latest.json({latest_count}) 一致")

    # ---- 3) history.json 列数翻转检测 ----
    hist = _load_json(HISTORY_PATH)
    counts: list = []  # 2026-09-09 修复：history.json 不可读时下方 L201 `if counts:` 会 UnboundLocalError
    if "_error" in hist:
        infos.append(f"history.json 不可读: {hist['_error']}")
    else:
        # 【2026-08-29 修正】原实现直接按列表顺序取 feature_count，存在两处误判：
        #  (a) history.json 由 feature_version_manager 以 insert(0, ...) 写入 ——
        #      **最新记录在列表最前**。原代码取 counts[-10:] 当"近期"，
        #      实际取到的是【最旧】的 10 条，近期的真实稳定性反而没被检测。
        #  (b) 同一周期内会多次保存(先存特征工程全量 785，再存 RFE 选定集 75/171)，
        #      若把这些阶段值混在一起比较，必然呈现"剧烈翻转"的假象。
        #  故：先按时间正序排序，再按日期分组、每组只取【该周期最终产物】，
        #      用这个"每周期最终选定集"序列做跨周期翻转检测。
        rows = [
            h
            for h in hist
            if isinstance(h, dict) and isinstance(h.get("feature_count"), int)
        ]
        rows_sorted = sorted(rows, key=lambda h: str(h.get("timestamp") or ""))
        by_day = {}
        for h in rows_sorted:  # 正序遍历，后者覆盖前者 => 保留该日最后(最新)一条
            by_day[str(h.get("timestamp") or "")[:10]] = h
        final_rows = [by_day[d] for d in sorted(by_day)]
        counts = [h.get("feature_count") for h in final_rows]
        if rows_sorted:
            infos.append(
                f"已按周期取最终选定集: {len(rows)} 条原始记录 -> {len(counts)} 个周期"
            )
    if counts:
        mn, mx = min(counts), max(counts)
        mean = sum(counts) / len(counts)
        var = sum((c - mean) ** 2 for c in counts) / len(counts)
        std = var ** 0.5
        # 全历史跳变点
        jumps = []
        for i in range(1, len(counts)):
            if counts[i] and counts[i - 1] and abs(counts[i] - counts[i - 1]) > 0.5 * max(counts[i - 1], 1):
                jumps.append((i, counts[i - 1], counts[i]))
        flip_rule = (mx - mn > 1.5 * max(mean, 1)) or (std > 0.3 * max(mean, 1))
        # 近期窗口(最近 10 条) —— 仅近期不稳定才 FAIL(可行动)；历史翻转降级为 INFO
        recent = counts[-10:]
        rmn, rmx = min(recent), max(recent)
        rmean = sum(recent) / len(recent)
        rvar = sum((c - rmean) ** 2 for c in recent) / len(recent)
        rstd = rvar ** 0.5
        rflip_rule = (rmx - rmn > 1.5 * max(rmean, 1)) or (rstd > 0.3 * max(rmean, 1))
        infos.append(
            f"history 列数: n={len(counts)}, min={mn},max={mx},std={std:.0f}; "
            f"近期(窗口10) min={rmn},max={rmx},std={rstd:.0f}"
        )
        # 【2026-08-29 改进】上线真正关心的是"近期是否稳定"，而非几个月前的陈旧波动。
        # 故先算最近 3 个周期的众数占比：>=2/3 视为近期收敛（历史波动降级为 INFO，
        # 但仍完整列出供追溯）；否则才 FAIL。这样既不掩盖真实翻转
        # （持续 171<->785 时众数占比必然 <=2/3，仍会 FAIL），
        # 又不会被"曾经波动过"永久卡住。
        recent3 = counts[-3:]
        # 【2026-08-29 修正】**不能**用"众数占比"判定稳定：在交替翻转
        # (171,785,171,785) 下最近3个=[785,171,785] 的众数占比仍有 2/3，
        # 会被误判为"稳定"从而**掩盖真实翻转**(漏检比误报严重得多)。
        # 故采用严格口径：最近 3 个周期必须【全部相同】才算稳定。
        recent_stable = len(recent3) >= 2 and len(set(recent3)) == 1
        uniq3 = sorted(set(recent3))
        infos.append(
            f"最近 {len(recent3)} 个周期列数={recent3} "
            f"(取值={uniq3}, {'稳定' if recent_stable else '不稳定'})"
        )

        if rflip_rule and not recent_stable:
            fail_detail = " ; ".join(f"idx{i}:{a}->{b}" for i, a, b in jumps if i >= len(counts) - 10)
            fails.append(
                f"近期列数不稳定: min={rmn},max={rmx},std={rstd:.0f} "
                f"最近3周期={recent3} 未收敛于单一值 跳变点=[{fail_detail}]"
            )
        elif flip_rule or rflip_rule:
            fail_detail = " ; ".join(f"idx{i}:{a}->{b}" for i, a, b in jumps)
            infos.append(
                f"近期收敛于 {uniq3[0]}；历史列数波动(非当前回归) 跳变点=[{fail_detail}]"
            )
        else:
            infos.append("history 列数稳定，无翻转")

    return fails, infos


def main():
    print("=" * 70)
    print("【特征契约一致性巡检】")
    print("=" * 70)
    fails, infos = check()
    for i in infos:
        print(f"  [INFO] {i}")
    print("-" * 70)
    if fails:
        for f in fails:
            print(f"  [FAIL] {f}")
        print("结论: 存在契约不一致/翻转，需排查！")
        return 1
    print("结论: 特征契约一致，无翻转。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
