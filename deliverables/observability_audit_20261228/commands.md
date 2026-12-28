# 复现命令（2026-12-28 观测审计）

> 所有命令只读；除 `/tmp` 模拟目录外，不修改仓库、不写运行副本、不访问 F:。
> 运行副本默认：`/home/trae/pl5-run-20261227/repo`
> 审计输出目录：`deliverables/observability_audit_20261228/data`

## 1. 主复算（仅标准库）

```bash
cd /workspace/luohan-code-voiracza/deliverables/observability_audit_20261228/scripts
python3 audit_predictions.py \
  --repo /home/trae/pl5-run-20261227/repo \
  --out ../data
```

输出：

- `metrics_summary.json`：覆盖/NLL/校准/rank/偏置/漂移/陈旧度
- `per_period_metrics.csv`：每期每位置明细
- `calibration_bins.csv`、`rolling_windows.csv`、`position_bias.csv`
- `archive_gap.json`、`artifact_consistency.json`

快速查看：

```bash
python3 - <<'PY'
import json
d=json.load(open('../data/metrics_summary.json'))
print('top8',d['coverage_all_reconciled']['top8'])
print('nll',d['full_dist_subset']['mean_nll'],'delta',d['full_dist_subset']['delta_nll_vs_uniform'])
print('gap',d['archive']['gaps'])
print('staleness',d['staleness'])
PY
```

## 2. data_quality 契约

### 2.1 生产代码单测（14 条）

```bash
cd /workspace/luohan-code-voiracza
/home/trae/venv-pl5-312/bin/python -m pytest \
  tests/unit/test_p1_1_data_quality_contract.py -q
```

期望：`14 passed`。本轮实测通过。O-8 哨兵会打印“硬失败项 0 / 共享写槽追加 0”。

### 2.2 gate 实跑（只写 /tmp）

仓库快照数据（至 2026319，会因 29 天未更新报 warn）：

```bash
cd /workspace/luohan-code-voiracza
/home/trae/pl5-run/venv/bin/python scripts/data_quality_gate.py \
  --json-out /tmp/dq_repo.json --html-dir /tmp/dq_repo_html
python3 -c "import json;d=json.load(open('/tmp/dq_repo.json'));print(d['severity'],d.get('reasons'))"
```

运行副本最新数据（至 2026347，应为 ok）：

```bash
cd /workspace/luohan-code-voiracza
/home/trae/pl5-run/venv/bin/python scripts/data_quality_gate.py \
  --source /home/trae/pl5-run-20261227/repo/data/raw/pl5_history.txt \
  --json-out /tmp/dq_run.json --html-dir /tmp/dq_run_html
python3 -c "import json;d=json.load(open('/tmp/dq_run.json'));print(d['severity'],d.get('reasons'))"
```

## 3. F: 3 failed 的本地模拟复现

> 只改 `/tmp/pl5-sim`，不改仓库。

```bash
rm -rf /tmp/pl5-sim
cp -a /workspace/luohan-code-voiracza /tmp/pl5-sim
cd /tmp/pl5-sim

# 模拟生产运行态：select_top=50 + pkl feature_cols=50
python3 - <<'PY'
import json,pickle
p='models/best_feature_config.json'
d=json.load(open(p)); d['best_config']['select_top']=50
d['best_config']['feature_selection_method']='rfe'
d['last_updated']='2026-12-28T04:11:00+08:00'
json.dump(d,open(p,'w'),ensure_ascii=False,indent=2)
pickle.dump({'feature_cols':['f%d'%i for i in range(50)]},
            open('models/enhanced_predictor_v10.pkl','wb'))
PY

/home/trae/venv-pl5-312/bin/python -m pytest -q \
  tests/unit/test_feature_config_validation.py::TestContractBaselineHook::test_live_baseline_is_determinable \
  tests/unit/test_omission_pool_features.py::TestOmissionPoolFeatures::test_no_contract_touch
```

期望：`2 failed`（50 != 171）。

