# -*- coding: utf-8 -*-
"""NTC 热敏电阻与采样电压换算。

采用最常见、也最直观的低端接法：

    Vref ── Rup ──┬── ADC
                   │
                  NTC
                   │
                  GND

NTC 阻值随温度升高而下降，所以温度越高，采样点电压越低。

公式：
    R(T) = R25 * exp(B * (1/T - 1/T25))
    V    = Vref * R / (Rup + R)
    R    = Rup * V / (Vref - V)
    T    = 1 / (1/T25 + ln(R/R25) / B) - 273.15
"""

from __future__ import annotations

import math

T25_KELVIN = 298.15
KELVIN_OFFSET = 273.15


def ntc_resistance_k(temp_c: float, r25_k: float, b_k: float) -> float:
    """温度（℃）→ NTC 阻值（kΩ）。"""
    _check_positive(r25_k=r25_k, b_k=b_k)
    kelvin = float(temp_c) + KELVIN_OFFSET
    if kelvin <= 0:
        raise ValueError("温度必须高于 -273.15℃")
    return float(r25_k) * math.exp(
        float(b_k) * (1.0 / kelvin - 1.0 / T25_KELVIN)
    )


def temp_from_resistance_c(r_k: float, r25_k: float, b_k: float) -> float:
    """NTC 阻值（kΩ）→ 温度（℃）。"""
    _check_positive(r_k=r_k, r25_k=r25_k, b_k=b_k)
    kelvin = 1.0 / (
        1.0 / T25_KELVIN + math.log(float(r_k) / float(r25_k)) / float(b_k)
    )
    return kelvin - KELVIN_OFFSET


def voltage_mv_from_resistance(
    r_k: float, r_up_k: float, v_ref: float
) -> float:
    """NTC 阻值（kΩ）→ 采样电压（mV）。"""
    _check_positive(r_k=r_k, r_up_k=r_up_k, v_ref=v_ref)
    return float(v_ref) * float(r_k) / (float(r_up_k) + float(r_k)) * 1000.0


def resistance_from_voltage_mv(
    voltage_mv: float, r_up_k: float, v_ref: float
) -> float:
    """采样电压（mV）→ NTC 阻值（kΩ）。"""
    _check_positive(r_up_k=r_up_k, v_ref=v_ref)
    voltage_v = float(voltage_mv) / 1000.0
    if voltage_v <= 0:
        raise ValueError("采样电压必须大于 0 mV")
    if voltage_v >= float(v_ref):
        raise ValueError("采样电压必须小于上拉电压")
    return float(r_up_k) * voltage_v / (float(v_ref) - voltage_v)


def voltage_mv_from_temp(
    temp_c: float,
    r_up_k: float,
    v_ref: float,
    r25_k: float,
    b_k: float,
) -> float:
    """温度（℃）→ 采样电压（mV）。"""
    resistance = ntc_resistance_k(temp_c, r25_k, b_k)
    return voltage_mv_from_resistance(resistance, r_up_k, v_ref)


def temp_from_voltage_mv(
    voltage_mv: float,
    r_up_k: float,
    v_ref: float,
    r25_k: float,
    b_k: float,
) -> float:
    """采样电压（mV）→ 温度（℃）。"""
    resistance = resistance_from_voltage_mv(voltage_mv, r_up_k, v_ref)
    return temp_from_resistance_c(resistance, r25_k, b_k)


def _check_positive(**values: float) -> None:
    for name, value in values.items():
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError("%s 不是有效数字" % name)
        if not math.isfinite(number) or number <= 0:
            raise ValueError("%s 必须大于 0" % name)
