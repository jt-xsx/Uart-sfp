@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

rem 一键上传：跑单元测试 -> 提交 -> 推送
rem 用法：publish.bat "提交说明"
rem       publish.bat            （自动用时间戳当说明）

set "MSG=%~1"
if "%MSG%"=="" (
    for /f "usebackq delims=" %%t in (`powershell -NoProfile -Command "Get-Date -Format 'yyyy-MM-dd HH:mm'"`) do set "MSG=update %%t"
)

where git >nul 2>nul
if errorlevel 1 (
    echo 未找到 git，请先安装 Git for Windows。
    pause
    exit /b 1
)

git rev-parse --is-inside-work-tree >nul 2>nul
if errorlevel 1 (
    echo 当前目录不是 git 仓库。
    pause
    exit /b 1
)

echo [1/4] 运行单元测试 ...
python -m unittest discover -s tests
if errorlevel 1 (
    echo.
    echo 单元测试未通过，已中止上传。
    pause
    exit /b 1
)

echo [2/4] 检查改动 ...
git add -A
git diff --cached --quiet
if errorlevel 1 (
    echo [3/4] 提交：%MSG%
    git commit -q -m "%MSG%"
) else (
    echo [3/4] 没有新的改动，跳过提交。
)

echo [4/4] 推送 ...
git push origin HEAD
if errorlevel 1 (
    echo.
    echo 推送失败。常见原因：
    echo   1. 远端有别人的新提交：先 git pull --rebase origin main 再重试
    echo   2. 认证失效：确认 SSH 公钥已加到 GitHub（见 README「发布到 GitHub」）
    pause
    exit /b 1
)

echo.
echo 已推送：%MSG%
git log --oneline -1
pause
