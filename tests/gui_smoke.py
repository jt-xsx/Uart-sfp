# -*- coding: utf-8 -*-
"""GUI 冒烟测试：用 DEMO 数据源跑一遍完整链路。

运行：
    python tests/gui_smoke.py

不需要串口硬件，但需要桌面环境（Tkinter）。
"""

import glob
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import tkinter as tk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import app as appmod  # noqa: E402


def main() -> int:
    temp_dir = tempfile.mkdtemp(prefix="serialscope_smoke_")
    # 不污染用户配置和日志
    appmod.APP_DIR = temp_dir
    appmod.CONFIG_PATH = os.path.join(temp_dir, "config.json")
    appmod.ICON_PATH = os.path.join(temp_dir, "missing.ico")

    root = tk.Tk()
    application = None
    try:
        application = appmod.SerialApp(root)
        application.port_var.set("DEMO")
        application.baud_var.set("115200")
        application.timestamp_var.set(True)
        application._open_port()

        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)

        assert application.state == "open", application.state
        assert application.recording is False
        assert application.raw_view.chars > 0

        # 2.1.9：打开串口就默认保存日志，不必先点“开始”绘图
        assert application._log is not None
        early_path = application._log.snapshot().get("path")
        assert early_path and os.path.exists(str(early_path)), early_path

        pre_start_text = application.raw_view.text.get("1.0", "end-1c")
        assert pre_start_text.strip(), "开始前 log 框应该已经有内容"

        application._start_recording()
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)

        # 2.6.2：点“开始”只清绘图区，不清 log 框
        after_start_text = application.raw_view.text.get("1.0", "end-1c")
        assert after_start_text.startswith(pre_start_text[:200]), (
            "开始绘图不应清空 log 框",
        )

        assert application.recording is True
        assert application._session_rx > 0
        assert application._frame_count > 0
        assert application.plot.total_points > 0
        assert application.raw_view.chars > 0
        # 2.2.0：每次点“开始”都另起一个日志文件
        started_path = str(application._log.snapshot().get("path"))
        assert started_path and started_path != str(early_path), (
            early_path,
            started_path,
        )
        assert os.path.exists(started_path)
        visible = application.raw_view.text.get("1.0", "end-1c")
        assert "DATA:" in visible
        assert "\u240a" not in visible and "\u240d" not in visible
        live_stamps = re.findall(r"\[\d{2}:\d{2}:\d{2}\.\d{3}\]", visible)
        assert live_stamps, visible[:200]
        # 2.5.0：连续多行不能都显示同一时间（微秒精度 + 按到达时间摊开）
        assert len(set(live_stamps)) >= max(2, len(live_stamps) // 2), (
            live_stamps[:6]
        )
        application._feed_exp_lines("exp: smoke-check\r\n")
        root.update()
        assert "exp: smoke-check" in application.exp_text.get(
            "1.0", "end-1c"
        )
        application.raw_view.append("exp: red-check\r\n", {}, ["exp:"])
        assert application.raw_view.text.tag_ranges("alert")

        # 顶部“自动滚屏”只控制是否追到底部，log 框仍持续接收
        application._toggle_autoscroll()
        assert not application.autoscroll_var.get()
        chars_before = application.raw_view.chars
        deadline = time.monotonic() + 0.3
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
        assert application.raw_view.chars > chars_before
        application._toggle_autoscroll()
        assert application.autoscroll_var.get()

        snapshot = application._log.snapshot() if application._log else {}
        assert snapshot.get("path"), "log file not created"
        assert os.path.exists(str(snapshot["path"]))
        normalized_log = str(snapshot["path"]).replace("\\", "/")
        # 2.1.7 起只按月份归档：logs/YYYY-MM/xxx.txt，不再有日期子目录。
        assert re.search(r"/\d{4}-\d{2}/[^/]+\.txt$", normalized_log), (
            snapshot["path"]
        )
        assert not re.search(r"/\d{4}-\d{2}/\d{4}-\d{2}-\d{2}/", normalized_log), (
            snapshot["path"]
        )

        # 暂停绘图只停止刷新图像；帧、日志和接收仍继续
        application._toggle_plot_pause()
        assert application.plot_paused
        frames_before = application._frame_count
        deadline = time.monotonic() + 0.4
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
        assert application._frame_count > frames_before
        application._toggle_plot_pause()
        assert not application.plot_paused

        # 折叠绘图后只剩 log框 + 提醒框；展开后恢复
        application._collapse_plot()
        deadline = time.monotonic() + 0.4
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
        assert application._plot_collapsed
        assert len(application.paned.panes()) == 1
        assert root.winfo_width() <= 640
        application._expand_plot()
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
        assert not application._plot_collapsed
        assert len(application.paned.panes()) == 2
        assert root.winfo_width() >= 980

        metrics = (
            application._session_rx,
            application._frame_count,
            application.plot.total_points,
            application.raw_view.chars,
        )
        application._end_recording()
        assert application.recording is False
        # 2.1.9：结束绘图不再中断日志，日志继续写
        assert application._log is not None
        log_path = str(application._log.snapshot().get("path"))
        assert os.path.exists(log_path)

        # 保存的日志每行都带 [HH:MM:SS.mmm] 时间戳
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            if os.path.getsize(log_path) > 0:
                break
            root.update()
            time.sleep(0.02)
        with open(log_path, "rb") as handle:
            head = handle.read(120)
        assert re.match(rb"\[\d{2}:\d{2}:\d{2}\.\d{3}\] ", head), head
        head_stamps = re.findall(rb"\[\d{2}:\d{2}:\d{2}\.\d{3}\]", head)
        assert len(set(head_stamps)) >= 2, head

        # 关掉“日志加时间戳”后，新文件回到原始字节
        application._toggle_log_timestamps()
        assert application.cfg["log_timestamps"] is False
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)
        raw_path = str(application._log.snapshot().get("path"))
        assert raw_path and raw_path != log_path, raw_path
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            if os.path.getsize(raw_path) > 0:
                break
            root.update()
            time.sleep(0.02)
        with open(raw_path, "rb") as handle:
            raw_head = handle.read(60)
        assert raw_head and not raw_head.startswith(b"["), raw_head
        application._toggle_log_timestamps()
        assert application.cfg["log_timestamps"] is True
        root.update()

        # 结束后的日志可以重新导入生成曲线，并显示到 log框/提醒框
        with open(log_path, "ab") as handle:
            handle.write(b"exp: imported-check\r\n")
            handle.write(b"ALT: 77.5\r\n")
        appmod.filedialog.askopenfilename = lambda **_kwargs: log_path
        application._import_log()
        assert application._frame_count > 0
        assert application.plot.total_points > 0
        imported = application.raw_view.text.get("1.0", "end-1c")
        assert "DATA:" in imported
        assert "exp: imported-check" in imported
        assert "ALT: 77.5" in imported
        assert "exp: imported-check" in application.exp_text.get(
            "1.0", "end-1c"
        )
        stamps = re.findall(r"\[\d{2}:\d{2}:\d{2}\.\d{3}\]", imported)
        assert len(set(stamps)) > 2, "imported log timestamps were not replayed"
        xs = [stamp for series in application.plot.series for stamp, _value in series]
        assert xs and max(xs) - min(xs) > 1.0, "imported curve has no time span"
        assert application._imported_log_path == log_path

        # 修改关键字后，已导入日志自动按新规则再刷新一次
        application._apply_keyword_rules(
            [appmod.KeywordRule("ALT:", 1, 8, "left", "#1d4ed8", True)]
        )
        deadline = time.monotonic() + 0.4
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
        values = [
            value
            for series in application.plot.series
            for _stamp, value in series
        ]
        assert any(abs(value - 77.5) < 1e-6 for value in values), values
        assert "ALT: 77.5" in application.raw_view.text.get("1.0", "end-1c")

        # 折叠状态下改关键字自动刷新，不应把绘图框重新展开
        application._collapse_plot()
        deadline = time.monotonic() + 0.4
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
        assert application._plot_collapsed
        application._apply_keyword_rules(
            [appmod.KeywordRule("DATA:", 1, 8, "left", "#1d4ed8", True)]
        )
        deadline = time.monotonic() + 0.4
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
        assert application._plot_collapsed
        assert root.winfo_width() <= 640
        assert "DATA:" in application.raw_view.text.get("1.0", "end-1c")
        application._expand_plot()
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
        assert not application._plot_collapsed
        application._apply_keyword_rules(
            [appmod.KeywordRule("ALT:", 1, 8, "left", "#1d4ed8", True)]
        )
        deadline = time.monotonic() + 0.4
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)

        # 拖放回调本身也走同一套导入流程
        application._handle_dropped_file(log_path)
        assert application._imported_log_path == log_path
        assert "ALT: 77.5" in application.raw_view.text.get("1.0", "end-1c")

        # 大日志不能因为 deque 上限只留下后半段：导入后整体降采样回配置点数
        application._apply_keyword_rules(
            [appmod.KeywordRule("DATA:", 1, 8, "left", "#1d4ed8", True)]
        )
        big_path = os.path.join(temp_dir, "big.log")
        with open(big_path, "wb") as handle:
            for index in range(1500):
                handle.write(
                    (
                        "[12:00:%06.3f] DATA:%d\r\n"
                        % (index * 0.01, index)
                    ).encode("ascii")
                )
        application._handle_dropped_file(big_path)
        root.update()
        big_points = list(application.plot.series[0])
        assert len(big_points) <= application.plot.max_points, len(big_points)
        assert big_points[0][1] == 0.0, big_points[0]
        assert big_points[-1][1] == 1499.0, big_points[-1]
        assert big_points[-1][0] - big_points[0][0] > 14.0

        # 超大日志：按估算帧数抽稀后，曲线仍从第一条覆盖到最后一条
        previous_limit = appmod.IMPORT_MAX_PLOT_POINTS
        appmod.IMPORT_MAX_PLOT_POINTS = 2000
        try:
            huge_path = os.path.join(temp_dir, "huge.log")
            with open(huge_path, "wb") as handle:
                for index in range(40000):
                    handle.write(b"DATA:%d\r\n" % index)
            application._handle_dropped_file(huge_path)
            root.update()
            huge_points = list(application.plot.series[0])
        finally:
            appmod.IMPORT_MAX_PLOT_POINTS = previous_limit
        assert huge_points[0][1] == 0.0, huge_points[0]
        assert huge_points[-1][1] >= 39000.0, huge_points[-1]
        assert huge_points[-1][0] - huge_points[0][0] > 700.0
        assert len(huge_points) <= application.plot.max_points

        # 行首有时间戳时，X 轴使用日志时间，而不是合成帧间隔
        application._apply_keyword_rules(
            [appmod.KeywordRule("DATA:", 1, 8, "left", "#1d4ed8", True)]
        )
        root.update()
        stamped_path = os.path.join(temp_dir, "stamped.log")
        with open(stamped_path, "wb") as handle:
            handle.write(
                b"[12:00:00.000] DATA:1\r\n"
                b"[12:00:00.500] DATA:2\r\n"
                b"[12:00:01.500] DATA:3\r\n"
            )
        application._handle_dropped_file(stamped_path)
        root.update()
        assert application.plot.wall_clock_origin is not None
        assert application.plot.wall_clock_origin.hour == 12
        stamped_x = [
            stamp
            for series in application.plot.series
            for stamp, _value in series
        ]
        assert stamped_x and abs(max(stamped_x) - min(stamped_x) - 1.5) < 0.01
        stamped_text = application.raw_view.text.get("1.0", "end-1c")
        assert "[12:00:00.000] DATA:1" in stamped_text

        # 2.2.0：自定义关键字后面的数字当采样电压，换算成温度后绘图
        application._apply_ntc_settings(
            {
                "enabled": True,
                "keyword": "ntc_mv",
                "label": "探头",
                "axis": "right",
                "r_up_k": 10.0,
                "v_ref": 3.3,
                "r25_k": 10.0,
                "b_k": 3950.0,
            }
        )
        root.update()
        assert application.cfg["ntc_enabled"] is True
        assert any(
            rule.keyword == "ntc_mv" for rule in application.keyword_rules
        ), [rule.keyword for rule in application.keyword_rules]
        assert "探头(℃)" in application.plot.slot_label, application.plot.slot_label
        ntc_path = os.path.join(temp_dir, "ntc.log")
        with open(ntc_path, "wb") as handle:
            handle.write(b"ntc_mv=1650\r\nntc_mv=1650\r\nntc_mv=9999\r\n")
        application._handle_dropped_file(ntc_path)
        root.update()
        ntc_slot = application.plot.slot_label.index("探头(℃)")
        ntc_values = [value for _stamp, value in application.plot.series[ntc_slot]]
        assert len(ntc_values) == 2, ntc_values
        assert abs(ntc_values[0] - 25.0) < 0.05, ntc_values
        assert application._ntc_skipped == 1, application._ntc_skipped
        # 关掉换算后再导入同一份日志，曲线恢复成原始电压值
        application._apply_ntc_settings(
            {
                "enabled": False,
                "keyword": "ntc_mv",
                "label": "探头",
                "axis": "right",
                "r_up_k": 10.0,
                "v_ref": 3.3,
                "r25_k": 10.0,
                "b_k": 3950.0,
            }
        )
        root.update()
        application._handle_dropped_file(ntc_path)
        root.update()
        raw_slot = application.plot.slot_label.index("ntc_mv")
        raw_values = [value for _stamp, value in application.plot.series[raw_slot]]
        assert len(raw_values) == 3, raw_values
        assert abs(raw_values[0] - 1650.0) < 1e-6, raw_values

        # 模拟窗口过程在非 Tk 线程投递路径：只能入队，不能碰 Tk
        worker = threading.Thread(
            target=application._schedule_dropped_file,
            args=(log_path,),
        )
        worker.start()
        worker.join(timeout=2.0)
        assert not worker.is_alive()
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
        assert application._imported_log_path == log_path

        if sys.platform == "win32":
            assert application._drop_target is not None

        # 背压：单次泵只处理有限数据，其余留在队列里，界面不会被拖死
        token = application._token
        chunk = b"DATA:1.0\r\n" * 400  # 约 4 KB
        while application.rx_queue.qsize():
            application.rx_queue.get_nowait()
        for _ in range(12):
            application.rx_queue.put_nowait((token, chunk))
        chars_before = application.raw_view.chars
        application._drain_data()
        handled = 12 - application.rx_queue.qsize()
        assert 0 < handled < 12, handled
        assert application.raw_view.chars > chars_before
        assert application._rx_dropped == 0

        # 队列满了要丢最旧的块并记账，而不是无限增长
        while application.rx_queue.qsize() < application.rx_queue.maxsize:
            application.rx_queue.put_nowait((token, chunk))
        application._enqueue_rx(token, chunk)
        assert application._rx_dropped == len(chunk), application._rx_dropped
        assert application.rx_queue.qsize() == application.rx_queue.maxsize
        while application.rx_queue.qsize():
            application.rx_queue.get_nowait()
        application._rx_dropped = 0

        # 绘图区标题栏：导入的临时标题不算用户标题，可设/可清
        plot = application.plot
        assert plot.user_title == "", plot.user_title
        plot.set_title("")
        plot.set_title("进气温度测试")
        root.update()
        assert plot.user_title == "进气温度测试", plot.user_title
        assert plot._title_band is not None, "title bar not drawn"
        texts = [
            plot.itemcget(item, "text")
            for item in plot.find_all()
            if plot.type(item) == "text"
        ]
        assert "进气温度测试" in texts, texts
        assert application.cfg.get("plot_title") == "进气温度测试", (
            application.cfg.get("plot_title")
        )
        plot.set_title("导入：x.log", remember=False)
        assert plot.plot_title == "导入：x.log"
        assert plot.user_title == "进气温度测试", plot.user_title
        plot.clear_title()
        root.update()
        assert plot.plot_title == "" and plot.user_title == ""
        assert plot._title_band is None, plot._title_band

        # 标题文字不加底色/边框：标题区域里不应出现覆盖整条的矩形
        plot.set_title("进气温度测试")
        root.update()
        band = plot._title_band
        assert band is not None
        bx0, by0, bx1, by1 = band
        cx, cy = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0
        wide = []
        for item in plot.find_all():
            if plot.type(item) != "rectangle":
                continue
            coords = plot.coords(item)
            if len(coords) < 4:
                continue
            if (
                coords[0] <= cx <= coords[2]
                and coords[1] <= cy <= coords[3]
                and (coords[2] - coords[0]) > 200
            ):
                wide.append(tuple(coords[:4]))
        assert not wide, wide
        plot.clear_title()

        # log 框字号/颜色：立即生效并写进配置
        application.cfg["log_font_size"] = 14
        application.cfg["log_fg"] = "#123456"
        application.cfg["log_bg"] = "#fdf6e3"
        application._apply_log_style()
        root.update()
        view = application.raw_view
        assert view._font_size == 14, view._font_size
        assert view.text.cget("bg") == "#fdf6e3", view.text.cget("bg")
        assert view.text.cget("fg") == "#123456", view.text.cget("fg")
        saved = appmod.load_config()
        assert saved["log_font_size"] == 14, saved["log_font_size"]
        assert saved["log_bg"] == "#fdf6e3", saved["log_bg"]
        application._reset_log_style()
        assert view._font_size == appmod.LOG_FONT_DEFAULT, view._font_size

        # 软件名与调试版区分
        assert appmod.APP_NAME == "Uart-sfp", appmod.APP_NAME
        assert appmod.APP_NAME in appmod.WINDOW_TITLE
        assert application.root.title() == appmod.WINDOW_TITLE, (
            application.root.title()
        )

        # 状态栏日志：屏幕显示短路径，悬停提示完整路径，右键可复制
        log_text = application.log_var.get()
        current_path = application._log_path()
        assert current_path and os.path.isabs(current_path), current_path
        assert log_text.startswith("\u65e5\u5fd7\uff1a"), log_text
        assert application._log_tip_text == current_path, (
            application._log_tip_text,
            current_path,
        )
        application._copy_log_path()
        root.update()
        assert application.root.clipboard_get() == current_path, (
            application.root.clipboard_get()
        )

        # 没在记录日志时，状态栏显示总的日志目录（悬停是完整目录）
        application._stop_log()
        application._last_log_snapshot = None
        application._refresh_log_status()
        idle_text = application.log_var.get()
        assert idle_text.startswith("\u65e5\u5fd7\u76ee\u5f55\uff1a"), idle_text
        folder = appmod._full_path(application._log_dir())
        assert application._log_tip_text == folder, application._log_tip_text

        # 2.6.0：界面改成自绘扁平控件，状态栏用弱化底色
        assert isinstance(application.start_btn, appmod.theme.FlatButton)
        assert isinstance(application.rx_chip, appmod.theme.Chip)
        assert application.start_btn._height == 30, application.start_btn._height
        assert str(application.status_label.cget("bg")) == appmod.theme.STATUS_BG
        assert str(application.log_label.cget("bg")) == appmod.theme.STATUS_BG
        assert appmod.theme.BORDER == "#e0e0e0", appmod.theme.BORDER
        assert appmod.theme.ACCENT == "#8ab4f8", appmod.theme.ACCENT

        # 曲线网格：主/半刻度两档，纵向至少 6 格
        lines = [
            item
            for item in application.plot.find_all()
            if application.plot.type(item) == "line"
        ]
        assert len(lines) >= 24, len(lines)

        # 2.7.0：NTC 参数在关闭窗口时自动保存（不需要点“应用到绘图”）
        captured = []
        dialog = appmod.NtcDialog(
            root,
            settings={
                "enabled": False,
                "keyword": "",
                "label": "NTC 温度",
                "axis": "left",
                "r_up_k": 10.0,
                "v_ref": 3.3,
                "r25_k": 10.0,
                "b_k": 3950.0,
            },
            on_apply=lambda payload: captured.append(payload),
        )
        root.update()
        dialog.r_up_var.set("12.5")
        dialog.r25_var.set("8.2")
        dialog.b_var.set("4100")
        dialog._close()
        root.update()
        assert captured, "关闭 NTC 窗口时应自动保存参数"
        saved = captured[-1]
        assert abs(float(saved["r_up_k"]) - 12.5) < 1e-9, saved
        assert abs(float(saved["r25_k"]) - 8.2) < 1e-9, saved
        assert abs(float(saved["b_k"]) - 4100.0) < 1e-9, saved

        # 2.7.0：菜单顺序与名称
        menu = application._settings_menu
        labels = [
            menu.entrycget(index, "label")
            for index in range(menu.index("end") + 1)
            if menu.type(index) != "separator"
        ]
        assert labels[0] == "波特率选择", labels[:4]
        assert labels[1].startswith("串口参数"), labels[:4]
        assert labels[2].startswith("自动识别波特率档位"), labels[:4]
        assert "实时数据显示…" in labels, labels

        # 2.8.0：“导入”按钮搬到 log 框头部，绘图框头部不再有它
        import_parent = application.import_btn.winfo_parent()
        assert "panedwindow" in import_parent, import_parent
        assert application.import_btn.winfo_ismapped() in (0, 1)

        # 2.8.0：实时数据窗口不是模态的，能显示关键字当前值
        application._open_realtime()
        root.update()
        window = application._realtime_window
        assert window is not None, "realtime window did not open"
        clock = time.time()
        window.set_values({"DATA": (26.35, clock), "TEMP": (1036.9, clock - 10.0)})
        root.update()
        rows = {keyword: window.tree.item(iid) for keyword, iid in window._rows.items()}
        assert set(rows) == {"DATA", "TEMP"}, rows
        assert rows["DATA"]["values"][0] == "26.35", rows["DATA"]
        stale_tags = window.tree.item(window._rows["TEMP"], "tags")
        assert "stale" in stale_tags, stale_tags
        assert window.grab_current() is None, "realtime window must not grab input"
        window.close()
        root.update()
        assert application._realtime_window is None

        application._on_close()
        application = None

        files = glob.glob(os.path.join(temp_dir, "**", "*.txt"), recursive=True)
        assert files, "log file missing after close"
        with open(log_path, "rb") as handle:
            data = handle.read()
        assert b"DATA:" in data
        images = glob.glob(os.path.join(temp_dir, "**", "plot_*.png"), recursive=True)
        assert images, "auto-saved plot image missing"
        normalized_images = [path.replace("\\", "/") for path in images]
        assert any(
            re.search(r"/\d{4}-\d{2}/plot_[^/]+\.png$", path)
            for path in normalized_images
        ), normalized_images
        print(
            "GUI smoke OK: rx=%d frames=%d points=%d raw_chars=%d "
            "log_bytes=%d images=%d"
            % (
                metrics[0], metrics[1], metrics[2], metrics[3], len(data),
                len(images),
            )
        )
        return 0
    finally:
        try:
            if application is not None:
                application._on_close()
            else:
                root.destroy()
        except Exception:
            pass
        shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
