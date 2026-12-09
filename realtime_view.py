# -*- coding: utf-8 -*-
"""实时数据显示窗口。

菜单「实时数据显示…」打开，独立的小窗口，列出每个关键字当前的值：

- 不做模态（没有 ``grab_set``），主界面的绘图、滚动、菜单都能继续操作；
- 数据来自主窗口收到的最新帧，只在值变化时调用 Treeview 更新，开销很小；
- 某个关键字超过几秒没更新时整行变灰，方便一眼看出断流。
"""

import time
from typing import Dict, List, Optional, Tuple

import tkinter as tk
from tkinter import ttk

import theme

#: 超过这个秒数没有新数据就认为该关键字“不再刷新”
STALE_SECONDS = 3.0


def format_value(value: float) -> str:
    """把数值格式化成“好看又不丢精度”的文本。"""
    if value == int(value) and abs(value) < 1e15:
        return "%d" % int(value)
    text = "%.4f" % value
    return text.rstrip("0").rstrip(".")


def format_stamp(stamp: float) -> str:
    moment = time.localtime(stamp)
    return "%s.%03d" % (
        time.strftime("%H:%M:%S", moment),
        int((stamp % 1.0) * 1000),
    )


class RealtimeWindow(tk.Toplevel):
    """关键字实时值一览表（非模态）。"""

    def __init__(
        self,
        master: tk.Misc,
        on_close: Optional[callable] = None,
        port_label: str = "",
    ) -> None:
        super().__init__(master)
        self.title("实时数据 · Uart-sfp")
        self.configure(bg=theme.BG)
        self.geometry("440x400")
        self.minsize(360, 240)
        # transient 只影响窗口层级（始终压在主窗口之上），不会像 grab_set
        # 那样把输入事件全抢走，主界面照常可以操作。
        try:
            self.transient(master.winfo_toplevel())
        except tk.TclError:
            pass

        self._on_close = on_close
        self._rows: Dict[str, str] = {}
        self._cache: Dict[str, Tuple[str, str, bool]] = {}
        self._empty_text = "还没有数据：点“开始”或让串口输出带关键字的行"
        self.protocol("WM_DELETE_WINDOW", self.close)

        card = theme.card(self)
        card.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)
        header = tk.Frame(card, bg=theme.CARD)
        header.pack(fill=tk.X, padx=14, pady=(12, 8))
        ttk.Label(header, text="实时数据", style="CardTitle.TLabel").pack(
            side=tk.LEFT
        )
        self.port_chip = theme.Chip(
            header, text=port_label or "未连接", fill=theme.SOFT,
            foreground=theme.MUTED, height=20, padx=8,
        )
        self.port_chip.pack(side=tk.LEFT, padx=(10, 0))
        self.count_var = tk.StringVar(value="0 个关键字")
        ttk.Label(header, textvariable=self.count_var, style="Muted.TLabel").pack(
            side=tk.RIGHT
        )

        body = tk.Frame(card, bg=theme.CARD)
        body.pack(fill=tk.BOTH, expand=True, padx=14, pady=(0, 4))
        self.tree = ttk.Treeview(
            body,
            columns=("value", "stamp"),
            show="tree headings",
            height=10,
            selectmode="browse",
        )
        self.tree.heading("#0", text="关键字", anchor="w")
        self.tree.heading("value", text="当前值", anchor="e")
        self.tree.heading("stamp", text="更新于", anchor="e")
        self.tree.column("#0", width=150, minwidth=90, stretch=True)
        self.tree.column("value", width=96, minwidth=70, anchor="e", stretch=False)
        self.tree.column("stamp", width=110, minwidth=96, anchor="e", stretch=False)
        scroll = ttk.Scrollbar(body, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.tag_configure("stale", foreground=theme.HINT)

        self.hint_var = tk.StringVar(value=self._empty_text)
        ttk.Label(
            card, textvariable=self.hint_var, style="Muted.TLabel",
            wraplength=380, justify="left",
        ).pack(fill=tk.X, padx=14, pady=(2, 12))

    # ---- 外部接口 ----------------------------------------------------
    def set_port(self, label: str) -> None:
        self.port_chip.configure(text=label or "未连接")

    def set_values(
        self, values: Dict[str, Tuple[float, float]], now: Optional[float] = None
    ) -> None:
        """values: {关键字: (数值, 收到数据的时间)}；只刷新变化过的行。"""
        moment = time.time() if now is None else now
        if not values:
            self._show_empty()
            return
        if len(self._rows) != len(values):
            self._sync_rows(list(values.keys()))
        for keyword, (value, stamp) in values.items():
            iid = self._rows.get(keyword)
            if iid is None:
                continue
            text = format_value(value)
            when = format_stamp(stamp)
            stale = (moment - stamp) > STALE_SECONDS
            if self._cache.get(keyword) == (text, when, stale):
                continue
            self._cache[keyword] = (text, when, stale)
            self.tree.item(
                iid,
                text=keyword,
                values=(text, when),
                tags=("stale",) if stale else (),
            )
        self.hint_var.set("")
        self.count_var.set("%d 个关键字" % len(self._rows))

    def clear(self) -> None:
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self._rows.clear()
        self._cache.clear()
        self._show_empty()

    def close(self) -> None:
        callback = self._on_close
        self._on_close = None
        try:
            self.destroy()
        except tk.TclError:
            pass
        if callback is not None:
            callback()

    # ---- 内部 --------------------------------------------------------
    def _show_empty(self) -> None:
        if self._rows:
            for iid in self.tree.get_children():
                self.tree.delete(iid)
            self._rows.clear()
            self._cache.clear()
        self.hint_var.set(self._empty_text)
        self.count_var.set("0 个关键字")

    def _sync_rows(self, keywords: List[str]) -> None:
        """行集合变化时重建一次（关键字增删），比逐行比对省事也更稳。"""
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self._rows.clear()
        self._cache.clear()
        for keyword in keywords:
            iid = self.tree.insert("", "end", text=keyword, values=("--", "--"))
            self._rows[keyword] = iid
