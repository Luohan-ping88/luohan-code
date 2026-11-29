# src/ + monitor/ 缺失 docstring 的函数清单（真实签名，待人工补全）

> 说明：函数 docstring 覆盖率 65.40%（全项目缺失 719 个）。本表仅列生产路径 src/+monitor/ 缺文档的函数，
> 签名来自 AST 真实解析，不含编造内容。自动生成占位 docstring 会伪造语义，故只给清单供人工补全。

## monitor/alert_system.py （3 个）
- L77 `to_dict()`
- L81 `from_dict(cls, data)`
- L475 `restore_rule()`

## monitor/cycle_sentinel.py （7 个）
- L88 `_free_mem_mb()`
- L97 `_load_state()`
- L104 `_save_state(state)`
- L111 `_restart_count_today(state)`
- L118 `_bump_restart_count(state)`
- L128 `_launch(script, log_name, args)`
- L153 `main()`

## monitor/pl5_guard.py （8 个）
- L57 `_dep_fingerprint()`
- L152 `_latest_prod_log_mtime()`
- L203 `_free_mem_mb()`
- L210 `_kill_tree(pid)`
- L225 `_maybe_restart(reason)`
- L269 `ensure_keepalive()`
- L277 `ensure_pipeline()`
- L304 `main_loop()`

## monitor/pl5_proc_utils.py （2 个）
- L40 `_is_our_workspace(cl_tokens, proc)`
- L350 `_audit_lock_unlink()`

## monitor/stop_stale_cycle.py （2 个）
- L42 `log(msg)`
- L66 `main()`

## src/agents/base_agent.py （1 个）
- L49 `to_dict()`

## src/agents/data_agent.py （1 个）
- L34 `get_capabilities()`

## src/agents/evaluation_agent.py （1 个）
- L44 `get_capabilities()`

## src/agents/experiment_agent.py （1 个）
- L61 `get_capabilities()`

## src/agents/model_registry.py （2 个）
- L38 `to_dict()`
- L54 `from_dict(cls, data)`

## src/agents/orchestrator.py （1 个）
- L548 `get_agent_opinion(agent_name, agent)`

## src/agents/training_agent.py （1 个）
- L40 `get_capabilities()`

## src/ai/ai_types.py （4 个）
- L122 `to_dict()`
- L134 `from_dict(cls, data)`
- L149 `_compile_condition(expr)`
- L150 `condition(variables)`

## src/ai/api.py （8 个）
- L397 `send_wrapper(message)`
- L493 `search_tool(params)`
- L506 `calculator_tool(params)`
- L538 `file_tool(params)`
- L551 `code_tool(params)`
- L558 `api_health_check()`
- L1544 `poll()`
- L2016 `get_task_status(task_name, desc)`

## src/ai/async_support.py （3 个）
- L156 `execute_tool(tool_name, params)`
- L164 `execute_with_semaphore(task)`
- L318 `wrapper()`

## src/ai/model_protection.py （1 个）
- L34 `_resolve_model_path(model_file)`

## src/ai/monitoring.py （4 个）
- L429 `wrapper()`
- L544 `check_tool_registry()`
- L554 `check_memory()`
- L567 `check_cpu()`

## src/ai/performance.py （8 个）
- L438 `decorator(func)`
- L440 `async_wrapper()`
- L458 `sync_wrapper()`
- L721 `decorator(func)`
- L725 `async_wrapper()`
- L738 `sync_wrapper()`
- L1116 `health_check()`
- L1326 `wrapper()`

## src/ai/registry.py （1 个）
- L226 `decorator(func)`

## src/ai/security.py （1 个）
- L1711 `wrapper()`

## src/ai/system_health.py （1 个）
- L426 `status_check()`

## src/ai/tools/pl5.py （2 个）
- L181 `create_wrapper(pl5_tool_name)`
- L182 `wrapper(parameters)`

## src/app/auto_scheduler_v8.py （14 个）
- L134 `should_retry(task_name)`
- L139 `increment_retry_count(task_name)`
- L144 `reset_retry_count(task_name)`
- L147 `get_delay(task_name)`
- L154 `record_failure(task_name, error)`
- L537 `init_orchestrator()`
- L556 `_register_custom_tasks()`
- L636 `sort_key(task)`
- L880 `_pid_alive(pid)`
- L1020 `_run_lock_failcount_path()`
- L1216 `_release_run_lock()`
- L4688 `_counted_as_done(r)`
- L5948 `_select_strategy_cross_window(all_results, test_windows)`
- L6463 `_wrapped_task()`

## src/core/adaptive/adaptive_lr.py （3 个）
- L91 `_load_state()`
- L104 `_save_state()`
- L205 `fn(boosting_round, eval_metric)`

