# -*- coding: utf-8 -*-
"""
KG 优化「真落地」受控验证（安全、可还原、try/finally 守护）
==========================================================
模拟一次真实生产调用：analyze_and_send 现在会把适配器选中的策略写入归档
(save_prediction(..., strategy=_live_strategy))。本脚本：
  1) 备份 archive + graph.db（项目内路径，非 /tmp）
  2) 向「最新一期」归档记录注入 strategy='rfe'（模拟生产写入）
  3) 真实 ingest（rebuild graph.db）
  4) 断言该期 pred:{period} 的 GENERATED_BY 为真实边（无 proxy）
  5) finally 中还原 archive（SHA256 校验字节一致）+ 还原 graph.db + 清理备份
证明：归档策略字段 -> KG 真实 GENERATED_BY 的整条链路确实工作。
"""

import hashlib
import json
import os
import shutil
import sys

ROOT = "F:/PL5"
sys.path.insert(0, ROOT)  # 让 `from src.core...` 可解析
ARCH = os.path.join(ROOT, "data", "archive", "prediction_archive.json")
KGDB = os.path.join(ROOT, "knowledge_graph", "graph.db")
BACK_ARCH = os.path.join(ROOT, "data", "archive", "_landing_test_backup.json")
BACK_DB = os.path.join(ROOT, "knowledge_graph", "_landing_test_backup.db")


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


before = sha(ARCH)
print("archive sha(before)=", before[:16])
shutil.copyfile(ARCH, BACK_ARCH)
if os.path.exists(KGDB):
    shutil.copyfile(KGDB, BACK_DB)

latest = None
try:
    # 注入：模拟生产把策略写入最新一期
    with open(ARCH, encoding="utf-8") as _f:
        d = json.load(_f)

    latest = max(d.keys())
    d[latest]["strategy"] = "rfe"
    with open(ARCH, "w", encoding="utf-8") as _f:
        json.dump(d, _f, ensure_ascii=False, indent=1)

    print("injected strategy='rfe' into archive period", latest)

    # 真实 ingest
    from src.core.knowledge_graph import KnowledgeGraph

    kg = KnowledgeGraph()
    kg.ingest(verbose=False)
    cur = kg.db.cursor()
    rows = cur.execute(
        "SELECT target, properties FROM edges WHERE source=? AND type='GENERATED_BY'",
        (f"pred:{latest}",),
    ).fetchall()
    kg.close()
    print("GENERATED_BY edges for pred:%s ->" % latest, rows)
    real = [r for r in rows if json.loads(r[1]).get("proxy") is None]
    proxy = [r for r in rows if json.loads(r[1]).get("proxy") is True]
    assert len(real) >= 1, f"FAIL: 无真实 GENERATED_BY (real={len(real)})"
    assert len(proxy) == 0, f"FAIL: 出现 proxy 边 (proxy={len(proxy)})"
    print("LANDING OK: 注入策略 -> 真实 GENERATED_BY（无 proxy），链路打通")
finally:
    # 无论如何还原仓库到字节一致
    shutil.copyfile(BACK_ARCH, ARCH)
    if os.path.exists(BACK_DB):
        shutil.copyfile(BACK_DB, KGDB)
    after = sha(ARCH)
    print("archive sha(after) =", after[:16])
    if after == before:
        print("RESTORE OK: archive 字节一致")
    else:
        print("WARN: archive sha 不一致！需人工检查")
    try:
        os.remove(BACK_ARCH)
        if os.path.exists(BACK_DB):
            os.remove(BACK_DB)
        print("CLEANUP OK: 备份已删")
    except Exception as e:
        print("CLEANUP note:", e)
