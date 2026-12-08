# -*- coding: utf-8 -*-
"""曲线关键字设置对话框。"""

from __future__ import annotations

import tkinter as tk
from tkinter import colorchooser, messagebox, ttk
from typing import Callable, List, Optional

import theme
from data_parser import AXIS_IDS, AXIS_LABELS, KeywordRule, normalize_rules


class KeywordDialog:
    """每个关键字一行：关键字、纵轴组、文字颜色、是否显示曲线。"""

    def __init__(
        self,
        parent: tk.Misc,
        rules: List[KeywordRule],
        on_apply: Callable[[List[KeywordRule]], None],
        get_log_text: Optional[Callable[[], str]] = None,
        copy_log: Optional[Callable[[], None]] = None,
    ) -> None:
        self.parent = parent
        self.on_apply = on_apply
        self._get_log_text = get_log_text
        self._copy_log = copy_log
        self.win = tk.Toplevel(parent)
        self.win.title("曲线关键字设置")
        self.win.configure(bg=theme.CARD)
        self.win.transient(parent)
        self.win.minsize(760, 560)
        self.win.geometry("900x650")
        self._center()
        self.win.protocol("WM_DELETE_WINDOW", self._cancel)
        self.win.bind("<Escape>", lambda _e: self._cancel())

        self._rows: List[dict] = []
        self._preview_text: Optional[tk.Text] = None
        self._preview_status = tk.StringVar(value="")

        intro = tk.Label(
            self.win,
            text="每个关键字占一行，只取它后面的第一个数字；"
                 "同一行可以包含多个关键字。圆点“显示”决定是否画图，"
                 "纵轴组决定它与哪些关键字共用刻度。",
            bg=theme.CARD,
            fg=theme.MUTED,
            font=theme.ui_font(9),
            anchor="w",
            justify="left",
            wraplength=850,
        )
        intro.pack(fill=tk.X, padx=18, pady=(16, 10))

        table = tk.Frame(self.win, bg=theme.CARD)
        table.pack(fill=tk.X, padx=18)
        table.columnconfigure(1, weight=1, minsize=260)
        table.columnconfigure(2, minsize=110)
        table.columnconfigure(3, minsize=60)
        table.columnconfigure(4, minsize=65)
        table.columnconfigure(5, minsize=65)
        self._table = table

        for column, text in enumerate(("#", "关键字", "纵轴组", "颜色", "显示", "")):
            ttk.Label(
                table,
                text=text,
                style="CardMuted.TLabel",
                anchor="w",
            ).grid(row=0, column=column, sticky="w", padx=(0, 8), pady=(0, 5))

        if self._get_log_text is not None:
            self._build_log_preview()

        footer = tk.Frame(self.win, bg=theme.CARD)
        footer.pack(fill=tk.X, padx=18, pady=14)

        ttk.Button(
            footer,
            text="+ 添加一行",
            style="Soft.TButton",
            command=self._add_empty_row,
        ).pack(side=tk.LEFT)
        ttk.Button(
            footer, text="保存", style="Accent.TButton", command=self._save
        ).pack(side=tk.RIGHT)
        ttk.Button(
            footer, text="取消", command=self._cancel
        ).pack(side=tk.RIGHT, padx=(0, 8))

        for rule in rules:
            self._add_row(rule)
        if not self._rows:
            self._add_row(KeywordRule("DATA:", 1, 8, "left", "", True))
        self.win.after(80, self._focus_first)
        self.win.grab_set()

    # ------------------------------------------------------------------
    # log 框预览/复制
    # ------------------------------------------------------------------
    def _build_log_preview(self) -> None:
        card = tk.Frame(self.win, bg=theme.CARD)
        card.pack(fill=tk.BOTH, expand=True, padx=18, pady=(12, 0))
        header = tk.Frame(card, bg=theme.CARD)
        header.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(
            header, text="log框内容（只读，可复制）",
            style="CardMuted.TLabel",
        ).pack(side=tk.LEFT)
        tk.Label(
            header, textvariable=self._preview_status,
            bg=theme.CARD, fg=theme.ACCENT_DARK,
            font=theme.ui_font(8),
        ).pack(side=tk.LEFT, padx=(10, 0))
        ttk.Button(
            header, text="复制选中", style="Compact.TButton",
            command=self._copy_selected_log,
        ).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(
            header, text="复制全部", style="Compact.TButton",
            command=self._copy_all_log,
        ).pack(side=tk.RIGHT)
        ttk.Button(
            header, text="刷新", style="Compact.TButton",
            command=self._refresh_log_preview,
        ).pack(side=tk.RIGHT, padx=(0, 6))

        body = tk.Frame(card, bg=theme.CARD)
        body.pack(fill=tk.BOTH, expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        text = tk.Text(
            body, height=7, wrap="none", bd=0, relief="flat",
            bg=theme.CARD_ALT, fg=theme.TEXT, font=theme.mono_font(9),
            padx=7, pady=5, state="disabled",
            highlightthickness=0,
        )
        yscroll = tk.Scrollbar(
            body, orient=tk.VERTICAL, command=text.yview,
            bg=theme.CARD, troughcolor=theme.CARD_ALT,
            activebackground=theme.SOFT, bd=0, relief="flat", width=12,
        )
        xscroll = tk.Scrollbar(
            body, orient=tk.HORIZONTAL, command=text.xview,
            bg=theme.CARD, troughcolor=theme.CARD_ALT,
            activebackground=theme.SOFT, bd=0, relief="flat", width=12,
        )
        text.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        text.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        self._preview_text = text
        self._refresh_log_preview()

    def _refresh_log_preview(self) -> None:
        if self._preview_text is None or self._get_log_text is None:
            return
        try:
            content = self._get_log_text() or ""
        except tk.TclError:
            return
        # 预览只保留最近 16000 字，复制全部仍使用 log 框的完整内容。
        clipped = len(content) > 16000
        shown = content[-16000:] if clipped else content
        self._preview_text.configure(state="normal")
        self._preview_text.delete("1.0", "end")
        if clipped:
            self._preview_text.insert(
                "end", "…（仅预览最近 16000 字，复制全部会复制完整内容）\n"
            )
        self._preview_text.insert("end", shown)
        self._preview_text.configure(state="disabled")
        self._preview_text.see("end")
        self._set_preview_status("已刷新")

    def _copy_all_log(self) -> None:
        if self._copy_log is not None:
            try:
                self._copy_log()
                self._set_preview_status("已复制 log框全部内容")
                return
            except tk.TclError:
                pass
        if self._preview_text is None:
            return
        content = self._preview_text.get("1.0", "end-1c")
        self.win.clipboard_clear()
        self.win.clipboard_append(content)
        self._set_preview_status("已复制预览内容")

    def _copy_selected_log(self) -> None:
        if self._preview_text is None:
            return
        try:
            content = self._preview_text.get("sel.first", "sel.last")
        except tk.TclError:
            self._set_preview_status("请先在预览中选择文字")
            return
        self.win.clipboard_clear()
        self.win.clipboard_append(content)
        self._set_preview_status("已复制选中文字")

    def _set_preview_status(self, text: str) -> None:
        self._preview_status.set(text)
        try:
            self.win.after(3000, lambda: self._clear_preview_status(text))
        except tk.TclError:
            pass

    def _clear_preview_status(self, expected: str) -> None:
        if self._preview_status.get() == expected:
            self._preview_status.set("")

    # ------------------------------------------------------------------
    # 行
    # ------------------------------------------------------------------
    def _center(self) -> None:
        self.parent.update_idletasks()
        try:
            width = 900
            height = 650
            x = self.parent.winfo_rootx() + max(
                0, (self.parent.winfo_width() - width) // 2
            )
            y = self.parent.winfo_rooty() + max(
                0, (self.parent.winfo_height() - height) // 2
            )
            self.win.geometry("+%d+%d" % (x, y))
        except tk.TclError:
            pass

    def _add_empty_row(self) -> None:
        if len(self._rows) >= 10:
            messagebox.showinfo(
                "最多 10 行", "最多配置 10 个关键字。", parent=self.win
            )
            return
        color = theme.TEXT_KEYWORD_COLORS[
            len(self._rows) % len(theme.TEXT_KEYWORD_COLORS)
        ]
        self._add_row(KeywordRule("", 1, 8, "left", color, True))

    def _add_row(self, rule: KeywordRule) -> None:
        index = len(self._rows)
        number = ttk.Label(
            self._table, text=str(index + 1), style="CardMuted.TLabel",
            width=3,
        )
        keyword = tk.StringVar(value=rule.keyword)
        entry = ttk.Entry(self._table, textvariable=keyword)
        axis_label = AXIS_LABELS.get(rule.axis, AXIS_LABELS["left"])
        axis = tk.StringVar(value=axis_label)
        axis_combo = ttk.Combobox(
            self._table,
            textvariable=axis,
            values=[AXIS_LABELS[key] for key in AXIS_IDS],
            width=8,
            state="readonly",
        )
        color = tk.StringVar(
            value=rule.color
            or theme.TEXT_KEYWORD_COLORS[index % len(theme.TEXT_KEYWORD_COLORS)]
        )
        color_btn = tk.Button(
            self._table,
            text=" ",
            bg=color.get(),
            activebackground=color.get(),
            width=3,
            relief="flat",
            bd=1,
            cursor="hand2",
        )
        color_btn.configure(
            command=lambda var=color, button=color_btn: self._choose_color(
                var, button
            )
        )
        visible = tk.BooleanVar(value=rule.visible)
        visible_check = theme.DotToggle(
            self._table, "显示", visible, bg=theme.CARD, font_size=8
        )
        remove = ttk.Button(
            self._table, text="删除",
            command=lambda current=None: None,
        )
        row = {
            "number": number,
            "keyword": keyword,
            "entry": entry,
            "axis": axis,
            "color": color,
            "visible": visible,
            "widgets": (
                number, entry, axis_combo, color_btn, visible_check, remove
            ),
        }
        remove.configure(command=lambda current=row: self._remove_row(current))
        self._rows.append(row)
        self._regrid()

    def _remove_row(self, row: dict) -> None:
        if row not in self._rows:
            return
        for widget in row["widgets"]:
            widget.destroy()
        self._rows.remove(row)
        self._regrid()

    def _regrid(self) -> None:
        pads = ((0, 8), (0, 8), (0, 8), (0, 8), (0, 8), (0, 2))
        for index, row in enumerate(self._rows):
            grid_row = index + 1
            for column, widget in enumerate(row["widgets"]):
                widget.grid(
                    row=grid_row,
                    column=column,
                    sticky="ew" if column == 1 else "w",
                    padx=pads[column],
                    pady=2,
                )
            row["number"].configure(text=str(index + 1))

    def _choose_color(self, color_var: tk.StringVar, button: tk.Button) -> None:
        _rgb, chosen = colorchooser.askcolor(
            color=color_var.get() or theme.ACCENT_DARK,
            parent=self.win,
            title="选择关键字颜色",
        )
        if chosen:
            color_var.set(chosen)
            button.configure(bg=chosen, activebackground=chosen)

    def _focus_first(self) -> None:
        if self._rows:
            try:
                self._rows[0]["entry"].focus_set()
            except tk.TclError:
                pass

    # ------------------------------------------------------------------
    # 保存/取消
    # ------------------------------------------------------------------
    def _save(self) -> None:
        if not self._rows:
            messagebox.showwarning(
                "没有关键字", "请至少添加一行关键字。", parent=self.win
            )
            return
        result: List[KeywordRule] = []
        seen = set()
        for index, row in enumerate(self._rows, start=1):
            keyword = row["entry"].get().strip()
            if not keyword:
                messagebox.showwarning(
                    "关键字为空", "第 %d 行的关键字为空。" % index,
                    parent=self.win,
                )
                row["entry"].focus_set()
                return
            key = keyword.lower()
            if key in seen:
                messagebox.showwarning(
                    "关键字重复",
                    "关键字“%s”重复了，请保留一行。" % keyword,
                    parent=self.win,
                )
                return
            seen.add(key)
            label = row["axis"].get()
            axis = next(
                (key for key, value in AXIS_LABELS.items() if value == label),
                "left",
            )
            result.append(
                KeywordRule(
                    keyword=keyword,
                    start_channel=1,
                    channels=8,
                    axis=axis,
                    color=row["color"].get(),
                    visible=bool(row["visible"].get()),
                )
            )

        rules = normalize_rules(result)
        self.on_apply(rules)
        self.win.destroy()

    def _cancel(self) -> None:
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        self.win.destroy()
