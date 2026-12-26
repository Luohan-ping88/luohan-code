# PL5 生产基线紧凑快照 20261226_1732

- 快照 ID：`snapshot_20261226_1732`
- 创建时间：`2026-12-26T17:34:08+08:00`
- 数据最新期号：`2026345`（日期 `2026-12-25`）
- 系统版本：`V10.4`
- 来源 commit：`bb6cb690744ab8525120bb3513f2b58e57d646d6`
- 当前模型 pkl：`models/enhanced_predictor_v10.pkl`
  - SHA256：`42dd411e94bb3321b07594af2c9276a40af2bb1ed44f564ddcab9fc403bfc4bf`
  - 大小：6,368,469 字节
- 紧凑包：`pl5-production-snapshot-compact-20261226_1732.zip`
  - SHA256：`d07c9da0cf2b20e70d5b93ef5d5377a1248973cae8c791fddbcf3a0a52b6eafb`
  - 大小：3,161,153 字节
  - 内容：processed CSV（`data/processed/pl5_processed.csv`）+ 当前 pkl（`models/enhanced_predictor_v10.pkl`）+ 特征配置（`models/feature_config_v9.json`）等紧凑运行态文件；完整清单与哈希见 `manifest.json`。不含 logs、config 密钥、邮件报告或 `.git`。
- full 归档路径：`F:\cloud\pl5-snapshots\snapshot_20261226_1732\full`（data 440 个文件 / 12,936,228 字节，models 115 个文件 / 67,820,088 字节，本机快照目录）
- 本目录 `manifest.json` 为 `compact/manifest.json` 的副本。
