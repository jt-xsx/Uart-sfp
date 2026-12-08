# -*- coding: utf-8 -*-
"""把“采样电压”关键字换算成温度，供绘图使用。

配置项（存在 config.json 里）：

    ntc_enabled   是否开启
    ntc_keyword   采样电压所在的关键字，例如 ntc_mv
    ntc_label     曲线名称（默认 "NTC 温度"）
    ntc_axis      left / right
    ntc_r_up_k    上拉电阻 kΩ
    ntc_v_ref     上拉电压 V
    ntc_r25_k     NTC 25℃ 阻值 kΩ
    ntc_b_k       NTC B 值

开启了换算后，这个关键字对应的数值会被当成 mV，换算成 ℃ 以后再画曲线；
电压不在 (0, Vref) 范围内时无法换算，直接跳过该点。
"""

from __future__ import annotations

from dataclasses import replace
from typing import Dict, List, Optional, Sequence, Tuple

import ntc_calc

Settings = Tuple[str, float, float, float, float]


def settings_from_config(cfg: Dict[str, object]) -> Optional[Settings]:
    """从配置里取 (关键字, Rup, Vref, R25, B)；未开启或参数无效返回 None。"""
    if not bool(cfg.get("ntc_enabled", False)):
        return None
    keyword = str(cfg.get("ntc_keyword") or "").strip()
    if not keyword:
        return None
    values = []
    for key in ("ntc_r_up_k", "ntc_v_ref", "ntc_r25_k", "ntc_b_k"):
        try:
            values.append(float(cfg[key]))  # type: ignore[arg-type]
        except (KeyError, TypeError, ValueError):
            return None
    r_up, v_ref, r25, b_value = values
    if min(values) <= 0:
        return None
    return keyword, r_up, v_ref, r25, b_value


def matches(settings: Optional[Settings], keyword: str) -> bool:
    if settings is None:
        return False
    return str(keyword).lower() == settings[0].lower()


def convert_values(
    values: Sequence[object], settings: Settings
) -> Tuple[List[float], int]:
    """把一串采样电压(mV)换成温度(℃)，返回 (温度列表, 跳过的点数)。"""
    _, r_up, v_ref, r25, b_value = settings
    converted: List[float] = []
    skipped = 0
    for value in values:
        try:
            converted.append(
                ntc_calc.temp_from_voltage_mv(
                    float(value), r_up, v_ref, r25, b_value
                )
            )
        except (TypeError, ValueError, ZeroDivisionError, OverflowError):
            skipped += 1
    return converted, skipped


def convert_frames(
    frames: Sequence[object], settings: Optional[Settings]
) -> Tuple[List[object], int]:
    """把匹配关键字的数据帧换成温度，其余帧原样返回。"""
    if settings is None or not frames:
        return list(frames), 0
    converted: List[object] = []
    skipped = 0
    for frame in frames:
        if not matches(settings, getattr(frame, "keyword", "")):
            converted.append(frame)
            continue
        temperatures, missed = convert_values(
            getattr(frame, "values", ()), settings
        )
        skipped += missed
        if not temperatures:
            continue
        converted.append(replace(frame, values=tuple(temperatures)))
    return converted, skipped


def curve_label(settings: Optional[Settings], keyword: str, label: str) -> str:
    """曲线图例文字：换算的关键字显示成 "曲线名(℃)"。"""
    if not matches(settings, keyword):
        return keyword
    name = str(label or "").strip() or keyword
    return "%s(℃)" % name
