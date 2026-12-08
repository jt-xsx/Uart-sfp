@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo 未找到 Python，请先安装 Python 3.8+。
    pause
    exit /b 1
)

echo 正在打包到临时目录 dist_build（不会关闭、也不会改动正在运行的 dist\Uart-sfp.exe）...
python -m PyInstaller --noconfirm --clean --onefile --windowed --name Uart-sfp --icon app.ico --add-data "app.ico;." --version-file version_info.txt --hidden-import serial.tools.list_ports --distpath dist_build --workpath build_tmp app.py
if errorlevel 1 (
    echo 打包失败。dist\Uart-sfp.exe 未受影响，可以继续使用。
    pause
    exit /b 1
)

set "APP_VER=unknown"
for /f "usebackq delims=" %%v in (`powershell -NoProfile -Command "(Get-Item 'dist_build\Uart-sfp.exe').VersionInfo.FileVersion"`) do set "APP_VER=%%v"

echo 正在备份旧版本 exe 到 dist\backup ...
if exist "dist\Uart-sfp.exe" (
    if not exist "dist\backup" mkdir "dist\backup"
    powershell -NoProfile -Command "$p = 'dist\Uart-sfp.exe'; $v = (Get-Item $p).VersionInfo.FileVersion; if (-not $v) { $v = 'unknown' }; $t = Get-Date -Format 'yyyyMMdd_HHmmss'; $d = 'dist\backup\Uart-sfp_' + $v + '_' + $t + '.exe'; Copy-Item $p $d -Force; Write-Host ('  已备份：' + $d)"
    if errorlevel 1 (
        echo 备份失败（旧 exe 可能被加密系统锁住），已中止。
        echo 可以先运行 export_plaintext.bat 把旧 exe 导出成明文再备份。
        pause
        exit /b 1
    )
) else (
    echo   dist\Uart-sfp.exe 不存在，跳过备份。
)

set "TARGET=dist\Uart-sfp.exe"
tasklist /fi "imagename eq Uart-sfp.exe" 2>nul | find /i "Uart-sfp.exe" >nul
if not errorlevel 1 (
    set "TARGET=dist\Uart-sfp_!APP_VER!_new.exe"
    echo.
    echo   检测到 Uart-sfp.exe 正在运行：本次不关闭它，也不覆盖它。
    echo   新版本另存为 !TARGET!
    echo   需要升级时，关掉旧窗口后把该文件改名成 Uart-sfp.exe 即可。
    echo.
)

echo 正在写入可分享的明文 exe（本机加密系统会把 python 生成的文件标成密文）...
powershell -NoProfile -Command "$src = 'dist_build\Uart-sfp.exe'; $dst = '!TARGET!'; $b64 = (python 'make_plaintext.py' $src) -join ''; if (-not $b64) { Write-Host '  [WARN] 读取失败，exe 可能仍是密文'; exit 1 }; if (Test-Path $dst) { Remove-Item $dst -Force }; [IO.File]::WriteAllBytes((Join-Path (Get-Location).Path $dst), [Convert]::FromBase64String($b64)); Write-Host ('  已写入：' + $dst)"
if errorlevel 1 (
    echo 写入失败（目标文件可能被占用），新产物保留在 dist_build\Uart-sfp.exe。
    pause
    exit /b 1
)

powershell -NoProfile -Command "try { Get-FileHash '!TARGET!' -Algorithm SHA256 | Out-Null; Write-Host '  已确认是明文 exe，可以直接发给别人。' } catch { Write-Host '  [WARN] 仍是密文：请用 export_plaintext.bat 重新导出一次。' }"

rmdir /s /q build_tmp 2>nul
del /q Uart-sfp.spec 2>nul
rmdir /s /q dist_build 2>nul

echo.
echo 完成：!TARGET!   版本 !APP_VER!
echo 旧版本备份：dist\backup\
echo 注意：exe 内置 Python 运行时，体积约 7~10 MB；源码版只占约 100 KB。
echo.
pause
