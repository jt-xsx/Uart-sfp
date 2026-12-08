@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "SRC=%~1"
if "%SRC%"=="" set "SRC=version_info.txt"
set "DEST=%~2"

if not exist "%SRC%" (
    echo 找不到文件：%SRC%
    echo 用法：export_plaintext.bat [源文件] [输出文件]
    pause
    exit /b 1
)

echo 正在导出明文副本：%SRC%
powershell -NoProfile -Command "$src = '%SRC%'; $dest = '%DEST%'; $full = [IO.Path]::GetFullPath($src); if ($dest -eq '') { $dir = [IO.Path]::GetDirectoryName($full); $stem = [IO.Path]::GetFileNameWithoutExtension($full); $ext = [IO.Path]::GetExtension($full); $dest = Join-Path $dir ($stem + '_plain' + $ext) } else { $dest = [IO.Path]::GetFullPath($dest) }; $b64 = (python 'make_plaintext.py' $src) -join ''; if (-not $b64) { Write-Host '  [WARN] 读取失败，未生成副本'; exit 1 }; if (Test-Path $dest) { Remove-Item $dest -Force }; [IO.File]::WriteAllBytes($dest, [Convert]::FromBase64String($b64)); Write-Host ('  已生成明文副本：' + $dest)"

if errorlevel 1 (
    echo 导出失败。
    pause
    exit /b 1
)

echo.
echo 完成。把这个明文文件发给别人即可。
echo.
pause