## src/core/adaptive/drift_detector.py （6 个）
- L73 `_load_baseline()`
- L81 `_save_baseline()`
- L91 `_bin_edges(ref, n_bins)`
- L104 `_psi(ref_counts, cur_counts)`
- L112 `_kl_js(p, q)`
- L258 `_append_history(report)`

## src/core/adaptive/engine.py （2 个）
- L61 `_load_telemetry()`
- L72 `_save_telemetry()`

## src/core/adaptive/horizon_drift.py （4 个）
- L130 `run_horizon_near_recency(seq, horizons, k, min_hist, n_perm, seed...)`
- L229 `run_drift_subset(seq, short_H, long_H, k, min_hist, drift_quantile...)`
- L363 `run_stationarity(seq)`
- L434 `run_horizon_drift_scan(cfg)`

## src/core/adaptive/interpreter.py （11 个）
- L61 `_group_of(name)`
- L69 `explain_position(predictor, pos, X, feature_cols, y)`
- L124 `_decision_path(stacking, base_models, meta, n_base, X, feature_cols...)`
- L197 `_meta_feature_meaning(idx, n_base, base_names)`
- L215 `_build_narrative(top_class, contributions, base_names)`
- L229 `_permutation_importance(base_models, meta, X, y, feature_cols, n_base...)`
- L251 `fit(Xp, yp)`
- L254 `predict(Xp)`
- L287 `_group_importance(imp)`
- L303 `_compute_enhanced_meta_features(raw, n_base, n_classes)`
- L377 `_bars(imp, top_feats)`

## src/core/adaptive/period_calendar.py （1 个）
- L53 `_suspension_ranges(cal)`

## src/core/adaptive/pl5_basic_features.py （1 个）
- L386 `main()`

## src/core/adaptive/pl5_basic_features_comprehensive.py （10 个）
- L51 `_load_history()`
- L79 `_series_by_pos(history)`
- L103 `_analyze_runs(pos, series, rng)`
- L198 `_analyze_binary_basic_runs(pos, series, rng)`
- L263 `_analyze_transition(pos, series, rng)`
- L331 `_analyze_fluctuation(pos, series)`
- L361 `_analyze_cross_position(series_map)`
- L421 `run_comprehensive_audit()`
- L527 `_fmt_md(r)`
- L695 `main()`

## src/core/adaptive/pl5_local_window_predictive.py （7 个）
- L49 `_fdr_bh(pvals)`
- L65 `_load_series()`
- L77 `_to_binary(series, kind)`
- L84 `_block_fractions(binary, W)`
- L98 `_run_position(pos, series, rng)`
- L179 `run_local_window_predictive()`
- L239 `_report(o)`

## src/core/adaptive/pl5_pattern_horizon.py （6 个）
- L52 `_parity_event(digits)`
- L56 `_bigsmall_event(digits)`
- L60 `_consecutive_event(digits)`
- L65 `_repeat_event(digits)`
- L69 `_adjacent_event(digits, prev)`
- L357 `_now()`

## src/core/adaptive/pl5_state_conditional.py （6 个）
- L51 `_load_history()`
- L140 `_analyze_state_conditional(pos, feat, b, n, rng)`
- L227 `_fdr_bh(pvals)`
- L245 `run_conditional_report()`
- L276 `_render(results)`
- L356 `main()`

## src/core/adaptive/pl5_state_run_report.py （5 个）
- L42 `_load_history()`
- L191 `_state_label(feat, s)`
- L198 `run_state_run_report()`
- L232 `_render(results)`
- L302 `main()`

## src/core/adaptive/pl5_streak_normality_fallacy.py （9 个）
- L52 `_load_history()`
- L105 `_normality(b, rng)`
- L146 `_compensation(b, k_long, W, rng)`
- L168 `window_even_prop(t_arr, W)`
- L187 `summarize(a)`
- L236 `_fdr_bh(pvals)`
- L257 `run_analysis()`
- L323 `_render(res)`
- L451 `main()`

## src/core/adaptive/regime_router.py （1 个）
- L136 `load_regime()`

## src/core/adaptive/signal_gate.py （5 个）
- L50 `_entropy(p)`
- L62 `_get_dist(d, key)`
- L105 `conviction_from_signal(s, high_threshold, low_threshold)`
- L187 `_eval_grid(grid)`
- L497 `_rd(path)`

## src/core/adaptive/strategy_adaptor.py （4 个）
- L61 `_load()`
- L78 `_save()`
- L96 `register_strategy(name)`
- L123 `_mean(xs)`

