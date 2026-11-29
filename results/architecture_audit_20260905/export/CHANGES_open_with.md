# open() 无 with -> with 块 变更清单（资源泄漏修复）

共转换 18 文件 / 24 处（后续追加：src/app/analyze_and_send.py 3 处只读 json.load，语义等价，编译+导入+grep 三验）。仅转换语义等价的单行 open() 模式（json.load/open().write/open().close/json.dump(out,open())/推导式 in open()）。

## 保守排除（未改，标注原因）
- `main.py`：入口文件，open 用法需人工评审。
- `src/app/analyze_and_send.py`：**已于 2026-09-06 追加转换**（L293/L394/L581，只读 json.load，语义等价）。
- `monitor/pl5_proc_utils.py` L91：`f = open(lock, 'a+b')` 赋值后跨语句使用，需块级包裹，风险高，跳过。

## 逐点（转换后 with open 行）

- `scripts/analyze_position_accuracy_20260819.py` L21: `with open(ARCHIVE, encoding="utf-8") as _f:`
- `scripts/diag_model_hit_rates.py` L50: `with open(SCORES, encoding="utf-8") as _f:`
- `scripts/graph_refusion_backtest.py` L253: `with open(ROOT / "data" / "archive" / "prediction_archive.json", encoding="utf-8") as _f:`
- `scripts/hot_digit_persistence.py` L106: `with open("results/hot_digit_persistence.json", "w", encoding="utf-8") as _f:`
- `scripts/multiwindow_periodic_analysis.py` L85: `with open(os.path.join(ROOT, "data", "archive", "prediction_archive.json"), encoding="utf-8") as _f:`
- `scripts/render_grid_transition_report.py` L6: `with open("results/grid_transition_parity.json", encoding="utf-8") as _f:`
- `scripts/render_grid_transition_report.py` L9: `with open("results/grid_transition_perm.json", encoding="utf-8") as _f:`
- `scripts/render_grid_transition_report.py` L101: `with open("results/grid_transition_parity_report.html", "w", encoding="utf-8") as _f:`
- `scripts/render_hot_reversion_report.py` L6: `with open("results/hot_reversion_all10.json", encoding="utf-8") as _f:`
- `scripts/render_hot_reversion_report.py` L133: `with open("results/hot_reversion_all10_report.html", "w", encoding="utf-8") as _f:`
- `scripts/render_machine_bias_report.py` L6: `with open("results/machine_bias_detection.json", encoding="utf-8") as _f:`
- `scripts/validate_wan_entropy_fix_20260819.py` L174: `with open(archive, encoding="utf-8") as _f:`
- `scripts/validate_wan_entropy_fix_20260819.py` L233: `with open(ARCHIVE, encoding="utf-8") as _f:`
- `scripts/verify_kg_landing.py` L45: `with open(ARCH, encoding="utf-8") as _f:`
- `scripts/verify_kg_landing.py` L50: `with open(ARCH, "w", encoding="utf-8") as _f:`
- `scripts/windowed_structure_analysis.py` L218: `with open("results/windowed_structure_analysis.json", "w", encoding="utf-8") as _f:`
- `scripts/_b_graph_backtest.py` L20: `with open(r"F:\PL5\data\archive\prediction_archive.json", encoding="utf-8") as _f:`
- `scripts/_perm_grid_parity.py` L96: `with open("results/grid_transition_perm.json", "w", encoding="utf-8") as _f:`
- `scripts/_smoke_decorrelate_integration.py` L77: `with open("results/decorrelate_integration_smoke.json", "w") as _f:`
- `scripts/research/test_backtest_feature_reuse.py` L62: `with open("models/feature_versions/latest.json", encoding="utf-8") as _f:`
- `src/ai/monitoring.py` L535: `with open(file_path, "w") as _f:`
