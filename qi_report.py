# -*- coding: utf-8 -*-
"""把日志文本解析成带中文注释的 QI 报文清单。

供两处使用：
- 主窗口菜单“QI 解析日志…”：选择文件或解析当前 log 框；
- 命令行：``python qi_report.py "tests/qi log.txt" --ask RX --fsk TX``。

解析规则与 log 框内联注释一致（``qi_protocol.annotate_line``），
并额外支持“忽略首条报文”（抓包开始处可能是半包或非 Qi 数据）。
"""

from __future__ import annotations

import argparse
import io
import os
import re
from dataclasses import dataclass
from typing import List, Optional

import tkinter as tk
from tkinter import filedialog, ttk

import qi_protocol
import theme

# log 框回放/实时显示时行首的 "[时:分:秒.毫秒] "
_DISPLAY_STAMP_RE = re.compile(r"^\s*\[\d{1,2}:\d{2}:\d{2}(?:\.\d{1,6})?\]\s?")
_ANNOTATION_START = "└"


def strip_display_stamp(line: str) -> str:
    """去掉 log 框显示时加的 "[..]" 时间戳；原始日志的时间戳保留。"""
    return _DISPLAY_STAMP_RE.sub("", line, count=1)


def is_annotation_line(line: str) -> bool:
    return line.lstrip().startswith(_ANNOTATION_START)


@dataclass
class LogParseResult:
    """一次日志解析的产物与统计。"""

    annotated: str = ""
    lines: int = 0
    packets: int = 0
    ignored: int = 0
    candidates: int = 0
    source: str = ""

    @property
    def summary(self) -> str:
        text = "共 %d 行，识别 %d 条报文" % (self.lines, self.packets)
        if self.ignored:
            text += "，忽略首条报文 %d 条" % self.ignored
        if self.candidates > self.packets + self.ignored:
            text += "，另有 %d 条无法解析" % (
                self.candidates - self.packets - self.ignored
            )
        return text


def parse_log_text(
    text: str,
    ask_tag: str = qi_protocol.DEFAULT_ASK_TAG,
    fsk_tag: str = qi_protocol.DEFAULT_FSK_TAG,
    default_dir: str = "auto",
    ignore_first: bool = False,
    only_packets: bool = True,
) -> LogParseResult:
    """逐行解析日志；``only_packets`` 为 False 时保留无关行。"""
    result = LogParseResult()
    pending: Optional[str] = None
    skip_pending = bool(ignore_first)
    fixed_dir = default_dir if default_dir in (qi_protocol.ASK, qi_protocol.FSK) else None
    out: List[str] = []

    for raw in text.splitlines():
        result.lines += 1
        if is_annotation_line(raw):
            continue
        line = strip_display_stamp(raw)
        analysis = qi_protocol.annotate_line(
            line, ask_tag, fsk_tag, pending_dir=pending or fixed_dir
        )
        pending = analysis.pending
        if analysis.data:
            result.candidates += 1

        if skip_pending and analysis.data:
            # 第一条可能是半包或干扰，按用户选择直接忽略
            skip_pending = False
            result.ignored += 1
            out.append(raw)
            out.append("  └ 已忽略首条报文（忽略首条报文选项）")
            if fixed_dir:
                pending = None
            continue

        if analysis.notes:
            result.packets += 1
            out.append(raw)
            for note in analysis.notes:
                out.append("  └ %s" % note)
        elif analysis.data:
            out.append(raw)
            out.append(
                "  └ 无法解析：数据不完整或方向未确定（%s）" % " ".join(
                    "%02X" % byte for byte in analysis.data[:16]
                )
            )
        elif not only_packets:
            out.append(raw)

    result.annotated = "\n".join(out) + ("\n" if out else "")
    return result


