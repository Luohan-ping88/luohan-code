# 超智能自学习系统 — 统一错误码表（单源文档）

> **版本**: v1.0（2026-09-19，M1 协议骨架）
> **地位**: `reason_codes` 受控枚举的**唯一单源**；`src/core/self_learn_loop/error_codes.py` 与本文件**双向同步**，
> 由 `tests/unit/test_error_codes_sync.py` 契约测试锁死（解析本文件表格 ≡ py 词表，严格等值，对齐
> `OBSERVATION_CATEGORIES` frozenset 等值契约范式）。**禁止自由文本 reason**——新增 reason 必须先改本表再改 py，测试不过即拦。
> 依据：SDD Spec v2.1 §2.2 / §2.3。

## 1. 响应主 code（4 值）

| code | 语义 |
|---|---|
| SUCCESS | 建议按 decision 执行/归口（apply / gray） |
| REJECTED | 拦截、转人工或幂等回放（review / observe） |
| DEGRADED | 降级执行（fallback） |
| ERROR | 拒绝执行，告警（内部异常；decision 强制 fallback） |

## 2. reason_codes 受控枚举（15 值）

`类别`：`primary` = 该 reason 决定所属 code；`attach` = 附加型标记，可附加于允许的 code 组（不改变归属）。

| reason_code | 归属 code | 类别 | 语义 |
|---|---|---|---|
| SHADOW_PERIOD | SUCCESS | attach | gray 影子期标记（影子跟踪中，未提权） |
| INVALID_INPUT | REJECTED | primary | 请求字段非法（UUID / 时区 / 恒值字段 / 枚举越界） |
| CONTRACT_MISMATCH | REJECTED | primary | 特征快照与 feature_version_manager 契约不一致 |
| GATE_BELOW_THRESHOLD | REJECTED | primary | 准入/信号门 BELOW_GATE（未达准入门，非否决） |
| OBSERVED_NOT_CONFIRMED | REJECTED | primary | 观察类归口：仅记录 observations，未达确认（映射 P-4 归口行为） |
| NEED_HUMAN_REVIEW | REJECTED | primary | 不确定度高/异议样本多，转人工评审 |
| IDEMPOTENT_REPLAY | REJECTED | primary | 幂等回放：返回同 request_id 首次响应的缓存副本（追加标记，原 reasons 保留） |
| RISK_CLAMPED | REJECTED | attach | risk_level=high 钳制发生（decision 被强制收敛到 observe/fallback；可附加于 REJECTED/DEGRADED） |
| FALLBACK_ACTIVATED | DEGRADED | primary | fallback 路径激活 |
| CIRCUIT_BREAKER_TRIPPED | DEGRADED | primary | 熔断器跳闸 |
| STRUCTURALLY_UNREACHABLE | DEGRADED | primary | 门/链路结构性不可达（check_reachability fail-closed） |
| DEPENDENCY_DOWN | DEGRADED | primary | 依赖服务异常/超时 |
| CONSUMER_MISSING | ERROR | primary | 指标/产出无消费者声明（R4 拦截） |
| INTERNAL_ERROR | ERROR | primary | 内部未分类异常 |
| SECURITY_VIOLATION | ERROR | primary | 安全校验失败（如 request_id 非法注入企图） |

## 3. code ↔ decision 规范映射（5 decision 全覆盖）

| decision | code |
|---|---|
| apply | SUCCESS |
| gray | SUCCESS |
| review | REJECTED |
| observe | REJECTED |
| fallback | DEGRADED |

（ERROR 无专属 decision：内部异常时 decision 强制 fallback + code=ERROR。）

## 4. 同步规则

1. 本文件 §2 表格为 reason 单源；`error_codes.py.REASONS` 与之严格等值（reason 名、归属 code、类别三元组全等）。
2. 本文件 §3 表格为映射单源；`error_codes.py.CODE_BY_DECISION` 与之严格等值。
3. 变更流程：先改本文件 → 跑 `pytest tests/unit/test_error_codes_sync.py -q`（应红）→ 改 `error_codes.py` → 测试转绿 → 提交。禁止只改一侧。
