# -*- coding: utf-8 -*-
"""把 Tk 控件捕获为 PNG/剪贴板图片，不依赖 Pillow。

Windows 下使用 GDI BitBlt + GetDIBits；PNG 由标准库 zlib 编码。
"""

from __future__ import annotations

import ctypes
import os
import struct
import sys
import zlib
from ctypes import wintypes
from typing import List, Tuple

SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0
CF_DIB = 8
GMEM_MOVEABLE = 0x0002


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class RGBQUAD(ctypes.Structure):
    _fields_ = [
        ("rgbBlue", wintypes.BYTE),
        ("rgbGreen", wintypes.BYTE),
        ("rgbRed", wintypes.BYTE),
        ("rgbReserved", wintypes.BYTE),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", RGBQUAD * 1),
    ]


def _bind_gdi():
    if not sys.platform.startswith("win"):
        return None
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    handle = ctypes.c_void_p
    user32.GetDC.argtypes = [handle]
    user32.GetDC.restype = handle
    user32.ReleaseDC.argtypes = [handle, handle]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.OpenClipboard.argtypes = [handle]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, handle]
    user32.SetClipboardData.restype = handle
    gdi32.CreateCompatibleDC.argtypes = [handle]
    gdi32.CreateCompatibleDC.restype = handle
    gdi32.CreateCompatibleBitmap.argtypes = [handle, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = handle
    gdi32.SelectObject.argtypes = [handle, handle]
    gdi32.SelectObject.restype = handle
    gdi32.BitBlt.argtypes = [
        handle, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        handle, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
    ]
    gdi32.BitBlt.restype = wintypes.BOOL
    gdi32.GetDIBits.argtypes = [
        handle, handle, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
        ctypes.POINTER(BITMAPINFO), wintypes.UINT,
    ]
    gdi32.GetDIBits.restype = ctypes.c_int
    gdi32.DeleteObject.argtypes = [handle]
    gdi32.DeleteDC.argtypes = [handle]
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = handle
    kernel32.GlobalLock.argtypes = [handle]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [handle]
    kernel32.GlobalFree.argtypes = [handle]
    return user32, gdi32, kernel32


def _capture_widget(widget) -> Tuple[int, int, List[bytes]]:
    """返回 (宽, 高, 每行 RGB bytes)，从上到下。"""
    if not sys.platform.startswith("win"):
        raise RuntimeError("当前系统不支持无依赖截图，请使用 Windows。")
    api = _bind_gdi()
    if api is None:
        raise RuntimeError("GDI 初始化失败。")
    user32, gdi32, _kernel32 = api

    widget.update_idletasks()
    width = max(1, int(widget.winfo_width()))
    height = max(1, int(widget.winfo_height()))
    hwnd = ctypes.c_void_p(int(widget.winfo_id()))

    hdc = user32.GetDC(hwnd)
    if not hdc:
        raise RuntimeError("无法获取绘图区 DC。")
    mem_dc = 0
    bitmap = 0
    old_obj = 0
    try:
        mem_dc = gdi32.CreateCompatibleDC(hdc)
        bitmap = gdi32.CreateCompatibleBitmap(hdc, width, height)
        if not mem_dc or not bitmap:
            raise RuntimeError("创建 GDI 位图失败。")
        old_obj = gdi32.SelectObject(mem_dc, bitmap)
        if not gdi32.BitBlt(mem_dc, 0, 0, width, height, hdc, 0, 0, SRCCOPY):
            raise RuntimeError("截图 BitBlt 失败。")

        stride = ((width * 3 + 3) // 4) * 4
        buffer = ctypes.create_string_buffer(stride * height)
        info = BITMAPINFO()
        header = info.bmiHeader
        header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        header.biWidth = width
        header.biHeight = -height          # top-down
        header.biPlanes = 1
        header.biBitCount = 24
        header.biCompression = 0
        header.biSizeImage = stride * height
        if not gdi32.GetDIBits(
            mem_dc, bitmap, 0, height, buffer, ctypes.byref(info),
            DIB_RGB_COLORS,
        ):
            raise RuntimeError("读取 GDI 位图失败。")

        raw = buffer.raw
        rows: List[bytes] = []
        for y in range(height):
            start = y * stride
            bgr = raw[start:start + width * 3]
            rgb = bytearray(width * 3)
            rgb[0::3] = bgr[2::3]
            rgb[1::3] = bgr[1::3]
            rgb[2::3] = bgr[0::3]
            rows.append(bytes(rgb))
        return width, height, rows
    finally:
        if mem_dc and old_obj:
            gdi32.SelectObject(mem_dc, old_obj)
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hdc)


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def save_widget_png(widget, path: str) -> None:
    width, height, rows = _capture_widget(widget)
    raw = b"".join(b"\x00" + row for row in rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw, 6))
        + _png_chunk(b"IEND", b"")
    )
    folder = os.path.dirname(os.path.abspath(path))
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(png)


def copy_widget_image(widget) -> None:
    if not sys.platform.startswith("win"):
        raise RuntimeError("当前系统不支持剪贴板图片。")
    api = _bind_gdi()
    if api is None:
        raise RuntimeError("GDI 初始化失败。")
    user32, _gdi32, kernel32 = api
    width, height, rows = _capture_widget(widget)

    stride = ((width * 3 + 3) // 4) * 4
    pixels = bytearray(stride * height)
    for index, row in enumerate(reversed(rows)):
        start = index * stride
        for x in range(width):
            r = row[x * 3]
            g = row[x * 3 + 1]
            b = row[x * 3 + 2]
            offset = start + x * 3
            pixels[offset] = b
            pixels[offset + 1] = g
            pixels[offset + 2] = r

    info = BITMAPINFO()
    header = info.bmiHeader
    header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    header.biWidth = width
    header.biHeight = height
    header.biPlanes = 1
    header.biBitCount = 24
    header.biCompression = 0
    header.biSizeImage = stride * height

    total = ctypes.sizeof(BITMAPINFOHEADER) + len(pixels)
    handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, total)
    if not handle:
        raise RuntimeError("分配剪贴板内存失败。")
    pointer = kernel32.GlobalLock(handle)
    if not pointer:
        kernel32.GlobalFree(handle)
        raise RuntimeError("锁定剪贴板内存失败。")
    try:
        ctypes.memmove(pointer, ctypes.byref(header), ctypes.sizeof(BITMAPINFOHEADER))
        ctypes.memmove(
            pointer + ctypes.sizeof(BITMAPINFOHEADER),
            bytes(pixels),
            len(pixels),
        )
    finally:
        kernel32.GlobalUnlock(handle)

    if not user32.OpenClipboard(None):
        kernel32.GlobalFree(handle)
        raise RuntimeError("无法打开剪贴板。")
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(CF_DIB, handle):
            kernel32.GlobalFree(handle)
            raise RuntimeError("写入剪贴板失败。")
        # SetClipboardData 成功后所有权归系统，不能再 GlobalFree
    finally:
        user32.CloseClipboard()
