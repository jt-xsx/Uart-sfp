@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo.
    echo 未找到 Python。请先安装 Python 3.8 或更高版本，安装时勾选 "Add Python to PATH"。
    echo 下载地址：https://www.python.org/downloads/windows/
    echo.
    pause
    exit /b 1
)

python -c "import serial" >nul 2>nul
if errorlevel 1 (
    echo 首次运行，正在安装 pyserial ...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo pyserial 安装失败，请检查网络后重试，或手动执行：
        echo     python -m pip install pyserial
        echo.
        pause
        exit /b 1
    )
)

where pythonw >nul 2>nul
if errorlevel 1 (
    python app.py
) else (
    start "" pythonw app.py
)
