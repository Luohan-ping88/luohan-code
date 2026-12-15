"""把云端各阶段退出码合成一个最终退出码（供 run_cycle.sh 调用）。

为什么需要
----------
原先 ``run_cycle.sh`` 对 ``git pull`` 失败与 ``publish_results.sh`` 失败只打 WARN，
最终仍 ``exit 0``：systemd unit 显示成功，但心跳/产物没进仓库，
方案 B 反而每天判定断档 —— 一边绿一边红，故障被掩盖。
这里把"哪一阶段失败"编码成确定性的退出码，让 unit、日志与告警口径一致。

优先级（取最严重者）：
  1 日循环本身失败
  2 心跳写入失败（方案 B 直接看不到状态）
  3 产物回写失败（仓库没有新产物，方案 B 会判断档）
  4 代码拉取失败（用旧代码跑完，结果可能过期）
  0 全部正常
"""

from __future__ import annotations

import argparse

REASON_TEXT = {
    0: "全部正常",
    1: "日循环失败",
    2: "心跳写入失败",
    3: "产物回写失败",
    4: "代码拉取失败",
}


def combine(cycle_rc: int = 0, heartbeat_rc: int = 0, publish_rc: int = 0, pull_rc: int = 0) -> int:
    """按严重程度合成最终退出码。"""
    if cycle_rc != 0:
        return 1
    if heartbeat_rc != 0:
        return 2
    if publish_rc != 0:
        return 3
    if pull_rc != 0:
        return 4
    return 0


def describe(code: int) -> str:
    return REASON_TEXT.get(int(code), f"未知状态 {code}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="合成云端日循环最终退出码")
    parser.add_argument("--cycle", type=int, default=0)
    parser.add_argument("--heartbeat", type=int, default=0)
    parser.add_argument("--publish", type=int, default=0)
    parser.add_argument("--pull", type=int, default=0)
    parser.add_argument("--text", action="store_true", help="同时输出中文原因")
    args = parser.parse_args(argv)

    code = combine(args.cycle, args.heartbeat, args.publish, args.pull)
    if args.text:
        print(f"{code} {describe(code)}")
    else:
        print(code)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
