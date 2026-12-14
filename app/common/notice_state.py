# coding:utf-8
"""公告小红点该不该亮

三个来源都会让「公告」亮一下，判断逻辑单独放这里而不是塞进 MainWindow：

* 公告内容变了 —— 仓库里的 `document/notice.md` 换了，`sha` 和上次读过的不一样
  （仓库目前没有放这个文件）
* 有更新的版本 —— GitHub Release 或 `data/update.json` 报了一个比本地新的号
* 这两件事都「读过一次就不再亮」—— 读过但没更新的人，下次启动不该再被同一个点烦

写成纯函数是为了能单测：这层一旦判断错，表现是「红点永远不灭」或者
「有更新也不亮」，两种都很难靠肉眼在真机上复现。
"""
from app.common.config import VERSION


def parseVersion(text) -> tuple:
    """把 v2.4.0 / 2.4.0 / 2.4 归一成可比较的元组

    与 `util.Github.__parseVersion` 同语义（那边是私有方法，这里不 import 它，
    免得公告状态这几个纯函数被一个带 requests session 的模块拖下水）。
    """
    parts = []

    for chunk in str(text or '').lstrip('vV').split('.'):
        digits = ''

        for ch in chunk:
            if not ch.isdigit():
                break

            digits += ch

        parts.append(int(digits) if digits else 0)

    return tuple(parts) or (0,)


def unseenNotice(sha, seenSha) -> bool:
    """公告内容是不是没读过（sha 变了 / 从没读过）"""
    if not sha:
        return False

    return sha != (seenSha or '')


def unseenVersion(remote, seen, local=None) -> bool:
    """有没有「比本地新、且没点开过」的版本"""
    remoteText = str(remote or '').lstrip('vV')

    if not remoteText:
        return False

    if parseVersion(remoteText) <= parseVersion(local if local else VERSION):
        return False

    # 用户点开过这个版本（哪怕最后没更新），就不算新消息
    return remoteText != str(seen or '').lstrip('vV')


def dotVisible(noticeSha='', seenSha='', remoteVersion='', seenVersion='',
               localVersion=None) -> bool:
    """导航上那颗点该不该亮"""
    return (unseenNotice(noticeSha, seenSha)
            or unseenVersion(remoteVersion, seenVersion, localVersion))


def dotTip(noticeSha='', seenSha='', remoteVersion='', seenVersion='',
           localVersion=None) -> str:
    """悬停提示：点和提示要指向同一件事，否则用户点开发现没内容"""
    lines = []

    if unseenVersion(remoteVersion, seenVersion, localVersion):
        lines.append(f'新版本 v{str(remoteVersion).lstrip("vV")} 可以更新')

    if unseenNotice(noticeSha, seenSha):
        lines.append('有新公告')

    return ' · '.join(lines)
