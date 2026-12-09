# -*- coding: utf-8 -*-
"""Uart-sfp — 轻量串口调试助手。

功能：
  * 按关键字分组绘图，每个关键字可独立选择纵轴组和是否显示
  * 原始数据按可读文本显示，支持可选时间戳和 exp 信息框
  * 自动识别波特率，档位可手动配置，识别结果自动记忆
  * 原始 bytes 按月份/小时自动归档，日志路径可配置
  * DEMO 演示模式，没有串口硬件也能体验

运行：python app.py
"""

from __future__ import annotations

import codecs
import ctypes
import json
import os
import queue
import re
import sys
import time
import tkinter as tk
from datetime import datetime, timedelta

from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk
from typing import Dict, List, Optional, Tuple

import ntc_keyword
import qi_protocol
import realtime_view
import theme
from data_parser import (
    AXIS_LABELS,
    MAX_CHANNELS,
    DataParser,
    Frame,
    KeywordRule,
    normalize_rules,
    split_keywords,
)
from file_drop import FileDropTarget
from keyword_dialog import KeywordDialog
from log_archive import LogArchive, archive_month_dir, open_folder
from log_stamp import LineStamper
from log_time import detect_log_timestamps, parse_line_time
from ntc_dialog import NtcDialog
from plot_canvas import PlotCanvas, import_stride
from qi_dialog import QiDialog
from qi_report import QiReportDialog
from raw_view import RawView

try:
    from serial_link import DEMO_PORT, SerialLink, available_ports
    SERIAL_IMPORT_ERROR: Optional[Exception] = None
except ImportError as _serial_error:  # pyserial 未安装时给出友好提示
    DEMO_PORT = "DEMO"
    SerialLink = None  # type: ignore
    available_ports = lambda: [(DEMO_PORT, "模拟数据（无需串口硬件）")]  # noqa: E731
    SERIAL_IMPORT_ERROR = _serial_error


IS_FROZEN = getattr(sys, "frozen", False)
# 源码调试版和打包后的正式版完全分开：配置文件名、默认日志目录、窗口标题
# 都不一样，改代码时不会动到正在使用的旧版本配置和日志。
DEV_MODE = not IS_FROZEN
if IS_FROZEN:
    # PyInstaller onefile 的 __file__ 位于临时解包目录，配置/日志应放在 exe 旁边
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
RESOURCE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
APP_NAME = "Uart-sfp"
CONFIG_PATH = os.path.join(
    APP_DIR, "config.json" if IS_FROZEN else "config.dev.json"
)
ICON_PATH = os.path.join(RESOURCE_DIR, "app.ico")
AUTO_TEXT = "自动识别"
MANUAL_TEXT = "手动输入…"
APP_VERSION = "2.8.0"
WINDOW_TITLE = "%s v%s%s" % (
    APP_NAME, APP_VERSION, "  ·  源码调试" if DEV_MODE else ""
)
# log 框默认配色（菜单“log 框显示”里可改，改完存进配置）
LOG_FONT_DEFAULT = 10
LOG_FG_DEFAULT = "#1f2937"
LOG_BG_DEFAULT = "#ffffff"
# 导入日志时，没有行首时间戳的行按 20ms 间隔生成相对时间；
# 有时间戳的行优先使用日志里的时间。
IMPORT_FRAME_INTERVAL = 0.02
# 导入时先放大曲线点数上限，导入结束后再抽样缩回配置值，
# 避免大日志只剩最后一段曲线。
IMPORT_MAX_PLOT_POINTS = 200000
# 导入大日志时，每隔这么久处理一次窗口事件（重绘/响应关闭），
# 让人能看出进度、也不会被系统判定为“未响应”。
IMPORT_UI_INTERVAL = 0.12

# ---- 界面刷新预算（v2.1.8：修“数据一多就卡死”）------------------------
# 串口线程只把数据塞进队列；界面线程每次泵最多干这么多活，干不完就
# 留到下一轮，宁可少显示一点也不让窗口失去响应。
RX_QUEUE_MAX_CHUNKS = 600          # 未被界面取走的块数上限（约 2MB）
RX_MAX_CHUNKS_PER_TICK = 48        # 一次泵最多取多少块
RX_MAX_BYTES_PER_TICK = 12 * 1024  # 一次泵最多处理多少字节（约 20ms 排版）
RX_TICK_BUDGET = 0.020             # 一次泵处理数据的时间预算（秒）
# 自动滚屏单独限速：see() 会强制排版新行，比插入本身贵一个数量级。
RAW_FOLLOW_INTERVAL = 0.08
# 一次泵整体耗时超过这个值就记一条卡顿日志，方便复现问题。
STALL_WARN_SECONDS = 0.6

BAUD_CHOICES = [
    AUTO_TEXT, MANUAL_TEXT, "256000", "115200", "9600", "57600", "38400",
    "19200", "230400", "460800", "921600", "4800", "2400", "1200", "14400",
    "28800", "76800", "250000", "128000", "153600", "187500",
    "500000", "1000000", "600", "300",
]
PARITY_CHOICES = ["无", "偶", "奇", "标记", "空格"]
STOPBIT_CHOICES = ["1", "1.5", "2"]
ENCODINGS = {
    "UTF-8": "utf-8",
    "GBK": "gbk",
    "ASCII": "ascii",
    "Latin-1": "latin-1",
}

DEFAULTS: Dict[str, object] = {
    "port": "",
    "baud": "256000",
    "bytesize": "8",
    "parity": "无",
    "stopbits": "1",
    "keyword": "DATA:",
    "keyword_rules": [
        {
            "keyword": "DATA:",
            "start_channel": 1,
            "channels": 8,
            "axis": "left",
            "color": "",
            "visible": True,
        }
    ],
    "channels": 8,
    "encoding": "UTF-8",
    "autoscroll": True,
    "timestamps": True,
    "alert_keywords": ["exp:"],
    "log_dir": "logs",
    "max_display_mb": 2.0,
    "auto_dwell_sec": 0.35,
    "auto_baud_rates": [
        115200, 9600, 57600, 38400, 19200, 230400, 460800, 921600,
        256000, 250000, 128000, 153600, 187500, 500000, 1000000,
        4800, 2400, 1200, 14400, 28800, 76800, 600, 300,
    ],
    "plot_points": 1200,
    "max_log_mb": 64,
    # 打开串口就保存日志（不必先点“开始”绘图）
    "log_always": True,
    # 保存的日志每行加 [HH:MM:SS.mmm] 时间戳
    "log_timestamps": True,
    # NTC 关键字换算：把某个关键字后面的数值当作采样电压(mV)，
    # 用下面的电路参数换算成温度(℃)后再画曲线。
    "ntc_enabled": False,
    "ntc_keyword": "",
    "ntc_label": "NTC 温度",
    "ntc_axis": "left",
    "ntc_r_up_k": 10.0,
    "ntc_v_ref": 3.3,
    "ntc_r25_k": 10.0,
    "ntc_b_k": 3950.0,
    # 绘图区标题栏文字；默认为空，整条标题栏都不显示
    "plot_title": "",
    # log 框显示：字号 / 文字颜色 / 背景颜色
    "log_font_size": LOG_FONT_DEFAULT,
    "log_fg": LOG_FG_DEFAULT,
    "log_bg": LOG_BG_DEFAULT,
    # QI 无线充电协议解析：开启后 log 框在报文下一行追加中文含义
    "qi_enabled": False,
    "qi_ask_tag": "ASK",
    "qi_fsk_tag": "FSK",
    "qi_default_dir": "auto",
    # 抓包起始处可能是半包或非 Qi 数据：忽略第一条能识别的报文
    "qi_ignore_first": False,
}

if DEV_MODE:
    # 源码调试默认写到 logs-dev，避免和正式版日志混在一起
    DEFAULTS["log_dir"] = "logs-dev"

HELP_TEXT = """Uart-sfp 串口调试助手 v2.8.0

一、连接与绘图
1. 左上角选择串口（没有硬件时可选 DEMO 模拟数据）。
2. 点击串口旁的绿点打开串口；灰点=未连接，绿点=已连接，再点一次关闭。
3. 波特率在“☰ 菜单 → 波特率选择”中设置：可选择常用速率、自动识别或手输。
   “自动识别波特率档位…”可以自定义自动识别时尝试的速率。
4. 顶部“自动滚屏”控制 log框是否一直显示最新数据；关闭后 log 仍继续
   接收和写入日志，只是不自动追到底部。
5. 打开串口就开始保存日志（不需要先点“开始”），日志每行自动加
   [时:分:秒.毫秒] 时间戳。这两项默认开启，如需关闭请在 config.json 里把
   log_timestamps / log_always 改成 false（菜单里不再放这两个开关）。
   状态栏右下角显示日志文件路径（空间不够时用“…”省略），鼠标悬停可看
   完整路径；左键打开所在文件夹，右键复制路径。没有在记录日志时，
   这里显示总的日志目录。
6. 点击绘图框上方的“开始”只影响绘图：
   - 开始：清空旧图，并另起一个日志文件，开始新一次绘图。
   - 暂停：只暂停曲线刷新，log 接收、数据帧和日志继续保存；
     恢复后会把暂停期间的曲线一次性补画出来。
   - 结束：自动把当前曲线保存为 PNG；日志继续保存到关闭串口为止。
7. log框右上角的“导入”可以选择之前保存的 .txt 文件（也兼容旧版 .log），
   用当前关键字规则生成曲线。也可以直接把 .txt 文件拖到绘图框或 log框上；
   导入后如果修改关键字，程序会自动按新规则刷新一次曲线和 log框内容。
   日志行首有时间戳（如 [12:00:00.000]、2024-01-02 12:00:00）时，
   X 轴使用日志中的真实时间；没有时间戳时按帧顺序自动生成 20ms 时间轴。
   导入时和实时用同一套匹配规则（不再额外跳标签）；超长日志
   会按整段等间隔抽样，不会只剩后半段。
8. 菜单“实时数据显示…”打开一个独立小窗口，按关键字列出当前值和更新时间；
   它不抢焦点，主界面照常缩放、滚动、开菜单，关掉它也不影响采集。
   某个关键字超过 3 秒没有新数据时，那一行会变灰，方便看出是哪路断流。

二、曲线关键字（☰ 菜单 → 曲线关键字设置…）
设备按行发送，关键字后面的第一个数字会被提取成曲线：

    DATA:25.6\r\n
    TEMP:=>60.2\r\n

- 每个关键字在设置表里占一行；设备数据可以一行一个关键字，
  也可以同一行包含多个关键字，例如：
      DATA:25.6 TEMP:60.2 PRESS:101.3
  这三个关键字会分别绘图。
- 每个关键字只取它后面的第一个数字作为该曲线数据。
- 第一个数字之后，逗号/空格/其它字符后的数字与当前关键字无关，不绘图。
- 串口实时解析时，关键字与第一个数字之间只能出现空格、=、>、\\ 等符号；
  出现英文字母或中文（例如 DATA:temp=25、DATA:温度25）的行不匹配；
  下划线、冒号、等号、空格、数字等分隔符照常放行。
- 关键字要求“完整”：关键字前面紧跟英文字母时不算命中，例如关键字 Pla 不会
  匹配 NTPla_value=101.3 里的 Pla；前面是行首、空格、数字或标点都不影响。
- 每个关键字只有一条曲线，不再设置通道数和起始通道。
- 每行只保留“纵轴组”“颜色”“显示”三个选项：
  * 纵轴组：Y1/Y2/Y3/Y4，选择同一组的关键字共用一个刻度；
  * 颜色：该关键字在 log框中的文字颜色；
  * 显示：空心圆 ○ 隐藏、实心圆 ● 显示该关键字曲线。
- 设置窗口下方可以直接查看、刷新、复制当前 log框内容，方便对照
  日志修改关键字；“复制全部”复制完整内容，“复制选中”只复制选中的行。
- 支持负数、小数、科学计数法。

三、曲线操作
- 鼠标滚轮：以鼠标位置为中心缩放。
- 左键拖出矩形：放大框选区域。
- 中键拖动，或 Shift+左键拖动：平移。
- 双击，或右键菜单“恢复默认视图”：恢复默认范围。
- 绘图区顶部可以有一行标题文字，默认不显示（不占高度）。没有标题时，先在本
  菜单里选“修改标题…”加上；之后可以在标题文字上右键“修改标题…”/“清除标题”，
  也可以直接双击修改。标题不加边框和底色，和绘图区背景一致，看起来像图内说明。
  标题会保存下来，下次启动仍在。
- 右键菜单还可以：显示/隐藏鼠标靠近时的节点数值、复制图片、
  图片另存为、修改标题、修改坐标轴范围。
- 坐标轴尽量使用普通十进制；100000 以下不使用科学计数法。
- 网格线分主刻度与半刻度两档；X 轴按窗口宽度自动加细（如 4 秒窗口每
  0.5 秒一格），纵轴刻度随高度自动加到 6~11 格，方便估读。
- 导入带时间戳的日志时，X 轴显示日志中的“时:分:秒”；
  没有时间戳时，按帧顺序自动生成 20ms 时间轴。

四、NTC 温度 / 采样电压换算（☰ 菜单 → NTC 温度 / 采样电压换算…）
适用于 NTC 接在采样点与 GND 之间、上拉电阻接 Vref 与采样点之间的低端接法：
- 输入上拉电阻 Rup（kΩ）、上拉电压 Vref（V）、NTC 25℃ 阻值 R25（kΩ）、
  B 值（K），再输入温度或采样电压，即可双向换算。
- 温度升高时 NTC 阻值下降，因此采样电压也会下降。
- 温度→电压、电压→温度两张卡片会同时更新，回车或点“计算”即可。
- 最下面的“用采样电压画温度曲线”可以把某个关键字后面的数字当作采样
  电压(mV)，自动换算成温度(℃)后再绘图：勾选开关、填关键字（例如
  ntc_mv，设备发送 `ntc_mv=1650`）、填曲线名和左右纵轴，点“应用到绘图”。
  应用后这个关键字会自动加进曲线关键字列表，图例显示成“曲线名(℃)”，
  导入的历史日志也会按新参数重算；电压不在 0~Vref 之间的点会自动跳过，
  状态栏提示“NTC 电压越界跳过 N 点”。取消勾选后再应用即恢复原始数值。
- 参数改完直接关掉窗口也会保存（2.7.0 起）：下次打开还是这套 Rup/Vref/R25/B。

五、log框与提醒框（右侧上下两格）
上方 log框只显示可读文本：CR/LF 正常换行，TAB 保留，其他控制字符不显示，
关键字按设置的颜色显示。“显示行首时间戳”默认开启
（☰ 菜单 → log 框字体设置 里可关）。
下方提醒框会自动收集包含提醒关键字（默认 exp:，可增删）的行，整行
在 log框中显示为红色，并附带时间戳。日志文件始终保存原始 bytes。
导入在 log框右上角；.txt 也可以直接拖到绘图框或 log框；修改关键字后会自动刷新。
右上角“折叠绘图”可隐藏绘图框，只保留 log框和提醒框，窗口收窄变高；
再点“展开绘图”恢复绘图框和原来的窗口大小。
“☰ 菜单 → log 框显示”可以选 log框字号（8~18），也可以单独改文字颜色和
背景颜色；改完立刻生效并写进配置，下次启动还是这套配色，“恢复默认”还原。

六、编码与日志
- 编码在“☰ 菜单 → log 框字体设置 → 显示编码”中，一般保持 UTF-8；
  乱码可试 GBK。
- 日志路径在“☰ 菜单 → 日志保存路径…”中修改。
- 打开串口就开始新建日志，不需要先点“开始”；点“开始”绘图时会另起
  一个日志文件，方便按会话分档。同一个文件会一直写下去（不再每小时切分），
  直到关闭串口/结束程序；只有单个文件超过 max_log_mb 时才续一个新文件：
      logs/2026-11/端口_日期_时分秒.txt
  只按月份分文件夹（一个月一个目录）；同目录 .meta.json 记录串口参数、
  关键字规则和起止时间。
- 保存的日志每行前面自动加 [时:分:秒.毫秒] 时间戳，事后导入时 X 轴
  直接用日志里的真实时间；要原始字节可在 config.json 里把 log_timestamps
  设为 false。
- 想在未绘图时不写日志（老行为），在 config.json 里把 log_always 设为 false。
- 结束绘图时自动保存的曲线图也放在对应的月份文件夹中。
- 高波特率（1 Mbps 及以上）时，界面来不及显示的极小部分只影响屏幕，
  状态栏会提示“显示跳过 xxx”；日志文件仍然完整，不会丢数据。
- 界面某次卡顿超过 0.6 秒时，会在日志目录下追加写 stall.log，
  记录时间、耗时、队列长度、log 框字数等信息，便于事后定位。

七、常见问题
- 源码调试会不会影响已安装的旧版本？不会：直接运行 app.py 时配置写
  config.dev.json、日志默认写 logs-dev，正式版仍是 config.json 和 logs；
  窗口标题后面会多出“源码调试”，一眼能分清。
- 串口打不开：通常被其他软件占用，关闭厂商串口助手后重试。
- 自动识别失败：确认设备持续发送、参数为 8N1，或手动选波特率。
- Arduino 打开串口会复位，稍等 1~2 秒再观察数据。

八、QI 无线充电协议解析（☰ 菜单 → QI 无线充电协议解析…）
开启后 log 框会把收到的 Qi 报文翻译成中文，紧跟原文下一行，以「└」开头：
    ASK 03 05 F9
      └ ASK CE 控制误差 +5（请求提高功率） · 校验和 0xF9 正确
- 先设置两个标识符：默认 ASK / FSK，用来判断这段数据是接收端（ASK/PR）
  还是发射端（FSK/PT）发出的。很多串口工具会加前缀，例如
  “ASK 03 F9”“FSK: 31 00 00”，按实际前缀改即可，大小写不敏感。
- 如果抓包数据前没有标识符，可以在设置里选“固定按 ASK 解析”或
  “固定按 FSK 解析”，这样整行十六进制都会按该方向解析。
- 支持 03 F9、03,F9、0x03 0xF9、03F9 等写法；也可以一行用“ASK”开头、
  下一行只写十六进制（分包发送时适用）。行首的 [时:分:秒.毫秒]
  时间戳会被忽略。
- 注释会给出报文名称与字段含义（例如 CE 控制误差的正负、EPT 结束原因、
  RP 接收功率原始值、CHS 充电百分比、FOD 异物检测频率等）；带校验和的
  报文会提示校验和是否正确，现场抓包常见的“头+数据、无校验和”也能
  解析，单字节 FF/00/55/33 会按发射端响应模式（ACK/NAK/ND/ATN）解释。
- 抓包起始可能是半包或干扰数据：在 QI 设置里勾选“忽略收到的第一条
  报文”，第一个能识别的报文只显示“已忽略首条报文”，从第二包开始翻译。
- ☰ 菜单 → QI 解析日志…（文件 / 当前 log 框）可以选择日志文件，或直接
  解析当前 log 框已收到的内容，结果窗口显示统计并可复制、保存为 txt。
- 只影响 log 框显示：绘图、日志文件、提醒框仍按原始数据工作。
- 右侧 log 框标题旁的“QI 解析：开/关”按钮可以随时开关，设置自动保存。
"""