## src/core/adaptive/super_learning.py （3 个）
- L44 `_load_state()`
- L53 `_save_state(result)`
- L77 `_finite(value, default)`

## src/core/analysis/changepoint_ledger.py （2 个）
- L67 `_now()`
- L101 `_load_state()`

## src/core/analysis/direction_arbiter.py （2 个）
- L63 `_load_series()`
- L214 `run_direction_arbiter()`

## src/core/analysis/iid_breakout_monitor.py （11 个）
- L64 `_shannon_entropy(seq)`
- L130 `_spectral_white_noise_psd(n, rng)`
- L167 `_load_digits()`
- L189 `lens_serial_dependence(digits)`
- L214 `lens_spectral_whiteness(digits)`
- L238 `lens_entropy(digits)`
- L270 `lens_mutual_information(digits)`
- L300 `lens_change_point(digits)`
- L328 `lens_rolling_oos_edge()`
- L501 `to_json()`
- L505 `run_monitor()`

## src/core/analysis/polarization_state.py （6 个）
- L58 `_load_series()`
- L107 `_hurst_vr(sig)`
- L172 `_acf_dir(lag, X)`
- L176 `_acf_mag(lag, zz)`
- L192 `_p(vals, obs)`
- L206 `run_polarization_state()`

## src/core/analysis/regime_exploiter.py （3 个）
- L50 `_load_series()`
- L105 `run_regime_exploiter()`
- L168 `_write(out, t0)`

## src/core/analysis/structural_break_monitor.py （2 个）
- L332 `_primary_dev(pos)`
- L553 `run_monitor(short_window, position_consensus_min)`

## src/core/analysis/structural_dynamics.py （2 个）
- L74 `_kl(a, b)`
- L272 `_wilson(hits, n)`

## src/core/cache/feature_cache.py （1 个）
- L131 `stats()`

## src/core/cache/multi_level_cache.py （17 个）
- L47 `is_expired()`
- L52 `touch()`
- L68 `get(key)`
- L87 `put(key, value, ttl)`
- L112 `clear()`
- L116 `remove(key)`
- L123 `keys()`
- L128 `stats()`
- L155 `_load_metadata()`
- L164 `_save_metadata()`
- L171 `_get_cache_path(key)`
- L177 `get(key)`
- L209 `put(key, value, ttl)`
- L232 `_remove_file(path)`
- L265 `clear()`
- L275 `remove(key)`
- L287 `stats()`

## src/core/config.py （36 个）
- L129 `_get_builtin_defaults()`
- L272 `load(config_path)`
- L301 `reload()`
- L304 `save(path)`
- L323 `get(key, default)`
- L333 `get_int(key, default)`
- L340 `get_float(key, default)`
- L347 `get_bool(key, default)`
- L355 `get_list(key, default)`
- L363 `get_dict(key, default)`
- L371 `set(key, value)`
- L391 `keys(prefix)`
- L402 `section(name)`
- L405 `_apply_env_overrides()`
- L432 `_parse_env_value(value)`
- L447 `_validate()`
- L527 `_valid_float(value, minimum, maximum, inclusive_min, inclusive_max)`
- L547 `_nested_value(data, key)`
- L555 `on_change(callback)`
- L559 `_notify_change(key, value)`
- L567 `config_path()`
- L571 `is_loaded()`
- L575 `raw()`
- L578 `stacking_base_config()`
- L590 `stacking_meta_config()`
- L605 `model_weights()`
- L611 `hmm_config()`
- L616 `copula_config()`
- L621 `bsts_config()`
- L633 `feature_config()`
- L636 `self_learning_config()`
- L649 `rl_config()`
- L663 `prediction_config()`
- L669 `summary()`
- L696 `get_model_config(config_path)`
- L703 `reset_model_config()`

## src/core/curriculum/adapter.py （1 个）
- L294 `dfs(skill)`

## src/core/data/collector.py （2 个）
- L59 `decorator(func)`
- L61 `wrapper()`

## src/core/evaluation/walkforward_evaluator.py （5 个）
- L104 `_load_data()`
- L275 `run(k, include_model)`
- L318 `_verdict(edge_detected, overall_acc, p0, significant_positions)`
- L335 `_empty_result(k, n_total)`
- L350 `human_report(result)`

## src/core/features/auto_feature_learner.py （5 个）
- L143 `_save_invalid_mask(report)`
- L310 `fit_acc(X_train, X_test)`
- L424 `_save_discoveries(results)`
- L450 `load_discoveries()`
- L467 `_now()`

## src/core/features/decorrelate.py （4 个）
- L186 `_redundancy(mat)`
- L307 `_jsonable(v)`
- L327 `_load_mask_store()`
- L353 `save_decorrelate_mask(mask)`

