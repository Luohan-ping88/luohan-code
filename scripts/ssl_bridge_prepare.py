# -*- coding: utf-8 -*-
"""把 SSL 离线对照报告固化为**稳定快照**，供桥接层只读消费。

只写 ``.tmp/ssl_bridge/``；⛔ 绝不写 config/ logs/ models/ data/ health/ 等生产哨兵根。

用法：
    venv/Scripts/python.exe scripts/ssl_bridge_prepare.py
    venv/Scripts/python.exe scripts/ssl_bridge_prepare.py --source <control_report.json> --out <active.json>

产物：
    .tmp/ssl_bridge/active.json          原样字节快照（tmp + os.replace 原子写）
    .tmp/ssl_bridge/active.json.sha256   sha256 文本（可选填入 config/ssl_bridge.json 的 artifact_sha256 做字节级严格校验）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ".tmp/ssl_pretrain_20261106/control_report.json"
DEFAULT_OUT = ".tmp/ssl_bridge/active.json"
_REQUIRED_KEYS = (
    "report_version", "generated_at", "final_verdict", "snapshot_sha256",
    "online_delta_s", "config_snapshot",
)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="固化 SSL 离线产物为稳定快照（只写 .tmp/）")
    ap.add_argument("--source", default=DEFAULT_SOURCE, help="源 control_report.json 的相对路径")
    ap.add_argument("--out", default=DEFAULT_OUT, help="快照输出路径（必须在 .tmp/ 下）")
    args = ap.parse_args(argv)

    src = (ROOT / args.source).resolve()
    out = (ROOT / args.out).resolve()
    tmp_root = (ROOT / ".tmp").resolve()
    if not out.is_relative_to(tmp_root):
        print(f"ERROR: --out 必须落在 .tmp/ 下，实际 {out}", file=sys.stderr)
        return 2
    if not src.exists():
        print(f"ERROR: 源产物不存在: {src}", file=sys.stderr)
        return 2

    try:
        raw = src.read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"ERROR: 源产物读取/解析失败: {exc!r}", file=sys.stderr)
        return 2
    if not isinstance(data, dict):
        print("ERROR: 源产物根节点必须是 JSON 对象", file=sys.stderr)
        return 2
    missing = [k for k in _REQUIRED_KEYS if k not in data]
    if missing:
        print(f"ERROR: 源产物缺少必需键: {missing}", file=sys.stderr)
        return 2
    # 【2026-11-08 客户令「一切按照智能决策为主，无需经过客户拍板」】
    # 可固化终态 = SSL 门自动裁决的两态：NOT_ADMITTED（未过门）与 PASS（过门即自动准入）。
    # 即 SSL 门 PASS 后无需任何人工批准即可固化为主链快照；其余未知 verdict 仍拒绝。
    _FREEZABLE_VERDICTS = ("NOT_ADMITTED", "PASS")
    if str(data["final_verdict"]) not in _FREEZABLE_VERDICTS:
        print(f"ERROR: 源产物 final_verdict={data['final_verdict']!r} 不在可固化终态 "
              f"{_FREEZABLE_VERDICTS} 内（NOT_ADMITTED=未过门 / PASS=门过自动准入）",
              file=sys.stderr)
        return 2

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_bytes(raw)
    os.replace(str(tmp), str(out))  # 原子替换，避免读者看到半写文件
    digest = hashlib.sha256(raw).hexdigest()
    (out.parent / (out.name + ".sha256")).write_text(digest + "\n", encoding="utf-8")

    print("SSL_BRIDGE_PREPARE_OK")
    print(f"source         = {args.source}")
    print(f"out            = {args.out} ({len(raw)} bytes)")
    print(f"sha256         = {digest}")
    print(f"report_version = {data['report_version']}")
    print(f"verdict        = {data['final_verdict']}")
    print(f"generated_at   = {data['generated_at']}")
    print("如需字节级严格校验，请把 sha256 填入 config/ssl_bridge.json 的 artifact_sha256；")
    print("留空则只校验结构 / 版本 / verdict 白名单（产物重生成不会失效）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
