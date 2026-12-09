# -*- coding: utf-8 -*-
"""核心模块测试：python -m unittest discover -s tests -v"""

import glob
import json
import re
import os
import sys
import tempfile
import time
import unittest
from datetime import date, datetime
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from data_parser import (  # noqa: E402
    DataParser,
    Frame,
    KeywordRule,
    normalize_rules,
    split_keywords,
)
from collections import deque  # noqa: E402

from log_archive import LogArchive, archive_month_dir  # noqa: E402
from log_stamp import LineStamper  # noqa: E402
from log_time import detect_log_timestamps, parse_line_time  # noqa: E402
from plot_canvas import (  # noqa: E402
    PlotCanvas,
    _downsample_series,
    _fmt_number,
    _nice_step,
    _nice_step_for,
    _ticks,
    import_stride,
)
from raw_view import (  # noqa: E402
    RawView,
    build_index_mapper,
    clean_display_text,
)
import ntc_calc  # noqa: E402
import ntc_keyword  # noqa: E402
import serial_link  # noqa: E402


class ParserTests(unittest.TestCase):
    def test_basic_and_multiple_frames(self):
        parser = DataParser(["DATA:"], 4)
        frames = parser.feed(b"noise\r\nDATA:1,2.5,-3e2,4\r\nDATA:5\r\n")
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[0].values, (1.0,))
        self.assertEqual(frames[1].values, (5.0,))

    def test_only_first_number_is_used(self):
        parser = DataParser(["DATA:"], 8)
        frames = parser.feed(b"DATA: 25.6, 60.2, 1013.2\r\n")
        self.assertEqual(frames[0].values, (25.6,))

    def test_letters_between_keyword_and_number_are_rejected(self):
        parser = DataParser(["DATA:"], 8)
        frames = parser.feed(b"DATA:temp=25\r\nDATA:CH1=30\r\nDATA: 40\r\n")
        self.assertEqual([f.values for f in frames], [(40.0,)])

    def test_cr_only_line_endings(self):
        parser = DataParser(["DATA:"], 4)
        frames = parser.feed(b"DATA:1,2\rDATA:3,4\r")
        self.assertEqual([f.values for f in frames], [(1.0,), (3.0,)])

    def test_keyword_split_across_reads(self):
        parser = DataParser(["DATA:"], 4)
        self.assertEqual(parser.feed(b"abc DA"), [])
        frames = parser.feed(b"TA:7.5,8\r\n")
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].values, (7.5,))

    def test_case_insensitive(self):
        parser = DataParser(["Data:"], 4)
        frames = parser.feed(b"data:1,2\n")
        self.assertEqual(frames[0].values, (1.0,))

    def test_multiple_keywords(self):
        parser = DataParser(["DATA:", "SENSOR:"], 4)
        frames = parser.feed(b"SENSOR:1,2\r\nDATA:3,4\r\n")
        self.assertEqual([f.values for f in frames], [(1.0,), (3.0,)])

    def test_multiple_keywords_on_one_line(self):
        parser = DataParser(["DATA:", "TEMP:", "PRESS:"], 8)
        frames = parser.feed(b"DATA:1,2 TEMP:=>3.5 PRESS: 40\r\n")
        self.assertEqual(
            [(f.keyword, f.values) for f in frames],
            [
                ("DATA:", (1.0,)),
                ("TEMP:", (3.5,)),
                ("PRESS:", (40.0,)),
            ],
        )

    def test_longest_keyword_wins_on_same_line(self):
        parser = DataParser(["DATA:", "DATA:RAW:"], 8)
        frames = parser.feed(b"DATA:RAW:5\r\n")
        self.assertEqual(
            [(f.keyword, f.values) for f in frames],
            [("DATA:RAW:", (5.0,))],
        )

    def test_per_keyword_rows_do_not_overlap(self):
        rules = [
            KeywordRule("DATA:", 1, 2),
            KeywordRule("TEMP:", 5, 1),
        ]
        parser = DataParser(rules, max_channels=8)
        frames = parser.feed(b"DATA:1.5,2.5\r\nTEMP:25.5\r\n")
        self.assertEqual(frames[0].start_channel, 1)
        self.assertEqual(frames[0].values, (1.5,))
        self.assertEqual(frames[1].start_channel, 5)
        self.assertEqual(frames[1].values, (25.5,))

    def test_leading_separators_are_ignored(self):
        parser = DataParser([KeywordRule("DATA:", 1, 4)], max_channels=8)
        frames = parser.feed(
            b"DATA:=>-12.5,30\r\n"
            b"DATA:\\25.5\r\n"
            b"DATA:test=1.25\r\n"
        )
        self.assertEqual([f.values for f in frames], [(-12.5,), (25.5,)])

    def test_rule_channel_limit(self):
        parser = DataParser([KeywordRule("DATA:", 1, 1)], max_channels=8)
        frames = parser.feed(b"DATA:1,2,3\r\n")
        self.assertEqual(frames[0].values, (1.0,))

    def test_rule_axis_and_color_are_carried(self):
        rules = normalize_rules(
            [
                {
                    "keyword": "TEMP:",
                    "start_channel": 3,
                    "channels": 1,
                    "axis": "right2",
                    "color": "#b91c1c",
                    "visible": False,
                }
            ]
        )
        self.assertEqual(rules[0].axis, "right2")
        self.assertEqual(rules[0].color, "#b91c1c")
        self.assertFalse(rules[0].visible)
        parser = DataParser(rules, max_channels=8)
        frames = parser.feed(b"TEMP:25.5\r\n")
        self.assertEqual(frames[0].axis, "right2")
        self.assertEqual(frames[0].start_channel, 3)

    def test_key_value_is_not_plotted(self):
        parser = DataParser(["DATA:"], 4)
        frames = parser.feed(b"DATA:temp=-1.5,hum=60\r\n")
        self.assertEqual(frames, [])

    def test_idle_flush(self):
        parser = DataParser(["DATA:"], 4, idle_flush=0.3)
        self.assertEqual(parser.feed(b"DATA:1,2", now=100.0), [])
        self.assertEqual(parser.flush_if_idle(now=100.1), [])
        frames = parser.flush_if_idle(now=100.4)
        self.assertEqual(frames[0].values, (1.0,))
        self.assertEqual(parser.flush_if_idle(now=100.8), [])

    def test_no_keyword_is_ignored(self):
        parser = DataParser(["DATA:"], 4)
        frames = parser.feed(b"hello 123\r\nworld 456\r\n")
        self.assertEqual(frames, [])
        # 只保留可能被截断的关键字前缀（len(keyword)-1）
        self.assertLessEqual(parser.pending_bytes, 4)

    def test_only_one_value_per_frame(self):
        parser = DataParser(["DATA:"], 8)
        frames = parser.feed(b"DATA:1,2,3,4\r\n")
        self.assertEqual(frames[0].values, (1.0,))

    def test_unterminated_oversize_is_bounded(self):
        parser = DataParser(["DATA:"], 4, max_frame_bytes=256)
        parser.feed(b"DATA:" + b"1," * 300)
        self.assertLessEqual(parser.pending_bytes, 256)

    def test_split_keywords(self):
        self.assertEqual(
            split_keywords("DATA:,  温度:|SENSOR;"), ["DATA:", "温度:", "SENSOR"]
        )
        self.assertEqual(split_keywords(""), [])

    def test_normalize_rules(self):
        rules = normalize_rules(
            [
                {"keyword": " DATA: ", "start_channel": 1, "channels": 4},
                {"keyword": "data:", "start_channel": 2, "channels": 3},
                {"keyword": "TEMP:", "start_channel": 7, "channels": 4},
                {"keyword": ""},
            ]
        )
        self.assertEqual(len(rules), 2)
        self.assertEqual(rules[0].keyword, "DATA:")
        self.assertEqual(rules[1].start_channel, 7)
        self.assertEqual(rules[1].channels, 2)


    def test_two_keywords_on_one_line_keep_their_own_values(self):
        """同一行有多个关键字时，每个关键字取紧跟自己的那个数字。"""
        parser = DataParser(
            [
                KeywordRule("DATA", 1, 8),
                KeywordRule("TEMP", 1, 8, axis="right"),
            ],
            max_channels=8,
            relaxed=True,
            use_line_timestamps=True,
            time_base=0.0,
        )
        frames = parser.feed(
            b"[18:20:00.00] DATA:26.00 TEMP:1018.4\r\n"
            b"[18:20:00.50] DATA:26.06 TEMP:1022.0\r\n"
        )
        self.assertEqual(
            [(frame.keyword, frame.values[0]) for frame in frames],
            [
                ("DATA", 26.0),
                ("TEMP", 1018.4),
                ("DATA", 26.06),
                ("TEMP", 1022.0),
            ],
        )

    def test_keyword_preceded_by_letter_is_ignored(self):
        parser = DataParser(["Pla"], 4)
        self.assertEqual(parser.feed(b"NTPla_value=101.3\r\n"), [])
        frames = parser.feed(b"Pla=101.3\r\n1Pla=101.4\r\n;Pla=101.5\r\n")
        self.assertEqual(
            [f.values for f in frames], [(101.3,), (101.4,), (101.5,)]
        )

    def test_keyword_case_insensitive_still_needs_boundary(self):
        parser = DataParser(["bat_temp"], 4)
        self.assertEqual(parser.feed(b"xbat_temp=25.6\r\n"), [])
        frames = parser.feed(b"bat_temp:25.6\r\n")
        self.assertEqual(frames[0].values, (25.6,))


