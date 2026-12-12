# coding:utf-8
"""op.gg 请求层的重试回归

op.gg 在连着切数据源 / 段位 / 英雄时会丢 429，网络抖一下也会超时，
以前一次失败就整页「获取数据失败」。这组用例盯住三件事：

1. 429 / 5xx 会退避重试，最终成功；
2. 一直 429 时把最后一次错误抛出去（上层据此显示错误页 + 重试按钮）；
3. 其它 4xx（路径/参数错）不浪费时间重试。

运行: python _dev_tests/test_opgg_retry.py
"""
import asyncio
import sys

sys.path.insert(0, '.')

from app.lol import opgg as opgg_module          # noqa: E402
from app.lol.opgg import (HttpError, Opgg,       # noqa: E402
                          REQUEST_ATTEMPTS)

_failures = []


def check(name, ok, detail=''):
    if ok:
        print(f'PASS  {name}')
    else:
        print(f'FAIL  {name}  {detail}')
        _failures.append(name)


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self._body = body

    async def json(self, content_type=None):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    """按 plan 依次返回响应；plan 用完就一直返回最后一个"""

    def __init__(self, plan):
        self.plan = list(plan)
        self.calls = 0
        self.urls = []

    def get(self, url, params=None, **kwargs):
        self.calls += 1
        self.urls.append((url, params))
        if len(self.plan) > 1:
            status, body = self.plan.pop(0)
        else:
            status, body = self.plan[0]
        return FakeResponse(status, body)


def withOpgg(plan):
    client = Opgg()
    client.session = FakeSession(plan)
    return client


def testRetryThenOk():
    opgg_module.REQUEST_BACKOFF = (0.0, 0.0)

    client = withOpgg([(429, None), (503, None), (200, {'ok': 1})])
    data = asyncio.run(client._Opgg__get('/api/x'))

    check('429 后重试成功', data == {'ok': 1}, data)
    check('一共请求 3 次', client.session.calls == 3, client.session.calls)


def testGiveUpAfterAttempts():
    opgg_module.REQUEST_BACKOFF = (0.0, 0.0)

    client = withOpgg([(429, None)])
    error = None

    try:
        asyncio.run(client._Opgg__get('/api/x'))
    except Exception as e:                      # noqa: BLE001
        error = e

    check('一直 429 会抛错', error is not None, error)
    check('抛的是可重试的那类错误',
          isinstance(error, opgg_module.HttpRetryable), type(error))
    check(f'最多试 {REQUEST_ATTEMPTS} 次',
          client.session.calls == REQUEST_ATTEMPTS, client.session.calls)


def testNoRetryOnClientError():
    opgg_module.REQUEST_BACKOFF = (0.0, 0.0)

    client = withOpgg([(404, None)])
    error = None

    try:
        asyncio.run(client._Opgg__get('/api/x'))
    except Exception as e:                      # noqa: BLE001
        error = e

    check('404 直接抛 HttpError', isinstance(error, HttpError), type(error))
    check('404 不重试', client.session.calls == 1, client.session.calls)


def testParamsPassedThrough():
    opgg_module.REQUEST_BACKOFF = (0.0, 0.0)

    client = withOpgg([(200, {})])
    asyncio.run(client._Opgg__get('/api/kr/champions/ranked', {'tier': 'diamond_plus'}))

    check('params 原样传给 session',
          client.session.urls == [('/api/kr/champions/ranked',
                                  {'tier': 'diamond_plus'})],
          client.session.urls)


def main():
    testRetryThenOk()
    testGiveUpAfterAttempts()
    testNoRetryOnClientError()
    testParamsPassedThrough()

    print()
    if _failures:
        print(f'失败 {len(_failures)} 项: {_failures}')
        sys.exit(1)

    print('op.gg 重试回归全部通过')


if __name__ == '__main__':
    main()
