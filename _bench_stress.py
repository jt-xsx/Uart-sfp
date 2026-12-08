# -*- coding: utf-8 -*-
"""压力测试：按 1 Mbps 的速率灌数据，量界面最大停顿。

用法：
    python _bench_stress.py [速率KB/s] [秒数]
"""

import os
import sys
import tempfile
import threading
import time
import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import app as appmod  # noqa: E402

LINE = "bat_temp=25.60 pcb_temp=27.10 Pla=101.3 ;Pa=101.2\r\n"
CHUNK = (LINE * 400).encode("ascii")  # ~15KB


def main() -> int:
    rate_kb = float(sys.argv[1]) if len(sys.argv) > 1 else 100.0
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 6.0
    burst = len(sys.argv) > 3 and sys.argv[3] == "burst"

    temp_dir = tempfile.mkdtemp(prefix="serialscope_stress_")
    appmod.APP_DIR = temp_dir
    appmod.CONFIG_PATH = os.path.join(temp_dir, "config.json")
    appmod.ICON_PATH = os.path.join(temp_dir, "missing.ico")

    root = tk.Tk()
    root.geometry("1200x800")
    application = appmod.SerialApp(root)
    application.port_var.set("DEMO")
    application.baud_var.set("115200")
    application._open_port()
    end = time.monotonic() + 0.6
    while time.monotonic() < end:
        root.update()
        time.sleep(0.005)
    application._start_recording()
    root.update()

    stop = threading.Event()
    sent = [0]

    def producer() -> None:
        token = application._token
        per_tick = max(1, int(rate_kb * 1024 / 60.0))
        count = 0
        while not stop.is_set():
            piece = CHUNK[:per_tick]
            try:
                application.rx_queue.put_nowait((token, piece))
            except Exception:
                pass
            sent[0] += len(piece)
            count += 1
            if burst:
                if count % 50 == 0:
                    # 让出 GIL，避免测试线程自己把界面饿死
                    time.sleep(0.001)
                continue
            time.sleep(1.0 / 60.0)

    thread = threading.Thread(target=producer, daemon=True)
    thread.start()

    gaps = []
    last = time.monotonic()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        now = time.monotonic()
        gaps.append(now - last)
        last = now
        time.sleep(0.002)
    stop.set()
    thread.join(timeout=2.0)

    drained_at = None
    end = time.monotonic() + 15.0
    while time.monotonic() < end:
        root.update()
        if application.rx_queue.qsize() == 0:
            drained_at = time.monotonic()
            break
        time.sleep(0.01)

    gaps.sort()
    worst = gaps[-1] if gaps else 0.0
    p99 = gaps[int(len(gaps) * 0.99)] if gaps else 0.0
    median = gaps[len(gaps) // 2] if gaps else 0.0
    print("速率            : %.0f KB/s" % rate_kb)
    print("灌入            : %.1f MB" % (sent[0] / (1024.0 * 1024.0)))
    print("界面 update 次数: %d" % len(gaps))
    print("单次停顿 中位   : %.1f ms" % (median * 1000))
    print("单次停顿 P99    : %.1f ms" % (p99 * 1000))
    print("单次停顿 最大   : %.1f ms" % (worst * 1000))
    print("显示跳过        : %.1f KB" % (application._rx_dropped / 1024.0))
    print("log 框字符数    : %d" % application.raw_view.chars)
    print("曲线点数        : %d" % application.plot.total_points)
    print("队列清空        : %s" % ("是" if drained_at else "否（超时）"))
    try:
        application._end_recording(silent=True)
    except Exception:
        pass
    root.update()
    root.destroy()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