## src/core/features/dynamic_validator.py （1 个）
- L390 `_shadow_validation_enabled()`

## src/core/features/engineer.py （18 个）
- L315 `save_importance(filepath)`
- L324 `load_importance(filepath)`
- L331 `rfe_feature_selection(X, y, n_features)`
- L360 `model_based_feature_selection(X, y, n_features)`
- L467 `stats()`
- L631 `save(filepath)`
- L642 `load(filepath)`
- L727 `fit_transform(df, feature_cols)`
- L733 `save(filepath)`
- L746 `load(filepath)`
- L825 `load_config()`
- L842 `save_config()`
- L847 `get_enabled_features()`
- L850 `update_config(feature_name)`
- L1531 `process_position(pos)`
- L2679 `_add_time_series_features_simplified(df)`
- L2692 `_add_statistical_features_simplified(df)`
- L2738 `_coerce_seq(values)`

## src/core/features/experiments_state.py （3 个）
- L31 `_load_cfg()`
- L41 `is_decorrelate_active()`
- L78 `corr_thresh()`

## src/core/features/feature_selector.py （21 个）
- L78 `fit(X, y)`
- L105 `transform(X, n_features)`
- L126 `fit_transform(X, y, n_features)`
- L134 `get_feature_importance_report()`
- L158 `suggest_optimal_n_features()`
- L164 `selected_features()`
- L170 `vote_scores()`
- L175 `save_selector(filepath)`
- L201 `load_selector(filepath)`
- L223 `_get_feature_columns(X)`
- L226 `_normalize_scores(scores)`
- L234 `_compute_method_scores(method, X, y, feature_cols)`
- L252 `_rf_importance(X, y, feature_cols)`
- L264 `_mi_importance(X, y, feature_cols)`
- L270 `_rfe_importance(X, y, feature_cols)`
- L291 `_chi2_importance(X, y, feature_cols)`
- L306 `_compute_vote_scores()`
- L323 `_compute_correlation_matrix(X, feature_cols)`
- L328 `_remove_highly_correlated()`
- L362 `_determine_optimal_n_features(X, y)`
- L390 `_find_elbow_point(scores, points)`

## src/core/fusion/window_winners_fusion.py （2 个）
- L316 `_snapshot_predictor(predictor)`
- L327 `_restore_predictor(predictor, saved)`

## src/core/knowledge_graph.py （22 个）
- L43 `_now()`
- L50 `default(o)`
- L67 `_unjs(s)`
- L73 `_cosine(a, b)`
- L94 `_ensure_schema()`
- L118 `add_node(ntype, props, node_id)`
- L126 `add_edge(source, target, etype, props)`
- L134 `commit()`
- L138 `get_node(node_id)`
- L146 `nodes_of(ntype)`
- L150 `edges(source, target, etype)`
- L188 `rebuild()`
- L192 `close()`
- L199 `ingest(verbose)`
- L216 `_load_draws_df()`
- L235 `_load_json(path)`
- L244 `_ingest_strategies_and_models()`
- L365 `_ingest_predictions_final()`
- L581 `_ingest_suggestions()`
- L921 `compute_stat(cells)`
- L1032 `build(verbose)`
- L1038 `demo()`

## src/core/learning/counterfactual_ledger.py （3 个）
- L89 `_now_iso()`
- L255 `_group_by_cycle(decisions)`
- L370 `in_band(d)`

## src/core/learning/experience_replay.py （6 个）
- L66 `_now_iso()`
- L220 `_read_jsonl(path)`
- L315 `_is_position_keyed(hr)`
- L395 `_summarize(acc, proxy)`
- L533 `_match(rec, fld_kind)`
- L565 `_latest(path)`

## src/core/models/advanced_sequence.py （9 个）
- L182 `fit(observations)`
- L254 `_e_step(observations)`
- L275 `_m_step(observations, gamma)`
- L295 `_compute_log_likelihood(observations, gamma)`
- L302 `predict_proba(last_observations)`
- L345 `get_state_sequence_proba(sequence)`
- L512 `neg_log_likelihood(df)`
- L551 `neg_log_likelihood(theta)`
- L597 `neg_log_likelihood(theta)`

## src/core/models/baseline_predictor.py （1 个）
- L141 `predict(df, top_k)`

## src/core/models/bayesian_uncertainty.py （1 个）
- L119 `_softmax(x)`

## src/core/models/conformal_set_builder.py （1 个）
- L128 `load_state()`