```bash
# 模拟 2026347 ge 的 top_k/fused 失配
cd /tmp/pl5-sim
python3 - <<'PY'
import json
p='data/archive/prediction_archive.json'
d=json.load(open(p))
base=json.loads(json.dumps(d['2026319']))
base['period']='2026347'; base['source']='precomputed_reuse'; base['reconciled']=False
fp=[0.055,0.09,0.12,0.14,0.11,0.07,0.10,0.13,0.065,0.08]
tk=[3,7,2,4,6,1,9,8]
base['predictions']['ge']={'top_k':tk,
    'probabilities':[round(fp[i],4) for i in tk],
    'fused_probs':fp,'uncertainty':None,'weights_used':{},'model_top_k':{},
    'conformal_set':None,'conformal_coverage':None,'conformal_source':None,
    'uncertainty_detail':None,'no_signal_gate':None}
d['2026347']=base
json.dump(d,open(p,'w'),ensure_ascii=False)
PY

/home/trae/venv-pl5-312/bin/python -m pytest -q \
  tests/unit/test_o59_archive_field_consistency.py::test_2_topk_equals_argsort_of_fused
```

期望：`1 failed`，报 `('2026347','ge',[3,7,2,4,6,1,9,8],[3,7,2,4,6,1,9,5])`。

## 4. 生产侧只读核对命令（需在 F: 执行，本次未执行）

```bat
cd /d F:\PL5
git rev-parse HEAD
git config --get-all remote.origin.fetch
git status --short

python -c "import json;d=json.load(open('models/best_feature_config.json'));print(d)"
python -c "import pickle;d=pickle.load(open('models/enhanced_predictor_v10.pkl','rb'));print(len(d.get('feature_cols') or []))"

python -c "import json;d=json.load(open('data/archive/prediction_archive.json'));print(len(d), max(d, key=int));print(d.get('2026347',{}).get('predictions',{}).get('ge'))"
```

归档全量一致性扫描（只读；可在仓库或 F: 运行）：

```bash
cd /workspace/luohan-code-voiracza
python3 - <<'PY'
import json
d=json.load(open('data/archive/prediction_archive.json'))
bad=[]
for p,e in sorted(d.items(), key=lambda kv:int(kv[0]) if kv[0].isdigit() else -1):
    for pos,x in ((e or {}).get('predictions') or {}).items():
        fp=x.get('fused_probs') or []
        tk=x.get('top_k') or []
        if len(fp)!=10 or len(tk)!=8: continue
        want=sorted(range(10), key=lambda i:(-fp[i], i))[:8]
        if set(tk)!=set(want) or min(fp[tk[i]]-fp[tk[i+1]] for i in range(7)) < -1e-9:
            bad.append((p,pos,tk,want))
print('non-tie mismatches:', len(bad))
for row in bad[:20]: print(row)
PY
```

> 该片段用于审计取证；正式修复时应落成 `scripts/audit_archive_consistency.py`，带 schema 校验、退出码和 CI 接入。

## 5. 证据检索

```bash
cd /workspace/luohan-code-voiracza

# data_quality 钩子与健康聚合
sed -n '117,192p' src/app/auto_scheduler_v8.py
sed -n '1660,1675p' src/app/auto_scheduler_v8.py
sed -n '335,380p' src/core/monitoring/health_aggregator.py

# 归档字段复制（无写时校验）
sed -n '680,710p' scripts/prediction_archive.py

# precomputed_reuse 只校验期号
sed -n '240,256p' src/app/analyze_and_send.py

# 一致性只算 top-3
sed -n '2261,2270p' src/app/auto_scheduler_v8.py

# 50 的候选与写点
grep -n "select_top" src/core/features/dynamic_validator.py | head
sed -n '51,57p' src/app/tasks/training.py

# 校准输入
sed -n '36,90p' src/app/tasks/feedback.py
```

## 6. 边界

- 未运行 `F:\PL5`、未读取 F: 日志；F: 结论以用户提供的测试结果 + 本地模拟为准。
- 未安装/升级任何依赖；未改 `src/`、`config/`、`models/`、`data/`、`logs/`。
- 审计脚本只用标准库，可在 3.10–3.13 运行；运行副本实际为 Python 3.13.5，CI 固定 3.12。
