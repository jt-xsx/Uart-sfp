# -*- coding: utf-8 -*-
"""界面配色、字体、ttk 样式，以及自绘的圆角按钮/徽标。

设计要点（2.6.0 重构）：
* 现代极简、柔和扁平：不用阴影、不用渐变、不用外部图片，全部纯代码绘制；
* 低饱和配色：页面 #F5F7FA、卡片 #FFFFFF、主色雾霾蓝 #8AB4F8、文字 #333333；
* 圆角 6~8px：卡片用四角遮罩 + 圆弧描边实现，按钮/徽标直接用 Canvas 画；
* 只在尺寸变化/悬停时重绘，没有动画循环，不影响启动和刷新性能。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk


# ---------------------------------------------------------------- 配色
BG = "#f5f7fa"            # 页面底色：极浅灰蓝
CARD = "#ffffff"          # 面板/卡片：纯白
CARD_ALT = "#f8fafc"      # 卡片内的次级底色（文本框背景）
SOFT = "#eef2f7"          # 悬停/次级按钮底色
BORDER = "#e0e0e0"        # 卡片/分隔线描边
BUTTON_BORDER = "#f0f2f6"  # 按钮描边：比卡片更淡，避免一块块很突兀
DIVIDER = "#eceef2"       # 分组分隔线
TEXT = "#333333"          # 主文字：深灰不是纯黑
MUTED = "#7c8798"         # 次要文字
HINT = "#a8b0bc"          # 更弱的提示/占位

ACCENT = "#8ab4f8"        # 主色：雾霾蓝
ACCENT_DARK = "#6e9fe8"   # 悬停加深
ACCENT_SOFT = "#e9f1fe"   # 主色浅底
ACCENT_TEXT = "#1f3a5f"   # 主色底上的文字

OK = "#4e9c74"
OK_SOFT = "#e8f4ed"
WARN = "#c08a3e"
WARN_SOFT = "#fbf3e4"
ERROR = "#c0564f"
ERROR_SOFT = "#fbedec"

STATUS_BG = "#edf1f6"     # 状态栏：比页面底色深一点点
TOOLTIP_BG = "#3a4452"
TOOLTIP_FG = "#f7f9fc"

GRID = "#e9eef4"
GRID_MINOR = "#f4f7fb"

RADIUS = 8                # 统一圆角半径

# 曲线颜色（最多 8 通道，白底上仍要分清）
SERIES_COLORS = (
    "#5b8def",  # 雾霾蓝
    "#e8955f",  # 柔橙
    "#5fae83",  # 柔绿
    "#9b86d4",  # 柔紫
    "#cf6f6a",  # 柔红
    "#4fa3b8",  # 柔青
    "#c2a24d",  # 柔黄
    "#cc7ba4",  # 柔粉
)

# 接收框里关键字文本颜色（比曲线色更深，白底上更清晰）
TEXT_KEYWORD_COLORS = (
    "#2f6bd8",
    "#b8443c",
    "#2f7d52",
    "#7a44c1",
    "#b45309",
    "#0e7490",
    "#8a6d1f",
    "#b0457a",
)

CTRL_FG = "#c0564f"
CTRL_BG = "#fbedec"
LF_FG = "#2f6bd8"
LF_BG = "#eef4fe"
TAB_FG = "#7a44c1"
TAB_BG = "#f4f0fd"
KEYWORD_FG = "#6b4d0f"
KEYWORD_BG = "#fdf0c8"

UI_FAMILY = "Microsoft YaHei UI"
MONO_FAMILY = "Consolas"


def setup_fonts(root: tk.Misc) -> None:
    """选择系统里实际存在的字体，兼容 Windows / macOS / Linux。"""
    global UI_FAMILY, MONO_FAMILY
    try:
        families = set(tkfont.families(root))
    except tk.TclError:
        families = set()

    for candidate in (
        "Microsoft YaHei UI",
        "Microsoft YaHei",
        "PingFang SC",
        "Noto Sans CJK SC",
        "Source Han Sans SC",
        "Segoe UI",
        "DejaVu Sans",
    ):
        if candidate in families:
            UI_FAMILY = candidate
            break

    for candidate in (
        "Consolas",
        "Cascadia Mono",
        "JetBrains Mono",
        "DejaVu Sans Mono",
        "Menlo",
        "Courier New",
    ):
        if candidate in families:
            MONO_FAMILY = candidate
            break


def ui_font(size: int = 9, bold: bool = False) -> tuple:
    return (UI_FAMILY, size, "bold") if bold else (UI_FAMILY, size)


def mono_font(size: int = 10, bold: bool = False) -> tuple:
    return (MONO_FAMILY, size, "bold") if bold else (MONO_FAMILY, size)


# ---------------------------------------------------------------- 圆角卡片
def draw_round_rect(
    canvas: tk.Canvas, x0: float, y0: float, x1: float, y1: float,
    radius: float, fill: str = CARD, outline: str = BORDER,
    width: int = 1, tags: str = "",
) -> None:
    """用「矩形 + 四分之一圆弧」拼出一个真正圆角的矩形。

    Tk 的 create_polygon(smooth=True) 只能把角“削掉一点”，半径小的时候
    看起来仍是直角，所以这里用精确的 arc + line 组合来画。
    """
    radius = max(1.0, min(radius, (x1 - x0) / 2.0, (y1 - y0) / 2.0))
    r = radius
    fill_options = {"fill": fill, "outline": "", "tags": tags}
    # 中间两块矩形铺满，四角用 pieslice 圆弧补上
    canvas.create_rectangle(x0 + r, y0, x1 - r, y1, **fill_options)
    canvas.create_rectangle(x0, y0 + r, x1, y1 - r, **fill_options)
    corners = (
        (x0, y0, x0 + 2 * r, y0 + 2 * r, 90),
        (x1 - 2 * r, y0, x1, y0 + 2 * r, 0),
        (x1 - 2 * r, y1 - 2 * r, x1, y1, 270),
        (x0, y1 - 2 * r, x0 + 2 * r, y1, 180),
    )
    for (ax0, ay0, ax1, ay1, start) in corners:
        canvas.create_arc(
            ax0, ay0, ax1, ay1, start=start, extent=90,
            style="pieslice", fill=fill, outline="", tags=tags,
        )
    if not outline:
        return

    def stroke(color: str, thick: int) -> None:
        canvas.create_line(
            x0 + r, y0, x1 - r, y0, fill=color, width=thick, tags=tags
        )
        canvas.create_line(
            x0 + r, y1, x1 - r, y1, fill=color, width=thick, tags=tags
        )
        canvas.create_line(
            x0, y0 + r, x0, y1 - r, fill=color, width=thick, tags=tags
        )
        canvas.create_line(
            x1, y0 + r, x1, y1 - r, fill=color, width=thick, tags=tags
        )
        for (ax0, ay0, ax1, ay1, start) in corners:
            canvas.create_arc(
                ax0, ay0, ax1, ay1, start=start, extent=90, style="arc",
                outline=color, width=thick, tags=tags,
            )

    # Tk 的 Canvas 没有抗锯齿：用「3px 极淡 → 2px 稍淡 → 1px 本体」三层描边，
    # 让圆弧和斜边在视觉上过渡一下，看起来不那么毛糙。
    if width <= 1:
        stroke(_mix(outline, fill, 0.72), 3)
        stroke(_mix(outline, fill, 0.42), 2)
    stroke(outline, width)


def rounded_points(
    x0: float, y0: float, x1: float, y1: float, radius: float
) -> list:
    """圆角矩形的顶点序列，配合 smooth=True 的 create_polygon 使用。"""
    radius = max(1.0, min(radius, (x1 - x0) / 2.0, (y1 - y0) / 2.0))
    return [
        x0 + radius, y0, x1 - radius, y0, x1, y0, x1, y0 + radius,
        x1, y1 - radius, x1, y1, x1 - radius, y1, x0 + radius, y1,
        x0, y1, x0, y1 - radius, x0, y0 + radius, x0, y0,
    ]


def _page_color(widget: tk.Misc) -> str:
    """卡片外面那层底色，用来盖住方角。"""
    try:
        color = widget.master.cget("bg")  # type: ignore[attr-defined]
        if isinstance(color, str) and color:
            return color
    except (AttributeError, tk.TclError):
        pass
    return BG


_AA_IMAGES = {}


def _blend(color_a: str, color_b: str, alpha: float) -> str:
    """把 color_b 按 alpha 盖到 color_a 上，用于手写抗锯齿。"""
    if alpha <= 0:
        return color_a
    if alpha >= 1:
        return color_b
    a = _hex_to_rgb(color_a)
    b = _hex_to_rgb(color_b)
    mixed = [int(round(a[i] + (b[i] - a[i]) * alpha)) for i in range(3)]
    return "#%02x%02x%02x" % tuple(mixed)


def _aa_corner_image(tk_widget, radius, page, fill, border, corner):
    """预渲染一个带抗锯齿的圆角（四倍采样后混色）。"""
    key = (radius, page, fill, border, corner)
    cached = _AA_IMAGES.get(key)
    if cached is not None:
        return cached
    size = int(radius)
    image = tk.PhotoImage(master=tk_widget, width=size, height=size)
    samples = 4
    total = samples * samples
    rows = []
    for j in range(size):
        row = []
        for i in range(size):
            inside = 0
            ring = 0
            for sy in range(samples):
                for sx in range(samples):
                    x = i + (sx + 0.5) / samples
                    y = j + (sy + 0.5) / samples
                    if corner == "nw":
                        dx, dy = radius - x, radius - y
                    elif corner == "ne":
                        dx, dy = x - (size - radius), radius - y
                    elif corner == "sw":
                        dx, dy = radius - x, y - (size - radius)
                    else:
                        dx, dy = x - (size - radius), y - (size - radius)
                    dist = (dx * dx + dy * dy) ** 0.5
                    if dist <= radius - 1.0:
                        inside += 1
                    elif dist <= radius:
                        ring += 1
            a_fill = inside / total
            a_ring = ring / total
            color = _blend(page, border, a_ring)
            color = _blend(color, fill, a_fill)
            row.append(color)
        rows.append("{" + " ".join(row) + "}")
    image.put(" ".join(rows))
    _AA_IMAGES[key] = image
    return image


def round_corners(
    widget: tk.Widget,
    radius: int = RADIUS,
    page: str | None = None,
    fill: str = CARD,
    border: str = BORDER,
):
    """把一块 Frame 画成圆角卡片。

    在 Frame 底下垫一张同尺寸 Canvas，整圈画出圆角矩形的填充与描边，
    里面的控件照常 pack/grid 覆盖在底图之上。四角和四条边都是真正的
    圆弧，不会残留直角的 1px 边框。
    """
    if page is None:
        page = _page_color(widget)
    canvas = tk.Canvas(
        widget, bg=page, highlightthickness=0, bd=0, takefocus=0,
    )
    canvas.place(x=0, y=0, relwidth=1.0, relheight=1.0)

    canvas._corner_images = []  # type: ignore[attr-defined]

    def redraw(_event=None) -> None:
        width = widget.winfo_width()
        height = widget.winfo_height()
        if width < 6 or height < 6:
            return
        canvas.delete("all")
        canvas._corner_images = []  # type: ignore[attr-defined]
        inner = max(4, int(radius))
        # 四角用预渲染的抗锯齿贴图，四条边用直线，中间用矩形填充
        canvas.create_rectangle(
            inner, 1, width - inner, height - 1, fill=fill, outline="",
        )
        canvas.create_rectangle(
            1, inner, width - 1, height - inner, fill=fill, outline="",
        )
        canvas.create_line(inner, 1, width - inner, 1, fill=border, width=1)
        canvas.create_line(inner, height - 1, width - inner, height - 1,
                           fill=border, width=1)
        canvas.create_line(1, inner, 1, height - inner, fill=border, width=1)
        canvas.create_line(width - 1, inner, width - 1, height - inner,
                           fill=border, width=1)
        spots = (
            ("nw", 1, 1),
            ("ne", width - inner - 1, 1),
            ("sw", 1, height - inner - 1),
            ("se", width - inner - 1, height - inner - 1),
        )
        for corner, x, y in spots:
            image = _aa_corner_image(canvas, inner, page, fill, border, corner)
            canvas._corner_images.append(image)  # type: ignore[attr-defined]
            canvas.create_image(x, y, image=image, anchor="nw")

    canvas.bind("<Configure>", redraw)
    widget.bind("<Configure>", redraw, add="+")
    # Canvas.lower 是“把画布里的图元下沉”，这里要让画布本身沉到兄弟控件下面
    tk.Misc.lower(canvas)
    redraw()
    return canvas


def card(parent: tk.Misc, rounded: bool = True, **kwargs) -> tk.Frame:
    """1px 极淡描边的白色卡片，默认带圆角。"""
    options = {
        "bg": CARD,
        "highlightthickness": 0,
        "bd": 0,
    }
    options.update(kwargs)
    frame = tk.Frame(parent, **options)
    if rounded:
        frame.after_idle(lambda: round_corners(frame))
    return frame


def divider(parent: tk.Misc, horizontal: bool = True,
            color: str = DIVIDER) -> tk.Frame:
    """1px 分隔线。"""
    if horizontal:
        return tk.Frame(parent, bg=color, height=1, bd=0,
                        highlightthickness=0)
    return tk.Frame(parent, bg=color, width=1, bd=0,
                    highlightthickness=0)


# ---------------------------------------------------------------- 自绘控件
def _hex_to_rgb(color: str) -> tuple:
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def _mix(color_a: str, color_b: str, ratio: float) -> str:
    """把两个颜色按比例混合，用于悬停时“微微加深”。"""
    a = _hex_to_rgb(color_a)
    b = _hex_to_rgb(color_b)
    mixed = [int(round(a[i] + (b[i] - a[i]) * ratio)) for i in range(3)]
    return "#%02x%02x%02x" % tuple(mixed)


_MEASURE_CACHE: Dict[Tuple[str, str], int] = {}


def measure_text(font, text: str) -> int:
    """测文本像素宽；结果缓存，悬停重绘不再创建 Font 对象。"""
    key = (str(font), text)
    cached = _MEASURE_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        handle = tkfont.Font(font=font)
        width = int(handle.measure(text))
        handle.destroy()
    except tk.TclError:
        width = len(text) * 8
    if len(_MEASURE_CACHE) > 600:
        _MEASURE_CACHE.clear()
    _MEASURE_CACHE[key] = width
    return width


class FlatButton(tk.Canvas):
    """扁平圆角按钮：无默认边框，悬停底色微微加深，禁用时变灰。"""

    VARIANTS = {
        # name: (底色, 文字色, 悬停底色, 描边色)
        "primary": (ACCENT, ACCENT_TEXT, ACCENT_DARK, ACCENT),
        "soft": (ACCENT_SOFT, ACCENT_TEXT, "#e2ecfd", "#e8f0fe"),
        "ghost": (CARD, TEXT, SOFT, BUTTON_BORDER),
        "quiet": (CARD, MUTED, SOFT, CARD),
        "success": (OK, "#ffffff", "#438a66", OK),
    }

    def __init__(
        self,
        master: tk.Misc,
        text: str = "",
        command=None,
        variant: str = "ghost",
        width: int = 0,
        height: int = 28,
        radius: int = 7,
        font_size: int = 9,
        bold: bool = False,
        page: str = CARD,
    ) -> None:
        super().__init__(
            master, bg=page, highlightthickness=0, bd=0,
            cursor="hand2", takefocus=0,
        )
        self._text = text
        self._command = command
        self._variant = variant if variant in self.VARIANTS else "ghost"
        self._height = height
        self._radius = radius
        self._font = ui_font(font_size, bold)
        self._page = page
        self._enabled = True
        self._hover = False
        self._pressed = False
        self._min_width = width
        self._width = width
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._redraw()

    # -- 尺寸/绘制 ---------------------------------------------------
    def _text_width(self) -> int:
        return measure_text(self._font, self._text)

    def _preferred_width(self) -> int:
        if self._min_width:
            return self._min_width
        return self._text_width() + 26

    def _redraw(self) -> None:
        fill, foreground, hover, border = self.VARIANTS[self._variant]
        if not self._enabled:
            fill = SOFT
            foreground = HINT
            border = BORDER
        elif self._pressed:
            fill = _mix(hover, "#000000", 0.06)
        elif self._hover:
            fill = hover
        width = self._preferred_width()
        height = self._height
        tk.Canvas.configure(self, width=width, height=height)
        self.delete("all")
        radius = min(self._radius, height // 2)
        self._rounded_rect(1, 1, width - 1, height - 1, radius, fill, border)
        self.create_text(
            width / 2.0, height / 2.0 + 0.5,
            text=self._text, fill=foreground, font=self._font,
        )

    def _rounded_rect(self, x0, y0, x1, y1, radius, fill, outline) -> None:
        draw_round_rect(self, x0, y0, x1, y1, radius, fill, outline)

    # -- 交互 ---------------------------------------------------------
    def _on_enter(self, _event=None) -> None:
        if not self._enabled:
            return
        self._hover = True
        self._redraw()

    def _on_leave(self, _event=None) -> None:
        self._hover = False
        self._pressed = False
        self._redraw()

    def _on_press(self, _event=None) -> None:
        if not self._enabled:
            return
        self._pressed = True
        self._redraw()

    def _on_release(self, _event=None) -> None:
        was_pressed = self._pressed
        self._pressed = False
        self._redraw()
        if was_pressed and self._enabled and self._command is not None:
            self._command()

    # -- 兼容 ttk 风格的接口 -------------------------------------------
    def configure(self, **kwargs):  # noqa: D401 - 与 ttk.Button 保持一致
        if "text" in kwargs:
            self._text = str(kwargs.pop("text"))
        if "state" in kwargs:
            state = kwargs.pop("state")
            self._enabled = str(state) not in ("disabled", "readonly")
        if "command" in kwargs:
            self._command = kwargs.pop("command")
        if "variant" in kwargs:
            variant = kwargs.pop("variant")
            if variant in self.VARIANTS:
                self._variant = variant
        if "width" in kwargs:
            self._min_width = int(kwargs.pop("width") or 0)
        super().configure(**kwargs)
        self._redraw()
        return None

    config = configure

    def state(self, spec=None):
        """支持 ttk 的 ``state(["disabled"])`` 写法。"""
        if spec is None:
            return ("disabled",) if not self._enabled else ()
        specs = [spec] if isinstance(spec, str) else list(spec)
        for item in specs:
            if item == "disabled":
                self._enabled = False
            elif item in ("!disabled", "normal"):
                self._enabled = True
        self._redraw()
        return None


class Chip(tk.Canvas):
    """小圆角徽标：连接状态、帧数、RX 字节数等。"""

    def __init__(
        self,
        master: tk.Misc,
        text: str = "",
        textvariable=None,
        fill: str = SOFT,
        foreground: str = MUTED,
        font_size: int = 8,
        bold: bool = True,
        height: int = 20,
        padx: int = 9,
        page: str = CARD,
    ) -> None:
        super().__init__(
            master, bg=page, highlightthickness=0, bd=0, takefocus=0,
        )
        self._text = text
        self._variable = textvariable
        self._fill = fill
        self._foreground = foreground
        self._font = ui_font(font_size, bold)
        self._height = height
        self._padx = padx
        self._page = page
        if textvariable is not None:
            textvariable.trace_add("write", self._variable_changed)
            self._text = str(textvariable.get())
        self._redraw()

    def _variable_changed(self, *_args) -> None:
        self._text = str(self._variable.get())
        self._redraw()

    def _text_width(self) -> int:
        try:
            return tkfont.Font(font=self._font).measure(self._text)
        except tk.TclError:
            return len(self._text) * 7

    def _redraw(self) -> None:
        width = self._text_width() + self._padx * 2
        height = self._height
        tk.Canvas.configure(self, width=width, height=height)
        self.delete("all")
        draw_round_rect(
            self, 1, 1, width - 1, height - 1, height / 2.0,
            fill=self._fill, outline="",
        )
        self.create_text(
            width / 2.0, height / 2.0 + 0.5,
            text=self._text, fill=self._foreground, font=self._font,
        )

    def configure(self, **kwargs):
        if "text" in kwargs:
            self._text = str(kwargs.pop("text"))
        if "bg" in kwargs:
            self._fill = str(kwargs.pop("bg"))
        if "fg" in kwargs:
            self._foreground = str(kwargs.pop("fg"))
        super().configure(**kwargs)
        self._redraw()
        return None

    config = configure


def style_menu(menu: tk.Menu) -> None:
    """把 tk.Menu 也调成同一套扁平配色（递归处理子菜单）。"""
    try:
        menu.configure(
            bg=CARD,
            fg=TEXT,
            activebackground=ACCENT_SOFT,
            activeforeground=ACCENT_TEXT,
            bd=0,
            relief="flat",
            activeborderwidth=0,
            font=ui_font(9),
            selectcolor=ACCENT,
        )
    except tk.TclError:
        return
    try:
        last = menu.index("end")
    except tk.TclError:
        return
    if last is None:
        return
    for index in range(int(last) + 1):
        try:
            if menu.type(index) == "cascade":
                style_menu(menu.nametowidget(menu.entrycget(index, "menu")))
        except (tk.TclError, KeyError):
            continue


def make_badge(parent: tk.Misc, text: str) -> Chip:
    return Chip(parent, text=text, fill=SOFT, foreground=MUTED, page=CARD)


# ---------------------------------------------------------------- ttk 样式
def apply_style(root: tk.Misc) -> ttk.Style:
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(".", font=ui_font(9), background=BG, foreground=TEXT)
    style.configure("TFrame", background=BG)
    style.configure("Card.TFrame", background=CARD)
    style.configure("CardAlt.TFrame", background=CARD_ALT)
    style.configure("Header.TFrame", background=BG)
    style.configure("Status.TFrame", background=STATUS_BG)

    style.configure("TLabel", background=BG, foreground=TEXT, font=ui_font(9))
    style.configure("Card.TLabel", background=CARD, foreground=TEXT,
                    font=ui_font(9))
    style.configure("CardMuted.TLabel", background=CARD, foreground=MUTED,
                    font=ui_font(8))
    style.configure("Muted.TLabel", background=BG, foreground=MUTED,
                    font=ui_font(8))
    style.configure("Title.TLabel", background=BG, foreground=TEXT,
                    font=ui_font(13, True))
    style.configure("Subtitle.TLabel", background=BG, foreground=MUTED,
                    font=ui_font(8))
    style.configure("CardTitle.TLabel", background=CARD, foreground=TEXT,
                    font=ui_font(10, True))
    style.configure("Tiny.TLabel", background=CARD, foreground=MUTED,
                    font=ui_font(8))
    style.configure("Version.TLabel", background=CARD, foreground=HINT,
                    font=ui_font(8))
    style.configure("AppName.TLabel", background=CARD, foreground=TEXT,
                    font=ui_font(12, True))
    style.configure("StatusMuted.TLabel", background=STATUS_BG,
                    foreground=MUTED, font=ui_font(8))

    # 按钮：扁平、无 3D 边框，悬停只加深一点底色
    style.configure(
        "TButton",
        background="#f8fafc",
        foreground=TEXT,
        padding=(12, 5),
        borderwidth=1,
        bordercolor=BUTTON_BORDER,
        lightcolor=BUTTON_BORDER,
        darkcolor=BUTTON_BORDER,
        relief="flat",
        focusthickness=0,
        font=ui_font(9),
    )
    style.map(
        "TButton",
        background=[("pressed", "#eef2f8"), ("active", "#f2f5fa"),
                    ("disabled", "#f7f9fc")],
        bordercolor=[("active", "#e6ebf2"), ("pressed", "#e0e6ee")],
        foreground=[("disabled", HINT)],
    )
    style.configure(
        "Accent.TButton",
        background=ACCENT,
        foreground=ACCENT_TEXT,
        padding=(16, 6),
        borderwidth=0,
        font=ui_font(9, True),
    )
    style.map(
        "Accent.TButton",
        background=[("pressed", "#5f92e4"), ("active", ACCENT_DARK),
                    ("disabled", "#dbe7f8")],
        foreground=[("disabled", "#ffffff")],
    )
    style.configure(
        "Soft.TButton",
        background=ACCENT_SOFT,
        foreground=ACCENT_TEXT,
        padding=(10, 4),
        borderwidth=0,
        font=ui_font(9),
    )
    style.map(
        "Soft.TButton",
        background=[("pressed", "#d5e4fb"), ("active", "#dfeafc")],
    )
    style.configure(
        "Success.TButton",
        background=OK,
        foreground="#ffffff",
        padding=(10, 4),
        borderwidth=0,
        font=ui_font(9, True),
    )
    style.map(
        "Success.TButton",
        background=[("active", "#438a66"), ("pressed", "#3b7d5c"),
                    ("disabled", "#e8f4ed")],
        foreground=[("disabled", "#a9c9b8")],
    )
    for name in ("Compact.TButton", "CompactSuccess.TButton",
                 "CompactSoft.TButton"):
        base = "TButton"
        padding = (9, 3)
        font = ui_font(8)
        if name == "CompactSuccess.TButton":
            style.configure(name, background=OK, foreground="#ffffff",
                            padding=(10, 3), borderwidth=0,
                            font=ui_font(8, True))
            style.map(
                name,
                background=[("active", "#438a66"), ("pressed", "#3b7d5c"),
                            ("disabled", "#e8f4ed")],
                foreground=[("disabled", "#a9c9b8")],
            )
            continue
        if name == "CompactSoft.TButton":
            style.configure(name, background=ACCENT_SOFT,
                            foreground=ACCENT_TEXT, padding=padding,
                            borderwidth=0, font=font)
            style.map(name, background=[("active", "#dfeafc"),
                                        ("pressed", "#d5e4fb")])
            continue
        style.configure(name, background=SOFT, foreground=TEXT,
                        padding=padding, borderwidth=0, font=font, relief="flat")
        style.map(name, background=[("active", "#e7edf5"),
                                    ("pressed", "#e3e9f1")])

    # 顶栏菜单按钮：更像一枚普通的扁平按钮
    style.configure(
        "Menu.TMenubutton",
        background="#f8fafc",
        foreground=TEXT,
        padding=(12, 5),
        borderwidth=1,
        bordercolor=BUTTON_BORDER,
        lightcolor=BUTTON_BORDER,
        darkcolor=BUTTON_BORDER,
        relief="flat",
        font=ui_font(9),
        arrowsize=0,
    )
    style.map(
        "Menu.TMenubutton",
        background=[("active", SOFT), ("pressed", "#e8eef6")],
        bordercolor=[("active", "#e6ebf2")],
    )

    # 下拉框/输入框：去掉 3D 效果，只留 1px 极淡描边
    style.configure(
        "TCombobox",
        padding=(8, 4),
        arrowsize=11,
        fieldbackground=CARD,
        background=CARD,
        foreground=TEXT,
        bordercolor=BORDER,
        lightcolor=CARD,
        darkcolor=CARD,
        arrowcolor=MUTED,
        relief="flat",
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", CARD), ("disabled", "#f4f6f9")],
        bordercolor=[("focus", ACCENT), ("hover", "#cfd6df")],
        lightcolor=[("focus", ACCENT)],
        darkcolor=[("focus", ACCENT)],
        arrowcolor=[("hover", TEXT)],
        foreground=[("disabled", HINT)],
        selectbackground=[("readonly", CARD)],
        selectforeground=[("readonly", TEXT)],
    )
    style.configure(
        "TEntry",
        padding=(8, 5),
        fieldbackground=CARD,
        foreground=TEXT,
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER,
        relief="flat",
    )
    style.map(
        "TEntry",
        bordercolor=[("focus", ACCENT)],
        lightcolor=[("focus", ACCENT)],
        darkcolor=[("focus", ACCENT)],
    )
    style.configure("TSpinbox", padding=(7, 4), arrowsize=11,
                    fieldbackground=CARD, bordercolor=BORDER,
                    lightcolor=BORDER, darkcolor=BORDER, arrowcolor=MUTED)
    style.configure(
        "TCheckbutton",
        background=CARD,
        foreground=TEXT,
        font=ui_font(9),
        focusthickness=0,
        focustextcolor=BG,
    )
    style.map(
        "TCheckbutton",
        background=[("active", CARD)],
        indicatorcolor=[("selected", ACCENT), ("!selected", CARD)],
    )
    style.configure(
        "TScrollbar",
        background="#d8dee7",
        troughcolor=BG,
        bordercolor=BG,
        lightcolor="#d8dee7",
        darkcolor="#d8dee7",
        arrowcolor=MUTED,
        borderwidth=0,
        arrowsize=10,
        relief="flat",
    )
    style.map("TScrollbar", background=[("active", "#c3cbd7")])
    style.configure("TPanedwindow", background=BG)
    style.configure("Sash", sashthickness=10, gripcount=0, background=BG)
    style.configure(
        "Treeview",
        background=CARD,
        fieldbackground=CARD,
        foreground=TEXT,
        rowheight=26,
        borderwidth=0,
        font=ui_font(9),
    )
    style.configure(
        "Treeview.Heading",
        background="#f7f9fc",
        foreground=MUTED,
        font=ui_font(8, True),
        borderwidth=0,
        relief="flat",
    )
    style.map("Treeview.Heading", background=[("active", SOFT)])
    return style


# ---------------------------------------------------------------- 其它控件
class DotToggle(tk.Frame):
    """用 ● / ○ 表示选中状态，比 ttk Checkbutton 的方框更清爽。"""

    def __init__(
        self,
        master: tk.Misc,
        text: str,
        variable: tk.BooleanVar,
        command=None,
        bg: str = CARD,
        font_size: int = 9,
    ) -> None:
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self.variable = variable
        self.command = command
        self._bg = bg
        self._enabled = True
        self.dot = tk.Label(
            self, bg=bg, fg=ACCENT_DARK, font=ui_font(font_size + 1, True),
            padx=0, pady=0, cursor="hand2",
        )
        self.text_label = tk.Label(
            self, text=text, bg=bg, fg=TEXT, font=ui_font(font_size),
            padx=3, pady=0, cursor="hand2",
        )
        self.dot.pack(side=tk.LEFT)
        self.text_label.pack(side=tk.LEFT)
        self.dot.bind("<Button-1>", self._clicked)
        self.text_label.bind("<Button-1>", self._clicked)
        self._trace = variable.trace_add("write", self._variable_changed)
        self._refresh()

    def _variable_changed(self, *_args: object) -> None:
        self._refresh()

    def _refresh(self) -> None:
        try:
            selected = bool(self.variable.get())
            self.dot.configure(
                text="\u25cf" if selected else "\u25cb",
                fg=ACCENT_DARK if selected else HINT,
            )
            self.text_label.configure(fg=TEXT if selected else MUTED)
        except tk.TclError:
            pass

    def _clicked(self, _event: tk.Event) -> str:
        if not self._enabled:
            return "break"
        self.variable.set(not bool(self.variable.get()))
        if self.command is not None:
            self.command()
        return "break"

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.dot.configure(cursor="hand2" if enabled else "arrow")
        self.text_label.configure(cursor="hand2" if enabled else "arrow")


class Tooltip:
    """鼠标停留后显示完整文字（第一次悬停才创建窗口，不影响启动速度）。"""

    def __init__(
        self,
        widget: tk.Misc,
        text_fn,
        delay: int = 450,
        above: bool = False,
        wraplength: int = 780,
    ) -> None:
        self.widget = widget
        self.text_fn = text_fn
        self.delay = delay
        self.above = above
        self.wraplength = wraplength
        self._after = None
        self._tip = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None) -> None:
        self._cancel()
        try:
            self._after = self.widget.after(self.delay, self._show)
        except tk.TclError:
            self._after = None

    def _cancel(self) -> None:
        if self._after is not None:
            try:
                self.widget.after_cancel(self._after)
            except (tk.TclError, ValueError):
                pass
            self._after = None

    def _show(self) -> None:
        self._after = None
        try:
            text = str(self.text_fn() or "")
        except Exception:
            text = ""
        if not text:
            return
        try:
            x = self.widget.winfo_rootx() + 6
            y = self.widget.winfo_rooty()
            height = self.widget.winfo_height()
        except tk.TclError:
            return
        tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tip.configure(bg=TOOLTIP_BG)
        label = tk.Label(
            tip,
            text=text,
            bg=TOOLTIP_BG,
            fg=TOOLTIP_FG,
            font=ui_font(8),
            justify="left",
            anchor="w",
            padx=9,
            pady=5,
            wraplength=self.wraplength,
        )
        label.pack()
        tip.update_idletasks()
        tip_h = tip.winfo_height()
        if self.above:
            y = max(0, y - tip_h - 4)
        else:
            y = y + height + 4
        screen_w = tip.winfo_screenwidth()
        if x + tip.winfo_width() > screen_w - 8:
            x = max(0, screen_w - tip.winfo_width() - 8)
        tip.wm_geometry("+%d+%d" % (x, y))
        self._tip = tip

    def _hide(self, _event=None) -> None:
        self._cancel()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except tk.TclError:
                pass
            self._tip = None


class PowerDot(tk.Canvas):
    """串口开关圆点：绿点开启、灰点关闭，中间态用琥珀色。"""

    COLORS = {
        "closed": "#94a3b8",
        "open": "#16a34a",
        "opening": "#f59e0b",
        "scanning": "#f59e0b",
        "closing": "#94a3b8",
    }

    def __init__(
        self,
        master: tk.Misc,
        command,
        bg: str = CARD,
        size: int = 19,
    ) -> None:
        super().__init__(
            master, width=size, height=size, bg=bg,
            highlightthickness=0, bd=0, cursor="hand2",
        )
        self.command = command
        self._size = size
        self._bg = bg
        self._state = "closed"
        self.bind("<Button-1>", lambda _e: self.command())
        self._draw()

    def _dot_image(self, color: str) -> tk.PhotoImage:
        key = ("dot", color, self._size, self._bg)
        cached = _AA_IMAGES.get(key)
        if cached is not None:
            return cached
        size = self._size
        radius = (size - 6) / 2.0
        center = size / 2.0
        samples = 4
        total = samples * samples
        image = tk.PhotoImage(master=self, width=size, height=size)
        rows = []
        for y in range(size):
            row = []
            for x in range(size):
                hits = 0
                for sy in range(samples):
                    for sx in range(samples):
                        px = x + (sx + 0.5) / samples - center
                        py = y + (sy + 0.5) / samples - center
                        if (px * px + py * py) ** 0.5 <= radius:
                            hits += 1
                row.append(_blend(self._bg, color, hits / total))
            rows.append("{" + " ".join(row) + "}")
        image.put(" ".join(rows))
        _AA_IMAGES[key] = image
        return image

    def _draw(self) -> None:
        self.delete("all")
        color = self.COLORS.get(self._state, self.COLORS["closed"])
        size = self._size
        # 四倍采样预渲染圆点，边缘有半透明过渡，
        # 看起来是真正的圆而不是锯齿圈。
        self._image = self._dot_image(color)
        self.create_image(size / 2.0, size / 2.0, image=self._image)

    def set_state(self, state: str) -> None:
        self._state = state
        self._draw()