## src/core/models/enhanced_predictor.py （8 个）
- L103 `find_class(module, name)`
- L127 `_load_rl_modules()`
- L451 `fit_position_models(data, feature_cols)`
- L582 `_safe_proba(proba, n_classes)`
- L588 `predict_proba_position(pos, x)`
- L667 `_persist_raw_model_scores(period, position, vectors, weights_used)`
- L2243 `predict_position(pos)`
- L2387 `compute_top_k_consistency(probs_list, top_k)`

## src/core/models/itransformer_predictor.py （4 个）
- L90 `_softmax(x, axis)`
- L102 `training()`
- L172 `_layer_norm(x, weight, bias)`
- L329 `_layer_norm(x)`

## src/core/models/mamba_predictor.py （2 个）
- L187 `_layer_norm(x)`
- L301 `_layer_norm(x)`

## src/core/models/online_regret_weights.py （1 个）
- L70 `_save(weights, meta)`

## src/core/models/prediction_enhancements_config.py （1 个）
- L85 `is_any_enabled()`

## src/core/models/predictor.py （12 个）
- L82 `fit(data)`
- L92 `predict(data)`
- L221 `fit(data)`
- L234 `predict(data)`
- L253 `fit(data)`
- L267 `predict(data)`
- L297 `fit_position_models(data, feature_cols)`
- L478 `train_stacking()`
- L484 `train_position_models(pos)`
- L489 `train_copula()`
- L782 `save(path)`
- L785 `load(path)`

## src/core/models/predictor_v9.py （17 个）
- L80 `fit(data)`
- L90 `predict(data)`
- L97 `predict_proba(prev_digit)`
- L116 `fit(data)`
- L137 `predict(data)`
- L156 `fit(data)`
- L168 `predict(data)`
- L185 `fit(data)`
- L199 `predict(data)`
- L231 `fit_position_models(data, feature_cols)`
- L239 `fit_single_position(pos)`
- L287 `predict_proba_position(pos, x)`
- L391 `train_stacking()`
- L396 `train_copula()`
- L400 `train_position_models(pos)`
- L622 `save(path)`
- L625 `load(path)`

## src/core/modules/ab_test.py （3 个）
- L65 `mean()`
- L71 `variance()`
- L78 `std_dev()`

## src/core/modules/composer.py （1 个）
- L141 `dfs(module_name, path)`

## src/core/monitor/calibration_drift_guard.py （3 个）
- L212 `is_halt_active()`
- L222 `get_state()`
- L231 `clear_halt()`

## src/core/monitoring/performance_monitor.py （1 个）
- L647 `wrapper()`

## src/core/rl/__init__.py （15 个）
- L59 `push(state, action, reward, next_state, done)`
- L71 `sample(batch_size)`
- L90 `forward(state)`
- L95 `update(states, actions, advantages)`
- L114 `forward(state)`
- L117 `update(states, td_errors)`
- L138 `get_action(state)`
- L143 `compute_reward(predictions, actual, weights)`
- L168 `update(state, action, reward, next_state, done)`
- L197 `fit(states_history, rewards_history, n_episodes)`
- L233 `get_optimal_weights(state)`
- L246 `select_arm()`
- L250 `update(arm, success)`
- L257 `get_best_arm()`
- L261 `get_probabilities()`

## src/core/rl/bayesian_inference.py （17 个）
- L22 `fit(X, y)`
- L44 `predict_proba_with_uncertainty(X)`
- L75 `predict_proba(X)`
- L79 `predict(X)`
- L96 `fit(X, y)`
- L121 `_fit_torch_model(X, y)`
- L137 `forward(x)`
- L159 `predict_proba(X)`
- L183 `_predict_proba_torch(X)`
- L200 `predict(X)`
- L204 `predict_proba_with_uncertainty(X)`
- L240 `_predict_proba_with_uncertainty_torch(X)`
- L271 `add_prediction(confidence, is_correct)`
- L275 `get_calibration_error()`
- L298 `get_reliability_diagram()`
- L329 `predict_with_uncertainty(X)`
- L357 `calibrate(X_cal, y_cal)`

## src/core/rl/dqn.py （1 个）
- L26 `forward(x)`

## src/core/rl/ppo.py （2 个）
- L25 `forward(x)`
- L42 `forward(x)`

