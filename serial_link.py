# -*- coding: utf-8 -*-
"""串口连接、后台读取、自动波特率识别和演示数据源。"""

from __future__ import annotations

import math
import random
import re
import threading
import time
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import serial
from serial.tools import list_ports


DEMO_PORT = "DEMO"
DEMO_BAUD = 115200

# 自动识别时依次尝试的波特率。常见速率放在前面，找到关键字后立即停止。
AUTO_BAUD_RATES: Tuple[int, ...] = (
    115200, 9600, 57600, 38400, 19200, 230400,
    460800, 921600, 256000, 250000, 128000, 153600,
    187500, 500000, 1000000, 4800, 2400, 1200,
    14400, 28800, 76800, 600, 300,
)

PARITY_MAP: Dict[str, str] = {
    "无": serial.PARITY_NONE,
    "偶": serial.PARITY_EVEN,
    "奇": serial.PARITY_ODD,
    "标记": serial.PARITY_MARK,
    "空格": serial.PARITY_SPACE,
}

STOPBIT_MAP: Dict[str, float] = {
    "1": serial.STOPBITS_ONE,
    "1.5": serial.STOPBITS_ONE_POINT_FIVE,
    "2": serial.STOPBITS_TWO,
}


class AutoBaudError(Exception):
    """自动识别失败。"""


def natural_port_key(device: str) -> List[object]:
    """让 COM2 排在 COM10 前面。"""
    return [int(part) if part.isdigit() else part.lower()
            for part in re.split(r"(\d+)", device or "")]


def available_ports() -> List[Tuple[str, str]]:
    """返回 [(端口名, 描述), ...]，并额外提供一个无需硬件的 DEMO 端口。"""
    result: List[Tuple[str, str]] = [(DEMO_PORT, "模拟数据（无需串口硬件）")]
    entries = []
    try:
        for item in list_ports.comports():
            entries.append((item.device, item.description or ""))
    except Exception:
        entries = []
    entries.sort(key=lambda pair: natural_port_key(pair[0]))
    result.extend(entries)
    return result


def port_description(device: str) -> str:
    if device == DEMO_PORT:
        return "模拟数据（无需串口硬件）"
    try:
        for item in list_ports.comports():
            if item.device == device:
                return item.description or device
    except Exception:
        pass
    return ""


def score_sample(data: bytes, keywords: Sequence[bytes]) -> Tuple[float, int]:
    """给一段串口采样打分，用于自动波特率。

    正确波特率下，文本协议通常有很高的可打印字符比例、换行符以及关键字；
    错误的波特率往往产生 0x00/0xFF 或大量不可打印字节。
    """
    total = len(data)
    if total == 0:
        return 0.0, 0

    printable = 0
    for byte in data:
        if 32 <= byte <= 126 or byte in (9, 10, 13):
            printable += 1
    ratio = printable / total
    newline_count = data.count(b"\n")

    lower = data.lower()
    hits = 0
    for keyword in keywords:
        if not keyword:
            continue
        needle = keyword.lower()
        # 限制计数，避免极端情况下耗时
        hits += min(lower.count(needle), 20)

    score = ratio * 100.0
    score += min(total, 512) / 512.0 * 8.0
    score += min(newline_count, 8) * 1.5
    score += hits * 250.0

    if total < 4:
        score *= 0.2
    if ratio < 0.55:
        score *= 0.25
    return round(score, 2), hits


def printable_ratio(data: bytes) -> float:
    """可打印字符比例，用于降低自动波特率的误判。"""
    total = len(data)
    if total == 0:
        return 0.0
    printable = sum(
        1
        for byte in data
        if 32 <= byte <= 126 or byte in (9, 10, 13)
    )
    return printable / total


