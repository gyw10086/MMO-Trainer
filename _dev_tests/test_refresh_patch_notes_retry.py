# -*- coding: utf-8 -*-
"""`tools/refresh_patch_notes.py` 的重试逻辑

为什么需要它：Actions 机房到腾讯活动接口偶发被对端直接掐连接
（`RemoteDisconnected('Remote end closed connection without response')`），
2026-12-08 那次就是这样红的 —— 同一个提交之前连续成功 6 次。偶发抖动不该
让人收到失败邮件，所以加了 3 次重试。

这里用本地服务器**真的掐连接**来验，不是读代码：
  * 掐 2 次 → 第 3 次拿到数据
  * 一直掐 → 试满 3 次后抛出（不能假装成功，否则工作流不会开 Issue）
  * 404 → 只请求 1 次（我们自己错了，重试没意义）
  * 429 → 重试到上限（限流，过一会儿可能就好）
"""
import importlib.util
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'tools', 'refresh_patch_notes.py')

spec = importlib.util.spec_from_file_location('refresh_patch_notes', SCRIPT)
rpn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rpn)

# 真实间隔是 2s / 5s，测一次要 7 秒；这里清零，只验「重试了几次、结果对不对」
rpn.RETRY_DELAYS = (0, 0)

FAILED = []
COUNT = [0]

STATE = {'hit': 0, 'drop': 0, 'status': 200}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        STATE['hit'] += 1

        if STATE['hit'] <= STATE['drop']:
            # 不发响应直接断 —— 和线上那次一样是 RemoteDisconnected
            self.close_connection = True

            try:
                self.connection.close()
            except OSError:
                pass

            return

        if STATE['status'] != 200:
            self.send_response(STATE['status'])
            self.end_headers()
            return

        body = json.dumps({'ok': True}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def check(name, ok, detail=''):
    COUNT[0] += 1
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")

    if not ok:
        FAILED.append(name)


def reset(drop, status=200):
    STATE.update(hit=0, drop=drop, status=status)


def attempt(url):
    """跑一次 _get，返回 (结果或 None, 异常或 None)"""
    try:
        return rpn._get(url, timeout=5), None
    except Exception as error:
        return None, error


def run():
    server = HTTPServer(('127.0.0.1', 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{port}/x'

    try:
        # 1) 掐两次、第三次成功 —— 线上那种情况
        reset(drop=2)
        resp, error = attempt(url)
        check('掐 2 次后第 3 次拿到数据',
              resp is not None and resp.status_code == 200, error)
        check('总共请求了 3 次', STATE['hit'] == 3, STATE['hit'])

        # 2) 一直掐 → 必须抛错，且只试 RETRY_TIMES 次
        reset(drop=99)
        resp, error = attempt(url)
        check('一直掐就抛错（不能假装成功）', resp is None and error is not None,
              type(error).__name__)
        check('只试到 RETRY_TIMES 就放弃', STATE['hit'] == rpn.RETRY_TIMES,
              f"{STATE['hit']} vs {rpn.RETRY_TIMES}")

        # 3) 404 不重试
        reset(drop=0, status=404)
        resp, error = attempt(url)
        check('404 直接抛错', resp is None and error is not None)
        check('404 只请求 1 次（不重试）', STATE['hit'] == 1, STATE['hit'])

        # 4) 429 重试到上限
        reset(drop=0, status=429)
        resp, error = attempt(url)
        check('429 重试到上限才放弃',
              resp is None and STATE['hit'] == rpn.RETRY_TIMES, STATE['hit'])
    finally:
        server.shutdown()


if __name__ == '__main__':
    run()
    print()
    print(f'断言 {COUNT[0]} 条，失败 {len(FAILED)} 条')
    print('ALL PASS' if not FAILED else f'FAILED: {FAILED}')
    sys.exit(1 if FAILED else 0)