## src/core/self_learning.py （32 个）
- L208 `label()`
- L212 `color_tag()`
- L289 `to_dict()`
- L325 `to_display_text()`
- L462 `_load_history()`
- L480 `_save_history()`
- L491 `_load_suggestion_history()`
- L509 `_save_suggestion_history()`
- L716 `record_suggestion_outcome(suggestion_id, status, actual_effect, notes)`
- L740 `get_suggestion_history(status_filter, limit)`
- L751 `get_suggestion_statistics()`
- L813 `calculate_dynamic_threshold(history)`
- L846 `mann_kendall_test(series)`
- L889 `compute_comprehensive_score(history)`
- L949 `check_performance_alert()`
- L1057 `_mk_trend_recent()`
- L1065 `evaluate_recent_performance(window)`
- L1123 `should_trigger_retrain()`
- L1272 `_determine_priority(accuracy_drop_pct, current_acc, trend)`
- L1285 `_estimate_optimization_effect(category, current_acc, historical_stats)`
- L1332 `_compute_accuracy_drop()`
- L1350 `_generate_parameter_suggestions(perf, mk, comp, alert)`
- L1461 `_generate_data_and_model_suggestions(perf, mk, comp, alert)`
- L1691 `_get_similar_historical_stats(category_prefix)`
- L1712 `generate_structured_suggestions()`
- L2898 `generate_optimization_suggestions()`
- L2983 `_load_param_baseline()`
- L2992 `_save_param_baseline(baseline)`
- L3587 `_cf_record(rec, adopted, reason)`
- L3703 `get_suggestion_report()`
- L3737 `flush()`
- L3742 `get_summary()`

## src/core/training/early_stopping.py （1 个）
- L314 `step(epoch, validation_score, metrics)`

## src/core/training/lr_scheduler.py （6 个）
- L124 `_compute_lr()`
- L150 `_is_better(current, best)`
- L164 `_compute_lr()`
- L167 `step(epoch, metrics)`
- L209 `_compute_lr()`
- L222 `_compute_lr()`

## src/core/utils/atomic_io.py （3 个）
- L58 `atomic_write_text(path, content)`
- L84 `atomic_write_json(path, obj)`
- L101 `atomic_write_pickle(path, obj)`

## src/core/utils/error_handler.py （6 个）
- L696 `decorator(func)`
- L698 `wrapper()`
- L804 `decorator(func)`
- L806 `wrapper()`
- L841 `decorator(func)`
- L848 `wrapper()`

## src/core/utils/errors.py （19 个）
- L43 `to_dict()`
- L194 `log_operation_start(operation, details)`
- L197 `log_operation_success(operation, duration_ms, result_summary)`
- L206 `log_operation_failure(operation, error, duration_ms)`
- L213 `log_operation_warning(operation, message, details)`
- L218 `log_recovery_attempt(operation, attempt, max_attempts, strategy)`
- L225 `log_fallback_used(operation, fallback_type, reason)`
- L279 `_execute_with_retry(func)`
- L331 `store(key, value)`
- L337 `get(key)`
- L342 `get_latest()`
- L348 `clear()`
- L351 `has(key)`
- L469 `decorator(fn)`
- L471 `wrapper()`
- L526 `decorator(fn)`
- L528 `wrapper()`
- L606 `decorator(fn)`
- L608 `wrapper()`

## src/core/utils/logger.py （6 个）
- L37 `format(record)`
- L45 `format(record)`
- L218 `decorator(func)`
- L219 `wrapper()`
- L235 `decorator(func)`
- L236 `wrapper()`

## src/core/utils/parallel.py （4 个）
- L162 `wrapper(args)`
- L234 `decorator(func)`
- L236 `wrapper()`
- L242 `parallel_method(iterable)`

## src/core/utils/safe_eval.py （1 个）
- L102 `_eval_node(node, variables, funcs)`

## src/core/utils/sklearn_compat.py （4 个）
- L22 `patched_check_X_y(X, y)`
- L27 `patched_check_array(array)`
- L39 `patch_monotonic_cst()`
- L59 `_support_missing_values(X)`

## src/core/utils/unified_error_handler.py （2 个）
- L562 `decorator(func)`
- L563 `wrapper()`

## src/core/workflow/orchestrator.py （29 个）
- L143 `_init_state()`
- L215 `_get_current_cycle_date()`
- L226 `_load_state()`
- L282 `_get_cycle_date_from_datetime(dt)`
- L325 `_save_state()`
- L345 `get_workflow_status()`
- L348 `get_current_workflow_state()`
- L351 `get_task_status(task_name)`
- L356 `can_start_task(task_name)`
- L366 `get_next_pending_task()`
- L373 `start_task(task_name)`
- L394 `complete_task(task_name, result)`
- L446 `fail_task(task_name, error)`
- L477 `reset_workflow()`
- L482 `get_task_result(task_name)`
- L487 `get_task_error(task_name)`
- L501 `should_execute_early(task_name)`
- L521 `get_early_executable_tasks()`
- L528 `get_retry_count(task_name)`
- L533 `increment_retry_count(task_name)`
- L543 `can_retry(task_name)`
- L546 `get_retry_delay(task_name)`
- L556 `reset_retry_count(task_name)`
- L564 `detect_missed_tasks(current_time)`
- L630 `get_missed_tasks()`
- L633 `should_catchup_task(task_name)`
- L669 `get_catchup_candidates()`
- L676 `mark_task_catchup_started(task_name)`
- L687 `clear_missed_tasks()`

