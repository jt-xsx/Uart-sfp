# -*- coding: utf-8 -*-
"""QI 无线充电协议解析（Qi Specification 2.3.1，Communications Protocol）。

这里只做纯文本/字节层面的解析，不依赖串口和 Tk：

* 一行日志形如 ``ASK 03 0A`` 或 ``FSK: 31 00 00 20``，标识符由用户配置；
* 根据 header 计算报文长度，校验 checksum；
* 按方向（ASK=接收端→发射端，FSK=发射端→接收端）查不同的头表，
  输出一句中文含义，供 log 框追加显示。

报文格式（规范第 8 章）：header(1) + message(N) + checksum(1)，
checksum = header 与 message 全部字节异或后取反。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

ASK = "ask"
FSK = "fsk"
DIRECTION_LABELS = {ASK: "ASK", FSK: "FSK"}

# 无标识符时可选的方向设置
DEFAULT_DIRECTIONS = ("auto", ASK, FSK)
DEFAULT_ASK_TAG = "ASK"
DEFAULT_FSK_TAG = "FSK"

# 负载功率档位（规范 Table 6）
_POWER_LEVELS = ("5 W", "8 W", "12 W", "15 W")


# ----------------------------------------------------------------------
# 报文长度 / 校验和
# ----------------------------------------------------------------------
def message_size(header: int) -> int:
    """由 header 推出 message 字节数（规范 8.1）。"""
    header &= 0xFF
    if header < 0x20:
        return 1
    if header < 0x80:
        return 2 + (header - 0x20) // 16
    if header < 0xE0:
        return 8 + (header - 0x80) // 8
    return 20 + (header - 0xE0) // 4


def compute_checksum(payload: bytes) -> int:
    """header+message 逐字节异或后取反。"""
    value = 0
    for byte in payload:
        value ^= byte
    return value ^ 0xFF


def crc16_aug_ccitt(data: bytes) -> int:
    """CRC-16/AUG-CCITT（WPID 使用）：poly 0x1021、初值 0x1D0F、不补零位。

    规范示例：0xAB 0xCD 0xEF 的 CRC 为 0x30A8；
    检验值：b"123456789" 的 CRC 为 0xE5CC。
    """
    crc = 0x1D0F
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


# ----------------------------------------------------------------------
# 头部名称表
# ----------------------------------------------------------------------
# header: (缩写, 中文名)
_ASK_HEADERS = {
    0x01: ("SIG", "信号强度"),
    0x02: ("EPT", "结束功率传输"),
    0x03: ("CE", "控制误差"),
    0x04: ("RP8", "接收功率（8 位）"),
    0x05: ("CHS", "充电状态"),
    0x06: ("PCH", "功率控制保持时间"),
    0x07: ("GRQ", "通用请求"),
    0x09: ("NEGO", "重新协商"),
    0x15: ("DSR", "数据流响应"),
    0x20: ("SRQ", "特定请求"),
    0x22: ("FOD", "异物检测状态"),
    0x25: ("ADC", "辅助数据控制"),
    0x31: ("RP", "接收功率（16 位）"),
    0x51: ("CFG", "配置"),
    0x54: ("WPID", "无线充电产品标识（高位）"),
    0x55: ("WPID", "无线充电产品标识（低位）"),
    0x71: ("ID", "标识"),
    0x81: ("XID", "扩展标识"),
}

_FSK_HEADERS = {
    0x00: ("NULL", "空报文"),
    0x25: ("ADC", "辅助数据控制"),
    0x30: ("ID", "发射端标识"),
    0x31: ("CAP", "发射端能力"),
    0x32: ("XCAP", "扩展能力"),
}

# 辅助数据 / 专有数据：header: (缩写, 第几包, 是否奇数包)
_ASK_STREAMS = {
    0x16: ("ADT", 1, False), 0x17: ("ADT", 1, True),
    0x18: ("PROP", 1, False), 0x19: ("PROP", 1, True),
    0x26: ("ADT", 2, False), 0x27: ("ADT", 2, True),
    0x28: ("PROP", 2, False), 0x29: ("PROP", 2, True),
    0x36: ("ADT", 3, False), 0x37: ("ADT", 3, True),
    0x38: ("PROP", 3, False),
    0x46: ("ADT", 4, False), 0x47: ("ADT", 4, True),
    0x48: ("PROP", 4, False),
    0x56: ("ADT", 5, False), 0x57: ("ADT", 5, True),
    0x58: ("PROP", 5, False),
    0x66: ("ADT", 6, False), 0x67: ("ADT", 6, True),
    0x68: ("PROP", 6, False),
    0x76: ("ADT", 7, False), 0x77: ("ADT", 7, True),
    0x78: ("PROP", 7, False),
    0x84: ("PROP", 8, False),
    0xA4: ("PROP", 12, False),
    0xC4: ("PROP", 16, False),
    0xE2: ("PROP", 20, False),
}

_FSK_STREAMS = {
    0x16: ("ADT", 1, False), 0x17: ("ADT", 1, True),
    0x1E: ("PROP", 1, False), 0x1F: ("PROP", 1, True),
    0x26: ("ADT", 2, False), 0x27: ("ADT", 2, True),
    0x2E: ("PROP", 2, False), 0x2F: ("PROP", 2, True),
    0x36: ("ADT", 3, False), 0x37: ("ADT", 3, True),
    0x3F: ("PROP", 3, False),
    0x46: ("ADT", 4, False), 0x47: ("ADT", 4, True),
    0x4F: ("PROP", 4, False),
    0x56: ("ADT", 5, False), 0x57: ("ADT", 5, True),
    0x5F: ("PROP", 5, False),
    0x66: ("ADT", 6, False), 0x67: ("ADT", 6, True),
    0x6F: ("PROP", 6, False),
    0x76: ("ADT", 7, False), 0x77: ("ADT", 7, True),
    0x7F: ("PROP", 7, False),
    0x8F: ("PROP", 9, False),
    0x98: ("ADT", 11, False), 0x99: ("ADT", 11, True),
    0xB8: ("ADT", 15, False), 0xB9: ("ADT", 15, True),
    0xE0: ("ADT", 19, False), 0xE1: ("ADT", 19, True),
    0xEC: ("ADT", 23, False), 0xED: ("ADT", 23, True),
    0xFC: ("ADT", 27, False), 0xFD: ("ADT", 27, True),
}

# 结束功率传输的原因（规范 Table 20）
_EPT_REASONS = {
    0x00: "无特定原因",
    0x01: "充电完成",
    0x02: "内部故障",
    0x03: "过温",
    0x04: "过压",
    0x05: "过流",
    0x06: "电池故障",
    0x08: "接收端无响应",
    0x0A: "协商中止",
    0x0B: "重启",
    0x0C: "重新 Ping",
    0x0D: "检测到 NFC 标签",
    0x0E: "发射端进行 NFC 处理",
    0x0F: "重新校准",
    0x10: "功率模式切换",
}

# 特定请求（规范 Table 37）
_SRQ_NAMES = {
    0x00: "结束协商",
    0x01: "保证负载功率",
    0x02: "接收功率报告",
    0x03: "FSK 配置",
    0x04: "参考功率",
    0x05: "重新 Ping 延时",
    0x06: "重新校准支持",
    0x07: "功率控制保持时间",
}

_DSR_NAMES = {
    0x00: "NAK 拒绝",
    0x33: "POLL 请求数据",
    0x55: "ND 非预期",
    0xFF: "ACK 确认",
}

# 发射端对简单查询的 8 位响应（无报文头、无校验和）
_RESPONSE_PATTERNS = {
    0x00: "NAK 拒绝",
    0x33: "ATN 注意",
    0x55: "ND 未定义",
    0xFF: "ACK 确认",
}

_ADC_REQUESTS = {
    0x00: "结束辅助数据传输",
    0x02: "认证",
    0x05: "复位",
}


# ----------------------------------------------------------------------
# 小工具
# ----------------------------------------------------------------------
def _hex(data: bytes) -> str:
    return " ".join("%02X" % byte for byte in data)


def _signed(byte: int) -> int:
    return byte - 256 if byte > 127 else byte


def _power_level(code: int) -> str:
    if 0 <= code < len(_POWER_LEVELS):
        return _POWER_LEVELS[code]
    return "未知(%d)" % code


def _byte(message: bytes, index: int) -> int:
    return message[index] if index < len(message) else 0


def _pt_name(header: int) -> str:
    if header in _FSK_HEADERS:
        short, name = _FSK_HEADERS[header]
        return "%s %s（头 0x%02X）" % (short, name, header)
    if header in _FSK_STREAMS:
        short, seq, odd = _FSK_STREAMS[header]
        return "%s 第 %d 包（头 0x%02X）" % (short, seq, header)
    return "未知报文（头 0x%02X）" % header


# ----------------------------------------------------------------------
# 各报文字段的中文释义
# ----------------------------------------------------------------------
def _describe_ask(header: int, message: bytes) -> str:
    if header == 0x01:
        return "SIG 信号强度 %d（相对耦合强度 0~255）" % _byte(message, 0)

    if header == 0x02:
        code = _byte(message, 0)
        reason = _EPT_REASONS.get(code, "保留原因")
        return "EPT 结束功率传输：%s（原因码 0x%02X）" % (reason, code)

    if header == 0x03:
        ce = _signed(_byte(message, 0))
        if ce > 0:
            action = "请求提高功率"
        elif ce < 0:
            action = "请求降低功率"
        else:
            action = "维持当前功率"
        return "CE 控制误差 %+d（%s）" % (ce, action)

    if header == 0x04:
        raw = _byte(message, 0)
        return "RP8 接收功率原始值 %d（0x%02X，按参考功率换算）" % (raw, raw)

    if header == 0x05:
        value = _byte(message, 0)
        if value == 0xFF:
            return "CHS 充电状态：无电池或不可用"
        if value > 100:
            return "CHS 充电状态 %d%%（超出 0~100 范围）" % value
        return "CHS 充电状态 %d%%（%s）" % (
            value, "已充满" if value >= 100 else "充电中",
        )

    if header == 0x06:
        raw = _byte(message, 0)
        return "PCH 功率控制保持时间 %d ms（原始值 %d）" % ((raw + 1) * 5, raw)

    if header == 0x07:
        return "GRQ 通用请求：请发射端发送 %s" % _pt_name(_byte(message, 0))

    if header == 0x09:
        return "NEGO 请求重新协商（重新进入协商阶段）"

    if header == 0x15:
        code = _byte(message, 0)
        return "DSR 数据流响应：%s（0x%02X）" % (
            _DSR_NAMES.get(code, "保留响应"), code,
        )

    if header == 0x20:
        request = _byte(message, 0)
        parameter = _byte(message, 1)
        name = _SRQ_NAMES.get(request)
        if name is None and 0xF0 <= request <= 0xFF:
            name = "专有请求"
        if name is None:
            name = "保留请求"
        detail = ""
        if request == 0x00:
            detail = "，更改了 %d 个合同元素" % parameter
        elif request == 0x01:
            detail = "，请求 %s" % _power_level(parameter & 0x03)
        elif request == 0x02:
            detail = "，分辨率 %d 位" % (16 if parameter & 0x01 else 8)
        elif request == 0x04:
            detail = "，参考功率 %.1f W" % ((parameter & 0x3F) * 0.5)
        elif request == 0x06:
            detail = "，%s" % ("支持重新校准" if parameter & 0x01 else "不支持重新校准")
        elif request == 0x07:
            detail = "，保持时间 %d ms" % ((parameter + 1) * 5)
        elif request == 0x03:
            detail = "，参数 0x%02X" % parameter
        elif request == 0x05:
            detail = "，参数 0x%02X" % parameter
        return "SRQ 特定请求：%s%s（请求码 0x%02X）" % (name, detail, request)

    if header == 0x22:
        kind = _byte(message, 0) & 0x01
        value = _byte(message, 1)
        if kind == 0:
            return "FOD 异物检测：参考品质因数 Q = %d" % value
        return "FOD 异物检测：参考谐振频率 %.2f kHz" % (35.75 + value * 0.5)

    if header == 0x25:
        request = _byte(message, 0)
        if 0x10 <= request <= 0x1F:
            name = "专有辅助数据"
        else:
            name = _ADC_REQUESTS.get(request, "保留请求")
        return "ADC 辅助数据控制：%s（请求 0x%02X，参数 0x%02X）" % (
            name, request, _byte(message, 1),
        )

    if header == 0x31:
        mode = _byte(message, 0) & 0x07
        value = (_byte(message, 1) << 8) | _byte(message, 2)
        modes = {
            0: "正常", 1: "首个校准点", 2: "附加校准点", 4: "正常但抑制响应",
        }
        return "RP 接收功率原始值 %d（0x%04X，模式 %s）" % (
            value, value, modes.get(mode, "保留模式 %d" % mode),
        )

    if header == 0x51:
        reference = (_byte(message, 0) & 0x3F) * 0.5
        control = _byte(message, 2)
        ai = bool(control & 0x40)
        ob = bool(control & 0x10)
        count = control & 0x07
        window = _byte(message, 3)
        size_ms = (window >> 4) * 4
        offset_ms = (window & 0x0F) * 4
        flags = _byte(message, 4)
        negative = bool(flags & 0x80)
        polarity = bool(flags & 0x40)
        depth = (flags >> 4) & 0x03
        buffer_size = (flags >> 1) & 0x07
        duplicate = bool(flags & 0x01)
        return (
            "CFG 配置：参考功率 %.1f W，功率窗口 %d ms（偏移 %d ms），"
            "传输缓冲 %d B，计数 %d，AI %s，OB %s，FSK %s极性/深度 %d，重复 %s"
        ) % (
            reference, size_ms, offset_ms, 1 << (buffer_size + 4), count,
            "开" if ai else "关", "开" if ob else "关",
            "负" if negative else "正", depth, "是" if duplicate else "否",
        )

    if header in (0x54, 0x55):
        segment = (_byte(message, 0) << 16) | (_byte(message, 1) << 8) | _byte(message, 2)
        received = (_byte(message, 3) << 8) | _byte(message, 4)
        expected = crc16_aug_ccitt(message[:3])
        valid = "正确" if received == expected else "错误（应为 0x%04X）" % expected
        return "WPID 无线充电产品标识：段 0x%06X，CRC 0x%04X %s" % (
            segment, received, valid,
        )

    if header == 0x71:
        version = _byte(message, 0)
        manufacturer = (_byte(message, 1) << 8) | _byte(message, 2)
        ext = bool(_byte(message, 3) & 0x80)
        device = (
            ((_byte(message, 3) & 0x7F) << 24)
            | (_byte(message, 4) << 16)
            | (_byte(message, 5) << 8)
            | _byte(message, 6)
        )
        suffix = "，随后发送扩展标识 XID" if ext else ""
        return "ID 标识：版本 %d.%d，厂商代码 0x%04X，设备标识 0x%08X%s" % (
            version >> 4, version & 0x0F, manufacturer, device, suffix,
        )

    if header == 0x81:
        return "XID 扩展标识：%s" % _hex(message)

    if header in _ASK_STREAMS:
        short, seq, odd = _ASK_STREAMS[header]
        name = "辅助数据" if short == "ADT" else "专有数据"
        return "%s %s 第 %d 包（%s数包，%d 字节）：%s" % (
            short, name, seq, "奇" if odd else "偶", len(message), _hex(message),
        )

    if header in _ASK_HEADERS:
        short, name = _ASK_HEADERS[header]
        return "%s %s：%s" % (short, name, _hex(message))

    return "未知报文（头 0x%02X，%d 字节）：%s" % (header, len(message), _hex(message))


def _describe_fsk(header: int, message: bytes) -> str:
    if header == 0x00:
        return "NULL 空报文（发射端无数据要发送）"

    if header == 0x30:
        version = _byte(message, 0)
        manufacturer = (_byte(message, 1) << 8) | _byte(message, 2)
        return "ID 发射端标识：版本 %d.%d，厂商代码 0x%04X" % (
            version >> 4, version & 0x0F, manufacturer,
        )

    if header == 0x31:
        negotiable = _byte(message, 0) & 0x03
        potential = _byte(message, 1) & 0x03
        flags = _byte(message, 2)
        buffer_size = (flags >> 2) & 0x07
        extras = []
        if flags & 0x80:
            extras.append("支持 Dup")
        if flags & 0x40:
            extras.append("支持 AR")
        if flags & 0x20:
            extras.append("支持 OB")
        if flags & 0x02:
            extras.append("支持 WPID")
        if flags & 0x01:
            extras.append("支持 NRS")
        suffix = "，".join(extras) if extras else "无附加能力"
        return "CAP 发射端能力：可协商负载功率 %s，潜在负载功率 %s，传输缓冲 %d B，%s" % (
            _power_level(negotiable), _power_level(potential),
            1 << (buffer_size + 4), suffix,
        )

    if header == 0x32:
        return "XCAP 扩展能力：XCAP=0x%02X，%d 字节：%s" % (
            _byte(message, 0), len(message), _hex(message),
        )

    if header == 0x25:
        request = _byte(message, 0)
        if 0x10 <= request <= 0x1F:
            name = "专有辅助数据"
        else:
            name = _ADC_REQUESTS.get(request, "保留请求")
        return "ADC 辅助数据控制：%s（请求 0x%02X，参数 0x%02X）" % (
            name, request, _byte(message, 1),
        )

    if header in _FSK_STREAMS:
        short, seq, odd = _FSK_STREAMS[header]
        name = "辅助数据" if short == "ADT" else "专有数据"
        return "%s %s 第 %d 包（%s数包，%d 字节）：%s" % (
            short, name, seq, "奇" if odd else "偶", len(message), _hex(message),
        )

    if header in _FSK_HEADERS:
        short, name = _FSK_HEADERS[header]
        return "%s %s：%s" % (short, name, _hex(message))

    return "未知报文（头 0x%02X，%d 字节）：%s" % (header, len(message), _hex(message))


def describe(direction: str, header: int, message: bytes) -> str:
    """返回一句中文报文含义（不含方向前缀与校验结果）。"""
    if direction == FSK:
        return _describe_fsk(header, message)
    return _describe_ask(header, message)


# ----------------------------------------------------------------------
# 字节流 -> 注释行
# ----------------------------------------------------------------------
def annotate(data: bytes, direction: str) -> List[str]:
    """把一段字节按报文切分，返回中文注释行列表。

    兼容两种日志：
    * 完整报文：header + message + checksum，末尾显示校验和结果；
    * 省略校验和的抓包：header + message，按报文长度识别，不报错。
    """
    label = DIRECTION_LABELS.get(direction, "QI")
    lines: List[str] = []
    index = 0
    total = len(data)
    while index < total:
        available = total - index
        header = data[index]
        # 单字节响应模式只由发射端（FSK）发出，不属于数据报文
        if (
            direction == FSK
            and available == 1
            and header in _RESPONSE_PATTERNS
        ):
            lines.append(
                "%s 响应模式 %s（0x%02X，无报文头）"
                % (label, _RESPONSE_PATTERNS[header], header)
            )
            index += 1
            continue
        size = 0 if (direction == FSK and header == 0x00) else message_size(header)
        body_length = size + 1
        if available < body_length:
            lines.append(
                "%s 0x%02X 数据不完整：需要 %d 字节，本行只有 %d 字节"
                % (label, header, body_length, available)
            )
            break
        message = data[index + 1:index + 1 + size]
        body = describe(direction, header, message)
        expected = compute_checksum(data[index:index + body_length])
        with_checksum = False
        if available == body_length + 1:
            # 长度刚好多一个字节：这一字节只能是校验和
            received = data[index + body_length]
            if received == expected:
                with_checksum = True
            else:
                lines.append(
                    "%s %s · 校验和错误：收到 0x%02X，应为 0x%02X"
                    % (label, body, received, expected)
                )
                index += body_length + 1
                continue
        elif available > body_length + 1:
            # 后面还有别的报文：校验和对得上才认为带校验和，
            # 否则按“省略校验和”的抓包日志继续解析下一条。
            with_checksum = data[index + body_length] == expected
        if with_checksum:
            lines.append(
                "%s %s · 校验和 0x%02X 正确" % (label, body, expected)
            )
            index += body_length + 1
        else:
            lines.append("%s %s" % (label, body))
            index += body_length
    return lines


# ----------------------------------------------------------------------
# 日志行 -> 方向 + 字节
# ----------------------------------------------------------------------
_TIMESTAMP_RE = re.compile(
    r"^\s*(?:\[\d{1,2}:\d{2}:\d{2}(?:[.,]\d{1,3})?\]"
    r"|\d{1,2}:\d{2}:\d{2}(?:[.,]\d{1,3})?)\s*"
)
_TOKEN_SPLIT_RE = re.compile(r"[\s,;:|=]+")
_HEX_BYTE_RE = re.compile(r"^[0-9A-Fa-f]{2}$")
_HEX_RUN_RE = re.compile(r"^[0-9A-Fa-f]{4,}$")


def strip_timestamp(line: str) -> str:
    return _TIMESTAMP_RE.sub("", line, count=1)


def parse_hex(text: str) -> bytes:
    """取行内第一段连续的十六进制字节，遇到非十六进制 token 即停止。

    支持 ``03 0A``、``03,0A``、``0x03 0x0A``、``03100A`` 等写法。
    """
    out = bytearray()
    for token in _TOKEN_SPLIT_RE.split(text):
        if not token:
            continue
        value = token
        if value[:2].lower() == "0x":
            value = value[2:]
        if _HEX_BYTE_RE.match(value):
            out.append(int(value, 16))
        elif _HEX_RUN_RE.match(value) and len(value) % 2 == 0:
            out.extend(bytes.fromhex(value))
        else:
            break
    return bytes(out)


def _find_direction(line: str, ask_tag: str, fsk_tag: str) -> Tuple[Optional[str], int]:
    for direction, tag in ((ASK, ask_tag), (FSK, fsk_tag)):
        tag = (tag or "").strip()
        if not tag:
            continue
        pattern = r"(?<![0-9A-Za-z_])" + re.escape(tag) + r"(?![0-9A-Za-z_])"
        match = re.search(pattern, line, re.IGNORECASE)
        if match:
            return direction, match.end()
    return None, -1


@dataclass
class LineAnalysis:
    direction: Optional[str] = None
    data: bytes = b""
    notes: List[str] = field(default_factory=list)
    pending: Optional[str] = None


def analyze_line(
    line: str,
    ask_tag: str = DEFAULT_ASK_TAG,
    fsk_tag: str = DEFAULT_FSK_TAG,
    pending_dir: Optional[str] = None,
) -> LineAnalysis:
    """识别一行日志的方向并提取字节。

    * 行内出现配置的标识符 → 用该方向解析其后的十六进制字节；
    * 只有标识符、没有数据 → 记下方向，供后续只有十六进制的行使用；
    * 没有标识符且已记下方向 → 用记下的方向解析整行十六进制。
    """
    direction, position = _find_direction(line, ask_tag, fsk_tag)
    if direction is not None:
        raw = parse_hex(line[position:])
        pending = direction if not raw else None
        return LineAnalysis(direction=direction, data=raw, pending=pending)

    if pending_dir:
        raw = parse_hex(strip_timestamp(line))
        if raw:
            return LineAnalysis(direction=pending_dir, data=raw)
    return LineAnalysis()


def annotate_line(
    line: str,
    ask_tag: str = DEFAULT_ASK_TAG,
    fsk_tag: str = DEFAULT_FSK_TAG,
    pending_dir: Optional[str] = None,
) -> LineAnalysis:
    """analyze_line + 生成注释行的便捷入口。"""
    result = analyze_line(line, ask_tag, fsk_tag, pending_dir)
    if result.data and result.direction:
        result.notes = annotate(result.data, result.direction)
    return result