# ----------------------------------------------------------------------
# 配置与格式化
# ----------------------------------------------------------------------
def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _rules_to_config(rules: List[KeywordRule]) -> List[Dict[str, object]]:
    return [
        {
            "keyword": rule.keyword,
            "start_channel": rule.start_channel,
            "channels": rule.channels,
            "axis": rule.axis,
            "color": rule.color,
            "visible": rule.visible,
        }
        for rule in rules
    ]


def _apply_rule_colors(rules: List[KeywordRule]) -> List[KeywordRule]:
    """给没有设置颜色的关键字分配一组默认文本色。"""
    result: List[KeywordRule] = []
    for index, rule in enumerate(rules):
        color = rule.color
        if not color:
            color = theme.TEXT_KEYWORD_COLORS[
                index % len(theme.TEXT_KEYWORD_COLORS)
            ]
        result.append(
            KeywordRule(
                keyword=rule.keyword,
                start_channel=rule.start_channel,
                channels=rule.channels,
                axis=rule.axis,
                color=color,
                visible=rule.visible,
            )
        )
    return result


def _dedupe_rules(rules: List[KeywordRule]) -> List[KeywordRule]:
    """去掉空关键字和重复关键字（不区分大小写，保留第一个）。"""
    seen = set()
    result: List[KeywordRule] = []
    for rule in rules:
        key = (rule.keyword or "").strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(rule)
    return result


def _load_rules_from_config(data: Dict[str, object]) -> List[KeywordRule]:
    raw_rules = data.get("keyword_rules")
    rules: List[KeywordRule] = []
    if isinstance(raw_rules, list):
        rules = normalize_rules(raw_rules, MAX_CHANNELS)
    if not rules:
        # 兼容旧版只有一个关键字字段的配置
        legacy = split_keywords(str(data.get("keyword", "DATA:"))) or ["DATA:"]
        try:
            count = int(data.get("channels", 4))
        except (TypeError, ValueError):
            count = 4
        rules = normalize_rules(
            [KeywordRule(k, 1, count) for k in legacy], MAX_CHANNELS
        )
    if not rules:
        rules = [KeywordRule("DATA:", 1, 8)]
    # 新版不再让用户配置通道/起始通道，每个关键字只取第一个数字
    rules = [
        KeywordRule(
            keyword=rule.keyword,
            start_channel=1,
            channels=MAX_CHANNELS,
            axis=rule.axis,
            color=rule.color,
            visible=rule.visible,
        )
        for rule in rules
    ]
    return _apply_rule_colors(_dedupe_rules(rules))


_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _color_or(value: object, fallback: str) -> str:
    """只接受 #rrggbb 形式的颜色，其它一律回退到默认值。"""
    text = str(value or "").strip()
    return text.lower() if _HEX_COLOR_RE.match(text) else fallback


def load_config() -> Dict[str, object]:
    data = dict(DEFAULTS)
    loaded: Dict[str, object] = {}
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
            candidate = json.load(handle)
        if isinstance(candidate, dict):
            loaded = candidate
            data.update(loaded)
    except (OSError, ValueError, TypeError):
        pass

    if "keyword_rules" not in loaded:
        # 旧配置里没有 keyword_rules，删除默认值以便从 keyword/channels 迁移
        data.pop("keyword_rules", None)

    if data.get("encoding") not in ENCODINGS:
        data["encoding"] = DEFAULTS["encoding"]
    if data.get("parity") not in PARITY_CHOICES:
        data["parity"] = DEFAULTS["parity"]
    if data.get("stopbits") not in STOPBIT_CHOICES:
        data["stopbits"] = DEFAULTS["stopbits"]
    if str(data.get("bytesize")) not in ("5", "6", "7", "8"):
        data["bytesize"] = "8"

    rules = _load_rules_from_config(data)
    data["keyword_rules"] = _rules_to_config(rules)
    data["keyword"] = ",".join(rule.keyword for rule in rules)
    data["channels"] = max(
        (rule.start_channel + rule.channels - 1 for rule in rules), default=4
    )
    data["timestamps"] = bool(data.get("timestamps", False))
    data["log_always"] = bool(data.get("log_always", True))
    data["log_timestamps"] = bool(data.get("log_timestamps", True))
    data["ntc_enabled"] = bool(data.get("ntc_enabled", False))
    data["ntc_keyword"] = str(data.get("ntc_keyword") or "").strip()
    data["ntc_label"] = str(data.get("ntc_label") or "").strip() or "NTC 温度"
    data["plot_title"] = str(data.get("plot_title") or "").strip()
    data["qi_enabled"] = bool(data.get("qi_enabled", False))
    data["qi_ask_tag"] = str(data.get("qi_ask_tag") or "").strip()
    data["qi_fsk_tag"] = str(data.get("qi_fsk_tag") or "").strip()
    if str(data.get("qi_default_dir")) not in ("ask", "fsk"):
        data["qi_default_dir"] = "auto"
    data["qi_ignore_first"] = bool(data.get("qi_ignore_first", False))
    try:
        data["log_font_size"] = int(
            _clamp(int(data.get("log_font_size", LOG_FONT_DEFAULT)), 8, 24)
        )
    except (TypeError, ValueError):
        data["log_font_size"] = LOG_FONT_DEFAULT
    data["log_fg"] = _color_or(data.get("log_fg"), LOG_FG_DEFAULT)
    data["log_bg"] = _color_or(data.get("log_bg"), LOG_BG_DEFAULT)
    if str(data.get("ntc_axis")) not in ("left", "right"):
        data["ntc_axis"] = "left"
    for key, fallback, low, high in (
        ("ntc_r_up_k", 10.0, 0.001, 100000.0),
        ("ntc_v_ref", 3.3, 0.001, 1000.0),
        ("ntc_r25_k", 10.0, 0.001, 100000.0),
        ("ntc_b_k", 3950.0, 1.0, 100000.0),
    ):
        try:
            data[key] = _clamp(float(data.get(key, fallback)), low, high)
        except (TypeError, ValueError):
            data[key] = fallback
    alert_keywords: List[str] = []
    raw_alerts = data.get("alert_keywords", ["exp:"])
    if isinstance(raw_alerts, (list, tuple)):
        for item in raw_alerts:
            keyword = str(item).strip()
            if keyword and keyword.lower() not in [
                existing.lower() for existing in alert_keywords
            ]:
                alert_keywords.append(keyword)
    data["alert_keywords"] = alert_keywords

    try:
        data["max_display_mb"] = _clamp(
            float(data.get("max_display_mb", 2.0)), 0.2, 50.0
        )
    except (TypeError, ValueError):
        data["max_display_mb"] = 2.0
    try:
        data["auto_dwell_sec"] = _clamp(
            float(data.get("auto_dwell_sec", 0.35)), 0.2, 2.0
        )
    except (TypeError, ValueError):
        data["auto_dwell_sec"] = 0.35
    try:
        data["plot_points"] = int(
            _clamp(int(data.get("plot_points", 1200)), 100, 5000)
        )
    except (TypeError, ValueError):
        data["plot_points"] = 1200
    try:
        data["max_log_mb"] = int(
            _clamp(int(data.get("max_log_mb", 64)), 1, 4096)
        )
    except (TypeError, ValueError):
        data["max_log_mb"] = 64
    rates = data.get("auto_baud_rates", DEFAULTS["auto_baud_rates"])
    clean_rates: List[int] = []
    if isinstance(rates, (list, tuple)):
        for item in rates:
            try:
                rate = int(item)
            except (TypeError, ValueError):
                continue
            if 50 <= rate <= 4000000 and rate not in clean_rates:
                clean_rates.append(rate)
    data["auto_baud_rates"] = (
        clean_rates or list(DEFAULTS["auto_baud_rates"])  # type: ignore[arg-type]
    )
    data["app_version"] = APP_VERSION
    return data


def save_config(data: Dict[str, object]) -> None:
    try:
        temp = CONFIG_PATH + ".tmp"
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(temp, CONFIG_PATH)
    except OSError:
        pass


def fmt_bytes(value: float) -> str:
    value = float(max(0, value))
    if value < 1024:
        return "%d B" % int(value)
    if value < 1024 * 1024:
        return "%.1f KB" % (value / 1024.0)
    if value < 1024 * 1024 * 1024:
        return "%.1f MB" % (value / (1024.0 * 1024.0))
    return "%.1f GB" % (value / (1024.0 * 1024.0 * 1024.0))


