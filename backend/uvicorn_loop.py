"""Windows 下强制使用 ProactorEventLoop 的 uvicorn loop factory。

uvicorn 在 ``--reload`` / ``--workers`` 时以子进程启动 Server，并传入
``use_subprocess=True``，其内置 ``asyncio_loop_factory`` 在 Windows 上会据此
改用 ``SelectorEventLoop``。SelectionEventLoop 没有
``_make_subprocess_transport``，任何 ``asyncio.create_subprocess_exec`` 都会抛
``NotImplementedError`` —— Playwright 正是用它拉起浏览器进程，于是「开始录制」
必然失败。

本模块忽略 ``use_subprocess``，在 Windows 上一律返回 ``ProactorEventLoop``，
让 reload 与浏览器录制可以共存。
"""
from __future__ import annotations

import asyncio
import sys


def proactor_loop_factory(use_subprocess: bool = False) -> asyncio.AbstractEventLoop:
    """返回一个事件循环实例（uvicorn 自定义 ``--loop module:attr`` 的约定）。

    uvicorn 对自定义 loop 字符串走 ``import_from_string`` 后**直接**把它交给
    ``asyncio.Runner(loop_factory=...)``，由 Runner 无参调用并期望拿到
    ``AbstractEventLoop`` 实例；因此这里返回实例而不是类或嵌套工厂，
    否则会出现 ``'function' object has no attribute 'set_debug'``。

    ``use_subprocess`` 参数保留是为了兼容 uvicorn 内置 loop 工厂的调用签名，
    本工厂在 Windows 上一律使用 ProactorEventLoop（SelectorEventLoop 无法
    创建子进程，Playwright 会因此抛 NotImplementedError）。
    """
    del use_subprocess
    if sys.platform == "win32":
        return asyncio.ProactorEventLoop()
    return asyncio.SelectorEventLoop()
