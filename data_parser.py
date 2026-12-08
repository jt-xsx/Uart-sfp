# -*- coding: utf-8 -*-
"""串口数据关键字解析。

设备按行发送，关键字后面的数字会被提取为曲线数据：

    DATA:25.6,60.2,1013.2,3.30\r\n
    TEMP=>25.6\r\n
    DATA:temp=25.6,hum=60.2\r\n

每个关键字只取它后面的第一个数字，并且要求关键字是“完整的词”：

- 关键字前面紧挨英文字母不算命中（``NTPla_value`` 里的 ``Pla`` 不算）；
- 关键字与第一个数字之间出现英文字母或中文也不算命中
  （``DATA:temp=25.6``、``DATA:温度25.6`` 都不再识别）；
- 下划线、冒号、等号、空格、数字等分隔符照常放行（``DATA_1:25.6``、
  ``DATA: 25.6``、``DATA1:25.6`` 都可以）。

实时串口与导入日志的匹配规则一致。``relaxed`` 参数为旧接口保留，
现在不再改变行为。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from log_time import parse_line_time

MAX_CHANNELS = 8
# 导入日志没有逐行时间戳时，用帧序号模拟时间轴。
IMPORT_LINE_INTERVAL = 0.02

# 匹配整数、小数、负数、科学计数法。直接对 bytes 使用，不依赖文本编码。
_NUMBER_RE = re.compile(
    rb"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
)



@dataclass(frozen=True)
class KeywordRule:
    """一个关键字对应的绘图行。"""

    keyword: str
    start_channel: int = 1
    channels: int = 8
    axis: str = "left"
    color: str = ""
    visible: bool = True


@dataclass(frozen=True)
class Frame:
    """一帧已经解析出来的数据。"""

    timestamp: float
    values: Tuple[float, ...]
    raw: bytes
    keyword: str = ""
    start_channel: int = 1
    axis: str = "left"


AXIS_IDS = ("left", "right", "left2", "right2")
AXIS_LABELS = {
    "left": "左轴1",
    "right": "右轴1",
    "left2": "左轴2",
    "right2": "右轴2",
}


def split_keywords(text: str) -> List[str]:
    """兼容旧配置：把逗号/竖线分隔的关键字文本拆成列表。"""
    parts = re.split(r"[,，|;；\r\n]+", text or "")
    result: List[str] = []
    seen = set()
    for part in parts:
        item = part.strip()
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _letter_before(buf: bytearray, index: int) -> bool:
    """判断 buf[index] 前面是否紧跟一个英文字母（A-Z / a-z）。

    串口日志里关键字往往是某个字段名的一部分，例如关键字 ``Pla`` 也会
    命中 ``NTPla_value`` 中的 ``Pla``。要求关键字前面不是英文字母，就能
    只接受“完整”的关键字（前面是行首、空格、数字或标点都算完整）。
    """
    if index <= 0 or index > len(buf):
        return False
    prev = buf[index - 1]
    return 65 <= prev <= 90 or 97 <= prev <= 122


def normalize_rule(
    keyword: Any,
    start_channel: Any = 1,
    channels: Any = 8,
    max_channels: int = MAX_CHANNELS,
    axis: Any = "left",
    color: Any = "",
    visible: Any = True,
) -> Optional[KeywordRule]:
    if not isinstance(keyword, str):
        return None
    keyword = keyword.strip()
    if not keyword:
        return None
    try:
        start = int(start_channel)
    except (TypeError, ValueError):
        start = 1
    try:
        count = int(channels)
    except (TypeError, ValueError):
        count = MAX_CHANNELS
    start = max(1, min(max_channels, start))
    count = max(1, min(max_channels, count))
    if start + count - 1 > max_channels:
        count = max_channels - start + 1
    axis = str(axis).lower()
    if axis not in AXIS_IDS:
        axis = "left"
    color = str(color or "").strip()
    if not re.match(r"^#[0-9A-Fa-f]{6}$", color):
        color = ""
    return KeywordRule(
        keyword=keyword,
        start_channel=start,
        channels=count,
        axis=axis,
        color=color,
        visible=bool(visible),
    )


def normalize_rules(
    rules: Iterable[Union[KeywordRule, Dict[str, Any], str]],
    max_channels: int = MAX_CHANNELS,
) -> List[KeywordRule]:
    """把配置/界面数据规整为关键字规则，按关键字去重。"""
    result: List[KeywordRule] = []
    seen = set()
    for item in rules:
        rule: Optional[KeywordRule] = None
        if isinstance(item, KeywordRule):
            rule = normalize_rule(
                item.keyword,
                item.start_channel,
                item.channels,
                max_channels,
                item.axis,
                item.color,
                item.visible,
            )
        elif isinstance(item, dict):
            rule = normalize_rule(
                item.get("keyword", ""),
                item.get("start_channel", item.get("start", 1)),
                item.get("channels", item.get("count", MAX_CHANNELS)),
                max_channels,
                item.get("axis", "left"),
                item.get("color", ""),
                item.get("visible", True),
            )
        elif isinstance(item, str):
            rule = normalize_rule(item, 1, max_channels, max_channels)
        if rule is None:
            continue
        key = rule.keyword.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(rule)
    return result


class DataParser:
    """流式关键字解析器。

    串口数据是任意分块到达的，关键字或一行数据可能被拆到两次 read() 中。
    内部保留缓冲区，遇到换行符（\\n、\\r\\n 或 \\r）才产出一帧。
    """

    def __init__(
        self,
        rules: Union[Sequence[KeywordRule], Sequence[str]] = ("DATA:",),
        max_channels: int = 4,
        case_sensitive: bool = False,
        idle_flush: float = 0.30,
        max_frame_bytes: int = 8192,
        use_line_timestamps: bool = False,
        time_base: Optional[float] = None,
        relaxed: bool = False,  # 旧接口：现在实时与导入规则一致，仅为兼容保留
    ) -> None:
        self._max_channels = max(1, min(MAX_CHANNELS, int(max_channels)))
        self._case_sensitive = bool(case_sensitive)
        self._idle_flush = max(0.05, float(idle_flush))
        self._max_frame_bytes = max(256, int(max_frame_bytes))
        self._use_line_timestamps = bool(use_line_timestamps)
        self._relaxed = bool(relaxed)
        self._time_base = 0.0 if self._use_line_timestamps else (
            time.monotonic() if time_base is None else float(time_base)
        )
        self._last_line_time: Optional[datetime] = None
        self._first_line_time: Optional[datetime] = None
        self._last_stamp: Optional[float] = None

        self._rules: List[KeywordRule] = []
        self._match_rules: List[Tuple[KeywordRule, bytes, bytes]] = []
        self._buf = bytearray()
        self._last_rx = 0.0
        self.set_rules(rules, reset=False)

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------
    def set_rules(
        self,
        rules: Iterable[Union[KeywordRule, Dict[str, Any], str]],
        reset: bool = True,
    ) -> None:
        # 字符串是旧接口：从 CH1 开始，占用 max_channels 路
        converted: List[Union[KeywordRule, Dict[str, Any]]] = []
        for item in rules:
            if isinstance(item, str):
                converted.append(
                    KeywordRule(item, 1, self._max_channels)
                )
            else:
                converted.append(item)
        self._rules = normalize_rules(converted, self._max_channels)
        encoded: List[Tuple[KeywordRule, bytes, bytes]] = []
        for rule in self._rules:
            raw = rule.keyword.encode("utf-8")
            encoded.append((rule, raw, raw.lower()))
        # 长关键字优先，避免 "DATA:" 抢先匹配 "DATA:RAW:"
        encoded.sort(key=lambda item: len(item[1]), reverse=True)
        self._match_rules = encoded
        if reset:
            self._buf.clear()

    def set_keywords(self, keywords: Sequence[str], reset: bool = True) -> None:
        """兼容旧调用。"""
        self.set_rules(keywords, reset=reset)

    def set_max_channels(self, count: int) -> None:
        self._max_channels = max(1, min(MAX_CHANNELS, int(count)))

    @property
    def keywords(self) -> List[str]:
        return [rule.keyword for rule in self._rules]

    @property
    def rules(self) -> List[KeywordRule]:
        return list(self._rules)

    @property
    def pending_bytes(self) -> int:
        return len(self._buf)

    def reset(self) -> None:
        self._buf.clear()
        self._last_rx = 0.0
        self._last_line_time = None
        self._first_line_time = None
        self._last_stamp = None

    @property
    def first_line_time(self) -> Optional[datetime]:
        """导入日志中第一个行首时间戳；没有则为 None。"""
        return self._first_line_time

    # ------------------------------------------------------------------
    # 数据输入
    # ------------------------------------------------------------------
    def feed(self, data: bytes, now: Optional[float] = None) -> List[Frame]:
        """输入一段串口数据，返回本次能够完整解析出的帧。

        按行处理，避免一次收到大量数据时反复从 bytearray 头部删除。
        支持 \\n、\\r\\n 和 \\r 换行；没有换行的残行留到下一块或空闲超时。
        """
        if not data:
            return []
        self._last_rx = time.monotonic() if now is None else now
        self._buf.extend(data)
        frames: List[Frame] = []

        start = 0
        while True:
            cr = self._buf.find(b"\r", start)
            lf = self._buf.find(b"\n", start)
            if cr < 0 and lf < 0:
                break
            if cr >= 0 and (lf < 0 or cr < lf):
                line_end = cr
                next_start = cr + 1
                if next_start < len(self._buf) and self._buf[next_start] == 10:
                    next_start += 1
            else:
                line_end = lf
                next_start = lf + 1

            line = self._buf[start:line_end]
            start = next_start
            line_stamp = self._line_stamp(line, now)
            for index, rule, keyword_bytes in self._find_keywords(line):
                payload = bytes(line[index + len(keyword_bytes):])
                frame = self._make_frame(payload, line_stamp, rule)
                if frame is not None:
                    frames.append(frame)

        if start:
            del self._buf[:start]

        if self._buf:
            matched = self._find_keywords(self._buf)
            if not matched:
                self._keep_tail()
            elif len(self._buf) > self._max_frame_bytes:
                payloads = [
                    (
                        rule,
                        bytes(self._buf[index + len(keyword_bytes):]),
                    )
                    for index, rule, keyword_bytes in matched
                ]
                line_stamp = self._line_stamp(self._buf, now)
                self._buf.clear()
                for rule, payload in payloads:
                    frame = self._make_frame(payload, line_stamp, rule)
                    if frame is not None:
                        frames.append(frame)

        return frames

    def flush_if_idle(self, now: Optional[float] = None) -> List[Frame]:
        """串口空闲后，把没有换行符结尾的最后一帧也解析出来。"""
        now = time.monotonic() if now is None else now
        if not self._buf:
            return []
        if self._last_rx and now - self._last_rx < self._idle_flush:
            return []

        found = self._find_keywords(self._buf)
        if not found:
            self._keep_tail()
            return []

        frames: List[Frame] = []
        line_stamp = self._line_stamp(self._buf, now)
        for index, rule, keyword_bytes in found:
            payload = bytes(self._buf[index + len(keyword_bytes):])
            frame = self._make_frame(payload, line_stamp, rule)
            if frame is not None:
                frames.append(frame)
        self._buf.clear()
        return frames

    # ------------------------------------------------------------------
    # 内部函数
    # ------------------------------------------------------------------
    def _line_stamp(self, line: bytearray, fallback: float) -> float:
        """给一行分配时间：优先使用行首时间戳，否则按帧顺序递增。

        带时间戳时返回“相对第一个时间戳的秒数”，这样即使日志前面有
        没有时间戳的文件头，绘图也不会被巨大的绝对时间差压扁。
        """
        if not self._use_line_timestamps:
            return fallback
        parsed = parse_line_time(
            bytes(line), last_time=self._last_line_time
        )
        if parsed is not None:
            if self._first_line_time is None:
                self._first_line_time = parsed
            self._last_line_time = parsed
            self._last_stamp = (
                parsed - self._first_line_time
            ).total_seconds()
            return self._last_stamp
        if self._last_stamp is None:
            self._last_stamp = 0.0
        else:
            # 原日志没有时间戳时，按行生成 20ms 的时间轴。
            self._last_stamp += IMPORT_LINE_INTERVAL
        return self._last_stamp

    def _find_keywords(
        self, buf: bytearray
    ) -> List[Tuple[int, KeywordRule, bytes]]:
        """找出一行中的全部关键字，支持一行包含多个关键字。

        同一位置优先匹配更长的关键字，重叠的短关键字会被跳过，
        例如 DATA:RAW: 不会再次命中 DATA:。
        """
        if not buf or not self._match_rules:
            return []
        haystack = buf if self._case_sensitive else bytes(buf).lower()
        candidates: List[Tuple[int, int, KeywordRule, bytes]] = []
        for rule, raw, lower_raw in self._match_rules:
            needle = raw if self._case_sensitive else lower_raw
            start = 0
            count = 0
            while count < 200:
                index = haystack.find(needle, start)
                if index < 0:
                    break
                if _letter_before(buf, index):
                    # 关键字前面紧跟英文字母：说明它只是更长的单词/名字的
                    # 一部分（例如关键字 Pla 命中了 NTPla_value），不算完整
                    # 匹配，跳过继续找下一个。
                    start = index + 1
                    continue
                candidates.append((index, len(raw), rule, raw))
                start = index + 1
                count += 1
        if not candidates:
            return []
        candidates.sort(key=lambda item: (item[0], -item[1]))

        selected: List[Tuple[int, KeywordRule, bytes]] = []
        last_end = -1
        for index, length, rule, raw in candidates:
            if index < last_end:
                continue
            selected.append((index, rule, raw))
            last_end = index + length
        return selected

    def _keep_tail(self) -> None:
        """没有关键字时，只保留可能被截断的关键字前缀。"""
        if not self._match_rules:
            self._buf.clear()
            return
        keep = max(len(item[1]) for item in self._match_rules) - 1
        if keep <= 0:
            self._buf.clear()
        elif len(self._buf) > keep:
            del self._buf[:-keep]

    def _make_frame(
        self,
        payload: bytes,
        now: Optional[float],
        rule: KeywordRule,
    ) -> Optional[Frame]:
        """只取关键字后的第一个数字。

        关键字与数字之间只允许出现分隔符（空格、=、:、>、\\、下划线等），
        一旦出现英文字母或中文就不认为这一行属于该关键字。
        """
        index = 0
        length = len(payload)
        while index < length:
            byte = payload[index]
            if 48 <= byte <= 57 or byte in (43, 45, 46):  # 0-9 + - .
                break
            if 65 <= byte <= 90 or 97 <= byte <= 122 or byte >= 128:
                # 关键字与数字之间夹了英文字母或中文：这段文字不是
                # 这个关键字的数据（例如 ``DATA:temp=25.6``、
                # ``DATA:温度25.6``），实时与导入都直接放弃这一行。
                return None
            index += 1
        if index >= length:
            return None
        match = _NUMBER_RE.match(payload, index)
        if match is None:
            return None
        try:
            number = float(match.group(0))
        except ValueError:
            return None
        if number != number or number in (float("inf"), float("-inf")):
            return None
        stamp = time.monotonic() if now is None else now
        return Frame(
            timestamp=stamp,
            values=(number,),
            raw=payload.strip(),
            keyword=rule.keyword,
            start_channel=rule.start_channel,
            axis=rule.axis,
        )