def _short_path(path: str, limit: int = 74) -> str:
    try:
        relative = os.path.relpath(path, APP_DIR)
    except ValueError:
        relative = path
    if not relative.startswith(".."):
        path = relative
    if len(path) <= limit:
        return path
    head = max(8, limit // 2 - 2)
    tail = max(8, limit - head - 1)
    return path[:head] + "…" + path[-tail:]


def _full_path(path: str) -> str:
    """日志路径按绝对路径完整显示，方便直接复制到资源管理器。"""
    try:
        return os.path.abspath(path)
    except OSError:
        return path


def _rules_summary(rules: List[KeywordRule]) -> str:
    parts: List[str] = []
    for rule in rules:
        axis = AXIS_LABELS.get(rule.axis, AXIS_LABELS["left"])
        hidden = "" if rule.visible else "·隐藏"
        parts.append("%s[%s]%s" % (rule.keyword, axis, hidden))
    if len(parts) > 2:
        return "  |  ".join(parts[:2]) + "  |  +%d" % (len(parts) - 2)
    return "  |  ".join(parts) if parts else "未设置"


# ----------------------------------------------------------------------
# 主界面
# ----------------------------------------------------------------------
class SerialApp:
    def __init__(self, root: tk.Tk, auto_demo: bool = False) -> None:
        self.root = root
        theme.setup_fonts(root)
        self.style = theme.apply_style(root)
        self.cfg = load_config()

        self.rx_queue: "queue.Queue[Tuple[object, float, bytes]]" = queue.Queue(
            maxsize=RX_QUEUE_MAX_CHUNKS
        )
        self.events: "queue.Queue[Tuple[str, Dict[str, object], object]]" = (
            queue.Queue()
        )
        self.keyword_rules: List[KeywordRule] = _apply_rule_colors(
            _load_rules_from_config(self.cfg)
        )
        self.parser = DataParser(
            self.keyword_rules,
            max_channels=MAX_CHANNELS,
            idle_flush=0.30,
        )
        self._encoding = str(self.cfg.get("encoding", "UTF-8"))
        self.alert_keywords: List[str] = [
            str(item) for item in self.cfg.get("alert_keywords", ["exp:"])
        ]
        self._decoder = self._make_decoder()

        self.state = "closed"
        self.link = None  # type: Optional[SerialLink]
        self._log: Optional[LogArchive] = None
        self._log_stamper: Optional[LineStamper] = None
        self._token: Optional[object] = None
        self._active_port = ""
        self._active_baud: Optional[int] = None
        self._auto_used = False
        self._demo_mode = False
        self._scan_text = ""
        self._pending_error: Optional[str] = None
        self._log_error: Optional[str] = None
        self._last_log_snapshot: Optional[Dict[str, object]] = None

        self._session_rx = 0
        self._frame_count = 0
        self._rate = 0.0
        self._rate_sample_rx = 0
        self._rate_sample_time = time.monotonic()
        self._last_plot_render = 0.0
        # 界面来不及显示时丢掉的字节数（日志文件里仍然是完整的）
        self._rx_dropped = 0
        # NTC 换算时电压越界、被跳过的点数
        self._ntc_skipped = 0
        # 每个关键字最新一条数据（关键字 -> (数值, 时间)），给“实时数据”窗口用
        self._latest: Dict[str, Tuple[float, float]] = {}
        self._realtime_window: Optional[realtime_view.RealtimeWindow] = None
        self._last_realtime_update = 0.0
        self._last_follow = 0.0
        self._last_status_update = 0.0
        self._plot_dirty = False
        self._trim_chip_visible = False
        self._scroll_chip_visible = False
        self._had_session = False
        self._closing_app = False
        self._pump_id: Optional[str] = None
        self._sash_placed = False
        self._plot_collapsed = False
        self._expanded_geometry = ""
        self.recording = False
        self.plot_paused = False
        self._importing = False
        self._import_exp_clock: Optional[datetime] = None
        self._import_exp_last_dt: Optional[datetime] = None
        self._imported_log_path: Optional[str] = None
        self._drop_target: Optional[FileDropTarget] = None
        # 窗口过程可能运行在资源管理器的线程里，不能直接调用 Tk；
        # 这里只把路径放进线程安全队列，由 _pump 在主线程取出。
        self._dropped_paths: "queue.Queue[str]" = queue.Queue()
        self._status_note = ""
        self._status_note_until = 0.0

        self._build_vars()
        self._build_ui()
        self._refresh_ports(initial=True)
        self.port_var.trace_add("write", self._on_port_var_changed)
        self._set_state("closed")
        self._refresh_log_status()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<F5>", lambda _event: self._refresh_ports())
        self.root.after(80, self._place_sash)
        self.root.after(250, self._install_file_drop)
        self._pump_id = self.root.after(30, self._pump)

        if auto_demo:
            self.port_var.set(DEMO_PORT)
            self.baud_var.set("115200")
            self.root.after(250, self._open_port)

    # ------------------------------------------------------------------
    # 变量
    # ------------------------------------------------------------------
    def _build_vars(self) -> None:
        self.port_var = tk.StringVar(value=str(self.cfg.get("port", "")))
        self.baud_var = tk.StringVar(value=str(self.cfg.get("baud", "115200")))
        self.bytesize_var = tk.StringVar(value=str(self.cfg.get("bytesize", "8")))
        self.parity_var = tk.StringVar(value=str(self.cfg.get("parity", "无")))
        self.stopbits_var = tk.StringVar(value=str(self.cfg.get("stopbits", "1")))
        self.keyword_summary_var = tk.StringVar(
            value=_rules_summary(self.keyword_rules)
        )
        self.encoding_var = tk.StringVar(value=str(self.cfg.get("encoding", "UTF-8")))
        self.autoscroll_var = tk.BooleanVar(
            value=bool(self.cfg.get("autoscroll", True))
        )
        self.timestamp_var = tk.BooleanVar(
            value=bool(self.cfg.get("timestamps", False))
        )

        self.status_var = tk.StringVar(value="未连接")
        self.log_var = tk.StringVar(value="日志：自动按小时归档")
        self.rx_chip_var = tk.StringVar(value="RX 0 B")
        self.frame_chip_var = tk.StringVar(value="帧 0")

        # QI 解析运行态：跨数据块的半行、只有方向没有数据的上一行
        self._qi_buffer = ""
        self._qi_pending: Optional[str] = None
        self._qi_last_data = 0.0
        self._qi_skip_first = bool(self.cfg.get("qi_ignore_first", False))
        self.qi_toggle_btn: Optional[theme.FlatButton] = None

    # ------------------------------------------------------------------
    # 界面
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.root.title(WINDOW_TITLE)
        self.root.configure(bg=theme.BG)
        self.root.minsize(980, 640)
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        width = min(1200, max(980, screen_w - 80))
        height = min(760, max(640, screen_h - 120))
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - 20)
        self.root.geometry("%dx%d+%d+%d" % (width, height, x, y))
        self.root.rowconfigure(1, weight=1)
        self.root.columnconfigure(0, weight=1)

        if os.path.exists(ICON_PATH):
            try:
                self.root.iconbitmap(default=ICON_PATH)
            except tk.TclError:
                pass

        self._build_topbar()
        self._build_main()
        self._build_status()
        # 配色要在 log 框建好之后应用
        self._apply_log_style(save=False)

    def _build_topbar(self) -> None:
        outer = tk.Frame(self.root, bg=theme.BG)
        outer.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 10))

        shell = theme.card(outer)
        shell.pack(fill=tk.X)
        bar = tk.Frame(shell, bg=theme.CARD)
        bar.pack(fill=tk.X, padx=12, pady=9)

        self._settings_menu = tk.Menu(self.root, tearoff=0)
        self.menu_btn = theme.FlatButton(
            bar, text="\u2630  菜单", command=self._popup_menu,
            variant="ghost", width=76, height=28, page=theme.CARD,
        )
        self.menu_btn.pack(side=tk.LEFT)
        self._build_settings_menu()

        theme.divider(bar, horizontal=False).pack(
            side=tk.LEFT, fill=tk.Y, padx=(12, 12), pady=3
        )

        ttk.Label(bar, text="串口", style="CardMuted.TLabel").pack(
            side=tk.LEFT, padx=(0, 6)
        )
        self.port_combo = ttk.Combobox(
            bar, textvariable=self.port_var, width=9, state="normal"
        )
        self.port_combo.pack(side=tk.LEFT)
        self.refresh_btn = theme.FlatButton(
            bar, text="刷新", command=self._refresh_ports,
            variant="ghost", width=56, height=28, page=theme.CARD,
        )
        self.refresh_btn.pack(side=tk.LEFT, padx=(8, 8))

        theme.divider(bar, horizontal=False).pack(
            side=tk.LEFT, fill=tk.Y, padx=(4, 10), pady=3
        )

        self.power_dot = theme.PowerDot(bar, command=self._toggle_connection, size=19)
        self.power_dot.pack(side=tk.LEFT)

        self.scroll_check = theme.DotToggle(
            bar, "自动滚屏", self.autoscroll_var,
            command=self._on_autoscroll_toggle, bg=theme.CARD,
        )
        self.scroll_check.pack(side=tk.LEFT, padx=(16, 0))

        self.collapse_btn = theme.FlatButton(
            bar, text="折叠绘图", command=self._toggle_plot_collapse,
            variant="quiet", width=78, height=26, font_size=8, page=theme.CARD,
        )
        self.collapse_btn.pack(side=tk.RIGHT)

        self._lock_widgets: List[Tuple[tk.Widget, str]] = [
            (self.port_combo, "normal"),
            (self.refresh_btn, "normal"),
        ]
    def _popup_menu(self) -> None:
        """在菜单键下方弹出设置菜单。

        菜单键本身是自绘的圆角扁平按钮，弹出用 tk_popup（Tk 自带的
        菜单弹出，自带抓取与点外关闭）。
        """
        x = self.menu_btn.winfo_rootx()
        y = self.menu_btn.winfo_rooty() + self.menu_btn.winfo_height() + 4
        try:
            self._settings_menu.tk_popup(x, y)
        finally:
            self._settings_menu.grab_release()

    def _build_settings_menu(self) -> None:
        menu = self._settings_menu

        baud_menu = tk.Menu(menu, tearoff=0)
        baud_menu.add_command(
            label=AUTO_TEXT, command=lambda: self._set_baud(AUTO_TEXT)
        )
        baud_menu.add_command(label=MANUAL_TEXT, command=self._manual_baud_input)
        baud_menu.add_separator()
        for rate in (
            "256000", "115200", "9600", "57600", "38400", "19200",
            "230400", "460800", "921600", "250000", "128000",
        ):
            baud_menu.add_radiobutton(
                label=rate,
                variable=self.baud_var,
                value=rate,
                command=self._on_baud_changed,
            )
        menu.add_cascade(label="波特率选择", menu=baud_menu)
        menu.add_command(
            label="串口参数（数据位/校验/停止位）…",
            command=self._edit_serial_params,
        )
        menu.add_command(
            label="自动识别波特率档位…", command=self._edit_auto_rates
        )

        menu.add_separator()
        menu.add_command(
            label="曲线关键字设置…", command=self._open_keyword_dialog
        )
        menu.add_command(
            label="NTC 温度 / 采样电压换算…", command=self._open_ntc_dialog
        )
        menu.add_command(
            label="QI 无线充电协议解析…", command=self._open_qi_dialog
        )
        menu.add_command(
            label="QI 解析日志…（文件 / 当前 log 框）",
            command=self._open_qi_report,
        )

        self._log_font_var = tk.IntVar(
            master=self.root,
            value=int(self.cfg.get("log_font_size", LOG_FONT_DEFAULT)),
        )
        log_menu = tk.Menu(menu, tearoff=0)
        for size in (8, 9, 10, 11, 12, 14, 16, 18):
            log_menu.add_radiobutton(
                label="字号 %d" % size,
                variable=self._log_font_var,
                value=size,
                command=self._on_log_font_size,
            )
        log_menu.add_separator()
        log_menu.add_command(label="文字颜色…", command=self._choose_log_fg)
        log_menu.add_command(label="背景颜色…", command=self._choose_log_bg)
        log_menu.add_command(label="恢复默认配色", command=self._reset_log_style)
        log_menu.add_separator()

        # 显示编码、行首时间戳只影响 log 框的显示，跟随字体设置放在一起。
        encoding_menu = tk.Menu(log_menu, tearoff=0)
        for encoding_name in ENCODINGS:
            encoding_menu.add_radiobutton(
                label=encoding_name,
                variable=self.encoding_var,
                value=encoding_name,
                command=self._on_encoding_change,
            )
        log_menu.add_cascade(label="显示编码", menu=encoding_menu)
        log_menu.add_checkbutton(
            label="显示行首时间戳",
            variable=self.timestamp_var,
            command=self._on_timestamp_toggle,
        )
        menu.add_cascade(label="log 框字体设置", menu=log_menu)

        menu.add_command(
            label="提醒关键字（红色/下方框）…",
            command=self._edit_alert_keywords,
        )
        menu.add_command(label="实时数据显示…", command=self._open_realtime)

        menu.add_separator()
        menu.add_command(label="日志保存路径…", command=self._choose_log_dir)
        menu.add_command(label="打开日志目录", command=self._open_log_folder)
        menu.add_command(label="导入日志生成曲线…", command=self._import_log)
        menu.add_command(
            label="导出当前曲线…",
            command=lambda: self.plot.save_image_dialog(),
        )

        menu.add_separator()
        menu.add_command(label="使用说明", command=self._show_help)

        theme.style_menu(menu)

    # ---- log 框显示（字号/文字颜色/背景颜色）--------------------------
    def _log_style(self) -> Tuple[int, str, str]:
        try:
            size = int(self.cfg.get("log_font_size", LOG_FONT_DEFAULT))
        except (TypeError, ValueError):
            size = LOG_FONT_DEFAULT
        return (
            max(8, min(24, size)),
            str(self.cfg.get("log_fg") or LOG_FG_DEFAULT),
            str(self.cfg.get("log_bg") or LOG_BG_DEFAULT),
        )

    def _apply_log_style(self, save: bool = True) -> None:
        """把配置里的配色应用到 log 框，并（默认）写回配置文件。"""
        size, fg, bg = self._log_style()
        self.cfg["log_font_size"] = size
        self.cfg["log_fg"] = fg
        self.cfg["log_bg"] = bg
        view = getattr(self, "raw_view", None)
        if view is not None:
            view.apply_style(size, fg, bg)
        var = getattr(self, "_log_font_var", None)
        if var is not None and int(var.get()) != size:
            var.set(size)
        if save:
            self._save_config()
            self._set_status_note(
                "log 框：字号 %d，文字 %s，背景 %s" % (size, fg, bg), 4
            )

    def _on_log_font_size(self) -> None:
        var = getattr(self, "_log_font_var", None)
        if var is None:
            return
        self.cfg["log_font_size"] = int(var.get())
        self._apply_log_style()

    def _choose_log_color(self, key: str, title: str) -> None:
        current = str(self.cfg.get(key) or "")
        _rgb, picked = colorchooser.askcolor(
            color=current or None, title=title, parent=self.root
        )
        if not picked:
            return
        self.cfg[key] = str(picked).lower()
        self._apply_log_style()

    def _choose_log_fg(self) -> None:
        self._choose_log_color("log_fg", "选择 log 文字颜色")

    def _choose_log_bg(self) -> None:
        self._choose_log_color("log_bg", "选择 log 背景颜色")

    def _reset_log_style(self) -> None:
        self.cfg["log_font_size"] = LOG_FONT_DEFAULT
        self.cfg["log_fg"] = LOG_FG_DEFAULT
        self.cfg["log_bg"] = LOG_BG_DEFAULT
        self._apply_log_style()

    def _toggle_label(self, var: tk.BooleanVar, text: str) -> str:
        return ("\u25cf %s" if var.get() else "\u25cb %s") % text

    def _log_toggle_label(self, text: str, key: str) -> str:
        on = bool(self.cfg.get(key, True))
        return ("\u25cf %s" if on else "\u25cb %s") % text

    def _toggle_log_timestamps(self) -> None:
        enabled = not bool(self.cfg.get("log_timestamps", True))
        self.cfg["log_timestamps"] = enabled
        self._save_config()
        self._refresh_menu_toggles()
        if self._log is not None:
            # 立刻生效：结束时旧文件、开一个新文件
            self._restart_log()
            self._set_status_note(
                "保存的日志%s时间戳（已切换新文件）"
                % ("加" if enabled else "不加"),
                5.0,
            )
        else:
            self._set_status_note(
                "保存的日志%s时间戳（下次打开串口生效）"
                % ("加" if enabled else "不加"),
                5.0,
            )

    def _toggle_log_always(self) -> None:
        enabled = not bool(self.cfg.get("log_always", True))
        self.cfg["log_always"] = enabled
        self._save_config()
        self._refresh_menu_toggles()
        if enabled:
            if self.state == "open":
                self._ensure_log()
            self._set_status_note("打开串口即开始保存日志", 4.0)
        else:
            if self._log is not None and not self.recording:
                self._stop_log()
            self._set_status_note(
                "只在“开始”绘图时保存日志", 4.0
            )
        self._refresh_log_status()

    def _toggle_timestamp(self) -> None:
        self.timestamp_var.set(not bool(self.timestamp_var.get()))
        self._on_timestamp_toggle()
        self._refresh_menu_toggles()

    def _toggle_autoscroll(self) -> None:
        self.autoscroll_var.set(not bool(self.autoscroll_var.get()))
        self._on_autoscroll_toggle()

    def _on_autoscroll_toggle(self) -> None:
        enabled = bool(self.autoscroll_var.get())
        self.cfg["autoscroll"] = enabled
        self._save_config()
        self._refresh_menu_toggles()
        self._refresh_status()
        if enabled:
            try:
                self.raw_view.text.see("end")
            except tk.TclError:
                pass

    def _refresh_menu_toggles(self) -> None:
        """刷新菜单里的开关项文字。

        2.4.2 起主菜单不再放“时间戳 / 自动滚屏 / 日志加时间戳 /
        未绘图时也保存日志”，开关分别移到 log 框字体设置子菜单、顶栏、
        配置文件里，所以这里只需要把还存在的条目同步一下。
        """
        indices = (
            (getattr(self, "_ts_menu_index", None),
             self._toggle_label(self.timestamp_var, "时间戳")),
            (getattr(self, "_autoscroll_menu_index", None),
             self._toggle_label(self.autoscroll_var, "自动滚屏")),
            (getattr(self, "_log_ts_menu_index", None),
             self._log_toggle_label("日志加时间戳", "log_timestamps")),
            (getattr(self, "_log_always_menu_index", None),
             self._log_toggle_label("未绘图时也保存日志", "log_always")),
        )
        for index, label in indices:
            if index is None:
                continue
            try:
                self._settings_menu.entryconfigure(index, label=label)
            except tk.TclError:
                pass

    def _set_baud(self, value: str) -> None:
        self.baud_var.set(value)
        self.cfg["baud"] = value
        self._save_config()
        self._set_status_note("波特率：%s" % value, 3.0)

    def _on_baud_changed(self) -> None:
        self._set_baud(self.baud_var.get().strip())

    def _build_main(self) -> None:
        self.paned = tk.PanedWindow(
            self.root,
            orient=tk.HORIZONTAL,
            bg=theme.BG,
            bd=0,
            sashwidth=10,
            sashrelief=tk.FLAT,
            opaqueresize=True,
        )
        self.paned.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 10))

        left = theme.card(self.paned)
        self.left_card = left
        left.rowconfigure(2, weight=1)
        left.columnconfigure(0, weight=1)
        right_container = tk.Frame(self.paned, bg=theme.BG)
        self.right_pane = right_container
        right_container.rowconfigure(0, weight=1)
        right_container.columnconfigure(0, weight=1)
        right = theme.card(right_container)
        right.grid(row=0, column=0, sticky="nsew")
        right.rowconfigure(2, weight=1)
        right.columnconfigure(0, weight=1)
        self.paned.add(left, minsize=470, width=700)
        self.paned.add(right_container, minsize=360, width=460)

        # 左侧：绘图框（连接状态、使用说明和绘图控制都放在这里）
        left_header = tk.Frame(left, bg=theme.CARD)
        left_header.grid(row=0, column=0, sticky="ew", padx=14, pady=(11, 7))
        ttk.Label(left_header, text="绘图框", style="CardTitle.TLabel").pack(
            side=tk.LEFT
        )
        self.pill = theme.Chip(
            left_header, text="\u25cf 未连接", fill=theme.SOFT,
            foreground=theme.MUTED, height=20,
        )
        self.pill.pack(side=tk.LEFT, padx=(10, 0))
        self.frame_chip = theme.Chip(
            left_header, textvariable=self.frame_chip_var,
            fill=theme.SOFT, foreground=theme.MUTED, height=20, padx=8,
        )
        self.frame_chip.pack(side=tk.LEFT, padx=(7, 0))

        self.help_btn = theme.FlatButton(
            left_header, text="说明", command=self._show_help,
            variant="quiet", width=58, height=28, font_size=9,
        )
        self.help_btn.pack(side=tk.RIGHT)
        self.end_btn = theme.FlatButton(
            left_header, text="结束", command=self._end_recording,
            variant="soft", width=78, height=30,
        )
        self.end_btn.pack(side=tk.RIGHT, padx=(8, 0))
        self.pause_btn = theme.FlatButton(
            left_header, text="暂停", command=self._toggle_plot_pause,
            variant="ghost", width=78, height=30,
        )
        self.pause_btn.pack(side=tk.RIGHT, padx=(8, 0))
        self.start_btn = theme.FlatButton(
            left_header, text="开始", command=self._start_recording,
            variant="primary", width=78, height=30, bold=True,
        )
        self.start_btn.pack(side=tk.RIGHT, padx=(8, 0))

        tk.Frame(left, bg=theme.DIVIDER, height=1).grid(
            row=1, column=0, sticky="ew", padx=14
        )
        self.plot = PlotCanvas(
            left,
            max_points=int(self.cfg.get("plot_points", 1200)),
        )
        self.plot.grid(row=2, column=0, sticky="nsew", padx=14, pady=(0, 12))
        # 上次设过的标题栏文字；默认为空，整条标题栏都不显示
        self.plot.set_title(str(self.cfg.get("plot_title") or ""))
        # 之后在标题栏右键改标题，立即写回配置
        self.plot.bind(
            "<<TitleChanged>>", lambda _e: self.root.after_idle(self._save_config)
        )
        self._apply_plot_config()
        self._update_record_buttons()

        # 右侧：log 框（上方）与提醒框（下方）
        right_header = tk.Frame(right, bg=theme.CARD)
        right_header.grid(row=0, column=0, sticky="ew", padx=14, pady=(11, 7))
        ttk.Label(right_header, text="log 框", style="CardTitle.TLabel").pack(
            side=tk.LEFT
        )
        self.rx_chip = theme.Chip(
            right_header, textvariable=self.rx_chip_var,
            fill=theme.ACCENT_SOFT, foreground=theme.ACCENT_TEXT,
            height=20, padx=8,
        )
        self.rx_chip.pack(side=tk.LEFT, padx=(10, 0))
        self.scroll_chip = theme.Chip(
            right_header, text="自动滚屏已关", fill=theme.WARN_SOFT,
            foreground=theme.WARN, height=20, padx=8,
        )
        self.trim_chip = theme.Chip(
            right_header, text="旧数据已裁剪\u00b7日志完整",
            fill=theme.WARN_SOFT, foreground=theme.WARN,
            height=20, padx=8, bold=False,
        )
        self.raw_clear_btn = theme.FlatButton(
            right_header, text="清空显示", command=self._clear_raw,
            variant="soft", width=78, height=30, font_size=9,
        )
        self.raw_clear_btn.pack(side=tk.RIGHT)
        self.import_btn = theme.FlatButton(
            right_header, text="导入", command=self._import_log,
            variant="ghost", width=70, height=30,
        )
        self.import_btn.pack(side=tk.RIGHT, padx=(0, 8))
        self.qi_toggle_btn = theme.FlatButton(
            right_header, text=self._qi_button_text(), command=self._toggle_qi,
            variant="primary" if self.cfg.get("qi_enabled") else "ghost",
            width=92, height=30, font_size=9,
        )
        self.qi_toggle_btn.pack(side=tk.RIGHT, padx=(0, 8))

        tk.Frame(right, bg=theme.DIVIDER, height=1).grid(
            row=1, column=0, sticky="ew", padx=14
        )
        log_size, log_fg, log_bg = self._log_style()
        self.raw_view = RawView(
            right,
            autoscroll=self.autoscroll_var,
            max_chars=int(float(self.cfg.get("max_display_mb", 2.0)) * 1024 * 1024),
            on_clear=self._on_raw_cleared,
            timestamps=self.timestamp_var,
            font_size=log_size,
            fg=log_fg,
            bg=log_bg,
        )
        self.raw_view.grid(row=2, column=0, sticky="nsew", padx=14, pady=(0, 12))
        self._build_exp_box(right_container)
    def _build_exp_box(self, parent: tk.Misc) -> None:
        card = theme.card(parent)
        card.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        header = tk.Frame(card, bg=theme.CARD)
        header.pack(fill=tk.X, padx=14, pady=(10, 4))
        ttk.Label(header, text="提醒框", style="CardTitle.TLabel").pack(
            side=tk.LEFT
        )
        self.exp_hint_var = tk.StringVar(
            value=(
                "红色提醒：%s" % ", ".join(self.alert_keywords)
                if self.alert_keywords
                else "提醒已关闭"
            )
        )
        ttk.Label(
            header, textvariable=self.exp_hint_var, style="Tiny.TLabel"
        ).pack(side=tk.LEFT, padx=(10, 0))
        theme.FlatButton(
            header, text="清空", command=self._clear_exp_box,
            variant="quiet", width=52, height=26, font_size=8,
        ).pack(side=tk.RIGHT)

        body = tk.Frame(card, bg=theme.CARD)
        body.pack(fill=tk.X, padx=14, pady=(0, 12))
        self.exp_text = tk.Text(
            body,
            height=4,
            wrap="word",
            bd=0,
            relief="flat",
            bg=theme.CARD_ALT,
            fg=theme.TEXT,
            font=theme.mono_font(9),
            padx=8,
            pady=5,
            state="disabled",
            highlightthickness=0,
            insertbackground=theme.ACCENT,
        )
        exp_scroll = tk.Scrollbar(
            body,
            orient=tk.VERTICAL,
            command=self.exp_text.yview,
            bg=theme.CARD,
            troughcolor=theme.CARD,
            activebackground=theme.BORDER,
            bd=0,
            relief="flat",
            width=10,
            highlightthickness=0,
        )
        self.exp_text.configure(yscrollcommand=exp_scroll.set)
        self.exp_text.pack(side=tk.LEFT, fill=tk.X, expand=True)
        exp_scroll.pack(side=tk.RIGHT, fill=tk.Y, padx=(6, 0))
        self.exp_text.tag_configure("time", foreground=theme.HINT)
        self.exp_text.tag_configure("alert", foreground=theme.ERROR)
        self._exp_line_buffer = ""
        self._exp_last_rx = 0.0
    def _clear_exp_box(self) -> None:
        self._exp_line_buffer = ""
        self.exp_text.configure(state="normal")
        self.exp_text.delete("1.0", "end")
        self.exp_text.configure(state="disabled")

    def _is_alert_line(self, line: str) -> bool:
        lower = line.lower()
        return any(
            keyword.lower() in lower
            for keyword in self.alert_keywords
            if keyword
        )

    def _feed_exp_lines(
        self, text: str, use_line_timestamps: bool = False
    ) -> None:
        self._exp_last_rx = time.monotonic()
        self._exp_line_buffer += text
        if len(self._exp_line_buffer) > 200000:
            self._exp_line_buffer = self._exp_line_buffer[-100000:]
        parts = (
            self._exp_line_buffer.replace("\r\n", "\n")
            .replace("\r", "\n")
            .split("\n")
        )
        self._exp_line_buffer = parts.pop() if parts else ""
        for line in parts:
            stamp = None
            has_line_stamp = False
            if use_line_timestamps:
                parsed = parse_line_time(
                    line, last_time=self._import_exp_last_dt
                )
                if parsed is not None:
                    self._import_exp_last_dt = parsed
                    stamp = parsed
                    has_line_stamp = True
                elif self._import_exp_last_dt is not None:
                    self._import_exp_last_dt += timedelta(
                        seconds=IMPORT_FRAME_INTERVAL
                    )
                    stamp = self._import_exp_last_dt
            elif self._import_exp_clock is not None:
                stamp = self._import_exp_clock
                self._import_exp_clock += timedelta(
                    seconds=IMPORT_FRAME_INTERVAL
                )
            if self._is_alert_line(line):
                self._append_exp_line(
                    line, stamp, prefix_stamp=not has_line_stamp
                )

    def _flush_exp_idle(self) -> None:
        if not self._exp_line_buffer:
            return
        if time.monotonic() - self._exp_last_rx < 0.35:
            return
        line = self._exp_line_buffer
        self._exp_line_buffer = ""
        if self._is_alert_line(line):
            self._append_exp_line(line)

    def _append_exp_line(
        self,
        line: str,
        stamp_time: Optional[datetime] = None,
        prefix_stamp: bool = True,
    ) -> None:
        safe_line = "".join(
            char for char in line
            if char == "\t" or not (ord(char) < 32 or 0x7F <= ord(char) <= 0x9F)
        ).strip()
        if not safe_line:
            return
        now = stamp_time if stamp_time is not None else datetime.now()
        stamp = now.strftime("[%H:%M:%S.") + (
            "%03d] " % (now.microsecond // 1000)
        )
        self.exp_text.configure(state="normal")
        try:
            _top, bottom = self.exp_text.yview()
            at_end = bottom >= 0.99
        except tk.TclError:
            at_end = True
        if prefix_stamp:
            self.exp_text.insert("end", stamp, "time")
        self.exp_text.insert("end", safe_line + "\n", "alert")
        lines = int(self.exp_text.index("end-1c").split(".")[0])
        if lines > 300:
            self.exp_text.delete("1.0", "%d.0" % (lines - 250))
        # 用户手动上翻查看历史时不要强制跳回底部
        if at_end:
            self.exp_text.see("end")
        self.exp_text.configure(state="disabled")

    def _build_status(self) -> None:
        tk.Frame(self.root, bg=theme.BORDER, height=1).grid(
            row=2, column=0, sticky="ew"
        )
        bar = tk.Frame(self.root, bg=theme.STATUS_BG)
        bar.grid(row=3, column=0, sticky="ew")
        bar.columnconfigure(1, weight=1)

        # 左边一条窄色条跟着连接状态变色，扫一眼就知道串口开没开
        bar.columnconfigure(0, minsize=3)
        self.state_strip = tk.Frame(bar, bg=theme.HINT, width=3)
        self.state_strip.grid(row=0, column=0, sticky="ns")

        self.status_label = tk.Label(
            bar,
            textvariable=self.status_var,
            bg=theme.STATUS_BG,
            fg=theme.MUTED,
            font=theme.ui_font(8),
            anchor="w",
            padx=12,
            pady=6,
        )
        self.status_label.grid(row=0, column=1, sticky="ew")

        theme.divider(bar, horizontal=False, color=theme.BORDER).grid(
            row=0, column=2, sticky="ns", pady=6
        )

        self.log_label = tk.Label(
            bar,
            textvariable=self.log_var,
            bg=theme.STATUS_BG,
            fg=theme.MUTED,
            font=theme.ui_font(8),
            anchor="e",
            justify="right",
            padx=12,
            pady=6,
            cursor="hand2",
        )
        self.log_label.grid(row=0, column=3, sticky="e")
        self.log_label.bind("<Button-1>", lambda _e: self._open_log_folder())
        self.log_label.bind("<Button-3>", lambda _e: self._copy_log_path())
        # 屏幕放不下时用“…”省略，鼠标悬停看完整路径
        self._log_tip_text = ""
        theme.Tooltip(
            self.log_label, lambda: self._log_tip_text, above=True
        )
    def _place_sash(self) -> None:
        if self._sash_placed or self._plot_collapsed:
            return
        try:
            width = self.paned.winfo_width()
            # 折叠后只有右侧一栏，等恢复绘图框且宽度稳定后再放分隔条。
            if width > 700:
                self.paned.sash_place(0, int(width * 0.58), 0)
                self._sash_placed = True
        except tk.TclError:
            pass

    def _toggle_plot_collapse(self) -> None:
        if self._plot_collapsed:
            self._expand_plot()
        else:
            self._collapse_plot()

    def _collapse_plot(self) -> None:
        """折叠绘图框，只保留 log框 + 提醒框，窗口变窄变高。"""
        if self._plot_collapsed:
            return
        self._expanded_geometry = self.root.geometry()
        self._plot_collapsed = True
        self._sash_placed = True
        try:
            self.paned.forget(self.left_card)
        except tk.TclError:
            pass
        self.collapse_btn.configure(text="展开绘图")
        self.root.minsize(620, 480)
        width = 620
        height = max(700, self.root.winfo_height())
        height = min(height, max(480, self.root.winfo_screenheight() - 80))
        self.root.geometry("%dx%d" % (width, height))

    def _expand_plot(self) -> None:
        """恢复绘图框和折叠前的窗口大小。"""
        if not self._plot_collapsed:
            return
        self._plot_collapsed = False
        try:
            self.paned.add(
                self.left_card,
                before=self.right_pane,
                minsize=470,
                width=700,
            )
        except tk.TclError:
            pass
        self.collapse_btn.configure(text="折叠绘图")
        self.root.minsize(980, 640)
        if self._expanded_geometry:
            self.root.geometry(self._expanded_geometry)
        else:
            self.root.geometry("1200x760")
        self._sash_placed = False
        self._plot_dirty = True
        self.root.after(40, self._place_sash)
        self.root.after(180, self._restore_expanded_sash)

    def _restore_expanded_sash(self) -> None:
        """窗口恢复后再校正一次分隔条，避免按折叠时的宽度计算。"""
        if self._plot_collapsed:
            return
        self._sash_placed = False
        self._place_sash()

    def _keyword_color_map(self) -> Dict[str, str]:
        return {
            rule.keyword: rule.color
            or theme.TEXT_KEYWORD_COLORS[
                index % len(theme.TEXT_KEYWORD_COLORS)
            ]
            for index, rule in enumerate(self.keyword_rules)
        }

    def _apply_plot_config(self, rules: Optional[List[KeywordRule]] = None) -> None:
        rules = self.keyword_rules if rules is None else rules
        self.plot.set_keyword_config(
            [
                {
                    "keyword": rule.keyword,
                    "label": self._ntc_curve_label(rule.keyword),
                    "axis": rule.axis,
                    "visible": rule.visible,
                }
                for rule in rules
            ]
        )

    def _set_controls_locked(self, locked: bool) -> None:
        for widget, normal_state in self._lock_widgets:
            try:
                widget.configure(state="disabled" if locked else normal_state)
            except tk.TclError:
                pass

    STRIP_COLORS = {
        "closed": theme.HINT,
        "closing": theme.HINT,
        "opening": theme.WARN,
        "scanning": theme.WARN,
        "open": theme.OK,
    }

    def _set_state(self, state: str) -> None:
        self.state = state
        self.power_dot.set_state(state)
        strip = getattr(self, "state_strip", None)
        if strip is not None:
            try:
                strip.configure(bg=self.STRIP_COLORS.get(state, theme.HINT))
            except tk.TclError:
                pass
        if state == "closed":
            self._set_controls_locked(False)
            self.pill.configure(
                text="● 未连接", bg=theme.SOFT, fg=theme.MUTED
            )
        elif state == "opening":
            self._set_controls_locked(True)
            self.pill.configure(
                text="● 打开中", bg=theme.WARN_SOFT, fg=theme.WARN
            )
        elif state == "scanning":
            self._set_controls_locked(True)
            self.pill.configure(
                text="● 识别中", bg=theme.WARN_SOFT, fg=theme.WARN
            )
        elif state == "open":
            self._set_controls_locked(True)
            self.pill.configure(
                text="● 已连接", bg=theme.OK_SOFT, fg=theme.OK
            )
        elif state == "closing":
            self._set_controls_locked(True)
            self.pill.configure(
                text="● 关闭中", bg=theme.SOFT, fg=theme.MUTED
            )
        self._update_record_buttons()
        self._refresh_status()

    def _refresh_status(self) -> None:
        if self._log is not None and self.state == "open":
            # 日志一直在写，状态栏里的文件名/体积也跟着刷新
            self._refresh_log_status()
        if self.state == "scanning":
            text = self._scan_text or "正在自动识别波特率…"
        elif self.state == "opening":
            if self.baud_var.get() == AUTO_TEXT:
                text = "正在打开 %s，准备自动识别波特率…" % self._active_port
            else:
                text = "正在打开 %s …" % self._active_port
        elif self.state == "closing":
            text = "正在关闭串口…"
        elif self.state == "open":
            baud = self._active_baud or "?"
            prefix = self._active_port
            if self._demo_mode:
                prefix += " · 模拟数据"
            if self._auto_used:
                prefix += " · 自动识别"
            parity_letter = {
                "无": "N", "偶": "E", "奇": "O", "标记": "M", "空格": "S"
            }.get(self.parity_var.get(), "N")
            frame_format = "%s%s%s" % (
                self.bytesize_var.get(), parity_letter, self.stopbits_var.get()
            )
            if self.recording and self.plot_paused:
                mode_text = "绘图已暂停"
            elif self.recording:
                mode_text = "绘图中"
            else:
                mode_text = "等待开始"
            text = "%s · %s bps · %s  |  %s  |  RX %s  ·  %d 帧  ·  %s/s" % (
                prefix,
                baud,
                frame_format,
                mode_text,
                fmt_bytes(self._session_rx),
                self._frame_count,
                fmt_bytes(self._rate),
            )
            if self._rx_dropped:
                # 屏幕跟不上时只跳过显示，日志文件里是完整的。
                text += "  ·  显示跳过 %s" % fmt_bytes(self._rx_dropped)
            if self._ntc_skipped:
                # 采样电压超出 0~Vref 时无法换算成温度，只跳过这些点。
                text += "  ·  NTC 电压越界跳过 %d 点" % self._ntc_skipped
        else:
            if self._pending_error:
                text = "连接异常"
            elif self._had_session:
                text = "已断开  |  RX %s  ·  %d 帧" % (
                    fmt_bytes(self._session_rx), self._frame_count
                )
            else:
                text = "未连接 · 选择串口后点击“打开串口”"

        self.status_var.set(text)
        if self._pending_error:
            self.status_label.configure(fg=theme.ERROR)
        else:
            self.status_label.configure(fg=theme.MUTED)
        if self._status_note and time.monotonic() < self._status_note_until:
            self.status_var.set(self._status_note)
            self.status_label.configure(fg=theme.ACCENT_DARK)
        elif self._status_note:
            self._status_note = ""
        self.rx_chip_var.set("RX %s" % fmt_bytes(self._session_rx))
        self.frame_chip_var.set("帧 %d" % self._frame_count)

        show_scroll_off = (
            not bool(self.autoscroll_var.get()) and self.state == "open"
        )
        if show_scroll_off and not self._scroll_chip_visible:
            self.scroll_chip.pack(side=tk.LEFT, padx=(5, 0))
            self._scroll_chip_visible = True
        elif not show_scroll_off and self._scroll_chip_visible:
            self.scroll_chip.pack_forget()
            self._scroll_chip_visible = False

        show_trim = self.raw_view.trimmed
        if show_trim and not self._trim_chip_visible:
            self.trim_chip.pack(side=tk.LEFT, padx=(5, 0))
            self._trim_chip_visible = True
        elif not show_trim and self._trim_chip_visible:
            self.trim_chip.pack_forget()
            self._trim_chip_visible = False

    def _set_status_note(self, text: str, seconds: float = 6.0) -> None:
        self._status_note = text
        self._status_note_until = time.monotonic() + seconds
        self._refresh_status()

    def _set_log_line(self, shown: str, tooltip: str) -> None:
        """状态栏右下角的日志信息：屏幕上显示短路径，悬停看完整路径。"""
        self.log_var.set(shown)
        self._log_tip_text = tooltip

    def _refresh_log_status(self) -> None:
        if self._log is not None:
            snapshot = self._log.snapshot()
            path = snapshot.get("path")
            if not path:
                # 文件还没落盘（第一个数据块才创建），先把日志目录显示出来
                folder = _full_path(self._log_dir())
                self._set_log_line(
                    "日志：等待数据…  ·  %s" % _short_path(folder, 52), folder
                )
            else:
                full = _full_path(str(path))
                self._set_log_line(
                    "日志：%s  ·  %s"
                    % (
                        _short_path(full, 52),
                        fmt_bytes(float(snapshot.get("bytes", 0))),
                    ),
                    full,
                )
            return

        snapshot = self._last_log_snapshot
        if snapshot:
            path = snapshot.get("path")
            if path:
                full = _full_path(str(path))
                self._set_log_line(
                    "上次：%s  ·  %s"
                    % (
                        _short_path(full, 52),
                        fmt_bytes(float(snapshot.get("bytes", 0))),
                    ),
                    full,
                )
                return
            folder = _full_path(self._log_dir())
            self._set_log_line(
                "上次无数据  ·  %s" % _short_path(folder, 52), folder
            )
            return

        # 没有在记录日志：显示总的日志目录，悬停可看完整路径
        folder = _full_path(self._log_dir())
        self._set_log_line("日志目录：%s" % _short_path(folder, 52), folder)

    def _update_rate(self, now: float) -> None:
        elapsed = now - self._rate_sample_time
        if elapsed < 0.6:
            return
        instant = (self._session_rx - self._rate_sample_rx) / elapsed
        if self._rate <= 0:
            self._rate = instant
        else:
            self._rate = self._rate * 0.55 + instant * 0.45
        self._rate_sample_rx = self._session_rx
        self._rate_sample_time = now

    # ------------------------------------------------------------------
    # 串口开关
    # ------------------------------------------------------------------
    def _toggle_connection(self) -> None:
        if self.state == "closed":
            self._open_port()
        elif self.state in ("open", "opening", "scanning"):
            self._request_close()

    def _open_port(self) -> None:
        if SERIAL_IMPORT_ERROR is not None:
            messagebox.showerror(
                "缺少 pyserial",
                "无法导入 pyserial。\n\n请在命令行执行：\n"
                "    python -m pip install pyserial\n\n"
                "或直接双击 run.bat（会自动安装）。\n\n错误：%s" % SERIAL_IMPORT_ERROR,
                parent=self.root,
            )
            return

        port = self.port_var.get().strip()
        if not port:
            messagebox.showwarning("请选择串口", "请先选择或输入串口名称，例如 COM3。",
                                   parent=self.root)
            return

        if self._log is not None:
            self._stop_log()

        rules = self.keyword_rules
        if not rules:
            messagebox.showwarning(
                "缺少关键字",
                "请先在“曲线关键字…”中设置至少一个关键字，例如 DATA:。\n"
                "程序只会解析关键字后面的数字。",
                parent=self.root,
            )
            self._open_keyword_dialog()
            return

        baud_text = self.baud_var.get().strip()
        if baud_text == MANUAL_TEXT:
            self._manual_baud_input()
            return
        auto_baud = baud_text == AUTO_TEXT or baud_text.lower() == "auto"
        if not auto_baud:
            try:
                baud_value = int(baud_text)
                if baud_value <= 0:
                    raise ValueError
            except ValueError:
                messagebox.showwarning(
                    "波特率无效",
                    "请输入正整数波特率，或选择“自动识别”。",
                    parent=self.root,
                )
                return
        else:
            baud_value = 0

        try:
            bytesize = int(self.bytesize_var.get())
        except ValueError:
            bytesize = 8
        parity = self.parity_var.get()
        stopbits = self.stopbits_var.get()

        self.parser = DataParser(
            rules,
            max_channels=MAX_CHANNELS,
            idle_flush=0.30,
        )
        self._decoder = self._make_decoder()

        # 新会话：清空上一会话的显示和曲线，日志文件仍保留
        self.raw_view.clear()
        self._apply_plot_config(rules)
        self.plot.clear()
        self.plot.reset_view()
        # 保留用户自己设的标题，只清掉导入时留下的临时标题
        self.plot.set_title(self.plot.user_title)
        self._imported_log_path = None
        self.recording = False
        self.plot_paused = False
        self._plot_dirty = False
        self._session_rx = 0
        self._frame_count = 0
        self._rate = 0.0
        self._rate_sample_rx = 0
        self._rate_sample_time = time.monotonic()
        self._pending_error = None
        self._log_error = None
        self._last_log_snapshot = None
        self._scan_text = ""
        self._active_port = port
        self._active_baud = None
        self._auto_used = auto_baud
        self._demo_mode = port == DEMO_PORT
        self._had_session = True
        self._token = object()
        token = self._token

        self._set_state("opening")
        self._rate_sample_time = time.monotonic()
        self._last_status_update = 0.0

        def on_data(data: bytes, t: object = token) -> None:
            if t is not self._token:
                return
            # 记下真正读到这块数据的时间：界面 30 ms 才刷新一次，若按刷新
            # 时间打戳，一屏几十行会显示成同一时刻。
            arrived = time.time()
            # 先写日志文件（不丢原始数据），再交给界面显示。
            log_now = self._log
            if log_now is not None:
                stamper = self._log_stamper
                try:
                    log_now.write(
                        stamper.feed(data) if stamper is not None else data
                    )
                except Exception:
                    # 日志刚好在切换/关闭，忽略这一块，不影响接收显示
                    pass
            self._enqueue_rx(t, data, arrived)

        def on_event(kind: str, payload: Dict[str, object], t: object = token) -> None:
            self.events.put((kind, payload, t))

        try:
            link = SerialLink(
                port=port,
                baud=str(baud_value) if not auto_baud else "auto",
                bytesize=bytesize,
                parity=parity,
                stopbits=stopbits,
                auto_baud=auto_baud,
                keywords=[rule.keyword for rule in rules],
                dwell=float(self.cfg.get("auto_dwell_sec", 0.35)),
                on_data=on_data,
                on_event=on_event,
                rates=self.cfg.get("auto_baud_rates"),  # type: ignore[arg-type]
            )
            self.link = link
            link.start()
        except Exception as exc:
            self.link = None
            self._pending_error = "创建串口线程失败：%s" % exc
            self._finalize_session(token, from_error=True)
            return

        self._save_config()
        self._refresh_status()

    def _start_recording(self) -> None:
        if self.state != "open":
            messagebox.showinfo(
                "请先打开串口", "连接串口后才能开始绘图。", parent=self.root
            )
            return
        if self.recording:
            return
        if not self.keyword_rules:
            messagebox.showwarning(
                "缺少关键字", "请先设置曲线关键字。", parent=self.root
            )
            return
        self.recording = True
        self.plot_paused = False
        self._rx_dropped = 0
        self._ntc_skipped = 0
        while True:
            try:
                self.rx_queue.get_nowait()
            except queue.Empty:
                break
        self.plot.clear()
        self.plot.reset_view()
        # 保留用户自己设的标题，只清掉导入时留下的临时标题
        self.plot.set_title(self.plot.user_title)
        self._apply_plot_config()
        self._imported_log_path = None
        # log 框保留开始前的历史内容（方便对照“开始”前后的数据），
        # 提醒框同理；只清绘图区。
        self._clear_exp_box()
        self._decoder = self._make_decoder()
        self.parser.set_rules(self.keyword_rules, reset=True)
        self._latest.clear()
        self._plot_dirty = False
        self._session_rx = 0
        self._frame_count = 0
        self._rate = 0.0
        self._rate_sample_rx = 0
        self._rate_sample_time = time.monotonic()
        self._last_log_snapshot = None
        # 每次“开始”都另起一个日志文件，方便按会话分档；打开串口时
        # （未点开始）写的那份日志先结束掉。
        if self._log is not None:
            self._restart_log()
        else:
            self._ensure_log()
        self._update_record_buttons()
        self._refresh_status()
        self._refresh_log_status()

    def _toggle_plot_pause(self) -> None:
        if not self.recording:
            return
        self.plot_paused = not self.plot_paused
        if not self.plot_paused:
            # 暂停期间仍继续收帧，恢复时一次性画出完整曲线。
            self._plot_dirty = True
            self.plot.render()
            self._plot_dirty = False
        self._update_record_buttons()
        self._refresh_status()
        self._set_status_note(
            "绘图已暂停，数据仍会写入日志；点“继续”恢复绘制"
            if self.plot_paused
            else "绘图已恢复",
            3.0,
        )

    def _auto_save_plot(self) -> str:
        now = datetime.now()
        folder = archive_month_dir(self._log_dir(), now)
        os.makedirs(folder, exist_ok=True)
        port = "".join(
            char if char.isalnum() or char in "-_" else "_"
            for char in (self._active_port or "SERIAL")
        ).strip("_") or "SERIAL"
        base = "plot_%s_%s" % (
            port, now.strftime("%Y%m%d_%H%M%S")
        )
        path = os.path.join(folder, base + ".png")
        suffix = 2
        while os.path.exists(path):
            path = os.path.join(folder, "%s_%d.png" % (base, suffix))
            suffix += 1
        self.plot.save_png(path)
        return path

    def _end_recording(self, silent: bool = False) -> None:
        if not self.recording:
            return
        self.plot_paused = False
        plot_path = None
        if self.plot.total_points > 0:
            try:
                # 暂停期间可能还没重绘，结束前先画出完整曲线再保存。
                self.plot.render()
                self._plot_dirty = False
                plot_path = self._auto_save_plot()
            except Exception as exc:
                if not silent:
                    messagebox.showwarning(
                        "保存图表失败", "无法自动保存曲线图：%s" % exc,
                        parent=self.root,
                    )
        # 默认日志一直在写（打开串口到关闭串口），结束绘图只是存图，
        # 不中断日志；只有关掉“未绘图时也保存日志”才在这里停日志。
        keep_logging = bool(self.cfg.get("log_always", True))
        if not keep_logging:
            self._stop_log()
        self.recording = False
        self._update_record_buttons()
        self._refresh_log_status()
        self._refresh_status()
        if not silent:
            tail = "日志继续保存" if keep_logging else "下次“开始”会新建日志"
            if plot_path:
                self._set_status_note(
                    "绘图已结束，图片：%s；%s"
                    % (_short_path(plot_path, 80), tail),
                    8.0,
                )
            else:
                self._set_status_note("绘图已结束；%s" % tail)

    def _reset_plot_view(self) -> None:
        self.plot.reset_view()
        self._set_status_note("曲线视图已恢复默认范围", 3.0)

    def _install_file_drop(self) -> None:
        """给绘图区和 log 文本框安装 Windows 文件拖放。"""
        if self._closing_app or self._drop_target is not None:
            return
        targets: List[object] = [self.plot, self.raw_view]
        text = getattr(self.raw_view, "text", None)
        if text is not None:
            targets.append(text)
        self._drop_target = FileDropTarget(targets, self._schedule_dropped_file)
        if not self._drop_target.install():
            self._drop_target = None

    def _schedule_dropped_file(self, path: str) -> None:
        # 这个函数可能由资源管理器的窗口过程在线程 A 调用。
        # 只写入线程安全队列，绝不能在这里调用 Tk（否则会卡死）。
        if self._closing_app:
            return
        self._dropped_paths.put(path)

    def _drain_dropped_files(self) -> None:
        """在 Tk 主线程中处理拖入的文件。"""
        try:
            path = self._dropped_paths.get_nowait()
        except queue.Empty:
            return
        self._handle_dropped_file(path)

    def _handle_dropped_file(self, path: str) -> None:
        if self._closing_app:
            return
        if self.recording:
            self._set_status_note("正在绘图，请先结束当前记录再导入日志", 6.0)
            return
        if self._importing:
            return
        if not os.path.isfile(path):
            self._set_status_note("拖入的不是文件，请拖入 .txt 日志文件", 6.0)
            return
        self._import_log_path(path)

    def _refresh_imported_log(self, path: str) -> None:
        """关键字变化后，用同一份已导入日志按新规则重新生成曲线。"""
        if (
            not self._imported_log_path
            or self.recording
            or self._importing
            or self._closing_app
        ):
            return
        if os.path.normcase(os.path.abspath(path)) != os.path.normcase(
            os.path.abspath(self._imported_log_path)
        ):
            return
        if not os.path.isfile(path):
            self._set_status_note("导入的日志文件已不存在，无法自动刷新", 6.0)
            return
        self._set_status_note("关键字已更新，正在按新规则刷新导入日志…", 3.0)
        self._import_log_path(path, reveal=False)

    def _import_log(self) -> None:
        if self.recording:
            messagebox.showinfo(
                "正在绘图", "请先点击“结束”再导入日志。", parent=self.root
            )
            return
        if self._importing:
            return
        path = filedialog.askopenfilename(
            parent=self.root,
            title="导入日志生成曲线",
            filetypes=[
                ("文本文件 (*.txt)", "*.txt"),
                ("日志（含旧版 .log）", "*.txt *.log"),
                ("所有文件", "*.*"),
            ],
        )
        if not path:
            return
        self._import_log_path(path)

    def _import_stride(self, sample: bytes, size: int) -> int:
        """按开头样本估算整份日志的帧数，决定导入时的抽稀步长。

        日志很大（几十 MB）时，如果全量塞进 deque，超过点数上限后
        前半段会被挤掉，看起来就像“只有后半段有曲线”。这里先估算总帧数，
        再等步长抽稀，点数有界且覆盖整段时间。
        """
        if not sample or size <= len(sample):
            return 1
        probe = DataParser(
            self.keyword_rules,
            max_channels=MAX_CHANNELS,
            idle_flush=0.30,
            use_line_timestamps=True,
            time_base=0.0,
            relaxed=True,
        )
        sample_frames = len(probe.feed(sample))
        if not sample_frames:
            return 1
        expected = int(sample_frames * (float(size) / float(len(sample))))
        return import_stride(expected, IMPORT_MAX_PLOT_POINTS)

    def _import_log_path(self, path: str, reveal: bool = True) -> None:
        """读取日志：同时显示到 log框、生成曲线并填充提醒框。

        日志行首若带时间戳，就用这些时间戳做 X 轴；否则按帧序号自动
        生成 20ms 间隔的时间轴，保证曲线不是一条竖线。
        """
        if self.recording or self._importing or not path:
            return
        self._importing = True
        self._update_record_buttons()
        self._set_status_note(
            "正在导入日志：%s" % os.path.basename(path), 60
        )
        self.raw_view.end_replay()
        old_max_points = self.plot.max_points
        # 导入期间定期跑一次事件循环，避免大日志把窗口卡成“未响应”。
        ui_deadline = time.monotonic() + IMPORT_UI_INTERVAL
        try:
            # 导入时临时放大上限，防止大日志把前半段挤出 deque。
            self.plot.set_max_points(
                max(old_max_points, IMPORT_MAX_PLOT_POINTS),
                downsample=False,
            )
            size = os.path.getsize(path)
            with open(path, "rb") as sample_handle:
                sample = sample_handle.read(256 * 1024)
            has_timestamps = detect_log_timestamps(sample)
            parser = DataParser(
                self.keyword_rules,
                max_channels=MAX_CHANNELS,
                idle_flush=0.30,
                use_line_timestamps=True,
                time_base=0.0,
                relaxed=True,
            )
            self.plot.clear()
            self.plot.reset_view()
            self.plot.set_title(
            "导入：%s" % os.path.basename(path), remember=False
        )
            self._apply_plot_config()
            self.raw_view.clear()
            self._qi_reset_state()
            self._clear_exp_box()
            # 自动刷新时不要打断折叠状态；只有用户主动导入才展开绘图框。
            if reveal and self._plot_collapsed:
                self._expand_plot()
                self.root.update_idletasks()

            decoder = self._make_decoder()
            # 原始日志没有时间戳时，回放时间从文件修改时间往前估算，
            # 让最后一行大致落在文件保存时刻附近。
            duration = max(1.0, (size / 32.0) * IMPORT_FRAME_INTERVAL)
            replay_start = datetime.fromtimestamp(
                os.path.getmtime(path)
            ) - timedelta(seconds=duration)
            self.raw_view.begin_replay(
                replay_start,
                IMPORT_FRAME_INTERVAL,
                prepend_timestamps=not has_timestamps,
            )
            self._import_exp_clock = replay_start
            self._import_exp_last_dt = None

            frame_count = 0
            point_count = 0
            processed = 0
            keyword_hits = {}
            stride = self._import_stride(sample, size)
            frame_index = 0
            with open(path, "rb") as handle:
                while True:
                    chunk = handle.read(256 * 1024)
                    if not chunk:
                        break
                    frames = parser.feed(chunk)
                    if frames:
                        for frame in frames:
                            keyword_hits[frame.keyword] = (
                                keyword_hits.get(frame.keyword, 0) + 1
                            )
                        frame_count += len(frames)
                        if stride > 1:
                            selected = [
                                frame
                                for offset, frame in enumerate(frames)
                                if (frame_index + offset) % stride == 0
                            ]
                        else:
                            selected = frames
                        frame_index += len(frames)
                        if selected:
                            point_count += self.plot.append_frames(
                                self._convert_frames(selected)
                            )
                            if (
                                self.plot.total_points
                                >= IMPORT_MAX_PLOT_POINTS
                            ):
                                # 估算偏小时的兜底：抽稀一半再继续，
                                # 保证内存有界，首段也不会被挤掉。
                                self.plot.set_max_points(
                                    max(2000, IMPORT_MAX_PLOT_POINTS // 2),
                                    downsample=True,
                                )
                                self.plot.set_max_points(
                                    IMPORT_MAX_PLOT_POINTS, downsample=False
                                )
                    text = decoder.decode(chunk)
                    if text:
                        self.raw_view.append(
                            self._qi_display(text),
                            self._keyword_color_map(),
                            self.alert_keywords,
                            follow=False,
                        )
                        self._feed_exp_lines(
                            text, use_line_timestamps=has_timestamps
                        )
                    processed += len(chunk)
                    # 导入大日志时不要“假死”：定期让窗口重绘并处理输入，
                    # 用户仍能拖动窗口/看进度，关闭窗口也能及时退出。
                    if time.monotonic() >= ui_deadline:
                        self.raw_view.follow()
                        self._set_status_note(
                            "正在导入：%s / %s"
                            % (fmt_bytes(processed), fmt_bytes(size)),
                            60,
                        )
                        self.root.update()
                        if self._closing_app:
                            return
                        ui_deadline = time.monotonic() + IMPORT_UI_INTERVAL

            frames = parser.flush_if_idle(now=time.monotonic() + 10)
            if frames:
                for frame in frames:
                    keyword_hits[frame.keyword] = (
                        keyword_hits.get(frame.keyword, 0) + 1
                    )
                frame_count += len(frames)
                point_count += self.plot.append_frames(
                    self._convert_frames(frames)
                )
            tail = decoder.decode(bytes(), final=True)
            if tail:
                self.raw_view.append(
                    self._qi_display(tail),
                    self._keyword_color_map(),
                    self.alert_keywords,
                )
                self._feed_exp_lines(
                    tail, use_line_timestamps=has_timestamps
                )
            self._flush_qi_buffer(force=True)
            # 最后一条没有换行的提醒也要显示
            if self._exp_line_buffer:
                line = self._exp_line_buffer
                self._exp_line_buffer = ""
                if self._is_alert_line(line):
                    stamp = None
                    stamp_in_text = False
                    if has_timestamps:
                        stamped = parse_line_time(
                            line, last_time=self._import_exp_last_dt
                        )
                        if stamped is not None:
                            self._import_exp_last_dt = stamped
                            stamp = stamped
                            stamp_in_text = True
                        elif self._import_exp_last_dt is not None:
                            self._import_exp_last_dt += timedelta(
                                seconds=IMPORT_FRAME_INTERVAL
                            )
                            stamp = self._import_exp_last_dt
                    elif self._import_exp_clock is not None:
                        stamp = self._import_exp_clock
                        self._import_exp_clock += timedelta(
                            seconds=IMPORT_FRAME_INTERVAL
                        )
                    self._append_exp_line(
                        line, stamp, prefix_stamp=not stamp_in_text
                    )

            if has_timestamps and parser.first_line_time is not None:
                self.plot.set_wall_clock_origin(parser.first_line_time)

            self._frame_count = frame_count
            self._plot_dirty = False
            # 缩回配置点数，但用等间隔抽样覆盖整段导入时间。
            self.plot.set_max_points(old_max_points, downsample=True)
            self.plot.render()
            self._imported_log_path = path
            # 导入后提示哪些关键字一帧都没匹配上，方便直接看出是哪条规则失效，
            # 而不是只看到“曲线只有一半”。
            missing = [
                rule.keyword
                for rule in self.keyword_rules
                if not keyword_hits.get(rule.keyword)
            ]
            if frame_count:
                note = (
                    "已导入 %s：%d 帧 / %d 个数据点，内容已显示在 log框，"
                    "关键字变化后会自动刷新"
                    % (os.path.basename(path), frame_count, point_count)
                )
                if missing:
                    note += "；未匹配到数据的关键字：%s" % "、".join(missing)
                self._set_status_note(note, 10.0)
            else:
                note = "日志已显示在 log框，但没有匹配当前关键字的完整数据帧"
                if self.keyword_rules:
                    note += "（当前关键字：%s）" % "、".join(
                        rule.keyword for rule in self.keyword_rules
                    )
                self._set_status_note(note, 8.0)
        except Exception as exc:
            messagebox.showerror(
                "导入失败", "无法导入日志：%s" % exc, parent=self.root
            )
        finally:
            self.raw_view.end_replay()
            self._import_exp_clock = None
            self._import_exp_last_dt = None
            if self.plot.max_points != old_max_points:
                self.plot.set_max_points(old_max_points, downsample=True)
            self._importing = False
            self._update_record_buttons()
            self._refresh_status()

    def _update_record_buttons(self) -> None:
        if not hasattr(self, "start_btn"):
            return
        can_start = self.state == "open" and not self.recording
        self.start_btn.configure(state="normal" if can_start else "disabled")
        self.pause_btn.configure(
            state="normal" if self.recording else "disabled",
            text="继续" if self.plot_paused else "暂停",
        )
        self.end_btn.configure(
            state="normal" if self.recording else "disabled"
        )
        can_import = (
            not self.recording
            and not self._importing
            and self.state not in ("opening", "scanning", "closing")
        )
        if hasattr(self, "import_btn"):
            self.import_btn.configure(state="normal" if can_import else "disabled")
        if self.state == "open":
            if self.recording and self.plot_paused:
                self.pill.configure(
                    text="● 已暂停", bg=theme.WARN_SOFT, fg=theme.WARN
                )
            elif self.recording:
                self.pill.configure(
                    text="● 绘图中", bg=theme.OK_SOFT, fg=theme.OK
                )
            else:
                self.pill.configure(
                    text="● 已连接", bg=theme.OK_SOFT, fg=theme.OK
                )

    def _request_close(self) -> None:
        if self.recording:
            self._end_recording(silent=True)
        if self.link is None:
            self._set_state("closed")
            return
        self._set_state("closing")
        self.link.stop()

    def _finalize_session(self, token: object, from_error: bool = False) -> None:
        if token is not self._token:
            return
        if self.recording:
            self._end_recording(silent=True)
        link = self.link
        self.link = None
        if link is not None:
            link.stop()
            try:
                link.join(1.0)
            except Exception:
                pass

        self._stop_log()

        self._token = None
        self._active_baud = None
        self._auto_used = False
        self._demo_mode = False
        self.recording = False
        self.plot_paused = False
        self._scan_text = ""
        self._rate = 0.0
        self._set_state("closed")
        self._refresh_log_status()
        self._save_config()

        error = self._pending_error
        self._pending_error = None
        self._refresh_status()
        if error:
            def show_error(msg: str = error) -> None:
                if not self._closing_app:
                    messagebox.showerror("串口错误", msg, parent=self.root)

            self.root.after(30, show_error)

    # ------------------------------------------------------------------
    # 串口事件
    # ------------------------------------------------------------------
    def _drain_events(self) -> None:
        while True:
            try:
                kind, payload, token = self.events.get_nowait()
            except queue.Empty:
                return
            if token is not self._token:
                continue
            self._handle_event(kind, payload)

    def _handle_event(self, kind: str, payload: Dict[str, object]) -> None:
        if kind == "scan":
            self._scan_text = "自动识别：%s bps（%s/%s），请稍候…" % (
                payload.get("baud", "?"),
                payload.get("index", "?"),
                payload.get("total", "?"),
            )
            if self.state != "scanning":
                self._set_state("scanning")
            else:
                self._refresh_status()
        elif kind == "detected":
            self._active_baud = int(payload.get("baud", 0) or 0)
            self._scan_text = "已识别 %s bps，正在打开数据流…" % self._active_baud
            if self.state == "scanning":
                self._refresh_status()
        elif kind == "opened":
            self._active_baud = int(payload.get("baud", 0) or 0)
            self._auto_used = bool(payload.get("auto", False))
            self._demo_mode = bool(payload.get("demo", False))
            if self._auto_used and self._active_baud:
                # 识别成功后固定为本次识别出的波特率，下次默认使用
                self.baud_var.set(str(self._active_baud))
                self.cfg["baud"] = str(self._active_baud)
            self._set_state("open")
            # 默认打开串口就开始保存日志，不需要先点“开始”绘图。
            if bool(self.cfg.get("log_always", True)):
                self._ensure_log()
            self._refresh_log_status()
            self._save_config()
        elif kind == "error":
            self._pending_error = str(payload.get("message", "未知串口错误"))
            if self.state in ("open", "opening", "scanning"):
                self._set_state("closing")
            if self.link is not None:
                self.link.stop()
        elif kind == "closed":
            self._finalize_session(self._token, from_error=True)
        elif kind == "log_error":
            self._log_error = str(payload.get("message", "日志写入失败"))
            self._refresh_status()
            messagebox.showwarning(
                "日志写入失败",
                self._log_error + "\n\n串口接收和曲线仍会继续，"
                "建议检查磁盘空间/目录权限。",
                parent=self.root,
            )

    # ------------------------------------------------------------------
    # 数据泵
    # ------------------------------------------------------------------
    def _pump(self) -> None:
        self._pump_id = None
        started = time.monotonic()
        try:
            self._drain_dropped_files()
            self._drain_events()
            self._drain_data()
            self._flush_idle_parser()
            self._flush_exp_idle()
            now = time.monotonic()
            # 自动滚屏单独限速：see() 会强制排版，不能每块数据都调一次。
            if (
                self.raw_view.follow_pending
                and now - self._last_follow >= RAW_FOLLOW_INTERVAL
            ):
                self.raw_view.follow()
                self._last_follow = now
            if not self._sash_placed:
                self._place_sash()
            if (
                self._plot_dirty
                and not self._plot_collapsed
                and not self.plot_paused
                and now - self._last_plot_render >= 0.06
            ):
                self.plot.render()
                self._plot_dirty = False
                self._last_plot_render = now
            if now - self._last_status_update >= 0.35:
                self._update_rate(now)
                self._refresh_status()
                self._refresh_log_status()
                self._last_status_update = now
            if (
                self._realtime_window is not None
                and now - self._last_realtime_update >= 0.2
            ):
                try:
                    self._realtime_window.set_values(self._latest)
                except tk.TclError:
                    self._realtime_window = None
                self._last_realtime_update = now
            elapsed = time.monotonic() - started
            if elapsed >= STALL_WARN_SECONDS:
                self._log_stall(elapsed)
        except Exception as exc:
            # 不让一次偶发异常终止界面刷新
            self.status_var.set("内部异常：%s" % exc)
            self.status_label.configure(fg=theme.ERROR)
        finally:
            if not self._closing_app:
                self._pump_id = self.root.after(30, self._pump)

    def _log_stall(self, elapsed: float) -> None:
        """界面卡了一下：记一条现场信息，便于事后定位。

        只写 ``stall.log``（不是会轮转的数据日志），内容很轻。
        """
        try:
            directory = self._log_dir()
            os.makedirs(directory, exist_ok=True)
            path = os.path.join(directory, "stall.log")
            line = "%s 界面刷新耗时 %.2fs  队列=%d块/%dB 显示=%d字 曲线点=%d 丢弃=%dB\n" % (
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                elapsed,
                self.rx_queue.qsize(),
                sum(len(item[-1]) for item in list(self.rx_queue.queue)),
                self.raw_view.chars,
                self.plot.total_points,
                self._rx_dropped,
            )
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(line)
        except Exception:
            pass

    def _enqueue_rx(
        self, token: object, data: bytes, arrived: Optional[float] = None
    ) -> None:
        """把串口数据块放进显示队列（队列有上限，满了丢最旧的）。

        ``arrived`` 是串口线程读到这块数据的时间，用来给 log框逐行打时间戳。

        界面来不及显示时不能让队列无限增长，否则内存越堆越多、界面越来
        越僵，用户看到的就是“突然卡死”。数据此时已经写进日志文件，丢掉
        的只是屏幕上的即时显示，状态栏会提示跳过了多少。
        """
        entry = (
            token,
            time.time() if arrived is None else float(arrived),
            data,
        )
        try:
            self.rx_queue.put_nowait(entry)
            return
        except queue.Full:
            pass
        try:
            old = self.rx_queue.get_nowait()
        except queue.Empty:
            old = None
        if old is not None:
            self._rx_dropped += len(old[-1])
        try:
            self.rx_queue.put_nowait(entry)
        except queue.Full:
            self._rx_dropped += len(data)

    def _drain_data(self) -> None:
        chunks: List[Tuple[float, bytes]] = []
        total = 0
        taken = 0
        while (
            taken < RX_MAX_CHUNKS_PER_TICK
            and total < RX_MAX_BYTES_PER_TICK
        ):
            try:
                entry = self.rx_queue.get_nowait()
            except queue.Empty:
                break
            taken += 1
            if entry[0] is not self._token:
                continue
            arrived = entry[1] if len(entry) > 2 else 0.0
            chunks.append((float(arrived or 0.0), entry[-1]))
            total += len(entry[-1])
        if not chunks:
            return

        # 逐块解码，同时记住“这块数据结束在文本的哪个位置、什么时候到的”，
        # 供 log框按行取时间戳；否则一屏几十行会显示成同一毫秒。
        pieces: List[str] = []
        marks: List[Tuple[int, float]] = []
        processed = 0
        fallback = time.time()
        for arrived, chunk in chunks:
            try:
                piece = self._decoder.decode(chunk)
            except Exception:
                self._decoder = self._make_decoder()
                piece = chunk.decode("latin-1", "backslashreplace")
            if not piece:
                continue
            pieces.append(piece)
            processed += len(piece)
            marks.append((processed, arrived if arrived > 0 else fallback))

        data = b"".join(chunk for _arrived, chunk in chunks)
        self._session_rx += len(data)
        frames = self.parser.feed(data)
        if frames:
            self._accept_frames(frames)
        text = "".join(pieces)
        if text:
            self._feed_exp_lines(text)
            # QI 解析开启时按行补中文注释；原始文本仍原样显示
            display = self._qi_display(text)
            # log 框始终接收数据；是否自动滚到底由“自动滚屏”控制。
            # follow=False：滚动交给 _pump 按 80ms 限速统一处理。
            if display:
                self.raw_view.append(
                    display,
                    self._keyword_color_map(),
                    self.alert_keywords,
                    follow=False,
                    arrival_marks=marks,
                )

    def _flush_idle_parser(self) -> None:
        frames = self.parser.flush_if_idle()
        if frames:
            self._accept_frames(frames)
        # 设备最后一行没有换行时，空闲 80ms 后也显示出来
        self._flush_qi_buffer()

    def _accept_frames(self, frames: List[object]) -> None:
        if not self.recording:
            return
        # 即使绘图暂停，也继续收帧和写入日志；_pump 只是不重绘。
        converted = self._convert_frames(frames)
        self.plot.append_frames(converted)
        # frame.timestamp 是相对时间（互斥量计时），这里记的是收到数据的墙上时间
        arrived = time.time()
        for frame in converted:
            if not frame.values:
                continue
            self._latest[frame.keyword] = (float(frame.values[0]), arrived)
        self._frame_count += len(frames)
        self._plot_dirty = True

    # ------------------------------------------------------------------
    # NTC 关键字换算（采样电压 mV → 温度 ℃）
    # ------------------------------------------------------------------
    def _ntc_settings(self) -> Optional[ntc_keyword.Settings]:
        """返回 (关键字, Rup, Vref, R25, B)；未启用或参数无效时返回 None。"""
        return ntc_keyword.settings_from_config(self.cfg)

    def _convert_frames(self, frames: List[Frame]) -> List[Frame]:
        """把 NTC 关键字对应的采样电压换成温度，其余帧原样返回。"""
        converted, skipped = ntc_keyword.convert_frames(
            frames, self._ntc_settings()
        )
        self._ntc_skipped += skipped
        return converted  # type: ignore[return-value]

    def _ntc_curve_label(self, keyword: str) -> str:
        return ntc_keyword.curve_label(
            self._ntc_settings(),
            keyword,
            str(self.cfg.get("ntc_label") or ""),
        )

    # ------------------------------------------------------------------
    # 控件回调
    # ------------------------------------------------------------------
    def _update_keyword_summary(self) -> None:
        self.keyword_summary_var.set(_rules_summary(self.keyword_rules))

    def _open_keyword_dialog(self) -> None:
        KeywordDialog(
            self.root,
            list(self.keyword_rules),
            self._apply_keyword_rules,
            get_log_text=lambda: self.raw_view.text.get("1.0", "end-1c"),
            copy_log=self.raw_view.copy_all,
        )

    def _open_ntc_dialog(self) -> None:
        NtcDialog(
            self.root,
            settings={
                "enabled": bool(self.cfg.get("ntc_enabled", False)),
                "keyword": str(self.cfg.get("ntc_keyword", "")),
                "label": str(self.cfg.get("ntc_label", "NTC 温度")),
                "axis": str(self.cfg.get("ntc_axis", "left")),
                "r_up_k": self.cfg.get("ntc_r_up_k", 10.0),
                "v_ref": self.cfg.get("ntc_v_ref", 3.3),
                "r25_k": self.cfg.get("ntc_r25_k", 10.0),
                "b_k": self.cfg.get("ntc_b_k", 3950.0),
            },
            on_apply=self._apply_ntc_settings,
        )

    def _apply_ntc_settings(self, settings: Dict[str, object]) -> None:
        """把 NTC 弹窗的设置落到配置、关键字规则和曲线上。"""
        keyword = str(settings.get("keyword") or "").strip()
        axis = "right" if str(settings.get("axis")) == "right" else "left"
        self.cfg["ntc_enabled"] = bool(settings.get("enabled"))
        self.cfg["ntc_keyword"] = keyword
        self.cfg["ntc_label"] = (
            str(settings.get("label") or "").strip() or "NTC 温度"
        )
        self.cfg["ntc_axis"] = axis
        for key in ("ntc_r_up_k", "ntc_v_ref", "ntc_r25_k", "ntc_b_k"):
            source = key[len("ntc_"):]
            try:
                self.cfg[key] = float(settings.get(source))  # type: ignore[arg-type]
            except (KeyError, TypeError, ValueError):
                continue

        old_signature = tuple(
            (rule.keyword, rule.start_channel, rule.channels)
            for rule in self.keyword_rules
        )
        rules = list(self.keyword_rules)
        if keyword:
            existing = next(
                (
                    rule
                    for rule in rules
                    if rule.keyword.lower() == keyword.lower()
                ),
                None,
            )
            if existing is None:
                rules.append(
                    KeywordRule(
                        keyword, 1, MAX_CHANNELS, axis=axis, visible=True
                    )
                )
            elif existing.axis != axis:
                index = rules.index(existing)
                rules[index] = KeywordRule(
                    existing.keyword,
                    existing.start_channel,
                    existing.channels,
                    axis=axis,
                    color=existing.color,
                    visible=existing.visible,
                )
        new_signature = tuple(
            (rule.keyword, rule.start_channel, rule.channels) for rule in rules
        )
        self._save_config()
        self._apply_keyword_rules(rules)
        self._apply_plot_config()
        # 关键字集合没变时 _apply_keyword_rules 不会重刷导入的曲线，
        # 但换算参数变了也要按新参数重算一遍。
        path = self._imported_log_path
        if (
            path
            and old_signature == new_signature
            and not self.recording
            and not self._importing
        ):
            self.root.after_idle(lambda: self._refresh_imported_log(path))
        if self.cfg["ntc_enabled"] and keyword:
            self._set_status_note(
                "NTC：%s 的采样电压将换算成温度（%s）"
                % (keyword, self.cfg["ntc_label"]),
                6,
            )
        else:
            self._set_status_note("NTC 换算已关闭，曲线上显示原始数值", 6)
        self._refresh_status()

    # ------------------------------------------------------------------
    # QI 无线充电协议解析
    # ------------------------------------------------------------------
    def _qi_settings(self) -> Tuple[bool, str, str, str, bool]:
        return (
            bool(self.cfg.get("qi_enabled", False)),
            str(self.cfg.get("qi_ask_tag", "ASK") or "").strip(),
            str(self.cfg.get("qi_fsk_tag", "FSK") or "").strip(),
            str(self.cfg.get("qi_default_dir", "auto") or "auto"),
            bool(self.cfg.get("qi_ignore_first", False)),
        )

    def _qi_button_text(self) -> str:
        enabled = bool(self.cfg.get("qi_enabled", False))
        return "QI 解析：开" if enabled else "QI 解析：关"

    def _qi_reset_state(self) -> None:
        """清空跨块缓冲，并重新应用“忽略首条报文”。"""
        self._qi_buffer = ""
        self._qi_pending = None
        self._qi_skip_first = bool(self.cfg.get("qi_ignore_first", False))

    def _toggle_qi(self) -> None:
        enabled, ask_tag, fsk_tag, direction, ignore_first = self._qi_settings()
        if not enabled and not ask_tag and not fsk_tag:
            # 还没配置标识符，先让用户填
            self._open_qi_dialog()
            return
        self._apply_qi_settings(
            not enabled, ask_tag, fsk_tag, direction, ignore_first
        )

    def _open_qi_dialog(self) -> None:
        enabled, ask_tag, fsk_tag, direction, ignore_first = self._qi_settings()
        QiDialog(
            self.root,
            settings={
                "enabled": enabled,
                "ask_tag": ask_tag,
                "fsk_tag": fsk_tag,
                "default_dir": direction,
                "ignore_first": ignore_first,
            },
            on_apply=self._apply_qi_settings,
        )

    def _open_qi_report(self, path: Optional[str] = None) -> None:
        """打开日志解析结果窗口（文件或当前 log 框）。"""
        _enabled, ask_tag, fsk_tag, direction, ignore_first = self._qi_settings()
        QiReportDialog(
            self.root,
            ask_tag=ask_tag or qi_protocol.DEFAULT_ASK_TAG,
            fsk_tag=fsk_tag or qi_protocol.DEFAULT_FSK_TAG,
            default_dir=direction,
            ignore_first=ignore_first,
            get_current_text=lambda: self.raw_view.text.get("1.0", "end-1c"),
            initial_path=path,
        )

    def _apply_qi_settings(
        self,
        enabled: bool,
        ask_tag: str,
        fsk_tag: str,
        default_dir: str,
        ignore_first: bool = False,
    ) -> None:
        self.cfg["qi_enabled"] = bool(enabled)
        self.cfg["qi_ask_tag"] = str(ask_tag or "").strip()
        self.cfg["qi_fsk_tag"] = str(fsk_tag or "").strip()
        self.cfg["qi_default_dir"] = (
            default_dir if default_dir in ("ask", "fsk") else "auto"
        )
        self.cfg["qi_ignore_first"] = bool(ignore_first)
        self._qi_reset_state()
        if not enabled:
            self._qi_skip_first = False
        if self.qi_toggle_btn is not None:
            self.qi_toggle_btn.configure(
                text=self._qi_button_text(),
                variant="primary" if enabled else "ghost",
            )
        self._save_config()
        if enabled:
            self._set_status_note(
                "QI 协议解析已开启：log 框会在报文下一行显示中文含义", 6
            )
        else:
            self._set_status_note("QI 协议解析已关闭", 4)

    @staticmethod
    def _qi_line_end(buffer: str) -> int:
        """返回 buffer 中第一条完整行的结束位置（含换行符），没有则 -1。"""
        for index, char in enumerate(buffer):
            if char == "\n":
                return index + 1
            if char == "\r":
                if index + 1 >= len(buffer):
                    # 可能是被数据块截断的 CRLF，等下一块再判断
                    return -1
                if buffer[index + 1] == "\n":
                    return index + 2
                return index + 1
        return -1

    def _qi_notes(
        self, line: str, ask_tag: str, fsk_tag: str, direction: str
    ) -> List[str]:
        try:
            analysis = qi_protocol.annotate_line(
                line, ask_tag, fsk_tag, pending_dir=self._qi_pending
            )
        except Exception:
            return []
        if self._qi_skip_first and analysis.data:
            # 抓包起始可能是半包/干扰：按用户选择丢掉第一条能识别的报文
            self._qi_skip_first = False
            self._qi_pending = None
            return ["  └ 已忽略首条报文（忽略首条报文选项）\n"]
        if analysis.pending:
            # 只有标识符没有数据：记住方向，下一行只有十六进制时使用
            self._qi_pending = analysis.pending
        elif analysis.data:
            self._qi_pending = None
        if not analysis.notes:
            return []
        return ["  └ %s\n" % note for note in analysis.notes]

    def _qi_display(self, text: str) -> str:
        """按行切分收到的文本，给 Qi 报文补中文注释；返回要显示的内容。"""
        enabled, ask_tag, fsk_tag, direction, _ignore = self._qi_settings()
        if not enabled:
            if not self._qi_buffer:
                return text
            head = self._qi_buffer
            self._qi_buffer = ""
            return head + text
        self._qi_buffer += text
        self._qi_last_data = time.monotonic()
        pieces: List[str] = []
        while True:
            end = self._qi_line_end(self._qi_buffer)
            if end <= 0:
                break
            line = self._qi_buffer[:end]
            self._qi_buffer = self._qi_buffer[end:]
            pieces.append(line)
            pieces.extend(self._qi_notes(line, ask_tag, fsk_tag, direction))
        if len(self._qi_buffer) > 65536:
            pieces.append(self._qi_buffer)
            self._qi_buffer = ""
        return "".join(pieces)

    def _flush_qi_buffer(self, force: bool = False) -> None:
        """把长时间没有后续数据的半行也显示出来（例如末行没有换行）。"""
        if not self._qi_buffer:
            return
        if not force and time.monotonic() - self._qi_last_data < 0.08:
            return
        rest = self._qi_buffer
        self._qi_buffer = ""
        enabled, ask_tag, fsk_tag, direction, _ignore = self._qi_settings()
        notes: List[str] = []
        if enabled and rest.strip():
            try:
                notes = self._qi_notes(rest, ask_tag, fsk_tag, direction)
            except Exception:
                notes = []
        if notes:
            separator = "" if rest.endswith(("\r", "\n")) else "\n"
            rest = rest + separator + "".join(notes)
        self.raw_view.append(
            rest,
            self._keyword_color_map(),
            self.alert_keywords,
            follow=False,
        )

    def _apply_keyword_rules(self, rules: List[KeywordRule]) -> None:
        old_signature = tuple(
            (rule.keyword, rule.start_channel, rule.channels)
            for rule in self.keyword_rules
        )
        rules = _apply_rule_colors(
            _dedupe_rules(normalize_rules(rules, MAX_CHANNELS))
        )
        if not rules:
            return
        new_signature = tuple(
            (rule.keyword, rule.start_channel, rule.channels) for rule in rules
        )
        self.keyword_rules = rules
        self.parser.set_rules(rules, reset=True)
        self._apply_plot_config(rules)
        self.cfg["keyword_rules"] = _rules_to_config(rules)
        self.cfg["keyword"] = ",".join(rule.keyword for rule in rules)
        self.cfg["channels"] = 8
        if self._log is not None:
            self._log.update_meta(
                keyword=self.cfg["keyword"],
                keyword_rules=self.cfg["keyword_rules"],
                channels=self.cfg["channels"],
            )
        self._update_keyword_summary()
        self._save_config()
        self._refresh_status()
        if (
            old_signature != new_signature
            and self._imported_log_path
            and not self.recording
            and not self._importing
        ):
            path = self._imported_log_path
            self.root.after_idle(
                lambda: self._refresh_imported_log(path)
            )

    def _on_encoding_change(self) -> None:
        self._encoding = self.encoding_var.get()
        self._decoder = self._make_decoder()
        self._qi_reset_state()
        self.cfg["encoding"] = self._encoding
        if self._log is not None:
            self._log.update_meta(encoding=self._encoding)
        self._save_config()

    def _on_timestamp_toggle(self) -> None:
        enabled = bool(self.timestamp_var.get())
        self.cfg["timestamps"] = enabled
        if self._log is not None:
            self._log.update_meta(timestamps=enabled)
        self._save_config()

    def _make_decoder(self):
        name = ENCODINGS.get(self._encoding, "utf-8")
        try:
            decoder = codecs.getincrementaldecoder(name)
        except LookupError:
            decoder = codecs.getincrementaldecoder("utf-8")
        return decoder(errors="backslashreplace")

    def _clear_raw(self) -> None:
        self.raw_view.clear()
        self._decoder = self._make_decoder()
        self._qi_reset_state()
        self._refresh_status()

    def _on_raw_cleared(self) -> None:
        self._decoder = self._make_decoder()
        self._qi_reset_state()
        self._refresh_status()

    def _clear_plot(self) -> None:
        self.plot.clear()
        self._imported_log_path = None
        self._plot_dirty = False
        self._frame_count = 0
        self._refresh_status()

    def _build_log_meta(self, restarted: bool = False) -> Dict[str, object]:
        return {
            "tool": "%s %s" % (APP_NAME, APP_VERSION),
            "app_version": APP_VERSION,
            "port": self._active_port,
            "baud": self._active_baud,
            "requested_baud": self.baud_var.get().strip(),
            "bytesize": int(self.bytesize_var.get()),
            "parity": self.parity_var.get(),
            "stopbits": self.stopbits_var.get(),
            "keyword": ",".join(rule.keyword for rule in self.keyword_rules),
            "keyword_rules": _rules_to_config(self.keyword_rules),
            "alert_keywords": list(self.alert_keywords),
            "encoding": self.encoding_var.get(),
            "channels": 8,
            "timestamps": bool(self.timestamp_var.get()),
            "log_timestamps": bool(self.cfg.get("log_timestamps", True)),
            "mode": "demo" if self._demo_mode else "serial",
            "session_started_at": datetime.now().astimezone().isoformat(
                timespec="seconds"
            ),
            "restarted": bool(restarted),
        }

    def _start_log(self, port: str, meta: Dict[str, object]) -> None:
        token = self._token
        log = LogArchive(
            self._log_dir(),
            port,
            meta=meta,
            max_file_bytes=int(self.cfg.get("max_log_mb", 64)) * 1024 * 1024,
            on_error=lambda msg, t=token: self.events.put(
                ("log_error", {"message": msg}, t)
            ),
        )
        # 每个日志文件配一个 stamper：是否加时间戳按当前设置决定
        self._log_stamper = LineStamper(
            enabled=bool(self.cfg.get("log_timestamps", True))
        )
        log.start()
        self._log = log

    def _stop_log(self) -> None:
        """结束当前日志：先把没写完的半行加上时间戳落盘，再停线程。"""
        log = self._log
        self._log = None
        stamper = self._log_stamper
        self._log_stamper = None
        if log is None:
            return
        try:
            if stamper is not None:
                tail = stamper.flush()
                if tail:
                    log.write(tail)
            log.stop(join=True)
            self._last_log_snapshot = log.snapshot()
        except Exception:
            pass
        try:
            self._refresh_log_status()
        except tk.TclError:
            pass

    def _ensure_log(self) -> None:
        """没有在写日志就新建一个（打开串口/开始绘图/切换设置时调用）。"""
        if self._log is not None or not self._active_port:
            return
        self._start_log(self._active_port, self._build_log_meta())

    def _restart_log(self) -> None:
        if self._log is None or not self._active_port:
            return
        old = self._log
        old_stamper = self._log_stamper
        # 先把旧文件里没写完的半行补上时间戳，避免切换时丢掉半行
        if old_stamper is not None:
            try:
                tail = old_stamper.flush()
                if tail:
                    old.write(tail)
            except Exception:
                pass
        # 先启动新日志再停旧日志，避免切换瞬间漏记数据
        self._start_log(self._active_port, self._build_log_meta(restarted=True))
        if old is not None:
            old.stop(join=True)
            self._last_log_snapshot = old.snapshot()
        self._refresh_log_status()
        self._refresh_menu_toggles()

    def _on_baud_selected(self) -> None:
        if self.baud_var.get().strip() == MANUAL_TEXT:
            self._manual_baud_input()

    def _manual_baud_input(self) -> None:
        current = str(self.cfg.get("baud", "115200")).strip()
        if current in (AUTO_TEXT, MANUAL_TEXT) or not current.isdigit():
            current = "115200"
        value = simpledialog.askstring(
            "手动输入波特率",
            "请输入波特率（例如 256000、115200）：",
            initialvalue=current,
            parent=self.root,
        )
        if value is None:
            if self.baud_var.get().strip() == MANUAL_TEXT:
                self.baud_var.set("115200")
            return
        try:
            rate = int(value.strip())
            if not 50 <= rate <= 4000000:
                raise ValueError
        except ValueError:
            messagebox.showwarning(
                "波特率无效", "请输入 50~4000000 之间的整数。", parent=self.root
            )
            if self.baud_var.get().strip() == MANUAL_TEXT:
                self.baud_var.set("115200")
            return
        self.baud_var.set(str(rate))
        self.cfg["baud"] = str(rate)
        self._save_config()
        self._set_status_note("波特率已设为 %d，下次打开使用" % rate, 4.0)

    def _edit_serial_params(self) -> None:
        if self.state != "closed":
            messagebox.showinfo(
                "串口参数",
                "请先关闭串口，再修改数据位/校验/停止位。",
                parent=self.root,
            )
            return
        win = tk.Toplevel(self.root)
        win.title("串口参数")
        win.configure(bg=theme.CARD)
        win.transient(self.root)
        win.resizable(False, False)
        win.grab_set()

        frame = tk.Frame(win, bg=theme.CARD)
        frame.pack(fill=tk.BOTH, expand=True, padx=18, pady=14)
        rows = [
            ("数据位", self.bytesize_var, ["5", "6", "7", "8"]),
            ("校验位", self.parity_var, PARITY_CHOICES),
            ("停止位", self.stopbits_var, STOPBIT_CHOICES),
        ]
        for index, (label, var, values) in enumerate(rows):
            ttk.Label(frame, text=label, style="Card.TLabel").grid(
                row=index, column=0, sticky="w", pady=4
            )
            ttk.Combobox(
                frame, textvariable=var, values=values,
                width=8, state="readonly",
            ).grid(row=index, column=1, sticky="e", pady=4)

        buttons = tk.Frame(win, bg=theme.CARD)
        buttons.pack(fill=tk.X, padx=18, pady=(0, 14))
        ttk.Button(
            buttons, text="确定", style="Accent.TButton", command=win.destroy
        ).pack(side=tk.RIGHT)
        ttk.Button(
            buttons, text="取消", command=win.destroy
        ).pack(side=tk.RIGHT, padx=(0, 8))
        win.bind("<Escape>", lambda _e: win.destroy())

    def _edit_auto_rates(self) -> None:
        current = list(self.cfg.get("auto_baud_rates", []))
        text = ", ".join(str(rate) for rate in current)
        value = simpledialog.askstring(
            "自动识别波特率档位",
            "用逗号分隔自动识别时尝试的波特率（按顺序尝试）：",
            initialvalue=text,
            parent=self.root,
        )
        if value is None:
            return
        rates: List[int] = []
        for part in value.replace("，", ",").replace(" ", ",").split(","):
            part = part.strip()
            if not part:
                continue
            try:
                rate = int(part)
            except ValueError:
                continue
            if 50 <= rate <= 4000000 and rate not in rates:
                rates.append(rate)
        if not rates:
            messagebox.showwarning(
                "档位无效", "至少保留一个有效波特率。", parent=self.root
            )
            return
        self.cfg["auto_baud_rates"] = rates
        self._save_config()
        self._set_status_note(
            "自动识别档位已保存：%s" % ", ".join(str(rate) for rate in rates),
            5.0,
        )

    def _edit_alert_keywords(self) -> None:
        value = simpledialog.askstring(
            "提醒关键字",
            "用逗号分隔需要“整行红色 + 下方提醒框显示”的关键字：\n"
            "默认包含 exp:，可删除；留空表示关闭提醒。",
            initialvalue=", ".join(self.alert_keywords),
            parent=self.root,
        )
        if value is None:
            return
        keywords: List[str] = []
        for part in (
            value.replace("，", ",")
            .replace(";", ",")
            .replace("\r", ",")
            .replace("\n", ",")
            .split(",")
        ):
            keyword = part.strip()
            if keyword and keyword.lower() not in [
                existing.lower() for existing in keywords
            ]:
                keywords.append(keyword)
        self.alert_keywords = keywords
        self.cfg["alert_keywords"] = keywords
        self._save_config()
        if hasattr(self, "exp_hint_var"):
            if keywords:
                self.exp_hint_var.set("红色提醒：%s" % ", ".join(keywords))
            else:
                self.exp_hint_var.set("提醒已关闭")
        self._set_status_note(
            "提醒关键字：%s" % (", ".join(keywords) if keywords else "已关闭"),
            5.0,
        )

    def _choose_log_dir(self) -> None:
        current = self._log_dir()
        chosen = filedialog.askdirectory(
            parent=self.root,
            title="选择日志保存目录",
            initialdir=current if os.path.isdir(current) else APP_DIR,
        )
        if not chosen:
            return
        chosen = os.path.abspath(chosen)
        if chosen == os.path.abspath(current):
            return
        self.cfg["log_dir"] = chosen
        self._save_config()
        if self.recording:
            self._restart_log()
        else:
            self._last_log_snapshot = None
            self._refresh_log_status()
        self._set_status_note("日志目录已切换到：%s" % chosen, 5.0)

    def _open_log_folder(self) -> None:
        try:
            open_folder(self._log_dir())
        except Exception as exc:
            messagebox.showerror(
                "无法打开日志目录", "打开目录失败：%s" % exc, parent=self.root
            )

    def _log_path(self) -> str:
        if self._log is not None:
            path = self._log.snapshot().get("path")
            if path:
                return str(path)
        snapshot = self._last_log_snapshot or {}
        path = snapshot.get("path")
        return str(path) if path else ""

    def _copy_log_path(self) -> None:
        path = self._log_path()
        if not path:
            self._set_status_note("当前还没有日志文件，先让串口收到数据", 5.0)
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(path)
        except tk.TclError:
            self._set_status_note("复制失败，请手动复制日志路径", 5.0)
            return
        self._set_status_note("已复制日志路径：%s" % path, 5.0)

    def _log_dir(self) -> str:
        configured = str(self.cfg.get("log_dir", "logs"))
        if os.path.isabs(configured):
            return configured
        return os.path.join(APP_DIR, configured)

    def _refresh_ports(self, initial: bool = False) -> None:
        if self.state not in ("closed",):
            return
        try:
            ports = available_ports()
        except Exception:
            ports = [(DEMO_PORT, "模拟数据（无需串口硬件）")]
        devices = [item[0] for item in ports]
        current = self.port_var.get().strip()

        if not current:
            current = str(self.cfg.get("port", "")).strip()
        if current and current not in devices:
            devices.insert(0, current)
        if not current:
            real_ports = [item for item in devices if item != DEMO_PORT]
            current = real_ports[0] if real_ports else DEMO_PORT

        self.port_combo.configure(values=devices)
        self.port_var.set(current)

    def _on_port_var_changed(self, *_args: object) -> None:
        return

    # ------------------------------------------------------------------
    # 配置/退出
    # ------------------------------------------------------------------
    def _collect_config(self) -> Dict[str, object]:
        data = dict(self.cfg)
        data.update(
            {
                "port": self.port_var.get().strip(),
                "baud": self.baud_var.get().strip(),
                "bytesize": self.bytesize_var.get(),
                "parity": self.parity_var.get(),
                "stopbits": self.stopbits_var.get(),
                "keyword": ",".join(
                    rule.keyword for rule in self.keyword_rules
                ),
                "keyword_rules": _rules_to_config(self.keyword_rules),
                "channels": 8,
                "encoding": self.encoding_var.get(),
                "autoscroll": bool(self.autoscroll_var.get()),
                "timestamps": bool(self.timestamp_var.get()),
                "alert_keywords": list(self.alert_keywords),
                "log_dir": str(self.cfg.get("log_dir", "logs")),
                "log_font_size": self._log_style()[0],
                "log_fg": self._log_style()[1],
                "log_bg": self._log_style()[2],
                "log_always": bool(self.cfg.get("log_always", True)),
                "log_timestamps": bool(
                    self.cfg.get("log_timestamps", True)
                ),
                # 绘图区标题栏文字；空字符串表示不显示标题栏
                "plot_title": str(self.plot.user_title),
                # NTC 换算参数跟着配置一起存，重启后弹窗里还是上次的设置
                "ntc_enabled": bool(self.cfg.get("ntc_enabled", False)),
                "ntc_keyword": str(self.cfg.get("ntc_keyword", "")),
                "ntc_label": str(self.cfg.get("ntc_label", "NTC 温度")),
                "ntc_axis": str(self.cfg.get("ntc_axis", "left")),
                "ntc_r_up_k": self.cfg.get("ntc_r_up_k", 10.0),
                "ntc_v_ref": self.cfg.get("ntc_v_ref", 3.3),
                "ntc_r25_k": self.cfg.get("ntc_r25_k", 10.0),
                "ntc_b_k": self.cfg.get("ntc_b_k", 3950.0),
                # QI 解析设置
                "qi_enabled": bool(self.cfg.get("qi_enabled", False)),
                "qi_ask_tag": str(self.cfg.get("qi_ask_tag", "ASK")),
                "qi_fsk_tag": str(self.cfg.get("qi_fsk_tag", "FSK")),
                "qi_default_dir": str(
                    self.cfg.get("qi_default_dir", "auto")
                ),
                "qi_ignore_first": bool(
                    self.cfg.get("qi_ignore_first", False)
                ),
                "app_version": APP_VERSION,
            }
        )
        return data

    def _save_config(self) -> None:
        self.cfg = self._collect_config()
        save_config(self.cfg)

    # ---- 实时数据显示窗口 -------------------------------------------
    def _realtime_port_label(self) -> str:
        port = self._active_port or ""
        if not port:
            return "未连接"
        baud = self._active_baud or ""
        return "%s · %s" % (port, baud) if baud else port

    def _open_realtime(self) -> None:
        """打开（或前置）实时数据窗口；它不抢焦点，主界面照常操作。"""
        window = self._realtime_window
        if window is not None:
            try:
                window.deiconify()
                window.lift()
                window.set_port(self._realtime_port_label())
                window.set_values(self._latest)
                return
            except tk.TclError:
                self._realtime_window = None
        self._realtime_window = realtime_view.RealtimeWindow(
            self.root,
            on_close=self._on_realtime_closed,
            port_label=self._realtime_port_label(),
        )
        self._realtime_window.set_values(self._latest)
        self._last_realtime_update = time.monotonic()
        self._set_status_note("实时数据窗口已打开（不会挡住主界面操作）", 4.0)

    def _on_realtime_closed(self) -> None:
        self._realtime_window = None

    def _show_help(self) -> None:
        win = tk.Toplevel(self.root)
        win.title("使用说明 · %s" % APP_NAME)
        win.configure(bg=theme.CARD)
        win.transient(self.root)
        win.geometry("720x580")
        win.minsize(560, 400)
        self.root.update_idletasks()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - 720) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - 580) // 2)
        win.geometry("+%d+%d" % (x, y))

        text = tk.Text(
            win,
            wrap="word",
            bg=theme.CARD,
            fg=theme.TEXT,
            bd=0,
            relief="flat",
            padx=18,
            pady=14,
            font=theme.ui_font(9),
            spacing1=1,
            spacing3=3,
        )
        scroll = tk.Scrollbar(win, command=text.yview)
        text.configure(yscrollcommand=scroll.set)

        bottom = tk.Frame(win, bg=theme.CARD)
        bottom.pack(side=tk.BOTTOM, fill=tk.X, padx=14, pady=10)
        ttk.Button(
            bottom, text="关闭", style="Accent.TButton", command=win.destroy
        ).pack(side=tk.RIGHT)

        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        content = HELP_TEXT
        if DEV_MODE:
            content = (
                "（源码调试版：配置写 config.dev.json，日志默认写 logs-dev，"
                "不影响已安装的正式版）\n\n" + content
            )
        text.insert("1.0", content)
        text.configure(state="disabled")

        win.bind("<Escape>", lambda _e: win.destroy())
        win.grab_set()

    def _on_close(self) -> None:
        if self._closing_app:
            return
        self._closing_app = True
        if self._realtime_window is not None:
            try:
                self._realtime_window.close()
            except tk.TclError:
                pass
            self._realtime_window = None
        if self._pump_id is not None:
            try:
                self.root.after_cancel(self._pump_id)
            except tk.TclError:
                pass
            self._pump_id = None
        if self._drop_target is not None:
            try:
                self._drop_target.uninstall()
            except Exception:
                pass
            self._drop_target = None
        # 折叠状态下关闭时先恢复绘图框，保证结束会话仍能自动保存曲线图。
        if self.recording and self._plot_collapsed:
            try:
                self._expand_plot()
                self.root.update_idletasks()
            except tk.TclError:
                pass
        if self.recording:
            try:
                self._end_recording(silent=True)
            except Exception:
                pass
        if self.link is not None:
            try:
                self.link.stop()
                self.link.join(1.0)
            except Exception:
                pass
        if self._log is not None:
            try:
                self._stop_log()
            except Exception:
                pass
        self._save_config()
        self.root.destroy()


# ----------------------------------------------------------------------
# 入口
# ----------------------------------------------------------------------
def _enable_dpi_awareness() -> None:
    if not sys.platform.startswith("win"):
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main() -> None:
    _enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    if SERIAL_IMPORT_ERROR is not None:
        messagebox.showerror(
            "缺少依赖",
            "串口功能需要 pyserial。\n\n"
            "请在本目录打开命令行并执行：\n"
            "    python -m pip install pyserial\n\n"
            "或者直接双击 run.bat（会自动安装）。\n\n错误：%s" % SERIAL_IMPORT_ERROR,
            parent=root,
        )
        root.destroy()
        return
    root.deiconify()
    SerialApp(root, auto_demo="--demo" in sys.argv)
    root.mainloop()


if __name__ == "__main__":
    main()
