@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo 未找到 Python，请先安装 Python 3.8+。
    pause
    exit /b 1
)

python -c "import serial" >nul 2>nul
if errorlevel 1 (
    python -m pip install -r requirements.txt
)

where pythonw >nul 2>nul
if errorlevel 1 (
    python app.py --demo
) else (
    start "" pythonw app.py --demo
)
