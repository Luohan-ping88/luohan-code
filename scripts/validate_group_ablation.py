"""Stage 0 特征组消融影子度量 —— 隔离验证（不触碰生产模型/数据落盘路径）

用合成特征 + 可控假模型验证【真实生产函数】：
  V1 模块可导入、常量与 kill switch 正常
  V2 组→列映射构建（含缓存命中）
  V3 轮转选择覆盖性（多轮后覆盖全部组且不重复过头）
  V4 对齐正确性：用「只依赖已知列」的假模型，验证 X[i] → y[i+1] 的配对判定
  V5 消融有效性：让模型强依赖某组列 → 消融该组 delta 显著 > 0；消融无关组 delta ≈ 0
  V6 护栏：kill switch / 时间预算 / 输出结构完整（含方法学说明与免责标注）
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(f"{name} {detail}")
    print(f"  [{'PASS' if cond else 'FAIL'}] {name} {detail}")


import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

print("== V1 模块导入与开关 ==")
import src.core.features.group_ablation as ga  # noqa: E402

check("模块导入成功", hasattr(ga, "run_group_ablation"))
check("输出落盘路径在 logs/", ga.OUTPUT_PATH.parent.name == "logs", str(ga.OUTPUT_PATH))
os.environ["PL5_FG_ABLATION"] = "0"
check("kill switch 关闭生效", ga._enabled() is False)
os.environ["PL5_FG_ABLATION"] = "1"
check("kill switch 开启生效", ga._enabled() is True)

print("== V2 组→列映射与缓存 ==")


class _FakeEngineer:
    """假 engineer：组 A 产出 a_* 列，组 B 产出 b_* 列。"""

    class _Cfg:
        def get_enabled_features(self):
            return ["groupA", "groupB"]

    def __init__(self):
        self.config = self._Cfg()

    def _compute_feature_group(self, df, gname):
        out = df.copy()
        if gname == "groupA":
            for i in range(3):
                out[f"a_{i}"] = 1.0
        elif gname == "groupB":
            for i in range(2):
                out[f"b_{i}"] = 2.0
        return out


tmp = Path(tempfile.mkdtemp(prefix="pl5_ablation_verify_"))
try:
    orig_logs = ga._LOGS_DIR
    ga._LOGS_DIR = tmp  # 重定向落盘，绝不污染生产
    ga.OUTPUT_PATH = tmp / "feature_group_ablation.json"

    eng = _FakeEngineer()
    sample = pd.DataFrame({"period": range(10)})
    m = ga.build_group_column_map(eng, sample)
    check("groupA 映射", m.get("groupA") == ["a_0", "a_1", "a_2"], str(m.get("groupA")))
    check("groupB 映射", m.get("groupB") == ["b_0", "b_1"], str(m.get("groupB")))

    feat_cols = ["a_0", "a_1", "a_2", "b_0", "b_1"]
    # 映射须基于【原始数据】(未含组列)；传已抽特征的矩阵会因无"新增列"而得到空映射
    raw = pd.DataFrame({p: [(i + k) % 10 for i in range(50)] for k, p in enumerate(ga.POSITIONS)})
    m2 = ga.get_group_column_map(eng, raw, feat_cols)
    check("基于原始数据可取到映射", m2.get("groupA") == ["a_0", "a_1", "a_2"], str(m2))
    check("缓存文件已生成", (tmp / "feature_group_column_map.json").exists())
    # 反例：传入已含组列的矩阵 → 映射应为空（证明必须用原始数据）
    df_feat_only = pd.DataFrame(np.random.rand(50, 5), columns=feat_cols)
    m_bad = ga.build_group_column_map(eng, df_feat_only)
    check("反例：已抽特征矩阵上映射为空(故须用原始数据)", m_bad == {}, str(m_bad))

    print("== V3 轮转覆盖性 ==")
    allg = [f"g{i}" for i in range(7)]
    seen = []
    for r in range(3):
        seen += ga.select_groups_for_cycle(allg, r, 3)
    check("3 轮 ×3 组 = 9 次测量", len(seen) == 9)
    check("覆盖全部 7 组（无遗漏）", set(seen) == set(allg), f"覆盖 {len(set(seen))}/7")
    check("单轮内不重复", len(ga.select_groups_for_cycle(allg, 0, 3)) == len(set(ga.select_groups_for_cycle(allg, 0, 3))))

    print("== V4/V5 对齐与消融有效性（真实生产函数）==")
    # 构造数据：真实号码 full_number 每位 = (i + pos) % 10，可精确验证对齐
    N = 120
    hist = pd.DataFrame({p: [(i + k) % 10 for i in range(N)] for k, p in enumerate(ga.POSITIONS)})
    hist["period"] = range(N)

    # 假模型：位置 pos 的概率由 a_pos 列决定 —— 使预测【强依赖 groupA】
    class _PosModel:
        def __init__(self, pos_idx):
            self.pos_idx = pos_idx

        def predict_proba_position(self, pos, x):
            # a_{pos_idx} 决定"猜哪个数字"：x[自 a_0 起第 pos_idx 列]
            p = np.full(10, 0.01)
            val = float(np.asarray(x).reshape(-1)[self.pos_idx])
            digit = int(abs(val) * 10) % 10
            p[digit] = 1.0
            return p / p.sum()

    class _FakePredictor:
        def __init__(self):
            self.stacking = {p: _PosModel(k) for k, p in enumerate(ga.POSITIONS)}

    # 特征矩阵：a_k 列 = 下一期该位数字/10（模型据此能完美命中下一期）
    X = np.zeros((N, 5))
    for k in range(5):
        X[:, k] = [((i + 1 + k) % 10) / 10.0 for i in range(N)]  # X[i] → y[i+1]
    df_features = pd.DataFrame(X, columns=feat_cols)

    # 无歧义构造：groupA 覆盖全部 5 个位置(model 读 x[0..4])；groupC 完全不被模型读取
    feat_cols = ["a_0", "a_1", "a_2", "a_3", "a_4", "c_0"]
    X = np.zeros((N, 6))
    for k in range(5):
        X[:, k] = [((i + 1 + k) % 10) / 10.0 for i in range(N)]  # X[i] → y[i+1]
    X[:, 5] = 0.5  # c_0 恒定，不携带信息
    df_features = pd.DataFrame(X, columns=feat_cols)
    gmap = {"groupA": ["a_0", "a_1", "a_2", "a_3", "a_4"], "groupC": ["c_0"]}

    res = ga.run_group_ablation(
        predictor=_FakePredictor(),
        df_features=df_features,
        feature_cols=feat_cols,
        df_history=hist,
        group_cols=gmap,
        groups_to_test=["groupA", "groupC"],
        top_k=8,
        n_periods=60,
    )
    check("无错误", "error" not in res, str(res.get("error", "")))
    base = res.get("baseline_top8", 0.0)
    check("基线命中率=1.0（对齐正确则必然全中）", abs(base - 1.0) < 1e-9, f"baseline={base}")

    # 理论：消融后模型对每位置恒定猜同一数字 d，其 top-8 固定排除 2 个数字；
    # 真实数字在 0-9 均匀循环 ⇒ 消融后命中率 = 8/10 = 0.8 ⇒ delta = 1.0-0.8 = 0.2
    ga_delta = res["groups"]["groupA"]["delta"]
    gc_delta = res["groups"]["groupC"]["delta"]
    check("消融全覆盖组 groupA → delta≈0.2（理论 1.0-0.8）", abs(ga_delta - 0.2) < 0.02,
          f"delta={ga_delta:.4f} 理论=0.2")
    check("消融无关组 groupC → delta=0", abs(gc_delta) < 1e-9, f"delta={gc_delta:.4f}")
    check("delta 符号方向正确(该组有正向贡献)", ga_delta > 0 > gc_delta or ga_delta > 0)
    check("样本量 = 期数×5", res["groups"]["groupA"]["n_samples"] == 60 * 5,
          f"n={res['groups']['groupA']['n_samples']}")
    check("记录消融列数", res["groups"]["groupA"]["n_cols"] == 5)
    check("含置信区间字段", all(k in res["groups"]["groupA"] for k in ("ci_low", "ci_high")))

    print("== V6 护栏与输出结构 ==")
    check("标注 measured_on", res.get("measured_on") == "stacking_only")
    check("含方法学免责说明", "不等价" in res.get("method_note", ""))
    check("含时间统计", "elapsed_s" in res)

    # 时间预算：极小预算应跳过全部组
    res2 = ga.run_group_ablation(
        predictor=_FakePredictor(), df_features=df_features, feature_cols=feat_cols,
        df_history=hist, group_cols=gmap, groups_to_test=["groupA", "groupC"],
        top_k=8, n_periods=60, time_budget_s=-1,
    )
    check("时间预算耗尽 → 组被跳过", len(res2.get("groups", {})) == 0 and len(res2.get("skipped", [])) == 2)

    # run_and_persist 端到端（kill switch 关闭时返回空且不落盘）
    os.environ["PL5_FG_ABLATION"] = "0"
    out = ga.run_and_persist(_FakePredictor(), eng, df_features, feat_cols, hist, cycle="verify")
    check("kill switch 关闭 → 返回空且不落盘", out == {} and not ga.OUTPUT_PATH.exists())
    os.environ["PL5_FG_ABLATION"] = "1"
    # 端到端：df_history 用原始数据(含 wan..ge)，df_features 用已抽特征矩阵
    out = ga.run_and_persist(_FakePredictor(), eng, df_features, feat_cols, hist, cycle="verify")
    check("开启后落盘", ga.OUTPUT_PATH.exists())
    check("端到端产出含组结果", bool(out.get("groups")), f"groups={list((out.get('groups') or {}).keys())}")
    if ga.OUTPUT_PATH.exists():
        d = json.loads(ga.OUTPUT_PATH.read_text(encoding="utf-8"))
        check("产物含 cycle/run_index/rotation_pending",
              all(k in d for k in ("cycle", "run_index", "rotation_pending")))
finally:
    shutil.rmtree(tmp, ignore_errors=True)
    ga._LOGS_DIR = orig_logs

print()
print(f"===== {len(PASS)} PASS / {len(FAIL)} FAIL =====")
if FAIL:
    for f in FAIL:
        print("  -", f)
sys.exit(1 if FAIL else 0)
