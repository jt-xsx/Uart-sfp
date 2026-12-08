# -*- coding: utf-8 -*-
"""从导入日志的每行开头识别时间戳。

支持常见的几种格式：

    2024-01-02 12:34:56.123  DATA:25.6
    2024/01/02 12:34:56,123  DATA:25.6
    2024-01-02T12:34:56.123Z DATA:25.6
    [12:34:56.123]           DATA:25.6
    12:34:56.123             DATA:25.6

只有“行首”的时间会被识别，正文里的时间（例如设备返回的时钟）
不会影响绘图时间轴。没有日期的时间戳默认使用当天日期；跨过午夜
时自动加一天。
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Optional, Union

# 行首完整日期 + 时间
_DATE_TIME_RE = re.compile(
    rb"^\s*\[?"
    rb"(?P<year>\d{4})[-/](?P<month>\d{1,2})[-/](?P<day>\d{1,2})"
    rb"(?:[ T])"
    rb"(?P<hour>\d{1,2}):(?P<minute>\d{2}):(?P<second>\d{2})"
    rb"(?P<frac>[.,]\d{1,6})?"
    rb"\]?\s*"
)

# 行首只有时间
_TIME_RE = re.compile(
    rb"^\s*\[?"
    rb"(?P<hour>\d{1,2}):(?P<minute>\d{2}):(?P<second>\d{2})"
    rb"(?P<frac>[.,]\d{1,6})?"
    rb"\]?\s*"
)

# 用来快速判断一份日志是否带时间戳（只做提示，不作为严格校验）
_TIMESTAMP_HINT_RE = re.compile(
    rb"(?m)^\s*\[?\d{1,2}:\d{2}:\d{2}"
    rb"|^\s*\[?\d{4}[-/]\d{1,2}[-/]\d{1,2}[ T]\d{1,2}:\d{2}:\d{2}"
)


def _to_bytes(line: Union[bytes, str]) -> bytes:
    if isinstance(line, bytes):
        return line
    return line.encode("utf-8", "replace")


def _microseconds(raw: Optional[bytes]) -> int:
    if not raw:
        return 0
    digits = raw[1:].decode("ascii", "ignore")
    digits = (digits + "000000")[:6]
    try:
        return int(digits)
    except ValueError:
        return 0


def _build_time(
    hour: int,
    minute: int,
    second: int,
    microsecond: int,
    base_date: date,
) -> Optional[datetime]:
    try:
        return datetime(
            base_date.year,
            base_date.month,
            base_date.day,
            hour,
            minute,
            second,
            microsecond,
        )
    except ValueError:
        return None


def parse_line_time(
    line: Union[bytes, str],
    default_date: Optional[date] = None,
    last_time: Optional[datetime] = None,
) -> Optional[datetime]:
    """返回该行开头的时间；没有时间戳时返回 None。"""
    data = _to_bytes(line)
    if not data:
        return None

    match = _DATE_TIME_RE.match(data)
    if match is not None:
        try:
            return datetime(
                int(match.group("year")),
                int(match.group("month")),
                int(match.group("day")),
                int(match.group("hour")),
                int(match.group("minute")),
                int(match.group("second")),
                _microseconds(match.group("frac")),
            )
        except (TypeError, ValueError):
            return None

    match = _TIME_RE.match(data)
    if match is not None:
        base_date = (
            last_time.date()
            if last_time is not None
            else (default_date or date.today())
        )
        result = _build_time(
            int(match.group("hour")),
            int(match.group("minute")),
            int(match.group("second")),
            _microseconds(match.group("frac")),
            base_date,
        )
        if result is None:
            return None
        # 只有时间时，跨过午夜会出现“时间倒退很多”的情况。
        if last_time is not None and result < last_time - timedelta(hours=12):
            result += timedelta(days=1)
        return result
    return None


def detect_log_timestamps(sample: Union[bytes, str]) -> bool:
    """判断一段日志样本里是否有行首时间戳。"""
    return bool(_TIMESTAMP_HINT_RE.search(_to_bytes(sample)))