class TimestampImportTests(unittest.TestCase):
    def test_parse_common_line_timestamp_formats(self):
        base = date(2024, 1, 2)
        self.assertEqual(
            parse_line_time("[12:00:00.500] DATA:1", default_date=base),
            datetime(2024, 1, 2, 12, 0, 0, 500000),
        )
        self.assertEqual(
            parse_line_time("2024/01/02 12:00:01,250 DATA:1"),
            datetime(2024, 1, 2, 12, 0, 1, 250000),
        )
        self.assertEqual(
            parse_line_time("2024-01-02T12:00:02.750Z DATA:1"),
            datetime(2024, 1, 2, 12, 0, 2, 750000),
        )
        self.assertIsNone(parse_line_time("DATA:1"))

    def test_time_only_timestamp_crosses_midnight(self):
        last = datetime(2024, 1, 2, 23, 59, 59, 500000)
        result = parse_line_time("00:00:01.000 DATA:1", last_time=last)
        self.assertEqual(result, datetime(2024, 1, 3, 0, 0, 1))

    def test_detect_log_timestamps(self):
        self.assertTrue(
            detect_log_timestamps(b"[12:00:00.000] DATA:1\r\n")
        )
        self.assertTrue(
            detect_log_timestamps(b"2024-01-02 12:00:00 DATA:1\r\n")
        )
        self.assertFalse(detect_log_timestamps(b"DATA:1\r\nDATA:2\r\n"))

    def test_timestamped_parser_uses_relative_line_time(self):
        parser = DataParser(
            [KeywordRule("DATA:", 1, 1)],
            use_line_timestamps=True,
        )
        frames = parser.feed(
            b"header\r\n[12:00:00.000] DATA:1\r\n"
            b"[12:00:00.500] DATA:2\r\nDATA:3\r\n"
        )
        self.assertEqual(
            [round(frame.timestamp, 3) for frame in frames],
            [0.0, 0.5, 0.52],
        )
        self.assertEqual(
            parser.first_line_time.time(), datetime(2024, 1, 2, 12).time()
        )

    def test_untimestamped_parser_generates_auto_timeline(self):
        parser = DataParser(
            [KeywordRule("DATA:", 1, 1)],
            use_line_timestamps=True,
        )
        frames = parser.feed(b"DATA:1\r\nDATA:2\r\nDATA:3\r\n")
        self.assertEqual(
            [round(frame.timestamp, 3) for frame in frames],
            [0.0, 0.02, 0.04],
        )
        self.assertIsNone(parser.first_line_time)


