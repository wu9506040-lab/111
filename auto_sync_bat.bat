@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [Auto-Sync] 已启动，正在监控目录: %CD%
echo [Auto-Sync] 每 20 秒检查一次 origin/master，按 Ctrl+C 停止。
echo.

:loop
git fetch origin master >nul 2>&1
if errorlevel 1 (
    echo [%time%] 拉取失败，将在 20 秒后重试...
    goto wait
)

for /f %%i in ('git rev-parse HEAD 2^>nul') do set "LOCAL=%%i"
for /f %%i in ('git rev-parse origin/master 2^>nul') do set "REMOTE=%%i"

if not "%LOCAL%"=="%REMOTE%" (
    echo [%time%] 检测到 GitHub 新提交 ^(%REMOTE:~0,7%^)，正在自动同步...
    git pull --ff-only origin master
    if errorlevel 1 (
        echo [%time%] 自动快进合并失败（可能本地有未提交改动），请检查 git status。
    ) else (
        echo [%time%] 同步完成！后端 --reload 与前端 Vite 将自动热更新。
    )
    echo.
)

:wait
timeout /t 20 /nobreak >nul
goto loop