class SerialLink:
    """在后台线程中打开/读取串口，避免阻塞界面。

    回调都在后台线程执行，界面层应只把数据放进 queue，不要直接操作 Tk 控件。
    """

    def __init__(
        self,
        port: str,
        baud: str,
        bytesize: int,
        parity: str,
        stopbits: str,
        auto_baud: bool,
        keywords: Sequence[str],
        dwell: float,
        on_data: Callable[[bytes], None],
        on_event: Callable[[str, Dict[str, object]], None],
        rates: Optional[Sequence[int]] = None,
    ) -> None:
        self.port = port
        self.requested_baud = baud
        self.bytesize = int(bytesize)
        self.parity = parity
        self.stopbits = stopbits
        self.auto_baud = bool(auto_baud)
        self.dwell = max(0.18, float(dwell))
        self._keywords = [k.encode("utf-8") for k in keywords if k]
        self._on_data = on_data
        self._on_event = on_event
        self._rates: List[int] = []
        for rate in (rates or AUTO_BAUD_RATES):
            try:
                value = int(rate)
            except (TypeError, ValueError):
                continue
            if 50 <= value <= 4000000 and value not in self._rates:
                self._rates.append(value)

        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._ser: Optional[serial.Serial] = None
        self._lock = threading.Lock()
        self.detected_baud: Optional[int] = None

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run, name="serial-reader", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """请求停止。实际关闭和 closed 事件由后台线程完成。"""
        self._stop.set()
        with self._lock:
            ser = self._ser
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    def join(self, timeout: float = 1.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout=max(0.0, timeout))

    def _emit(self, kind: str, payload: Optional[Dict[str, object]] = None) -> None:
        try:
            self._on_event(kind, payload or {})
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 后台主流程
    # ------------------------------------------------------------------
    def _run(self) -> None:
        try:
            if self.port == DEMO_PORT:
                self._run_demo()
                return

            ser = serial.Serial()
            ser.port = self.port
            ser.timeout = 0.03
            ser.write_timeout = 0.5
            ser.bytesize = self.bytesize
            ser.parity = PARITY_MAP.get(self.parity, serial.PARITY_NONE)
            ser.stopbits = STOPBIT_MAP.get(self.stopbits, serial.STOPBITS_ONE)

            if self.auto_baud:
                # 只打开一次端口，之后直接修改 baudrate。
                # 这样不会在每档波特率都触发 DTR 复位（对 Arduino 很重要）。
                ser.baudrate = 115200
                ser.open()
                with self._lock:
                    self._ser = ser
                baud = self._scan_baud(ser)
                self.detected_baud = baud
                self._emit("detected", {"baud": baud})
            else:
                ser.baudrate = int(self.requested_baud)
                ser.open()
                with self._lock:
                    self._ser = ser
                self.detected_baud = int(self.requested_baud)

            if self._stop.is_set():
                return

            try:
                ser.reset_input_buffer()
            except Exception:
                pass

            self._emit(
                "opened",
                {
                    "port": self.port,
                    "baud": self.detected_baud,
                    "auto": self.auto_baud,
                    "demo": False,
                },
            )

            while not self._stop.is_set():
                try:
                    waiting = ser.in_waiting
                    data = ser.read(waiting if waiting > 0 else 1)
                except (serial.SerialException, OSError):
                    if self._stop.is_set():
                        break
                    raise
                if data:
                    self._on_data(data)

        except AutoBaudError as exc:
            if not self._stop.is_set():
                self._emit("error", {"message": str(exc)})
        except serial.SerialException as exc:
            if not self._stop.is_set():
                self._emit(
                    "error",
                    {
                        "message": (
                            "串口打开或读取失败：%s\n\n"
                            "常见原因：端口被其他软件占用、设备已拔出、"
                            "或没有安装 USB 转串口驱动。" % exc
                        )
                    },
                )
        except Exception as exc:  # 保证后台线程不会静默退出
            if not self._stop.is_set():
                self._emit("error", {"message": "串口线程异常：%s" % exc})
        finally:
            with self._lock:
                ser, self._ser = self._ser, None
            if ser is not None:
                try:
                    ser.close()
                except Exception:
                    pass
            self._emit("closed", {})

    # ------------------------------------------------------------------
    # 自动波特率
    # ------------------------------------------------------------------
    def _scan_baud(self, ser: serial.Serial) -> int:
        rates = list(self._rates) or list(AUTO_BAUD_RATES)
        # 用户上次固定使用的速率也值得先试一次
        try:
            requested = int(self.requested_baud)
            if requested > 0 and requested not in rates:
                rates.insert(0, requested)
        except (TypeError, ValueError):
            pass

        best_baud: Optional[int] = None
        best_score = -1.0
        total = len(rates)

        for index, rate in enumerate(rates, start=1):
            if self._stop.is_set():
                raise AutoBaudError("已取消自动识别。")
            self._emit("scan", {"index": index, "total": total, "baud": rate})
            try:
                ser.baudrate = rate
            except (ValueError, serial.SerialException):
                continue
            try:
                ser.reset_input_buffer()
            except Exception:
                pass

            sample = bytearray()
            deadline = time.monotonic() + self.dwell
            while time.monotonic() < deadline and not self._stop.is_set():
                try:
                    waiting = ser.in_waiting
                    chunk = ser.read(waiting if waiting > 0 else 1)
                except (serial.SerialException, OSError):
                    if self._stop.is_set():
                        break
                    raise
                if chunk:
                    sample.extend(chunk)
                    # 已经收到足够多数据就不用死等整段窗口
                    if len(sample) > 8192:
                        break

            score, hits = score_sample(bytes(sample), self._keywords)
            if score > best_score:
                best_score = score
                best_baud = rate
            # 关键字匹配是非常强的证据，但只有样本本身像文本时才直接采用，
            # 避免错误波特率下偶发的字节组合误判。
            if hits > 0 and printable_ratio(sample) >= 0.7:
                return rate

        if self._stop.is_set():
            raise AutoBaudError("已取消自动识别。")

        if best_baud is None or best_score < 55.0:
            raise AutoBaudError(
                "没有识别到有效数据。\n\n"
                "自动识别需要设备持续发送文本数据，请检查：\n"
                "1. 串口是否选对，设备是否正在发送；\n"
                "2. 数据位/校验位/停止位是否正确（通常 8N1）；\n"
                "3. 设备是否必须收到命令才开始输出。\n\n"
                "也可以直接选择一个固定波特率打开。"
            )

        # 对得分最高的速率再确认一次，降低误判概率
        try:
            ser.baudrate = best_baud
            ser.reset_input_buffer()
            sample = bytearray()
            deadline = time.monotonic() + max(0.3, self.dwell * 1.2)
            while time.monotonic() < deadline and not self._stop.is_set():
                chunk = ser.read(ser.in_waiting or 1)
                if chunk:
                    sample.extend(chunk)
            score2, hits2 = score_sample(bytes(sample), self._keywords)
            if len(sample) >= 4 and hits2 == 0 and score2 < 25.0:
                raise AutoBaudError(
                    "识别结果不稳定（候选 %d bps）。请确认设备持续发送数据，"
                    "或手动选择波特率。" % best_baud
                )
        except AutoBaudError:
            raise
        except Exception:
            pass

        return int(best_baud)

    # ------------------------------------------------------------------
    # 演示模式
    # ------------------------------------------------------------------
    def _run_demo(self) -> None:
        self.detected_baud = DEMO_BAUD
        self._emit(
            "opened",
            {
                "port": DEMO_PORT,
                "baud": DEMO_BAUD,
                "auto": False,
                "demo": True,
            },
        )
        rng = random.Random(2026)
        started = time.monotonic()
        # 一行带 TAB 和不可打印字符的提示，用来看特殊字符着色
        self._on_data(b"# DEMO\tready \x01\x02  (keyword: DATA:)\r\n")

        while not self._stop.is_set():
            t = time.monotonic() - started
            if int(t * 20) % 40 == 0:
                self._on_data(
                    ("exp: DEMO checkpoint t=%.1fs\r\n" % t).encode("ascii")
                )
            ch1 = 25.0 + 3.2 * math.sin(t / 2.2) + rng.uniform(-0.12, 0.12)
            # 每个关键字只取第一个数字，DEMO 用单值演示
            line = "DATA:%.2f\r\n" % ch1
            self._on_data(line.encode("ascii"))
            self._stop.wait(0.05)