class ScoreTests(unittest.TestCase):
    def test_text_scores_high(self):
        data = b"DATA:1.23,4.56\r\n" * 5
        score, hits = serial_link.score_sample(data, [b"DATA:"])
        self.assertGreater(score, 100)
        self.assertGreaterEqual(hits, 5)

    def test_binary_scores_low(self):
        score, hits = serial_link.score_sample(b"\x00\xff" * 100, [b"DATA:"])
        self.assertLess(score, 20)
        self.assertEqual(hits, 0)

    def test_empty(self):
        self.assertEqual(serial_link.score_sample(b"", [b"DATA:"]), (0.0, 0))

    def test_printable_ratio(self):
        self.assertEqual(serial_link.printable_ratio(b""), 0.0)
        self.assertGreater(serial_link.printable_ratio(b"DATA:1.2\r\n"), 0.9)
        self.assertLess(serial_link.printable_ratio(b"\x00\xff" * 20), 0.2)


class ConfigTests(unittest.TestCase):
    def test_duplicate_keywords_are_deduped(self):
        import app  # noqa: E402

        rules = [
            KeywordRule("DATA:", 1, 1),
            KeywordRule("data:", 1, 1),
            KeywordRule("TEMP:", 1, 1),
        ]
        result = app._dedupe_rules(rules)
        self.assertEqual(
            [rule.keyword for rule in result], ["DATA:", "TEMP:"]
        )