def parse_log_file(
    path: str,
    ask_tag: str = qi_protocol.DEFAULT_ASK_TAG,
    fsk_tag: str = qi_protocol.DEFAULT_FSK_TAG,
    default_dir: str = "auto",
    ignore_first: bool = False,
    only_packets: bool = True,
) -> LogParseResult:
    """读取日志文件（UTF-8 优先，失败回退 GBK）后解析。"""
    with open(path, "rb") as handle:
        data = handle.read()
    for encoding in ("utf-8", "gbk", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    result = parse_log_text(
        text,
        ask_tag=ask_tag,
        fsk_tag=fsk_tag,
        default_dir=default_dir,
        ignore_first=ignore_first,
        only_packets=only_packets,
    )
    result.source = path
    return result


class QiReportDialog:
    """日志解析结果窗口：选文件 / 解析当前 log 框 / 保存结果。"""

    def __init__(
        self,
        parent: tk.Misc,
        ask_tag: str = qi_protocol.DEFAULT_ASK_TAG,
        fsk_tag: str = qi_protocol.DEFAULT_FSK_TAG,
        default_dir: str = "auto",
        ignore_first: bool = False,
        get_current_text=None,
        initial_path: Optional[str] = None,
    ) -> None:
        self.parent = parent
        self.get_current_text = get_current_text
        self.source_path: Optional[str] = None
        self.result: Optional[LogParseResult] = None

        self.win = tk.Toplevel(parent)
        self.win.title("QI 协议解析日志")
        self.win.configure(bg=theme.BG)
        self.win.transient(parent)
        self.win.minsize(820, 560)
        self.win.geometry("960x680")
        self._center()
        self.win.protocol("WM_DELETE_WINDOW", self._close)
        self.win.bind("<Escape>", lambda _e: self._close())

        self.ask_var = tk.StringVar(value=ask_tag or qi_protocol.DEFAULT_ASK_TAG)
        self.fsk_var = tk.StringVar(value=fsk_tag or qi_protocol.DEFAULT_FSK_TAG)
        self.ignore_var = tk.BooleanVar(value=bool(ignore_first))
        self.only_var = tk.BooleanVar(value=True)
        self.source_var = tk.StringVar(value="尚未选择日志")
        self.stats_var = tk.StringVar(value="")

        self._default_dir = default_dir
        self._build_ui()
        if initial_path:
            self._parse_file(initial_path)
        self.win.grab_set()

    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        header = tk.Frame(self.win, bg=theme.BG)
        header.pack(fill=tk.X, padx=20, pady=(16, 8))
        ttk.Label(header, text="QI 解析日志", style="Title.TLabel").pack(side=tk.LEFT)
        ttk.Label(
            header,
            text="文件或当前 log 框中已有的报文都可以解析",
            style="Muted.TLabel",
        ).pack(side=tk.LEFT, padx=(12, 0), pady=(5, 0))

        top = theme.card(self.win)
        top.pack(fill=tk.X, padx=20)
        row = tk.Frame(top, bg=theme.CARD)
        row.pack(fill=tk.X, padx=12, pady=(10, 4))
        ttk.Label(row, text="日志：", style="Card.TLabel").pack(side=tk.LEFT)
        ttk.Label(
            row, textvariable=self.source_var, style="CardMuted.TLabel"
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(
            row, text="选择日志文件…", style="Soft.TButton",
            command=self._choose_file,
        ).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(
            row, text="解析当前 log 框", style="Soft.TButton",
            command=self._parse_current,
        ).pack(side=tk.RIGHT)

        tags = tk.Frame(top, bg=theme.CARD)
        tags.pack(fill=tk.X, padx=12, pady=(4, 8))
        ttk.Label(tags, text="ASK 标识符", style="Card.TLabel").pack(side=tk.LEFT)
        ttk.Entry(tags, textvariable=self.ask_var, width=8).pack(
            side=tk.LEFT, padx=(6, 18)
        )
        ttk.Label(tags, text="FSK 标识符", style="Card.TLabel").pack(side=tk.LEFT)
        ttk.Entry(tags, textvariable=self.fsk_var, width=8).pack(
            side=tk.LEFT, padx=(6, 18)
        )
        tk.Checkbutton(
            tags,
            text="忽略首条报文",
            variable=self.ignore_var,
            bg=theme.CARD,
            fg=theme.TEXT,
            activebackground=theme.CARD,
            activeforeground=theme.TEXT,
            selectcolor=theme.CARD_ALT,
            bd=0,
            highlightthickness=0,
            font=theme.ui_font(9),
        ).pack(side=tk.LEFT)
        tk.Checkbutton(
            tags,
            text="只显示报文",
            variable=self.only_var,
            bg=theme.CARD,
            fg=theme.TEXT,
            activebackground=theme.CARD,
            activeforeground=theme.TEXT,
            selectcolor=theme.CARD_ALT,
            bd=0,
            highlightthickness=0,
            font=theme.ui_font(9),
        ).pack(side=tk.LEFT, padx=(12, 0))

        body = tk.Frame(self.win, bg=theme.BG)
        body.pack(fill=tk.BOTH, expand=True, padx=20, pady=(10, 0))
        self.text = tk.Text(
            body,
            wrap="none",
            bd=0,
            highlightthickness=1,
            highlightbackground=theme.DIVIDER,
            bg=theme.CARD_ALT,
            fg=theme.TEXT,
            insertbackground=theme.TEXT,
            font=theme.mono_font(9),
            padx=8,
            pady=6,
        )
        y_scroll = ttk.Scrollbar(body, orient="vertical", command=self.text.yview)
        x_scroll = ttk.Scrollbar(
            body, orient="horizontal", command=self.text.xview
        )
        self.text.configure(
            yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set
        )
        self.text.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)

        footer = tk.Frame(self.win, bg=theme.BG)
        footer.pack(fill=tk.X, padx=20, pady=12)
        ttk.Label(
            footer, textvariable=self.stats_var, style="Muted.TLabel"
        ).pack(side=tk.LEFT)
        ttk.Button(footer, text="关闭", command=self._close).pack(side=tk.RIGHT)
        ttk.Button(
            footer, text="保存结果…", style="Soft.TButton", command=self._save
        ).pack(side=tk.RIGHT, padx=(0, 8))
        ttk.Button(
            footer, text="复制全部", command=self._copy
        ).pack(side=tk.RIGHT, padx=(0, 8))

    # ------------------------------------------------------------------
    def _center(self) -> None:
        self.win.update_idletasks()
        width = self.win.winfo_width()
        height = self.win.winfo_height()
        parent = self.parent.winfo_toplevel()
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - width) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - height) // 2)
        self.win.geometry("+%d+%d" % (x, y))

    def _choose_file(self) -> None:
        initial = os.path.dirname(self.source_path) if self.source_path else ""
        path = filedialog.askopenfilename(
            parent=self.win,
            title="选择要解析的日志",
            initialdir=initial or None,
            filetypes=[
                ("日志文件", "*.txt *.log *.csv"),
                ("所有文件", "*.*"),
            ],
        )
        if path:
            self._parse_file(path)

    def _parse_file(self, path: str) -> None:
        try:
            result = parse_log_file(
                path,
                ask_tag=self.ask_var.get().strip(),
                fsk_tag=self.fsk_var.get().strip(),
                default_dir=self._default_dir,
                ignore_first=bool(self.ignore_var.get()),
                only_packets=bool(self.only_var.get()),
            )
        except OSError as exc:
            self.stats_var.set("读取失败：%s" % exc)
            return
        self.source_path = path
        self.source_var.set("%s（%s）" % (os.path.basename(path), path))
        self._show(result)

    def _parse_current(self) -> None:
        if self.get_current_text is None:
            self.stats_var.set("当前没有可读取的 log 框。")
            return
        text = self.get_current_text() or ""
        if not text.strip():
            self.stats_var.set("log 框是空的。")
            return
        result = parse_log_text(
            text,
            ask_tag=self.ask_var.get().strip(),
            fsk_tag=self.fsk_var.get().strip(),
            default_dir=self._default_dir,
            ignore_first=bool(self.ignore_var.get()),
            only_packets=bool(self.only_var.get()),
        )
        self.source_path = None
        self.source_var.set("当前 log 框")
        self._show(result)

    def _show(self, result: LogParseResult) -> None:
        self.result = result
        self.text.delete("1.0", tk.END)
        self.text.insert("1.0", result.annotated)
        self.stats_var.set(result.summary)

    # ------------------------------------------------------------------
    def _save(self) -> None:
        if self.result is None or not self.result.annotated:
            self.stats_var.set("还没有解析结果。")
            return
        if self.source_path:
            base = os.path.splitext(os.path.basename(self.source_path))[0]
            initial = os.path.join(
                os.path.dirname(self.source_path), base + " QI解析.txt"
            )
        else:
            initial = "QI解析.txt"
        path = filedialog.asksaveasfilename(
            parent=self.win,
            title="保存解析结果",
            initialfile=os.path.basename(initial),
            initialdir=os.path.dirname(initial) or None,
            defaultextension=".txt",
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(self.result.annotated)
        except OSError as exc:
            self.stats_var.set("保存失败：%s" % exc)
            return
        self.stats_var.set("已保存：%s（%s）" % (path, self.result.summary))

    def _copy(self) -> None:
        content = self.text.get("1.0", "end-1c")
        if not content:
            return
        self.win.clipboard_clear()
        self.win.clipboard_append(content)
        self.stats_var.set("已复制到剪贴板。")

    def _close(self) -> None:
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        self.win.destroy()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="把串口日志中的 QI 报文翻译成中文"
    )
    parser.add_argument("path", help="日志文件路径")
    parser.add_argument("--ask", default=qi_protocol.DEFAULT_ASK_TAG,
                        help="ASK（接收端）标识符，默认 ASK")
    parser.add_argument("--fsk", default=qi_protocol.DEFAULT_FSK_TAG,
                        help="FSK（发射端）标识符，默认 FSK")
    parser.add_argument("--direction", choices=("auto", "ask", "fsk"),
                        default="auto", help="没有标识符时的方向")
    parser.add_argument("--ignore-first", action="store_true",
                        help="忽略第一条报文")
    parser.add_argument("--all-lines", action="store_true",
                        help="保留无关的硬件日志行")
    parser.add_argument("--out", help="输出文件，默认写到终端")
    args = parser.parse_args(argv)

    result = parse_log_file(
        args.path,
        ask_tag=args.ask,
        fsk_tag=args.fsk,
        default_dir=args.direction,
        ignore_first=args.ignore_first,
        only_packets=not args.all_lines,
    )
    if args.out:
        with io.open(args.out, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(result.annotated)
        print(result.summary)
        print("已写入：%s" % args.out)
    else:
        print(result.annotated, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
