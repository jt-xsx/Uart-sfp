# -*- coding: utf-8 -*-
"""实时曲线控件。

按关键字分组绘制：
  * 每个关键字下面的所有数字自动成为该组的曲线；
  * 每个关键字可选择 Y1~Y4 纵轴组，并可在设置中隐藏；
  * 滚轮缩放、左键框选、右键拖动平移、双击复位；
  * 右键菜单：节点数值、复制图片、图片另存、标题、坐标轴范围。
"""

from __future__ import annotations

import math
import tkinter as tk
from collections import deque
from datetime import datetime, timedelta
from tkinter import filedialog, font as tkfont, messagebox, simpledialog, ttk
from typing import Deque, Dict, Iterable, List, Optional, Sequence, Tuple

import capture
import theme
from data_parser import AXIS_IDS, AXIS_LABELS


AXIS_LAYOUT = {
    "left": ("left", 0, "Y1"),
    "right": ("right", 0, "Y2"),
    "left2": ("left", 1, "Y3"),
    "right2": ("right", 1, "Y4"),
}
MAX_VALUES_PER_KEYWORD = 8
# 绘图区内的标题栏：有标题时占一条横带，没有标题时整条不占地方
TITLE_BAR_HEIGHT = 26
TITLE_BAR_GAP = 6


def _fmt_number(value: float) -> str:
    """尽量用普通十进制显示，100000 以下不使用科学计数法。"""
    if not math.isfinite(value):
        return "?"
    if value == 0:
        return "0"
    magnitude = abs(value)
    if magnitude < 100000:
        if magnitude >= 1000:
            text = "%.2f" % value
        elif magnitude >= 1:
            text = "%.3f" % value
        elif magnitude >= 0.01:
            text = "%.4f" % value
        elif magnitude >= 0.000001:
            text = "%.7f" % value
        else:
            return "%.2e" % value
        text = text.rstrip("0").rstrip(".")
        return "0" if text in ("-0", "") else text
    if magnitude < 1e12:
        return "%.0f" % value
    return "%.3e" % value


def _nice_step(raw_step: float) -> float:
    if not math.isfinite(raw_step) or raw_step <= 0:
        return 1.0
    magnitude = 10 ** math.floor(math.log10(raw_step))
    # 大数范围优先 1/2/5，避免出现 2500 这种零碎大刻度
    multiples = (1, 2, 2.5, 5, 10) if magnitude < 100 else (1, 2, 5, 10)
    for multiple in multiples:
        step = multiple * magnitude
        if raw_step <= step:
            return step
    return 10 * magnitude


def _nice_step_for(span: float, target: int) -> float:
    """选一个与 target 个刻度最接近的整齐步长（1/2/2.5/5 系列）。

    _nice_step 只会向上取整，跨度稍大时会把刻度数量砍掉一半，例如 4.4 秒
    画 8 格会落到 1 秒一格；这里在刻度偏少时再降一档，保证够密。
    """
    if not math.isfinite(span) or span <= 0 or target <= 1:
        return _nice_step(span / 5.0) if span > 0 else 1.0
    step = _nice_step(span / float(target))
    for _ in range(3):
        if span / step >= target * 0.7:
            break
        step = _nice_step(step / 2.0)
    return step


def _nice_bounds(
    low: float, high: float, ticks: int = 5
) -> Tuple[float, float, float]:
    if not math.isfinite(low) or not math.isfinite(high):
        return 0.0, 1.0, 0.2
    if high <= low:
        pad = max(abs(low) * 0.1, 1.0)
        low -= pad
        high += pad
    step = _nice_step((high - low) / max(2, ticks))
    axis_low = math.floor(low / step) * step
    axis_high = math.ceil(high / step) * step
    if axis_high <= axis_low:
        axis_high = axis_low + step
    return axis_low, axis_high, step


def _ticks(low: float, high: float, step: float) -> List[float]:
    """返回与 step 对齐的刻度，例如 1000、2000，而不是 950、1950。"""
    if step <= 0 or high <= low:
        return [low, high]
    first = math.ceil(low / step - 1e-9) * step
    result: List[float] = []
    value = first
    while value <= high + step * 1e-6 and len(result) < 20:
        result.append(value)
        value += step
    if len(result) < 2:
        result = [low, high]
    return result


def _downsample_series(
    data: List[Tuple[float, float]], count: int
) -> List[Tuple[float, float]]:
    """等间隔抽样，保留首尾点，缩回配置点数后仍能看到整段时间。"""
    if count <= 1 or len(data) <= count:
        return data
    step = (len(data) - 1) / float(count - 1)
    indexes = sorted({int(round(index * step)) for index in range(count)})
    indexes[0] = 0
    indexes[-1] = len(data) - 1
    return [data[index] for index in indexes]


def import_stride(expected_points: int, limit: int) -> int:
    """大日志导入时每隔多少帧取一帧。

    点数上限固定，单条曲线的 deque 就不会把前半段挤掉；
    抽稀是等步长的，因此留下的点覆盖整段时间。
    """
    limit = int(limit)
    if limit <= 0:
        return 1
    expected = max(0, int(expected_points))
    return max(1, int(math.ceil(expected / float(limit))))