class NumberFormatTests(unittest.TestCase):
    def test_no_scientific_notation_below_100000(self):
        for value in (0.000123, 0.25, 1.2345, 25.6, 9999.9, 99999.9):
            text = _fmt_number(value)
            self.assertNotIn("e", text.lower(), (value, text))

    def test_larger_values_are_plain_decimals(self):
        self.assertEqual(_fmt_number(100000), "100000")
        self.assertNotIn("e", _fmt_number(1234567).lower())

    def test_zero(self):
        self.assertEqual(_fmt_number(0), "0")

    def test_tick_step_keeps_density(self):
        # 4.4 秒窗口按 8 格分：直接 _nice_step 会跳到 1 秒一格，
        # _nice_step_for 会降到 0.5 秒，刻度数量才够读。
        self.assertEqual(_nice_step(4.4 / 8.0), 1.0)
        step = _nice_step_for(4.4, 8)
        self.assertEqual(step, 0.5)
        self.assertGreaterEqual(4.4 / step, 6)
        # 小跨度也要保证足够多的刻度，不能只剩两三条线
        for span, target in ((0.6, 9), (1.8, 9), (26.0, 9), (240.0, 9)):
            step = _nice_step_for(span, target)
            self.assertGreaterEqual(span / step, target * 0.7, (span, step))

    def test_nice_ticks_use_large_round_integers(self):
        step = _nice_step(220)
        self.assertEqual(step, 500)
        self.assertEqual(_ticks(950, 2050, step), [1000.0, 1500.0, 2000.0])

    def test_boundary_points_include_neighbors(self):
        series = deque([(0.0, 1.0), (1.0, 2.0), (2.0, 3.0), (3.0, 4.0)])
        points = PlotCanvas._draw_points(series, 1.2, 2.2)
        self.assertEqual(points, [(1.0, 2.0), (2.0, 3.0), (3.0, 4.0)])

    def test_zoomed_axis_still_present_for_neighbor_line(self):
        import tkinter as tk

        from data_parser import DataParser, KeywordRule

        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("no display")
        root.withdraw()
        try:
            plot = PlotCanvas(root, max_points=100)
            rules = [
                KeywordRule("DATA:", 1, 1, "left"),
                KeywordRule("TEMP:", 1, 1, "right"),
                KeywordRule("PRESS:", 1, 1, "left2"),
            ]
            plot.set_keyword_config(
                [r.__dict__ for r in rules]
            )
            parser = DataParser(rules, max_channels=8)
            frames = parser.feed(
                b"DATA:1\r\nTEMP:2\r\nPRESS:3\r\n", now=1.0
            )
            plot.append_frames(frames)
            plot._auto_x = False
            plot._xlim = (2.0, 2.5)  # 窗口内没有任何点
            view = plot._compute_view()
            self.assertEqual(
                sorted(view["present_axes"]),
                sorted(["left", "right", "left2"]),
            )
        finally:
            root.destroy()

    def test_auto_baud_includes_256000_before_250000(self):
        rates = serial_link.AUTO_BAUD_RATES
        self.assertIn(256000, rates)
        self.assertLess(rates.index(256000), rates.index(250000))


class FakeSerial:
    """波特率是 9600 时才输出正常文本，用于测试自动识别。"""

    def __init__(self, good_baud=9600, silent=False):
        self._baud = 115200
        self.good_baud = good_baud
        self.silent = silent

    @property
    def baudrate(self):
        return self._baud

    @baudrate.setter
    def baudrate(self, value):
        self._baud = value

    @property
    def in_waiting(self):
        return 14 if self._baud == self.good_baud else 128

    def read(self, _size=1):
        if self.silent:
            return b""
        if self._baud == self.good_baud:
            return b"DATA:1,2\r\n"
        return b"\x00\xff" * 64

    def reset_input_buffer(self):
        pass


class AutoBaudTests(unittest.TestCase):
    def _link(self):
        return serial_link.SerialLink(
            port="COMTEST",
            baud="auto",
            bytesize=8,
            parity="无",
            stopbits="1",
            auto_baud=True,
            keywords=["DATA:"],
            dwell=0.18,
            on_data=lambda _data: None,
            on_event=lambda _kind, _payload: None,
        )

    def test_finds_9600(self):
        link = self._link()
        with mock.patch.object(serial_link, "AUTO_BAUD_RATES", (115200, 9600)):
            found = link._scan_baud(FakeSerial(9600))
        self.assertEqual(found, 9600)

    def test_finds_256000_before_250000(self):
        link = self._link()
        with mock.patch.object(
            serial_link, "AUTO_BAUD_RATES", (250000, 256000)
        ):
            found = link._scan_baud(FakeSerial(256000))
        self.assertEqual(found, 256000)

    def test_fails_on_silence(self):
        link = self._link()
        with mock.patch.object(serial_link, "AUTO_BAUD_RATES", (115200, 9600)):
            with self.assertRaises(serial_link.AutoBaudError):
                link._scan_baud(FakeSerial(9600, silent=True))


class RawRenderTests(unittest.TestCase):
    def test_control_characters_are_not_shown(self):
        text = clean_display_text("A\r\n\t\x01中\rB")
        self.assertEqual(text, "A\n\t中\nB")
        self.assertNotIn("\u240d", text)
        self.assertNotIn("\u240a", text)
        self.assertNotIn("\x01", text)
        self.assertIn("\t", text)
        self.assertIn("中", text)

    def test_line_endings_are_normalized(self):
        self.assertEqual(clean_display_text("x\r\ny"), "x\ny")
        self.assertEqual(clean_display_text("x\ry"), "x\ny")
        self.assertEqual(clean_display_text("x\ny"), "x\ny")


