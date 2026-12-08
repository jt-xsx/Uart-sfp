# -*- coding: utf-8 -*-
"""Windows 文件拖放支持。

Tkinter 本身不提供“把文件拖到控件上”的事件，这里用 Win32 的
``DragAcceptFiles`` + 子类化窗口过程实现。只在 Windows 上启用；
其他平台 ``install()`` 返回 False，程序仍可正常使用菜单导入。
"""

from __future__ import annotations

import ctypes
import sys
from typing import Callable, Dict, Iterable, List, Optional

WM_DROPFILES = 0x0233
GWLP_WNDPROC = -4


class FileDropTarget:
    """让若干 Tk 控件接受资源管理器拖入的文件。

    ``on_file`` 可能在非 Tk 主线程被调用（Windows 拖放窗口过程不一定
    在创建窗口的线程执行），回调里不能直接操作 Tk 控件，应只写入
    线程安全队列，由 Tk 的定时器在主线程里处理。
    """

    def __init__(
        self,
        widgets: Iterable[object],
        on_file: Callable[[str], None],
    ) -> None:
        self._widgets = list(widgets)
        self._on_file = on_file
        self._entries: List[Dict[str, object]] = []
        self._user32 = None
        self._shell32 = None
        self._installed = False

    # ------------------------------------------------------------------
    # 安装 / 卸载
    # ------------------------------------------------------------------
    def install(self) -> bool:
        if self._installed or sys.platform != "win32":
            return False
        try:
            from ctypes import wintypes
        except Exception:
            return False

        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            shell32 = ctypes.WinDLL("shell32", use_last_error=True)
            pointer = ctypes.c_size_t
            result_type = ctypes.c_ssize_t
            wndproc_type = ctypes.WINFUNCTYPE(
                result_type,
                wintypes.HWND,
                wintypes.UINT,
                pointer,
                ctypes.c_ssize_t,
            )
            if ctypes.sizeof(ctypes.c_void_p) == 8:
                setter = user32.SetWindowLongPtrW
            else:
                setter = user32.SetWindowLongW
            setter.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
            setter.restype = ctypes.c_void_p
            user32.CallWindowProcW.argtypes = [
                ctypes.c_void_p,
                wintypes.HWND,
                wintypes.UINT,
                pointer,
                ctypes.c_ssize_t,
            ]
            user32.CallWindowProcW.restype = result_type
            shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
            shell32.DragAcceptFiles.restype = None
            shell32.DragQueryFileW.argtypes = [
                ctypes.c_void_p,
                wintypes.UINT,
                wintypes.LPWSTR,
                wintypes.UINT,
            ]
            shell32.DragQueryFileW.restype = wintypes.UINT
            shell32.DragFinish.argtypes = [ctypes.c_void_p]
            shell32.DragFinish.restype = None
        except Exception:
            return False

        self._user32 = user32
        self._shell32 = shell32

        for widget in self._widgets:
            try:
                hwnd = int(widget.winfo_id())  # type: ignore[attr-defined]
            except Exception:
                continue
            if not hwnd or any(item["hwnd"] == hwnd for item in self._entries):
                continue

            def make_proc(window_handle: int, old_holder, api=user32, drag_api=shell32, proc_type=wndproc_type):
                def window_proc(hwnd, message, wparam, lparam):
                    if message == WM_DROPFILES:
                        try:
                            path = self._first_path(wparam)
                            if path:
                                self._on_file(path)
                        except Exception:
                            pass
                        finally:
                            try:
                                drag_api.DragFinish(ctypes.c_void_p(wparam))
                            except Exception:
                                pass
                        return 0
                    return api.CallWindowProcW(
                        ctypes.c_void_p(old_holder["old"]),
                        hwnd,
                        message,
                        wparam,
                        lparam,
                    )

                return proc_type(window_proc)

            try:
                old_holder = {"old": 0}
                callback = make_proc(hwnd, old_holder)
                old = setter(hwnd, GWLP_WNDPROC, ctypes.cast(callback, ctypes.c_void_p))
                if not old:
                    continue
                old_value = old.value if isinstance(old, ctypes.c_void_p) else int(old)
                old_holder["old"] = old_value
                # 回调和旧窗口过程必须一直被引用，否则窗口收到消息时会崩溃。
                entry = {
                    "hwnd": hwnd,
                    "old": old_value,
                    "callback": callback,
                    "setter": setter,
                }
                self._entries.append(entry)
                shell32.DragAcceptFiles(hwnd, True)
            except Exception:
                continue

        self._installed = bool(self._entries)
        return self._installed

    def uninstall(self) -> None:
        if not self._installed or self._shell32 is None:
            return
        for entry in self._entries:
            try:
                hwnd = int(entry["hwnd"])
                self._shell32.DragAcceptFiles(hwnd, False)
                setter = entry["setter"]
                old = int(entry["old"])
                setter(hwnd, GWLP_WNDPROC, ctypes.c_void_p(old))
            except Exception:
                continue
        self._entries.clear()
        self._installed = False

    # ------------------------------------------------------------------
    # HDROP 读取
    # ------------------------------------------------------------------
    def _first_path(self, drop_handle: int) -> Optional[str]:
        """取拖入的第一个文件路径。"""
        if not drop_handle or self._shell32 is None:
            return None
        count = self._shell32.DragQueryFileW(
            ctypes.c_void_p(drop_handle), 0xFFFFFFFF, None, 0
        )
        if not count:
            return None
        length = self._shell32.DragQueryFileW(
            ctypes.c_void_p(drop_handle), 0, None, 0
        )
        if not length:
            return None
        buffer = ctypes.create_unicode_buffer(length + 1)
        copied = self._shell32.DragQueryFileW(
            ctypes.c_void_p(drop_handle), 0, buffer, length + 1
        )
        if not copied:
            return None
        return buffer.value or None
