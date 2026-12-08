# -*- coding: utf-8 -*-
"""原始数据文本框：显示可读文本、关键字高亮、可选时间戳。

性能注意：这个控件每次刷新都会插入一串文本，串口速率高时（例如
1 Mbps 约 100 KB/s）必须保证单次插入是常数级开销，否则界面线程会
被拖死。因此这里不做逐字符处理，改用正则批量清洗、按行批量加时间戳，
关键字高亮也用一次正则扫描 + 一次 tag_add 完成。
"""

from __future__ import annotations

import bisect
import re
import tkinter as tk
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import theme

# 除换行和 TAB 外的控制字符（以及 DEL / C1 控制区）都要去掉
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")

# 单次高亮最多处理多少个命中，防止异常数据（如全是关键字）拖慢界面
_MAX_HIGHLIGHTS = 4000

# 文本超过上限时一次性裁掉的比例：批量删除比每次删一点点快得多
_TRIM_TO_RATIO = 0.7


def clean_display_text(text: str) -> str:
    """把串口文本整理成普通可读文本。

    - CRLF / CR 统一成换行
    - TAB 保留
    - 其他控制字符直接去掉，不再显示 LF/CR 等标记
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized = _CONTROL_RE.sub("", normalized)
    if _SURROGATE_RE.search(normalized):
        normalized = _SURROGATE_RE.sub("\uFFFD", normalized)
    return normalized


def build_index_mapper(start: str, body: str) -> Tuple[Callable[[int], str], int, int]:
    """把“相对起点的字符偏移”换成 Tk 的 ``行.列`` 索引。

    关键性能点：Tk 解析 ``1.0+12345c`` 这类偏移索引时是按字符逐个走的
    （实测每次约 1 ms），成千上万个下标就会卡住界面；``行.列`` 是常数
    开销（约 5 µs）。所以偏移到行列的换算放在 Python 里做。

    返回 ``(to_index, start_line, start_column)``。
    """
    line_text, _, column_text = start.partition(".")
    try:
        start_line = int(line_text)
        start_column = int(column_text or 0)
    except ValueError:
        start_line, start_column = 1, 0

    starts = [0]
    position = body.find("\n")
    while position >= 0:
        starts.append(position + 1)
        position = body.find("\n", position + 1)

    def to_index(offset: int) -> str:
        if offset < 0:
            offset = 0
        index = bisect.bisect_right(starts, offset) - 1
        if index <= 0:
            return "%d.%d" % (start_line, start_column + offset)
        return "%d.%d" % (start_line + index, offset - starts[index])

    return to_index, start_line, start_column


class RawView(tk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        autoscroll: tk.BooleanVar,
        max_chars: int = 2 * 1024 * 1024,
        on_clear: Optional[Callable[[], None]] = None,
        timestamps: Optional[tk.BooleanVar] = None,
        font_size: int = 10,
        fg: Optional[str] = None,
        bg: Optional[str] = None,
    ) -> None:
        # 字号/颜色可由菜单“log 框显示”调整，apply_style() 运行时再改。
        self._font_size = max(8, min(24, int(font_size)))
        self._fg = fg or theme.TEXT
        self._bg = bg or theme.CARD
        self._tag_colors: Dict[str, str] = {}
        super().__init__(master, bg=self._bg, bd=0, highlightthickness=0)
        self.autoscroll = autoscroll
        self.timestamps = timestamps if timestamps is not None else tk.BooleanVar(
            master, value=False
        )
        self.max_chars = max(100_000, int(max_chars))
        self._on_clear = on_clear
        self._chars = 0
        self._trimmed = False
        self._at_line_start = True
        self._pending_cr = False
        self._replay_clock: Optional[datetime] = None
        # 上一次输出的毫秒数：同一毫秒里的多行要顺延，避免时间戳重复
        self._last_stamp_ms = 0
        self._replay_step = 0.0
        self._replay_prepend = True
        # 跨数据块的关键字/提醒匹配：保留上一块末尾若干个字符
        self._tail = ""
        self._configured_tags: set = set()
        # 有新内容还没滚动到底（由 follow() 一次性处理）
        self._follow_pending = False

        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        # 行宽超出可视范围时自动换行，不再横向溢出；长日志不截断，
        # 只是折行显示，复制时仍是完整内容。
        self.text = tk.Text(
            self,
            wrap="char",
            undo=False,
            bd=0,
            relief="flat",
            bg=self._bg,
            fg=self._fg,
            insertbackground=theme.ACCENT,
            selectbackground=theme.ACCENT_SOFT,
            selectforeground=self._fg,
            font=theme.mono_font(self._font_size),
            padx=10,
            pady=8,
            spacing1=1,
            spacing3=1,
            state="disabled",
            highlightthickness=0,
        )
        self.vbar = tk.Scrollbar(
            self, orient="vertical", command=self.text.yview,
            bg=self._bg, troughcolor=theme.CARD_ALT,
            activebackground=theme.SOFT, bd=0, relief="flat", width=12,
        )
        self.text.configure(yscrollcommand=self.vbar.set)
        self.text.grid(row=0, column=0, sticky="nsew")
        self.vbar.grid(row=0, column=1, sticky="ns")

        self.text.tag_configure("ts", foreground=theme.HINT)
        self.text.tag_configure(
            "alert", foreground=theme.ERROR, background=theme.ERROR_SOFT
        )
        self._configured_tags.update(("ts", "alert"))
        self._keyword_tags: Dict[str, str] = {}

        self.text.bind("<Control-c>", self._copy_selection)
        self.text.bind("<Control-a>", self._select_all)
        self.text.bind("<Button-3>", self._show_menu)
        self.text.bind("<Button-2>", self._show_menu)

        self._menu = tk.Menu(self, tearoff=0)
        self._menu.add_command(label="复制选中", command=self.copy_selection)
        self._menu.add_command(label="复制全部", command=self.copy_all)
        self._menu.add_command(label="全选", command=self.select_all)
        self._menu.add_separator()
        self._menu.add_command(label="清空显示", command=self._clear_clicked)

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def append(
        self,
        text: str,
        keyword_colors: Dict[str, str],
        alert_keywords: Sequence[str] = (),
        follow: bool = True,
        arrival_marks: Optional[Sequence[Tuple[int, float]]] = None,
    ) -> None:
        if not text:
            return

        # CR/LF 归一：上一块以单独的 \r 结尾时，本块开头的 \n 要吞掉，
        # 这样 CRLF 只会产生一个换行。
        if self._pending_cr:
            self._pending_cr = False
            if text.startswith("\n"):
                text = text[1:]
        self._pending_cr = text.endswith("\r") and not text.endswith("\r\n")

        if "\r" in text:
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        if _CONTROL_RE.search(text):
            text = _CONTROL_RE.sub("", text)
        if _SURROGATE_RE.search(text):
            text = _SURROGATE_RE.sub("\uFFFD", text)
        if not text:
            return

        # 导入时如果日志本身已经带时间戳，就不要再加一行合成时间。
        stamps_enabled = bool(self.timestamps.get())
        replay_prepend = not (
            self._replay_clock is not None and not self._replay_prepend
        )
        use_stamps = stamps_enabled and replay_prepend

        if use_stamps:
            body, stamps = self._decorate_with_stamps(text, arrival_marks)
        else:
            body, stamps = text, ()

        self._at_line_start = body.endswith("\n")

        self.text.configure(state="normal")
        try:
            self._make_room(len(body))
            start = self.text.index("end-1c")
            self.text.insert("end", body)
            self._chars += len(body)
            to_index, start_line, start_column = self._make_mapper(start, body)
            if stamps:
                self._add_ranges("ts", to_index, stamps)
            self._highlight(
                to_index,
                start_line,
                start_column,
                body,
                keyword_colors,
                alert_keywords,
            )
            if follow:
                self.follow()
            else:
                self._follow_pending = True
        finally:
            self.text.configure(state="disabled")

    @property
    def follow_pending(self) -> bool:
        return self._follow_pending

    def apply_style(self, font_size: int, fg: str, bg: str) -> None:
        """改 log 框的字号、文字颜色和背景颜色（菜单“log 框显示”）。"""
        self._font_size = max(8, min(24, int(font_size)))
        self._fg = fg or theme.TEXT
        self._bg = bg or theme.CARD
        self.configure(bg=self._bg)
        try:
            self.text.configure(
                font=theme.mono_font(self._font_size),
                fg=self._fg,
                bg=self._bg,
                selectforeground=self._fg,
            )
            self.vbar.configure(bg=self._bg)
            self.text.tag_configure("ts", foreground=theme.HINT)
            self.text.tag_configure(
                "alert", foreground=theme.ERROR, background=theme.ERROR_SOFT
            )
            for tag, color in self._tag_colors.items():
                self.text.tag_configure(
                    tag,
                    foreground=color,
                    font=theme.mono_font(self._font_size, bold=True),
                )
        except tk.TclError:
            return

    def follow(self) -> None:
        """若开了自动滚屏，把视图滚到最新一行。

        ``see("end")`` 会强制 Tk 把新插入的行全部排版（实测 4 KB ≈ 80 ms），
        所以高频数据只在自己这一次刷新里调用一次，而不是每块都调。
        """
        self._follow_pending = False
        if not self.autoscroll.get():
            return
        try:
            self.text.see("end")
        except tk.TclError:
            pass

    def _decorate_with_stamps(
        self,
        text: str,
        arrival_marks: Optional[Sequence[Tuple[int, float]]] = None,
    ) -> Tuple[str, List[Tuple[int, int]]]:
        """按行首加时间戳，返回 (整体文本, [(偏移, 长度), ...])。

        ``arrival_marks`` 是 [(累计字符数, 该块到达时间), ...]：串口线程每读到
        一块就记一次时间，这样同一屏里先后到达的多行不会全挤在同一个时间戳
        上（30 ms 一次刷新时原来几十行会显示成同一毫秒）。
        """
        parts: List[str] = []
        stamps: List[Tuple[int, int]] = []
        position = 0
        at_line_start = self._at_line_start
        stamp_at = self._stamp_lookup(arrival_marks, len(text))
        lines = text.split("\n")
        for index, line in enumerate(lines):
            if index:
                parts.append("\n")
                position += 1
                at_line_start = True
            if not line:
                continue
            if at_line_start:
                # QI 解析注释行（以「└」开头）是上一行的补充说明，
                # 不再单独占用一个时间戳，避免同一报文出现两个时间。
                if line.lstrip().startswith("└"):
                    at_line_start = False
                else:
                    if stamp_at is not None and self._replay_clock is None:
                        stamp = self._monotonic_stamp(stamp_at(position)) + " "
                    elif self._replay_clock is not None:
                        stamp = self._next_stamp() + " "
                    else:
                        stamp = self._monotonic_stamp(datetime.now()) + " "
                    parts.append(stamp)
                    stamps.append((position, len(stamp)))
                    position += len(stamp)
                    at_line_start = False
            parts.append(line)
            position += len(line)
        return "".join(parts), stamps

    def _stamp_lookup(
        self,
        arrival_marks: Optional[Sequence[Tuple[int, float]]],
        total_chars: int,
    ) -> Optional[Callable[[int], float]]:
        """把到达时间点转成“按字符偏移取时间”的函数（块内线性插值）。"""
        if not arrival_marks or total_chars <= 0:
            return None
        times = [float(item[1]) for item in arrival_marks]
        if len(times) < 2:
            # 只有一块数据：没有可用的时间间隔，交给逐行取当前时间，
            # 否则这一块里的所有行都会显示成同一时刻。
            return None
        gaps = (times[-1] - times[0]) / float(len(times) - 1)
        spans: List[Tuple[int, int, float, float]] = []
        previous_chars = 0
        # 第一块没有“开始时间”，用平均间隔往前推一格，让块内各行也能摊开
        previous_time = times[0] - gaps
        for chars, moment in arrival_marks:
            chars = int(chars)
            if chars <= previous_chars:
                continue
            spans.append((previous_chars, chars, previous_time, float(moment)))
            previous_chars = chars
            previous_time = float(moment)
        if not spans:
            return None

        def at_offset(offset: int) -> float:
            for start, end, first, last in spans:
                if offset <= end:
                    width = end - start
                    if width <= 0:
                        return last
                    ratio = float(offset - start) / width
                    ratio = 0.0 if ratio < 0 else (1.0 if ratio > 1 else ratio)
                    return first + (last - first) * ratio
            return spans[-1][3]

        return at_offset

    def _monotonic_stamp(self, moment) -> str:
        """同一毫秒内连续多行时顺延 1 ms，保证一屏里时间戳不重复。"""
        if isinstance(moment, (int, float)):
            moment = datetime.fromtimestamp(moment)
        milliseconds = int(moment.timestamp() * 1000)
        if milliseconds <= self._last_stamp_ms:
            milliseconds = self._last_stamp_ms + 1
            moment = datetime.fromtimestamp(milliseconds / 1000.0)
        self._last_stamp_ms = milliseconds
        return self._format_stamp(moment)

    def _next_stamp(self) -> str:
        if self._replay_clock is not None:
            now = self._replay_clock
            if self._replay_step > 0:
                self._replay_clock = now + timedelta(seconds=self._replay_step)
            return self._format_stamp(now)
        return self._format_stamp(datetime.now())

    @staticmethod
    def _format_stamp(moment: float) -> str:
        """毫秒精度；重复的毫秒由 :meth:`_monotonic_stamp` 顺延。"""
        if isinstance(moment, (int, float)):
            moment = datetime.fromtimestamp(moment)
        return moment.strftime("[%H:%M:%S.") + "%03d]" % (moment.microsecond // 1000)

    def _make_mapper(
        self, start: str, body: str
    ) -> Tuple[Callable[[int], str], int, int]:
        return build_index_mapper(start, body)

    def _add_ranges(
        self, tag: str, to_index: Callable[[int], str],
        ranges: Sequence[Tuple[int, int]]
    ) -> None:
        """按 (偏移, 长度) 逐个打 tag。

        不要把所有区间塞进一次 ``tag_add``：Tcl 端处理成千上万个索引对会
        退化到秒级（实测 5000 个区间约 2.7 s），逐条反而更快。
        """
        if not ranges:
            return
        tag_add = self.text.tag_add
        for offset, length in ranges:
            try:
                tag_add(tag, to_index(offset), to_index(offset + length))
            except tk.TclError:
                return

    def _make_room(self, incoming: int) -> None:
        if self.max_chars <= 0:
            return
        if self._chars + incoming <= self.max_chars:
            return
        # 一次裁到上限的 70%，避免每个数据块都在“文本头部”做一次
        # O(n) 的删除（这是旧版本卡顿的主要原因之一）。
        target = int(self.max_chars * _TRIM_TO_RATIO)
        excess = self._chars + incoming - target
        if excess <= 0:
            return
        self.text.delete("1.0", "1.0+%dc" % excess)
        self._chars = max(0, self._chars - excess)
        self._trimmed = True
        # 头部内容变了，跨块匹配的尾巴作废，避免索引错位。
        self._tail = ""

    # ------------------------------------------------------------------
    # 高亮
    # ------------------------------------------------------------------
    def _prepare_tag(self, keyword: str, color: str) -> Optional[str]:
        tag = self._keyword_tags.get(keyword)
        if tag is None:
            tag = "kw:" + keyword
            self._keyword_tags[keyword] = tag
        if tag not in self._configured_tags:
            try:
                self.text.tag_configure(
                    tag,
                    foreground=color or theme.KEYWORD_FG,
                    font=theme.mono_font(self._font_size, bold=True),
                )
            except tk.TclError:
                return None
            self._configured_tags.add(tag)
            self._tag_colors[tag] = color or theme.KEYWORD_FG
        return tag

    def _highlight(
        self,
        to_index: Callable[[int], str],
        start_line: int,
        start_column: int,
        body: str,
        keyword_colors: Dict[str, str],
        alert_keywords: Sequence[str] = (),
    ) -> None:
        cleaned = [
            (keyword, color)
            for keyword, color in keyword_colors.items()
            if keyword
        ]
        alerts = [keyword for keyword in alert_keywords if keyword]
        if not cleaned and not alerts:
            self._tail = ""
            return

        overlap = 0
        for keyword, _color in cleaned:
            overlap = max(overlap, len(keyword))
        for keyword in alerts:
            overlap = max(overlap, len(keyword))
        overlap = min(63, max(0, overlap - 1))

        # 跨块匹配：上一块末尾那一行还没有结束的字符，拼在本块前面一起
        # 搜索，避免关键字正好被切开时漏掉高亮。尾巴只保留同一行的内容，
        # 这样回退索引只需要在同一条行里做减法。
        tail = self._tail if overlap else ""
        if tail and start_column < len(tail):
            tail = ""
        hay = tail + body
        tail_len = len(tail)
        if overlap:
            cut = body.rfind("\n")
            if cut >= 0:
                self._tail = body[cut + 1:][-overlap:]
            else:
                self._tail = body[-overlap:]
        else:
            self._tail = ""

        def to_abs(offset: int, clamp: bool = False) -> Optional[str]:
            if offset >= tail_len:
                return to_index(offset - tail_len)
            if offset < 0:
                offset = 0
            column = start_column - (tail_len - offset)
            if column < 0:
                return to_index(0) if clamp else None
            return "%d.%d" % (start_line, column)

        for keyword, color in cleaned:
            tag = self._prepare_tag(keyword, color)
            if tag is None:
                continue
            tag_add = self.text.tag_add
            count = 0
            try:
                for match in re.finditer(
                    re.escape(keyword), hay, re.IGNORECASE
                ):
                    if match.end() <= tail_len:
                        # 整段都落在上一块里，早就高亮过了。
                        continue
                    first = to_abs(match.start(), clamp=True)
                    last = to_abs(match.end())
                    if first is None or last is None:
                        continue
                    try:
                        tag_add(tag, first, last)
                    except tk.TclError:
                        break
                    count += 1
                    if count >= _MAX_HIGHLIGHTS:
                        break
            except re.error:
                continue
            if count:
                try:
                    self.text.tag_raise(tag)
                except tk.TclError:
                    pass

        if not alerts:
            return
        seen: set = set()
        line_ranges: List[Tuple[str, str]] = []
        for keyword in alerts:
            try:
                matches = list(re.finditer(re.escape(keyword), hay, re.IGNORECASE))
            except re.error:
                continue
            for match in matches:
                if match.end() <= tail_len:
                    continue
                line_start = hay.rfind("\n", 0, match.start()) + 1
                line_end = hay.find("\n", match.end())
                if line_end < 0:
                    line_end = len(hay)
                if (line_start, line_end) in seen:
                    continue
                seen.add((line_start, line_end))
                first = to_abs(line_start, clamp=True)
                last = to_abs(line_end)
                if first is None or last is None:
                    continue
                line_ranges.append((first, last))
                if len(line_ranges) >= _MAX_HIGHLIGHTS:
                    break
        if line_ranges:
            tag_add = self.text.tag_add
            for first, last in line_ranges:
                try:
                    tag_add("alert", first, last)
                except tk.TclError:
                    break
            try:
                self.text.tag_raise("alert")
            except tk.TclError:
                pass

    # ------------------------------------------------------------------
    # 导入回放时间
    # ------------------------------------------------------------------
    def begin_replay(
        self,
        start: datetime,
        step_seconds: float,
        prepend_timestamps: bool = True,
    ) -> None:
        """导入日志时用生成的时间显示时间戳，而不是导入当下时间。

        ``prepend_timestamps=False`` 用于日志本身已经带时间戳的情况，
        避免在每行前面再重复加一个合成时间。
        """
        self._replay_clock = start
        self._replay_step = max(0.0, float(step_seconds))
        self._replay_prepend = bool(prepend_timestamps)

    def end_replay(self) -> None:
        self._replay_clock = None
        self._replay_step = 0.0
        self._replay_prepend = True

    # ------------------------------------------------------------------
    # 清空/复制
    # ------------------------------------------------------------------
    def clear(self) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")
        self._chars = 0
        self._trimmed = False
        self._at_line_start = True
        self._pending_cr = False
        self._replay_clock = None
        self._replay_step = 0.0
        self._replay_prepend = True
        self._tail = ""
        self._follow_pending = False
        self._last_stamp_ms = 0

    def _clear_clicked(self) -> None:
        self.clear()
        if self._on_clear:
            self._on_clear()

    def copy_selection(self) -> None:
        try:
            content = self.text.get("sel.first", "sel.last")
        except tk.TclError:
            return
        self._copy(content)

    def copy_all(self) -> None:
        content = self.text.get("1.0", "end-1c")
        if content:
            self._copy(content)

    def _copy(self, content: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(content)
        self.update_idletasks()

    def select_all(self) -> None:
        self.text.tag_add("sel", "1.0", "end-1c")
        self.text.mark_set("insert", "1.0")

    def _copy_selection(self, _event: tk.Event) -> str:
        self.copy_selection()
        return "break"

    def _select_all(self, _event: tk.Event) -> str:
        self.select_all()
        return "break"

    def _show_menu(self, event: tk.Event) -> str:
        try:
            self._menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._menu.grab_release()
        return "break"

    # ------------------------------------------------------------------
    # 状态
    # ------------------------------------------------------------------
    @property
    def chars(self) -> int:
        return self._chars

    @property
    def trimmed(self) -> bool:
        return self._trimmed

    @property
    def lines(self) -> int:
        try:
            return int(self.text.index("end-1c").split(".")[0])
        except (tk.TclError, ValueError):
            return 0

    def set_max_chars(self, value: int) -> None:
        self.max_chars = max(100_000, int(value))
