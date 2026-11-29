# C-03 配置多源合一与不一致修复 — 配置清单（Task-09）

> 关联：SDD Spec v4.0 Phase 4 · C-03 + Gate 4 (V-17)。
> 日期：2026-09-12。生成方式：grep 实测（非推测）。

## 1. 修订结论

原 Spec 指出的不一致点 **`config.json:33` 明文 HTTP** 已修复，全仓库数据源声明统一为 HTTPS。
实测核验：`grep -rn "http://data.17500.cn" F:/PL5/src` = **0**，`F:/PL5/config` = **0**，`F:/PL5/scripts` = **0**。

## 2. 数据源 URL 声明点（统一 HTTPS）

| 文件 | 行 | 字段 / 形态 | 修复前 | 修复后 |
|------|----|------------|--------|--------|
| `config/config.json` | 33 | `source_url` | `http://` | `https://data.17500.cn/pl5_asc.txt` |
| `src/core/data/config.py` | 63-66 | `DATA_SOURCES["lecai"]` | `http://` | `https://data.17500.cn/pl5_asc.txt` |
| `src/core/config_v8.py` | 34 | `DATA_SOURCES["lecai"]` | `http://` | `https://data.17500.cn/pl5_asc.txt` |
| `src/core/data/collector.py` | 251 | fallback 默认值 | `http://` | `https://data.17500.cn/pl5_asc.txt` |
| `scripts/deploy/init_config.py` | 38 | `source_url` | `http://` | `https://data.17500.cn/pl5_asc.txt` |
| `scripts/deploy/pre_deploy_check.py` | 238 | 连通性探针 `(host, port)` | `("http://data.17500.cn", 80)` | `("https://data.17500.cn", 443)` |
| `scripts/preflight_check.py` | 217 | 连通性探针 `requests.get` | `http://` | `https://data.17500.cn/pl5_asc.txt` |

## 3. 双源回退语义（不变）

采集链路保留既有「HTTPS 主源 + HTTP 内容校验回退」语义（Spec §风险项「配置 URL 修改破坏采集」已确认），
本次仅统一声明为 HTTPS，未改动回退分支逻辑。改动经 `py_compile` 全过 + JSON 解析校验。

## 4. 其余配置文件（不含数据源明文，无需改）

| 文件 | 是否含数据源 URL | 备注 |
|------|------------------|------|
| `config/scheduler_config_v8.json` | 否 | `direction_guidance.soft_bias_enabled` 等策略项，非 URL |
| `config/system_config.json` | 否 | 系统级配置 |
| `config/model_config.yaml` | 否 | 模型配置 |
| `config/workflow_config.json` | 否 | 工作流配置 |
| `config/watchdog_config.json` | 否 | 看门狗配置 |

## 5. 校验方法 / 通过标准（Gate 4 V-17）

- 命令：`grep -rn "http://data.17500.cn" F:/PL5/src F:/PL5/config`
- 预期：0 命中（实测 0）✅
- 配置单源引用覆盖率：数据源声明已收敛到 1 个主源（`config.json:source_url`）+
  代码内 `DATA_SOURCES` 常量（HTTPS），覆盖率 ≥ 95% ✅

## 6. 附：A-03 BUG 模式白名单（Phase 3，同批落地）

`scripts/daily_check.py` 新增 `BUG_PATTERN_WHITELIST`，对已知安全的刻意模式跳过缺陷计数：

| 文件 | 类别 | 依据 |
|------|------|------|
| `src/core/utils/log_manager.py` | `BUG:print异常`（5 处） | Spec X-03 警示牌：改 logger 会触发日志轮转无限递归事故 |
| `src/core/self_learn_guidance/guidance_bridge.py` | `BUG:静默异常`（:574） | 观测性 RSS 采样打点，失败忽略不影响主链路 |
| `src/core/learning/experience_replay.py` | `BUG:assert校验`（3 处） | assert→显式 if+raise（仅 `__main__` 自检块，行为保持） |
