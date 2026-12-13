# coding:utf-8
"""看回放：watchReplay 的状态机回归

实测（16.24 国服）踩到的三件事都钉在这里：
1. 只调 download 拉不起观战端 —— 必须再 watch
2. metadata 已是 state=watch 时不该再下载
3. 客户端手里没有这局时（progress 一直 0）要快速失败，不能一直转圈

运行: python _dev_tests/test_replay_watch.py
"""
import asyncio
import sys
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.lol.connector import LolClientConnector, ReplayUnavailable  # noqa: E402

FAILED = []


def check(name, ok, detail=''):
    if ok:
        print(f'  ok    {name}')
    else:
        print(f'  FAIL  {name} {detail}')
        FAILED.append(name)


class FakeResponse:
    def __init__(self, payload=None, status=204):
        self.__payload = payload
        self.status = status

    async def json(self):
        return self.__payload


class FakeLcu:
    """替身：只实现 watchReplay 用到的两个裸方法"""

    REPLAY_WAIT = 6

    def __init__(self, metas, downloadStatus=204, watchStatus=204):
        # metas: 依次返回的 metadata；用完后一直返回最后一个
        self.metas = list(metas)
        self.downloadStatus = downloadStatus
        self.watchStatus = watchStatus
        self.calls = []
        self.metaReads = 0

    async def _LolClientConnector__get(self, path):
        self.calls.append(('GET', path))
        index = min(self.metaReads, len(self.metas) - 1)
        self.metaReads += 1

        return FakeResponse(self.metas[index], 200)

    async def _LolClientConnector__post(self, path, data=None):
        self.calls.append(('POST', path, data))

        if path.endswith('/watch'):
            return FakeResponse(None, self.watchStatus)

        return FakeResponse(None, self.downloadStatus)

    def count(self, suffix):
        return sum(1 for call in self.calls
                   if call[1].endswith(suffix))


async def waitReplay(fake, gameId=1, onProgress=None):
    return await LolClientConnector.watchReplay(fake, gameId,
                                                onProgress=onProgress)


def testReadyDoesNotDownload():
    fake = FakeLcu([{'state': 'watch', 'downloadProgress': 100}])
    result = asyncio.run(waitReplay(fake))

    check('已就绪时不下下载', fake.count('/download') == 0, fake.calls)
    check('已就绪时仍然要 watch', fake.count('/watch') == 1, fake.calls)
    check('返回 downloaded=True', result.get('downloaded') is True, result)
    check('watch 用官方那套 componentType', (
        fake.calls[-1][2] or {}).get('componentType') == 'replay-button_match-history',
        fake.calls[-1])


def testDownloadThenWatch():
    fake = FakeLcu([
        {'state': 'downloading', 'downloadProgress': 10},
        {'state': 'downloading', 'downloadProgress': 60},
        {'state': 'watch', 'downloadProgress': 100},
    ])
    ticks = []
    result = asyncio.run(waitReplay(fake, onProgress=ticks.append))

    check('需要时先 download', fake.count('/download') == 1, fake.calls)
    check('就绪后 watch 一次', fake.count('/watch') == 1, fake.calls)
    check('进度回调拿到了中间值', 60 in ticks, ticks)
    check('最终 downloaded=True', result.get('downloaded') is True, result)


def testUnavailableFailsFast():
    fake = FakeLcu([{'state': 'checking', 'downloadProgress': 0}])

    async def go():
        try:
            await LolClientConnector.watchReplay(fake, 2)
        except ReplayUnavailable:
            return 'raised'

        return 'no-raise'

    outcome = asyncio.run(go())

    check('没有回放时抛 ReplayUnavailable', outcome == 'raised', outcome)
    check('没有回放时不该调 watch', fake.count('/watch') == 0, fake.calls)


def testDownloadTimeoutFailsFast():
    """download 卡住（客户端手里没这局）时要超时退出，不是干等"""

    class SlowLcu(FakeLcu):
        async def _LolClientConnector__post(self, path, data=None):
            self.calls.append(('POST', path, data))

            if path.endswith('/download'):
                await asyncio.sleep(30)

            return FakeResponse(None, 204)

    fake = SlowLcu([{'state': 'checking', 'downloadProgress': 0}])

    async def go():
        try:
            await asyncio.wait_for(
                LolClientConnector.watchReplay(fake, 3), timeout=20)
        except ReplayUnavailable:
            return 'raised'
        except asyncio.TimeoutError:
            return 'hung'

        return 'no-raise'

    outcome = asyncio.run(go())
    check('download 卡住 -> ReplayUnavailable（不会挂住）',
          outcome == 'raised', outcome)


def testSourceHasNoNestedRetry():
    """watchReplay 一旦套上 @retry() 就会和外层信号量死锁"""
    import inspect

    source = inspect.getsource(LolClientConnector.watchReplay)
    above = source.split('def watchReplay')[0].strip().splitlines()[-1:]

    check('watchReplay 没有 @retry 装饰',
          '@retry' not in ''.join(above), above)


if __name__ == '__main__':
    testReadyDoesNotDownload()
    testDownloadThenWatch()
    testUnavailableFailsFast()
    testDownloadTimeoutFailsFast()
    testSourceHasNoNestedRetry()

    print()

    if FAILED:
        print(f'失败 {len(FAILED)} 项: {FAILED}')
        sys.exit(1)

    print('看回放状态机回归全部通过')