## src/platforms/artifact_bus.py （2 个）
- L33 `_artifact(name, producer, consumer, path, schema_version, status...)`
- L149 `_path(name)`

## src/research/continuous_review.py （18 个）
- L71 `warning(msg)`
- L263 `_load_state()`
- L277 `_save_state(st)`
- L285 `_build_inference_record(period, rec, verified)`
- L348 `record_cycle()`
- L432 `load()`
- L468 `build()`
- L505 `save()`
- L532 `track(window)`
- L684 `_load_library()`
- L693 `mine()`
- L889 `_clamp(key, val)`
- L934 `propose(kb, links)`
- L1067 `orchestrate(cfg, run_logger)`
- L1191 `_write_ledger(report)`
- L1215 `_write_status(report, elapsed)`
- L1234 `_write_markdown(report, kb, links, mined, proposed, kg_fb...)`
- L1331 `run_once(cfg)`

## src/research/experiment_runner.py （1 个）
- L62 `to_dict()`

## src/research/feature_combinator.py （8 个）
- L27 `register_op(name)`
- L28 `deco(fn)`
- L36 `_op_diff(s)`
- L41 `_op_rollmean(s)`
- L46 `_op_rollstd(s)`
- L51 `_op_lag(s)`
- L56 `_op_zscore(s)`
- L64 `_op_interact(s)`

## src/research/hyperparam_validator.py （1 个）
- L73 `_feature_cols(df)`

## src/research/legacy_yield_audit.py （5 个）
- L52 `_build_features(history_slice)`
- L152 `fn(history_slice, feat_slice, k)`
- L170 `legacy_yield_B_baseline(history_slice, feat_slice, k)`
- L181 `legacy_yield_S_slim(history_slice, feat_slice, k)`
- L190 `legacy_yield_G_gated(history_slice, feat_slice, k)`

## src/research/logic_registry.py （4 个）
- L49 `deco(fn)`
- L59 `get_logic(name)`
- L89 `empirical_frequency(history_slice, feat_slice, k)`
- L103 `recency_weighted_frequency(history_slice, feat_slice, k)`

## src/research/production_logics.py （2 个）
- L35 `_load_archive()`
- L58 `production_archive_baseline(history_slice, feat_slice, k)`

## src/research/research_ledger.py （3 个）
- L25 `append_record(rec)`
- L32 `load_ledger()`
- L48 `summary()`

## src/research/research_to_training_bridge.py （1 个）
- L49 `_load_ledger_edges()`

## src/research/review_to_research_bridge.py （4 个）
- L67 `_strategy_hypotheses()`
- L105 `_hyperparam_hypotheses()`
- L121 `_mk_hp_hyp(item)`
- L139 `_kg_hypotheses()`

## src/research/rolling_window_monitor.py （4 个）
- L55 `from_dict(cls, d)`
- L157 `load_data()`
- L166 `run(df, run_logger)`
- L289 `main(cfg_dict)`

## src/tools/api_layer.py （17 个）
- L67 `to_dict()`
- L90 `to_dict()`
- L196 `_get_registry()`
- L201 `_create_context()`
- L213 `root()`
- L222 `health_check()`
- L233 `list_tools(_)`
- L252 `get_tool_info(tool_name, _)`
- L261 `execute_tool(tool_name, request, _)`
- L297 `execute_batch(request, _)`
- L353 `run_workflow(request, _)`
- L394 `list_workflow_templates(_)`
- L405 `registry_stats(_)`
- L481 `_setup_routes()`
- L486 `handle_list_tools(params)`
- L496 `handle_health(params)`
- L503 `handle_execute(params)`

