# gate_v2 影子双写·真实数据对照（2026-12-26）

- 仓库：`/workspace/luohan-code-5p08g7lh`
- 数据：`prediction_archive.json` 96 期 / 480 个位置-期；`raw_model_scores.jsonl` 530 个位置-期
- 生产同款接线方法：`AutoSchedulerV8._emit_gate_v2_shadow`（评估链 + 预测链各一次）

## 1. 零漂移

| 检查 | 结果 |
|---|---|
| evaluation_result SHA256 前后一致 | PASS |
| legacy 裁决块 SHA256 前后一致 | PASS |
| `off` 模式写入条数 | 0（文件存在=False）|

## 2. 双写规模

- 评估链记录：9 条；预测链记录：9 条；JSONL 共 18 行

## 3. 旧裁决 → gate_v2 裁决（同一输入）

| 旧 → 新 | 条数 |
|---|---|
| HOLD -> FAIL | 12 |
| HOLD -> INCONCLUSIVE | 4 |
| INSUFFICIENT -> INCONCLUSIVE | 2 |

## 4. 分歧原因

| 原因码 | 条数 |
|---|---|
| `agree_insufficient` | 2 |
| `v2_has_power_to_reject` | 12 |
| `v2_underpowered_not_hold` | 4 |

## 5. 可追溯性

每条记录均含：`legacy`（旧裁决原样）、`gate_v2`/`gate_v2_explore`（新三态）、
`evidence`（n / delta_sum / sigma）、`divergence`（agree + 原因码 + 说明）、
`decision_authority=legacy`、`applied=false`。样例见 JSON 的 `traceability_sample`。
