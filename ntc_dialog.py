# -*- coding: utf-8 -*-
"""NTC 温度 / 采样电压双向换算窗口。

除了随手换算，这里还可以把电路参数和“采样电压关键字”应用到主界面：
打开对应开关后，主界面会把这个关键字后面的数字当作采样电压(mV)，
换算成温度(℃)后再画曲线（导入日志时同样生效）。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Dict, Optional

import ntc_calc
import theme

DEFAULT_SETTINGS: Dict[str, object] = {
    "enabled": False,
    "keyword": "",
    "label": "NTC 温度",
    "axis": "left",
    "r_up_k": 10.0,
    "v_ref": 3.3,
    "r25_k": 10.0,
    "b_k": 3950.0,
}


class NtcDialog:
    """输入上拉电阻、上拉电压、R25 和 B 值后双向换算。"""

    def __init__(
        self,
        parent: tk.Misc,
        settings: Optional[Dict[str, object]] = None,
        on_apply=None,
    ) -> None:
        self.parent = parent
        self.on_apply = on_apply
        current = dict(DEFAULT_SETTINGS)
        current.update(settings or {})

        self.win = tk.Toplevel(parent)
        self.win.title("NTC 温度 / 采样电压换算")
        self.win.configure(bg=theme.BG)
        self.win.transient(parent)
        self.win.minsize(760, 620)
        self.win.geometry("840x700")
        self._center()
        self.win.protocol("WM_DELETE_WINDOW", self._close)
        self.win.bind("<Escape>", lambda _e: self._close())

        self.r_up_var = tk.StringVar(value=_fmt(current["r_up_k"]))
        self.v_ref_var = tk.StringVar(value=_fmt(current["v_ref"]))
        self.r25_var = tk.StringVar(value=_fmt(current["r25_k"]))
        self.b_var = tk.StringVar(value=_fmt(current["b_k"]))
        self.temp_var = tk.StringVar(value="25")
        self.voltage_var = tk.StringVar(value="1650")
        self.enabled_var = tk.BooleanVar(value=bool(current["enabled"]))
        self.keyword_var = tk.StringVar(value=str(current["keyword"]))
        self.label_var = tk.StringVar(value=str(current["label"]))
        self.axis_var = tk.StringVar(
            value="右轴" if str(current["axis"]) == "right" else "左轴"
        )
        self.v_result_var = tk.StringVar(value="")
        self.r_temp_result_var = tk.StringVar(value="")
        self.t_result_var = tk.StringVar(value="")
        self.r_voltage_result_var = tk.StringVar(value="")
        self.error_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="")

        self._build_ui()
        self.win.grab_set()

    # ------------------------------------------------------------------
    # 界面
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        header = tk.Frame(self.win, bg=theme.BG)
        header.pack(fill=tk.X, padx=22, pady=(18, 8))
        ttk.Label(
            header, text="NTC 换算", style="Title.TLabel"
        ).pack(side=tk.LEFT)
        ttk.Label(
            header,
            text="低端接法：Vref → 上拉电阻 → 采样点 → NTC → GND",
            style="Muted.TLabel",
        ).pack(side=tk.LEFT, padx=(12, 0), pady=(5, 0))

        params = theme.card(self.win)
        params.pack(fill=tk.X, padx=22)
        ttk.Label(
            params, text="电路参数", style="CardTitle.TLabel"
        ).grid(row=0, column=0, columnspan=4, sticky="w", padx=14, pady=(10, 6))
        fields = (
            ("上拉电阻 Rup", "kΩ", self.r_up_var),
            ("上拉电压 Vref", "V", self.v_ref_var),
            ("NTC 25℃ 阻值 R25", "kΩ", self.r25_var),
            ("NTC B 值", "K", self.b_var),
        )
        for index, (label, unit, variable) in enumerate(fields):
            row = index // 2 + 1
            column = (index % 2) * 2
            ttk.Label(
                params, text=label, style="Card.TLabel"
            ).grid(row=row, column=column, sticky="e", padx=(14, 6), pady=4)
            entry = ttk.Entry(params, textvariable=variable, width=12)
            entry.grid(row=row, column=column + 1, sticky="w", padx=(0, 6))
            ttk.Label(
                params, text=unit, style="CardMuted.TLabel"
            ).grid(row=row, column=column + 2, sticky="w", padx=(0, 12))
            entry.bind("<Return>", lambda _e: self._calculate_all())
        params.grid_columnconfigure(4, weight=1)

        self._build_curve_card()

        body = tk.Frame(self.win, bg=theme.BG)
        body.pack(fill=tk.BOTH, expand=True, padx=22, pady=(12, 0))
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)
        self._build_temp_card(body)
        self._build_voltage_card(body)

        footer = tk.Frame(self.win, bg=theme.BG)
        footer.pack(fill=tk.X, padx=22, pady=14)
        ttk.Label(
            footer, textvariable=self.error_var, style="Muted.TLabel",
            foreground=theme.ERROR,
        ).pack(side=tk.LEFT)
        ttk.Button(
            footer, text="关闭", command=self._close
        ).pack(side=tk.RIGHT)
        ttk.Label(
            footer, textvariable=self.status_var, style="Muted.TLabel",
            foreground=theme.ACCENT_DARK,
        ).pack(side=tk.RIGHT, padx=(0, 12))
        self._calculate_all()

    def _build_curve_card(self) -> None:
        card = theme.card(self.win)
        card.pack(fill=tk.X, padx=22, pady=(10, 0))
        ttk.Label(
            card, text="用采样电压画温度曲线", style="CardTitle.TLabel"
        ).pack(anchor="w", padx=14, pady=(10, 4))

        check = tk.Checkbutton(
            card,
            text="把下面关键字后面的数字当作采样电压(mV)，换算成温度(℃)后绘图",
            variable=self.enabled_var,
            bg=theme.CARD,
            fg=theme.TEXT,
            activebackground=theme.CARD,
            activeforeground=theme.TEXT,
            selectcolor=theme.CARD_ALT,
            anchor="w",
            bd=0,
            highlightthickness=0,
            font=theme.ui_font(9),
        )
        check.pack(anchor="w", padx=14)

        row = tk.Frame(card, bg=theme.CARD)
        row.pack(fill=tk.X, padx=14, pady=(6, 2))
        ttk.Label(row, text="关键字", style="Card.TLabel").pack(side=tk.LEFT)
        entry = ttk.Entry(row, textvariable=self.keyword_var, width=16)
        entry.pack(side=tk.LEFT, padx=(6, 14))
        entry.bind("<Return>", lambda _e: self._apply())
        ttk.Label(row, text="曲线名", style="Card.TLabel").pack(side=tk.LEFT)
        ttk.Entry(row, textvariable=self.label_var, width=16).pack(
            side=tk.LEFT, padx=(6, 14)
        )
        ttk.Label(row, text="纵轴", style="Card.TLabel").pack(side=tk.LEFT)
        ttk.Combobox(
            row,
            textvariable=self.axis_var,
            values=["左轴", "右轴"],
            width=6,
            state="readonly",
        ).pack(side=tk.LEFT, padx=(6, 0))

        ttk.Label(
            card,
            text="例：设备输出 ntc_mv=1650，关键字填 ntc_mv；"
                 "主界面按它解析后自动换算成温度，导入日志时同样生效。",
            style="Tiny.TLabel",
        ).pack(anchor="w", padx=14, pady=(4, 4))
        ttk.Button(
            card, text="应用到绘图", style="Soft.TButton", command=self._apply
        ).pack(anchor="w", padx=14, pady=(0, 10))

    def _build_temp_card(self, parent: tk.Misc) -> None:
        card = theme.card(parent)
        card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        ttk.Label(
            card, text="温度 → 采样电压", style="CardTitle.TLabel"
        ).pack(anchor="w", padx=14, pady=(10, 6))
        row = tk.Frame(card, bg=theme.CARD)
        row.pack(fill=tk.X, padx=14)
        ttk.Label(row, text="温度", style="Card.TLabel").pack(side=tk.LEFT)
        entry = ttk.Entry(row, textvariable=self.temp_var, width=10)
        entry.pack(side=tk.LEFT, padx=(6, 4))
        ttk.Label(row, text="℃", style="CardMuted.TLabel").pack(side=tk.LEFT)
        entry.bind("<Return>", lambda _e: self._calculate_all())
        ttk.Button(
            card, text="计算采样电压", style="Soft.TButton",
            command=self._calculate_all,
        ).pack(anchor="w", padx=14, pady=(10, 4))
        self._result_line(card, "采样电压", self.v_result_var)
        self._result_line(card, "NTC 阻值", self.r_temp_result_var)

    def _build_voltage_card(self, parent: tk.Misc) -> None:
        card = theme.card(parent)
        card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        ttk.Label(
            card, text="采样电压 → 温度", style="CardTitle.TLabel"
        ).pack(anchor="w", padx=14, pady=(10, 6))
        row = tk.Frame(card, bg=theme.CARD)
        row.pack(fill=tk.X, padx=14)
        ttk.Label(row, text="采样电压", style="Card.TLabel").pack(side=tk.LEFT)
        entry = ttk.Entry(row, textvariable=self.voltage_var, width=10)
        entry.pack(side=tk.LEFT, padx=(6, 4))
        ttk.Label(row, text="mV", style="CardMuted.TLabel").pack(side=tk.LEFT)
        entry.bind("<Return>", lambda _e: self._calculate_all())
        ttk.Button(
            card, text="计算温度", style="Soft.TButton",
            command=self._calculate_all,
        ).pack(anchor="w", padx=14, pady=(10, 4))
        self._result_line(card, "温度", self.t_result_var)
        self._result_line(card, "NTC 阻值", self.r_voltage_result_var)

    def _result_line(
        self, parent: tk.Misc, label: str, variable: tk.StringVar
    ) -> None:
        row = tk.Frame(parent, bg=theme.CARD)
        row.pack(fill=tk.X, padx=14, pady=2)
        ttk.Label(row, text=label, style="Card.TLabel", width=10).pack(
            side=tk.LEFT
        )
        tk.Label(
            row, textvariable=variable, bg=theme.CARD,
            fg=theme.ACCENT_DARK, font=theme.mono_font(11, True),
        ).pack(side=tk.LEFT, padx=(6, 0))

    # ------------------------------------------------------------------
    # 计算
    # ------------------------------------------------------------------
    def _params(self) -> Dict[str, float]:
        return {
            "r_up_k": self._number(self.r_up_var, "上拉电阻"),
            "v_ref": self._number(self.v_ref_var, "上拉电压"),
            "r25_k": self._number(self.r25_var, "R25"),
            "b_k": self._number(self.b_var, "B 值"),
        }

    def _calculate_all(self) -> None:
        self.error_var.set("")
        try:
            params = self._params()
            temp_c = self._number(self.temp_var, "温度")
            voltage_mv = self._number(self.voltage_var, "采样电压")

            r_temp = ntc_calc.ntc_resistance_k(
                temp_c, params["r25_k"], params["b_k"]
            )
            voltage = ntc_calc.voltage_mv_from_resistance(
                r_temp, params["r_up_k"], params["v_ref"]
            )
            r_voltage = ntc_calc.resistance_from_voltage_mv(
                voltage_mv, params["r_up_k"], params["v_ref"]
            )
            result_temp = ntc_calc.temp_from_resistance_c(
                r_voltage, params["r25_k"], params["b_k"]
            )
            self.v_result_var.set("%.2f mV" % voltage)
            self.r_temp_result_var.set("%.4f kΩ" % r_temp)
            self.t_result_var.set("%.3f ℃" % result_temp)
            self.r_voltage_result_var.set("%.4f kΩ" % r_voltage)
        except (ValueError, OverflowError, ZeroDivisionError) as exc:
            self.error_var.set(str(exc))
            for variable in (
                self.v_result_var,
                self.r_temp_result_var,
                self.t_result_var,
                self.r_voltage_result_var,
            ):
                variable.set("—")

    def _payload(self, strict: bool = True) -> Optional[Dict[str, object]]:
        """校验并组装要写回主界面的配置。

        strict=False 用于关窗时的自动保存：参数合法就保存，
        关键字没填就先把换算开关关掉，不报错、不阻断关窗。
        """
        self.status_var.set("")
        try:
            params = self._params()
        except ValueError as exc:
            self.error_var.set(str(exc))
            return None
        keyword = self.keyword_var.get().strip()
        enabled = bool(self.enabled_var.get())
        if enabled and not keyword:
            if strict:
                self.error_var.set("开启换算后需要填写关键字（例如 ntc_mv）")
                return None
            enabled = False
        payload: Dict[str, object] = dict(params)
        payload.update(
            {
                "enabled": enabled,
                "keyword": keyword,
                "label": self.label_var.get().strip() or "NTC 温度",
                "axis": "right" if self.axis_var.get() == "右轴" else "left",
            }
        )
        return payload

    def _push(self, payload: Dict[str, object]) -> bool:
        """把配置交给主界面，返回是否成功。"""
        if self.on_apply is None:
            self.status_var.set("（未连接主界面，仅用于换算）")
            return False
        try:
            self.on_apply(payload)
        except Exception as exc:  # noqa: BLE001 - 界面上直接显示原因
            self.error_var.set("应用失败：%s" % exc)
            return False
        return True

    def _apply(self) -> None:
        """把电路参数与关键字设置交给主界面。"""
        payload = self._payload(strict=True)
        if payload is None:
            return
        self.error_var.set("")
        if not self._push(payload):
            return
        self.status_var.set(
            "已应用：%s → 温度曲线" % payload["keyword"]
            if payload["enabled"]
            else "已应用：仅保存电路参数"
        )

    @staticmethod
    def _number(variable: tk.StringVar, name: str) -> float:
        text = variable.get().strip().replace("，", ".")
        try:
            value = float(text)
        except ValueError:
            raise ValueError("%s 不是有效数字" % name)
        return value

    # ------------------------------------------------------------------
    # 窗口
    # ------------------------------------------------------------------
    def _center(self) -> None:
        self.parent.update_idletasks()
        try:
            width, height = 840, 700
            x = self.parent.winfo_rootx() + max(
                0, (self.parent.winfo_width() - width) // 2
            )
            y = self.parent.winfo_rooty() + max(
                0, (self.parent.winfo_height() - height) // 2
            )
            self.win.geometry("+%d+%d" % (x, y))
        except tk.TclError:
            pass

    def _close(self) -> None:
        # 关窗时把当前参数自动保存下来：改完直接关闭也不会丢。
        payload = self._payload(strict=False)
        if payload is not None:
            self._push(payload)
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        self.win.destroy()


def _fmt(value: object) -> str:
    """把配置里的数字显示得干净些：10.0 → 10，3950.0 → 3950。"""
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return str(value)
    if number == int(number):
        return str(int(number))
    return ("%.4f" % number).rstrip("0").rstrip(".")
