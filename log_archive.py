# -*- coding: utf-8 -*-
"""按时间自动归档原始串口数据。

目录结构：
    logs/2026-11/COM3_20261102_113600.txt
    logs/2026-11/COM3_20261102_113600.txt.meta.json

按月分目录（不再按日细分），一个月内的日志都放在同一个文件夹里，
方便长期保存和查找。
.txt 文件写入的是串口原始 bytes，不添加时间戳、不改变换行符，
因此可以用其他工具逐字节回放/分析。时间信息在目录、文件名和
.meta.json 中。每小时自动换一个新文件，单个文件超过上限也会切换。
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, Optional

# 写队列的内存上限：磁盘卡住（U 盘拔出、网络盘超时）时，队列最多涨到
# 这个量级就丢数据报警，而不是把整个进程的内存吃光、界面卡死。
LOG_QUEUE_MAX_BYTES = 32 * 1024 * 1024
LOG_QUEUE_CHUNK_HINT = 4096


def archive_month_dir(root_dir: str, moment: Optional[datetime] = None) -> str:
    """返回某个月日志所在的目录：<root>/YYYY-MM。"""
    moment = moment or datetime.now()
    return os.path.join(
        os.path.abspath(root_dir),
        moment.strftime("%Y-%m"),
    )


class LogArchive:
    def __init__(
        self,
        root_dir: str,
        port: str,
        meta: Optional[Dict[str, Any]] = None,
        max_file_bytes: int = 64 * 1024 * 1024,
        now_fn: Callable[[], float] = time.time,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.root_dir = os.path.abspath(root_dir)
        self.port = port or "SERIAL"
        self.max_file_bytes = max(1024 * 1024, int(max_file_bytes))
        self._now_fn = now_fn
        self._on_error = on_error

        self._meta: Dict[str, Any] = {
            "tool": "Uart-sfp",
            "port": port,
            "started_at": self._iso(self._now_fn()),
            "data_bytes": 0,
        }
        if meta:
            self._meta.update(meta)

        self._queue: "queue.Queue[Optional[bytes]]" = queue.Queue(
            maxsize=max(64, LOG_QUEUE_MAX_BYTES // LOG_QUEUE_CHUNK_HINT)
        )
        self._dropped = 0
        self._drop_reported = False
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

        self._file = None
        self._path: Optional[str] = None
        self._current_hour: Optional[int] = None
        self._current_month: Optional[str] = None
        self._bytes_in_file = 0
        self._bytes_total = 0
        self._error: Optional[str] = None
        self._last_flush = 0.0

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------
    def start(self) -> None:
        try:
            os.makedirs(self.root_dir, exist_ok=True)
        except OSError as exc:
            self._set_error("无法创建日志目录：%s" % exc)
        self._thread = threading.Thread(
            target=self._writer_loop, name="log-writer", daemon=True
        )
        self._thread.start()

    def update_meta(self, **kwargs: Any) -> None:
        with self._lock:
            self._meta.update(kwargs)

    def write(self, data: bytes) -> None:
        if not data or self._stop.is_set():
            return
        try:
            self._queue.put_nowait(bytes(data))
        except queue.Full:
            # 磁盘卡住/写不过来时不能让内存无限涨（这是整个程序被拖死
            # 的典型路径）：宁可丢掉最新的一小块，也要保住界面。
            self._dropped += len(data)
            if not self._drop_reported:
                self._drop_reported = True
                self._set_error("日志写入跟不上，已丢弃部分数据（%d 字节）"
                                % self._dropped)

    @property
    def dropped_bytes(self) -> int:
        return self._dropped

    def stop(self, join: bool = True) -> None:
        self._stop.set()
        while True:
            try:
                self._queue.put_nowait(None)
                break
            except queue.Full:
                # 队列满时先腾一个位置，保证结束信号一定能排进队列末尾。
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    break
        if join and self._thread is not None:
            self._thread.join(timeout=3.0)

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "path": self._path,
                "bytes": self._bytes_total,
                "file_bytes": self._bytes_in_file,
                "error": self._error,
                "meta_path": (self._path + ".meta.json") if self._path else None,
            }

    @property
    def root(self) -> str:
        return self.root_dir

    # ------------------------------------------------------------------
    # 写入线程
    # ------------------------------------------------------------------
    def _writer_loop(self) -> None:
        try:
            while True:
                item = self._queue.get()
                if item is None:
                    # 停止信号排在所有已入队数据之后；直接退出，
                    # 避免与 stop() 竞争的迟到写入让线程永远等不到第二个哨兵。
                    break
                if self._error:
                    continue
                try:
                    self._write_data(item)
                except OSError as exc:
                    self._set_error("日志写入失败：%s" % exc)
        finally:
            self._close_file()
            self._finalize_meta()

    def _write_data(self, data: bytes) -> None:
        now = self._now_fn()
        self._ensure_file(now)

        if self._file is None:
            return
        # 单文件达到上限后立刻切换（当前块仍然写完整，不截断数据）
        if (
            self._bytes_in_file > 0
            and self._bytes_in_file + len(data) > self.max_file_bytes
        ):
            self._close_file()
            self._ensure_file(now)

        if self._file is None:
            return
        self._file.write(data)
        self._bytes_in_file += len(data)
        self._bytes_total += len(data)
        with self._lock:
            self._meta["data_bytes"] = self._bytes_total

        now_mono = time.monotonic()
        if now_mono - self._last_flush > 0.5:
            try:
                self._file.flush()
            except OSError:
                pass
            self._last_flush = now_mono

    def _ensure_file(self, now: float) -> None:
        moment = datetime.fromtimestamp(now)
        month_key = moment.strftime("%Y-%m")
        hour_key = moment.hour

        if (
            self._file is not None
            and self._current_month == month_key
            and self._current_hour == hour_key
        ):
            return

        self._close_file()
        folder = archive_month_dir(self.root_dir, moment)
        os.makedirs(folder, exist_ok=True)
        base = "%s_%s" % (self._safe_port(), moment.strftime("%Y%m%d_%H%M%S"))
        path = os.path.join(folder, base + ".txt")
        suffix = 2
        while os.path.exists(path) or os.path.exists(path + ".meta.json"):
            path = os.path.join(folder, "%s_%d.txt" % (base, suffix))
            suffix += 1

        self._file = open(path, "ab", buffering=64 * 1024)
        self._path = path
        self._current_month = month_key
        self._current_hour = hour_key
        self._bytes_in_file = 0
        self._last_flush = 0.0
        with self._lock:
            self._meta["current_file"] = path
            self._meta["file_opened_at"] = self._iso(now)
            self._meta.pop("ended_at", None)
        self._write_meta(path + ".meta.json", final=False)

    def _close_file(self) -> None:
        if self._file is None:
            return
        path = self._path
        try:
            self._file.flush()
            self._file.close()
        except OSError:
            pass
        self._file = None
        if path:
            with self._lock:
                self._meta["ended_at"] = self._iso(self._now_fn())
                self._meta["data_bytes"] = self._bytes_total
            self._write_meta(path + ".meta.json", final=True)

    def _finalize_meta(self) -> None:
        if self._path:
            with self._lock:
                self._meta["ended_at"] = self._iso(self._now_fn())
                self._meta["data_bytes"] = self._bytes_total
            self._write_meta(self._path + ".meta.json", final=True)

    def _write_meta(self, path: str, final: bool) -> None:
        try:
            with self._lock:
                payload = dict(self._meta)
            payload["closed"] = bool(final)
            temp = path + ".tmp"
            with open(temp, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
            os.replace(temp, path)
        except OSError:
            pass

    # ------------------------------------------------------------------
    # 辅助
    # ------------------------------------------------------------------
    def _safe_port(self) -> str:
        cleaned = re.sub(r"[^0-9A-Za-z_.-]+", "_", self.port).strip("_")
        return cleaned or "SERIAL"

    def _set_error(self, message: str) -> None:
        with self._lock:
            self._error = message
        if self._on_error:
            try:
                self._on_error(message)
            except Exception:
                pass

    @staticmethod
    def _iso(timestamp: float) -> str:
        return datetime.fromtimestamp(timestamp).astimezone().isoformat(
            timespec="seconds"
        )


def open_folder(path: str) -> None:
    """在系统文件管理器中打开目录。"""
    os.makedirs(path, exist_ok=True)
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])
