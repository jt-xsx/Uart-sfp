# -*- coding: utf-8 -*-
"""给保存的 log 文件逐行加时间戳。

串口数据是连续字节流，行可能被任意切开；这里保留最后一段没写完的行，
等下一块数据补齐后再一起加时间戳，保证文件里每行都完整、每行一个
``[HH:MM:SS.uuuuuu]`` 前缀。

一块数据里常常有好几行（1 Mbps 下 4 KB 就是几十行），如果都写同一时刻，
看起来像“时间没变”。所以同一块内的行按到达时间线性摊开：从上一块的时间
到这一块的到达时间，逐行递增，保证文件里的时间单调且互不相同。
"""

from __future__ import annotations

import re
import threading
from datetime import datetime, timedelta
from typing import Callable, List, Optional

# 一行的结束符：CRLF / CR / LF 都算
_LINE_RE = re.compile(rb"\r\n|\r|\n")

# 一直没有换行时最多缓存多少字节（防止二进制流把内存吃光）
_MAX_PENDING = 4096


class LineStamper:
    """把字节流整理成“每行带时间戳”的字节流。

    - ``enabled=False`` 时原样返回（保持旧的原始字节日志）。
    - 只有完整的一行才会立刻输出；最后一段不完整的行留到下一块或者
      :meth:`flush` 时再输出。
    """

    def __init__(
        self,
        enabled: bool = True,
        now_fn: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self.enabled = bool(enabled)
        self._now_fn = now_fn or datetime.now
        self._pending = b""
        self._lock = threading.Lock()
        self._last_time: Optional[datetime] = None
        self._last_ms = 0

    # ------------------------------------------------------------------
    def feed(self, data: bytes) -> bytes:
        """喂入一块串口数据，返回可以写进日志文件的内容。"""
        if not data:
            return b""
        with self._lock:
            if not self.enabled:
                return bytes(data)
            buffer = self._pending + bytes(data)
            return self._process(buffer, final=False)

    def flush(self) -> bytes:
        """收尾：把还没写完的最后一行也输出（停止记录时调用）。"""
        with self._lock:
            if not self.enabled or not self._pending:
                return b""
            return self._process(self._pending, final=True)

    @property
    def pending_bytes(self) -> int:
        with self._lock:
            return len(self._pending)

    # ------------------------------------------------------------------
    def _process(self, buffer: bytes, final: bool) -> bytes:
        rows: List[bytes] = []
        position = 0
        for match in _LINE_RE.finditer(buffer):
            rows.append(buffer[position:match.end()])
            position = match.end()
        tail = buffer[position:]

        if final and tail:
            rows.append(tail)
            tail = b""
        elif len(tail) > _MAX_PENDING:
            # 长时间没有换行（二进制数据/异常设备）：先落盘，避免无限缓存
            rows.append(tail)
            tail = b""
        self._pending = tail

        if not rows:
            return b""
        now = self._now_fn()
        start = self._last_time if self._last_time is not None else now
        if start > now:
            start = now
        span = (now - start).total_seconds()
        if span > 0.5:
            # 中间停顿过（或者刚打开串口），不要把过去的时间摊到这一块上
            start = now
            span = 0.0
        total = len(rows)
        parts: List[bytes] = []
        for index, row in enumerate(rows):
            if span > 0 and total > 1:
                moment = start + timedelta(
                    seconds=span * (index + 1) / float(total)
                )
            else:
                moment = now
            milliseconds = int(moment.timestamp() * 1000)
            if milliseconds <= self._last_ms:
                # 同一毫秒里的多行：顺延 1 ms，日志里也不会出现重复时间
                milliseconds = self._last_ms + 1
                moment = datetime.fromtimestamp(milliseconds / 1000.0)
            self._last_ms = milliseconds
            parts.append(self._prefix(moment) + row)
            self._last_time = moment
        return b"".join(parts)

    def _prefix(self, moment: Optional[datetime] = None) -> bytes:
        now = moment if moment is not None else self._now_fn()
        return ("[%s.%03d] " % (
            now.strftime("%H:%M:%S"), now.microsecond // 1000
        )).encode("ascii")
