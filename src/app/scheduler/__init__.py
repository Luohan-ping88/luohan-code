"""PL5 调度器增量拆分子包（SDD Task-02·2026-09-15）。

将 ``src.app.auto_scheduler_v8`` 中稳定、可独立演化的逻辑迁出到此子包，
原模块保持为「入口门面（facade）」：维持 ``src.app.auto_scheduler_v8`` 模块路径
（monitor/sentinel_service.py 以 ``python -m src.app.auto_scheduler_v8`` 启动，
src/utils/pl5_process_identity.py 以 MODULE_ENTRY 识别进程），并重导出所有公开符号。

只搬不改：本子包内函数/类保持原行为；崩溃恢复/运行锁区段（X-04）仍冻结在原文件。
"""