class LogTests(unittest.TestCase):
    def test_raw_bytes_and_meta(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = LogArchive(tmp, "COM3")
            log.start()
            payload = b"DATA:1,2\r\n\x00\xffEND"
            log.write(payload)
            log.stop(join=True)
            files = glob.glob(os.path.join(tmp, "**", "*.txt"), recursive=True)
            self.assertEqual(len(files), 1)
            with open(files[0], "rb") as handle:
                self.assertEqual(handle.read(), payload)
            self.assertRegex(os.path.basename(files[0]), r"^COM3_\d{8}_\d{6}\.txt$")
            # 归档目录只到月份：logs/YYYY-MM/xxx.txt，不再有日期子目录。
            log_dir = os.path.dirname(files[0])
            self.assertRegex(os.path.basename(log_dir), r"^\d{4}-\d{2}$")
            self.assertEqual(os.path.dirname(log_dir), os.path.normpath(tmp))
            meta_path = files[0] + ".meta.json"
            self.assertTrue(os.path.exists(meta_path))
            with open(meta_path, encoding="utf-8") as handle:
                meta = json.load(handle)
            self.assertEqual(meta["port"], "COM3")
            self.assertEqual(meta["data_bytes"], len(payload))
            self.assertTrue(meta["closed"])

    def test_one_file_per_session_across_hours(self):
        """跨小时、跨天都写在同一个文件里，直到 stop()。"""
        clock = [datetime(2026, 11, 2, 11, 59, 50).timestamp()]
        with tempfile.TemporaryDirectory() as tmp:
            log = LogArchive(tmp, "COM3", now_fn=lambda: clock[0])
            log.start()
            log.write(b"before")
            self._wait_for_path(log)
            first = log.snapshot()["path"]
            clock[0] = datetime(2026, 11, 2, 12, 0, 5).timestamp()
            log.write(b"after")
            clock[0] = datetime(2026, 11, 3, 8, 30, 0).timestamp()
            log.write(b"next-day")
            time.sleep(0.2)
            log.stop(join=True)
            files = sorted(
                glob.glob(os.path.join(tmp, "**", "*.txt"), recursive=True)
            )
            self.assertEqual(len(files), 1)
            self.assertEqual(os.path.normpath(files[0]), os.path.normpath(first))
            with open(files[0], "rb") as handle:
                self.assertEqual(handle.read(), b"beforeafternext-day")

    @staticmethod
    def _wait_for_path(log, timeout=2.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if log.snapshot().get("path"):
                return
            time.sleep(0.01)
        raise AssertionError("log file was not created")


class FeatureTests(unittest.TestCase):
    def test_archive_uses_month_folder_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = archive_month_dir(tmp, datetime(2026, 11, 17, 9, 30))
            self.assertEqual(
                os.path.normpath(folder),
                os.path.normpath(os.path.join(tmp, "2026-11")),
            )
            same_month = archive_month_dir(tmp, datetime(2026, 11, 30, 23, 59))
            self.assertEqual(folder, same_month)
            next_month = archive_month_dir(tmp, datetime(2026, 12, 1, 0, 0))
            self.assertEqual(
                os.path.normpath(next_month),
                os.path.normpath(os.path.join(tmp, "2026-12")),
            )

    def test_letters_between_keyword_and_number_are_rejected(self):
        """关键字与数字之间夹英文字母或中文时不匹配（实时与导入一致）。"""
        for relaxed in (False, True):
            parser = DataParser(["DATA"], 8, relaxed=relaxed)
            frames = parser.feed(
                b"DATA:temp=25.6\r\n"
                b"DATA:CH1=30\r\n"
                b"DATA:\xe6\xb8\xa9\xe5\xba\xa625.6\r\n"
            )
            self.assertEqual(frames, [], "relaxed=%s" % relaxed)

    def test_separator_only_between_keyword_and_number_is_accepted(self):
        """中间只有分隔符时正常；紧跟数字时取那个数字。"""
        for relaxed in (False, True):
            parser = DataParser(["DATA"], 8, relaxed=relaxed)
            frames = parser.feed(
                b"DATA:=25.6\r\n"
                b"DATA: 26.6\r\n"
                b"DATA_1:1.5\r\n"
            )
            self.assertEqual(
                [frame.values[0] for frame in frames],
                [25.6, 26.6, 1.0],
                "relaxed=%s" % relaxed,
            )

    def test_ntc_roundtrip(self):
        resistance = ntc_calc.ntc_resistance_k(25.0, 10.0, 3950.0)
        self.assertAlmostEqual(resistance, 10.0, places=6)
        voltage = ntc_calc.voltage_mv_from_temp(25.0, 10.0, 3.3, 10.0, 3950.0)
        self.assertAlmostEqual(voltage, 1650.0, places=3)
        self.assertAlmostEqual(
            ntc_calc.temp_from_voltage_mv(
                voltage, 10.0, 3.3, 10.0, 3950.0
            ),
            25.0,
            places=3,
        )
        cold = ntc_calc.voltage_mv_from_temp(0.0, 10.0, 3.3, 10.0, 3950.0)
        hot = ntc_calc.voltage_mv_from_temp(50.0, 10.0, 3.3, 10.0, 3950.0)
        self.assertGreater(cold, hot)

    def test_ntc_rejects_out_of_range_voltage(self):
        with self.assertRaises(ValueError):
            ntc_calc.temp_from_voltage_mv(3300.0, 10.0, 3.3, 10.0, 3950.0)
        with self.assertRaises(ValueError):
            ntc_calc.temp_from_voltage_mv(0.0, 10.0, 3.3, 10.0, 3950.0)

    def test_downsample_keeps_full_time_span(self):
        data = [(index * 0.01, float(index)) for index in range(5000)]
        sampled = _downsample_series(data, 1200)
        self.assertLessEqual(len(sampled), 1200)
        self.assertEqual(sampled[0], data[0])
        self.assertEqual(sampled[-1], data[-1])
        self.assertGreater(sampled[-1][0] - sampled[0][0], 49.0)

    def test_import_stride_grows_with_expected_points(self):
        self.assertEqual(import_stride(0, 200000), 1)
        self.assertEqual(import_stride(1500, 200000), 1)
        self.assertEqual(import_stride(200000, 200000), 1)
        self.assertEqual(import_stride(200001, 200000), 2)
        self.assertEqual(import_stride(1000000, 200000), 5)
        self.assertEqual(import_stride(10, 0), 1)
        # 抽稀后剩余点数不超过上限
        expected = 1234567
        kept = (expected + import_stride(expected, 200000) - 1) // import_stride(
            expected, 200000
        )
        self.assertLessEqual(kept, 200000)


class StabilityTests(unittest.TestCase):
    """2.1.8 卡顿治理相关的纯逻辑测试。"""

    def test_index_mapper_uses_line_column(self):
        # 偏移 → 行.列：Tk 解析 "+Nc" 每次约 1 ms，必须避免
        to_index, line, column = build_index_mapper("12.3", "ab\ncd\nef")
        self.assertEqual((line, column), (12, 3))
        self.assertEqual(to_index(0), "12.3")
        self.assertEqual(to_index(1), "12.4")
        self.assertEqual(to_index(3), "13.0")
        self.assertEqual(to_index(5), "13.2")  # 第 2 行结尾的换行符
        self.assertEqual(to_index(6), "14.0")
        # 起点在行中间、正文没有换行时按列累加
        to_index, line, column = build_index_mapper("1.0", "x" * 5)
        self.assertEqual(to_index(0), "1.0")
        self.assertEqual(to_index(5), "1.5")
        # 负偏移夹紧到起点
        self.assertEqual(to_index(-3), "1.0")

    def test_log_archive_drops_instead_of_growing_forever(self):
        temp_dir = tempfile.mkdtemp(prefix="serialscope_drop_")
        archive = LogArchive(temp_dir, "COM9")
        try:
            # 不启动写线程，人为把队列灌满
            while True:
                try:
                    archive._queue.put_nowait(b"x" * 16)
                except Exception:
                    break
            archive.write(b"y" * 100)
            self.assertEqual(archive.dropped_bytes, 100)
            # 再写一次不重复报警，只累加字节数
            archive.write(b"z" * 50)
            self.assertEqual(archive.dropped_bytes, 150)
        finally:
            archive._queue.queue.clear()

    def test_clean_text_strips_control_chars_but_keeps_tab(self):
        text = clean_display_text("a\tb\x00c\r\nd")
        self.assertEqual(text, "a\tbc\nd")


class LogStampTests(unittest.TestCase):
    """2.1.9：归档日志逐行加时间戳。"""

    def test_stamps_every_line_and_buffers_partial(self):
        clock = [datetime(2026, 11, 18, 12, 0, 0, 123000)]
        stamper = LineStamper(True, lambda: clock[0])
        self.assertEqual(
            stamper.feed(b"DATA:1\r\nDA"),
            b"[12:00:00.123] DATA:1\r\n",
        )
        self.assertEqual(stamper.pending_bytes, 2)
        # 上一块剩下的半行补齐后一起输出；时钟没走，为避免出现重复时间
        # 戳会顺延 1 ms（2.6.0 起同一毫秒内的多行依次加 1 ms）
        self.assertEqual(
            stamper.feed(b"TA:2\n"),
            b"[12:00:00.124] DATA:2\n",
        )
        self.assertEqual(stamper.feed(b"tail"), b"")
        self.assertEqual(stamper.flush(), b"[12:00:00.125] tail")
        self.assertEqual(stamper.flush(), b"")

    def test_disabled_passes_bytes_through(self):
        stamper = LineStamper(False)
        self.assertEqual(stamper.feed(b"a\r\nb"), b"a\r\nb")
        self.assertEqual(stamper.flush(), b"")

    def test_long_line_without_newline_does_not_grow_forever(self):
        stamper = LineStamper(True, lambda: datetime(2026, 1, 1, 0, 0, 0, 0))
        out = stamper.feed(b"x" * 5000)
        self.assertTrue(out.startswith(b"[00:00:00.000] "))
        self.assertEqual(stamper.pending_bytes, 0)

    def test_stamped_log_is_recognized_on_import(self):
        clock = [datetime(2026, 11, 18, 12, 0, 0, 123000)]
        stamper = LineStamper(True, lambda: clock[0])
        data = stamper.feed(b"DATA:25.6\r\n")
        self.assertTrue(detect_log_timestamps(data))
        stamp = parse_line_time(data.split(b"\r\n")[0])
        self.assertIsNotNone(stamp)


class StampResolutionTests(unittest.TestCase):
    """2.5.0：连续多行日志的时间戳不能都相同。"""

    def test_lines_inside_one_block_are_spread(self):
        clock = [datetime(2026, 11, 25, 8, 0, 0, 0)]
        stamper = LineStamper(True, lambda: clock[0])
        # 第一块建立起点
        stamper.feed(b"DATA:0\r\n")
        clock[0] = datetime(2026, 11, 25, 8, 0, 0, 30000)
        block = stamper.feed(b"DATA:1\r\nDATA:2\r\nDATA:3\r\n")
        stamps = re.findall(rb"\[(\d{2}:\d{2}:\d{2}\.\d{3})\]", block)
        self.assertEqual(len(stamps), 3)
        self.assertEqual(len(set(stamps)), 3, stamps)
        # 3 行按 30 ms 摊开，最后一行正好是这一块的到达时间
        self.assertTrue(stamps[-1].endswith(b".030"), stamps)
        # 定宽格式，字典序即时间序
        self.assertEqual(list(stamps), sorted(stamps), stamps)

    def test_same_millisecond_rows_are_pushed_apart(self):
        clock = [datetime(2026, 11, 18, 12, 0, 0, 500000)]
        stamper = LineStamper(True, lambda: clock[0])
        stamper.feed(b"DATA:0\r\n")
        block = stamper.feed(b"DATA:1\r\nDATA:2\r\nDATA:3\r\n")
        stamps = re.findall(rb"\[(\d{2}:\d{2}:\d{2}\.\d{3})\]", block)
        self.assertEqual(len(stamps), 3)
        self.assertEqual(len(set(stamps)), 3, stamps)
        self.assertEqual(list(stamps), sorted(stamps), stamps)

    def test_arrival_marks_interpolate_lines(self):
        view = RawView.__new__(RawView)  # 只借用插值函数，不需要 Tk
        at_offset = view._stamp_lookup([(100, 1000.0), (200, 1002.0)], 200)
        self.assertIsNotNone(at_offset)
        self.assertAlmostEqual(at_offset(0), 998.0, places=3)
        self.assertAlmostEqual(at_offset(100), 1000.0, places=3)
        self.assertAlmostEqual(at_offset(150), 1001.0, places=3)
        self.assertAlmostEqual(at_offset(200), 1002.0, places=3)

    def test_single_block_falls_back_to_current_time(self):
        view = RawView.__new__(RawView)
        self.assertIsNone(view._stamp_lookup([(50, 1000.0)], 50))
        self.assertIsNone(view._stamp_lookup(None, 50))

class NtcKeywordTests(unittest.TestCase):
    """NTC 采样电压关键字 → 温度曲线。"""

    CONFIG = {
        "ntc_enabled": True,
        "ntc_keyword": "ntc_mv",
        "ntc_label": "板温",
        "ntc_axis": "left",
        "ntc_r_up_k": 10.0,
        "ntc_v_ref": 3.3,
        "ntc_r25_k": 10.0,
        "ntc_b_k": 3950.0,
    }

    def test_settings_require_enable_and_keyword(self):
        self.assertIsNone(
            ntc_keyword.settings_from_config(dict(self.CONFIG, ntc_enabled=False))
        )
        self.assertIsNone(
            ntc_keyword.settings_from_config(dict(self.CONFIG, ntc_keyword=" "))
        )
        settings = ntc_keyword.settings_from_config(self.CONFIG)
        self.assertEqual(settings, ("ntc_mv", 10.0, 3.3, 10.0, 3950.0))
        # B 值或电压为 0 时按“未设置”处理，避免除零。
        self.assertIsNone(
            ntc_keyword.settings_from_config(dict(self.CONFIG, ntc_v_ref=0))
        )

    def test_voltage_is_converted_to_celsius(self):
        settings = ntc_keyword.settings_from_config(self.CONFIG)
        values, skipped = ntc_keyword.convert_values((1650.0,), settings)
        self.assertEqual(skipped, 0)
        self.assertAlmostEqual(values[0], 25.0, places=2)

    def test_frames_only_convert_matching_keyword(self):
        settings = ntc_keyword.settings_from_config(self.CONFIG)
        frames = [
            Frame(0.0, (1650.0,), b"ntc_mv=1650", "ntc_mv"),
            Frame(0.02, (25.6,), b"bat_temp=25.6", "bat_temp"),
            Frame(0.04, (1650.0,), b"NTC_MV=1650", "NTC_MV"),
        ]
        converted, skipped = ntc_keyword.convert_frames(frames, settings)
        self.assertEqual(skipped, 0)
        self.assertEqual(converted[1].values, (25.6,))
        self.assertAlmostEqual(converted[0].values[0], 25.0, places=2)
        # 关键字比较不区分大小写。
        self.assertAlmostEqual(converted[2].values[0], 25.0, places=2)
        # 原始帧不被就地修改。
        self.assertEqual(frames[0].values, (1650.0,))

    def test_out_of_range_voltage_is_skipped(self):
        settings = ntc_keyword.settings_from_config(self.CONFIG)
        frames = [
            Frame(0.0, (3300.0,), b"ntc_mv=3300", "ntc_mv"),
            Frame(0.02, (1650.0,), b"ntc_mv=1650", "ntc_mv"),
        ]
        converted, skipped = ntc_keyword.convert_frames(frames, settings)
        self.assertEqual(skipped, 1)
        self.assertEqual(len(converted), 1)
        self.assertAlmostEqual(converted[0].values[0], 25.0, places=2)

    def test_disabled_keeps_frames_untouched(self):
        frames = [Frame(0.0, (1650.0,), b"ntc_mv=1650", "ntc_mv")]
        converted, skipped = ntc_keyword.convert_frames(frames, None)
        self.assertEqual(skipped, 0)
        self.assertEqual(converted[0].values, (1650.0,))

    def test_curve_label_marks_celsius(self):
        settings = ntc_keyword.settings_from_config(self.CONFIG)
        self.assertEqual(ntc_keyword.curve_label(settings, "ntc_mv", "板温"), "板温(℃)")
        self.assertEqual(ntc_keyword.curve_label(settings, "bat_temp", "板温"), "bat_temp")
        self.assertEqual(ntc_keyword.curve_label(settings, "ntc_mv", ""), "ntc_mv(℃)")
        self.assertEqual(ntc_keyword.curve_label(None, "ntc_mv", "板温"), "ntc_mv")


if __name__ == "__main__":
    unittest.main()


class ConfigPersistenceTests(unittest.TestCase):
    """2.4.0：log 框配色、NTC 参数都要写进配置文件，重启后还在。"""

    def setUp(self):
        import app as appmod

        self.appmod = appmod
        self.temp_dir = tempfile.mkdtemp(prefix="uartxsx_cfg_")
        self._old_path = appmod.CONFIG_PATH
        appmod.CONFIG_PATH = os.path.join(self.temp_dir, "config.json")

    def tearDown(self):
        self.appmod.CONFIG_PATH = self._old_path

    def test_color_normalisation(self):
        color_or = self.appmod._color_or
        self.assertEqual(color_or("#AABBCC", "#000000"), "#aabbcc")
        self.assertEqual(color_or("red", "#000000"), "#000000")
        self.assertEqual(color_or(None, "#ffffff"), "#ffffff")
        self.assertEqual(color_or("", "#ffffff"), "#ffffff")

    def test_log_style_and_ntc_round_trip(self):
        data = self.appmod.load_config()
        data["log_font_size"] = 99  # 越界要夹紧
        data["log_fg"] = "not-a-color"  # 非法颜色要回退默认
        data["log_bg"] = "#010203"
        data["ntc_enabled"] = True
        data["ntc_keyword"] = "ntc_mv"
        data["ntc_label"] = "探头"
        data["ntc_axis"] = "right"
        data["ntc_r_up_k"] = 4.7
        data["ntc_v_ref"] = 5.0
        data["ntc_r25_k"] = 10.0
        data["ntc_b_k"] = 3435
        self.appmod.save_config(data)

        saved = self.appmod.load_config()
        self.assertEqual(saved["log_font_size"], 24)
        self.assertEqual(saved["log_fg"], self.appmod.LOG_FG_DEFAULT)
        self.assertEqual(saved["log_bg"], "#010203")
        self.assertTrue(saved["ntc_enabled"])
        self.assertEqual(saved["ntc_keyword"], "ntc_mv")
        self.assertEqual(saved["ntc_label"], "探头")
        self.assertEqual(saved["ntc_axis"], "right")
        self.assertAlmostEqual(saved["ntc_r_up_k"], 4.7, places=6)
        self.assertAlmostEqual(saved["ntc_v_ref"], 5.0, places=6)
        self.assertAlmostEqual(saved["ntc_b_k"], 3435.0, places=6)

    def test_dev_mode_is_separated_from_release(self):
        appmod = self.appmod
        self.assertEqual(appmod.DEV_MODE, not appmod.IS_FROZEN)
        if appmod.DEV_MODE:
            self.assertIn("源码调试", appmod.WINDOW_TITLE)
            self.assertEqual(appmod.DEFAULTS["log_dir"], "logs-dev")
        self.assertIn(appmod.APP_NAME, appmod.WINDOW_TITLE)
