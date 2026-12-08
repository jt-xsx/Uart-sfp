# -*- coding: utf-8 -*-
"""QI 协议解析测试：python -m unittest discover -s tests -v"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import qi_protocol  # noqa: E402


class QiPacketTests(unittest.TestCase):
    """报文长度、校验和与字段中文含义。"""

    @staticmethod
    def packet(header, message=b""):
        body = bytes([header]) + bytes(message)
        return body + bytes([qi_protocol.compute_checksum(body)])

    def test_message_size_boundaries(self):
        self.assertEqual(qi_protocol.message_size(0x00), 1)
        self.assertEqual(qi_protocol.message_size(0x1F), 1)
        self.assertEqual(qi_protocol.message_size(0x20), 2)
        self.assertEqual(qi_protocol.message_size(0x7F), 7)
        self.assertEqual(qi_protocol.message_size(0x80), 8)
        self.assertEqual(qi_protocol.message_size(0xDF), 19)
        self.assertEqual(qi_protocol.message_size(0xE0), 20)
        self.assertEqual(qi_protocol.message_size(0xFF), 27)

    def test_checksum_is_ones_complement_xor(self):
        self.assertEqual(qi_protocol.compute_checksum(bytes([0x03, 0x05])), 0xF9)
        self.assertEqual(qi_protocol.compute_checksum(bytes([0x02, 0x01])), 0xFC)

    def test_control_error_is_signed(self):
        notes = qi_protocol.annotate(self.packet(0x03, b"\x05"), "ask")
        self.assertEqual(len(notes), 1)
        self.assertIn("CE", notes[0])
        self.assertIn("控制误差", notes[0])
        self.assertIn("+5", notes[0])
        self.assertIn("0xF9 正确", notes[0])
        notes = qi_protocol.annotate(self.packet(0x03, b"\xfb"), "ask")
        self.assertIn("-5", notes[0])

    def test_ept_reason_is_chinese(self):
        notes = qi_protocol.annotate(self.packet(0x02, b"\x01"), "ask")
        self.assertIn("充电完成", notes[0])

    def test_received_power_16bit(self):
        notes = qi_protocol.annotate(self.packet(0x31, b"\x00\x00\x28"), "ask")
        self.assertIn("接收功率原始值 40", notes[0])
        self.assertIn("0x0028", notes[0])

    def test_charging_status_percent(self):
        notes = qi_protocol.annotate(self.packet(0x05, b"\x55"), "ask")
        self.assertIn("85%", notes[0])

    def test_pt_identification(self):
        notes = qi_protocol.annotate(self.packet(0x30, b"\x23\x00\x0e"), "fsk")
        self.assertIn("版本 2.3", notes[0])
        self.assertIn("0x000E", notes[0])

    def test_fsk_null_packet(self):
        notes = qi_protocol.annotate(bytes([0x00, 0xFF]), "fsk")
        self.assertIn("空报文", notes[0])

    def test_bad_checksum_is_reported(self):
        notes = qi_protocol.annotate(bytes([0x03, 0x05, 0x00]), "ask")
        self.assertIn("校验和错误", notes[0])
        self.assertIn("应为 0xF9", notes[0])

    def test_truncated_packet_is_reported(self):
        notes = qi_protocol.annotate(bytes([0x31, 0x00]), "ask")
        self.assertIn("数据不完整", notes[0])


class QiLineTests(unittest.TestCase):
    """日志行 -> 方向 + 字节 + 中文注释。"""

    def test_parse_hex_formats(self):
        for text in ("03 05", "03,05", "0x03 0x05", "0305"):
            self.assertEqual(qi_protocol.parse_hex(text), b"\x03\x05")
        self.assertEqual(qi_protocol.parse_hex("03 05 dBm"), b"\x03\x05")

    def test_direction_from_default_tags(self):
        result = qi_protocol.annotate_line("ASK 03 05 F9")
        self.assertEqual(result.direction, "ask")
        self.assertEqual(result.data, b"\x03\x05\xf9")
        result = qi_protocol.annotate_line("FSK: 30 23 00 0E E2")
        self.assertEqual(result.direction, "fsk")
        self.assertEqual(result.data, b"\x30\x23\x00\x0e\xe2")

    def test_custom_tags_and_pending_direction(self):
        result = qi_protocol.annotate_line("RX: 03 05 F9", "TX", "RX")
        self.assertEqual(result.direction, "fsk")
        self.assertEqual(result.data, b"\x03\x05\xf9")
        result = qi_protocol.annotate_line("RX", "TX", "RX")
        self.assertEqual(result.pending, "fsk")
        self.assertEqual(result.data, b"")
        result = qi_protocol.annotate_line(
            "03 05 F9", "TX", "RX", pending_dir="fsk"
        )
        self.assertEqual(result.direction, "fsk")
        self.assertEqual(result.data, b"\x03\x05\xf9")

    def test_timestamp_is_ignored(self):
        result = qi_protocol.annotate_line(
            "[12:00:00.123] 03 05 F9", pending_dir="ask"
        )
        self.assertEqual(result.data, b"\x03\x05\xf9")


class QiDisplayTests(unittest.TestCase):
    """app.SerialApp._qi_display：按行缓冲、跨块拼接、注释紧跟原文。"""

    def setUp(self):
        import app as appmod

        self.app = appmod.SerialApp.__new__(appmod.SerialApp)
        self.app.cfg = {
            "qi_enabled": True,
            "qi_ask_tag": "ASK",
            "qi_fsk_tag": "FSK",
            "qi_default_dir": "auto",
        }
        self.app._qi_buffer = ""
        self.app._qi_pending = None
        self.app._qi_last_data = 0.0
        self.app._qi_skip_first = False

    def test_partial_line_is_buffered_until_newline(self):
        self.assertEqual(self.app._qi_display("ASK 03 05"), "")
        out = self.app._qi_display(" F9\r\n")
        self.assertIn("ASK 03 05 F9", out)
        self.assertIn("控制误差", out)
        self.assertLess(out.index("ASK 03 05 F9"), out.index("控制误差"))
        self.assertTrue(out.endswith("\n"))

    def test_crlf_split_across_chunks(self):
        self.assertEqual(self.app._qi_display("ASK 03 05 F9\r"), "")
        out = self.app._qi_display("\n")
        self.assertIn("控制误差", out)

    def test_disabled_returns_text_unchanged(self):
        self.app.cfg["qi_enabled"] = False
        self.assertEqual(
            self.app._qi_display("ASK 03 05 F9\r\n"), "ASK 03 05 F9\r\n"
        )

    def test_two_packets_get_two_notes(self):
        out = self.app._qi_display("ASK 03 05 F9\r\nFSK 30 23 00 0E E2\r\n")
        self.assertEqual(out.count("\u2514"), 2)
        self.assertIn("ASK CE", out)
        self.assertIn("FSK ID", out)

    def test_plain_text_untouched(self):
        self.assertEqual(self.app._qi_display("hello\r\n"), "hello\r\n")


class QiConfigTests(unittest.TestCase):
    """配置读写：QI 四项要能保存，非法值要回退。"""

    def setUp(self):
        import tempfile

        import app as appmod

        self.appmod = appmod
        self.temp_dir = tempfile.mkdtemp(prefix="uartxsx_qi_cfg_")
        self._old_path = appmod.CONFIG_PATH
        appmod.CONFIG_PATH = os.path.join(self.temp_dir, "config.json")

    def tearDown(self):
        self.appmod.CONFIG_PATH = self._old_path

    def test_defaults_are_disabled(self):
        data = self.appmod.load_config()
        self.assertFalse(data["qi_enabled"])
        self.assertEqual(data["qi_ask_tag"], "ASK")
        self.assertEqual(data["qi_fsk_tag"], "FSK")
        self.assertEqual(data["qi_default_dir"], "auto")

    def test_round_trip_and_illegal_direction(self):
        data = self.appmod.load_config()
        data["qi_enabled"] = True
        data["qi_ask_tag"] = " RX "
        data["qi_fsk_tag"] = "TX"
        data["qi_default_dir"] = "bogus"
        self.appmod.save_config(data)
        saved = self.appmod.load_config()
        self.assertTrue(saved["qi_enabled"])
        self.assertEqual(saved["qi_ask_tag"], "RX")
        self.assertEqual(saved["qi_fsk_tag"], "TX")
        self.assertEqual(saved["qi_default_dir"], "auto")


class QiCrcTests(unittest.TestCase):
    def test_aug_ccitt_check_value(self):
        self.assertEqual(qi_protocol.crc16_aug_ccitt(b"123456789"), 0xE5CC)

    def test_wpid_spec_example(self):
        segment = bytes.fromhex("ABCDEF")
        self.assertEqual(qi_protocol.crc16_aug_ccitt(segment), 0x30A8)
        body = bytes([0x54]) + segment + bytes.fromhex("30A8")
        packet = body + bytes([qi_protocol.compute_checksum(body)])
        text = qi_protocol.annotate(packet, "ask")[0]
        self.assertIn("0x30A8", text)
        self.assertIn("正确", text)


class QiNoChecksumTests(unittest.TestCase):
    """现场抓包只有 头+数据（无校验和），以及 8 位响应模式。"""

    def test_packet_without_checksum(self):
        notes = qi_protocol.annotate(bytes([0x05, 0x55]), "ask")
        self.assertIn("85%", notes[0])
        self.assertNotIn("校验和", notes[0])

    def test_packet_without_checksum_pt_id(self):
        notes = qi_protocol.annotate(bytes([0x30, 0x21, 0x00, 0x18]), "fsk")
        self.assertIn("版本 2.1", notes[0])
        self.assertIn("0x0018", notes[0])
        self.assertNotIn("校验和", notes[0])

    def test_response_patterns(self):
        for value, name in ((0xFF, "ACK"), (0x00, "NAK"), (0x55, "ND"), (0x33, "ATN")):
            notes = qi_protocol.annotate(bytes([value]), "fsk")
            self.assertIn("响应模式", notes[0])
            self.assertIn(name, notes[0])

    def test_consecutive_packets_without_checksum(self):
        notes = qi_protocol.annotate(
            bytes([0x05, 0x55, 0x05, 0x32, 0x22, 0x00, 0x32]), "ask"
        )
        self.assertEqual(len(notes), 3)
        self.assertIn("85%", notes[0])
        self.assertIn("50%", notes[1])
        self.assertIn("Q = 50", notes[2])


class QiLogParseTests(unittest.TestCase):
    """整段日志解析：RX/TX 关键字、忽略首条、普通行过滤。"""

    def test_rx_tx_keywords(self):
        import qi_report

        text = (
            "17:29:48.89 Cnt:1\n"
            "Rx: 05 55\n"
            "Tx: 30 21 00 18\n"
            "[17:29:49.10] Tx: FF\n"
            "CE=85\n"
        )
        result = qi_report.parse_log_text(text, ask_tag="RX", fsk_tag="TX")
        self.assertEqual(result.packets, 3)
        self.assertIn("85%", result.annotated)
        self.assertIn("版本 2.1", result.annotated)
        self.assertIn("ACK", result.annotated)
        self.assertNotIn("Cnt:1", result.annotated)

    def test_ignore_first_packet(self):
        import qi_report

        text = "ASK 03 05 F9\nASK 05 55 AF\n"
        result = qi_report.parse_log_text(text, ignore_first=True)
        self.assertIn("已忽略首条报文", result.annotated)
        self.assertIn("85%", result.annotated)
        self.assertEqual(result.ignored, 1)
        self.assertEqual(result.packets, 1)

    def test_only_packets_keeps_other_lines_when_disabled(self):
        import qi_report

        result = qi_report.parse_log_text(
            "hello\nASK 03 05 F9\n", only_packets=False
        )
        self.assertIn("hello", result.annotated)


if __name__ == "__main__":
    unittest.main()