## src/tools/application_tools.py （45 个）
- L107 `execute(ctx)`
- L319 `_extract_recent_original(raw_data)`
- L330 `_build_confidence_analysis(sections)`
- L378 `_generate_risk_alerts(sections)`
- L464 `_build_report_summary(report)`
- L562 `execute(ctx)`
- L660 `_resolve_features(ctx, registry, period, recent_numbers, auto_load)`
- L674 `_features_from_numbers(ctx, registry, numbers)`
- L705 `_features_from_period(ctx, registry, period)`
- L750 `_build_recent_from_numbers(numbers)`
- L758 `_format_quick_output(predictions, summary, top_k)`
- L815 `_generate_quick_summary(best_pick, confidence)`
- L903 `execute(ctx)`
- L1078 `_filter_by_period_range(df, start_p, end_p)`
- L1086 `_extract_backtest_recent(train_slice)`
- L1095 `_compute_period_metrics(prediction, actual, top_k)`
- L1142 `_build_backtest_report(cls, results, preds, actuals, start_p, end_p...)`
- L1242 `_suggest_optimal_params(results, current_strategy)`
- L1353 `execute(ctx)`
- L1454 `_compute_group_metrics(predictions, actuals, top_n)`
- L1496 `_compare_positions(preds_a, preds_b, actuals, top_n)`
- L1531 `_significance_test(acc_a, acc_b)`
- L1590 `_approx_normal_cdf(x)`
- L1594 `_compute_win_loss(preds_a, preds_b, actuals, top_n)`
- L1641 `_generate_conclusion(label_a, label_b, m_a, m_b, wl, sig)`
- L1671 `_make_recommendation(label_a, label_b, m_a, m_b, wl, sig)`
- L1703 `_safe_pct_diff(a, b)`
- L1788 `execute(ctx)`
- L2196 `execute(ctx)`
- L2292 `_check_accuracy_drop(metrics, thresh, ctx)`
- L2342 `_check_model_health(metrics, thresh)`
- L2387 `_check_data_drift(metrics, thresh)`
- L2423 `_check_custom_metrics(metrics, thresh)`
- L2448 `_generate_actions(alerts, status, thresh)`
- L2516 `_summarize_trend(history)`
- L2624 `execute(ctx)`
- L2697 `_serialize(data, fmt, options)`
- L2711 `_to_json(data, options)`
- L2718 `_to_csv(data, options)`
- L2726 `_to_excel_data(data, options)`
- L2731 `_write_excel(df, path, options)`
- L2741 `_to_markdown(data, options)`
- L2760 `_to_html(data, options)`
- L2791 `_convert_to_dataframe(data, flatten)`
- L2820 `_flatten_dict(d, parent_key, sep)`

## src/tools/async_support.py （5 个）
- L265 `_predict_one(idx, features)`
- L317 `_compute_batch_summary(results, uncertainties)`
- L407 `max_workers()`
- L411 `max_workers(value)`
- L689 `_run_one(tool, args)`

## src/tools/base.py （3 个）
- L45 `to_dict()`
- L261 `count()`
- L325 `decorator(cls)`

## src/tools/core_tools.py （14 个）
- L59 `execute(ctx)`
- L112 `_build_prediction_summary(result, top_k)`
- L164 `execute(ctx)`
- L226 `_compute_batch_statistics(batch_results, uncertainties)`
- L282 `execute(ctx)`
- L359 `_run_feature_selector(ctx, df_featured, n_features)`
- L397 `execute(ctx)`
- L480 `execute(ctx)`
- L605 `execute(ctx)`
- L691 `_generate_weight_suggestions(current_weights, ci_summary, global_info, adjustment_result)`
- L768 `execute(ctx)`
- L843 `_compute_accuracy(prediction, actual)`
- L858 `_compute_hit_rate(prediction, actual)`
- L897 `execute(ctx)`

## src/tools/infrastructure.py （20 个）
- L102 `_detect_format(path)`
- L122 `_load_from_file(path)`
- L139 `_preprocess(df)`
- L190 `execute(ctx)`
- L361 `_ensure_cache_store(ctx, max_size)`
- L378 `_is_expired(entry)`
- L385 `execute(ctx)`
- L615 `_resolve_env_override(key_path)`
- L625 `_parse_env_value(value)`
- L640 `_navigate_config(config, keys)`
- L655 `_get_section(config, section_name)`
- L665 `execute(ctx)`
- L843 `_build_log_message(message, extra, ctx)`
- L855 `_persist_to_file(message, level, extra, ctx)`
- L873 `execute(ctx)`
- L1003 `_check_required_columns(df, required)`
- L1013 `_check_types(df, rules)`
- L1038 `_detect_anomalies(df, rules)`
- L1084 `_clean_data(df, rules, anomaly_report)`
- L1129 `execute(ctx)`

## src/tools/orchestrator.py （9 个）
- L57 `to_dict()`
- L89 `to_dict()`
- L101 `step_count()`
- L105 `error_count()`
- L109 `failed_steps()`
- L297 `target()`
- L620 `_run_step(step)`
- L814 `_bounded_run(step)`
- L1156 `_resolve_value(val)`

## src/utils/pl5_process_identity.py （3 个）
- L73 `_norm(text)`
- L163 `read_runtime_pids(pid_file)`
- L178 `clear_runtime_pid(pid_file)`

## src/utils/pl5_process_manager.py （1 个）
- L77 `is_pl5_process(cmdline, process_name, cwd)`

