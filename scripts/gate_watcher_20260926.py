# -*- coding: utf-8 -*-
"""GATE 哨兵守望器（2026-09-26 轮，增强版判据）
判据（09-23/09-24 教训固化）：
1. 必须先「已见 running 初始化」（fresh）→ 之后 status != running 即出判定；
2. 或文件存在且 mtime >= 当日 21:55 且 status != running → 直接出判定；
3. 旧残留退出文件（mtime < 今日 21:55）一律忽略，防假判定。
超时 6600s 无判定 → exit 4（WATCHER_TIMEOUT_NO_DECISION）。
"""
import json
import os
import sys
import time

os.chdir(r'F:\PL5')
LOG_PATH = 'logs/gate_watcher_20260926.log'
EXIT_FILE = 'logs/pre_cycle_audit_exit.json'
DEADLINE = time.time() + 6600

def _today_anchor():
    s = time.strftime('%Y-%m-%d') + ' 21:55:00'
    return time.mktime(time.strptime(s, '%Y-%m-%d %H:%M:%S'))

TODAY_ANCHOR = _today_anchor()
_seen_running = False

def log(msg):
    line = '%s %s' % (time.strftime('%H:%M:%S'), msg)
    print(line, flush=True)
    with open(LOG_PATH, 'a', encoding='utf-8') as f:
        f.write(line + '\n')

def main():
    global _seen_running
    log('WATCHER_START pid=%s anchor21:55=%s deadline=%s' % (
        os.getpid(),
        time.strftime('%H:%M:%S', time.localtime(TODAY_ANCHOR)),
        time.strftime('%H:%M:%S', time.localtime(DEADLINE))))
    while time.time() < DEADLINE:
        d = {}
        updated_at = None
        try:
            with open(EXIT_FILE, 'r', encoding='utf-8') as f:
                d = json.load(f)
            updated_at = os.stat(EXIT_FILE).st_mtime
        except Exception:
            d = {}
        status = d.get('status')
        fresh = updated_at is not None and updated_at >= TODAY_ANCHOR
        if status == 'running' and fresh:
            if not _seen_running:
                _seen_running = True
                log('SEEN_RUNNING audit initialized (updated_at fresh)')
        elif status is not None and status != 'running' and (fresh or _seen_running):
            ua = time.strftime('%H:%M:%S', time.localtime(updated_at)) if updated_at else 'n/a'
            log('GATE_DETERMINED exit_code=%s status=%s updated_at=%s' % (
                d.get('exit_code'), status, ua))
            sys.exit(0)
        time.sleep(20)
    log('WATCHER_TIMEOUT_NO_DECISION at ' + time.strftime('%H:%M:%S'))
    sys.exit(4)

if __name__ == '__main__':
    main()