class PlotCanvas(tk.Canvas):
    def __init__(
        self,
        master: tk.Misc,
        channel_count: int = 8,
        max_points: int = 1200,
    ) -> None:
        super().__init__(
            master,
            bg=theme.CARD,
            highlightthickness=0,
            bd=0,
            relief="flat",
            cursor="crosshair",
        )
        self.max_points = max(100, int(max_points))
        self.series: List[Deque[Tuple[float, float]]] = []
        self.group_configs: List[Dict[str, object]] = []
        self.group_slots: Dict[str, Dict[str, object]] = {}
        self.slot_keyword: List[str] = []
        self.slot_label: List[str] = []
        self.slot_index: List[int] = []
        self.slot_axis: List[str] = []
        self.slot_color: List[int] = []
        self.start_time: Optional[float] = None
        # 导入带时间戳的日志时，X 轴显示真实时间（HH:MM:SS）。
        self.wall_clock_origin: Optional[datetime] = None
        self.plot_title = ""
        # 用户自己改的标题（导入时设置的临时标题不写进配置）
        self.user_title = ""
        # 标题栏在画布上的矩形 (x0, y0, x1, y1)，没有标题时为 None
        self._title_band: Optional[Tuple[float, float, float, float]] = None

        self._resize_job: Optional[str] = None
        self._axis_font = tkfont.Font(font=theme.ui_font(8))
        self._label_font = tkfont.Font(font=theme.ui_font(8, True))

        self._auto_x = True
        self._xlim = (0.0, 1.0)
        self._auto_axes: Dict[str, bool] = {key: True for key in AXIS_IDS}
        self._axis_limits: Dict[str, Tuple[float, float]] = {
            key: (0.0, 1.0) for key in AXIS_IDS
        }
        self._last_xlim = (0.0, 1.0)
        self._last_axes: Dict[str, Tuple[float, float]] = {}
        self._geom: Optional[Dict[str, object]] = None
        self._drag_mode: Optional[str] = None
        self._drag_start: Optional[Tuple[int, int]] = None
        self._drag_ranges: Optional[
            Tuple[
                Tuple[float, float],
                Dict[str, Tuple[float, float]],
            ]
        ] = None
        self._rubber: Optional[int] = None
        self._right_origin: Optional[Tuple[int, int]] = None
        self._right_moved = False

        self.show_hover = tk.BooleanVar(master, value=True)
        self._menu = self._build_menu()
        self._title_menu = self._build_title_menu()

        self.bind("<Configure>", self._on_configure)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda _e: self._clear_hover())
        self.bind("<MouseWheel>", self._on_wheel)
        self.bind("<Button-4>", lambda e: self._on_wheel(e, 120))
        self.bind("<Button-5>", lambda e: self._on_wheel(e, -120))
        self.bind("<ButtonPress-1>", self._on_left_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_left_release)
        self.bind("<Double-Button-1>", self._on_double_click)
        self.bind("<ButtonPress-2>", self._on_middle_press)
        self.bind("<B2-Motion>", self._on_drag)
        self.bind("<ButtonRelease-2>", self._on_left_release)
        self.bind("<ButtonPress-3>", self._on_right_press)
        self.bind("<B3-Motion>", self._on_drag)
        self.bind("<ButtonRelease-3>", self._on_right_release)

    # ------------------------------------------------------------------
    # 配置/数据
    # ------------------------------------------------------------------
    def set_keyword_config(self, configs: Sequence[Dict[str, object]]) -> None:
        """关键字变化时重建槽位，并尽量保留同名的旧曲线数据。"""
        old_groups = dict(self.group_slots)
        old_series = list(self.series)

        self.group_configs = []
        self.group_slots = {}
        self.slot_keyword = []
        self.slot_label = []
        self.slot_index = []
        self.slot_axis = []
        self.slot_color = []
        new_series: List[Deque[Tuple[float, float]]] = []

        for config in configs:
            keyword = str(config.get("keyword", "")).strip()
            if not keyword:
                continue
            label = str(config.get("label", "")).strip() or keyword
            axis = str(config.get("axis", "left"))
            if axis not in AXIS_IDS:
                axis = "left"
            visible = bool(config.get("visible", True))
            group_index = len(self.group_configs)
            base = len(new_series)
            for value_index in range(MAX_VALUES_PER_KEYWORD):
                new_series.append(deque(maxlen=self.max_points))
                self.slot_keyword.append(keyword)
                self.slot_label.append(label)
                self.slot_index.append(value_index)
                self.slot_axis.append(axis)
                self.slot_color.append(
                    (group_index * 2 + value_index)
                    % len(theme.SERIES_COLORS)
                )
            self.group_slots[keyword.lower()] = {
                "keyword": keyword,
                "label": label,
                "base": base,
                "axis": axis,
                "visible": visible,
            }
            self.group_configs.append(
                {
                    "keyword": keyword,
                    "label": label,
                    "axis": axis,
                    "visible": visible,
                    "base": base,
                }
            )

        # 迁移旧数据：关键字和值序号相同的槽位保留
        for key, old_group in old_groups.items():
            new_group = self.group_slots.get(key)
            if not new_group:
                continue
            old_base = int(old_group["base"])
            new_base = int(new_group["base"])
            for offset in range(MAX_VALUES_PER_KEYWORD):
                old_slot = old_base + offset
                if old_slot < len(old_series):
                    new_series[new_base + offset] = old_series[old_slot]

        self.series = new_series
        self.render()

    def append_frames(self, frames: Iterable[object]) -> int:
        added = 0
        for frame in frames:
            keyword = str(getattr(frame, "keyword", ""))
            group = self.group_slots.get(keyword.lower())
            if group is None:
                continue
            base = int(group["base"])
            stamp = float(getattr(frame, "timestamp", 0.0))
            if self.start_time is None:
                self.start_time = stamp
            for offset, value in enumerate(getattr(frame, "values", ())):
                if offset >= MAX_VALUES_PER_KEYWORD:
                    break
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                if not math.isfinite(number):
                    continue
                self.series[base + offset].append((stamp, number))
                added += 1
        return added

    def set_max_points(self, count: int, downsample: bool = True) -> None:
        """调整每条曲线的点数上限。

        导入大日志时先放大上限，避免 deque 自动丢掉前半段；导入结束后
        再缩回配置值，并用等间隔抽样保留整段时间范围（首尾点必留）。
        """
        count = max(100, int(count))
        if count == self.max_points:
            return
        for index, series in enumerate(self.series):
            data = list(series)
            if downsample and len(data) > count:
                data = _downsample_series(data, count)
            self.series[index] = deque(data, maxlen=count)
        self.max_points = count

    def clear(self) -> None:
        for series in self.series:
            series.clear()
        self.start_time = None
        self.wall_clock_origin = None
        self._clear_hover()
        self.render()

    def set_wall_clock_origin(self, origin: Optional[datetime]) -> None:
        """设置 X 轴的真实时间起点；None 表示使用相对秒数。"""
        self.wall_clock_origin = origin

    def set_title(self, title: str, remember: bool = True) -> None:
        """设置绘图区标题栏文字；空字符串表示不显示标题栏。

        remember=True 时会记成用户标题，关闭软件后仍保留；导入日志等
        临时标题用 remember=False，不覆盖用户自己设的标题。
        """
        self.plot_title = (title or "").strip()
        if remember:
            self.user_title = self.plot_title
        self.render()
        if remember:
            # 通知主窗口把标题写进配置，下次启动仍在
            self.event_generate("<<TitleChanged>>")

    def clear_title(self) -> None:
        """清空标题，标题栏整条隐藏。"""
        self.set_title("")

    def reset_view(self) -> None:
        self._auto_x = True
        for key in AXIS_IDS:
            self._auto_axes[key] = True
        self._drag_mode = None
        self._drag_start = None
        self._drag_ranges = None
        self._right_origin = None
        self._right_moved = False
        if self._rubber is not None:
            try:
                self.delete(self._rubber)
            except tk.TclError:
                pass
            self._rubber = None
        self.configure(cursor="crosshair")
        self._clear_hover()
        self.render()

    @property
    def total_points(self) -> int:
        return sum(len(item) for item in self.series)

    def _visible_groups(self) -> List[Dict[str, object]]:
        return [
            group for group in self.group_configs if bool(group["visible"])
        ]

    # ------------------------------------------------------------------
    # 计算视图范围
    # ------------------------------------------------------------------
    def _on_configure(self, _event: tk.Event) -> None:
        if self._resize_job is not None:
            try:
                self.after_cancel(self._resize_job)
            except tk.TclError:
                pass
        self._resize_job = self.after_idle(self._render_after_resize)

    def _render_after_resize(self) -> None:
        self._resize_job = None
        self.render()

    def _points(self) -> List[Tuple[int, float, float]]:
        points: List[Tuple[int, float, float]] = []
        for group in self._visible_groups():
            base = int(group["base"])
            for offset in range(MAX_VALUES_PER_KEYWORD):
                for stamp, value in self.series[base + offset]:
                    points.append((base + offset, stamp, value))
        return points

    def _compute_view(self):
        points = self._points()
        if not points:
            return None
        stamps = [point[1] for point in points]
        if self._auto_x:
            x_low = min(stamps)
            x_high = max(stamps)
            if x_high <= x_low:
                x_low -= 0.5
                x_high += 0.5
            else:
                pad = (x_high - x_low) * 0.02
                x_low -= pad
                x_high += pad
        else:
            x_low, x_high = self._xlim
        if x_high <= x_low:
            x_low, x_high = 0.0, 1.0

        values_by_axis: Dict[str, List[float]] = {
            key: [] for key in AXIS_IDS
        }
        all_values_by_axis: Dict[str, List[float]] = {
            key: [] for key in AXIS_IDS
        }
        for slot, stamp, value in points:
            axis = self.slot_axis[slot]
            all_values_by_axis[axis].append(value)
            if x_low <= stamp <= x_high:
                values_by_axis[axis].append(value)
        # 只要该关键字还有数据，就始终保留它的纵轴，这样缩放后仍能画出
        # 与区域外相邻点的连接线，而不是让整条曲线消失。
        present_axes = [
            key for key in AXIS_IDS if all_values_by_axis[key]
        ]

        axes: Dict[str, Tuple[float, float]] = {}
        for axis in present_axes:
            if self._auto_axes.get(axis, True):
                values = values_by_axis[axis] or all_values_by_axis[axis]
                if values:
                    low, high, _step = _nice_bounds(
                        min(values), max(values), ticks=9
                    )
                else:
                    low, high = 0.0, 1.0
            else:
                low, high = self._axis_limits.get(axis, (0.0, 1.0))
            if high <= low:
                low, high = 0.0, 1.0
            axes[axis] = (low, high)
        return {
            "points": points,
            "x": (x_low, x_high),
            "axes": axes,
            "present_axes": present_axes,
        }

    # ------------------------------------------------------------------
    # 绘制
    # ------------------------------------------------------------------
    def render(self) -> None:
        self.delete("all")
        self._clear_hover(delete_only=True)
        width = max(1, self.winfo_width())
        height = max(1, self.winfo_height())
        if width < 80 or height < 80:
            return

        groups = self._visible_groups()
        view = self._compute_view()
        if not view or not view["points"]:
            self._draw_no_data(width, height, groups)
            return

        assert isinstance(view, dict)
        x_low, x_high = view["x"]
        axes = view["axes"]
        present_axes = list(view["present_axes"])
        primary_axis = next(
            (axis for axis in AXIS_IDS if axis in present_axes), "left"
        )
        primary_low, primary_high = axes[primary_axis]

        title_h = TITLE_BAR_HEIGHT + TITLE_BAR_GAP if self.plot_title else 0
        legend_groups = groups
        per_row = max(1, min(3, (width - 30) // 280))
        legend_rows = (
            int(math.ceil(len(legend_groups) / float(per_row)))
            if legend_groups
            else 0
        )
        top = 10 + title_h + legend_rows * 18

        left_axes = [
            axis for axis in AXIS_IDS
            if AXIS_LAYOUT[axis][0] == "left" and axis in present_axes
        ]
        right_axes = [
            axis for axis in AXIS_IDS
            if AXIS_LAYOUT[axis][0] == "right" and axis in present_axes
        ]
        left_margin = 16 + 55 * len(left_axes)
        right_margin = 16 + 55 * len(right_axes)
        bottom = 28
        plot_w = max(10, width - left_margin - right_margin)
        plot_h = max(10, height - top - bottom)
        left = left_margin
        plot_top = top

        self._geom = {
            "left": left,
            "top": plot_top,
            "w": plot_w,
            "h": plot_h,
            "xlim": (x_low, x_high),
            "axes": axes,
            "primary": primary_axis,
            "present_axes": present_axes,
            "slots": list(range(len(self.series))),
        }
        self._last_xlim = (x_low, x_high)
        self._last_axes = dict(axes)

        if self.plot_title:
            self._draw_title_bar(16, width - 16, left + plot_w / 2)
        else:
            self._title_band = None
        self._draw_legend(
            legend_groups, left, width - right_margin, per_row, 8 + title_h,
            len(present_axes) > 1,
        )

        # 横向网格用主纵轴：先铺半刻度细线，再压一层主刻度
        y_target = 9 if plot_h >= 360 else 6
        primary_step = _nice_step_for(
            primary_high - primary_low, y_target
        )
        for value in _ticks(primary_low, primary_high, primary_step / 2.0):
            y = plot_top + plot_h - (
                (value - primary_low) / (primary_high - primary_low) * plot_h
            )
            self.create_line(
                left, y, left + plot_w, y,
                fill=theme.GRID_MINOR, width=1,
            )
        for value in _ticks(primary_low, primary_high, primary_step):
            y = plot_top + plot_h - (
                (value - primary_low) / (primary_high - primary_low) * plot_h
            )
            self.create_line(
                left, y, left + plot_w, y, fill=theme.GRID, width=1
            )

        # 每个纵轴组的刻度
        for axis in present_axes:
            side, _unused, label = AXIS_LAYOUT[axis]
            low, high = axes[axis]
            step = _nice_step_for(high - low, y_target)
            if side == "left":
                offset = left_axes.index(axis)
                x = left - 8 - offset * 52
                anchor = "e"
            else:
                offset = right_axes.index(axis)
                x = left + plot_w + 8 + offset * 52
                anchor = "w"
            for value in _ticks(low, high, step):
                y = plot_top + plot_h - (
                    (value - low) / (high - low) * plot_h
                )
                if side == "right":
                    self.create_line(
                        left + plot_w, y, left + plot_w + 3, y,
                        fill=theme.BORDER, width=1,
                    )
                else:
                    self.create_line(
                        left, y, left - 3, y,
                        fill=theme.BORDER, width=1,
                    )
                self.create_text(
                    x, y,
                    text=_fmt_number(value),
                    anchor=anchor,
                    fill=theme.MUTED,
                    font=theme.ui_font(8),
                )

        # 时间轴刻度：以曲线起点为 0，对齐成 1s、2s 这样的整齐值
        t0 = self.start_time or x_low
        x_span = x_high - x_low
        x_target = 8
        x_step = _nice_step_for(x_span, x_target)
        for relative in _ticks(x_low - t0, x_high - t0, x_step / 2.0):
            stamp = t0 + relative
            x = left + (stamp - x_low) / x_span * plot_w
            self.create_line(
                x, plot_top, x, plot_top + plot_h,
                fill=theme.GRID_MINOR, width=1, dash=(1, 6),
            )
        for relative in _ticks(x_low - t0, x_high - t0, x_step):
            stamp = t0 + relative
            x = left + (stamp - x_low) / x_span * plot_w
            self.create_line(
                x, plot_top, x, plot_top + plot_h,
                fill=theme.GRID, width=1, dash=(2, 4),
            )
            self.create_text(
                x, plot_top + plot_h + 9,
                text=self._fmt_time(relative, x_span),
                anchor="n",
                fill=theme.MUTED,
                font=theme.ui_font(8),
            )

        if left_axes:
            self.create_line(
                left, plot_top, left, plot_top + plot_h,
                fill=theme.BORDER, width=1,
            )
        if right_axes:
            self.create_line(
                left + plot_w, plot_top, left + plot_w, plot_top + plot_h,
                fill=theme.BORDER, width=1,
            )
        self.create_line(
            left, plot_top + plot_h, left + plot_w, plot_top + plot_h,
            fill=theme.BORDER, width=1,
        )

        # 曲线（包含视野边缘外的相邻点，保证边缘有连接线）
        for slot, series in enumerate(self.series):
            if not series:
                continue
            axis = self.slot_axis[slot]
            if axis not in axes:
                continue
            points = self._draw_points(series, x_low, x_high)
            if not points:
                continue
            low, high = axes[axis]
            coords: List[float] = []
            for stamp, value in points:
                x = left + (stamp - x_low) / x_span * plot_w
                x = max(left, min(left + plot_w, x))
                y = plot_top + plot_h - (
                    (value - low) / (high - low) * plot_h
                )
                y = max(plot_top, min(plot_top + plot_h, y))
                coords.extend((x, y))
            color = theme.SERIES_COLORS[
                self.slot_color[slot] % len(theme.SERIES_COLORS)
            ]
            if len(coords) >= 4:
                self.create_line(
                    *coords, fill=color, width=1.7,
                    capstyle=tk.ROUND, joinstyle=tk.ROUND,
                )
            elif len(coords) == 2:
                x, y = coords
                self.create_oval(
                    x - 2, y - 2, x + 2, y + 2, fill=color, outline=color
                )
            if coords:
                x, y = coords[-2], coords[-1]
                self.create_oval(
                    x - 2.5, y - 2.5, x + 2.5, y + 2.5,
                    fill=theme.CARD, outline=color, width=1.5,
                )

    @staticmethod
    def _draw_points(
        series: Deque[Tuple[float, float]], low: float, high: float
    ) -> List[Tuple[float, float]]:
        """取出可视点，并额外保留左右各一个相邻点，边缘线不会断。"""
        result: List[Tuple[float, float]] = []
        before: Optional[Tuple[float, float]] = None
        after: Optional[Tuple[float, float]] = None
        for point in series:
            stamp = point[0]
            if stamp < low:
                before = point
            elif stamp <= high:
                result.append(point)
            else:
                after = point
                break
        if before is not None:
            result.insert(0, before)
        if after is not None:
            result.append(after)
        return result

    def _draw_no_data(
        self,
        width: int,
        height: int,
        groups: Sequence[Dict[str, object]],
    ) -> None:
        title_h = TITLE_BAR_HEIGHT + TITLE_BAR_GAP if self.plot_title else 0
        if self.plot_title:
            self._draw_title_bar(16, width - 16, width / 2)
        else:
            self._title_band = None
        top = 8 + title_h
        per_row = max(1, min(3, (width - 30) // 280))
        rows = int(math.ceil(len(groups) / float(per_row))) if groups else 0
        self._draw_legend(groups, 18, width - 18, per_row, top, False)
        center_y = max(90, (height + rows * 18) / 2)
        if not self.group_configs:
            message = "请先设置曲线关键字"
        else:
            visible = any(
                bool(group["visible"]) for group in self.group_configs
            )
            message = "等待绘图数据" if visible else "所有关键字均已隐藏"
        self.create_text(
            width / 2, center_y,
            text=message,
            fill=theme.MUTED,
            font=theme.ui_font(11, True),
        )
        self.create_text(
            width / 2, center_y + 24,
            text="点击“开始”后绘图，或通过“导入”生成曲线",
            fill=theme.HINT,
            font=theme.ui_font(8),
        )
        self._geom = None

    def _draw_title_bar(
        self, x0: float, x1: float, center_x: float
    ) -> None:
        """画绘图区顶部的标题文字：不加底色和边框，与绘图区背景一致。"""
        top = 8
        bottom = top + TITLE_BAR_HEIGHT
        # 只有文字所在的那一条算点击区域，鼠标不会因为横带挡住其它操作。
        self._title_band = (x0, top, x1, bottom)
        self.create_text(
            center_x, (top + bottom) / 2,
            text=self.plot_title,
            anchor="center",
            fill=theme.TEXT,
            font=theme.ui_font(10, True),
        )

    def _title_hit(self, event: tk.Event) -> bool:
        """鼠标是否落在标题栏上（用于右键改标题、双击改标题）。"""
        band = self._title_band
        if not band or not self.plot_title:
            return False
        x0, y0, x1, y1 = band
        return x0 <= event.x <= x1 and y0 <= event.y <= y1

    def _draw_legend(
        self,
        groups: Sequence[Dict[str, object]],
        x0: int,
        x1: int,
        per_row: int,
        top: int,
        multi_axis: bool,
    ) -> None:
        available = max(30, x1 - x0)
        item_width = max(180, available // max(1, per_row))
        for position, group in enumerate(groups):
            row = position // per_row
            col = position % per_row
            x = x0 + col * item_width
            y = top + 9 + row * 18
            keyword = str(group.get("label") or group["keyword"])
            axis = str(group["axis"])
            base = int(group["base"])
            slots = [
                base + offset for offset in range(MAX_VALUES_PER_KEYWORD)
                if self.series[base + offset]
            ]
            for offset, slot in enumerate(slots[:4]):
                color = theme.SERIES_COLORS[
                    self.slot_color[slot] % len(theme.SERIES_COLORS)
                ]
                self.create_line(
                    x + offset * 6, y,
                    x + offset * 6 + 5, y,
                    fill=color, width=3,
                )
            if len(keyword) > 20:
                keyword = keyword[:19] + "…"
            if multi_axis:
                keyword += "[%s]" % AXIS_LABELS.get(axis, axis)
            values = []
            for slot in slots[:4]:
                values.append(_fmt_number(self.series[slot][-1][1]))
            if len(slots) > 4:
                values.append("+%d" % (len(slots) - 4))
            label = "%s  %s" % (
                keyword, " / ".join(values) if values else "--"
            )
            self.create_text(
                x + min(4, len(slots)) * 6 + 5, y,
                text=label,
                anchor="w",
                fill=theme.TEXT,
                font=theme.ui_font(8, True),
            )

    def _fmt_time(self, seconds: float, span: float) -> str:
        if seconds < 0:
            seconds = 0
        if self.wall_clock_origin is not None:
            moment = self.wall_clock_origin + timedelta(seconds=seconds)
            if span < 2:
                return moment.strftime("%H:%M:%S.%f")[:-3]
            if span >= 24 * 3600:
                return moment.strftime("%m-%d %H:%M")
            return moment.strftime("%H:%M:%S")
        if span < 1:
            return "%.2fs" % seconds
        if span < 60:
            return "%.1fs" % seconds
        minutes = int(seconds // 60)
        rest = int(seconds % 60)
        return "%d:%02d" % (minutes, rest)

    # ------------------------------------------------------------------
    # 鼠标交互
    # ------------------------------------------------------------------
    def _on_motion(self, event: tk.Event) -> None:
        if self._drag_mode is not None:
            return
        if self._title_hit(event):
            # 标题栏上显示普通箭头，并把光标提示成可编辑
            self._clear_hover()
            if self.cget("cursor") != "arrow":
                self.configure(cursor="arrow")
            return
        if self.cget("cursor") != "crosshair":
            self.configure(cursor="crosshair")
        self._update_hover(event)

    def _update_hover(self, event: tk.Event) -> None:
        self._clear_hover()
        if not self.show_hover.get() or not self._geom:
            return
        geom = self._geom
        left = int(geom["left"])
        top = int(geom["top"])
        plot_w = int(geom["w"])
        plot_h = int(geom["h"])
        x_low, x_high = geom["xlim"]  # type: ignore[misc]
        axes = geom["axes"]  # type: ignore[assignment]
        if not (left <= event.x <= left + plot_w and top <= event.y <= top + plot_h):
            return
        best = None
        best_distance = 34.0
        for slot, series in enumerate(self.series):
            axis = self.slot_axis[slot]
            if axis not in axes:
                continue
            low, high = axes[axis]
            for stamp, value in series:
                if stamp < x_low or stamp > x_high:
                    continue
                x = left + (stamp - x_low) / (x_high - x_low) * plot_w
                y = top + plot_h - ((value - low) / (high - low) * plot_h)
                distance = math.hypot(x - event.x, y - event.y)
                if distance < best_distance:
                    best_distance = distance
                    best = (slot, stamp, value, x, y)
        if best is None:
            return
        slot, stamp, value, x, y = best
        self.create_line(
            x, top, x, top + plot_h,
            fill=theme.HINT, width=1, dash=(3, 3), tags="hover",
        )
        color = theme.SERIES_COLORS[
            self.slot_color[slot] % len(theme.SERIES_COLORS)
        ]
        self.create_oval(
            x - 4.5, y - 4.5, x + 4.5, y + 4.5,
            fill=theme.CARD, outline=color, width=2, tags="hover",
        )
        keyword = self.slot_label[slot] if slot < len(self.slot_label) else (
            self.slot_keyword[slot]
        )
        text = "%s  %s  (%.2fs)" % (
            keyword, _fmt_number(value), stamp - (self.start_time or stamp)
        )
        text_id = self.create_text(
            x + 10, y - 12,
            text=text,
            anchor="w",
            fill=theme.TEXT,
            font=theme.ui_font(8),
            tags="hover",
        )
        bbox = self.bbox(text_id)
        if bbox:
            x1, y1, x2, y2 = bbox
            if x2 > left + plot_w:
                shift = x2 - (left + plot_w) + 6
                self.move(text_id, -shift, 0)
                bbox = self.bbox(text_id)
            if bbox:
                x1, y1, x2, y2 = bbox
                rect = self.create_rectangle(
                    x1 - 4, y1 - 2, x2 + 4, y2 + 2,
                    fill="#ffffff", outline=theme.BORDER, tags="hover",
                )
                self.tag_lower(rect, text_id)

    def _clear_hover(self, delete_only: bool = False) -> None:
        try:
            self.delete("hover")
        except tk.TclError:
            pass

    def _on_wheel(self, event: tk.Event, delta: Optional[int] = None) -> str:
        if not self._geom:
            return "break"
        step = event.delta if delta is None else delta
        if step == 0:
            return "break"
        factor = 0.82 if step > 0 else 1.22
        geom = self._geom
        left = int(geom["left"])
        top = int(geom["top"])
        plot_w = max(1, int(geom["w"]))
        plot_h = max(1, int(geom["h"]))
        x_low, x_high = geom["xlim"]  # type: ignore[misc]
        center_x = x_low + max(0.0, min(1.0, (event.x - left) / plot_w)) * (
            x_high - x_low
        )
        self._auto_x = False
        self._xlim = (
            center_x - (center_x - x_low) * factor,
            center_x + (x_high - center_x) * factor,
        )
        axes = geom["axes"]  # type: ignore[assignment]
        for axis, (low, high) in axes.items():
            if high <= low:
                continue
            center_y = high - max(
                0.0, min(1.0, (event.y - top) / plot_h)
            ) * (high - low)
            self._auto_axes[axis] = False
            self._axis_limits[axis] = (
                center_y - (center_y - low) * factor,
                center_y + (high - center_y) * factor,
            )
        self.render()
        return "break"

    def _on_left_press(self, event: tk.Event) -> None:
        if not self._geom:
            return
        if self._title_hit(event):
            # 标题栏不是绘图区，不在这里拉框选
            self._clear_hover()
            return
        self._clear_hover()
        if event.state & 0x0001:
            self._start_pan(event.x, event.y, "pan")
            return
        self._drag_mode = "rubber"
        self._drag_start = (event.x, event.y)
        if self._rubber is not None:
            self.delete(self._rubber)
        self._rubber = self.create_rectangle(
            event.x, event.y, event.x, event.y,
            outline=theme.ACCENT, width=1, dash=(4, 3),
        )

    def _on_middle_press(self, event: tk.Event) -> None:
        if self._geom:
            self._start_pan(event.x, event.y, "pan")

    def _on_right_press(self, event: tk.Event) -> None:
        if not self._geom:
            self._show_menu(event)
            return
        self._clear_hover()
        self._right_origin = (event.x, event.y)
        self._right_moved = False
        if self._title_hit(event):
            # 标题栏上右键只弹标题菜单，不进入平移
            self._drag_mode = None
            return
        self._start_pan(event.x, event.y, "pan")

    def _start_pan(self, x: int, y: int, mode: str) -> None:
        if not self._geom:
            return
        self._drag_mode = mode
        self._drag_start = (x, y)
        self._drag_ranges = (
            self._geom["xlim"],  # type: ignore[assignment]
            dict(self._geom["axes"]),  # type: ignore[assignment]
        )
        self.configure(cursor="fleur")

    def _on_drag(self, event: tk.Event) -> None:
        if not self._geom or not self._drag_start:
            return
        if self._right_origin is not None:
            if (
                abs(event.x - self._right_origin[0]) > 3
                or abs(event.y - self._right_origin[1]) > 3
            ):
                self._right_moved = True
        if self._drag_mode == "rubber":
            x0, y0 = self._drag_start
            if self._rubber is not None:
                self.coords(self._rubber, x0, y0, event.x, event.y)
            return
        if self._drag_mode != "pan" or not self._drag_ranges:
            return
        plot_w = max(1, int(self._geom["w"]))
        plot_h = max(1, int(self._geom["h"]))
        dx = (event.x - self._drag_start[0]) / plot_w
        dy = (event.y - self._drag_start[1]) / plot_h
        x_low, x_high = self._drag_ranges[0]
        span = x_high - x_low
        self._auto_x = False
        self._xlim = (x_low - dx * span, x_high - dx * span)
        for axis, (low, high) in self._drag_ranges[1].items():
            axis_span = high - low
            self._auto_axes[axis] = False
            self._axis_limits[axis] = (
                low + dy * axis_span,
                high + dy * axis_span,
            )
        self.render()

    def _on_left_release(self, event: tk.Event) -> None:
        if self._drag_mode == "rubber" and self._drag_start:
            x0, y0 = self._drag_start
            if abs(event.x - x0) > 5 and abs(event.y - y0) > 5:
                self._apply_selection(x0, y0, event.x, event.y)
            if self._rubber is not None:
                try:
                    self.delete(self._rubber)
                except tk.TclError:
                    pass
                self._rubber = None
        self._drag_mode = None
        self._drag_start = None
        self._drag_ranges = None
        self._right_origin = None
        self.configure(cursor="crosshair")
        if self._geom:
            self._update_hover(event)

    def _on_right_release(self, event: tk.Event) -> None:
        moved = self._right_moved
        self._drag_mode = None
        self._drag_start = None
        self._drag_ranges = None
        self._right_origin = None
        self.configure(cursor="crosshair")
        if moved:
            self._right_moved = False
            if self._geom:
                self._update_hover(event)
            return
        self._right_moved = False
        self._show_menu(event)

    def _apply_selection(self, x0: int, y0: int, x1: int, y1: int) -> None:
        if not self._geom:
            return
        geom = self._geom
        left = int(geom["left"])
        top = int(geom["top"])
        plot_w = max(1, int(geom["w"]))
        plot_h = max(1, int(geom["h"]))
        low_x = max(left, min(x0, x1))
        high_x = min(left + plot_w, max(x0, x1))
        low_y = max(top, min(y0, y1))
        high_y = min(top + plot_h, max(y0, y1))
        if high_x - low_x < 4 or high_y - low_y < 4:
            return
        x_low, x_high = geom["xlim"]  # type: ignore[misc]
        self._auto_x = False
        self._xlim = (
            x_low + (low_x - left) / plot_w * (x_high - x_low),
            x_low + (high_x - left) / plot_w * (x_high - x_low),
        )
        for axis, (low, high) in geom["axes"].items():  # type: ignore[union-attr]
            self._auto_axes[axis] = False
            self._axis_limits[axis] = (
                high - (high_y - top) / plot_h * (high - low),
                high - (low_y - top) / plot_h * (high - low),
            )
        self.render()

    # ------------------------------------------------------------------
    # 右键菜单
    # ------------------------------------------------------------------
    def _build_menu(self) -> tk.Menu:
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(
            label=self._hover_menu_label(),
            command=self._toggle_hover,
        )
        menu.add_separator()
        menu.add_command(label="复制图片", command=self.copy_image)
        menu.add_command(label="图片另存为…", command=self.save_image_dialog)
        menu.add_command(label="修改标题…", command=self.edit_title)
        menu.add_command(label="修改坐标轴范围…", command=self.edit_axis_ranges)
        menu.add_separator()
        menu.add_command(label="恢复默认视图", command=self.reset_view)
        return menu

    def _hover_menu_label(self) -> str:
        return (
            "● 鼠标靠近时显示节点数值"
            if self.show_hover.get()
            else "○ 鼠标靠近时显示节点数值"
        )

    def _toggle_hover(self) -> None:
        self.show_hover.set(not bool(self.show_hover.get()))
        try:
            self._menu.entryconfigure(0, label=self._hover_menu_label())
        except tk.TclError:
            pass
        if not self.show_hover.get():
            self._clear_hover()

    def _build_title_menu(self) -> tk.Menu:
        """在标题栏上右键时弹出的菜单。"""
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="修改标题…", command=self.edit_title)
        menu.add_command(label="清除标题", command=self.clear_title)
        return menu

    def _show_menu(self, event: tk.Event) -> str:
        menu = self._title_menu if self._title_hit(event) else self._menu
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def _on_double_click(self, event: tk.Event) -> str:
        if self._title_hit(event):
            self.edit_title()
            return "break"
        self.reset_view()
        return "break"

    def _on_hover_toggle(self) -> None:
        if not self.show_hover.get():
            self._clear_hover()

    # ------------------------------------------------------------------
    # 图片/标题/范围
    # ------------------------------------------------------------------
    def copy_image(self) -> None:
        try:
            capture.copy_widget_image(self)
            messagebox.showinfo("复制图片", "曲线图已复制到剪贴板。", parent=self)
        except Exception as exc:
            messagebox.showerror("复制图片失败", str(exc), parent=self)

    def save_image_dialog(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self,
            title="保存曲线图片",
            defaultextension=".png",
            filetypes=[("PNG 图片", "*.png"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            self.save_png(path)
            messagebox.showinfo("保存成功", "图片已保存：\n%s" % path, parent=self)
        except Exception as exc:
            messagebox.showerror("保存图片失败", str(exc), parent=self)

    def save_png(self, path: str) -> None:
        self.render()
        self.update_idletasks()
        capture.save_widget_png(self, path)

    def edit_title(self) -> None:
        title = simpledialog.askstring(
            "修改标题",
            "请输入曲线图标题（留空则不显示）：",
            initialvalue=self.plot_title,
            parent=self,
        )
        if title is not None:
            self.set_title(title)

    def edit_axis_ranges(self) -> None:
        AxisRangeDialog(self, self)

    def apply_manual_ranges(
        self,
        xlim: Tuple[float, float],
        axes: Dict[str, Tuple[float, float]],
    ) -> None:
        def valid(limit: Tuple[float, float]) -> bool:
            return (
                math.isfinite(limit[0])
                and math.isfinite(limit[1])
                and limit[1] > limit[0]
            )

        if not valid(xlim) or any(not valid(limit) for limit in axes.values()):
            messagebox.showwarning(
                "范围无效", "每个范围的最大值必须大于最小值。", parent=self
            )
            return
        offset = self.start_time or 0.0
        self._auto_x = False
        self._xlim = (xlim[0] + offset, xlim[1] + offset)
        for axis, limit in axes.items():
            self._auto_axes[axis] = False
            self._axis_limits[axis] = limit
        self.render()

    def current_ranges(self):
        offset = self.start_time or 0.0
        x_lim = (self._last_xlim[0] - offset, self._last_xlim[1] - offset)
        axes = dict(self._last_axes)
        if not axes:
            axes = {"left": (0.0, 1.0)}
        return x_lim, axes


class AxisRangeDialog:
    def __init__(self, parent: tk.Misc, plot: PlotCanvas) -> None:
        self.plot = plot
        self.win = tk.Toplevel(parent)
        self.win.title("修改坐标轴范围")
        self.win.configure(bg=theme.CARD)
        self.win.transient(parent)
        self.win.resizable(False, False)
        self.win.grab_set()

        xlim, axes = plot.current_ranges()
        self.axis_keys = list(axes.keys())
        rows: List[Tuple[str, float]] = [
            ("X 轴最小（秒，相对开始）", xlim[0]),
            ("X 轴最大（秒，相对开始）", xlim[1]),
        ]
        for axis in self.axis_keys:
            low, high = axes[axis]
            name = AXIS_LABELS.get(axis, axis)
            rows.append(("%s 最小" % name, low))
            rows.append(("%s 最大" % name, high))
        height = 120 + 28 * len(rows)
        self.win.geometry("380x%d" % height)

        frame = tk.Frame(self.win, bg=theme.CARD)
        frame.pack(fill=tk.BOTH, expand=True, padx=18, pady=14)
        self.vars = []
        for row, (label, value) in enumerate(rows):
            ttk.Label(
                frame, text=label, style="Card.TLabel"
            ).grid(row=row, column=0, sticky="w", pady=3)
            var = tk.StringVar(value=_fmt_number(value))
            ttk.Entry(frame, textvariable=var, width=16).grid(
                row=row, column=1, sticky="e", pady=3
            )
            self.vars.append(var)

        buttons = tk.Frame(frame, bg=theme.CARD)
        buttons.grid(
            row=len(rows), column=0, columnspan=2, sticky="ew", pady=(12, 0)
        )
        ttk.Button(
            buttons, text="自动跟随", command=self._auto
        ).pack(side=tk.LEFT)
        ttk.Button(
            buttons, text="取消", command=self.win.destroy
        ).pack(side=tk.RIGHT)
        ttk.Button(
            buttons, text="确定", style="Accent.TButton", command=self._ok
        ).pack(side=tk.RIGHT, padx=(0, 8))

    def _auto(self) -> None:
        self.plot.reset_view()
        self.win.destroy()

    def _ok(self) -> None:
        try:
            values = [float(var.get()) for var in self.vars]
        except ValueError:
            messagebox.showwarning(
                "输入无效", "坐标轴范围必须是数字。", parent=self.win
            )
            return
        axes: Dict[str, Tuple[float, float]] = {}
        index = 2
        for axis in self.axis_keys:
            axes[axis] = (values[index], values[index + 1])
            index += 2
        self.plot.apply_manual_ranges((values[0], values[1]), axes)
        self.win.destroy()
