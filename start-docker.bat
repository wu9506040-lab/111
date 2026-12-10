@echo off
chcp 65001 >nul
echo ==========================================================
echo   智造计划智能体平台 · Docker 一键启动（含 PostgreSQL 16）
echo ==========================================================

where docker >nul 2>nul
if %errorlevel% neq 0 (
    echo [错误] 未检测到 Docker，请先安装并启动 Docker Desktop：https://www.docker.com/products/docker-desktop/
    pause
    exit /b 1
)

if not exist ".env" (
    copy /Y ".env.example" ".env" >nul
    echo [提示] 已自动从 .env.example 生成默认配置文件 .env（可按需填入 LLM_API_KEY）
)

echo [1/2] 正在构建并启动容器（首次构建需下载基础镜像与依赖，约 2-5 分钟）...
docker compose up -d --build
if %errorlevel% neq 0 (
    echo [错误] Docker 启动失败，请检查上方日志或确认 Docker Desktop 已运行。
    pause
    exit /b 1
)

echo [2/2] 容器已启动！正在查看服务状态...
docker compose ps
echo.
echo ==========================================================
echo   启动完成！请在浏览器打开：http://localhost:8000
echo   默认演示账号：admin / planner / scheduler / data_mgr（密码 123456）
echo   停止服务命令：docker compose down
echo   查看日志命令：docker compose logs -f platform
echo ==========================================================
pause
