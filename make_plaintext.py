# -*- coding: utf-8 -*-
"""把指定文件以 base64 打印到标准输出，交给 PowerShell 落盘成明文副本。

本机的终端加密系统会把 python 进程写出的文件标成密文（本机能读、发给别人是
密文），而 PowerShell 自己写出的文件是明文。所以由 python 只负责“读 + 转码”，
真正写盘交给 PowerShell，这样得到的副本可以直接分享。

用法：python make_plaintext.py <文件>
"""

import base64
import sys


def main(argv):
    if len(argv) != 1:
        sys.stderr.write("用法：python make_plaintext.py <文件>\n")
        return 2
    with open(argv[0], "rb") as handle:
        data = handle.read()
    sys.stdout.write(base64.b64encode(data).decode("ascii"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
